"""1.9.2 (N5), step 3.2: the pages of the held decisions (HOLD-API.md is the server's side, test_hold.py its tests).

In node with the real store.js, actions.js and intent.js (the fake page of test_intents.py around them):
  - a decision of the kinds the board holds carries `hold: true`; the press is drawn as held from the start; the answer's `due` / `left` set the count, no `due` gives the old look; the `held`, `accepted`, `done` and
    `cancelled` events move one record; a call of another tab or a reload is a record made from the event or from `/api/held`;
  - Undo (`ACTIONS.cancel`): the record leaves at once, the post of the call never ends, the board's answers (`ok`, `too-late`, `expired`) are given back, a cancel that cannot be sent puts the record back;
  - `ACTIONS.placed`: the window of a decision closes when the call is placed; a failure after that is told to `late`;
  - the stamp (`INTENT.stamp`) stands where the button was (`INTENT.decision`), with the word of the action and its colour (a no, a close, a stop is grey).
By reading: the lists of held calls are the board's (`boardacts.HOLD_*`), no confirm window stands in front of Close, Stop, Archive or Pause, the after-send folds (desk.js 15 s card, Super's 5 / 10 s handled card and
10 s Accept count) are gone, every word of every held action is in both languages."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401 - the engine on sys.path

from modules.task import boardacts
from test_intents import PRELUDE, source, between, WEB, NODE

CORE = WEB.parents[2] / "core"
TEXT_KEYS = r"""Object.assign(TEXT, {"waits.decide.word.accept": "Accepted", "waits.decide.word.approve": "Approved", "waits.decide.word.dismiss": "Not approved", "waits.decide.word.close": "Closed", "waits.decide.word.pause": "Paused",
  "waits.decide.word.confirm": "Allowed", "waits.decide.word.deny": "Denied", "waits.decide.word.sent": "Sent", "waits.decide.undo": "Undo", "waits.decide.undo.tip": "Undo ({key})", "waits.decide.sending": "Sending…"});"""


def pages(name: str) -> str:
    return source(name)


class HeldDecisionTests(unittest.TestCase):
    def run_js(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        board = source("board.js")
        pieces = {"list": between(board, "  // --- the list, drawn row by row", "  function rowTops()")}
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "parts.json"
            data.write_text(json.dumps(pieces), encoding="utf-8")
            file = Path(folder) / "check.js"
            file.write_text(PRELUDE + "\nconst api = boot(\"return {STORE, ACTIONS, INTENT};\");\n" + TEXT_KEYS + "\n(async () => {\nconst {STORE, ACTIONS, INTENT} = api;\n"
                            + "const s = stream(calls[0]); s.feed({t: \"hello\", epoch: \"e1\", seq: 7}); await settle();\n"
                            + "const answerHold = (cid, left) => ({accepted: true, cid, hold: 5, due: \"2026-12-02T12:41:25Z\", left});\n" + body
                            + "\n})().then(() => console.log('ok'), (e) => { console.error(e); process.exit(1); });\n", encoding="utf-8")
            done = subprocess.run([NODE, str(file), str(WEB), str(data)], capture_output=True, text=True, check=False)
        if done.returncode:
            found = re.search(r"check\.js:(\d+)", done.stderr)
            lines = file.read_text(encoding="utf-8").split("\n") if file.exists() else []
            done.stderr = (lines[int(found.group(1)) - 1].strip()[:240] + "\n" if found and lines else "") + done.stderr
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        self.assertIn("ok", done.stdout)

    # ---- which calls are held ----
    def test_the_lists_of_held_calls_are_the_boards_a_void_is_held_and_a_chain_step_is_not(self) -> None:
        self.run_js(f"""
