// Shared by the task page and the board. No library, no network.
// The page's data is the JSON in the element with id "data": {text: the message table, ...}. Everything is drawn with
// DOM nodes and textContent, never innerHTML, so a task name cannot become markup.
"use strict";

const DATA = JSON.parse(document.getElementById("data").textContent);
const TEXT = DATA.text || window.PAGE_TEXT || {};

// Enter that ends a line. Not the Enter that picks a word in an input method: Chinese is typed with it.
const isEnter = (event) => event.key === "Enter" && !event.isComposing && event.keyCode !== 229;

// W3-14: a menu that closes on a press outside (pointerdown) must not let the click that follows act on what is under it. The next click is taken before anything sees it; it is dropped if none comes.
function eatNextClick() {
  const eat = (event) => { event.stopPropagation(); event.preventDefault(); document.removeEventListener("click", eat, true); };
  document.addEventListener("click", eat, true);
  setTimeout(() => document.removeEventListener("click", eat, true), 800);
}

// A message by name with its {placeholders} filled in. An unknown name shows itself.
function t(key, values) {
  const template = Object.prototype.hasOwnProperty.call(TEXT, key) ? TEXT[key] : key;
  return template.replace(/`/g, "").replace(/\{(\w+)\}/g, (whole, name) => (values && name in values ? String(values[name]) : whole));  // the marks are for a terminal; what a person fills in stays as it is
}

// The model of a chat as a person reads it. With Copilot Fusion the name alone would say a choice was made: it says who chose, and where the latest request went.
const fusionChat = (chat) => Boolean(chat) && chat.fusion !== null && chat.fusion !== undefined;
function modelWords(chat, name) {
  if (!fusionChat(chat) || chat.model === "auto") return name;
  return t("board.model.fusion", {model: name});
}
function modelTip(chat, tip) {
  return fusionChat(chat) ? t("board.model.fusion.tip", {model: chat.model_name || chat.model}) : tip;
}
// 1.9.5 (U-f): the one writer of a model's name, for the board, the task page, the subagents, the rounds and the report. The host's own name when it gives one; else the id as words
// ("claude-sonnet-5-5" -> "Claude Sonnet 5.5", "gpt-6-luna" -> "GPT 6 Luna"; GPT and GLM stay in capitals, o1, o3 stay as the vendor writes them; a provider in front and a date at the end are dropped).
// `short`: without the word Claude. The Python twin is `modelwords.words`; a test keeps the two the same.
function modelLabel(id, name, short) {
  const raw = String(id || "").trim().replace(/^.*\//, "");
  let words = String(name || "").trim();
  if (!words) {
    const kept = raw.replace(/-\d{8}$/, "").replace(/^claude[-_ ]?/i, "").replace(/(\d)[-_](\d)/g, "$1.$2").split(/[-_\s]+/).filter(Boolean);
    words = kept.map((word) => (/^(gpt|glm)$/i.test(word) ? word.toUpperCase() : /^[a-z]/.test(word) && !/^o\d/.test(word) ? word[0].toUpperCase() + word.slice(1) : word)).join(" ") || raw;
    if (words && kept.length && /^claude/i.test(raw)) words = "Claude " + words;
  }
  return short ? words.replace(/^claude\s+/i, "") : words;
}
const plainWords = (text) => String(text).replace(/`/g, "");  // words of the engine, written for a terminal

// h("td", {class: "num", title: "x"}, child, "text", [more])
function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === "style") node.style.cssText = value;
    else node.setAttribute(name, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function clock(seconds) {
  if (seconds === null || seconds === undefined) return "-";
  const total = Math.round(Math.max(0, seconds));
  if (total < 60) return t("unit.seconds", {s: total});
  if (total < 3600) return t("unit.minutes", {m: Math.floor(total / 60), s: total % 60});
  if (total < 86400) return t("unit.hours", {h: Math.floor(total / 3600), m: Math.floor((total % 3600) / 60)});
  return t("unit.days", {d: Math.floor(total / 86400), h: Math.floor((total % 86400) / 3600)});
}

// A size in bytes for a person (the Files tab, the size of the task folders).
function fileSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1048576) return Math.round(bytes / 1024) + " KB";
  if (bytes < 1073741824) return (bytes / 1048576).toFixed(bytes < 10485760 ? 1 : 0) + " MB";
  return (bytes / 1073741824).toFixed(1) + " GB";
}

// Credits for a person. The one rule: a spend that is not known (null) is the dash, never 0 (the list, the card, the numbers window).
function amount(value) {
  if (value === null || value === undefined) return "\u2013";
  if (Math.abs(value - Math.round(value)) < 0.05) return Math.round(value).toLocaleString("en-US");
  return value.toLocaleString("en-US", {minimumFractionDigits: 1, maximumFractionDigits: 1});
}

const share = (part, whole) => (part && whole ? part / whole : 0);
const percent = (value) => Math.round(value * 100) + "%";
// A UTC stamp as the local time of whoever opens the page: "YYYY-MM-DD HH:MM:SS", then cut like the stamp was (from, to).
function when(stamp, from, to) {
  const date = new Date(stamp || "");
  if (!stamp || isNaN(date.getTime())) return String(stamp || "").slice(from, to).replace("T", " ");
  const two = (value) => String(value).padStart(2, "0");
  const local = date.getFullYear() + "-" + two(date.getMonth() + 1) + "-" + two(date.getDate()) + " " + two(date.getHours()) + ":" + two(date.getMinutes()) + ":" + two(date.getSeconds());
  return local.slice(from, to);
}

// 1.9.2 (R4, 6.3): a time the board shows to a person, in words (today `12:18`; yesterday `Yesterday 21:49`; 2 to 6 days ago the weekday `Sunday 20:27`; older the date `24 Nov 09:10`; another year adds it).
// The full stamp and "n h ago" are the hover (`timeFull`). `stamp` is an ISO string or milliseconds; `seconds` adds `:25` (a footer); `now` is for the tests. A page that is a record (a file on disk, a saved copy: it is read on
// another day, when "today" would be wrong) keeps the full local stamp and has no hover. A stamp that does not parse is printed as it came (cut like `when`), never "NaN".
function timeLive() { return typeof location !== "undefined" && /^https?:$/.test(location.protocol) && !(typeof DATA !== "undefined" && DATA.snapshot); }
function timeWords(stamp, seconds, now) {
  const ms = typeof stamp === "number" ? stamp : Date.parse(stamp || "");
  if (!Number.isFinite(ms)) return typeof stamp === "number" ? "" : when(stamp, 0, seconds ? 19 : 16);
  if (!timeLive() && now === undefined) return when(ms, 0, seconds ? 19 : 16);
  const at = new Date(ms), here = new Date(now === undefined ? Date.now() : now), two = (n) => String(n).padStart(2, "0");
  const zh = /^zh/i.test(document.documentElement.lang || "en"), day = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const hm = two(at.getHours()) + ":" + two(at.getMinutes()) + (seconds ? ":" + two(at.getSeconds()) : ""), back = Math.round((day(here) - day(at)) / 86400000);
  if (back === 0) return hm;
  if (back < 0) return back >= -6 ? at.toLocaleDateString(zh ? "zh-CN" : "en-GB", {weekday: "long"}) + " " + hm : dated(at, here, zh) + " " + hm;  // a time still to come (a reminder's due time): not "today" by its clock alone
  if (back === 1) return t("ui.stamp.yesterday") + " " + hm;
  if (back <= 6) return at.toLocaleDateString(zh ? "zh-CN" : "en-GB", {weekday: "long"}) + " " + hm;
  return dated(at, here, zh) + " " + hm;
}
function dated(at, here, zh) {  // `24 Nov`, another year `28 Dec 2025`
  const year = at.getFullYear() !== here.getFullYear();
  return zh ? at.toLocaleDateString("zh-CN", year ? {year: "numeric", month: "long", day: "numeric"} : {month: "long", day: "numeric"})
    : at.toLocaleDateString("en-GB", year ? {day: "numeric", month: "short", year: "numeric"} : {day: "numeric", month: "short"});
}
// The hover of a time: `2026-12-01 21:49:03 · 15 h ago`. "" on a record page (its words are the full stamp already) and for a stamp that does not parse.
function timeFull(stamp, now) {
  const ms = typeof stamp === "number" ? stamp : Date.parse(stamp || "");
  if (!Number.isFinite(ms) || (!timeLive() && now === undefined)) return "";
  const at = new Date(ms), two = (n) => String(n).padStart(2, "0"), ago = Math.max(0, ((now === undefined ? Date.now() : now) - ms) / 1000);
  return at.getFullYear() + "-" + two(at.getMonth() + 1) + "-" + two(at.getDate()) + " " + two(at.getHours()) + ":" + two(at.getMinutes()) + ":" + two(at.getSeconds()) + " · " + t("super.center.ago", {time: clock(ago)});
}
// A time as a small element: the words, the full stamp in the hover.
function timeSpan(stamp, cls, seconds) {
  return h("span", {class: cls || null, title: timeFull(stamp) || null}, timeWords(stamp, seconds));
}

function kpi(value, label) {
  // A wide character (Chinese, full-width punctuation) takes the room of two: a long value is set smaller so it stays on one line.
  const room = Array.from(String(value)).reduce((total, char) => total + (char.codePointAt(0) > 0x2e7f ? 2 : 1), 0);
  return h("div", {class: "kpi"}, h("b", {class: room > 12 ? "long" : ""}, value), h("span", null, label));
}

// parts: [css class, value, tooltip]. Each part takes value / whole of the bar.
function bar(parts, whole, thin) {
  return h("div", {class: "bar" + (thin ? " thin" : "")}, parts
    .filter(([, value]) => value && whole)
    .map(([name, value, tip]) => h("i", {class: name, style: `width:${Math.min(100, (value / whole) * 100).toFixed(2)}%`, title: tip})));
}

// items: [css class, label, value text]
function legend(items) {
  return h("div", {class: "legend"}, items.map(([name, label, value]) => h("span", null, h("i", {class: name}), label + " ", h("b", null, value || ""))));
}

function table(head, rows) {
  return h("div", {class: "scroll"}, h("table", null, h("tr", null, head), rows));
}

const th = (text, numeric) => h("th", numeric ? {class: "num"} : null, text || "");
const num = (text) => h("td", {class: "num"}, text);
const thinkingLabel = (level, model) => (model && model.thinking && model.thinking.key === "tier" && model.thinking.labels[level]) || (level === "medium" ? t("desk.set.thinking.recommended", {level}) : level);
const tag = (text, kind) => h("span", {class: "tag" + (kind ? " " + kind : "")}, text);

