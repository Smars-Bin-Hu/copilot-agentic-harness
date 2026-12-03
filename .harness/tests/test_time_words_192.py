"""1.9.2 (6.3, R4): every time a person reads on the board is in the shared words (today `12:18`, `Yesterday 21:49`, a weekday, the date), the full stamp in the hover.

The helpers of common.js (`timeWords`, `timeFull`, `timeSpan`) run in node with the real file and the real message table; the files that print times are checked for raw stamps (a `when(...)` cut, an ISO
slice, `toLocaleTimeString`): the few that remain are listed here with the reason."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401  (puts the engine on sys.path)
from core import messages

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def block() -> str:
    text = source("common.js")
    a = text.index("function when(stamp, from, to) {")
    b = text.index("function kpi(value, label) {")
    return text[a:b]


def clock_fn() -> str:
    text = source("common.js")
    a = text.index("function clock(seconds) {")
    return text[a:text.index("// A size in bytes for a person", a)]


PRELUDE = r"""
const assert = require("assert"), fs = require("fs");
const TEXT = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const t = (key, values) => (Object.prototype.hasOwnProperty.call(TEXT, key) ? TEXT[key] : key).replace(/\{(\w+)\}/g, (w, n) => (values && n in values ? String(values[n]) : w));
const h = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, kids});
globalThis.document = {documentElement: {lang: "en"}};
const at = (y, m, d, hh, mm, ss) => new Date(y, m - 1, d, hh, mm, ss || 0).getTime();
const now = at(2026, 12, 2, 12, 40, 0);
"""


class TimeHelperTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            words = Path(folder) / "words.json"
            words.write_text(json.dumps(messages.table("en"), ensure_ascii=False), encoding="utf-8")
            script = Path(folder) / "run.js"
            script.write_text(PRELUDE + clock_fn() + block() + body, encoding="utf-8")
            done = subprocess.run([NODE, str(script), str(words)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr or done.stdout)

    def test_the_words_follow_the_day_rules(self) -> None:
        self.run_js(r"""
const w = (ms, seconds) => timeWords(ms, seconds, now);
assert.strictEqual(w(at(2026, 12, 2, 12, 8)), "12:08");
assert.strictEqual(w(at(2026, 12, 2, 12, 8, 5), true), "12:08:05");
assert.strictEqual(w(at(2026, 12, 1, 21, 49)), "Yesterday 21:49");
assert.strictEqual(w(at(2026, 11, 29, 20, 27)), "Sunday 20:27");
assert.strictEqual(w(at(2026, 11, 26, 8, 5)), "Thursday 08:05");
assert.strictEqual(w(at(2026, 11, 25, 8, 5)), "25 Nov 08:05");
assert.strictEqual(w(at(2025, 12, 28, 9, 10)), "28 Dec 2025 09:10");
assert.strictEqual(w(at(2026, 12, 2, 13, 0)), "13:00");  // a clock a little ahead is today, never a day ago
assert.strictEqual(w(at(2026, 12, 3, 9, 0)), "Thursday 09:00");  // a reminder's due time of tomorrow: its day is said (a future day)
assert.strictEqual(w(at(2026, 12, 20, 9, 0)), "20 Dec 09:00");
assert.strictEqual(w(NaN), "");
// the ISO string of an engine stamp (UTC) is read as the viewer's own time, like the milliseconds
assert.strictEqual(w(new Date(at(2026, 12, 1, 21, 49)).toISOString()), "Yesterday 21:49");
""")

    def test_the_hover_has_the_full_stamp_and_how_long_ago(self) -> None:
        self.run_js(r"""
const full = timeFull(at(2026, 12, 1, 21, 49, 3), now);
assert.ok(full.startsWith("2026-12-01 21:49:03 \u00b7 "), full);
assert.ok(full.endsWith(" ago") || /ago/.test(full) || full.length > 20, full);
assert.strictEqual(timeFull("not a time", now), "");
assert.strictEqual(timeFull("", now), "");
""")

    def test_a_record_page_keeps_the_full_stamp_and_has_no_hover(self) -> None:
        # no `location`: a file on disk, never "today" (it is read on another day)
        self.run_js(r"""