assert.deepStrictEqual(ACTIONS.hold.acts, {json.dumps(list(boardacts.HOLD_ACTS))});
assert.deepStrictEqual(ACTIONS.hold.paths, {json.dumps(list(boardacts.HOLD_PATHS))});
assert.deepStrictEqual(ACTIONS.hold.sendKinds, {json.dumps(list(boardacts.HOLD_SEND_KINDS))});
for (const act of ACTIONS.hold.acts) assert.strictEqual(ACTIONS.holdable("/api/act", {{action: act, task: "a", step: "act"}}), true, act);
for (const path of ACTIONS.hold.paths) assert.strictEqual(ACTIONS.holdable(path, {{task: "a"}}), true, path);       // a missing step is the act step
assert.strictEqual(ACTIONS.holdable("/api/send", {{kind: "go", step: "act"}}), true);
assert.strictEqual(ACTIONS.holdable("/api/send", {{kind: "answer", step: "act"}}), false);                           // a message has its own way back (Withdraw)
assert.strictEqual(ACTIONS.holdable("/api/act", {{action: "approve-plan", step: "preview"}}), false);               // a preview is a read
assert.strictEqual(ACTIONS.holdable("/api/close", {{task: "a", void: true, voids: ["X"]}}), true);                   // W14-03: "Void it and close" is held with its Undo, like Close
assert.strictEqual(ACTIONS.holdable("/api/act", {{action: "accept", task: "a", step: "act", void: true, voids: ["X"]}}), true);  // and so is Accept's
assert.strictEqual(ACTIONS.holdable("/api/act", {{action: "resume", task: "a", step: "act", hold: false}}), false);  // a step of Super's send chain: the next one waits for it
assert.strictEqual(ACTIONS.holdable("/api/steer", {{task: "a"}}) || ACTIONS.holdable("/api/queue", {{task: "a"}}) || ACTIONS.holdable("/api/void", {{codes: []}}), false);
for (const act of ["review set", "task link", "test runner"]) assert.strictEqual(ACTIONS.holdable("/api/act", {{action: act, step: "act"}}), false, act);
""")

    # ---- the press, the answer, the events ----
    def test_a_press_is_held_from_the_start_the_answer_sets_the_count_and_the_events_move_one_record(self) -> None:
        self.run_js(r"""
const done = ACTIONS.call("/api/act", {action: "accept", task: "a", step: "act"}, {act: "accept"});
const cid = posts[0].body.cid;
assert.strictEqual(posts[0].body.hold, true);                                    // the page does not need to know the seconds
let mine = STORE.read().of("a");
assert.strictEqual(mine.length, 1); assert.strictEqual(mine[0].state, "sending"); assert.ok(mine[0].hold && mine[0].hold.total === 5000 && !mine[0].hold.ended);   // held from the press, counted from the board's default
let placedSeen = null; done.held.then((answer) => { placedSeen = answer; });
posts[0].ok(answerHold(cid, 4.5)); await settle();
assert.ok(placedSeen && placedSeen.due);                                        // the window may close now
mine = STORE.read().of("a");
const left = mine[0].hold.due - STORE.clock(); assert.ok(left > 4000 && left <= 4500, left);
let ended = false; done.then(() => { ended = true; }, () => { ended = true; }); await settle(); assert.strictEqual(ended, false);   // the call ends when the board has worked it out
s.feed({t: "ev", seq: 8, topic: "acts", state: "held", cid, task: "a", action: "accept", class: 3, by: "page", due: "x", left: 4}); await settle();
assert.ok(mine[0].hold.due - STORE.clock() <= 4000);                              // `held` again: the due time moved
mine[0].hold.pausedAt = STORE.clock();                                            // the pointer rests on the card: its own frozen time
const frozen = mine[0].hold.due;
s.feed({t: "ev", seq: 9, topic: "acts", state: "held", cid, task: "a", action: "accept", class: 3, by: "page", due: "x", left: 30}); await settle();
assert.strictEqual(mine[0].hold.due, frozen);                                    // a line that comes meanwhile does not move it
mine[0].hold.pausedAt = 0;
s.feed({t: "ev", seq: 10, topic: "acts", state: "accepted", cid, task: "a", action: "accept", class: 3, by: "page"}); await settle();
assert.strictEqual(mine[0].state, "accepted"); assert.strictEqual(mine[0].hold.ended, true);
s.feed({t: "ev", seq: 11, topic: "acts", state: "done", cid, result: {ok: 1}}); await settle();
const got = await done; assert.deepStrictEqual(got.result, {ok: 1});
assert.strictEqual(STORE.read().of("a").length, 1);                              // the mark stays until the row that shows it comes
""")

    def test_an_answer_with_no_due_is_the_old_look_and_the_next_press_is_drawn_the_old_way_from_the_start(self) -> None:
        self.run_js(r"""
