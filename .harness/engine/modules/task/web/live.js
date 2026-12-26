// The Live tab of a task page (1.6.17, B88): the latest items of the agent's chat, as they come. A served page only.
// The server keeps the chat in memory and gives the latest few items (`/api/live`: agent text, tool calls, thinking; every text redacted and cut there). This file asks once a second while the
// tab (or the reply panel) is open and the page is visible, and draws only what changed: an item that is already there is changed in place (its text, its state, its time), never made again, so
// no animation starts over and nothing jumps. A new item is added at the bottom; one that left the latest few is removed from the top. The page follows the bottom only if the person is there; a
// person who scrolled up to read is kept where they are (what is above the reading place changes height: the place is put back).
// The run times tick on the one timer of status.js (`.st-run[data-since]`); this file has no timer of its own for them. The text only grows or is replaced: new letters are added as a small piece that fades in.
// Needs common.js (h, t, clock), serve.js (SERVE), status.js (Status). Drawn with DOM nodes and textContent only.
"use strict";

// ---------- who said it, and when (1.9.2, U7; R1, R4) ----------
// Pure helpers and small faces the task page shares (they are here, in the first file of the Live tab, so the palette's file stays a file that only navigates) (Live, the earlier rounds, the footer): the time as a person says it, the day tag, the speaker of a message by its fixed opening, and the three faces
// (the person: a round avatar; the harness: its own mark; the agent: the robot). Defined first and on their own so a test can run this block alone (test_task_page_faces.py).
const FACES = (function () {
  const two = (value) => String(value).padStart(2, "0");
  const dayStart = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const isZh = () => /^zh/i.test((typeof document !== "undefined" && document.documentElement && document.documentElement.lang) || "en");
  const dateWords = (at, here) => {
    const zh = isZh(), year = at.getFullYear() !== here.getFullYear();
    return zh ? at.toLocaleDateString("zh-CN", year ? {year: "numeric", month: "long", day: "numeric"} : {month: "long", day: "numeric"})
      : at.toLocaleDateString("en-GB", year ? {day: "numeric", month: "short", year: "numeric"} : {day: "numeric", month: "short"});
  };
  // R4: today `12:18`; yesterday `Yesterday 21:49`; 2 to 6 days ago the weekday `Sunday 20:27`; older the date `24 Nov 09:10`; another year adds it. `seconds`: `12:41:25` (the footer). `now` is for the tests.
  function stampWords(ms, now, seconds) {
    const at = new Date(ms), here = new Date(now === undefined ? Date.now() : now);
    if (isNaN(at.getTime())) return "";
    const hm = two(at.getHours()) + ":" + two(at.getMinutes()) + (seconds ? ":" + two(at.getSeconds()) : ""), days = Math.round((dayStart(here) - dayStart(at)) / 86400000);
    if (days <= 0) return hm;
    if (days === 1) return t("ui.stamp.yesterday") + " " + hm;
    if (days <= 6) return at.toLocaleDateString(isZh() ? "zh-CN" : "en-GB", {weekday: "long"}) + " " + hm;
    return dateWords(at, here) + " " + hm;
  }
  // The full stamp for a hover: `2026-12-01 21:49:03 · 15 h ago`.
  function stampFull(ms, now) {
    const at = new Date(ms);
    if (isNaN(at.getTime())) return "";
    const ago = Math.max(0, ((now === undefined ? Date.now() : now) - at.getTime()) / 1000);
    return at.getFullYear() + "-" + two(at.getMonth() + 1) + "-" + two(at.getDate()) + " " + two(at.getHours()) + ":" + two(at.getMinutes()) + ":" + two(at.getSeconds()) + " · " + t("super.center.ago", {time: clock(ago)});
  }
  // The key of a day as the list groups by it (`2026-12-02`, the viewer's own day).
  const dayKey = (ms) => { const at = new Date(ms); return isNaN(at.getTime()) ? "" : at.getFullYear() + "-" + two(at.getMonth() + 1) + "-" + two(at.getDate()); };
  // The small tag over a day of rows: `Today · Wed 2 Dec`, `Yesterday · Tue 1 Dec`, 2 to 6 days ago `Monday · 30 Nov`, older `24 Nov · Tue`, another year `28 Dec 2025 · Sun`. [word, grey date].
  function dayTag(key, todayKey) {
    const at = new Date(key + "T00:00:00"), here = new Date((todayKey || key) + "T00:00:00");
    if (isNaN(at.getTime())) return [key, ""];
    const zh = isZh(), days = Math.round((here.getTime() - at.getTime()) / 86400000), short = dateWords(at, here);
    const weekday = (style) => at.toLocaleDateString(zh ? "zh-CN" : "en-GB", {weekday: style});
    if (days <= 0) return [t("super.day.tag.today"), weekday("short") + " " + short];
    if (days === 1) return [t("ui.stamp.yesterday"), weekday("short") + " " + short];
    if (days <= 6) return [weekday("long"), short];
    return [short, weekday("short")];
  }
  // A gap between two rounds that is worth a line: 5 minutes or more (R4's chat rule, kept for the time line).
  const GAP_S = 300;

  // Who a message of the chat is from, by what the board itself sends: those openings are fixed (chatnew.first_message, chatsend TEMPLATES and PLAIN, the Stop hook's delivery reminder, the approval and the
  // opened-connection messages of boardserve, the compact button's `/compact`, "Ask agent" on a code block). Everything else is the person's own words; the wrapper the board puts round them (the `[ZH]` / `[EN]`
  // mark of the reply language) is taken off. Returns {who: "me" | "hx", kind, text}; `kind` is start | go | deliver | compact | relay for the harness, "" for the person.
  const HARNESS = [
    ["start", /^This task is made from the board\./],
    ["deliver", /^This task was delivered before, and the user went on talking/],
    ["deliver", /^\u8fd9\u4e2a\u4efb\u52a1\u4e4b\u524d\u4ea4\u4ed8\u8fc7/],
    ["go", new RegExp("^(" + Object.values(GO_SENT).map((sent) => sent.slice(0, sent.indexOf(". ") + 1 || sent.length).replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")")],  // the first sentence of each go-on message (common.js GO_SENT)
    ["go", /^Approved: .*Run the exact command now/],
    ["go", /^\u5df2\u6279\u51c6\uff1a/],
    ["go", /^I opened .* for this task\. Run the same command again now/],
    ["go", /^\u6211\u5df2\u4e3a\u8fd9\u4e2a\u4efb\u52a1\u6253\u5f00/],
    ["compact", /^\/compact\s*$/],
    ["relay", /^Run this command and report the output:/],
  ];
  // 1.9.3: the server says who said a prompt (`source`: person | board | agent, from the one table in promptsource.py: every hook block reason and every text the board sends, in both languages). The pattern list above is
  // only the fallback for an answer that has no `source` (an older server) and the way to tell which kind of mark a board text gets (`hook` when no opening above knows it).
  // `shown` (W9-12): a go-on message of the board in the page's language (common.js goWords); `text` stays the text as sent, for the hover. Not for the person's own words, nor the agent's.
  function speaker(raw, source) {
    const text = String(raw === undefined || raw === null ? "" : raw), bare = text.replace(/^\s*\[(ZH|EN)\]\s*/, "");
    const found = HARNESS.find(([, pattern]) => pattern.test(bare));
    const board = (kind) => { const shown = kind === "go" ? goWords(bare) : ""; return shown ? {who: "hx", kind, text: bare.trim(), shown} : {who: "hx", kind, text: bare.trim()}; };
    if (source === "person") return {who: "me", kind: "", text: bare};
    if (source === "agent") return {who: "ag", kind: "agent", text: bare.trim()};
    if (source === "super") return {who: "su", kind: "", text: bare};  // 1.9.9: the super agent sent it (the board's record says so)
    if (source === "board") return board(found ? found[0] : "hook");
    if (found) return board(found[0]);
    return {who: "me", kind: "", text: bare};
  }
  const KIND_PATHS = {
    start: ["M5 3.5l7 4.5-7 4.5z"],
    go: ["M3.5 8.5l3 3 6-7"],
    deliver: ["M2.5 5L8 2.5 13.5 5v6L8 13.5 2.5 11z", "M2.5 5L8 7.5 13.5 5M8 7.5v6"],  // a parcel
    compact: ["M3 5h10M5 8h6M7 11h2"],
    relay: ["M2.5 8h9M8.5 4.5L12 8l-3.5 3.5"],
    hook: ["M8 3v6", "M8 12v.5"],  // a reminder the harness gave the agent at the end of its turn
    agent: ["M3 4h10v6H8l-3 2.5V10H3z"],  // a call: the agent's message to a subagent
  };
  const KINDS = Object.keys(KIND_PATHS);
  function svgOf(paths, size) {
    const NS_ = "http://www.w3.org/2000/svg", node = document.createElementNS(NS_, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", width: size, height: size, fill: "none", stroke: "currentColor", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) node.setAttribute(name, String(value));
    for (const d of paths) { const part = document.createElementNS(NS_, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  }
  const kindIcon = (kind, size) => svgOf(KIND_PATHS[kind] || KIND_PATHS.relay, size || 14);
  const personName = () => (typeof DATA !== "undefined" && DATA && DATA.serve && typeof DATA.serve.user === "string" ? DATA.serve.user.trim() : "");
  // The person: a round dark avatar with the account's initials (as the account menu draws them), or a picture when the board knows one.
  function personFace(extra) {
    const name = personName(), letters = typeof TOPMENU !== "undefined" && TOPMENU.initials ? TOPMENU.initials(name) : name.slice(0, 2).toUpperCase();
    const picture = typeof DATA !== "undefined" && DATA && DATA.serve && typeof DATA.serve.avatar === "string" && /^https:\/\//.test(DATA.serve.avatar) ? DATA.serve.avatar : "";
    return h("span", {class: "fc fc-me" + (extra ? " " + extra : ""), role: "img", "aria-label": name || t("menu.you"), title: name || t("menu.you")}, picture ? h("img", {src: picture, alt: "", referrerpolicy: "no-referrer"}) : letters || "?");
  }
  // The board, for an event: the bolt (`words` come from Python).
  const eventFace = (words, extra) => h("span", {class: "fc fc-me ev-by" + (extra ? " " + extra : ""), role: "img", "aria-label": words, title: words}, uiIcon("bolt", extra === "sm" ? 12 : 14));
  // The harness: the board's own logo in a rounded square, blue-outlined (never a word).
  const boardFace = (extra) => h("span", {class: "fc fc-hx" + (extra ? " " + extra : ""), role: "img", "aria-label": t("desk.faces.hx"), title: t("desk.faces.hx")}, h("i", {class: "fc-logo", "aria-hidden": "true"}));
  // The agent: its robot.
  const agentFace = (extra) => h("span", {class: "fc fc-bot" + (extra ? " " + extra : ""), role: "img", "aria-label": t("desk.faces.agent"), title: t("desk.faces.agent")}, typeof ROBOT !== "undefined" && ROBOT.svg ? ROBOT.svg({head: true}) : null);
  // 1.9.9: the super agent: the same robot, light (robot.css `.face-super`: a pale tile, a white head, a black visor, white eyes). A subagent: the robot grey and dashed (`fc-sub`).
  const superFace = (extra) => h("span", {class: "fc fc-su face-super" + (extra ? " " + extra : ""), role: "img", "aria-label": t("super.name"), title: t("super.name")}, typeof ROBOT !== "undefined" && ROBOT.svg ? ROBOT.svg({head: true}) : null);
  // The time of a message (1.9.9): `12:18` (R4's words for another day), the whole stamp on hover; nothing when the time is not known.
  function stampOf(node, ms) {
    const ok = typeof ms === "number" && ms > 0;
    node.textContent = ok ? stampWords(ms) : "";
    node.title = ok ? stampFull(ms) : "";
    node.hidden = !ok;
  }
  return {stampWords, stampFull, stampOf, dayKey, dayTag, speaker, kindIcon, KINDS, personFace, eventFace, boardFace, agentFace, superFace, GAP_S, svgOf};
})();

const LIVE = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const EVERY = 1000;  // ms between two answers and the next question
  const SLOW = 3000;  // after a failed one
  const LINK_DOWN = ["starting", "none", "no-cli", "cli-failed", "cli-slow", "many", "error", "lost", "off"];  // why the link to VS Code itself is not there (the other reasons are about this task's chat)

  const st = {task: "", sub: "", rev: "", nodes: new Map(), groups: new Map(), wants: new Set(), timer: 0, busy: false, fails: 0, skew: 0, data: null, off: "", chat: null, held: [], approved: [], gates: [], marks: new Map(), listeners: [], needs: [], started: "", answer: false,
    // What the page has seen of the turn it shows (2026-11): `full` holds the last FULL version of every item by id; the order on the page is `head` (the person's message), then `older` (loaded with the button), then `tail` (from the answers).
    turn: "", have: -1, full: new Map(), head: "", older: [], tail: [], reach: 0, seen: false, epoch: 0, loadingOlder: false, hurry: false};
  const FOLD_AT = 320;  // a finished reply drawn higher than this (px) is folded to FOLD_TO


  const svg = (paths, size, cls) => {
    const node = document.createElementNS(NS, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true", class: cls || ""})) node.setAttribute(name, value);
    if (size) { node.setAttribute("width", size); node.setAttribute("height", size); }
    for (const d of paths) { const part = document.createElementNS(NS, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  };
  const ICONS = {
    read: ["M4 2h5l3 3v9H4zM9 2v3h3"], edit: ["M3 13l1-3 7-7 2 2-7 7zM9.5 4.5l2 2"], run: ["M3 4l4 4-4 4M8 12h5"], search: ["M7 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM10 10l3 3"],
    web: ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM2 8h12M8 2c2 2 2 10 0 12M8 2c-2 2-2 10 0 12"],
    create: ["M4 2h5l3 3v9H4zM9 2v3h3M8 8v4M6 10h4"], agent: ["M2 2h5v5H2zM9 9h5v5H9zM4.5 7v3.5A1.5 1.5 0 0 0 6 12h3"], ring: ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM5.5 8h5"], other: ["M3 8h.01M8 8h.01M13 8h.01"], think: ["M8 2a4 4 0 0 0-2 7.5V11h4V9.5A4 4 0 0 0 8 2zM6.5 13.5h3"],
    tool: ["M10.5 2.5a3 3 0 0 0-3.8 3.8L2.5 10.5l3 3 4.2-4.2a3 3 0 0 0 3.8-3.8l-1.9 1.9-1.6-.4-.4-1.6z"], shield: ["M8 1.8l5.3 2v4.1c0 3-2.3 5.4-5.3 6.3-3-.9-5.3-3.3-5.3-6.3V3.8z"],
    ask: ["M3 3h10v7H8l-3 3v-3H3zM7 5.3a1.2 1.2 0 1 1 1.6 1.1c-.4.2-.6.5-.6.9M8 8.6h.01"], reader: ["M2.5 3.5h11v9h-11zM9.5 3.5v9"], bell: ["M4 11V7a4 4 0 1 1 8 0v4l1 1.5H3zM6.5 13.5a1.6 1.6 0 0 0 3 0"], compact: ["M3 4h10M5 8h6M7 12h2M8 1.5v1.5M8 13v1.5"], clock: ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2zM8 5v3l2 1.5"],
  };
  // The word of a kind (the server's `kind` of a tool item), written out so each message key is found by a search. `other` has none: it keeps the tool's own name.
  const KIND_WORD = {read: "desk.live.kind.read", search: "desk.live.kind.search", edit: "desk.live.kind.edit", create: "desk.live.kind.create", agent: "desk.live.kind.agent", web: "desk.live.kind.web", run: "desk.live.kind.run"};
  // The kind of a tool, from its name: only for the icon, and for an old item that has no `kind`. A name this does not know gets the three dots.
  function kindOf(tool, name) {
    const text = (tool + " " + name).toLowerCase();
    if (/(bash|shell|terminal|command|powershell|\brun\b|exec)/.test(text)) return "run";
    if (/(edit|write|patch|replace|create|apply|insert|delete|rename|move)/.test(text)) return "edit";
    if (/(grep|glob|search|find|list|\bls\b)/.test(text)) return "search";
    if (/(fetch|web|http|browse|url)/.test(text)) return "web";
    if (/(read|view|open|cat|get_file|file)/.test(text)) return "read";
    return "other";
  }
  const robot = () => {
    const node = document.createElementNS(NS, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 32 32", class: "lv-rb", "aria-hidden": "true", fill: "none", stroke: "currentColor", "stroke-width": "1.4", "stroke-linecap": "round"})) node.setAttribute(name, value);
    const add = (tag, attrs) => { const part = document.createElementNS(NS, tag); for (const [name, value] of Object.entries(attrs)) part.setAttribute(name, String(value)); node.append(part); return part; };
    add("rect", {x: 6, y: 10, width: 20, height: 15, rx: 5});
    add("path", {d: "M16 10V6M12 28h8"});
    add("circle", {cx: 16, cy: 5, r: 1.6, class: "bulb", stroke: "none"});
    add("circle", {cx: 12, cy: 17, r: 1.7, class: "ey", stroke: "none"});
    add("circle", {cx: 20, cy: 17, r: 1.7, class: "ey", stroke: "none"});
    return node;
  };

  // --- the nodes made once ----------------------------------------------------------------------------------------------
  const head = h("div", {class: "lv-h"}, h("span", {class: "lv-t", title: t("desk.live.sub")}, t("desk.live.title")));  // 1.9.5 (U-h): "this round of the agent's chat" is the hover of the heading
  const earlier = h("button", {type: "button", class: "lv-earlier-btn"}, t("desk.live.earlier"));
  const earlierBad = h("span", {class: "bad lv-earlier-bad", role: "alert", hidden: ""});
  const earlierLi = h("li", {class: "lv-earlier", "data-id": "~earlier", hidden: ""}, earlier, earlierBad);  // right under the person's message: the older steps appear exactly there
  const needLi = h("li", {class: "fi fi-need", hidden: ""}, h("i", {class: "dot hot"}), h("div", {class: "lv-need"}));
  const feed = h("ol", {class: "lv-feed"}, needLi);
  const calm = h("div", {class: "lv-empty", hidden: ""});
  // 1.9.2 (F7): a small grey mark with a clock, not a red line, and only when the board really did not answer: a request that got no answer twice in a row, or the live link down for over 10 s (STALE, common.js).
  // A slow answer is not stale. The words are in its hover; it goes at the next answer.
  const stale = h("p", {class: "sub lv-stale", hidden: "", role: "status"}, uiIcon("clock", 13), h("span", null));
  const showStale = () => {
    const age = Math.max(STALE.age(), st.okAt ? Math.round((Date.now() - st.okAt) / 1000) : 0, 1);
    stale.lastChild.textContent = t("board.state.stale", {n: age});
    stale.hidden = false;
  };
  const lifeMark = h("span", {class: "lt-mark", hidden: "", "aria-hidden": "true"}, uiIcon("warn", 12));  // 1.9.2 (U8): stuck is a mark on Working, its hover on the word says how long the agent has been quiet
  const lifeLabel = h("span", {class: "lt-l"}), lifeSep = h("span", {class: "lt-s"}, " \u00b7 "), lifeRun = h("b", {class: "lt-r"}, h("span", {class: "st-time"}));
  const lifeDoing = h("span", {class: "lt-doing", hidden: ""});  // B15: what it does now, in a few words
  const lifeBack = h("button", {type: "button", class: "lt-back", hidden: "", "aria-expanded": "false"});  // B16: what runs on in the background; it opens to the list, a shell with Stop
  const backList = h("ul", {class: "lt-blist", hidden: ""});
  lifeBack.addEventListener("click", () => { backList.hidden = !backList.hidden; lifeBack.setAttribute("aria-expanded", String(!backList.hidden)); });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !backList.hidden) { backList.hidden = true; lifeBack.setAttribute("aria-expanded", "false"); lifeBack.focus({preventScroll: true}); } });
  const life = h("div", {class: "lv-life calm"}, robot(), h("span", {class: "eq", "aria-hidden": "true"}, h("i"), h("i"), h("i"), h("i")), h("span", {class: "lt"}, lifeLabel, lifeMark, lifeSep, lifeRun), lifeDoing, lifeBack, backList);
  // B9: the title of the round stays at the top once its start is scrolled away: the first sentence of the person's words, the time, credits and calls as they go. A click goes back to the start.
  const barText = h("span", {class: "rb-t"});
  const barStats = h("span", {class: "rb-s"});
  const bar = h("button", {type: "button", class: "lv-roundbar", hidden: "", title: t("desk.live.bar.top")}, h("span", {class: "rb-n"}, t("desk.live.receipt.title")), barText, barStats);
  const barWrap = h("div", {class: "lv-rbwrap"}, bar);  // sticky and of no height: the title floats over the feed and moves nothing when it shows
  // B10, 1.9.2 (U10; R9): at the foot of the window, in the row of the reply buttons but never over them: a small amber pill on the left while a card that waits for the person is out of sight (one click to it), and a
  // round "down" button on the right, with how many new steps came, only after the person scrolled up. (Before: one bar across the whole width that covered Say something.)
  const waitGo = h("button", {type: "button", class: "wb-go"});
  const latestN = h("b", {class: "wb-n", hidden: ""});
  const latestBtn = h("button", {type: "button", class: "wb-latest"}, svg(["M8 3v10", "M4 9l4 4 4-4"], 16), latestN);
  const waitBar = h("div", {class: "lv-waitbar", hidden: ""}, waitGo, latestBtn);
  const waitWrap = h("div", {class: "lv-wbwrap"}, waitBar);
  // B19, B20: one row over the round: show only the failed steps, the changes, the commands or what waits; and a search of the whole round, opened with / (Ctrl+F while the Live tab is shown)
  const FILTERS = ["all", "fail", "change", "run", "wait"];
  // written out so each message key is found by a search
  const FILTER_WORD = {all: "desk.live.filter.all", fail: "desk.live.filter.fail", change: "desk.live.filter.change", run: "desk.live.filter.run", wait: "desk.live.filter.wait"};
  const WHERE_WORD = {me: "desk.live.find.where.me", text: "desk.live.find.where.text", think: "desk.live.find.where.think", ask: "desk.live.find.where.ask", note: "desk.live.find.where.note",
    command: "desk.live.find.where.command", input: "desk.live.find.where.input", diff: "desk.live.find.where.diff", line: "desk.live.find.where.line"};
  const chipNodes = new Map(FILTERS.map((name) => [name, h("button", {type: "button", class: "lv-chip" + (name === "all" ? " on" : ""), "aria-pressed": String(name === "all"), "data-filter": name}, h("span", null, t(FILTER_WORD[name])), h("b", {class: "lv-chip-n"}))]));
  const findBtn = h("button", {type: "button", class: "lv-findbtn", title: t("desk.live.find.open"), "aria-label": t("desk.live.find.open"), "aria-keyshortcuts": "/"});
  const filterSaid = h("span", {class: "sub lv-filter-said", hidden: ""});
  const tools = h("div", {class: "lv-tools", hidden: "", role: "toolbar", "aria-label": t("desk.live.filter.label")}, ...chipNodes.values(), filterSaid, h("span", {class: "lv-tools-sp"}), findBtn);
  const findInput = h("input", {type: "search", class: "lv-find-in", placeholder: t("desk.live.find.ph"), "aria-label": t("desk.live.find.ph"), maxlength: "200", autocomplete: "off", spellcheck: "false"});
  const findN = h("span", {class: "lv-find-n", "aria-live": "polite"});
  const findUp = h("button", {type: "button", class: "lv-find-b", title: t("desk.live.find.prev"), "aria-label": t("desk.live.find.prev")}, "\u2191");
  const findDown = h("button", {type: "button", class: "lv-find-b", title: t("desk.live.find.next"), "aria-label": t("desk.live.find.next")}, "\u2193");
  const findShut = h("button", {type: "button", class: "lv-find-b", title: t("desk.live.find.close"), "aria-label": t("desk.live.find.close")}, "\u00d7");
  const findWhere = h("div", {class: "lv-find-where", hidden: ""});
  const findRow = h("div", {class: "lv-find", hidden: "", role: "search"}, h("div", {class: "lv-find-bar"}, findInput, findN, findUp, findDown, findShut), findWhere);
  const toolsWrap = h("div", {class: "lv-toolswrap"}, tools, findRow);
  // B18: where the person last looked, when they come back: a dashed line after that step, and what happened since
  const sinceText = h("span", {class: "lv-since-t"});
  const sinceSum = h("span", {class: "lv-since-s"});
  const sinceSeen = h("button", {type: "button", class: "lv-since-ok"}, t("desk.live.since.seen"));
  const sinceLi = h("li", {class: "lv-since", "data-id": "~since"}, h("div", {class: "lv-since-line"}, sinceText), h("div", {class: "lv-since-box"}, sinceSum, sinceSeen));
  const root = h("section", {class: "lv", hidden: ""}, head, stale, barWrap, toolsWrap, feed, waitWrap, calm, life);
  const roundsHere = (box) => { if (box.parentNode !== root) root.insertBefore(box, stale); };


  // --- time -------------------------------------------------------------------------------------------------------------
  const seconds = (ms) => (ms < 10000 ? t("unit.seconds", {s: (Math.max(0, ms) / 1000).toFixed(1)}) : clock(ms / 1000));
  const since = (ms) => ms - st.skew;  // the server's clock to this page's

  // A running time: a node the one timer of status.js moves (`.st-run[data-since]` with a `.st-time` child). Set it, and write the first value now.
  function running(node, ms) {
    const value = String(Math.round(since(ms)));
    if (node.getAttribute("data-since") !== value) node.setAttribute("data-since", value);
    if (!node.classList.contains("st-run")) node.classList.add("st-run");
    const label = node.querySelector(".st-time");
    const text = clock(Math.max(0, (Date.now() - since(ms)) / 1000));
    if (label && label.textContent !== text) label.textContent = text;
  }
  function stopped(node) {
    if (node.hasAttribute("data-since")) node.removeAttribute("data-since");
    node.classList.remove("st-run");
  }
  const setText = (node, value) => { if (node.textContent !== value) node.textContent = value; };
  const setClass = (node, value) => { if (node.className !== value) node.className = value; };

  // --- a long reply folds -----------------------------------------------------------------------------------------------
  // A finished text drawn higher than FOLD_AT is folded (`lv-fold`: a fixed height with a fade) and has a pill under it. The height is the natural one (`scrollHeight`: the same folded or not), measured when the node is drawn;
  // one that is drawn while the tab is hidden has no height yet: the one ResizeObserver measures it when it gets one. The person's choice (`rec.open`) stays with the item.
  const ro = typeof ResizeObserver === "function" ? new ResizeObserver((entries) => { for (const entry of entries) { const rec = st.folds.get(entry.target); if (rec) measure(rec); } }) : null;
  st.folds = new WeakMap();
  function applyFold(rec) {
    const on = rec.foldable && !rec.item.live;
    rec.tx.classList.toggle("lv-fold", on && !rec.open);
    rec.pill.hidden = !on;
    if (rec.read) rec.read.hidden = !on;  // a reply long enough to fold can be read in the side panel
    setText(rec.pill, t(rec.open ? "desk.live.fold.less" : "desk.live.fold.all"));
    rec.pill.setAttribute("aria-expanded", String(rec.open));
  }
  function measure(rec) {
    const item = rec.item;
    if (!item || (item.k !== "text" && item.k !== "think")) return;  // a reply, or an opened thought (its fold record: `rec.fold`)
    const natural = rec.tx.scrollHeight;
    if (!natural && !item.live) return;  // not shown (yet): the observer comes back when it is
    rec.foldable = Boolean(!item.live && !item.run && natural > FOLD_AT);
    applyFold(rec);
  }
  function watch(rec) {  // after each paint of a text
    if (ro) { if (!st.folds.has(rec.tx)) { st.folds.set(rec.tx, rec); ro.observe(rec.tx); } measure(rec); }
    else requestAnimationFrame(() => measure(rec));
  }
  function unwatch(rec) {
    if (ro && rec.tx) { ro.unobserve(rec.tx); st.folds.delete(rec.tx); }
    if (rec.card && rec.card.stop) { rec.card.stop(); rec.card.stop = null; }  // a subagent's open card asks no more once its row is gone
  }
  function keepPill(rec) {  // folded again from far below: the pill is where the reader was, do not leave it above the window
    const box = rec.pill.getBoundingClientRect();
    if (!rec.pill.hidden && (box.bottom < 0 || box.top > window.innerHeight)) rec.pill.scrollIntoView({block: "center"});
  }

  // --- one item ---------------------------------------------------------------------------------------------------------
  function make(item, fixed, turn, subCall) {  // `subCall`: drawn in the panel of the subagent that call started  // `fixed`: a round that is over (LIVE.draw): no entry animation, nothing that acts on the running chat. `turn`: the id of the turn the item is of (an opened call is asked for by it)
    const li = h("li", {class: "fi fi-" + item.k + (fixed ? "" : " enter"), "data-id": item.id}, h("i", {class: "dot"}));
    const body = h("div", {class: "fb"});
    li.append(body);
    const rec = {el: li, body, kind: item.k, sig: "", text: "", pieces: 0, fixed: Boolean(fixed), open: false, turn: String(turn || ""), subCall: String(subCall || ""), detail: null, dsig: "", loading: false, again: false, err: "", tab: "out", all: false, fetched: ""};
    if (item.k === "me") {
      // 1.9.2 (U7; R1): who said it is a face, never a word. The person: a round avatar on the right and a solid dark bubble. The harness (the board's own messages: the start, go on after an approval, a delivery reminder,
      // a compaction, a relay): its own mark on the left and a dashed bubble with no fill, one line until it is clicked, a small kind icon in front. The words the board wrapped round the person's own ([ZH]) are not shown.
      const said = FACES.speaker(item.text, item.source);
      rec.su = said.who === "su";  // 1.9.9: the super agent's: its light robot on the left, a pale violet bubble with its name
      rec.hx = said.who === "me" || rec.su ? "" : said.kind;  // a text that is not the person's (the board's or the agent's call) is drawn as a dashed bubble on the left
      rec.ag = said.who === "ag";
      li.classList.add(...(rec.su ? ["fi-su"] : rec.hx ? (rec.ag ? ["fi-hx"] : ["fi-hx", "fi-sys"]) : ["fi-you"]));  // 1.9.9: the board's own message is a centred system line, no face
      rec.mtx = h("div", {class: "me-tx"});
      rec.at = h("span", {class: "fi-at", hidden: ""});
      if (rec.hx && !rec.ag) {  // the board: its kind icon and one line in the middle, the whole text on a click, its time after it
        rec.face = h("span", {hidden: ""});
        rec.bub = h("button", {type: "button", class: "hx-bub", "aria-expanded": "false"}, h("span", {class: "hx-k"}, FACES.kindIcon(rec.hx, 13)), h("span", {class: "hx-t"}, rec.mtx));
        Status.card(rec.bub, () => ({sig: rec.hx + "|" + (rec.sent || ""), build: () => h("div", {class: "tk-said"}, h("div", {class: "st-head"}, t("desk.faces.hx")), h("div", {class: "sub"}, t("desk.faces.kind." + rec.hx)),
          rec.sent ? h("div", {class: "sub"}, t("desk.faces.go.sent")) : null, rec.sent ? h("div", {class: "tk-said-t"}, rec.sent) : null, h("div", {class: "sub"}, t("desk.faces.open")))}), "");  // W9-12: the text as sent, under the page's words
        rec.bub.addEventListener("click", () => { rec.mopen = !rec.mopen; paintMe(rec); });
        rec.mfiles = h("div", {hidden: ""}); rec.mall = h("span", {hidden: ""});
        body.append(h("div", {class: "sys-line"}, rec.bub, rec.at));
      } else if (rec.hx) {
        rec.face = FACES.agentFace();
        Status.card(rec.face, () => ({sig: rec.hx, build: () => h("div", {class: "tk-said"}, h("div", {class: "st-head"}, t(rec.ag ? "desk.faces.agent" : "desk.faces.hx")), h("div", {class: "sub"}, t("desk.faces.kind." + rec.hx)))}), t(rec.ag ? "desk.faces.agent" : "desk.faces.hx"));
        rec.face.removeAttribute("title");
        rec.bub = h("div", {role: "button", tabindex: "0", class: "hx-bub", "aria-expanded": "false"}, h("span", {class: "hx-k"}, FACES.kindIcon(rec.hx, 14)), h("span", {class: "hx-t"}, rec.mtx));
        Status.card(rec.bub, () => ({sig: rec.hx, build: () => h("div", {class: "tk-said"}, h("div", {class: "st-head"}, t(rec.ag ? "desk.faces.agent" : "desk.faces.hx")), h("div", {class: "sub"}, t("desk.faces.kind." + rec.hx)), h("div", {class: "sub"}, t("desk.faces.open")))}), "");
        const flip = () => { rec.mopen = !rec.mopen; paintMe(rec); };  // opened, the words have links and Copy buttons of their own: a press on one, or a selection, does not fold them
        rec.bub.addEventListener("click", (event) => { if (!event.target.closest("a, button, .path") && !(rec.mopen && String(getSelection()))) flip(); });
        rec.bub.addEventListener("keydown", (event) => { if (event.target === rec.bub && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); flip(); } });
        rec.mfiles = h("div", {hidden: ""}); rec.mall = h("span", {hidden: ""});  // the person's bubble has these; here they stay empty
        body.append(rec.bub);
        li.prepend(rec.face);
      } else {
        rec.face = rec.su ? FACES.superFace() : item.event ? FACES.eventFace(item.event) : FACES.personFace();
        if (!rec.su) {  // the person's card, or the event's: its words, reachable by keyboard like the other faces
          Status.card(rec.face, item.event ? () => ({sig: item.event, build: () => h("div", {class: "st-head"}, item.event)}) : () => saidCard(rec), item.event || t("menu.you"));
          rec.face.removeAttribute("title");
        }
        // B9: the words themselves, three lines at most until the person asks for all of them
        rec.mfiles = h("div", {class: "sub me-files", hidden: ""});
        rec.mlead = h("div", {class: "me-lead", hidden: ""});  // an event's first message: the event in one sentence, the whole message behind "Show all"
        rec.mall = h("button", {type: "button", class: "lv-unfold me-all", hidden: "", "aria-expanded": "false"}, t("desk.live.fold.all"));
        rec.mall.addEventListener("click", () => { rec.mopen = !rec.mopen; paintMe(rec); });
        if (rec.su) {
          body.append(h("div", {class: "su-box"}, h("div", {class: "su-name"}, t("super.name")), rec.mtx, rec.mfiles, rec.mall), rec.at);
          li.prepend(rec.face);
        } else {
          body.append(h("div", {class: "me-box"}, rec.mlead, rec.mtx, rec.mfiles, rec.mall), h("div", {class: "fi-when"}, rec.at, item.event ? null : h("span", {class: "sn-seen yes", title: t("desk.live.seen.tip")}, h("b", {"aria-hidden": "true"}, "\u2713\u2713"), t("desk.live.seen"))));
          li.append(rec.face);
        }
      }
    } else if (item.k === "text") {
      li.prepend(FACES.agentFace());  // 1.9.2 (U7): the agent's words: its robot and a light bubble
      rec.tx = h("div", {class: "tx md"});
      rec.cutm = h("span", {class: "cutm", hidden: ""}, t("desk.live.cut"));
      rec.caret = h("span", {class: "caret", hidden: ""});
      rec.pill = h("button", {type: "button", class: "lv-unfold", hidden: "", "aria-expanded": "false"});
      rec.pill.addEventListener("click", () => { rec.open = !rec.open; applyFold(rec); if (!rec.open) keepPill(rec); });
      rec.read = h("button", {type: "button", class: "lv-unfold lv-read", hidden: ""}, svg(ICONS.reader, 13), t("desk.live.read"));  // B11: the whole reply in the side panel; the feed stays where it is
      rec.read.addEventListener("click", () => { if (rec.item) READER.open(rec.item, rec.read); });
      rec.at = h("span", {class: "fi-at", hidden: ""});
      rec.fin = h("span", {class: "fi-fin", hidden: ""}, t("desk.live.final"));  // 1.9.9: the last words of a finished round (`paintRuns`)
      body.append(rec.tx, h("div", {class: "lv-folds"}, rec.pill, rec.read), rec.cutm, h("div", {class: "fi-when"}, rec.at, rec.fin));
    } else if (item.k === "tool") {
      rec.ico = h("span", {class: "ti"});
      rec.say = h("span", {class: "in"});
      rec.tg = h("code", {class: "tg"});
      rec.fx = h("span", {class: "fx"});
      rec.el2 = h("span", {class: "el"}, h("span", {class: "st-time"}));
      rec.chev = h("span", {class: "tc-chev", "aria-hidden": "true"}, "\u203a");
      rec.line = h("button", {type: "button", class: "tc-line", "aria-expanded": "false"}, rec.chev, rec.ico, rec.say, rec.tg, rec.fx, rec.el2);  // the whole line opens the call
      rec.line.addEventListener("click", () => toggle(rec));
      body.append(rec.line);
    } else if (item.k === "ask") {  // B8: a question of the agent. Waiting: one amber line that points at its card; answered: one record line that opens to every question and its answer
      rec.ico = h("span", {class: "ti"}, svg(ICONS.ask, 15));
      rec.say = h("span", {class: "in"});
      rec.tg = h("span", {class: "tg ask-q"});
      rec.fx = h("span", {class: "fx"});
      rec.el2 = h("span", {class: "el"});
      rec.chev = h("span", {class: "tc-chev", "aria-hidden": "true"}, "\u203a");
      rec.line = h("button", {type: "button", class: "tc-line ask-line", "aria-expanded": "false"}, rec.chev, rec.ico, rec.say, rec.tg, rec.fx, rec.el2);
      rec.qa = h("div", {class: "ask-qa", hidden: ""});
      rec.line.addEventListener("click", () => {
        if (rec.item && rec.item.st === "wait") { const card = needLi.hidden ? null : (needLi.querySelector("section.wc[data-action='question']") || needLi); if (card) { flash(card); card.scrollIntoView({block: "center", behavior: "smooth"}); const first = card.querySelector("button, textarea"); if (first) first.focus({preventScroll: true}); } return; }
        rec.open = !rec.open; paintAsk(rec, rec.item);
      });
      body.append(rec.line, rec.qa);
    } else if (item.k === "note") {  // B13, B14: what Copilot itself tells the chat, and a compaction of the context: one grey line
      rec.ico = h("span", {class: "ti"}, svg(item.kind === "compact" ? ICONS.compact : ICONS.bell, 14));
      rec.tx = h("span", {class: "note-tx"});
      body.append(h("div", {class: "note-line"}, rec.ico, rec.tx));
    } else if (item.k === "err") {  // 1.8.5: a turn that ended in an error: its words, in red
      rec.tx = h("div", {class: "tx err-tx"});
      body.append(h("b", {class: "err-h"}, t("waits.error")), rec.tx);
    } else {
      // 1.8.x board chat: a finished thought is one line (chevron, icon, "Thought", how long) that opens to its words, drawn as Markdown; one with no words says so and does not open.
      // While it runs, its newest words show under the line, a few lines at most.
      rec.ico = h("span", {class: "ti"}, svg(ICONS.think, 15));
      rec.say = h("span", {class: "in"});
      rec.wave = h("b", {class: "wv", "aria-hidden": "true"}, h("i"), h("i"), h("i"));
      rec.none = h("span", {class: "thk-none", hidden: "", title: t("desk.live.think.none.tip")}, t("desk.live.think.none"));
      rec.el2 = h("span", {class: "el"}, h("span", {class: "st-time"}));
      rec.chev = h("span", {class: "tc-chev", "aria-hidden": "true"}, "\u203a");
      rec.line = h("button", {type: "button", class: "thk-row", "aria-expanded": "false"}, rec.chev, rec.ico, rec.say, rec.wave, rec.none, rec.el2);
      rec.line.addEventListener("click", () => { if (rec.line.classList.contains("tc-static")) return; rec.open = !rec.open; paintThought(rec, rec.item); });
      rec.tx = h("div", {class: "tx thk", hidden: ""});
      rec.fold = {tx: rec.tx, item: null, open: false, foldable: false, pill: h("button", {type: "button", class: "lv-unfold thk-unfold", hidden: "", "aria-expanded": "false"})};  // a long thought folds as a long reply does
      rec.fold.pill.addEventListener("click", () => { rec.fold.open = !rec.fold.open; applyFold(rec.fold); if (!rec.fold.open) keepPill(rec.fold); });
      body.append(rec.line, rec.tx, rec.fold.pill);
    }
    li.addEventListener("animationend", (event) => { if (event.target === li) li.classList.remove("enter"); });
    return rec;
  }

  // An agent item is Markdown, drawn the way the documents of the task are (desk.js gives the drawing: `drawing`, with a Copy button on each code block). It is drawn only when its text changed,
  // so a finished item keeps the person's selection.
  function growText(rec, item) {
    if (item.text === rec.text) return;
    rec.text = item.text;
    rec.tx.replaceChildren(...[st.draw && item.blocks ? st.draw(item.blocks) : item.text].flat(Infinity).filter(Boolean));
  }

  const personNameOf = () => (typeof DATA !== "undefined" && DATA && DATA.serve && typeof DATA.serve.user === "string" ? DATA.serve.user.trim() : "");
  // The card of a message of the person. The newest can be taken back; a turn that runs is stopped first (1.6.99).
  function saidCard(rec) {
    const item = rec.item;
    if (!item) return null;
    const last = st.lastSaid === item.id && Boolean(st.data) && ["idle", "busy", "input", "error"].includes(st.data.state);
    return {sig: JSON.stringify([item, last]), build: () => {
      const undo = last ? h("button", {type: "button", class: "act"}, t("desk.undo.title")) : null;
      if (undo) undo.addEventListener("click", () => { CHAT.withdraw({name: st.task.split("/").pop()}, (found) => { REPLY.restore(found); kick(); }); });
      return h("div", {class: "tk-said"}, h("div", {class: "st-head"}, personNameOf() || t("menu.you")), h("div", {class: "tk-said-t"}, FACES.speaker(item.text).text + (item.cut ? " …" : "")),
        item.files ? h("div", {class: "sub"}, t("desk.live.files", {names: item.files.join(", ")})) : null, undo);
    }};
  }

  // --- a subagent: ONE card, in Live and in Earlier rounds (1.9.5) -------------------------------------------------------------
  // The call that started a subagent is a card, never a row: its robot, its model with its thinking effort ("Haiku 5.5 · medium"; no mark of cost), its name, one grey line (what it does now while it runs, else what it
  // was given), its time, credits and calls, and how it went: a green pulse while it runs, a grey tick, a red cross with a red edge. A click opens its own steps where the card stands; nothing opens over the page.
  // Cards that follow each other are one group ("2 at once"). Needs: `saCard` (the shape), `paintSub` (a Live row), `LIVE.subCard` (the rounds use the same card).
  const SA_WAIT = 1000;  // ms between two questions of an open card while the subagent works
  const SA_ICONS = {coin: ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z", "M9.8 6.1c-.4-.6-1-.9-1.8-.9-1 0-1.8.6-1.8 1.4 0 1.9 3.6.9 3.6 2.8 0 .8-.8 1.4-1.8 1.4-.8 0-1.5-.3-1.9-1M8 4v1.2M8 10.8V12"], check: ["M3.5 8.5l3 3 6-7"], x: ["M4 4l8 8M12 4l-8 8"],
    chev: ["M6 4l4 4-4 4"], bulb: ["M6 12.5h4M6.5 14.5h3M8 1.8a4.2 4.2 0 0 0-2.5 7.6c.4.3.6.8.6 1.3v.3h3.8v-.3c0-.5.2-1 .6-1.3A4.2 4.2 0 0 0 8 1.8z"]};
  function saModel(model, effort) {  // the one chip: the model's words (modelLabel) and its effort; a subagent whose model was not recorded says so, dashed
    if (!model) return h("span", {class: "sc-mod unk", title: t("desk.live.sa.model.none.tip")}, svg(SA_ICONS.bulb, 12), t("desk.live.sa.model.none"));
    return h("span", {class: "sc-mod", title: [modelLabel(model, ""), effort ? t("desk.live.sa.effort", {effort}) : ""].filter(Boolean).join(" · ")}, modelLabel(model, "", true), effort ? h("span", {class: "ef"}, " · " + effort) : null);
  }
  // The card. `opts.click(card)`: what a click on the head does (the default opens it); `opts.open(box, card)`: draws the steps into `box` when it opens, and may return a function that stops what it started (a poll) when it folds.
  function saCard(opts) {
    const c = {open: false, stop: null, sig: "", opts: opts || {}};
    c.face = FACES.agentFace("fc-sub");  // 1.9.9: a subagent: the robot grey and dashed
    c.face.title = t("desk.live.sa.agent");
    c.mod = h("span", {class: "sc-mod"});
    c.nm = h("span", {class: "sc-nm"});
    c.w = h("span", {class: "sc-w"});
    c.time = h("span", {class: "sc-fact sc-time", hidden: ""}, svg(ICONS.clock, 13), h("b", {class: "st-time"}));
    c.cr = h("span", {class: "sc-fact sc-cr", hidden: ""}, svg(SA_ICONS.coin, 13), h("b"));
    c.calls = h("span", {class: "sc-fact sc-calls", hidden: ""}, svg(ICONS.tool, 13), h("b"));
    c.res = h("span", {class: "sc-res"});
    c.chev = h("span", {class: "sc-chev", "aria-hidden": "true"}, svg(SA_ICONS.chev, 14));
    c.head = h("button", {type: "button", class: "sc-h", "aria-expanded": "false"}, c.face, c.mod, h("span", {class: "sc-id"}, c.nm, c.w), h("span", {class: "sc-f"}, c.time, c.cr, c.calls, c.res), c.chev);
    c.body = h("div", {class: "sc-body"});
    c.tail = h("div", {class: "sc-tail", hidden: ""});
    c.inner = h("div", {class: "sc-in", hidden: ""}, c.body, c.tail);
    c.el = h("div", {class: "sc-card"}, c.head, c.inner);
    c.head.addEventListener("click", () => { if (c.opts.click) c.opts.click(c); else c.toggle(); });
    c.toggle = function (want) {
      const on = want === undefined ? !c.open : Boolean(want);
      if (on === c.open) return;
      c.open = on;
      c.head.setAttribute("aria-expanded", String(on));
      c.el.classList.toggle("open", on);
      c.inner.hidden = !on;
      if (on) { if (c.opts.open) c.stop = c.opts.open(c.body, c) || null; }
      else if (c.stop) { c.stop(); c.stop = null; }
    };
    // spec: {name, model, effort, st: run | wait | fail | done, words: nodes | text, wordsTip, now: bool (the words are what it does now), res: tip of the result mark, since: ms (running) | took: text, aiu, calls, tail: text}
    c.paint = function (spec) {
      const sig = JSON.stringify([spec.name, spec.model, spec.effort, spec.st, spec.now, spec.wordsTip, spec.res, spec.took, spec.aiu, spec.calls, spec.tail, typeof spec.words === "string" ? spec.words : ""]);
      if (spec.since) running(c.time, spec.since); else stopped(c.time);
      c.time.hidden = !spec.since && !spec.took;
      if (!spec.since && spec.took) setText(c.time.lastChild, spec.took);
      if (Array.isArray(spec.words)) c.w.replaceChildren(...spec.words.filter(Boolean));  // nodes: drawn again each time (their parts may be running clocks)
      if (sig === c.sig) return;
      c.sig = sig;
      c.mod.replaceWith(c.mod = saModel(spec.model, spec.effort));
      setText(c.nm, spec.name);
      c.nm.title = spec.name;
      for (const name of ["run", "wait", "fail", "done"]) c.el.classList.toggle("sc-" + name, spec.st === name);
      c.w.classList.toggle("now", Boolean(spec.now));
      if (typeof spec.words === "string") setText(c.w, spec.words);
      c.w.title = spec.wordsTip || "";
      c.aiuNow = spec.aiu;
      const credits = typeof spec.aiu === "number" ? amount(spec.aiu) : "";
      c.cr.hidden = !credits;
      c.cr.title = credits ? t("desk.rounds.credits", {n: credits}) : "";
      if (credits) setText(c.cr.lastChild, credits);
      const calls = typeof spec.calls === "number";
      c.calls.hidden = !calls;
      c.calls.title = calls ? t("desk.live.sa.calls", {n: spec.calls}) : "";
      if (calls) setText(c.calls.lastChild, String(spec.calls));
      c.res.replaceChildren(spec.st === "run" ? h("i", {class: "sc-pulse"}) : spec.st === "fail" || spec.st === "stop" ? svg(SA_ICONS.x, 15) : spec.st === "wait" ? svg(ICONS.clock, 14) : svg(SA_ICONS.check, 15));
      c.res.title = spec.res || "";
      c.tail.hidden = !spec.tail;
      if (spec.tail) c.tail.replaceChildren(svg(SA_ICONS.x, 14), h("span", null, spec.tail));
    };
    return c;
  }
  // A group of cards that follow each other: the first says how many, a line runs down the left of all of them.
  function groupSubs(nodes) {
    let run = [];
    const close = () => { run.forEach((li, at) => { li.classList.toggle("sa-many", run.length > 1); li.classList.toggle("sa-first", run.length > 1 && at === 0); if (run.length > 1 && at === 0) li.dataset.once = t("desk.live.sa.once", {n: run.length}); else delete li.dataset.once; }); run = []; };
    for (const node of nodes) { if (node.classList && node.classList.contains("fi-sa") && !node.hidden) run.push(node); else close(); }
    close();
  }
  // A Live row (or a row of an opened round) whose call started a subagent. The card is made once and painted with each new word of the item.
  // The person's Stop ended this subagent (`st.halt`, desk.js): "stopping" while the worker still ends, then "stopped". Copilot reports such a call as failed; it did not fail. "" for any other.
  function haltOf(item) {
    const halt = st.halt, state = (item.sub || {}).st;
    if (!halt || !["run", "fail", "stop"].includes(state)) return "";
    const from = Date.parse(halt.at), to = halt.lifted ? Date.parse(halt.lifted) : Infinity;
    if (state === "run") return halt.stopping && item.t0 < from ? "stopping" : "";
    if (isNaN(from) || !item.t1 || item.t1 < from || item.t1 > to) return "";
    return halt.stopping ? "stopping" : "stopped";
  }
  function paintSub(rec, item) {
    const sub = item.sub;
    rec.el.classList.toggle("fi-sa", Boolean(sub));
    if (!sub) { if (rec.card) { if (rec.card.stop) rec.card.stop(); rec.card.el.remove(); rec.card = null; rec.reader = null; } return; }
    if (!rec.card) { rec.card = saCard({click: () => toggle(rec), open: (box) => { rec.reader = subReader(box, rec); return () => { rec.reader.stop(); rec.reader = null; }; }}); rec.body.append(rec.card.el); }
    const now = sub.now || {}, ended = haltOf(item);
    let words = null, wordsNow = false;
    if (ended) {
      const word = ended === "stopping" ? t("desk.autorun.result.stopping") : t("desk.autorun.result.stopped");
      rec.card.paint({name: sub.title || t("desk.live.subagent.untitled"), model: sub.model, effort: sub.effort, st: ended === "stopping" ? "run" : "stop", words: word, wordsTip: item.say || sub.title || "", res: word,
        since: ended === "stopping" ? item.t0 : 0, took: item.t0 && item.t1 ? seconds(item.t1 - item.t0) : "", aiu: typeof sub.aiu === "number" ? sub.aiu : null, calls: typeof sub.calls === "number" ? sub.calls : null, tail: ""});
      for (const name of ["run", "wait", "fail", "done"]) rec.el.classList.toggle("sa-" + name, name === (ended === "stopping" ? "run" : "done"));
      if (rec.reader) rec.reader.poke(item);
      return;
    }
    if (sub.st === "wait") words = [h("span", {class: "sc-hot"}, t("desk.live.sa.wait")), now.word || now.target ? h("span", {class: "sc-hot"}, "· " + [now.word, now.target].filter(Boolean).join(" ")) : null];
    else if (sub.st === "run" && (now.kind || now.word || now.name)) { wordsNow = true; words = [svg(ICONS[now.kind] || ICONS.other, 13, "sc-ico"), h("span", null, now.kind && now.kind !== "run" && KIND_WORD[now.kind] ? t(KIND_WORD[now.kind]) : now.word || now.name || ""), now.target ? h("code", {class: "tg"}, now.target) : null]; }
    else words = item.say && item.say !== sub.title ? item.say : sub.said || (sub.st === "done" ? t("desk.live.subagent.done") : "");
    const took = item.t0 && item.t1 ? seconds(item.t1 - item.t0) : "";
    rec.card.paint({name: sub.title || t("desk.live.subagent.untitled"), model: sub.model, effort: sub.effort, st: sub.st || "done", words, now: wordsNow, wordsTip: item.say || sub.title || "",
      res: sub.st === "fail" ? [t("desk.live.sa.fail"), sub.said].filter(Boolean).join(" · ") : sub.st === "done" ? [t("desk.live.subagent.done"), sub.said].filter(Boolean).join(" · ") : sub.st === "wait" ? t("desk.live.sa.wait") : "",
      since: sub.st === "run" || sub.st === "wait" ? item.t0 : 0, took, aiu: typeof sub.aiu === "number" ? sub.aiu : null, calls: typeof sub.calls === "number" ? sub.calls : null, tail: sub.st === "fail" ? sub.said || t("desk.live.sa.fail") : ""});
    for (const name of ["run", "wait", "fail", "done"]) rec.el.classList.toggle("sa-" + name, sub.st === name);
    if (sub.st === "wait") { for (const name of ["run", "fail", "done", "held", "refused"]) rec.el.classList.remove("is-" + name); rec.el.classList.add("is-wait"); }
    if (rec.reader) rec.reader.poke(item);  // an open card follows the row
  }

  // The steps of one subagent, drawn into the box of its opened card: its own chat as the main chat is drawn. One reader for each open card; it asks while the subagent works and stops when the card folds.
  function subReader(box, rec) {
    const p = {call: rec.item.id, task: st.task, turn: "", nodes: new Map(), full: new Map(), have: -1, timer: 0, busy: false, epoch: 0, st: "", data: null};
    const feed = h("ol", {class: "lv-feed sc-feed"});
    const empty = h("p", {class: "sc-empty"}, t("desk.live.reading"));
    box.replaceChildren(feed, empty);
    p.poke = function (item) {  // the row of the main feed changed: its item is the newest word on the subagent's state
      if (((item.sub || {}).st || "") !== p.st && !p.timer && !p.busy) p.ask();
    };
    p.ask = function () {
      if (document.hidden) { if (!p.timer) p.timer = inFront(() => { p.timer = 0; p.ask(); }, 0); return; }  // 1.9.x: a hidden page asks nothing; it asks when it shows again
      if (p.busy) return;
      p.busy = true;
      const epoch = p.epoch;
      SERVE.post("/api/live", {task: p.task, sub: {call: p.call, have: p.have}}).then((answer) => {
        if (epoch !== p.epoch) return;
        p.take(answer && answer.sub);
      }, (error) => {
        if (epoch !== p.epoch) return;
        if (!p.nodes.size) { empty.hidden = false; setText(empty, (error && error.message) || String(error)); }
      }).then(() => {
        if (epoch !== p.epoch) return;
        p.busy = false;
        const going = ["run", "wait"].includes(((rec.item || {}).sub || {}).st) || ["run", "wait"].includes(p.st);
        if (going) p.timer = inFront(() => { p.timer = 0; p.ask(); }, SA_WAIT);
      });
    };
    p.take = function (data) {
      if (!data || typeof data !== "object" || !Array.isArray(data.items)) {
        if (!p.nodes.size) { empty.hidden = false; setText(empty, t("desk.live.sa.gone")); }
        return;
      }
      p.data = data; p.st = data.st || "";
      p.turn = data.turn || "";
      if (data.items.some((item) => item.same && !p.full.has(item.id))) { p.have = -1; return; }  // a stub of an item the card does not have: ask for all next time
      for (const item of data.items) if (!item.same) p.full.set(item.id, item);
      p.have = typeof data.n === "number" ? data.n : -1;
      const ids = data.items.map((item) => item.id).filter((id) => p.full.has(id));
      const keep = new Set(ids);
      for (const [id, one] of p.nodes) if (!keep.has(id)) { unwatch(one); one.el.remove(); p.nodes.delete(id); }
      let expected = feed.firstChild;
      for (const id of ids) {
        const item = p.full.get(id);
        if (item.k === "me") { if (!p.nodes.has(id)) { const one = {el: h("li", {class: "fi sc-given", "data-id": id}, FACES.agentFace("sm"), h("div", {class: "sc-gb", title: t("desk.live.sa.given")}, item.text || "")), item}; p.nodes.set(id, one); } }
        let one = p.nodes.get(id);
        if (!one || one.kind !== item.k && item.k !== "me") {
          if (one) { unwatch(one); one.el.remove(); }
          one = make(item, true, p.turn, p.call);
          p.nodes.set(id, one);
          paint(one, item);
        } else if (item.k !== "me" && one.item !== item) { one.turn = p.turn; paint(one, item); }
        if (one.el !== expected) feed.insertBefore(one.el, expected); else expected = expected.nextSibling;
      }
      groupSubs(feed.children);
      empty.hidden = ids.length > 0;
      if (!ids.length) setText(empty, t("desk.live.sa.none"));
    };
    p.stop = function () {
      p.epoch += 1;
      clearTimeout(p.timer); p.timer = 0; p.busy = false;
      for (const one of p.nodes.values()) unwatch(one);
    };
    p.ask();
    return p;
  }

  // A call the gate stopped fails in the chat ("Run Shell Command failed"), and none of the three things it can be is a failure of the call itself (1.7.22, 1.7.24; F3 U7):
  // held, and its card waits in the outbox ("held": amber); approved, and the agent has not run it again ("approved"); or stopped by the gate before: held and not approved (`past`), or refused (`refused`: a call the gate never lets through).
  // The last two are read from the gate's own record (`st.gates`, the task's hook log) and matched to the failed call by the id Copilot gave it. A call that really failed stays red.
  const flat = (text) => String(text || "").replace(/\s+/g, " ").trim();
  // Is this entry (a held or approved call, a row of the gate's record) about this line of the chat? By the id of the call; by the text only for an entry written before the ids were kept (1.9.38).
  const isAbout = (entry, item) => ((entry.ids || []).length ? entry.ids.includes(item.id) : flat(item.target).length > 3 && sameCommand(entry.command, flat(item.target), item.cut));
  // The head finds the command, the tail tells two calls apart that begin alike (`ado ... stage-add --def x --name IST` and `... --name QAT`; a call and the same call with `| head` after it).
  const sameCommand = (command, target, cut) => {
    const head = target.slice(0, 60), tail = target.slice(-40);
    if (command.endsWith("\u2026")) {  // a row of the gate's record keeps the first 200 characters: as much as it has is compared (the target may lack the name of the program, so it begins inside the row)
      const at = command.indexOf(head), kept = command.slice(Math.max(at, 0), -1).trimEnd();
      return at >= 0 && (target.startsWith(kept) || kept.startsWith(target));
    }
    return (command.includes(head) || head.includes(command.slice(0, 60))) && (cut ? command.includes(tail) : command.endsWith(tail));
  };
  function isHeld(item) {  // "held" (waits for the person), "approved" (waits for the agent to run it again), "past" or "refused" (the gate's record), or "" (a call like any other)
    if (item.k !== "tool" || item.st !== "fail" || !item.target) return "";
    if (st.held.some((entry) => isAbout(entry, item))) return "held";
    if (st.approved.some((entry) => isAbout(entry, item))) return "approved";  // an approved call that has not run is not a failure (1.7.24)
    const mark = st.marks.get(item.id);
    return mark ? (mark.how === "held" ? "past" : "refused") : "";
  }
  function markGates(items) {  // which failed calls the gate's record explains: each row of the record explains one call
    const marks = new Map(), used = new Set();
    for (const item of items) {  // oldest first
      if (item.k !== "tool" || item.st !== "fail" || !item.target) continue;
      const index = st.gates.findIndex((row, at) => !used.has(at) && ((row.ids || []).length || !item.t0 || !row.ms || Math.abs(item.t0 - row.ms) <= 20000) && isAbout(row, item));
      if (index >= 0) { used.add(index); marks.set(item.id, st.gates[index]); }
    }
    return marks;
  }
  function paint(rec, item) {
    const held = rec.fixed ? "" : isHeld(item);
    const why = held === "past" || held === "refused" ? (st.marks.get(item.id) || {}).reason || "" : "";
    const sig = JSON.stringify(item) + (held ? "|" + held + "|" + why : "");
    if (sig === rec.sig) return;
    rec.sig = sig;
    rec.item = item;
    if (item.k === "me") {
      const said = FACES.speaker(item.text, item.source);  // the words without the wrapper the board put round them
      const words = typeof item.shown === "string" && item.shown ? item.shown : said.shown || said.text;  // 1.9.9: New task's first message: the person's words only; W9-12: a go-on message in the page's language
      rec.sent = !(typeof item.shown === "string" && item.shown) && said.shown ? said.text : "";  // ... and its text as sent, in the bubble's hover card
      rec.face.setAttribute("aria-label", (item.event ? item.event : rec.su ? t("super.name") : rec.hx ? t(rec.ag ? "desk.faces.agent" : "desk.faces.hx") : t("menu.you")) + t("board.colon") + words.slice(0, 200));
      rec.words = words + (item.cut ? " \u2026" : "");
      rec.tree = (rec.su || rec.ag) && st.draw && item.blocks && (words === item.text || words === item.shown) ? item.blocks : null;  // the super agent's and an agent's words are laid out; the person's stay as typed
      rec.mdrawn = "";
      if (!rec.tree) { rec.mtx.classList.remove("sa-md"); setText(rec.mtx, rec.ag || rec.su ? MDLITE.plain(rec.words) : rec.words); }
      FACES.stampOf(rec.at, item.t0);
      if (rec.hx) rec.bub.title = "";
      if (rec.mlead) { rec.mlead.hidden = !item.lead; setText(rec.mlead, item.lead || ""); }
      rec.mfiles.hidden = !item.files;
      setText(rec.mfiles, item.files ? t("desk.live.files", {names: item.files.join(", ")}) : "");
      paintMe(rec);
    } else if (item.k === "text") {
      growText(rec, item);
      FACES.stampOf(rec.at, item.t0);
      rec.cutm.hidden = !item.cut;
      rec.caret.hidden = !item.live;
      if (item.live) (rec.tx.lastElementChild || rec.tx).append(rec.caret);  // the caret stays at the end of the growing text
      rec.el.classList.toggle("is-live", Boolean(item.live));
      watch(rec);
    } else if (item.k === "tool") {
      const kind = item.kind && ICONS[item.kind] ? item.kind : kindOf(item.tool || "", item.name || "");  // an old item (and an old round) has no `kind`: the name tells
      if (rec.kind2 !== kind) { rec.kind2 = kind; rec.ico.replaceChildren(svg(ICONS[kind], 15)); }
      const named = item.kind ? wordOf(item) : "";  // with a kind the line says the word, and the agent's sentence moves to the tip and the opened call
      const label = named || (held === "approved" ? t("desk.live.approved") : held === "past" ? t("desk.live.held.past") : held === "refused" ? t("desk.live.refused") : held ? t("desk.live.held") : item.say || item.name || item.tool || "");
      setText(rec.say, label);
      rec.say.classList.toggle("mono", item.kind === "run" && Boolean(item.word));
      const gate = held === "approved" ? t("desk.live.approved") : held === "past" ? t("desk.live.held.past") : held === "refused" ? t("desk.live.refused") : held ? t("desk.live.held") : "";
      rec.say.title = why ? label + t("board.colon") + why : label;  // what the gate said, in the words it gave
      if (named) rec.say.title = [gate && why ? gate + t("board.colon") + why : gate, item.say || ""].filter(Boolean).join(" \u00b7 ") || label;  // a word with a kind: the gate's words and the agent's sentence
      setText(rec.tg, item.target || "");
      rec.tg.hidden = !item.target;
      rec.tg.title = (item.target || "") + (item.cut ? " …" : "");
      const refused = item.st === "fail" && !held && REFUSED.test(reasonOf(rec, item));  // a call the person refused is not a failure: grey, "stopped"
      const shown = held === "past" ? "held" : held === "refused" || refused ? "refused" : held ? "wait" : item.st === "stop" ? "done" : item.st || "done";
      for (const name of ["run", "wait", "fail", "done", "held", "refused"]) rec.el.classList.toggle("is-" + name, shown === name);  // classList: the `enter` class is not lost
      paintFacts(rec, item, refused || held === "refused" || held === "past");  // a call the gate stopped has no exit of its own to show
      paintSub(rec, item);
      const time = rec.el2;
      if (item.st === "run" && item.t0) { running(time, item.t0); }
      else {
        stopped(time);
        const label2 = time.querySelector(".st-time");
        const took = item.t0 && item.t1 ? seconds(item.t1 - item.t0) : "";
        const marked = item.kind === "run" && typeof item.exit === "number";  // the exit mark of a command is among its facts
        const end = item.st === "run" ? "" : item.st === "stop" || refused ? t("desk.trace.stopped") : item.kind ? ((item.st === "fail" && !marked ? "\u2717 " : "") + took).trim() : (item.st === "fail" ? "\u2717" : "\u2713") + (took ? " " + took : "");
        setText(label2, held === "approved" ? t("desk.live.wait.agent") : held === "past" ? t("desk.live.held.tag") : held === "refused" ? t("desk.live.refused.tag") : held || item.st === "wait" ? t("desk.live.wait") : end);
      }
      const can = canOpen(rec);
      rec.line.classList.toggle("tc-static", !can);
      rec.line.tabIndex = can ? 0 : -1;
      if (rec.open && can && rec.fetched !== JSON.stringify(item)) fetchCall(rec);  // the call changed while it is open (it ended, it failed): ask again; the page keeps what it shows meanwhile
    } else if (item.k === "err") {
      rec.tx.replaceChildren(...MDLITE.line(item.text || t("waits.error.none")));
    } else if (item.k === "ask") {
      paintAsk(rec, item);
    } else if (item.k === "note") {
      const k = (n) => (n >= 1000 ? Math.round(n / 1000) + "k" : String(n));
      setText(rec.tx, item.kind === "compact" ? (typeof item.before === "number" && typeof item.after === "number" ? t("desk.live.compact.sizes", {before: k(item.before), after: k(item.after)}) : t("desk.live.compact")) : MDLITE.plain(item.text));
    } else {
      paintThought(rec, item);
    }
  }

  function drawMe(rec) {  // the tree of the words: whole in the super agent's bubble; an agent's dashed bubble is one plain line until it is opened
    const how = rec.ag && !rec.mopen ? "line" : "tree";
    if (!rec.tree || rec.mdrawn === how) return;
    rec.mdrawn = how;
    rec.mtx.classList.toggle("sa-md", how === "tree");
    if (how === "line") setText(rec.mtx, MDLITE.flat(rec.words));
    else rec.mtx.replaceChildren(...[st.draw(rec.tree), rec.item.cut ? h("p", {class: "thk-cut"}, t("desk.live.cut")) : null].flat(Infinity).filter(Boolean));
  }
  function paintMe(rec) {  // three lines, or all of them; the button only when there is more than three lines
    drawMe(rec);
    if (rec.hx) {  // the harness's bubble: one line until it is clicked
      rec.el.classList.toggle("is-open", Boolean(rec.mopen));
      rec.bub.setAttribute("aria-expanded", String(Boolean(rec.mopen)));
      return;
    }
    rec.mtx.classList.toggle("me-clamp", !rec.mopen);
    const led = Boolean(rec.item && rec.item.lead);
    rec.mtx.hidden = led && !rec.mopen;
    requestAnimationFrame(() => {
      const more = led || rec.mopen || rec.mtx.scrollHeight > rec.mtx.clientHeight + 2;
      rec.mall.hidden = !more;
      setText(rec.mall, rec.mopen ? t("desk.live.fold.less") : t("desk.live.fold.all"));
      rec.mall.setAttribute("aria-expanded", String(Boolean(rec.mopen)));
    });
  }

  function paintAsk(rec, item) {
    const qs = Array.isArray(item.qs) ? item.qs : [];
    const wait = item.st === "wait";
    for (const name of ["wait", "done", "skip"]) rec.el.classList.toggle("is-" + name, item.st === name);
    setText(rec.say, wait ? t("desk.live.ask.wait") : item.st === "skip" ? t("desk.live.ask.skip") : t("desk.live.ask.done"));
    setText(rec.tg, MDLITE.flat(item.text || (qs[0] && qs[0].title)));
    rec.tg.title = MDLITE.plain(item.text);
    const answers = qs.map((one) => one.answer).filter(Boolean);
    const line = wait ? [h("span", {class: "ask-go"}, t("desk.live.ask.go"))] : answers.length ? [h("span", {class: "ask-a"}, "\u2192 " + answers.join(" \u00b7 "))] : [];
    rec.fx.replaceChildren(...line);
    const at = item.t1 ? timeWords(item.t1) : "";
    setText(rec.el2, wait ? "" : at);
    const can = !wait && qs.length > 0;
    rec.line.classList.toggle("tc-static", !can && !wait);
    const open = can && Boolean(rec.open);
    rec.line.setAttribute("aria-expanded", String(open));
    rec.el.classList.toggle("is-open", open);
    rec.qa.hidden = !open;
    if (open) rec.qa.replaceChildren(h("dl", {class: "ask-dl"}, ...qs.flatMap((one) => [h("dt", null, MDLITE.line(one.title || "-")), h("dd", null, one.answer || t("desk.live.ask.none"))])));
  }

  function paintThought(rec, item) {
    const done = !item.run;
    const words = Boolean(item.text);
    rec.el.classList.toggle("is-done", done);
    rec.el.classList.toggle("is-run", !done);
    setText(rec.say, done ? t("desk.live.thought") : t("desk.live.thinking"));
    rec.wave.hidden = done;
    rec.none.hidden = !done || words;  // the host sent no words: a mark, not an empty line
    const can = done && words;
    rec.line.classList.toggle("tc-static", !can);
    rec.line.tabIndex = can ? 0 : -1;
    const open = can && Boolean(rec.open);
    rec.line.setAttribute("aria-expanded", open ? "true" : "false");
    rec.el.classList.toggle("is-open", open);
    if (!done && item.t0) running(rec.el2, item.t0);
    else {
      stopped(rec.el2);
      const took = typeof item.ms === "number" && item.ms > 0 ? item.ms : item.t0 && item.t1 ? item.t1 - item.t0 : 0;  // the host's own duration first, else until the next step began
      setText(rec.el2.querySelector(".st-time"), done && took ? seconds(took) : "");
    }
    rec.tx.classList.toggle("thk-live", !done);
    rec.tx.hidden = !(words && (!done || open));
    rec.fold.item = item;
    if (rec.tx.hidden || !done) { rec.fold.foldable = false; applyFold(rec.fold); }
    if (rec.tx.hidden) return;
    const key = (done ? "md:" : "tx:") + item.text.length + (item.cut ? "+" : "");
    if (rec.drawn !== key) {  // drawn only when it changed: an open thought keeps the person's selection
      rec.drawn = key;
      if (st.draw && item.blocks) rec.tx.replaceChildren(...[st.draw(item.blocks), item.cut ? h("p", {class: "thk-cut"}, t("desk.live.cut")) : null].flat(Infinity).filter(Boolean));
      else setText(rec.tx, MDLITE.plain(item.text) + (item.cut ? " \u2026" : ""));
    }
    if (done) watch(rec.fold);  // measured again each time it is shown: closed, it has no height
  }

  // --- an opened tool call (1.8.x board chat) -------------------------------------------------------------------------------
  // The closed line is a button: its chevron, icon, word, target, small facts and time. Opening asks the server for the call (`/api/live {task, call: {turn, id}}`: the whole command, its output, the diff of an edit)
  // and draws it under the line; the call is asked for again each time the line is opened and when the item changes while it is open (a running call grows). The opened state stays on the item's record: a repaint of the line
  // does not close it. Only the item's turn is needed: items of the live feed and of `older` have it; an item of an opened round has it only when the round's answer gave it (`LIVE.draw(items, turn)`).
  const OUT_TAIL = 40;  // lines of an output shown first
  const TAIL_CHARS = 8000;  // and never more characters than this before the person asks for all
  const REFUSED = /refus|denied|declin|cancel/i;  // the words of a call the person (or the gate) did not let through: not a failure
  const canOpen = (rec) => Boolean(rec.turn && rec.item && rec.item.k === "tool" && rec.item.id);
  const reasonOf = (rec, item) => String(item.reason || (rec.detail && rec.detail.reason) || "");
  function wordOf(item) {  // the word on the line of a tool with a kind: a command's program, else the kind's word; a kind with no word (other) keeps the tool's own name
    if (item.kind === "run") return item.word || t(KIND_WORD.run);
    return KIND_WORD[item.kind] ? t(KIND_WORD[item.kind]) : item.name || item.tool || "";
  }
  // The small facts after the target: +added −removed and the number of files, the hits of a search, the exit mark of a command. Only numbers, never a colour of a kind: green and red are the diff's own.
  function paintFacts(rec, item, refused) {
    const out = [];
    if ((item.kind === "edit" || item.kind === "create") && (typeof item.add === "number" || typeof item.del === "number")) {
      out.push(h("span", {class: "fx-add"}, "+" + (item.add || 0)), h("span", {class: "fx-del"}, "−" + (item.del || 0)));
      if (typeof item.files === "number" && item.files > 1) out.push(h("span", {class: "fx-n"}, "· " + t("desk.live.call.files", {n: item.files})));
    }
    if (item.kind === "search" && typeof item.hits === "number") out.push(h("span", {class: "fx-n"}, t("desk.live.call.hits", {n: item.hits})));
    if (item.kind === "run" && typeof item.exit === "number" && !refused) {
      const words = t("desk.live.call.exit", {code: item.exit});
      out.push(h("span", {class: item.exit === 0 ? "fx-ok" : "fx-bad", title: words, "aria-label": words}, item.exit === 0 ? "✓" : "✗"));
    }
    if (item.ok === "you") {  // B8: it waited for the person, who let it go: a record of the decision on its line
      const at = item.okAt ? timeWords(item.okAt) : "";
      const words = at ? t("desk.live.ok.at", {time: at}) : t("desk.live.ok");
      out.push(h("span", {class: "fx-okby", title: words}, svg(ICONS.shield, 12), "\u2713 " + words));
    }
    const sig = out.map((node) => node.className + node.textContent).join("|");
    if (sig !== rec.fxSig) { rec.fxSig = sig; rec.fx.replaceChildren(...out); }
  }

  function flash(node) {  // the card a line or the bar took the person to: a short glow, so it is plain which one
    node.classList.remove("lv-flash");
    void node.offsetWidth;
    node.classList.add("lv-flash");
    setTimeout(() => node.classList.remove("lv-flash"), 1600);
  }
  function toggle(rec) {
    if (!rec.fixed && rec.item && rec.item.k === "tool" && rec.el.classList.contains("is-wait") && !needLi.hidden) {  // a call that waits for the person: its card has the buttons and the whole command
      const card = [...needLi.querySelectorAll("section.wc")].find((node) => node.textContent.includes(rec.item.target || "\u0000")) || needLi;
      flash(card);
      card.scrollIntoView({block: "center", behavior: "smooth"});
      const first = card.querySelector("button:not([disabled]), textarea");
      if (first) setTimeout(() => first.focus({preventScroll: true}), 350);
      return;
    }
    if (rec.item && rec.item.sub && rec.item.id && rec.card) { rec.card.toggle(); return; }  // a subagent's card opens its own steps where it stands
    if (!canOpen(rec)) return;
    rec.open = !rec.open;
    syncOpen(rec);
    if (rec.open) fetchCall(rec);
  }
  function syncOpen(rec) {
    rec.line.setAttribute("aria-expanded", String(rec.open));
    rec.el.classList.toggle("tc-open", rec.open);
    if (rec.open && !rec.tb) { rec.tb = h("div", {class: "tc-body"}); rec.line.after(rec.tb); }
    if (rec.tb) rec.tb.hidden = !rec.open;
    if (rec.open) drawBody(rec);
  }
  function fetchCall(rec) {
    if (rec.loading) { rec.again = true; return; }  // one question at a time; the next goes when this one is back
    const task = st.task, turn = rec.turn, id = rec.item.id;
    rec.loading = true;
    rec.fetched = JSON.stringify(rec.item);
    rec.err = "";
    if (!rec.detail) drawBody(rec);
    SERVE.post("/api/live", {task, call: rec.subCall ? {turn, id, sub: rec.subCall} : {turn, id}}).then((answer) => {  // a call in a subagent's panel is looked for in its chat
      const found = answer && answer.call && typeof answer.call === "object" && !Array.isArray(answer.call) ? answer.call : {};
      const sig = JSON.stringify(found);
      return () => { const was = rec.detail; const redraw = sig !== rec.dsig || Boolean(rec.err) || !was; rec.err = ""; rec.detail = found; rec.dsig = sig; return {redraw, reason: (was && was.reason) !== found.reason}; };
    }, (error) => () => { rec.err = (error && error.message) || String(error); return {redraw: true, reason: false}; }).then((apply) => {
      rec.loading = false;
      if (!rec.el.isConnected || task !== st.task) return;  // the task or the turn changed meanwhile: this node is gone
      const done = apply();
      if (rec.open && done.redraw) drawBody(rec);
      if (done.reason && rec.item) { rec.sig = ""; paint(rec, rec.item); }  // a refused call says so only in its detail: the line is drawn again
      if (rec.again) { rec.again = false; if (rec.open) fetchCall(rec); }
    }).catch(() => { rec.loading = false; });
  }

  const note = (key) => h("p", {class: "sub tc-note"}, t(key));
  const box = (text, cls) => h("pre", {class: "tc-box" + (cls ? " " + cls : ""), tabindex: "0"}, text);  // its own vertical scroll (about 60vh); a text goes in as one text node
  function termNodes(rec, part) {
    const text = String(part.text || "");
    const tail = part.cut || part.truncated ? note("desk.live.call.cut") : null;
    if (!text.trim()) return [h("p", {class: "sub tc-note"}, t("desk.live.call.noout")), tail];
    const lines = text.split("\n");
    let shown = rec.all ? text : lines.slice(-OUT_TAIL).join("\n");
    let clipped = false;
    if (!rec.all && shown.length > TAIL_CHARS) { shown = shown.slice(-TAIL_CHARS); clipped = true; }
    const more = !rec.all && (lines.length > OUT_TAIL || clipped);
    const all = more ? h("button", {type: "button", class: "tc-more"}, t("desk.live.call.all", {n: Math.max(Number(part.lines) || 0, lines.length)})) : null;
    if (all) all.addEventListener("click", () => { rec.all = true; drawBody(rec); const out = rec.tb.querySelector(".tc-out"); if (out) out.focus(); });
    return [box(shown, "tc-out"), all, tail];
  }
  // A file may be cut in the middle of a hunk (the server's cap on lines): the counts of its `@@` line are then not met, and the compare would take the next file's header for code. Pad it with blank context lines.
  function balanced(lines) {
    let old = 0, added = 0;
    for (const line of lines) {
      if (old > 0 || added > 0) { if (line.startsWith("\\")) continue; if (line.startsWith("-")) old -= 1; else if (line.startsWith("+")) added -= 1; else { old -= 1; added -= 1; } continue; }
      const found = /^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@/.exec(line);
      if (found) { old = found[1] === undefined ? 1 : Number(found[1]); added = found[2] === undefined ? 1 : Number(found[2]); }
    }
    const out = lines.slice();
    while (old > 0 && added > 0) { out.push(" …"); old -= 1; added -= 1; }
    while (old > 0) { out.push("-…"); old -= 1; }
    while (added > 0) { out.push("+…"); added -= 1; }
    return out;
  }
  function diffNodes(part) {
    const files = Array.isArray(part.files) ? part.files.filter((file) => file && typeof file === "object") : [];
    const lines = [];
    for (const file of files) {
      const path = String(file.path || "");
      lines.push("diff --git a/" + path + " b/" + path, file.new ? "--- /dev/null" : "--- a/" + path, file.gone ? "+++ /dev/null" : "+++ b/" + path);
      for (const line of balanced((Array.isArray(file.lines) ? file.lines : []).map(String))) lines.push(line);
    }
    if (!lines.length) return [];
    const raw = () => box(lines.join("\n"), "tc-raw");
    if (typeof DiffView === "undefined") return [raw(), part.cut ? note("desk.live.call.cut") : null];
    try { return [DiffView.create({lines, cut: Boolean(part.cut)}, raw, "live", true)]; } catch (error) { return [raw(), part.cut ? note("desk.live.call.cut") : null]; }
  }
  function partNodes(rec, part) {
    if (!part || typeof part !== "object") return [];
    const tail = part.cut ? note("desk.live.call.cut") : null;
    if (part.k === "term") return termNodes(rec, part);
    if (part.k === "diff") return diffNodes(part);
    if (part.k === "file") return [part.path ? h("div", {class: "tc-path"}, h("code", null, String(part.path))) : null, box(String(part.text || "")), tail];
    if (part.k === "text") return [box(String(part.text || "")), tail];
    if (part.k === "other") return [h("p", {class: "sub tc-note"}, t("desk.live.call.other", {type: String(part.type || "")}))];
    return [];
  }
  function detailNodes(rec, d) {
    const run = (d.kind || (rec.item && rec.item.kind)) === "run";
    const parts = Array.isArray(d.parts) ? d.parts : [];
    const exitPart = parts.find((part) => part && part.k === "term" && typeof part.exit === "number");
    const exit = exitPart ? exitPart.exit : rec.item && typeof rec.item.exit === "number" ? rec.item.exit : null;
    const input = typeof d.input === "string" && d.input ? d.input : "";
    const tab = input && rec.tab === "in" ? "in" : "out";
    const out = [];
    if (d.why) out.push(h("p", {class: "tc-why"}, String(d.why)));
    const gate = rec.fixed || !rec.item ? "" : isHeld(rec.item);
    if (gate === "refused" || gate === "past") {  // the gate stopped it: who and why first, in the gate's own words (its record in the hook log)
      const why = (st.marks.get(rec.item.id) || {}).reason || "";
      out.push(h("p", {class: "tc-gate"}, svg(ICONS.shield, 13), h("b", null, gate === "refused" ? t("desk.live.gate.refused") : t("desk.live.held.past")), why ? " \u00b7 " + why : ""));
    }
    if (run && d.command) out.push(h("div", {class: "tc-cmd"}, h("span", {class: "tc-ps", "aria-hidden": "true"}, "$ "), String(d.command)), d.command_cut ? note("desk.live.call.cut") : null);
    if (input || (run && exit !== null)) {
      const pick = (name, key) => {
        const button = h("button", {type: "button", role: "tab", class: "tc-tab" + (tab === name ? " on" : ""), "aria-selected": String(tab === name), "data-tab": name}, t(key));
        button.addEventListener("click", () => { rec.tab = name; drawBody(rec); const again = rec.tb.querySelector('.tc-tab[data-tab="' + name + '"]'); if (again) again.focus(); });
        return button;
      };
      out.push(h("div", {class: "tc-tabs", role: "tablist"}, pick("out", run ? "desk.live.call.output" : "desk.live.call.result"), input ? pick("in", "desk.live.call.input") : null, h("span", {class: "tc-sp"}),
        run && exit !== null ? h("span", {class: "tc-exit " + (exit === 0 ? "ok" : "bad")}, t("desk.live.call.exit", {code: exit})) : null, askButton(rec, exit)));
    } else { const ask = askButton(rec, exit); if (ask) out.push(h("div", {class: "tc-askrow"}, ask)); }
    if (tab === "in") out.push(box(input, "tc-in"), d.input_cut ? note("desk.live.call.cut") : null);
    else for (const part of parts) out.push(...partNodes(rec, part));
    if (d.error) out.push(h("p", {class: "tc-error bad", role: "alert"}, String(d.error)));
    if (d.reason) out.push(h("p", {class: "tc-reason"}, svg(ICONS.ring, 13, "tc-ring"), String(d.reason)));  // a refused call: soft, with a ring
    if (d.cut && !out.some((node) => node && node.nodeType === 1 && (node.classList.contains("tc-note") || node.querySelector(".tc-note")))) out.push(note("desk.live.call.cut"));  // once: a part that says it is cut already told
    return out.filter(Boolean);
  }
  function drawBody(rec) {
    const tb = rec.tb;
    if (!tb) return;
    const was = [...tb.querySelectorAll(".tc-box")].map((node) => node.scrollTop);
    const d = rec.detail && typeof rec.detail === "object" ? rec.detail : null;
    const kids = [];
    if (rec.err) {
      const again = h("button", {type: "button", class: "tc-more"}, t("desk.live.call.retry"));
      again.addEventListener("click", () => fetchCall(rec));
      kids.push(h("div", {class: "tc-err"}, h("span", {class: "bad", role: "alert"}, rec.err), again));
    }
    if (!d) { if (rec.loading) kids.push(h("p", {class: "sub tc-load"}, spinner(), " ", t("desk.live.call.loading"))); }
    else {
      const found = Object.keys(d).length ? detailNodes(rec, d) : [];
      if (found.length) kids.push(...found); else if (!rec.err) kids.push(note("desk.live.call.none"));
    }
    tb.replaceChildren(...kids);
    const now = [...tb.querySelectorAll(".tc-box")];
    if (now.length === was.length) now.forEach((node, at) => { node.scrollTop = was[at]; });  // the same boxes: the reader's place in them stays
    if (rec.onDrawn && d) { const call = rec.onDrawn; rec.onDrawn = null; requestAnimationFrame(() => call(rec)); }  // B20: a search waits for the call's detail to mark the hit in it
  }

  // --- scroll: follow the bottom only when the person is there; never move what they are reading --------------------------
  const TOP_EDGE = 130;  // below the sticky header and tabs
  // `survives(node)`: will this item still be there after `change`? The place is kept by an item that stays.
  function view(change, survives) {
    if (root.hidden) { change(); return; }
    const gap = life.getBoundingClientRect().bottom - window.innerHeight;
    const follow = gap <= 70;
    let anchor = null, top = 0;
    if (!follow) {
      anchor = Array.from(feed.children).find((node) => !node.hidden && node.getBoundingClientRect().bottom > TOP_EDGE && (!survives || !node.dataset.id || survives(node))) || null;
      if (anchor) top = anchor.getBoundingClientRect().top;
    }
    change();
    if (follow) {
      const more = life.getBoundingClientRect().bottom - window.innerHeight + 24;
      if (more > 0) window.scrollBy({top: more, behavior: "instant"});
    } else if (anchor && anchor.isConnected) {
      const moved = anchor.getBoundingClientRect().top - top;
      if (Math.abs(moved) > 1) window.scrollBy({top: moved, behavior: "instant"});
    }
  }

  // --- what the page has of the turn -----------------------------------------------------------------------------------
  // The server sends all the items its memory holds of the last turn; one that did not change since `have` comes as a stub (`same: true`): it is kept as it is and not drawn again. An item that fell out of the server's
  // memory (a long turn loses its oldest parts) stays here: it is finished. Only the turn changing, or the task, starts anew.
  const order = () => [st.head, ...st.older, ...st.tail].filter((id) => id && st.full.has(id));
  function forget() {  // nothing of the turn is kept; the next question asks for everything
    st.epoch += 1;
    for (const rec of st.nodes.values()) { unwatch(rec); rec.el.remove(); }
    st.nodes.clear(); st.full.clear();
    for (const group of st.groups.values()) group.li.remove();
    st.groups.clear();
    st.head = ""; st.older = []; st.tail = []; st.reach = 0; st.seen = false; st.have = -1; st.loadingOlder = false;
    st.filter = "all"; st.counts = null; st.since = null; st.loadingAll = null;  // B18, B19: a new round shows all of itself; the line of the last look belongs to the round it was put in
    for (const node of st.hidPool || []) node.remove();
    sinceLi.remove();
    earlier.disabled = false; earlierBad.hidden = true;
  }
  // The ids of the answer in the server's order, with the ones the page holds that the answer no longer has put back where they were (after the id that came before them).
  function merge(held, now) {
    const inNow = new Set(now), after = new Map(), lead = [];
    let last = null;
    for (const id of held) {
      if (inNow.has(id)) { last = id; continue; }
      if (last === null) lead.push(id); else { if (!after.has(last)) after.set(last, []); after.get(last).push(id); }
    }
    const out = [...lead];
    for (const id of now) { out.push(id); if (after.has(id)) out.push(...after.get(id)); }
    return out;
  }
  // F5: a message sent into the running turn that the agent has not taken yet: a "You" line at the end of the feed with a short mark, outside the items (it is no step of the turn; the real message
  // is drawn as an item when the agent takes it, and this line goes: the server stops sending it then, or when the chat is not at work any more).
  const pending = new Map();
  function paintPending(data) {
    const now = data && data.bound && Array.isArray(data.steering) ? data.steering.filter((one) => one && typeof one.id === "string" && typeof one.text === "string") : [];
    const keep = new Set(now.map((one) => one.id));
    for (const [id, li] of pending) if (!keep.has(id)) { li.remove(); pending.delete(id); }
    for (const one of now) {
      let li = pending.get(one.id);
      if (!li) {
        li = h("li", {class: "fi fi-me fi-you fi-pending", "data-id": "pending." + one.id}, h("i", {class: "dot"}),
          h("div", {class: "fb"}, h("div", {class: "me-box"}, h("div", {class: "me-tx me-clamp"}), h("div", {class: "sub me-pend"}, t("desk.live.pending.steer")))), FACES.personFace());
        li.querySelector(".me-tx").textContent = one.text;
        pending.set(one.id, li);
      }
      feed.append(li);  // last, in the order they were sent
    }
  }
  // 1.9.x, store on: a message the person sent from the reply box (`/api/send`) is a pending item in the store from the press, and is drawn here at once as a "You" line with a small line "Sending…"
  // (the same line as the steering one above). An ok answer (`LIVE.sent`) takes the small line away; the bubble goes in the same call that draws the real message, the first message of the person the
  // page had not seen when the bubble was made: never both, and never one that was not asked for. A failed answer leaves it red, with the server's reason, Retry (the same call again) and Remove.
  const sends = new Map(), sentOk = new Set();
  function paintSends(order) {
    const here = st.task ? st.task.split("/").pop() : "";
    const list = here && typeof STORE !== "undefined" && STORE.on() ? STORE.read().shadows.filter((item) => item.act === "send" && item.task === here) : [];
    const cids = new Set(list.map((item) => item.cid));
    for (const [cid, one] of sends) if (!cids.has(cid)) { one.li.remove(); sends.delete(cid); }
    const heard = [...st.full.values()].filter((item) => item.k === "me").map((item) => item.id), used = new Set();
    for (const item of list) {
      let one = sends.get(item.cid);
      if (!one) {
        const tx = h("div", {class: "me-tx me-clamp"}), line = h("div", {class: "sub me-pend"});
        tx.textContent = item.text;
        one = {li: h("li", {class: "fi fi-me fi-you fi-pending", "data-id": "sending." + item.cid}, h("i", {class: "dot"}), h("div", {class: "fb"}, h("div", {class: "me-box"}, tx, line)), FACES.personFace()), line, sig: "", known: new Set(heard)};
        sends.set(item.cid, one);
      }
      const failed = item.state === "failed", ok = sentOk.has(item.uid) && !failed;
      const came = ok ? heard.find((id) => !one.known.has(id) && !used.has(id)) : undefined;
      if (came !== undefined) { used.add(came); one.li.remove(); sends.delete(item.cid); sentOk.delete(item.uid); STORE.drop(item.cid); continue; }
      const sig = failed ? "f" + item.why : ok ? "o" : "s";
      if (one.sig !== sig) {
        one.sig = sig;
        one.line.className = "sub me-pend" + (failed ? " bad" : "");
        one.line.hidden = ok;
        if (failed) {
          const again = h("button", {type: "button", class: "act"}, t("desk.live.pending.retry")), drop = h("button", {type: "button", class: "act"}, t("desk.live.pending.remove"));
          again.addEventListener("click", () => { if (typeof REPLY !== "undefined" && REPLY.retry) REPLY.retry(item); });
          drop.addEventListener("click", () => STORE.drop(item.cid));
          const why = item.why ? (typeof INTENT !== "undefined" && INTENT.firstSentence ? INTENT.firstSentence(item.why) : String(item.why)) : "";  // the reason's first sentence: no command text on the board
          one.line.replaceChildren(item.unapplied ? t("waits.intent.notapplied", {why}) : t("desk.live.pending.failed") + (why ? t("board.colon") + why : ""), again, drop);  // a send the server did not apply (the state had changed) says so, not "Not sent"
        } else one.line.replaceChildren(t("desk.live.pending.sending"));
      }
      if (order || one.li.parentNode !== feed) feed.append(one.li);
    }
  }
  if (typeof STORE !== "undefined") STORE.watch(() => { if (STORE.on()) paintSends(false); });  // the bubble is drawn in the frame the store changes, not at the next second of Live
  // Takes an answer into the record. Returns the ids to draw again, or null when the answer cannot be used (a stub of an item the page does not hold: it asks again for everything).
  function absorb(data) {
    if (!data.bound) { forget(); st.turn = ""; return new Set(); }
    const turn = data.turn || "";
    if (turn !== st.turn) { forget(); st.turn = turn; }
    const answer = data.items || [];
    if (answer.some((item) => item.same && !st.full.has(item.id))) { st.have = -1; st.rev = ""; st.hurry = true; return null; }
    const mine = answer.filter((item) => item.k !== "me").map((item) => item.id);
    if (st.tail.length && mine.length && !mine.some((id) => st.tail.includes(id))) {  // a gap: the steps between were lost from the server's memory before the page saw them
      forget(); st.turn = turn;
      if (answer.some((item) => item.same)) { st.rev = ""; st.hurry = true; return null; }  // a stub of what was just dropped: ask for everything again
    }
    const changed = new Set();
    for (const item of answer) {
      if (item.k === "me") st.head = item.id;
      if (!item.same) { st.full.set(item.id, item); changed.add(item.id); }
    }
    st.tail = merge(st.tail, mine);
    if (st.older.length) st.older = st.older.filter((id) => !mine.includes(id));
    if (!st.seen) { st.seen = true; st.reach = data.before ? data.before.i || 0 : 0; }
    st.have = typeof data.n === "number" ? data.n : -1;
    return changed;
  }

  // --- what the answer says ---------------------------------------------------------------------------------------------
  // 1.9.9: the agent's face on the first of its words after someone else spoke (the person, the board, the super agent, a question); the words after it in the same run only keep the dot and the time
  // (`fi-cont`). The last words of a round that ended are marked as its final reply (`fi-final`). Steps, folded groups and thoughts between them do not break a run.
  function paintRuns(list, running) {
    let agent = false, last = null;
    for (const node of list.children) {
      if (!node.classList || !node.classList.contains("fi")) continue;
      if (node.classList.contains("fi-text")) {
        node.classList.toggle("fi-cont", agent);
        node.classList.remove("fi-final");
        agent = true;
        last = node;
      } else if (["fi-me", "fi-ask", "fi-err"].some((name) => node.classList.contains(name))) agent = false;
    }
    if (last && !running) last.classList.add("fi-final");
    for (const node of list.querySelectorAll(".fi-fin")) node.hidden = !node.closest(".fi-final");
  }

  function show(data, changed, all) {
    const ids = data && data.bound ? order() : [];
    const keep = new Set(ids);
    for (const [id, rec] of st.nodes) if (!keep.has(id)) { unwatch(rec); rec.el.remove(); st.nodes.delete(id); }
    const items = ids.map((id) => st.full.get(id));
    st.lastSaid = st.head && keep.has(st.head) ? st.head : "";
    st.marks = markGates(items);
    const nodes = [];
    for (const item of items) {
      let rec = st.nodes.get(item.id);
      if (!rec || rec.kind !== item.k) {
        if (rec) { unwatch(rec); rec.el.remove(); }
        rec = make(item, false, st.turn);
        st.nodes.set(item.id, rec);
        paint(rec, item);
      } else if (all || (changed && changed.has(item.id))) paint(rec, item);  // a stub is never drawn again
      nodes.push(rec);
      if (item.id === st.head) nodes.push(earlierLi);
    }
    if (!nodes.includes(earlierLi)) nodes.unshift(earlierLi);
    const running = Boolean(data && data.bound && (data.started || data.state === "busy"));
    if (st.arriveDue && !root.hidden && !document.hidden && data && data.bound && !data.loading && ids.length) arrive();
    const folded = st.filter && st.filter !== "all" ? filtered(nodes) : fold(nodes, running, st.groups);
    if (!st.filter || st.filter === "all") for (const node of st.hidPool || []) node.remove();
    for (const rec of nodes) if (rec && rec.el) rec.el.classList.toggle("lv-dim", Boolean(st.filter && st.filter !== "all" && THREAD.includes(rec.kind)));
    for (const node of [...feed.children]) if (node.classList.contains("fi-group") && !folded.includes(node)) node.remove();
    nodes.length = 0; nodes.push(...folded);
    const lineAt = sinceAt(nodes);
    if (lineAt >= 0) nodes.splice(lineAt, 0, sinceLi); else sinceLi.remove();
    let expected = feed.firstChild;
    for (const node of nodes) {
      if (node !== expected) feed.insertBefore(node, expected); else expected = expected.nextSibling;
    }
    groupSubs(feed.children);
    paintRuns(feed, running);
    paintPending(data);
    paintSends(true);
    earlierLi.hidden = !(data && data.bound && ids.length && st.reach > 0) || Boolean(st.filter && st.filter !== "all");
    paintSince();
    if (!findRow.hidden && fd.q && ids.length !== fd.size) refreshFind();
    if (st.since && st.since.jump && sinceLi.isConnected && !root.hidden) { st.since.jump = false; toSince(); }
    paintTools(data);
    paintCalm(data, items);
    paintLife(data);
    rcFollow(data);
    paintBar(data);
    queueWaits();
    seenSoon();
    if (feed.querySelector(".st-run[data-since]") || life.querySelector(".st-run[data-since]")) { Status.clock(); Status.tick(); }
  }

  // --- the reading view of a long reply (B11): the side panel of the subagents, with the reply drawn whole; the feed does not move -------------------------------------
  const READER = (function () {
    const title = h("b", {class: "sa-title"}, t("desk.live.read.title"));
    const close = h("button", {type: "button", class: "sa-close", "aria-label": t("desk.live.sa.close"), title: t("desk.live.sa.close")}, "×");
    const body = h("div", {class: "tx md rd-body"});
    const scroll = h("div", {class: "sa-scroll rd-scroll"}, body);
    const box = h("aside", {class: "sa-panel lv rd-panel", role: "dialog", "aria-modal": "false", "aria-label": t("desk.live.read.title"), hidden: ""}, h("div", {class: "sa-head"}, title, h("span", {class: "sa-what"}), close), scroll);
    let back = null;
    const shut = () => { if (box.hidden) return; box.hidden = true; document.body.classList.remove("sa-on"); if (back && back.isConnected) back.focus({preventScroll: true}); };
    close.addEventListener("click", shut);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape" && !box.hidden) shut(); });
    return {
      open(item, from) {
        if (!box.isConnected) document.body.append(box);
        body.replaceChildren(...[st.draw && item.blocks ? st.draw(item.blocks) : item.text, item.cut ? h("p", {class: "thk-cut"}, t("desk.live.cut")) : null].flat(Infinity).filter(Boolean));
        back = from || document.activeElement;
        box.hidden = false;
        document.body.classList.add("sa-on");
        scroll.scrollTop = 0;
        close.focus({preventScroll: true});
      },
      reset: shut,
    };
  })();

  // --- the steps between two things said, folded to one line (B7, prototype 5 pin 3) ---------------------------------------------------------------------------------------------
  // What the person and the agent say is the thread; the finished steps between two of them (tool calls, thoughts) are one line: how many, how many of each kind, the lines an edit added and
  // removed, how long. It opens to the steps themselves, all of them. Never folded: a call that failed, waits for the person, was held or refused by the gate, a subagent's row, and the
  // steps after the last thing said while the round runs. One step alone is not folded. A group is known by its first step: it stays open or closed across the polls.
  const GROUP_MIN = 2;
  const KEEP_OUT = ["is-fail", "is-wait", "is-held", "is-refused", "is-run"];
  const GROUP_ORDER = ["think", "read", "search", "edit", "create", "run", "web", "agent", "other"];
  const stepOf = (rec) => (rec && rec.el ? (rec.kind === "tool" ? rec.kind2 || "other" : ["me", "text", "err", "ask", "note"].includes(rec.kind) ? "" : "think") : "");
  const keptOut = (rec) => rec.kind === "tool" && (KEEP_OUT.some((name) => rec.el.classList.contains(name)) || Boolean(rec.item && (rec.item.sub || rec.item.ok)));  // B8: a call the person let go is a record of their decision
  function groupLine(group) {
    const counts = new Map();
    let add = 0, del = 0, first = Infinity, last = 0, took = 0;
    for (const rec of group.members) {
      const kind = stepOf(rec);
      counts.set(kind, (counts.get(kind) || 0) + 1);
      const item = rec.item || {};
      add += Number(item.add) || 0; del += Number(item.del) || 0;
      if (item.t0) first = Math.min(first, item.t0);
      const end = item.t1 || (item.t0 && typeof item.ms === "number" ? item.t0 + item.ms : 0);
      if (end) last = Math.max(last, end);
      if (!item.t0 && typeof item.ms === "number") took += item.ms;
    }
    const span = (last && first !== Infinity ? last - first : 0) + took;
    const kinds = GROUP_ORDER.filter((kind) => counts.has(kind)).map((kind) => {
      const word = kind === "think" ? t("desk.live.thought") : KIND_WORD[kind] ? t(KIND_WORD[kind]) : kind;
      return h("span", {class: "gp-k", title: word + " × " + counts.get(kind)}, svg(ICONS[kind] || ICONS.other, 13), String(counts.get(kind)));
    });
    return [h("span", {class: "tc-chev", "aria-hidden": "true"}, "›"), h("span", {class: "gp-n"}, t("desk.live.group.steps", {n: group.members.length})), ...kinds,
      add || del ? h("span", {class: "fx gp-pm"}, h("span", {class: "fx-add"}, "+" + add), h("span", {class: "fx-del"}, "−" + del)) : null,
      h("span", {class: "el"}, span ? seconds(span) : "")].filter(Boolean);
  }
  function groupLi(store, key) {
    let found = store.get(key);
    if (!found) {
      const line = h("button", {type: "button", class: "tc-line gp-line", "aria-expanded": "false"});
      const li = h("li", {class: "fi fi-group", "data-id": "~g:" + key}, h("i", {class: "dot"}), h("div", {class: "fb"}, line));
      found = {li, line, open: false, sig: "", members: []};
      line.addEventListener("click", () => {  // the line stays where the pointer is: the page moves by what changed above it, if anything
        const before = line.getBoundingClientRect().top;
        found.open = !found.open; paintGroup(found);
        const moved = line.getBoundingClientRect().top - before;
        if (Math.abs(moved) > 1) window.scrollBy(0, moved);
      });
      store.set(key, found);
    }
    return found;
  }
  function paintGroup(group) {
    group.line.setAttribute("aria-expanded", String(group.open));
    group.li.classList.toggle("is-open", group.open);
    for (const rec of group.members) rec.el.hidden = !group.open;
    const sig = group.members.map((rec) => { const item = rec.item || {}; return [item.id, item.st, item.kind, item.t0, item.t1, item.ms, item.add, item.del].join("|"); }).join("\u0001");
    if (sig !== group.sig) { group.sig = sig; group.line.replaceChildren(...groupLine(group)); group.line.setAttribute("aria-label", t("desk.live.group.steps", {n: group.members.length})); }
  }
  // `nodes`: records and plain nodes (the "earlier steps" control) in order; `store`: the groups of this list. The answer: the nodes in order, with a group's line before its steps.
  function fold(nodes, running, store) {
    let lastSaid = -1;
    nodes.forEach((node, at) => { if (node && node.el && ["me", "text", "err"].includes(node.kind)) lastSaid = at; });
    const out = [], used = new Set();
    let run = [];
    const close = () => {
      if (run.length >= GROUP_MIN) {
        const group = groupLi(store, run[0].item ? run[0].item.id : run[0].el.dataset.id);
        group.members = run;
        used.add(group);
        out.push(group.li, ...run.map((rec) => rec.el));
        paintGroup(group);
      } else for (const rec of run) { rec.el.hidden = false; out.push(rec.el); }
      run = [];
    };
    nodes.forEach((node, at) => {
      const rec = node && node.el ? node : null;
      if (rec && stepOf(rec) && !keptOut(rec) && !(running && at > lastSaid)) { run.push(rec); return; }
      close();
      if (rec) rec.el.hidden = false;
      out.push(rec ? rec.el : node);
    });
    close();
    for (const [key, group] of store) if (!used.has(group)) store.delete(key);
    return out;
  }

  // --- what waits, at the bottom (B10) -------------------------------------------------------------------------------------------
  // Counted: each line of the round that waits for the person (a call to allow, a question) and each other card of the task (a plan to approve, a requirement to confirm). The chat's own
  // waits share one card (it says "+N"), so a click goes to the cards, where the buttons are, and puts the focus on the first of them.
  // A call the gate holds has a card of its own below, which is the one counted; an approved call waits for the agent, not for the person.
  function waitsNow() {
    const lines = [...feed.querySelectorAll(":scope > li.fi-tool.is-wait, :scope > li.fi-ask.is-wait")].filter((node) => { const rec = st.nodes.get(node.dataset.id); return !(rec && rec.item && isHeld(rec.item)); });  // never folded, so never hidden
    const words = lines.map((node) => { const rec = st.nodes.get(node.dataset.id); const item = rec && rec.item ? rec.item : {}; return item.k === "ask" ? t("desk.live.ask.wait") + " · " + (item.text || "") : [item.word || item.name || "", item.target || ""].filter(Boolean).join(" "); });
    const chatCard = st.needs.some((node) => node.classList && node.classList.contains("wc"));
    const others = st.needs.filter((node) => !(node.classList && node.classList.contains("wc")));
    for (const node of others) {  // a card's own words: its head without how long it has waited
      const head = node.querySelector(".tk-need-h") || node;
      const title = [...head.childNodes].filter((one) => !(one.classList && one.classList.contains("tk-waited"))).map((one) => one.textContent).join(" ").replace(/\s+/g, " ").trim();
      words.push(title.slice(0, 80));
    }
    const count = Math.max(lines.length, chatCard ? 1 : 0) + others.length;
    return {count, words};
  }
  let waitFrame = 0;
  function placeWaits() {
    waitFrame = 0;
    if (root.hidden || !st.data || !st.data.bound) { waitBar.hidden = true; return; }
    const view = window.innerHeight;
    const {count, words} = waitsNow();
    const card = needLi.hidden ? null : needLi.getBoundingClientRect();
    const cardSeen = Boolean(card && card.top < view - 90 && card.bottom > 120);
    const end = life.getBoundingClientRect();
    const far = end.top > view + 160;  // the newest step is well below the window
    const showWaits = count > 0 && !cardSeen && Boolean(card);
    waitGo.hidden = !showWaits;
    latestBtn.hidden = !far;
    waitBar.hidden = !(showWaits || far);
    const total = feed.querySelectorAll(":scope > li.fi").length;
    if (!far || st.atEnd === undefined) st.atEnd = total;  // what the person had seen when they were at the end (or when the page began, far from it): what came after it is "new"
    const fresh = far ? Math.max(0, total - st.atEnd) : 0;
    latestN.hidden = !fresh;
    setText(latestN, fresh > 99 ? "99+" : String(fresh));
    const latestWords = t("desk.live.latest.tip") + (fresh ? " (" + t("desk.live.latest.new", {n: fresh}) + ")" : "");
    latestBtn.title = latestWords;
    latestBtn.setAttribute("aria-label", latestWords);
    if (showWaits) {
      const label = t("desk.live.waits", {n: count}), list = words.filter(Boolean).join("\n");
      waitGo.replaceChildren(svg(["M8 13V3", "M4 7l4-4 4 4"], 14), h("b", null, String(count)), h("span", {class: "wb-w"}, " " + t("desk.live.wb.waits")));
      waitGo.dataset.dir = card.top > view ? "down" : "up";
      if (card.top > view) waitGo.firstChild.style.transform = "rotate(180deg)";
      waitGo.title = label + (list ? "\n" + list : "");
      waitGo.setAttribute("aria-label", label);
    }
  }
  const queueWaits = () => { if (!waitFrame) waitFrame = requestAnimationFrame(placeWaits); };
  window.addEventListener("scroll", queueWaits, {passive: true});
  window.addEventListener("resize", queueWaits, {passive: true});
  waitGo.addEventListener("click", () => {
    if (needLi.hidden) return;
    needLi.scrollIntoView({block: "center", behavior: "smooth"});
    flash(needLi.querySelector("section.wc, section.tk-need") || needLi);
    const first = needLi.querySelector("button:not([disabled]), textarea");
    if (first) setTimeout(() => first.focus({preventScroll: true}), 350);
  });
  latestBtn.addEventListener("click", () => { life.scrollIntoView({block: "end", behavior: "smooth"}); });

  // --- the title of the round at the top (B9) ---------------------------------------------------------------------------------
  const RB_ICONS = {time: [["circle", {cx: 8, cy: 8, r: 6}], ["path", {d: "M8 4.8V8l2.2 1.4"}]], credits: [["ellipse", {cx: 8, cy: 4.6, rx: 5, ry: 2}], ["path", {d: "M3 4.6v6.8c0 1.1 2.2 2 5 2s5-.9 5-2V4.6M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"}]],
    tools: [["path", {d: "M9.8 2.4a3.3 3.3 0 0 0-3.9 4.3L2.4 10.2a1.3 1.3 0 0 0 1.8 1.8l3.5-3.5a3.3 3.3 0 0 0 4.3-3.9l-2 2-1.6-.4-.4-1.6z"}]]};
  const firstSentence = (text) => { const one = String(text || "").replace(/\s+/g, " ").trim(); const end = one.search(/[.!?。！？](\s|$)/); return (end > 0 && end < 160 ? one.slice(0, end + 1) : one.slice(0, 160)) + (one.length > 160 && (end < 0 || end >= 160) ? "…" : ""); };
  let barSig = "";
  function paintBar(data) {
    const me = st.head ? st.full.get(st.head) : null;
    const facts = data && data.round ? data.round : null;
    const state = data && data.bound ? stateNow() : null, work = state ? stateInfo(state, true) : null;
    const runningSince = work ? (work.working && !isNaN(work.since) ? work.since + st.skew : NaN) : data && data.started ? Date.parse(data.started) : NaN;  // 1.9.2 (U8): the round runs on the one work clock, never on the turn that began last
    const took = rc.data && typeof rc.data.ms === "number" ? rc.data.ms : null;
    const sig = JSON.stringify([me && me.text, facts, runningSince, took, st.filter]);
    if (sig !== barSig) {
      barSig = sig;
      setText(barText, me ? firstSentence(["super", "agent"].includes(me.source) ? MDLITE.plain(me.text) : me.text) : "");
      const parts = [];
      if (!isNaN(runningSince)) { const clockNode = h("b", null, h("span", {class: "st-time"})); parts.push(h("span", {class: "rb-st", title: t("desk.rounds.time.now")}, lineSvg(RB_ICONS.time), clockNode)); running(clockNode, runningSince); }
      else if (took !== null) parts.push(h("span", {class: "rb-st", title: t("desk.live.receipt.time", {time: clock(took / 1000)})}, lineSvg(RB_ICONS.time), h("b", null, clock(took / 1000))));
      if (facts) {
        parts.push(h("span", {class: "rb-st", title: typeof facts.credits === "number" ? t("desk.live.receipt.credits", {n: rcCredits(facts.credits)}) : t("desk.live.receipt.credits.none")}, lineSvg(RB_ICONS.credits), h("b", null, typeof facts.credits === "number" ? rcCredits(facts.credits) : "-")));
        if (facts.cost) parts.push(h("span", {class: "rb-st", title: CLIWAY.costTip(facts.cost)}, lineSvg(RC_ICONS.usd), h("b", null, CLIWAY.usd(facts.cost.usd))));
        parts.push(h("span", {class: "rb-st", title: t("desk.live.receipt.calls", {n: facts.calls || 0})}, lineSvg(RB_ICONS.tools), h("b", null, String(facts.calls || 0))));
      }
      if (st.filter && st.filter !== "all") parts.push(h("span", {class: "rb-filter"}, t(FILTER_WORD[st.filter] || FILTER_WORD.all)));  // B19: the page shows only some steps: said where the person looks
      barStats.replaceChildren(...parts);
      if (!isNaN(runningSince)) { Status.clock(); Status.tick(); }
    }
    placeBar();
  }
  function barTop() {  // under the page's own sticky header and tabs
    let top = 0;
    for (const node of document.querySelectorAll(".tk-head, .tk-tabs")) { const style = getComputedStyle(node); if (style.position === "sticky" && node.offsetParent !== null) top = Math.max(top, node.getBoundingClientRect().bottom); }
    return Math.max(0, Math.round(top));
  }
  function placeBar() {
    const me = st.head ? st.nodes.get(st.head) : null;
    const show = Boolean(!root.hidden && st.data && st.data.bound && me && me.el.isConnected && barText.textContent);
    if (!show) { bar.hidden = true; if (toolsWrap.classList.contains("is-finding")) toolsWrap.style.top = barTop() + "px"; return; }
    const top = barTop();
    barWrap.style.top = top + "px";
    const past = me.el.getBoundingClientRect().bottom < top + 8;
    const feedEnd = feed.getBoundingClientRect().bottom > top + 60;
    bar.hidden = !(past && feedEnd);
    if (toolsWrap.classList.contains("is-finding")) toolsWrap.style.top = (top + (bar.hidden ? 0 : bar.offsetHeight + 10)) + "px";  // B20: the search row stays in sight, under the title of the round
  }
  let barFrame = 0;
  window.addEventListener("scroll", () => { if (!barFrame) barFrame = requestAnimationFrame(() => { barFrame = 0; placeBar(); }); }, {passive: true});
  window.addEventListener("resize", () => placeBar(), {passive: true});
  bar.addEventListener("click", () => { const me = st.head ? st.nodes.get(st.head) : null; if (me) window.scrollBy({top: me.el.getBoundingClientRect().top - barTop() - 8, behavior: "smooth"}); });

  // --- the receipt of a round that ended (B6): what it took and what it changed, as icons with numbers; each file opens to its diff ------------------------------------------------
  // The server counts the calls and the files the edit calls changed (`/api/live {receipt: turn}`); the gate's holds and refusals are the rows of its record (`st.gates`) inside the round's time.
  // A number nobody knows is "-", with a tip that says why: never left out.
  const RC_ICONS = {
    time: [["circle", {cx: 8, cy: 8, r: 6}], ["path", {d: "M8 4.8V8l2.2 1.4"}]],  // clock
    credits: [["ellipse", {cx: 8, cy: 4.6, rx: 5, ry: 2}], ["path", {d: "M3 4.6v6.8c0 1.1 2.2 2 5 2s5-.9 5-2V4.6M3 8c0 1.1 2.2 2 5 2s5-.9 5-2"}]],  // coins
    tools: [["path", {d: "M9.8 2.4a3.3 3.3 0 0 0-3.9 4.3L2.4 10.2a1.3 1.3 0 0 0 1.8 1.8l3.5-3.5a3.3 3.3 0 0 0 4.3-3.9l-2 2-1.6-.4-.4-1.6z"}]],  // wrench
    ctx: [["path", {d: "M2.5 11a5.5 5.5 0 1 1 11 0"}], ["path", {d: "M8 11l2.6-3.4"}]],  // a gauge
    files: [["path", {d: "M10 2H5.3A1.3 1.3 0 0 0 4 3.3v7.4A1.3 1.3 0 0 0 5.3 12h6.4a1.3 1.3 0 0 0 1.3-1.3V5z"}], ["path", {d: "M10 2v3h3M2 5v8.7A1.3 1.3 0 0 0 3.3 15H10"}]],  // two sheets
    gate: [["path", {d: "M8 1.8l5.3 2v4.1c0 3-2.3 5.4-5.3 6.3-3-.9-5.3-3.3-5.3-6.3V3.8z"}], ["path", {d: "M6.6 6v4M9.4 6v4"}]],  // a shield, paused
    usd: [["circle", {cx: 8, cy: 8, r: 5.6}], ["path", {d: "M9.7 6.2c-.3-.6-1-.9-1.7-.9-1 0-1.7.5-1.7 1.2 0 1.6 3.4.8 3.4 2.5 0 .7-.7 1.2-1.7 1.2-.8 0-1.5-.3-1.8-.9M8 4.4v1M8 10.2v1"}]],  // a coin (1.10: the estimate on the API key)
  };
  const rcLi = h("li", {class: "rcpt", hidden: "", "aria-label": t("desk.live.receipt.title")});
  const rc = {turn: "", data: null, busy: false, failedAt: 0, tries: 0, sig: ""};  // tries: questions that found nothing (3 at most, 5 s apart)
  const rcTip = (node, key, tip) => { node._tip = () => tip; node.setAttribute("data-tip", "rc-" + key); node.setAttribute("tabindex", "0"); node.setAttribute("aria-label", tip); return node; };
  const rcStat = (kind, value, tip, cls) => rcTip(h("span", {class: "rc-st" + (cls ? " " + cls : "")}, lineSvg(RC_ICONS[kind]), h("b", null, value)), kind, tip);
  const rcCredits = (value) => (value < 1 ? value.toFixed(2) : amount(value));
  const rcPercent = (value) => (typeof value === "number" ? (value >= 10 ? Math.round(value) : value.toFixed(1).replace(/\.0$/, "")) + "%" : "?");
  function rcGates(data) {  // the gate's record inside the round: from its start to its end, and a few seconds after (the hook writes after the call)
    const start = Date.parse(data.at || ""), length = typeof data.ms === "number" ? data.ms : NaN;
    if (isNaN(start) || isNaN(length)) return null;
    const rows = st.gates.filter((row) => row.ms && row.ms >= start - 2000 && row.ms <= start + length + 5000);
    return {held: rows.filter((row) => row.how === "held").length, refused: rows.filter((row) => row.how !== "held").length};
  }
  function rcFile(file) {
    const row = h("button", {type: "button", class: "rc-row", "aria-expanded": "false"}, h("span", {class: "rc-chev", "aria-hidden": "true"}, "›"), h("code", {title: file.path}, file.path),
      file.new ? h("span", {class: "rc-new"}, t("desk.live.receipt.new")) : null, h("span", {class: "add"}, "+" + file.add), h("span", {class: "del"}, "−" + file.del));
    const body = h("div", {class: "rc-diff", hidden: ""});
    let loaded = false;
    row.addEventListener("click", () => {
      const open = body.hidden;
      body.hidden = !open;
      row.setAttribute("aria-expanded", String(open));
      if (!open || loaded) return;
      loaded = true;
      body.replaceChildren(h("p", {class: "sub"}, spinner()));
      const task = st.task, turn = rc.turn;
      Promise.all((file.calls || []).map((id) => SERVE.post("/api/live", {task, call: {turn, id}}).then((answer) => (answer && answer.call) || {}, () => ({}))))
        .then((details) => {
          if (task !== st.task || turn !== rc.turn) return;
          const files = [];
          let cut = false;
          for (const d of details) for (const part of Array.isArray(d.parts) ? d.parts : []) {
            if (!part || part.k !== "diff") continue;
            cut = cut || Boolean(part.cut);
            for (const one of Array.isArray(part.files) ? part.files : []) if (one && one.path === file.path) files.push(one);
          }
          const nodes = files.length ? diffNodes({files, cut}) : [];
          body.replaceChildren(...(nodes.length ? nodes : [h("p", {class: "sub tc-note"}, t("desk.live.receipt.nodiff"))]));
        });
    });
    return [row, body];
  }
  function rcPaint() {
    const data = rc.data;
    const gates = data ? rcGates(data) : null;
    const sig = JSON.stringify([data, gates]);
    if (sig === rc.sig) return;
    rc.sig = sig;
    if (!data) { rcLi.hidden = true; rcLi.replaceChildren(); return; }
    const seconds = typeof data.ms === "number" ? data.ms / 1000 : null;
    const ctx = data.ctx;
    const files = Array.isArray(data.files) ? data.files : [];
    const changed = files.length + (data.more || 0);
    const stops = gates ? gates.held + gates.refused : null;
    const line = h("div", {class: "rc1"},
      h("span", {class: "rc-n"}, t("desk.live.receipt.title")),
      rcStat("time", seconds === null ? "-" : clock(seconds), seconds === null ? t("desk.live.receipt.time.none") : t("desk.live.receipt.time", {time: clock(seconds)})),
      rcStat("credits", typeof data.credits === "number" ? rcCredits(data.credits) : "-", typeof data.credits === "number" ? t("desk.live.receipt.credits", {n: rcCredits(data.credits)}) : t("desk.live.receipt.credits.none")),
      data.cost ? rcStat("usd", CLIWAY.usd(data.cost.usd), CLIWAY.costTip(data.cost)) : null,  // 1.10, the CLI way: only a turn with calls on the API key has one
      rcStat("tools", String(data.calls || 0), t("desk.live.receipt.calls", {n: data.calls || 0})),
      rcStat("ctx", ctx ? rcPercent(ctx.from) + " → " + rcPercent(ctx.to) : "-", ctx ? t("desk.live.receipt.ctx", {from: rcPercent(ctx.from), to: rcPercent(ctx.to)}) : t("desk.live.receipt.ctx.none")),
      h("span", {class: "rc-sp"}),
      rcStat("files", String(changed), t("desk.live.receipt.files", {n: changed, add: data.add || 0, del: data.del || 0})),
      h("span", {class: "rc-pm"}, h("span", {class: "add"}, "+" + (data.add || 0)), h("span", {class: "del"}, "−" + (data.del || 0))),
      rcStat("gate", stops === null ? "-" : String(stops), stops === null ? t("desk.live.receipt.gate.none") : t("desk.live.receipt.gate", {held: gates.held, refused: gates.refused}), stops ? "hold" : ""));
    const list = files.length ? h("div", {class: "rc-f"}, ...files.flatMap(rcFile), data.more ? h("p", {class: "sub rc-more"}, t("desk.live.receipt.more", {n: data.more})) : null) : null;
    rcLi.replaceChildren(h("div", {class: "rc-card"}, line, list));
    rcLi.hidden = false;
  }
  function rcFollow(data) {  // after each drawing: a round that ended gets its receipt once; a new round takes it away
    if (rc.turn !== st.turn) { rc.turn = st.turn; rc.data = null; rc.failedAt = 0; rc.tries = 0; rcPaint(); }
    const ended = Boolean(data && data.bound && !data.loading && st.turn && !data.started && data.state !== "busy" && st.nodes.size);
    if (!ended) { rcLi.hidden = true; return; }
    const after = needLi.parentNode === feed ? needLi : null;  // the receipt closes the round: right after its last step, above a card of what waits for you
    if (rcLi.nextSibling !== after || rcLi.parentNode !== feed) feed.insertBefore(rcLi, after);
    if (rc.data || rc.busy || rc.tries >= 3 || Date.now() - rc.failedAt < 5000) { rcPaint(); return; }
    rc.busy = true;
    const task = st.task, turn = st.turn;
    SERVE.post("/api/live", {task, receipt: turn}).then((answer) => {
      rc.busy = false;
      if (task !== st.task || turn !== st.turn) return;
      const found = answer && answer.receipt && typeof answer.receipt === "object" && answer.receipt.turn === turn ? answer.receipt : null;
      rc.turn = turn; rc.data = found;
      if (!found) again();
      rcPaint();
      paintBar(st.data);
    }, () => { rc.busy = false; again(); });
    function again() { rc.failedAt = Date.now(); rc.tries += 1; if (rc.tries < 3) inFront(() => { if (turn === st.turn) rcFollow(st.data); }, 5200); }
  }

  // "Earlier steps of this round": up to 60 older steps of the turn, read from the file, go in after the person's message; the place of the reader stays.
  function loadOlder() {
    if (st.loadingOlder || !st.turn || st.reach <= 0) return;
    const task = st.task, turn = st.turn, at = st.reach, epoch = st.epoch;
    st.loadingOlder = true;
    earlier.disabled = true;
    earlierBad.hidden = true;
    SERVE.post("/api/live", {task, before: {turn, i: at}}).then((answer) => {
      if (epoch !== st.epoch || task !== st.task) return;  // another turn or task was opened meanwhile
      const found = (answer && answer.older) || {items: [], before: null};
      const fresh = (found.items || []).filter((item) => item.k !== "me" && !st.full.has(item.id));
      for (const item of fresh) st.full.set(item.id, item);
      st.older = [...new Set([...fresh.map((item) => item.id), ...st.older])];
      st.reach = found.before ? found.before.i || 0 : 0;
      st.loadingOlder = false;
      earlier.disabled = false;
      const keep = new Set(order());
      view(() => show(st.data, null, true), (node) => node !== earlierLi && keep.has(node.dataset.id));
    }, (error) => {
      if (epoch !== st.epoch) return;
      st.loadingOlder = false;
      earlier.disabled = false;
      earlierBad.textContent = (error && error.message) || String(error);
      earlierBad.hidden = false;
    });
  }
  earlier.addEventListener("click", loadOlder);

  // 1.9.2 (U8): the task's one state, the same the list and the head draw: the store's row (the hub's, in the same frame the list gets it) or the live answer's `row`, whichever is newer (STATEV keeps the highest `state_v`).
  // Null while neither is here (an older board, a saved page): the line then says what the chat says, as before.
  function stateNow() {
    const name = st.task ? st.task.split("/").pop() : "";
    const stored = typeof STORE !== "undefined" && STORE.on() && name ? STORE.get(name) : null;
    const rows = [stored && !stored.pending && stored.state_why !== undefined ? stored : null, st.row].filter(Boolean);
    if (!rows.length) return null;
    const taken = rows.map((row) => STATEV.take(row, name));
    return taken[taken.length - 1];
  }
  const rowOfAnswer = (task, one) => ({name: task, state: one.state, state_why: one.why, state_v: one.v, working_since: one.since, promoted_wait: one.promoted || "", watch: one.watch});
  function paintLife(data) {
    const bound = Boolean(data && data.bound);
    const row = bound ? stateNow() : null, info = row ? stateInfo(row, true) : null;
    life.hidden = !bound;
    let asked, waits, state, when, doing, label, kind;
    if (info) {  // the row's own state: Working (its first second included), Waits, Error, Paused, Quiet, No session
      asked = info.state === "waiting" && st.answer;
      kind = info.working ? "run" : info.state === "waiting" ? "paused" : info.state === "error" ? "err" : "calm";
      label = info.promoted ? info.long : info.word;
      when = info.working && !isNaN(info.since) ? info.since + st.skew : NaN;  // the one clock: `working_since`, not the turn that began last (running() takes the server's clock to this page's)
      doing = info.working ? (info.starting ? t("waits.starting") : data.activity || doingNow()) : info.state === "waiting" && !info.promoted ? whyWord(info.why, info.promoted, st.halt && st.halt.stopping ? "stopping" : "") : "";
      root.classList.toggle("is-busy", info.working && !st.answer);
      lifeMark.hidden = !info.stuck;
      lifeLabel.title = info.stuck ? stuckTip(info) : "";
    } else {
      state = bound ? (st.starting ? "starting" : data.state) : "";
      root.classList.toggle("is-busy", state === "busy" && !st.answer);  // the robot of the footer works only when the agent does
      asked = state === "busy" && st.answer;  // busy in the chat, but the agent waits for the person's answer on a held call: not "Working"
      waits = asked || state === "input" || (state === "idle" && st.needs.length > 0);  // the chat is idle, the task is not: a card above says what it waits for
      kind = state === "starting" ? "paused" : state === "error" ? "err" : state === "busy" && !asked ? "run" : waits ? "paused" : "calm";
      when = state === "busy" && !asked && data.started ? Date.parse(data.started) : NaN;
      label = asked ? t("desk.live.approval") : state === "starting" ? t("waits.starting") : state === "busy" ? stateWord("working") : waits ? stateWord("waiting") : state === "error" ? stateWord("error") : stateWord("quiet");
      doing = state === "busy" && !asked ? (data.activity || doingNow()) : "";
      lifeMark.hidden = true;
      lifeLabel.title = "";
    }
    setClass(life, "lv-life " + kind);
    setText(lifeLabel, label);
    lifeSep.hidden = lifeRun.hidden = isNaN(when);
    if (!isNaN(when)) running(lifeRun, when); else stopped(lifeRun);
    // B15: while it works, what it does now: the host's own words when it gives some (loading plugins, settings), else the step that runs, else that it waits for the model
    lifeDoing.hidden = !doing;
    setText(lifeDoing, doing ? "\u00b7 " + doing : "");
    paintBack(bound && Array.isArray(data.background) ? data.background : [], bound ? JOBS.list(jobRow()) : [], kind === "calm" && !doing);
  }
  // B16: what runs on after the turn, in one place: the shells and subagents of the chat, and the jobs on a server that the board watches for it (`harness job watch`). One: its name and how long it has run; several:
  // how many. The colour is the most urgent one's. It opens to the list; a name opens the job's details.
  const jobRow = () => { const name = st.task ? st.task.split("/").pop() : ""; return (typeof STORE !== "undefined" && STORE.on() && name ? STORE.get(name) : null) || st.row; };  // before the store has the row: the Live answer's
  let openJob = "", backSig = "";
  const lookedAt = (stamp) => timeWords(new Date(stamp * 1000).toISOString());
  const jobTable = (pairs) => h("table", null, pairs.filter((pair) => pair[1]).map(([key, value]) => h("tr", null, h("td", null, t("desk.live.job." + key)), h("td", null, value))));
  const far = (stamp) => shortClock(Math.max(0, stamp - JOBS.now()));
  const placeOf = (job) => [job.system, String(job.env || "").toUpperCase()].filter(Boolean).join(" \u00b7 ");
  const agentWord = (job) => job.told === "unsure" ? t("desk.live.job.agent.unsure") : ["message", "stop", "prompt", "wait"].includes(job.told) ? t("desk.live.job.agent.told") : t("desk.live.job.agent.soon");
  function jobCard(job) {
    const is = job.state === "watching", lost = job.state === "timeout" || job.state === "blind";
    return jobTable([["system", placeOf(job)], ["why", lost ? h("span", {class: "hotw"}, job.why) : ""],
      ["last", job.last_at ? [t("desk.live.job.ago", {time: shortClock(JOBS.now() - job.last_at)}), !lost && job.last && job.last !== "-" ? [" \u00b7 ", h("code", null, job.last)] : null] : ""],
      ["next", is && job.next_at ? t("desk.live.job.in", {time: far(job.next_at)}) : ""], ["guess", is && job.expect ? t("desk.live.job.about", {time: shortClock(job.expect)}) : ""],
      ["giveup", is ? t("desk.live.job.in", {time: far(job.created + job.give_up)}) : ""], ["then", job.then], ["job", lost ? t("desk.live.job.mayrun") : ""], ["agent", is ? t("desk.live.job.agent.wakes") : job.state === "stopped" ? "" : agentWord(job)]]);
  }
  const jobOpen = (job) => h("div", {class: "wj-o"}, jobTable([["system", placeOf(job)], ["last", job.last_at ? [lookedAt(job.last_at), job.last && job.last !== "-" ? [" \u00b7 ", h("code", null, job.last)] : null] : ""],
    ["then", job.then], ["looks", String(job.looks || 0) + (job.errors ? " \u00b7 " + job.errors + " \u2717" : "")], ["read", h("code", null, job.probe)],
    ["words", ["\u2713 ", h("code", null, job.done), job.fail ? [" \u00b7 \u2717 ", h("code", null, job.fail)] : null]], ["output", job.looks ? h("code", null, job.out) : ""]]));
  function backButton(icon, tip, act) {  // the one button of a line: it says what went wrong beside itself
    const said = h("span", {class: "bad lt-bsaid"});
    const button = h("button", {type: "button", class: "wj-b", title: tip, "aria-label": tip}, uiIcon(icon, 13));
    button.addEventListener("click", () => { button.disabled = true; act().then(() => { setText(said, ""); kick(); }, (error) => { button.disabled = false; setText(said, (error && error.message) || String(error)); }); });
    return [button, said];
  }
  const jobDo = (job, act) => () => ACTIONS.call("/api/jobwatch", {task: st.task.split("/").pop(), id: job.id, do: act}, {act: "jobwatch", key: job.id});
  function jobLine(job) {
    const kind = JOBS.kind(job);
    const name = h("button", {type: "button", class: "wj-n", "data-tip": "job", "aria-expanded": String(openJob === job.id)}, job.label);
    name._tip = () => jobCard(job);
    name.addEventListener("click", () => { openJob = openJob === job.id ? "" : job.id; paintLife(st.data); });
    const button = kind === "run" ? backButton("eye-off", t("desk.live.job.stop"), jobDo(job, "stop")) : kind === "lost" || kind === "off" ? backButton("again", t("desk.live.job.again"), jobDo(job, "again")) : kind === "unsure" ? backButton("bell", t("desk.live.job.tell"), jobDo(job, "tell")) : null;
    return h("li", {class: "wj j-" + kind, "data-id": job.id}, h("span", {class: "wj-i"}, uiIcon(JOBS.icon(job), 14)), name, kind === "run" ? null : h("span", {class: "wj-w"}, t("desk.live.job." + kind)), JOBS.time(job), button || h("span", {class: "wj-b none"}), openJob === job.id ? jobOpen(job) : null);
  }
  function workLine(work) {
    const shell = work.kind === "shell";
    return h("li", {class: "wj", "data-id": work.id || ""}, h("span", {class: "wj-i"}, uiIcon(shell ? "run" : "agent", 14)), h("span", {class: shell ? "lt-bcmd" : "lt-bname", title: shell ? work.command || work.label || "" : null}, shell ? "$ " + (work.command || work.label || "") : (work.label || work.kind || "")),
      shell ? backButton("square", t("desk.live.background.stop"), () => ACTIONS.call("/api/bgstop", {task: st.task.split("/").pop(), id: work.id}, {act: "bgstop", key: work.id})) : null);
  }
  function paintBack(back, jobs, calm) {
    const live = jobs.filter((job) => !["done", "off"].includes(JOBS.kind(job))), n = live.length + back.length, first = live[0];
    const lone = n === 1 ? (first ? [h("span", {class: "lt-bn"}, first.label), JOBS.time(first)] : h("span", {class: "lt-bn"}, back[0].kind === "shell" ? "$ " + (back[0].command || back[0].label || "") : (back[0].label || back[0].kind || ""))) : null;
    if (calm && live.some((job) => job.state === "watching")) { lifeDoing.hidden = false; setText(lifeDoing, "\u00b7 " + t("desk.live.job.waits")); }
    lifeBack.hidden = !(n || jobs.length);
    if (lifeBack.hidden) { backList.hidden = true; lifeBack.setAttribute("aria-expanded", "false"); }
    const sig = JSON.stringify([back, jobs, openJob]);
    if (backSig === sig) return;
    backSig = sig;
    setClass(lifeBack, "lt-back " + (first ? "j-" + JOBS.kind(first) : n ? "" : "j-ended"));
    lifeBack.replaceChildren(uiIcon(first ? JOBS.icon(first) : back.length ? (back[0].kind === "shell" ? "run" : "agent") : JOBS.icon(jobs[0] || {}), 13), ...(lone ? [lone].flat() : [h("span", null, n ? t("desk.live.background", {n}) : t("desk.live.job.ended", {n: jobs.length}))]));
    // drawn again after a look of the board: the card the person reads and the button the keyboard is on stay
    const idOf = (node) => { const line = node && node.closest("li"); return line ? line.dataset.id : ""; };
    const read = idOf(backList.querySelector("[aria-describedby=hover-card]")), at = backList.contains(document.activeElement) ? [idOf(document.activeElement), document.activeElement.classList[0]] : null;
    backList.replaceChildren(...live.map(jobLine), ...back.map(workLine), ...jobs.filter((job) => !live.includes(job)).map(jobLine));
    const lineOf = (id) => Array.from(backList.children).find((line) => line.dataset.id === id);
    const name = read && lineOf(read) ? lineOf(read).querySelector(".wj-n") : null, node = at && lineOf(at[0]) ? lineOf(at[0]).querySelector("." + at[1]) : null;
    if (node) HOVER.quietly(() => node.focus({preventScroll: true}));
    if (name) HOVER.open(name);
  }
  function doingNow() {  // the newest item of the round that runs: a call (its word and target), a thought; nothing running: the model has the turn
    const items = order().map((id) => st.full.get(id)).filter(Boolean);
    const last = items[items.length - 1];
    if (last && last.k === "tool" && (last.st === "run")) return t("desk.live.doing.run", {what: [wordOf(last), last.target || ""].filter(Boolean).join(" ").slice(0, 80)});
    if (last && last.k === "think" && last.run) return t("desk.live.doing.think");
    if (last && last.k === "text" && last.live) return t("desk.live.doing.write");
    return t("desk.live.doing.model");
  }

  // The calm states: no chat, a chat that has not said anything, a link that dropped. One line says what and why.
  function paintCalm(data, items) {
    let title = "", why = "";
    if (!data) { title = t("desk.live.reading"); }
    else if (!data.bound) {
      title = LINK_DOWN.includes(data.why) ? t("desk.live.down") : t("desk.live.none");
      why = t("board.vs.why." + (data.why || "no-chat"));
    } else if (data.loading) title = t("desk.live.reading");
    else if (data.resting && !items.length) { title = t("desk.live.resting"); why = t("desk.live.resting.why"); }  // 1.9.8: a chat let go after a while with no use, and no copy kept since the board started
    else if (!items.length) { title = t("desk.live.quiet"); why = t("desk.live.quiet.why"); }
    calm.hidden = !title;
    if (!title) { calm.replaceChildren(); calm.dataset.sig = ""; return; }
    const fresh = Boolean(data && !data.bound && st.task && st.off === "" && !st.starting && ["", "no-chat", "no-session"].includes(data.why || ""));  // no chat yet: Go on in a new chat (1.9.13: not while the board makes one: its steps show above)
    const sig = title + "|" + why + "|" + fresh;
    if (calm.dataset.sig === sig) return;
    calm.dataset.sig = sig;
    const open = fresh ? h("button", {type: "button", class: "act hot live big"}, t("board.go.new")) : null;
    if (open) open.addEventListener("click", () => chatGoOn(st.task.split("/").pop()));
    const plainWhy = Boolean(data && !data.bound && ["", "no-chat"].includes(data.why || ""));  // 1.9.5 (U-h): "No chat is linked to this task yet..." under "No chat is linked to this task" says it twice: the rest is the hover of the heading
    calm.replaceChildren(...[robot(), h("h3", {title: plainWhy ? why : null}, title), why && !plainWhy ? h("p", null, why) : null, open].filter(Boolean));
  }

  function onData(data) {
    if (!data) return;
    if (typeof data.now === "number") st.skew = data.now - Date.now();
    st.okAt = Date.now();
    if (data.same) { st.fails = 0; if (!STALE.age()) stale.hidden = true; return; }
    const changed = absorb(data);
    if (changed === null) return;  // a stub of an item the page does not have: the next question is for everything, at once
    st.rev = data.rev || "";
    st.data = data;
    if (data.row && typeof data.row === "object" && st.task) st.row = rowOfAnswer(st.task.split("/").pop(), data.row);  // 1.9.2 (U8): the answer carries the task's state as the board's rows say it
    if (!STALE.age()) stale.hidden = true;
    const keep = new Set(order());
    const same = !changed.size && st.nodes.size === keep.size && [...keep].every((id) => st.nodes.has(id));
    if (same) show(data, changed); else view(() => show(data, changed), (node) => node !== earlierLi && keep.has(node.dataset.id));
    for (const call of st.listeners) { try { call(data); } catch (error) { /* a listener must not stop the stream */ } }
  }

  // --- the poll: once a second while something wants it and the page is seen; never two at a time ---------------------
  const wanted = () => st.wants.size > 0 && Boolean(st.task) && !st.off;
  // 1.9.x: with the store on, the stream carries this task's Live state (topic `live:<name>`, boardtopics.py) while the tab is wanted and seen; the question below is then the fallback and runs only
  // while the stream does not carry it (down, or the first line of the topic has not come).
  const topicOf = () => (st.task ? "live:" + st.task.split("/").pop() : "");
  const streamed = () => typeof STORE !== "undefined" && st.task !== "" && STORE.sideOk(topicOf());
  function syncWant() {
    if (typeof STORE === "undefined" || !STORE.on()) return;
    const next = wanted() && !document.hidden && !unseen() ? topicOf() : "";
    if (st.sub === next) return;
    if (st.sub) STORE.want(st.sub, false);
    st.sub = next;
    if (next) STORE.want(next, true);
  }
  function loop() {
    st.timer = 0;
    syncWant();
    if (wanted() && !document.hidden && !st.busy && !unseen() && streamed()) { st.timer = setTimeout(loop, EVERY); return; }  // the stream brings it; this timer only looks again whether it still does
    if (!wanted() || document.hidden || st.busy || unseen()) return;  // unseen (common.js): a frame of the workbench that is not shown; the workbench wakes it when it shows
    st.busy = true;
    const task = st.task;
    SERVE.post("/api/live", {task, rev: st.rev, have: st.have}).then((answer) => {
      if (task !== st.task) return;  // another task was opened meanwhile
      st.fails = 0;
      try { onData(answer.live); } catch (error) { console.error("live:", error); throw error; }  // a fault of the drawing is said, not taken for a lost answer
    }, (error) => { if (error && error.offline) st.fails += 1; if (st.fails >= 2) showStale(); }).then(() => {  // 1.9.2 (F7): only a request that got no answer counts, not a refusal or a slow answer
      st.busy = false;
      const hurry = st.hurry; st.hurry = false;
      if (wanted() && !document.hidden && !st.timer) st.timer = setTimeout(loop, hurry ? 0 : st.fails ? SLOW : EVERY);
    });
  }
  STALE.watch((on) => { if (on) { if (wanted()) showStale(); } else if (st.fails < 2) stale.hidden = true; });  // the live link is down (or back): the mark follows
  function kick() { syncWant(); if (wanted() && !document.hidden && !st.timer && !st.busy) st.timer = setTimeout(loop, 0); }
  document.addEventListener("visibilitychange", () => { syncWant(); if (document.hidden) { clearTimeout(st.timer); st.timer = 0; } else { st.arriveDue = true; kick(); } });
  if (typeof STORE !== "undefined") {
    STORE.onSide((topic, answer) => {
      if (!st.task || topic !== topicOf() || !wanted() || !answer || typeof answer !== "object") return;
      st.fails = 0;
      try { onData(answer); } catch (error) { console.error("live:", error); }
    });
  }
  // 1.9.x: with the store on, a change of this task's row asks the Live state at once, not at the next second. A question in flight asks again right after it.
  if (typeof STORE !== "undefined") {
    STORE.watch(() => {
      if (!STORE.on() || !st.task) return;
      const name = st.task.split("/").pop(), row = STORE.get(name);
      const jobs = row && row.watch ? JSON.stringify(row.watch) : "";
      if (jobs !== (st.jobs || "")) { st.jobs = jobs; if (st.data) paintLife(st.data); }  // a watched job was looked at, ended, or the person pressed its button
      if (st.storeName !== name) { st.storeName = name; st.storeV = row ? row.v : undefined; st.storeSV = row ? row.state_v : undefined; return; }
      if (row && !row.pending && row.state_v !== st.storeSV) { st.storeSV = row.state_v; if (st.data) { paintLife(st.data); paintBar(st.data); } }  // 1.9.2 (U8): the line and the bar follow the row in the frame the list does
      if (!row || row.pending || row.v === st.storeV) return;
      st.storeV = row.v;
      if (!wanted() || document.hidden || unseen()) return;
      if (st.busy) { st.hurry = true; return; }
      clearTimeout(st.timer); st.timer = 0;
      loop();
    });
  }

  // --- B19: show only some steps of the round (prototype 6 pin 3) ------------------------------------------------------------------------------------------
  // The chips count the steps of the whole round: those on the page, and those the page has not loaded yet (the server counts them once per place: they are over and do not change). A chip
  // shows only its steps, one row each, no groups; what the person and the agent said stays as a grey line to know where one is; the steps between are one line "N steps hidden". A filter
  // first loads the whole round. A new round shows all of itself again.
  const TOOLS_AT = 6;  // steps in the round before the row shows (a search or a filter on keeps it)
  const THREAD = ["me", "text", "err"];
  const isStep = (rec) => Boolean(rec && rec.el) && !THREAD.includes(rec.kind) && !(rec.kind === "note" && rec.item && rec.item.starts);
  function facetsOf(rec) {
    const item = rec.item || {}, out = [];
    if (rec.kind === "tool") {
      if (rec.el.classList.contains("is-fail")) out.push("fail");
      if (item.kind === "edit" || item.kind === "create") out.push("change");
      if (item.kind === "run") out.push("run");
      if (rec.el.classList.contains("is-wait")) out.push("wait");
    } else if (rec.kind === "ask" && item.st === "wait") out.push("wait");
    return out;
  }
  st.hidPool = [];
  function filtered(nodes) {
    const out = [];
    let hidden = 0, used = 0;
    const flush = () => {
      if (!hidden) return;
      let li = st.hidPool[used];
      if (!li) { li = h("li", {class: "fi lv-hid", "data-id": "~h" + used}); st.hidPool.push(li); }
      setText(li, hidden === 1 ? t("desk.live.filter.hidden.one") : t("desk.live.filter.hidden", {n: hidden}));
      used += 1; out.push(li); hidden = 0;
    };
    for (const node of nodes) {
      const rec = node && node.el ? node : null;
      if (!rec) { out.push(node); continue; }
      if (!isStep(rec) || facetsOf(rec).includes(st.filter)) { flush(); rec.el.hidden = false; out.push(rec.el); continue; }
      rec.el.hidden = true; out.push(rec.el); hidden += 1;
    }
    flush();
    for (const li of st.hidPool.slice(used)) li.remove();
    return out;
  }
  function paintTools(data) {
    const recs = order().map((id) => st.nodes.get(id)).filter(Boolean);
    const counts = {all: 0, fail: 0, change: 0, run: 0, wait: 0};
    for (const rec of recs) { if (!isStep(rec)) continue; counts.all += 1; for (const name of facetsOf(rec)) counts[name] += 1; }
    const extra = st.counts && st.counts.turn === st.turn && st.counts.before === st.reach ? st.counts : null;
    if (st.reach > 0 && !extra) askCounts();
    if (extra) for (const name of FILTERS) if (name !== "wait") counts[name] += Number(extra[name]) || 0;  // a step that was let go of waits no more
    const on = st.filter && st.filter !== "all";
    tools.hidden = !(data && data.bound && (counts.all >= TOOLS_AT || on || !findRow.hidden));
    for (const [name, chip] of chipNodes) {
      const mine = st.filter === name || (!on && name === "all");
      chip.classList.toggle("on", mine);
      chip.setAttribute("aria-pressed", String(mine));
      setText(chip.lastChild, String(counts[name]) + (st.reach > 0 && !extra && name !== "wait" ? "+" : ""));
      chip.disabled = !mine && name !== "all" && counts[name] === 0;
    }
  }
  function askCounts() {
    const key = st.turn + "|" + st.reach;
    if (st.countsAsked === key || Date.now() - (st.countsFailed || 0) < 10000) return;
    st.countsAsked = key;
    const task = st.task, turn = st.turn, before = st.reach;
    SERVE.post("/api/live", {task, counts: {turn, before}}).then((answer) => {
      const found = answer && answer.counts;
      if (task !== st.task || turn !== st.turn || !found || found.turn !== turn) return;
      st.counts = found;
      paintTools(st.data);
    }, () => { st.countsAsked = ""; st.countsFailed = Date.now(); });
  }
  // The whole round on the page: every step the page has not loaded, from the file, at once (a filter, a search). One question at a time; the place of the reader stays.
  function loadAll() {
    if (!st.turn || st.reach <= 0) return Promise.resolve(true);
    if (st.loadingAll) return st.loadingAll;
    const task = st.task, turn = st.turn, epoch = st.epoch;
    st.loadingAll = SERVE.post("/api/live", {task, before: {turn, i: st.reach}, all: true}).then((answer) => {
      st.loadingAll = null;
      if (epoch !== st.epoch || task !== st.task) return false;
      const found = (answer && answer.older) || {items: [], before: null};
      const fresh = (found.items || []).filter((item) => item.k !== "me" && !st.full.has(item.id));
      for (const item of fresh) st.full.set(item.id, item);
      st.older = [...new Set([...fresh.map((item) => item.id), ...st.older])];
      st.reach = found.before ? found.before.i || 0 : 0;
      const keep = new Set(order());
      if (st.data) view(() => show(st.data, null, true), (node) => node !== earlierLi && keep.has(node.dataset.id));
      return true;
    }, (error) => { st.loadingAll = null; throw error; });
    return st.loadingAll;
  }
  function toolsInView() {  // after a change of filter the row stays where the person looks: brought under the title bar when it went above
    const box = toolsWrap.getBoundingClientRect(), top = barTop();
    if (box.top < top || box.top > window.innerHeight - 80) window.scrollBy({top: box.top - top - 8, behavior: "instant"});
  }
  function setFilter(name) {
    st.filter = name === st.filter || !FILTERS.includes(name) ? "all" : name;  // the chip that is on, again: back to All
    filterSaid.hidden = true;
    const draw = () => { if (st.data) { show(st.data, null, false); toolsInView(); } };
    if (st.filter !== "all" && st.reach > 0) {
      setText(filterSaid, t("desk.live.filter.loading")); filterSaid.hidden = false;
      loadAll().then(() => { filterSaid.hidden = true; draw(); }, (error) => { setText(filterSaid, (error && error.message) || String(error)); });
    }
    draw();
  }
  for (const [name, chip] of chipNodes) chip.addEventListener("click", () => setFilter(name));

  // --- B20: search the whole round (prototype 6 pin 4) ---------------------------------------------------------------------------------------------------
  // The server looks in every part of the round (`/api/live {find: {turn, q}}`): the words, the thoughts, every call's command, input, output and diff, also those folded and those not loaded.
  // ↑ ↓ (Enter, Shift+Enter) go from hit to hit: the round is loaded whole when needed, the group opens, the step opens on the tab of the hit, and every place of the words in it is marked
  // (the CSS highlight of the browser: nothing in the page is changed). Only this round.
  const MARK = typeof window.Highlight === "function" ? window.Highlight : null;  // the browser's own: the page's syntax colouring (highlight.js) has the name `Highlight` too
  const HL = Boolean(typeof CSS !== "undefined" && CSS.highlights && MARK);
  const fd = {q: "", hits: [], at: -1, more: false, timer: 0, seq: 0};
  const REGION = {command: ".tc-cmd", input: ".tc-in", output: ".tc-body .tc-box:not(.tc-in)", diff: ".tc-body", text: ".tx", think: ".tx", me: ".me-tx", ask: ".fb", line: ".tc-line", note: ".note-tx"};
  function openFind() {
    findRow.hidden = false;
    toolsWrap.classList.add("is-finding");
    placeBar();
    paintTools(st.data);
    findInput.focus();
    findInput.select();
  }
  function shutFind() {
    clearTimeout(fd.timer);
    fd.seq += 1; fd.q = ""; fd.hits = []; fd.at = -1; fd.more = false;
    findInput.value = "";
    findRow.hidden = true;
    toolsWrap.classList.remove("is-finding");
    toolsWrap.style.top = "";
    findWhere.hidden = true;
    setText(findN, "");
    clearMarks();
    if (st.data) paintTools(st.data);
  }
  function clearMarks() { if (HL) { CSS.highlights.delete("lv-find"); CSS.highlights.delete("lv-find-now"); } }
  function runFind(now) {
    clearTimeout(fd.timer);
    const q = findInput.value.trim();
    if (!q) { fd.seq += 1; fd.q = ""; fd.hits = []; fd.at = -1; paintFind(); clearMarks(); return; }
    fd.timer = setTimeout(() => {
      const seq = ++fd.seq, task = st.task, turn = st.turn;
      setText(findN, t("desk.live.find.busy"));
      SERVE.post("/api/live", {task, find: {turn, q}}).then((answer) => {
        if (seq !== fd.seq || task !== st.task) return;
        const found = (answer && answer.find) || {};
        fd.q = q; fd.hits = Array.isArray(found.hits) ? found.hits : []; fd.more = Boolean(found.more); fd.at = -1; fd.size = order().length;
        if (fd.hits.length) goHit(0); else { paintFind(); clearMarks(); }
      }, (error) => { if (seq === fd.seq) setText(findN, (error && error.message) || String(error)); });
    }, now ? 0 : 250);
  }
  // The round grew while the search is open: asked again (at most every 3 s), the count changes, the place the person is at stays
  function refreshFind() {
    fd.size = order().length;
    if (fd.refreshing || Date.now() - (fd.refreshed || 0) < 3000) return;
    fd.refreshing = true;
    const seq = fd.seq, task = st.task, q = fd.q, was = fd.hits[fd.at];
    SERVE.post("/api/live", {task, find: {turn: st.turn, q}}).then((answer) => {
      fd.refreshing = false; fd.refreshed = Date.now();
      if (seq !== fd.seq || task !== st.task || q !== fd.q) return;
      const found = (answer && answer.find) || {};
      fd.hits = Array.isArray(found.hits) ? found.hits : []; fd.more = Boolean(found.more);
      const again = was ? fd.hits.findIndex((one) => one.id === was.id && one.where === was.where && one.line === was.line) : -1;
      fd.at = again >= 0 ? again : Math.min(fd.at, fd.hits.length - 1);
      paintFind();
    }, () => { fd.refreshing = false; fd.refreshed = Date.now(); });
  }
  function whereWords(hit) {
    const item = st.full.get(hit.id);
    const base = hit.where === "line" ? "" : hit.where === "output" ? t("desk.live.find.where.output", {line: hit.line}) : (WHERE_WORD[hit.where] ? t(WHERE_WORD[hit.where]) : "");
    const what = item && item.k === "tool" ? [wordOf(item), item.target || ""].filter(Boolean).join(" ").replace(/\s+/g, " ").slice(0, 90) : "";
    return [base, what].filter(Boolean).join(" · ") || t("desk.live.find.where.line");
  }
  function paintFind() {
    const count = fd.hits.length;
    setText(findN, !fd.q ? "" : !count ? t("desk.live.find.none") : t(fd.more ? "desk.live.find.n.more" : "desk.live.find.n", {at: Math.max(1, fd.at + 1), n: count}));
    findN.classList.toggle("bad", Boolean(fd.q) && !count);
    findUp.disabled = findDown.disabled = count < 2;
    const hit = fd.hits[fd.at];
    findWhere.hidden = !hit;
    if (hit) findWhere.replaceChildren(h("span", {class: "lv-find-w"}, whereWords(hit)), h("span", {class: "lv-find-snip"}, hit.snip[0], h("mark", null, hit.snip[1]), hit.snip[2]));
  }
  function goHit(at) {
    if (!fd.hits.length) return;
    fd.at = (at + fd.hits.length) % fd.hits.length;
    const hit = fd.hits[fd.at], seq = fd.seq;
    paintFind();
    const step = () => {
      if (seq !== fd.seq || hit !== fd.hits[fd.at]) return;
      const rec = st.nodes.get(hit.id);
      if (!rec) { setText(findN, t("desk.live.find.gone")); return; }
      if (st.filter !== "all" && rec.el.hidden) { st.filter = "all"; show(st.data, null, false); }
      for (const group of st.groups.values()) if (group.members.includes(rec) && !group.open) { group.open = true; paintGroup(group); }
      paintFind();
      const nth = fd.hits.slice(0, fd.at).filter((one) => one.id === hit.id && one.where === hit.where).length;
      const mark = () => markHit(rec, hit, nth, false);
      if (rec.kind === "tool" && ["command", "input", "output", "diff"].includes(hit.where) && canOpen(rec)) {
        const tab = hit.where === "input" ? "in" : "out";
        if (hit.where === "output" && hit.line <= hit.lines - OUT_TAIL) rec.all = true;  // above the last lines shown first
        const redraw = rec.tab !== tab || (hit.where === "output" && rec.all);
        rec.tab = tab;
        if (!rec.open) { rec.open = true; syncOpen(rec); rec.onDrawn = mark; fetchCall(rec); }
        else if (!rec.detail || rec.loading) rec.onDrawn = mark;
        else { if (redraw) drawBody(rec); mark(); }
        rec.el.scrollIntoView({block: "center"});
        return;
      }
      if (rec.kind === "think" && !rec.open && rec.item && rec.item.text) { rec.open = true; paintThought(rec, rec.item); }
      if (rec.kind === "text" && rec.foldable && !rec.open) { rec.open = true; applyFold(rec); }
      if (rec.kind === "me" && !rec.mopen) { rec.mopen = true; paintMe(rec); }
      if (rec.kind === "ask" && !rec.open && rec.item && rec.item.st !== "wait") { rec.open = true; paintAsk(rec, rec.item); }
      mark();
    };
    if (!st.full.has(hit.id) && st.reach > 0) loadAll().then(step, (error) => { setText(findN, (error && error.message) || String(error)); });
    else step();
  }
  function rangesIn(node, needle) {
    const out = [];
    if (!node || !needle) return out;
    const walk = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    for (let text = walk.nextNode(); text && out.length < 400; text = walk.nextNode()) {
      const low = text.nodeValue.toLowerCase();
      for (let at = low.indexOf(needle); at >= 0 && out.length < 400; at = low.indexOf(needle, at + needle.length)) {
        const range = document.createRange();
        range.setStart(text, at); range.setEnd(text, at + needle.length);
        out.push(range);
      }
    }
    return out;
  }
  function markHit(rec, hit, nth, again) {
    if (!rec.el.isConnected) return;
    const needle = fd.q.toLowerCase();
    const region = rec.el.querySelector(REGION[hit.where] || ".fb") || rec.el;
    let ranges = rangesIn(region, needle);
    if (!ranges.length && rec.kind === "tool" && hit.where === "output" && !rec.all && !again) { rec.all = true; drawBody(rec); markHit(rec, hit, nth, true); return; }  // cut from the tail shown first
    if (!ranges.length) ranges = rangesIn(rec.el, needle);
    const now = ranges.length ? ranges[Math.min(nth, ranges.length - 1)] : null;
    if (HL) {
      if (ranges.length) CSS.highlights.set("lv-find", new MARK(...ranges)); else CSS.highlights.delete("lv-find");
      if (now) CSS.highlights.set("lv-find-now", new MARK(now)); else CSS.highlights.delete("lv-find-now");
    }
    const holder = now ? (now.startContainer.parentElement || rec.el).closest(".tc-box, .tx, .dv-body, .tc-body") : null;  // a box with its own scroll: its place first
    if (holder && holder.scrollHeight > holder.clientHeight + 2) { const inner = now.getBoundingClientRect(), outer = holder.getBoundingClientRect(); holder.scrollTop += inner.top - outer.top - holder.clientHeight / 2; }
    const box = now ? now.getBoundingClientRect() : rec.el.getBoundingClientRect();
    const top = Math.max(barTop() + 70, toolsWrap.classList.contains("is-finding") ? toolsWrap.getBoundingClientRect().bottom + 24 : 0), bottom = window.innerHeight - 110;  // below the search row that stays on top
    if (box.top < top || box.bottom > bottom) window.scrollBy({top: box.top - (top + bottom) / 2, behavior: "instant"});
    flash(rec.el);
  }
  findBtn.append(svg(ICONS.search, 15));
  findBtn.addEventListener("click", () => (findRow.hidden ? openFind() : shutFind()));
  findInput.addEventListener("input", () => runFind(false));
  findInput.addEventListener("keydown", (event) => {
    if (event.isComposing) return;
    if (event.key === "Enter") {
      event.preventDefault();
      if (findInput.value.trim() !== fd.q) runFind(true); else goHit(fd.at + (event.shiftKey ? -1 : 1));
    } else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); shutFind(); findBtn.focus({preventScroll: true}); }
    else if (event.key === "ArrowDown") { event.preventDefault(); goHit(fd.at + 1); }
    else if (event.key === "ArrowUp") { event.preventDefault(); goHit(fd.at - 1); }
  });
  findUp.addEventListener("click", () => goHit(fd.at - 1));
  findDown.addEventListener("click", () => goHit(fd.at + 1));
  findShut.addEventListener("click", () => { shutFind(); findBtn.focus({preventScroll: true}); });
  document.addEventListener("keydown", (event) => {  // / opens the search; so does Ctrl+F (Cmd+F) while the Live tab is shown, and once more inside the box gives the browser's own
    if (root.hidden || !st.data || !st.data.bound || event.isComposing || event.defaultPrevented) return;
    if (typeof SERVE !== "undefined" && SERVE.open && SERVE.open()) return;
    const inField = event.target instanceof Element && (/^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName) || event.target.isContentEditable);
    if (event.key === "/" && !inField && !event.metaKey && !event.ctrlKey && !event.altKey) { event.preventDefault(); openFind(); return; }
    if ((event.key === "f" || event.key === "F") && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && document.activeElement !== findInput && !inField) { event.preventDefault(); openFind(); }
  });

  // --- B18: back after you left (prototype 6 pin 2) -----------------------------------------------------------------------------------------------------
  // While the Live tab is seen, the last step in the window is kept in this browser, per task (it only moves down in a round). When the person comes back (the page opened again, the tab or the
  // window shown again) after a minute or more, and the round has steps after that one, a dashed line goes after it with what happened since: steps done, failed, what waits; the page goes to it.
  // Mark as seen takes it away. The line stays while the person reads on; the next return puts a new one.
  const SEEN_KEY = "harness.live.seen", AWAY_MS = 60000, SEEN_TASKS = 60;
  function seenAll() { try { const all = JSON.parse(localStorage.getItem(SEEN_KEY) || "{}"); return all && typeof all === "object" ? all : {}; } catch (error) { return {}; } }
  function seenOf(task) { const one = seenAll()[task]; return one && typeof one === "object" && typeof one.ms === "number" && typeof one.id === "string" ? one : null; }
  function keepSeen(mark) {
    try {
      const all = seenAll();
      all[st.task] = mark;
      const names = Object.keys(all);
      if (names.length > SEEN_TASKS) { names.sort((a, b) => ((all[a] || {}).ms || 0) - ((all[b] || {}).ms || 0)); for (const name of names.slice(0, names.length - SEEN_TASKS)) delete all[name]; }
      localStorage.setItem(SEEN_KEY, JSON.stringify(all));
    } catch (error) { /* no storage: no line */ }
  }
  let seenFrame = 0, seenSig = "";
  const seenSoon = () => { if (!seenFrame) seenFrame = requestAnimationFrame(noteSeen); };
  window.addEventListener("scroll", seenSoon, {passive: true});
  function lastSeenId() {
    let found = "";
    const end = window.innerHeight - 60;
    for (const node of feed.children) {
      if (node.hidden || !node.dataset || !node.dataset.id) continue;
      const box = node.getBoundingClientRect();
      if (!box.height) continue;
      if (box.top >= end) break;
      const id = node.dataset.id;
      if (id.startsWith("~g:")) { const group = [...st.groups.values()].find((one) => one.li === node); const last = group && group.members[group.members.length - 1]; if (last && last.item) found = last.item.id; }
      else if (!id.startsWith("~")) found = id;
    }
    return found;
  }
  function noteSeen() {
    seenFrame = 0;
    if (document.hidden || root.hidden || st.arriveDue || !st.task || !st.turn || !st.data || !st.data.bound) return;
    const id = lastSeenId();
    if (!id) return;
    const ids = order(), old = seenOf(st.task);
    const keepId = old && old.turn === st.turn && ids.indexOf(old.id) > ids.indexOf(id) ? old.id : id;  // reading up does not move it back
    const sig = st.turn + "|" + keepId, now = Date.now();
    if (sig === seenSig && old && now - old.ms < 5000) return;
    seenSig = sig;
    keepSeen({turn: st.turn, id: keepId, ms: now});
  }
  function arrive() {
    st.arriveDue = false;
    const mark = seenOf(st.task);
    if (!mark || Date.now() - mark.ms < AWAY_MS) return;
    const ids = order();
    let at = -1;
    const fresh = mark.turn !== st.turn;
    if (!fresh) { at = ids.indexOf(mark.id); if (at < 0 && !(st.reach > 0)) return; }
    else at = ids.indexOf(st.head);
    const after = ids.slice(at + 1).map((id) => st.full.get(id)).filter(Boolean);
    if (!after.some((item) => item.k !== "me")) return;
    st.since = {id: at >= 0 ? ids[at] : "", ms: mark.ms, fresh, jump: true, away: Date.now() - mark.ms, sig: ""};
  }
  function sinceAt(nodes) {  // where the line goes among the nodes of the feed: after the step last seen, else at the top of what is loaded
    const since = st.since;
    if (!since || !st.data || !st.data.bound) return -1;
    if (since.id) {
      const rec = st.nodes.get(since.id);
      const at = rec ? nodes.indexOf(rec.el) : -1;
      if (at < 0) { st.since = null; return -1; }
      let end = at + 1;
      while (end < nodes.length && nodes[end] === earlierLi) end += 1;
      return end;
    }
    const top = nodes.indexOf(earlierLi);
    return top >= 0 ? top + 1 : 0;
  }
  function paintSince() {
    const since = st.since;
    if (!since) return;
    const ids = order();
    const at = since.id ? ids.indexOf(since.id) : -1;
    let done = 0, failed = 0;
    for (const id of ids.slice(at + 1)) {
      const rec = st.nodes.get(id);
      if (!rec || !isStep(rec)) continue;
      if (!rec.el.classList.contains("is-run") && !rec.el.classList.contains("is-wait") && !(rec.kind === "think" && rec.item && rec.item.run)) done += 1;
      if (rec.el.classList.contains("is-fail")) failed += 1;
    }
    const waits = waitsNow().count;
    const time = timeWords(since.ms);
    const plus = !since.id && st.reach > 0 ? "+" : "";
    const sig = [since.fresh, time, done, failed, waits, plus].join("|");
    if (sig === since.sig) return;
    since.sig = sig;
    setText(sinceText, t(since.fresh ? "desk.live.since.new" : "desk.live.since.line", {time}));
    const num = (value, key, cls) => h("span", {class: "lv-since-n" + (cls ? " " + cls : "")}, t(key, {n: String(value) + (key === "desk.live.since.done" ? plus : "")}));
    sinceSum.replaceChildren(...[h("span", null, t("desk.live.since.away", {time: clock(since.away / 1000)})), num(done, "desk.live.since.done"),
      failed ? num(failed, "desk.live.since.fail", "bad") : null, waits ? num(waits, "desk.live.since.wait", "hot") : null].filter(Boolean));
  }
  // The page goes to the line once it is drawn; and again a moment later if what loads above it (the receipt, the cards) pushed it away and the person has not moved the page themself.
  let moved = false;
  for (const name of ["wheel", "touchstart", "keydown", "mousedown"]) window.addEventListener(name, () => { moved = true; }, {passive: true, capture: true});
  function toSince() {
    moved = false;
    const go = () => { if (!sinceLi.isConnected || root.hidden) return; const box = sinceLi.getBoundingClientRect(), top = barTop() + 70; if (Math.abs(box.top - top) > 40) window.scrollBy({top: box.top - top, behavior: "instant"}); };
    requestAnimationFrame(go);
    for (const wait of [400, 1200]) setTimeout(() => { if (!moved) go(); }, wait);
  }
  sinceSeen.addEventListener("click", () => {
    const next = sinceLi.nextElementSibling;
    st.since = null;
    sinceLi.remove();
    const target = next && next.querySelector("button:not([disabled])");  // the keyboard stays where the line was
    if (target) target.focus({preventScroll: true});
    const ids = order();
    if (ids.length) { keepSeen({turn: st.turn, id: ids[ids.length - 1], ms: Date.now()}); seenSig = ""; }
  });

  // --- B17: ask about this (prototype 6 pin 1) ----------------------------------------------------------------------------------------------------------
  // An opened call has Ask: the reply box gets a quote of it (which step, the command, its exit) and the lines the person selected in it, else the last lines of its output or the start of its
  // diff; the person adds a sentence. The agent gets the quote and the words as one message.
  const QUOTE_LINES = 30, QUOTE_CHARS = 3000, QUOTE_TAIL = 5;
  function pickedIn(node) {
    const sel = window.getSelection();
    if (!node || !sel || sel.isCollapsed || !sel.rangeCount) return "";
    return node.contains(sel.getRangeAt(0).commonAncestorContainer) ? sel.toString() : "";
  }
  function quoteOf(rec, picked, exit) {
    const item = rec.item || {}, d = rec.detail || {};
    const calls = order().filter((id) => (st.full.get(id) || {}).k === "tool");
    const n = !rec.fixed && !rec.subCall && st.reach === 0 ? calls.indexOf(item.id) + 1 : 0;
    const what = (d.command ? String(d.command) : [wordOf(item), item.target || ""].filter(Boolean).join(" ")).replace(/\s+/g, " ").trim().slice(0, 200);  // a command says its program itself
    const title = [n > 0 ? t("desk.live.ask.step", {n}) : "", what, typeof exit === "number" ? t("desk.live.call.exit", {code: exit}) : ""].filter(Boolean).join(" · ");
    let lines = [];
    if (picked.trim()) lines = picked.replace(/\s+$/, "").split("\n");
    else {
      const parts = Array.isArray(d.parts) ? d.parts : [];
      const diff = parts.find((part) => part && part.k === "diff" && Array.isArray(part.files) && part.files.length);
      const said = parts.find((part) => part && ["term", "text", "file"].includes(part.k) && String(part.text || "").trim());
      if (diff) { const file = diff.files[0]; lines = [String(file.path || "")].concat((Array.isArray(file.lines) ? file.lines : []).slice(0, 12).map(String)); }
      else if (said) lines = String(said.text).replace(/\s+$/, "").split("\n").slice(-QUOTE_TAIL);
      else if (d.error || d.reason) lines = [String(d.error || d.reason)];
    }
    if (lines.length > QUOTE_LINES) lines = lines.slice(0, QUOTE_LINES).concat("…");
    let text = lines.join("\n");
    if (text.length > QUOTE_CHARS) text = text.slice(0, QUOTE_CHARS) + "…";
    return {title, lines: text ? text.split("\n") : []};
  }
  function askButton(rec, exit) {
    if (typeof REPLY === "undefined" || !REPLY.quote || !REPLY.shown()) return null;
    const button = h("button", {type: "button", class: "tc-ask", title: t("desk.live.ask.about.tip")}, svg(ICONS.ask, 13), h("span", null, t("desk.live.ask.about")));
    let picked = "";
    button.addEventListener("mousedown", () => { picked = pickedIn(rec.tb); });  // before the click takes the selection away
    button.addEventListener("click", () => { const chosen = picked || pickedIn(rec.tb); picked = ""; REPLY.quote(quoteOf(rec, chosen, exit)); });
    return button;
  }

  // --- what the page gives -------------------------------------------------------------------------------------------------
  return {
    node: root,
    // `task`: the folder name of the task; `off`: why nothing is followed ("" when it is: a closed task or a task not started has no chat to follow); `chat`: desk.chat (its title for the copy button).
    config(info) {
      if (info.task !== st.task) {  // another task: nothing of the first one is kept
        st.task = info.task; st.atEnd = undefined; st.rev = ""; st.data = null; st.fails = 0; st.turn = "";
        forget();
        st.arriveDue = true; shutFind();
        show(null);
      }
      if (typeof ROUNDS !== "undefined") { if (!info.off) roundsHere(ROUNDS.node); ROUNDS.follow(info.task); }
      st.chat = info.chat || null;
      const idsOf = (list) => (Array.isArray(list) ? list.filter(Boolean) : []);
      const callOf = (entry) => ({command: flat(entry.command), ids: idsOf(entry.calls)});
      const heldNow = (info.held || []).map(callOf);
      const approvedNow = (info.approved || []).map(callOf);
      const gatesNow = (info.gates || []).map((row) => ({ids: idsOf([row.call_id]), command: flat(row.command), how: row.how === "held" ? "held" : "refused", reason: flat(row.reason).slice(0, 240), ms: Date.parse(row.at || "") || 0})).filter((row) => row.command);
      const gatesKey = JSON.stringify(gatesNow);
      if (JSON.stringify(heldNow) !== JSON.stringify(st.held) || JSON.stringify(approvedNow) !== JSON.stringify(st.approved) || gatesKey !== st.gatesKey) {
        st.held = heldNow; st.approved = approvedNow; st.gates = gatesNow; st.gatesKey = gatesKey;
        st.marks = markGates([...st.nodes.values()].map((rec) => rec.item).filter(Boolean));
        for (const rec of st.nodes.values()) if (rec.item) paint(rec, rec.item);  // a card that arrives later changes how its call reads
        if (rc.data) rcPaint();  // the receipt counts the gate's record too
      }
      const halt = info.halt || null;
      if (JSON.stringify(halt) !== JSON.stringify(st.halt || null)) { st.halt = halt; for (const rec of st.nodes.values()) if (rec.item && rec.item.sub) paintSub(rec, rec.item); if (st.data) paintLife(st.data); }  // the person stopped, or the last worker ended
      st.off = info.off || "";
      const answer = Boolean(info.answer);  // the agent sits in `harness wait --approval`: the chat is busy, but the agent waits for the person (1.7.38, C12 TB-15)
      const starting = Boolean(info.starting);  // 1.8.5: the board sent something and the agent has not started: the footer does not say what the chat said before
      if (answer !== st.answer || starting !== st.starting) { st.answer = answer; st.starting = starting; if (st.data) { paintCalm(st.data, order()); paintLife(st.data); } }
      if (st.off) { clearTimeout(st.timer); st.timer = 0; }
      else if (!st.data && st.chat && !st.chat.bound) show({bound: false, why: st.chat.why || "no-chat"});  // the page already knows: no wait for the first answer
      kick();
    },
    // `key` wants the poll (the open tab, the open reply panel) or lets go of it.
    want(key, on) {
      if (on) st.wants.add(key); else st.wants.delete(key);
      syncWant();
      if (!wanted()) { clearTimeout(st.timer); st.timer = 0; } else kick();
    },
    onChange(call) { st.listeners.push(call); },
    data: () => st.data,
    // The cards of what needs the person, drawn by desk.js (the same ones as above the tabs), go at the end of the stream, where the agent stopped.
    needs(nodes) {
      const list = nodes ? [nodes].flat(Infinity).filter((node) => node instanceof Node) : [];
      const box = needLi.lastChild;
      const same = list.length === st.needs.length && list.every((node, at) => node === st.needs[at]);
      if (same) return;
      st.needs = list;
      queueWaits();
      view(() => { box.replaceChildren(...list); needLi.hidden = list.length === 0; });
      if (st.data) paintLife(st.data);
    },
    drawing(draw) { st.draw = draw; },
    // A static list of finished items (an opened round, rounds.js): drawn as the feed is, and nothing in it acts on the running chat. The person's own message is not in it (the round has its own prompt line).
    draw(items, turn, skip) {  // `skip`: the call ids whose subagent is drawn as a card of its own by the caller (the rounds, from Copilot's events): their rows are not drawn twice
      const list = h("ol", {class: "lv-feed lv-static"});
      const recs = [];
      for (const item of items || []) {
        if (!item || item.k === "me" || !item.id) continue;
        if (item.sub && skip && skip.has(item.id)) continue;
        const done = Object.assign({}, item, {live: false, run: false, st: item.st === "run" ? "done" : item.st});
        if (done.sub) done.sub = Object.assign({}, done.sub, {st: done.sub.st === "run" || done.sub.st === "wait" ? "done" : done.sub.st});
        const rec = make(done, true, turn);
        paint(rec, done);
        recs.push(rec);
      }
      // F18 (front-end rework): an opened round has the same filter as this round (All / Failed / Changes / Commands / Waits), over its own steps; hidden steps are counted in a line
      const counts = {all: 0, fail: 0, change: 0, run: 0, wait: 0};
      for (const rec of recs) { if (!isStep(rec)) continue; counts.all += 1; for (const name of facetsOf(rec)) counts[name] += 1; }
      let on = "all";
      const show = () => {
        if (on === "all") { for (const rec of recs) if (rec.el) rec.el.hidden = false; list.replaceChildren(...fold(recs, false, new Map())); groupSubs(list.children); paintRuns(list, false); return; }
        const out = [];
        let hidden = 0;
        const flush = () => { if (hidden) out.push(h("li", {class: "fi lv-hid"}, hidden === 1 ? t("desk.live.filter.hidden.one") : t("desk.live.filter.hidden", {n: hidden}))); hidden = 0; };
        for (const rec of recs) {
          if (!rec.el) continue;
          if (!isStep(rec) || facetsOf(rec).includes(on)) { flush(); rec.el.hidden = false; out.push(rec.el); } else { rec.el.hidden = true; hidden += 1; }
        }
        flush();
        list.replaceChildren(...out);
        groupSubs(list.children);
      };
      show();
      if (counts.all < 2) return list;
      const chips = FILTERS.map((name) => {
        const chip = h("button", {type: "button", class: "lv-chip" + (name === on ? " on" : ""), "aria-pressed": String(name === on), "data-filter": name, disabled: name !== "all" && !counts[name] ? "disabled" : null},
          h("span", null, t(FILTER_WORD[name])), h("b", {class: "lv-chip-n"}, counts[name] ? String(counts[name]) : ""));
        chip.addEventListener("click", () => { on = name; for (const one of chips) { const mine = one === chip; one.classList.toggle("on", mine); one.setAttribute("aria-pressed", String(mine)); } show(); });
        return chip;
      });
      return h("div", {class: "lv-round"}, h("div", {class: "lv-tools lv-tools-static", role: "toolbar", "aria-label": t("desk.live.filter.label")}, chips), list);
    },
    // 1.9.5: the card of a subagent for a caller that has the steps itself (the rounds): `spec` is `saCard`'s paint spec, `open(box)` draws the steps into the box of the opened card.
    subCard(spec) { const card = saCard({open: spec.open}); card.paint(spec); return card; },
    groupSubs,
    sent(uid) { sentOk.add(uid); paintSends(false); },  // 1.9.x: the server said ok to a message of the reply box (see paintSends)
    visible(on) { const was = root.hidden; root.hidden = !on; if (on && was) st.arriveDue = true; if (on) kick(); },
  };
})();
