// Talking to the chat of a task from a served page (1.6, B72): the send panel, "steer" and "stop"; the "New task" dialog (B73). Loaded after serve.js; only a page the board server sent has it.
// The text of a message is made by the server (chatsend.py): this file shows it and asks for it to be sent. Every call is a POST of the paired browser.
"use strict";

const CHAT = (function () {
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

  function modelPick(task) {
    const state = {models: [], current: {}, ready: false};
    const model = h("select", {class: "send-body", "aria-label": t("board.new.model")});
    const level = h("select", {class: "send-body", "aria-label": t("board.new.thinking")});
    const room = h("select", {class: "send-body", "aria-label": t("board.new.context"), title: t("desk.set.context.tip")});
    const sizes = sizePick(room, room);
    const node = h("div", {class: "model-pick"}, h("span", {class: "sub"}, t("desk.model.runs")), model, level, room);
    const of = (id) => state.models.find((item) => item.id === id);
    const levels = (keep) => {
      const found = of(model.value);
      const list = (found && found.thinking && found.thinking.levels) || [];
      level.replaceChildren(h("option", {value: ""}, t("board.new.thinking.default")), ...list.map((one) => h("option", {value: one}, thinkingLabel(one, found))));
      level.value = list.includes(keep) ? keep : "";
      level.disabled = !list.length;
    };
    const loaded = SERVE.post("/api/skill", {step: "options", ...(task ? {task} : {})}).then((data) => {
      const found = data.result;
      state.models = found.models || [];
      state.current = found.task || {};
      const pick = (task ? (state.current.id ? state.current : remembered()) : found.small) || {};
      model.replaceChildren(h("option", {value: ""}, t("board.new.model.chat")), ...state.models.map((item) => h("option", {value: item.id}, item.name)));
      model.value = state.models.some((item) => item.id === pick.id) ? pick.id : "";
      levels(pick.thinking || "");
      sizes.fill(of(model.value), pick.context);
      state.ready = true;
    }, () => { node.hidden = true; });  // no list (VS Code away): the message goes as it did before
    const picked = () => { if (task) remember({id: model.value, thinking: level.value, context: sizes.chosen()}); };
    model.addEventListener("change", () => { levels(""); sizes.fill(of(model.value), ""); picked(); });
    level.addEventListener("change", picked);
    room.addEventListener("change", picked);
    return {
      node,
      // Before the message goes: a task keeps the pick when it changed; a one-off chat names it in its own request (the fields to add to it).
      apply() {
        return loaded.then(() => {
          if (!state.ready) return {};
          const context = sizes.chosen();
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
  function panel(row, action) {
    const state = {lang: "", note: "", text: "", blocked: "", busy: false, timer: null};  // lang: empty until the person picks one; the chips show what the chat replies in
    const preview = h("pre", {class: "send-preview"}, spinner());  // 1.8.5: turns until the server has made the message
    const blocked = h("div", {class: "bad"});
    const said = h("div", {class: "bad"});
    const note = h("textarea", {rows: 2, class: "send-body", placeholder: t("desk.send.note.ph"), maxlength: 2000});
    const chips = ["en", "zh"].map((lang) => {
      const chip = h("button", {type: "button", class: "chip" + (lang === "en" ? " on" : ""), "aria-pressed": lang === "en" ? "true" : "false"}, t("desk.send.lang." + lang));
      chip.addEventListener("click", () => { state.lang = lang; paintChips(lang); refresh(); });
      return chip;
    });
    const paintChips = (lang) => chips.forEach((item, at) => { const on = ["en", "zh"][at] === lang; item.classList.toggle("on", on); item.setAttribute("aria-pressed", on ? "true" : "false"); });
    const send = h("button", {type: "button", class: "act hot"}, t("desk.send.go"));
    const pick = modelPick(row.name);
    const save = h("button", {type: "button", class: "act", title: t("desk.send.draft.tip")}, t("desk.send.draft"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const copy = copyButton(() => state.text);
    const drafts = h("p", {class: "sub"});
    const view = SERVE.dialog([h("h2", null, actionTitle(action) + " · " + row.name),
      h("p", {class: "sub"}, t("desk.send.hint")),
      h("div", {class: "sub label"}, t("desk.send.preview")), preview, drafts,
      h("div", {class: "send-lang"}, h("span", {class: "sub"}, t("desk.send.lang")), chips), pick.node,
      h("div", null, h("div", {class: "sub label"}, t("desk.send.note")), note),
      blocked, h("div", {class: "row send-actions"}, send, save, copy, no), said]);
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
          drafts.textContent = found.drafts ? t("desk.send.drafts", {count: found.drafts}) : "";
          blocked.replaceChildren(...(state.blocked ? [h("p", null, state.blocked), h("p", {class: "sub"}, t("desk.send.copy.hint"))] : []));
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
    no.addEventListener("click", close);
    save.addEventListener("click", () => {
      state.busy = true; sync();
      ask("/api/draft", {task: row.name, text: state.note}, {act: "draft"}).then(() => { note.value = ""; state.note = ""; state.busy = false; refresh(); sync(); },
        (error) => { state.busy = false; said.replaceChildren(...SERVE.reasons(shown(error))); sync(); });
    });
    send.addEventListener("click", () => {
      state.busy = true; send.textContent = t("board.serve.working"); sync();
      pick.apply().then(() => ask("/api/send", {task: row.name, kind: "go", lang: state.lang, note: state.note, body: "", step: "act"}, {act: "go"})).then(() => { close(); SERVE.done(); }, (error) => {
        state.busy = false; send.textContent = t("desk.send.go"); sync();
        if (error.data && error.data.fallback) state.text = error.data.fallback;  // the text that was refused stays in the copy button
        said.replaceChildren(...SERVE.reasons(shown(error)), h("p", {class: "sub"}, t("desk.send.copy.hint")));
      });
    });
    sync();
    refresh();
    send.focus();
  }


  // "Stop": cancel the turn that runs. What the agent already wrote stays; the chat is idle at once.
  function stop(row) {
    const go = h("button", {type: "button", class: "act hot"}, t("desk.stop.go"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const view = SERVE.dialog([h("h2", null, t("board.action.stop") + " · " + row.name), h("p", null, t("desk.stop.hint")), h("div", {class: "row"}, go, no), said]);
    no.addEventListener("click", view.close);
    go.addEventListener("click", () => {
      go.disabled = true; go.textContent = t("board.serve.working");
      ask("/api/stop", {task: row.name}, {act: "stop"}).then(() => { view.close(); SERVE.done(); }, (error) => { go.disabled = false; go.textContent = t("desk.stop.go"); said.replaceChildren(...SERVE.reasons(shown(error))); });
    });
  }

  // "Withdraw": the last message of the person leaves the chat with all that answered it, and its words come back to the reply box. It cannot be undone, so it asks first.
  function withdraw(row, done) {
    const go = h("button", {type: "button", class: "act hot"}, t("desk.undo.go"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const view = SERVE.dialog([h("h2", null, t("desk.undo.title") + " · " + row.name), h("p", null, t("desk.undo.hint")), h("div", {class: "row"}, go, no), said]);
    no.addEventListener("click", view.close);
    go.addEventListener("click", () => {
      go.disabled = true;
      ask("/api/undo", {task: row.name}).then((found) => { view.close(); done(found); SERVE.done(); }, (error) => { go.disabled = false; said.replaceChildren(...SERVE.reasons(shown(error))); });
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

  const KINDS = ["qa", "rca", "design", "dev", "test", "kb", "other"];  // the kinds of a task, in the engine's order (core/tasks.py KINDS; a test pins both): the Kind select is built from this at once, the options answer never rebuilds it (F4)
  function create(preset) {  // preset: `true` for the sample of the lesson, or {name, kind, domains, text, skill, note, thinking, back} for a skill; `back` opens the place the person came from; `text` is then only the words for the skill
    const state = {skill: "", lang: "en", busy: false, ready: false, pending: false, seq: 0, closed: false, touched: {model: false, thinking: false}, tries: 0, retry: null, timer: null, models: [], options: null, domainList: null, domains: new Set(), linkTypes: []};
    const field = (label, control, extra) => h("label", {class: "new-field" + (extra ? " " + extra : "")}, h("span", {class: "sub label"}, label), control);
    const name = h("input", {type: "text", class: "send-body", maxlength: 80, autocomplete: "off", spellcheck: "false", placeholder: t("board.new.name.ph")});
    const kind = h("select", {class: "send-body"}, ...KINDS.map((item) => h("option", {value: item, selected: item === "dev" ? "" : null}, t("task.kind." + item))));
    const loading = () => h("option", {value: ""}, t("board.serve.working"));  // until the options answer: one entry, never an empty select
    const source = h("select", {class: "send-body"}, loading());
    const links = h("input", {type: "text", class: "send-body new-links", maxlength: 400, autocomplete: "off", spellcheck: "false", placeholder: t("board.new.links.ph")});  // tickets to link (1.7.20): `ado:300100`, several split by space or comma
    const linkKinds = h("div", {class: "chips new-link-types"});
    const smallNote = h("p", {class: "sub new-small", hidden: "", role: "note"}, t("board.new.small"));  // tickets named, a short text, Kind Dev: a small errand is lighter as Q&A (1.7.26). Kind is not changed for the person.
    const small = () => { const on = kind.value === "dev" && links.value.trim().length > 0 && text.value.trim().length < 140; if (smallNote.hidden === on) smallNote.hidden = !on; };
    const text = h("textarea", {rows: 5, class: "send-body", placeholder: t("board.new.text.ph"), maxlength: 10000});
    const said = h("div", {class: "bad"});
    const files = fileTray(text, said, () => sync());
    const model = h("select", {class: "send-body"}, loading());
    const thinking = h("select", {class: "send-body"});
    const room = h("select", {class: "send-body", title: t("desk.set.context.tip")});
    const roomField = field(t("board.new.context"), room, "new-context");
    const sizes = sizePick(room, roomField);
    const preview = h("pre", {class: "send-preview"}, spinner());  // 1.8.5: turns until the server has made the message
    const grill = h("input", {type: "checkbox"});  // Ask me first: the opening of the task, not a thing of its own
    grill.addEventListener("change", () => refresh());
    const problem = h("div", {class: "sub"});  // what is not right yet: shown quietly while the person types
    const blocked = h("div", {class: "bad"});
    const kbBox = h("div", {class: "new-kb"});  // the knowledge base domains a task may be about: ticks, and "None" (a choice of its own). Drawn when the options come.
    const go = h("button", {type: "button", class: "act hot primary", disabled: "disabled"}, t("board.new.go"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const pickLang = (lang) => { state.lang = lang; langChips.forEach((item, at) => { const on = ["en", "zh"][at] === lang; item.classList.toggle("on", on); item.setAttribute("aria-pressed", on ? "true" : "false"); }); };
    const langChips = ["en", "zh"].map((lang) => {
      const chip = h("button", {type: "button", class: "chip" + (lang === "en" ? " on" : ""), "aria-pressed": lang === "en" ? "true" : "false"}, t("desk.send.lang." + lang));
      chip.addEventListener("click", () => { pickLang(lang); refresh(); });
      return chip;
    });
    const view = SERVE.dialog([h("h2", null, t("board.new.title")), blocked,
      h("div", {class: "new-split"},
        h("div", {class: "new-form"},
          h("div", {class: "new-grid"}, field(t("board.new.name"), name), field(t("board.new.kind"), kind)),
          field(t("board.new.source"), source), h("p", {class: "sub"}, t("board.new.source.hint")),
          h("div", {class: "new-field"}, h("span", {class: "sub label"}, t("board.new.kb")), kbBox),
          h("div", {class: "new-field"}, h("span", {class: "sub label"}, t("board.new.links")), links, linkKinds, h("p", {class: "sub"}, t("board.new.links.hint")), smallNote),
          field(t("board.new.text"), text), h("div", {class: "new-files"}, files.attach, files.picker, files.tray),
          h("div", {class: "new-grid models"}, field(t("board.new.model"), model, "new-model"), field(t("board.new.thinking"), thinking), roomField, field(t("board.new.lang"), h("div", {class: "chips"}, langChips), "new-lang")),
          h("label", {class: "new-grill"}, grill, h("span", null, t("board.new.grill"))), h("p", {class: "sub"}, t("board.new.fixed"))),
        h("div", {class: "new-side"}, h("div", {class: "sub label"}, t("board.new.first")), h("p", {class: "sub"}, t("board.new.first.hint")), preview)),  // beside the fields, so a low window need not scroll to read it
      h("div", {class: "new-actions"}, problem, said, h("div", {class: "row send-actions"}, go, no))]);  // the bar stays in view: the reason the button is dim is read there, not below the long message
    view.box.classList.add("new-wide");
    files.zone(view.box);
    const body = (step) => ({step, name: name.value.trim(), kind: kind.value, source: source.value, text: grill.checked ? text.value.trimEnd() + "\n\nFirst use the skill generic-grill-me: ask me what is unclear." : text.value, model: model.value, thinking: thinking.value, context: sizes.chosen(), lang: state.lang, domains: Array.from(state.domains), links: links.value, skill: state.skill});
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
      const none = chip(t("board.new.kb.none"), !state.domains.size, () => { state.domains.clear(); drawKb(); refresh(); });
      const ticks = list.map((item) => chip(item, state.domains.has(item), () => { state.domains.has(item) ? state.domains.delete(item) : state.domains.add(item); drawKb(); refresh(); }));
      kbBox.replaceChildren(h("div", {class: "chips kb-list"}, none, ...ticks), h("p", {class: "sub"}, t("board.new.kb.hint")));
    }
    // Create waits only for what the fields say now (F3): a name, a kind, words (or a skill). The server's preview adds its own reason (a name that exists, a host not linked) once its answer for these fields is in; the server checks everything again on Create.
    const local = () => Boolean(name.value.trim() && kind.value && (text.value.trim() || state.skill));
    const sync = () => { go.disabled = state.busy || files.reading() || !state.options || !local() || (!state.pending && !state.ready); };
    function levels() {
      const found = state.models.find((item) => item.id === model.value);
      const list = (found && found.thinking && found.thinking.levels) || [];
      thinking.replaceChildren(h("option", {value: ""}, t("board.new.thinking.default")), ...list.map((level) => h("option", {value: level}, thinkingLabel(level, found))));
      thinking.disabled = !list.length;
    }
    const keepPick = () => remember({id: model.value, thinking: thinking.value, context: sizes.chosen()});
    function refresh() {
      small();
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
          problem.replaceChildren(...(found.problem ? SERVE.reasons(found.problem) : []));  // quiet: it is what is missing now, not a failure
          state.ready = !found.blocked && !found.problem;
          blocked.replaceChildren(...(found.blocked ? SERVE.reasons(found.blocked) : []));
          sync();
        }, (error) => {
          if (mine !== state.seq) return;
          settled();
          state.ready = false;
          preview.textContent = "...";
          problem.replaceChildren(...SERVE.reasons(shown(error)));  // quiet: it is what is missing now, not a failure
          sync();
        });
      }, 250);
    }
    const close = () => { clearTimeout(state.timer); clearTimeout(state.retry); state.closed = true; state.seq++; waiting = null; view.close(); };
    no.addEventListener("click", close);
    if (preset && preset.back) {
      const back = h("button", {type: "button", class: "act"}, t("dock.back"));
      back.addEventListener("click", () => { close(); preset.back(); });
      no.before(back);
    }
    for (const control of [name, text, links]) control.addEventListener("input", refresh);
    for (const control of [kind, source, thinking]) control.addEventListener("change", refresh);
    model.addEventListener("change", () => { state.touched.model = true; levels(); sizes.fill(state.models.find((item) => item.id === model.value), ""); keepPick(); refresh(); });
    thinking.addEventListener("change", () => { state.touched.thinking = true; keepPick(); });
    room.addEventListener("change", keepPick);
    go.addEventListener("click", () => {
      if (typeof STORE !== "undefined" && STORE.on() && typeof ACTIONS !== "undefined") { place(); return; }
      state.busy = true; go.textContent = t("board.new.working"); sync(); said.replaceChildren();
      ask("/api/create", {...body("act"), attachments: files.list()}).then((found) => {
        clearTimeout(state.timer);
        if (found.pending) { close(); SERVE.done(); return; }  // 1.8.7: VS Code makes the chat in the background; the answer is only "handed over", so nothing here says it is made. The "Being created" row says where it is.
        const done = h("button", {type: "button", class: "act hot"}, t("board.new.close"));
        done.addEventListener("click", () => { close(); SERVE.done(); });
        const line = h("p", null, t("board.new.done"));
        const buttons = h("div", {class: "row send-actions"}, done);
        view.box.replaceChildren(...[h("h2", null, t("board.new.title") + " \u00b7 " + found.name), line,
          found.warn ? h("p", {class: "bad"}, found.warn) : found.unchecked ? h("p", {class: "sub"}, t("board.new.done.unchecked")) : null, buttons].filter(Boolean));
        view.inform();  // only a notice now: the board behind it keeps refreshing and brings the task in
        waiting = {name: found.name, line, row: buttons};
        done.focus();
      }, (error) => { state.busy = false; go.textContent = t("board.new.go"); sync(); said.replaceChildren(...SERVE.reasons(shown(error))); });
    });
    // 1.9.x, with the store on: the form closes at the press and the task is a pending row ("Being created") in the List and the Lobby at once. What was typed rides on the row (`form`), so Retry opens
    // the form again with it. An answer that fails turns the row red with the server's reason (ACTIONS.run); one that is ok changes nothing here: the server's `making` entry or the row takes the place.
    function place() {
      const sent = {...body("act"), attachments: files.list()};
      const form = {name: name.value.trim(), kind: kind.value, domains: Array.from(state.domains), text: text.value, skill: state.skill, thinking: thinking.value, source: source.value, links: links.value, lang: state.lang, grill: grill.checked};
      const at = new Date().toISOString();
      close();
      ACTIONS.run({path: "/api/create", body: sent, pending: {name: form.name, kind: form.kind, act: "create", since: at, form}}).then(() => SERVE.done(), () => { /* the row says it */ });
    }
    // The options answer fills source, model, thinking, the knowledge base and the link types. It never resets what the person has already picked (kind, source, model, thinking), and it can come again (F4).
    function fill(found) {
      const first = !state.options;
      state.options = found; state.models = found.models || [];
      const had = {source: source.value, model: model.value, thinking: thinking.value};
      source.replaceChildren(h("option", {value: ""}, t("board.new.source.none")), ...found.sources.map((item) => h("option", {value: item.name}, item.name + (item.kind ? " \u00b7 " + t("task.kind." + item.kind) : "") + (item.status === "closed" ? " \u00b7 " + t("board.filter.closed") : ""))));
      if (had.source && [...source.options].some((option) => option.value === had.source)) source.value = had.source;
      model.replaceChildren(h("option", {value: ""}, t("board.new.model.chat")), ...state.models.map((item) => h("option", {value: item.id}, item.name)));
      const last = remembered();  // a task's chat starts on the model last picked for a task, not on Copilot Fusion (1.6.101)
      if (state.touched.model && [...model.options].some((option) => option.value === had.model)) model.value = had.model;
      else if (!state.touched.model && last && state.models.some((item) => item.id === last.id)) model.value = last.id;
      const mine = state.touched.model && model.value === had.model;  // the person's own model: its thinking and room stay theirs too
      levels();
      if (state.touched.thinking && mine && [...thinking.options].some((option) => option.value === had.thinking)) thinking.value = had.thinking;
      else if (!state.touched.model && last && model.value === last.id && [...thinking.options].some((option) => option.value === last.thinking)) thinking.value = last.thinking;
      if (first || !state.touched.model) sizes.fill(state.models.find((item) => item.id === model.value), last && model.value === last.id ? last.context : "");
      if (first) {
        state.domainList = Array.isArray(found.domains) ? found.domains : [];
        state.linkTypes = Array.isArray(found.link_types) ? found.link_types : [];
        if (state.linkTypes.length) links.placeholder = state.linkTypes.slice(0, 2).map((one) => one.type + ":" + (one.example || "id")).join(" ");  // a sample of a type that is really there (F1 L6)
        for (const one of state.linkTypes) {  // a click puts the type in, ready for the number
          const chip = h("button", {type: "button", class: "chip", title: (one.label || one.type) + " \u00b7 " + one.toolpack}, one.type + ":");
          chip.addEventListener("click", () => { links.value = (links.value.trim() ? links.value.trim() + " " : "") + one.type + ":"; links.focus(); refresh(); });
          linkKinds.append(chip);
        }
        drawKb();
        const filled = preset === true ? (found.sample && found.sample.name ? {...found.sample, note: t("board.new.sample")} : null) : preset;
        if (filled) {
          if (filled.name) name.value = filled.name;
          if (filled.kind) kind.value = filled.kind;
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
          if (filled.thinking && [...thinking.options].some((option) => option.value === filled.thinking)) thinking.value = filled.thinking;  // a skill that needs it sets the thinking; the model stays the person's
          if (filled.note) blocked.after(h("p", {class: "sub"}, filled.note));
          if (filled.failed) blocked.after(h("p", {class: "bad", role: "alert"}, t("waits.pending.failed.form", {error: filled.failed})));  // 1.9.x: Retry of a row that was not created: why, in the words and the colour of an error
        }
      }
      if (!found.ready) blocked.replaceChildren(h("p", null, t("board.new.off")), h("p", {class: "sub"}, t("board.vs.why." + (found.why || "starting"))));
      else if (!first) blocked.replaceChildren();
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
      blocked.replaceChildren(h("p", null, t("board.new.options", {error: shown(error)})));
      for (const select of [source, model]) { select.replaceChildren(h("option", {value: ""}, t("board.new.unavailable"))); select.disabled = true; select.title = shown(error); }  // never "Working…" for ever: they say they are unavailable, and why
    });
    levels();
    name.focus();
  }

  // "Allow . deny" (B75): the chat waits for a person to let a tool run. The dialog shows the one call (the command, redacted and cut, and its id) and sends the decision for that call only.
  // The server reads the host again and refuses when the call is gone or is not what this dialog showed.
  let decided = null;  // what the person just decided in the two windows below (1.8.4): the super view's receipt says "Allowed", "Denied" or the answer, not the name of the button
  function confirm(row) {
    const found = row.ask;
    if (!found || found.kind !== "confirm") return;
    const result = found.stage === "result";  // B5: the call ran; its result waits for the person before the model reads it
    const allow = h("button", {type: "button", class: "act hot"}, t(result ? "board.ask.result.send" : "board.ask.allow"));
    const deny = h("button", {type: "button", class: "act"}, t(result ? "board.ask.result.keep" : "board.ask.deny"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const said = h("div", {class: "bad"});
    const view = SERVE.dialog([h("h2", null, t(result ? "board.ask.result.title" : "board.action.confirm") + " \u00b7 " + row.name), h("p", null, t(result ? "board.ask.result.hint" : "board.ask.confirm.hint")),
      result ? h("pre", {class: "send-preview wc-out" + (found.failed ? " is-fail" : "")}, (found.result_cut ? t("board.ask.result.cut") + "\n" : "") + (found.result || t("board.ask.result.none"))) : null,
      found.agent ? h("p", {class: "sub"}, t("board.ask.agent", {agent: found.agent})) : null,  // a subagent's call (1.8)
      found.title ? h("p", {class: "sub"}, found.title) : null, found.intention ? h("p", null, found.intention) : null,
      h("pre", {class: "send-preview"}, found.command || "-"),
      h("p", {class: "sub"}, t("board.ask.call", {tool: found.tool || "-", id: found.tool_call_id})), found.count > 1 ? h("p", {class: "sub"}, t("board.ask.more", {count: found.count - 1})) : null,
      h("div", {class: "row send-actions"}, allow, deny, no), said]);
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
    no.focus();  // Enter does not allow anything by accident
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
    const send = h("button", {type: "button", class: "act hot", disabled: "disabled"}, t("board.ask.send"));
    const no = h("button", {type: "button", class: "act"}, t("board.serve.cancel"));
    const typed = {};  // what the person wrote under a list of options
    const ready = () => { send.disabled = found.questions.some((item) => item.required && !(typed[item.id] || "").trim() && (values[item.id] === undefined || values[item.id] === "" || (Array.isArray(values[item.id]) && !values[item.id].length))); };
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
    const fields = found.questions.map((item) => h("div", {class: "ask-field"}, h("div", {class: "sub label"}, item.title + (item.required ? " *" : "")),
      item.message && item.message !== item.title ? h("div", {class: "sub ask-text"}, item.message) : null, control(item), item.kind === "other" ? otherNote(item) : null));
    const words = found.text || found.message;  // all the agent said, with its line breaks (1.6.102); `message` is the one line of a card
    const view = SERVE.dialog([h("h2", null, actionTitle("question") + " \u00b7 " + row.name), words ? h("div", {class: "ask-text ask-lead"}, words) : null, ...fields,
      found.count > 1 ? h("p", {class: "sub"}, t("board.ask.more", {count: found.count - 1})) : null, h("div", {class: "row send-actions"}, send, no), said]);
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

  return {panel, stop, withdraw, create, seen, confirm, question, card, fileTray, modelPick, decided: () => decided};
})();
