"""The board in numbers over a period (1.9.2, U6): what the work of a day, a week or a month cost, closed tasks included (boardnumbers.py, `/api/numbers`), and the window and the hover card that show it (board.js).
The figures come from the same records the task report reads (`taskinsight`), so each test makes a task the way the board does and writes Copilot's record for its session; nothing is typed in by hand."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - the engine on sys.path
from core import messages, tasks
from modules.task import autorun_spend, boardnumbers, taskinsight, taskhtml
from test_taskboard import BASE, S1, BoardCase, row

WEB = taskhtml.WEB
NODE = shutil.which("node")
NANO = 1_000_000_000


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def prompt_rows(start: datetime, main: float, sub: float = 0.0, model: str = "claude-sonnet-5.5", minutes: float = 10) -> List[Dict[str, Any]]:
    """One prompt of `minutes`: a model call of the main agent that cost `main` credits and, when `sub` is more than 0, a call of a subagent (a row with an agentId) that cost `sub`."""
    seconds = minutes * 60
    found = [row("user.message", start, 0, content="go on", delivery="idle"), row("assistant.turn_start", start, 1), row("assistant.message", start, 20, model=model),
             row("session.usage_record", start, seconds - 1, usage={"model": model, "copilotUsage": {"totalNanoAiu": int(main * NANO)}}, inputTokens=10, outputTokens=5)]
    if sub:
        found.append(row("session.usage_record", start, seconds / 2, "a1", usage={"model": "claude-haiku-5.5", "copilotUsage": {"totalNanoAiu": int(sub * NANO)}}))
    found.append(row("assistant.turn_end", start, seconds))
    return found


class NumbersCase(BoardCase):
    def made(self, name: str = "job", main: float = 3.0, sub: float = 1.0, model: str = "claude-sonnet-5.5") -> str:
        """A task made the way the board does, with the Copilot record of its session: one prompt, at the time the hook logged it."""
        self.new(name)
        start = self.prompt_times()[0]
        self.copilot_record(S1, prompt_rows(start, main, sub, model))
        return f"{BASE}/{name}"

    def window(self, period: str = "today", **options: Any) -> Dict[str, Any]:
        boardnumbers._kept.clear()
        boardnumbers._scanned.clear()
        return boardnumbers.window(self.root, period, **options)


class PeriodTests(unittest.TestCase):
    def test_the_three_periods_and_their_first_and_last_day(self) -> None:
        now = datetime(2026, 12, 3, 9, 30)
        self.assertEqual(boardnumbers.bounds("today", now), ("2026-12-03", "2026-12-03"))
        self.assertEqual(boardnumbers.bounds("week", now), ("2026-11-27", "2026-12-03"))  # today and the six days before
        self.assertEqual(boardnumbers.bounds("month", now), ("2026-12-01", "2026-12-03"))
        self.assertIsNone(boardnumbers.bounds("year", now))
        self.assertEqual(boardnumbers.window(Path("/nowhere"), "year"), {"ok": False, "why": "period"})
        self.assertEqual(boardnumbers.window(Path("/nowhere"), None), {"ok": False, "why": "period"})

    def test_a_wait_is_cut_at_midnight_and_counts_on_each_day_it_ran(self) -> None:
        start = datetime(2026, 12, 1, 22, 0).timestamp()
        days = boardnumbers.wait_days(start, 2 * 3600 + 86400 + 3600)  # 22:00 on Dec 1 to 01:00 on Dec 3
        self.assertEqual({day: round(seconds) for day, seconds in days.items()}, {"2026-12-01": 7200, "2026-12-02": 86400, "2026-12-03": 3600})
        self.assertEqual(boardnumbers.wait_days(start, 0), {})
        self.assertEqual(boardnumbers.wait_days(start, -5), {})
        self.assertLessEqual(len(boardnumbers.wait_days(start, 10 ** 9)), 401)  # a wait over 400 days is cut to 400


class FiguresTests(NumbersCase):
    def test_credits_agent_time_subagents_and_the_top_come_from_the_records_of_the_task(self) -> None:
        self.made("job", 3.0, 1.0)
        found = self.window("today")
        self.assertEqual((found["ok"], found["tasks"], found["delivered"]), (True, 1, 0))
        self.assertEqual(found["credits"], 4.0)  # the report's number: the main agent's calls and the subagent's
        self.assertEqual(found["split"], {"tasks": 3.0, "super": 0.0, "subagents": 1.0})
        self.assertEqual(found["agent_s"], 600.0)
        self.assertEqual(found["top"], [{"task": "job", "name": "job", "model": "claude-sonnet-5.5", "credits": 4.0}])
        report = taskinsight.of_task(self.root, f"{BASE}/job")
        self.assertEqual(found["credits"], report["totals"]["aiu"])  # the window and the report say the same

    def test_credits_no_prompt_recorded_are_not_known_never_0(self) -> None:
        """W5-03: prompts ran today and Copilot recorded no Credits for any (an API key gives none): the window's today says the dash, as the card's Credits line under it."""
        self.new("free")
        start = self.prompt_times()[0]
        self.copilot_record(S1, [item for item in prompt_rows(start, 3.0) if item["type"] != "session.usage_record"])
        report = taskinsight.of_task(self.root, f"{BASE}/free")
        self.assertIsNone(report["totals"]["aiu"])  # the task report: not known
        found = self.window("today")
        self.assertEqual((found["tasks"], found["credits"], found["split"]["tasks"]), (1, None, None))  # the same rule: not known, never 0
        self.assertEqual(self.window("today", now=datetime.now() + timedelta(days=1))["credits"], 0)  # no prompt in the period: nothing was spent

    def test_a_closed_task_counts_and_is_delivered(self) -> None:
        self.made("job")
        self.cli_json("task", "close", "--task", "job")
        found = self.window("today")
        self.assertEqual((found["tasks"], found["delivered"], found["credits"]), (1, 1, 4.0))

    def test_a_task_with_no_prompt_in_the_period_is_not_in_it_and_a_later_day_does_not_see_todays_prompt(self) -> None:
        self.made("job")
        tomorrow = datetime.now() + timedelta(days=1)
        self.assertEqual(self.window("today", now=tomorrow)["tasks"], 0)
        self.assertEqual(self.window("today", now=tomorrow)["credits"], 0)
        self.assertEqual(self.window("week", now=tomorrow)["credits"], 4.0)  # still in the week
        self.assertEqual(self.window("week", now=datetime.now() + timedelta(days=7))["tasks"], 0)  # and gone from the week after

    def test_the_wait_after_a_prompt_counts_on_the_days_it_ran_and_a_wait_alone_is_no_activity(self) -> None:
        self.made("job", 1.0, 0.0)
        start = (datetime.now() - timedelta(days=1)).replace(hour=22, minute=0, second=0, microsecond=0)
        report = taskinsight.of_task(self.root, f"{BASE}/job")
        report["prompts"] = [dict(report["prompts"][0], at=taskinsight.utc_text(start.timestamp()), active_s=600.0, waited_after_s=2 * 3600 + 3600.0, aiu=1.0)]  # one prompt last evening, answered 3 hours later: 1 hour of it fell on today
        boardnumbers._kept.clear()
        with mock.patch.object(taskinsight, "build", return_value=report):
            today, week = boardnumbers.window(self.root, "today"), boardnumbers.window(self.root, "week")
        self.assertEqual((today["tasks"], today["credits"]), (0, 0))  # the prompt began yesterday: no activity today, though the wait ran into it
        self.assertAlmostEqual(week["waited_s"], 3 * 3600, delta=2)
        self.assertEqual((week["tasks"], week["credits"]), (1, 1.0))
        with mock.patch.object(taskinsight, "build", return_value=report):
            boardnumbers._kept.clear()
            found = boardnumbers.figures_of(self.root, f"{BASE}/job", tasks.read(self.root, f"{BASE}/job"))
        days = sorted(found["days"])
        self.assertEqual(len(days), 2)  # the evening and the next morning
        self.assertEqual([found["days"][day]["n"] for day in days], [1, 0])  # only the day the prompt began has a prompt
        self.assertAlmostEqual(sum(found["days"][day]["waited_s"] for day in days), 3 * 3600, delta=2)  # the wait begins when the prompt ends and is as long as the report says

    def test_a_second_look_reads_nothing_again_and_a_task_that_moved_is_worked_out_again(self) -> None:
        self.made("job")
        boardnumbers._kept.clear()
        boardnumbers._scanned.clear()
        with mock.patch.object(taskinsight, "build", wraps=taskinsight.build) as built:
            first = boardnumbers.window(self.root, "today")
            second = boardnumbers.window(self.root, "week")
            self.assertEqual(built.call_count, 1)  # one build serves every period
            self.assertEqual(first["credits"], second["credits"])
            self.copilot_record(S1, prompt_rows(self.prompt_times()[0], 5.0, 0.0))  # the record grew: another size
            self.assertEqual(boardnumbers.window(self.root, "today")["credits"], 5.0)
            self.assertEqual(built.call_count, 2)

    def test_a_task_that_cannot_be_read_is_left_out_and_counted(self) -> None:
        self.made("job")
        with mock.patch.object(taskinsight, "build", side_effect=RuntimeError("broken record")):
            found = self.window("today")
        self.assertEqual((found["ok"], found["tasks"], found["credits"], found["skipped"]), (True, 0, 0, 1))  # never an error, and never a wrong 0 that says nothing

    def test_a_task_nobody_touched_is_not_even_looked_at(self) -> None:
        self.made("job")
        self.cli_json("task", "close", "--task", "job")
        data = self.data("job")
        data["updated_at"] = (datetime.now() - timedelta(days=40)).isoformat()
        data["events"] = [dict(event, at=data["updated_at"]) for event in data.get("events") or []]
        (self.root / BASE / "job" / ".task" / "task.json").write_text(json.dumps(data), encoding="utf-8")
        boardnumbers._kept.clear()
        with mock.patch.object(taskinsight, "build") as built:
            self.assertEqual(boardnumbers.window(self.root, "today")["tasks"], 0)
        built.assert_not_called()  # a closed task whose record is older than the period costs a read of its record only


class SuperAndSubagentTests(NumbersCase):
    def test_the_super_agents_own_spend_is_a_row_and_a_share_of_the_bar(self) -> None:
        self.made("job", 3.0, 0.0)

        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        old = (datetime.now() - timedelta(days=40)).strftime("%Y-%m-%d")

        class Brain:
            def history(self) -> Dict[str, Any]:  # the days that ended: never today
                return {"days": [{"day": yesterday, "spent": 2.5}, {"day": old, "spent": 7}]}

            def load(self) -> Dict[str, Any]:
                return {"day": datetime.now().strftime("%Y-%m-%d")}

            def spent(self, rec: Dict[str, Any]) -> float:
                return 0.8

        found = self.window("today", brain=Brain())
        self.assertEqual(found["split"]["super"], 0.8)
        self.assertEqual(found["credits"], 3.8)
        self.assertEqual(found["tasks"], 1)  # the Super agent is not a task
        self.assertEqual([(item.get("super", False), item["credits"]) for item in found["top"]], [(False, 3.0), (True, 0.8)])
        week = self.window("week", brain=Brain())
        self.assertEqual(week["split"]["super"], 3.3)  # today's record and yesterday's day; the day 40 days ago is in no week
        self.assertEqual(self.window("month", brain=mock.Mock(history=mock.Mock(side_effect=RuntimeError("x")), load=mock.Mock(side_effect=RuntimeError("x"))))["split"]["super"], 0.0)  # a helper: nothing readable counts as 0

    def test_subagent_credits_are_read_by_the_day_of_their_rows_and_only_the_new_bytes_after_the_first_look(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            stamp = "2026-12-02T09:00:00.000Z"
            local_day = datetime.fromisoformat("2026-12-02T09:00:00+00:00").astimezone().strftime("%Y-%m-%d")
            line = {"type": "session.usage_record", "timestamp": stamp, "agentId": "a1", "data": {"usage": {"copilotUsage": {"totalNanoAiu": 2 * NANO}}}}
            main = dict(line, agentId=None)
            main.pop("agentId")
            path.write_text(json.dumps(line) + "\n" + json.dumps(main) + "\n", encoding="utf-8")
            boardnumbers._scanned.clear()
            self.assertEqual(boardnumbers.subagent_days(path), {local_day: 2.0})  # the main agent's row is not a subagent's
            with mock.patch.object(autorun_spend, "lines_of", wraps=autorun_spend.lines_of) as read:
                self.assertEqual(boardnumbers.subagent_days(path), {local_day: 2.0})
                read.assert_not_called()  # the file did not change
                with path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(line) + "\n")
                self.assertEqual(boardnumbers.subagent_days(path), {local_day: 4.0})
                self.assertGreater(read.call_args[0][1], 0)  # from where it ended before
            path.write_text("", encoding="utf-8")  # a shorter file is a new one
            self.assertEqual(boardnumbers.subagent_days(path), {})
            self.assertEqual(boardnumbers.subagent_days(Path(folder) / "none.jsonl"), {})

    def test_the_server_answers_the_paired_browser_only(self) -> None:
        text = (support.REPO / ".harness" / "engine" / "modules" / "task" / "boardserve.py").read_text(encoding="utf-8")
        block = text.split('if path == "/api/numbers":')[1].split('if path == "/api/super/pulse"')[0]
        self.assertIn("board.paired(self.token())", block)
        self.assertIn("boardnumbers.window(board.root, data.get(\"period\"), board.brain)", block)
        self.assertIn('"/api/numbers"', text.split("READ_ONLY = frozenset((")[1].split("))")[0])  # it changes nothing: no rebuild of every task after it
        self.assertIn('"/api/numbers"', text.split("KNOWN_POST = frozenset((")[1].split("))")[0])


class WindowWordsTests(unittest.TestCase):
    def test_every_word_the_window_names_is_in_both_languages(self) -> None:
        used = {key for key in re.findall(r'"(br\.num\.[a-z0-9.]+)"', source("board.js")) if not key.endswith(".")}  # a key that ends with a dot is a prefix: the line below lists what is built from it
        used |= {f"br.num.p.{key}" for key in ("today", "week", "month", "open")} | {f"br.num.top.{key}" for key in ("today", "week", "month")} | {f"br.num.top.none.{key}" for key in ("today", "week", "month")}
        self.assertGreater(len(used), 20)
        for language in ("en", "zh"):
            table = messages.table(language)
            for key in used:
                self.assertIn(key, table, key)

    def test_the_page_carries_the_words_it_asks_for(self) -> None:
        self.assertTrue(any(prefix == "br." for prefix in taskhtml.TEXT_PREFIXES))
        for key in ("br.num.today", "br.num.more", "br.numbers.rounds.all", "br.numbers.rounds.current"):
            self.assertTrue(key.startswith(taskhtml.TEXT_PREFIXES), key)

    def test_the_chart_icon_stays_an_icon_that_opens_the_window(self) -> None:
        page = source("board.js")
        self.assertIn('const numbersMark = h("span", {class: "lt-stat", tabindex: "0", role: "button", "aria-label": t("br.numbers")}, uiIcon("chart", 16));', page)  # where it was, no number beside it, no frame
        self.assertIn('numbersMark.addEventListener("click"', page)
        self.assertIn('event.key === "Enter" || event.key === " "', page.split("numbersMark.addEventListener(\"keydown\"")[1][:200])
        self.assertIn("cursor:pointer", source("list.css").split(".lt-stat{")[1].split("}")[0])
        self.assertIn('SERVE.call("/api/numbers"', page)
        self.assertEqual(sorted(set(re.findall(r'SERVE\.call\("(/api/numbers)"', page))), ["/api/numbers"])

    def test_the_window_has_no_colour_value_outside_the_split_bar_and_no_chinese(self) -> None:
        css = source("list.css").split("1.9.2 (U6)")[1]
        self.assertIsNone(re.search("[一-鿿]", css))
        self.assertIsNone(re.search(r"rgba?\(", css))


@unittest.skipUnless(NODE, "node is not installed")
class WindowDrawingTests(unittest.TestCase):
    """board.js is a whole page; the card and the window are checked in node by cutting out the code between two marks and running it with a small fake DOM."""

    PRELUDE = r"""
