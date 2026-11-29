// What the super agent view draws around an answer (super agent rework, step 9): the rows of what the board did for the person ("did"), the line "pressing 2 / 3..." while it acts,
// the small mark under an answer (who answered and what it cost), "N more tasks were not in this report", the candidate buttons when a name fits more than one task, the words
// typed while it answered (queued, with an undo), and the quick button "who waits for me" (answered by the page from its own data, no call, no Credits).
// super.js calls it at a few fixed places (see `bind`); this file owns everything it draws. It starts no timer of its own and asks the server only when the person presses.
// Needs common.js (h, t), serve.js, store.js, actions.js, intent.js; loaded before super.js.
"use strict";

const SUPERFEED = (function () {
  let ctx = null;  // what super.js hands over once: see `bind`

  // super.js calls this once, in `create`, with:
  //   rich(text) -> Node          the view's own drawing of message text
  //   ask(body, label)            send to the super agent as the input does (`label`: the words shown in the person's bubble)
  //   add(node, mine)             put a row into the thread (`mine`: the person's side)
  //   data() -> object            the last `/api/super` view (items, mates, ...), as `apply` got it
  //   talk() -> object | null     the last talk (`state`, `acting`, `accounts`, `messages`, ...)
  //   front(task)                 open a task (the board's own way)
  function bind(given) { ctx = given || null; }

  // An agent message is drawn: the node to put under its text and its proposal card, or null. Called once per message.
  function under(message) { return null; }

  // A message super.js has already drawn came again (its proposals got `auto` / `did`, a mark changed): draw it again in place. Called for every agent message of every talk.
  function refresh(message) {}

  // A "you" message of the talk. True: this file drew it (a queued one), super.js does not. False: super.js draws it as before.
  function you(message) { return false; }

  // The talk was merged (all its messages are known): what this file drew may go (a queued message that was sent or taken back), the "pressing" line may change.
  function settle(talk) {}

  // Extra quick buttons for the row above the input, made once.
  function quick() { return []; }

  return {bind, under, refresh, you, settle, quick};
})();
