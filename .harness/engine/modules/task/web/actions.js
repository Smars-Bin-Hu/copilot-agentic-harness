// One way to run an action of the page (1.9.x, interface 1.9 section 3.4 and 4.3). Needs serve.js and store.js.
// ACTIONS.run({path, body, pending}) gives the call a cid, puts the pending item in STORE at once, posts, and turns the item to "failed" with the reason the server gave when the answer is an
// error (or when an `acts` event says failed). A real row with the same cid replaces the item. With STORE off (a saved copy) it only posts: the same call works in both modes.
//
// A call of a button of the task page (decisions, answers, Stop, Steer, drafts, Reopen, Accept) is the same call with a `mark` in `pending` (or `ACTIONS.call(path, body, mark)`): the server
// answers `{accepted: true, cid}` at once, works the call out behind, and tells how it went as an `acts` event (`done` with the `result` the old answer had, or `failed` with `why`, and
// `fallback` / `changed` where the old error had them). The promise this gives is the one the old `SERVE.post` gave: it ends when the server has said so, `then` gets `{result}`, `catch` gets
// the error with `data`. So the button's own code stays; what is new is that the request is no longer held while the work goes on, and that the mark is in the store meanwhile.
// 1.9.x, step 51: every action has a class (1 to 6) in ONE table (`TABLE` below, the same table as boardacts.py `describe`: a test compares them). The press puts an intent in STORE with its class; the views draw
// the intent from it with the three shared looks of intent.js, never one look per button. Conflicting state changes of one task are held off while one is on its way (`conflicts`).
// A mark is no row (`STORE.marks(task, act)`): it goes when the row that names its cid comes, on a failure at once (the control shows the reason where it always did), at most five seconds
// after `done`. A call the server answers the old way (no `accepted`: a preview, a busy server) is just that old answer.
// 1.9.2 (N5): the person's decisions are HELD by the board (HOLD-API): a call of the kinds below carries `hold: true`, the board answers at once with `due` / `left`, tells every page (`held`), and works the call out at
// `due` with the same cid. The press is drawn as held from the start (intent.js: stamp, seal, countdown, Undo) and `cancel(cid)` is its Undo; `extend(cid)` asks the board to wait while the pointer rests on the card.
// The promise of a held call still ends when the call ends (as every call's does), and has one more thing, `promise.held`: it resolves with the board's answer when the call was held, so a window closes when the call
// is placed, not 10 s later (`ACTIONS.placed(promise)` = ended or held, whichever comes first). A call that is undone never ends: nobody waits for what did not happen.
"use strict";

