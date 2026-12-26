// One state of the board in the browser (1.9.x, interface 1.9 sections 3, 4, 5): the rows of the tasks, kept once, and the numbered changes that move them.
// Needs serve.js (SERVE.wire: the pairing wait and the header). Only a page the server sends with `core: "hub"` in its data does anything; a page saved as a file
// has no STORE: `STORE.on()` is false and no request is ever made.
//   The outermost page opens POST /api/stream and reads lines. A line `ev` is taken only when its seq is the one held plus 1; an older one is dropped; a gap, `resync` or a new epoch
//   connects again. A stream that cannot open, breaks or is silent for 30 s changes to the long poll POST /api/state; the stream is tried again every 60 s.
//   A page in an iframe asks the outer page with postMessage and gets the lines the same way.
//   Side topics (boardtopics.py): `super` (the Super queue and talk), `live:<name>` (a Live tab) and `ready`, `ready:live` (the Enter checks answer: READY.fetch in readyui.js reads it) and `skillpins` (2.0: the names pinned for the `/ Skill` menu, `line.pins`; dock.js and reply.js listen with STORE.onSide) and `flows` (2.0: the dot of the Automation button, `line.flows`; auto.js) are asked for with STORE.want(topic, on); the stream then opens again with the new list.
//   `task:<name>` (a task page): one small line when that task changed (the hub's mark, the row's v, the stream file, the chat link); the page asks for its parts only then (desk.js). Their lines have
//   no number (they are made for this reader, not events of the hub), so they never move `seq` and never make a gap. STORE.sideOk(topic) says whether the stream carries a topic now (the stream is
//   up and the first line of that topic came): then the page does not poll for it; else it polls as before.
//   The intent layer (step 51): what the person did and the server has not confirmed lives only here, as one kind of record {cid, task, action, class, look, at, state, by, ...}: a New task, a message, a button
//   of a task. State: sending (pressed here) -> accepted (the server took it) -> done | failed | not-applied (the rule refused because the state had already changed), a mark may be told lost. A press in
//   this page puts a record at once (`pend`); an `accepted` event puts one for a call of another tab or of the super agent (`accepted`); the same cid is one record. It goes when the row that carries its cid
//   arrives, or at the end of its outcome. It is never sent back as a fact. Every view reads the confirmed rows and the intents on each row through ONE function, `read()`; no view merges on its own.
"use strict";

