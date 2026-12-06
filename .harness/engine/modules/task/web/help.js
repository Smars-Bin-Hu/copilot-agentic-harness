// The Help window (1.9.8): the "?" button opens a window; the person types a question; the board starts the skill `harness-help` in one chat of its own (`/api/skill`, step `help`) and the answer is drawn here.
// A follow-up goes into the same chat. The conversation lives in this page only (close and reopen keeps it; a reload forgets it). No file is changed by Help.
// At rest this file does nothing: no timer, no request. While an answer runs the page asks for it (`view`) about once a second, and stops when the turn has ended.
// Needs common.js (h, t, uiIcon, isEnter, inFront), serve.js (SERVE), robot.js (ROBOT, optional). dock.js builds the button and calls HELP.attach.
const HELP = (function () {
  const MAX = 2000;  // skillsend.MAX_WORDS: the server refuses longer words
  const NEAR = 1800;  // the count shows from here
  const POLL = 1200;  // ms between two looks while an answer runs
  const LOST_AFTER = 4;  // looks in a row that find no chat while the turn should run: the board lost sight of it
  const MIN_W = 320, MIN_H = 300, EDGE = 8;
  const EXAMPLES = ["dock.help.ex.1", "dock.help.ex.2", "dock.help.ex.3"];
  const KIND_ICON = {read: "reader", search: "search", run: "run", web: "link", agent: "agent", other: "dots"};
  const call = (body) => SERVE.post("/api/skill", {step: "help", ...body}).then((data) => data.result);
  const lang = () => (document.documentElement.lang === "zh" ? "zh" : "en");

  const KEY = "harness.help.v1", KEEP_CONVS = 10, CAP = 60000;  // conversations kept in this browser: at most the last ten, each cut to CAP characters of JSON

  // --- the conversations kept in the browser (localStorage; no file of the board, no work of the board) ----------------------------------------------------------------------
  // A conversation: {id, at (ms), title, chat: {session, chat} | null, ex: [{q, at, items, cost, error, failed, lost, stopped, gone, follow, marks}]}. Newest first. `storage` and `clock` are given, so a test can play a reload.
  function makeStore(storage, clock) {
    const now = clock || Date.now;
    const size = (conv) => JSON.stringify(conv).length;
    function fit(conv) {  // a conversation over CAP loses its oldest exchanges, then the reading rows, then the end of its last answer; the newest question always stays
      const out = JSON.parse(JSON.stringify(conv));
      while (size(out) > CAP && out.ex.length > 1) out.ex.shift();
      if (size(out) > CAP) out.ex.forEach((ex) => { ex.items = ex.items.filter((item) => item.k !== "tool"); });
      const last = out.ex[out.ex.length - 1];
      while (last && size(out) > CAP && last.items.some((item) => item.k === "text" && item.blocks.length > 1)) {
        const item = [...last.items].reverse().find((one) => one.k === "text" && one.blocks.length > 1);
        item.blocks.pop(); item.cut = true;
      }
      return out;
    }
    function read() {
      try {
        const data = JSON.parse(storage.getItem(KEY) || "null");
        const list = data && data.v === 1 && Array.isArray(data.convs) ? data.convs : [];
        return list.filter((conv) => conv && typeof conv.id === "string" && Array.isArray(conv.ex)).slice(0, KEEP_CONVS);
      } catch (error) { return []; }
    }
    function write(list) {
      let rest = list.slice(0, KEEP_CONVS);
      for (;;) {
        try { storage.setItem(KEY, JSON.stringify({v: 1, convs: rest})); return true; } catch (error) {
          if (rest.length <= 1) return false;  // no room even for one: nothing is kept, the page goes on
          rest = rest.slice(0, -1);  // the browser is full: the oldest goes
        }
      }
    }
    function put(conv) {  // newest first; the same id replaces its old copy
      if (!conv.ex.length) return;
      const copy = fit(Object.assign({}, conv, {at: now()}));
      write([copy, ...read().filter((one) => one.id !== conv.id)]);
    }
    return {read, put, fit, KEY, CAP, KEEP: KEEP_CONVS};
  }
  let store = null;
  const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 7);
  const blank = () => ({id: newId(), at: Date.now(), title: "", chat: null, ex: []});
  let cur = blank(), talk = cur.ex, listing = false, loaded = false;
  const persist = () => { if (store && cur.ex.length) store.put(cur); };
  const compact = (items) => (items || []).map((item) => (item.k === "text" ? {id: item.id, k: "text", blocks: item.blocks, cut: Boolean(item.cut)} : item.k === "tool" ? {id: item.id, k: "tool", kind: item.kind, target: item.target, st: "done"} : item));
  const clip = (text, n) => (text.length > n ? text.slice(0, n - 1) + "\u2026" : text);
  function adopt(conv) {  // a stored conversation becomes the current one; an answer that was running when the page went has no one to finish it
    cur = conv; talk = cur.ex; listing = false;
    talk.forEach((ex) => { if (ex.running) { ex.running = false; ex.lost = true; } });
  }
  let win = null, parts = null, button = null, geom = null, watching = false, unread = false, misses = 0, drawn = null;

  // --- the answer as Markdown (the blocks of mdtree.py): plain nodes, links only to http(s) and mailto -------------------------------------------------------------------
  function spans(list) {
    return (list || []).map((span) => {
      if (span.t === "text") return span.v;
      if (span.t === "br") return h("br");
      if (span.t === "code") return h("code", null, span.v);
      if (span.t === "b") return h("strong", null, spans(span.c));
      if (span.t === "i") return h("em", null, spans(span.c));
      if (span.t === "s") return h("s", null, spans(span.c));
      if (span.t === "a") return /^(https?:|mailto:)/i.test(span.href || "") ? h("a", {href: span.href, target: "_blank", rel: "noopener noreferrer"}, spans(span.c)) : h("code", null, spans(span.c));  // a path of the repository is shown as a path
      if (span.t === "img") return span.alt || "";
      if (span.c) return spans(span.c);
      return span.v || "";
    });
  }
  function blocks(list) {
    return (list || []).map((block) => {
      if (block.t === "h") return h("h5", null, spans(block.spans));
      if (block.t === "p") return h("p", null, spans(block.spans));
      if (block.t === "hr") return h("hr");
      if (block.t === "code") return h("pre", null, h("code", null, block.text));
      if (block.t === "quote") return h("blockquote", null, blocks(block.blocks));
      if (block.t === "table") {
        const row = (tag, cells) => h("tr", null, cells.map((cell, at) => h(tag, {style: block.align && block.align[at] ? "text-align:" + block.align[at] : null}, spans(cell))));
        return h("div", {class: "hp-tw"}, h("table", null, h("thead", null, row("th", block.head || [])), h("tbody", null, (block.rows || []).map((cells) => row("td", cells)))));
      }
      if (block.t === "ul" || block.t === "ol") {
        return h(block.t, {start: block.t === "ol" && block.start && block.start !== 1 ? block.start : null}, (block.items || []).map((item) => h("li", null,
          item.key ? [h("strong", null, item.key), ": ", spans(item.value)] : spans(item.spans), blocks(item.blocks))));
      }
      return "";
    });
  }

  // --- one exchange: the question, then the start line or the answer ------------------------------------------------------------------------------------------------------
  const bot = (cls) => (typeof ROBOT !== "undefined" ? h("span", {class: "hp-bot " + (cls || "")}, ROBOT.svg({head: true})) : null);
  const reads = (items) => items.filter((item) => item.k === "tool");
  const answerText = (ex) => ex.items.filter((item) => item.k === "text").map((item) => item.blocks.map(plainOf).join("\n\n")).join("\n\n");
  function plainOf(block) {
    const flat = (list) => (list || []).map((span) => (span.v !== undefined ? span.v : span.c ? flat(span.c) : "")).join("");
    if (block.t === "code") return block.text;
    if (block.t === "ul" || block.t === "ol") return (block.items || []).map((item, at) => (block.t === "ol" ? (at + 1) + ". " : "- ") + flat(item.spans || item.value)).join("\n");
    if (block.t === "table") return [block.head || [], ...(block.rows || [])].map((cells) => cells.map(flat).join(" | ")).join("\n");
    if (block.t === "quote") return (block.blocks || []).map(plainOf).join("\n");
    return flat(block.spans);
  }
  const readRow = (item) => h("div", {class: "hp-read" + (item.st === "run" ? " live" : "")}, uiIcon(KIND_ICON[item.kind] || "dots", 13), h("code", {title: item.target}, item.target || item.kind),
    item.st === "done" ? h("span", {class: "ok"}, uiIcon("check", 12)) : null);
  const STEPS = ["opening", "waking", "reading", "writing"];
  const stageOf = (ex) => {  // the real stage, from what happened: the ask went out, the turn began, a tool call came, text came
    const m = ex.marks || {};
    return m.writing ? "writing" : m.reading ? "reading" : m.waking ? "waking" : "opening";
  };
  const STEP_WORDS = {opening: () => t("dock.help.step.opening"), waking: () => t("dock.help.step.waking"), reading: () => t("dock.help.step.reading"), writing: () => t("dock.help.step.writing")};
  const secs = (from, to) => (from && to ? Math.max(0, Math.round((to - from) / 1000)) : null);
  function steps(ex) {  // a NEW chat: the four steps, each ticked with its seconds when it is over
    const m = ex.marks || {}, at = STEPS.indexOf(stageOf(ex));
    const marks = [m.t0, m.waking, m.reading, m.writing, ex.running ? 0 : m.end];
    return h("ol", {class: "hp-steps"}, STEPS.map((name, i) => {
      const done = i < at || (!ex.running && i <= at), n = done ? secs(marks[i], marks[i + 1] || m.writing || m.end) : (i === at && ex.running ? secs(marks[i], Date.now()) : null);  // 1.9.8: the step that runs counts up too (a long wait showed no time)
      return h("li", {class: done ? "ok" : i === at ? "at" : ""}, h("span", {class: "s"}, done ? uiIcon("check", 12) : i === at ? h("span", {class: "hp-spin", "aria-hidden": "true"}) : h("span", {class: "o"})),
        h("span", null, STEP_WORDS[name]()), n !== null ? h("span", {class: "sec"}, t("unit.seconds", {s: n})) : null);
    }));
  }
  function start(ex) {  // the start line: a new chat shows its four steps and the places read; a follow-up has no steps, only where it is
    const stage = stageOf(ex), word = ex.follow ? (stage === "writing" ? "writing" : "reading") : stage;
    return h("div", {class: "hp-start"}, h("div", {class: "hp-stage"}, bot("busy"), ex.follow ? [h("span", {class: "hp-spin", "aria-hidden": "true"}), h("span", {class: "hp-stagetx"}, (word === "writing" ? t("dock.help.stage.writing") : t("dock.help.stage.reading")))] : steps(ex)),
      reads(ex.items).length ? h("div", {class: "hp-reads"}, reads(ex.items).map(readRow)) : null);
  }
  function exchange(ex) {
    const out = [h("div", {class: "hp-q"}, ex.q)];
    const texts = ex.items.filter((item) => item.k === "text");
    const places = reads(ex.items);
    const errors = ex.items.filter((item) => item.k === "err");
    if (ex.running && !texts.length) out.push(start(ex));
    if (texts.length || (!ex.running && places.length && !ex.failed)) {
      const body = h("div", {class: "hp-arow"}, bot(ex.running ? "busy" : ""), h("div", {class: "hp-a"}, texts.map((item) => blocks(item.blocks)),
        ex.running ? h("span", {class: "hp-caret", "aria-hidden": "true"}) : null, texts.some((item) => item.cut) ? h("p", {class: "hp-soft"}, t("dock.help.cut")) : null));
      if (places.length) out.push(h("details", {class: "hp-fold"}, h("summary", null, t(places.length === 1 ? "dock.help.reads.one" : "dock.help.reads", {n: places.length})), h("div", {class: "hp-reads"}, places.map(readRow))));
      out.push(body);
    }
    if (!ex.gone && (ex.failed || errors.length)) {
      const retry = h("button", {type: "button", class: "act"}, t("dock.help.retry"));
      retry.addEventListener("click", () => { talk.splice(talk.indexOf(ex), 1); ask(ex.q); });
      out.push(h("div", {class: "hp-err", role: "alert"}, h("span", null, ex.failed ? t("dock.help.failed", {why: ex.error}) : errors[0].text || t("dock.help.failed", {why: ""})), ex.running ? null : retry));
    } else if (ex.input && ex.running) {
      out.push(h("div", {class: "hp-note"}, t("dock.help.input")));
    }
    if (ex.gone) {
      const fresh = h("button", {type: "button", class: "act"}, t("dock.help.gone.new"));
      fresh.addEventListener("click", () => { talk.splice(talk.indexOf(ex), 1); cur.chat = null; ask(ex.q); });
      out.push(h("div", {class: "hp-err", role: "alert"}, h("span", null, t("dock.help.gone")), fresh));
    }
    if (ex.lost) out.push(h("div", {class: "hp-note"}, t("dock.help.lost")));
    if (ex.stopped) out.push(h("div", {class: "hp-note"}, t("dock.help.stopped")));
    if (!ex.running && texts.length && !ex.failed) out.push(foot(ex));
    return h("section", {class: "hp-ex"}, out);
  }
  function foot(ex) {  // under the answer: what it cost when the turn carries it (one grey line), and a copy button
    const cost = ex.cost || {};
    const credits = typeof cost.credits === "number" ? cost.credits : null;
    const words = cost.model && credits !== null ? t("dock.help.cost", {model: cost.model, credits}) : cost.model ? t("dock.help.cost.model", {model: cost.model}) : credits !== null ? t("dock.help.cost.credits", {credits}) : "";
    const copy = h("button", {type: "button", class: "hp-ib", title: t("dock.help.copy"), "aria-label": t("dock.help.copy")}, uiIcon("copy", 13));
    copy.addEventListener("click", () => {
      const done = () => { copy.replaceChildren(uiIcon("check", 13)); setTimeout(() => copy.replaceChildren(uiIcon("copy", 13)), 1500); };
      try { navigator.clipboard.writeText(answerText(ex)).then(done, () => {}); } catch (error) { /* no clipboard here: nothing was copied */ }
    });
    return h("div", {class: "hp-mark"}, words ? h("span", {class: "w", title: t("dock.help.cost.tip")}, words) : null, h("span", {class: "grow"}), copy);
  }

  // --- the window ----------------------------------------------------------------------------------------------------------------------------------------------------------------
  const running = () => talk.some((ex) => ex.running);
  function paint() {
    if (!parts) return;
    const body = parts.body, pinned = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    const keep = body.scrollTop;
    if (listing || !talk.length) setEmpty();
    else body.replaceChildren(...talk.map(exchange));
    if (parts.earlier) parts.earlier.hidden = !earlier().length;
    if (parts.earlier) parts.earlier.classList.toggle("on", listing);
    body.scrollTop = pinned ? body.scrollHeight : keep;
    const busy = running();
    parts.send.replaceChildren(uiIcon(busy ? "square" : "arrow-up", 15));
    parts.send.title = t(busy ? "dock.help.stop" : "dock.help.send");
    parts.send.setAttribute("aria-label", parts.send.title);
    parts.send.classList.toggle("stop", busy);
    parts.head.classList.toggle("busy", busy);
    fit();
    mark();
  }
  const earlier = () => (store ? store.read().filter((conv) => conv.id !== cur.id || listing) : []);
  function when(ms) {
    const d = new Date(ms), same = new Date().toDateString() === d.toDateString();
    return same ? d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}) : d.toLocaleDateString([], {month: "short", day: "numeric"}) + " " + d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
  }
  function setEmpty() {  // a new conversation: three fixed questions; and the earlier conversations of this browser, newest first
    const list = earlier();
    const rows = list.map((conv) => {
      const row = h("button", {type: "button", class: "hp-row hp-old" + (conv.id === cur.id ? " here" : ""), title: conv.title}, h("span", {class: "t"}, conv.title || conv.ex[0].q), h("span", {class: "m"}, when(conv.at)));
      row.addEventListener("click", () => { persist(); adopt(conv); paint(); });
      return h("li", null, row);
    });
    parts.body.replaceChildren(h("div", {class: "hp-empty"}, listing ? null : [bot("big"), h("p", null, t("dock.help.empty")), h("ul", {class: "hp-list"}, EXAMPLES.map((key) => { const row = h("button", {type: "button", class: "hp-row"}, h("span", {class: "t"}, t(key))); row.addEventListener("click", () => ask(t(key))); return h("li", null, row); }))],
      rows.length ? [h("h6", {class: "hp-h"}, t("dock.help.earlier")), h("ul", {class: "hp-list"}, rows)] : null));
  }
  function fit() {
    if (!parts) return;
    const n = parts.box.value.length;
    parts.count.hidden = n < NEAR;
    parts.count.textContent = n < NEAR ? "" : t("dock.help.count", {n: n.toLocaleString("en-US"), max: MAX.toLocaleString("en-US")});
    parts.count.classList.toggle("over", n > MAX);
    parts.count.title = n > MAX ? t("dock.help.long", {max: MAX.toLocaleString("en-US")}) : "";
    parts.send.disabled = !running() && (!parts.box.value.trim() || n > MAX);
    parts.box.style.height = "auto";
    parts.box.style.height = Math.min(parts.box.scrollHeight, 118) + "px";
  }
  function mark() {  // the "?" button: a ring while it works for a closed window, a dot when an answer waits
    if (!button) return;
    const hidden = !win || win.hidden;
    button.classList.toggle("busy", hidden && running());
    button.classList.toggle("on", !hidden);
    const dot = button.querySelector(".help-count");
    if (dot) { dot.hidden = !(hidden && unread); dot.textContent = "1"; dot.title = t("dock.help.ready"); }
    button.title = hidden && running() ? t("dock.help.working") : hidden && unread ? t("dock.help.ready") : t("dock.help");
  }

  function build() {
    const box = h("textarea", {class: "hp-in", rows: 1, placeholder: t("dock.ask.ph"), "aria-label": t("dock.ask")});
    const send = h("button", {type: "button", class: "hp-send"}, uiIcon("arrow-up", 15));
    const count = h("span", {class: "hp-count", hidden: ""});
    const again = h("button", {type: "button", class: "hp-ib", title: t("dock.help.new.tip"), "aria-label": t("dock.help.new")}, uiIcon("plus", 15));
    const earlierBtn = h("button", {type: "button", class: "hp-ib", title: t("dock.help.earlier"), "aria-label": t("dock.help.earlier"), hidden: ""}, uiIcon("history", 15));
    earlierBtn.addEventListener("click", () => { listing = !listing; paint(); });
    const close = h("button", {type: "button", class: "hp-ib", title: t("dock.help.close"), "aria-label": t("dock.help.close")}, uiIcon("x", 15));
    const head = h("div", {class: "hp-head"}, bot(""), h("b", {class: "hp-name"}, t("dock.help.title")), h("span", {class: "grow"}), earlierBtn, again, close);
    const body = h("div", {class: "hp-body"});
    const grips = ["n", "s", "e", "w", "ne", "nw", "se", "sw"].map((edge) => h("span", {class: "hp-g hp-g-" + edge, "data-edge": edge, title: t("dock.help.grip")}));
    win = h("section", {class: "hp dock-panel", role: "dialog", "aria-label": t("dock.help.title"), hidden: ""}, head, body, h("div", {class: "hp-ask"}, box, count, send), grips);
    parts = {box, send, count, body, head, earlier: earlierBtn};
    document.body.append(win);
    box.addEventListener("input", fit);
    box.addEventListener("keydown", (event) => { if (isEnter(event) && !event.shiftKey) { event.preventDefault(); if (!running()) go(); } });  // 1.9.8: Enter never stops an answer (it did, and the typed words were lost); the words wait in the box
    send.addEventListener("click", go);
    again.addEventListener("click", reset);
    close.addEventListener("click", hide);
    win.addEventListener("keydown", (event) => { if (event.key === "Escape") hide(); });
    grips.forEach((grip) => grip.addEventListener("pointerdown", (event) => drag(event, grip.dataset.edge)));
    window.addEventListener("resize", () => { if (geom) place(geom); });
    if (geom) place(geom);
    paint();
  }

  // Resize from any edge or corner: the window is placed with its own numbers from the first drag on, and kept inside the page.
  function place(want) {
    const wide = window.innerWidth > 600;
    if (!wide) { win.style.cssText = ""; return; }
    const width = Math.max(MIN_W, Math.min(want.w, window.innerWidth - EDGE * 2)), height = Math.max(MIN_H, Math.min(want.h, window.innerHeight - EDGE * 2));
    const left = Math.max(EDGE, Math.min(want.x, window.innerWidth - width - EDGE)), top = Math.max(EDGE, Math.min(want.y, window.innerHeight - height - EDGE));
    geom = {x: left, y: top, w: width, h: height};
    Object.assign(win.style, {left: left + "px", top: top + "px", width: width + "px", height: height + "px", right: "auto", bottom: "auto", maxHeight: "none"});
  }
  function drag(event, edge) {
    if (event.button !== 0 || window.innerWidth <= 600) return;
    event.preventDefault();
    const box = win.getBoundingClientRect(), from = {x: event.clientX, y: event.clientY};
    const start = {x: box.left, y: box.top, w: box.width, h: box.height};
    const move = (now) => {
      const dx = now.clientX - from.x, dy = now.clientY - from.y;
      let {x, y, w, h: hh} = start;
      if (edge.includes("e")) w = Math.max(MIN_W, Math.min(start.w + dx, window.innerWidth - EDGE - start.x));
      if (edge.includes("s")) hh = Math.max(MIN_H, Math.min(start.h + dy, window.innerHeight - EDGE - start.y));
      if (edge.includes("w")) { w = Math.max(MIN_W, Math.min(start.w - dx, start.x + start.w - EDGE)); x = start.x + start.w - w; }
      if (edge.includes("n")) { hh = Math.max(MIN_H, Math.min(start.h - dy, start.y + start.h - EDGE)); y = start.y + start.h - hh; }
      place({x, y, w, h: hh});
    };
    const end = () => { document.removeEventListener("pointermove", move); document.removeEventListener("pointerup", end); document.removeEventListener("pointercancel", end); };
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", end);
    document.addEventListener("pointercancel", end);
  }

  function load() {  // the first time the window opens: the conversations of this browser; the newest one is shown again
    if (loaded) return;
    loaded = true;
    try { store = makeStore(window.localStorage); } catch (error) { store = null; return; }  // no storage (a private window): the page keeps the conversation in memory only
    const kept = store.read();
    if (kept.length && !cur.ex.length) adopt(kept[0]);
  }
  function show(words) {
    load();
    if (!win) build();
    win.hidden = false;
    unread = false;
    if (geom) place(geom);
    paint();
    if (typeof words === "string" && words) { parts.box.value = words; fit(); }
    setTimeout(() => parts.box.focus(), 0);
  }
  function hide() {
    persist();
    if (win) win.hidden = true;
    mark();
    if (button) button.focus();
  }
  const toggle = () => { if (!win || win.hidden) show(); else hide(); };

  // --- asking, watching, stopping ---------------------------------------------------------------------------------------------------------------------------------------
  function go() {
    if (running()) { stop(); return; }
    const words = parts.box.value.trim();
    if (!words || words.length > MAX) return;
    parts.box.value = "";
    ask(words);
  }
  function ask(words) {
    if (!win || win.hidden) show();
    if (running()) { parts.box.value = words; fit(); return; }  // an answer is running: the words wait in the box
    listing = false;
    const follow = Boolean(cur.chat);
    const ex = {q: words, at: Date.now(), items: [], running: true, cost: null, error: "", failed: false, lost: false, stopped: false, input: false, gone: false, follow, marks: {t0: Date.now()}};
    talk.push(ex);
    if (!cur.title) cur.title = clip(words, 80);
    misses = 0;
    paint();
    call({op: "ask", words, lang: lang(), fresh: !follow, ...(follow ? {chat: cur.chat} : {})}).then((done) => {
      if (done && done.gone) { ex.running = false; ex.gone = true; paint(); persist(); return; }
      if (done && done.session && done.chat) cur.chat = {session: done.session, chat: done.chat};
      ex.marks.waking = Date.now();
      persist();
      look();
    }, (error) => {
      ex.running = false; ex.failed = true; ex.error = (error && error.message) || String(error);
      paint(); persist();
    });
  }
  function look() {  // one look at the answer; the next one is asked for only while the turn runs
    if (watching) return;
    const ex = talk[talk.length - 1];
    if (!ex || !ex.running) return;
    watching = true;
    call({op: "view"}).then((view) => {
      watching = false;
      if (!ex.running) return;
      if (view.held) {
        misses = 0;
        ex.items = view.items || ex.items;
        const at = Date.now();
        if (ex.items.some((item) => item.k === "tool") && !ex.marks.reading) ex.marks.reading = at;
        if (ex.items.some((item) => item.k === "text") && !ex.marks.writing) { ex.marks.writing = at; if (!ex.marks.reading) ex.marks.reading = at; }
        ex.input = view.status === "input";
        if (!view.running) {
          ex.running = false; ex.cost = view.cost || null; ex.marks.end = at; ex.items = compact(ex.items); persist();
          if (!ex.items.some((item) => item.k === "text" || item.k === "err")) ex.stopped = true;
          if (!win || win.hidden) unread = true;
        }
      } else if (++misses >= LOST_AFTER) {
        ex.running = false; ex.lost = true; persist();
      }
      paint();
      if (ex.running) inFront(look, POLL);
    }, (error) => {
      watching = false;
      if (!ex.running) return;
      if (++misses >= LOST_AFTER) { ex.running = false; ex.failed = true; ex.error = (error && error.message) || String(error); paint(); return; }
      inFront(look, POLL * 2);
    });
  }
  function stop() {
    const ex = talk[talk.length - 1];
    if (!ex || !ex.running) return;
    call({op: "stop"}).then(() => { ex.stopped = true; }, () => { /* no turn runs any more: the next look says so */ });
  }
  function reset() {  // New question: a new conversation; the earlier ones stay in the list; the next question opens a fresh chat
    const stopping = running() ? call({op: "stop"}).catch(() => {}) : Promise.resolve();  // the turn is cancelled first: a reset first would leave nothing to stop
    talk.forEach((ex) => { ex.running = false; });
    persist();
    cur = blank(); talk = cur.ex; listing = false;
    unread = false;
    stopping.then(() => call({op: "reset"})).then(() => {}, () => {});
    paint();
    if (parts) parts.box.focus();
  }

  function attach(node) {  // dock.js: the "?" button
    button = node;
    node.append(h("span", {class: "help-count", hidden: ""}));
    node.addEventListener("click", toggle);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape" && win && !win.hidden && win.contains(document.activeElement)) hide(); });
  }
  return {attach, show, hide, toggle, ask: (words) => { show(); ask(words); }, open: show, store: makeStore, state: () => ({talk, cur, open: Boolean(win && !win.hidden), watching})};
})();
