// The task page in parts (1.9.x, delivery 2, design section 12). The first HTML of a task page carries `core` and an empty placeholder for every other part; this script asks for the rest, one request at a time,
// through POST /api/part {task, part, have} and keeps what came: which parts are held and at which `v`, what is stale, and which part to ask next.
// Needs nothing at load: the caller (desk.js) gives the pieces it uses (post, row v, epoch, timers) to PARTS.create, so the loader runs under node with fakes.
//   The answer is {same: true} (what is held stays, its v too) or {v, value: {<the part's keys>}}. An answer whose v is not higher than the held one is dropped (a late answer never covers a newer one).
//   The order: the parts the open tab reads first (a click on a tab puts its parts in front), then access, trace, review, changes, files, runs, scripts, docs, test, intake, rounds.
//   After the first load only `core` and the open tab's parts are asked, every 3 s (poll). The others are asked again in three cases: the task's row `v` in STORE changed (every part is marked stale and asked once,
//   the open tab's first), the person goes to the tab, and one part every 30 s.
//   1.9.x: the board answers {same: true} from a memo, with no build, when nothing a part depends on moved. Two flags tell it how much the person cares: `shown: true` on every ask of a part of the open tab (the memo
//   is kept shorter for it), `look: true` on the asks that follow the person doing something (the tab opened, an earlier round picked, the page shown again): those are always built. The 3 s poll and the 30 s round carry neither
//   `look` nor, for a part that is not the open tab's, `shown`. Nothing is guessed from time: a slow machine can make two polls far apart by itself, and then every poll would be built.
//   desk.js says it when the page is shown again (loader.look() on visibilitychange and harness:reshown); a poll that arrives while the page is not seen also makes the next one a look.
//   `docs_core` (the four documents of the core) covers the same name in `docs`; before `docs` has come, desk.docs is `docs_core`. `tree` goes into trace.tree.
"use strict";

