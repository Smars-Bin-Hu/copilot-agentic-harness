"""H2 and H3 of the Super chat (2026-12-11): one live card per task, and the button that brings the waiting cards down.

The notes are made by the real code (`supernotes.Notes`, the topic the board sends) and handed to the page's own pure parts (`SUPER.planNotes`, `pushedUp`, `cleanable`, `holdNews`), which run in node:
which card carries a reply, where a card stands, its grey old place, a card the person works in that does not jump, the bring-down count and order, what Clean up counts and takes, and that a
reload draws the same page. The drawing itself is read from the page text (it needs the whole page)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401 - puts the engine on the path
from support import HarnessTestCase

from modules.task import superhome, superjournal, supernotes, superroute

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
NODE = shutil.which("node")
DAY = "2026-12-11"
T0 = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)


def source(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def tables() -> list:
    return [json.loads((CORE / f"messages.{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "zh")]


def stamp(moment: datetime) -> str:
    return supernotes.stamp(moment)


def stopped(task: str, since: datetime, said: str = "Re-ran it. Which fix should I write up?") -> Dict[str, Any]:
    at = stamp(since)
    return {"id": f"{task}|stopped|{at}", "task": task, "why": "stopped", "since": at, "title": "Waits for you", "detail": "", "said": said}


def view(*items: Dict[str, Any], tasks: Any = None, working: Any = ()) -> Dict[str, Any]:
    names = sorted({one["task"] for one in items} | set(working)) if tasks is None else tasks
    return {"items": list(items), "mates": [{"task": name, "state": "work" if name in working else "you"} for name in names]}


def run_page(body: str, data: Any) -> str:
    """Runs `body` in node with `M` = the page's SUPER (its pure parts) and `D` = `data` (made by the real server code)."""
    script = r"""
const fs = require("fs"), assert = require("assert");
const code = fs.readFileSync(process.argv[2], "utf8");
const D = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const stub = {matchMedia: null, addEventListener() {}};
const doc = {documentElement: {classList: {contains: () => false}}, addEventListener() {}};
const M = new Function("window", "document", "t", "clock", "amount", "h", code + "\nreturn SUPER;")(stub, doc, (k) => k, (s) => s + "s", (v) => String(v), () => null);
const ms = (text) => Date.parse(text);
const entry = (item, done) => ({item, noteId: "", done: Boolean(done)});
// a card that folded: it had taken its note while it waited (`planNotes` pairs only a live card)
const folded = (item) => { const e = entry(item, true), n = (D.notes || []).find((x) => x.task === item.task && x.kind !== "answered" && Math.abs(ms(x.at) - ms(item.since)) < 1000); if (n) e.noteId = n.id; return e; };
const shown = (rows) => rows.filter((r) => !(rows.dropped && rows.dropped.has(r)) && !r.hide).map((r) => [r.task, r.live ? "card" : r.moved ? "moved" : "grey", r.at]);
""" + body
    with tempfile.TemporaryDirectory() as folder:
        file, given = Path(folder) / "check.js", Path(folder) / "data.json"
        file.write_text(script, encoding="utf-8")
        given.write_text(json.dumps(data), encoding="utf-8")
        done = subprocess.run([NODE, str(file), str(WEB / "super.js"), str(given)], capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise AssertionError(done.stderr + done.stdout)
    return done.stdout


class NotesCase(HarnessTestCase):
    """A board's notes on a clock the test moves: `at(minutes)` sets the time; `update(view)` is one look at the queue, `topic(view)` what the board sends."""

    def setUp(self) -> None:
        super().setUp()
        self.clock = T0
        for patch in (mock.patch.object(superhome, "local_day", lambda moment=None: DAY), mock.patch.object(superhome, "now", lambda: self.clock)):
            patch.start()
            self.addCleanup(patch.stop)
        self.notes = supernotes.Notes(self.root, threaded=False, local_day=lambda: DAY)

    def at(self, minutes: float) -> datetime:
        self.clock = T0 + timedelta(minutes=minutes)
        return self.clock

    def send(self, task: str, minutes: float) -> None:
        """The super agent sent words to the task (the `did` line `superrun` writes when the send went out)."""
        self.assertTrue(superjournal.append(self.root, "did", moment=self.at(minutes), state="done", by="super", task=task, act="send", cid=f"super:{task}:{minutes}"))

    def look(self, shown: Dict[str, Any]) -> List[Dict[str, Any]]:
        self.notes.update(shown)
        return self.notes.topic(shown)["items"]


class ServerTests(NotesCase):
    def test_the_answer_names_the_wait_it_is_and_keeps_the_time_of_the_send(self) -> None:
        self.at(0)
        self.look(view(stopped("orders-late-rca", self.at(0))))
        self.send("orders-late-rca", 1)
        self.look(view(working=["orders-late-rca"]))
        reply = stopped("orders-late-rca", self.at(5))
        topic = self.look(view(reply))
        answered = [one for one in topic if one["kind"] == "answered"]
        self.assertEqual(len(answered), 1)
        self.assertEqual((answered[0]["answers"], answered[0]["since"], answered[0]["handled"]), (reply["id"], stamp(T0 + timedelta(minutes=1)), False))
        self.assertEqual([one["kind"] for one in topic if one["task"] == "orders-late-rca"], ["wait", "answered"])  # the first wait (handled now) and the reply; the reply's wait has no note of its own (`_covered`)

    def test_a_later_wait_of_the_task_is_not_that_reply_so_the_reply_is_handled_and_clean_takes_it(self) -> None:  # verified first: before H2 the answer stayed open (Clean up took 0)
        self.send("t", 0)
        first = self.look(view(stopped("t", self.at(2))))
        self.assertFalse(first[0]["handled"])
        later = view(stopped("t", self.at(30)))  # the person replied on the card; the task stopped again
        topic = self.look(later)
        self.assertEqual([(one["kind"], one["handled"], "answers" in one) for one in topic], [("answered", True, False)])
        self.assertEqual(self.notes.clean(later), 1)
        self.assertEqual(self.notes.topic(later)["items"], [])

    def test_the_reply_window_is_the_slack_after_the_note_and_a_time_that_cannot_be_read_is_no_reply(self) -> None:
        note = {"task": "t", "since": stamp(T0), "at": stamp(T0 + timedelta(minutes=2))}
        near = supernotes.stopped_waits([stopped("t", T0 + timedelta(minutes=2, seconds=supernotes.REPLY_SLACK))])
        far = supernotes.stopped_waits([stopped("t", T0 + timedelta(minutes=2, seconds=supernotes.REPLY_SLACK + 1))])
        before = supernotes.stopped_waits([stopped("t", T0 - timedelta(seconds=1))])
        self.assertTrue(supernotes.answers_of(note, near))
        self.assertEqual((supernotes.answers_of(note, far), supernotes.answers_of(note, before)), ("", ""))
        bad = supernotes.stopped_waits([{"task": "t", "why": "stopped", "id": "t|stopped|x", "since": "not a time"}, {"task": "t", "why": "stopped", "since": stamp(T0)}, "s", None])
        self.assertEqual(bad, {})  # each bad item is left out; nothing raises
        self.assertEqual(supernotes.answers_of({"task": "t", "since": "?", "at": "?"}, near), "")


@unittest.skipUnless(NODE, "node is not installed")
class OneCardTests(NotesCase):
    def reply_day(self) -> Dict[str, Any]:
        """orders-late-rca waits (a note), Super sends, it works, it replies (its wait has no note; the `answered` note answers it). stock-sync waits since before."""
        self.look(view(stopped("stock-sync", self.at(0), "Run all 3 regions?")))
        self.look(view(stopped("stock-sync", T0, "Run all 3 regions?"), stopped("orders-late-rca", self.at(1), "The RCA draft is in REF/rca.md.")))
        self.send("orders-late-rca", 3)
        self.look(view(stopped("stock-sync", T0, "Run all 3 regions?"), working=["orders-late-rca"]))
        reply = stopped("orders-late-rca", self.at(9), "x" * 1300)
        shown = view(stopped("stock-sync", T0, "Run all 3 regions?"), reply)
        return {"notes": self.look(shown), "items": shown["items"], "old": stopped("orders-late-rca", T0 + timedelta(minutes=1), "The RCA draft is in REF/rca.md."), "clean": None}

    def test_the_reply_is_on_the_tasks_one_card_at_the_reply_and_its_old_place_is_a_grey_moved_line(self) -> None:
        out = run_page(r"""
const [stock, reply] = D.items, old = folded(D.old), now = entry(reply), other = entry(stock);
const rows = M.planNotes(D.notes, [other, old, now], new Map(), ms("2026-12-11T09:30:00Z"));
assert.deepStrictEqual(shown(rows).map((r) => r.slice(0, 2)), [["stock-sync", "card"], ["orders-late-rca", "moved"], ["orders-late-rca", "card"]]);
const card = rows.find((r) => r.live && r.task === "orders-late-rca");
assert.strictEqual(card.reply.kind, "answered");                       // the reply is on the card
assert.ok(!rows.some((r) => r.note && r.note.kind === "answered"));    // and is no row of its own (no "Answered" line)
assert.strictEqual(card.at, ms(card.reply.at));                        // the card stands at the reply
assert.strictEqual(now.replyId, card.reply.id);                        // the page keeps the pairing
now.done = true;                                                       // the wait goes (the person answered): the reply stays on its folded card
const after = M.planNotes(D.notes.map((n) => Object.assign({}, n, {answers: ""})), [other, old, now], new Map(), 0);
assert.ok(!after.some((r) => r.note && r.note.kind === "answered"));
console.log("ok");
""", self.reply_day())
        self.assertIn("ok", out)

    def test_a_task_that_only_works_on_moves_nothing_and_its_line_is_handled_not_moved(self) -> None:
        self.look(view(stopped("a", self.at(0))))
        quiet = view(working=["a"])
        data = {"notes": self.look(quiet), "old": stopped("a", T0)}
        out = run_page(r"""
const rows = M.planNotes(D.notes, [folded(D.old)], new Map(), 0);
assert.deepStrictEqual(shown(rows).map((r) => r.slice(0, 2)), [["a", "grey"]]);
const state = {held: new Map(), place: new Map([["a", {key: rows[0].key, at: rows[0].at}]]), next: new Map()};
M.holdNews(rows, state, () => true, () => {}, 0);
assert.strictEqual(state.held.size, 0);   // nothing stands still: there is no news
console.log("ok");
""", data)
        self.assertIn("ok", out)

    def test_a_card_the_person_works_in_does_not_jump_and_moves_on_the_press_with_what_was_typed(self) -> None:
        out = run_page(r"""
const [stock, reply] = D.items, old = folded(D.old), now = entry(reply), other = entry(stock);
// before the news: the old card was live, at its place
const before = M.planNotes(D.notes.filter((n) => n.kind !== "answered"), [other, entry(D.old)], new Map(), 0);
const oldRow = before.find((r) => r.task === "orders-late-rca");
const state = {held: new Map(), place: new Map([["orders-late-rca", {key: oldRow.key, at: oldRow.at}]]), next: new Map()};
// `fold` saw the person in the card when its next one came
state.next.set("orders-late-rca", {at: oldRow.at, key: oldRow.key, ms: 1000});
let carried = "";
const rows = M.holdNews(M.planNotes(D.notes, [other, old, now], new Map(), 0), state, () => true, (task, e) => { carried = task + ":" + e.item.id; }, 2000);
const card = rows.find((r) => r.live && r.task === "orders-late-rca");
assert.strictEqual(card.at, oldRow.at);                          // it stands where the person works
assert.ok(card.held && state.held.has("orders-late-rca"));       // with the news mark and the line at the foot
assert.ok(rows.find((r) => r.key === oldRow.key).hide);          // its old row is not drawn twice
assert.strictEqual(carried, "orders-late-rca:" + now.item.id);    // what was typed goes to the card
// the next drawing keeps it there; "Move here" drops the hold and forgets the place: the card goes to the reply
const again = M.holdNews(M.planNotes(D.notes, [other, old, now], new Map(), 0), state, () => true, () => {}, 3000);
assert.strictEqual(again.find((r) => r.live && r.task === "orders-late-rca").at, oldRow.at);
state.held.delete("orders-late-rca"); state.place.delete("orders-late-rca");
const moved = M.holdNews(M.planNotes(D.notes, [other, old, now], new Map(), 0), state, () => true, () => {}, 4000);
const down = moved.find((r) => r.live && r.task === "orders-late-rca");
assert.strictEqual(down.at, ms(down.reply.at));
assert.ok(!down.held && moved.find((r) => r.key === oldRow.key).moved);  // its old place: the grey moved line
// a person who is not in the card: no hold, the card moves at once
const free = {held: new Map(), place: new Map(), next: new Map([["orders-late-rca", {at: oldRow.at, key: oldRow.key, ms: 1000}]])};
// (fold sets `next` only when the person is in the card; with no `next` and not busy nothing holds)
const loose = M.holdNews(M.planNotes(D.notes, [other, old, now], new Map(), 0), {held: new Map(), place: new Map([["orders-late-rca", {key: oldRow.key, at: oldRow.at}]]), next: new Map()}, () => false, () => {}, 0);
assert.strictEqual(loose.find((r) => r.live && r.task === "orders-late-rca").at, ms(down.reply.at));
// a `next` older than a minute is forgotten (the person left long ago)
const stale = M.holdNews(M.planNotes(D.notes, [other, old, now], new Map(), 0), free, () => true, () => {}, 1000 + 61000);
assert.ok(!stale.find((r) => r.live && r.task === "orders-late-rca").held);
console.log("ok");
""", self.reply_day())
        self.assertIn("ok", out)

    def test_the_bring_down_count_is_the_waiting_cards_before_the_newest_message_and_they_come_down_in_order(self) -> None:
        items: List[Dict[str, Any]] = []
        for number in range(12):  # one new wait a minute, each noted when it is seen
            items.append(stopped(f"task-{number:02d}", self.at(number)))
            notes = self.look(view(*items))
        data = {"notes": notes, "items": items}
        out = run_page(r"""
const entries = D.items.map((i) => entry(i));
const rows = M.planNotes(D.notes, entries, new Map(), 0);
const last = ms("2026-12-11T09:30:00Z");                    // the person wrote after all of them
const up = M.pushedUp(rows, last);
assert.strictEqual(up.length, 12);
assert.deepStrictEqual(up.map((r) => r.task), D.items.map((i) => i.task));        // oldest first
assert.strictEqual(M.pushedUp(rows, ms("2026-12-11T09:05:30Z")).length, 6);      // only the ones before the message
assert.strictEqual(M.pushedUp(rows, 0).length, 0);                                // no message: nothing
// the press: each card stands after the message, in order; its old place is a grey line of the page
const base = last + 1, brought = new Map(), moved = [];
up.forEach((r, i) => { brought.set(r.entry.item.id, base + i); if (r.note) brought.set(r.note.id, base + i); moved.push({id: r.entry.item.id, task: r.task, why: "stopped", line: "words", from: r.at, to: base + i}); });
const after = M.planNotes(D.notes, entries, new Map(), 0, {brought, moved});
const cards = after.filter((r) => r.live);
assert.deepStrictEqual(cards.map((r) => r.task), D.items.map((i) => i.task));
assert.ok(cards.every((r) => r.at > last));
assert.strictEqual(M.pushedUp(after, last).length, 0);                            // the button hides
assert.strictEqual(after.filter((r) => r.page && r.moved).length, 12);             // twelve grey lines
assert.strictEqual(M.cleanable(after).length, 12);                                  // Clean up takes the twelve
// Clean up: the page's lines are gone; the cards keep their places
moved.forEach((one) => { one.gone = true; });
const clean = M.planNotes(D.notes, entries, new Map(), 0, {brought, moved: moved.filter((one) => !one.gone)});
assert.strictEqual(clean.filter((r) => !r.live).length, 0);
assert.ok(clean.filter((r) => r.live).every((r) => r.at > last));
console.log("ok");
""", data)
        self.assertIn("ok", out)

    def test_clean_up_counts_what_a_press_removes_with_the_server_judging_the_notes(self) -> None:
        day = self.reply_day()
        self.send("stock-sync", 12)
        self.look(view(stopped("orders-late-rca", T0 + timedelta(minutes=9), "x" * 1300), working=["stock-sync"]))
        back = stopped("stock-sync", self.at(14), "Done: EU ran.")
        after = view(stopped("orders-late-rca", T0 + timedelta(minutes=9), "x" * 1300), back)
        day["notes"] = self.look(after)
        day["stock_old"] = day["items"][0]
        day["items"] = after["items"]
        counted = run_page(r"""
const [reply, back] = D.items;
const entries = [folded(D.old), folded(D.stock_old), entry(reply), entry(back)];
const rows = M.planNotes(D.notes, entries, new Map(), 0);
console.log(JSON.stringify({count: M.cleanable(rows).length, grey: shown(rows).filter((r) => r[1] !== "card").length, cards: entries.filter((e) => e.done).map((e) => e.item.id)}));
""", day)
        found = json.loads(counted.strip().splitlines()[-1])
        self.assertEqual(found["count"], found["grey"])  # every grey line is counted
        took = self.notes.clean(after)  # the press: the server takes the handled notes; the page drops the folded cards (`cleanGone`)
        day["notes"] = self.notes.topic(after)["items"]
        day["gone"] = found["cards"]
        left = run_page(r"""
const [reply, back] = D.items;
const entries = [folded(D.old), folded(D.stock_old), entry(reply), entry(back)].filter((e) => !(e.done && D.gone.includes(e.item.id)));
const rows = M.planNotes(D.notes, entries, new Map(), 0);
console.log(JSON.stringify({grey: shown(rows).filter((r) => r[1] !== "card").length, cards: shown(rows).filter((r) => r[1] === "card").length}));
""", day)
        rest = json.loads(left.strip().splitlines()[-1])
        self.assertEqual(rest, {"grey": 0, "cards": 2})  # the press took exactly the counted lines; the two cards stay
        self.assertGreaterEqual(took, 1)

    def test_a_reload_draws_the_same_page(self) -> None:
        day = self.reply_day()
        out = run_page(r"""
const [stock, reply] = D.items;
const places = (list) => ({brought: new Map(list.flatMap((o) => [[o.id, o.to], ...(o.note ? [[o.note, o.to]] : [])])), moved: list.filter((o) => !o.gone)});
// the page as the person left it: the old card folded, the reply card, and stock-sync brought down after a message
const live = [entry(stock), folded(D.old), entry(reply)];
const first = M.planNotes(D.notes, live, new Map(), 0);
const sRow = first.find((r) => r.task === "stock-sync");
const kept = [{id: stock.id, note: sRow.note ? sRow.note.id : "", to: ms("2026-12-11T09:40:00Z"), from: sRow.at, task: "stock-sync", why: "stopped", line: "Run all 3 regions?", gone: false}];
const before = shown(M.planNotes(D.notes, live, new Map(), 0, places(kept)));
// a reload: the page knows only the waits of now (fresh entries) and what this browser kept
const fresh = [entry(stock), entry(reply)];
const after = shown(M.planNotes(D.notes, fresh, new Map(), 0, places(JSON.parse(JSON.stringify(kept)))));
assert.deepStrictEqual(after, before);
assert.deepStrictEqual(before.map((r) => r.slice(0, 2)), [["stock-sync", "moved"], ["orders-late-rca", "moved"], ["orders-late-rca", "card"], ["stock-sync", "card"]]);
// Clean up took the grey lines: a reload does not bring them back
kept[0].gone = true;
const cleaned = shown(M.planNotes(D.notes.filter((n) => !n.handled), fresh, new Map(), 0, places(kept)));
assert.deepStrictEqual(cleaned.map((r) => r.slice(0, 2)), [["orders-late-rca", "card"], ["stock-sync", "card"]]);
console.log("ok");
""", day)
        self.assertIn("ok", out)

    def test_news_for_a_task_whose_card_was_cleaned_up_is_one_new_card_at_the_foot_and_no_grey_line_comes_back(self) -> None:
        self.look(view(stopped("a", self.at(0), "First stop.")))
        gone = view(working=["a"])
        self.look(gone)
        self.assertEqual(self.notes.clean(gone), 1)  # the person cleaned the handled line up
        back = view(stopped("a", self.at(20), "Second stop."))
        data = {"notes": self.look(back), "new": back["items"][0], "last": stamp(T0 + timedelta(minutes=10))}
        out = run_page(r"""
// the page dropped the cleaned card (`cleanGone`): planNotes gets only the new one
const rows = M.planNotes(D.notes, [entry(D.new)], new Map(), 0);
assert.deepStrictEqual(shown(rows).map((r) => r.slice(0, 2)), [["a", "card"]]);
assert.ok(rows[0].at > ms(D.last));        // at the foot: after a message written before the news
assert.strictEqual(M.cleanable(rows).length, 0);
console.log("ok");
""", data)
        self.assertIn("ok", out)

    def test_a_task_closed_while_its_card_waits_is_a_handled_line_not_moved_not_brought_down_and_cleaned_up(self) -> None:
        self.look(view(stopped("a", self.at(0))))  # each wait noted when it is seen
        self.look(view(stopped("a", T0), stopped("b", self.at(1))))
        closed = view(stopped("b", T0 + timedelta(minutes=1)), tasks=["b"])  # `a` is closed: no item, no mate
        self.at(5)
        data = {"notes": self.look(closed), "a": stopped("a", T0), "b": closed["items"][0], "last": stamp(T0 + timedelta(minutes=10))}
        self.assertEqual({one["task"]: one["handled"] for one in data["notes"]}, {"a": True, "b": False})
        out = run_page(r"""
const a = folded(D.a), b = entry(D.b);
const rows = M.planNotes(D.notes, [a, b], new Map(), 0);
const line = rows.find((r) => r.task === "a");
assert.ok(!line.live && !line.moved && line.note.handled);                        // "handled", no down mark
assert.deepStrictEqual(M.pushedUp(rows, ms(D.last)).map((r) => r.task), ["b"]);   // the bring-down count leaves it out
assert.deepStrictEqual(M.cleanable(rows).map((r) => r.task), ["a"]);              // Clean up takes it
console.log("ok");
""", data)
        self.assertIn("ok", out)
        self.assertEqual(self.notes.clean(closed), 1)  # and the server takes the same line

    def test_the_card_shows_the_reply_up_to_the_servers_cut_of_a_cards_words(self) -> None:
        out = run_page(r"""
assert.strictEqual(M.MAX_REPLY, D.max);
console.log("ok");
""", {"max": superroute.MAX_SAID})
        self.assertIn("ok", out)
        page = source("super.js")
        self.assertIn("said(entry.item).slice(0, MAX_REPLY)", page)  # the card cuts again: never more than the server's cut
        self.assertIn("if (text && !entry.replyMode && !entry.wholeSaid && entry.what.textContent !== text)", page)  # the poll does not draw the card's reply again in two lines


class PageTextTests(unittest.TestCase):
    KEYS = ("super.pull.tip", "super.pull.tip.one", "super.moved.tip", "super.replied.tip", "super.reply.all", "super.reply.less", "super.news.line", "super.news.go", "super.news.tip", "super.news.mark", "super.news.mark.tip")

    def test_the_new_words_are_in_both_languages_with_the_same_places_and_used(self) -> None:
        en, zh = tables()
        page = source("super.js")
        for key in self.KEYS:
            self.assertEqual(set(re.findall(r"\{(\w+)\}", en[key])), set(re.findall(r"\{(\w+)\}", zh[key])), key)
            self.assertIn(f'"{key}"', page, key)
        self.assertEqual([key for key in en if key in self.KEYS], [key for key in zh if key in self.KEYS])
        self.assertIn("grey", en["super.clean.tip"])  # Clean up takes the grey lines: handled and moved
        self.assertIsNone(re.search("[一-鿿]", page + source("super.css") + source("common.js")))

    def test_the_three_icons_are_in_the_icon_set_and_the_page_draws_them_from_it(self) -> None:
        common, page = source("common.js"), source("super.js")
        for name in ("arrow-down", "bring-down", "reply"):
            self.assertRegex(common, r'\n  "?' + re.escape(name) + r'"?: \[16, \[')
            self.assertIn(f'uiIcon("{name}"', page)

    def test_the_bring_down_button_sits_before_clean_up_and_hides_at_zero(self) -> None:
        page, css = source("super.js"), source("super.css")
        self.assertIn("reportBtn, pullBtn, cleanBtn)", page)
        self.assertIn('const pullBtn = h("button", {type: "button", class: "sf-quick sa-pull", hidden: ""});', page)
        self.assertIn("pullBtn.hidden = !count;", page)
        self.assertIn(".sa-quick button.sa-pull[hidden]{display:none}", css)  # its own display rule must not show it at zero
        self.assertIn("if (inCentre) drawPull();", page)  # a new message may push a card up: counted again at once

    def test_the_count_of_clean_up_is_drawn_after_each_drawing_of_the_rows(self) -> None:
        page = source("super.js")
        draw = page.split("    function drawNotes() {", 1)[1].split("\n    }\n", 1)[0]
        self.assertLess(draw.index("noteRow(one)"), draw.index("drawClean(cleanRows.length + seenOver())"))
        self.assertIn("cleanRows = cleanable(wanted);", draw)
        self.assertIn("for (const node of lines) node.remove();", page)  # the follow-up lines the server takes go from the page too

    def test_the_twin_window_of_a_reply_is_the_servers_slack(self) -> None:
        found = re.search(r"const TWIN_MS = (\d+);", source("super.js"))
        self.assertEqual(int(found.group(1)), supernotes.REPLY_SLACK * 1000)

    def test_motion_is_short_and_none_when_reduced(self) -> None:
        css = source("super.css")
        new = css.split("/* H2 (2026-12-11)", 1)[1]
        self.assertNotIn("animation", new)  # the move uses the existing flash, which has its reduced-motion rule
        self.assertIn("@media (prefers-reduced-motion:reduce){.sa-row.note.sa-nflash .sa-bub{animation:none}}", css)
        self.assertNotRegex(new, r"#[0-9a-fA-F]{3,6}\b|rgba?\(")


if __name__ == "__main__":
    unittest.main()