const done = ACTIONS.call("/api/act", {action: "accept", task: "a", step: "act"}, {act: "accept"});
const cid = posts[0].body.cid;
posts[0].ok({accepted: true, cid}); await settle();                              // hold 0 in the policy: worked out at once
assert.strictEqual(STORE.read().of("a")[0].hold, null);
assert.strictEqual(INTENT.decision("a", "accept"), null);                         // no stamp: the old "Pausing…" beside the state
ACTIONS.call("/api/act", {action: "approve-plan", task: "a", step: "act"}, {act: "approve-plan"});
assert.strictEqual(STORE.read().of("a").filter((i) => i.act === "approve-plan")[0].hold, null);
assert.strictEqual(posts[1].body.hold, true);                                    // still asked: the policy may change
""")

    def test_a_call_that_is_not_held_by_kind_never_has_a_hold(self) -> None:
        self.run_js(r"""
ACTIONS.call("/api/steer", {task: "a", text: "x"}, {act: "steer"});
assert.strictEqual(posts[0].body.hold, undefined); assert.strictEqual(STORE.read().of("a")[0].hold, null);
ACTIONS.call("/api/act", {action: "review set", task: "a", n: 2, step: "act"}, {act: "review set"});
assert.strictEqual(posts[1].body.hold, undefined);
""")

    # ---- other pages' calls, a reload ----
    def test_a_hold_of_another_tab_or_a_reload_is_a_record_and_an_undo_of_another_tab_takes_it_away(self) -> None:
        self.run_js(r"""
s.feed({t: "ev", seq: 8, topic: "acts", state: "held", cid: "c-x", task: "a", action: "approve", class: 4, by: "page", due: "x", left: 7}); await settle();
let mine = STORE.read().of("a");
assert.strictEqual(mine.length, 1); assert.deepStrictEqual([mine[0].remote, mine[0].mark, mine[0].act, mine[0].state], [true, true, "approve", "sending"]);
assert.ok(INTENT.decision("a", "approve-action", "ANY") === mine[0]);            // the board named no call: it stands on every card of that kind
assert.ok(INTENT.decision("a", "approve") === mine[0]);
assert.strictEqual(INTENT.decision("a", "dismiss"), null);
assert.strictEqual(STORE.heldNow().length, 1);                                   // the person's hold, whichever page pressed it (a reload brings it back so): Ctrl+Z takes the latest
s.feed({t: "ev", seq: 9, topic: "acts", state: "cancelled", cid: "c-x", task: "a", action: "approve", class: 4, by: "page"}); await settle();
assert.strictEqual(STORE.read().of("a").length, 0);
// a reload: the list the board gives, and what its last start expired
const seen = []; STORE.onHolds((list) => seen.push(list.map((one) => one.cid)));
STORE.holds({ok: true, held: [{cid: "c-1", task: "a", act: "close", due: "x", left: 6}], expired: [{cid: "c-0", task: "b", act: "accept", by: "page", text: "Not sent: the board restarted. Press it again."}]});
mine = STORE.read().of("a"); assert.strictEqual(mine.length, 1); assert.strictEqual(mine[0].act, "close"); assert.ok(mine[0].hold.due - STORE.clock() <= 6000);
assert.deepStrictEqual(seen, [["c-0"]]);
STORE.holds({ok: true, held: [], expired: []});                                    // it ran, or was undone: its events say how it ended
assert.strictEqual(STORE.read().of("a").length, 0);
""")

    # ---- Undo ----
    def test_undo_takes_the_record_away_at_once_the_post_never_ends_and_the_boards_answers_are_given_back(self) -> None:
        self.run_js(r"""
