// Settings, Automation: the flows of the company (company/flows/), one block each: a pick On | Off, what it does, its steps with a dot each, its latest run and what may be done now.
// Needs common.js (h, t), serve.js (SERVE), store.js (STORE), actions.js (ACTIONS), wizard.js (WIZARD.seg). Every word comes ready from Python (flowpage.py, `/api/flows`) and is set as text, never as markup.
"use strict";

const FLOWS = (function () {
  let heard = null;  // what the block that is shown does with the number of the flows
  // The board's stream says when a flow moved (`flows` of the Super topic): no timer here.
  if (typeof STORE !== "undefined") STORE.onSide((topic, data) => { if (heard && topic === "super" && data && data.flows !== undefined) heard(data.flows); });

  // `live()`: is the place still shown? The node stays hidden when this board has no flows to speak of.
  function part(live) {
    const box = h("section", {class: "fl-part", "data-part": "flows", hidden: ""});
    let rev = null;
    const read = () => SERVE.post("/api/flows", {}).then((page) => { if (live() && page && page.flows) paint(page); });

    function block(flow) {
      const said = h("p", {class: "wz-err", role: "alert", hidden: ""});
      const act = (op) => { said.hidden = true; return ACTIONS.call("/api/flows/act", {name: flow.name, op}).then((answer) => { if (answer && answer.ok === false) throw new Error(answer.text || answer.why); return read(); }); };
      const refuse = (error) => { said.textContent = String((error && error.message) || error); said.hidden = false; };
      const pick = WIZARD.seg(flow.label, [true, false], flow.on, (on) => t(on ? "ui.brain.opt.onword" : "ui.brain.opt.offword"), (on) => act(on ? "allow" : "stop").catch((error) => { refuse(error); throw error; }));
      if (!flow.can) pick.firstChild.disabled = true;
      const buttons = flow.acts.map((one) => {
        const button = h("button", {type: "button", class: "wz-btn sm", title: one.tip, "data-op": one.op}, one.label);
        button.addEventListener("click", () => { button.disabled = true; act(one.op).catch((error) => { button.disabled = false; refuse(error); }); });
        return button;
      });
      const links = flow.links.map((one) => h("a", {class: "fl-link", href: one.url, target: "_blank", rel: "noopener noreferrer"}, one.label));
      return h("div", {class: "fl-flow", "data-flow": flow.name},
        h("div", {class: "fl-head"}, h("span", {class: "fl-title"}, flow.title), pick),
        flow.line ? h("p", {class: "fl-line"}, flow.line) : null,
        flow.note ? h("p", {class: "fl-note" + (flow.hot ? " hot" : "")}, flow.note) : null,
        flow.steps.length ? h("ol", {class: "fl-steps"}, flow.steps.map((step) => h("li", {class: "fl-step", tabindex: "0", title: step.tip}, h("i", {class: "ev-dot " + step.dot, "aria-hidden": "true"}), step.name))) : null,
        flow.state ? h("p", {class: "fl-state" + (flow.state.dot === "bad" ? " bad" : ""), title: flow.state.tip || null}, flow.state.words) : null,
        flow.state && flow.state.tip ? h("p", {class: "fl-detail"}, flow.state.tip) : null,
        buttons.length || links.length ? h("div", {class: "fl-acts"}, buttons, links) : null, said);
    }

    function paint(page) {
      const focus = box.contains(document.activeElement) ? document.activeElement : null;
      const at = focus ? {flow: (focus.closest(".fl-flow") || {dataset: {}}).dataset.flow, op: focus.dataset.op} : null;
      box.hidden = false;
      box.replaceChildren(h("h4", {class: "st-h4", title: page.tip}, page.title), ...(page.empty ? [h("p", {class: "fl-line"}, page.empty)] : page.flows.map(block)));
      if (at && at.op) { const back = [...box.querySelectorAll(".fl-flow")].find((one) => one.dataset.flow === at.flow); const button = back && back.querySelector("button[data-op=\"" + at.op + "\"]"); if (button) button.focus(); }
    }
    heard = (now) => { if (!live()) { heard = null; return; } if (now !== rev) { rev = now; read().catch(() => {}); } };
    read().catch(() => { /* no flows on this board: nothing is shown */ });
    return box;
  }
  return {part};
})();
