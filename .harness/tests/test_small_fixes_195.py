"""1.9.5 step 6, the small fixes: U-i (a name that cannot be used says why at once), U-j (the footer's refresh time says the day when it is not today), U-l (Esc closes New task and keeps its draft),
U-m (one answer for "is there a knowledge base"), the dark look of the two-way switches. The page code is run in node where it has behaviour."""

from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

import support  # noqa: F401 - puts the engine on the path

from core import messages

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def node(script: str) -> str:
    done = subprocess.run([NODE, "-"], input=script, capture_output=True, text=True, check=False)  # on stdin: with a whole message table the script is longer than one argument may be
    assert done.returncode == 0, done.stderr + done.stdout
    return done.stdout


@unittest.skipUnless(NODE, "node is not installed")
class NameWhyTests(unittest.TestCase):
    def why(self, names: list, lang: str = "en") -> list:
        chat = source("chat.js")
        piece = chat[chat.index("  const RESERVED_NAMES"):chat.index("  // R4 (the times of the board)")]
        table = messages.table(lang)
        script = ("const TEXT = %s; const t = (key, v) => TEXT[key].replace(/\\{(\\w+)\\}/g, (all, n) => (v && n in v ? v[n] : all)); const NAME_MIN = 3, NAME_MAX = 48;\n" % json.dumps(table)
                  + piece + "\nconsole.log(JSON.stringify(%s.map(nameWhy)));" % json.dumps(names))
        return json.loads(node(script))

    def test_each_refusal_of_the_rule_says_why(self) -> None:
        got = self.why(["", "ab", "con", "com3", "x" * 49, "9lives", "a_b!", "orders-dup-ids", "x" * 48])
        self.assertEqual(got[0], "")
        self.assertIn("3 characters at least", got[1])
        self.assertEqual(got[2], "con is a reserved name on Windows.")
        self.assertIn("com3 is a reserved", got[3])
        self.assertIn("48 characters at most", got[4])
        self.assertIn("starts with a letter", got[5])  # the words of ts.new.name.err.form (they now also say where other words go)
        self.assertIn("starts with a letter", got[6])
        self.assertEqual(got[7:], ["", ""])

    def test_the_words_exist_in_both_languages(self) -> None:
        for lang in ("en", "zh"):
            self.assertTrue(all(self.why(["con", "ab"], lang)), lang)

    def test_the_line_is_the_one_under_the_name_box_in_red(self) -> None:
        self.assertIn('nameUsed.classList.toggle("err", Boolean(why))', source("chat.js"))
        self.assertIn(".fm-used.err{color:var(--bad)}", source("forms.css"))