const assert = require("assert"), fs = require("fs");
const TEXT = JSON.parse(fs.readFileSync(process.argv[2], "utf8")), CODE = fs.readFileSync(process.argv[3], "utf8");
class El { constructor(tag, attrs) { this.tag = tag; this.attrs = attrs || {}; this.children = []; this.listeners = {}; this.hidden = false; this.className = this.attrs.class || ""; this.href = this.attrs.href; }
  get title() { return this.attrs.title || ""; }
  get isConnected() { return true; }
  append(...kids) { for (const kid of kids.flat(Infinity)) if (kid !== null && kid !== undefined && kid !== false) this.children.push(typeof kid === "object" ? kid : String(kid)); }
  replaceChildren(...kids) { this.children = []; this.append(...kids); }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { for (const fn of this.listeners.click || []) fn({preventDefault() {}}); }
  key(key) { for (const fn of this.listeners.keydown || []) fn({key, preventDefault() {}}); }
  get textContent() { return this.children.map((k) => (typeof k === "string" ? k : k.textContent)).join(""); }
  set textContent(v) { this.children = [String(v)]; }
  all(test, out) { out = out || []; if (test(this)) out.push(this); for (const kid of this.children) if (typeof kid === "object") kid.all(test, out); return out; }
  byClass(c) { return this.all((el) => el.className.split(" ").includes(c)); } }
