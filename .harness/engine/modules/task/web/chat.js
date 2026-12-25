// Talking to the chat of a task from a served page (1.6, B72): the send panel, "steer" and "stop"; the "New task" dialog (B73). Loaded after serve.js; only a page the board server sent has it.
// The text of a message is made by the server (chatsend.py): this file shows it and asks for it to be sent. Every call is a POST of the paired browser.
"use strict";

const CHAT = (function () {
  const head = (title, opts) => SERVE.head(title, opts);  // the parts of a window (serve.js): title, ✕, the line with the task's name
  // `mark`: a call of a button that is worked out behind (actions.js): the store holds it while it runs. 1.9.2 (N5): a decision the board holds (allow, answer, stop, go on) is placed when the board answers (`ACTIONS.placed`): its window closes
  // then; a failure ten seconds later has no window, so the "Not done" window says it.
  const lateFailure = (error) => { if (!(error && (error.notApplied || error.quiet))) SERVE.failed(error); };
  const ask = (path, body, mark) => (mark ? ACTIONS.placed(ACTIONS.call(path, body, mark), lateFailure) : SERVE.post(path, body)).then((data) => data.result);
  const shown = (error) => (error && error.message) || String(error);

  // The model a message goes with (1.6.101): on every dialog that sends to an agent. A chat that works on a task (`task`): the task's own model (Task settings), else the last one picked for a task in
  // this browser, never Copilot Fusion by default: a task may have much to read, and a cheap model picked for a short first message would read it all again after a switch. A short one-off chat (no
  // `task`): Copilot Fusion by default (`board.one_click_fusion`). A pick for a task is kept on the task (`/api/setting`), so its next messages and Say something use it too.
  const LAST = "harness.model.last";
  const remembered = () => { try { return JSON.parse(localStorage.getItem(LAST) || "null"); } catch (error) { return null; } };
  function remember(choice) { try { localStorage.setItem(LAST, JSON.stringify(choice)); } catch (error) { /* kept for this dialog only */ } }
  // The context sizes a model offers (1.6.109), for every dialog that picks a model: a select that shows only when the model has more than one size, at its default unless `keep` names
  // another. `chosen()`: the size picked, as text, or "" when the model has none to pick. `fill(found, keep)` fills it for a model of the host's list.
  // 1.10: the models a menu lists. On the CLI way each model says where it comes from (`source`: byok or copilot): the menu groups them, the API key's first. Elsewhere: the plain list.
  function modelOptions(models, label) {
    const option = (item) => h("option", {value: item.id}, label ? label(item) : modelLabel(item.id, item.name, true));
    if (!models.some((item) => item.source)) return models.map(option);
    return ["byok", "copilot"].map((kind) => [kind, models.filter((item) => (item.source || "copilot") === kind)]).filter(([, list]) => list.length)
      .map(([kind, list]) => h("optgroup", {label: t(kind === "byok" ? "ui.form.model.byok" : "ui.form.model.copilot")}, list.map(option)));
  }
  // 1.10: an API-key model on the CLI way takes no thinking effort: the control is grey and says why on hover.
  const effortWhy = (found) => (found && found.source === "byok" ? t("ui.form.thinking.byok") : null);
  function sizePick(select, holder) {
    const sizes = (found) => (found && found.context && found.context.sizes) || [];
    return {
      fill(found, keep) {
        const list = sizes(found);
        holder.hidden = list.length < 2;
        const wanted = list.some((item) => String(item.id) === String(keep)) ? keep : found && found.context ? found.context.default : "";
        select.replaceChildren(...list.map((item) => h("option", {value: String(item.id), selected: String(item.id) === String(wanted) ? "" : null}, item.label)));
      },
      chosen: () => (holder.hidden ? "" : select.value),
      same: (found, size) => String(size || (found && found.context ? found.context.default : "") || "") === String(holder.hidden ? (found && found.context ? found.context.default : "") || "" : select.value),
    };
  }

  // The brain slider (1.9, front-end rework round 3; ideas B2-B4, B9, B10, B13, B15, B19, B24): four levels, Off / Deep / Smart / Max, while "Harness cost optimization" is on (`models: harness`).
  // The board picks the model, the thinking and the window from the level (brain-route API §2); the person only drags. What a level does now is read once when the slider is made
  // (`POST /api/think` read, for a task or, before a task exists, for a kind) and is its hover card: the model and the thinking ("now X, after the pause Y" while the cache is warm and the history
  // long: never "caught up"), the context window and why, the cost of a switch, and why the slider stops lower (no stronger model, or the person's highest level: `max_reason` "capped"; the task's
  // own level is kept and comes back when the cap is raised). `opts`: {task | kind, think (the row's light `think`, drawn at once), save (keep a change on the task at once), changed(level)}.
  const BRAIN_KEYS = ["off", "deep", "smart", "max"];
  const brainName = (level) => t("desk.rw.brain." + (BRAIN_KEYS[level] || "off"));
  const times = (value) => (typeof value === "number" && isFinite(value) ? "×" + (Math.round(value * 10) / 10) : "");
  const named = (one) => (one && (one.id || one.name) ? modelLabel(one.id, one.name, true) : "");  // 1.9.5 (U-f): the one model name, as the head and Super say it
  const tokens = (n) => (typeof n !== "number" ? String(n) : n >= 1e6 ? Math.round(n / 1e5) / 10 + "M" : n >= 1e3 ? Math.round(n / 1e3) + "K" : String(n));  // 200K, 1M: as the host writes a window
  const BRAIN_ICON = ["M6 2.8a2 2 0 0 0-2 2 2.2 2.2 0 0 0-1.4 3.4A2.2 2.2 0 0 0 4.4 12a2 2 0 0 0 3.1 1V3.6A2 2 0 0 0 6 2.8z", "M10 2.8a2 2 0 0 1 2 2 2.2 2.2 0 0 1 1.4 3.4 2.2 2.2 0 0 1-1.8 3.8 2 2 0 0 1-3.1 1V3.6A2 2 0 0 1 10 2.8z"];
  function brainIcon() {
    const NS = "http://www.w3.org/2000/svg", node = document.createElementNS(NS, "svg");
    for (const [key, value] of Object.entries({viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.4", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) node.setAttribute(key, value);
    for (const d of BRAIN_ICON) { const part = document.createElementNS(NS, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  }
  // The words of a level's card, from one item of `levels` and the read around it. Only what the board will really do (API §13); nothing is said that the read did not give.
  function brainCard(item, level, read, off) {
    if (off) return [brainName(level), t("ui.brain.card.off")].join("\n");
    const lines = [brainName(level) + (item && typeof item.multiplier === "number" && level ? " · " + t("ui.brain.card.times", {times: times(item.multiplier)}) : ""), t("ui.brain.line." + (BRAIN_KEYS[level] || "off"))];
    if (item) {
      const wait = item.reason === "cache_warm_wait" && item.later;
      if (wait && item.later.model && named(item.later.model) !== named(item.model)) lines.push(item.model ? t("ui.brain.card.model.later", {now: named(item.model), later: named(item.later.model)}) : t("ui.brain.card.model.later.only", {later: named(item.later.model)}));
      else if (item.model) lines.push(t("desk.set.model") + t("board.colon") + named(item.model));
      if (wait && item.later.effort) lines.push(item.effort ? t("desk.rw.brain.later", {now: named(item.effort), later: named(item.later.effort)}) : t("desk.rw.brain.later.only", {later: named(item.later.effort)}));
      else if (item.effort) lines.push(t("desk.set.thinking") + t("board.colon") + named(item.effort));
      if (item.context_reason) lines.push(t("ui.brain.ctx." + item.context_reason, {size: item.context ? tokens(item.context) : "", reread: read && read.reread ? tokens(read.reread) : "", n: read && read.compactions ? read.compactions : 2}));
      if (item.reason) lines.push(t("ui.brain.why." + item.reason));
      if (typeof item.switch_credits === "number" && item.switch_credits > 0) lines.push(t("ui.brain.card.switch", {credits: amount(item.switch_credits)}));
      if (wait && typeof item.later.multiplier === "number") lines.push(t("ui.brain.card.later.times", {times: times(item.later.multiplier)}));
    }
    if (read && read.max_reason) lines.push(t("ui.brain.max." + read.max_reason, {level: brainName(read.max_level), own: brainName(read.set_level)}));
    if (read && read.max_reason === "capped" && typeof read.set_level === "number" && read.set_level > read.max_level) lines.push(t("ui.brain.max.kept", {own: brainName(read.set_level)}));
    lines.push(t("ui.brain.card.read"));
    return lines.filter(Boolean).join("\n");
  }
  // 1.9.8 (the person): every Brain slider of one task moves together: Say something, the model mark's panel, Answer and approval cards, This task; in this page and in the board's
  // other windows and tabs (BroadcastChannel). Only the slider the person moved keeps the level, by its own rule (Say something and the mark's panel at once; Answer, an approval and
  // This task with what they go with). A draft that closes unsent puts the others back on the kept level. A read from the board is the truth again for the sliders not being moved.
  // `brainPlan(task)`: the level shown now and what it does (`levels` item: model, effort, context), for the model mark; the event "harness:brain" says it changed.
  const SYNC = {peers: new Map(), shown: new Map(), drafts: new Set(), channel: null, watch: null};
  try { SYNC.channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("harness.brain") : null; } catch (error) { SYNC.channel = null; }
  if (SYNC.channel && typeof SYNC.channel.unref === "function") SYNC.channel.unref();  // node (the tests run this file there) would otherwise wait on the channel for ever
  function peersOf(task) {  // the live sliders of a task (weak: a panel's slider that was thrown away goes)
    const refs = SYNC.peers.get(task) || [], live = [];
    for (const ref of refs) { const one = typeof ref.deref === "function" ? ref.deref() : ref; if (one) live.push(one); }
    SYNC.peers.set(task, refs.filter((ref) => (typeof ref.deref === "function" ? ref.deref() : ref)));
    return live;
  }
  function join(task, one) { if (!task) return; const refs = SYNC.peers.get(task) || []; refs.push(typeof WeakRef === "function" ? new WeakRef(one) : one); SYNC.peers.set(task, refs); }
  const said = (task, level, kept) => { if (typeof document.dispatchEvent === "function" && typeof CustomEvent === "function") document.dispatchEvent(new CustomEvent("harness:brain", {detail: {task, level, kept}})); };
  function tell(task, level, kept, from, facts, far) {
    if (!task) return;
    SYNC.shown.set(task, {level, kept, facts: facts || null});
    for (const one of peersOf(task)) if (one !== from) one.follow(level, kept);
    if (!far && SYNC.channel) { try { SYNC.channel.postMessage({task, level, kept, facts: facts || null}); } catch (error) { /* another window misses one move; its next read puts it right */ } }
    said(task, level, kept);
  }
  if (SYNC.channel) SYNC.channel.onmessage = (event) => { const m = event && event.data; if (m && typeof m.task === "string" && typeof m.level === "number") tell(m.task, m.level, Boolean(m.kept), null, m.facts, true); };
  function watchDrafts() {  // a draft's window or card closed without sending: the others go back to the kept level
    if (SYNC.watch || typeof MutationObserver !== "function") return;
    SYNC.watch = new MutationObserver(() => {
      for (const one of [...SYNC.drafts]) if (one.left()) { SYNC.drafts.delete(one); tell(one.task, one.kept(), true, one); }
      if (!SYNC.drafts.size) { SYNC.watch.disconnect(); SYNC.watch = null; }
    });
    SYNC.watch.observe(document.body, {childList: true, subtree: true});
  }
  function brainPlan(task) {
    const live = peersOf(task), shown = SYNC.shown.get(task);
    const level = shown ? shown.level : live.length ? live[0].kept() : null;
    if (typeof level !== "number") return null;
    for (const one of live) { const item = one.item(level); if (item) return {level, kept: shown ? shown.kept : true, facts: item}; }
    return {level, kept: shown ? shown.kept : true, facts: shown && shown.facts && shown.facts.level === level ? shown.facts : null};
  }
  function brain(opts) {
    opts = opts || {};
    const seed = opts.think || {};
    const s = {level: Number(seed.level) || 0, set: Number(seed.level) || 0, max: typeof seed.max_level === "number" ? seed.max_level : 3, read: null, levels: null, touched: false, off: false, timer: 0, kind: opts.kind || "dev", seq: 0, error: ""};
    if (seed.max_reason) s.read = {max_reason: seed.max_reason, max_level: s.max, set_level: s.set};
    const fill = h("div", {class: "fill"});
    const stops = [0, 1, 2, 3].map((n) => h("i", {class: "stop", style: "left:" + (n / 3 * 100) + "%"}));
    const thumb = h("div", {class: "thumb"}, brainIcon());
    const slide = h("div", {class: "brain-slide", role: "slider", tabindex: "0", "aria-label": t("ui.brain.label"), "aria-valuemin": "0"}, h("div", {class: "track"}, fill, ...stops), thumb);
    const name = h("span", {class: "brain-name"}), cost = h("span", {class: "brain-cost"});
    const words = h("span", {class: "brain-txt", tabindex: "0"}, name, cost);
    const sayErr = h("span", {class: "brain-err", role: "alert", hidden: ""});
    const node = h("div", {class: "brain", "data-level": "0"}, slide, words, sayErr);
    const itemOf = (level) => (s.levels || []).find((one) => one && one.level === level) || null;
    function paint() {
      const lv = Math.min(s.level, s.max), item = itemOf(lv);
      node.dataset.level = String(lv);
      node.classList.toggle("is-off", s.off);
      slide.style.setProperty("--lv", String(lv));
      slide.setAttribute("aria-valuemax", String(s.max));
      slide.setAttribute("aria-valuenow", String(lv));
      slide.setAttribute("aria-valuetext", brainName(lv));
      slide.setAttribute("aria-disabled", String(s.off));
      stops.forEach((stop, n) => stop.classList.toggle("off", n > s.max));
      name.textContent = brainName(lv);
      const factor = item && typeof item.multiplier === "number" ? item.multiplier : lv === s.set && typeof seed.multiplier === "number" ? seed.multiplier : null;
      const later = item && item.reason === "cache_warm_wait" && item.later && typeof item.later.multiplier === "number" ? item.later.multiplier : null;
      cost.textContent = lv && factor ? "≈" + times(factor) + (later && later !== factor ? " → " + times(later) : "") : "";
      const card = brainCard(item, lv, s.read, s.off) + (s.error ? "\n" + s.error : "");
      slide.title = card; words.title = card;
    }
    function take(result) {
      if (!result || typeof result !== "object") return result;
      s.read = result;
      s.levels = Array.isArray(result.levels) ? result.levels : null;
      if (typeof result.max_level === "number") s.max = result.max_level;
      s.set = typeof result.set_level === "number" ? result.set_level : typeof result.level === "number" ? result.level : s.set;
      if (!s.touched) s.level = typeof result.level === "number" ? result.level : s.level;
      paint();
      if (opts.task) said(opts.task, Math.min(s.level, s.max), !s.touched);  // the levels came: the model mark can name what the level does
      return result;
    }
    const body = () => (opts.task ? {task: opts.task, step: "read"} : {kind: s.kind, step: "read", ...(s.touched ? {level: s.level} : {})});
    function read() {
      const mine = ++s.seq;
      return SERVE.post("/api/think", body()).then((data) => (mine === s.seq ? take(data && data.result) : null));
    }
    let keepRun = Promise.resolve();
    function keep() {  // `save`: the level is kept on the task a moment after the last move (one request for a drag across three stops)
      clearTimeout(s.timer);
      s.timer = setTimeout(() => {
        const level = s.level;
        keepRun = ACTIONS.call("/api/think", {task: opts.task, step: "set", level}, {act: "setting"}).then((data) => { s.error = ""; s.touched = false; take(data && data.result); tell(opts.task, s.set, true, me, itemOf(s.set)); }, (error) => {
          s.error = shown(error); s.touched = false; s.level = s.set; sayErr.textContent = s.error; sayErr.hidden = false; paint();  // refused: the slider goes back to the level the task keeps, with the reason
          tell(opts.task, s.set, true, me, itemOf(s.set));
        });
      }, 400);
    }
    function set(n) {
      if (s.off) return;
      const next = Math.max(0, Math.min(s.max, n));
      if (next === Math.min(s.level, s.max)) return;
      s.level = next; s.touched = true; s.error = ""; sayErr.hidden = true;
      paint();
      if (opts.changed) opts.changed(next);
      if (opts.task) {
        tell(opts.task, next, false, me, itemOf(next));  // every other slider of the task and the model mark show it at once
        if (opts.save) keep();
        else { if (next !== s.set) SYNC.drafts.add(me); else SYNC.drafts.delete(me); watchDrafts(); }
      }
    }
    const at = (event) => { const rect = slide.getBoundingClientRect(); return Math.round((event.clientX - rect.left - 13) / Math.max(1, rect.width - 26) * 3); };
    slide.addEventListener("pointerdown", (event) => { if (s.off) return; slide.setPointerCapture(event.pointerId); slide.classList.add("drag"); set(at(event)); });
    slide.addEventListener("pointermove", (event) => { if (slide.hasPointerCapture(event.pointerId)) set(at(event)); });
    const drop = () => slide.classList.remove("drag");
    slide.addEventListener("pointerup", drop);
    slide.addEventListener("pointercancel", drop);
    slide.addEventListener("keydown", (event) => {
      const now = Math.min(s.level, s.max), to = {ArrowRight: now + 1, ArrowUp: now + 1, ArrowLeft: now - 1, ArrowDown: now - 1, Home: 0, End: 3}[event.key];
      if (to !== undefined) { event.preventDefault(); set(to); }
    });
    paint();
    let wasIn = false;
    const me = {
      task: opts.task || "",
      kept: () => s.set,
      item: (level) => itemOf(level),
      left: () => { if (node.isConnected) { wasIn = true; return false; } return wasIn; },  // was on the page and is no more
      follow(level, kept) {  // another slider of the task moved (kept: the board keeps it now)
        if (kept) s.set = level;
        if (s.off && !kept) return;
        clearTimeout(s.timer);
        s.level = Math.max(0, Math.min(s.max, level)); s.touched = s.level !== s.set; s.error = ""; sayErr.hidden = true;
        if (kept) SYNC.drafts.delete(me);
        paint();
      },
    };
    join(opts.task, me);
    const loaded = opts.read === false ? Promise.resolve(null) : read().catch(() => null);
    return {
      node, loaded, read,
      level: () => Math.min(s.level, s.max),
      changed: () => s.touched && Math.min(s.level, s.max) !== s.set,
      mode: () => (s.read && s.read.mode) || "",
      kind(kind) { if (kind === s.kind) return; s.kind = kind; read().catch(() => null); },  // New task: the levels of another kind (Q&A starts lighter)
      facts: () => itemOf(Math.min(s.level, s.max)),  // 1.9.2 (N2): what the level does now (`levels` item: model, effort, context), for the line "Model" of New task's settings panel
      restore(level) { const next = Math.max(0, Math.min(s.max, Number(level) || 0)); s.level = next; s.touched = true; paint(); return read().catch(() => null); },  // 1.9.2 (N3): a draft's level comes back as the person's pick
      enable(on) { s.off = !on; slide.tabIndex = on ? 0 : -1; paint(); },  // Don't wake the agent: nothing is sent, the slider is grey and says so (B13)
      settled: () => keepRun,
      applied() { SYNC.drafts.delete(me); if (opts.task) tell(opts.task, Math.min(s.level, s.max), true, me, itemOf(Math.min(s.level, s.max))); s.set = Math.min(s.level, s.max); s.touched = false; },  // a draft went with its message, approval or Apply
      dropped() { SYNC.drafts.delete(me); if (opts.task && s.touched) tell(opts.task, s.set, true, me); },  // a draft's window was cancelled
    };
  }
  // Is the slider the way to pick for this task? `mode` from the row (`think.mode`) when the page has it; else a read says it (and a board without the brain-route back end: no).
  const harnessMode = (think) => Boolean(think && think.mode === "harness");

  // `opts.button` (front-end rework F34, forms B12): one button that names the choice now ("Sonnet 5.5 · default · 200K") and opens the three fields in place (no pop-over a window could cut):
  // Model, Thinking effort, Context window. `enable(on)` dims it (Don't wake the agent). Without it: the row of three selects as before (the results form of the task page).
  // With "Harness cost optimization" on (the task's `think.mode` is harness, or the read says so) the brain slider stands here instead and the three fields are not offered (API.md §11, §12).
  // `opts.act`: the pick goes with an approval (`/api/act` takes `think`, checked before anything is approved): `apply()` gives {think} instead of keeping the level first.
  function modelPick(task, opts) {
    opts = opts || {};
    if (!task) return ownPick(task, opts);  // a one-off chat is not a task: it has no level, the person picks as before
    const holder = h("div", {class: "fm-pickhold"});
    let inner = null, off = false;
    const useOwn = () => { inner = ownPick(task, opts); holder.replaceChildren(inner.node); if (off) inner.enable(false); return inner; };
    const useBrain = (slider) => { inner = {kind: "brain", slider, node: slider.node}; holder.replaceChildren(slider.node); if (off) slider.enable(false); return inner; };
    let ready;
    if (opts.think && opts.think.mode === "me") ready = Promise.resolve(useOwn());
    else {
      const slider = brain({task, think: opts.think, save: false});
      if (harnessMode(opts.think)) { useBrain(slider); ready = slider.loaded.then(() => inner); }
      else ready = slider.loaded.then((found) => (found && found.mode === "harness" ? useBrain(slider) : useOwn()));  // no `think` on the row: the read says the mode; no answer (an older board): the three fields
    }
    return {
      node: holder,
      enable(on) { off = !on; if (inner) (inner.slider ? inner.slider.enable(on) : inner.enable(on)); },
      apply() {
        return ready.then((now) => {
          if (!now.slider) return now.apply();
          if (!now.slider.changed()) return {};
          if (opts.act) { now.slider.applied(); return {think: now.slider.level()}; }  // checked with the approval: a refusal approves nothing and keeps nothing
          return ACTIONS.call("/api/think", {task, step: "set", level: now.slider.level()}, {act: "setting"}).then(() => { now.slider.applied(); return {}; });
        });
      },
    };
  }

  function ownPick(task, opts) {
    opts = opts || {};
    const state = {models: [], current: {}, ready: false};
    const model = h("select", {class: "send-body", "aria-label": t("board.new.model")});
    const level = h("select", {class: "send-body", "aria-label": t("ui.form.thinking")});
    const room = h("select", {class: "send-body", "aria-label": t("board.new.context"), title: t("desk.set.context.tip")});
    const sizes = sizePick(room, opts.button ? h("span") : room);  // in the button's fields the Context box stays (dimmed when the model has one size): three fields, always in the same place
    let node, sum = null, grid = null;
    if (opts.button) {
      sum = h("span", {class: "fm-own-t"}, t("board.serve.working"));
      const btn = h("button", {type: "button", class: "act fm-own-btn", "aria-expanded": "false", title: t("ui.form.own.tip")}, uiIcon("brain", 15), sum, h("span", {class: "fm-chev", "aria-hidden": "true"}, "\u203a"));
      const field = (label, control, tip) => h("label", {class: "fm-field"}, h("span", {class: "fm-label", title: tip || null}, label), control);
      grid = h("div", {class: "fm-own-grid", hidden: ""}, field(t("board.new.model"), model, t("ui.form.model.tip")), field(t("ui.form.thinking"), level, t("ui.form.thinking.tip")), field(t("board.new.context"), room, t("desk.set.context.tip")));
      btn.addEventListener("click", () => { grid.hidden = !grid.hidden; btn.setAttribute("aria-expanded", String(!grid.hidden)); });
      node = h("div", {class: "fm-own"}, btn, grid);
      node._btn = btn;
    } else {
      node = h("div", {class: "model-pick"}, h("span", {class: "sub"}, t("desk.model.runs")), model, level, room);
    }
    const of = (id) => state.models.find((item) => item.id === id);
    const levels = (keep) => {
      const found = of(model.value);
      const list = (found && found.thinking && found.thinking.levels) || [];
      level.replaceChildren(h("option", {value: ""}, t("board.new.thinking.default")), ...list.map((one) => h("option", {value: one}, thinkingLabel(one, found))));
      level.title = effortWhy(found) || "";
      level.value = list.includes(keep) ? keep : "";
      level.disabled = !list.length;
    };
    const fillRoom = (found, keep) => {
      sizes.fill(found, keep);
      if (!opts.button) return;
      const list = (found && found.context && found.context.sizes) || [];
      if (list.length < 2) { room.replaceChildren(h("option", {value: ""}, list.length ? list[0].label : t("board.new.thinking.default"))); room.disabled = true; } else room.disabled = false;
    };
    const say = () => {  // the words of the button: the model, the thinking, the window, as the person reads them
      if (!sum) return;
      const found = of(model.value);
      const roomText = room.selectedOptions && room.selectedOptions[0] ? room.selectedOptions[0].textContent : "";
      sum.textContent = found ? [modelLabel(found.id, found.name, true), level.value ? thinkingLabel(level.value, found) : t("board.new.thinking.default"), roomText].filter(Boolean).join(" \u00b7 ") : t("board.new.model.chat");
    };
    const loaded = SERVE.post("/api/skill", {step: "options", ...(task ? {task} : {})}).then((data) => {
      const found = data.result;
      state.models = found.models || [];
      state.current = found.task || {};
      const pick = (task ? (state.current.id ? state.current : remembered()) : found.small) || {};
      model.replaceChildren(h("option", {value: ""}, t("board.new.model.chat")), ...modelOptions(state.models));
      model.value = state.models.some((item) => item.id === pick.id) ? pick.id : "";
      levels(pick.thinking || "");
      fillRoom(of(model.value), pick.context);
      state.ready = true;
      say();
    }, () => { node.hidden = true; });  // no list (VS Code away): the message goes as it did before
    const picked = () => { say(); if (task) remember({id: model.value, thinking: level.value, context: sizes.chosen()}); };
    model.addEventListener("change", () => { levels(""); fillRoom(of(model.value), ""); picked(); });  // a new model starts at its own default thinking and window
    level.addEventListener("change", picked);
    room.addEventListener("change", picked);
    return {
      node,
      enable(on) { for (const control of [node._btn, model, level, room]) if (control) control.disabled = !on || (control === level && !(of(model.value) && of(model.value).thinking)) || (control === room && opts.button && room.options.length < 2); if (grid && !on) { grid.hidden = true; if (node._btn) node._btn.setAttribute("aria-expanded", "false"); } node.classList.toggle("is-off", !on); },
      // Before the message goes: a task keeps the pick when it changed; a one-off chat names it in its own request (the fields to add to it).
      apply() {
        return loaded.then(() => {
          if (!state.ready) return {};
          const context = sizes.chosen() || (opts.button && !room.disabled ? room.value : "");
          if (!task) return {model: model.value, thinking: level.value, ...(context ? {context} : {})};
          if ((state.current.id || "") === model.value && (state.current.thinking || "") === level.value && sizes.same(of(model.value), state.current.context)) return {};
          return ask("/api/setting", {task, id: model.value, thinking: level.value, context}, {act: "setting"}).then(() => { state.current = {id: model.value, thinking: level.value, context}; return {}; });
        });
      },
    };
  }

  // A message the person may copy to VS Code by hand: the way out when the board cannot send.
  function copyButton(getText) {
    const button = h("button", {type: "button", class: "act", "data-label": t("desk.go.copy")}, t("desk.go.copy"));
    button.addEventListener("click", () => copyCommand(button, getText()));
    return button;
  }

  // The files of a message, for the reply panel and New task: by the Attach button, a paste in `box` (a paste with words stays words: a screenshot has none) or a drop on `zone`. Each file is read into
  // the page; it goes with the message and is not kept anywhere else. `said`: where a refusal is written. `changed`: called when the list changed. chatsend.py holds the same three limits.
  const MAX_FILES = 10, MAX_FILE = 10 * 1024 * 1024, MAX_TOTAL = 20 * 1024 * 1024;
  const fileIcon = (paths) => {
    const NS = "http://www.w3.org/2000/svg", node = document.createElementNS(NS, "svg");
    for (const [key, value] of Object.entries({viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", "stroke-width": "1.5", "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true"})) node.setAttribute(key, value);
    for (const d of paths) { const part = document.createElementNS(NS, "path"); part.setAttribute("d", d); node.append(part); }
    return node;
  };
  const sizeOf = (bytes) => (bytes < 1024 ? bytes + " B" : bytes < 1048576 ? Math.round(bytes / 1024) + " KB" : (bytes / 1048576).toFixed(1) + " MB");

  function fileTray(box, said, changed) {
    let files = [];
    const tray = h("div", {class: "rp-files", hidden: ""});
    const picker = h("input", {type: "file", multiple: "multiple", hidden: ""});
    const attach = h("button", {type: "button", class: "act rp-attach", title: t("desk.reply.attach.tip")}, fileIcon(["M13 7.5l-5.2 5.2a3 3 0 0 1-4.3-4.3l5.6-5.5a2 2 0 0 1 2.8 2.8L6.4 11.2a1 1 0 0 1-1.4-1.4l4.8-4.7"]), h("span", null, t("desk.reply.attach")));
    const refuse = (text) => said.append(h("p", null, text));
    function paint() {
      tray.hidden = !files.length;
      tray.replaceChildren(...files.map((item) => {
        const off = h("button", {type: "button", class: "rp-file-x", title: t("desk.reply.files.remove", {name: item.name}), "aria-label": t("desk.reply.files.remove", {name: item.name})}, fileIcon(["M4 4l8 8M12 4l-8 8"]));
        off.addEventListener("click", () => drop(item));
        return h("span", {class: "rp-file", title: item.name}, item.url ? h("img", {src: item.url, alt: ""}) : fileIcon(["M4 2h5l3 3v9H4zM9 2v3h3"]), h("span", {class: "rp-file-n"}, item.name), h("span", {class: "sub"}, item.ref ? t("ui.form.new.files.super") : sizeOf(item.size)), off);
      }));
      changed();
    }
    function drop(item) {
      if (item.url && !item.ref) URL.revokeObjectURL(item.url);
      files = files.filter((other) => other !== item);
      paint();
    }
    function add(list) {
      said.replaceChildren();
      for (const file of list) {
        const total = files.reduce((sum, item) => sum + item.size, 0);
        if (files.length >= MAX_FILES) { refuse(t("desk.reply.files.many", {n: MAX_FILES})); break; }
        if (file.size > MAX_FILE || total + file.size > MAX_TOTAL) { refuse(t("desk.reply.files.big", {name: file.name})); continue; }
        const item = {name: file.name || "file", type: file.type, size: file.size, data: "", url: file.type.startsWith("image/") ? URL.createObjectURL(file) : ""};
        files.push(item);
        const reader = new FileReader();
        reader.addEventListener("load", () => { item.data = String(reader.result).split(",")[1] || ""; if (item.data) changed(); else { refuse(t("desk.reply.files.read", {name: item.name})); drop(item); } });
        reader.addEventListener("error", () => { refuse(t("desk.reply.files.read", {name: item.name})); drop(item); });
        reader.readAsDataURL(file);
      }
      paint();
    }
    attach.addEventListener("click", () => picker.click());
    picker.addEventListener("change", () => { add([...picker.files]); picker.value = ""; });
    box.addEventListener("paste", (event) => {
      const data = event.clipboardData;
      if (!data || !data.files.length || data.getData("text/plain")) return;
      event.preventDefault();
      add([...data.files]);
    });
    return {
      tray, attach, picker,
      zone(node) {
        node.addEventListener("dragover", (event) => { event.preventDefault(); node.classList.add("drag-on"); });
        node.addEventListener("dragleave", (event) => { if (!node.contains(event.relatedTarget)) node.classList.remove("drag-on"); });
        node.addEventListener("drop", (event) => { event.preventDefault(); node.classList.remove("drag-on"); add([...event.dataTransfer.files]); });
      },
      reading: () => files.some((item) => !item.ref && !item.data),
      list: () => files.filter((item) => !item.ref).map((item) => ({name: item.name, type: item.type, data: item.data})),
      // 1.9.11: files the super agent's chat keeps, named by their path (a `new` card's): shown and removable like the others, sent as `super_files`, never read into the page
      refs(list) { for (const item of list || []) if (item && item.path && files.length < MAX_FILES) files.push({name: String(item.name || "file"), ref: String(item.path), type: "", size: 0, data: "", url: /\.(png|jpe?g|gif|webp)$/i.test(String(item.name || "")) ? "/api/super/file?path=" + encodeURIComponent(item.path) : ""}); paint(); },
      refList: () => files.filter((item) => item.ref).map((item) => ({name: item.name, path: item.ref})),
      names: () => [...files.filter((item) => !item.ref), ...files.filter((item) => item.ref)].map((item) => item.name),  // the order the board stashes them in (own files first): the preview names them the same
      clear() { for (const item of files) if (item.url && !item.ref) URL.revokeObjectURL(item.url); files = []; paint(); },
    };
  }

  // The panel: the message in full, the reply language, an optional note, then send / save as draft / copy. `action` is "send" (a template after an approval) or "answer" (the person's own words).
  // (forms d23-d28) The title's hover card holds the hint; the fixed message is one click down (Preview, with a copy icon); the drafts are a chip; the reply language is under More;
  // the model is one button that names the choice (F34). Cancel is the ✕ and Esc.
  function panel(row, action) {
    const state = {lang: "", note: "", text: "", blocked: "", busy: false, timer: null};  // lang: empty until the person picks one; the chips show what the chat replies in
    const preview = h("pre", {class: "send-preview fm-pre"}, spinner());  // 1.8.5: turns until the server has made the message
    const blocked = h("div", {class: "fm-bar bad", hidden: ""});
    const said = h("div", {class: "bad"});
    const note = h("textarea", {rows: 3, class: "send-body fm-in", placeholder: t("desk.send.note.ph"), maxlength: 2000, "aria-label": t("desk.send.note")});
    const chips = ["en", "zh"].map((lang) => {
      const chip = h("button", {type: "button", class: "chip" + (lang === "en" ? " on" : ""), "aria-pressed": lang === "en" ? "true" : "false"}, t("desk.send.lang." + lang));
      chip.addEventListener("click", () => { state.lang = lang; paintChips(lang); refresh(); });
      return chip;
    });
    const paintChips = (lang) => chips.forEach((item, at) => { const on = ["en", "zh"][at] === lang; item.classList.toggle("on", on); item.setAttribute("aria-pressed", on ? "true" : "false"); });
    const send = h("button", {type: "button", class: "act primary", title: t("ui.form.send.tip")}, t("desk.send.go"));
    const pick = modelPick(row.name, {button: true, think: row.think});
    const save = h("button", {type: "button", class: "act", title: t("desk.send.draft.tip")}, t("desk.send.draft"));
    const copy = h("button", {type: "button", class: "ibtn fm-copy", title: t("desk.go.copy"), "aria-label": t("desk.go.copy")}, uiIcon("copy", 15));
    copy.addEventListener("click", () => copyCommand(copy, state.text));
    const drafts = h("span", {class: "chip fm-drafts", hidden: ""});
    const whole = h("div", {class: "fm-prev"}, h("div", {class: "fm-prev-h"}, h("span", {class: "fm-label", title: t("desk.send.preview")}, t("ui.form.message")), copy), preview);
    const more = h("div", {class: "fm-more"}, h("div", {class: "fm-field"}, h("span", {class: "fm-label"}, t("desk.send.lang")), h("div", {class: "chips"}, chips)));
    const top = head(actionTitle(action), {tip: t("desk.send.hint"), sub: shownName(row), subTip: row.name});
    const view = SERVE.dialog([top.node, blocked,
      h("label", {class: "fm-field"}, h("span", {class: "fm-label", title: t("desk.send.note.ph")}, t("desk.send.note")), note),
      h("div", {class: "fm-line"}, drafts, pick.node),
      SERVE.disclose(t("ui.form.preview"), whole), whole, SERVE.disclose(t("ui.form.more"), more), more,
      SERVE.foot(said, [save, send])], false, {cls: "fm mid", focus: note});
    const sync = () => {
      send.disabled = state.busy || !state.text || Boolean(state.blocked);
      save.disabled = state.busy || !state.note.trim();
    };
    function refresh() {
      clearTimeout(state.timer);
      state.timer = setTimeout(() => {
        ask("/api/send", {task: row.name, kind: "go", lang: state.lang, note: state.note, body: "", step: "preview"}).then((found) => {
          state.text = found.text;
          state.blocked = found.blocked || "";
          preview.textContent = found.text;
          if (!state.lang && found.reply) paintChips(found.reply);
          drafts.hidden = !found.drafts;
          drafts.textContent = found.drafts ? t("ui.form.drafts", {count: found.drafts}) : "";
          drafts.title = found.drafts ? t("desk.send.drafts", {count: found.drafts}) : "";
          blocked.hidden = !state.blocked;
          blocked.replaceChildren(...(state.blocked ? [h("span", null, state.blocked + " " + t("desk.send.copy.hint"))] : []));
          said.replaceChildren();
          sync();
        }, (error) => {
          state.text = "";
          preview.textContent = "...";
          said.replaceChildren(...SERVE.reasons(shown(error)));
          sync();
        });
      }, 250);
    }
    note.addEventListener("input", () => { state.note = note.value; sync(); refresh(); });
    const poll = setInterval(() => { if (!state.busy && !document.hidden) refresh(); }, 5000);  // the chat may become idle (or busy) while the panel is open
    const close = () => { clearInterval(poll); clearTimeout(state.timer); view.close(); };
    top.x.addEventListener("click", close);
    save.addEventListener("click", () => {
      state.busy = true; sync();
      ask("/api/draft", {task: row.name, text: state.note}, {act: "draft"}).then(() => { note.value = ""; state.note = ""; state.busy = false; refresh(); sync(); },
        (error) => { state.busy = false; said.replaceChildren(...SERVE.reasons(shown(error))); sync(); });
    });
    send.addEventListener("click", () => {
      state.busy = true;
      const back = SERVE.waiting(send, t("ui.form.sending")); sync();
      pick.apply().then(() => ask("/api/send", {task: row.name, kind: "go", lang: state.lang, note: state.note, body: "", step: "act"}, {act: "go"})).then(() => { close(); SERVE.done(); }, (error) => {
        state.busy = false; back(); sync();
        if (error.data && error.data.fallback) state.text = error.data.fallback;  // the text that was refused stays in the copy button
        said.replaceChildren(...SERVE.reasons(shown(error)), h("p", {class: "sub"}, t("desk.send.copy.hint")));
      });
    });
    sync();
    refresh();
  }


  // "Stop": cancel the turn that runs. What the agent already wrote stays; the chat is idle at once. 1.9.2 (N5): no window: the press is held like every decision (the stamp, its Undo ring), and the board stops the turn when
  // the hold ends. (An Undo of a stop that already ran cannot bring the turn back: the line says so.)
  function stop(row) {
    if (ACTIONS.marked(row.name, "stop")) return;
    ask("/api/stop", {task: row.name}, {act: "stop"}).then(() => SERVE.done(), (error) => SERVE.failed(error));
  }

  // "Withdraw": the last message of the person leaves the chat with all that answered it, and its words come back to the reply box. It cannot be undone, so it asks first (focus on Cancel).
  function withdraw(row, done) {
    const go = h("button", {type: "button", class: "act primary fm-danger"}, t("desk.undo.go"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const top = head(t("desk.undo.title"), {sub: shownName(row), subTip: row.name, x: false});
    const view = SERVE.dialog([top.node, h("p", {class: "fm-note"}, t("desk.undo.hint")), SERVE.foot(said, [no, go])], false, {cls: "fm small", focus: no});
    no.addEventListener("click", view.close);
    go.addEventListener("click", () => {
      const back = SERVE.waiting(go, t("board.serve.working"));
      ask("/api/undo", {task: row.name}).then((found) => { view.close(); done(found); SERVE.done(); }, (error) => { back(); said.replaceChildren(...SERVE.reasons(shown(error))); });
    });
  }

  // "New task" (B73): a chat is made in VS Code and told to open the task. The server checks every field again and makes the first message (a fixed English text, then what the person wrote);
  // this dialog only collects the fields and shows that message. The mode (interactive) and the folder (no worktree) are fixed and not on the form.
  let waiting = null;  // the New task notice while it is open: {name, line, row}; board.js hands it every board read (CHAT.seen)
  function seen(rows) {
    if (!waiting || !waiting.line.isConnected || !rows.some((row) => row.name === waiting.name)) return;
    const name = waiting.name;  // `waiting` is let go below, before the click
    const open = h("button", {type: "button", class: "act hot"}, t("board.new.open"));
    open.addEventListener("click", () => { location.href = "/task/" + encodeURIComponent(name); });
    waiting.line.replaceWith(h("p", null, t("board.new.here")));
    waiting.row.prepend(open);
    waiting = null;
  }

  const KINDS = ["qa", "rca", "design", "dev", "fix", "test", "kb", "other"];  // the kinds of a task, in the engine's order (core/tasks.py KINDS; a test pins both): the Kind chips are built from this at once, the options answer never rebuilds them (F4)
  const LIGHT_KINDS = ["other"];  // the kinds the Quick switch shows for (core/tasks.py QUICK_KINDS; a test pins both; chatnew refuses the others)
  // The name a task gets from the first words of what to do (forms d2), until the person types one: four words of plain letters and digits, joined by dashes. Words in other scripts give none.
  // 1.9.2 (U3): a task name is lowercase a-z, 0-9 and single `-`, starts with a letter, 3 to 48 characters (tasklife.clean_name says the same): the auto name follows it, and gives none when the words do not.
  const NAME_MIN = 3, NAME_MAX = 48, TITLE_MAX = 80;
  const FUSION = "auto";  // Copilot Fusion (core/ahp.py FUSION_ID): never the model a New task starts on (1.9.6, D15): the model last picked, else the default of the kind
  function autoName(text) {
    const found = String(text || "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).slice(0, 4).join("-").slice(0, NAME_MAX).replace(/-+$/, "").replace(/^[^a-z]+/, "");
    return found.length >= NAME_MIN ? found : "";
  }
  // What can be fixed of a typed name, while typing (tasklife.fixed_name is its twin): lowercase; a space, `_` or `.` becomes `-`; a run of `-` becomes one. `used` is what Create takes: no `-` at either end.
  const fixName = (raw) => String(raw || "").toLowerCase().replace(/[\s_.]+/g, "-").replace(/-{2,}/g, "-");
  const usedName = (raw) => fixName(raw).replace(/^-+|-+$/g, "");
  // 1.9.5 (U-i): why a typed name cannot be used, said at once under the box (the rule of tasklife.clean_name: NAME_FORM, NAME_MIN, NAME_LIMIT, RESERVED_NAMES). "" when it can.
  const RESERVED_NAMES = ["con", "prn", "aux", "nul", ...Array.from({length: 9}, (x, n) => "com" + (n + 1)), ...Array.from({length: 9}, (x, n) => "lpt" + (n + 1))];
  function nameWhy(used) {
    if (!used) return "";
    if (!/^[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/.test(used)) return t("ts.new.name.err.form");
    if (used.length > NAME_MAX) return t("ts.new.name.err.long", {limit: NAME_MAX});
    if (used.length < NAME_MIN) return t("ts.new.name.err.short", {low: NAME_MIN});
    if (RESERVED_NAMES.includes(used)) return t("ts.new.name.err.reserved", {name: used});
    return "";
  }
  // R4 (the times of the board): today 14:32, yesterday, a weekday within the week, then the date, with the year when it is not this one.
  function stampWords(ms) {
    const at = new Date(ms), now = new Date(), two = (n) => String(n).padStart(2, "0"), clock = two(at.getHours()) + ":" + two(at.getMinutes());
    const day = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime(), back = Math.round((day(now) - day(at)) / 864e5);
    const lang = document.documentElement.lang === "zh" ? "zh-CN" : "en-GB";
    if (back <= 0) return clock;
    if (back === 1) return t("ts.when.yesterday") + " " + clock;
    if (back < 7) return at.toLocaleDateString(lang, {weekday: "long"}) + " " + clock;
    return at.toLocaleDateString(lang, {day: "numeric", month: "short", ...(at.getFullYear() !== now.getFullYear() ? {year: "numeric"} : {})}) + " " + clock;
  }
  // The tasks this browser just made (1.9.2, F5): the board lists them first, in a "Just made" group, in every view (Needs you too), so a new task is never lost while the agent opens it. A name stays while it is under ten minutes
  // old, or until the person has opened it (at most an hour); 1.9.18: it leaves at once when its chat is bound and the first message has reached it, or when the task needs the person (board.js `grouped`). `n`: how many settings were changed in New task, `tip` their lines (the row says it with a small sliders icon).
  const JUST_KEY = "harness.board.just", JUST_NEW = 10 * 60 * 1000, JUST_MAX = 60 * 60 * 1000;
  const just = {
    all() {
      let found = {};
      try { found = JSON.parse(localStorage.getItem(JUST_KEY) || "{}") || {}; } catch (error) { found = {}; }
      const now = Date.now();
      return Object.entries(found).filter(([, one]) => one && now - one.at < (one.opened ? JUST_NEW : JUST_MAX)).reduce((out, [name, one]) => { out[name] = one; return out; }, {});
    },
    save(all) { try { localStorage.setItem(JUST_KEY, JSON.stringify(all)); } catch (error) { /* this page only */ } },
    add(name, n, tip) { if (!name) return; const all = just.all(); all[name] = {at: Date.now(), n: n || 0, tip: tip || "", opened: false, said: false}; just.save(all); },
    opened(name) { const all = just.all(); if (all[name] && !all[name].opened) { all[name].opened = true; all[name].said = true; just.save(all); } },
    said(name) { const all = just.all(); if (all[name] && !all[name].said) { all[name].said = true; just.save(all); } },
    left(name) { const all = just.all(); if (all[name]) { delete all[name]; just.save(all); } },  // 1.9.18: the task's chat took it up (or it needs the person): it goes to its own group for good
  };
  // The draft of the form (1.9.2, N3): one, in this browser (localStorage); the name, the words, the kind, the brain level, the More options and the choices of the settings panel. No file or picture is kept.
  const DRAFT_KEY = "harness.newtask.draft";
  const draftStore = {
    read() { try { const found = JSON.parse(localStorage.getItem(DRAFT_KEY) || "null"); return found && typeof found === "object" && found.at ? found : null; } catch (error) { return null; } },
    write(found) { try { localStorage.setItem(DRAFT_KEY, JSON.stringify(found)); return true; } catch (error) { return false; } },
    clear() { try { localStorage.removeItem(DRAFT_KEY); } catch (error) { /* nothing was kept */ } },
  };
  // A refusal of Create that is about one field (the host refused the model, the thinking or the window; the name is taken; the text; a ticket): the field it belongs under (F34, forms d10-d12).
  function fieldOf(message, sent) {
    const text = String(message || "").trim();
    for (const key of ["model", "thinking", "context"]) if (text === t("create.refused." + key)) return key;
    if (sent && text.startsWith(t("create.refused.exists", {name: sent.name, free: "\u0000"}).split("\u0000")[0])) return "name";  // the sentence up to the name it offers instead
    if (text.startsWith(t("task.name.length", {name: "\u0000", low: NAME_MIN, limit: NAME_MAX}).split("\u0000")[0])) return "name";  // the three refusals of the name rule start alike (task.name.form, .length, .reserved)
    if (["title.long", "title.bad"].some((key) => text === t("create.refused." + key, {limit: TITLE_MAX}))) return "display";
    if (["writes.unknown", "writes.closed"].some((key) => text.startsWith(t("create.refused." + key, {name: "\u0000"}).split("\u0000")[0]))) return "settings";
    if (["text.empty", "text.bad"].some((key) => text === t("create.refused." + key)) || text.startsWith(t("create.refused.text.long", {limit: ""}).split(" (")[0])) return "text";
    if (["links.form", "links.long", "links.many", "links.type"].some((key) => text.startsWith(t("create.refused." + key, {ref: "", limit: "", why: ""}).split(":")[0]))) return "links";
    return "";
  }
  // "New task" (forms d1-d22, F34): one column. The name (from the first words until typed), the big box, a paperclip and the kind as chips; the Model / Thinking effort / Context window
  // fields (hidden while "Harness cost optimization" is on: the brain slider is there instead, round 3); More holds Fork, Knowledge base, Tickets, Reply language and Ask me first,
  // with a count of what is set; the first message is behind the eye. Every sentence of help is a hover card. Create is the one button; Cancel is the ✕ and Esc.
  function create(preset) {  // preset: {name, kind, domains, text, skill, note, thinking, back} for a skill; `back` opens the place the person came from; `text` is then only the words for the skill
    const HOST_FINAL = ["no-cli", "cli-failed", "off"];  // why the host will not come by itself (`board.vs.why.*`): the new-task window stops asking for its models
    const state = {skill: "", lang: "en", busy: false, ready: false, pending: false, seq: 0, closed: false, touched: {model: false, thinking: false}, tries: 0, retry: null, timer: null, models: [], options: null, domainList: null, domains: new Set(), kbOpen: false, linkTypes: [], named: false, problem: "", blocked: "", plain: !preset, placing: false, saved: "", draftTimer: null};
    const errLine = () => h("p", {class: "fm-ferr", hidden: ""});
    const field = (label, control, err, extra) => h("label", {class: "fm-field" + (extra && extra.cls ? " " + extra.cls : "")}, h("span", {class: "fm-label", title: extra && extra.tip ? extra.tip : null}, label, extra && extra.req ? h("span", {class: "fm-req", "aria-hidden": "true"}, "*") : null), control, err || null);  // 1.9.2 (U1): `req` marks the label with a red star (the hover of the label says it is required)
    const name = h("input", {type: "text", class: "send-body fm-in", autocomplete: "off", spellcheck: "false", placeholder: t("board.new.name.ph"), "aria-label": t("board.new.name")});
    const nameHelp = h("span", {class: "fm-help", tabindex: "0", role: "img", "aria-label": t("ui.form.new.name.tip"), title: t("ui.form.new.name.tip")}, "?");  // 1.9.2 (U4): the hint is on the "?" only, as the description's is
    const nameErr = errLine();
    const nameCount = h("span", {class: "fm-count", "aria-live": "off"}, "0/" + NAME_MAX);  // 1.9.2 (U3): n/48, while typing
    const nameUsed = h("p", {class: "fm-quiet fm-used", hidden: ""});  // "will be used: orders-dup-ids"
    const display = h("input", {type: "text", class: "send-body fm-in", maxlength: TITLE_MAX, autocomplete: "off", spellcheck: "false", placeholder: t("ts.new.display.ph"), "aria-label": t("ts.new.display")});  // optional display name, any language (1.8.5 title)
    const displayErr = errLine();
    const kind = {value: "dev"};
    // Quick (light): TASK.md only, no requirement to confirm and no plan. Shown only for the kinds of LIGHT_KINDS; sent as `tier` only while shown and ticked (`task new` takes it from what the board kept).
    const light = h("input", {type: "checkbox"});
    const lightBox = h("label", {class: "fm-check fm-light", title: t("board.new.light"), hidden: ""}, light, h("span", null, t("ui.form.new.light")));
    const tierOf = () => (light.checked && LIGHT_KINDS.includes(kind.value) ? "light" : "");
    const kindChips = KINDS.map((item) => {
      const chip = h("button", {type: "button", class: "chip fm-kind", "data-kind": item, "aria-pressed": "false", title: t("task.kind." + item)}, t("ui.form.kind." + item));
      chip.addEventListener("click", () => { kind.value = item; paintKinds(); slider.kind(item); if (!state.touched.model && !remembered()) { model.value = defaultModel(); levels(); rooms(""); } refresh(); });  // 1.9.6 (D15): the default follows the kind until a model was picked
      return chip;
    });
    const paintKinds = () => { kindChips.forEach((chip) => { const on = chip.dataset.kind === kind.value; chip.classList.toggle("on", on); chip.setAttribute("aria-pressed", on ? "true" : "false"); }); lightBox.hidden = !LIGHT_KINDS.includes(kind.value); };
    paintKinds();
    const loading = () => h("option", {value: ""}, t("board.serve.working"));  // until the options answer: one entry, never an empty select
    const source = h("select", {class: "send-body", "aria-label": t("board.new.source")}, loading());
    // 1.9.2 (N2): the tickets to link (1.7.20: `ado:300100`) moved out of More into the settings panel (the sliders icon): `panel.state().tickets`. The form still sends them as `links`.
    const linksOf = () => panel.state().tickets.join(" ");
    // Tickets named, a short text, Kind Dev: a small errand is lighter as Q&A (1.7.26): an amber line under the Q&A chip, the sentence in its hover card. Kind is not changed for the person.
    const qaChip = kindChips[0];
    const small = () => {
      const on = kind.value === "dev" && panel.state().tickets.length > 0 && text.value.trim().length < 140;
      qaChip.classList.toggle("tip-on", on);
      qaChip.title = on ? t("task.kind.qa") + "\n" + t("board.new.small") : t("task.kind.qa");
    };
    // 1.9.2 (U4): the hint is not on the box (a card on its hover or focus covered the kind chips while typing): a label line over it with a small "?" that shows the hint on its own hover or focus.
    const text = h("textarea", {rows: 6, class: "send-body fm-in fm-big", placeholder: t("ui.form.new.text.ph"), maxlength: 10000, "aria-label": t("board.new.text")});
    const textHelp = h("span", {class: "fm-help", tabindex: "0", role: "img", "aria-label": t("ui.form.new.text.tip"), title: t("ui.form.new.text.tip")}, "?");
    const textErr = errLine();
    const said = h("div", {class: "bad"});
    const files = fileTray(text, said, () => { sync(); refresh(); });  // 1.9.11: the first message names the files: the preview follows the tray
    files.attach.classList.add("fm-clip");
    const model = h("select", {class: "send-body"}, loading());
    const thinking = h("select", {class: "send-body"});
    const room = h("select", {class: "send-body", title: t("desk.set.context.tip")});
    const roomHolder = h("span", {hidden: ""});  // sizePick hides this when the model has one size: the field itself stays (dimmed), three fields in a row
    const sizes = sizePick(room, roomHolder);
    const errs = {model: errLine(), thinking: errLine(), context: errLine(), name: nameErr, text: textErr, display: displayErr};
    const preview = h("pre", {class: "send-preview fm-pre"}, spinner());  // 1.8.5: turns until the server has made the message
    const grill = h("input", {type: "checkbox"});  // Ask me first: the opening of the task, not a thing of its own
    grill.addEventListener("change", () => { paintMore(); refresh(); });
    light.addEventListener("change", () => refresh());
    const problem = h("p", {class: "fm-quiet"});  // what the server finds not right yet: shown quietly, beside the dim Create; the same words are in Create's hover card
    const blocked = h("div", {class: "fm-bar bad", hidden: "", role: "alert"});
    const kbBox = h("div", {class: "new-kb"});  // the knowledge base domains a task may be about: ticks, and "None" (a choice of its own). Drawn when the options come.
    const go = h("button", {type: "button", class: "act primary", disabled: "disabled"}, t("board.new.go"));
    const pickLang = (lang) => { state.lang = lang; langChips.forEach((item, at) => { const on = ["en", "zh"][at] === lang; item.classList.toggle("on", on); item.setAttribute("aria-pressed", on ? "true" : "false"); }); paintMore(); };
    const langChips = ["en", "zh"].map((lang) => {
      const chip = h("button", {type: "button", class: "chip" + (lang === "en" ? " on" : ""), "aria-pressed": lang === "en" ? "true" : "false"}, t("desk.send.lang." + lang));
      chip.addEventListener("click", () => { pickLang(lang); refresh(); });
      return chip;
    });
    // More: the fields that have a default (RULES 7). The count beside it says how many are set; open, it shows them all.
    const moreCount = h("span", {class: "n"});
    const moreBtn = h("button", {type: "button", class: "fm-link", "aria-expanded": "false", title: t("ui.form.new.more.tip")}, t("ui.form.more"), moreCount);
    const more = h("div", {class: "fm-more", hidden: ""},
      h("div", {class: "fm-field"}, h("span", {class: "fm-label", title: t("ts.new.display.tip")}, t("ts.new.display")), display, displayErr),
      field(t("ui.form.new.fork"), source, null, {tip: t("board.new.source.hint")}),
      h("div", {class: "fm-field"}, h("span", {class: "fm-label", title: t("board.new.kb.hint")}, t("board.new.kb")), kbBox),
      h("div", {class: "fm-field"}, h("span", {class: "fm-label"}, t("board.new.lang")), h("div", {class: "chips"}, langChips)),
      h("label", {class: "fm-check", title: t("board.new.grill")}, grill, h("span", null, t("ui.form.new.grill"))));
    const openMore = (on) => { more.hidden = !on; moreBtn.setAttribute("aria-expanded", String(on)); };
    moreBtn.addEventListener("click", () => openMore(more.hidden));
    function paintMore() {
      const n = [display.value.trim(), source.value, state.domains.size, state.lang !== "en", grill.checked].filter(Boolean).length;
      moreCount.textContent = n ? String(n) : "";
    }
    // The first message, behind the eye (forms d16): the window grows and shows it beside the fields.
    const eye = h("button", {type: "button", class: "ibtn line fm-eye", "aria-pressed": "false", "aria-label": t("ui.form.new.preview"), title: t("ui.form.new.preview")}, uiIcon("eye", 16));
    const side = h("div", {class: "fm-side", hidden: ""}, h("span", {class: "fm-label", title: t("board.new.first.hint")}, t("board.new.first")), preview);
    eye.addEventListener("click", () => { const on = side.hidden; side.hidden = !on; eye.setAttribute("aria-pressed", String(on)); view.box.classList.toggle("fm-prev-on", on); });
    const filledMark = h("span", {class: "fm-mark", hidden: "", tabindex: "0", role: "img"}, uiIcon("agent", 15));
    // 1.9.2 (N2): the settings of this task, before it exists: the sliders icon beside the eye opens the same "This task" panel as the task page (tasksettings.js); a dot on the icon when anything differs from the defaults,
    // one short line beside it, every change in its hover. The choices go with Create (`settings`, and the tickets as `links`) and are put on the task before the agent's next call (tasklife.apply_start).
    const setDot = h("i", {class: "dot", hidden: ""});
    const setBtn = h("button", {type: "button", class: "ibtn line fm-eye tk-set-btn", "aria-haspopup": "dialog", "aria-label": t("ts.new.btn"), title: t("ts.new.btn")}, TASKSET.icon(TASKSET.paths.sliders, 16), setDot);
    const setSum = h("span", {class: "tk-set-sum"});
    const panel = TASKSET.newTask({
      envs: () => (state.options && state.options.connections) || [], types: () => state.linkTypes,
      review: () => ({max: state.options && state.options.review_max}), workers: () => ({max: state.options && state.options.workers_max}),
      model: () => modelNow(), onChange: () => { paintSettings(); small(); refresh(); }, onClose: () => { paintSettings(); setBtn.focus(); },
    });
    setBtn.addEventListener("click", () => panel.open());
    const settingsBody = () => { const now = panel.state(); return {writes: now.writes, review: now.review, workers: now.workers, credits: now.credits, autorun: now.autorun}; };
    function paintSettings() {
      const found = panel.changes();
      setDot.hidden = !found.count;
      setSum.textContent = found.short;
      setSum.title = found.count ? found.tip : "";
      setBtn.title = found.tip;
      setBtn.setAttribute("aria-label", t("ts.new.btn") + (found.count ? t("board.colon") + found.short : ""));
    }
    // The model the first message will run on, shown in the panel and never picked there (the Brain level and the kind decide it, or the three fields while "Harness cost optimization" is off).
    function modelNow() {
      if (harness()) {
        const found = slider.facts();
        return {words: found && found.model ? [named(found.model), found.effort ? named(found.effort) : "", found.context ? tokens(found.context) : ""].filter(Boolean).join(" \u00b7 ") : "", tip: t("ts.new.model.tip.brain", {kind: t("ui.form.kind." + kind.value), level: brainName(slider.level())})};
      }
      const found = state.models.find((item) => item.id === model.value);
      return {words: found ? [modelLabel(found.id, found.name, true), thinking.value ? thinkingLabel(thinking.value, found) : "", room.disabled || !room.selectedOptions[0] ? "" : room.selectedOptions[0].textContent].filter(Boolean).join(" \u00b7 ") : "", tip: t("ts.new.model.tip.own")};
    }
    const top = head(t("board.new.title"), {tip: t("board.new.fixed"), mark: filledMark});
    const modelRow = h("div", {class: "fm-grid3", hidden: ""},  // shown once the read says "Harness cost optimization" is off (or the board has no brain back end); on: the brain slider takes its place
      field(t("board.new.model"), model, errs.model, {cls: "new-model", req: true, tip: t("ui.form.model.tip") + "\n" + t("ui.form.required")}), field(t("ui.form.thinking"), thinking, errs.thinking, {req: true, tip: t("ui.form.thinking.tip") + "\n" + t("ui.form.required")}), field(t("board.new.context"), room, errs.context, {req: true, tip: t("desk.set.context.tip") + "\n" + t("ui.form.required")}));
    // The brain slider (Harness cost optimization on): read for the kind, before the task exists (API §2); its level goes with Create as `think` (API §4) and the three fields are not sent.
    const slider = brain({kind: kind.value, think: preset && typeof preset.think === "number" ? {level: preset.think} : null});
    const brainRow = h("div", {class: "fm-field fm-brainrow", hidden: ""}, h("span", {class: "fm-label", title: t("ui.brain.tip")}, t("ui.brain.label")), slider.node);
    if (preset && typeof preset.think === "number") slider.restore(preset.think);  // Retry: the level the person had set, read again with it
    const harness = () => slider.mode() === "harness";
    slider.loaded.then(() => { brainRow.hidden = !harness(); modelRow.hidden = harness(); if (state.options) { empties(); sync(); } });
    const back = preset && preset.back ? h("button", {type: "button", class: "act"}, t("dock.back")) : null;
    const draftLine = h("p", {class: "fm-draft", hidden: ""});  // 1.9.2 (N3): "Draft from 14:32 · Clear"; only while a draft is kept
    const view = SERVE.dialog([top.node, draftLine, blocked,
      h("div", {class: "fm-nt"},
        h("div", {class: "fm-ntf"},
          h("div", {class: "fm-field"}, h("div", {class: "fm-hl"}, h("span", {class: "fm-label"}, t("board.new.name")), nameHelp, nameCount), name, nameUsed, nameErr),
          h("div", {class: "fm-field"}, h("div", {class: "fm-hl"}, h("span", {class: "fm-label"}, t("board.new.text")), textHelp), text, textErr),
          h("div", {class: "fm-line"}, files.attach, files.picker, files.tray, h("span", {class: "fm-grow"}), h("div", {class: "chips fm-kinds", role: "group", "aria-label": t("board.new.kind")}, kindChips)),
          h("div", {class: "fm-line fm-lightrow"}, h("span", {class: "fm-grow"}), lightBox),
          modelRow, brainRow, moreBtn, more),
        side),
      SERVE.foot(said, [problem, back, go], h("span", {class: "fm-lead"}, eye, setBtn, setSum))], false, {cls: "fm big new-wide", focus: preset && preset.text ? name : text});
    files.zone(view.box);
    // W5-08: the server is asked about the name the line under the box says it will use ("walk-w5" for "walk-w5-"), so the two never contradict
    const body = (step) => ({step, name: usedName(name.value), kind: kind.value, tier: tierOf(), source: source.value, text: grill.checked ? text.value.trimEnd() + "\n\nFirst use the skill generic-grill-me: ask me what is unclear." : text.value,
      ...(harness() ? {think: slider.level()} : {model: model.value, thinking: thinking.value, context: sizes.chosen()}), lang: state.lang, domains: Array.from(state.domains), ...(state.kbOpen && !state.domains.size ? {domains_open: true} : {}), links: linksOf(), settings: settingsBody(), title: display.value.trim(), skill: state.skill,
      super_files: files.refList().map((item) => item.path), file_names: files.names(), ...(preset && preset.card ? {card: preset.card} : {})});  // the Super card the form came from: that card then says "Task created"
    // The draft (1.9.2, N3): what is typed and chosen, in this browser, a moment after the last change and when the dialog closes; one draft, the line at the top says since when and has Clear. A form that a skill, Super or Retry filled
    // in is not the draft (it is neither read from nor written to it). The attachments are not kept.
    const draftNow = () => ({name: name.value, named: state.named, display: display.value, text: text.value, kind: kind.value, tier: tierOf(), source: source.value, domains: Array.from(state.domains), lang: state.lang, grill: grill.checked,
      settings: settingsBody(), links: linksOf(), ...(harness() && slider.changed() ? {think: slider.level()} : {})});
    function showDraft(at) {
      const ms = Date.parse(at);
      draftLine.hidden = false;
      draftLine.replaceChildren(t("ts.draft.line", {time: isNaN(ms) ? "" : stampWords(ms)}), " \u00b7 ", draftClear);
    }
    function saveNow() {
      if (!state.plain || state.placing) return;
      clearTimeout(state.draftTimer);
      const found = draftNow();
      if (!(found.name.trim() || found.text.trim() || found.display.trim() || panel.changes().count)) { draftStore.clear(); draftLine.hidden = true; state.saved = ""; return; }
      const sig = JSON.stringify(found);
      if (sig === state.saved) return;
      const at = new Date().toISOString();
      if (draftStore.write({...found, at})) { state.saved = sig; if (!draftLine.hidden) showDraft(at); }
    }
    function saveDraft() {
      if (!state.plain || state.placing || state.closed || !state.options) return;
      clearTimeout(state.draftTimer);
      state.draftTimer = setTimeout(saveNow, 400);
    }
    function draftCleared() { clearTimeout(state.draftTimer); if (state.plain) draftStore.clear(); state.saved = ""; }
    const justMade = (made) => { const found = panel.changes(); just.add(made, found.count, found.count ? found.tip : ""); };
    const draftClear = h("button", {type: "button", class: "fm-link"}, t("ts.draft.clear"));
    draftClear.addEventListener("click", () => {  // the form is as empty as a new one, and nothing is kept
      draftStore.clear(); state.saved = ""; draftLine.hidden = true;
      name.value = ""; state.named = false; display.value = ""; text.value = ""; kind.value = "dev"; light.checked = false; paintKinds(); source.value = ""; state.domains.clear(); state.kbOpen = false; drawKb(); pickLang("en"); grill.checked = false;
      panel.set(null); paintSettings(); clearErrs(); paintName(); paintMore(); refresh();
      text.focus();
    });
    // The knowledge base: the domains this repository's knowledge bases have. None ticked is a valid choice. When there are no domains the box says so and the dialog goes on.
    function drawKb() {
      const list = state.domainList;
      if (list === null) { kbBox.replaceChildren(); return; }
      if (!list.length) { kbBox.replaceChildren(h("p", {class: "sub new-kb-empty"}, t("board.new.kb.empty"))); return; }
      const chip = (label, on, click, full) => {
        const node = h("button", {type: "button", class: "chip kb-chip" + (on ? " on" : ""), "aria-pressed": on ? "true" : "false", title: full || label}, h("span", {class: "kb-name"}, label));
        node.addEventListener("click", click);
        return node;
      };
      const none = chip(t("board.new.kb.none"), !state.domains.size && !state.kbOpen, () => { state.kbOpen = false; state.domains.clear(); drawKb(); paintMore(); refresh(); });
      const ticks = list.map((item) => chip(item, state.domains.has(item), () => { state.kbOpen = false; state.domains.has(item) ? state.domains.delete(item) : state.domains.add(item); drawKb(); paintMore(); refresh(); }));
      // A form the super agent filled without a domain leaves the knowledge base open (nothing ticked, not even None): the new task's agent asks. A press on a chip is the person's choice.
      const open = state.kbOpen && !state.domains.size ? h("p", {class: "sub new-kb-open"}, t("board.new.kb.open")) : null;
      kbBox.replaceChildren(h("div", {class: "chips kb-list"}, none, ...ticks), ...(open ? [open] : []));
    }
    // Create waits only for what the fields say now (F3): a name, a kind, words (or a skill). The server's preview adds its own reason (a name that exists, a host not linked) once its answer for these fields is in; the server checks everything again on Create.
    const local = () => Boolean(name.value.trim() && kind.value && (text.value.trim() || state.skill));
    const missing = () => [!name.value.trim() ? t("ui.form.new.miss.name") : "", !(text.value.trim() || state.skill) ? t("ui.form.new.miss.text") : "", ...empty().map((key) => ({model: t("ui.form.new.miss.model"), thinking: t("ui.form.new.miss.thinking"), context: t("ui.form.new.miss.context")})[key])].filter(Boolean);
    const sync = () => { go.disabled = state.busy || files.reading() || !state.options || !local() || empty().length > 0 || (!state.pending && !state.ready); whyDim(); };
    // 1.9.2 (U1): with Harness cost optimization off the three model fields are required (the row shows, the labels carry a red star). Each one that is empty is marked at once, with its sentence, and Create stays dim.
    // They hold a value from the start (the last picked, else Fusion at its own level), so an empty one is rare: the host lists no model yet, or a stored choice that no longer fits.
    function empty() {
      if (modelRow.hidden || !state.options || !state.models.length) return [];  // the host lists no model yet: the blocked bar says so, and the old "host's own choice" stays possible
      const found = state.models.find((item) => item.id === model.value);
      const out = [];
      if (!model.value) out.push("model");
      else {
        if (found && found.thinking && found.thinking.levels.length && !thinking.value) out.push("thinking");
        if (found && found.context && found.context.sizes.length > 1 && !room.value) out.push("context");
      }
      return out;
    }
    function empties() {
      const lack = empty();
      for (const key of ["model", "thinking", "context"]) {
        const words = {model: t("ui.form.new.req.model"), thinking: t("ui.form.new.req.thinking"), context: t("ui.form.new.req.context")}[key];
        if (lack.includes(key)) showErr(key, words);
        else if (errs[key].textContent === words) showErr(key, "");
      }
    }
    const whyDim = () => { const lack = missing(); go.title = go.disabled && !state.busy ? [lack.length ? t("ui.form.new.missing", {what: lack.join(", ")}) : "", state.blocked, state.problem].filter(Boolean).join("\n") : ""; };  // the dim Create says in its hover card what is missing
    // 1.9.2 (U3): a red line comes only from a Create that was refused (not from leaving a box, More or the ✕); a refusal about the settings panel (a connection that cannot be opened, a ticket) opens the panel with its reason.
    const showErr = (key, message) => {
      if (key === "settings" || key === "links") { if (message) { panel.open(); panel.error(message); } else panel.error(""); return true; }
      const node = errs[key]; if (!node) return false;
      node.textContent = message; node.hidden = !message; node.closest(".fm-field") && node.closest(".fm-field").classList.toggle("bad", Boolean(message));
      if (message && key === "display") openMore(true);
      return true;
    };
    const clearErrs = () => { for (const key of Object.keys(errs)) showErr(key, ""); showErr("settings", ""); };
    // The line under the name: what Create will take, and, when a task of that name is there, the first free `<name>-2` to take instead. The counter says n/48 (amber over it).
    const taken = () => new Set(((state.options && state.options.sources) || []).map((item) => String(item.name).toLowerCase()));
    function paintName() {
      const used = usedName(name.value), count = Array.from(name.value).length;
      nameCount.textContent = count + "/" + NAME_MAX;
      nameCount.classList.toggle("over", count > NAME_MAX);
      nameCount.title = count > NAME_MAX ? t("ts.new.name.over", {n: NAME_MAX}) : "";
      nameUsed.hidden = !used;
      const why = nameWhy(used);
      nameUsed.classList.toggle("err", Boolean(why));
      if (!used) { nameUsed.replaceChildren(); return; }
      if (why) { nameUsed.replaceChildren(why); return; }  // 1.9.5 (U-i): the reason, in red, where "will be used" would stand
      const parts = [t("ts.new.name.used", {name: used})];
      if (taken().has(used.toLowerCase())) {
        let free = used, n = 1;
        const room = (tail) => used.slice(0, NAME_MAX - tail.length).replace(/-+$/, "") + tail;
        while (taken().has(free.toLowerCase()) && n < 999) { n++; free = room("-" + n); }
        const use = h("button", {type: "button", class: "fm-link"}, t("ts.new.name.use", {name: free}));
        use.addEventListener("click", () => { name.value = free; state.named = true; paintName(); showErr("name", ""); refresh(); name.focus(); });
        nameUsed.replaceChildren(parts[0] + " \u00b7 " + t("ts.new.name.taken") + " ", use);
      } else nameUsed.replaceChildren(parts[0]);
    }
    // 1.9.6 (D15): what a New task starts on when no model was picked before: the default of its kind (the server's `defaults`: dev Sonnet, qa Haiku), else the first model that is not Copilot Fusion, else the first.
    function defaultModel() {
      const named = ((state.options && state.options.defaults) || {})[kind.value];
      const found = state.models.find((item) => item.id === named) || state.models.find((item) => item.id !== FUSION) || state.models[0];
      return found ? found.id : "";
    }
    // 1.9.2 (U1): Thinking effort is never empty while the model has levels: no "default" entry, the model's own default level is chosen (else its first). A model with no levels has nothing to pick: one dimmed "default".
    function levels() {
      const found = state.models.find((item) => item.id === model.value);
      const list = (found && found.thinking && found.thinking.levels) || [];
      thinking.title = effortWhy(found) || "";
      if (!list.length) { thinking.replaceChildren(h("option", {value: ""}, t("board.new.thinking.default"))); thinking.disabled = true; return; }
      const own = found.thinking.default;
      thinking.replaceChildren(...list.map((level) => h("option", {value: level}, thinkingLabel(level, found))));
      thinking.value = list.includes(own) ? own : list[0];
      thinking.disabled = false;
    }
    function rooms(keep) {  // the window sizes of the model; one size or none: the field says so, dimmed
      const found = state.models.find((item) => item.id === model.value);
      sizes.fill(found, keep);
      const list = (found && found.context && found.context.sizes) || [];
      if (list.length < 2) { room.replaceChildren(h("option", {value: ""}, list.length ? list[0].label : t("board.new.thinking.default"))); room.disabled = true; } else room.disabled = false;
    }
    const keepPick = () => remember({id: model.value, thinking: thinking.value, context: sizes.chosen()});
    function refresh() {
      small();
      empties();
      paintMore();
      saveDraft();
      clearTimeout(state.timer);
      const mine = ++state.seq;  // an answer of an older preview never overwrites a newer one
      state.pending = true;
      preview.classList.add("is-pending");
      preview.setAttribute("aria-busy", "true");
      sync();
      state.timer = setTimeout(() => {
        const settled = () => { state.pending = false; preview.classList.remove("is-pending"); preview.removeAttribute("aria-busy"); };
        ask("/api/create", body("preview")).then((found) => {
          if (mine !== state.seq) return;
          settled();
          preview.textContent = found.text + (found.then ? "\n\n" + t("board.new.then") + "\n" + found.then : "");  // the server's own message, grown from the fields as they are now (a field not right yet is a <placeholder>); read only
          state.problem = found.problem ? plainWords(found.problem) : "";
          problem.textContent = local() ? state.problem : "";  // quiet: it is what is missing now, not a failure; before the person has written anything the dim button's hover says it
          state.ready = !found.blocked && !found.problem;
          state.blocked = found.blocked || "";
          if (found.blocked) { blocked.replaceChildren(...SERVE.reasons(found.blocked)); blocked.hidden = false; } else if (!state.offline) { blocked.hidden = true; blocked.replaceChildren(); }
          sync();
        }, (error) => {
          if (mine !== state.seq) return;
          settled();
          state.ready = false;
          preview.textContent = "...";
          state.problem = shown(error);
          problem.textContent = state.problem;  // quiet: it is what is missing now, not a failure
          sync();
        });
      }, 250);
    }
    // 1.9.5 (U-l): every way out (the ✕, Esc, a click beside the window) ends here: the draft is written and the timers stop. Esc and the click are not stopped by the typing (`holds`): it is kept as the draft.
    const close = () => { saveNow(); clearTimeout(state.timer); clearTimeout(state.retry); clearTimeout(state.draftTimer); state.closed = true; state.seq++; waiting = null; view.close(); };
    view.onclose = () => { if (!state.closed) close(); };  // Esc and the click beside the window come through serve.js, which runs this first
    view.holds = () => (state.plain && state.options ? false : [...view.box.querySelectorAll("textarea, input:not([type=file]):not([type=checkbox]):not([type=radio])")].some((node) => node.value.trim()));  // a plain New task keeps what is typed as a draft: nothing is lost by Esc
    top.x.addEventListener("click", close);
    if (back) back.addEventListener("click", () => { close(); preset.back(); });
    // W5-08 (2026-12-11, the person's choice a): the box keeps exactly what was typed. Nothing moves to Display name, nothing is rewritten under the caret, the focus stays. The line under the box
    // says what Create will take (`usedName`), or why the name cannot be used (`nameWhy`: another script, a character the name cannot hold, too long), and the server is asked about that same name.
    const nameChanged = () => { state.named = Boolean(name.value.trim()); showErr("name", ""); paintName(); paintMore(); refresh(); };
    name.addEventListener("input", nameChanged);
    display.addEventListener("input", () => { showErr("display", ""); paintMore(); refresh(); });
    text.addEventListener("input", () => {
      if (!state.named) { name.value = autoName(text.value); paintName(); }  // the name follows the first words until the person types one
      showErr("text", "");
      refresh();
    });
    for (const control of [source, thinking]) control.addEventListener("change", () => { showErr("thinking", ""); refresh(); });
    model.addEventListener("change", () => { state.touched.model = true; showErr("model", ""); showErr("thinking", ""); showErr("context", ""); levels(); rooms(""); keepPick(); refresh(); });
    thinking.addEventListener("change", () => { state.touched.thinking = true; keepPick(); });
    room.addEventListener("change", () => { showErr("context", ""); keepPick(); });
    // A refusal: under the field it is about (the host refused the model, the thinking or the window; the name is taken), else beside Create; the button comes back.
    const refused = (message, sent) => {
      const key = fieldOf(message, sent);
      if (!key) return;  // not about one field: the reason stays beside Create
      said.replaceChildren(h("p", null, t("ui.form.new.notmade")));
      showErr(key, message);
    };
    go.addEventListener("click", () => {
      if (empty().length) { empties(); return; }  // 1.9.2 (U1): the dim button cannot be pressed; this is for a key or a script
      if (typeof STORE !== "undefined" && STORE.on() && typeof ACTIONS !== "undefined") { place(); return; }
      clearErrs();
      state.busy = true; const backWords = SERVE.waiting(go, t("board.new.working")); sync(); said.replaceChildren();
      const sent = body("act");
      const asked = ask("/api/create", {...sent, attachments: files.list()});
      if (preset && typeof preset.placed === "function") preset.placed(asked);  // H1: the Super card the form came from
      asked.then((found) => {
        clearTimeout(state.timer);
        state.placing = true; draftCleared();  // 1.9.2 (N3): made: the draft is done with
        justMade(found.name || sent.name);
        if (found.pending) { close(); SERVE.done(); return; }  // 1.8.7: VS Code makes the chat in the background; the answer is only "handed over", so nothing here says it is made. The "Being created" row says where it is.
        const done = h("button", {type: "button", class: "act primary"}, t("board.new.close"));
        done.addEventListener("click", () => { close(); SERVE.done(); });
        const line = h("p", null, t("board.new.done"));
        const buttons = h("div", {class: "fm-foot"}, h("span", {class: "fm-grow"}), done);
        view.box.replaceChildren(...[SERVE.head(t("board.new.title"), {sub: found.name, x: false}).node, line,
          found.warn ? h("p", {class: "bad"}, found.warn) : found.unchecked ? h("p", {class: "sub"}, t("board.new.done.unchecked")) : null, buttons].filter(Boolean));
        view.box.classList.remove("big");
        view.inform();  // only a notice now: the board behind it keeps refreshing and brings the task in
        waiting = {name: found.name, line, row: buttons};
        view.focus(done);
      }, (error) => { state.busy = false; backWords(); sync(); said.replaceChildren(...SERVE.reasons(shown(error))); refused(shown(error), sent); });
    });
    // 1.9.x, with the store on: the form closes at the press and the task is a pending row ("Being created") in the List and the Lobby at once. What was typed rides on the row (`form`), so Retry opens
    // the form again with it. An answer that fails turns the row red with the server's reason (ACTIONS.run); one that is ok changes nothing here: the server's `making` entry or the row takes the place.
    function place() {
      const sent = {...body("act"), attachments: files.list()};
      const form = {files: files.refList(), name: usedName(name.value), display: display.value.trim(), settings: settingsBody(), kind: kind.value, tier: tierOf(), domains: Array.from(state.domains), kbOpen: state.kbOpen && !state.domains.size, text: text.value, skill: state.skill, thinking: thinking.value, source: source.value, links: linksOf(), lang: state.lang, grill: grill.checked, model: model.value, context: sizes.chosen(), ...(harness() ? {think: slider.level()} : {})};
      const at = new Date().toISOString();
      state.placing = true;  // 1.9.2 (N3): the form closes now and the draft stays until the board says the task was made; a refusal keeps it (and Retry opens the form from the row)
      justMade(form.name);
      close();
      const made = ACTIONS.run({path: "/api/create", body: sent, pending: {name: form.name, kind: form.kind, act: "create", since: at, form}});
      if (preset && typeof preset.placed === "function") preset.placed(made);  // H1: the Super card the form came from shows that it is being made, or why not
      made.then(() => { draftCleared(); SERVE.done(); }, () => { /* the row says it */ });
    }
    // The options answer fills source, model, thinking, the knowledge base and the link types. It never resets what the person has already picked (kind, source, model, thinking), and it can come again (F4).
    function fill(found) {
      const first = !state.options;
      state.options = found; state.models = found.models || [];
      const had = {source: source.value, model: model.value, thinking: thinking.value};
      source.replaceChildren(h("option", {value: ""}, t("board.new.source.none")), ...found.sources.map((item) => h("option", {value: item.name}, item.name + (item.kind ? " · " + t("task.kind." + item.kind) : "") + (item.status === "closed" ? " · " + t("board.filter.closed") : ""))));
      if (had.source && [...source.options].some((option) => option.value === had.source)) source.value = had.source;
      // 1.9.2 (U1): the model is never empty once the host lists some: the entry "the agent host's own choice" is gone and the field starts on the model last picked for a task, else Copilot Fusion, else the first listed.
      model.replaceChildren(...(state.models.length ? [] : [h("option", {value: ""}, t("board.new.model.chat"))]), ...modelOptions(state.models));
      const last = remembered();  // a task's chat starts on the model last picked for a task, not on Copilot Fusion (1.6.101)
      const listed = (id) => state.models.some((item) => item.id === id);
      if (state.touched.model && listed(had.model)) model.value = had.model;
      else if (last && listed(last.id)) model.value = last.id;
      else if (state.models.length) model.value = defaultModel();  // 1.9.6 (D15): the default of the kind (the server's `defaults`), never Fusion on its own
      const mine = state.touched.model && model.value === had.model;  // the person's own model: its thinking and room stay theirs too
      levels();
      if (state.touched.thinking && mine && [...thinking.options].some((option) => option.value === had.thinking)) thinking.value = had.thinking;
      else if (!state.touched.model && last && model.value === last.id && last.thinking && [...thinking.options].some((option) => option.value === last.thinking)) thinking.value = last.thinking;
      if (first || !state.touched.model) rooms(last && model.value === last.id ? last.context : "");
      empties();
      if (first) {
        state.domainList = Array.isArray(found.domains) ? found.domains : [];
        state.linkTypes = Array.isArray(found.link_types) ? found.link_types : [];
        drawKb();
        const stored = state.plain ? draftStore.read() : null;  // 1.9.2 (N3): a plain New task opens with the draft of this browser, when there is one
        const filled = stored || preset;
        if (filled) {
          if (filled.name) { name.value = filled.name; state.named = stored && typeof filled.named === "boolean" ? filled.named : true; }
          if (filled.display) display.value = filled.display;
          if (filled.settings) panel.set(filled.settings);
          if (filled.links) panel.set({...panel.state(), tickets: String(filled.links).replace(/,/g, " ").split(/\s+/).filter(Boolean)});
          if (typeof filled.think === "number") slider.restore(filled.think);
          if (filled.kind && KINDS.includes(filled.kind)) { kind.value = filled.kind; paintKinds(); slider.kind(filled.kind); }
          light.checked = filled.tier === "light";
          for (const domain of filled.domains || []) {  // a domain that has no folder yet is offered here too: a `kb` task may learn it
            const same = state.domainList.find((item) => item.toLowerCase() === domain.toLowerCase());
            if (!same) state.domainList.push(domain);
            state.domains.add(same || domain);
          }
          state.kbOpen = !stored && filled.kbOpen === true && !state.domains.size;  // the super agent's card (and Retry of its form) without a domain
          drawKb();
          text.value = filled.text || "";
          if (filled.source && [...source.options].some((option) => option.value === filled.source)) source.value = filled.source;  // 1.9.x: a form opened again by Retry
          if (filled.lang) pickLang(filled.lang);
          if (filled.grill) grill.checked = true;
          if (!stored && Array.isArray(filled.files)) files.refs(filled.files);  // 1.9.11: a `new` card of the super agent (and Retry of such a form) brings the person's files by their path
          state.skill = filled.skill || "";  // the server makes "Use the skill", or the /<skill> it sends once the task is open (1.8.2)
          if (filled.model && [...model.options].some((option) => option.value === filled.model)) { model.value = filled.model; state.touched.model = true; levels(); rooms(filled.context || ""); }  // a form opened again by Retry keeps the person's model
          if (filled.thinking && [...thinking.options].some((option) => option.value === filled.thinking)) thinking.value = filled.thinking;  // a skill that needs it sets the thinking; the model stays the person's
          if (filled.note) { filledMark.hidden = false; filledMark.title = filled.note; filledMark.setAttribute("aria-label", filled.note); }  // super agent, a skill, the sample: a mark beside the title, its words on hover
          if (filled.failed) { const key = fieldOf(filled.failed, {name: filled.name}); if (key) showErr(key, filled.failed); said.replaceChildren(h("p", {role: "alert"}, key ? t("ui.form.new.notmade") : t("waits.pending.failed.form", {error: filled.failed}))); }  // 1.9.x: Retry of a row that was not created: why, under its field when it is about one
          if ([filled.display, filled.source, (filled.domains || []).length, filled.lang && filled.lang !== "en", filled.grill].some(Boolean)) openMore(true);
          paintName(); paintSettings();
          if (stored) { state.saved = JSON.stringify(draftNow()); showDraft(stored.at); }
        }
      }
      state.offline = !found.ready;
      if (!found.ready) { blocked.replaceChildren(h("span", null, t("board.new.off")), h("span", {class: "fm-info", tabindex: "0", role: "img", "aria-label": t("board.vs.why." + (found.why || "starting")), title: t("board.vs.why." + (found.why || "starting"))}, uiIcon("info", 15))); blocked.hidden = false; }
      else if (!first) { blocked.hidden = true; blocked.replaceChildren(); }
      paintMore();
      refresh();
      // The host is on its way, or has just linked and lists no model yet: ask again every 2 s for as long as the window is open, and fill without touching what the person changed.
      // (the person, 2026-12-17) no count of tries: a first start of the host took 177 s on a slow work computer, and 20 tries (40 s) left the list empty. It stops when the host says it cannot come (HOST_FINAL).
      state.tries = 0;
      if (!state.closed && hostComing(found)) state.retry = setTimeout(again, 2000);
    }
    function hostComing(found) { return found.ready ? !state.models.length : !HOST_FINAL.includes(found.why || "starting"); }
    function again() {
      if (state.closed) return;
      state.tries++;  // answers that did not come in a row: the board itself is away, not the host
      ask("/api/create", {step: "options"}).then((found) => { if (!state.closed) fill(found); }, () => { if (!state.closed && state.tries < 20 * Math.max(1, Number(DATA.pace) || 1)) state.retry = setTimeout(again, 2000); });
    }
    ask("/api/create", {step: "options"}).then(fill, (error) => {
      blocked.replaceChildren(h("span", null, t("board.new.off")), h("span", {class: "fm-info", tabindex: "0", role: "img", "aria-label": t("board.new.options", {error: shown(error)}), title: t("board.new.options", {error: shown(error)})}, uiIcon("info", 15)));
      blocked.hidden = false;
      for (const select of [source, model]) { select.replaceChildren(h("option", {value: ""}, t("board.new.unavailable"))); select.disabled = true; select.title = shown(error); }  // never "Working…" for ever: they say they are unavailable, and why
    });
    levels();
  }

  // "Allow . deny" (B75): the chat waits for a person to let a tool run. The dialog shows the one call (the command, redacted and cut, and its id) and sends the decision for that call only.
  // The server reads the host again and refuses when the call is gone or is not what this dialog showed.
  let decided = null;  // what the person just decided in the two windows below (1.8.4): the super view's receipt says "Allowed", "Denied" or the answer, not the name of the button
  function confirm(row) {
    const found = row.ask;
    if (!found || found.kind !== "confirm") return;
    const result = found.stage === "result";  // B5: the call ran; its result waits for the person before the model reads it
    const allow = h("button", {type: "button", class: "act primary"}, t(result ? "board.ask.result.send" : "board.ask.allow"));
    const deny = h("button", {type: "button", class: "act"}, t(result ? "board.ask.result.keep" : "board.ask.deny"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const facts = [found.agent ? t("board.ask.agent", {agent: found.agent}) : "", t("board.ask.call", {tool: found.tool || "-", id: found.tool_call_id})].filter(Boolean).join("\n");
    const top = head(t(result ? "board.ask.result.title" : "board.action.confirm"), {tip: t(result ? "board.ask.result.hint" : "board.ask.confirm.hint"), sub: shownName(row), subTip: row.name, x: false});
    const view = SERVE.dialog([top.node,
      found.title || found.intention ? h("p", {class: "fm-note", title: found.title && found.intention ? MDLITE.plain(found.title) : null}, MDLITE.line(found.intention || found.title)) : null,
      found.judge ? h("p", {class: "fm-note"}, MDLITE.line(t("board.ask.judge", {reason: found.judge}))) : null,
      result ? h("pre", {class: "send-preview wc-out fm-pre" + (found.failed ? " is-fail" : "")}, (found.result_cut ? t("board.ask.result.cut") + "\n" : "") + (found.result || t("board.ask.result.none"))) : null,
      h("pre", {class: "send-preview fm-pre", title: facts}, found.command || "-"),
      h("p", {class: "fm-quiet", title: facts}, found.count > 1 ? t("board.ask.more", {count: found.count - 1}) : t("board.ask.call", {tool: found.tool || "-", id: found.tool_call_id})),
      SERVE.foot(said, [no, deny, allow])], false, {cls: "fm mid", focus: no, guard: {task: row.name, why: (now) => (now.ask && now.ask.kind === "confirm" && now.ask.id === found.id ? "" : t("board.dialog.moved.approve"))}});  // Enter does not allow anything by accident  // 1.9.2 (U17): the call is gone or decided elsewhere: the window says so
    const labels = [allow.textContent, deny.textContent];
    const decide = (decision) => {
      allow.disabled = deny.disabled = true;
      (decision === "allow" ? allow : deny).textContent = t("board.serve.working");  // the press is drawn now; the window closes when the server says it is done
      ask("/api/confirm", {task: row.name, id: found.id, tool_call_id: found.tool_call_id, digest: found.digest, decision}, {act: "confirm", key: found.id, say: decision === "deny" ? "deny" : "confirm"}).then(() => { decided = {task: row.name, kind: decision, at: Date.now()}; view.close(); SERVE.done(); },
        (error) => { allow.disabled = deny.disabled = false; allow.textContent = labels[0]; deny.textContent = labels[1]; said.replaceChildren(...SERVE.reasons(shown(error))); });
    };
    allow.addEventListener("click", () => decide("allow"));
    deny.addEventListener("click", () => decide("deny"));
    no.addEventListener("click", view.close);
  }

  // The answers as words for a receipt: the option the person chose (its label), or what was typed, "; " between the questions.
  function answerText(found, answers) {
    const label = (item, id) => MDLITE.flat(((item.options || []).find((option) => option.id === id) || {}).label) || (id === true ? t("board.ask.yes") : id === false ? t("board.ask.no") : String(id));
    return (found.questions || []).map((item) => {
      const one = answers[item.id];
      if (one === undefined) return "";
      const part = one !== null && typeof one === "object" && !Array.isArray(one) ? [one.value === undefined ? "" : label(item, one.value), one.free].filter(Boolean).join(", ") : Array.isArray(one) ? one.map((id) => label(item, id)).join(", ") : item.kind === "single-select" || item.kind === "boolean" ? label(item, one) : String(one);
      return part.length > 60 ? part.slice(0, 59) + "\u2026" : part;
    }).filter(Boolean).join("; ");
  }

  // A question of a kind the board does not know (B5): a text box, and the question as it came, folded.
  function otherNote(item) {
    const body = h("pre", {class: "wc-raw", hidden: ""}, item.raw || "-");
    const head = h("button", {type: "button", class: "wc-dt", "aria-expanded": "false"}, h("span", {class: "wc-chev", "aria-hidden": "true"}, "\u203a"), t("board.ask.other.details"));
    head.addEventListener("click", () => { body.hidden = !body.hidden; head.setAttribute("aria-expanded", String(!body.hidden)); });
    return h("div", {class: "wc-other"}, h("p", {class: "sub"}, t("board.ask.other", {kind: item.was || "?"})), head, body);
  }

  // `title` is the first words of `text` (several lines) on one line, as the server makes a title when the question has none.
  const sameWords = (title, text) => /\n/.test(String(text || "").trim()) && Boolean(title) && String(text).split(/\s+/).join(" ").trim().startsWith(String(title).replace(/(\u2026|\.\.\.)$/, "").trim());

  // "Answer..." (B75): the agent asked a question. One control for each question (options, a box, yes or no, a number); the answers go for the one request this dialog showed.
  function question(row) {
    const found = row.ask;
    if (!found || found.kind !== "question" || !found.supported) return;
    const values = {};
    const said = h("div", {class: "bad"});
    const send = h("button", {type: "button", class: "act primary", disabled: "disabled"}, t("board.ask.send"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const typed = {};  // what the person wrote under a list of options
    let ready = () => { send.disabled = found.questions.some((item) => item.required && !(typed[item.id] || "").trim() && (values[item.id] === undefined || values[item.id] === "" || (Array.isArray(values[item.id]) && !values[item.id].length))); };
    const freeBox = (item) => {
      if (!item.free) return null;
      const input = h("input", {type: "text", class: "send-body ask-free", maxlength: 2000, placeholder: t("board.ask.free"), "aria-label": t("board.ask.free")});
      input.addEventListener("input", () => { typed[item.id] = input.value; ready(); });
      return input;
    };
    const control = (item) => {
      const name = "q-" + item.id;
      if (item.kind === "single-select" || item.kind === "boolean") {
        const list = item.kind === "boolean" ? [{id: "yes", label: t("board.ask.yes")}, {id: "no", label: t("board.ask.no")}] : item.options;
        return h("div", {class: "ask-options"}, list.map((option) => {
          const box = h("input", {type: "radio", name});
          box.addEventListener("change", () => { values[item.id] = item.kind === "boolean" ? option.id === "yes" : option.id; ready(); });
          return h("label", {class: "ask-option"}, box, " ", h("span", null, MDLITE.line(option.label)));
        }), freeBox(item));
      }
      if (item.kind === "multi-select") {
        return h("div", {class: "ask-options"}, item.options.map((option) => {
          const box = h("input", {type: "checkbox", name});
          box.addEventListener("change", () => {
            const now = new Set(values[item.id] || []);
            box.checked ? now.add(option.id) : now.delete(option.id);
            values[item.id] = Array.from(now);
            ready();
          });
          return h("label", {class: "ask-option"}, box, " ", h("span", null, MDLITE.line(option.label)));
        }), freeBox(item));
      }
      const number = item.kind === "number" || item.kind === "integer";
      const input = number ? h("input", {type: "number", class: "send-body", step: item.kind === "integer" ? "1" : "any"}) : h("textarea", {rows: 3, class: "send-body", maxlength: 2000});
      input.addEventListener("input", () => { values[item.id] = number ? (input.value === "" ? undefined : Number(input.value)) : input.value; ready(); });
      return input;
    };
    // (forms d37-d40) each question is a legend over its control; a required one has no star: Send answer stays dim, its hover says which one is missing.
    const words = found.text || found.message;  // all the agent said, with its line breaks (1.6.102); `message` is the one line of a card
    const heads = (item) => !sameWords(item.title, words) && !sameWords(item.title, item.message);  // a title that is the words of several lines put on one line is not said again: its lists and tables would be one raw line
    const fields = found.questions.map((item) => h("fieldset", {class: "ask-field fm-q", "aria-label": heads(item) ? null : MDLITE.flat(item.title)}, !heads(item) ? null : h("legend", {title: item.message && item.message !== item.title ? MDLITE.plain(item.message) : null}, MDLITE.line(item.title)),
      item.message && item.message !== item.title && !(!heads(item) && item.message === words) ? MDLITE.fill(h("div", {class: "sub ask-text"}), item.message, item.message_blocks) : null, control(item), item.kind === "other" ? otherNote(item) : null));
    const top = head(t("ui.form.answer.title"), {sub: shownName(row), subTip: row.name, x: false});
    const view = SERVE.dialog([top.node, words ? MDLITE.fill(h("div", {class: "ask-text ask-lead fm-said"}), words, found.text_blocks) : null, ...fields,
      found.count > 1 ? h("p", {class: "fm-quiet"}, t("board.ask.more", {count: found.count - 1})) : null, SERVE.foot(said, [no, send])], false, {cls: "fm mid", guard: {task: row.name, why: (now) => (now.ask && now.ask.kind === "question" && now.ask.id === found.id ? "" : t("board.dialog.moved.answer"))}});  // 1.9.2 (U17): the question is gone: the window says so and its button stays off
    const plainReady = ready;
    ready = () => { plainReady(); if (view.box.dataset.moved) send.disabled = true; const lack = found.questions.filter((item) => item.required && !(typed[item.id] || "").trim() && (values[item.id] === undefined || values[item.id] === "" || (Array.isArray(values[item.id]) && !values[item.id].length))); send.title = lack.length ? t("ui.form.answer.missing", {what: lack.map((item) => MDLITE.flat(item.title)).join(", ")}) : ""; };
    ready();
    send.addEventListener("click", () => {
      send.disabled = true; send.textContent = t("board.serve.working");
      const answers = {};
      for (const [key, value] of Object.entries(values)) if (value !== undefined) answers[key] = value;
      for (const [key, text] of Object.entries(typed)) if (text.trim()) answers[key] = {value: values[key], free: text};
      ask("/api/answer", {task: row.name, id: found.id, request_id: found.request_id, digest: found.digest, answers}, {act: "answer", key: found.id}).then(() => { decided = {task: row.name, kind: "answer", text: answerText(found, answers), at: Date.now()}; view.close(); SERVE.done(); },
        (error) => { send.textContent = t("board.ask.send"); ready(); said.replaceChildren(...SERVE.reasons(shown(error))); });
    });
    no.addEventListener("click", view.close);
  }

  // The card of what the chat waits for (B5, prototype 3), in the Live stream where the agent stopped and above the tabs: an icon, two or three words, what it is about, the buttons that answer it
  // here, and the rest folded under Details (nothing is left out, it is only one click down). Four kinds: a call to allow, a result to check, a sign-in, a question. `opts.stop`: the Stop button of
  // the page, for a sign-in (the board does not sign in for the person). `opts.answer`: the button that opens the question's dialog, for a question that needs more than one text box.
  const WC_ICONS = {
    run: [["path", {d: "M3 4l4 4-4 4M8 12h5"}]],
    check: [["path", {d: "M2.5 3h11v10h-11zM5 8l2 2 4-4"}]],
    key: [["circle", {cx: 5.5, cy: 10.5, r: 3}], ["path", {d: "M7.6 8.4L13 3M11 5l1.5 1.5M9.5 6.5L11 8"}]],
    ask: [["circle", {cx: 8, cy: 8, r: 6}], ["path", {d: "M6 6.3a2 2 0 1 1 3 1.7c-.7.4-1 .8-1 1.5M8 11.5v.5"}]],
  };
  function card(row, opts) {
    const found = row.ask;
    if (!found) return null;
    opts = opts || {};
    const one = (text, limit) => { const flat = String(text || "").split(/\s+/).join(" ").trim(); return flat.length > limit ? flat.slice(0, limit - 1) + "\u2026" : flat; };
    const said = h("div", {class: "bad"});
    const details = [];
    let kind, title, target, body = [], acts = [];
    const decide = (buttons, decision) => {
      buttons.forEach((button) => { button.disabled = true; });
      ask("/api/confirm", {task: row.name, id: found.id, tool_call_id: found.tool_call_id, digest: found.digest, decision}, {act: "confirm", key: found.id, say: decision === "deny" ? "deny" : "confirm"}).then(() => { decided = {task: row.name, kind: decision, at: Date.now()}; SERVE.done(); },
        (error) => { INTENT.collapse(card, row.name, "confirm", found.id); buttons.forEach((button) => { button.disabled = false; }); said.replaceChildren(...SERVE.reasons(shown(error))); });
      INTENT.collapse(card, row.name, "confirm", found.id);  // the decision is on its way: the card is one line, "Sent: Allow", until the board confirms (intent.js)
    };
    if (found.kind === "confirm") {
      const result = found.stage === "result";
      kind = result ? "check" : "run";
      title = t(result ? "board.ask.card.result" : "board.ask.card.confirm");
      target = [found.tool, one(found.command, 120)].filter(Boolean).join(" \u00b7 ");
      body.push(result ? h("pre", {class: "wc-out" + (found.failed ? " is-fail" : "")}, (found.result_cut ? t("board.ask.result.cut") + "\n" : "") + (found.result || t("board.ask.result.none")))
        : h("pre", {class: "wc-out"}, found.command || "-"));
      const yes = h("button", {type: "button", class: "act hot live"}, t(result ? "board.ask.result.send" : "board.ask.allow"));
      const no = h("button", {type: "button", class: "act"}, t(result ? "board.ask.result.keep" : "board.ask.deny"));
      yes.addEventListener("click", () => decide([yes, no], "allow"));
      no.addEventListener("click", () => decide([yes, no], "deny"));
      acts = [yes, no];
      if (ACTIONS.marked(row.name, "confirm", found.id)) acts.forEach((one) => { one.disabled = true; });  // 1.9.x: the decision is on its way (the store's mark): a card drawn again meanwhile stays off
      details.push(h("p", null, t(result ? "board.ask.result.hint" : "board.ask.confirm.hint")), found.title ? h("p", null, MDLITE.line(found.title)) : null, found.intention ? h("p", null, MDLITE.line(found.intention)) : null,
        result ? h("p", {class: "sub"}, t("board.ask.result.command", {command: found.command || "-"})) : null);
    } else if (found.kind === "auth") {
      kind = "key";
      title = t("board.ask.card.auth");
      target = [found.server, found.tool].filter(Boolean).join(" \u00b7 ");
      acts = [opts.stop || null];
      details.push(h("p", null, t("board.ask.auth.hint", {tool: found.tool || "-", server: found.server || "-"})), h("p", null, t("board.ask.auth.reason." + (found.reason || "required"))),
        found.scopes && found.scopes.length ? h("p", {class: "sub"}, t("board.ask.auth.scopes", {scopes: found.scopes.join(", ")})) : null,
        found.url ? h("p", {class: "sub"}, t("board.ask.auth.url", {url: found.url})) : null, found.about ? h("p", {class: "sub"}, found.about) : null,
        h("p", {class: "sub"}, t("board.ask.auth.how")));
    } else if (found.kind === "question") {
      kind = "ask";
      title = t("board.ask.card.question");
      const qs = found.questions || [];
      const single = qs.length === 1 && ["text", "other"].includes(qs[0].kind) ? qs[0] : null;
      const words = found.text || found.message;
      if (words) body.push(MDLITE.fill(h("div", {class: "wc-q"}), words, found.text_blocks));
      if (single) {
        if (single.title && single.title !== words && !sameWords(single.title, words)) body.push(h("div", {class: "wc-q"}, MDLITE.line(single.title)));
        const box = h("textarea", {class: "send-body wc-ta", rows: 3, maxlength: 2000, placeholder: t("board.ask.card.box"), "aria-label": MDLITE.flat(single.title) || t("board.ask.card.question")});
        const go = h("button", {type: "button", class: "act hot live", disabled: "disabled"}, t("board.ask.card.answer"));
        box.addEventListener("input", () => { go.disabled = !box.value.trim(); });
        go.addEventListener("click", () => {
          go.disabled = true; go.textContent = t("board.serve.working");
          ask("/api/answer", {task: row.name, id: found.id, request_id: found.request_id, digest: found.digest, answers: {[single.id]: box.value}}, {act: "answer", key: found.id}).then(() => { decided = {task: row.name, kind: "answer", text: one(box.value, 60), at: Date.now()}; SERVE.done(); },
            (error) => { INTENT.collapse(card, row.name, "answer", found.id); go.textContent = t("board.ask.card.answer"); go.disabled = !box.value.trim(); said.replaceChildren(...SERVE.reasons(shown(error))); });
          INTENT.collapse(card, row.name, "answer", found.id);
        });
        body.push(box);
        acts = [go];
        if (ACTIONS.marked(row.name, "answer", found.id)) { go.disabled = true; go.textContent = t("board.serve.working"); box.disabled = true; }  // as above: the answer is on its way
        if (single.kind === "other") details.push(otherNote(single));
      } else {
        const listed = qs.filter((item) => (item.title || "").trim() && (item.title || "").trim() !== String(found.message || "").trim());  // a question whose title is the message itself is said once
        if (listed.length) body.push(h("ul", {class: "wc-qs"}, listed.map((item) => h("li", null, MDLITE.line(item.title)))));
        acts = [opts.answer || null];
      }
      details.push(h("p", null, t("desk.hint.question")));
    } else {
      return null;
    }
    if (found.agent) details.unshift(h("p", {class: "sub"}, t("board.ask.agent", {agent: found.agent})));
    if (found.tool_call_id) details.push(h("p", {class: "sub"}, t("board.ask.call", {tool: found.tool || "-", id: found.tool_call_id})));
    const beyond = (found.count || 1) - 1 - (Array.isArray(found.rest) ? found.rest.length : 0);  // the next ones have cards of their own: the chip counts only those past them
    const more = beyond > 0 ? h("span", {class: "wc-more", title: t("board.ask.more", {count: beyond})}, "+" + beyond) : null;
    const dtBody = h("div", {class: "wc-dt-b", hidden: ""}, ...details.filter(Boolean));
    const dt = h("button", {type: "button", class: "wc-dt", "aria-expanded": "false"}, h("span", {class: "wc-chev", "aria-hidden": "true"}, "\u203a"), t("board.ask.card.details"));
    dt.addEventListener("click", () => { dtBody.hidden = !dtBody.hidden; dt.setAttribute("aria-expanded", String(!dtBody.hidden)); });
    const icon = h("span", {class: "wc-ico"}); icon.append(lineSvg(WC_ICONS[kind]));
    const card = h("section", {class: "tk-need strong wc", "data-action": found.kind, "data-stage": found.stage || ""},
      h("div", {class: "wc-h"}, icon, h("span", {class: "wc-t"}, title), target ? h("span", {class: "wc-nm", title: target}, target) : null, more, opts.waited || null),
      ...body, acts.some(Boolean) ? h("div", {class: "wc-acts dz-slot"}, ...acts.filter(Boolean)) : null, said, dt, dtBody);
    if (typeof INTENT !== "undefined") {  // a card drawn while its decision is on its way is the one line too
      INTENT.collapse(card, row.name, "confirm", found.id);
      INTENT.collapse(card, row.name, "answer", found.id);
    }
    return card;
  }

  return {panel, stop, withdraw, create, seen, confirm, question, card, fileTray, modelPick, modelOptions, brain, brainPlan, brainName, just, decided: () => decided};
})();
