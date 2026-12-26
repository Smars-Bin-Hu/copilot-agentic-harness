// A task the agent proposes (1.9.10, `harness task propose`): the card that asks the person, on the Live tab of the task page (desk.js) and in the Super view (super.js). Needs common.js and serve.js.
// The card shows "New task?", the name of the proposed task (the code font), its kind, "takes this task's conclusions" when the agent asked for them, the first message, Details (why a task of its
// own; Super shows that line on the card), Dismiss and Start. Start and Dismiss are the board's own: `/api/propose/start` makes the chat the New task flow makes, with these words as the person's
// first message; `/api/propose/dismiss` tells the agent at its next prompt. Both go to the paired browser only; a refusal (VS Code not ready, the name taken meanwhile) shows under the card and the card stays.
"use strict";

const PROPOSE = (function () {
  const BUSY = new Set();  // proposal ids whose Start or Dismiss is on its way: a card drawn again meanwhile keeps its buttons off
  const OPEN = new Set();  // the cards whose Details are open, kept when the card is drawn again
  const BAD = new Map();   // proposal id -> the refusal of the last press, shown under the buttons
  // D3 (W3-13): Dismiss does not post at once. The row is one quiet line "Dismissed · Undo" for DISMISS_WAIT ms, then the post goes. The pending dismisses live here, outside the DOM, keyed by the
  // proposal id: a redraw of the list draws the quiet line again and never a second post. `back()` puts the row as it was drawn; `fail(message)` does that and shows the refusal. The page going
  // away (pagehide, hidden) posts every pending one at once.
  const DISMISS_WAIT = 5000;
  const PENDING = new Map();  // proposal id -> {task, done, timer, back, fail}

  const kindWord = (kind) => (kind ? t("ui.form.kind." + kind) : "");
  const chip = (kind) => (kind ? h("span", {class: "pr-kind", title: kind}, kindWord(kind)) : null);

  // The name, the kind and where it starts from, then the first message: the words of a card in both places.
  function words(one, where) {
    const from = one.origin ? h("span", {class: "pr-from", title: one.origin_tip}, one.origin)
      : one.from ? h("span", {class: "pr-from"}, where === "super" ? t("super.propose.from", {task: one.from}) : t("desk.propose.from")) : null;
    return [h("div", {class: "pr-head"}, h("b", {class: "pr-name", title: one.name}, one.name), chip(one.kind), from), MDLITE.fill(h("div", {class: "pr-text"}), one.text, one.blocks)];
  }

  const quiet = (one) => {
    const undo = h("button", {type: "button", class: "act pr-undo", "data-act": "propose-undo"}, t("desk.propose.undo"));
    undo.addEventListener("click", () => unhold(one.id));
    return h("div", {class: "pr-quiet", role: "status"}, h("span", null, t("desk.propose.dismissed")), " \u00b7 ", undo);
  };
  // Draws the quiet line for a pending dismiss of this drawing: in place of `home` (the whole card) when there is one, else instead of the buttons (the line goes into `said`). Returns the line.
  function paint(entry, one, start, dismiss, said, home) {
    const line = quiet(one);
    if (home) {
      if (home.isConnected) home.replaceWith(line);
      entry.back = () => line.replaceWith(home);
    } else {
      start.hidden = dismiss.hidden = true;
      said.replaceChildren(line);
      entry.back = () => { start.hidden = dismiss.hidden = false; said.replaceChildren(); };
    }
    entry.fail = (message) => { entry.back(); start.disabled = dismiss.disabled = false; said.replaceChildren(...SERVE.reasons(message)); };
    return line;
  }
  function unhold(id) {  // Undo: nothing was posted, the row comes back as drawn
    const entry = PENDING.get(id);
    if (!entry) return;
    clearTimeout(entry.timer);
    PENDING.delete(id);
    entry.back();
  }
  function release(id) {  // the time is up, or the page goes: the one post (the same call and body as ever), once
    const entry = PENDING.get(id);
    if (!entry) return;
    clearTimeout(entry.timer);
    PENDING.delete(id);
    BUSY.add(id);
    SERVE.post("/api/propose/dismiss", {task: entry.task, id}).then(() => {
      BUSY.delete(id);
      if (typeof entry.done === "function") entry.done("dismiss");
    }, (error) => {
      BUSY.delete(id);
      BAD.set(id, (error && error.message) || String(error));
      entry.fail(BAD.get(id));
    });
  }
  const releaseAll = () => { for (const id of Array.from(PENDING.keys())) release(id); };
  if (typeof addEventListener === "function") addEventListener("pagehide", releaseAll);
  if (typeof document !== "undefined" && document.addEventListener) document.addEventListener("visibilitychange", () => { if (document.hidden) releaseAll(); });

  // Start and Dismiss. `done(kind)` is called when the board has answered (kind: start or dismiss). The reason of a refusal goes into `said`.
  // `row` (optional) gives the node the quiet line takes the place of (the card); without it the line takes the place of the buttons.
  function buttons(task, one, done, said, row) {
    const off = BUSY.has(one.id);
    const start = h("button", {type: "button", class: "act big primary pr-start", "data-act": "propose-start", title: t("desk.propose.start.tip"), disabled: off ? "disabled" : null}, off ? t("desk.propose.working") : t("desk.propose.start"));
    const dismiss = h("button", {type: "button", class: "act big pr-dismiss", "data-act": "propose-dismiss", title: t("desk.propose.dismiss.tip"), disabled: off ? "disabled" : null}, t("desk.propose.dismiss"));
    const press = (kind, button) => {
      if (BUSY.has(one.id) || PENDING.has(one.id)) return;
      if (kind === "dismiss") {
        BAD.delete(one.id);
        said.replaceChildren();
        const entry = {task, done, timer: setTimeout(() => release(one.id), DISMISS_WAIT), back() {}, fail() {}};
        PENDING.set(one.id, entry);
        paint(entry, one, start, dismiss, said, row ? row() : null);
        return;
      }
      BUSY.add(one.id);
      BAD.delete(one.id);
      start.disabled = dismiss.disabled = true;
      if (kind === "start") start.textContent = t("desk.propose.working");
      said.replaceChildren();
      SERVE.post("/api/propose/start", {task, id: one.id})  /* only Start comes here: a dismiss waits (release) */.then(() => {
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
    if (PENDING.has(one.id) && !row) paint(PENDING.get(one.id), one, start, dismiss, said, null);  // drawn again within the wait (Super)
    return [start, dismiss];
  }

  // The card of the task page's Live tab: the same build as the cards that wait for the person (`tk-need strong tk-one`).
  function card(one, ctx) {
    const said = h("div", {class: "bad pr-bad"});
    const open = OPEN.has(one.id);
    const more = one.why ? h("button", {type: "button", class: "act tk-det-b pr-more", "aria-expanded": String(open)}, t("desk.propose.details")) : null;
    const box = one.why ? h("div", {class: "tk-det pr-why", hidden: open ? null : ""}, h("p", {class: "tk-need-p"}, t("desk.propose.why", {why: one.why}))) : null;
    if (more) more.addEventListener("click", () => { const now = box.hidden; box.hidden = !now; more.setAttribute("aria-expanded", String(now)); if (now) OPEN.add(one.id); else OPEN.delete(one.id); });
    const [start, dismiss] = buttons(ctx.task, one, ctx.done, said, () => section);
    const section = h("section", {class: "tk-need strong tk-one tk-propose", "data-action": "propose", "data-proposal": one.id},
      h("div", {class: "tk-one-row"},
        h("div", {class: "tk-one-s pr-body"}, h("span", {class: "pr-label"}, t("desk.propose.label")), ...words(one, "desk")),
        h("div", {class: "tk-one-go"}, more, dismiss, start)),
      box, said);
    return PENDING.has(one.id) ? paint(PENDING.get(one.id), one, start, dismiss, said, section) : section;  // drawn again within the wait: the quiet line, not a second row
  }

  return {card, words, buttons};
})();
