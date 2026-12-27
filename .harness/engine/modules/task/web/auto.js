// Automation: what the board does by itself, a page of its own in the place of the task list (`#automation`), opened from the top bar. Each flow of the company (company/flows/) is one night: how it
// went, the jobs on one time axis under the cause that stopped them, and at the foot when it runs, where the report goes and the last mornings.
// Needs common.js (h, t, uiIcon, MDLITE), serve.js (SERVE), store.js (STORE), actions.js (ACTIONS). Every word and every place on the axis comes ready from Python (flowpage.py, `/api/flows`); a name or
// an error is set as text, a cause is drawn from the blocks of mdtree.py. The board says when something moved (topic `flows`): no timer here.
// Under the flows, one block for each watched source with a switch of its own (`page.watches`, eventpage.py): what is new, its hours. Its rows use events.js (EVENTS): the hover card, Start and Dismiss.
"use strict";

const AUTO = (function () {
  const HASH = "#automation";
  // `changed(open)`: the page is to be shown or put away. `openTask(name)`: a click on an investigation.
  function create({changed, openTask}) {
    const flag = h("i", {class: "au-flag", "aria-hidden": "true", hidden: ""});
    const button = h("button", {type: "button", class: "act br-super br-auto", "aria-pressed": "false"}, uiIcon("bolt", 15), h("span", {class: "sw"}, t("flows.ui.title")), flag);
    const node = h("section", {class: "au nt", "aria-label": t("flows.ui.title"), hidden: ""});
    const opened = new Set();  // the causes the person opened, by flow and place: kept over a new look
    const unfolded = new Set(), typed = new Map();  // the sources whose "+N more" was opened; the hours being typed, by form
    let editing = "", asked = 0;
    const isOpen = () => location.hash === HASH;
    const toList = () => { try { history.pushState(null, "", location.pathname + location.search); } catch (error) { location.hash = ""; } sync(); };

    function entry(found) {
      const dot = (found && found.dot) || "", tip = (found && found.tip) || t("flows.ui.entry.tip");
      flag.hidden = !dot;
      flag.classList.toggle("bad", dot === "bad");
      button.title = tip;
      button.setAttribute("aria-label", t("flows.ui.title") + (dot ? t("board.colon") + tip.split("\n").slice(1).join(". ") : ""));
    }

    function read() {
      const turn = asked += 1;
      return SERVE.post("/api/flows", {}).then((page) => { if (turn === asked && page && page.flows) paint(page); }).catch((error) => { if (turn === asked && !node.childElementCount) node.replaceChildren(crumb(), h("p", {class: "nt-bad", role: "alert"}, errorText(error))); });
    }
    const errorText = (error) => String((error && error.message) || error);

    function crumb() {
      const back = h("button", {type: "button", class: "ibtn line", title: t("flows.ui.back"), "aria-label": t("flows.ui.back"), "data-key": "back"}, uiIcon("back", 14));
      back.addEventListener("click", toList);
      return h("div", {class: "nt-crumb"}, back, h("span", null, t("flows.ui.title")));
    }

    function lane(one) {
      return h("div", {class: "nt-lane j-" + one.state + (one.link ? " l-" + one.link : ""), tabindex: "0", title: one.tip},
        h("span", {class: "nt-name"}, h("i", {class: "nt-node"}), h("span", null, one.name)),
        h("span", {class: "nt-track"}, one.bars.map((bar) => h("i", {class: "nt-bar" + (bar.rest ? " nt-rest" : ""), style: "left:" + bar.left + "%;width:" + bar.width + "%"}))));
    }

    function taskLink(task, label, title) {
      const link = h("a", {href: "/task/" + encodeURIComponent(task), title: title || null}, label);
      link.addEventListener("click", (event) => { event.stopPropagation(); if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return; event.preventDefault(); openTask(task); });
      return link;
    }

    const switchButton = (on, tip, name) => h("button", {type: "button", role: "switch", "aria-checked": on ? "true" : "false", class: "nt-switch" + (on ? " on" : ""), title: tip, "aria-label": name, "data-key": "switch"}, h("i"));

    // The form of one time or two that takes the place of the clock button: Enter or Save sends, Escape leaves. What is typed is kept over a new look.
    function timeForm(id, fields, save, note, send, refuse) {
      const inputs = fields.map((one, at) => {
        const key = id + "|" + at, field = h("input", {type: "time", value: typed.has(key) ? typed.get(key) : one.value, required: "", "aria-label": one.label, "data-key": "time" + (at || "")});
        field.addEventListener("input", () => typed.set(key, field.value));
        return field;
      });
      const button = h("button", {type: "submit", class: "nt-save"}, save), form = h("form", {class: "nt-when"}, inputs, button, note ? h("span", null, note) : null);
      const forget = () => fields.forEach((one, at) => typed.delete(id + "|" + at));
      form.addEventListener("submit", (event) => { event.preventDefault(); button.disabled = true; editing = ""; send(inputs.map((field) => field.value)).then(forget, (error) => { editing = id; button.disabled = false; refuse(error); }); });
      form.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.stopPropagation(); editing = ""; forget(); if (document.activeElement) document.activeElement.blur(); read(); } });
      return form;
    }
    function edit(id) { editing = id; read().then(() => { const field = node.querySelector(".nt-when input"); if (field) field.focus(); }); }

    function group(flow, one, at) {
      const key = flow.name + "|" + one.title, open = opened.has(key);
      const box = h("section", {class: "nt-group" + (one.quiet ? " is-quiet" : "") + (open ? " is-open" : "")});
      if (one.quiet) { box.append(...(one.title ? [h("div", {class: "nt-cause"}, one.title)] : []), ...one.lanes.map(lane)); return box; }
      const more = h("div", {class: "nt-more", hidden: open ? null : ""}, MDLITE.blocks(one.cause), one.next.length ? [h("p", {class: "nt-next"}, one.next_title), MDLITE.blocks(one.next)] : null);
      if (one.task) more.append(h("p", null, taskLink(one.task, one.task_label)));
      const head = h("button", {type: "button", class: "nt-cause", "aria-expanded": open ? "true" : "false", "data-key": "cause" + at}, h("span", null, one.title), uiIcon("chevron-right", 13));
      head.addEventListener("click", () => {
        const now = !opened.has(key);
        if (now) opened.add(key); else opened.delete(key);
        box.classList.toggle("is-open", now); more.hidden = !now; head.setAttribute("aria-expanded", now ? "true" : "false");
      });
      box.append(head, more, ...one.lanes.map(lane));
      return box;
    }

    function chart(flow) {
      const found = flow.chart;
      return h("div", {class: "nt-chart"}, h("div", {class: "nt-axis", "aria-hidden": "true"}, h("span"), h("span", {class: "nt-hours"}, found.ticks.map((one) => h("b", {style: "left:" + one.left + "%"}, one.label)))),
        h("i", {class: "nt-now", style: "--x:" + found.now / 100, title: found.now_tip}), found.groups.map((one, at) => group(flow, one, at)));
    }

    function block(flow, many) {
      const said = h("p", {class: "nt-bad", role: "alert", hidden: ""});
      const refuse = (error) => { said.textContent = errorText(error); said.hidden = false; };
      const act = (body) => { said.hidden = true; return ACTIONS.call("/api/flows/act", {name: flow.name, ...body}).then((answer) => { if (answer && answer.ok === false) throw new Error(answer.text || answer.why); return read(); }); };
      const press = (button, body) => { button.disabled = true; act(body).catch((error) => { button.disabled = false; refuse(error); }); };
      const op = (name) => flow.acts.find((one) => one.op === name);
      const toggle = switchButton(flow.on, flow.switch_tip, flow.title);
      toggle.disabled = !flow.can;
      toggle.addEventListener("click", () => press(toggle, {op: flow.on ? "stop" : "allow"}));
      const again = op("again"), go = again ? h("button", {type: "button", class: "nt-go", title: again.tip, "data-key": "again"}, again.label)
        : flow.report ? h("a", {class: "nt-go", href: flow.report.url, target: "_blank", rel: "noopener noreferrer", title: flow.report.tip, "data-key": "report"}, flow.report.label) : null;
      if (again) go.addEventListener("click", () => press(go, {op: "again"}));
      return h("article", {class: "nt-flow" + (flow.looking ? " is-looking" : ""), "data-flow": flow.name}, many ? h("p", {class: "nt-title"}, flow.title) : null,
        h("div", {class: "nt-top"}, h("div", null, h("h2", null, flow.head), flow.sub ? h("p", null, flow.sub) : null, flow.ask ? h("p", null, flow.ask) : null), h("div", {class: "nt-acts"}, go, toggle)),
        flow.trouble ? h("p", {class: "nt-bad"}, flow.trouble) : null, said, flow.chart ? chart(flow) : null, flow.foot ? foot(flow, op("run"), press, act, refuse) : null);
    }

    function foot(flow, run, press, act, refuse) {
      const at = flow.foot;
      let time;
      if (editing === flow.name) {
        time = timeForm(flow.name, [{value: at.at, label: at.at_tip}], at.save, at.until, ([value]) => act({op: "time", at: value}), refuse);
      } else {
        time = h("button", {type: "button", title: at.at_tip + (at.until ? "\n" + at.until : ""), "data-key": "time"}, uiIcon("clock", 14), at.at);
        time.addEventListener("click", () => edit(flow.name));
      }
      const now = run ? h("button", {type: "button", title: run.tip, "aria-label": run.label, "data-key": "run"}, uiIcon("play", 13)) : null;
      if (now) now.addEventListener("click", () => press(now, {op: "run"}));
      return h("div", {class: "nt-foot"}, time, at.links.map((one) => (one.url ? h("a", {href: one.url, target: "_blank", rel: "noopener noreferrer", title: at.links_tip}, uiIcon("arrow-right", 14), one.label) : h("span", {title: at.links_tip}, one.label))), now, h("span", {class: "au-sp"}),
        h("span", {class: "nt-week", role: "group", "aria-label": at.days_tip}, at.days.map((one) => h("i", {class: "d-" + one.kind + (one.today ? " is-now" : ""), tabindex: "0", role: "img", title: one.tip, "aria-label": one.tip}))));
    }

    // ---------- a watched source ----------
    function eventRow(row, said) {
      const acts = row.acts.length ? EVENTS.actButtons(row.id, row.acts, said, read) : [];
      for (const button of acts) if (button.dataset.op === "dismiss") { button.setAttribute("aria-label", button.textContent); button.replaceChildren(uiIcon("x", 11)); }
      acts.forEach((button) => { button.dataset.key = row.id + ":" + button.dataset.op; });
      const link = row.task ? taskLink(row.task, row.task, row.task_tip) : null;
      if (link) link.dataset.key = row.id + ":task";
      const line = h("div", {class: "nt-ev" + (row.dim ? " dim" : ""), tabindex: "0", role: "listitem", "data-key": row.id},
        uiIcon(row.icon, 15), h("span", {class: "nt-what"}, h("b", null, row.name), h("span", null, row.text)),
        h("span", {class: "nt-out " + row.dot}, h("i", {"aria-hidden": "true"}), link || h("span", null, row.word), acts), h("span", {class: "nt-at"}, row.at));
      return EVENTS.tipped(line, row.tip);
    }

    function watchBlock(found, first) {
      const id = "watch:" + found.source, foot_ = found.foot;
      const said = h("p", {class: "nt-bad", role: "alert", hidden: ""});
      const refuse = (error) => { said.textContent = errorText(error); said.hidden = false; };
      const send = (body) => { said.hidden = true; return ACTIONS.call("/api/events/switch", {source: found.source, ...body}).then((answer) => { if (answer && answer.ok === false) throw new Error(answer.text || answer.why); return read(); }); };
      const toggle = switchButton(found.on, found.switch_tip, found.title);
      toggle.disabled = !found.can;
      toggle.addEventListener("click", () => { toggle.disabled = true; send({on: !found.on}).catch((error) => { toggle.disabled = false; refuse(error); }); });
      let hours;
      if (editing === id) hours = timeForm(id, [{value: foot_.from, label: foot_.from_label}, {value: foot_.to, label: foot_.to_label}], foot_.save, "", ([from, to]) => send({from, to}), refuse);
      else {
        hours = h("button", {type: "button", title: foot_.hours_tip, "data-key": "time"}, uiIcon("clock", 14), foot_.hours);
        hours.addEventListener("click", () => edit(id));
      }
      const foot = h("div", {class: "nt-foot"}, hours, h("span", {title: foot_.every_tip}, foot_.every),
        h("span", {class: "nt-kinds"}, foot_.kinds.map((kind) => h("span", {tabindex: "0", role: "img", title: kind.tip, "aria-label": kind.tip}, uiIcon(kind.icon, 15)))), h("span", {class: "au-sp"}), foot_.last ? h("span", null, foot_.last) : null);
      const open = unfolded.has(found.source), over = open ? [] : found.rows.slice(found.fold);
      const rows = found.rows.slice(0, open ? found.rows.length : found.fold).map((row) => eventRow(row, said));
      let more = null;
      if (over.length && found.more) {
        more = h("button", {type: "button", class: "nt-rest", "data-key": "more"}, found.more);
        more.addEventListener("click", () => { unfolded.add(found.source); read(); });
      }
      return h("article", {class: "nt-flow nt-watch", "data-flow": id}, h("p", {class: "nt-title" + (first ? " first" : "")}, found.title),
        h("div", {class: "nt-top"}, h("div", null, h("h2", null, found.head), found.sub ? h("p", null, found.sub) : null), h("div", {class: "nt-acts"}, toggle)),
        found.trouble ? h("p", {class: "nt-bad"}, found.trouble) : null, said, rows.length ? h("div", {role: "list"}, rows) : null, more, foot);
    }

    function paint(page) {
      const held = node.contains(document.activeElement) ? document.activeElement : null;
      const at = held && held.dataset.key ? [(held.closest(".nt-flow") || {dataset: {}}).dataset.flow, held.dataset.key] : null;
      if (held && held.type === "time") return;  // the person is typing a time: drawn again when they are done
      const blocks = [...page.flows.map((flow) => block(flow, page.many)), ...(page.watches || []).map((found, at) => watchBlock(found, !at && !page.flows.length))];
      node.replaceChildren(crumb(), ...(page.empty ? [h("div", {class: "nt-top"}, h("div", null, h("h2", null, page.empty), h("p", null, page.empty_sub)))] : blocks));
      if (at) { const back = [...node.querySelectorAll("[data-key]")].find((one) => one.dataset.key === at[1] && (one.closest(".nt-flow") || {dataset: {}}).dataset.flow === at[0]); if (back) back.focus(); }
    }

    function sync() {
      const open = isOpen();
      if (open === !node.hidden) return;
      node.hidden = !open;
      button.classList.toggle("on", open);
      button.setAttribute("aria-pressed", open ? "true" : "false");
      editing = "";
      changed(open);
      if (open) read();
    }
    button.addEventListener("click", () => { if (isOpen()) toList(); else location.hash = HASH; });
    window.addEventListener("hashchange", sync);
    window.addEventListener("popstate", sync);
    entry(null);
    if (typeof STORE !== "undefined") {
      STORE.onSide((topic, unused, line) => { if (topic !== "flows") return; entry(line.flows); if (isOpen()) read(); });
      queueMicrotask(() => STORE.want("flows", true));  // when the page's script has run: the store starts in it, and before that it takes no topic
    }
    return {button, node, sync, close: () => { if (isOpen()) toList(); }};
  }
  return {create};
})();