// The one state of a task is told by the server (tasklife.state_of): new, closed, paused, waiting, working, quiet, unheld.
// A page that is not kept fresh cannot say "working" (the last five minutes it looked at are gone), so it says "quiet".
function stateOf(row, live) { return row.state === "working" && !live ? "quiet" : row.state || "quiet"; }
// 1.9.5 (step 12b): a call held for the person's approval: the task waits with the reason `confirm` (a tool confirmation) or `outbox` (an outside call, a git change, a command a rule holds) (the rail's "held", taskwin.js `lookOf`). Everywhere a state dot of such a task shows, it is amber with a small shield, and the
// hover starts with the legend word. A plain wait has no shield. A promoted task that waits for its Accept is not a held call.
const HELD_WHYS = ["confirm", "outbox"];  // a tool confirmation of the chat, a call (outside system, git, terminal) in the outbox; `auth`, `question`, `asking` are the person's answers, not a held call
const heldCall = (row) => Boolean(row && row.status === "open" && row.state === "waiting" && (HELD_WHYS.includes(row.waiting_why) || row.held_calls > 0) && !row.promoted_wait);  // `held_calls`: a call is held while the task waits for something that comes before it (the requirement, the plan)
const heldMark = (size) => h("span", {class: "held-mark", "aria-hidden": "true"}, uiIcon("shield", size || 12));
// 1.9.2 (U8): ONE state per task. The server decides it once per row build (tasklife.Shown: `state`, `state_why`, `state_v`, `working_since`); every place of the board draws these and nothing else: the list, the filters and
// their counts, the badges, the head of the task page, its bottom line, the "This round" bar, Super, the graph, the pop-out. A page never works a state out of the chat's status or the marks.
const STATE_WORDS = {working: "board.state.word.working", waiting: "board.state.word.waiting", error: "board.state.word.error", paused: "board.state.word.paused", quiet: "board.state.word.quiet", unheld: "board.state.word.unheld", closed: "board.state.word.closed", new: "board.state.word.new", broken: "board.state.word.broken"};
// The one word of a state (R5). The reason is the hover or a small second word, never another word for the state.
const stateWord = (state) => (STATE_WORDS[state] ? t(STATE_WORDS[state]) : t("board.state.word.quiet"));
// 1.9.32 (walk W5-01): the one count of "wait for you": an open task whose one state (the server's) is waiting. The Super button's badge, the Super head, the list's numbers card and the Runtime panel count with it; the
// list's "Needs you" group is these and the tasks in error (board.js `needs`), which the Super head counts beside them as errors.
const waitsForYou = (row) => Boolean(row) && row.status === "open" && stateOf(row, true) === "waiting";
const PROMOTED_WORDS = {pushed: "super.why.accept.pushed", committed: "super.why.accept.committed", held: "super.why.accept.held", failed: "super.why.accept.failed"};  // literal keys: the message tests find every key a page names
const PROMOTED_LONG = {pushed: "task.waiting.accept.pushed", committed: "task.waiting.accept.committed", held: "task.waiting.accept.held", failed: "task.waiting.accept.failed"};
// What a row says of its state: `{state, why, word, working, starting, stuck, since, idle_s}`. A page that is not kept fresh cannot say "working" (stateOf).
function stateInfo(row, live) {
  const state = stateOf(row, live), why = String((row && row.state_why) || "");
  const working = state === "working";
  const since = working && row.working_since ? Date.parse(row.working_since) : NaN;  // the one clock of the work: from the server, never from a redraw
  const starting = working && (why === "starting" || (!why && Boolean(row.starting && !row.starting.late)));
  const stuck = working && why === "stuck";
  const promoted = state === "waiting" ? String((row && row.promoted_wait) || "") : "";  // 1.9.4 (prototype H): a promoted task that waits for the Accept: its word says where the work is
  return {state, why, promoted, word: promoted ? t(PROMOTED_WORDS[promoted] || "super.why.accept") : stateWord(state), long: promoted ? t(PROMOTED_LONG[promoted] || "task.waiting.accept") : "", working, starting, stuck, since, idle_s: Number(row && row.idle_s) || 0};
}
// Stuck is a mark on Working: its hover says for how long the agent has been quiet.
const stuckTip = (info) => t("board.state.stuck.tip", {n: Math.max(1, Math.floor(info.idle_s / 60))});
// The reason a task waits, as a small second word (the hover has the long sentence): the `super.why.*` words, one table for the Super card and the pages.
const WHY_WORDS = {confirm: "super.why.confirm", question: "super.why.question", asking: "super.why.asking", outbox: "super.why.outbox", autorun: "super.why.autorun", req: "super.why.req", plan: "super.why.plan", promote: "super.why.promote",
  review: "super.why.review", recover: "super.why.recover", accept: "super.why.accept", commit: "super.why.commit", stopped: "", cancelled: "super.why.cancelled", error: "super.why.error",
  "go-req": "super.why.go", "go-plan": "super.why.go", "go-promote": "super.why.go", "go-recover": "super.why.go", "go-review": "super.why.go"};
