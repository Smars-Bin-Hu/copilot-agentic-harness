"""1.9.8 back-end fixes from the patrol of 1.9.7 (P1: a refused new chat showed the bare key `create.refused.unguarded`)."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path
from core import messages
from modules.task import boardserve, vslink

TASK_DIR = Path(vslink.__file__).resolve().parent


def reasons() -> set:
    """Every reason the link can refuse with, read from the code that raises it (not typed here), and what `create_blocked` returns."""
    code = "".join(path.read_text(encoding="utf-8") for path in TASK_DIR.glob("*.py"))
    found = set(re.findall(r'Refused\("([a-z_-]+)"\)', code))
    found |= {"not-" + need for need in vslink.NEEDS.values() if need}
    return found | {"off", "not-ready"}


class RefusalWordsTests(unittest.TestCase):
    def test_every_refusal_of_a_new_chat_or_a_send_has_words_not_a_key(self) -> None:
        for why in sorted(reasons()):
            with self.subTest(why=why):
                made = boardserve.Board.create_refusal(why)
                sent = boardserve.Board.refusal(None, why)  # type: ignore[arg-type] - it reads no state
                self.assertFalse(made.startswith("create.refused."), made)
                self.assertFalse(sent.startswith("send.refused."), sent)

    def test_unguarded_says_why_for_a_new_chat(self) -> None:
        self.assertIn("extension", boardserve.Board.create_refusal("unguarded"))
        self.assertNotEqual(boardserve.Board.create_refusal("unguarded"), boardserve.Board.create_refusal("no-such-reason"))

    def test_the_new_words_are_in_both_languages(self) -> None:
        for key in ("create.refused.unguarded", "create.refused.other", "send.refused.other"):
            for language in ("en", "zh"):
                self.assertIn(key, messages.table(language), (key, language))


class FixedFooterTests(unittest.TestCase):
    """1.9.8 (the person): the task page's "Last refreshed at … by Harness Board" stays at the bottom-left of the window, not under the Live page's end; in the flow when narrow."""

    def test_the_footer_is_fixed_at_the_bottom_left_and_flows_when_narrow(self) -> None:
        css = (WEB / "desk.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.tk-foot footer\{position:fixed;left:16px;bottom:12px;")
        self.assertIn(".tk-foot footer .copyright{position:static;", css)  # the notice stands under it, not on its own place on the page
        self.assertRegex(css, r"@media \(max-width:900px\)\{\.tk-foot footer\{position:static;")


class RestingLiveTests(unittest.TestCase):
    def test_the_page_says_a_resting_chat_rests_in_both_languages(self) -> None:
        live = (WEB / "live.js").read_text(encoding="utf-8")
        self.assertIn('else if (data.resting && !items.length) { title = t("desk.live.resting"); why = t("desk.live.resting.why"); }', live)
        for code in ("en", "zh"):
            words = messages.load(code) if hasattr(messages, "load") else None
            text = (TASK_DIR.parents[1] / "core" / f"messages.{code}.json").read_text(encoding="utf-8")
            self.assertIn('"desk.live.resting.why"', text)


class SuperWordsAndFileLinksTests(unittest.TestCase):
    """1.9.8 (the person): Super's 1:1 view shows the agent's words whole, drawn as Live draws them; a file of the task in the agent's words is a link to it on the Files tab."""

    def test_the_1_1_view_reads_the_items_as_chatlive_writes_them(self) -> None:
        source = (TASK_DIR / "chatlive.py").read_text(encoding="utf-8")
        self.assertIn('"k": "text"', source)  # what the items say (1.9.19: Super's 1:1 pane is gone; MDLITE below is what Live still draws with)

    def test_mdlite_links_only_the_places_the_caller_takes(self) -> None:
        import json as _json
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        common = (WEB / "common.js").read_text(encoding="utf-8")
        part = common[common.index("const MDLITE = "):]
        script = """
const h = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, kids: kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== "")});
%s
const place = (text, label) => (/^(DEV|REQ)\\//.test(text) || text.includes("tasks/t1/") ? {tag: "a", href: text, kids: [label]} : null);
const blocks = [{t: "p", spans: [{t: "text", v: "Wrote DEV/a.sql and docs/x.md, see "}, {t: "code", v: "REQ/b.md"}, {t: "text", v: "."}]},
  {t: "p", spans: [{t: "a", href: ".workspace/sandbox/tasks/t1/PLAN.md", c: [{t: "text", v: "the plan"}]}, {t: "text", v: " "}, {t: "a", href: "https://x.test", c: [{t: "text", v: "x"}]}]}];
const out = MDLITE.blocks(blocks, place);
const links = []; const walk = (n) => { if (n && typeof n === "object") { if (n.tag === "a") links.push(n.href || n.attrs.href); (n.kids || []).forEach(walk); } }; out.forEach(walk);
console.log(JSON.stringify(links));
""" % part
        done = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(_json.loads(done.stdout.strip()), ["DEV/a.sql", "REQ/b.md", ".workspace/sandbox/tasks/t1/PLAN.md", "https://x.test"])  # docs/x.md stays words

    def test_mdlite_gives_a_code_block_a_copy_button_and_keeps_dates_and_ticks(self) -> None:
        import json
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        common = (WEB / "common.js").read_text(encoding="utf-8")
        script = """
const h = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, on: {}, addEventListener(name, run) { this.on[name] = run; }, kids: kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== "")});
const t = (key) => key; const copied = []; const copyCommand = (button, text) => copied.push(text);
%s
const out = MDLITE.blocks([{t: "code", text: "harness task board"}]).flat(Infinity)[0];
const text = (n) => (typeof n === "string" ? n : (n.kids || []).map(text).join(""));
const kept = MDLITE.blocks([{t: "h", level: 2, date: "2026-11-16", time: "10:08", spans: [{t: "text", v: "Result"}]}, {t: "ul", items: [{check: true, spans: [{t: "text", v: "done"}], blocks: []}, {check: false, spans: [{t: "text", v: "open"}], blocks: []}, {check: null, date: "2026-11-16", spans: [{t: "text", v: "did it"}], blocks: []}]}]).flat(Infinity).map(text);
const button = out.kids.find((kid) => kid.tag === "button");
let stopped = 0; button.on.click({stopPropagation: () => { stopped += 1; }});
console.log(JSON.stringify([out.attrs.class, button.attrs.class, out.kids.map((kid) => kid.tag), copied, stopped, kept]));
""" % common[common.index("const MDLITE = "):]
        done = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout.strip()), ["md-code", "md-copy", ["button", "pre"], ["harness task board"], 1, ["2026-11-16 10:08Result", "\u2611done\u2610open2026-11-16did it"]])  # the date and the tick the parser took out of the words are drawn back  # the click stays in the button: a card under it does not fold
        self.assertIn(".md-code .md-copy{", (WEB / "ui.css").read_text(encoding="utf-8"))

    def test_the_super_view_draws_words_from_their_tree_in_every_place(self) -> None:
        page = (WEB / "super.js").read_text(encoding="utf-8")
        self.assertIn("MDLITE.blocks(blocks, mdPlace)", page)
        for call in ("fill(h(\"div\", {class: \"sa-text\"}), message.text, message.blocks)", "item.answer_blocks", "entry.item.said_blocks", "say.say.blocks", "fill(h(\"div\", {class: \"cp-bub\"}), text, blocks)"):
            self.assertIn(call, page)
        hist = (WEB / "superhist.js").read_text(encoding="utf-8")
        self.assertIn("linked(message.text, message.blocks)", hist)
        self.assertIn("pop.words(one.text, one.blocks)", (WEB / "companion.js").read_text(encoding="utf-8"))

    def test_the_task_page_takes_files_routes_and_links_places_in_live(self) -> None:
        desk = (WEB / "desk.js").read_text(encoding="utf-8")
        self.assertIn("const routeFile = fileRoute(wanted0);", desk)
        self.assertIn("let fileOpen = routeFile;", desk)
        self.assertIn("LIVE.drawing(withPlaces)", desk)
        self.assertIn("ROUNDS.drawing(withPlaces)", desk)


