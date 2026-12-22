// The task window of the served board (1.8.36): a click on a task in Lobby or List opens its page in a window over the board, not in place of it.
// One window, a tab per task (taskframes.js: a hidden tab keeps its page and asks nothing; past six loaded pages the one seen longest ago unloads).
// 1.9 front-end rework (F11, F19, F20): the tabs are a vertical rail of robot avatars on the window's left edge. The Super pane (workbench.js, `pin`) is pinned on top: a square dark robot head,
// a bit bigger, a line under it; then one round robot per open task (the ring is its state: amber waits, green working, red failed, grey quiet; an amber dot: it waits for you). The name, the state
// and "Delete closes it" are in the hover card; a small x on the avatar closes it. A window 640 px wide or more shows avatar + name. Arrow keys walk the rail, Delete closes the task tab in focus.
// The rail's top holds the window's controls in one group (F29): minimize (a narrow screen: a back arrow, the board again), Float / Split, Maximize or Restore, Open in its own browser tab, Close (every tab).
// It opens as a split (one side of the screen, the board on the other; see `layout`); float makes it a floating window: the rail drags it, the bottom right corner sizes it; a sheet over the page while dragging keeps the frames from taking the pointer. Narrower than 700 px it always fills the screen.
// Kept in localStorage: the tabs, the active one (or Super), split or float, the share of the split, the place and size, maximized, shown. After a reload a task window comes back minimized and loads nothing until it is shown;
// one that showed Super comes back open (Super has no frame to load).
// Filling the screen, it hides the board's fixed controls (the account pill, the gear, the dock); they come back when it is smaller or minimized.
// Nothing is built before the first open, a restored strip or the pin: the board opens as fast as before.
// Needs common.js (h, t) and taskframes.js, robot.js for the avatars (a plain dot without it); board.js calls TASKWIN.open(name) and TASKWIN.warm(name), and sets window.EMBED_HOST (desk.js asks it for a link inside a frame).
"use strict";

