// The Super pane of the served board (1.9 front-end rework, F11-F15, F19; was the full-screen "command deck" of 1.8.25).
// The super agent lives in the task window (taskwin.js): the board's list keeps the left side, the window the right, and Super is pinned on top of the window's rail of avatars,
// above the tasks that are open in it. This file does not draw the chat or the cards: it MOVES the `.sa` section of super.js into the pane (never a clone: its listeners and its data stay)
// and draws the pane's head around it:
//   - the graph of today (F14, wbpanels.js `bridge`): the Super node on top, a robot per open task below, a curved line from Super to each (amber with moving dots: waits; green: working;
//     dotted grey: quiet or paused); a click on a robot targets that task, a click on the Super node switches All / Super only (S14);
//   - beside the Super node: Follow-ups and Learned (superloop.js, supergrow.js) on the left; Credits (the battery: the bill and a recharge), Runtime (F13) and the menu (F15: History, Pop out,
//     Archive this chat) on the right.
// The Runtime window (F13, R1-R6): one line of totals, then one row per agent (wbpanels.js `runtime`); a second tab "Data" holds what the deck's Data panel held. Nothing is asked of the server.
// Needs common.js, serve.js, super.js (SUPER.waiting), taskframes.js, taskwin.js and wbpanels.js; board.js calls `WORKBENCH.create` and shows it when the person picks Super.
"use strict";

