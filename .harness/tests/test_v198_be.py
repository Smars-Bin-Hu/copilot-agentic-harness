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
        self.assertIn('"k": "text"', source)  # what the items say
        sup = (WEB / "super.js").read_text(encoding="utf-8")
        self.assertIn('(one.k || one.kind) === "text"', sup)
        self.assertIn("MDLITE.blocks(one.blocks, place)", sup)
        self.assertIn('TASKWIN.open(task, "files/" + path)', sup)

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
        self.assertIn('answerText(message), actCard(message)', source)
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