const isStopping = (why, kind) => why === "cancelled" && kind === "stopping";  // the person pressed Stop and a worker has not ended yet
const whyWord = (why, promoted, kind) => (isStopping(why, kind) ? t("super.why.stopping") : why === "accept" && promoted ? t(PROMOTED_WORDS[promoted] || "super.why.accept") : WHY_WORDS[why] ? t(WHY_WORDS[why]) : "");  // 1.9.4: after a promote the wait for the Accept says where the work is
// A page keeps the highest `state_v` it saw for a task and never paints a lower one (a head and a bottom line that arrive out of order). `take(row)` gives the row to draw: the row itself, or, when it came late, a copy of it that
// carries the state fields of the newest row seen (one copy for one row, so a list that compares rows by identity still can). A row with no `state_v` (a saved page, an older board) is drawn as it is.
const STATEV = (function () {
  const FIELDS = ["state", "state_why", "state_v", "working_since", "idle_s", "idle_at", "waiting", "waiting_why", "waiting_kind", "waiting_from", "waiting_since", "waited_s", "waiting_tip", "promoted_wait", "ask", "starting", "unheld_s", "paused_since"];
  const seen = new Map(), copies = new WeakMap();
  function take(row, name) {
    const key = name || (row && (row.name || row.task)), v = row ? Number(row.state_v) : NaN;
    if (!key || !isFinite(v)) return row;
    const held = seen.get(key);
    if (!held || v >= held.v) {
      const fields = {};
      for (const field of FIELDS) if (field in row) fields[field] = row[field];
      seen.set(key, {v, fields});
      return row;
    }
    let copy = copies.get(row);
    if (!copy || copy.state_v !== held.v) { copy = Object.assign({}, row, held.fields); copies.set(row, copy); }
    return copy;
  }
  return {take, seen: (name) => (seen.has(name) ? seen.get(name).v : NaN), forget: (name) => seen.delete(name)};
})();
// "Stale" (F7): not a red line when the board is slow, but a small mark when what a page shows is older than 10 s because the live link is down (`STORE.link()` is not "stream"): no news at all, or only the slow poll. A slow answer
// is not stale. `STALE.age()` is the seconds (0: fresh); `STALE.watch(fn)` is told when it turns on or off (one timer of the page, only while there is something to watch).
const STALE = (function () {
  const LIMIT = 10;
  let since = 0, timer = 0, was = 0;
  const listeners = [];
  const linked = () => typeof STORE !== "undefined" && STORE.on() && STORE.link() === "stream";
  function age() {
    if (typeof STORE === "undefined" || !STORE.on() || linked()) { since = 0; return 0; }
    if (!since) since = Date.now();
    const down = (Date.now() - since) / 1000;
    const meta = typeof STORE.meta === "function" ? STORE.meta() : null, stamp = meta && meta.extra && meta.extra.as_of ? Date.parse(meta.extra.as_of) : NaN;
    const old = isNaN(stamp) ? 0 : (Date.now() - stamp) / 1000;
    return down >= LIMIT ? Math.round(Math.max(down, old)) : 0;
  }
  function tick() {
    const now = age() > 0 ? 1 : 0;
    if (now !== was) { was = now; for (const fn of listeners) { try { fn(now === 1); } catch (error) { /* a listener must not stop the others */ } } }
  }
  function watch(fn) { listeners.push(fn); if (!timer && typeof setInterval === "function") timer = setInterval(tick, 1000); }
  return {age, watch, limit: LIMIT};
})();
// What a task waits for, in the language of the page. The server words it too (`row.waiting`), but a board that runs while the language is changed may still send the
// old language for a while; the page's own table is always the one it shows. Waits with a detail in them (a command, a question, an environment) keep the server's words.
const PLAIN_WAITS = ["plan", "promote", "recover", "review", "req", "commit", "stopped", "cancelled", "go-req", "go-plan", "go-promote", "go-recover", "go-review", "outbox", "asking", "accept"];
// GO-SENT (W9-12): the go-on messages the board sends to a chat after an approval, exactly as chatsend.py `TEMPLATES` and `PLAIN` write them (test_task_page_faces.py fails when the two differ). They are
// sent in English, for the agent, and stay so; the page shows them in its own language (`desk.faces.go.<why>`), the text as sent in the hover. The one list of the page: live.js finds the board's go-on
// messages by the first sentence of each.
const GO_SENT = {
  "go-req": "Requirement confirmed (REQ.md). Go on.",
  "go-plan": "Plan approved (PLAN.md). Go on with TODO.md.",
  "go-promote": "Promote (write-back repo) approved. Go on with the promote and do what its output says, then stop and report.",
  "go-recover": "The repositories are put back. Try the promote (write-back repo) again.",
  "go-review": "The checks are decided. Go on.",
};
// The words of a go-on message in the page's language, or "" when `text` (without the `[ZH]` / `[EN]` mark) is not one: it must begin with a whole template, then end or go on with a new line (the person's notes,
// which stay as written). A text that only begins like one is not translated; on a page whose words are the sent ones (English) it is "" too.
function goWords(text) {
  const bare = String(text === undefined || text === null ? "" : text).replace(/^\s*\[(ZH|EN)\]\s*/, "").trim();
  for (const why of Object.keys(GO_SENT)) {
    const sent = GO_SENT[why];
    if (bare !== sent && !bare.startsWith(sent + "\n")) continue;
    const words = t("desk.faces.go." + why.slice(3));
    return words === sent ? "" : words + bare.slice(sent.length);  // the same words (an English page): nothing to translate
  }
  return "";
}
// GO-SENT end
// A clock that goes on counting between the board's events (the hub sends the time fields at most every 30 s): the node holds the seconds of the row and the moment it was drawn, and one timer of the page
// (it stops itself when no such node is on the page) writes seconds + the time since. Used for the "waited" of a row and the unheld time of a robot.
// (front-end rework) A time on the surface of a row is short: 45 s, 12 min, 1 h 40 min, 2 d 3 h; the exact one is in its hover card (clock()).
function shortClock(seconds) {
  if (seconds === null || seconds === undefined) return "\u2013";
  const total = Math.round(Math.max(0, seconds));
  if (total < 60) return t("unit.seconds", {s: total});
  if (total < 3600) return t("br.unit.min", {m: Math.floor(total / 60)});
  if (total < 86400) return t("unit.hours", {h: Math.floor(total / 3600), m: Math.floor((total % 3600) / 60)});
  return t("unit.days", {d: Math.floor(total / 86400), h: Math.floor((total % 86400) / 3600)});
}
let liveClockTimer = 0;
function tickLiveClocks() {
  const nodes = document.querySelectorAll(".live-clock");
  for (const node of nodes) {
    const text = (node.getAttribute("data-short") ? shortClock : clock)(Number(node.getAttribute("data-s")) + Math.floor((Date.now() - Number(node.getAttribute("data-at"))) / 1000));
    if (node.textContent !== text) node.textContent = text;
  }
  if (!nodes.length) { clearInterval(liveClockTimer); liveClockTimer = 0; }
}
function liveClock(seconds, short) {  // short: the row's form (shortClock)
  const node = h("span", {class: "live-clock", "data-s": String(seconds), "data-at": String(Date.now()), "data-short": short ? "1" : null}, (short ? shortClock : clock)(seconds));
  if (!liveClockTimer && typeof setInterval === "function" && typeof document !== "undefined") liveClockTimer = setInterval(tickLiveClocks, 1000);
  return node;
}
function waitText(row) {
  const key = "task.waiting." + row.waiting_why + (row.waiting_why === "outbox" && (row.waiting_kind === "git" || row.waiting_kind === "terminal") || isStopping(row.waiting_why, row.waiting_kind) ? "." + row.waiting_kind : "");  // 1.9.4 (step 4): a held git change or command says so
  return PLAIN_WAITS.includes(row.waiting_why) && Object.prototype.hasOwnProperty.call(TEXT, key) ? t(key) : row.waiting;
}
// The whole question or command a waiting task is held on, for the pointer (1.7.24): the chat's own words when the host told them, else what the wait means.
function waitTip(row) {
  const ask = row.ask && typeof row.ask === "object" ? row.ask : null;
  const own = String(row.waiting_tip || (ask && (ask.message || ask.command)) || "").trim();
  if (own) return ["question", "asking"].includes(row.waiting_why) || (ask && ask.kind === "question") ? MDLITE.plain(own) : own;  // words are shown without their marks, a command as it is
  return row.waiting_why === "asking" && Object.prototype.hasOwnProperty.call(TEXT, "desk.wait.asking") ? t("desk.wait.asking") : "";
}
// 1.8.5: a small turning circle (CSS, still under reduced motion), for "starting", "being created" and a button whose request has not come back.
const stepClock = (secs) => Math.floor(secs / 60) + ":" + String(secs % 60).padStart(2, "0");
// 1.9.5 (start steps, variant B "Segments"): the one look of the start steps of a new chat, in the Starting card (desk.js), the Just made row and the lobby (lobby.js `makingMarks`). A short bar per step, done grey, the
// current one white (ink) and alive (a quiet sweep, off with `html.lite` and reduced motion), the short label under it (the card) or beside it (the row); the long sentence and the step's place are the step's hover.
// `at`: the index of the current step; `mode`: run, or slow (amber); `o.small`: bars only, for a row; `o.secs`: how long the current step has run (when it is known).
function stepsNode(names, at, o) {
  o = o || {};
  const list = h("ol", {class: "stp" + (o.small ? " sm" : ""), "aria-label": t("waits.step.label")});
  names.forEach((name, index) => {
    const state = index < at ? "done" : index === at ? "cur" : "todo";
    const note = state === "done" ? t("waits.step.done") : state === "todo" ? t("waits.step.todo") : (o.secs !== null && o.secs !== undefined ? t("waits.stage.since", {time: stepClock(o.secs)}) : "");
    const tip = [t("waits.stage." + name), t("waits.step.n", {n: index + 1, total: names.length}) + (note ? ". " + note : ""), state === "cur" && o.mode === "slow" ? t("waits.stage.slow", {min: Math.max(3, Math.floor((o.secs || 0) / 60))}) : ""].filter(Boolean).join("\n");
    list.append(h("li", {class: "s " + state + (state === "cur" && o.mode === "slow" ? " slow" : ""), title: tip, "data-step": name}, h("span", {class: "m"}), o.small ? null : h("span", {class: "t"}, state === "done" && typeof uiIcon === "function" ? h("span", {class: "stp-tick", "aria-hidden": "true"}, uiIcon("check", 12)) : null, t("waits.step." + name))));
  });
  return list;
}
function spinner(extra) { return h("span", {class: "spin" + (extra ? " " + extra : ""), "aria-hidden": "true"}); }
// 1.8.5: a task's display name (`title`, set on its page) or its name; the hover of a display name says the task's name, which the agent and the commands use.
function shownName(row) { return String((row && (row.title || row.label)) || (row && (row.name || row.task)) || ""); }
function nameTip(row) { return row && (row.title || row.label) ? t("waits.title.tip", {name: row.name || row.task}) : ""; }
// 1.8.5: `row.starting` {what, since, late} (boardserve.settle): the board sent something and the agent has not been seen to start; the hover says what and when.
function startingTip(starting) {
  const what = Object.prototype.hasOwnProperty.call(TEXT, "waits.what." + starting.what) ? t("waits.what." + starting.what) : t("waits.what.other");
  return t(starting.late ? "waits.late.tip" : "waits.starting.tip", {what, at: timeWords(starting.since, true)});
}
// 1.8.50: a closed task just handed to an agent (Reopen and hand to the agent, checks after the close) and not late: no second Reopen while the first one starts.
const handedOff = (row) => Boolean(row && row.status === "closed" && row.starting && !row.starting.late && ["reopen", "after"].includes(row.starting.what));
const errorWords = (row) => String((row && row.error && row.error.message) || "") || t("waits.error.none");
// The confirmed state of a task as a tag. 1.9.x, step 51: what the person asked of the task and the board has not confirmed is drawn BESIDE it (intent.js), never in place of it: `stateTag` is the one
// place every view takes the tag from (List, Lobby card, task page header), so the intents of a task show in all of them in the same frame.
function stateTag(row, live) {
  const node = confirmedTag(row, live);
  return typeof INTENT !== "undefined" && row && row.name ? INTENT.wrap(node, row.name) : node;
}
function confirmedTag(row, live) {
  const info = stateInfo(row, live);
  if (info.starting && live !== false && row.status !== "closed") { const node = tag("", "run starting"); node.append(spinner(), info.word); node.title = row.starting ? startingTip(row.starting) : t("waits.starting"); return node; }  // 1.9.2 (U8): Working, from its first second; the spinner says it is starting
  const guard = live !== false && row.status === "open" && row.chat && row.chat.guard;  // (hook extension) the board did not send, or stopped the turn: the harness could not judge the calls
  if (guard && ["off", "nostart"].includes(guard.state)) { const node = tag(t("waits.notsent"), "hot"); node.title = guard.reason || ""; return node; }  // B1, B2: the yellow card of the task page
  if (guard && ["lost", "unjudged"].includes(guard.state)) { const node = tag(t("waits.error"), "bad"); node.title = guard.reason || ""; return node; }
  if (info.state === "error") { const node = tag(info.word, "bad"); node.title = MDLITE.plain(errorWords(row)); return node; }
  if (info.state === "waiting") {
    const held = heldCall(row), node = tag(info.word, "hot" + (held ? " held" : ""));
    node.title = [held ? t("board.win.rail.s.held") : "", waitText(row), waitTip(row)].filter(Boolean).join("\n");
    if (held) node.append(heldMark(11));  // 1.9.5: amber with a small shield; it is no text, so a reader of the tag's words (desk.js `stateMark`) is not changed
    return node;
  }
  if (info.state === "working") { const node = tag(info.word, "good run"); if (info.stuck) node.title = stuckTip(info); return node; }
  if (info.state === "quiet") return tag(info.word, "idle");
  if (info.state === "unheld") { const node = tag(info.word, "lost"); if (row.unheld_s !== null && row.unheld_s !== undefined) node.append(" \u00b7 ", liveClock(row.unheld_s)); return node; }
  return tag(info.word);
}
const card = (title, ...children) => h("div", {class: "card"}, title ? h("h2", null, title) : null, children);
const reviewsText = (checks, fails) => t("report.kpi.reviews.value", {checks, fails});

// A click copies the command; the person pastes it in a terminal. Nothing runs from a page on disk.
function copyCommand(button, command) {
  const doc = button.ownerDocument || document, win = doc.defaultView || window;  // the button may sit in the pop window: that window has the focus, so its clipboard takes the text
  const done = () => {
    button.textContent = t("board.copied");
    setTimeout(() => { button.textContent = button.dataset.label; }, 1500);
  };
  const fallback = () => {
    const area = h("textarea", {style: "position:fixed;opacity:0"}, command);
    doc.body.append(area);
    area.select();
    try { doc.execCommand("copy"); done(); } catch (error) { window.prompt(t("board.copy.manual"), command); }
    area.remove();
  };
  if (win.navigator.clipboard && win.isSecureContext) win.navigator.clipboard.writeText(command).then(done, fallback);
  else fallback();
}

// Poll every `seconds`: tick() returns a promise (or null: nothing to do now). After 3 misses in a row (the board server gave no answer: error.offline) polling stops and a notice
// says so, so a stopped server does not fill the console. One miss, or a refusal, changes nothing.
// While the page is hidden nothing is asked, and the first look after it shows again is at once. A round is skipped while the last request has not come back.
// A page in a frame that is not shown (a tab of the workbench that is not the open one, or the workbench closed) asks nothing either: there `document.hidden` stays false (1.8.25).
const unseen = () => { try { const frame = window.frameElement; return Boolean(frame) && (frame.hidden || !frame.getClientRects().length); } catch (error) { return false; } };
// 1.9.x: the same rule for a timer that is chained by hand (`setTimeout(next, ms)` after each answer): `inFront(fn, ms)` runs `fn` after `ms`, but a hidden page waits and runs it when the page shows again.
// Returns the timer of the wait; a caller that stops (a window that closed) says so in `fn` itself, as it did for a timer that fired late.
function inFront(fn, ms) {
  const run = () => {
    if (!document.hidden) { fn(); return; }
    const show = () => { if (document.hidden) return; document.removeEventListener("visibilitychange", show); fn(); };
    document.addEventListener("visibilitychange", show);
  };
  return setTimeout(run, ms);
}
function pollEvery(seconds, tick) {
  let misses = 0;
  let waiting = false, stopped = false;
  const timer = setInterval(go, seconds * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) go(); });
  function go() {
    if (document.hidden || waiting || unseen()) return;
    const run = tick();
    if (!run) return;
    waiting = true;
    run.then(() => { misses = 0; waiting = false; }, (error) => {
      waiting = false;
      if (!error || !error.offline) { misses = 0; return; }
      if (++misses < 3) return;
      clearInterval(timer);
      stopped = true;
      document.body.prepend(h("div", {class: "stopped-note", role: "alert"}, t("board.stopped")));
    });
  }
  return {stopped: () => stopped};  // a page that was parked asks this when it is shown again: a poll that stopped for good needs a reload
}

// What the task waits for, not what the person may do any time (nor a check they may say judged wrong): such an action is "hot".
const CONTROLS = ["pause", "resume", "close", "autorun on"];
const CHAT_ACTIONS = ["send", "answer", "steer", "stop", "confirm", "question"];  // the buttons that go through the link to VS Code: dimmed while it is down (shell.js)
const TALK = ["steer", "stop"];  // said to the agent while it works: the one thing a page may do then
const isHot = (row, item) => Boolean(row.waiting) && !CONTROLS.includes(item.action) && item.action !== "review dismiss";

