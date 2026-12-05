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

  const talk = [];  // the conversation: {q, items, stage, running, cost, error, failed, lost, stopped, cut, sig}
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
  const readRow = (item) => h("div", {class: "hp-read" + (item.st === "run" ? " now" : "")}, uiIcon(KIND_ICON[item.kind] || "dots", 13), h("code", {title: item.target}, item.target || item.kind),
    item.st === "done" ? h("span", {class: "ok"}, uiIcon("check", 12)) : null);
  function start(ex) {  // the real stage, one line, and each place the agent reads as one row as it comes
    const stage = ex.stage || "opening";
    return h("div", {class: "hp-start"}, h("div", {class: "hp-stage"}, bot("work"), h("span", {class: "hp-spin", "aria-hidden": "true"}), h("span", {class: "hp-stagetx"}, t("dock.help.stage." + stage))),
      reads(ex.items).length ? h("div", {class: "hp-reads"}, reads(ex.items).map(readRow)) : null);
  }
  function exchange(ex) {
    const out = [h("div", {class: "hp-q"}, ex.q)];
    const texts = ex.items.filter((item) => item.k === "text");
    const places = reads(ex.items);
    const errors = ex.items.filter((item) => item.k === "err");
    if (ex.running && !texts.length) out.push(start(ex));
    if (texts.length || (!ex.running && places.length && !ex.failed)) {
      const body = h("div", {class: "hp-arow"}, bot(ex.running ? "work" : ""), h("div", {class: "hp-a"}, texts.map((item) => blocks(item.blocks)),
        ex.running ? h("span", {class: "hp-caret", "aria-hidden": "true"}) : null, texts.some((item) => item.cut) ? h("p", {class: "hp-soft"}, t("dock.help.cut")) : null));
      if (places.length) out.push(h("details", {class: "hp-fold"}, h("summary", null, t(places.length === 1 ? "dock.help.reads.one" : "dock.help.reads", {n: places.length})), h("div", {class: "hp-reads"}, places.map(readRow))));
      out.push(body);
    }
    if (ex.failed || errors.length) {
      const retry = h("button", {type: "button", class: "act"}, t("dock.help.retry"));
      retry.addEventListener("click", () => { talk.splice(talk.indexOf(ex), 1); ask(ex.q); });
      out.push(h("div", {class: "hp-err", role: "alert"}, h("span", null, ex.failed ? t("dock.help.failed", {why: ex.error}) : errors[0].text || t("dock.help.failed", {why: ""})), ex.running ? null : retry));
    } else if (ex.input && ex.running) {
      out.push(h("div", {class: "hp-note"}, t("dock.help.input")));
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
    if (!talk.length) setEmpty();
    else body.replaceChildren(...talk.map(exchange));
    body.scrollTop = pinned ? body.scrollHeight : keep;
    const busy = running();
    parts.send.replaceChildren(uiIcon(busy ? "square" : "arrow-up", 15));
    parts.send.title = t(busy ? "dock.help.stop" : "dock.help.send");
    parts.send.setAttribute("aria-label", parts.send.title);
    parts.send.classList.toggle("stop", busy);
    parts.head.classList.toggle("work", busy);
    fit();
    mark();
  }
  function setEmpty() {
    parts.body.replaceChildren(h("div", {class: "hp-empty"}, bot("big"), h("p", null, t("dock.help.empty")),
      h("ul", {class: "hp-list"}, EXAMPLES.map((key) => { const row = h("button", {type: "button", class: "hp-row"}, h("span", {class: "t"}, t(key))); row.addEventListener("click", () => ask(t(key))); return h("li", null, row); }))));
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
    const close = h("button", {type: "button", class: "hp-ib", title: t("dock.help.close"), "aria-label": t("dock.help.close")}, uiIcon("x", 15));
    const head = h("div", {class: "hp-head"}, bot(""), h("b", {class: "hp-name"}, t("dock.help.title")), h("span", {class: "grow"}), again, close);
    const body = h("div", {class: "hp-body"});
    const grips = ["n", "s", "e", "w", "ne", "nw", "se", "sw"].map((edge) => h("span", {class: "hp-g hp-g-" + edge, "data-edge": edge, title: t("dock.help.grip")}));
    win = h("section", {class: "hp dock-panel", role: "dialog", "aria-label": t("dock.help.title"), hidden: ""}, head, body, h("div", {class: "hp-ask"}, box, count, send), grips);
    parts = {box, send, count, body, head};
    document.body.append(win);
    box.addEventListener("input", fit);
    box.addEventListener("keydown", (event) => { if (isEnter(event) && !event.shiftKey) { event.preventDefault(); go(); } });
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

  function show(words) {
    if (!win) build();
    win.hidden = false;
    unread = false;
    if (geom) place(geom);
    paint();
    if (typeof words === "string" && words) { parts.box.value = words; fit(); }
    setTimeout(() => parts.box.focus(), 0);
  }
  function hide() {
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
    const first = !talk.length;
    const ex = {q: words, items: [], stage: "opening", running: true, cost: null, error: "", failed: false, lost: false, stopped: false, input: false};
    talk.push(ex);
    misses = 0;
    paint();
    call({op: "ask", words, lang: lang(), fresh: first}).then(() => look(), (error) => {
      ex.running = false; ex.failed = true; ex.error = (error && error.message) || String(error);
      paint();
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
        ex.stage = view.stage || ex.stage;
        ex.input = view.status === "input";
        if (!view.running) {
          ex.running = false; ex.cost = view.cost || null; ex.stage = "";
          if (!ex.items.some((item) => item.k === "text" || item.k === "err")) ex.stopped = true;
          if (!win || win.hidden) unread = true;
        }
      } else if (++misses >= LOST_AFTER) {
        ex.running = false; ex.lost = true;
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
  function reset() {  // start over: the page forgets; the next question opens a fresh chat
    const stopping = running() ? call({op: "stop"}).catch(() => {}) : Promise.resolve();  // the turn is cancelled first: a reset first would leave nothing to stop
    talk.forEach((ex) => { ex.running = false; });
    talk.length = 0;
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
  return {attach, show, hide, toggle, ask: (words) => { show(); ask(words); }, open: show, state: () => ({talk, open: Boolean(win && !win.hidden), watching})};
})();
