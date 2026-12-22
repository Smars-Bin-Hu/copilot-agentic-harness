// Subagents (front-end rework, F42–F66): one window for how a task runs. Three switches that mix freely (Independent review, Parallel workers, Autorun) and one credits limit for the
// whole task. The main agent runs the flow; workers and reviewers are its subagents. The figures are drawn from the state (circles are agents). Only in a served page.
// Data: `GET /api/subagents?task=` (`status`: review, workers, autorun, credits, spent, spent_known, reached) and `POST /api/subagents` {task, review, workers, credits}
// (SUBAGENTS-API draft 1) and, with AUTORUN-API draft 1, `autorun` true/false with `main_model`, `worker_model`, `compact_percent` (left out while Harness cost optimization is on: the
// server keeps "auto" and the model routing picks). No code is typed (F47). A closed task's checks after the close stay `review set` (the route refuses a closed task). A board without
// the route answers 404: review then goes through `review set`, and the window says plainly that the rest is not available yet. Nothing is faked.
"use strict";

const SUBAGENTS = (function () {
  const NS = "http://www.w3.org/2000/svg";
  const COMPACT = [50, 70, 85];  // the quick picks of "Compact at"; the policy value is added when it is another one
  const QUICK = [500, 1000, 2000];
  const absent = (error) => Boolean(error && error.status === 404);
  const nonEmpty = (value) => value !== null && value !== undefined && value !== "";
  const LIMIT_MAX = 1000000000;  // subagents.MAX_CREDITS
  // W4-01: the limit is taken as typed or refused with the reason; nothing is stripped ("1.5" was stored as 15). Empty is no limit; 0, a sign, a point or a letter is refused
  const limitOk = (text) => text === "" || (/^[0-9]{1,10}$/.test(text) && Number(text) >= 1 && Number(text) <= LIMIT_MAX);

  // --- the figures: SVG built from nodes (no markup strings) -------------------------------------------------------------
  function sv(name, attrs, ...kids) {
    const node = document.createElementNS(NS, name);
    for (const [key, value] of Object.entries(attrs || {})) if (value !== null && value !== undefined) node.setAttribute(key, String(value));
    for (const kid of kids.flat(Infinity)) if (kid) node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return node;
  }
  const svgBox = (w, h0, kids, off, label) => sv("svg", {viewBox: "0 0 " + w + " " + h0, class: off ? "off" : null, role: "img", "aria-label": label || null, focusable: "false"}, kids);
  const spread = (n, mid, gap) => Array.from({length: n}, (_, i) => mid + (i - (n - 1) / 2) * gap);
  const line = (d, cls) => sv("path", {class: "fg-l" + (cls ? " " + cls : ""), d});
  const ring = (x, y, r) => sv("circle", {class: "fg-m", cx: x, cy: y, r});
  const dot = (x, y, r, cls) => sv("circle", {class: cls || "fg-a", cx: x, cy: y, r});
  const text = (x, y, words, anchor) => sv("text", {class: "fg-t", x, y, "text-anchor": anchor || null}, words);
  const tick = (x, y, s) => sv("path", {class: "fg-rk", d: "M" + (x - s) + " " + y + "l" + s * 0.7 + " " + s * 0.7 + "l" + s * 1.2 + " " + -s * 1.4});
  const rev = (x, y, r) => [sv("circle", {class: "fg-r", cx: x, cy: y, r}), tick(x - 1, y + 1, r * 0.42)];
  const dia = (x, y) => sv("rect", {class: "fg-p", x: x - 5, y: y - 5, width: 10, height: 10, rx: 2, transform: "rotate(45 " + x + " " + y + ")"});

  // 1. review: one fresh reviewer after the other; n = passes in a row (serial, F57)
  function figRv(S) {
    const n = Math.max(1, Math.min(S.rv || 1, 6)), xs = n === 1 ? [170] : n === 2 ? [140, 190] : n === 3 ? [124, 162, 200] : spread(n, 164, n > 4 ? 22 : 27), rr = n > 4 ? 8.5 : n > 3 ? 10 : n > 2 ? 11 : 12;  // one circle per pass, up to 6 drawn
    return svgBox(240, 104, [line("M72 46 H" + xs[n - 1], S.rv ? "fg-go" : "fg-d"),
      S.rv ? [line("M" + xs[0] + " 60 C" + xs[0] + " 82 56 82 56 64", "fg-d"), line("M51 70 l5 -6 l5 6")] : null,
      dot(56, 46, 16), xs.map((x) => rev(x, 46, rr)),
      text(S.rv ? 118 : 56, 98, S.rv ? t("desk.sa.fig.rv.fail") : t("desk.sa.fig.rv.does"), "middle"),
      text((xs[0] + xs[n - 1]) / 2, S.rv ? 22 : 98, S.rv ? (S.rv > 1 ? t("desk.sa.fig.rv.n", {n: S.rv}) : t("desk.sa.fig.rv.one")) : t("desk.sa.fig.rv.self"), "middle")], !S.rv);
  }
  // 2. workers: the main agent hands out files and gets summaries back
  function figWk(S) {
    const k = S.wk, ys = spread(k, 46, 30), on = k > 1;
    return svgBox(240, 104, [ys.map((y) => [line("M50 46 C80 46 84 " + y + " 108 " + y, on ? "fg-go" : ""), line("M132 " + y + " C160 " + y + " 164 46 190 46", on ? "fg-go" : "")]),
      ring(36, 46, 14), ring(204, 46, 14), ys.map((y) => dot(120, y, 12)),
      text(4, 98, t("desk.sa.fig.wk.out"), "start"), text(236, 98, t("desk.sa.fig.wk.back"), "end")], !on);
  }
  // 3. autorun: off = one chat carries every step; on = the main agent gives every step to a fresh worker
  function figAr(S) {
    const xs = [70, 120, 170];
    if (!S.ar) return svgBox(240, 104, [line("M40 46 H200"), dot(40, 46, 14), xs.concat(210).map((x) => dot(x, 46, 6, "fg-s")), text(120, 98, t("desk.sa.fig.ar.off"), "middle")], true);
    return svgBox(240, 104, [xs.map((x) => line("M36 24 C" + (x - 30) + " 24 " + x + " 30 " + x + " 46", "fg-go")), line("M70 60 H200 m-7 -6 l7 6 l-7 6"),
      ring(36, 24, 13), xs.map((x) => dot(x, 60, 11)), text(120, 98, t("desk.sa.fig.ar.on"), "middle")], false);
  }
  // The example: the main agent (ring) runs the flow on the top line, with the plan's checkpoints; workers and reviewers hang below it (F60).
  function lane(S, first) {
    const k = S.wk, n = S.rv, sub = S.ar || k > 1, my = 16, sy = sub || n ? 62 : 16, out = [];
    let x = 58;
    const drop = (x1, y2) => line("M" + x1 + " " + (my + 5) + " V" + y2, "fg-go");
    const work = (label, cnt, note, wide) => {
      if (!sub) { out.push(ring(x, my, 10), text(x, my + 26, label, "middle")); x += wide || 64; return; }
      const ys = spread(cnt, sy, 21), r = cnt > 2 ? 9 : 10;
      out.push(dot(x, my, 3, "fg-j"), drop(x, ys[0] - r), ys.map((y) => dot(x, y, r)), text(x + 16, sy + 4, label + (note ? " · " + note : "")));
      x += wide || 96;
    };
    const check = () => {
      out.push(dia(x, my), text(x + 10, my - 5, n ? (n > 1 ? t("desk.sa.fig.rv.n", {n}) : t("desk.sa.lane.review")) : t("desk.sa.lane.self")));
      if (n) { out.push(drop(x, sy - 9)); for (let i = 0; i < n; i++) { if (i) out.push(line("M" + (x + 26 * i - 17) + " " + sy + " h8", "fg-go")); out.push(rev(x + 26 * i, sy, 9)); } }
      x += Math.max(n ? 26 * n + 40 : 0, 130);
    };
    const a = first, b = first + 1, c = first + 2;
    if (k > 1) { work(t("desk.sa.lane.step", {n: a}), k, t("desk.sa.lane.split"), 170); check(); work(t("desk.sa.lane.steps", {a: b, b: c}), 2, t("desk.sa.lane.side"), 170); check(); }
    else { work(t("desk.sa.lane.step", {n: a}), 1); work(t("desk.sa.lane.step", {n: b}), 1); if (sub) x += 10; check(); work(t("desk.sa.lane.step", {n: c}), 1); check(); }
    const end = x - 10, vw = Math.max(end + 70, 330), h0 = sub || n ? (k > 2 ? 96 : 86) : 50;
    const svg = svgBox(vw, h0, [line("M30 " + my + " H" + end), line("M" + (end - 7) + " " + (my - 6) + "l7 6l-7 6"), text(end + 8, my + 4, t("desk.sa.lane.done")), ring(18, my, 12), out], false,
      t("desk.sa.lane.label", {a, c}));
    svg.setAttribute("width", String(Math.round(vw * 1.25)));
    svg.setAttribute("preserveAspectRatio", "xMinYMid meet");
    return svg;
  }
  function say(S) {
    const a = [S.wk > 1 ? t("desk.sa.say.wk", {n: S.wk}) : S.ar ? t("desk.sa.say.ar1") : t("desk.sa.say.self"),
      S.rv ? (S.rv > 1 ? t("desk.sa.say.rvn", {n: S.rv}) : t("desk.sa.say.rv1")) : t("desk.sa.say.rv0"), S.ar ? t("desk.sa.say.end") : ""];
    return a.filter(Boolean).join(" · ") + ".";
  }

  // --- the window ---------------------------------------------------------------------------------------------------
  // `ctx` (desk.js): task, row (for autorun's Start window), closed, past, review {n, max, can}, autorun (on now), used (credits of this task, or null), harness (cost optimization on),
  // chatModel (the name of the chat's model), first (the first step of the example), stopRun (a running autorun can be stopped).
  function open(ctx, preset) {
    const view = {team: undefined, picks: null};  // team: undefined = not read yet, null = the board has no /api/subagents (404), an object = its `status`
    const S = {rv: ctx.review.n || 0, wk: 1, ar: Boolean(ctx.autorun), limit: "", main: "", work: "", comp: ""};
    const was = Object.assign({}, S);
    if (preset && preset.autorun) S.ar = true;
    const last = {}, touched = new Set();  // the picks the last run was switched on with (status.picks), and what the person has set here
    const prefill = () => { if (!preset) return; if (preset.model) S.work = String(preset.model); if (nonEmpty(preset.limit)) S.limit = String(preset.limit); };
    prefill();
    const top = SERVE.head(t("desk.sa.title"), {tip: t("desk.sa.title.tip") + "\n\n" + (ctx.title || ctx.task)});  // F53: no line under the title; the task's name is in its hover card
    const said = h("div", {role: "alert"});
    const apply = h("button", {type: "button", class: "act primary"}, t("desk.sa.apply"));
    const cancel = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const switchOf = (label) => { const box = h("input", {type: "checkbox", role: "switch", class: "tk-switch", "aria-label": label}); return box; };
    const chipsOf = (values, label, fmt) => h("span", {class: "chips", role: "radiogroup", "aria-label": label}, values.map((v) => h("button", {type: "button", class: "chip", role: "radio", "data-v": String(v)}, fmt ? fmt(v) : String(v))));
    // cards
    const card = (id, title, words, sw, opt) => {
      const fig = h("div", {class: "sgd-fig"});
      const node = h("article", {class: "sgd-card", "data-k": id}, fig, h("div", {class: "sgd-row"}, h("h3", null, title), sw), h("p", {class: "sgd-words"}, words), opt);
      return {node, fig};
    };
    const swRv = switchOf(t("desk.sa.rv")), swWk = switchOf(t("desk.sa.wk")), swAr = switchOf(t("desk.sa.ar"));
    // every number the server allows (`review.max_n`, default 5; the person, 2026-12-01: offer them all), and a task's own number when it is set higher
    const rvMax = Math.max(1, Number(ctx.review.max) || 5), rvChoices = Array.from({length: rvMax}, (_, i) => i + 1);
    const nRv = chipsOf(rvChoices.concat(ctx.review.n > rvMax ? [ctx.review.n] : []), t("desk.sa.rv.n")), nWk = chipsOf([2, 3], t("desk.sa.wk.n"));
    const optRv = h("div", {class: "sgd-opt"}, h("span", {class: "sub", title: t("desk.sa.rv.n.tip") + "\n\n" + t("desk.rv.cost"), tabindex: "0"}, t("desk.sa.rv.n")), nRv);
    const optWk = h("div", {class: "sgd-opt"}, h("span", {class: "sub", title: t("desk.sa.wk.n.tip"), tabindex: "0"}, t("desk.sa.wk.n")), nWk);
    const sel = (key) => h("select", {required: "", "aria-label": t("desk.sa.ar." + key), title: t("desk.sa.ar." + key + ".tip")}, h("option", {value: ""}, t("desk.sa.ar.choose")));
    const selMain = sel("main"), selWork = sel("work"), selComp = sel("comp");
    const pick = (key, select) => h("label", {class: "sgd-sel"}, h("span", {class: "sub"}, t("desk.sa.ar." + key)), select);
    const needNote = h("p", {class: "sub sgd-picknote", hidden: ""});
    const optAr = h("div", {class: "sgd-opt sgd-need"}, pick("main", selMain), pick("work", selWork), pick("comp", selComp), needNote);
    const coMain = h("b", {tabindex: "0"});
    const coComp = h("b", {tabindex: "0", title: t("desk.sa.co.comp.tip")});
    const coWork = h("b", {tabindex: "0", title: t("desk.sa.co.work.tip")}, t("desk.sa.co.work"));
    const modelLabelOf = (id) => { const all = [...((view.preview && view.preview.models) || []), ...((view.preview && view.preview.manager_models) || []), ...(ctx.models || [])]; const one = all.find((item) => item.id === id); return modelLabel(id, one && one.name); };
    const optCo = h("div", {class: "sgd-opt sgd-co"}, h("span", {class: "sgd-cobadge", title: t("desk.sa.co.tip"), tabindex: "0"}, t("desk.sa.co")),
      h("span", {class: "sub"}, t("desk.sa.ar.main"), " ", coMain), h("span", {class: "sub"}, t("desk.sa.ar.work"), " ", coWork),
      h("span", {class: "sub"}, t("desk.sa.ar.comp"), " ", coComp));
    const cRv = card("rv", t("desk.sa.rv"), t(ctx.closed ? "desk.sa.rv.words.closed" : "desk.sa.rv.words"), swRv, optRv);
    const cWk = card("wk", t("desk.sa.wk"), t("desk.sa.wk.words"), swWk, optWk);
    const cAr = card("ar", t("desk.sa.ar"), t("desk.sa.ar.words"), swAr, h("div", null, optAr, optCo));
    // the example
    const sayLine = h("span", {class: "sub"});
    const laneBox = h("div", {class: "sgd-lane"});
    const legend = h("div", {class: "sgd-leg sub"}, [["m", "main"], ["a", "worker"], ["r", "reviewer"], ["p", "check"]].map(([cls, key]) => h("span", null, h("i", {class: "lg " + cls}), t("desk.sa.leg." + key))));
    const example = h("section", {class: "sgd-now", "aria-live": "polite"}, h("div", {class: "sgd-nowh"}, h("b", null, t("desk.sa.example")), sayLine), laneBox, legend);
    // the credits limit
    const num = h("input", {type: "text", inputmode: "numeric", class: "sgd-num", "aria-label": t("desk.sa.limit"), title: t("desk.sa.limit.num.tip"), placeholder: t("desk.sa.limit.none")});
    const quick = h("span", {class: "chips", role: "group", "aria-label": t("desk.sa.limit.quick")}, QUICK.map((v) => h("button", {type: "button", class: "chip", "data-v": String(v)}, amount(v))),
      h("button", {type: "button", class: "chip", "data-v": "", title: t("desk.sa.limit.none.tip")}, t("desk.sa.limit.none")));
    const usedBar = h("span", {class: "sgd-used"}, h("i"));
    const usedWords = h("span", {class: "sub"});
    const limitBox = h("div", {class: "sgd-lim"}, h("span", {class: "sub", title: t("desk.sa.limit.tip"), tabindex: "0"}, t("desk.sa.limit")), num, quick, usedBar, usedWords);
    const note = h("p", {class: "sub sgd-avail", hidden: ""});
    const body = h("div", {class: "sgd-body"}, h("div", {class: "sgd-cards"}, cRv.node, cWk.node, cAr.node), example, note);
    const foot = SERVE.foot(said, [cancel, apply], limitBox);
    const win = SERVE.dialog([top.node, body, foot], false, {cls: "fm big sgd-dlg", focus: swRv});
    win.holds = () => false;  // nothing typed is lost by Esc: every value is read again when the window opens
    if (top.x) top.x.addEventListener("click", win.close);
    cancel.addEventListener("click", win.close);

    // what may be changed here and now
    const live = !ctx.past;
    const canTeam = () => Boolean(view.team && typeof view.team === "object" && !ctx.closed);  // the route refuses a closed task: its checks after the close are `review set`
    const unavailable = () => {  // the parts the person changed that this board cannot do: their names, for one plain line
      if (canTeam()) return [];
      const out = [];
      if (S.wk !== was.wk) out.push(t("desk.sa.wk"));
      if (S.limit !== was.limit) out.push(t("desk.sa.limit.short"));
      if (S.ar !== was.ar) out.push(t("desk.sa.ar"));
      return out;
    };
    // The three selects start with the last run's picks (`auto` is no pick); the person's own choice and a preset stay
    function takeLast(picks) {
      for (const [key, name] of [["main", "main_model"], ["work", "worker_model"], ["comp", "compact_percent"]]) {
        const value = picks && picks[name];
        if (!nonEmpty(value) || value === "auto") continue;
        last[key] = String(value);
        if (!S[key] && !touched.has(key)) S[key] = last[key];
      }
      if (view.preview) fillPicks(view.preview.models, view.preview.manager_models, view.preview.compact_percent);  // the lists came first
    }
    // The pickers whose model of the last run the host no longer lists: said under the selects, with the role
    const goneNotes = () => (view.preview ? [["main", selMain], ["work", selWork]] : []).filter(([key, select]) => !S[key] && last[key] && ![...select.options].some((o) => o.value === last[key]))
      .map(([key]) => t("desk.sa.gone", {id: last[key], role: t("desk.sa.ar." + key)}));
    const missingPicks = () => (S.ar && !was.ar && !ctx.harness ? ["main", "work", "comp"].filter((key) => !S[key]) : []);
    function draw() {
      swRv.checked = S.rv > 0; swWk.checked = S.wk > 1; swAr.checked = S.ar;
      swRv.disabled = !live || !ctx.review.can; swWk.disabled = !live || ctx.closed; swAr.disabled = !live || ctx.closed;
      for (const [sw, key] of [[swRv, "rv"], [swWk, "wk"], [swAr, "ar"]]) sw.title = sw.disabled ? t(ctx.closed && key !== "rv" ? "desk.sa.closed" : ctx.past ? "desk.sa.past" : "desk.sa.cannot") : "";
      cRv.node.classList.toggle("on", S.rv > 0); cWk.node.classList.toggle("on", S.wk > 1); cAr.node.classList.toggle("on", S.ar);
      optRv.hidden = !S.rv; optWk.hidden = S.wk < 2;
      for (const b of nRv.children) { const on = Number(b.dataset.v) === S.rv; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); b.disabled = swRv.disabled; }
      for (const b of nWk.children) { const on = Number(b.dataset.v) === S.wk; b.classList.toggle("on", on); b.setAttribute("aria-checked", String(on)); b.disabled = swWk.disabled; }
      cRv.fig.replaceChildren(figRv(S)); cWk.fig.replaceChildren(figWk(S)); cAr.fig.replaceChildren(figAr(S));
      laneBox.replaceChildren(lane(S, ctx.first || 1)); sayLine.textContent = say(S);
      optAr.hidden = !S.ar || ctx.harness || was.ar; optCo.hidden = !S.ar || !ctx.harness;  // a run that is on keeps the picks it started with
      // status.picked (AUTORUN-API, from the model routing): what the harness chose for the "auto" picks of the last run, each role {model, effort, reason}; null when not known.
      // Named when known; else the plain words (a flow model / this chat's model / by the harness). Nothing is guessed.
      const picked = (view.team && view.team.picked) || null, role = (key) => (picked && picked[key] && picked[key].model ? picked[key] : null);
      const named = (one) => modelLabelOf(one.model) + (one.effort ? " · " + one.effort : "");
      coMain.textContent = role("main") ? named(role("main")) : S.rv ? t("desk.sa.co.flow") : t("desk.sa.co.asnow", {model: ctx.chatModel || t("desk.sa.co.chat")});
      coMain.title = S.rv ? t("desk.sa.co.flow.tip") : t("desk.sa.co.asnow.tip");
      coWork.textContent = role("worker") ? named(role("worker")) : t("desk.sa.co.work");
      const comp = picked && nonEmpty(picked.compact_percent) ? picked.compact_percent : null;
      coComp.textContent = nonEmpty(comp) ? comp + "%" : t("desk.sa.co.byharness");
      for (const [select, key] of [[selMain, "main"], [selWork, "work"], [selComp, "comp"]]) select.classList.toggle("miss", !S[key]);
      // the limit
      const v = S.limit;
      if (num.value !== v) num.value = v;
      const badLimit = !limitOk(v.trim());
      num.classList.toggle("bad", badLimit); num.setAttribute("aria-invalid", String(badLimit));
      if (badLimit) said.textContent = t("desk.sa.limit.bad"); else if (said.textContent === t("desk.sa.limit.bad")) said.textContent = "";
      for (const c of quick.children) c.classList.toggle("on", c.dataset.v === v);
      const used = ctx.used;
      usedBar.hidden = !v || badLimit || used === null || used === undefined;
      if (!usedBar.hidden) usedBar.firstElementChild.style.width = Math.min(100, (used / Math.max(1, Number(v))) * 100).toFixed(1) + "%";
      usedWords.textContent = used === null || used === undefined ? t("desk.sa.used.unknown") : t("desk.sa.used", {n: amount(used)});
      usedWords.title = used === null || used === undefined ? t("desk.sa.used.unknown.tip") : t("desk.sa.used.tip", {n: amount(used)});
      if (view.team && view.team.spent_known === false) usedWords.title = t("desk.sa.used.unknown.tip") + "\n" + t("desk.sa.used.nostop");
      num.disabled = quick.disabled = !live || ctx.closed;
      for (const c of quick.children) c.disabled = num.disabled;
      // Apply: grey with the reason while a pick is missing (RULES 14); a part this board cannot do is said under the cards before the press
      const missing = missingPicks(), off = unavailable();
      apply.classList.toggle("is-off", missing.length > 0 || badLimit);
      apply.setAttribute("aria-disabled", String(missing.length > 0 || badLimit));
      apply.title = badLimit ? t("desk.sa.limit.bad") : missing.length ? t("desk.sa.need", {what: missing.map((key) => t("desk.sa.ar." + key)).join(", ")}) : t("desk.sa.apply.tip");
      needNote.hidden = !missing.length; needNote.textContent = missing.length ? goneNotes().join(" ") || t("desk.sa.need.short") : "";
      const lines = [];
      if (off.length) lines.push(t("desk.sa.notyet", {what: off.join(", ")}));
      if (view.team && view.team.reached) lines.push(t("desk.sa.reached"));
      if (preset && preset.model && S.ar && !was.ar) lines.push(t("desk.sa.prefilled"));  // Super's words picked the workers' model: said, so the person checks it
      if (view.team === undefined) lines.push(t("desk.sa.reading"));
      note.hidden = !lines.length; note.textContent = lines.join(" ");
      if (!off.length) note.classList.remove("hot");
    }
    // 1.9.2 (F4): what autorun lacks (no plan, not approved, no step) is said in plain words with the way: the agent writes it, one button asks. No command is named here.
    // `found`: {words: [..], ask: "text for the agent" or ""} (the status's `autorun_needs`, or the `refused` of an Apply). The switch goes back to off; the other switches stay as they are.
    function showNeeds(found) {
      const words = (found && found.words) || (found && found.autorun ? [found.autorun] : []);
      const ask = h("button", {type: "button", class: "act primary sgd-ask", hidden: found && found.ask ? null : "hidden", title: t("desk.sa.ask.tip")}, t("desk.sa.ask"));
      const line = h("p", {class: "sgd-needs"}, ...SERVE.reasons(words.join("\n")));
      ask.addEventListener("click", () => {
        ask.disabled = true; ask.textContent = t("board.serve.working");
        ACTIONS.call("/api/send", {task: ctx.task, kind: "answer", body: found.ask, lang: "", note: ""}, {act: "ask"}).then(() => { ask.textContent = t("desk.sa.ask.sent"); SERVE.done(); },
          (error) => { ask.disabled = false; ask.textContent = t("desk.sa.ask"); said.replaceChildren(...SERVE.reasons((error && error.message) || String(error))); });
      });
      const conns = found && found.conns && typeof window.OPEN_TASK_SETTINGS === "function";  // the plan's connections are not open: the This task window opens them
      const open = conns ? h("button", {type: "button", class: "act sgd-ask", title: t("desk.sa.conn.open.tip")}, t("desk.sa.conn.open")) : "";
      if (open) open.addEventListener("click", () => { win.close(); window.OPEN_TASK_SETTINGS(); });
      said.replaceChildren(line, found && found.ask ? ask : "", open);
    }
    // the inputs
    swRv.addEventListener("change", () => { S.rv = swRv.checked ? Math.max(1, was.rv || 1) : 0; said.textContent = ""; draw(); });
    swWk.addEventListener("change", () => { S.wk = swWk.checked ? 2 : 1; said.textContent = ""; draw(); });
    swAr.addEventListener("change", () => {
      const lacks = swAr.checked && !was.ar && view.team && view.team.autorun_needs;
      if (lacks) { S.ar = false; showNeeds(view.team.autorun_needs); draw(); return; }  // it cannot start now: the switch stays off, and the words say why and what to do
      S.ar = swAr.checked; touched.add("ar"); said.textContent = ""; if (S.ar) readPicks(); draw();
    });
    nRv.addEventListener("click", (event) => { const b = event.target.closest(".chip"); if (b && !b.disabled) { S.rv = Number(b.dataset.v); draw(); } });
    nWk.addEventListener("click", (event) => { const b = event.target.closest(".chip"); if (b && !b.disabled) { S.wk = Number(b.dataset.v); draw(); } });
    quick.addEventListener("click", (event) => { const b = event.target.closest(".chip"); if (b && !b.disabled) { S.limit = b.dataset.v; draw(); } });
    num.addEventListener("input", () => { S.limit = num.value.trim() === "" ? "" : num.value; draw(); });  // as typed: draw() writes back the same text, so the caret stays
    for (const [select, key] of [[selMain, "main"], [selWork, "work"], [selComp, "comp"]]) select.addEventListener("change", () => { S[key] = select.value; touched.add(key); draw(); });

    // The model lists of the three picks: what autorun's Start form offers today (`/api/autorun/on` preview). SUBAGENTS-API draft 1 does not carry them (autorun goal, model routing).
    function fillPicks(models, mains, percent) {
      const opt = (value, label) => h("option", {value: String(value)}, label);
      const short = (m) => String(m.name || m.id).replace(/^claude\s+/i, "");  // three picks side by side: the short name, the whole one on hover
      const modelOpt = (m) => { const node = opt(m.id, short(m)); node.title = m.name || m.id; return node; };
      selMain.replaceChildren(opt("", t("desk.sa.ar.choose")), ...(mains || []).map(modelOpt));
      selWork.replaceChildren(opt("", t("desk.sa.ar.choose")), ...(models || []).map(modelOpt));
      const steps = COMPACT.slice();
      for (const value of [percent, Number(last.comp)]) if (value > 0 && !steps.includes(value)) steps.push(value);
      selComp.replaceChildren(opt("", t("desk.sa.ar.choose")), ...steps.sort((a, b) => a - b).map((p) => opt(p, p + "%")));
      for (const [select, key] of [[selMain, "main"], [selWork, "work"], [selComp, "comp"]]) select.value = S[key] && [...select.options].some((o) => o.value === S[key]) ? S[key] : (S[key] = "");
      if (!(mains || []).length) { selMain.disabled = true; selMain.title = t("desk.autorun.start.noclaude"); }
    }
    function readPicks() {
      if (view.picks || ctx.harness) return;
      view.picks = "reading";
      SERVE.post("/api/autorun/on", {task: ctx.task, step: "preview"}).then((data) => {
        view.picks = "ok"; view.preview = data;
        if (typeof data.cost_optimization === "boolean" && data.cost_optimization !== ctx.harness) ctx.harness = data.cost_optimization;  // AUTORUN-API: the server says how it is now
        fillPicks(data.models, data.manager_models, data.compact_percent);
        if ((data.problems || []).length) { S.ar = was.ar; showNeeds({words: data.problems, ask: view.team && view.team.autorun_needs ? view.team.autorun_needs.ask : "", conns: Boolean(view.team && view.team.autorun_needs && view.team.autorun_needs.conns)}); }  // the board's words (F4): the switch goes back to off
        draw();
      }, (error) => { view.picks = null; said.replaceChildren(...SERVE.reasons(t("desk.sa.picks.fail", {why: (error && error.message) || String(error)}))); });
    }

    // What the window shows when it opens: `/api/subagents` (its `status`), or today's facts (absent: 404)
    SERVE.read("/api/subagents?task=" + encodeURIComponent(ctx.task)).then((data) => {
      const team = (data && data.status) || {};
      view.team = team;
      if (typeof team.review === "number" && !ctx.closed) S.rv = was.rv = team.review;
      if (typeof team.workers === "number") S.wk = was.wk = Math.max(1, team.workers);
      if (typeof team.autorun === "boolean" || typeof team.autorun === "string") was.ar = team.autorun === true || team.autorun === "on" || team.autorun === "questions", S.ar = touched.has("ar") ? S.ar : was.ar;  // AUTORUN-API draft 1: "off" | "on" | "questions" (a run waiting for its answers is still on)
      S.limit = was.limit = nonEmpty(team.credits) ? String(team.credits) : "";
      if (typeof team.spent === "number") ctx.used = team.spent; else if (team.spent_known === false) ctx.used = null;
      // the model lists are not in the status (AUTORUN-API): read from autorun's preview below
      takeLast(team.picks);
      if (preset && preset.autorun) S.ar = true;
      prefill();
      if (S.ar && !was.ar && team.autorun_needs) { S.ar = false; showNeeds(team.autorun_needs); }  // opened to turn autorun on, and it cannot start now (F4): said at once, the way shown
      if (S.ar) readPicks();
      draw();
    }, (error) => {
      view.team = absent(error) ? null : view.team === undefined ? null : view.team;
      if (!absent(error)) said.replaceChildren(...SERVE.reasons(t("desk.sa.read.fail", {why: (error && error.message) || String(error)})));
      if (S.ar && !was.ar) readPicks();
      draw();
    });
    draw();

    // Apply. With /api/subagents: one call for review, workers and credits. Without: what today's routes do, one after the other; a part they cannot do is refused before anything runs.
    function run() {
      if (apply.getAttribute("aria-disabled") === "true" || apply.disabled) { said.textContent = apply.title; return; }
      const off = unavailable();
      if (off.length) { said.textContent = ""; note.classList.remove("hot"); void note.offsetWidth; note.classList.add("hot"); return; }  // the line under the cards says it already: the press marks it, not a second copy
      const steps = [];
      let refused = null;  // 1.9.2 (F4): the board stored the other switches and refused only autorun: {autorun: words, needs, ask}
      if (canTeam()) {  // only the fields that changed: one left out is unchanged; never autorun's (the route refuses them for now)
        const body = {task: ctx.task};
        if (S.rv !== was.rv) body.review = S.rv;
        if (S.wk !== was.wk) body.workers = S.wk;
        if (S.limit !== was.limit) body.credits = S.limit === "" ? null : Number(S.limit.trim());
        if (S.ar !== was.ar) body.autorun = S.ar;  // on: the run starts with the picks below; off: the Stop of the run card
        if (S.ar && !was.ar && !ctx.harness) Object.assign(body, {main_model: S.main, worker_model: S.work, compact_percent: Number(S.comp)});  // cost optimization on: left out, the server keeps "auto"
        if (Object.keys(body).length > 1) steps.push(() => ACTIONS.call("/api/subagents", body, {act: "subagents"}).then((data) => { refused = (data && data.result && data.result.refused) || null; }));  // class 2, as boardacts.PATHS lists it
      } else if (S.rv !== was.rv) steps.push(() => ACTIONS.call("/api/act", {action: "review set", task: ctx.task, n: S.rv, step: "act"}, {act: "review set"}));
      if (!steps.length) { win.close(); return; }
      apply.disabled = true; cancel.disabled = true; said.textContent = "";
      apply.replaceChildren(spinner(), " " + t("desk.rw.set.applying"));
      steps.reduce((chain, step) => chain.then(step), Promise.resolve()).then(() => {
        if (refused) {  // only autorun goes back to off, with its reason; what the person set for the others is stored, and stays on the screen
          was.rv = S.rv; was.wk = S.wk; was.limit = S.limit; S.ar = was.ar;
          apply.disabled = false; cancel.disabled = false; apply.textContent = t("desk.sa.apply");
          showNeeds(refused); draw(); SERVE.done();
          return;
        }
        win.close(); SERVE.done();
        if (S.ar !== was.ar && typeof AUTORUN !== "undefined") AUTORUN.refresh();  // the run card shows the run at once
        if (ctx.onDone) ctx.onDone();
      }, (error) => {  // a refusal of the whole call (a limit out of range, the task closed): nothing was stored and S keeps what the person set, no switch is read back from the server
        apply.disabled = false; cancel.disabled = false; apply.textContent = t("desk.sa.apply");
        said.replaceChildren(...SERVE.reasons(absent(error) ? t("desk.sa.notyet", {what: t("desk.sa.title")}) : (error && error.message) || String(error)));
      });
    }
    apply.addEventListener("click", run);
    return win;
  }

  // One line for the This task window and its hover card: what is switched on.
  function summary(state) {
    const parts = [];
    if (state.review) parts.push(t("desk.sa.sum.rv", {n: state.review}));
    if (state.workers > 1) parts.push(t("desk.sa.sum.wk", {n: state.workers}));
    if (state.autorun) parts.push(t("desk.sa.ar"));
    return parts.length ? parts.join(" · ") : t("desk.sa.sum.none");
  }

  // From a row of the board or of Super (the autorun control): the task page gives its own facts (`opener`); elsewhere they come from the row.
  let pageOpener = null;
  function openRow(row, preset) {
    const closed = row.status === "closed", brief = row.brief || {}, chat = row.chat || null, sub = row.agents && row.agents.subagents;  // SUBAGENTS-API §2: the row's status
    const want = Object.assign({}, preset || {});
    if (typeof want.budget === "number" && want.budget > 0) want.limit = Math.round((typeof brief.aiu === "number" ? brief.aiu : 0) + want.budget);  // Super's "spend n more": the task's limit is what it used plus that
    const mine = pageOpener ? pageOpener(row, want) : null;
    if (mine) return mine;
    return open({task: row.name, title: typeof shownName === "function" ? shownName(row) : row.name, row, closed, past: false,
      review: {n: sub && typeof sub.review === "number" ? sub.review : row.checks && row.checks.n ? row.checks.n : 0, max: 5, can: SERVE.runs("review set") && row.status === "open"}, autorun: Boolean(row.autorun),
      used: sub && typeof sub.spent === "number" ? sub.spent : typeof brief.aiu === "number" ? brief.aiu : null, harness: Boolean(row.think && row.think.mode === "harness"),
      chatModel: chat && (chat.model_name || chat.model) ? (typeof modelWords === "function" ? modelWords(chat, chat.model_name || chat.model) : chat.model_name || chat.model) : "",
      first: row.todo && row.todo.total ? Math.min(row.todo.total, (row.todo.done || 0) + 1) : 1}, want);
  }

  // "Run again" of a stopped run (autorun.js): the preview, then what Apply sends for autorun with the picks of the last run. false: it cannot be sent as it is (autorun cannot start, a model the host no
  // longer lists, a pick that was `auto` and is the person's now) or the server refused autorun, and the window is the way.
  function again(task, picks) {
    return SERVE.post("/api/autorun/on", {task, step: "preview"}).then((data) => {
      const listed = (list, id) => (list || []).some((model) => model.id === id);
      const own = data.cost_optimization ? {} : {main_model: picks.main_model, worker_model: picks.worker_model, compact_percent: picks.compact_percent};
      if ((data.problems || []).length || (!data.cost_optimization && !(listed(data.manager_models, own.main_model) && listed(data.models, own.worker_model) && typeof own.compact_percent === "number"))) return false;
      return ACTIONS.call("/api/subagents", Object.assign({task, autorun: true}, own), {act: "subagents"}).then((done) => !(done && done.result && done.result.refused));
    });
  }

  return {open, again, openRow, opener: (fn) => { pageOpener = fn; }, summary, figures: {figRv, figWk, figAr, lane}};
})();