if __name__ == "__main__":
    unittest.main()


WEB = TASK_DIR / "web"


class SuperEmptyAnswerTests(unittest.TestCase):
    """1.9.8 (real test, 2026-12-05): a Super turn stopped before any text showed an empty bubble with "The super agent answered this" and the judgment mark."""

    def test_an_answer_with_no_text_says_why_in_words(self) -> None:
        source = (WEB / "super.js").read_text(encoding="utf-8")
        self.assertIn('const text = answerText(message);\n      const bub = h("div", {class: "sa-bub agent" + (unspoken(message) ? " sa-waits" : "")}, text, actCard(message), under);', source)
        for key in ("super.answer.stopped", "super.answer.error", "super.hist.noanswer"):
            self.assertIn(f'"{key}"', source)
            for language in ("en", "zh"):
                self.assertIn(key, messages.table(language), (key, language))

    def test_no_text_means_no_answered_mark(self) -> None:
        source = (WEB / "superfeed.js").read_text(encoding="utf-8")
        body = source[source.index("function markParts(message)"):source.index("function stepRows(")]
        self.assertIn('if (!String(message.text || "").trim() && !list(message.proposals).length) return null;', body)


class EmbedRingTests(unittest.TestCase):
    """1.9.8 (the person, 2026-12-05): the task window showed no context ring: a 1.8.x embed rule hid `.tk-ctx`, which since 1.9.2 is the head's only ring (prototype task-head.html)."""

    def test_the_task_window_does_not_hide_the_context_ring(self) -> None:
        css = (WEB / "desk.css").read_text(encoding="utf-8")
        hidden = [rule for rule in css.split("}") if "html.embed" in rule and "display:none" in rule.replace(" ", "")]
        self.assertTrue(hidden)
        for rule in hidden:
            self.assertNotIn(".tk-ctx", rule.split("{")[0])