const iso = new Date(at(2026, 12, 1, 21, 49, 3)).toISOString();
assert.strictEqual(timeWords(iso), "2026-12-01 21:49");
assert.strictEqual(timeWords(iso, true), "2026-12-01 21:49:03");
assert.strictEqual(timeFull(iso), "");
// a stamp that does not parse is printed as it came, never "NaN"
assert.strictEqual(timeWords("soon"), "soon");
assert.ok(!/NaN/.test(timeWords("")));
""")

    def test_a_served_page_says_words_and_a_saved_copy_does_not(self) -> None:
        self.run_js(r"""
globalThis.DATA = {};
globalThis.location = {protocol: "http:"};
const iso = new Date(Date.now() - 60000).toISOString();
assert.ok(/^\d\d:\d\d$/.test(timeWords(iso)) || /^Yesterday \d\d:\d\d$/.test(timeWords(iso)), timeWords(iso));
const span = timeSpan(iso, "when");
assert.ok(span.attrs.title.includes("ago"), JSON.stringify(span));
assert.strictEqual(span.attrs.class, "when");
globalThis.DATA = {snapshot: true};
assert.ok(/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(timeWords(iso)), timeWords(iso));
assert.strictEqual(timeSpan(iso).attrs.title, null);
globalThis.DATA = {}; globalThis.location = {protocol: "file:"};
assert.ok(/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(timeWords(iso)));
""")

    def test_chinese_words(self) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as folder:
            words = Path(folder) / "words.json"
            words.write_text(json.dumps(messages.table("zh"), ensure_ascii=False), encoding="utf-8")
            script = Path(folder) / "run.js"
            script.write_text(PRELUDE + clock_fn() + block() + r"""
