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
    done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=False)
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
        self.assertIn("starting with a letter", got[5])
        self.assertIn("starting with a letter", got[6])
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


if __name__ == "__main__":
    unittest.main()
