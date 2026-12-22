// The lobby: the first screen of the board. Every task that is not closed is a small robot on a floor, in the zone of what it
// is doing: at work, waiting for the person, left alone (no session holds it), resting. The robot's pose says the state, the thing in its hand says the kind of
// task. A mouse near it makes its eyes follow; over it, it hops and a card opens (1.6.14): the task, the status marks of the list (status.js), its numbers and its buttons. A click opens the page.
// Closed tasks that are not archived sit apart, on the dock under the floor (M38-1): a shelf they rest on in a row, eyes shut, cores
// glowing slowly as if charging; one comes in sliding along the shelf, and the mouse lifts one off it. Their eyes do not follow the mouse.
// Pure SVG and CSS (lobby.css), drawn with DOM nodes. Robots are kept between two draws, so a board that asks again every few
// seconds does not make them start over; only a robot whose state changed changes its pose.
"use strict";

// 1.8.7: a task being created (`making` item: {name, kind, since, stage, stage_since, slow, error, warn}) shows its step and how long it has been in it. One helper for the list, the lobby, the super view and the pop-out.
// `short`: no words, only the circle (or mark), the time and the hover: for a place with little room.
function makingKind(item) { return Object.prototype.hasOwnProperty.call(TEXT, "task.kind." + item.kind) ? t("task.kind." + item.kind) : (item.kind || "-"); }
function makingSecs(stamp) { const at = Date.parse(stamp || ""); return isNaN(at) ? null : Math.max(0, Math.floor((Date.now() - at) / 1000)); }
function makingClock(secs) { return Math.floor(secs / 60) + ":" + String(secs % 60).padStart(2, "0"); }
function makingInfo(item) {
  const stage = ["asking", "sent", "judge", "opening", "refused", "lost"].includes(item.stage) ? item.stage : "asking";
  const kind = makingKind(item), at = timeWords(item.since, true), secs = makingSecs(item.stage_since);
  const tone = stage === "refused" ? "bad" : (stage === "lost" || item.slow) ? "warn" : "";
  const tips = [stage === "asking" ? t("waits.stage.asking.tip", {kind, at}) : stage === "lost" ? t("waits.stage.lost.tip") : stage === "refused" ? (String(item.error || "").trim() || t("waits.stage.refused.none")) : stage === "sent" ? t("waits.stage.sent.tip", {kind}) : stage === "judge" ? t("waits.stage.judge.tip") : t("waits.stage.opening.tip", {kind})];
  if (item.slow) tips.push(t("waits.stage.slow", {min: Math.max(3, Math.floor((secs || 0) / 60))}));
  if (secs !== null && ["asking", "sent", "judge", "opening"].includes(stage)) tips.push(t("waits.stage.since", {time: makingClock(secs)}));
  if (item.warn) tips.push(item.warn);
  const queued = stage === "asking" && item.queued > 0;  // ext-startup: it waits until fewer new chats are starting their harness extension
  if (queued) tips.unshift(t("waits.stage.queued.tip", {n: item.queued}));
  return {stage, tone, tips, queued, text: queued ? t("waits.stage.queued", {n: item.queued}) : stage === "asking" ? t("waits.stage.asking") : stage === "sent" ? t("waits.stage.sent") : stage === "judge" ? t("waits.stage.judge") : stage === "opening" ? t("waits.stage.opening") : stage === "refused" ? t(item.pending ? "waits.stage.notmade" : "waits.stage.refused") : t("waits.stage.lost"), timed: secs !== null && ["asking", "sent", "judge", "opening"].includes(stage), stamp: item.stage_since};
}
function makingTip(item) { return makingInfo(item).tips.join("\n"); }
function makingDismiss(item) {
  const x = h("button", {type: "button", class: "mk-x", title: t(item.pending ? "waits.pending.remove.tip" : "waits.stage.dismiss"), "aria-label": t(item.pending ? "waits.pending.remove" : "waits.stage.dismiss") + t("board.colon") + item.name}, "\u00d7");
  x.addEventListener("click", (event) => {
    event.stopPropagation(); x.disabled = true;
    if (item.pending) { STORE.drop(item.cid); return; }  // 1.9.x: the person's own pending row that failed: nothing was made, only this row goes
    ACTIONS.call("/api/making", {op: "dismiss", name: item.name}, {act: "making"}).then(() => SERVE.done(), (error) => { x.disabled = false; x.title = t("waits.stage.dismiss.failed", {error: error && error.message ? error.message : String(error)}); });
  });
  return x;
}
// 1.9.x: Retry on a pending row that failed: the row goes and New task opens again with what was typed, and why it failed on top.
function makingRetry(item) {
  const go = h("button", {type: "button", class: "act mk-retry", title: t("waits.pending.retry.tip")}, t("waits.pending.retry"));
  go.addEventListener("click", (event) => {
    event.stopPropagation();
    STORE.drop(item.cid);
    if (typeof CHAT !== "undefined" && CHAT.create) CHAT.create(Object.assign({}, item.form, {failed: item.error || ""}));  // `failed`: the form says it in red, as an error; `note` is a plain remark
  });
  return go;
}
// (hook extension) The one button of a new task whose chat the board did not make because the harness could not judge its calls: Turn on and send (extensions are off in the agent host), else Check again.
// Either way the board looks again and, when it may, makes the chat with what was typed.
// 1.9.2 (F2): one button on the row, and it is off at once when pressed and stays off while the call runs: the row is drawn again many times a minute, and each drawing asks `guardBusy`, so a new button
// is never pressable while the old one's call is still out (it was a second send). It comes back only when the call failed, or a few seconds after it went through and the row is still there.
const guardBusy = new Set();
const GUARD_SHORT = {off: "waits.guard.short.off", policy: "waits.guard.short.policy", missing: "waits.guard.short.missing", changed: "waits.guard.short.changed", noservice: "waits.guard.short.noservice", unread: "waits.guard.short.unread", nostart: "waits.guard.short.nostart", other: "waits.guard.short.other"};  // written out: a search for a key finds its place
function guardWhy(item) { return t(GUARD_SHORT[item.guard] || GUARD_SHORT.other); }  // one short line for the row; the whole reason (`item.error`) is its hover
function makingGuard(item) {
  const turnOn = item.guard === "off", again = item.guard === "nostart";  // ext-startup: nostart: its first turn was stopped, the extension did not start: Try again makes the chat anew
  const label = t(turnOn ? "desk.guard.turnon" : again ? "desk.waits.retry" : "desk.guard.check");
  const go = h("button", {type: "button", class: "act mk-retry mk-guard", title: t(turnOn ? "desk.guard.turnon.tip" : again ? "desk.guard.stopped.tip" : "desk.guard.check.tip")}, label);
  const rest = () => { go.disabled = false; go.textContent = label; };
  const work = () => { go.disabled = true; go.textContent = t("board.serve.working"); };
  if (guardBusy.has(item.name)) work();
  go.addEventListener("click", (event) => {
    event.stopPropagation();
    if (guardBusy.has(item.name)) return;
    guardBusy.add(item.name); work();
    ACTIONS.call("/api/guardon", Object.assign({task: item.name}, turnOn ? {} : {check: true}, again ? {again: true} : {}), {act: "guardon"}).then(() => { SERVE.done(); setTimeout(() => guardBusy.delete(item.name), 4000); }, (error) => { guardBusy.delete(item.name); rest(); SERVE.failed(error); });
  });
  return go;
}
// The marks of a being-created item as one inline node: [circle or red dot] [words] [m:ss] [yellow mark] [note mark] [x].
function makingMarks(item, short, ownSlots) {
  const info = makingInfo(item);
  const node = h("span", {class: "mk-st " + info.tone + (short ? " short" : ""), "data-stage": info.stage, title: info.tips.join("\n")});
  if (info.stage === "refused" || info.stage === "lost") node.append(h("span", {class: "mk-dot", "aria-hidden": "true"}));
  else node.append(stepsNode(["asking", "sent", "judge", "opening"], ["asking", "sent", "judge", "opening"].indexOf(info.stage), {small: true, mode: item.slow ? "slow" : "run", secs: makingSecs(item.stage_since)}));  // 1.9.5: the segments, not a spinner
  const withReason = Boolean(item.pending) && info.stage === "refused" && !short && Boolean(item.error);
  if (!short || (ownSlots && info.stage !== "refused" && info.stage !== "lost")) node.append(h("span", {class: "mk-text"}, (info.stage === "refused" || info.stage === "lost" || info.queued ? info.text : t("waits.step." + info.stage)) + (withReason ? (typeof document !== "undefined" && document.documentElement.lang === "zh" ? "\uff1a" : ":") : "")));  // "Not created: the disk is full"
  if (info.timed) Status.clock();
  if (info.timed) node.append(h("span", {class: "mk-time", "data-since": info.stamp}, makingClock(makingSecs(info.stamp))));
  if (item.slow) node.append(h("span", {class: "mk-slow", "aria-hidden": "true"}));
  if (item.warn) node.append(h("span", {class: "mk-note", "aria-hidden": "true"}, "i"));
  const mine = Boolean(item.pending) && info.stage === "refused";  // 1.9.x: the person's own row that failed: the reason first, then Retry and the x (a x in front of the reason read as its icon)
  if (mine && !short && item.error) node.append(h("span", {class: "mk-err"}, item.error));
  if (mine && item.form && !ownSlots) node.append(makingRetry(item));
  const guarded = !mine && info.stage === "refused" && Boolean(item.guard);
  if (guarded) node.append(h("span", {class: "mk-err mk-why", title: item.error || null}, guardWhy(item)));  // 1.9.2 (F2, R2): one short line in the row, the whole reason in its hover
  if (guarded && !ownSlots && typeof ACTIONS !== "undefined") node.append(makingGuard(item));  // `ownSlots`: the row has its own slots for the button and the x (board.js makingLine): never two
  if ((info.stage === "refused" || info.stage === "lost") && !ownSlots && typeof SERVE !== "undefined" && SERVE.post) { node.append(makingDismiss(item)); if (!mine && !short && !guarded && info.stage === "refused" && item.error) node.append(h("span", {class: "mk-err"}, item.error)); }
  return node;
}
Status.every(() => { const nodes = document.querySelectorAll(".mk-time[data-since]"); for (const node of nodes) { const secs = makingSecs(node.dataset.since); if (secs !== null) node.textContent = makingClock(secs); } return nodes.length > 0; });  // the one timer of status.js (1.8.9)