const done = ACTIONS.call("/api/close", {task: "a"}, {act: "close"});
const cid = posts[0].body.cid; posts[0].ok(answerHold(cid, 4)); await settle();
let ended = false; done.then(() => { ended = true; }, () => { ended = true; });
const cancelled = ACTIONS.cancel(cid);
assert.strictEqual(STORE.read().of("a").length, 0);                                // the card is as it was, before the board has answered
assert.strictEqual(posts[1].path, "/api/cancel"); assert.deepStrictEqual(posts[1].body, {cid});
posts[1].ok({ok: true, state: "cancelled", cid}); const answer = await cancelled;
assert.strictEqual(answer.ok, true); assert.strictEqual(answer.task, "a");
s.feed({t: "ev", seq: 8, topic: "acts", state: "cancelled", cid, task: "a", action: "close", class: 3, by: "page"}); await advance(200000);
assert.strictEqual(ended, false);                                                  // nothing happened: nobody waits, no "lost" window 150 s later
// too late: it ran meanwhile
const again = ACTIONS.call("/api/act", {action: "accept", task: "a", step: "act"}, {act: "accept"}); const c2 = posts[2].body.cid; posts[2].ok(answerHold(c2, 4)); await settle();
const late = ACTIONS.cancel(c2); posts[3].ok({ok: false, why: "too-late", cid: c2, state: "done", reverse: true, via: "reopen", text: "It had already run. Take it back in Today."});
const got = await late; assert.deepStrictEqual([got.ok, got.why, got.reverse, got.text], [false, "too-late", true, "It had already run. Take it back in Today."]);
// the board started again meanwhile
ACTIONS.call("/api/act", {action: "approve-plan", task: "a", step: "act"}, {act: "approve-plan"}); const c3 = posts[4].body.cid; posts[4].ok(answerHold(c3, 4)); await settle();
const gone = ACTIONS.cancel(c3); posts[5].ok({ok: false, why: "expired", cid: c3, text: "Not sent: the board restarted."});
assert.strictEqual((await gone).why, "expired");
""")

    def test_a_cancel_that_could_not_be_sent_puts_the_record_back_and_a_cancel_before_the_answer_ends_the_post_quietly(self) -> None:
        self.run_js(r"""
ACTIONS.call("/api/close", {task: "a"}, {act: "close"}); const cid = posts[0].body.cid; posts[0].ok(answerHold(cid, 4)); await settle();
const cancelled = ACTIONS.cancel(cid); posts[1].no("offline", {});
await assert.rejects(cancelled, /offline/);
assert.strictEqual(STORE.read().of("a").length, 1);                                // the board still holds it: the card says so again
// undone before the post was answered: whatever the answer says, nothing is waited for
const quick = ACTIONS.call("/api/act", {action: "accept", task: "b", step: "act"}, {act: "accept"}); const c2 = posts[2].body.cid;
const q = ACTIONS.cancel(c2); posts[2].ok({accepted: true, cid: c2, cancelled: true}); posts[3].ok({ok: true, state: "cancelled", cid: c2, early: true}); await q;
let ended = false; quick.then(() => { ended = true; }, () => { ended = true; }); await advance(200000); assert.strictEqual(ended, false);
""")

    def test_the_pointer_resting_on_a_card_asks_the_board_to_wait_and_ctrl_z_is_the_latest_hold_of_this_page(self) -> None:
        self.run_js(r"""
