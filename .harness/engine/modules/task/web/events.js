// The Super page's side of the event inbox: the chip in Super's head, the list it opens, the notes of the stream. Needs common.js (h, t, uiIcon) and actions.js; super.js hangs it in.
// Every word and number comes ready from Python (eventpage.py): `data.eventui` of the Super view (the chip, the notes; absent while events are off) and `GET /api/events` (the list, asked when
// it opens and again when the view it gets changes while it is open; no timer of its own). Texts from outside (a job's name, its error) are set as text, never as markup.
"use strict";

const EVENTS = (function () {
  // A hover card of label and value lines, drawn by the board's HOVER (`data-tip` with `_tip`), so it opens on keyboard focus too.
  function tipped(node, rows) {
    node.setAttribute("data-tip", "ev");
    node._tip = () => h("dl", {class: "ev-tip"}, rows.map(([label, value]) => (label ? [h("dt", null, label), h("dd", null, value)] : h("dd", {class: "ev-call"}, value))));
    return node;
  }

  // Start / Dismiss. A refusal is said on the button (its hover) and in the line `said`.
  function actButtons(id, acts, said, after, cls) {
    return acts.map((act) => {
      const button = h("button", {type: "button", class: "act" + (cls && act.op === "start" ? " " + cls : ""), title: act.tip, "data-op": act.op}, act.label);
      button.addEventListener("click", (event) => {
        event.stopPropagation();
        button.disabled = true;
        said.hidden = true;
        const fail = (words) => { button.disabled = false; button.title = words; said.textContent = words; said.hidden = false; };
        ACTIONS.call("/api/events/act", {id, op: act.op}).then((answer) => { if (answer && answer.ok === false) fail(answer.text || answer.why); else after(); }, (error) => fail((error && error.message) || String(error)));
      });
      return button;
    });
  }

  function create(options) {
    const view = options.view, stream = options.stream;
    let marks = null, chip = null, pop = null, parts = null, asked = 0, seen = "";
    const rows = new Map(), notes = new Map();  // id -> {node, sig}

    // ---------- the list ----------
    const after = () => ask();

    function rowNode(event) {
      const words = event.view, said = h("div", {class: "ev-said", role: "alert", hidden: ""});
      const out = h("span", {class: "ev-out" + (event.hot ? " hot" : "")}, event.task ? [options.link(event.task, event.task, "ev-task"), " · "] : null, words.out);
      const acts = words.acts.length ? h("span", {class: "ev-acts"}, actButtons(event.id, words.acts, said, after)) : null;  // the two stay side by side
      const node = h("div", {class: "ev-row" + (event.dim ? " dim" : ""), role: "listitem", tabindex: "0", "data-id": event.id},
        h("i", {class: "ev-dot " + event.dot, "aria-hidden": "true"}),
        h("span", {class: "ev-job"}, words.job, words.more ? h("span", {class: "ev-more", title: words.more_tip}, words.more) : null),
        h("span", {class: "ev-at"}, words.at),
        h("div", {class: "ev-line"}, h("span", {class: "ev-conn"}, words.connection), words.env ? h("span", {class: "ev-env"}, words.env) : null, out, acts), said);
      return tipped(node, words.tip);
    }

    function fillHead(page) {
      const words = page.view;
      parts.title.textContent = words.title;
      parts.sources.replaceChildren(...page.sources.map((source) => tipped(h("span", {class: "ev-src", role: "listitem", tabindex: "0", "data-key": source.key, "aria-label": source.view.name + t("board.colon") + source.view.word},
        h("i", {class: "ev-dot " + source.dot, "aria-hidden": "true"}), h("span", null, source.view.name)), source.view.tip)));
      parts.caps.replaceChildren(...words.caps.map((cap) => h("span", {class: "ev-cap", role: "img", tabindex: "0", title: cap.tip, "aria-label": cap.tip + t("board.colon") + cap.value}, uiIcon(cap.icon, 13), h("b", null, cap.value))));
      parts.empty.textContent = words.empty;
      parts.empty.hidden = !words.empty;
      parts.foot.textContent = words.foot;
      parts.foot.hidden = !words.foot;
    }

    // Rows that did not change keep their node, so a hover card, the focus and the scroll stay where they are.
    function fillList(events) {
      const list = parts.list, held = list.contains(document.activeElement) ? document.activeElement.closest(".ev-row") : null;
      const focus = held ? {id: held.dataset.id, op: document.activeElement.dataset.op} : null, top = list.scrollTop, live = new Set();
      let at = list.firstChild;
      for (const event of events) {
        const sig = JSON.stringify([event.view, event.dot, event.dim, event.hot, event.task]);
        let entry = rows.get(event.id);
        if (!entry || entry.sig !== sig) {
          const node = rowNode(event);
          if (entry) { if (at === entry.node) at = node; entry.node.replaceWith(node); }
          entry = {node, sig};
          rows.set(event.id, entry);
        }
        live.add(event.id);
        if (entry.node === at) at = at.nextSibling; else list.insertBefore(entry.node, at);
      }
      for (const [id, entry] of rows) if (!live.has(id)) { entry.node.remove(); rows.delete(id); }
      list.scrollTop = top;
      if (focus && rows.has(focus.id) && !list.contains(document.activeElement)) {
        const node = rows.get(focus.id).node;
        (node.querySelector("button[data-op=\"" + focus.op + "\"]") || node).focus();
      }
    }

    function ask() {
      if (!pop) return;
      const mine = ++asked;
      const bad = (why) => { if (pop && mine === asked) { parts.failed.textContent = t("events.ui.failed", {why}); parts.failed.hidden = false; } };
      SERVE.post("/api/events", {}).then((page) => {
        if (!pop || mine !== asked) return;
        if (!page || !page.view) return bad((page && page.error) || "");
        parts.failed.hidden = true;
        fillHead(page);
        fillList(page.events);
      }, (error) => bad((error && error.message) || String(error)));
    }

    function open() {
      parts = {title: h("span", {class: "ev-title"}), sources: h("div", {class: "ev-srcs", role: "list", "aria-label": t("events.ui.sources")}), caps: h("span", {class: "ev-caps"}),
        failed: h("div", {class: "ev-said", role: "alert", hidden: ""}), empty: h("div", {class: "ev-empty", hidden: ""}), list: h("div", {class: "ev-list", role: "list"}), foot: h("div", {class: "ev-foot", hidden: ""})};
      pop = h("div", {class: "sg-pop ev-pop", role: "dialog", "aria-label": t("events.ui.title"), tabindex: "-1"},
        h("div", {class: "ev-head"}, parts.title, parts.sources, h("span", {class: "ev-sp"}), parts.caps), parts.failed, parts.empty, parts.list, parts.foot);
      (chip.closest(".sp-head") || view).append(pop);
      chip.classList.add("on");
      chip.setAttribute("aria-expanded", "true");
      pop.focus({preventScroll: true});
      ask();
    }

    function close(back) {
      if (!pop) return;
      pop.remove();
      pop = parts = null;
      rows.clear();
      if (chip) { chip.classList.remove("on"); chip.setAttribute("aria-expanded", "false"); if (back) chip.focus(); }
    }

    document.addEventListener("click", (event) => { if (pop && !event.composedPath().some((node) => node === pop || node === chip || (node.classList && node.classList.contains("hover-card")))) close(false); });
    document.addEventListener("keydown", (event) => { if (event.key === "Escape" && pop) close(true); });

    // ---------- the chip ----------
    function drawChip() {
      if (!marks) { close(false); if (chip) { chip.remove(); chip = null; } return; }
      const words = marks.chip;
      if (!chip) {
        chip = h("button", {type: "button", class: "sg-today ev-chip", "aria-haspopup": "dialog", "aria-expanded": "false"});
        chip.addEventListener("click", () => (pop ? close(false) : open()));
      }
      const sig = JSON.stringify(words);
      if (chip.dataset.sig !== sig) {
        chip.dataset.sig = sig;
        chip.title = words.tip;
        chip.setAttribute("aria-label", words.label);
        chip.classList.toggle("quiet", Boolean(words.quiet));
        chip.replaceChildren(uiIcon("bolt", 14), h("b", null, words.n), words.dot ? h("i", {class: "ev-cdot " + words.dot, "aria-hidden": "true"}) : "");
      }
      // Beside "Today", wherever the head has put that button.
      if (options.before.parentNode && chip.nextSibling !== options.before) options.before.before(chip);
    }

    // ---------- the notes of the stream: the board's note card, a bolt in its label ----------
    function noteNode(note) {
      const said = h("div", {class: "ev-said", role: "alert", hidden: ""});
      const head = h("div", {class: "sa-fw"},
        note.task ? options.link(note.task) : h("span", {class: "sa-task", title: note.job}, note.job),
        h("span", {class: "sa-why"}, h("i", {class: "sa-wdot", "aria-hidden": "true"}), uiIcon("bolt", 12), note.label),
        h("span", {class: "sa-when", title: note.at_full}, note.at));
      const acts = [...(note.open ? [options.link(note.task, note.open, "act")] : []), ...actButtons(note.id, note.acts, said, () => ask(), "hot live")];
      const bub = h("div", {class: "sa-bub fwd"}, head, h("div", {class: "sa-what"}, note.text), note.reason ? h("div", {class: "sa-pwhy"}, note.reason) : null, acts.length ? h("div", {class: "sa-acts"}, acts) : null, said);
      return h("div", {class: "sa-row item note ev-note ev-" + note.dot + (note.settled ? " ev-settled" : ""), "data-nid": "event:" + note.id, "data-task": note.task || null}, options.avatar(), bub);
    }

    function drawNotes() {
      const wanted = marks ? marks.notes : [], live = new Set(), near = options.atBottom();
      let added = false;
      for (const note of wanted) {
        const sig = JSON.stringify(note);
        let entry = notes.get(note.id);
        if (!entry || entry.sig !== sig) {
          const node = noteNode(note);
          if (entry) entry.node.remove(); else added = true;
          entry = {node, sig};
          notes.set(note.id, entry);
          options.place(node, note.ms);
        } else if (!entry.node.isConnected) options.place(entry.node, note.ms);
        live.add(note.id);
      }
      for (const [id, entry] of notes) if (!live.has(id)) { entry.node.remove(); notes.delete(id); }
      if (added && near) stream.scrollTop = stream.scrollHeight;
    }

    // Called with `data.eventui` of every view of the Super page.
    function take(found) {
      marks = found && typeof found === "object" && found.chip && Array.isArray(found.notes) ? found : null;
      drawChip();
      drawNotes();
      const now = JSON.stringify(marks);
      if (now !== seen) { seen = now; ask(); }
    }
    return {take};
  }
  return {create, tipped, actButtons};  // auto.js draws the rows of a watched source with the same hover card and the same two buttons
})();
