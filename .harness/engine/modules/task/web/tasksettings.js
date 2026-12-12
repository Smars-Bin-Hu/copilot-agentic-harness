// "This task": the settings of one task, in one place for the two windows that show them (1.9.2, N2): the task page's This task window (desk.js `openTaskSettings`) and the sliders icon of New task (chat.js `create`).
// The parts are drawn here and nowhere else: the window shell (the scrim, Esc, the Tab trap), the Environments block in the U2 look, the linked tickets, and, for New task, the Subagents switches and the Credits limit.
// What a window does with the choices is its own: the task page applies them one call after the other on Apply (desk.js), New task keeps them in the form and sends them with Create (chat.js, `settings`).
// Loaded after common.js and serve.js, before chat.js and desk.js. Only a page the board server sent has it.
"use strict";

const TASKSET = (function () {
  const SVG = "http://www.w3.org/2000/svg";
  function icon(paths, size) {
    const node = document.createElementNS(SVG, "svg");
    for (const [name, value] of Object.entries({viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) node.setAttribute(name, value);
    if (size) { node.setAttribute("width", size); node.setAttribute("height", size); node.style.width = size + "px"; node.style.height = size + "px"; }  // the style too: a grid cell would stretch the bare svg
    for (const d of paths) { const part = document.createElementNS(SVG, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  }
  const P = {
    door: ["M3 14V3.5A1.5 1.5 0 0 1 4.5 2h5A1.5 1.5 0 0 1 11 3.5V14", "M11 6h2.5v8H11", "M3 14h10.5", "M8 8.5h.01"],
    agent: ["M2 2h5v5H2z", "M9 9h5v5H9z", "M4.5 7v3.5A1.5 1.5 0 0 0 6 12h3"],
    link: ["M6.5 9.5l3-3", "M7.2 4.8l1-1a2.6 2.6 0 0 1 3.7 3.7l-1 1", "M8.8 11.2l-1 1a2.6 2.6 0 0 1-3.7-3.7l1-1"],
    arrowOut: ["M6 3.5h6.5V10", "M12.5 3.5L4 12"],
    read: ["M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z", "M8 6a2 2 0 1 0 0 4 2 2 0 0 0 0-4z"],
    write: ["M10.5 2.5l3 3-8 8H2.5v-3z"],
    run: ["M2.5 2.5h11a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1z", "M4.5 6.5l2 1.5-2 1.5M8 10h3"],
    ok: ["M3.5 8.5l3 3 6-7"],
    ask: ["M8 1.8l4.8 1.9v3.7c0 3-2 5.5-4.8 6.8-2.8-1.3-4.8-3.8-4.8-6.8V3.7L8 1.8z", "M6.8 6v4M9.2 6v4"],
    risk: ["M8 2l6.5 11.5h-13z", "M8 6.5v3.2M8 11.6h.01"],
    no: ["M8 14a6 6 0 1 0 0-12 6 6 0 0 0 0 12z", "M3.8 3.8l8.4 8.4"],
    x: ["M4 4l8 8M12 4l-8 8"],
    brain: ["M6 3.2a2 2 0 0 0-2.6 2 2.2 2.2 0 0 0-.9 3.6 2.2 2.2 0 0 0 1.4 3.4A2 2 0 0 0 6 13.2V3.2z", "M10 3.2a2 2 0 0 1 2.6 2 2.2 2.2 0 0 1 .9 3.6 2.2 2.2 0 0 1-1.4 3.4 2 2 0 0 1-2.1 1V3.2z"],
    sliders: ["M2 4.5h5.2M10.8 4.5H14M2 8h2.2M7.8 8H14M2 11.5h6.2M11.8 11.5H14", "M9 4.5m-1.8 0a1.8 1.8 0 1 0 3.6 0a1.8 1.8 0 1 0-3.6 0", "M6 8m-1.8 0a1.8 1.8 0 1 0 3.6 0a1.8 1.8 0 1 0-3.6 0", "M10 11.5m-1.8 0a1.8 1.8 0 1 0 3.6 0a1.8 1.8 0 1 0-3.6 0"],
  };
  const LINK_FORM = /^[a-z][a-z0-9]{0,15}:[A-Za-z0-9._#/-]{1,64}$/;

  // One switch. `warm`: the orange one of an opened connection (opening is giving power, not "good").
  function toggle(on, label, disabled, warm) {
    const box = h("input", {type: "checkbox", role: "switch", class: "tk-switch" + (warm ? " warm" : ""), "aria-label": label, disabled: disabled ? "disabled" : null});
    box.checked = Boolean(on);
    return box;
  }
  const section = (paths, title, tip, rows) => h("section", {class: "tk-dlg-sec"}, h("h3", {class: "tk-dlg-h", tabindex: "0", title: tip}, icon(paths, 15), title), rows);

  // The window: the title and ✕, the body (the sections), a line for what went wrong, the foot. Esc and ✕ close it; Tab stays inside it; a click on the scrim closes it. `onClose`: what the owner does
  // when it is gone (it forgets it). `first`: what gets the focus. Returns {scrim, dialog, close, errors}.
  function dialog(opts) {
    const opener = document.activeElement;
    const errors = opts.errors || h("p", {class: "bad tk-dlg-err", role: "alert"});
    const x = h("button", {type: "button", class: "tk-icon tk-dlg-x", "aria-label": t("board.serve.cancel")}, icon(P.x, 14));
    const box = h("div", {class: "tk-dlg" + (opts.cls ? " " + opts.cls : ""), role: "dialog", "aria-modal": "true", "aria-label": opts.title},
      h("div", {class: "tk-dlg-top"}, h("div", null, h("h2", null, opts.title), opts.sub ? h("p", {class: "sub"}, opts.sub) : null), x),
      h("div", {class: "tk-dlg-body"}, ...opts.body),
      errors, opts.foot && opts.foot.length ? h("div", {class: "tk-dlg-foot"}, ...opts.foot) : null);
    const scrim = h("div", {class: "tk-dlg-scrim"}, box);
    let gone = false;
    const close = () => {
      if (gone) return;
      gone = true;
      scrim.remove(); document.removeEventListener("keydown", onKey, true);
      if (opts.onClose) opts.onClose();
      if (opener && opener.focus && opener.isConnected) opener.focus();
    };
    const onKey = (event) => {
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); return; }
      if (event.key !== "Tab") return;
      const all = [...box.querySelectorAll("button:not([disabled]),a[href],input:not([disabled]),[tabindex='0']")].filter((node) => node.offsetParent !== null);
      if (!all.length) return;
      const first = all[0], last = all[all.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); } else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey, true);
    scrim.addEventListener("mousedown", (event) => { if (event.target === scrim) close(); });
    x.addEventListener("click", close);
    document.body.append(scrim);
    const first = (opts.first && opts.first(box)) || box.querySelector("input:not([disabled]),button.tk-sa-go:not([disabled])") || x;
    first.focus();
    return {scrim, dialog: box, close, errors, x};
  }

  // --- Environments, in the U2 look --------------------------------------------------------------------------------------------------------
  // Three icons for what a connection can do (read, write, run), then Open. Read is always green. Write and run are a grey shield (asks you) while it is closed and an orange triangle (no asking)
  // while it is open; the row turns warm and its switch is orange. A connection the company closed shows a ban and its switch is grey. One line under the list says which are open; the long reason is its hover.
  // `opts`: {envs: [{name, env, open, why, access, group}], links: {open, refs, systems} | null, can (the person may switch), onChange}.
  // Returns {node, wanted() (the names switched on), linkOn() (the linked items' switch, or null), changed(), paint()}.
  function environments(opts) {
    const boxes = new Map();
    const grid = h("div", {class: "tk-env", role: "table"});
    const strip = h("div", {class: "tk-envstrip", hidden: ""});
    const mark = (paths, cls, tip) => h("span", {class: "tk-envi " + cls, tabindex: tip ? "0" : null, title: tip || null, role: "img", "aria-label": tip || null}, icon(paths, 14));
    const rows = [];
    const head = (paths, key, tip) => h("span", {class: "hd", tabindex: "0", title: tip, "aria-label": key}, icon(paths, 14));
    const list = (opts.envs || []).slice();
    const linked = opts.links || null;
    if (list.length || linked) {
      grid.append(h("span", {class: "hd l"}), h("span", {class: "hd"}), head(P.read, t("ts.env.read"), t("ts.env.read.tip")), head(P.write, t("ts.env.write"), t("ts.env.write.tip")), head(P.run, t("ts.env.run"), t("ts.env.run.tip")), h("span", {class: "hd", title: t("ts.env.open.tip")}, t("ts.env.open")));
    }
    const add = (name, label, sub, envTag, item, box, closedWhy) => {
      const cells = [];
      const nm = h("span", {class: "nm", title: [label, sub].filter(Boolean).join("\n")}, label, sub ? h("span", {class: "sub"}, " " + sub) : null);
      const tg = h("span", {class: "c"}, envTag || null);
      const rd = h("span", {class: "c"}, mark(P.ok, "ok", t("ts.env.free.tip")));
      const wr = h("span", {class: "c"}), rn = h("span", {class: "c"}), sw = h("span", {class: "c"}, box);
      cells.push(nm, tg, rd, wr, rn, sw);
      const paint = () => {
        const on = box.checked && !closedWhy;
        for (const cell of cells) cell.classList.toggle("on", on);
        const [paths, cls, tip] = closedWhy ? [P.no, "no", closedWhy] : on ? [P.risk, "risk", t("ts.env.risk") + "\n" + t("ts.env.risk.tip")] : [P.ask, "ask", t("ts.env.asks") + "\n" + t("ts.env.asks.tip")];
        wr.replaceChildren(mark(paths, cls, tip)); rn.replaceChildren(mark(paths, cls, tip));
      };
      grid.append(...cells);
      rows.push({name, label, box, paint, closed: Boolean(closedWhy)});
      box.addEventListener("change", () => { paintAll(); if (opts.onChange) opts.onChange(); });
      paint();
      return nm;
    };
    for (const item of list) {
      const closed = item.why && !item.open ? t("desk.set.open.why." + item.why, {name: item.name}) : "";
      const word = item.why === "locked" || item.why === "no" ? t("desk.set.open.why.short." + item.why) : item.why === "read-only" ? t("desk.set.open.why.short.read-only") : "";
      const box = toggle(item.open, t("ts.env.switch", {name: item.name}), !opts.can || Boolean(closed), true);
      boxes.set(item.name, {box, was: Boolean(item.open)});
      const tagNode = item.env && item.env !== "none" ? h("span", {class: "envb " + item.env.toLowerCase(), title: item.access === "read-only" ? t("desk.set.open.readonly") : null}, item.env.toUpperCase() + (item.access === "read-only" ? " · RO" : "")) : null;
      add(item.name, item.name, "", tagNode, item, box, closed ? [word, closed].filter(Boolean).join("\n") : "");
    }
    let linkBox = null;
    if (linked) {
      linkBox = toggle(linked.open, t("desk.set.open.links"), !opts.can, true);
      const named = add(t("desk.set.open.links"), t("desk.set.open.links"), (linked.refs || []).join(", "), null, null, linkBox, "");
      named.title = t(linked.open ? "desk.set.open.links.on.tip" : "desk.set.open.links.off.tip", {systems: (linked.systems || []).join(", ")});
      rows[rows.length - 1].links = true;
    }
    function paintAll() {
      for (const row of rows) row.paint();
      const on = rows.filter((row) => row.box.checked && !row.closed);
      strip.hidden = !on.length;
      strip.replaceChildren(...(on.length ? [icon(P.risk, 14), h("span", {class: "t"}, h("b", null, t("ts.env.strip", {names: on.map((row) => row.label).join(", ")}))),
        h("span", {class: "why", tabindex: "0", title: t("ts.env.why.tip") + "\n" + t("desk.set.open.account")}, t("ts.env.why"))] : []));
    }
    paintAll();
    const legend = h("div", {class: "tk-envleg"}, h("span", null, icon(P.ok, 13), t("ts.env.leg.free")), h("span", null, icon(P.ask, 13), t("ts.env.leg.asks")), h("span", null, icon(P.risk, 13), t("ts.env.leg.risk")));
    let node;
    if (list.length || linked) node = h("div", {class: "tk-envb"}, grid, strip, legend);
    else {
      const go = typeof SETTINGS !== "undefined" ? h("button", {type: "button", class: "act", title: t("desk.set.open.none.listed")}, t("ts.env.none.go")) : null;
      if (go) go.addEventListener("click", () => SETTINGS.open("connections"));
      node = h("div", {class: "tk-envb"}, h("p", {class: "sub"}, t("desk.set.open.none.listed")), go);
    }
    return {
      node, boxes, linkBox, paint: paintAll,
      wanted: () => [...boxes].filter(([, one]) => one.box.checked).map(([name]) => name),
      changed: () => [...boxes].some(([, one]) => one.box.checked !== one.was),
    };
  }

  // --- the linked tickets: chips with ✕, a box and Link. `opts`: {now: [refs the task has], items: [{ref, url, label, id}] (what the task page knows of them), types: [{type}], can, ph}.
  // The chips take away and add in memory; the owner reads `keep` (a Set of the refs of `now` that stay) and `added` (new refs) when it applies. `add()` puts the typed ref among them and returns "" or what is wrong.
  function tickets(opts) {
    const items = opts.items || [], now = opts.now || [], types = opts.types || [];
    const keep = new Set(now), added = [];
    const chips = h("div", {class: "tk-chips"});
    const say = h("p", {class: "bad tk-field-err"});
    const input = h("input", {type: "text", class: "tk-ticket-in", maxlength: 80, autocomplete: "off", spellcheck: "false", placeholder: types.length ? types.slice(0, 2).map((one) => one.type + ":" + (one.example || "id")).join(" ") : t("desk.links.ph"), "aria-label": t("desk.links.add"), disabled: opts.can ? null : "disabled"});
    const go = h("button", {type: "button", class: "act big", disabled: opts.can ? null : "disabled"}, t("desk.links.go"));
    const paint = () => chips.replaceChildren(...[...now.filter((ref) => keep.has(ref)), ...added].map((ref) => {
      const item = items.find((one) => one.ref === ref);
      const off = h("button", {type: "button", class: "tk-chip-x", "aria-label": t("desk.links.remove") + " " + ref, title: t("desk.links.remove"), disabled: opts.can ? null : "disabled"}, "×");
      off.addEventListener("click", () => { if (keep.has(ref)) keep.delete(ref); else added.splice(added.indexOf(ref), 1); paint(); if (opts.onChange) opts.onChange(); });
      const body = item && item.url ? h("a", {href: item.url, target: "_blank", rel: "noopener noreferrer", title: [item.label ? item.label + " " + item.id : ref, item.url].join("\n")}, icon(P.arrowOut, 11), ref) : h("span", {title: item ? t("desk.link.nourl") : t(opts.newTip || "desk.rw.set.tickets.new")}, ref);
      return h("span", {class: "tk-chip" + (item ? "" : " new")}, body, off);
    }));
    function add() {
      const ref = input.value.trim(), kind = ref.split(":")[0];
      say.textContent = "";
      if (!ref) return "";
      if (!LINK_FORM.test(ref)) { say.textContent = /^[a-z][a-z0-9]{0,15}:[A-Za-z0-9._#/-]+$/.test(ref) ? t("desk.links.long") : t("desk.links.bad"); return say.textContent; }
      if (types.length && !types.some((one) => one.type === kind)) { say.textContent = t("desk.links.type", {type: kind, types: types.map((one) => one.type).join(", ")}); return say.textContent; }
      if (now.includes(ref)) keep.add(ref); else if (!added.includes(ref)) added.push(ref);
      input.value = ""; paint();
      if (opts.onChange) opts.onChange();
      return "";
    }
    go.addEventListener("click", add);
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); add(); } });
    paint();
    return {chips, input, go, say, keep, added, add, pending: () => Boolean(input.value.trim()), error: () => say.textContent, paint, refs: () => [...now.filter((ref) => keep.has(ref)), ...added],
      node: h("div", {class: "tk-row tk-row-col"}, chips, h("div", {class: "tk-ticket-add"}, input, go), say)};
  }

  // --- New task's panel ---------------------------------------------------------------------------------------------------------------------
  // The state is kept in the form (so the draft keeps it); every change is live, the window has no Apply. `opts`: {envs, types, review: {max}, workers: {max}, model: () => {words, tip}, state (the saved one), onChange(state)}.
  // `state`: {writes: [names], review: n (0 off), workers: n (1 off), autorun: bool, credits: n | null, tickets: [refs]}.
  const EMPTY = () => ({writes: [], review: 0, workers: 1, autorun: false, credits: null, tickets: []});
  const CREDIT_PICKS = [10, 30];
  function fresh(saved) {
    const s = Object.assign(EMPTY(), saved || {});
    s.writes = Array.isArray(s.writes) ? s.writes.filter((one) => typeof one === "string") : [];
    s.tickets = Array.isArray(s.tickets) ? s.tickets.filter((one) => typeof one === "string") : [];
    s.review = Number(s.review) > 0 ? Math.floor(Number(s.review)) : 0;
    s.workers = Number(s.workers) > 1 ? Math.floor(Number(s.workers)) : 1;
    s.credits = Number(s.credits) > 0 ? Math.floor(Number(s.credits)) : null;
    s.autorun = s.autorun === true;
    return s;
  }
  // What differs from the defaults, as lines for the hover and a short summary for beside the icon.
  function changes(state, model) {
    const lines = [], short = [];
    if (state.writes.length) { lines.push(t("ts.sum.writes", {names: state.writes.join(", ")})); short.push(t("ts.sum.writes", {names: state.writes.join(", ")})); }
    if (state.review) { const w = state.review > 1 ? t("desk.sa.sum.rv", {n: state.review}) : t("desk.sa.rv"); lines.push(t("desk.sa.rv") + (state.review > 1 ? t("board.colon") + t("desk.sa.sum.rv", {n: state.review}) : "")); short.push(w); }
    if (state.workers > 1) { lines.push(t("desk.sa.wk") + t("board.colon") + t("desk.sa.sum.wk", {n: state.workers})); short.push(t("desk.sa.sum.wk", {n: state.workers})); }
    if (state.autorun) { lines.push(t("ts.new.autorun")); short.push(t("ts.new.autorun.short")); }
    if (state.credits) { lines.push(t("desk.sa.limit.short") + t("board.colon") + state.credits); short.push(t("ts.sum.credits", {n: state.credits})); }
    if (state.tickets.length) { lines.push(t("ts.sum.tickets", {refs: state.tickets.join(", ")})); short.push(t("ts.sum.tickets", {refs: state.tickets.join(", ")})); }
    return {lines, short: short.join(" · "), count: lines.length, tip: [lines.length ? t("ts.hover.head") : t("ts.hover.same"), ...lines, model && model.words ? t("ts.new.model") + t("board.colon") + model.words : ""].filter(Boolean).join("\n")};
  }
  function newTask(opts) {
    const state = fresh(opts.state);
    let win = null;
    const api = {
      state: () => state,
      set(saved) { Object.assign(state, fresh(saved)); },
      changes: () => changes(state, opts.model ? opts.model() : null),
      isOpen: () => Boolean(win),
      error(text) { if (win) win.errors.textContent = text || ""; },
      open() {
        if (win) return;
        const val = (one) => (typeof one === "function" ? one() : one);  // the options of the board come after the form is drawn: asked when the window opens
        const env = environments({envs: (val(opts.envs) || []).map((item) => Object.assign({}, item, {open: state.writes.includes(item.name)})), links: null, can: true, onChange: () => { state.writes = env.wanted(); changed(); }});
        const tix = tickets({now: [], items: [], types: val(opts.types) || [], can: true, newTip: "ts.new.ticket.tip", onChange: () => { state.tickets = tix.refs(); changed(); }});
        tix.added.push(...state.tickets); tix.paint();
        const changed = () => { if (opts.onChange) opts.onChange(state); };
        // Subagents: three switches that mix freely, and one Credits limit for the whole task (the Subagents window of the task page says the same, with its figures).
        const rvMax = Math.max(1, Number(val(opts.review) && val(opts.review).max) || 5), wkMax = Math.max(2, Number(val(opts.workers) && val(opts.workers).max) || 3);
        const picks = (values, current, pick, label) => h("span", {class: "tk-picks", role: "group", "aria-label": label, title: label}, values.map((n) => {
          const chip = h("button", {type: "button", class: "chip" + (n === current() ? " on" : ""), "aria-pressed": n === current() ? "true" : "false"}, String(n));
          chip.addEventListener("click", () => { pick(n); drawTeam(); });
          return chip;
        }));
        const rvSwitch = toggle(state.review > 0, t("desk.sa.rv"), false), wkSwitch = toggle(state.workers > 1, t("desk.sa.wk"), false), arSwitch = toggle(state.autorun, t("ts.new.autorun"), false);
        const team = h("div", {class: "tk-team"});
        const limitBox = h("input", {type: "number", min: "1", step: "1", class: "tk-limit-in", "aria-label": t("desk.sa.limit.num.tip"), title: t("desk.sa.limit.num.tip"), placeholder: "…"});
        const row = (label, tip, extra, box) => h("div", {class: "tk-row"}, h("span", {class: "tk-row-n", title: tip, tabindex: "0"}, h("b", null, label)), extra || h("span"), box);
        function drawTeam() {
          rvSwitch.checked = state.review > 0; wkSwitch.checked = state.workers > 1; arSwitch.checked = state.autorun;
          const limit = h("div", {class: "tk-row"}, h("span", {class: "tk-row-n", title: t("desk.sa.limit.tip"), tabindex: "0"}, h("b", null, t("desk.sa.limit.short"))),
            h("span", {class: "tk-picks tk-limit"}, CREDIT_PICKS.map((n) => {
              const chip = h("button", {type: "button", class: "chip" + (state.credits === n ? " on" : ""), "aria-pressed": state.credits === n ? "true" : "false"}, String(n));
              chip.addEventListener("click", () => { state.credits = n; limitBox.value = ""; drawTeam(); changed(); });
              return chip;
            }), limitBox, (() => {
              const none = h("button", {type: "button", class: "chip" + (state.credits === null ? " on" : ""), "aria-pressed": state.credits === null ? "true" : "false", title: t("desk.sa.limit.none.tip")}, t("desk.sa.limit.none"));
              none.addEventListener("click", () => { state.credits = null; limitBox.value = ""; drawTeam(); changed(); });
              return none;
            })()), h("span"));
          if (state.credits !== null && !CREDIT_PICKS.includes(state.credits)) limitBox.value = String(state.credits);
          team.replaceChildren(
            row(t("desk.sa.rv"), t("desk.sa.rv.words"), state.review ? picks(Array.from({length: rvMax}, (_, i) => i + 1), () => state.review, (n) => { state.review = n; changed(); }, t("desk.sa.rv.n")) : null, rvSwitch),
            row(t("desk.sa.wk"), t("desk.sa.wk.words"), state.workers > 1 ? picks(Array.from({length: wkMax - 1}, (_, i) => i + 2), () => state.workers, (n) => { state.workers = n; changed(); }, t("desk.sa.wk.n")) : null, wkSwitch),
            row(t("ts.new.autorun"), t("ts.new.autorun.tip"), null, arSwitch), limit);
        }
        rvSwitch.addEventListener("change", () => { state.review = rvSwitch.checked ? 1 : 0; drawTeam(); changed(); });
        wkSwitch.addEventListener("change", () => { state.workers = wkSwitch.checked ? 2 : 1; drawTeam(); changed(); });
        arSwitch.addEventListener("change", () => { state.autorun = arSwitch.checked; drawTeam(); changed(); });
        limitBox.addEventListener("input", () => { const n = Math.floor(Number(limitBox.value)); state.credits = n > 0 ? n : null; changed(); });
        limitBox.addEventListener("change", () => drawTeam());
        drawTeam();
        const model = opts.model ? opts.model() : {words: "", tip: ""};
        const modelRow = h("div", {class: "tk-row", title: model.tip || t("ts.new.model.tip")}, h("span", {class: "tk-row-n"}, h("b", null, t("ts.new.model"))), h("span", {class: "tk-modelwords"}, model.words || t("ts.new.model.none")), h("span"));
        const sectionNow = (paths, title, tip, rows) => section(paths, title, tip, rows);
        win = dialog({
          title: t("desk.rw.set.title"), sub: t("ts.new.sub"), cls: "tk-newdlg",
          body: [
            sectionNow(P.door, t("desk.rw.set.envs"), [t("desk.set.open.tip.pick"), t("desk.set.open.account")].join("\n\n"), env.node),
            sectionNow(P.agent, t("desk.sa.title"), t("desk.sa.title.tip"), team),
            sectionNow(P.brain, t("ts.new.model.h"), t("desk.rw.set.brain.tip"), [modelRow, h("div", {class: "tk-row tk-row-col"}, h("b", null, t("desk.rw.set.tickets")), tix.node)]),
          ],
          onClose: () => { if (tix.pending()) { tix.add(); } win = null; if (opts.onClose) opts.onClose(); },
        });
        if (opts.focus) opts.focus(win);
      },
    };
    return api;
  }

  return {icon, paths: P, toggle, section, dialog, environments, tickets, newTask, changes, fresh, LINK_FORM};
})();