const STORE = (function () {
  const IDLE = 30000, RETRY = 60000, WAIT = 20, BACK = 5000, LINE = 1 << 20, TOPICS = ["rows", "acts"], MAX_SIDE = 9, GRACE = 5000, REPORT_EVERY = 30000;
  let on = false, framed = false, epoch = "", seq = 0, link = "down";
  let byName = {}, order = [], meta = {}, intents = [];
  // The look of an intent comes from its class (1 to 6): the three shared looks of intent.js (shadow, progress, sent) and the two that are not a look of their own (own: the new value, with a small "saving"; where: progress where the answer will appear).
  const LOOK = {1: "shadow", 2: "own", 3: "progress", 4: "sent", 5: "progress", 6: "where"};
  const LIVE = ["sending", "accepted", "done"], NOTE_MS = 6000, REMOTE_MS = 160000 * Math.max(1, Number(DATA.pace) || 1);  // NOTE_MS: how long the neutral "not applied" line stays
  const watchers = [], actors = [], windows = [], sideWatchers = [];
  const mine = new Set(), winWants = new Map(), sideSeen = {}, sideData = {super: null, ready: null, "ready:live": null, skillpins: null, flows: null};
  let openSig = "", resubTimer = null;
  let queued = false;

  // ---- what the page reads -------------------------------------------------------------------------------------------------------------------------------------------
  // The confirmed rows only (a pending item is no row); `read()` below is what a view draws from.
  const rows = () => order.map((name) => byName[name]).filter(Boolean);
  const get = (name) => byName[name] || null;
  // Is this intent still on its way (draws its look, holds its conflicting buttons)? An ended one (failed, not-applied, lost) only tells how it ended.
  const isLive = (item) => Boolean(item) && LIVE.includes(item.state);
  // What a view draws: the confirmed rows (the same objects while nothing changed), and the intents of each row. One reader for List, Lobby, Super and the task page: a view never puts a pending item in a row by itself.
  //   rows      the confirmed rows, in order
  //   partial   the hub's first picture holds the open tasks only (`meta.extra.partial`): the closed ones are still loading, so no count of them is drawn
  //   ver       a short text that changes when any intent changes state or goes
  //   of(name)  the intents on that task (a call for several tasks is on each of them), oldest first
  //   sig(name) a short text that changes when the intents of that task change (a view's own signature of a row adds it)
  //   shadows   the intents that are a thing not made yet (class 1, not a mark): a New task, a message of this page
  //   making(list) the "Being created" entries: `list` (the server's `making`, default the store's own) and those of this page's New task that the server has not listed yet, nor made a row of
  const NONE = Object.freeze([]);
  let rev = 0, cache = null;
  function madeOf(item) {
    const failed = item.state === "failed";
    return {name: item.name, kind: item.kind || "", since: item.since, stage: failed ? "refused" : "asking", stage_since: item.since, slow: false, error: failed ? item.why || "" : "", warn: "", cid: item.cid, pending: true, form: item.form};
  }
  function read() {
    if (cache) return cache;
    const confirmed = rows(), byTask = new Map();
    const put = (task, item) => { if (!task) return; const list = byTask.get(task); if (list) list.push(item); else byTask.set(task, [item]); };
    for (const item of intents) { put(item.task, item); if (Array.isArray(item.tasks)) for (const name of item.tasks) if (name !== item.task) put(name, item); }
    const names = new Set(order.filter((name) => byName[name]));
    const shadows = intents.filter((item) => !item.mark);
    cache = {rev, partial: Boolean(meta.extra && meta.extra.partial), ver: intents.map((item) => item.cid + ":" + item.state).join(","), rows: confirmed, shadows, of: (name) => byTask.get(name) || NONE, live: (name) => (byTask.get(name) || NONE).filter(isLive),
      sig: (name) => (byTask.get(name) || NONE).map((item) => item.cid + ":" + item.state + ":" + item.class).join(","),
      making: (list) => {
        const served = Array.isArray(list) ? list : meta.making || [];
        const cids = new Set(served.map((one) => one && one.cid).filter(Boolean));
        const mine = shadows.filter((item) => item.act === "create" && !cids.has(item.cid) && !(item.state !== "failed" && names.has(item.name))).map(madeOf);
        return served.concat(mine);
      }};
    return cache;
  }
  // The marks of a task: calls the person made on it that the server has not finished (approve, answer, stop ...). `act` narrows to one kind. A control draws its own pending look from them, so a drawing
  // made while the call runs (the stream moved, another frame) still shows the button as working.
  const marks = (task, act) => intents.filter((item) => item.mark && (item.task === task || (Array.isArray(item.tasks) && item.tasks.includes(task))) && (!act || item.act === act));  // `tasks`: one call for several (Archive)
  const watch = (fn) => { if (typeof fn === "function") watchers.push(fn); };
  function changed() {
    rev++; cache = null;
    if (queued) return;
    queued = true;
    const run = () => {
      queued = false;
      for (const fn of watchers.slice()) { try { fn(rows()); } catch (error) { if (typeof console !== "undefined") console.error(error); } }
    };
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(run); else setTimeout(run, 16);
  }
  function setLink(value) { if (value !== link) { link = value; if (!framed) send({t: "link", link}); changed(); } }

  // ---- the side topics ----------------------------------------------------------------------------------------------------------------------------------------------
  const isSide = (topic) => topic === "super" || topic === "ready" || topic === "ready:live" || topic === "skillpins" || topic === "flows" || (typeof topic === "string" && (topic.indexOf("live:") === 0 || topic.indexOf("task:") === 0) && topic.length > 5);
  const sideOk = (topic) => on && link === "stream" && sideSeen[topic] === true;
  // The talk of the Super view comes as changes: scalars that differ, and for each list {ids, put} (all ids in order, the entries that are new or changed) or the whole array.
  function mergeTalk(held, delta) {
    const out = Object.assign({}, held || {});
    for (const key of Object.keys(delta)) {
      const value = delta[key];
      if (!value || Array.isArray(value) || typeof value !== "object" || !Array.isArray(value.ids)) { out[key] = value; continue; }
      const had = new Map((Array.isArray(out[key]) ? out[key] : []).map((item) => [JSON.stringify(item && item.id), item]));
      for (const item of value.put || []) had.set(JSON.stringify(item && item.id), item);
      out[key] = value.ids.map((id) => had.get(JSON.stringify(id))).filter((item) => item !== undefined);
    }
    return out;
  }
  function side(line) {
    const topic = line.topic;
    sideSeen[topic] = true;
    if (topic === "super") {
      const held = sideData.super || {queue: null, talk: null};
      sideData.super = {queue: line.queue !== undefined ? line.queue : held.queue, talk: line.talk && typeof line.talk === "object" ? mergeTalk(held.talk, line.talk) : held.talk};
    }
    if (topic === "ready" || topic === "ready:live") sideData[topic] = line.ready || null;  // the Enter checks answer, whole each time it changes
    for (const fn of sideWatchers.slice()) { try { fn(topic, topic === "super" ? sideData.super : topic === "ready" || topic === "ready:live" ? sideData[topic] : line.live, line); } catch (error) { if (typeof console !== "undefined") console.error(error); } }
  }
  function topicsNow() {
    for (const win of windows.slice()) { try { if (win.closed) { windows.splice(windows.indexOf(win), 1); winWants.delete(win); } } catch (error) { /* a window we cannot look at stays */ } }
    const extra = new Set(mine);
    for (const list of winWants.values()) for (const topic of list) extra.add(topic);
    return TOPICS.concat([...extra].sort().slice(0, MAX_SIDE));
  }
  function want(topic, add) {
    if (!on || !isSide(topic)) return;
    const had = mine.has(topic);
    if (add) mine.add(topic); else mine.delete(topic);  // what was seen stays seen until the stream opens again: it may still carry the topic (a page that lets go and asks again at once keeps its lines)
    if (had === Boolean(add)) return;
    if (framed) { wanted = 0; tell(); } else resub();
  }
  // The outer page: the list of topics changed (its own or a frame's): the stream opens again with it, from the number it holds. Not while no stream is open: the next one takes the list.
  function resub() {
    if (!on || framed || !openSig || topicsNow().join(",") === openSig) return;
    clearTimeout(resubTimer);
    resubTimer = setTimeout(() => { if (openSig && topicsNow().join(",") !== openSig) { sgen++; stop(ctl); clearTimeout(idle); openStream(false); } }, 30);
  }

  // ---- the intents (step 51; the pending items and marks of 4.3 are two of its cases) -----------------------------------------------------------------------------------
  // A press in this page: the record goes in at once. `item.class` (1 to 6) comes from the action table of actions.js; a record with no class is a state change (3).
  function pend(item) {
    if (!on || !item || !item.cid) return;
    intents = intents.filter((one) => one.cid !== item.cid);
    const cls = Number(item.class) >= 1 && Number(item.class) <= 6 ? Number(item.class) : 3;
    const hold = item.hold ? holdOf(Number(item.hold.seconds) || HOLD_GUESS / 1000) : null;  // 1.9.2 (N5): a decision the board will hold: drawn as held from the press, counted down from a guess until the answer says `due`
    intents.push(Object.assign({}, item, {pending: true, state: "sending", hold, action: item.action || item.act || "", class: cls, look: LOOK[cls], by: "page", at: Date.now()}));
    changed();
  }
  // The server took the call (an `acts` event, state accepted). A call this page pressed is the same record, now "accepted"; a call of another tab or of the super agent puts one from the event's own fields:
  // always a mark (this page has no words or form of it), the same cid is never two records.
  function accepted(event) {
    if (!on || !event || !event.cid) return;
    const held = intents.find((one) => one.cid === event.cid);
    if (held) {
      if (held.state === "sending") held.state = "accepted";
      if (held.hold) held.hold.ended = true;  // 1.9.2 (N5): the hold is over, the board works it out now
      for (const key of ["task", "tasks"]) if (held[key] === undefined && event[key]) held[key] = event[key];
      changed();
      return;
    }
    const cls = Number(event.class) >= 1 && Number(event.class) <= 6 ? Number(event.class) : 3;
    const item = {cid: event.cid, task: String(event.task || ""), action: String(event.action || ""), act: String(event.action || ""), class: cls, look: LOOK[cls], by: event.by === "super" ? "super" : "page",
      at: Date.now(), state: "accepted", mark: true, pending: true, remote: true};
    if (Array.isArray(event.tasks) && event.tasks.length) item.tasks = event.tasks.slice(0, 50);
    intents.push(item);
    while (intents.length > 400) intents.shift();  // a flood of other pages' calls cannot grow the page
    const timer = setTimeout(() => drop(event.cid), REMOTE_MS);  // an intent whose end this page never hears of (a board that started again) does not stay
    if (timer && timer.unref) timer.unref();
    changed();
  }
  function fail(cid, why, more) {
    const item = intents.find((one) => one.cid === cid);
    if (!item) return;
    if (item.remote) { drop(cid); return; }  // the page that pressed tells the reason where the person pressed; here the row tells what became of it
    Object.assign(item, more || {}, {state: "failed", why: String(why || "")});
    changed();
  }
  // The rule refused because the state had already changed: not an error. A neutral line for a few seconds, then it goes (the row is always the real state).
  function notApplied(cid, why) {
    const item = intents.find((one) => one.cid === cid);
    if (!item) return;
    if (item.remote) { drop(cid); return; }
    if (!item.mark) { Object.assign(item, {state: "failed", unapplied: true, why: String(why || "")}); changed(); return; }  // a thing the person made (a message): never dropped, its words are in it. It stays as a failed one with its reason and Retry
    Object.assign(item, {state: "not-applied", why: String(why || "")});
    const timer = setTimeout(() => drop(cid), NOTE_MS);
    if (timer && timer.unref) timer.unref();
    changed();
  }
  // The server said `done` for a call: the mark stays until the row that carries its cid comes (`settle`), at most `GRACE` ms, so there is no moment with the old button back.
  function done(cid) {
    const item = intents.find((one) => one.cid === cid);
    if (!item || !item.mark) return;  // only a mark says done: a new task or a message stays `sending` until its real row or bubble comes
    if (item.state === "failed" || item.state === "not-applied") return;
    item.state = "done";
    if (item.hold) item.hold.ended = true;
    const timer = setTimeout(() => drop(cid), GRACE);
    if (timer && timer.unref) timer.unref();
    changed();
  }
  function drop(cid) {
    const left = intents.filter((one) => one.cid !== cid);
    if (left.length === intents.length) return;
    intents = left;
    changed();
  }
  const settle = (list) => { const cids = new Set(); for (const row of list) { if (!row) continue; if (row.cid) cids.add(row.cid); if (Array.isArray(row.cids)) for (const one of row.cids) cids.add(one); }  // `cid`: the call that made the task; `cids`: the calls that changed it
     if (cids.size) intents = intents.filter((one) => !cids.has(one.cid)); };


  // ---- the held decisions (1.9.2, N5; HOLD-API) ---------------------------------------------------------------------------------------------------------------------------
  // The board holds the person's decision for its Undo time and works it out at `due`. The page draws the press as held at once (`pend` with `hold`), takes `due`/`left` from the answer, follows the board's `held`
  // events for the calls of other tabs, the Super view and the pop-out, and asks `/api/held` whenever it has a whole picture (first load, reload, a new epoch) for what is held now and what the last start expired.
  // The record keeps its state ("sending" until the board works it out: `accepted`); `item.hold = {due, total, pausedAt, ended}` says it is held: `due` is on this page's own monotonic clock (`clock()`), so a clock that jumps cannot move a countdown; `pausedAt` is set while the pointer rests on the card (intent.js).
  const HOLD_GUESS = 5000;  // until the answer says `left`: the board's default (5 s)
  const holdOf = (seconds, left) => {
    const total = Math.max(1000, Math.round((Number(seconds) || HOLD_GUESS / 1000) * 1000));
    return {due: clock() + Math.max(0, left === undefined ? total : Number(left) * 1000), total, pausedAt: 0, ended: false, told: left !== undefined};
  };
  // The board's word on when it works the call out. 1.9.5 (U-b): the page's own due time is the truth once the board has answered the post (`told`): a later word of the board (the `held` line that follows an `extend`, which
  // carries its small margin, or another tab's) can only bring the due time closer, never move it out, and never raises `total`: the ring and the label only ever go down. A card the pointer rests on keeps its frozen
  // time (`pausedAt`: the rest is `due - pausedAt`, so a word that comes meanwhile may only shorten it).
  function setDue(item, left) {
    if (!item.hold) { item.hold = holdOf(Math.max(HOLD_GUESS / 1000, Math.ceil(left)), left); item.hold.told = true; return; }
    const hold = item.hold, wanted = clock() + Math.max(0, left) * 1000;
    if (!hold.told) {  // the first word (the answer of the post): it replaces the page's guess, either way
      hold.told = true;
      hold.due = wanted;
      if (wanted - (hold.pausedAt || clock()) > hold.total) hold.total = Math.ceil(wanted - (hold.pausedAt || clock()));
      return;
    }
    if (wanted < hold.due) hold.due = wanted;
  }
  // The answer of the post of a held call: `{accepted, cid, hold, due, left}`.
  function holdAnswer(cid, answer) {
    const item = intents.find((one) => one.cid === cid);
    if (!item || !answer || !(Number(answer.left) >= 0)) return;
    if (item.hold && !item.hold.told && Number(answer.hold) > 0) item.hold.total = Math.round(Number(answer.hold) * 1000);
    setDue(item, Number(answer.left));
    changed();
  }
  // The answer had no `due`: the board did not hold it (hold 0 in the policy, too many held, no journal): the call is worked out already, the old pending look takes the place of the held one.
  function unheld(cid) {
    const item = intents.find((one) => one.cid === cid);
    if (!item || !item.hold) return;
    item.hold = null;
    changed();
  }
  // A `held` event: the due time of a held call, again each time it moves. A call this page knows only moves its time; a call of another tab, the Super view or a page that was reloaded is a record made from the event.
  function heldEvent(event) {
    const left = Number(event.left);
    if (!event.cid || !(left >= 0)) return;
    const item = intents.find((one) => one.cid === event.cid);
    if (item) {
      if (item.state === "sending") { setDue(item, left); changed(); }
      return;
    }
    const cls = Number(event.class) >= 1 && Number(event.class) <= 6 ? Number(event.class) : 4;
    const entry = {cid: event.cid, task: String(event.task || ""), action: String(event.action || event.act || ""), act: String(event.action || event.act || ""), class: cls, look: LOOK[cls], by: event.by === "super" ? "super" : "page",
      at: Date.now(), state: "sending", mark: true, pending: true, remote: true, hold: holdOf(Math.max(HOLD_GUESS / 1000, Math.ceil(left)), left)};
    if (Array.isArray(event.tasks) && event.tasks.length) entry.tasks = event.tasks.slice(0, 50);
    if (event.behind) entry.behind = String(event.behind);
    intents.push(entry);
    while (intents.length > 400) intents.shift();
    const timer = setTimeout(() => drop(event.cid), REMOTE_MS + left * 1000);  // a call whose end this page never hears of does not stay
    if (timer && timer.unref) timer.unref();
    changed();
  }
  // The person pressed Undo: the record leaves at once (the card is as it was). The record is given back so a cancel that could not be sent can put it back (`restore`).
  function undo(cid) {
    const item = intents.find((one) => one.cid === cid);
    if (!item) return null;
    intents = intents.filter((one) => one.cid !== cid);
    changed();
    return item;
  }
  const intentOf = (cid) => intents.find((one) => one.cid === cid) || null;
  const heldNow = () => intents.filter((one) => one.mark && one.hold && one.state === "sending" && !one.hold.ended && one.by !== "super");  // the person's holds on this page, a reloaded page's too, for Ctrl/Cmd+Z (the Super agent's own presses are its own)
  function restore(item) {
    if (!item || intents.some((one) => one.cid === item.cid)) return;
    intents.push(item);
    changed();
  }
  // The held decisions as the board lists them (`/api/held`): each entry is a record of its own, whoever pressed it; the entries a former list made are replaced. `expired`: the decisions the last start did not run.
  let expiredText = [];
  function holds(answer) {
    if (!answer || answer.ok === false) return;
    const list = Array.isArray(answer.held) ? answer.held : [];
    const ids = new Set(list.map((one) => one && one.cid));
    const before = intents.length;
    intents = intents.filter((one) => !(one.hold && one.state === "sending" && one.remote && !ids.has(one.cid)));  // a hold that is not listed any more ran, or was undone: its events say how it ended
    for (const one of list) { if (one && one.cid) heldEvent(Object.assign({}, one, {action: one.act || one.action})); }
    expiredText = (Array.isArray(answer.expired) ? answer.expired : []).filter((one) => one && one.cid);
    if (intents.length !== before) changed();
    for (const fn of holdWatchers.slice()) { try { fn(expiredText); } catch (error) { /* a listener must not stop the page */ } }
  }
  const holdWatchers = [];
  function syncHold() {
    if (!on || typeof SERVE === "undefined" || typeof SERVE.call !== "function") return;
    try { SERVE.call("/api/held", {}, 20).then(holds, () => {}); } catch (error) { /* the next whole picture asks again */ }
  }

  // ---- the numbers (section 5) ---------------------------------------------------------------------------------------------------------------------------------------
  function adopt(next, snap) {
    const other = Boolean(epoch) && next.epoch !== epoch;
    epoch = String(next.epoch || ""); seq = Number(next.seq) || 0;
    byName = {}; order = [];
    const given = (snap && snap.rows) || {};
    const names = Array.isArray(given) ? given.map((row) => row.name) : Object.keys(given);
    for (const name of snap && Array.isArray(snap.order) ? snap.order : names) { const row = Array.isArray(given) ? given.find((one) => one.name === name) : given[name]; if (row) { byName[name] = row; order.push(name); } }
    meta = {};
    for (const key of ["hidden", "making", "extra"]) if (snap && snap[key] !== undefined) meta[key] = snap[key];
    intents = intents.filter((item) => !item.remote || (item.hold && item.state === "sending"));  // a whole picture replaces what came in lines (a hold of another page stays until the board's list, asked for right after, says whether it is still held): the end of another page's call may have been missed (a gap, a new epoch), so what this page knew of it is let go
    if (other) for (const item of intents) item.uncertain = true;  // another board process: what was sent may or may not have arrived; what another page was doing there is not known
    settle(Object.values(byName));
    changed();
    syncHold();  // 1.9.2 (N5): a whole picture is a first load, a reload or a new epoch: what the board holds now comes with it
  }
  // true: taken, or harmless; false: a gap (the caller connects again)
  function apply(line) {
    if (line.topic === "acts" && line.state === "held") heldEvent(line);  // 1.9.2 (N5): the due time of a held call, whoever pressed it
    if (line.topic === "acts" && line.state === "cancelled") drop(line.cid);  // an Undo, from any page
    if (line.topic === "acts" && line.state === "accepted") accepted(line);  // before the listeners: a call made in another tab, or by the super agent, is on this page's rows from this frame
    if (line.topic === "acts" || (line.topic !== "rows" && line.cid)) { for (const fn of actors.slice()) { try { fn(line); } catch (error) { /* a listener must not stop the stream */ } } }
    if (line.topic === "rows") {
      const put = line.put || {};
      for (const name of Object.keys(put)) {
        if (!order.includes(name)) order.push(name);
        byName[name] = put[name];
      }
      for (const name of line.del || []) delete byName[name];
      if (Array.isArray(line.order)) order = line.order.slice(); else order = order.filter((name) => byName[name]);
      for (const key of ["hidden", "making"]) if (line[key] !== undefined) meta[key] = line[key];
      if (line.extra && typeof line.extra === "object") {
        meta.extra = Object.assign({}, meta.extra, line.extra);
        // The hub sends `hidden` and `making` inside `extra` (everything of a build but its rows); the views read them at the top, where the first snapshot puts them.
        // Without this a task being made in another tab never showed, and one that was done stayed "being created" until the stream connected again (slow copy, 2026-11-26). null: the key is gone.
        if (line.extra.hidden !== undefined) meta.hidden = line.extra.hidden === null ? 0 : line.extra.hidden;
        if (line.extra.making !== undefined) meta.making = Array.isArray(line.extra.making) ? line.extra.making : [];
      }
      settle(Object.values(put));
    }
    changed();
  }
  // One line of the stream, the long poll or the outer page. Returns "ok", "gap" or "drop".
  function take(line) {
    if (!line || typeof line !== "object") return "ok";
    if (line.t === "hello") {
      if (!framed || line.fresh) for (const key of Object.keys(sideSeen)) delete sideSeen[key];  // a new stream says its first lines again; a hello the outer page made up from what it holds does not
      if (line.snap) {
        if (line.epoch === epoch && Number(line.seq) < seq) return "drop";  // an older picture never goes over a newer one
        adopt(line, line.snap);
      } else if (line.epoch !== epoch) return "gap";
      else if (Number(line.seq) < seq) return "gap";
      return "ok";
    }
    if (line.t === "link") { if (framed) { link = line.link === "poll" || line.link === "down" ? line.link : "stream"; changed(); } return "ok"; }
    if (line.t !== "ev") return "ok";
    if (isSide(line.topic)) { side(line); return "ok"; }  // no number: it neither moves `seq` nor leaves a gap
    const n = Number(line.seq);
    if (!(n > 0) || n <= seq) return "drop";
    if (n !== seq + 1) return "gap";
    seq = n;
    apply(line);
    return "ok";
  }

  // ---- the outer page hands lines to its iframes ---------------------------------------------------------------------------------------------------------------------
  function send(msg, topic) {
    for (const win of windows.slice()) {
      if (topic && !(winWants.get(win) || []).includes(topic)) continue;  // a side line goes only to the frames that asked for that topic
      try { win.postMessage({harness: "store", msg}, location.origin); } catch (error) { windows.splice(windows.indexOf(win), 1); winWants.delete(win); }
    }
  }
  const hello = () => ({t: "hello", epoch, seq, snap: Object.assign({rows: byName, order: order.slice()}, meta)});
  const forward = (line, result) => { if (windows.length && result === "ok" && line.t === "ev") send(line, isSide(line.topic) ? line.topic : ""); };

  // ---- the connection ------------------------------------------------------------------------------------------------------------------------------------------------
  let sgen = 0, pgen = 0, ctl = null, pctl = null, idle = null, retry = null, polling = false, again = 0, wanted = 0, hold = null;
  // The board's timers (the file watch, the light build, the safety-net scan) run only while a page is connected and in front: every request of the stream says which page this is and whether it is in front,
  // and a change of that is told to /api/look. A page that comes to the front makes the board build once.
  const PAGE = Math.random().toString(36).slice(2, 12) + Date.now().toString(36).slice(-4);
  const front = () => typeof document === "undefined" || document.visibilityState !== "hidden";
  // What the page measures about itself, for the board's meter: long tasks (where the browser has the observer) and how late stream lines come. Numbers only, taken and cleared by `report()`, which rides on
  // requests the page makes anyway (the stream and state bodies, /api/look). Lateness is the line's age on arrival (the page's clock against the line's `ts`) minus the smallest age seen on this connection, so the
  // difference between the page's clock and the board's cancels; it shows how much later than its best a line came. A browser without the observer reports no long tasks.
  let pg = {lt: 0, ltsum: 0, ltmax: 0, lag: 0, lagsum: 0, lagmax: 0}, ageLow = Infinity;
  const clock = () => (typeof performance !== "undefined" && performance.now ? performance.now() : Date.now());
  let measuring = false;  // `start` sets it only when the board says its meter is on (`meter` in the page's data): with it off the page watches nothing, keeps no number and starts no timer
  function measure() {
    measuring = true;
    try {
      if (typeof PerformanceObserver === "function" && PerformanceObserver.supportedEntryTypes && PerformanceObserver.supportedEntryTypes.indexOf("longtask") >= 0) {
        new PerformanceObserver((list) => { for (const entry of list.getEntries()) { pg.lt++; pg.ltsum += entry.duration; if (entry.duration > pg.ltmax) pg.ltmax = entry.duration; } }).observe({type: "longtask", buffered: false});
      }
    } catch (error) { /* no observer: no long tasks */ }
    if (!framed) { const timer = setInterval(reportLater, REPORT_EVERY); if (timer && timer.unref) timer.unref(); }
  }
  function lateness(line) {
    if (!measuring || !line || line.t !== "ev" || typeof line.ts !== "number") return;
    const age = clock() - line.ts;  // the page's clock minus the board's: wrong by the skew, the same wrong for every line of a connection
    if (age < ageLow) ageLow = age;
    const late = age - ageLow;
    pg.lag++; pg.lagsum += late; if (late > pg.lagmax) pg.lagmax = late;
  }
  function report() {
    const out = pg;
    if (!out.lt && !out.lag) return undefined;
    pg = {lt: 0, ltsum: 0, ltmax: 0, lag: 0, lagsum: 0, lagmax: 0};
    for (const key of Object.keys(out)) out[key] = Math.round(out[key]);
    return out;
  }
  let lookNo = 0;  // 1.9.x: each word of this page about being in front has a number, so the board drops one that arrives after a newer one (two looks are two requests, and a busy board may answer them out of order)
  const body = (full, topics) => Object.assign({topics: topics || TOPICS, since: full ? 0 : seq, epoch: full ? "" : epoch, page: PAGE, visible: front(), n: ++lookNo}, withReport());
  function withReport() { const found = report(); return found ? {pg: found} : {}; }
  function lookNow() {
    if (!on || framed || typeof fetch !== "function" || typeof SERVE === "undefined" || !SERVE.wire) return;
    try { SERVE.wire("/api/look", Object.assign({page: PAGE, visible: front(), n: ++lookNo}, withReport())).catch(() => {}); } catch (error) { /* the next change tries again */ }
  }
  // A page that stays on one stream for hours has no other request to carry its numbers: while it is in front and has something to say, /api/look says it every 30 s (the same state, so the board counts no new look).
  function reportLater() {
    if (!on || framed || !front() || (!pg.lt && !pg.lag)) return;
    lookNow();
  }
  const stop = (c) => { try { if (c) c.abort(); } catch (error) { /* gone already */ } };
  // 1.9.x: a page in the background gives its connection back. A browser opens at most six connections to one board, and every page held one stream: a seventh tab could not load and every
  // button of the others waited for a free connection. PARK_AFTER ms after the page went to the background its stream (or long poll) is closed; when it comes to the front it opens again from the number it
  // holds, so the events of meanwhile (the outcome of a call the person made included) come in order. The board does no work for a page that is not in front anyway.
  const PARK_AFTER = 5000;
  let parked = false, parkTimer = 0;
  function park() {
    parkTimer = 0;
    if (!on || framed || front() || parked) return;
    parked = true;
    sgen++; pgen++; polling = false;
    stop(ctl); stop(pctl); clearTimeout(idle); clearTimeout(retry);
    openSig = "";
    for (const key of Object.keys(sideSeen)) delete sideSeen[key];
    setLink("down");
  }
  function onVisibility() {
    clearTimeout(parkTimer); parkTimer = 0;
    if (!front()) { if (!framed) parkTimer = setTimeout(park, PARK_AFTER); return; }
    if (parked) { parked = false; again = 0; openStream(false); }
  }

  function streamFailed(mine) {
    if (mine !== sgen) return;
    sgen++; clearTimeout(idle); stop(ctl);
    openSig = "";
    for (const key of Object.keys(sideSeen)) delete sideSeen[key];
    if (link === "stream") link = "down";
    startPoll();
    clearTimeout(retry); retry = setTimeout(openStream, RETRY);
    changed();
  }
  function openStream(full) {
    if (parked) return;  // in the background: it opens again when the page comes to the front
    if (!on || framed || typeof fetch !== "function" || typeof SERVE === "undefined" || !SERVE.wire) { if (on && !framed) setLink("down"); return; }
    const mine = ++sgen;
    const topics = topicsNow();
    openSig = topics.join(",");
    stop(ctl); clearTimeout(idle); clearTimeout(retry);
    ctl = typeof AbortController === "function" ? new AbortController() : null;
    const quiet = () => { clearTimeout(idle); idle = setTimeout(() => streamFailed(mine), IDLE); };
    const reconnect = (fullAgain) => {  // the protocol asks for it: at once, but not for ever
      if (++again > 5) return streamFailed(mine);
      sgen++; stop(ctl); clearTimeout(idle);
      openStream(fullAgain);
    };
    quiet();
    ageLow = Infinity;  // a new connection is measured against its own first line
    SERVE.wire("/api/stream", body(full, topics), ctl ? ctl.signal : undefined).then((response) => {
      if (mine !== sgen) return;
      if (!response.ok || !response.body || !response.body.getReader) throw new Error("no stream");
      const reader = response.body.getReader(), decoder = new TextDecoder();
      let buffer = "";
      const handle = (text) => {
        let line;
        try { line = JSON.parse(text); } catch (error) { return true; }  // one bad line is one bad item
        if (line && line.t === "resync") { reconnect(true); return false; }
        const result = take(line);
        lateness(line);
        if (result === "gap") { reconnect(line.t === "hello" && line.epoch !== epoch); return false; }
        if (line && line.t === "hello") { again = 0; polling = false; pgen++; stop(pctl); clearTimeout(retry); setLink("stream"); if (windows.length) send(Object.assign(hello(), {fresh: true})); }
        else if (line && line.t === "ev" && result === "ok") again = 0;
        forward(line, result);
        return true;
      };
      const pump = () => reader.read().then((chunk) => {
        if (mine !== sgen) { try { reader.cancel(); } catch (error) { /* gone */ } return; }
        if (chunk.done) return streamFailed(mine);
        quiet();
        buffer += decoder.decode(chunk.value, {stream: true});
        if (buffer.length > LINE && buffer.indexOf("\n") < 0) return streamFailed(mine);
        let at;
        while ((at = buffer.indexOf("\n")) >= 0) {
          const text = buffer.slice(0, at); buffer = buffer.slice(at + 1);
          if (text.trim() && !handle(text)) return;
        }
        return pump();
      });
      return pump();
    }).catch(() => streamFailed(mine));
  }

  function startPoll() {
    if (polling || framed) return;
    polling = true;
    const mine = ++pgen;
    if (link !== "stream") setLink("poll");
    let full = false;
    const round = () => {
      if (mine !== pgen || !polling) return;
      pctl = typeof AbortController === "function" ? new AbortController() : null;
      const ask = Object.assign(body(full), {wait: WAIT});
      full = false;
      SERVE.wire("/api/state", ask, pctl ? pctl.signal : undefined).then((response) => response.json().then((data) => {
        if (mine !== pgen) return;
        if (!response.ok || !data || data.off) throw new Error("no answer");
        if (link === "down") setLink("poll");
        if (data.snap) { if (!(data.epoch === epoch && Number(data.seq) < seq)) adopt(data, data.snap); }
        else for (const line of data.events || []) {
          const result = take(Object.assign({t: "ev"}, line));
          if (result === "gap") { full = true; break; }
          forward(line, result);
        }
        round();
      })).catch(() => {
        if (mine !== pgen) return;
        setLink("down");
        setTimeout(round, BACK);
      });
    };
    round();
  }

  // ---- the page inside a frame ---------------------------------------------------------------------------------------------------------------------------------------
  function tell() {
    try { window.parent.postMessage({harness: "want", topics: TOPICS.concat([...mine].sort())}, location.origin); } catch (error) { /* no outer page */ }
  }
  function ask() {
    tell();
    if (++wanted < 10 && link === "down") hold = setTimeout(ask, 3000);
  }
  function listen() {
    if (typeof addEventListener !== "function") return;
    addEventListener("message", (event) => {
      const data = event.data;
      if (!data || typeof data !== "object" || (event.origin && event.origin !== location.origin)) return;
      if (framed && data.harness === "store" && event.source === window.parent) {
        const result = take(data.msg);
        if (data.msg && data.msg.t === "hello") { link = "stream"; clearTimeout(hold); }
        if (result === "gap") { wanted = 0; ask(); }
      } else if (!framed && data.harness === "want" && event.source) {
        const first = !windows.includes(event.source);
        if (first) windows.push(event.source);
        const before = (winWants.get(event.source) || []).join(","), asked = (Array.isArray(data.topics) ? data.topics : []).filter(isSide).sort().slice(0, MAX_SIDE);
        winWants.set(event.source, asked);
        send(hello());
        if (first) event.source.postMessage({harness: "store", msg: {t: "link", link}}, location.origin);
        if (asked.join(",") !== before) resub();  // the frame wants other topics: the stream opens again with them, and its first lines of each topic go to that frame
      } else if (!framed && data.harness === "want") send(hello());
    });
  }

  function start(data) {
    if (on || !data || data.core !== "hub") return;
    on = true;
    try { framed = window.parent !== window; } catch (error) { framed = true; }
    epoch = String(data.epoch || ""); seq = Number(data.seq) || 0;
    if (Array.isArray(data.rows)) {
      for (const row of data.rows) { if (row && row.name) { byName[row.name] = row; order.push(row.name); } }
      for (const key of ["hidden", "making"]) if (data[key] !== undefined) meta[key] = data[key];
    }
    listen();
    if (!framed && typeof document !== "undefined" && document.addEventListener) { document.addEventListener("visibilitychange", lookNow); document.addEventListener("visibilitychange", onVisibility); if (!front()) parkTimer = setTimeout(park, PARK_AFTER); }  // a page opened in the background parks too
    if (data.meter === true) measure();
    if (framed) ask(); else openStream(false);
    changed();
    syncHold();  // 1.9.2 (N5): a page that was just loaded (a reload too) asks what the board holds for the person now
  }

  return {start, on: () => on, rows, get, read, live: isLive, marks, done, notApplied, accepted, watch, link: () => link, pend, fail, drop, holdAnswer, unheld, undo, restore, intent: intentOf, heldNow, syncHold, holds, onHolds: (fn) => { if (typeof fn === "function") holdWatchers.push(fn); }, clock, meta: () => meta, epoch: () => epoch, seq: () => seq, onActs: (fn) => { if (typeof fn === "function") actors.push(fn); },
    want, sideOk, side: (topic) => (topic === "super" || topic === "ready" || topic === "ready:live" ? sideData[topic] : null), onSide: (fn) => { if (typeof fn === "function") sideWatchers.push(fn); }};
})();