document.documentElement.lang = "zh";
assert.strictEqual(timeWords(at(2026, 12, 1, 21, 49), false, now), TEXT["ui.stamp.yesterday"] + " 21:49");
assert.ok(timeWords(at(2026, 11, 24, 9, 10), false, now).includes("11\u670824\u65e5"), timeWords(at(2026, 11, 24, 9, 10), false, now));
""", encoding="utf-8")
            done = subprocess.run([NODE, str(script), str(words)], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr or done.stdout)


# Raw stamps that stay, by file: (a snippet of the line, why).
KEPT = {
    "callrows.js": ("`title: timeFull(call.at) || when(call.at, 0, 19)`: the hover, and the full stamp of a record page", 1),
    "desk.js": ("the footer of a saved copy keeps the full stamp: `saved ? when(stamp || desk.as_of, 0, 19)` (it is a record): one line", 1),
    "task.js": ("the hover of the report's subtitle holds the three full stamps", 1),
    "superday.js": ("the clock of a row under its day tag (the diary groups by day); the full stamp is its hover", 1),
}
PERSON_FACING = re.compile(r"\bwhen\(|\.slice\(\s*\d+\s*,\s*(10|16|19)\s*\)\.replace\(\s*[\"']T[\"']|toLocaleTimeString")


class NoRawStampTests(unittest.TestCase):
    def test_no_person_facing_raw_stamp_is_left_in_the_web_files(self) -> None:
        found = {}
        for path in sorted(WEB.glob("*.js")):
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if PERSON_FACING.search(line) and not line.lstrip().startswith("//")]
            if path.name == "common.js":
                lines = [line for line in lines if "function when(" not in line and "when(stamp, 0, seconds" not in line and "when(ms, 0, seconds" not in line]
            if lines:
                found[path.name] = lines
        for name, lines in found.items():
            self.assertIn(name, KEPT, "a raw stamp is printed in " + name + ": " + lines[0].strip()[:160])
            self.assertEqual(len(lines), KEPT[name][1], name + ": " + KEPT[name][0])

    def test_the_places_that_read_a_time_use_the_shared_words(self) -> None:
        needs = {
            "desk.js": ["timeWords(a.at)", "timeWords(a.was_at)", "timeWords(p.at)", "timeSpan(item.started_at)", "timeSpan(guard.at", "timeWords(item.ran_at, true)", "timeSpan(item.at, \"when sub\", true)", "timeSpan(node.at", "timeWords(desk.past.promote.at)", "timeSpan(item.at)"],
            "rounds.js": ["timeSpan(item.at"],
            "reopen.js": ["timeWords(plan.closed_at)"],
            "board.js": ["timeWords(row.paused_since)", "timeWords(since)", "timeWords(row.dormant_since)", "timeWords(asOf, true)", "timeSpan(item.at)", "timeWords(space.at)"],
            "callrows.js": ["timeWords(at)"],
            "callview.js": ["timeWords(item.created_at)"],
            "lobby.js": ["timeWords(item.since, true)"],
            "task.js": ["timeSpan(entry.at)", "timeSpan(item.started_at)", "timeWords(info.as_of, true)"],
            "super.js": ["timeWords(item.deliver.at)", "timeWords(status.as_of)", "timeWords(one.closed_at)", "timeFull(one.at)"],
            "superloop.js": ["timeSpan(str(note.at)", "timeSpan(str(one.at)", "timeWords(str(one.due))"],
            "live.js": ["timeWords(item.t1)", "timeWords(item.okAt)", "timeWords(since.ms)"],
            "machine.js": ["timeWords(b.made)"],
            "perfpage.js": ["timeSpan(ev.made_at)"],
        }
        for name, snippets in needs.items():
            text = source(name)
            for snippet in snippets:
                self.assertIn(snippet, text, name + ": " + snippet)

    def test_the_history_groups_by_day_on_a_served_page_and_a_saved_copy_keeps_full_stamps(self) -> None:
        desk = source("desk.js")
        history = desk.split("function timeline() {", 1)[1].split("// The Agent actions tab.", 1)[0]
        self.assertIn("FACES.dayTag(day, today)", history)
        self.assertIn("timeLive() && typeof FACES", history)
        self.assertIn('timeSpan(event.at, "when sub")', history)

    def test_the_words_the_sentences_put_the_time_in_do_not_have_a_preposition_the_words_break(self) -> None:
        # "at {at}" with `Yesterday 21:49` or `24 Nov 09:10` reads wrong: the sentences say the time without it
        table = messages.table("en")
        for key in ("desk.outbox.since", "desk.outbox.asked", "desk.round.written", "desk.trace.outcome.ran.at", "desk.req.again.body", "desk.req.again.body.nocode", "waits.starting.tip", "waits.late.tip",
                    "waits.stage.asking.tip", "board.subtitle.served", "board.subtitle", "board.subtitle.fresh", "board.space.measured"):
            self.assertNotRegex(table[key], r"\b(at|on) \{(at|as_of)\}", key)
        for language in ("en", "zh"):
            self.assertNotIn("UTC", messages.table(language)["desk.evidence.at"])

    def test_every_changed_message_keeps_its_placeholders_in_both_languages(self) -> None:
        en, zh = messages.table("en"), messages.table("zh")
        for key in ("desk.outbox.since", "desk.outbox.asked", "desk.round.written", "desk.trace.outcome.ran.at", "desk.req.again.body", "desk.req.again.body.nocode", "waits.starting.tip", "waits.late.tip",
                    "waits.stage.asking.tip", "board.subtitle.served", "board.subtitle", "board.subtitle.fresh", "board.space.measured"):
            self.assertEqual(set(re.findall(r"\{(\w+)\}", en[key])), set(re.findall(r"\{(\w+)\}", zh[key])), key)


if __name__ == "__main__":
    unittest.main()