const WORKBENCH = (function () {
  const query = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const still = () => Boolean(query && query.matches) || document.documentElement.classList.contains("lite");
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  function taskOf(href) {  // the task a link opens, if it is a link to a task page
    const found = /^\/task\/([^/?#]+)(?:[?#].*)?$/.exec(String(href || ""));
    if (!found) return "";
    try { return decodeURIComponent(found[1]); } catch (error) { return ""; }
  }
  const RECHARGE = 50;  // Credits one press adds for today
  const RECHARGE_MAX = 200;  // what the server allows a day (superbrain.EXTRA_MAX): a button that would pass it is off
  const SUPER_ONLY = "\u0000super";  // the target the graph is told while the chat shows the super agent's own words only (S14)

  // The small line icons of the head (16 px, the colour of the text).
  const ICONS = {
    chart: [["path", {d: "M3 13.5h10.5"}], ["path", {d: "M5 11V7.5M8 11V4M11 11V8.5"}]],
    dots: [["circle", {cx: 3.5, cy: 8, r: .9}], ["circle", {cx: 8, cy: 8, r: .9}], ["circle", {cx: 12.5, cy: 8, r: .9}]],
    mail: [["rect", {x: 2, y: 3.5, width: 12, height: 9, rx: 1.5}], ["path", {d: "M2.5 4.5L8 8.8l5.5-4.3"}]],
    battery: [["rect", {x: 1.5, y: 5, width: 11.5, height: 6.5, rx: 1.5}], ["path", {d: "M14.5 7v2.5"}]],
  };
  const icon = (name) => lineSvg(ICONS[name]);

  // The pet of super.js is not wanted in the pane (the graph takes its place). board.js gives this stand-in to SUPER.create (`makePet`): the same calls, doing nothing:
  // no 3D robot, no timer, no frame, and nothing is put in the page. It is always "held": super.js then never sends it to carry an item or to patrol, so a new item shows at once (review 1 of the deck).
  function stillPet() {
    const idle = () => undefined;
    const own = {node: h("button", {type: "button", class: "sa-pet", hidden: ""}), solid: false, held: () => true, at: () => ({x: 0, y: 0}), size: () => ({w: 0, h: 0}), walkTo: () => Promise.resolve(), orbit: idle};
    return new Proxy(own, {get: (target, key) => (key in target ? target[key] : idle)});
  }

  // The bill of the day by layer (`talk.accounts`, superaccounts.py): what the code answered (no Credits), the super agent's answers, its stop summaries, what no turn explains, and what the tasks' own chats spent when asked.
  // Returns {rows: [{key, n, credits}], total} or null; a field of an unexpected type counts as 0 (credits: null when unknown).
  const BILL = {code: ["super.bill.code", "super.bill.code.tip"], super: ["super.bill.super", "super.bill.super.tip"], stop: ["super.bill.stop", "super.bill.stop.tip"], other: ["super.bill.other", "super.bill.other.tip"], asked: ["super.bill.asked", "super.bill.asked.tip"]};  // written out: a search for a key finds its place
  const nOf = (value) => (typeof value === "number" && isFinite(value) && value > 0 ? Math.floor(value) : 0);
  const cOf = (value) => (typeof value === "number" && isFinite(value) ? value : null);
  function bill(answer) {
    const found = answer && typeof answer === "object" && answer.accounts && typeof answer.accounts === "object" ? answer.accounts : null;
    if (!found) return null;
    const code = found.code && typeof found.code === "object" ? found.code : {}, sup = found.super && typeof found.super === "object" ? found.super : {}, asked = found.asked && typeof found.asked === "object" ? found.asked : {};
    const stop = sup.by && typeof sup.by === "object" && sup.by.stop && typeof sup.by.stop === "object" ? sup.by.stop : {};
    const stopN = nOf(stop.n), stopC = cOf(stop.credits) || 0, supC = cOf(sup.credits) || 0, other = Math.max(0, cOf(sup.other) || 0);
    const rows = [{key: "code", n: nOf(code.n), credits: 0}, {key: "super", n: Math.max(0, nOf(sup.n) - stopN), credits: Math.max(0, supC - stopC)}, {key: "stop", n: stopN, credits: stopC}];
    if (other > 0) rows.push({key: "other", n: null, credits: other});
    rows.push({key: "asked", n: nOf(asked.n), credits: cOf(asked.credits)});
    return {rows, total: rows.filter((one) => one.key !== "asked").reduce((sum, one) => sum + (one.credits || 0), 0)};
  }

  function create(options) {
    const superView = options.superView;
    const sv = superView.node;
    const rowsOf = options.rows || (() => []);
    const win = typeof TASKWIN !== "undefined" ? TASKWIN : null;
    const mateOf = (task) => (task ? [...sv.querySelectorAll(".sa-team .sa-mate[data-task]")].find((node) => node.dataset.task === task) || null : null);
    const placeAt = (menu, x, y) => {  // super.js puts its menus under the avatar it knows; the robot of the graph is elsewhere, so the menu goes to the point asked
      if (!menu) return;
      const box = sv.getBoundingClientRect();
      menu.style.left = clamp(x - box.left, 0, Math.max(0, box.width - menu.offsetWidth)) + "px";
      menu.style.top = clamp(y - box.top, 0, Math.max(0, box.height - menu.offsetHeight)) + "px";
    };
    // The four calls of the graph: what a click on a robot does is what a click on the avatar of super.js does (the avatar row stays in the DOM, hidden).
    // The Super node (S14): All -> Super only -> All; while a task is targeted it goes back to All.
    const bridgeCalls = {
      pick(task) {
        if (!task) { if (superView.superOnly) { const target = sv.querySelector(".sa-team .sa-mate.on[data-task]:not([data-task=\"\"])"); superView.superOnly(target ? false : !superView.superOnly()); if (target) { const all = sv.querySelector(".sa-team .sa-mate.all"); if (all) all.click(); } } }
        else { const mate = mateOf(task); if (mate) mate.click(); }
        setTimeout(() => update(), 0);  // the ring of the target moves at once, not at the next refresh
      },
      menu(task, x, y) {
        const mate = mateOf(task);
        if (!mate) return;
        mate.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, button: 2, clientX: x, clientY: y}));
        placeAt(sv.querySelector(".sa-matemenu"), x, y);
      },
      closed(x, y) {
        const shut = sv.querySelector(".sa-team .sa-closed");
        if (!shut) return;
        shut.click();
        placeAt(sv.querySelector(".sa-closedmenu"), x, y);
      },
      target() {
        if (superView.superOnly && superView.superOnly()) return SUPER_ONLY;
        const on = sv.querySelector(".sa-team .sa-mate.on[data-task]");
        return on ? on.dataset.task || "" : "";
      },
    };
    const panels2 = WBPANELS.create(Object.assign({rows: rowsOf, more: options.more}, bridgeCalls));  // the drawing of the graph, the Runtime rows, the Data blocks
    let open = false, down = false;

    // ---- the head: Follow-ups and Learned | the graph | Credits, Runtime, the menu ----
    const left = h("div", {class: "sp-hl"});
    const right = h("div", {class: "sp-hr"});
    const graph = h("div", {class: "sp-graph", "aria-label": t("super.wb.bridge")});
    if (panels2.bridge) graph.append(panels2.bridge);
    // One row of marks over the graph, only what is looked at all day: Follow-ups (when there are some) and Staff (while it is on) | Today, the battery, ⋯. The rest is in the card of the battery and in the ⋯ menu.
    // A wide pane lets the graph's Super node rise between the two groups (`sp-wide`), a narrow one keeps them in their own row.
    const bar = h("div", {class: "sp-hbar"}, left, h("span", {class: "sp-hsp"}), right);
    const head = h("div", {class: "sp-head"}, bar, graph);
    // Measured, not a width rule: the node rises only when the free gap of the row holds it with room on both sides. A mark added to the row then moves the node down by itself, never under it.
    const NODE_ROOM = 48;  // half the Super node with its halo, and a little air
    const fitWide = () => { const box = head.getBoundingClientRect(), mid = box.left + box.width / 2, gap = bar.querySelector(".sp-hsp").getBoundingClientRect(); head.classList.toggle("sp-wide", box.width >= 440 && gap.width > 0 && gap.left <= mid - NODE_ROOM && gap.right >= mid + NODE_ROOM); };
    const wideWatch = typeof ResizeObserver === "function" ? new ResizeObserver(fitWide) : null;
    if (wideWatch) { wideWatch.observe(head); wideWatch.observe(bar.querySelector(".sp-hsp")); }  // the gap changes when a mark of the row appears or grows (the staff switch comes with the settings)
    const pane = h("section", {class: "sp", "aria-label": t("super.name")}, head);

    // The battery of the super agent's Credits today; the number is read from the one super.js draws (see `readCost`). A press opens its card: Credits, model, context, agents. A dot when one of them needs a look.
    const cellBar = h("i");
    const cell = h("span", {class: "wb-cell", "aria-hidden": "true"}, cellBar);
    const pct = h("b", {class: "wb-pct"});
    const flag = h("i", {class: "wb-flag", hidden: "", "aria-hidden": "true"});
    const batt = h("button", {type: "button", class: "sp-hm wb-batt", hidden: "", "aria-haspopup": "dialog", "aria-expanded": "false"}, h("span", {class: "sp-g"}, cell, pct), flag);  // the word "Credits" is in the hover card and the aria-label (lead, round 3)
    // The menu: staff mode, what Super reads, Learned, the board in numbers, closed tasks, History, Pop out.
    const moreBtn = h("button", {type: "button", class: "sp-ib sp-more", "aria-haspopup": "menu", "aria-expanded": "false", title: t("super.sp.more.tip"), "aria-label": t("super.sp.more")}, icon("dots"));
    right.append(batt, moreBtn);
    // super.js, superday.js and events.js make and draw these; they stand in the head because they are a state and a view, not words for the agent.
    const staffChip = sv.querySelector(".sa-staffchip"), todayMark = sv.querySelector(".sa-hbar .sg-today:not(.ev-chip):not(.sa-staffchip)"), eventMark = sv.querySelector(".sa-hbar .ev-chip");
    if (staffChip) left.append(staffChip);
    if (todayMark) right.prepend(todayMark);
    if (eventMark && todayMark) todayMark.before(eventMark);  // events.js puts it there itself when it comes later
    const pop = h("div", {class: "wb-pop", role: "dialog", "aria-label": t("super.card.title"), hidden: ""});

    let cost = null, fresh = null, costObserver = null;  // cost: what super.js draws; fresh: the talk answer asked for the popover (replaces it until super.js draws again)
    function readCost() {
      const mark = sv.querySelector(".sa-cost .sa-cell");
      if (!mark || !mark.firstElementChild) return null;
      const share = parseFloat(mark.firstElementChild.style.width);
      return {left: isFinite(share) ? clamp(share / 100, 0, 1) : 0, full: mark.classList.contains("full"), tip: mark.getAttribute("title") || "", label: mark.getAttribute("aria-label") || ""};
    }
    const looks = () => { const sum = totals(); return sum ? sum.looks : 0; };  // the agents the board says need a look (stuck, an error, spending fast)
    function drawBatt() {
      const now = fresh || cost;
      batt.hidden = !now;
      if (!now) return;
      cell.className = "wb-cell" + (now.full ? " full" : now.left < .2 ? " low" : now.left < .5 ? " mid" : "");
      cellBar.style.width = Math.round(now.left * 100) + "%";
      pct.textContent = Math.round(now.left * 100) + "%";
      batt.title = [t("super.sp.credits") + t("board.colon") + t("super.sp.credits.pct", {n: Math.round(now.left * 100)}), now.tip || now.label || "", looks() ? t("super.rt.looks", {n: looks()}) : "", t("super.sp.credits.tip")].filter(Boolean).join("\n");
      flag.hidden = !(now.full || now.left < .2 || looks());
      batt.setAttribute("aria-label", t("super.sp.credits") + t("board.colon") + t("super.sp.credits.pct", {n: Math.round(now.left * 100)}) + (now.label ? ". " + now.label : ""));
    }
    function costChanged() { cost = readCost(); fresh = null; drawBatt(); if (!pop.hidden) drawPop(); }
    let talk = null;  // the last talk answer (spent, limit, base, extra)
    const credits = (answer) => {
      const limit = Number(answer.limit) || 0, spent = Number(answer.spent) || 0;
      if (!limit) return null;
      const share = Math.max(0, limit - spent), numbers = {spent: amount(spent), limit: amount(limit), left: amount(share)};
      return {left: share / limit, full: share <= 0, tip: t("super.cost.tip", numbers), label: t("super.cost.label", numbers), numbers};
    };
    function readTalk() {  // one request, only when the popover opens or after a recharge (never on a timer)
      return SERVE.call("/api/super/talk", {}, 30).then((answer) => {
        if (!answer || typeof answer !== "object") return;
        talk = answer;
        fresh = credits(answer);
        drawBatt();
        drawPop();
      }, () => { /* the numbers of super.js stay */ });
    }
    function billNode(answer) {
      const found = bill(answer);
      if (!found) return null;
      const body = found.rows.map((one) => h("tr", {title: t(BILL[one.key][1])}, h("td", null, t(BILL[one.key][0])), h("td", {class: "wb-bn"}, one.n === null ? "" : String(one.n)), h("td", {class: "wb-bn"}, one.credits === null ? "-" : amount(one.credits))));
      const limit = Number(answer.limit) || 0;
      body.push(h("tr", {class: "wb-bt"}, h("td", null, t("super.bill.total")), h("td", {class: "wb-bn"}, ""), h("td", {class: "wb-bn"}, limit ? amount(found.total) + " / " + amount(limit) : amount(found.total))));
      return h("table", {class: "wb-bill"}, h("thead", null, h("tr", null, h("th", null, t("super.bill.layer")), h("th", {class: "wb-bn"}, t("super.bill.n")), h("th", {class: "wb-bn"}, t("super.bill.credits")))), h("tbody", null, ...body));
    }
    let popError = "", popBusy = false, billOpen = false;
    function drawPop() {
      if (pop.hidden) return;
      const now = fresh || cost;
      const info = talk && credits(talk);
      const extra = talk ? Math.floor(Number(talk.extra) || 0) : 0;
      const line = info ? t("super.card.credits", {left: info.numbers.left, limit: info.numbers.limit}) : now ? now.label : "";
      const press = (label, run, more) => { const one = h("button", Object.assign({type: "button", class: "wb-rc"}, more), label); one.addEventListener("click", run); return one; };
      const known = superView.facts ? superView.facts() : {}, sum = totals();
      const rows = [[t("super.sp.credits"), line, now && (now.full || now.left < .2), now ? now.tip : ""]];
      if (known.model) rows.push([t("super.card.model"), known.model.text, false, known.model.tip]);
      if (known.context) rows.push([t("super.card.context"), known.context.text, known.context.full, known.context.tip]);
      if (sum) rows.push([t("super.card.agents"), t(sum.waiting ? "super.card.agents.wait" : "super.card.agents.open", {n: sum.open, w: sum.waiting}) + (sum.looks ? ", " + t("super.rt.looks", {n: sum.looks}) : ""), sum.looks > 0, ""]);
      if (sum && sum.waiting) rows.push([t("super.rt.longest"), sum.longest, false, ""]);
      pop.replaceChildren(...[h("dl", {class: "wb-facts"}, rows.filter((one) => one[1]).flatMap(([name, value, warn, tip]) => [h("dt", null, name), h("dd", {class: warn ? "warn" : null, title: tip || null}, value)])),
        billOpen ? billNode(talk) : null, billOpen && extra > 0 ? h("div", {class: "wb-pa"}, t("super.wb.batt.added", {n: extra})) : null,
        h("div", {class: "wb-prow"}, press(t("super.wb.batt.recharge", {n: RECHARGE}), () => recharge(RECHARGE), {class: "wb-rc pri", title: t("super.wb.batt.today"), disabled: popBusy || extra + RECHARGE > RECHARGE_MAX ? "" : null}),
          press(t("super.card.bill"), () => { billOpen = !billOpen; drawPop(); }, {"aria-expanded": billOpen ? "true" : "false"}), press(t("super.card.all"), () => { closePop(); openRuntime(); })), popError ? h("div", {class: "wb-perr", role: "alert"}, popError) : null].filter(Boolean));
    }
    function recharge(amountNow) {
      popError = "";
      popBusy = true;
      drawPop();
      SERVE.post("/api/super/recharge", {amount: amountNow}).then((answer) => { popBusy = false; if (answer && answer.ok === false) popError = String(answer.reason || ""); return readTalk(); }, (error) => { popBusy = false; popError = String((error && error.message) || error || ""); drawPop(); });
    }
    function placePop(anchor, node, width) {
      const at = anchor.getBoundingClientRect();
      node.style.left = clamp(at.right - width, 8, Math.max(8, innerWidth - width - 8)) + "px";
      node.style.top = at.bottom + 8 + "px";
    }
    const popOutside = (event) => { if (!pop.hidden && !pop.contains(event.target) && !batt.contains(event.target)) closePop(); };
    const popKey = (event) => { if (event.key === "Escape" && !pop.hidden) { event.preventDefault(); event.stopPropagation(); closePop(); batt.focus(); } };
    function closePop() {
      pop.hidden = true;
      batt.setAttribute("aria-expanded", "false");
      removeEventListener("pointerdown", popOutside, true);
      removeEventListener("keydown", popKey, true);
    }
    function openPop() {
      popError = "";
      billOpen = false;
      pop.hidden = false;
      batt.setAttribute("aria-expanded", "true");
      drawPop();
      placePop(batt, pop, 320);
      addEventListener("pointerdown", popOutside, true);
      addEventListener("keydown", popKey, true);
      readTalk();
    }
    batt.addEventListener("click", () => { if (pop.hidden) openPop(); else closePop(); });

    // ---- the menu (F15) ----
    let menu = null;
    const menuOutside = (event) => { if (menu && !menu.contains(event.target) && !moreBtn.contains(event.target)) { closeMenu(false); eatNextClick(); } };
    const menuKey = (event) => {
      if (!menu) return;
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeMenu(true); return; }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const items = [...menu.querySelectorAll("[role^=menuitem]")];
      const at = items.indexOf(document.activeElement);
      event.preventDefault();
      items[at < 0 ? (event.key === "ArrowDown" ? 0 : items.length - 1) : (at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
    };
    function closeMenu(back) {
      if (!menu) return;
      menu.remove();
      menu = null;
      moreBtn.setAttribute("aria-expanded", "false");
      removeEventListener("pointerdown", menuOutside, true);
      removeEventListener("keydown", menuKey, true);
      if (back) moreBtn.focus();
    }
    function menuItem(label, tip, run, off, cls) {
      const node = h("button", {type: "button", role: "menuitem", class: "sp-mi" + (cls ? " " + cls : ""), title: tip || null, "aria-disabled": off ? "true" : null}, label);
      node.addEventListener("click", () => { if (off) return; closeMenu(false); run(); });
      return node;
    }
    function openMenu() {
      closeMenu(false);
      const hist = sv.querySelector(".sa-histbtn"), popOut = sv.querySelector(".sa-pop:not(.sa-histbtn)");
      const items = [], staff = superView.staff, learned = typeof SUPERGROW !== "undefined" ? SUPERGROW.button : null;
      if (staff && staff.known()) {
        const mode = menuItem(t("super.head.sum"), t("super.head.sum.tip"), () => staff.toggle(), false, "sp-msw" + (staff.on() ? " on" : ""));
        mode.setAttribute("role", "menuitemcheckbox"); mode.setAttribute("aria-checked", staff.on() ? "true" : "false"); mode.append(h("i", {"aria-hidden": "true"}));
        items.push(mode, menuItem(t("super.staff.menu"), t("super.staff.more"), () => staff.open(moreBtn)), h("i", {class: "sp-msep", role: "separator"}));
      }
      if (learned && !learned.hidden) items.push(menuItem(learned.textContent.trim(), learned.title, () => learned.click()));
      items.push(menuItem(t("super.rt.head"), runtimeTip(), openRuntime));
      const shut = sv.querySelector(".sa-team .sa-closed");  // the closed tasks (the graph's "Closed N" chip): a list to open one again
      if (shut) items.push(menuItem(shut.textContent.trim() || t("super.wb.bridge.closed.tip"), t("super.wb.bridge.closed.tip"), () => { const box = moreBtn.getBoundingClientRect(); bridgeCalls.closed(box.right - 220, box.bottom + 4); }));
      if (hist) items.push(menuItem(t("super.sp.history"), t("super.hist.open"), () => hist.click()));
      if (popOut) items.push(menuItem(t("super.sp.popout"), popOut.title, () => popOut.click(), popOut.disabled));
      if (superView.power) items.push(menuItem(t("super.power.close"), t("super.power.close.tip"), () => superView.power.close(), superView.power.state() !== "on"));  // 1.10: lets Super's two chats go
      menu = h("div", {class: "sp-menu", role: "menu", tabindex: "-1", "aria-label": t("super.sp.more")}, items);
      document.body.append(menu);
      placePop(moreBtn, menu, 220);
      moreBtn.setAttribute("aria-expanded", "true");
      addEventListener("pointerdown", menuOutside, true);
      addEventListener("keydown", menuKey, true);
      menu.focus({preventScroll: true});  // the menu, not its first line: a focused line opens its hover card over the page; the arrow keys go on from here
    }
    moreBtn.addEventListener("click", () => { if (superView.staff) superView.staff.shut(); if (menu) closeMenu(false); else openMenu(); });

    // ---- the Runtime window (F13) ----
    let rtView = null, rtTab = "runtime";
    function totals() { return panels2.totals ? panels2.totals() : null; }
    function runtimeTip() {  // the five numbers (R6), how many to look at: the hover of the menu's line
      const sum = totals();
      return sum ? [t("super.rt.open") + t("board.colon") + sum.open, t("super.rt.waits") + t("board.colon") + sum.waiting, t("super.rt.longest") + t("board.colon") + sum.longest, t("super.rt.worked") + t("board.colon") + sum.worked,
        t("super.rt.credits") + t("board.colon") + sum.credits, sum.looks ? t("super.rt.looks", {n: sum.looks}) : ""].filter(Boolean).join("\n") : "";
    }
    function drawRuntime() {
      if (!rtView) return;
      const tabs = ["runtime", "data"].map((key) => {
        const node = h("button", {type: "button", role: "tab", class: "sp-rtab" + (rtTab === key ? " on" : ""), "aria-selected": rtTab === key ? "true" : "false"}, t(key === "runtime" ? "super.rt.tab" : "super.rt.data"));
        node.addEventListener("click", () => { rtTab = key; drawRuntime(); });
        return node;
      });
      const body = rtTab === "runtime" ? panels2.runtime : panels2.data;
      rtView.body.replaceChildren(body);
      rtView.tabs.replaceChildren(...tabs);
      panels2.update({runtime: rtTab === "runtime", data: rtTab === "data", bridge: open, down});
    }
    function openRuntime() {
      if (rtView) return;
      const tabs = h("div", {class: "sp-rtabs", role: "tablist"});
      const body = h("div", {class: "sp-rtbody"});
      const shut = h("button", {type: "button", class: "sp-ib sp-rtx", title: t("super.rt.close"), "aria-label": t("super.rt.close")}, "✕");
      const done = h("button", {type: "button", class: "act"}, t("super.rt.close"));
      const view = SERVE.dialog([h("div", {class: "sp-rth"}, h("h2", null, t("super.rt.head")), shut), tabs, body, h("div", {class: "sp-rtfoot"}, h("span", {class: "sub"}, t("super.rt.scope")), done)], true);
      done.addEventListener("click", () => view.close());
      view.box.classList.add("sp-rtdlg");
      panels2.bind(view.box);
      rtView = {box: view.box, body, tabs, close: view.close};
      shut.addEventListener("click", () => view.close());
      const gone = new MutationObserver(() => { if (!view.box.isConnected) { gone.disconnect(); rtView = null; panels2.update({bridge: open, down}); } });
      gone.observe(document.body, {childList: true});
      drawRuntime();
    }
    // Runtime's one action on an anomaly (R4): stuck -> Tell the agent (the chat points at the task: its avatar menu has the box); burning fast -> Pause (the board's own button).
    panels2.onAct = (task, kind) => {
      if (kind === "tell") { if (rtView) rtView.close(); const mate = mateOf(task); if (mate) { const box = mate.getBoundingClientRect(); bridgeCalls.menu(task, box.left, box.bottom); } else win.open(task); }
    };

    // ---- open and close ----
    function update() {
      if (open || rtView) panels2.update({bridge: open, runtime: Boolean(rtView) && rtTab === "runtime", data: Boolean(rtView) && rtTab === "data", down});
      else panels2.update({});
      drawBatt();
      if (!pop.hidden) drawPop();
      if (win) win.paint();
    }
    // What the rail of the window shows for Super: amber with a dot when something waits for the person, grey when the agent cannot talk; the hover card says it.
    function look() {
      const count = SUPER.waiting(rowsOf());
      const off = sv.classList.contains("sa-off-talk");
      return {kind: count ? "wait" : off ? "idle" : "work", tip: [t("super.name"), count ? t("board.mode.super.badge", {n: count}) : t("super.line.none"), t("super.sp.rail.tip")].join("\n")};
    }
    let moved = false;
    function adopt() {  // a show: the nodes of super.js come into the pane (the loop, grow and head parts once; the chat each time it is somewhere else)
      if (!moved) {
        moved = true;
        const loop = typeof SUPERLOOP !== "undefined" ? SUPERLOOP : null;
        if (loop) { loop.tray.prepend(h("span", {class: "sp-g sp-trayic", "aria-hidden": "true"}, icon("mail"))); left.prepend(loop.tray); }
        if (loop) head.append(loop.pop);
        pane.append(pop);
        panels2.bind(pane);
      }
      if (sv.parentNode !== pane) pane.insertBefore(sv, pop.parentNode === pane ? pop : null);
      if (superView.power && superView.power.node.parentNode !== pane) pane.append(superView.power.node);  // 1.10: a closed Super, and its opening and closing, cover the whole pane  // 1.9.2 (P1): not a one-time flag: anything that put the chat back in the board's column (a redraw, a restore order) is undone at the next show
    }
    function onShow() {
      if (open) return;
      open = true;
      adopt();
      superView.show();
      if (superView.centre) superView.centre(true);  // the wait cards are rows of the chat; the board's list is the queue
      panels2.start();
      const costNode = sv.querySelector(".sa-cost");
      if (costNode && !costObserver) { costObserver = new MutationObserver(costChanged); costObserver.observe(costNode, {childList: true, subtree: true, attributes: true}); }
      costChanged();
      update();
    }
    function onHide() {
      if (!open) return;
      open = false;
      closePop();
      closeMenu(false);
      superView.hide();
      if (!rtView) panels2.stop();
      if (costObserver) { costObserver.disconnect(); costObserver = null; }
    }
    pane.addEventListener("click", (event) => {  // a link to a task page opens it as a tab of the window; a click with a modifier key and a middle click keep their way (a new browser tab)
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target && event.target.closest ? event.target.closest("a[href]") : null;
      if (!link || link.hasAttribute("data-wb-out")) return;
      const name = taskOf(link.getAttribute("href"));
      if (!name || !win) return;
      event.preventDefault();
      win.open(name);
    });
    if (win) {
      win.rows(rowsOf);
      win.pin({node: pane, look, onShow, onHide});
    }
    // board.js shows the pane when the person picks Super (the bar, Cmd+K, a card's "Open"): the window shows Super, and the board's own view goes back to the list it had,
    // so the board keeps its side (`options.back`). `hide` is the board leaving the "super" view: the pane stays, it is the window's own controls that close it.
    function show() {
      if (!win) return;
      win.showSuper();
      if (options.back) options.back();
    }
    function hide() { /* the window keeps the pane: its rail minimizes it, its x closes it */ }
    // The link of VS Code: when it is down the graph is dimmed (the banner above the input is the one of super.js).
    function setVscode(status) {
      down = Boolean(status) && !status.ready;
      pane.classList.toggle("wb-down", down);
      superView.setVscode(status);
      update();
    }
    function openTask(name) { if (name && win) win.open(name); }
    return {node: pane, show, hide, update, setVscode, isOpen: () => open, openTask, still};  // openTask: the pop-out's Open and a card's Read requirement / Read plan
  }

  return {create, taskOf, stillPet, bill};
})();