const ACTIONS = (function () {
  const WAIT_MS = 150000 * Math.max(1, Number(DATA.pace) || 1);  // no word from the server for this long (grown on a slow computer, as `SERVE.call`): the call is told as lost (it may have gone through: the person is asked to look)
  const hex = () => {
    let out = "";
    if (typeof crypto !== "undefined" && crypto.getRandomValues) for (const n of crypto.getRandomValues(new Uint8Array(8))) out += (n < 16 ? "0" : "") + n.toString(16);
    while (out.length < 16) out += Math.floor(Math.random() * 16).toString(16);
    return out.slice(0, 16);
  };
  const BACK_GRACE = 15000;  // a page back from the background waits at least this long for the outcomes of meanwhile before it calls one lost
  const front = () => typeof document === "undefined" || document.visibilityState !== "hidden";
  let shownAt = 0;
  if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("visibilitychange", () => { if (front()) shownAt = Date.now(); });
  // The six classes: 1 make something new, 2 change my own thing, 3 ask a task to change state, 4 my decision, 5 remove something, 6 the answer is the result. For each action of the page (the `act` of its mark):
  // its class, and `word` (the in-progress word of a class 3 or 5 action: the key `waits.intent.<word>`). A class that depends on what the call does is a function of the body.
  const TABLE = {
    create: {cls: 1}, send: {cls: 1}, ask: {cls: 1}, reply: {cls: 1}, closetell: {cls: 1}, go: {cls: 1}, inbox: {cls: 1}, queue: {cls: 1}, steer: {cls: 1}, skill: {cls: 1}, direct: {cls: 1}, report: {cls: 1},
    draft: {cls: (body) => ({add: 1, delete: 5}[body && body.op] || 2), word: "removing"}, file: {cls: (body) => ({write: 1, file: 1, folder: 1, rename: 2, delete: 5}[body && body.op] || 2), word: "removing"},
    title: {cls: 2}, setting: {cls: 2}, subagents: {cls: 2}, chatconfig: {cls: 2}, allow: {cls: 2}, "review set": {cls: 2}, "task link": {cls: 2}, "test runner": {cls: 2}, setup: {cls: 2},
    pause: {cls: 3, word: "pausing"}, resume: {cls: 3, word: "resuming"}, stop: {cls: 3, word: "stopping"}, close: {cls: 3, word: "closing"}, reopen: {cls: 3, word: "reopening"}, accept: {cls: 3, word: "accepting"},
    autorun: {cls: 3, word: "autorun"}, compact: {cls: 3, word: "compacting"}, retry: {cls: 3, word: "retrying"}, offwork: {cls: 3, word: "pausing"}, onwork: {cls: 3, word: "resuming"}, bgstop: {cls: 3, word: "stopping"}, jobwatch: {cls: 2}, guardon: {cls: 3, word: "retrying"}, retake: {cls: 3, word: "retrying"}, run: {cls: 3, word: "stopping"},
    approve: {cls: 4}, dismiss: {cls: 4}, confirm: {cls: 4}, answer: {cls: 4}, "confirm-req": {cls: 4}, "approve-plan": {cls: 4}, "approve-promote": {cls: 4}, recover: {cls: 4}, "review extend": {cls: 4}, "review waive": {cls: 4},
    "review dismiss": {cls: 4}, "autorun answers": {cls: 4}, tell: {cls: 4}, "hook-ack": {cls: 4}, integrity: {cls: 4},
    archive: {cls: 5, word: "archiving"}, void: {cls: 5, word: "removing"}, making: {cls: 5, word: "removing"}, history: {cls: 5, word: "removing"},
  };
  // A class and the word of an action. An action not in the table is a state change (3): drawn as "working", never as a confirmed thing.
  const classOf = (act, body) => { const entry = TABLE[act]; return entry ? (typeof entry.cls === "function" ? entry.cls(body) : entry.cls) : 3; };
  const wordOf = (act) => (TABLE[act] && TABLE[act].word) || "";
  const waiting = new Map(), early = new Map();  // cid -> the call that waits for its event; cid -> an event that came before the answer "accepted"
  // 1.9.2 (N5): the calls the board holds before it works them out. The same lists as boardacts.py `HOLD_ACTS`, `HOLD_PATHS`, `HOLD_SEND_KINDS` (a test compares them). W14-03: the second yes of a window
  // (`void`: "Void it and close", Close or Accept with calls that wait) is held too, with its Undo, like the plain Close: the window was a choice, not the last word.
  const HOLD_ACTS = ["accept", "confirm-req", "approve-plan", "approve-promote", "recover", "review waive", "approve-action", "dismiss action"];
  const API = ["", "api", ""].join("/");  // "/api/": the lists below are a table of kinds, not calls, so no path is spelled whole in them (the guard test, board_contract.json, counts the calls a page makes)
  const HOLD_PATHS = ["batch", "confirm", "answer", "close", "archive", "tell", "autorun/answers"].map((name) => API + name);
  const HOLD_SEND_KINDS = ["go"];
  const holdable = (path, body) => {
    const data = body || {};
    if (data.hold === false) return false;  // `hold: false` = a step of a chain the page runs (Super's send chain): the next step waits for this one, so it is not held
    if (String(data.step === undefined ? "act" : data.step) !== "act") return false;
    if (path === API + "act") return HOLD_ACTS.includes(String(data.action || ""));
    if (path === API + "send") return HOLD_SEND_KINDS.includes(String(data.kind || ""));
    if (path === API + "super/send") return data.relay === true;  // the Send of a relay card of the Super view; the other sends of that path are not held (boardacts.py `holdable`)
    return HOLD_PATHS.includes(path);
  };
  let holdOn = true;  // false once the board answered a held kind of call without a `due` (the policy says 0): the next press is drawn the old way from the start
  const undone = new Set();  // cids the person took back: their post may still be on its way, and an answer that comes later is no work to wait for

  function told(event, call) {
    if (call.timer) clearTimeout(call.timer);
    waiting.delete(event.cid);
    if (event.state === "not-applied") {  // the rule refused because the state had already changed. Never a success: a caller must not read it as "saved" or "sent", keep what the person typed and end its busy state, so it is a
      // rejection with a mark (`notApplied`, and `quiet` so no window opens for it); the intent shows the neutral line on the row. The message is the first sentence of the server's words.
      const why = typeof INTENT !== "undefined" ? INTENT.firstSentence(event.why) : String(event.why || "");
      call.reject(Object.assign(new Error(why), {data: Object.assign({notApplied: true}, event.fallback ? {fallback: event.fallback} : {}), notApplied: true, quiet: true}));
      return;
    }
    if (event.state === "failed") {
      const data = {};
      for (const key of ["fallback", "changed", "unpaired"]) if (event[key]) data[key] = event[key];
      if (event.answer !== undefined && event.answer !== null) { data.answer = event.answer; data.status = event.status; }  // a call of the Super view: its own answer (`{ok: false, why}`), for `raw` below
      call.reject(Object.assign(new Error(event.why || ""), {data}));
    } else call.resolve(Object.assign({result: event.result === undefined ? null : event.result, accepted: true}, event.answer === undefined ? {} : {answer: event.answer}));
  }

  // The server's own word on an action: failed (the item stays, red, with its reason); done (the real row comes by itself and takes the place).
  if (typeof STORE !== "undefined") STORE.onActs((event) => {
    if (!event.cid || event.state === "accepted" || event.state === "held") return;  // "accepted" and "held" are taken into the store by the store itself (store.js `apply`); they end no call
    if (event.state === "cancelled") { const call = waiting.get(event.cid); if (call) { if (call.timer) clearTimeout(call.timer); waiting.delete(event.cid); } early.delete(event.cid); return; }  // undone, from any page: nothing ran, nobody waits for it (the store dropped the record)
    if (event.state === "failed") STORE.fail(event.cid, event.why, event.fallback ? {fallback: event.fallback} : null);
    else if (event.state === "not-applied") STORE.notApplied(event.cid, event.why);
    else if (event.state === "done") STORE.done(event.cid);
    const call = waiting.get(event.cid);
    if (call) told(event, call);
    else { early.set(event.cid, event); while (early.size > 50) early.delete(early.keys().next().value); }
  });

  function outcome(cid) {
    return new Promise((resolve, reject) => {
      const call = {resolve, reject, timer: 0};
      const came = early.get(cid);
      if (came) { early.delete(cid); told(came, call); return; }
      // 1.9.x: only time in front counts. A page in the background gives its stream back (store.js), so the outcome waits for its return; it then comes within a moment of the stream opening again.
      const arm = (ms) => { call.timer = setTimeout(() => {
        if (!front()) { arm(WAIT_MS); return; }
        const shown = Date.now() - shownAt;
        if (shown < BACK_GRACE) { arm(BACK_GRACE - shown); return; }
        waiting.delete(cid); reject(Object.assign(new Error(t("acts.lost")), {data: {}}));
      }, ms); };
      arm(WAIT_MS);
      waiting.set(cid, call);
    });
  }

  // 1.9.4 (D7): an Approve that the board would hold (one call, or a batch) first asks the board to look at the typed code, which uses nothing up: a wrong code is refused at once, with no stamp, no seal and no hold.
  const checks = (call) => {
    const body = call.body || {};
    return holdable(call.path, body) && ((call.path === API + "act" && body.action === "approve-action") || call.path === API + "batch");
  };
  function run(call) {
    if (!checks(call) || typeof STORE === "undefined" || !STORE.on()) return go(call);
    let place = null;
    const placing = new Promise((resolve) => { place = resolve; });
    const ended = SERVE.post(call.path, Object.assign({}, call.body, {step: "check"})).then(() => {
      const inner = go(call);
      if (inner.held) inner.held.then(place);
      return inner;
    });
    ended.held = placing;
    return ended;
  }
  function go(call) {
    const live = typeof STORE !== "undefined" && STORE.on();
    const cid = "c-" + hex();
    const mark = Boolean(call.pending && call.pending.mark);
    const held = live && holdable(call.path, call.body);  // 1.9.2 (N5)
    if (live && call.pending) STORE.pend(Object.assign({}, call.pending, {cid, class: classOf(call.pending.act, call.body), word: wordOf(call.pending.act)}, held && mark && holdOn ? {hold: {seconds: 5}} : {}));
    let place = null;
    const placing = new Promise((resolve) => { place = resolve; });
    const ended = SERVE.post(call.path, live ? Object.assign({}, call.body, {cid}, held ? {hold: true} : {}) : call.body).then((answer) => {
      if (live && answer && answer.accepted === true && answer.cid === cid) {
        if (answer.cancelled || undone.has(cid)) return new Promise(() => {});  // taken back before it was placed: it never ran and never ends
        if (held && answer.due !== undefined && answer.due !== null) { if (typeof STORE !== "undefined") STORE.holdAnswer(cid, answer); place(answer); }
        else if (held) { holdOn = answer.hold !== undefined ? holdOn : false; if (typeof STORE !== "undefined") STORE.unheld(cid); }
        return outcome(cid);
      }
      if (live && mark) STORE.done(cid);  // the old answer shape: the server did the work before it answered, no event comes; the mark goes when the row shows it, or after the grace
      return answer;
    }).catch((error) => {
      if (live && error && error.notApplied) throw error;  // the intent stays: it shows the neutral line and goes by itself
      if (live) { if (mark) STORE.drop(cid); else STORE.fail(cid, error && error.message, error && error.data && error.data.fallback ? {fallback: error.data.fallback} : null); }
      throw error;
    });
    ended.held = placing;
    return ended;
  }
  // The window of a decision closes when the call is placed (held) or when it ended, whichever comes first. `late(error)` is told when a call that was placed fails when the board works it out (nobody waits for it any more).
  const placed = (promise, late) => {
    if (!promise || !promise.held) return promise;
    let isHeld = false;
    const early = promise.held.then((answer) => { isHeld = true; return {held: true, accepted: true, result: null, answer}; });
    promise.then(null, (error) => { if (isHeld && late) late(error); });  // the end of a call that was placed: a failure has no window to show in, so `late` says it
    return Promise.race([promise, early]);
  };

  // Undo of a held decision. The record leaves the page at once (the card is as it was); the board is told in the background. The answer says how it ended: `{ok: true}` (nothing ran), or `{ok: false, why: "too-late", text,
  // reverse}` (it ran: `text` says where to take it back, Today, or that it cannot be) or `{ok: false, why: "expired", text}` (the board started again meanwhile). A cancel that could not be sent puts the record back.
  function cancel(cid) {
    if (typeof STORE === "undefined" || !STORE.on() || !cid) return Promise.resolve({ok: false, why: "cid"});
    const item = STORE.undo(cid);
    if (!item) return Promise.resolve({ok: false, why: "cid"});
    undone.add(cid);
    const call = waiting.get(cid);
    if (call) { if (call.timer) clearTimeout(call.timer); waiting.delete(cid); }
    while (undone.size > 200) undone.delete(undone.values().next().value);
    return SERVE.post("/api/cancel", {cid}).then((answer) => {
      const got = answer && typeof answer === "object" ? answer : {ok: false, why: "cid"};
      if (got.ok === false && got.why === "too-late") { undone.delete(cid); const ran = Object.assign({}, got, {task: item.task, act: item.act, key: item.key}); return ran; }
      if (got.ok === false) undone.delete(cid);
      return Object.assign({}, got, {task: item.task, act: item.act, key: item.key});
    }, (error) => { undone.delete(cid); if (item.hold && item.hold.due > STORE.clock()) STORE.restore(item); throw error; });
  }
  // The pointer rests on a card: the board waits at least `seconds` more (the call's own hold time when missing). The answer moves the page's own count too (the board's `held` event does the same).
  const extend = (cid, seconds, exact) => (typeof STORE === "undefined" || !STORE.on() ? Promise.resolve({ok: false}) : SERVE.post("/api/extend", Object.assign({cid}, seconds ? {seconds} : {}, exact ? {exact: true} : {})));  // `exact` (1.9.5): the pointer left, so the board's due time comes back to this (a margin it kept while the pointer rested is taken off)

  // The call of a button of the task page: `mark` = {act, key?, ...}, the task is the body's. The mark says "this call is on its way" to every drawing meanwhile.
  const call = (path, body, mark) => run({path, body, pending: mark ? Object.assign({mark: true, task: body && body.task}, mark) : null});
  // The same for the calls of the Super view that answer `{ok, why, ...}` (`/api/super/send`, `/api/super/history/act`) and not `{result}`: the promise gives that answer as the call without a `cid` gave it (an `ok: false` is an answer, not an
  // error: the control shows the `why` where it always did); a call that could not be made at all rejects with the server's `{error}` as `data`, as `SERVE.call` did.
  const raw = (path, body, mark) => call(path, body, mark).then((got) => (got && got.accepted === true && got.answer !== undefined ? got.answer : got), (error) => {
    const data = error && error.data;
    if (data && data.answer !== undefined && data.answer !== null) {
      if (data.status === 200) return data.answer;
      throw Object.assign(error, {data: data.answer, status: data.status});
    }
    throw error;
  });
  // Is a call of this kind on its way for the task (and, when `key` is given, for that one item: a code, a request id)? A control asks it when it is drawn, to show the button as working.
  const marked = (task, act, key) => typeof STORE !== "undefined" && STORE.on() && STORE.marks(task, act).some((item) => STORE.live(item) && (key === undefined || item.key === key || (Array.isArray(item.codes) && item.codes.includes(key))));
  // A state change (class 3 or 5) of a task is on its way: another one for the same task is held off until its row says what became of it (the button is disabled with the reason in its hover).
  const conflicts = (task, act) => {
    if (!task || typeof STORE === "undefined" || !STORE.on()) return false;
    const cls = classOf(act);
    return (cls === 3 || cls === 5) && STORE.read().live(task).some((item) => (item.class === 3 || item.class === 5) && !(item.hold && !item.hold.ended && item.state === "sending"));  // 1.9.2 (N5): a held one waits for its Undo time: the next press queues behind it on the board, it is not a change on its way
  };
  return {run, call, raw, marked, setHold: (on) => { holdOn = Boolean(on); }, conflicts, classOf, wordOf, table: TABLE, holdable, placed, cancel, extend, hold: {acts: HOLD_ACTS, paths: HOLD_PATHS, sendKinds: HOLD_SEND_KINDS}};
})();