ACTIONS.call("/api/close", {task: "a"}, {act: "close"}); const c1 = posts[0].body.cid; posts[0].ok(answerHold(c1, 4)); await settle();
await new Promise((r) => setTimeout(r, 5)); ACTIONS.call("/api/act", {action: "accept", task: "b", step: "act"}, {act: "accept"}); const c2 = posts[1].body.cid; posts[1].ok(answerHold(c2, 4)); await settle();
ACTIONS.extend(c1, 12); assert.strictEqual(posts[2].path, "/api/extend"); assert.deepStrictEqual(posts[2].body, {cid: c1, seconds: 12});
ACTIONS.extend(c1); assert.deepStrictEqual(posts[3].body, {cid: c1});
assert.strictEqual(STORE.heldNow().length, 2);
assert.strictEqual(INTENT.undoLatest(), true);                                    // the newest one of this page
assert.strictEqual(posts[4].path, "/api/cancel"); assert.strictEqual(posts[4].body.cid, c2);
assert.deepStrictEqual(STORE.read().of("b"), []); assert.strictEqual(STORE.read().of("a").length, 1);
""")

    def test_a_pointer_that_rests_on_the_card_pauses_the_ring_and_it_never_goes_back_up_when_the_pointer_leaves(self) -> None:
        """1.9.5 (U-b): the person rested the pointer right after the press for about six seconds and the count started over (the board's `held` line had the rest and 2 s of margin, and the page took it as its own time and raised
        the total). The page's own due time is the truth: a word of the board only brings it closer; the ring (rest / total) is never higher than the one before."""
        self.run_js(r"""
let T = 1000; Object.defineProperty(globalThis, "performance", {value: {now: () => T}, configurable: true}); Date.now = () => 1.7e12 + T;
const label = {textContent: "", parentNode: {setAttribute() {}}}, arc = {v: "", setAttribute(k, v) { this.v = v; }};
const node = {attrs: {"data-cid": "", "data-rank": "1", "data-yes": "1", "data-word": "Accepted"}, cls: new Set(), isConnected: true, hover: false, clientWidth: 0,
  get classList() { const c = this.cls; return {add: (x) => c.add(x), remove: (...xs) => xs.forEach((x) => c.delete(x)), contains: (x) => c.has(x), toggle: (x, on) => { if (on) c.add(x); else c.delete(x); }}; },
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }, setAttribute(k, v) { this.attrs[k] = v; }, getClientRects() { return [1]; }, closest() { return this; },
  querySelector(sel) { return sel === ".arc" ? arc : sel === ".s" ? label : null; }, matches(sel) { return sel === ":hover" ? this.hover : false; }, append() {}};
ACTIONS.call("/api/act", {action: "accept", task: "a", step: "act"}, {act: "accept"}); const cid = posts[0].body.cid; node.attrs["data-cid"] = cid;
posts[0].ok(answerHold(cid, 4.8)); await settle();
const item = STORE.intent(cid);
INTENT.watch({querySelectorAll: (sel) => (sel === ".dz[data-cid]" ? [node] : []), defaultView: {}});
let seen = 0, seq = 20, boardDue = T + 4800;
const ring = [], labels = [];
for (let step = 0; step < 40; step++) {
  T += 250; node.hover = T >= 1500 && T <= 7500;                                  // the pointer comes on the card right after the press and rests six seconds
  INTENT.sync();
  for (; seen < posts.length; seen++) {                                           // the board's side: `extend` keeps the call (a margin kept while it rests); `exact` brings it back
    const post = posts[seen]; if (post.path !== "/api/extend") continue;
    boardDue = post.body.exact ? T + post.body.seconds * 1000 : Math.max(boardDue, T + post.body.seconds * 1000);
    s.feed({t: "ev", seq: seq++, topic: "acts", state: "held", cid, task: "a", action: "accept", class: 3, by: "page", due: "x", left: (boardDue - T) / 1000}); await settle();
  }
  ring.push(INTENT.remaining(item) / item.hold.total); labels.push(label.textContent);
  assert.strictEqual(item.hold.total, 5000, "total " + step);                     // never raised
  if (item.hold.ended || INTENT.remaining(item) === 0) break;
}
for (let i = 1; i < ring.length; i++) assert.ok(ring[i] <= ring[i - 1] + 1e-9, "the ring went back up at " + i + ": " + ring.slice(0, i + 1).join(" "));
assert.ok(ring.length > 20 && ring[ring.length - 1] < ring[0]);                   // it did run: the rest after the pointer left counted on
assert.ok(posts.some((post) => post.path === "/api/extend" && post.body.exact === true));   // and the board was told exactly what is left when it left
""")

    def test_while_the_pointer_holds_a_press_the_stamp_says_so_and_its_word_comes_back_after(self) -> None:  # walk W5-05 / W12-09: a press waited 2 min under the pointer and nothing said why
        self.run_js(r"""
TEXT["waits.decide.paused"] = "Paused while the pointer is here";
let T = 1000; Object.defineProperty(globalThis, "performance", {value: {now: () => T}, configurable: true}); Date.now = () => 1.7e12 + T;
const label = {textContent: "", parentNode: {setAttribute() {}}}, arc = {v: "", setAttribute(k, v) { this.v = v; }}, word = {textContent: "Accepted"};
const node = {attrs: {"data-cid": "", "data-rank": "1", "data-yes": "1", "data-word": "Accepted"}, cls: new Set(), isConnected: true, hover: false, clientWidth: 0,
  get classList() { const c = this.cls; return {add: (x) => c.add(x), remove: (...xs) => xs.forEach((x) => c.delete(x)), contains: (x) => c.has(x), toggle: (x, on) => { if (on) c.add(x); else c.delete(x); }}; },
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }, setAttribute(k, v) { this.attrs[k] = v; }, getClientRects() { return [1]; }, closest() { return this; },
  querySelector(sel) { return sel === ".arc" ? arc : sel === ".s" ? label : sel === ".stamp-w" ? word : null; }, matches(sel) { return sel === ":hover" ? this.hover : false; }, append() {}};
ACTIONS.call("/api/act", {action: "accept", task: "a", step: "act"}, {act: "accept"}); const cid = posts[0].body.cid; node.attrs["data-cid"] = cid;
posts[0].ok(answerHold(cid, 4.8)); await settle();
INTENT.watch({querySelectorAll: (sel) => (sel === ".dz[data-cid]" ? [node] : []), defaultView: {}});
T += 250; INTENT.sync();
assert.strictEqual(word.textContent, "Accepted");
node.hover = true; T += 250; INTENT.sync();
assert.ok(node.cls.has("paused"));
assert.strictEqual(word.textContent, TEXT["waits.decide.paused"]);
T += 60000; INTENT.sync();
assert.strictEqual(word.textContent, TEXT["waits.decide.paused"]);              // a minute later it still says why
node.hover = false; T += 250; INTENT.sync();
assert.strictEqual(word.textContent, "Accepted");
""")
        for language in ("en", "zh"):
            self.assertTrue(json.loads((CORE / f"messages.{language}.json").read_text(encoding="utf-8")).get("waits.decide.paused"), language)

    # ---- the window of a decision ----
    def test_the_window_closes_when_the_call_is_placed_and_a_failure_after_that_is_told_to_late(self) -> None:
        self.run_js(r"""
let told = []; let closed = 0;
const call = ACTIONS.call("/api/close", {task: "a"}, {act: "close"}); const cid = posts[0].body.cid;
ACTIONS.placed(call, (error) => told.push(error.message)).then(() => { closed++; });
posts[0].ok(answerHold(cid, 4)); await settle(); assert.strictEqual(closed, 1); assert.deepStrictEqual(told, []);
s.feed({t: "ev", seq: 8, topic: "acts", state: "failed", cid, why: "the board refused"}); await settle();
assert.deepStrictEqual(told, ["the board refused"]);                              // no window is left: `late` says it
// a refusal before it was placed goes the old way, to the window
const early = ACTIONS.call("/api/close", {task: "b"}, {act: "close"}); posts[1].no("Task b is closed already", {});
await assert.rejects(ACTIONS.placed(early, () => told.push("never")), /closed already/); assert.strictEqual(told.length, 1);
// a call that is not held: the promise is the call's own
const plain = ACTIONS.call("/api/title", {task: "a", title: "x"}, {act: "title"}); const seen = ACTIONS.placed(plain).then((value) => value);
posts[2].ok({result: {ok: 1}}); assert.deepStrictEqual(await seen, {result: {ok: 1}});
""")

    # ---- the look ----
    def test_the_stamp_stands_where_the_button_was_with_the_word_of_the_action_and_a_no_is_grey(self) -> None:
        self.run_js(r"""
ACTIONS.call("/api/act", {action: "accept", task: "a", step: "act"}, {act: "accept"});
ACTIONS.call("/api/act", {action: "dismiss action", task: "b", step: "act", code: "K1", reason: "", note: ""}, {act: "dismiss", key: "K1"});
ACTIONS.call("/api/confirm", {task: "c", id: "x", decision: "deny"}, {act: "confirm", key: "x", say: "deny"});
const yes = INTENT.stamp(INTENT.decision("a", "accept"), {rank: 1, cls: "br-main"});
assert.ok(yes.classList.contains("dz") && yes.classList.contains("br-main")); assert.strictEqual(yes.attrs["data-word"], "Accepted"); assert.strictEqual(yes.attrs["data-yes"], "1");
assert.strictEqual(yes.attrs["data-cid"], posts[0].body.cid); assert.strictEqual(yes.attrs["data-rank"], "1");
const no = INTENT.stamp(INTENT.decision("b", "dismiss action", "K1"), {rank: 1});
assert.deepStrictEqual([no.attrs["data-word"], no.attrs["data-yes"]], ["Not approved", "0"]);                 // the page's name of the act, and a no is grey
assert.strictEqual(INTENT.decision("b", "dismiss action", "OTHER"), null);                                    // another call's card is not this one
const denied = INTENT.stamp(INTENT.decision("c", "confirm", "x"), {rank: 1}); assert.deepStrictEqual([denied.attrs["data-word"], denied.attrs["data-yes"]], ["Denied", "0"]);
ACTIONS.call("/api/confirm", {task: "d", id: "y", decision: "allow"}, {act: "confirm", key: "y", say: "confirm"});
assert.deepStrictEqual([INTENT.stamp(INTENT.decision("d", "confirm", "y"), {rank: 1}).attrs["data-word"]], ["Allowed"]);                          // an allow is "Allowed", never "Opened" (that is Open to the agent)
// the variant the mark says (`say`): a deny is "Denied" and grey
assert.strictEqual(INTENT.decided("a").cid, posts[0].body.cid);                                               // the List row's one place: whatever the press was
assert.strictEqual(INTENT.decision("a", "close"), null);
// a held record draws no "Pausing…" beside the state: the stamp is the look (the small one, hidden when a button shows its own)
const beside = INTENT.beside("a"); assert.ok(beside && beside.all((e) => e.classList.contains("dz")).length === 1);
assert.strictEqual(INTENT.changing("a").length, 0);                                                           // no spinning badge on the avatar while it is only held
// a held one does not stop the next state change of the task: the board queues it behind
assert.strictEqual(ACTIONS.conflicts("a", "close"), false);
""")

    def test_a_card_with_an_action_row_takes_the_stamp_and_a_card_without_one_keeps_the_old_line(self) -> None:
        self.run_js(r"""
ACTIONS.call("/api/act", {action: "approve-action", task: "a", step: "act", code: "X1"}, {act: "approve", key: "X1"});
posts[0].ok({ok: true}); await settle();                                          // 1.9.4 (D7): the board looks at the code first; the mark stands after it says yes
const plain = h("section", null, h("div", null, "the call")); INTENT.collapse(plain, "a", "approve", "X1");
assert.ok(plain.classList.contains("is-sent")); assert.strictEqual(plain.firstChild.querySelector("intent-word").textContent, "Sent: Approve");   // no `.dz-slot`: as before
const card = h("section", null, h("div", {class: "dz-slot"}, h("button", null, "Approve"), h("button", null, "No")));
INTENT.collapse(card, "a", "approve", "X1");
assert.ok(card.classList.contains("is-held")); assert.ok(!card.classList.contains("is-sent"));
const slot = card.firstChild; assert.strictEqual(slot.children.length, 1); assert.ok(slot.firstChild.classList.contains("dz"));             // the action row is the stamp
INTENT.collapse(card, "a", "approve", "X1"); assert.strictEqual(slot.children.length, 1);                                                      // not twice
""")


