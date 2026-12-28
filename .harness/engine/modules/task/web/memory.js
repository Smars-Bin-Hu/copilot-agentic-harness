// The Memory button at the bottom right and the Memory window: Items and Archive. The button is there only while a team folder is set (`DATA.serve.memory`, then Settings says so with `MEMORY.show`).
// `/api/memory` (teamview.py) makes every word and number; it is asked when the window opens, at Refresh and by an act inside the window, never by a timer or a redraw of the board.
// Another computer wrote the memory: all of it is drawn as text. Another file adds a tab with `MEMORY.tab(key, label, draw)`; `draw({view, redraw, reread})` returns [body nodes, foot nodes].
// Needs common.js (h, t, uiIcon, spinner), serve.js (SERVE), dock.js (the buttons it stands with); lobby.js or robot.js for the robot of an empty window.
const MEMORY = (function () {
  Object.assign(UI_ICONS, {
    book: [24, ["M12 6.5C10.2 5 7.5 4.5 3.5 4.5v14c4 0 6.7.5 8.5 2 1.8-1.5 4.5-2 8.5-2v-14c-4 0-6.7.5-8.5 2z", "M12 6.5v14"]],  // the book of the knowledge base (dock.js)
    src1: [16, ["M4 1.8h5.5L12 4.3v9.9H4z", "M9.5 1.8v2.5H12"]],  // one source: one page
    src2: [16, ["M1 1.8h5.5L9 4.3v9.9H1z", "M6.5 1.8v2.5H9", "M11.9 9.6c.1-.9.7-1.4 1.5-1.4s1.5.5 1.5 1.4c0 1.4-2.9 2.7-2.9 4.6h3"]],  // two sources: the page and a small 2
    commit: [16, ["M8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6z", "M1.5 8h3.7M10.8 8h3.7"]],
    pr: [16, ["M4 2.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zM4 5.5v5M4 10.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3z", "M12 10.5a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3zM12 10.5v-4A2.5 2.5 0 0 0 9.5 4H8M9.5 2L7.5 4l2 2"]],
    cal: [16, ["M2.5 3.5h11v10h-11z", "M2.5 6.5h11M5.5 2v3M10.5 2v3"]],
  });
  const BUTTON = ["M6 3.5h12v17l-6-4.2-6 4.2z", "M9.5 8h5M9.5 11.5h5"];  // a bookmark with two lines; 24 box, as the book
  const CHIP = {"work-item": "link", "job-run": "db", "pipeline-run": "play", "pull-request": "pr", commit: "commit", record: "link"};
  const BASIS = {checked: "eye", agreed: "src2", single: "src1"};
  const WAIT = 150;  // ms after the last key before the search is asked

  const ask = (body) => SERVE.post("/api/memory", body).then((data) => data.result);
  const words = (name, values) => t("dock.memory." + name, values);
  const icon = (name, size) => uiIcon(name, size || 14);
  const button = (cls, inside, run, tip) => { const node = h("button", {type: "button", class: cls, title: tip || null}, inside); node.addEventListener("click", run); return node; };
  const fact = (name, text, tip) => h("span", {class: "fact", tabindex: "0", title: tip, "data-keep": "fact:" + name}, icon(name), h("b", null, text));
  const dot = (mark) => h("span", {class: "sdw " + mark.cls}, mark.cls === "done" ? icon("check", 13) : null, mark.word);
  const person = () => h("i", {class: "dr-dot", "aria-hidden": "true"});

  const tabs = [["items", () => words("items"), null], ["archive", () => words("archive"), null]];
  const fresh = () => ({data: null, loading: false, token: 0, asked: 0, kind: "", state: "", month: "", q: "", shown: null, search: false, opened: new Set(), days: new Map(), found: new Map()});
  let win = null;  // {view, stage, foot, chips} while it is open
  let tab = "items", mem = fresh();

  // --- the window -----------------------------------------------------------------------------------------------------------------
  function open(key) {
    if (win) { select(key || tab); return win.view; }
    const stage = h("div", {class: "dr-stage", tabindex: "-1"});
    const foot = h("div", {class: "dr-foot"});
    const shut = h("button", {type: "button", class: "act dr-close"}, words("close"));
    const chips = tabs.map(([name, label]) => button("chip", label(), () => select(name)));
    const view = SERVE.dialog([h("h2", null, t("dock.memory")), h("div", {class: "kb-bar dr-bar"}, h("div", {class: "chips dock-tabs"}, chips)), stage, h("div", {class: "row dr-row"}, foot, shut)]);
    view.box.classList.add("dock-window", "dr-window");
    view.holds = () => false;  // it only reads: nothing here can be lost
    view.onclose = () => { win = null; };
    shut.addEventListener("click", view.close);
    win = {view, stage, foot, chips};
    mem = fresh();
    select(key || "items");
    return view;
  }
  function select(key) {
    tab = tabs.some(([name]) => name === key) ? key : "items";
    win.chips.forEach((node, k) => { node.classList.toggle("on", tabs[k][0] === tab); node.setAttribute("aria-pressed", String(tabs[k][0] === tab)); });
    mem.kind = "";
    win.view.box.setAttribute("data-tab", tab);
    draw();
    win.stage.scrollTop = 0;
  }
  // The control that had the focus keeps it over a redraw; when it is gone the middle of the window gets it. `data-keep` names a control whose words are a value, `data-keep-in` the row it sits in.
  function keep(box, paint, fallback) {
    const was = document.activeElement;
    if (!was || was === box || !box.contains(was)) { paint(); return; }
    const key = (node) => { const row = node.closest("[data-keep-in]"); return [row ? row.getAttribute("data-keep-in") : "", node.getAttribute("data-keep") || node.className.toString().replace(/\bon\b/, "").trim() + "|" + (node.getAttribute("aria-label") || node.textContent)].join("|"); };
    const same = () => [...box.querySelectorAll(was.tagName)].filter((node) => key(node) === key(was));
    const nth = Math.max(0, same().indexOf(was)), name = key(was);
    paint();
    const to = was.isConnected && box.contains(was) ? was : [...box.querySelectorAll(was.tagName)].filter((node) => key(node) === name)[nth];
    const node = to && to.getClientRects().length ? to : fallback;
    if (document.activeElement !== node) node.focus({preventScroll: true});
  }
  function draw() {
    if (!win) return;
    const {view, stage, foot} = win;
    const added = tabs.find(([name]) => name === tab)[2];
    keep(view.box, () => {
      const [body, buttons] = added ? added({view, redraw: draw, reread}) : [itemsNodes(), []];
      stage.replaceChildren(...body.flat().filter(Boolean));
      foot.replaceChildren(...buttons);
    }, stage);
  }
  const reread = () => { mem.data = null; mem.token++; mem.loading = false; };

  // --- Items and Archive ----------------------------------------------------------------------------------------------------------
  const query = (full) => ({do: "list", tab, state: tab === "archive" ? "" : mem.state, month: tab === "archive" ? mem.month : "", kind: mem.kind, q: mem.q, full});
  const key = (body) => mem.token + JSON.stringify({...body, full: null});
  function load() {
    const mine = ++mem.token, body = query(true);
    mem.loading = true;
    ask(body).then((found) => {
      if (mine !== mem.token) return;
      mem.loading = false;
      mem.data = found;
      mem.found.clear();
      mem.shown = found.counts ? {key: key(body), counts: found.counts} : null;
      draw();
    }, (error) => { if (mine !== mem.token) return; mem.loading = false; mem.data = {error: {words: error.message || String(error)}}; draw(); });
  }
  function openTask(name) {
    win.view.close();
    if (typeof TASKWIN !== "undefined" && TASKWIN.open && !document.documentElement.classList.contains("en-open")) TASKWIN.open(name);  // under the start screen the window would not be seen: the task's page, as the search does
    else location.assign("/task/" + encodeURIComponent(name));
  }
  function chip(c) {
    const inside = [c.kind === "task" ? person() : icon(CHIP[c.kind], 13), h("span", null, c.words)];
    const attrs = {class: "dr-src dr-k-" + c.kind, title: c.tip, "data-keep": "src:" + c.words};
    if (c.task) { const node = button(attrs.class + " dr-link", inside, () => openTask(c.task), c.tip); node.setAttribute("data-keep", attrs["data-keep"]); return node; }
    if (/^https?:\/\//i.test(c.url)) return h("a", {...attrs, class: attrs.class + " dr-link", href: c.url, target: "_blank", rel: "noopener noreferrer"}, inside);
    return h("span", {...attrs, tabindex: "0"}, inside);
  }
  // a sentence: date, the state when it changed, the text; under it one chip a source
  const sentence = (one) => h("li", {class: "dr-entry"}, h("span", {class: "dr-date"}, one.at),
    h("span", {class: "dr-text"}, one.mark ? [dot(one.mark), " "] : null, one.text), h("div", {class: "dr-srcs"}, one.chips.map(chip)));
  // an item that was just opened, or its day, is brought into view inside the window; one taller than the window shows its head
  const row = (id) => win && [...win.stage.querySelectorAll(".dr-item")].find((one) => one.getAttribute("data-id") === id);
  function reveal(id) {
    const node = row(id);
    if (!node) return;
    const r = node.getBoundingClientRect(), box = win.stage.getBoundingClientRect();
    if (r.bottom > box.bottom) win.stage.scrollTop += Math.min(r.bottom - box.bottom, r.top - box.top);
    else if (r.top < box.top) win.stage.scrollTop -= box.top - r.top;
  }
  // the item on a day: the control on the id line, and what stands under it instead of the log
  function dayParts(item) {
    const on = mem.days.has(item.id);
    const toggle = h("button", {type: "button", class: "ibtn line dr-onday", title: words("onday"), "aria-label": words("onday"), "aria-expanded": String(on), "data-keep": "onday"}, icon("cal", 16));
    const focusOn = (cls) => { const node = row(item.id) && row(item.id).querySelector(cls); if (node) node.focus(); };
    const leave = () => { mem.days.delete(item.id); draw(); focusOn(".dr-onday"); };
    toggle.addEventListener("click", () => { if (on) { leave(); return; } mem.days.set(item.id, "7d"); draw(); focusOn(".dr-day-in"); reveal(item.id); });
    if (!on) return {controls: [toggle], body: null};
    const body = h("div", {class: "dr-day"});
    const input = h("input", {type: "date", class: "dr-day-in", "aria-label": words("day"), "data-keep": "day"});
    const paint = (found) => {
      const day = found.day;
      if (!day) { body.replaceChildren(h("p", {class: "dr-why dr-nothing", role: "status"}, found.gone || found.error)); return; }
      if (input.max !== day.max) input.max = day.max;  // set again, it rebuilds the field and the typing loses its place
      if (input.value !== day.day) input.value = day.day;
      if (day.none) {
        body.replaceChildren(h("p", {class: "dr-why dr-nothing", role: "status"}, day.none),
          ...(day.first ? [button("dr-link dr-more dr-first", day.first.words, () => { set(day.first.day); input.focus(); })] : []));
        return;
      }
      body.replaceChildren(
        h("p", {class: "dr-dayhead", role: "status"}, h("span", {class: "dr-dayname", tabindex: "0", title: day.tip, "data-keep": "dayname"}, day.title), day.state ? dot(day.state) : null),
        h("ul", {class: "dr-log"}, sentence(day.line)),
        ...(day.since.length ? [h("p", {class: "dr-since"}, icon("list", 14), h("span", null, day.since_title), h("b", null, day.since_n)), h("ul", {class: "dr-log"}, day.since.map(sentence))]
          : [h("p", {class: "dr-why dr-nothing"}, day.since_none)]));
    };
    // a new day changes only what is under the id line: the field stays the same node, so typing in it goes on
    const show = () => {
      const at = mem.days.get(item.id), name = mem.token + "|" + item.id + "|" + at;
      if (mem.found.has(name)) { paint(mem.found.get(name)); return; }
      ask({do: "one", id: item.id, at}).then((found) => { mem.found.set(name, found); if (mem.days.get(item.id) === at) { paint(found); reveal(item.id); } },
        (error) => paint({error: error.message || String(error)}));
    };
    const set = (day) => { mem.days.set(item.id, day); show(); };
    input.addEventListener("change", () => { if (input.value >= "2000") set(input.value); });  // a year half typed is not a day
    input.addEventListener("keydown", (event) => { if (event.key !== "Escape") return; event.preventDefault(); event.stopPropagation(); leave(); });
    const now = button("act dr-now", words("now"), leave);
    show();
    return {controls: [input, now, toggle], body};
  }
  function itemNode(item) {
    const opened = mem.opened.has(item.id);
    const toggle = () => { const was = mem.opened.has(item.id); if (was) mem.opened.delete(item.id); else mem.opened.add(item.id); draw(); if (!was) reveal(item.id); };
    const title = h("button", {type: "button", class: "dr-title", "aria-expanded": String(opened), "data-keep": "item"}, item.title);
    title.addEventListener("click", toggle);
    const mark = item.basis ? h("span", {class: "dr-basis", role: "img", tabindex: "0", title: item.why, "aria-label": item.basis_word, "data-keep": "basis"}, icon(BASIS[item.basis], 15),
      opened ? h("span", {class: "dr-basis-w"}, item.basis_word) : null) : h("span", {class: "dr-basis"});
    const head = h("div", {class: "dr-ihead"}, h("span", {class: "dr-state"}, item.word ? dot(item) : null), title, h("span", {class: "dr-date"}, item.updated),
      h("span", {class: "dr-who"}, item.who.map((name) => h("span", {class: "dr-person"}, person(), name))), mark);
    head.addEventListener("click", (event) => { if (!event.target.closest("button,[tabindex]")) toggle(); });
    let more = null;
    if (opened) {
      const day = dayParts(item);
      const tags = [item.domain.map((name) => h("span", {class: "dr-tag", tabindex: "0", title: item.domain_tip, "data-keep": "domain:" + name}, icon("book", 13), name)),
        item.where ? h("span", {class: "dr-tag"}, icon("db", 13), item.where) : [], item.links.map((name) => h("span", {class: "dr-tag"}, icon("link", 13), name))].flat();
      more = h("div", {class: "dr-open"},
        h("div", {class: "dr-idline"}, h("code", {class: "dr-id"}, item.id), h("span", {class: "dr-dayctl"}, day.controls)),
        day.body || [h("ul", {class: "dr-log"}, item.log.map(sentence)), item.waiting ? h("p", {class: "dr-line2"}, item.waiting) : null, item.next ? h("p", {class: "dr-line2"}, item.next) : null],
        tags.length ? h("p", {class: "dr-tags"}, tags) : null);
    }
    return h("div", {class: "dr-item" + (opened ? " dr-is-open" : ""), role: "listitem", "data-keep-in": item.id, "data-id": item.id}, head, more);
  }
  function refresh() {
    return h("span", {class: "dr-refresh"}, (() => { const node = button("ibtn line", icon("again", 16), load, words("refresh.tip")); node.setAttribute("aria-label", words("refresh")); node.setAttribute("data-keep", "refresh"); return node; })());
  }
  const readAt = (head) => h("span", {class: "dr-read", tabindex: "0", title: head.read_tip, "data-keep": "read"}, head.read);
  const partLine = (text) => h("p", {class: "dr-part", role: "status"}, icon("clock", 14), h("span", null, text));
  function robot(pose) {
    if (typeof Lobby !== "undefined") return h("span", {class: "br-av big", "aria-hidden": "true"}, Lobby.robot(pose, "", "0"));
    return h("span", {class: "dr-bot" + (pose === "err" ? " dr-bot-err" : ""), "aria-hidden": "true"}, typeof ROBOT !== "undefined" ? ROBOT.svg() : null);
  }
  const empty = (pose, text, sub, more) => h("div", {class: "br-empty dr-empty"}, robot(pose), h("p", null, text), sub ? h("div", {class: "dr-why"}, sub) : null, more || null);
  function itemsNodes() {
    const d = mem.data;
    if (!d) { if (!mem.loading) load(); return [h("div", {class: "dr-reading", role: "status"}, spinner(), " " + words("reading"))]; }
    if (d.off) return [h("p", {class: "dr-why dr-nomatch"}, d.off)];  // the team folder was cleared elsewhere
    if (d.syncing) return [h("div", {class: "dr-pub"}, h("p", {class: "dr-part", role: "status"}, icon("clock", 14), h("span", null, d.syncing)), h("span", {class: "dr-again"}, readAt(d.head), refresh()))];
    // one Refresh: the button of the error itself; the system's own words are one fold down
    if (d.error) return [d.head ? h("div", {class: "dr-pub"}, readAt(d.head)) : null, empty("err", d.error.words, null, h("div", {class: "dr-errmore"}, button("act", words("refresh"), load),
      d.error.why ? h("details", {class: "dr-raw"}, h("summary", {"data-keep": "raw"}, words("details")), h("p", null, d.error.why)) : null))];
    if (d.empty) return [h("div", {class: "dr-pub"}, readAt(d.head), refresh()), empty("idle", d.empty.words, d.empty.sub)];
    const old = tab === "archive", head = d.head;
    const pub = h("div", {class: "dr-pub"}, fact("clock", head.published, head.published_tip), h("span", {class: "fact"}, person(), h("b", null, head.by)),
      fact("list", old ? d.archive.count : d.count, old ? head.archive_tip : head.items_tip), readAt(head), refresh());
    const part = d.stale ? partLine(d.stale) : null;
    if (old && !d.archive.items.length) return [pub, part, empty("idle", words("noarchive"))];
    if (d.bare) return [pub, part, h("p", {class: "dr-why dr-nomatch"}, d.bare)];
    const list = h("div", {class: "dr-lines", role: "list"}), more = h("div", {class: "dr-morebox"});
    const numbers = new Map();
    const shownKinds = mem.shown ? mem.shown.counts.kinds : d.counts.kinds;
    const kinds = h("div", {class: "lb-seg dr-kinds", role: "group", "aria-label": words("kind")}, shownKinds.map((kind) => {
      const n = h("span", {class: "dr-n"}, kind.n), node = button(mem.kind === kind.key ? "on" : "", [kind.name, n], () => { mem.kind = kind.key; draw(); });
      numbers.set(kind.key, n);
      node.setAttribute("aria-pressed", String(mem.kind === kind.key));
      node.setAttribute("data-keep", "kind:" + kind.key);
      return node;
    }));
    const byId = new Map((old ? d.archive.items : d.items).map((item) => [item.id, item]));
    const paint = (counts) => {
      for (const kind of counts.kinds) numbers.get(kind.key).textContent = kind.n;
      const shown = counts.ids.map((id) => byId.get(id)).filter(Boolean);
      list.replaceChildren(...(shown.length ? shown.map(itemNode) : mem.q.trim() || mem.kind || mem.state ? [h("p", {class: "dr-why dr-nomatch"}, words("nomatch"))] : []));
      more.replaceChildren(...(counts.more ? [button("dr-link dr-more", counts.more.words, () => { mem.month = ""; if (counts.more.to === "archive") select("archive"); else draw(); })] : []));
    };
    const fill = () => {
      const body = query(false), name = key(body), mine = ++mem.asked;
      if (mem.shown && mem.shown.key === name) { paint(mem.shown.counts); return; }  // the same question: drawn at once, so a redraw keeps the focus
      ask(body).then((found) => { if (mine !== mem.asked || !found.counts) return; mem.shown = {key: name, counts: found.counts}; if (list.isConnected) paint(found.counts); },
        (error) => { if (mine === mem.asked) list.replaceChildren(h("p", {class: "bad"}, error.message || String(error))); });
    };
    fill();
    const pick = h("select", {class: "dr-select", "aria-label": words(old ? "month" : "state"), "data-keep": "pick"}, old ? d.archive.months.map((one) => h("option", {value: one.id}, one.name)) : d.states.map((one) => h("option", {value: one.key}, one.name)));
    pick.value = old ? mem.month : mem.state;
    pick.addEventListener("change", () => { if (old) mem.month = pick.value; else mem.state = pick.value; draw(); });
    const input = h("input", {type: "search", class: "search", placeholder: words("search.items"), "aria-label": words("search.items"), "data-keep": "q"});
    input.value = mem.q;
    let typing = 0;
    input.addEventListener("input", () => { mem.q = input.value; clearTimeout(typing); typing = setTimeout(fill, WAIT); });
    const srch = h("span", {class: "dr-srch", hidden: mem.search ? null : ""}, icon("search", 14), input);
    const lens = h("button", {type: "button", class: "ibtn line dr-lens", "aria-label": words("search"), title: words("search.items"), "aria-expanded": String(mem.search), "data-keep": "lens"}, icon("search", 16));
    lens.addEventListener("click", () => { mem.search = !mem.search; srch.hidden = !mem.search; lens.setAttribute("aria-expanded", String(mem.search)); if (mem.search) input.focus(); else { mem.q = input.value = ""; fill(); } });
    return [pub, part, h("div", {class: "dr-tools"}, kinds, h("div", {class: "dr-find"}, pick, lens, srch)), list, more];
  }

  // --- the button -----------------------------------------------------------------------------------------------------------------
  // It and the room it needs (html.dr-on, memory.css) are there only while a team folder is set.
  function show(on) {
    document.documentElement.classList.toggle("dr-on", Boolean(on));
    const node = document.querySelector(".dr-dock");
    if (!on) { if (node) node.remove(); return; }
    if (node) return;
    const NS = "http://www.w3.org/2000/svg", svg = document.createElementNS(NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    for (const d of BUTTON) { const path = document.createElementNS(NS, "path"); path.setAttribute("d", d); svg.append(path); }
    const made = h("button", {type: "button", class: "dock-btn dock-icon dr-dock", "aria-label": t("dock.memory"), title: t("dock.memory")});
    made.append(svg);
    made.addEventListener("click", () => open());
    const book = document.querySelector(".dock-book");
    if (book) book.before(made); else document.body.append(made);
  }
  function addTab(name, label, paint) { tabs.push([name, () => label, paint]); }

  if (typeof DATA !== "undefined" && DATA.serve) show(DATA.serve.memory);
  return {show, open, tab: addTab};
})();
