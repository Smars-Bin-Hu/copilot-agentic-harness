// Automation: what the board does by itself, a page of its own in the place of the task list (`#automation`), opened from the top bar. Each flow of the company (company/flows/) is one night: how it
// went, the jobs on one time axis under the cause that stopped them, and at the foot when it runs, where the report goes and the last mornings.
// Needs common.js (h, t, uiIcon, MDLITE), serve.js (SERVE), store.js (STORE), actions.js (ACTIONS). Every word and every place on the axis comes ready from Python (flowpage.py, `/api/flows`); a name or
// an error is set as text, a cause is drawn from the blocks of mdtree.py. The board says when something moved (topic `flows`): no timer here.
"use strict";

const AUTO = (function () {
  const HASH = "#automation";
  // `changed(open)`: the page is to be shown or put away. `openTask(name)`: a click on an investigation.
  function create({changed, openTask}) {
    const flag = h("i", {class: "au-flag", "aria-hidden": "true", hidden: ""});
    const button = h("button", {type: "button", class: "act br-super br-auto", "aria-pressed": "false"}, uiIcon("bolt", 15), h("span", {class: "sw"}, t("flows.ui.title")), flag);
    const node = h("section", {class: "au nt", "aria-label": t("flows.ui.title"), hidden: ""});
    const opened = new Set();  // the causes the person opened, by flow and place: kept over a new look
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

    function group(flow, one, at) {
      const key = flow.name + "|" + one.title, open = opened.has(key);
      const box = h("section", {class: "nt-group" + (one.quiet ? " is-quiet" : "") + (open ? " is-open" : "")});
      if (one.quiet) { box.append(...(one.title ? [h("div", {class: "nt-cause"}, one.title)] : []), ...one.lanes.map(lane)); return box; }
      const more = h("div", {class: "nt-more", hidden: open ? null : ""}, MDLITE.blocks(one.cause), one.next.length ? [h("p", {class: "nt-next"}, one.next_title), MDLITE.blocks(one.next)] : null);
      if (one.task) {
        const link = h("a", {href: "/task/" + encodeURIComponent(one.task)}, one.task_label);
        link.addEventListener("click", (event) => { if (event.metaKey || event.ctrlKey || event.shiftKey || event.button) return; event.preventDefault(); event.stopPropagation(); openTask(one.task); });
        more.append(h("p", null, link));
      }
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
      const toggle = h("button", {type: "button", role: "switch", "aria-checked": flow.on ? "true" : "false", class: "nt-switch" + (flow.on ? " on" : ""), title: flow.switch_tip, "aria-label": flow.title, "data-key": "switch"}, h("i"));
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
        const field = h("input", {type: "time", value: at.at, required: "", "aria-label": at.at_tip, "data-key": "time"}), save = h("button", {type: "submit", class: "nt-save"}, at.save);
        time = h("form", {class: "nt-when"}, field, save, at.until ? h("span", null, at.until) : null);
        const leave = () => { editing = ""; read(); };
        time.addEventListener("submit", (event) => { event.preventDefault(); save.disabled = true; editing = ""; act({op: "time", at: field.value}).catch((error) => { editing = flow.name; save.disabled = false; refuse(error); }); });
        time.addEventListener("keydown", (event) => { if (event.key === "Escape") { event.stopPropagation(); leave(); } });
      } else {
        time = h("button", {type: "button", title: at.at_tip + (at.until ? "\n" + at.until : ""), "data-key": "time"}, uiIcon("clock", 14), at.at);
        time.addEventListener("click", () => { editing = flow.name; read().then(() => { const field = node.querySelector(".nt-when input"); if (field) field.focus(); }); });
      }
      const now = run ? h("button", {type: "button", title: run.tip, "aria-label": run.label, "data-key": "run"}, uiIcon("play", 13)) : null;
      if (now) now.addEventListener("click", () => press(now, {op: "run"}));
      return h("div", {class: "nt-foot"}, time, at.links.map((one) => (one.url ? h("a", {href: one.url, target: "_blank", rel: "noopener noreferrer", title: at.links_tip}, uiIcon("arrow-right", 14), one.label) : h("span", {title: at.links_tip}, one.label))), now, h("span", {class: "au-sp"}),
        h("span", {class: "nt-week", role: "group", "aria-label": at.days_tip}, at.days.map((one) => h("i", {class: "d-" + one.kind + (one.today ? " is-now" : ""), tabindex: "0", role: "img", title: one.tip, "aria-label": one.tip}))));
    }

    function paint(page) {
      const held = node.contains(document.activeElement) ? document.activeElement : null;
      const at = held && held.dataset.key ? [(held.closest(".nt-flow") || {dataset: {}}).dataset.flow, held.dataset.key] : null;
      if (held && held.type === "time") return;  // the person is typing a time: drawn again when they are done
      node.replaceChildren(crumb(), ...(page.empty ? [h("div", {class: "nt-top"}, h("div", null, h("h2", null, page.empty), h("p", null, page.empty_sub)))] : page.flows.map((flow) => block(flow, page.flows.length > 1))));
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
