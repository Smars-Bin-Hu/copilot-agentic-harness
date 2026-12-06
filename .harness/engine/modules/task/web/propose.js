// A task the agent proposes (1.9.10, `harness task propose`): the card that asks the person, on the Live tab of the task page (desk.js) and in the Super view (super.js). Needs common.js and serve.js.
// The card shows "New task?", the name of the proposed task (the code font), its kind, "takes this task's conclusions" when the agent asked for them, the first message, Details (why a task of its
// own; Super shows that line on the card), Dismiss and Start. Start and Dismiss are the board's own: `/api/propose/start` makes the chat the New task flow makes, with these words as the person's
// first message; `/api/propose/dismiss` tells the agent at its next prompt. Both go to the paired browser only; a refusal (VS Code not ready, the name taken meanwhile) shows under the card and the card stays.
"use strict";

const PROPOSE = (function () {
  const BUSY = new Set();  // proposal ids whose Start or Dismiss is on its way: a card drawn again meanwhile keeps its buttons off
  const OPEN = new Set();  // the cards whose Details are open, kept when the card is drawn again
  const BAD = new Map();   // proposal id -> the refusal of the last press, shown under the buttons

  const kindWord = (kind) => (kind ? t("ui.form.kind." + kind) : "");
  const chip = (kind) => (kind ? h("span", {class: "pr-kind", title: kind}, kindWord(kind)) : null);

  // The name, the kind and where it starts from, then the first message: the words of a card in both places.
  function words(one, where) {
    const from = one.from ? h("span", {class: "pr-from"}, where === "super" ? t("super.propose.from", {task: one.from}) : t("desk.propose.from")) : null;
    return [h("div", {class: "pr-head"}, h("b", {class: "pr-name", title: one.name}, one.name), chip(one.kind), from), h("div", {class: "pr-text"}, one.text)];
  }

  // Start and Dismiss. `done(kind)` is called when the board has answered (kind: start or dismiss). The reason of a refusal goes into `said`.
  function buttons(task, one, done, said) {
    const off = BUSY.has(one.id);
    const start = h("button", {type: "button", class: "act big primary pr-start", "data-act": "propose-start", title: t("desk.propose.start.tip"), disabled: off ? "disabled" : null}, off ? t("desk.propose.working") : t("desk.propose.start"));
    const dismiss = h("button", {type: "button", class: "act big pr-dismiss", "data-act": "propose-dismiss", title: t("desk.propose.dismiss.tip"), disabled: off ? "disabled" : null}, t("desk.propose.dismiss"));
    const press = (kind, button) => {
      if (BUSY.has(one.id)) return;
      BUSY.add(one.id);
      BAD.delete(one.id);
      start.disabled = dismiss.disabled = true;
      if (kind === "start") start.textContent = t("desk.propose.working");
      said.replaceChildren();
      SERVE.post(kind === "start" ? "/api/propose/start" : "/api/propose/dismiss", {task, id: one.id}).then(() => {
        BUSY.delete(one.id);
        if (typeof done === "function") done(kind);
      }, (error) => {
        BUSY.delete(one.id);
        BAD.set(one.id, (error && error.message) || String(error));
        start.disabled = dismiss.disabled = false;
        start.textContent = t("desk.propose.start");
        said.replaceChildren(...SERVE.reasons(BAD.get(one.id)));
      });
    };
    start.addEventListener("click", () => press("start", start));
    dismiss.addEventListener("click", () => press("dismiss", dismiss));
    if (BAD.has(one.id)) said.replaceChildren(...SERVE.reasons(BAD.get(one.id)));
    return [start, dismiss];
  }

  // The card of the task page's Live tab: the same build as the cards that wait for the person (`tk-need strong tk-one`).
  function card(one, ctx) {
    const said = h("div", {class: "bad pr-bad"});
    const open = OPEN.has(one.id);
    const more = one.why ? h("button", {type: "button", class: "act tk-det-b pr-more", "aria-expanded": String(open)}, t("desk.propose.details")) : null;
    const box = one.why ? h("div", {class: "tk-det pr-why", hidden: open ? null : ""}, h("p", {class: "tk-need-p"}, t("desk.propose.why", {why: one.why}))) : null;
    if (more) more.addEventListener("click", () => { const now = box.hidden; box.hidden = !now; more.setAttribute("aria-expanded", String(now)); if (now) OPEN.add(one.id); else OPEN.delete(one.id); });
    const [start, dismiss] = buttons(ctx.task, one, ctx.done, said);
    return h("section", {class: "tk-need strong tk-one tk-propose", "data-action": "propose", "data-proposal": one.id},
      h("div", {class: "tk-one-row"},
        h("div", {class: "tk-one-s pr-body"}, h("span", {class: "pr-label"}, t("desk.propose.label")), ...words(one, "desk")),
        h("div", {class: "tk-one-go"}, more, dismiss, start)),
      box, said);
  }

  return {card, words, buttons};
})();