// The button of one action ({action, command}) of a task row: it acts when the board server runs that action, else it copies the command.
// A served task with no chat to talk to: the chat buttons are grey with the reason, and with VS Code up a button beside them makes a new chat that picks the task up.
const chatGone = (row) => typeof SERVE !== "undefined" && Boolean(row.chat) && !row.chat.bound;
const chatNew = (row) => chatGone(row) && ["", "no-chat", "no-session"].includes(row.chat.why || "");
// 1.9.32: the one answer to "can a chat take this press?", read by the list row, the task page and Super alike: a button that talks to the chat (Send aside: its panel lets the person copy the message) is off when
// the task has no chat to talk to, and the way on is a new chat (`goOnButton`), when one can be made.
const needsChat = (row, action) => chatGone(row) && CHAT_ACTIONS.includes(action) && action !== "send";
const newChatNow = (row) => chatNew(row) && !row.starting;  // 1.9.13: not while the board makes the chat: a second press would make a second chat
// The chat is linked but Copilot dropped its extension and it never gets it back (the guard's `nostart`): only a new chat goes on. The task page's guard card and the list row both offer it from this.
const guardNewChat = (row) => typeof SERVE !== "undefined" && Boolean(row && row.status === "open" && row.chat && row.chat.bound && row.chat.guard && row.chat.guard.state === "nostart") && SERVE.runs("send");
function chatGoOn(name) {
  DOCK.start("harness-my-task", t("board.go.words", {task: name}), null, name);
}
function goOnButton(name, extra) {
  const button = h("button", {class: "act hot live chat-act" + (extra ? " " + extra : ""), type: "button"}, t("board.go.new"));
  button.addEventListener("click", () => chatGoOn(name));
  return button;
}
// A button label may end in dots ("answer..."); a dialog title does not.
function actionTitle(key) {
  return t("board.action." + key).replace(/\s*(\.{3}|\u2026)$/, "");
}
function actionButton(row, item, extra) {
  if (typeof INTENT !== "undefined" && INTENT.decision) { const own = INTENT.decision(row.name, item.action); if (own) return INTENT.stamp(own, {rank: 1, cls: extra});  }  // 1.9.2 (N5): this decision is held: the stamp with its Undo ring stands where the button was (intent.js)
  const label = t("board.action." + item.action.replace(" ", "-"));
  const shown = label;  // every label of the board starts with a capital, big or small (the texts are written so: `board.action.*`)
  const live = typeof SERVE !== "undefined" && SERVE.runs(item.action);  // serve.js is there only when the server sent the page
  const hot = isHot(row, item);
  // While the agent is in the middle of a turn nothing is pressed on the page: a question about the result is a doubt, and the person decides when the answer is in
  // (stop the agent in VS Code first, or wait for it to stop)
  const locked = typeof SERVE !== "undefined" && row.state === "working" && item.action !== "archive" && !TALK.includes(item.action);
  const button = h("button", {class: "act" + (CHAT_ACTIONS.includes(item.action) ? " chat-act" : "") + (hot ? " hot" : "") + (live ? " live" : "") + (locked ? " locked" : "") + (extra ? " " + extra : ""), type: "button", title: locked ? t("board.action.busy") : live ? "" : item.command, "data-label": shown}, shown);
  if (locked) button.disabled = true;
  if (live) SERVE.running(row.name, item.action, button);  // an approval that goes on behind the page (serve.js): a button drawn again says "working" too
  if (live && typeof INTENT !== "undefined" && INTENT.held(row.name, item.action) && !button.disabled) { button.disabled = true; button.title = t("waits.intent.conflict"); }  // another state change of this task is on its way (1.9.x, step 51)
  if (needsChat(row, item.action)) {  // Send stays: its panel lets the person copy the message
    button.disabled = true;
    button.classList.remove("hot");  // it asks for nothing now, and the button beside it is the one to press
    button.title = t("board.vs.why." + (row.chat.why || "no-chat"));
  }
  button.addEventListener("click", () => (locked ? null : live ? SERVE.act(button, row, item) : typeof TERM !== "undefined" ? TERM.run(item.command) : copyCommand(button, item.command)));  // a served page runs it in the Terminal window; a saved page can only copy
  return button;
}