const Lobby = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const still = Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  const svg = (name, attrs, ...kids) => {
    const node = document.createElementNS(NS, name);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
    for (const kid of kids.flat()) node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return node;
  };

  // pose -> zone. `tests`: waiting for the results of a test the person is to run.
  // `lost`: no session holds the task (a plug hangs loose).
  const ZONE_OF = {work: "work", you: "you", tests: "you", err: "you", make: "work", lost: "left", idle: "rest", pause: "rest"};  // err: the last turn ended in an error (1.8.5); make: being created
  const ZONES = [["you", "board.lobby.zone.you"], ["work", "board.lobby.zone.work"], ["left", "board.lobby.zone.left"], ["rest", "board.lobby.zone.rest"]];  // what waits for the person is on top

  // The state is the server's (`row.state`); the pose only draws it.
  function poseOf(row, live) {
    const state = stateOf(row, live);
    if (state === "paused") return "pause";
    if (state === "error") return "err";
    if (state === "waiting") return row.waiting_why === "tests" ? "tests" : "you";
    if (state === "unheld") return "lost";
    return state === "working" ? "work" : "idle";
  }

  // What the robot holds, by the kind of task. Small drawings, drawn at the hand.
  function accessory(kind) {
    const group = svg("g", {class: "lb-acc"});
    const path = (d, cls) => group.append(svg("path", {d, class: cls || ""}));
    if (kind === "dev") { path("M-1 -4 L-1 -13 M-1 -13 a4 4 0 1 0 4 0 L3 -9"); path("M-1 -4 L3 -4"); }
    else if (kind === "fix") { path("M-6 0 L2 -8"); path("M-1 -11 L5 -5 M-1 -11 L1 -14 M5 -5 L8 -7"); }  // an open-end wrench
    else if (kind === "rca") { group.append(svg("circle", {cx: 0, cy: -10, r: 4.5})); path("M3.4 -6.8 L7 -3"); }
    else if (kind === "design") { path("M-2 -2 L6 -10 L8 -8 L0 0 Z"); path("M-2 -2 L-3 1 L0 0"); }
    else if (kind === "test") { path("M-3 -14 L-3 -9 L-7 -2 L7 -2 L3 -9 L3 -14 Z"); path("M-5 -4 L5 -4 L7 -2 L-7 -2 Z", "lb-fill"); }
    else if (kind === "kb") { path("M-6 -13 L6 -13 L6 -2 L-6 -2 Z"); path("M0 -13 L0 -2"); }
    else if (kind === "qa") { path("M-7 -14 L7 -14 L7 -6 L1 -6 L-3 -2 L-3 -6 L-7 -6 Z"); }
    else { group.append(svg("circle", {cx: 0, cy: -8, r: 4})); path("M0 -14 L0 -12 M0 -4 L0 -2 M-6 -8 L-4 -8 M4 -8 L6 -8"); }
    return group;
  }

  // --- robots out of view do not move (1.9.7) ------------------------------------------------------------------------------------------
  // Every robot is an SVG whose parts are animated by transform on the main thread (lobby.css): 50 of them cost most of a slow computer's page. One IntersectionObserver marks a robot
  // that is out of the window with data-lb-off (lobby.css pauses its animations; a pause keeps the pose, so it goes on from where it stopped). The window is taller by 240 px above and
  // below, so a robot moves again before it comes into sight. An attribute, not a class: update() writes the class of a robot again when its pose changes.
  // A robot is watched once it is in the page: `robot` hands it over, and when the drawing code that made it has finished (a microtask) the ones in the page are observed. A drawing that is not
  // in the page then is looked at once more 1.5 s later and forgotten if it still is not (the super view draws many that it throws away). A robot that left the page is let go (the observer
  // says so when one goes out of view; also on each look). Where there is no IntersectionObserver nothing is changed: every robot moves.
  const OFFSCREEN_MARGIN = "240px 0px";
  const watched = new Set();  // the robots in the page that are observed
  let watcher = null, fresh = new Set(), second = new Set(), looking = false, retry = 0;
  function letGo() { for (const node of Array.from(watched)) if (!node.isConnected) { watcher.unobserve(node); watched.delete(node); } }
  function adopt(node) { if (!watched.has(node)) { watched.add(node); watcher.observe(node); } }
  function watchChange(entries) {
    for (const entry of entries) {
      const node = entry.target;
      if (!node.isConnected) continue;
      if (entry.isIntersecting) node.removeAttribute("data-lb-off"); else node.setAttribute("data-lb-off", "");
    }
    letGo();
  }
  function lookAtFresh() {
    looking = false;
    for (const node of fresh) { if (node.isConnected) adopt(node); else second.add(node); }
    fresh = new Set();
    letGo();
    if (second.size && !retry) retry = setTimeout(lookAtSecond, 1500);
  }
  function lookAtSecond() {
    retry = 0;
    for (const node of second) if (node.isConnected) adopt(node);
    second = new Set();
  }
  function watch(node) {
    if (typeof IntersectionObserver === "undefined") return;
    if (!watcher) watcher = new IntersectionObserver(watchChange, {rootMargin: OFFSCREEN_MARGIN});
    fresh.add(node);
    if (!looking) { looking = true; Promise.resolve().then(lookAtFresh); }
  }
  // --- end of: robots out of view -----------------------------------------------------------------------------------------------------

  function robot(pose, kind, delay) {
    const root = svg("svg", {viewBox: "0 0 100 130", class: "lb-bot lb-pose-" + pose, style: "--d:" + delay + "s", "aria-hidden": "true"});
    root.append(svg("g", {class: "lb-shadow"}, svg("ellipse", {cx: 50, cy: 123, rx: 22, ry: 4})));
    const body = svg("g", {class: "lb-floaty"});
    body.append(svg("rect", {class: "lb-feet", x: 36, y: 96, width: 10, height: 10, rx: 3}), svg("rect", {class: "lb-feet", x: 54, y: 96, width: 10, height: 10, rx: 3}));
    const left = svg("g", {class: "lb-arm lb-l"}, svg("rect", {x: 17, y: 62, width: 10, height: 26, rx: 5}));
    const right = svg("g", {class: "lb-arm lb-r"}, svg("rect", {x: 73, y: 62, width: 10, height: 26, rx: 5}));
    const held = accessory(kind);
    held.setAttribute("transform", "translate(78,92)");
    right.append(held);
    body.append(left, right, svg("rect", {class: "lb-body", x: 30, y: 56, width: 40, height: 42, rx: 13}), svg("circle", {class: "lb-core", cx: 50, cy: 77, r: 6}));
    const head = svg("g", {class: "lb-headg"});
    head.append(svg("line", {class: "lb-ant", x1: 50, y1: 16, x2: 50, y2: 7}), svg("circle", {class: "lb-bulb", cx: 50, cy: 6, r: 3.2}),
      svg("rect", {class: "lb-head", x: 24, y: 16, width: 52, height: 42, rx: 15}), svg("rect", {class: "lb-visor", x: 31, y: 26, width: 38, height: 22, rx: 9}),
      svg("g", {class: "lb-eyes"}, svg("circle", {class: "lb-eye", cx: 42, cy: 37, r: 4.2}), svg("circle", {class: "lb-eye", cx: 58, cy: 37, r: 4.2})));
    const mark = svg("text", {x: 80, y: 19, "text-anchor": "middle", "font-size": 15, "font-weight": 800, fill: "#1a1202"}, pose === "tests" ? "?" : "!");
    body.append(head, svg("g", {class: "lb-bubble"}, svg("circle", {cx: 80, cy: 14, r: 11, fill: "#f0a02e"}), svg("path", {d: "M72 21 L68 28 L77 24 Z", fill: "#f0a02e"}), mark),
      svg("text", {class: "lb-zz", x: 70, y: 22}, "z"), svg("text", {class: "lb-zz lb-b", x: 78, y: 12}, "Z"));
    body.append(svg("g", {class: "lb-cable"}, svg("path", {d: "M70 84 C84 86 88 98 80 110"}), svg("circle", {class: "lb-spark", cx: 80, cy: 112, r: 2.6})));
    body.append(svg("g", {class: "lb-spin"}, svg("circle", {cx: 80, cy: 14, r: 9})));  // 1.8.5: shown while the agent is starting (lobby.css)
    root.append(body);
    root._mark = mark;
    watch(root);
    return root;
  }

  // The health warning of a task (row.warn, from health.py; the list view shows the same): a small tag by the robot, the reason in its title.
  function warnMark(slot, row) {
    let node = slot.querySelector(".lb-warn");
    if (!row.warn || !row.warn.length) { if (node) node.remove(); return; }
    if (!node) { node = h("span", {class: "lb-warn", role: "img", "aria-label": t("board.warn.label")}, "\u26a0"); slot.append(node); }
    node.title = row.warn.map((item) => t("board.warn." + item.rule, {n: item.n})).join("\n");
  }

  // 1.8.5: a task sent something a while ago and the agent has not been seen to start: a small yellow mark on the robot, the words on hover.
  function lateMark(slot, row) {
    let node = slot.querySelector(".lb-late");
    if (!row.starting || !row.starting.late || row.state === "error") { if (node) node.remove(); return; }
    if (!node) { node = h("span", {class: "lb-late", role: "img"}, "!"); slot.append(node); }
    node.title = startingTip(row.starting);
    node.setAttribute("aria-label", t("board.waits.lobby.late", {name: shownName(row)}));
  }
  // What the pointer says over a robot and what a screen reader says: the error, or what the board sent. Nothing for a calm task (its name is already there).
  function robotWords(slot, row, state) {
    const words = state === "error" ? MDLITE.plain(errorWords(row)) : state === "starting" ? startingTip(row.starting) : "";
    if (words) slot.setAttribute("title", words); else slot.removeAttribute("title");
    slot.setAttribute("aria-label", state === "error" ? t("board.waits.lobby.error", {name: shownName(row)}) : state === "starting" ? t("board.waits.lobby.starting", {name: shownName(row)}) : shownName(row));
  }
  const startingNow = (row) => Boolean(row.starting && !row.starting.late && row.state !== "error");

  // options: href(row) the page of a task; figures(row) its Time, Credits and prompts (the brief); actions(row) the strip of buttons of the list row, or null; live: the page is kept fresh.
  function create(options) {
    const slots = new Map();  // task name -> {slot, bot, row, pose, zone, label}
    const makers = new Map();  // 1.8.5: tasks being created (no page yet) -> {slot, zone}
    const rowsOf = {};
    const zoneBox = {};
    const count = h("div", {class: "lb-sub"});
    const card = h("div", {class: "lb-card", role: "group"});
    document.body.append(card);  // outside the scene: the scene clips what leaves it, and the card must be able to go to any edge of the window
    let liveNow = Boolean(options.live);
    const empty = h("div", {class: "lb-empty"});
    const scene = h("div", {class: "lb-scene"});
    scene.append(h("h3", null, t("board.title")), count);
    for (const [id, label] of ZONES) {
      const row = h("div", {class: "lb-row"});
      const name = h("span", null);
      const dot = h("i", {class: "lb-dot lb-dot-" + id});
      rowsOf[id] = row;
      zoneBox[id] = {box: h("div", {class: "lb-zone"}, h("div", {class: "lb-label"}, dot, name), row), name, label};
      scene.append(zoneBox[id].box);
    }
    const docked = new Map();  // task name -> entry, for the closed tasks
    const shelf = h("div", {class: "lb-shelf"});
    const dockName = h("span", null);
    const dock = h("div", {class: "lb-dock"}, h("div", {class: "lb-label"}, h("i", {class: "lb-dot lb-dot-closed"}), dockName), shelf);
    scene.append(empty, dock);

    function dockUpdate(rows) {
      const closed = rows.filter((row) => row.status === "closed");
      const names = new Set(closed.map((row) => row.name));
      for (const [name, entry] of docked) if (!names.has(name)) { entry.slot.remove(); docked.delete(name); }
      closed.forEach((row, index) => {
        let entry = docked.get(row.name);
        if (!entry) {
          const bot = robot("closed", row.kind, ((index * 0.61) % 4).toFixed(2));
          const slot = h("div", {class: "lb-slot lb-docked", tabindex: "0", role: "link", "aria-label": row.name}, bot, h("div", {class: "lb-nm", title: row.name}, row.name));
          entry = {slot, bot, row, pose: "closed", zone: "dock"};
          wire(entry);
          docked.set(row.name, entry);
          if (ready && !still && slot.animate) slot.animate([{opacity: 0, transform: "translateX(60px)"}, {opacity: 1, transform: "none"}], {duration: 900, easing: "cubic-bezier(.2,.8,.2,1)"});
        }
        entry.row = row;
        shelf.append(entry.slot);  // in the order of the rows: the newest closed first
      });
      dock.hidden = !closed.length && !partialNow;
      dockName.textContent = t("board.lobby.zone.closed") + " \u00b7 " + (partialNow ? t("board.closed.loading") : closed.length);
    }

    // --- the card of a robot (1.6.14) ------------------------------------------------------------------------------------
    // Built once, filled in place: the parts below are drawn again only when what they show changed, so the poll (3 s) neither closes the card nor restarts a clock or an
    // animation in it, nor takes a button from under the pointer. It is in the body and placed with `Status.place` (above the robot if there is room, else below, always inside the window).
    const parts = {};
    for (const name of ["head", "state", "marks", "stats", "acts"]) { parts[name] = {node: h("div", {class: "lb-" + name}), sig: null}; card.append(parts[name].node); }
    let marks = null, current = null, hideTimer = 0, frame = 0;
    const touchy = () => Boolean(window.matchMedia && window.matchMedia("(hover: none), (max-width: 700px)").matches);  // no hover: the card opens on a click

    function put(name, sig, make) {
      const part = parts[name];
      if (part.sig === sig) return;
      part.sig = sig;
      const kids = make();
      part.node.replaceChildren(...(kids ? [kids].flat().filter(Boolean) : []));
      part.node.hidden = !part.node.firstChild;
    }

    function fill(entry) {
      const row = entry.row, href = options.href(row);
      const served = typeof SERVE !== "undefined" && DATA.serve;
      card.setAttribute("aria-label", t("board.status.card.label", {name: row.name}));
      put("head", JSON.stringify([row.name, row.title || "", row.kind, row.status, href, row.links || null]), () => [
        kindIcon(row.kind || "other", row.status === "new" ? t("task.kind.none") : t("task.kind." + (row.kind || "none"))),
        href ? h("a", {class: "lb-name", href, title: nameTip(row) || row.name}, shownName(row)) : h("span", {class: "lb-name", title: nameTip(row) || row.name}, shownName(row)),
        Status.links(row.links)]);  // a small link icon when the task is linked to tickets (1.7.38)
      put("state", JSON.stringify([stateOf(row, liveNow), row.waiting, row.waiting_why, row.unheld_s, row.warn || [], row.starting || null, row.error || null, INTENT.sigOf(row.name)]), () => {
        const whole = stateTag(row, liveNow), tag = whole.classList && whole.classList.contains("intent-state") ? whole.firstChild.firstChild : whole;  // an intent beside the tag wraps it (intent.js)
        const warn = row.warn && row.warn.length ? h("span", {class: "tag warn", title: row.warn.map((item) => t("board.warn." + item.rule, {n: item.n})).join("\n"), "aria-label": t("board.warn.label")}, "⚠") : null;
        if (/\b(run|hot)\b/.test(tag.className)) Status.phase(tag);
        return [whole, warn];
      });
      if (!marks) { marks = Status.row(row, {live: liveNow, wrap: true}); parts.marks.node.append(marks); } else marks.update(row, liveNow);
      const figures = options.figures(row);
      put("stats", JSON.stringify(figures ? [figures.active_s, figures.aiu, figures.prompts] : null), () => {
        if (!figures) return null;
        const stat = (label, value) => (value === null || value === undefined ? null : h("div", {class: "lb-stat"}, h("span", null, label), h("b", {title: String(value)}, value)));
        return [stat(t("board.col.time"), figures.active_s === null || figures.active_s === undefined ? null : clock(figures.active_s)), stat(t("board.col.credits"), figures.aiu === null || figures.aiu === undefined ? null : amount(figures.aiu)),
          stat(t("board.col.prompts"), figures.prompts)];
      });
      put("acts", JSON.stringify([row.actions || [], row.state, row.waiting_why, row.waiting, row.paused_since || "", INTENT.sigOf(row.name)]), () => options.actions(row));
    }

    function position() {
      frame = 0;
      if (!current || !card.classList.contains("on")) return;
      if (!current.slot.isConnected || scene.offsetParent === null) { hide(); return; }
      Status.place(card, current.slot, false);
    }
    const again = () => { if (!frame && current) frame = requestAnimationFrame(position); };
    window.addEventListener("scroll", again, {passive: true});
    window.addEventListener("resize", again);

    function show(entry) {
      clearTimeout(hideTimer);
      current = entry;
      fill(entry);
      card.classList.add("on");
      position();
    }
    function hide() { clearTimeout(hideTimer); card.classList.remove("on"); current = null; }
    // A little time to cross from the robot to its card. Not while the pointer is on the card, nor while the keyboard is in it.
    const later = () => {
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => { if (!card.matches(":hover") && !card.querySelector(":focus-visible")) hide(); }, 220);
    };
    card.addEventListener("mouseenter", () => clearTimeout(hideTimer));
    card.addEventListener("mouseleave", later);
    card.addEventListener("focusin", () => clearTimeout(hideTimer));
    card.addEventListener("focusout", later);

    const slotsInOrder = () => Array.from(scene.querySelectorAll(".lb-slot:not(.lb-making)"));
    const focusable = () => Array.from(card.querySelectorAll("a[href],button:not([disabled]),[tabindex='0']")).filter((node) => node.offsetParent !== null);
    // The keyboard: Esc closes the card and goes back to the robot; Tab on a robot with its card open goes into the card, and Tab at the end of the card goes on to the next robot.
    card.addEventListener("keydown", (event) => {
      if (event.key !== "Tab" || !current) return;
      const items = focusable(), at = items.indexOf(document.activeElement);
      if (event.shiftKey && at <= 0) { event.preventDefault(); current.slot.focus(); }
      else if (!event.shiftKey && at === items.length - 1) {
        event.preventDefault();
        const order = slotsInOrder(), next = order[order.indexOf(current.slot) + 1];
        hide();
        (next || current.slot).focus();
      }
    });
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !card.classList.contains("on")) return;
      const inside = card.contains(document.activeElement), slot = current && current.slot;
      hide();
      if (inside && slot) slot.focus();
    });
    document.addEventListener("click", (event) => {  // a tap outside (touch, narrow window) closes it
      if (card.classList.contains("on") && !card.contains(event.target) && !(current && current.slot.contains(event.target))) hide();
    });

    function wire(entry) {
      const slot = entry.slot;
      // 1.8.36: a served board opens the task in its window (options.open); Cmd, Ctrl or Shift and the middle button open a browser tab, as a link would.
      const go = (event) => {
        const href = options.href(entry.row);
        if (!href) return;
        if (event && (event.metaKey || event.ctrlKey || event.shiftKey)) { window.open(href, "_blank", "noopener"); return; }
        if (options.open && options.open(entry.row)) return;
        window.location.href = href;
      };
      let warmTimer = 0;  // a pointer that rests on a card loads its page ahead (options.warm)
      slot.addEventListener("mouseenter", () => {
        if (touchy()) return;
        show(entry);
        if (options.warm) { clearTimeout(warmTimer); warmTimer = setTimeout(() => options.warm(entry.row), 150); }
      });
      slot.addEventListener("mouseleave", () => clearTimeout(warmTimer));
      slot.addEventListener("auxclick", (event) => { const href = event.button === 1 && options.href(entry.row); if (href) { event.preventDefault(); window.open(href, "_blank", "noopener"); } });
      slot.addEventListener("focus", () => { if (slot.matches(":focus-visible")) show(entry); });  // the keyboard opens it; a tap on a touch screen focuses too, but its click decides
      slot.addEventListener("mouseleave", later);
      slot.addEventListener("blur", later);
      slot.addEventListener("click", (event) => {
        if (touchy()) { if (current === entry && card.classList.contains("on")) hide(); else show(entry); } else go(event);
      });
      slot.addEventListener("keydown", (event) => {
        if (isEnter(event)) go(event);
        else if (event.key === "Tab" && !event.shiftKey && current === entry && card.classList.contains("on")) {
          const items = focusable();
          if (items.length) { event.preventDefault(); items[0].focus(); }
        }
      });
    }

    function place(entry, zone) {
      if (entry.zone !== zone) { rowsOf[zone].append(entry.slot); entry.zone = zone; }
    }

    // A robot whose task changed state slides to its new place (it does not jump), and a ring in the colour of the new state spreads from it once.
    function pulse(entry) {
      const ring = h("i", {class: "lb-ring"});
      ring.style.borderColor = getComputedStyle(entry.bot).getPropertyValue("--c") || "#fff";
      entry.slot.append(ring);
      const gone = () => ring.remove();
      if (!ring.animate) { gone(); return; }
      ring.animate([{transform: "translate(-50%,-50%) scale(.3)", opacity: 0.9}, {transform: "translate(-50%,-50%) scale(1.5)", opacity: 0}], {duration: 900, easing: "ease-out"}).onfinish = gone;
      entry.bot.animate([{transform: "scale(.86,1.1)"}, {transform: "scale(1.08,.94)", offset: 0.4}, {transform: "none"}], {duration: 600, easing: "cubic-bezier(.3,1.5,.5,1)"});
    }

    // The robots slide to where they now are, whatever changed the layout (a robot that came, went or changed zone).
    function flip(change) {
      const was = new Map();
      const all = () => [...slots.values(), ...makers.values()];
      const slide = !still && slots.size + makers.size <= 60;  // with hundreds of robots the two measurings of every robot (a forced layout each) cost more than the slide is worth
      if (slide) for (const entry of all()) was.set(entry, entry.slot.getBoundingClientRect());
      change();
      if (!slide) return;
      for (const entry of all()) {
        const before = was.get(entry);
        if (!before || !entry.slot.animate) continue;
        const now = entry.slot.getBoundingClientRect(), dx = before.left - now.left, dy = before.top - now.top;
        if (Math.abs(dx) > 2 || Math.abs(dy) > 2) entry.slot.animate([{transform: "translate(" + dx + "px," + dy + "px)"}, {transform: "none"}], {duration: 700, easing: "cubic-bezier(.2,.8,.2,1)"});
      }
    }

    function zones() {
      for (const [id] of ZONES) {
        const here = [...slots.values(), ...makers.values()].filter((entry) => entry.zone === id).length;
        zoneBox[id].box.hidden = !rowsOf[id].childElementCount;  // a robot on its way out still holds its zone open
        zoneBox[id].name.textContent = t(zoneBox[id].label) + " \u00b7 " + here;
      }
      size();
    }

    // One robot size for the whole page: the block with the most robots decides, so a robot is as big in a quiet block as in a crowded one.
    // 8 or fewer: large; up to 16: medium; more: small (the sizes are in lobby.css). The dock has the same size and does not count.
    function size() {
      const most = Math.max(0, ...ZONES.map(([id]) => rowsOf[id].childElementCount));
      const wanted = most >= 17 ? "s" : most >= 9 ? "m" : "l";
      if (scene.dataset.size !== wanted) scene.dataset.size = wanted;
    }

    // A robot that comes drops in from above and springs; one that goes lifts, shrinks and fades, and then the others close the gap.
    function enter(entry) {
      if (!entry.slot.animate) return;
      entry.slot.animate([{opacity: 0, transform: "translateY(-38px) scale(.5)"}, {opacity: 1, transform: "translateY(4px) scale(1.06)", offset: 0.7}, {opacity: 1, transform: "none"}], {duration: 650, easing: "cubic-bezier(.2,.8,.3,1)"});
      pulse(entry);
    }

    function leave(entry) {
      if (current === entry) hide();
      const slot = entry.slot;
      if (still || !slot.animate) { flip(() => { slot.remove(); zones(); }); return; }
      slot.style.pointerEvents = "none";
      slot.animate([{opacity: 1, transform: "none"}, {opacity: 0, transform: "translateY(-30px) scale(.6)"}], {duration: 500, easing: "ease-in", fill: "forwards"}).onfinish = () => flip(() => { slot.remove(); zones(); });
    }

    // 1.8.5: a robot being assembled, for a task the board made a chat for and whose agent has not made the task yet. Not a link; its name is under it.
    function maker(item) {
      const kind = Object.prototype.hasOwnProperty.call(TEXT, "task.kind." + item.kind) ? t("task.kind." + item.kind) : (item.kind || "-");
      const bot = robot("make", item.kind, 0);
      const st = h("div", {class: "lb-st"}, makingMarks(item, true));
      const slot = h("div", {class: "lb-slot lb-making", title: makingTip(item), role: "img", "aria-label": t("board.waits.lobby.making", {name: item.name})}, bot, h("div", {class: "lb-nm"}, item.name), st);
      return {slot, bot, zone: "", st, sig: JSON.stringify([item.stage, item.slow, item.error, item.warn, item.stage_since])};
    }

    let ready = false;  // the first draw shows the robots where they are; it does not bring them in

    let partialNow = false;
    function update(rows, live, making, partial) {
      partialNow = Boolean(partial);  // the closed tasks are still loading: their count is not drawn
      liveNow = Boolean(live);
      making = making || [];
      const changed = [], came = [], gone = [];
      const agents = rows.filter((row) => row.status === "open");
      const names = new Set(agents.map((row) => row.name));
      flip(() => {
        for (const [name, entry] of slots) if (!names.has(name)) { gone.push(entry); slots.delete(name); }
        const making_names = new Set(making.filter((item) => !names.has(item.name)).map((item) => item.name));
        for (const [name, entry] of makers) if (!making_names.has(name)) { gone.push(entry); makers.delete(name); }
        making.forEach((item) => {
          if (!making_names.has(item.name)) return;
          const have = makers.get(item.name);
          if (have) {  // the step may have changed: the same robot, new marks and words
            const sig = JSON.stringify([item.stage, item.slow, item.error, item.warn, item.stage_since]);
            if (have.sig !== sig) { have.sig = sig; have.slot.title = makingTip(item); have.st.replaceChildren(makingMarks(item, true)); }
            const zone = item.stage === "refused" || item.stage === "lost" ? "you" : "work";
            if (have.zone !== zone) place(have, zone);
            return;
          }
          const entry = maker(item);
          makers.set(item.name, entry);
          if (ready) came.push(entry);
          place(entry, item.stage === "refused" || item.stage === "lost" ? "you" : "work");
        });
        agents.forEach((row, index) => {
          const pose = poseOf(row, live);
          let entry = slots.get(row.name);
          if (!entry) {
            const bot = robot(pose, row.kind, ((index * 0.37) % 3).toFixed(2));
            const label = h("div", {class: "lb-nm"}, shownName(row));
            const slot = h("div", {class: "lb-slot", tabindex: "0", role: "link", "aria-label": row.name}, bot, label);
            entry = {slot, bot, row, pose, zone: "", label, cls: ""};
            wire(entry);
            slots.set(row.name, entry);
            if (ready) came.push(entry);
          }
          entry.row = row;
          warnMark(entry.slot, row);
          lateMark(entry.slot, row);
          INTENT.badge(entry.slot, row.name);  // a turning dot while a state change of this task is on its way (the pose stays the confirmed one)
          entry.label.textContent = shownName(row);
          entry.label.title = nameTip(row) || row.name;
          robotWords(entry.slot, row, pose === "err" ? "error" : startingNow(row) ? "starting" : "");
          const starting = startingNow(row);
          if (entry.pose !== pose) {
            changed.push(entry);
            entry.bot._mark.textContent = pose === "tests" ? "?" : "!";
            entry.pose = pose;
          }
          const cls = "lb-bot lb-pose-" + pose + (starting ? " lb-starting" : "");
          if (entry.cls !== cls) { entry.bot.setAttribute("class", cls); entry.cls = cls; }
          place(entry, ZONE_OF[pose]);
        });
        zones();
      });
      if (!still) { changed.forEach(pulse); came.forEach(enter); }
      gone.forEach(leave);
      dockUpdate(rows);
      // The card shows what the task is now: it is filled in place (never closed by a poll). It goes only when its robot is gone. A robot that moved to another zone is followed.
      if (current && card.classList.contains("on")) {
        const same = slots.get(current.row.name) || docked.get(current.row.name);
        if (!same) hide();
        else { current = same; fill(same); position(); if (changed.length || came.length || gone.length) setTimeout(position, 760); }
      }
      ready = true;
      count.textContent = agents.length ? t("board.lobby.count", {count: agents.length}) : t("board.lobby.none");
      if (!agents.length && !makers.size) {
        // No task at all: the first-task block (options.first, board.js: the big New task button, or how to run the served board). Tasks that are all closed: the quiet sentence and the same button;
        // a page on disk cannot start a task, so it says where to.
        const none = !rows.length && typeof options.first === "function" && !partialNow;  // while the closed tasks load, no task yet is not "no task"
        const loading = partialNow && !rows.length;
        const key = loading ? "loading" : none ? "first" : "quiet";
        if (empty.getAttribute("data-kind") !== key) {  // built once for each kind: a poll does not redraw the button under the pointer
          const idle = robot("idle", "other", 0);
          idle.setAttribute("class", "lb-bot lb-pose-idle lb-lone");
          const go = none || typeof options.go !== "function" ? null : options.go();
          if (loading) empty.replaceChildren(idle, h("p", null, t("board.closed.loading")));
          else empty.replaceChildren(idle, ...(none ? [options.first()] : [h("p", null, t(go ? "board.lobby.quiet" : "board.lobby.quiet.disk")), go].filter(Boolean)));
          empty.setAttribute("data-kind", key);
        }
      }
      empty.hidden = agents.length > 0 || makers.size > 0;
    }

    if (!still) {  // the eyes follow the mouse; one frame at a time
      let frame = 0, x = 0, y = 0;
      window.addEventListener("mousemove", (event) => {
        x = event.clientX; y = event.clientY;
        if (frame || scene.offsetParent === null) return;
        frame = requestAnimationFrame(() => {
          frame = 0;
          for (const entry of slots.values()) {
            const box = entry.slot.getBoundingClientRect();
            const dx = x - (box.left + box.width / 2), dy = y - (box.top + box.height * 0.3), far = Math.hypot(dx, dy) || 1;
            const reach = Math.min(1, far / 220) * 3.2;
            entry.bot.style.setProperty("--ex", (dx / far * reach).toFixed(2) + "px");
            entry.bot.style.setProperty("--ey", (dy / far * reach * 0.7).toFixed(2) + "px");
          }
        });
      });
    }
    return {node: scene, update, hide};
  }

  return {create, robot, watching: () => watched.size};  // `watching`: how many drawings are watched for being out of view (the lab and the tests read it); `robot`: the flat robot, for the pet of the super agent view (pet.js) and its avatars (super.js)
})();