const h = (tag, attrs, ...kids) => { const el = new El(tag, attrs); el.append(...kids); return el; };
const t = (key, values) => (Object.prototype.hasOwnProperty.call(TEXT, key) ? TEXT[key] : key).replace(/\{(\w+)\}/g, (w, n) => (values && n in values ? String(values[n]) : w));
const amount = (v) => (v === null || v === undefined ? "\u2013" : Math.abs(v - Math.round(v)) < 0.05 ? String(Math.round(v)) : v.toFixed(1));
const clock = (s) => Math.round(s / 60) + " min";
const uiIcon = (name) => h("svg", {class: "ico " + name});
const cardHead = (text) => h("div", null, h("b", null, text)), mute = (text) => h("div", {class: "mute"}, text);
const calls = [], boxes = [];
const settle = () => new Promise((r) => setImmediate(r));
const SERVE = {call: (path, body) => new Promise((ok, no) => calls.push({path, body, ok, no})), dialog: (children) => { const box = {node: h("div", null, ...children), close() { box.closed = true; }}; boxes.push(box); return box; }};
const HOVER = {close() {}};
const totals = () => ({open: 2, need: 1, longest: 90, work: 600, credits: 5});
const numbersMark = h("span", {class: "lt-stat"});
const tipped = (node, build) => { node._tip = build; return node; };
const opened = [], TASKWIN = {open: (name) => opened.push(name)};
function boot(acct, sums) {
  const make = new Function("h", "t", "amount", "clock", "uiIcon", "cardHead", "mute", "SERVE", "HOVER", "totals", "tipped", "numbersMark", "current", "TASKWIN", "ACCT", "location", CODE + "\nreturn {numbersCard, numbersWindow};");
  return make(h, t, amount, clock, uiIcon, cardHead, mute, SERVE, HOVER, sums ? () => sums : totals, tipped, numbersMark, false, TASKWIN, acct, {assign() {}});
}
const FOUND = {ok: true, period: "today", credits: 12.4, agent_s: 4320, waited_s: 2280, tasks: 4, delivered: 2, split: {tasks: 9.1, super: 0.8, subagents: 2.5}, more: 3, skipped: 0,
  top: [{task: "orders-dup-ids", name: "orders-dup-ids", model: "claude-sonnet-5.5", credits: 7.2}, {task: "", name: "", super: true, model: "claude-haiku-5.5", credits: 0.8}]};