class AcceptWhenDoctorFoundItTests(unittest.TestCase):
    """1.9.8 (the person, 2026-12-05): once doctor itself had run after a guardrail file changed, the Enter screen showed the error with no Accept, and there was no way on in the board."""

    def test_the_doctor_line_offers_accept_also_when_doctor_counted_the_change(self) -> None:
        import tempfile
        from unittest import mock

        import integrity
        from modules.task import ready
        from test_board_enter import StubLink, settled

        with tempfile.TemporaryDirectory() as folder:
            check = ready.Ready(Path(folder), StubLink({"ready": True, "bound": 0, "unbound": 0, "why": "ok"}), lambda _root: {"errors": 1, "first": "Guardrail files: 2 changed", "failed": ""}, clock=lambda: 1000.0)
            settled(check)
            with mock.patch.object(integrity, "changes", return_value=["a.py", "b.py"]):
                self.assertEqual(check.doctor_line().get("integrity"), 2)
            with mock.patch.object(integrity, "changes", return_value=[]):
                self.assertNotIn("integrity", check.doctor_line())  # another error: no Accept


class SubagentCreditsTests(unittest.TestCase):
    """1.9.8 (the person): the subagent card on Live shows what the subagent spent, between its time and its tool calls."""

    ROWS = [  # the shape of a real events file: the subagent's rows carry `agentId` at the top level, `subagent.started` links it to the main chat's tool call
        {"type": "session.start", "timestamp": "2026-12-06T01:00:00.000Z", "data": {"selectedModel": "claude-sonnet-5.5"}},
        {"type": "user.message", "timestamp": "2026-12-06T01:00:01.000Z", "data": {"content": "go"}},
        {"type": "session.usage_record", "timestamp": "2026-12-06T01:00:02.000Z", "data": {"usage": {"model": "claude-sonnet-5.5", "copilotUsage": {"totalNanoAiu": 2_000_000_000}}}},
        {"type": "subagent.started", "agentId": "a1", "timestamp": "2026-12-06T01:00:03.000Z", "data": {"toolCallId": "toolu_A", "agentName": "reviewer", "model": "claude-sonnet-5.5"}},
        {"type": "session.usage_record", "agentId": "a1", "timestamp": "2026-12-06T01:00:04.000Z", "data": {"usage": {"model": "claude-sonnet-5.5", "copilotUsage": {"totalNanoAiu": 500_000_000}}}},
        {"type": "session.usage_record", "agentId": "a1", "timestamp": "2026-12-06T01:00:05.000Z", "data": {"usage": {"model": "claude-sonnet-5.5", "copilotUsage": {"totalNanoAiu": 340_000_000}}}},
        {"type": "subagent.started", "agentId": "a2", "timestamp": "2026-12-06T01:00:06.000Z", "data": {"toolCallId": "toolu_B", "agentName": "worker"}},
        {"type": "session.usage_record", "agentId": "a2", "timestamp": "2026-12-06T01:00:07.000Z", "data": {"usage": {"model": "claude-sonnet-5.5"}}},
    ]

    def setUp(self) -> None:
        import json, os, tempfile
        from core import copilot_events
        self.home = Path(tempfile.mkdtemp())
        folder = self.home / "session-state" / "s1"
        folder.mkdir(parents=True)
        (folder / copilot_events.FILE_NAME).write_text("".join(json.dumps(row) + "\n" for row in self.ROWS), encoding="utf-8")
        self.old = os.environ.get(copilot_events.HOME_ENV)
        os.environ[copilot_events.HOME_ENV] = str(self.home)

    def tearDown(self) -> None:
        import os, shutil
        from core import copilot_events
        if self.old is None:
            os.environ.pop(copilot_events.HOME_ENV, None)
        else:
            os.environ[copilot_events.HOME_ENV] = self.old
        shutil.rmtree(self.home, ignore_errors=True)

    def test_each_subagent_s_own_credits_by_the_call_that_started_it(self) -> None:
        from core import copilot_events
        spent = copilot_events.sub_credits(["s1", "no-such-session"])
        self.assertAlmostEqual(spent["toolu_A"], 0.84)
        self.assertNotIn("toolu_B", spent)  # its rows give no credits: no number, never 0

    def test_live_puts_the_credits_on_the_subagent_s_row_and_nothing_on_an_unknown_one(self) -> None:
        import threading
        link = type("Link", (), {})()
        link.lock, link.ready = threading.Lock(), True
        link.bound = {"t": {"session": "ahp:/x", "chat": "c"}}
        link._sdk_of = lambda session, chat: {"s1"}
        items = [{"id": "toolu_A", "k": "tool", "sub": {"st": "done", "calls": 3}}, {"id": "toolu_B", "k": "tool", "sub": {"st": "run"}}, {"id": "x", "k": "text"}]
        link._live = lambda task, last, have: {"items": items}
        answer = vslink.VsLink.live(link, "t")
        self.assertEqual(answer["items"][0]["sub"]["aiu"], 0.84)
        self.assertNotIn("aiu", answer["items"][1]["sub"])

    def test_the_card_gets_the_number_between_time_and_tool_calls(self) -> None:
        live = (TASK_DIR / "web" / "live.js").read_text(encoding="utf-8")
        self.assertIn('aiu: typeof sub.aiu === "number" ? sub.aiu : null', live)
        self.assertIn("c.time, c.cr, c.calls, c.res", live)


