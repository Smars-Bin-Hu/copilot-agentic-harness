// One way to run an action of the page (1.9.x, interface 1.9 section 3.4 and 4.3). Needs serve.js and store.js.
// ACTIONS.run({path, body, pending}) gives the call a cid, puts the pending item in STORE at once, posts, and turns the item to "failed" with the reason the server gave when the answer is an
// error (or when an `acts` event says failed). A real row with the same cid replaces the item. With STORE off (a classic board, a file) it only posts: the same call works in both modes.
"use strict";

const ACTIONS = (function () {
  const hex = () => {
    let out = "";
    if (typeof crypto !== "undefined" && crypto.getRandomValues) for (const n of crypto.getRandomValues(new Uint8Array(8))) out += (n < 16 ? "0" : "") + n.toString(16);
    while (out.length < 16) out += Math.floor(Math.random() * 16).toString(16);
    return out.slice(0, 16);
  };

  // The server's own word on an action: failed (the item stays, red, with its reason); done (the real row comes by itself and takes the place).
  if (typeof STORE !== "undefined") STORE.onActs((event) => { if (event.cid && event.state === "failed") STORE.fail(event.cid, event.why, event.fallback ? {fallback: event.fallback} : null); });

  function run(call) {
    const live = typeof STORE !== "undefined" && STORE.on();
    const cid = "c-" + hex();
    if (live && call.pending) STORE.pend(Object.assign({}, call.pending, {cid}));
    return SERVE.post(call.path, live ? Object.assign({}, call.body, {cid}) : call.body).catch((error) => {
      if (live) STORE.fail(cid, error && error.message, error && error.data && error.data.fallback ? {fallback: error.data.fallback} : null);
      throw error;
    });
  }
  return {run};
})();