const TASKWIN = (function () {
  const KEY = "harness.board.taskwin";
  const MIN_W = 420, MIN_H = 260;
  const WIDE_RAIL = 640;  // the window this wide or wider (a 50 % split of a 1400 px screen shows names): the rail shows avatar + name
  let ui = null, frames = null, pinned = null;
  const state = {tabs: [], at: "", rect: null, max: false, min: false, sup: false, shown: false, more: false};  // `more`: the rail shows every task (a click on "n more"); not kept
  const load = () => { try { Object.assign(state, JSON.parse(localStorage.getItem(KEY) || "{}")); } catch (error) { /* start empty */ } };
  const save = () => {
    if (frames) { state.tabs = frames.names(); state.at = frames.active(); }
    state.shown = Boolean(ui && !ui.win.hidden);
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (error) { /* a convenience only */ }
  };
  const narrow = () => innerWidth < 700;
  const superOn = () => Boolean(pinned && state.sup);
  // 1.9.2 (U17): the window is one step of the browser's history, so Back from an open window folds it (the list is there again) instead of leaving the board. One entry (`{tw: 1}`) while the window is shown:
  // pushed when it shows, taken back by `history.back()` when the person folds or closes it some other way (`swallow`: that popstate is ours). A reload keeps the entry (the state stays), it is not pushed twice.
  let pushed = false, swallow = false;
  const stepIn = () => {
    if (pushed || typeof history === "undefined" || !history.pushState) return;
    pushed = true;
    if (!(history.state && history.state.tw)) { try { history.pushState({tw: 1}, ""); } catch (error) { pushed = false; } }
  };
  const stepOut = () => {
    if (!pushed) return;
    pushed = false;
    if (history.state && history.state.tw) { swallow = true; try { history.back(); } catch (error) { swallow = false; } }
  };
  if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("popstate", () => {
    if (swallow) { swallow = false; return; }
    if (!pushed || !ui || ui.win.hidden) { pushed = false; return; }
    pushed = false;  // the entry is gone: the window folds without going back once more
    minimize();
  });
  // A window that fills the screen (maximized, or a narrow screen) hides the board's fixed controls, as the workbench did (taskwin.css `html.tw-full`): the account pill would cover its buttons.
  // Split (1.8.36, the default): the window takes one side of the screen and the board keeps the other (taskwin.css `html.tw-split`): the right half of a wide window,
  // the bottom half of a tall one. The divider sets the share (state.ratio, kept); the board keeps BOARD_MIN at least. Float makes it a floating window, split again (state.mode, kept).
  // `layout` sets the classes and the size after every change: the window shown, split or float, maximized, minimized, a resize of the browser window.
  const BOARD_MIN = 560, SPLIT_MIN = 360;  // narrower, the board's own blocks (laid out for the window, not for their side) fall apart
  let barTries = 0;
  function layout() {
    const root = document.documentElement;
    const shown = Boolean(ui && !ui.win.hidden);
    const tall = innerWidth < innerHeight;
    const room = tall ? innerHeight : innerWidth;
    const on = shown && state.mode !== "float" && !state.max && !narrow() && room >= BOARD_MIN + SPLIT_MIN;  // too little room for both: it floats this time (the choice stays split)
    const ratio = typeof state.ratio === "number" && state.ratio > 0 && state.ratio < 1 ? state.ratio : 0.5;
    const bar = document.querySelector(".br-top");
    root.style.setProperty("--bar-h", (on && bar ? Math.round(bar.getBoundingClientRect().height) : 0) + "px");  // 1.9.5 (layout B): the split window starts under the top bar
    if (on && !(bar && bar.getBoundingClientRect().height) && barTries < 120) { barTries += 1; requestAnimationFrame(layout); }  // 1.10: a window restored at a reload is laid out before the top bar is drawn: it covered the bar (and the Super button) until the next resize
    root.style.setProperty("--tw-sp", Math.round(Math.max(SPLIT_MIN, Math.min(room - BOARD_MIN, room * ratio))) + "px");
    root.classList.toggle("tw-split", on);
    root.classList.toggle("tw-tall", tall);
    root.classList.toggle("tw-full", shown && (state.max || narrow()));
    if (!ui) return;
    ui.win.classList.toggle("split", on);
    ui.divider.hidden = !on;
    const float = state.mode === "float";
    ui.mode.replaceChildren(icon(float ? "split" : "float"));
    ui.mode.title = t(float ? "board.win.split" : "board.win.float");
    ui.mode.setAttribute("aria-label", ui.mode.title);
    ui.back.replaceChildren(icon(narrow() ? "back" : "fold"));
    ui.back.title = t(narrow() ? "board.win.back" : "board.win.min");
    ui.back.setAttribute("aria-label", ui.back.title);
    wide();
  }
  const full = layout;
  // The rail shows names when the window is wide enough (F11); measured, not guessed from the screen: a split can be narrow on a wide screen.
  function wide() { if (ui) ui.win.classList.toggle("tw-wide", !ui.win.hidden && ui.win.getBoundingClientRect().width >= WIDE_RAIL); }

  // The small line icons of the rail (16 px, the colour of the text).
  const ICONS = {
    fold: [["path", {d: "M6 3.5l4.5 4.5L6 12.5"}]],
    back: [["path", {d: "M10 3.5L5.5 8l4.5 4.5"}]],
    out: [["path", {d: "M9 3h4v4M13 3L7.5 8.5M11.5 9.5V13H3V4.5h3.5"}]],
    float: [["rect", {x: 2.5, y: 4.5, width: 8, height: 8, rx: 1.5}], ["path", {d: "M5.5 2.5h8v8"}]],
    split: [["rect", {x: 2, y: 3, width: 12, height: 10, rx: 1.5}], ["path", {d: "M9 3v10"}]],
    max: [["rect", {x: 3, y: 3, width: 10, height: 10, rx: 1.5}]],
    restore: [["rect", {x: 2.5, y: 5, width: 8.5, height: 8.5, rx: 1.5}], ["path", {d: "M5 5V2.5h8.5V11H11"}]],
    close: [["path", {d: "M4 4l8 8M12 4l-8 8"}]],
    shield: [["path", {d: "M8 1.8l5.3 2v4.1c0 3-2.3 5.4-5.3 6.3-3-.9-5.3-3.3-5.3-6.3V3.8z"}]],  // 1.9.5: a call held for the person's approval
    check: [["path", {d: "M3.5 8.5l3 3 6-7"}]],
    more: [["path", {d: "M4 6l4 4 4-4"}]],
    fewer: [["path", {d: "M4 10l4-4 4 4"}]],
  };
  const icon = (name) => lineSvg(ICONS[name] || ICONS.close);
  const button = (cls, title, name) => h("button", {type: "button", class: "tw-b " + cls, title, "aria-label": title}, icon(name));

  // A robot head in a ring: the avatar of a task on the rail. Without robot.js, a dot.
  function head() { return typeof ROBOT !== "undefined" ? ROBOT.svg({head: true}) : h("i", {class: "tw-dot"}); }
  // The state of a task as the rail draws it, from the board's own rows (the store; or the rows the Super pane gives, `TASKWIN.rows`).
  let rowsOf = null;
  function rowOf(name) {
    if (typeof STORE !== "undefined" && STORE.on()) { const row = STORE.get(name); if (row) return row; }
    const rows = rowsOf ? rowsOf() || [] : [];
    return rows.find((row) => row && (row.name === name || row.task === name)) || null;
  }
  // 1.9.5: the state of a task as the rail draws it: one colour for each, the list row's (work green, wait amber, held amber with a small shield, stop red, done grey with a tick, paused grey dashed, start / idle grey dotted).
  // `kind` is one of LEGEND, or start / idle. The legend is in the hover, not on the surface.
  const LEGEND = ["work", "wait", "held", "stop", "done", "paused"];
  const KIND_WORD = {work: "board.win.rail.s.work", wait: "board.win.rail.s.wait", held: "board.win.rail.s.held", stop: "board.win.rail.s.stop", done: "board.win.rail.s.done", paused: "board.win.rail.s.paused", start: "board.win.rail.s.start", idle: "board.win.rail.s.idle"};  // literal keys: the message tests find every key a page names
  function lookOf(row) {  // {kind, word, waits: seconds or null, why}; 1.9.2 (U8): the row's own state and its one word (common.js stateInfo), as the list says it
    if (!row) return {kind: "idle", word: stateWord("quiet"), waits: null, why: ""};
    const info = stateInfo(STATEV.take(row), true);
    const guard = row.status === "open" && row.chat && row.chat.guard;
    if (guard && ["lost", "unjudged"].includes(guard.state)) return {kind: "stop", word: stateWord("error"), waits: null, why: guard.reason || ""};
    if (info.state === "error" || info.state === "broken") return {kind: "stop", word: info.word, waits: null, why: ""};
    if (row.status === "open" && info.state === "waiting") {
      const why = info.promoted ? info.long : whyWord(row.waiting_why, row.promoted_wait, row.waiting_kind);
      return {kind: heldCall(row) ? "held" : "wait", word: info.word, waits: typeof row.waited_s === "number" ? row.waited_s : null, why};
    }
    if (row.status === "closed" || info.state === "closed") return {kind: "done", word: stateWord("closed"), waits: null, why: ""};
    if (info.state === "working") return {kind: info.starting ? "start" : "work", word: info.word, waits: null, why: info.starting ? t(KIND_WORD.start) : ""};
    if (info.state === "paused") return {kind: "paused", word: info.word, waits: null, why: ""};
    return {kind: "idle", word: info.word, waits: null, why: ""};
  }
  const short = (seconds) => (seconds < 3600 ? t("board.win.rail.short.m", {n: Math.max(1, Math.floor(seconds / 60))}) : t("board.win.rail.short.h", {n: Math.floor(seconds / 3600)}));
  // The hover card of a task's avatar: its full name, its state word (how long it waits, and why), then the legend of the colours, the one of this task in bold; how to close it last.
  function tipOf(name, look) {
    const row = rowOf(name), shown = row ? shownName(row) : name;
    const said = [look.word, look.waits !== null && (look.kind === "wait" || look.kind === "held") ? clock(look.waits) : "", look.why].filter(Boolean);
    const legend = h("div", {class: "tw-leg"}, ...LEGEND.map((kind) => h("span", {class: "tw-lg k-" + kind + (kind === look.kind ? " cur" : "")}, h("i"), t(KIND_WORD[kind]))));
    return h("div", {class: "tw-tip"}, h("b", null, shown), shown !== name ? h("div", {class: "tw-tip-sub"}, name) : null, h("div", null, said.join(" \u00b7 ")), look.kind === "idle" || look.kind === "start" ? null : legend, h("div", {class: "tw-tip-sub"}, t("board.win.rail.close")));
  }
  function decorate(tab) {  // taskframes.js made the tab: the avatar, the name, the small x on the avatar
    const av = h("span", {class: "tw-av", "aria-hidden": "true"}, head(), h("i", {class: "tw-wd"}), h("i", {class: "tw-mk"}));
    tab.label.replaceChildren(av, h("span", {class: "tw-tab-t"}, (rowOf(tab.name) ? shownName(rowOf(tab.name)) : tab.name)), h("span", {class: "tw-tm"}));
    tab.label.setAttribute("aria-label", rowOf(tab.name) ? shownName(rowOf(tab.name)) : tab.name);
    tab.x.replaceChildren(icon("close"));
    tab.node.dataset.task = tab.name;
    paintTab(tab.node);
  }
  const MARK = {held: "shield", stop: "close", done: "check"};
  function paintTab(node) {
    const name = node.dataset.task, look = lookOf(rowOf(name)), label = node.querySelector(".tw-tab-n");
    node.dataset.k = look.kind;
    if (!label) return;
    const row = rowOf(name), shown = row ? shownName(row) : name, text = label.querySelector(".tw-tab-t");  // 1.9.7 (A6): the name on the rail is the display name, and follows a Rename without a reload
    if (text && text.textContent !== shown) text.textContent = shown;
    if (label.getAttribute("aria-label") !== shown) label.setAttribute("aria-label", shown);
    if (!label.hasAttribute("data-tip")) { label.setAttribute("data-tip", "rail"); label.removeAttribute("title"); }
    label._tip = () => tipOf(name, lookOf(rowOf(name)));
    const mark = label.querySelector(".tw-mk");
    if (mark && mark.dataset.k !== (MARK[look.kind] || "")) { mark.dataset.k = MARK[look.kind] || ""; mark.replaceChildren(...(MARK[look.kind] ? [icon(MARK[look.kind])] : [])); }
    const tm = label.querySelector(".tw-tm");
    if (tm) tm.textContent = (look.kind === "wait" || look.kind === "held") && look.waits !== null && look.waits >= 60 ? short(look.waits) : "";
  }
  function paintRail() {
    if (!ui) return;
    for (const node of ui.tabs.children) if (node.dataset.task) paintTab(node);
    for (const chip of ui.chips.children) { const row = chip.title && rowOf(chip.title), span = chip.firstChild; if (row && span && span.textContent !== shownName(row)) span.textContent = shownName(row); }  // the narrow chips too (1.9.7, A6)
    if (pinned) {
      const look = pinned.look ? pinned.look() : {kind: "work", tip: ""};
      ui.sup.dataset.k = look.kind;
      ui.sup.title = look.tip || t("super.name");
    }
    fitRail();
  }
  // 1.9.5: a rail with more tasks than fit shows the first ones and "n more" with one dot of each state that is hidden; a click shows them all (the rail scrolls), a second one folds it. The task in front is always shown.
  const TAB_GAP = 2;
  function fitRail() {
    if (!ui) return;
    const tabs = [...ui.tabs.children].filter((node) => node.dataset.task);
    const more = ui.more;
    const free = () => ui.list.clientHeight - ui.supSlot.offsetHeight - (ui.sep.hidden ? 0 : ui.sep.offsetHeight + 12) - 8;
    let hidden = [];
    if (!state.more && tabs.length > 4 && ui.list.clientHeight > 0) {
      for (const node of tabs) node.hidden = false;
      const one = tabs[0].offsetHeight + TAB_GAP;
      const room = free() - 34;  // the more line
      const fit = Math.max(3, Math.floor(room / Math.max(one, 24)));
      if (tabs.length > fit) {
        const front = frames ? frames.active() : "";
        const show = new Set(tabs.slice(0, fit).map((node) => node.dataset.task));
        if (front && !show.has(front)) { show.delete([...show].pop()); show.add(front); }
        hidden = tabs.filter((node) => !show.has(node.dataset.task));
      }
    }
    for (const node of tabs) node.hidden = hidden.includes(node);
    const open = state.more && tabs.length > 4 && ui.list.scrollHeight > ui.list.clientHeight + 1;
    more.hidden = !(hidden.length || open);
    if (more.hidden) return;
    const counts = new Map();
    for (const node of hidden) counts.set(node.dataset.k, (counts.get(node.dataset.k) || 0) + 1);
    more.classList.toggle("is-open", !hidden.length);
    more.replaceChildren(icon(hidden.length ? "more" : "fewer"), ...(hidden.length ? [h("span", {class: "tw-more-n"}, String(hidden.length))] : []), h("span", {class: "tw-more-t"}, hidden.length ? t("board.win.rail.more", {n: hidden.length}) : t("board.win.rail.fewer")),
      ...(hidden.length ? [h("span", {class: "tw-dd"}, ...[...counts.keys()].map((kind) => h("i", {class: "k-" + kind})))] : []));
    more.setAttribute("aria-label", hidden.length ? t("board.win.rail.more", {n: hidden.length}) : t("board.win.rail.fewer"));
    more.setAttribute("data-tip", "more");
    more._tip = () => (hidden.length ? h("div", {class: "tw-tip"}, ...[...counts].map(([kind, n]) => h("div", {class: "tw-lg k-" + kind}, h("i"), n + " \u00b7 " + t(KIND_WORD[kind]))), h("div", {class: "tw-tip-sub"}, t("board.win.rail.more.tip"))) : t("board.win.rail.fewer.tip"));
  }

  function defaultRect() {
    const w = Math.max(MIN_W, Math.min(1100, Math.round(innerWidth * 0.68)));
    return {x: Math.max(0, innerWidth - w - 76), y: 70, w, h: Math.max(MIN_H, innerHeight - 140)};  // clear of the dock's column at the right edge
  }
  function place() {  // the whole window stays on the screen: its buttons and its corner can always be reached
    const r = state.rect || defaultRect();
    r.w = Math.max(Math.min(MIN_W, innerWidth), Math.min(r.w, innerWidth));
    r.h = Math.max(Math.min(MIN_H, innerHeight), Math.min(r.h, innerHeight));
    r.x = Math.max(0, Math.min(innerWidth - r.w, r.x));
    r.y = Math.max(0, Math.min(innerHeight - r.h, r.y));
    state.rect = r;
    Object.assign(ui.win.style, {left: r.x + "px", top: r.y + "px", width: r.w + "px", height: r.h + "px"});
  }

  function build() {
    if (ui) return;
    const tabs = h("div", {class: "tw-tabs", role: "tablist", "aria-orientation": "vertical", "aria-label": t("board.win.rail")});
    const back = button("tw-back", t("board.win.min"), "fold");
    const supSlot = h("div", {class: "tw-supslot"});
    const sep = h("i", {class: "tw-rsep", "aria-hidden": "true", hidden: ""});
    const more = h("button", {type: "button", class: "tw-more", hidden: ""});  // 1.9.5: "n more" under the first tasks of a long rail
    more.addEventListener("click", () => { state.more = !state.more; fitRail(); });
    const list = h("div", {class: "tw-rlist"}, supSlot, sep, tabs, more);
    const out = h("a", {class: "tw-b tw-out", href: "#", target: "_blank", rel: "noopener", title: t("board.win.out"), "aria-label": t("board.win.out")}, icon("out"));
    const max = button("tw-max-b", t("board.win.max"), "max");
    const mode = button("tw-mode", t("board.win.float"), "float");
    const close = button("tw-close", t("board.win.close"), "close");
    // F29 (round 3): the window's controls are in one place, top left above Super: fold, float or split, maximize, the task in its own tab, close. A narrow rail stacks them, a wide one lines them up.
    const rail = h("nav", {class: "tw-rail", "aria-label": t("board.win.label")}, h("div", {class: "tw-rtop tw-btns", role: "toolbar", "aria-label": t("board.win.label")}, back, mode, max, out, close), list);
    const body = h("div", {class: "tw-body"});
    const grip = h("span", {class: "tw-grip", title: t("board.win.size")});
    const win = h("div", {class: "tw", role: "dialog", "aria-label": t("board.win.label"), hidden: ""}, rail, h("div", {class: "tw-main"}, body), grip);
    const chips = h("div", {class: "tw-chips"});
    const up = button("tw-up", t("board.win.up"), "max");
    up.replaceChildren("▴");
    const stripX = button("tw-close", t("board.win.close"), "close");
    const strip = h("div", {class: "tw-strip", hidden: ""}, up, chips, stripX);
    const divider = h("div", {class: "tw-div", role: "separator", title: t("board.win.divider"), "aria-label": t("board.win.divider"), hidden: ""});
    // The Super pane's place on the rail (pin): a button that is hidden until something is pinned.
    const sup = h("button", {type: "button", class: "tw-sup", role: "tab", "aria-selected": "false", "aria-label": t("super.name"), hidden: ""},
      h("span", {class: "tw-sav face-super", "aria-hidden": "true"}, head(), h("i", {class: "tw-wd"})), h("span", {class: "tw-tab-t"}, t("board.win.rail.super")));  // 1.9.9: the super agent's light face (robot.css)
    supSlot.append(sup);
    ui = {win, rail, tabs, body, out, max, mode, back, divider, strip, chips, sup, sep, list, more, supSlot};
    frames = TASKFRAMES.create({tabs, frames: body, prefix: "tw", title: (name) => t("super.wb.task.frame", {name}), changed, decorate,
      closed: () => { if (!frames.count()) { if (pinned) selectSuper(); else closeAll(); } else save(); }});
    back.addEventListener("click", minimize);
    sup.addEventListener("click", () => selectSuper());
    mode.addEventListener("click", () => { state.mode = state.mode === "float" ? "split" : "float"; if (state.mode === "float") place(); layout(); save(); });
    divider.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const tall = innerWidth < innerHeight, room = tall ? innerHeight : innerWidth;
      const start = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--tw-sp")) || room / 2;
      drag(event, (dx, dy) => { state.ratio = Math.max(0.05, Math.min(0.95, (start - (tall ? dy : dx)) / room)); layout(); }, true);
    });
    max.addEventListener("click", () => setMax(!state.max));
    up.addEventListener("click", () => show());
    close.addEventListener("click", closeAll);
    stripX.addEventListener("click", closeAll);
    rail.addEventListener("dblclick", (event) => { if (event.target === rail || event.target === list) setMax(!state.max); });
    rail.addEventListener("pointerdown", (event) => {  // a floating window drags by the empty room of its rail
      if (event.button !== 0 || state.max || narrow() || ui.win.classList.contains("split") || event.target.closest("button,a")) return;
      const r = {...state.rect};
      drag(event, (dx, dy) => { state.rect = {...r, x: r.x + dx, y: r.y + dy}; place(); });
    });
    // The keys of the rail: up and down walk it (Super, then the tasks), Delete closes the task tab in focus.
    rail.addEventListener("keydown", (event) => {
      const stops = [sup, ...tabs.querySelectorAll(".tw-tab-n")].filter((node) => !node.hidden && !node.closest(".tw-tab[hidden]"));
      const at = stops.indexOf(document.activeElement);
      if (at < 0) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const next = stops[(at + (event.key === "ArrowDown" ? 1 : stops.length - 1)) % stops.length];
        next.focus();
      } else if (event.key === "Delete" && at > 0) {
        event.preventDefault();
        const name = document.activeElement.closest(".tw-tab").dataset.task;
        frames.close(name);
        const left = [sup, ...tabs.querySelectorAll(".tw-tab-n")].filter((node) => !node.hidden && !node.closest(".tw-tab[hidden]"));
        (left[Math.min(at, left.length - 1)] || back).focus();
      }
    });
    grip.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const r = {...state.rect};
      drag(event, (dx, dy) => { state.rect = {...r, w: Math.min(r.w + dx, innerWidth - r.x), h: Math.min(r.h + dy, innerHeight - r.y)}; place(); }, true);  // the corner grows to the edge, it does not push the window
    });
    addEventListener("resize", () => { if (!ui.win.hidden) place(); full(); });
    if (typeof ResizeObserver === "function") { new ResizeObserver(() => wide()).observe(win); new ResizeObserver(() => fitRail()).observe(list); }
    if (typeof STORE !== "undefined" && STORE.on()) STORE.watch(paintRail);
    document.body.append(win, divider, strip);
  }
  // A move of the pointer, from where it went down. The pointer is captured (a fast move over a frame still reaches this page) and a sheet covers the frames.
  // `now`: the corner grip starts at once; the rail waits for a few pixels, so a click on an avatar stays a click (a capture at the press would take the click from the avatar).
  function drag(event, move, now) {
    const sx = event.clientX, sy = event.clientY, id = event.pointerId, holder = event.target;
    let sheet = null;
    const start = () => {
      sheet = h("div", {class: "tw-sheet"});
      document.body.append(sheet);
      try { holder.setPointerCapture(id); } catch (error) { /* the sheet alone then */ }
    };
    const step = (ev) => {
      if (ev.pointerId !== id) return;
      const dx = ev.clientX - sx, dy = ev.clientY - sy;
      if (!sheet) { if (Math.abs(dx) + Math.abs(dy) < 4) return; start(); }
      move(dx, dy);
    };
    const end = (ev) => {
      if (ev && ev.pointerId !== undefined && ev.pointerId !== id) return;
      removeEventListener("pointermove", step);
      removeEventListener("pointerup", end);
      removeEventListener("pointercancel", end);
      holder.removeEventListener("lostpointercapture", end);
      if (sheet) { sheet.remove(); sheet = null; save(); }
    };
    addEventListener("pointermove", step);
    addEventListener("pointerup", end);
    addEventListener("pointercancel", end);
    holder.addEventListener("lostpointercapture", end);
    if (now) start();
  }

  // The Super pane is shown in the window (and the frames are not), or not. Its owner hears it (onShow / onHide) to start and stop its work.
  let supShown = false;
  function syncSuper() {
    if (!ui) return;
    const on = superOn() && !ui.win.hidden;
    ui.sup.classList.toggle("on", superOn());
    ui.sup.setAttribute("aria-selected", superOn() ? "true" : "false");
    if (pinned) pinned.node.hidden = !superOn();
    if (on === supShown) return;
    supShown = on;
    if (pinned) { if (on) pinned.onShow(); else pinned.onHide(); }
  }
  function changed() {  // the tabs moved: the link out, the chips of the strip, the rail
    const at = frames.active();
    if (at) state.sup = false;
    ui.out.href = at ? TASKFRAMES.url(at) : "#";
    ui.out.hidden = !at;
    ui.sep.hidden = !pinned || !frames.count();
    ui.chips.textContent = "";
    if (pinned) {
      const chip = h("button", {type: "button", class: "tw-chip tw-chip-sup" + (superOn() ? " on" : ""), title: t("super.name")}, h("span", null, t("board.win.rail.super")));
      chip.addEventListener("click", () => selectSuper());
      ui.chips.append(chip);
    }
    for (const name of frames.names()) {
      const chip = h("button", {type: "button", class: "tw-chip" + (name === at ? " on" : ""), title: name}, h("span", null, rowOf(name) ? shownName(rowOf(name)) : name));
      chip.addEventListener("click", () => { frames.select(name); show(); });
      ui.chips.append(chip);
    }
    paintRail();
    syncSuper();
    save();
  }
  function setMax(value) {
    state.max = Boolean(value);
    ui.win.classList.toggle("max", state.max);
    ui.max.replaceChildren(icon(state.max ? "restore" : "max"));
    ui.max.title = t(state.max ? "board.win.restore" : "board.win.max");
    ui.max.setAttribute("aria-label", ui.max.title);
    full();
    save();
  }
  function show() {
    build();
    state.min = false;
    place();
    setMax(state.max);
    ui.strip.hidden = true;
    ui.win.hidden = false;
    stepIn();
    full();
    frames.setShown(true);  // with Super on no task tab is active, so nothing loads; a task tab picked later loads at once
    syncSuper();
    save();
  }
  function minimize() {
    if (!ui || (!frames.count() && !pinned)) return;
    state.min = true;
    ui.win.hidden = true;
    ui.strip.hidden = false;
    stepOut();
    full();
    frames.setShown(false);
    syncSuper();
    save();
  }
  function closeAll() {
    if (!ui) return;
    frames.closeAll();
    ui.win.hidden = true;
    ui.strip.hidden = true;
    stepOut();
    state.min = false;
    state.max = false;
    state.sup = false;
    ui.win.classList.remove("max");
    full();
    changed();
  }
  function open(name, hash) {
    if (!name) return;
    build();
    state.sup = false;
    frames.open(name, hash);
    show();
  }
  // The Super pane: shown in the window, the task tabs stay (hidden).
  function selectSuper() {
    if (!pinned) return;
    build();
    state.sup = true;
    frames.deselect();
    show();
  }
  // After a reload: the tabs come back on the strip; nothing loads until the window shows.
  function restore() {
    load();
    const names = Array.isArray(state.tabs) ? state.tabs.filter((name) => typeof name === "string" && name) : [];
    if (!names.length) return;
    build();
    frames.setShown(false);
    frames.restore(names, state.sup ? "" : state.at);
    changed();
    state.min = true;
    ui.strip.hidden = false;
    save();
  }
  // The Super pane (workbench.js) pins itself on top of the rail: {node, look() -> {kind, tip}, onShow(), onHide()}. A window that showed Super before the reload shows it again.
  function pin(spec) {
    if (!spec || !spec.node || pinned) return;
    const was = state.sup && state.shown && !state.min;
    build();
    pinned = spec;
    spec.node.hidden = true;
    ui.body.prepend(spec.node);
    ui.sup.hidden = false;
    ui.win.classList.add("tw-pinned");
    if (was) selectSuper(); else changed();
  }
  // A frame of this window asks (desk.js, embed): another task opens as a tab, the board minimizes the window. A frame of anything else is not ours.
  const owns = (frame) => Boolean(ui && frame && ui.body.contains(frame));
  const host = {
    task(name, frame) { if (!owns(frame)) return false; open(name); return true; },
    board(frame) { if (!owns(frame)) return false; minimize(); return true; },
  };

  // The Super button of the board (lead review): pressed while the window shows Super it folds the window away (the strip); otherwise it shows Super.
  function toggleSuper() { if (ui && !ui.win.hidden && superOn()) minimize(); else selectSuper(); }
  return {open, warm: (name) => { if (name) { build(); frames.warm(name); } }, restore, minimize, host, isOpen: () => Boolean(ui && !ui.win.hidden),
    pin, showSuper: selectSuper, toggleSuper, superShown: () => supShown, paint: paintRail, rows: (fn) => { rowsOf = fn; }, close: closeAll};
})();
if (typeof window !== "undefined") window.TASKWIN = TASKWIN;  // 1.9.7: a task page in the board's frame reaches it (intent.js, the Today tray)