class PackProgramsTests(unittest.TestCase):
    """1.9.8 (the person): the programs a tool pack needs are under the pack (Settings › Tool packs, and the guide's page), not a second "Programs" list under This computer."""

    WEB = TASK_DIR / "web"

    def test_a_pack_that_is_on_lists_its_programs_and_the_folders_moved_to_tool_packs(self) -> None:
        machine = (self.WEB / "machine.js").read_text(encoding="utf-8")
        card = machine.split("function packRow")[1].split("function packsPanel")[0]
        self.assertIn('row.active && row.needs_all.length ? h("div", {class: "tl-pprogs"}', card)
        self.assertIn("programLine(item,", card)
        self.assertNotIn('ctx.go("local", "programs"', card)  # no trip to This computer to fix a pack's program
        panel = machine.split("function packsPanel")[1].split("function addedBlock")[0]
        self.assertIn('group("folders"', panel)
        self.assertIn("foldersBlock(state,", panel)

    def test_this_computer_keeps_only_the_harness_s_own_programs_and_says_where_the_rest_went(self) -> None:
        settings = (self.WEB / "settings.js").read_text(encoding="utf-8")
        self.assertNotIn('node.dataset.part === "programs"', settings)
        self.assertIn('t("settings.packprogs.where")', settings)
        self.assertIn('part === "mcp" || part === "programs" ? ["packs", "packs"]', settings)  # a connection's "program missing" link opens Tool packs
        self.assertIn('programs: "tools"', (self.WEB / "tools.js").read_text(encoding="utf-8"))

    def test_the_guide_page_has_one_row_per_pack(self) -> None:
        wizard = (self.WEB / "wizard.js").read_text(encoding="utf-8")
        page = wizard.split("function kbPrograms")[1].split("function kbConnections")[0]
        self.assertIn('item.pack === "harness") return', page)
        self.assertIn("packs.set(item.pack, [])", page)
        self.assertIn('t("machine.prog.ph.of", {program: row.program})', page)

    def test_the_new_words_are_in_both_languages(self) -> None:
        for key in ("settings.packprogs.where", "settings.packprogs.link", "machine.folders.title", "machine.pack.for.signin", "wizard.t.needs", "wizard.t.signin"):
            for language in ("en", "zh"):
                self.assertIn(key, messages.table(language), (key, language))


class PageKeysTests(unittest.TestCase):
    def test_every_key_a_page_script_says_is_one_the_page_is_sent(self) -> None:
        """1.9.8: the Storage tab first used `storage.*` keys, which the page is not sent (taskhtml.TEXT_PREFIXES): it showed the bare keys. Every literal key of every web script must have a sent prefix."""
        from modules.task import taskhtml
        for path in sorted((TASK_DIR / "web").glob("*.js")):
            for key in sorted(set(re.findall(r'\bt\("([a-z][a-zA-Z0-9_.-]+)"', path.read_text(encoding="utf-8")))):
                with self.subTest(file=path.name, key=key):
                    self.assertTrue(key.startswith(taskhtml.TEXT_PREFIXES), key)