// The kind of a task as a 16px line icon (no library). The name of the kind is the tooltip. Each icon: [tag, {attributes}] parts.
const KIND_ICONS = {
  dev: [["path", {d: "M2.8 13.2L8.4 7.6", "stroke-width": 2.4}], ["path", {d: "M7.6 1.8L14 8.2l-2.6 2.4L5 4.2z", fill: "currentColor", "stroke-width": 0.8}]],  // hammer: a filled head across a thick handle
  test: [["path", {d: "M6 2h4M7 2v4L3 13a1 1 0 0 0 1 1.5h8A1 1 0 0 0 13 13L9 6V2M5 10h6"}]],  // flask
  rca: [["circle", {cx: 7, cy: 7, r: 4.5}], ["path", {d: "M10.5 10.5L14 14"}]],  // magnifier
  qa: [["circle", {cx: 8, cy: 8, r: 6}], ["path", {d: "M6 6.3a2 2 0 1 1 3 1.7c-.7.4-1 .8-1 1.5M8 11.5v.5"}]],  // question
  kb: [["path", {d: "M3 2.5h8a2 2 0 0 1 2 2v9H5a2 2 0 0 1-2-2zM3 11.5a2 2 0 0 1 2-2h8"}]],  // book
  design: [["path", {d: "M2 3h12v10H2zM2 6.5h12M6 6.5V13"}]],  // blueprint
  other: [["circle", {cx: 3.5, cy: 8, r: 1}], ["circle", {cx: 8, cy: 8, r: 1}], ["circle", {cx: 12.5, cy: 8, r: 1}]],  // three dots
};
function lineSvg(parts) {  // a 16px line icon from [tag, {attributes}] parts, in the colour of the text
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  for (const [name, value] of Object.entries({viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.4", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) svg.setAttribute(name, value);
  for (const [tagName, attrs] of parts) {
    const part = document.createElementNS(ns, tagName);
    for (const [name, value] of Object.entries(attrs)) part.setAttribute(name, String(value));
    svg.append(part);
  }
  return svg;
}
function kindIcon(kind, text) {
  const wrap = h("span", {class: "kind-icon", title: text, role: "img", "aria-label": text});
  wrap.append(lineSvg(KIND_ICONS[kind] || KIND_ICONS.other));
  return wrap;
}

// The independent checks of a row (row.checks, from taskreview.dots) as one dot per wanted check: green for each pass in a row, red where the last one did not pass,
// turning while a check runs, hollow for the rest. A pass the work changed after counts no more: a green ring (1.8.59). No checks wanted: a dash.
function checkDots(row) {
  const info = row.checks;
  if (!info || !info.n) return h("span", {class: "dots-none"}, "-");
  const title = t("board.checks.tip", {n: info.n, passes: info.passes, total: info.total, fails: info.fails}) + (info.old ? " " + t("board.checks.old", {round: info.old_round}) : "");
  const dots = [];
  for (let at = 0; at < info.n; at++) {
    let kind = "";
    if (info.waived || at < info.passes) kind = "pass";
    else if (at === info.passes && info.pending) kind = "run";
    else if (at === info.passes && info.last && info.last !== "PASS") kind = "fail";
    else if (at < info.passes + (info.old || 0)) kind = "old";
    dots.push(h("i", {class: "cdot" + (kind ? " " + kind : "")}));
  }
  return h("span", {class: "cdots", title, role: "img", "aria-label": title}, dots);
}

// What the agent did last (`sub`: {at, what, text, kind}, from tasksub.py): "13:51 Edit DEV/a.sql", or "13:51 Reply <first line>". The time is the viewer's own.
function subNodes(sub) {
  const label = sub.what || (sub.kind === "reply" ? t("board.sub.reply") : "");
  return [sub.at ? [timeSpan(sub.at, "sub-at"), " "] : null, label ? h("b", null, label + " ") : null, sub.text || ""];
}

// The name of the workspace above a page, and the notice at its foot (the NOTICE file asks for it to be kept).
function brand() {
  const served = /^https?:$/.test(location.protocol);
  return h("div", {class: "brand"}, served ? h("a", {href: "/"}, t("board.brand")) : t("board.brand"));
}

function copyright() {
  return h("p", {class: "copyright"}, t("board.copyright"));
}

// --- shared small parts of the new look (front-end rework 2026-12, RULES §3, §4) ------------------------------------------------------------------------------------
// The board's own line icons as SVG nodes (never markup): uiIcon("clock", 14). One 16 px grid, a 1.5 round stroke, the colour of the text. The paths are the board's
// (live.js, rounds.js, chat.js, desk.js, shell.js, topmenu.js, dock.js); the ones the board had no drawing for are new: plug, hourglass, chart, copy, check, plus, moon,
// brain, chevron-down, info. An unknown name draws three dots. The size is set inline: page.css gives every <svg> the width of a chart.
const UI_ICONS = {
  clock: [16, ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z", "M8 4.8V8l2.2 1.4"]],
  warn: [16, ["M8 2.2l6 10.6H2z", "M8 6.6v3M8 11.2h.01"]],  // 1.9.2 (U8): the mark of a stuck turn
  credits: [16, ["M3 4.6v6.8c0 1.1 2.2 2 5 2s5-.9 5-2V4.6M3 8c0 1.1 2.2 2 5 2s5-.9 5-2", "M13 4.6c0 1.1-2.2 2-5 2s-5-.9-5-2 2.2-2 5-2 5 .9 5 2z"]],
  hourglass: [16, ["M4 2h8M4 14h8", "M5 2c0 3.2 3 4.2 3 6s-3 2.8-3 6M11 2c0 3.2-3 4.2-3 6s3 2.8 3 6"]],
  plug: [16, ["M5.8 2v3M10.2 2v3M4 5h8v2.4a4 4 0 0 1-8 0z", "M8 11.4V14"]],
  reader: [16, ["M2.5 3.5h11v9h-11zM9.5 3.5v9"]],
  chart: [16, ["M2.5 13.5h11", "M4.5 13.5V8.5M8 13.5V3.5M11.5 13.5V6.5"]],
  copy: [16, ["M5.5 5.5h7v8h-7z", "M3.5 10.5v-8h7"]],
  check: [16, ["M3.2 8.4l3 3 6.6-6.8"]],
  "check-box": [16, ["M2.5 3h11v10h-11z", "M5 8l2 2 4-4"]],
  plus: [16, ["M8 3v10M3 8h10"]],
  snow: [16, ["M8 2v12M2.8 5l10.4 6M13.2 5L2.8 11", "M6.3 2.9L8 4.4l1.7-1.5M6.3 13.1L8 11.6l1.7 1.5"]],  // (routing record) the cache was cold
  squeeze: [16, ["M2.5 4.5L6 8l-3.5 3.5M13.5 4.5L10 8l3.5 3.5"]],  // (routing record) the chat was compacted first
  x: [16, ["M4 4l8 8M12 4l-8 8"]],
  "arrow-up": [16, ["M8 13V3.2M3.6 7.4L8 3l4.4 4.4"]],  // 1.9.8: Send of the Help window
  square: [16, ["M4.5 4.5h7v7h-7z"]],  // 1.9.8: Stop of the Help window
  moon: [16, ["M13.2 9.4A5.6 5.6 0 1 1 6.6 2.8a4.4 4.4 0 0 0 6.6 6.6z"]],
  sun: [16, ["M8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6zM8 1v1.6M8 13.4V15M1 8h1.6M13.4 8H15M3 3l1.1 1.1M11.9 11.9L13 13M13 3l-1.1 1.1M4.1 11.9L3 13"]],
  brain: [16, ["M6 3.2a2 2 0 0 0-2.6 2 2.2 2.2 0 0 0-.9 3.6 2.2 2.2 0 0 0 1.4 3.4A2 2 0 0 0 6 13.2V3.2z", "M10 3.2a2 2 0 0 1 2.6 2 2.2 2.2 0 0 1 .9 3.6 2.2 2.2 0 0 1-1.4 3.4 2 2 0 0 1-2.1 1V3.2z", "M6 6.5h1.2M10 6.5H8.8M6 9.5h1.2M10 9.5H8.8"]],
  bell: [16, ["M4 11V7a4 4 0 1 1 8 0v4l1 1.5H3zM6.5 13.5a1.6 1.6 0 0 0 3 0"]],
  bolt: [16, ["M9 1.5L3.5 9h4l-.5 5.5L12.5 7h-4z"]],
  paperclip: [16, ["M13 7.5l-5.2 5.2a3 3 0 0 1-4.3-4.3l5.6-5.5a2 2 0 0 1 2.8 2.8L6.4 11.2a1 1 0 0 1-1.4-1.4l4.8-4.7"]],
  link: [16, ["M6.6 9.4a3 3 0 0 0 4.2 0l2.2-2.2a3 3 0 0 0-4.2-4.2l-.9.9M9.4 6.6a3 3 0 0 0-4.2 0L3 8.8a3 3 0 0 0 4.2 4.2l.9-.9"]],
  dots: [16, ["M3 8h.01M8 8h.01M13 8h.01"]],
  search: [16, ["M7 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM10 10l3 3"]],
  "search-l": [16, ["M7 12.5a5.5 5.5 0 1 0 0-11 5.5 5.5 0 0 0 0 11zM11 11l3.5 3.5"]],
  agent: [16, ["M2 2h5v5H2zM9 9h5v5H9zM4.5 7v3.5A1.5 1.5 0 0 0 6 12h3"]],
  run: [16, ["M3 4l4 4-4 4M8 12h5"]],
  list: [16, ["M2.5 4h11M2.5 8h11M2.5 12h11"]],
  history: [24, ["M4.5 12a7.5 7.5 0 1 0 2.2-5.3", "M4.5 4.5v3.2h3.2"]],
  "chevron-right": [16, ["M6 3.5 10.5 8 6 12.5"]], back: [16, ["M10 3.5 5.5 8 10 12.5"]], "arrow-right": [16, ["M3 8h10M9.5 4.5 13 8l-3.5 3.5"]],  // Automation
  "chevron-down": [16, ["M4 6.2l4 4 4-4"]],
  "arrow-down": [16, ["M8 3v9.5", "M4.3 8.8L8 12.5l3.7-3.7"]],  // H2 (2026-12-11): a Super card moved down (its grey old place, the "news" mark)
  "bring-down": [16, ["M8 2.5v8", "M4.3 7l3.7 3.7L11.7 7", "M3 13.5h10"]],  // H3: bring the waiting cards down to the foot of the chat
  reply: [16, ["M6.5 4L3 7.5 6.5 11", "M3 7.5h6.5a3.5 3.5 0 0 1 3.5 3.5v1.5"]],  // H2: the reply of a task the super agent sent to
  info: [16, ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z", "M8 7.2v3.6M8 5.1h.01"]],
  filter: [16, ["M2 3h12L9.5 8.5V13l-3-1.5V8.5z"]],
  sort: [16, ["M5 3v10M2.5 10.5L5 13l2.5-2.5", "M11 13V3M8.5 5.5L11 3l2.5 2.5"]],
  eye: [16, ["M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z", "M8 6.2a1.8 1.8 0 1 0 0 3.6 1.8 1.8 0 0 0 0-3.6z"]],
  again: [16, ["M13 8a5 5 0 1 1-1.7-3.8", "M13.2 2.4v2.9h-2.9"]],  // the round arrow of reopen.js
  "eye-off": [16, ["M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z", "M3 13L13 3"]],  // a watched job the board no longer looks at
  folderOpen: [16, ["M7 13H2.5V3.5H6l1.5 1.7h6V7", "M9.5 13.5l4.3-4.3M10.5 9H14v3.5"]],  // open a folder of the task in Finder or File Explorer
  pencil: [16, ["M10.5 2.5l3 3L5 14H2v-3z"]],
  pause: [16, ["M5.5 3.2v9.6M10.5 3.2v9.6"]],
  play: [16, ["M5 3l8 5-8 5z"]],
  ban: [16, ["M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z", "M3.8 3.8l8.4 8.4"]],
  db: [16, ["M3 3.8c0 1 2.2 1.9 5 1.9s5-.9 5-1.9-2.2-1.9-5-1.9-5 .9-5 1.9z", "M3 3.8v8.4c0 1 2.2 1.9 5 1.9s5-.9 5-1.9V3.8M3 8c0 1 2.2 1.9 5 1.9S13 9 13 8"]],  // 1.9.5: the connections chip of the task head
  shield: [16, ["M8 1.8l5.3 2v4.1c0 3-2.3 5.4-5.3 6.3-3-.9-5.3-3.3-5.3-6.3V3.8z"]],  // independent review
  columns: [16, ["M2.5 2.8h4v10.4h-4z", "M9.5 2.8h4v10.4h-4z"]],  // parallel workers
  loop: [16, ["M13 5.5A5.5 5.5 0 0 0 3.2 6.8", "M3 2.8v4h4", "M3 10.5a5.5 5.5 0 0 0 9.8 1.3", "M13 13.2v-4H9"]],  // autorun
  comment: [16, ["M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z"]],
  pull: [16, ["M4 2.4a1.6 1.6 0 1 1 0 3.2a1.6 1.6 0 1 1 0-3.2", "M4 10.4a1.6 1.6 0 1 1 0 3.2a1.6 1.6 0 1 1 0-3.2", "M12 10.4a1.6 1.6 0 1 1 0 3.2a1.6 1.6 0 1 1 0-3.2", "M4 5.6v4.8M12 10.4V6.5a2 2 0 0 0-2-2H7.5"]],
  fail: [16, ["M8 2.5a5.5 5.5 0 1 1 0 11a5.5 5.5 0 1 1 0-11", "M6 6l4 4M10 6l-4 4"]],
  ticket: [16, ["M6.6 9.4a3 3 0 0 0 4.2 0l2.2-2.2a3 3 0 0 0-4.2-4.2l-.9.9M9.4 6.6a3 3 0 0 0-4.2 0L3 8.8a3 3 0 0 0 4.2 4.2l.9-.9"]],
};
function uiIcon(name, size, extra) {
  const ns = "http://www.w3.org/2000/svg", def = UI_ICONS[name] || UI_ICONS.dots, px = String(size || 16);
  const svg = document.createElementNS(ns, "svg");
  for (const [key, value] of Object.entries({viewBox: "0 0 " + def[0] + " " + def[0], width: px, height: px, style: "width:" + px + "px;height:" + px + "px", fill: "none", stroke: "currentColor", "stroke-width": def[0] === 24 ? "1.6" : "1.5", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", focusable: "false", class: "ic" + (extra ? " " + extra : "")})) svg.setAttribute(key, value);
  for (const d of def[1]) { const path = document.createElementNS(ns, "path"); path.setAttribute("d", d); svg.append(path); }
  return svg;
}
// The watched jobs of a row (`row.watch`, core/watches.py `page`), for the Live line and the mark in the list: one way to say what each one is. The agent's guess of the time is never a limit here:
// no bar, no colour for "late"; only what is measured (how long it has run) and what went wrong.
const JOBS = (function () {
  const ORDER = ["failed", "lost", "unsure", "run", "done", "off"], ICON = {failed: "x", lost: "eye-off", unsure: "bell", run: "eye", done: "check", off: "eye-off"}, KEEP = 1800;
  const gone = (job) => ["message", "stop", "prompt", "wait"].includes(job.told);
  const kind = (job) => job.state === "watching" ? "run" : job.state === "stopped" ? "off" : job.told === "unsure" ? "unsure" : job.state === "timeout" || job.state === "blind" ? "lost" : job.state;
  const now = () => Date.now() / 1000;
  const list = (row) => (row && Array.isArray(row.watch) ? row.watch : []).filter((job) => job.state === "watching" || !(gone(job) || job.state === "stopped") || now() - (job.ended || 0) < KEEP)
    .sort((a, b) => ORDER.indexOf(kind(a)) - ORDER.indexOf(kind(b)) || (a.created || 0) - (b.created || 0));
  const open = (row) => list(row).filter((job) => !["done", "off"].includes(kind(job)));  // what is worth a mark: it runs, or something is wrong
  const ran = (job) => Math.max(0, (job.ended || now()) - (job.created || now()));
  const time = (job) => h("span", {class: "wj-t"}, job.state === "watching" ? liveClock(ran(job), true) : shortClock(ran(job)));
  return {kind, list, open, time, icon: (job) => ICON[kind(job)] || "eye", now};
})();
// 1.9.5: a small copy icon beside a name: a click copies `text()` and shows a tick for 1.5 s (the icon of the head's chat title, and of every list row's task name). `tip`: its hover.
function copyIcon(text, tip, cls) {
  const button = h("button", {type: "button", class: "ibtn copy-ic" + (cls ? " " + cls : ""), title: tip, "aria-label": tip}, uiIcon("copy", 13));
  let timer = 0;
  button.addEventListener("click", (event) => {
    event.stopPropagation(); event.preventDefault();
    const value = String(typeof text === "function" ? text() : text);
    const done = () => { clearTimeout(timer); button.classList.add("done"); button.replaceChildren(uiIcon("check", 13)); timer = setTimeout(() => { button.classList.remove("done"); button.replaceChildren(uiIcon("copy", 13)); }, 1500); };
    const fallback = () => { const area = h("textarea", {style: "position:fixed;opacity:0"}); area.value = value; document.body.append(area); area.select(); try { document.execCommand("copy"); done(); } catch (error) { window.prompt(t("board.copy.manual"), value); } area.remove(); };
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(value).then(done, fallback); else fallback();
  });
  return button;
}

// --- the context ring and its panel (1.9.5: the task head's ring and the ring of every list row are one drawing and one panel) ------------------------------------------------------------
const bigK = (value) => (value >= 1e6 ? (Math.round(value / 1e5) / 10).toString().replace(/\.0$/, "") + "M" : value >= 1000 ? Math.round(value / 1000) + "K" : String(Math.round(value)));
const ctxClass = (percentNow) => (percentNow > 70 ? "hot" : percentNow >= 50 ? "warm" : "");
const meterOf = (chat) => (chat && chat.bound && chat.context && typeof chat.context.percent === "number" ? chat.context : null);
const keptTokens = (meter) => (meter && meter.reserved_tokens > 0 ? Math.round(meter.reserved_tokens) : 0);  // 1.9.6 (D14): the output the model keeps is outside the window now
// The ring: grey under 50 %, amber from 50 % (the number shows), red over 70 %. An empty one (no figure yet) is the track only.
function ctxRing(percentNow, size) {
  const ns = "http://www.w3.org/2000/svg", radius = 6.2, length = 2 * Math.PI * radius, shown = Math.max(0, Math.min(100, percentNow || 0));
  const node = document.createElementNS(ns, "svg");
  for (const [name, value] of Object.entries({viewBox: "0 0 16 16", width: size || 18, height: size || 18, class: "st-ring" + (percentNow > 70 ? " bad" : percentNow >= 50 ? " warn" : ""), "aria-hidden": "true"})) node.setAttribute(name, String(value));
  const arc = (cls, extra) => { const part = document.createElementNS(ns, "circle"); for (const [name, value] of Object.entries({cx: 8, cy: 8, r: radius, class: cls, ...extra})) part.setAttribute(name, String(value)); node.append(part); };
  arc("st-track", {});
  if (shown > 0) arc("st-arc", {"stroke-dasharray": (length * shown / 100).toFixed(2) + " " + length.toFixed(2), transform: "rotate(-90 8 8)"});
  return node;
}
const canCompactChat = (chat) => Boolean(typeof SERVE !== "undefined" && chat && chat.bound && SERVE.runs("send"));
// Compact: one confirm, then the server sends /compact to an idle chat. The only place a control mark goes out, and only for this click.
function askCompactFor(task) {
  const said = h("div", {class: "bad"});
  const yes = h("button", {class: "act hot", type: "button"}, t("desk.compact.confirm"));
  const no = h("button", {class: "act", type: "button"}, t("board.serve.cancel"));
  const dialog = SERVE.dialog([h("h2", null, t("desk.compact.title", {name: task})), h("p", null, t("desk.compact.warn")), h("div", {class: "row"}, yes, no), said]);
  no.addEventListener("click", dialog.close);
  yes.addEventListener("click", () => {
    yes.disabled = true; yes.textContent = t("board.serve.working");  // worked out behind (actions.js): the button says so until the outcome
    ACTIONS.call("/api/compact", {task}, {act: "compact"}).then(() => { dialog.close(); SERVE.done(); },
      (error) => { said.replaceChildren(...SERVE.reasons(error.message)); yes.disabled = false; yes.textContent = t("desk.compact.confirm"); });
  });
}
function compactButtonFor(task, chat, extra) {
  const idle = chat && chat.state === "idle";
  const button = h("button", {type: "button", class: "act chat-act" + (extra ? " " + extra : "") + (idle ? "" : " is-off"), "aria-disabled": idle ? null : "true", title: t(idle ? "desk.compact.tip" : "desk.compact.busy")}, t("desk.compact.go"));
  button.addEventListener("click", () => { if (button.getAttribute("aria-disabled") !== "true") askCompactFor(task); });
  return button;
}
// Go on in a new chat (1.6.109): the other way out of a long chat. A new chat in VS Code picks the task up from its files (`harness-my-task`); the board binds it at once and the old chat stays in VS Code.
// Only while the chat is idle: two agents must not work on one task at once. Greyed while the chat runs, with its reason as a hover: `aria-disabled`, not `disabled` (a disabled button shows no hover and takes no focus).
function newChatButtonFor(task, chat, extra) {
  const idle = chat && chat.state === "idle";
  const button = h("button", {type: "button", class: "act chat-act" + (extra ? " " + extra : "") + (idle ? "" : " is-off"), "aria-disabled": idle ? null : "true", title: t(idle ? "desk.newchat.tip" : "desk.newchat.busy")}, t("desk.newchat.go"));
  button.addEventListener("click", () => { if (button.getAttribute("aria-disabled") !== "true") chatGoOn(task); });
  return button;
}
// 1.9.7 (walk): what a ring says with no measure yet: "No chat yet" only when there is none; a chat that is bound has just used nothing so far.
const ctxNone = (chat) => t(chat && chat.bound ? "desk.ctx.unused" : "desk.ctx.none");

// The panel a ring opens. `opts`: {task, chat (the row's chat), on (Harness cost optimization is on), can (Compact and New chat may be pressed)}.
function ctxPanelOf(opts) {
  const chat = opts.chat, meter = meterOf(chat), on = Boolean(opts.on), parts = chat && Array.isArray(chat.parts) && chat.parts.length ? chat.parts : null;
  const level = meter ? ctxClass(meter.percent) : "";
  const box = h("div", {class: "tk-cx tk-pop-ctx"},
    h("div", {class: "tk-cx-big" + (level ? " " + level : "")}, meter ? t("desk.ctx.big", {percent: Math.round(meter.percent)}) : t("desk.ctx.label") + " —"),
    meter ? h("span", {class: "tk-cb wide" + (level ? " " + level : "")}, h("i", {style: "width:" + Math.max(0, Math.min(100, meter.percent)) + "%"})) : null,
    h("div", {class: "sub"}, meter ? [t("desk.ctx.of", {used: bigK(meter.used), window: bigK(meter.window)}), keptTokens(meter) ? " · " + t("desk.ctx.kept", {n: bigK(keptTokens(meter))}) : ""].join("") : ctxNone(chat)));
  if (level) box.append(h("div", {class: "set-warn"}, t("desk.ctx.level." + level)));
  if (chat && chat.compact_failed) box.append(h("div", {class: "set-warn"}, t("desk.ctx.compact.failed")));  // 1.9.6: the newest turn is a /compact that left the chat as it was; no retry for a person's Compact
  if (opts.can) {
    const first = compactButtonFor(opts.task, chat, on ? "" : "hot live"), second = newChatButtonFor(opts.task, chat, on ? "" : "hot live");
    box.append(h("div", {class: "tk-cx-go"}, first, second));
    if (on) box.append(h("div", {class: "sub"}, t("desk.ctx.auto")));
  }
  const rows = ["system", "user", "other"].map((group) => [group, (parts || []).filter((row) => row.group === group)]).filter(([, list]) => list.length);
  if (chat && (typeof chat.cost === "number" || rows.length)) {
    const more = h("details", {class: "tk-cx-more"}, h("summary", null, t("desk.ctx.details")));
    if (typeof chat.cost === "number") more.append(h("div", {class: "tk-part"}, h("span", {class: "tk-pn"}, t("desk.ctx.cost")), h("b", null, t("desk.ctx.cost.v", {n: chat.cost}))));
    for (const [group, list] of rows) {
      more.append(h("div", {class: "st-head tk-cx-h"}, t("desk.ctx.group." + group)));
      for (const row of list) more.append(h("div", {class: "tk-part"}, h("span", {class: "tk-pn"}, row.key ? t("desk.ctx.part." + row.key) : row.label), h("span", {class: "tk-pv"}, row.percent.toFixed(1) + "%")));
    }
    box.append(more);
  }
  return box;
}
// A state is one dot and one word (RULES §3): kind = waits | working | running | failed | quiet | paused | done. `tip`: the long sentence, in the hover card.
function stateDot(kind, word, tip) {
  const node = h("span", {class: "sdw " + kind, title: tip || null, tabindex: tip ? "0" : null}, kind === "done" ? uiIcon("check", 13) : null, word);
  return node;
}
// "Details: Always / On hover" (F5): how much a row of the board shows at rest. Kept in this browser; the page's <html> carries it as data-details, so CSS alone hides
// or shows the line (a touch screen always shows it). Default: on hover (the minimal look).
const DETAILS = (function () {
  const KEY = "harness.board.details";
  let mode = "hover";
  try { mode = localStorage.getItem(KEY) === "always" ? "always" : "hover"; } catch (error) { /* kept for this page only */ }
  const paint = () => { if (typeof document !== "undefined" && document.documentElement) document.documentElement.setAttribute("data-details", mode); };
  paint();
  const watchers = [];
  return {
    get: () => mode,
    set(next) { mode = next === "always" ? "always" : "hover"; try { localStorage.setItem(KEY, mode); } catch (error) { /* this page only */ } paint(); for (const fn of watchers) fn(mode); },
    watch(fn) { watchers.push(fn); },
  };
})();

// --- the hover card (1.7.9; upgraded in the front-end rework, RULES §8) ------------------------------------------------------------------------------------------------
// One card for every page. Sources: any element with a `title` (its text, line by line; a short label before ": " is bold, ✓ and ✗ are green and orange), or with
// `data-tip` and a function `_tip` that gives a string or a node (status.js marks, rounds.js icons; built from the page's own data: a hover never asks the server).
//  - Mouse: it shows after 220 ms of the pointer resting on the element; it stays while the pointer is on the card; it hides 0.3 s after the pointer left both.
//    Its text can be selected. `data-copy` on the element puts a copy icon after the card's last line (the value, or the element's text); a `[data-copy]` node inside a
//    built card gets its own copy icon.
//  - Keyboard: Tab focus opens it at once, Esc closes it.
//  - Touch: an info-only element (a state, a mark, a number) opens and closes on a tap; an action element (button, link, input) acts on a tap, and a long press (0.5 s)
//    shows its card instead (the click that follows is dropped). A tap elsewhere closes.
//  - Four things it keeps up with (the bugs found on the prototype kit):
//      scroll  a scroll that Tab focus causes moves the card with its element; a scroll of something that does not hold the element changes nothing; any other scroll closes it.
//      redraw  the element was removed or hidden (the page drew itself again, a menu or a dialog closed): the card closes at once.
//      menus   a menu item's card sits beside the menu, never over the next item; the item a menu focuses on opening ([role=menu][data-fresh]) shows no card until an arrow key.
//      dialogs a page's own focus() (a dialog's first field, a menu's first item, the opener after a close) goes through HOVER.quietly(fn): no card opens for it.
// While the card is up the element's `title` is kept aside (the browser's own slow tooltip stays away) and put back when it hides; a page that sets the title meanwhile
// gets its new words shown.
const HOVER = (function hoverCard() {
  if (typeof document === "undefined") return {quietly: (fn) => fn(), hush() {}, close() {}, open() {}, isOpen: () => false};
  if (window.HOVER) return window.HOVER;
  const WAIT = 220, LEAVE = 300, PRESS = 500, GAP = 7, EDGE = 8, GRACE = 200;
  const SEL = "[title],[data-tip],[data-tip-kept]";  // data-tip-kept: the element whose card is up (its title is kept aside meanwhile)
  const ACTION = "button,a[href],input,select,textarea,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=switch],[role=checkbox]";
  let cur = null;  // {target, card, text}
  let showTimer = 0, hideTimer = 0, pressTimer = 0, liveTimer = 0, suppress = null, lastType = "mouse", quiet = 0, focusAt = 0, watch = null, gone = null;

  const sourceOf = (node) => {
    const target = node && node.closest ? node.closest(SEL) : null;
    if (!target || target.closest(".hover-card")) return null;
    if (target.hasAttribute("data-tip") && typeof target._tip === "function") return target;
    const text = target.getAttribute("title");
    return text && text.trim() ? target : (target.dataset.tipKept !== undefined ? target : null);
  };
  const isInfo = (target) => !target.matches(ACTION) && !target.closest(ACTION);

  // One line of a text card: a short label before the first colon is bold ("finance IST: …"); ✓ and ✗ are green and orange.
  function cardLine(line) {
    const row = document.createElement("div");
    const at = line.indexOf(": ");
    const head = at > 0 && at <= 28 && !/^https?$/.test(line.slice(0, at)) ? line.slice(0, at + 1) : "";
    if (head) row.append(Object.assign(document.createElement("b"), {textContent: head}), " ");
    for (const part of (head ? line.slice(at + 2) : line).split(/([✓✗])/)) {
      if (part === "✓" || part === "✗") row.append(Object.assign(document.createElement("span"), {className: part === "✓" ? "mk ok" : "mk bad", textContent: part}));
      else if (part) row.append(part);
    }
    return row;
  }
  function copyButton(value) {
    const button = h("button", {type: "button", class: "hv-copy", tabindex: "-1", "aria-label": t("ui.copy")}, uiIcon("copy", 13));
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      const done = () => { button.classList.add("done"); button.replaceChildren(uiIcon("check", 13)); setTimeout(() => { button.classList.remove("done"); button.replaceChildren(uiIcon("copy", 13)); }, 1200); };
      const fallback = () => { const box = h("textarea", {style: "position:fixed;opacity:0"}); box.value = value; document.body.append(box); box.select(); try { document.execCommand("copy"); } catch (error) { /* nothing more to try */ } box.remove(); done(); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(value).then(done, fallback); else fallback();
    });
    return button;
  }
  function content(target) {
    if (target.hasAttribute("data-tip") && typeof target._tip === "function") {
      const made = target._tip();
      if (made === null || made === undefined || made === "") return null;
      return typeof made === "string" ? made.split("\n").filter((line) => line.trim()).map(cardLine) : [made];
    }
    const text = target.getAttribute("title") || target.dataset.tipKept || "";
    return text.trim() ? text.split("\n").filter((line) => line.trim()).map(cardLine) : null;
  }
  function fill(card, target) {
    const parts = content(target);
    if (!parts) return false;
    card.replaceChildren(...parts);
    for (const mark of Array.from(card.querySelectorAll("[data-copy]"))) if (!(mark.nextSibling && mark.nextSibling.classList && mark.nextSibling.classList.contains("hv-copy"))) mark.after(copyButton(mark.getAttribute("data-copy") || mark.textContent.trim()));
    if (target.hasAttribute("data-copy")) (card.lastElementChild || card).append(copyButton(target.getAttribute("data-copy") || target.textContent.trim()));
    return true;
  }

  // --- placing: below the element, centred, inside the window; above when there is no room below; a menu item's card beside the menu
  function place(card, target) {
    const width = document.documentElement.clientWidth, height = document.documentElement.clientHeight, at = target.getBoundingClientRect();
    card.style.left = "0px"; card.style.top = "0px"; card.style.visibility = "hidden";
    if (!card.isConnected) document.body.append(card);
    const size = card.getBoundingClientRect();
    const clampX = (x) => Math.max(EDGE, Math.min(x, width - EDGE - size.width)), clampY = (y) => Math.max(EDGE, Math.min(y, height - EDGE - size.height));
    const menu = target.closest(".menu,[role=menu]"), side = menu ? menu.getBoundingClientRect() : at;
    const spots = {
      down: {x: clampX(at.left + at.width / 2 - size.width / 2), y: at.bottom + GAP, ok: at.bottom + GAP + size.height <= height - EDGE},
      up: {x: clampX(at.left + at.width / 2 - size.width / 2), y: at.top - GAP - size.height, ok: at.top - GAP - size.height >= EDGE},
      right: {x: side.right + GAP, y: clampY(at.top), ok: side.right + GAP + size.width <= width - EDGE},
      left: {x: side.left - GAP - size.width, y: clampY(at.top), ok: side.left - GAP - size.width >= EDGE},
    };
    const order = menu ? ["right", "left", "down", "up"] : ["down", "up", "right", "left"];
    const pick = order.find((name) => spots[name].ok) || "down";
    card.classList.toggle("up", pick === "up");
    card.classList.toggle("hv-through", Boolean(target.closest(".tk-tabs")));  // 1.9.7 (B2): the card of a tab lies over the row under it (the sub-tabs): it takes no pointer
    card.style.left = Math.round(clampX(spots[pick].x)) + "px"; card.style.top = Math.round(clampY(spots[pick].y)) + "px"; card.style.visibility = "";
  }

  // --- show and hide
  function open(target) {
    if (cur && cur.target === target) { clearTimeout(hideTimer); return; }
    close();
    const card = h("div", {class: "hover-card", role: "tooltip", id: "hover-card"});
    if (!fill(card, target)) return;
    const kept = target.getAttribute("title");
    if (kept !== null) {
      target.dataset.tipKept = kept;
      if (!target.getAttribute("aria-label") && !target.textContent.trim()) target.setAttribute("aria-label", kept.split("\n")[0]);
      target.removeAttribute("title");  // the browser's own tooltip stays away while the card is up
    }
    card.addEventListener("pointerenter", () => clearTimeout(hideTimer));
    card.addEventListener("pointerleave", (event) => { if (event.pointerType !== "touch") leaveSoon(); });
    place(card, target);
    target.setAttribute("aria-describedby", "hover-card");
    cur = {target, card};
    // a page that refreshes sets the title again while the card is up: moved aside too, and its new words shown
    watch = new MutationObserver(() => {
      const fresh = target.getAttribute("title");
      if (fresh === null) return;
      target.removeAttribute("title");
      if (!fresh.trim()) { close(); target.setAttribute("title", fresh); return; }
      if (fresh !== target.dataset.tipKept) { target.dataset.tipKept = fresh; fill(card, target); place(card, target); }
    });
    watch.observe(target, {attributes: true, attributeFilter: ["title"]});
    // the element is gone or hidden (the page drew itself again, a menu or a dialog closed): its card goes at once
    gone = new MutationObserver(() => { if (cur && (!cur.target.isConnected || !cur.target.getClientRects().length)) close(); });
    gone.observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class", "style"]});
    if (target.hasAttribute("data-tip") && target.querySelector(".st-run,.live-clock")) liveTimer = setInterval(() => { if (cur && cur.target === target && !hasSelection(cur.card)) { fill(cur.card, target); } }, 1000);  // a card with a running time moves with it
  }
  const hasSelection = (card) => { const picked = window.getSelection && window.getSelection(); return Boolean(picked && !picked.isCollapsed && card.contains(picked.anchorNode)); };
  function close() {
    clearTimeout(showTimer); clearTimeout(hideTimer); clearInterval(liveTimer); liveTimer = 0;
    if (watch) { watch.disconnect(); watch = null; }
    if (gone) { gone.disconnect(); gone = null; }
    if (!cur) return;
    const target = cur.target;
    target.removeAttribute("aria-describedby");
    if (target.dataset.tipKept !== undefined) { if (target.getAttribute("title") === null) target.setAttribute("title", target.dataset.tipKept); delete target.dataset.tipKept; }
    cur.card.remove();
    cur = null;
  }
  const leaveSoon = () => { clearTimeout(hideTimer); hideTimer = setTimeout(close, LEAVE); };
  const wantShow = (target) => { clearTimeout(showTimer); showTimer = setTimeout(() => open(target), WAIT); };

  // --- mouse and pen
  // 1.9.7 (B5): a card does not open for a pointer that has not moved. Where the page changes under a resting pointer (a window opens under the click, the card that Esc closed leaves
  // the element under it) the browser says "pointer over" again with no movement: that is not the person pointing at it. `hush()` waits for a real move (4 px) before any card may open.
  let pos = null, hushed = null;
  const movedFrom = (from, event) => from.x === null || Math.hypot(event.clientX - from.x, event.clientY - from.y) >= 4;
  function hush() { hushed = {x: pos ? pos.x : null, y: pos ? pos.y : null}; clearTimeout(showTimer); }
  document.addEventListener("pointermove", (event) => { if (event.pointerType !== "touch" && hushed && movedFrom(hushed, event)) hushed = null; if (!hushed) pos = {x: event.clientX, y: event.clientY}; }, true);
  document.addEventListener("pointerdown", (event) => { if (event.pointerType !== "touch") pos = {x: event.clientX, y: event.clientY}; }, true);
  document.addEventListener("pointerover", (event) => {
    if (event.pointerType === "touch") return;
    if (hushed) { if (movedFrom(hushed, event)) hushed = null; else return; }
    pos = {x: event.clientX, y: event.clientY};
    lastType = event.pointerType || "mouse";
    if (event.target.closest && event.target.closest(".hover-card")) { clearTimeout(hideTimer); return; }
    const target = sourceOf(event.target);
    if (!target) return;
    if (cur && cur.target === target) { clearTimeout(hideTimer); return; }
    wantShow(target);
  }, true);
  document.addEventListener("pointerout", (event) => {
    if (event.pointerType === "touch") return;
    const to = event.relatedTarget;
    if (cur && to && (cur.card.contains(to) || cur.target.contains(to))) return;  // still on the element or on its card
    const from = event.target.closest ? event.target.closest(".hover-card, " + SEL) : null;
    if (!from) return;
    if (to && from.contains(to)) return;
    clearTimeout(showTimer);
    if (cur && (cur.target === from || cur.card === from || cur.target.contains(from))) leaveSoon();
  }, true);
  // --- keyboard
  document.addEventListener("focusin", (event) => {
    focusAt = performance.now();
    const target = sourceOf(event.target);
    if (!target || quiet) return;
    if (target.closest("[role=menu][data-fresh]")) return;  // the first item of a menu that has just opened: wait for the first arrow key
    if (target.matches(":focus-visible")) { clearTimeout(showTimer); open(target); }
  }, true);
  document.addEventListener("keydown", (event) => {
    if (/^(Arrow(Up|Down)|Home|End)$/.test(event.key)) { const menu = event.target.closest && event.target.closest("[role=menu][data-fresh]"); if (menu) delete menu.dataset.fresh; }
    if (event.key === "Escape" && cur) { hush(); close(); }  // 1.9.7 (B5): the card that Esc closed does not come back under a pointer that rests
  }, true);
  document.addEventListener("focusout", (event) => {
    if (cur && cur.target === sourceOf(event.target) && !(event.relatedTarget && cur.card.contains(event.relatedTarget))) close();
  }, true);
  // --- touch: a tap on an info element, a long press on an action element
  document.addEventListener("pointerdown", (event) => {
    lastType = event.pointerType || "mouse";
    const inCard = event.target.closest && event.target.closest(".hover-card");
    if (event.pointerType !== "touch") { if (!inCard) { close(); pos = {x: event.clientX, y: event.clientY}; hush(); } return; }  // 1.9.7 (B2): a click closes the card, and it does not come back while the pointer rests where it clicked (the page may draw the element again)
    clearTimeout(pressTimer);
    const target = sourceOf(event.target);
    if (!inCard && (!target || !isInfo(target)) && !(cur && cur.target === target)) close();
    if (!target || isInfo(target)) return;
    const x = event.clientX, y = event.clientY;
    pressTimer = setTimeout(() => { suppress = target; open(target); }, PRESS);
    const cancel = (up) => {
      if (up.type === "pointermove" && Math.hypot(up.clientX - x, up.clientY - y) < 10) return;
      clearTimeout(pressTimer);
      for (const name of ["pointermove", "pointerup", "pointercancel"]) document.removeEventListener(name, cancel);
    };
    for (const name of ["pointermove", "pointerup", "pointercancel"]) document.addEventListener(name, cancel);
  }, true);
  document.addEventListener("click", (event) => {
    if (suppress && suppress.contains(event.target)) { suppress = null; event.preventDefault(); event.stopPropagation(); return; }  // the long press showed the card: the action does not run
    suppress = null;
    if (lastType !== "touch") return;
    if (event.target.closest && event.target.closest(".hover-card")) return;
    const target = sourceOf(event.target);
    if (target && isInfo(target)) { if (cur && cur.target === target) close(); else open(target); }
    else if (!target) close();
  }, true);
  document.addEventListener("contextmenu", (event) => { if (lastType === "touch" && sourceOf(event.target)) event.preventDefault(); });
  // --- scroll: Tab focus that brings the element into view moves the card with it; a scroll that does not hold the element changes nothing; any other scroll closes it
  document.addEventListener("scroll", (event) => {
    if (!cur) return;
    const from = event.target;
    if (from && from.nodeType === 1 && (from.closest(".hover-card") || !from.contains(cur.target))) return;
    const held = cur.target.contains(document.activeElement) && document.activeElement !== document.body;
    if (held && (cur.target.matches(":focus-visible") || performance.now() - focusAt < GRACE)) place(cur.card, cur.target);
    else close();
  }, true);
  window.addEventListener("resize", () => close());

  // run fn (a page's own focus() call) without a card opening for it
  function quietly(fn) { quiet++; try { return fn(); } finally { quiet--; } }
  const api = {quietly, hush, close, open, isOpen: () => Boolean(cur), current: () => (cur ? cur.card : null)};
  window.HOVER = api;
  return api;
})();

// (1.8.39) The robot and the name at the top left: on a served board they go back to the Enter screen. A saved page keeps a plain title.
function homeMark() {
  const mark = h("h1", null, h("span", {class: "br-bn"}, t("board.brand")));
  if (!DATA.serve || typeof DOCK === "undefined") return mark;
  mark.classList.add("lb-home");
  mark.setAttribute("role", "link");
  mark.setAttribute("tabindex", "0");
  mark.setAttribute("aria-label", t("board.brand") + t("board.colon") + t("dock.home"));
  mark.addEventListener("click", () => DOCK.enterScreen());
  mark.addEventListener("keydown", (event) => { if (isEnter(event) || event.key === " ") { event.preventDefault(); DOCK.enterScreen(); } });
  return mark;
}

// --- 1.9.8: the blocks of mdtree.py drawn plainly, for the board's own windows (Help, Super): links only to http(s) and mailto; a path is code, or a link to a file of the task when `place` says
// so. A code block has a Copy button (`.md-code`, ui.css). `place(text, label)`: a node for a place in a task (a link), or null. The task page draws the same blocks with more (desk.js `blocks`: copy buttons, runs, evidence chips).
const MDLITE = (function () {
  const FILE_WORD = /[^\s,;，；。`'"()（）<>\[\]]+\.[A-Za-z0-9]{1,8}(?::\d+(?:-\d+)?)?/g;
  function words(text, place) {
    if (!place || !/\.[A-Za-z0-9]/.test(text)) return [text];
    const out = [];
    let from = 0;
    for (const found of text.matchAll(FILE_WORD)) {
      const link = place(found[0], found[0]);
      if (!link) continue;
      out.push(text.slice(from, found.index), link);
      from = found.index + found[0].length;
    }
    out.push(text.slice(from));
    return out;
  }
  function spans(list, place) {
    return (list || []).map((span) => {
      if (span.t === "text") return words(span.v, place);
      if (span.t === "br") return h("br");
      if (span.t === "code") return (place && place(span.v, h("code", null, span.v))) || h("code", null, span.v);
      if (span.t === "b") return h("strong", null, spans(span.c, place));
      if (span.t === "i") return h("em", null, spans(span.c, place));
      if (span.t === "s") return h("s", null, spans(span.c, place));
      if (span.t === "a") {
        if (/^(https?:|mailto:)/i.test(span.href || "")) return h("a", {href: span.href, target: "_blank", rel: "noopener noreferrer"}, spans(span.c, place));
        return (place && place(span.href || "", spans(span.c))) || h("code", null, spans(span.c));  // a path of the repository is shown as a path
      }
      if (span.t === "img") return span.alt || "";
      if (span.c) return spans(span.c, place);
      return span.v || "";
    });
  }
  const stamp = (one) => (one.date ? h("span", {class: "md-date"}, one.date + (one.time ? " " + one.time : "")) : null);  // the parser takes a leading date out of the words: it is drawn back, as the task page does
  function blocks(list, place) {
    return (list || []).map((block) => {
      if (block.t === "h") return h("h5", null, stamp(block), spans(block.spans, place));
      if (block.t === "p") return h("p", null, spans(block.spans, place));
      if (block.t === "hr") return h("hr");
      if (block.t === "code") {  // a command or a query is pasted, not retyped: the button copies the block whole (as the task page's code blocks do)
        const copy = h("button", {type: "button", class: "md-copy", "data-label": t("desk.code.copy")}, t("desk.code.copy"));
        copy.addEventListener("click", (event) => { event.stopPropagation(); copyCommand(copy, block.text); });
        return h("div", {class: "md-code"}, copy, h("pre", null, h("code", null, block.text)));
      }
      if (block.t === "quote") return h("blockquote", null, blocks(block.blocks, place));
      if (block.t === "table") {
        const row = (tag, cells) => h("tr", null, cells.map((cell, at) => h(tag, {style: block.align && block.align[at] ? "text-align:" + block.align[at] : null}, spans(cell, place))));
        return h("div", {class: "hp-tw"}, h("table", null, h("thead", null, row("th", block.head || [])), h("tbody", null, (block.rows || []).map((cells) => row("td", cells)))));
      }
      if (block.t === "ul" || block.t === "ol") {
        return h(block.t, {start: block.t === "ol" && block.start && block.start !== 1 ? block.start : null}, (block.items || []).map((item) => h("li", {class: item.check === true || item.check === false ? "md-check" : null},
          item.check === true || item.check === false ? h("span", {class: "md-box"}, item.check ? "\u2611" : "\u2610") : null, stamp(item),
          item.key ? [h("strong", null, item.key), ": ", spans(item.value, place)] : spans(item.spans, place), blocks(item.blocks, place))));
      }
      return "";
    });
  }
  // One line of an agent's words (a title, an option, a reason): **bold**, *italic*, _italic_, ~~strike~~, `code`, [text](url). One pass with one pattern; only a mark may stand inside a mark, so a long text costs a long
  // text. A link is a link only for http(s) or a page of the board; any other url is shown as text. A star or an underscore inside a name, a path or `COUNT(*)` stays. `words(text)`: the nodes for the plain parts (Super links
  // task names there); `code`, `link`: the classes. Everything is a node with textContent: no HTML passes.
  const MARK = /\*\*([\s\S]+?)\*\*|`([^`\n]+)`|\[([^\]\n]{1,500})\]\(([^)\s]+)\)|~~(?=\S)([^\n]{1,2000}?)~~|(?<![\w*/.\\])\*(?=[^\s*).,;/])([^*\n]{0,2000}[^\s*(])\*(?![\w*])|(?<![\w/.\\*])_(?=[^\s_])([^_\n]{0,2000}[^\s_])_(?![\w/.*])/g;
  const HEAD = /^[ \t]*#{1,6}[ \t]+/gm;
  const safeUrl = (url) => /^https?:\/\//i.test(url) || /^\/task\//.test(url);
  function line(text, opts, depth) {
    const put = (opts && opts.words) || ((part) => [part]), source = String(text || "").replace(HEAD, ""), out = [];
    const inner = (part) => (depth ? [part.trim()] : line(part.trim(), opts, 1));
    let at = 0;
    for (const found of source.matchAll(MARK)) {
      if (found.index > at) out.push(...put(source.slice(at, found.index)));
      if (found[1] !== undefined) out.push(h("b", null, ...inner(found[1])));
      else if (found[2] !== undefined) out.push(h("code", {class: (opts && opts.code) || null}, found[2]));
      else if (found[3] !== undefined) out.push(safeUrl(found[4]) ? h("a", {href: found[4], target: "_blank", rel: "noopener", class: (opts && opts.link) || null}, found[3]) : found[3] + (found[3] === found[4] ? "" : " (" + found[4] + ")"));
      else if (found[5] !== undefined) out.push(h("s", null, ...inner(found[5])));
      else out.push(h("em", null, ...inner(found[6] !== undefined ? found[6] : found[7])));
      at = found.index + found[0].length;
    }
    if (at < source.length) out.push(...put(source.slice(at)));
    return out;
  }
  // The same words where only plain text can stand (a hover, an <option>, a button): the marks go, the words, the lines and the code stay.
  const unmark = (text, depth) => text.replace(HEAD, "").replace(MARK, (all, b, code, label, url, s, i, u) => { if (code !== undefined) return code; if (label !== undefined) return label; const part = [b, s, i, u].find((one) => one !== undefined); return depth ? part : unmark(part, 1); });
  const FENCED = /^[ \t]*(```|~~~)[^\n]*\n([\s\S]*?)(?:^[ \t]*\1[ \t]*$\n?|$(?![\s\S]))/gm;
  const RULED = /^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(?:\|[ \t]*:?-{2,}:?[ \t]*)*\|?[ \t]*(?:\n|$)/gm;
  const RULE1 = /\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+/g;  // the same line of a table in words the server already put on one line
  const bare = (part) => unmark(part.replace(RULED, "").replace(RULE1, "|"));
  function plain(text) {
    const source = String(text || ""), out = [];
    let at = 0;
    for (const found of source.matchAll(FENCED)) { out.push(bare(source.slice(at, found.index)), found[2]); at = found.index + found[0].length; }
    out.push(bare(source.slice(at)));
    return out.join("").trim();
  }
  // ... and on one line, for a row that is cut: list marks go, a code block is left out (unless it is all there is).
  const flat = (text) => { const join = (one) => plain(one).replace(/^[ \t]*(?:[-*+]|\d+\.)[ \t]+/gm, "").split(/\s+/).join(" ").trim(); return join(String(text || "").replace(/```[\s\S]*?```/g, " ")) || join(text); };
  // The words in `node`: with their tree (`tree`: mdtree.py) as blocks, else as `line` draws them. `.sa-md` (ui.css) is the look of the blocks.
  function fill(node, text, tree, place) {
    const has = Array.isArray(tree) && tree.length > 0;
    node.classList.toggle("sa-md", has);
    node.replaceChildren(...(has ? h("div", null, blocks(tree, place)).childNodes : line(text)));
    return node;
  }
  return {blocks, spans, line, plain, flat, fill};
})();