class FooterTimeTests(unittest.TestCase):
    def test_the_footer_has_the_full_time_in_its_hover(self) -> None:
        desk = source("desk.js")
        self.assertIn("FACES.stampFull(Date.parse(stamp || desk.as_of))", desk)
        self.assertIn('h("footer", {title: footTip(checkedAt) || null}, footText(checkedAt), copyright())', desk)
        self.assertIn("foot.title = footTip(checkedAt)", desk)

    @unittest.skipUnless(NODE, "node is not installed")
    def test_the_words_say_the_day_when_it_is_not_today(self) -> None:
        live = source("live.js")
        piece = live[live.index("  const two"):live.index("  // The full stamp for a hover")]
        script = ("const TEXT = {\"ui.stamp.yesterday\": \"Yesterday\"}; const t = (key) => TEXT[key] || key; const document = {documentElement: {lang: \"en\"}};\n" + piece
                  + "\nconst now = new Date(2026, 11, 5, 15, 0, 0).getTime(), at = (d, h) => new Date(2026, 11, d, h, 5, 8).getTime();"
                  + "\nconsole.log(JSON.stringify([stampWords(at(5, 10), now, true), stampWords(at(4, 21), now, true), stampWords(at(1, 9), now, true), stampWords(new Date(2025, 10, 24, 9, 10, 0).getTime(), now, true)]));")
        got = json.loads(node(script))
        self.assertEqual(got[0], "10:05:08")
        self.assertEqual(got[1], "Yesterday 21:05:08")
        self.assertEqual(got[2], "Tuesday 09:05:08")
        self.assertEqual(got[3], "24 Nov 2025 09:10:00")

    def test_a_lost_guard_older_than_today_names_its_day(self) -> None:
        import datetime

        from modules.task import vslink
        now = datetime.datetime.now().astimezone()
        old = (now - datetime.timedelta(days=2)).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertRegex(vslink._clock_of(old), r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")
        self.assertRegex(vslink._clock_of(now.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")), r"^\d\d:\d\d:\d\d$")


class EscKeepsTheDraftTests(unittest.TestCase):
    def test_new_task_closes_on_esc_with_its_draft_kept(self) -> None:
        chat, serve = source("chat.js"), source("serve.js")
        self.assertIn("view.holds = () => (state.plain && state.options ? false :", chat)
        self.assertIn("view.onclose = () => { if (!state.closed) close(); };", chat)
        self.assertIn("if (view.onclose) { view.onclose(); if (!stack.includes(box)) return; }", serve)
        self.assertIn("onclose: null,", serve)

    def test_every_way_out_runs_the_hook_before_the_window_goes(self) -> None:
        serve = source("serve.js")
        body = serve[serve.index("const close = () => {\n      if (!stack.includes(box)) return;"):serve.index("const onKey = (event) =>")]
        self.assertLess(body.index("view.onclose()"), body.index("shade.remove()"))

    def test_a_window_with_no_draft_still_keeps_its_typing(self) -> None:
        chat = source("chat.js")  # the reply panel (a note, saved as a draft only by its own button) and the other forms keep the default rule
        self.assertEqual(chat.count("view.holds ="), 1)
        self.assertIn("view.holds = () => false;", source("autorun.js"))


class OneAnswerForTheKnowledgeBaseTests(unittest.TestCase):
    def make(self, content: bool, company: bool):
        import tempfile

        from core import config, targets
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        base = root / "knowledge-base"
        base.mkdir()
        if content:
            (base / "domains").mkdir()
            (base / "domains" / "one.md").write_text("x", encoding="utf-8")
        if company:
            (base / "company").mkdir()
            (base / "company" / "company.json").write_text("{}", encoding="utf-8")
        return root, targets

    def test_the_two_questions_are_one(self) -> None:
        root, targets = self.make(content=True, company=False)
        found = targets.kb_status(root)
        self.assertTrue(found["has"])
        self.assertFalse(found["company"])  # content, no company folder: the Knowledge base page has domains, the packs have no place to be switched on
        root, targets = self.make(content=True, company=True)
        self.assertEqual((targets.kb_status(root)["has"], targets.kb_status(root)["company"]), (True, True))
        root, targets = self.make(content=False, company=False)
        self.assertEqual((targets.kb_status(root)["has"], targets.kb_status(root)["company"]), (False, False))

    def test_the_ready_screen_and_the_packs_read_it(self) -> None:
        from core import readyitems, toolpacks
        root, targets = self.make(content=True, company=False)
        name, path = readyitems.knowledge_base(root)
        self.assertEqual(str(path), targets.kb_status(root)["path"])
        status = toolpacks.check(root)
        self.assertEqual((status["kb"], status["company"]), (True, False))

    def test_the_pages_say_which_part_is_missing(self) -> None:
        self.assertIn("found.kb ? \"machine.pack.company.nofolder\"", source("machine.js"))
        self.assertIn("connections.form.nokinds.nokb", source("servers.js"))
        for lang in ("en", "zh"):
            table = messages.table(lang)
            for key in ("machine.pack.nokb.company", "machine.pack.company.nofolder", "connections.form.nokinds.nokb", "connections.form.nokinds.nocompany", "connections.form.nokinds"):
                self.assertIn(key, table, key)


class TwoWaySwitchTests(unittest.TestCase):
    def test_one_selected_look_that_differs_in_both_themes(self) -> None:
        import re
        tokens = source("tokens.css")
        found = re.findall(r"--seg-on:([^;]+);--seg-ring:([^;]+);", tokens)
        self.assertEqual(len(found), 2)
        self.assertNotEqual(found[0], found[1])
        for name, rule in (("ui.css", ".lb-seg button.on{"), ("shell.css", ".seg2 button.on{"), ("wizard.css", ".wz-seg button.on{")):
            line = next(part for part in source(name).split("\n") if rule in part)
            self.assertIn("background:var(--seg-on)", line, name)
            self.assertIn("var(--seg-ring)", line, name)
        self.assertNotIn(".lb-seg button.on{box-shadow:none}", source("ui.css"))  # the newer look no longer drops the ring: dark needs it


@unittest.skipUnless(NODE, "node is not installed")
class ThisTaskApplyIsNotHeldTests(unittest.TestCase):
    def test_the_window_is_the_decision_so_apply_is_not_held(self) -> None:
        """1.9.5 (step 5): Open to the agent is not held at the source (HOLD_ACTS), so the two calls of the window no longer carry `hold: false`."""
        desk = source("desk.js")
        self.assertEqual(desk.count('runner: "set", step: "act"}'), 1)
        self.assertEqual(desk.count('runner: linkBox.checked ? "on" : "off", step: "act"}'), 1)
        self.assertNotIn('action: "task allow", task: desk.name, env: wanted.join(","), runner: "set", step: "act", hold: false', desk)
        actions = source("actions.js")
        piece = actions[actions.index("  const HOLD_ACTS"):actions.index("  let holdOn = true;")]
        script = piece + "\nconsole.log(JSON.stringify([holdable(API + 'act', {action: 'task allow', step: 'act'}), holdable(API + 'act', {action: 'accept', step: 'act'})]));"
        self.assertEqual(json.loads(node(script)), [False, True])


if __name__ == "__main__":
    unittest.main()
