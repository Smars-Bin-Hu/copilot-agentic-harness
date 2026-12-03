// Talking to the chat of a task from a served page (1.6, B72): the send panel, "steer" and "stop"; the "New task" dialog (B73). Loaded after serve.js; only a page the board server sent has it.
// The text of a message is made by the server (chatsend.py): this file shows it and asks for it to be sent. Every call is a POST of the paired browser.
"use strict";

const CHAT = (function () {
  const head = (title, opts) => SERVE.head(title, opts);  // the parts of a window (serve.js): title, ✕, the line with the task's name
  const ask = (path, body, mark) => (mark ? ACTIONS.call(path, body, mark) : SERVE.post(path, body)).then((data) => data.result);  // `mark`: a call of a button that is worked out behind (actions.js): the store holds it while it runs
  const shown = (error) => (error && error.message) || String(error);

  // The model a message goes with (1.6.101): on every dialog that sends to an agent. A chat that works on a task (`task`): the task's own model (Task settings), else the last one picked for a task in
  // this browser, never Copilot Fusion by default: a task may have much to read, and a cheap model picked for a short first message would read it all again after a switch. A short one-off chat (no
  // `task`): Copilot Fusion by default (`board.one_click_fusion`). A pick for a task is kept on the task (`/api/setting`), so its next messages and Say something use it too.
  const LAST = "harness.model.last";
  const remembered = () => { try { return JSON.parse(localStorage.getItem(LAST) || "null"); } catch (error) { return null; } };
  function remember(choice) { try { localStorage.setItem(LAST, JSON.stringify(choice)); } catch (error) { /* kept for this dialog only */ } }
  // The context sizes a model offers (1.6.109), for every dialog that picks a model: a select that shows only when the model has more than one size, at its default unless `keep` names
  // another. `chosen()`: the size picked, as text, or "" when the model has none to pick. `fill(found, keep)` fills it for a model of the host's list.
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
  const named = (one) => (one && (one.name || one.id)) || "";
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
      else if (item.model) lines.push(t("desk.set.model") + ": " + named(item.model));
      if (wait && item.later.effort) lines.push(item.effort ? t("desk.rw.brain.later", {now: named(item.effort), later: named(item.later.effort)}) : t("desk.rw.brain.later.only", {later: named(item.later.effort)}));
      else if (item.effort) lines.push(t("desk.set.thinking") + ": " + named(item.effort));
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
    const said = h("span", {class: "brain-err", role: "alert", hidden: ""});
    const node = h("div", {class: "brain", "data-level": "0"}, slide, words, said);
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
        keepRun = ACTIONS.call("/api/think", {task: opts.task, step: "set", level}, {act: "setting"}).then((data) => { s.error = ""; s.touched = false; take(data && data.result); }, (error) => {
          s.error = shown(error); s.touched = false; s.level = s.set; said.textContent = s.error; said.hidden = false; paint();  // refused: the slider goes back to the level the task keeps, with the reason
        });
      }, 400);
    }
    function set(n) {
      if (s.off) return;
      const next = Math.max(0, Math.min(s.max, n));
      if (next === Math.min(s.level, s.max)) return;
      s.level = next; s.touched = true; s.error = ""; said.hidden = true;
      paint();
      if (opts.changed) opts.changed(next);
      if (opts.save && opts.task) keep();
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
    const loaded = opts.read === false ? Promise.resolve(null) : read().catch(() => null);
    return {
      node, loaded, read,
      level: () => Math.min(s.level, s.max),
      changed: () => s.touched && Math.min(s.level, s.max) !== s.set,
      mode: () => (s.read && s.read.mode) || "",
      kind(kind) { if (kind === s.kind) return; s.kind = kind; read().catch(() => null); },  // New task: the levels of another kind (Q&A starts lighter)
      enable(on) { s.off = !on; slide.tabIndex = on ? 0 : -1; paint(); },  // Don't wake the agent: nothing is sent, the slider is grey and says so (B13)
      settled: () => keepRun,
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
          if (opts.act) return {think: now.slider.level()};  // checked with the approval: a refusal approves nothing and keeps nothing
          return ACTIONS.call("/api/think", {task, step: "set", level: now.slider.level()}, {act: "setting"}).then(() => ({}));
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
      sum.textContent = found ? [found.name, level.value ? thinkingLabel(level.value, found) : t("board.new.thinking.default"), roomText].filter(Boolean).join(" \u00b7 ") : t("board.new.model.chat");
    };
    const loaded = SERVE.post("/api/skill", {step: "options", ...(task ? {task} : {})}).then((data) => {
      const found = data.result;
      state.models = found.models || [];
      state.current = found.task || {};
      const pick = (task ? (state.current.id ? state.current : remembered()) : found.small) || {};
      model.replaceChildren(h("option", {value: ""}, t("board.new.model.chat")), ...state.models.map((item) => h("option", {value: item.id}, item.name)));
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
        return h("span", {class: "rp-file", title: item.name}, item.url ? h("img", {src: item.url, alt: ""}) : fileIcon(["M4 2h5l3 3v9H4zM9 2v3h3"]), h("span", {class: "rp-file-n"}, item.name), h("span", {class: "sub"}, sizeOf(item.size)), off);
      }));
      changed();
    }
    function drop(item) {
      if (item.url) URL.revokeObjectURL(item.url);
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
      reading: () => files.some((item) => !item.data),
      list: () => files.map((item) => ({name: item.name, type: item.type, data: item.data})),
      clear() { for (const item of files) if (item.url) URL.revokeObjectURL(item.url); files = []; paint(); },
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


  // "Stop": cancel the turn that runs. What the agent already wrote stays; the chat is idle at once. A small window (forms d29-d30 asks for no window and an Undo; that Undo can only
  // tell the agent to go on, a new turn: kept as a window until the person decides, RESULT open question 1). Its focus is on Cancel.
  function stop(row) {
    const go = h("button", {type: "button", class: "act primary fm-danger"}, t("desk.stop.go"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const top = head(t("ui.form.stop.title"), {sub: shownName(row), subTip: row.name, x: false});
    const works = (now) => now.state === "working" || Boolean(now.chat && now.chat.state === "busy");  // 1.9.2 (U17): the window ends with the turn: it was made from the row at the click and the row changed since
    const view = SERVE.dialog([top.node, h("p", {class: "fm-note"}, t("desk.stop.hint")), SERVE.foot(said, [no, go])], false, {cls: "fm small", focus: no, guard: {task: row.name, why: (now) => (works(now) ? "" : t("board.dialog.moved.stop"))}});
    no.addEventListener("click", view.close);
    go.addEventListener("click", () => {
      const back = SERVE.waiting(go, t("ui.form.stopping"));
      ask("/api/stop", {task: row.name}, {act: "stop"}).then(() => { view.close(); SERVE.done(); }, (error) => { back(); said.replaceChildren(...SERVE.reasons(shown(error))); });
    });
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

  const KINDS = ["qa", "rca", "design", "dev", "test", "kb", "other"];  // the kinds of a task, in the engine's order (core/tasks.py KINDS; a test pins both): the Kind chips are built from this at once, the options answer never rebuilds them (F4)
  // The name a task gets from the first words of what to do (forms d2), until the person types one: four words of plain letters and digits, joined by dashes. Words in other scripts give none.
  function autoName(text) {
    return String(text || "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).slice(0, 4).join("-").slice(0, 80);
  }
  // A refusal of Create that is about one field (the host refused the model, the thinking or the window; the name is taken; the text; a ticket): the field it belongs under (F34, forms d10-d12).
  function fieldOf(message, sent) {
    const text = String(message || "").trim();
    for (const key of ["model", "thinking", "context"]) if (text === t("create.refused." + key)) return key;
    if (sent && text === t("create.refused.exists", {name: sent.name})) return "name";
    if (["text.empty", "text.bad"].some((key) => text === t("create.refused." + key)) || text.startsWith(t("create.refused.text.long", {limit: ""}).split(" (")[0])) return "text";
    if (["links.form", "links.long", "links.many", "links.type"].some((key) => text.startsWith(t("create.refused." + key, {ref: "", limit: "", why: ""}).split(":")[0]))) return "links";
    return "";
  }
  // "New task" (forms d1-d22, F34): one column. The name (from the first words until typed), the big box, a paperclip and the kind as chips; the Model / Thinking effort / Context window
  // fields (hidden while "Harness cost optimization" is on: the brain slider is there instead, round 3); More holds Fork, Knowledge base, Tickets, Reply language and Ask me first,
  // with a count of what is set; the first message is behind the eye. Every sentence of help is a hover card. Create is the one button; Cancel is the ✕ and Esc.
  function create(preset) {  // preset: `true` for the sample of the lesson, or {name, kind, domains, text, skill, note, thinking, back} for a skill; `back` opens the place the person came from; `text` is then only the words for the skill
    const state = {skill: "", lang: "en", busy: false, ready: false, pending: false, seq: 0, closed: false, touched: {model: false, thinking: false}, tries: 0, retry: null, timer: null, models: [], options: null, domainList: null, domains: new Set(), linkTypes: [], named: false, problem: "", blocked: ""};
    const errLine = () => h("p", {class: "fm-ferr", hidden: ""});
    const field = (label, control, err, extra) => h("label", {class: "fm-field" + (extra ? " " + extra.cls : "")}, h("span", {class: "fm-label", title: extra && extra.tip ? extra.tip : null}, label), control, err || null);
    const name = h("input", {type: "text", class: "send-body fm-in", maxlength: 80, autocomplete: "off", spellcheck: "false", placeholder: t("board.new.name"), "aria-label": t("board.new.name"), title: t("ui.form.new.name.tip") + "\n" + t("board.new.name.ph")});
    const nameErr = errLine();
    const kind = {value: "dev"};
    const kindChips = KINDS.map((item) => {
      const chip = h("button", {type: "button", class: "chip fm-kind", "data-kind": item, "aria-pressed": "false", title: t("task.kind." + item)}, t("ui.form.kind." + item));
      chip.addEventListener("click", () => { kind.value = item; paintKinds(); slider.kind(item); refresh(); });
      return chip;
    });
    const paintKinds = () => kindChips.forEach((chip) => { const on = chip.dataset.kind === kind.value; chip.classList.toggle("on", on); chip.setAttribute("aria-pressed", on ? "true" : "false"); });
    paintKinds();
    const loading = () => h("option", {value: ""}, t("board.serve.working"));  // until the options answer: one entry, never an empty select
    const source = h("select", {class: "send-body", "aria-label": t("board.new.source")}, loading());
    const links = h("input", {type: "text", class: "send-body fm-in new-links", maxlength: 400, autocomplete: "off", spellcheck: "false", placeholder: t("board.new.links.ph"), "aria-label": t("board.new.links")});  // tickets to link (1.7.20): `ado:300100`, several split by space or comma
    const linksErr = errLine();
    const linkKinds = h("div", {class: "chips new-link-types"});
    // Tickets named, a short text, Kind Dev: a small errand is lighter as Q&A (1.7.26): an amber line under the Q&A chip, the sentence in its hover card. Kind is not changed for the person.
    const qaChip = kindChips[0];
    const small = () => {
      const on = kind.value === "dev" && links.value.trim().length > 0 && text.value.trim().length < 140;
      qaChip.classList.toggle("tip-on", on);
      qaChip.title = on ? t("task.kind.qa") + "\n" + t("board.new.small") : t("task.kind.qa");
    };
    // 1.9.2 (U4): the hint is not on the box (a card on its hover or focus covered the kind chips while typing): a label line over it with a small "?" that shows the hint on its own hover or focus.
    const text = h("textarea", {rows: 6, class: "send-body fm-in fm-big", placeholder: t("ui.form.new.text.ph"), maxlength: 10000, "aria-label": t("board.new.text")});
    const textHelp = h("span", {class: "fm-help", tabindex: "0", role: "img", "aria-label": t("ui.form.new.text.tip"), title: t("ui.form.new.text.tip")}, "?");
    const textErr = errLine();
    const said = h("div", {class: "bad"});
    const files = fileTray(text, said, () => sync());
    files.attach.classList.add("fm-clip");
    const model = h("select", {class: "send-body"}, loading());
    const thinking = h("select", {class: "send-body"});
    const room = h("select", {class: "send-body", title: t("desk.set.context.tip")});
    const roomHolder = h("span", {hidden: ""});  // sizePick hides this when the model has one size: the field itself stays (dimmed), three fields in a row
    const sizes = sizePick(room, roomHolder);
    const errs = {model: errLine(), thinking: errLine(), context: errLine(), name: nameErr, text: textErr, links: linksErr};
    const preview = h("pre", {class: "send-preview fm-pre"}, spinner());  // 1.8.5: turns until the server has made the message
    const grill = h("input", {type: "checkbox"});  // Ask me first: the opening of the task, not a thing of its own
    grill.addEventListener("change", () => { paintMore(); refresh(); });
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
      field(t("ui.form.new.fork"), source, null, {tip: t("board.new.source.hint")}),
      h("div", {class: "fm-field"}, h("span", {class: "fm-label", title: t("board.new.kb.hint")}, t("board.new.kb")), kbBox),
      h("div", {class: "fm-field"}, h("span", {class: "fm-label", title: t("board.new.links.hint")}, t("board.new.links")), links, linkKinds, linksErr),
      h("div", {class: "fm-field"}, h("span", {class: "fm-label"}, t("board.new.lang")), h("div", {class: "chips"}, langChips)),
      h("label", {class: "fm-check", title: t("board.new.grill")}, grill, h("span", null, t("ui.form.new.grill"))));
    const openMore = (on) => { more.hidden = !on; moreBtn.setAttribute("aria-expanded", String(on)); };
    moreBtn.addEventListener("click", () => openMore(more.hidden));
    function paintMore() {
      const n = [source.value, state.domains.size, links.value.trim(), state.lang !== "en", grill.checked].filter(Boolean).length;
      moreCount.textContent = n ? String(n) : "";
    }
    // The first message, behind the eye (forms d16): the window grows and shows it beside the fields.
    const eye = h("button", {type: "button", class: "ibtn line fm-eye", "aria-pressed": "false", "aria-label": t("ui.form.new.preview"), title: t("ui.form.new.preview")}, uiIcon("eye", 16));
    const side = h("div", {class: "fm-side", hidden: ""}, h("span", {class: "fm-label", title: t("board.new.first.hint")}, t("board.new.first")), preview);
    eye.addEventListener("click", () => { const on = side.hidden; side.hidden = !on; eye.setAttribute("aria-pressed", String(on)); view.box.classList.toggle("fm-prev-on", on); });
    const filledMark = h("span", {class: "fm-mark", hidden: "", tabindex: "0", role: "img"}, uiIcon("agent", 15));
    const top = head(t("board.new.title"), {tip: t("board.new.fixed"), mark: filledMark});
    const modelRow = h("div", {class: "fm-grid3", hidden: ""},  // shown once the read says "Harness cost optimization" is off (or the board has no brain back end); on: the brain slider takes its place
      field(t("board.new.model"), model, errs.model, {cls: "new-model", tip: t("ui.form.model.tip")}), field(t("ui.form.thinking"), thinking, errs.thinking, {tip: t("ui.form.thinking.tip")}), field(t("board.new.context"), room, errs.context, {tip: t("desk.set.context.tip")}));
    // The brain slider (Harness cost optimization on): read for the kind, before the task exists (API §2); its level goes with Create as `think` (API §4) and the three fields are not sent.
    const slider = brain({kind: kind.value, think: preset && preset !== true && typeof preset.think === "number" ? {level: preset.think} : null});
    const brainRow = h("div", {class: "fm-field fm-brainrow", hidden: ""}, h("span", {class: "fm-label", title: t("ui.brain.tip")}, t("ui.brain.label")), slider.node);
    if (preset && preset !== true && typeof preset.think === "number") slider.read();  // Retry: the level the person had set, read again with it
    const harness = () => slider.mode() === "harness";
    slider.loaded.then(() => { brainRow.hidden = !harness(); modelRow.hidden = harness(); });
    const back = preset && preset.back ? h("button", {type: "button", class: "act"}, t("dock.back")) : null;
    const view = SERVE.dialog([top.node, blocked,
      h("div", {class: "fm-nt"},
        h("div", {class: "fm-ntf"},
          h("div", {class: "fm-field"}, name, nameErr),
          h("div", {class: "fm-field"}, h("div", {class: "fm-hl"}, h("span", {class: "fm-label"}, t("board.new.text")), textHelp), text, textErr),
          h("div", {class: "fm-line"}, files.attach, files.picker, files.tray, h("span", {class: "fm-grow"}), h("div", {class: "chips fm-kinds", role: "group", "aria-label": t("board.new.kind")}, kindChips)),
          modelRow, brainRow, moreBtn, more),
        side),
      SERVE.foot(said, [problem, back, go], eye)], false, {cls: "fm big new-wide", focus: preset && preset !== true && preset.text ? name : text});
    files.zone(view.box);
    const body = (step) => ({step, name: name.value.trim(), kind: kind.value, source: source.value, text: grill.checked ? text.value.trimEnd() + "\n\nFirst use the skill generic-grill-me: ask me what is unclear." : text.value,
      ...(harness() ? {think: slider.level()} : {model: model.value, thinking: thinking.value, context: sizes.chosen()}), lang: state.lang, domains: Array.from(state.domains), links: links.value, skill: state.skill});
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
      const none = chip(t("board.new.kb.none"), !state.domains.size, () => { state.domains.clear(); drawKb(); paintMore(); refresh(); });
      const ticks = list.map((item) => chip(item, state.domains.has(item), () => { state.domains.has(item) ? state.domains.delete(item) : state.domains.add(item); drawKb(); paintMore(); refresh(); }));
      kbBox.replaceChildren(h("div", {class: "chips kb-list"}, none, ...ticks));
    }
    // Create waits only for what the fields say now (F3): a name, a kind, words (or a skill). The server's preview adds its own reason (a name that exists, a host not linked) once its answer for these fields is in; the server checks everything again on Create.
    const local = () => Boolean(name.value.trim() && kind.value && (text.value.trim() || state.skill));
    const missing = () => [!name.value.trim() ? t("ui.form.new.miss.name") : "", !(text.value.trim() || state.skill) ? t("ui.form.new.miss.text") : ""].filter(Boolean);
    const sync = () => { go.disabled = state.busy || files.reading() || !state.options || !local() || (!state.pending && !state.ready); whyDim(); };
    const whyDim = () => { const lack = missing(); go.title = go.disabled && !state.busy ? [lack.length ? t("ui.form.new.missing", {what: lack.join(", ")}) : "", state.blocked, state.problem].filter(Boolean).join("\n") : ""; };  // the dim Create says in its hover card what is missing
    const showErr = (key, message) => { const node = errs[key]; if (!node) return false; node.textContent = message; node.hidden = !message; node.closest(".fm-field") && node.closest(".fm-field").classList.toggle("bad", Boolean(message)); if (message && key === "links") openMore(true); return true; };
    const clearErrs = () => { for (const key of Object.keys(errs)) showErr(key, ""); };
    name.addEventListener("blur", () => showErr("name", name.value.trim() ? "" : t("ui.form.new.need.name")));
    text.addEventListener("blur", () => showErr("text", text.value.trim() || state.skill ? "" : t("ui.form.new.need.text")));
    function levels() {
      const found = state.models.find((item) => item.id === model.value);
      const list = (found && found.thinking && found.thinking.levels) || [];
      thinking.replaceChildren(h("option", {value: ""}, t("board.new.thinking.default")), ...list.map((level) => h("option", {value: level}, thinkingLabel(level, found))));
      thinking.disabled = !list.length;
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
      paintMore();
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
    const close = () => { clearTimeout(state.timer); clearTimeout(state.retry); state.closed = true; state.seq++; waiting = null; view.close(); };
    top.x.addEventListener("click", close);
    if (back) back.addEventListener("click", () => { close(); preset.back(); });
    name.addEventListener("input", () => { state.named = Boolean(name.value.trim()); showErr("name", ""); refresh(); });
    text.addEventListener("input", () => {
      if (!state.named) name.value = autoName(text.value);  // the name follows the first words until the person types one
      showErr("text", "");
      refresh();
    });
    links.addEventListener("input", () => { showErr("links", ""); refresh(); });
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
      if (typeof STORE !== "undefined" && STORE.on() && typeof ACTIONS !== "undefined") { place(); return; }
      clearErrs();
      state.busy = true; const backWords = SERVE.waiting(go, t("board.new.working")); sync(); said.replaceChildren();
      const sent = body("act");
      ask("/api/create", {...sent, attachments: files.list()}).then((found) => {
        clearTimeout(state.timer);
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
      const form = {name: name.value.trim(), kind: kind.value, domains: Array.from(state.domains), text: text.value, skill: state.skill, thinking: thinking.value, source: source.value, links: links.value, lang: state.lang, grill: grill.checked, model: model.value, context: sizes.chosen(), ...(harness() ? {think: slider.level()} : {})};
      const at = new Date().toISOString();
      close();
      ACTIONS.run({path: "/api/create", body: sent, pending: {name: form.name, kind: form.kind, act: "create", since: at, form}}).then(() => SERVE.done(), () => { /* the row says it */ });
    }
    // The options answer fills source, model, thinking, the knowledge base and the link types. It never resets what the person has already picked (kind, source, model, thinking), and it can come again (F4).
    function fill(found) {
      const first = !state.options;
      state.options = found; state.models = found.models || [];
      const had = {source: source.value, model: model.value, thinking: thinking.value};
      source.replaceChildren(h("option", {value: ""}, t("board.new.source.none")), ...found.sources.map((item) => h("option", {value: item.name}, item.name + (item.kind ? " · " + t("task.kind." + item.kind) : "") + (item.status === "closed" ? " · " + t("board.filter.closed") : ""))));
      if (had.source && [...source.options].some((option) => option.value === had.source)) source.value = had.source;
      model.replaceChildren(h("option", {value: ""}, t("board.new.model.chat")), ...state.models.map((item) => h("option", {value: item.id}, item.name)));
      const last = remembered();  // a task's chat starts on the model last picked for a task, not on Copilot Fusion (1.6.101)
      if (state.touched.model && [...model.options].some((option) => option.value === had.model)) model.value = had.model;
      else if (!state.touched.model && last && state.models.some((item) => item.id === last.id)) model.value = last.id;
      const mine = state.touched.model && model.value === had.model;  // the person's own model: its thinking and room stay theirs too
      levels();
      if (state.touched.thinking && mine && [...thinking.options].some((option) => option.value === had.thinking)) thinking.value = had.thinking;
      else if (!state.touched.model && last && model.value === last.id && [...thinking.options].some((option) => option.value === last.thinking)) thinking.value = last.thinking;
      if (first || !state.touched.model) rooms(last && model.value === last.id ? last.context : "");
      if (first) {
        state.domainList = Array.isArray(found.domains) ? found.domains : [];
        state.linkTypes = Array.isArray(found.link_types) ? found.link_types : [];
        if (state.linkTypes.length) links.placeholder = state.linkTypes.slice(0, 2).map((one) => one.type + ":" + (one.example || "id")).join(" ");  // a sample of a type that is really there (F1 L6)
        for (const one of state.linkTypes) {  // a click puts the type in, ready for the number
          const chip = h("button", {type: "button", class: "chip", title: (one.label || one.type) + " · " + one.toolpack}, one.type + ":");
          chip.addEventListener("click", () => { links.value = (links.value.trim() ? links.value.trim() + " " : "") + one.type + ":"; links.focus(); refresh(); });
          linkKinds.append(chip);
        }
        drawKb();
        const filled = preset === true ? (found.sample && found.sample.name ? {...found.sample, note: t("board.new.sample")} : null) : preset;
        if (filled) {
          if (filled.name) { name.value = filled.name; state.named = true; }
          if (filled.kind && KINDS.includes(filled.kind)) { kind.value = filled.kind; paintKinds(); slider.kind(filled.kind); }
          for (const domain of filled.domains || []) {  // a domain that has no folder yet is offered here too: a `kb` task may learn it
            const same = state.domainList.find((item) => item.toLowerCase() === domain.toLowerCase());
            if (!same) state.domainList.push(domain);
            state.domains.add(same || domain);
          }
          drawKb();
          text.value = filled.text || "";
          if (filled.source && [...source.options].some((option) => option.value === filled.source)) source.value = filled.source;  // 1.9.x: a form opened again by Retry
          if (filled.links) links.value = filled.links;
          if (filled.lang) pickLang(filled.lang);
          if (filled.grill) grill.checked = true;
          state.skill = filled.skill || "";  // the server makes "Use the skill", or the /<skill> it sends once the task is open (1.8.2)
          if (filled.model && [...model.options].some((option) => option.value === filled.model)) { model.value = filled.model; state.touched.model = true; levels(); rooms(filled.context || ""); }  // a form opened again by Retry keeps the person's model
          if (filled.thinking && [...thinking.options].some((option) => option.value === filled.thinking)) thinking.value = filled.thinking;  // a skill that needs it sets the thinking; the model stays the person's
          if (filled.note) { filledMark.hidden = false; filledMark.title = filled.note; filledMark.setAttribute("aria-label", filled.note); }  // super agent, a skill, the sample: a mark beside the title, its words on hover
          if (filled.failed) { const key = fieldOf(filled.failed, {name: filled.name}); if (key) showErr(key, filled.failed); said.replaceChildren(h("p", {role: "alert"}, key ? t("ui.form.new.notmade") : t("waits.pending.failed.form", {error: filled.failed}))); }  // 1.9.x: Retry of a row that was not created: why, under its field when it is about one
          if ([filled.source, (filled.domains || []).length, filled.links, filled.lang && filled.lang !== "en", filled.grill].some(Boolean)) openMore(true);
        }
      }
      state.offline = !found.ready;
      if (!found.ready) { blocked.replaceChildren(h("span", null, t("board.new.off")), h("span", {class: "fm-info", tabindex: "0", role: "img", "aria-label": t("board.vs.why." + (found.why || "starting")), title: t("board.vs.why." + (found.why || "starting"))}, uiIcon("info", 15))); blocked.hidden = false; }
      else if (!first) { blocked.hidden = true; blocked.replaceChildren(); }
      paintMore();
      refresh();
      // The host has just linked and lists no model yet: ask again every 2 s, 20 times at most, and fill without touching what the person changed.
      if (!state.closed && (!found.ready || !state.models.length) && state.tries < 20) state.retry = setTimeout(again, 2000);
    }
    function again() {
      if (state.closed) return;
      state.tries++;
      ask("/api/create", {step: "options"}).then((found) => { if (!state.closed) fill(found); }, () => { if (!state.closed && state.tries < 20) state.retry = setTimeout(again, 2000); });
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
      found.title || found.intention ? h("p", {class: "fm-note", title: found.title && found.intention ? found.title : null}, found.intention || found.title) : null,
      result ? h("pre", {class: "send-preview wc-out fm-pre" + (found.failed ? " is-fail" : "")}, (found.result_cut ? t("board.ask.result.cut") + "\n" : "") + (found.result || t("board.ask.result.none"))) : null,
      h("pre", {class: "send-preview fm-pre", title: facts}, found.command || "-"),
      h("p", {class: "fm-quiet", title: facts}, found.count > 1 ? t("board.ask.more", {count: found.count - 1}) : t("board.ask.call", {tool: found.tool || "-", id: found.tool_call_id})),
      SERVE.foot(said, [no, deny, allow])], false, {cls: "fm mid", focus: no, guard: {task: row.name, why: (now) => (now.ask && now.ask.kind === "confirm" && now.ask.id === found.id ? "" : t("board.dialog.moved.approve"))}});  // Enter does not allow anything by accident  // 1.9.2 (U17): the call is gone or decided elsewhere: the window says so
    const labels = [allow.textContent, deny.textContent];
    const decide = (decision) => {
      allow.disabled = deny.disabled = true;
      (decision === "allow" ? allow : deny).textContent = t("board.serve.working");  // the press is drawn now; the window closes when the server says it is done
      ask("/api/confirm", {task: row.name, id: found.id, tool_call_id: found.tool_call_id, digest: found.digest, decision}, {act: "confirm", key: found.id}).then(() => { decided = {task: row.name, kind: decision, at: Date.now()}; view.close(); SERVE.done(); },
        (error) => { allow.disabled = deny.disabled = false; allow.textContent = labels[0]; deny.textContent = labels[1]; said.replaceChildren(...SERVE.reasons(shown(error))); });
    };
    allow.addEventListener("click", () => decide("allow"));
    deny.addEventListener("click", () => decide("deny"));
    no.addEventListener("click", view.close);
  }

  // The answers as words for a receipt: the option the person chose (its label), or what was typed, "; " between the questions.
  function answerText(found, answers) {
    const label = (item, id) => ((item.options || []).find((option) => option.id === id) || {}).label || (id === true ? t("board.ask.yes") : id === false ? t("board.ask.no") : String(id));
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
          return h("label", {class: "ask-option"}, box, " " + option.label);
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
          return h("label", {class: "ask-option"}, box, " " + option.label);
        }), freeBox(item));
      }
      const number = item.kind === "number" || item.kind === "integer";
      const input = number ? h("input", {type: "number", class: "send-body", step: item.kind === "integer" ? "1" : "any"}) : h("textarea", {rows: 3, class: "send-body", maxlength: 2000});
      input.addEventListener("input", () => { values[item.id] = number ? (input.value === "" ? undefined : Number(input.value)) : input.value; ready(); });
      return input;
    };
    // (forms d37-d40) each question is a legend over its control; a required one has no star: Send answer stays dim, its hover says which one is missing.
    const fields = found.questions.map((item) => h("fieldset", {class: "ask-field fm-q"}, h("legend", {title: item.message && item.message !== item.title ? item.message : null}, item.title),
      item.message && item.message !== item.title ? h("div", {class: "sub ask-text"}, item.message) : null, control(item), item.kind === "other" ? otherNote(item) : null));
    const words = found.text || found.message;  // all the agent said, with its line breaks (1.6.102); `message` is the one line of a card
    const top = head(t("ui.form.answer.title"), {sub: shownName(row), subTip: row.name, x: false});
    const view = SERVE.dialog([top.node, words ? h("div", {class: "ask-text ask-lead fm-said"}, words) : null, ...fields,
      found.count > 1 ? h("p", {class: "fm-quiet"}, t("board.ask.more", {count: found.count - 1})) : null, SERVE.foot(said, [no, send])], false, {cls: "fm mid", guard: {task: row.name, why: (now) => (now.ask && now.ask.kind === "question" && now.ask.id === found.id ? "" : t("board.dialog.moved.answer"))}});  // 1.9.2 (U17): the question is gone: the window says so and its button stays off
    const plainReady = ready;
    ready = () => { plainReady(); if (view.box.dataset.moved) send.disabled = true; const lack = found.questions.filter((item) => item.required && !(typed[item.id] || "").trim() && (values[item.id] === undefined || values[item.id] === "" || (Array.isArray(values[item.id]) && !values[item.id].length))); send.title = lack.length ? t("ui.form.answer.missing", {what: lack.map((item) => item.title).join(", ")}) : ""; };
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
      ask("/api/confirm", {task: row.name, id: found.id, tool_call_id: found.tool_call_id, digest: found.digest, decision}, {act: "confirm", key: found.id}).then(() => { decided = {task: row.name, kind: decision, at: Date.now()}; SERVE.done(); },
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
      details.push(h("p", null, t(result ? "board.ask.result.hint" : "board.ask.confirm.hint")), found.title ? h("p", null, found.title) : null, found.intention ? h("p", null, found.intention) : null,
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
      if (words) body.push(h("div", {class: "wc-q"}, words));
      if (single) {
        if (single.title && single.title !== words) body.push(h("div", {class: "wc-q"}, single.title));
        const box = h("textarea", {class: "send-body wc-ta", rows: 3, maxlength: 2000, placeholder: t("board.ask.card.box"), "aria-label": single.title || t("board.ask.card.question")});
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
        if (listed.length) body.push(h("ul", {class: "wc-qs"}, listed.map((item) => h("li", null, item.title))));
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
      ...body, acts.some(Boolean) ? h("div", {class: "wc-acts"}, ...acts.filter(Boolean)) : null, said, dt, dtBody);
    if (typeof INTENT !== "undefined") {  // a card drawn while its decision is on its way is the one line too
      INTENT.collapse(card, row.name, "confirm", found.id);
      INTENT.collapse(card, row.name, "answer", found.id);
    }
    return card;
  }

  return {panel, stop, withdraw, create, seen, confirm, question, card, fileTray, modelPick, brain, brainName, decided: () => decided};
})();