const PARTS = (function () {
  const ORDER = ["access", "trace", "review", "changes", "files", "runs", "scripts", "docs", "test", "intake", "rounds"];  // the order of the rest (tree is asked only for an open Trace tab, and again only after it came)
  const NEEDS = {live: ["trace"], intake: ["intake"], changes: ["changes"], scripts: ["scripts", "files"], test: ["test"], checks: ["runs"], rca: ["docs"], design: ["docs"], log: ["docs"], docs: ["docs"], evidence: ["runs"], review: ["review"], trace: ["trace", "tree"], files: ["files", "changes"]};  // the others (overview, req, plan, todo, history) read the core only
  const STRIP = {changes: ["changes"], scripts: ["scripts"], test: ["test"], checks: ["runs"], evidence: ["runs"], review: ["review"], trace: ["trace"], docs: ["docs"], log: ["docs"], design: ["docs"], rca: ["docs"], files: ["files"], intake: ["intake"]};  // what the tab strip reads: a count, or whether the tab is there at all
  const HINTED = ["intake", "scripts", "test", "checks", "rca", "design", "log", "evidence", "review", "files", "trace", "docs"];  // tabs that are there only when their part says so: until it comes, `hints` decides (changes is there by the kind of the task)
  const MARKDOWN = ["overview", "req", "plan", "todo", "log", "design", "rca", "docs", "review"];  // tabs that draw documents or review answers: evidence chips read `runs`, place links read `changes` and `files`
  const OWN = {access: ["allow", "links", "link_types"], docs: ["docs"], changes: ["changes", "commit"], files: ["files"], scripts: ["scripts"], runs: ["evidence", "calls", "checks"], review: ["review"], trace: ["trace"], test: ["test"], intake: ["intake"], rounds: ["rounds"]};
  const OWNED = new Set([].concat(...Object.values(OWN)));
  const EVERY = 30000;
  const STREAM = ["scripts", "runs", "tree", "trace"];  // the parts that read `.task/stream.jsonl` (taskparts.STREAM_PARTS), which changes with no mark
  const SKIP = 30000;  // a part whose ask failed is left out for this long: the parts after it still come, and a builder that keeps failing is not run every 3 s

  // ---- which tab needs which parts -----------------------------------------------------------------------------------------------------------------------------------
  const needs = (tab, past) => (past ? ["rounds"] : (NEEDS[tab] || []).slice());  // an earlier round is drawn from `rounds` alone
  const blocking = (tab, past) => (past || tab === "live" ? [] : needs(tab));  // what must be here before the body of the tab is drawn (the Live tab draws at once: its stream is its own)
  const strip = (tab) => (STRIP[tab] || []).slice();
  const hinted = (tab) => HINTED.includes(tab);
  const reads = (tab, past, part) => part === "core" || needs(tab, past).includes(part) || (!past && MARKDOWN.includes(tab) && ["runs", "changes", "files"].includes(part));  // does the body of this tab read the part

  // desk.docs: what `docs` holds, with the same name from `docs_core` instead; before `docs` has come, `docs_core` alone
  function overlay(docs, core) {
    const out = (docs || []).map((item) => (core || []).find((one) => one.name === item.name) || item);
    for (const item of core || []) if (!out.some((one) => one.name === item.name)) out.push(item);
    return out;
  }

  // env: {task, target (the desk object, changed in place), parts ({name: v} as the first HTML said), post(path, body) -> Promise, rowV() (the v of the task's row in STORE, or undefined), epoch() (the board's, or ""),
  //       seen() (false while the page is hidden: nothing is asked for a part nobody waits for), onPart(part, {forced, v}) (a new value was merged), onSame(part, {forced}), onError(error) (an error of a request nobody waits for),
  //       told() (true while the board tells the page when the task changed: the timers do not ask), onFail(part, error) (any request that failed, asked for by someone or not), now() (ms, for the time a failed part is skipped), later(fn, ms) -> handle, cancel(handle)}
  function create(env) {
    const target = env.target, task = env.task;
    const clock = env.now || (() => Date.now());
    const later = env.later || ((fn, ms) => setTimeout(fn, ms)), cancel = env.cancel || ((handle) => clearTimeout(handle));
    const given = env.parts || {};
    const known = new Set(["core"].concat(Object.keys(given)));
    const held = {};
    for (const name of known) held[name] = {v: Number(given[name]) || 0, has: name === "core" || Number(given[name]) > 0, stale: false};
    const defaults = {};  // the placeholder of a key of a part that has not come: put back if a value ever leaves the key out
    for (const name of Object.keys(OWN)) if (!held[name] || !held[name].has) for (const key of OWN[name]) if (key in target) defaults[key] = target[key];
    let coreKeys = new Set(Object.keys(target).filter((key) => !OWNED.has(key)));
    let docsHeld = held.docs && held.docs.has ? target.docs || [] : null;
    target.docs = overlay(docsHeld, target.docs_core);
    let focusTab = "", focusPast = false, started = false, busy = false, dead = false, blocked = false, deadError = null, rowAt, epochAt = "", cycle = 0, timer = null;
    const skipped = {};  // part -> when it may be asked again by the page itself (a click asks at once)
    const failed = {};  // part -> why its last ask failed (not: the board cannot be reached); gone when it comes
    let lookNext = false;  // a `look()` (or a poll while the page was not seen) waits for the next poll
    const forced = [];  // asked for by a poll, a click or a re-show: {part, forced: true, promise, resolve, reject}; a background ask has no entry, it is picked
    const noop = () => {};

    // ---- what the page asks -------------------------------------------------------------------------------------------------------------------------------------------
    const loaded = (part) => !known.has(part) || held[part].has;
    const ready = (list) => list.every(loaded);
    const loading = (tab, past) => !ready(blocking(tab, past));
    const failedOf = (list) => { const part = list.find((name) => known.has(name) && !held[name].has && name in failed); return part ? {part, why: failed[part]} : null; };  // a part of these that is not here because its ask failed
    const version = (part) => (held[part] ? held[part].v : 0);

    function markStale() { for (const name of Object.keys(held)) if (name !== "core" && held[name].has) held[name].stale = true; }
    function checkRow() {
      const v = env.rowV ? env.rowV() : undefined;
      if (v === undefined || v === null) return;
      if (rowAt !== undefined && v !== rowAt) markStale();
      rowAt = v;
    }
    function checkEpoch() {  // the board started again: its numbers start from 1, so the held ones mean nothing; what is held stays on the screen and is asked again
      const now = env.epoch ? String(env.epoch() || "") : "";
      if (!now) return;
      if (epochAt && now !== epochAt) for (const name of Object.keys(held)) { held[name].v = 0; if (name !== "core") held[name].stale = true; }
      epochAt = now;
    }

    // ---- the queue: one request at a time ------------------------------------------------------------------------------------------------------------------------------
    const deadAnswer = () => Promise.reject(deadError || new Error("the loader has stopped"));
    function force(part, front, look) {
      if (dead) return deadAnswer();  // nothing will ever answer: the caller must not wait
      let entry = forced.find((item) => item.part === part);
      if (entry && look) entry.look = true;  // the same part asked for twice: the person's ask wins
      if (entry) { if (front) { forced.splice(forced.indexOf(entry), 1); forced.unshift(entry); } return entry.promise; }
      entry = {part, forced: true, look: Boolean(look)};
      entry.promise = new Promise((resolve, reject) => { entry.resolve = resolve; entry.reject = reject; });
      if (front) forced.unshift(entry); else forced.push(entry);
      return entry.promise;
    }
    const want = (part) => known.has(part) && (!held[part].has || held[part].stale);
    const resting = (part) => skipped[part] > clock();
    function background() {
      if (!started || blocked || !(env.seen ? env.seen() : true)) return null;
      const here = needs(focusTab, focusPast).filter((part) => want(part) && !resting(part))[0];
      if (here) return {part: here, forced: false};
      const next = ORDER.concat(["tree"]).filter((part) => want(part) && !resting(part) && (part !== "tree" || held.tree.has))[0];  // `tree` only when it was asked for before: it is big
      return next ? {part: next, forced: false} : null;
    }
    function pump() {
      if (busy || dead) return;
      checkEpoch();
      const entry = forced.shift() || background();
      if (!entry) return;
      busy = true;
      const release = () => { busy = false; pump(); };
      send(entry).then(release, release);
    }
    function send(entry) {
      const part = entry.part, one = held[part];
      const body = {task, part, have: one.v};
      if (entry.look) body.look = true;  // 1.9.x: the person looks: built, not answered from the memo
      if (needs(focusTab, focusPast).includes(part)) body.shown = true;  // a part of the open tab
      return Promise.resolve().then(() => env.post("/api/part", body)).then((answer) => {
        if (answer && answer.same) {
          one.stale = false;
          if (env.onSame) env.onSame(part, {forced: entry.forced});
        } else if (answer && answer.value !== undefined && Number(answer.v) > one.v) {
          one.v = Number(answer.v); one.has = true; one.stale = false;
          merge(part, answer.value);
          if (env.onPart) env.onPart(part, {forced: entry.forced, v: one.v});
        } else one.stale = false;  // not newer than what is held: dropped
        delete skipped[part]; delete failed[part];
        if (entry.resolve) entry.resolve();
      }).catch((error) => {  // an error of the request, or of drawing what came: nobody waits for a background ask, so the page is told
        if (entry.reject) entry.reject(error);
        if (error && error.data && error.data.gone) { dead = true; deadError = error; for (const item of forced.splice(0)) item.reject(error); }  // only a task that is really not there; any other error of a builder is not "gone"
        const offline = Boolean(error && error.offline);
        if (!offline && !dead) failed[part] = String((error && error.message) || "");
        if (!entry.forced || !offline) skipped[part] = clock() + SKIP;  // asked for or not: the same failing build is not repeated every round
        if (!offline) for (const item of forced.filter((one) => one.part === part)) { forced.splice(forced.indexOf(item), 1); item.reject(error); }  // whoever waits in the queue for the same part has its answer: not built a second time
        if (env.onFail) { try { env.onFail(part, error); } catch (again) { /* the page's own hook must not break the queue */ } }
        if (!entry.forced) { blocked = true; if (env.onError) env.onError(error, part); }
      });
    }

    // ---- the merge ---------------------------------------------------------------------------------------------------------------------------------------------------
    function merge(part, value) {
      value = value || {};
      if (part === "core") {
        for (const key of coreKeys) if (!(key in value)) delete target[key];
        Object.assign(target, value);
        coreKeys = new Set(Object.keys(value));
        target.docs = overlay(docsHeld, target.docs_core);
      } else if (part === "tree") {
        target.trace = Object.assign({}, target.trace, {tree: value.tree === undefined ? null : value.tree});
      } else if (part === "trace") {
        const tree = target.trace ? target.trace.tree : undefined;
        target.trace = Object.assign({}, value.trace, {tree: tree === undefined ? null : tree});
      } else {
        for (const key of OWN[part] || []) {
          if (key in value) target[key] = value[key];
          else if (key in defaults) target[key] = defaults[key];
          else delete target[key];
        }
        if (part === "docs") { docsHeld = value.docs || []; target.docs = overlay(docsHeld, target.docs_core); }
      }
    }

    // ---- what the page calls ---------------------------------------------------------------------------------------------------------------------------------------------
    // The 3-second poll, and a click that changed something: `core` and the open tab's parts, with `have`. The promise ends when they have all come (and been drawn); it fails with the first error.
    // `options.look`: the page was just shown again (desk.js, when it comes back): the parts asked are built. `look()` does the same for the next poll.
    function poll(options) {
      if (dead) return deadAnswer();
      if (env.seen && !env.seen()) { lookNext = true; return Promise.resolve(); }  // nobody looks: nothing is asked (the page asks once when it is shown again, as one that looks)
      const look = lookNext || Boolean(options && options.look);
      lookNext = false;
      checkRow(); checkEpoch();
      blocked = false;
      const all = ["core"].concat(needs(focusTab, focusPast).filter((part) => known.has(part) && !resting(part))).map((part) => force(part, false, look));  // a part that just failed rests; `core` is always asked
      pump();
      return Promise.all(all).then(noop);
    }
    // The open tab changed (or an earlier round was chosen): its parts go in front of the queue, asked again with `have` (a part that is still the same costs one short answer).
    function focus(tab, past) {
      const change = tab !== focusTab || past !== focusPast;
      focusTab = tab; focusPast = Boolean(past);
      if (!started) return;
      if (change) for (const part of needs(focusTab, focusPast)) delete skipped[part];  // a click tries a failed part again
      if (change) { const list = needs(focusTab, focusPast).filter((part) => known.has(part)); for (let at = list.length - 1; at >= 0; at--) force(list[at], true, true).catch(noop); }  // the person opened the tab or picked a round: look
      pump();
    }
    // 1.9.x: the board said the task changed (the stream's `task:<name>` topic; desk.js). `all` (the row, the chat link or the board's start moved): every held part is stale and asked, the open tab's first.
    // `stream` (only the file the chat link appends to): the parts that read it. Anything else the board says (the task's own mark) is the page's pull alone: `core` and the open tab's parts, as the poll did.
    function told(kind) {
      if (dead) return;
      if (kind === "all") markStale();
      else for (const name of STREAM) if (known.has(name) && held[name].has) held[name].stale = true;
      for (const name of Object.keys(skipped)) delete skipped[name];  // a told change tries a part that failed again
      blocked = false;
      pump();
    }
    function check() { checkRow(); pump(); }  // the row of the task in STORE may have changed: mark and go on
    function start() {
      if (started) return;
      started = true;
      checkRow(); checkEpoch();
      pump();
      timer = later(round, EVERY);
    }
    function round() {  // one part every 30 s, in the order, the ones the open tab asks every 3 s left out
      timer = later(round, EVERY);
      if (dead || !(env.seen ? env.seen() : true) || (env.told && env.told())) return;  // told: the board says when the task changed, no part is asked for by the clock
      const skip = needs(focusTab, focusPast), list = ORDER.concat(["tree"]).filter((part) => known.has(part) && held[part].has && !skip.includes(part));
      if (!list.length) return;
      held[list[cycle % list.length]].stale = true;
      cycle++;
      pump();
    }
    function stop() { if (timer) cancel(timer); timer = null; }

    return {start, stop, focus, poll, look: () => { lookNext = true; }, check, loaded, ready, loading, version, stale: markStale, told, state: () => ({held: JSON.parse(JSON.stringify(held)), queued: forced.map((item) => item.part), busy, dead}), dead: () => dead, failed: (tab, past) => failedOf(blocking(tab, past)), failedOf};
  }

  return {create, needs, blocking, strip, hinted, reads, overlay, ORDER, EVERY};
})();