class HeldDecisionSourceTests(unittest.TestCase):
    def test_no_confirm_window_stands_in_front_of_close_stop_archive_and_pause_and_withdraw_and_void_keep_theirs(self) -> None:
        chat, serve = source("chat.js"), source("serve.js")
        stop = between(chat, "  function stop(row) {", "  // \"Withdraw\"")
        self.assertNotIn("SERVE.dialog", stop)                       # Stop is the held look: no window
        self.assertIn('"/api/stop"', stop)
        self.assertNotIn("ui.form.stop.title", chat)                 # the window's texts are gone with it
        close = between(serve, "  function close(row) {", "  function closeWindow(row) {")
        self.assertNotIn("dialog(", close)                            # Close goes straight into the held look when nothing needs a choice
        self.assertIn("closeWindow(row)", close)                      # ... and keeps its window where there is one to make (calls that wait: the second yes; TODO steps left: close now or tell the agent)
        archive = between(serve, "  function archive(names, keptFolder) {", "    const to = h(")
        self.assertIn('ACTIONS.call("/api/archive"', archive)         # with a kept folder: held at once
        free = between(serve, "if (free(item.action)) {", "    // The preview works the plan out")
        self.assertNotIn("dialog(", free)                             # Pause: never had one
        self.assertIn("function askVoid(", serve)                     # "Void them and close" keeps its window
        self.assertIn("function withdraw(", chat)                     # Withdraw keeps its own

    def test_the_after_send_folds_that_looked_like_undo_windows_are_gone(self) -> None:
        desk, sup = source("desk.js"), source("super.js")
        for gone in ("COUNT_MS", "countTick", "countStart", "pausedMs", "foldedCodes", "desk.outbox.closes"):
            self.assertNotIn(gone, desk, gone)                        # the 15 s green card of an approved held call
        for gone in ("ACCEPT_SECONDS", "COUNT.set", "super.accept.count", "SUPERFOLD.wrap(\"handled:", "undoPick", "undoFor", "handledNode"):
            self.assertNotIn(gone, sup, gone)                         # Super's 10 s Accept count and its 5 / 10 s handled card
        self.assertIn('INTENT.decision(item.task, "accept")', sup)    # the server hold replaces the page-only count: one behaviour everywhere
        self.assertIn('hold: false', sup)                             # a step of Super's send chain waits for the end of the step before: not held

    def test_do_all_dismisses_with_no_reason_like_the_cards_no_reason_choice_and_stop_is_the_same_call_everywhere(self) -> None:
        sup, desk = source("super.js"), source("desk.js")
        self.assertIn('action: "dismiss action", task, step: "act", code, reason: "", note: ""', sup)
        self.assertIn('dismiss("", "")', source("callview.js"))        # the card's "No reason" (the task page's and the Super view's) is the same body
        for name in ("super.js", "chat.js"):
            self.assertIn('"/api/stop"', source(name))
        self.assertNotIn('"/api/stop"', source("serve.js"))            # one call: CHAT.stop for the board, `mateStop` for Super: both ACTIONS with the same mark, both held

    def test_every_decision_of_the_hold_table_has_its_word_in_both_languages_and_the_texts_of_the_look_exist(self) -> None:
        # the page's own names of the held acts: `/api/act` actions by `describe`, the paths by CLASS_OF_PATH, plus the variants a mark says
        names = {boardacts.CLASS_OF_ACT[act][0] for act in boardacts.HOLD_ACTS} | {boardacts.CLASS_OF_PATH[path][0] for path in boardacts.HOLD_PATHS} | {"go", "send", "deny", "approve", "dismiss"}
        for language in ("en", "zh"):
            table = json.loads((CORE / f"messages.{language}.json").read_text(encoding="utf-8"))
            for name in sorted(names):
                self.assertTrue(str(table.get("waits.decide.word." + name.replace(" ", "-"), "")).strip() or name == "allow" and table.get("waits.decide.word.allow"), (name, language))
            for key in ("waits.decide.undo", "waits.decide.undo.tip", "waits.decide.sending", "waits.decide.late.reverse", "waits.decide.late.final", "waits.decide.expired", "waits.decide.cancelfail", "waits.decide.failed",
                        "waits.decide.today", "waits.decide.today.tip"):
                self.assertTrue(str(table.get(key, "")).strip(), (key, language))
        used = {key for key in re.findall(r'"(waits\.decide\.[a-z.]+)"', source("intent.js")) if not key.endswith(".")}  # "waits.decide.word." is the start of the word's key
        english = json.loads((CORE / "messages.en.json").read_text(encoding="utf-8"))
        for key in sorted(used):
            self.assertIn(key, english, key)

    def test_the_stamp_and_the_card_around_it_have_one_look_in_the_style_sheet(self) -> None:
        css = source("page.css")
        for need in (".dz .stamp", ".dz .urng", ".dz-yes", ".dz-no", ".dz-box>.seal", ".dz-edge", ".dec-tray", "@keyframes dz-seal", "prefers-reduced-motion"):
            self.assertIn(need, css, need)
        self.assertRegex(css, r"\.dz svg\{display:inline-block;width:14px;height:14px")   # the page's own `svg{width:100%}` must not size the tick and the ring


if __name__ == "__main__":
    unittest.main()