"""

    def run_js(self, body: str) -> None:
        page = source("board.js")
        code = page[page.index("  let todayKept = null;"):page.index("  function filterItems() {")]
        common = source("common.js")
        code = common[common.index("function modelLabel("):common.index("const plainWords")] + "\n" + code  # 1.9.5 (U-f): models are named by common.js
        with tempfile.TemporaryDirectory() as folder:
            words, snippet, file = Path(folder) / "words.json", Path(folder) / "code.js", Path(folder) / "check.js"
            words.write_text(json.dumps(messages.table("en")), encoding="utf-8")
            snippet.write_text(code, encoding="utf-8")
            file.write_text(self.PRELUDE + "\n(async () => {\n" + body + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(words), str(snippet)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_the_card_has_what_today_cost_first_then_the_five_lines_marked_as_open_tasks_only(self) -> None:
        self.run_js(r"""
const {numbersCard} = boot();
const card = numbersCard();
assert.deepStrictEqual(calls.map((c) => [c.path, c.body]), [["/api/numbers", {period: "today"}]]);  // asked when the card is built, for today only
assert.strictEqual(card.byClass("nw-today")[0].textContent, "Today: credits \u2026");  // the number comes when the answer does
calls[0].ok({ok: true, credits: 12.4});
await settle();
assert.strictEqual(card.byClass("nw-today")[0].textContent, "Today: credits 12.4");  // the card holds this node: it shows the number as it arrives
const lines = card.byClass("mn").map((n) => n.textContent);
assert.deepStrictEqual(lines, ["Today: credits 12.4", "Open2", "Wait for you1", "Longest wait2 min", "Agents worked10 min", "Credits5"]);  // the first line is the new one; the five after it are the old ones
assert.ok(card.textContent.includes("These five: all rounds of every open task."));
assert.ok(card.textContent.includes("Click for more: today, 7 days, this month."));
numbersCard();
assert.strictEqual(calls.length, 1);  // a number a minute old is not asked for again
assert.strictEqual(numbersCard().byClass("nw-today")[0].textContent, "Today: credits 12.4");
""")

    def test_credits_not_known_are_the_dash_on_both_lines_of_the_card_and_in_the_window(self) -> None:
        """W5-03: "Today: credits 0" over "Credits –" in one hover. Not known is the dash on every line; the window's Credits too."""
        self.run_js(r"""
const {numbersCard, numbersWindow} = boot(undefined, {open: 2, need: 1, longest: 90, work: 600, credits: null});
const card = numbersCard();
calls[0].ok({ok: true, credits: null});
await settle();
const lines = card.byClass("mn").map((n) => n.textContent);
assert.strictEqual(lines[0], "Today: credits \u2013");
assert.strictEqual(lines[lines.length - 1], "Credits\u2013");
numbersWindow("today");
calls[1].ok(Object.assign({}, FOUND, {credits: null, split: {tasks: null, super: 0, subagents: 0}, top: []}));
await settle();
assert.strictEqual(boxes[0].node.byClass("nw-kpi")[0].textContent, "\u2013Credits");
assert.strictEqual(boxes[0].node.byClass("nw-split")[0].children.length, 0);
""")

    def test_the_window_draws_each_period_from_one_call_and_ignores_an_answer_that_came_late(self) -> None:
        self.run_js(r"""
const {numbersWindow} = boot();
numbersWindow("today");
assert.strictEqual(boxes.length, 1);
const node = boxes[0].node;
assert.deepStrictEqual(calls.map((c) => c.body), [{period: "today"}]);
assert.ok(node.textContent.includes("Reading the numbers"));
calls[0].ok(FOUND);
await settle();
const kpis = node.byClass("nw-kpi");
assert.deepStrictEqual(kpis.map((k) => k.textContent), ["12.4Credits", "72 minAgent time", "38 minWaited for you", "4Tasks"]);
assert.ok(kpis[3].title.includes("Delivered: 2"));  // tasks with any activity, closed ones too: how many were delivered is on hover
const bar = node.byClass("nw-split")[0];
assert.deepStrictEqual(bar.children.map((i) => i.title), ["Tasks: 9.1 credits", "Super agent: 0.8 credits", "Subagents: 2.5 credits"]);
assert.ok(node.byClass("nw-legend")[0].textContent.includes("Tasks 9.1") && node.textContent.includes("Most credits today"));
const rows = node.byClass("nw-row");
assert.deepStrictEqual(rows.map((r) => r.textContent), ["orders-dup-ids" + "Sonnet 5.5" + "7.2", "(Super agent)" + "Haiku 5.5" + "0.8"]);  // up to five, the model beside each, written as people read it (1.9.2, U6), the Super agent one of them
assert.strictEqual(rows[0].byClass("nw-tn")[0].href, "/task/orders-dup-ids");
rows[0].byClass("nw-tn")[0].click();
assert.deepStrictEqual(opened, ["orders-dup-ids"]);  // a name opens its task in the window
assert.ok(boxes[0].closed);
assert.ok(node.textContent.includes("3 more tasks are not listed"));
// the period changes: a new call; an older answer that comes later is dropped
const seg = node.byClass("nw-seg")[0];
const button = (word) => seg.all((n) => n.tag === "button" && n.textContent === word)[0];
assert.deepStrictEqual(seg.all((n) => n.tag === "button").map((b) => b.textContent), ["Today", "7 days", "This month", "Open tasks"]);
button("7 days").click();
button("This month").click();
assert.deepStrictEqual(calls.slice(1).map((c) => c.body), [{period: "week"}, {period: "month"}]);
calls[2].ok(Object.assign({}, FOUND, {period: "month", credits: 411}));
await settle();
calls[1].ok(Object.assign({}, FOUND, {period: "week", credits: 96.8}));  // the week answer came after the month's: it is not drawn
await settle();
assert.ok(node.textContent.includes("411") && !node.textContent.includes("96.8"));
assert.ok(node.textContent.includes("Most credits this month"));
button("Open tasks").click();
assert.strictEqual(calls.length, 3);  // the open tasks are the card's numbers: no call
assert.ok(node.byClass("nw-kpi").map((k) => k.textContent).includes("2Open") && node.textContent.includes("These five: all rounds of every open task."));
""")

    def test_an_empty_period_says_nothing_was_spent_and_an_error_says_it_could_not_read(self) -> None:
        self.run_js(r"""
const {numbersWindow} = boot();
numbersWindow("week");
calls[0].ok({ok: true, period: "week", credits: 0, agent_s: 0, waited_s: 0, tasks: 0, delivered: 0, split: {tasks: 0, super: 0, subagents: 0}, top: [], more: 0, skipped: 2});
await settle();
const node = boxes[0].node;
assert.ok(node.textContent.includes("Nothing spent in 7 days.") && node.textContent.includes("2 task(s) could not be read and are left out."));
assert.deepStrictEqual(node.byClass("nw-kpi").map((k) => k.textContent), ["0Credits", "0Agent time", "0Waited for you", "0Tasks"]);
assert.strictEqual(node.byClass("nw-split")[0].children.length, 0);  // no share to draw
numbersWindow("month");
calls[1].no(new Error("down"));
await settle();
assert.ok(boxes[1].node.textContent.includes("The numbers could not be read."));
numbersWindow("today");
calls[2].ok({ok: false, why: "period"});
await settle();
assert.ok(boxes[2].node.textContent.includes("The numbers could not be read."));
""")

    def test_the_account_line_is_the_avatar_menus_own(self) -> None:
        self.run_js(r"""
const account = {state: "ok", account: {credits: {used: 412, total: 1500, left: 1088, over: 0, unlimited: false}, resets: "2026-12-31"}};
const ACCT = {get: () => Promise.resolve(account), line: (a) => ["412 / 1,500 used"], bar: () => h("div", {class: "acct-bar"})};
const {numbersWindow} = boot(ACCT);
numbersWindow("today");
calls[0].ok(FOUND);
await settle(); await settle();
const node = boxes[0].node, line = node.byClass("nw-acct")[0];
assert.ok(!line.hidden && line.textContent.includes("Account this month") && line.textContent.includes("412 / 1,500 used"));
assert.ok(line.title.includes("every use of the account"));
""")


if __name__ == "__main__":
    unittest.main()
