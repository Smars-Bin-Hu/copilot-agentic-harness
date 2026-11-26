// One state of the board in the browser (1.9.x, interface 1.9 sections 3, 4, 5): the rows of the tasks, kept once, and the numbered changes that move them.
// Needs serve.js (SERVE.wire: the pairing wait and the header). Only a page the server sends with `core: "hub"` in its data does anything; a page saved as a file, or a board that
// runs the classic core, has no STORE: `STORE.on()` is false and no request is ever made. No view reads from it yet.
//   The outermost page opens POST /api/stream and reads lines. A line `ev` is taken only when its seq is the one held plus 1; an older one is dropped; a gap, `resync` or a new epoch
//   connects again. A stream that cannot open, breaks or is silent for 30 s changes to the long poll POST /api/state; the stream is tried again every 60 s.
//   A page in an iframe asks the outer page with postMessage and gets the lines the same way.
//   A pending item (the person did something, the server has not said yes) lives only here: it is in rows(), may fail with a reason, and goes when the real row with its cid arrives.
"use strict";

const STORE = (function () {
  const IDLE = 30000, RETRY = 60000, WAIT = 20, BACK = 5000, LINE = 1 << 20, TOPICS = ["rows", "acts"];
  let on = false, framed = false, epoch = "", seq = 0, link = "down";
  let byName = {}, order = [], meta = {}, pending = [];
  const watchers = [], actors = [], windows = [];
  let queued = false;

  // ---- what the page reads -------------------------------------------------------------------------------------------------------------------------------------------
  const rows = () => order.map((name) => byName[name]).filter(Boolean).concat(pending);
  const get = (name) => byName[name] || pending.find((item) => item.name === name) || null;
  const watch = (fn) => { if (typeof fn === "function") watchers.push(fn); };
  function changed() {
    if (queued) return;
    queued = true;
    const run = () => {
      queued = false;
      for (const fn of watchers.slice()) { try { fn(rows()); } catch (error) { if (typeof console !== "undefined") console.error(error); } }
    };
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(run); else setTimeout(run, 16);
  }
  function setLink(value) { if (value !== link) { link = value; if (!framed) send({t: "link", link}); changed(); } }

  // ---- pending items (4.3) -------------------------------------------------------------------------------------------------------------------------------------------
  function pend(item) {
    if (!on || !item || !item.cid) return;
    pending = pending.filter((one) => one.cid !== item.cid);
    pending.push(Object.assign({}, item, {pending: true, state: "sending"}));
    changed();
  }
  function fail(cid, why, more) {
    const item = pending.find((one) => one.cid === cid);
    if (!item) return;
    Object.assign(item, more || {}, {state: "failed", why: String(why || "")});
    changed();
  }
  function drop(cid) {
    const left = pending.filter((one) => one.cid !== cid);
    if (left.length === pending.length) return;
    pending = left;
    changed();
  }
  const settle = (list) => { const cids = new Set(list.map((row) => row && row.cid).filter(Boolean)); if (cids.size) pending = pending.filter((one) => !cids.has(one.cid)); };

  // ---- the numbers (section 5) ---------------------------------------------------------------------------------------------------------------------------------------
  function adopt(next, snap) {
    const other = Boolean(epoch) && next.epoch !== epoch;
    epoch = String(next.epoch || ""); seq = Number(next.seq) || 0;
    byName = {}; order = [];
    const given = (snap && snap.rows) || {};
    const names = Array.isArray(given) ? given.map((row) => row.name) : Object.keys(given);
    for (const name of snap && Array.isArray(snap.order) ? snap.order : names) { const row = Array.isArray(given) ? given.find((one) => one.name === name) : given[name]; if (row) { byName[name] = row; order.push(name); } }
    meta = {};
    for (const key of ["hidden", "making", "extra"]) if (snap && snap[key] !== undefined) meta[key] = snap[key];
    if (other) for (const item of pending) item.uncertain = true;  // another board process: what was sent may or may not have arrived
    settle(Object.values(byName));
    changed();
  }
  // true: taken, or harmless; false: a gap (the caller connects again)
  function apply(line) {
    if (line.topic === "acts" || (line.topic !== "rows" && line.cid)) { for (const fn of actors.slice()) { try { fn(line); } catch (error) { /* a listener must not stop the stream */ } } }
    if (line.topic === "rows") {
      const put = line.put || {};
      for (const name of Object.keys(put)) {
        if (!order.includes(name)) order.push(name);
        byName[name] = put[name];
      }
      for (const name of line.del || []) delete byName[name];
      if (Array.isArray(line.order)) order = line.order.slice(); else order = order.filter((name) => byName[name]);
      for (const key of ["hidden", "making"]) if (line[key] !== undefined) meta[key] = line[key];
      if (line.extra && typeof line.extra === "object") {
        meta.extra = Object.assign({}, meta.extra, line.extra);
        // The hub sends `hidden` and `making` inside `extra` (everything of a build but its rows); the views read them at the top, where the first snapshot puts them.
        // Without this a task being made in another tab never showed, and one that was done stayed "being created" until the stream connected again (slow copy, 2026-11-26). null: the key is gone.
        if (line.extra.hidden !== undefined) meta.hidden = line.extra.hidden === null ? 0 : line.extra.hidden;
        if (line.extra.making !== undefined) meta.making = Array.isArray(line.extra.making) ? line.extra.making : [];
      }
      settle(Object.values(put));
    }
    changed();
  }
  // One line of the stream, the long poll or the outer page. Returns "ok", "gap" or "drop".
  function take(line) {
    if (!line || typeof line !== "object") return "ok";
    if (line.t === "hello") {
      if (line.snap) {
        if (line.epoch === epoch && Number(line.seq) < seq) return "drop";  // an older picture never goes over a newer one
        adopt(line, line.snap);
      } else if (line.epoch !== epoch) return "gap";
      else if (Number(line.seq) < seq) return "gap";
      return "ok";
    }
    if (line.t === "link") { if (framed) { link = line.link === "poll" || line.link === "down" ? line.link : "stream"; changed(); } return "ok"; }
    if (line.t !== "ev") return "ok";
    const n = Number(line.seq);
    if (!(n > 0) || n <= seq) return "drop";
    if (n !== seq + 1) return "gap";
    seq = n;
    apply(line);
    return "ok";
  }

  // ---- the outer page hands lines to its iframes ---------------------------------------------------------------------------------------------------------------------
  function send(msg) {
    for (const win of windows.slice()) { try { win.postMessage({harness: "store", msg}, location.origin); } catch (error) { windows.splice(windows.indexOf(win), 1); } }
  }
  const hello = () => ({t: "hello", epoch, seq, snap: Object.assign({rows: byName, order: order.slice()}, meta)});
  const forward = (line, result) => { if (windows.length && result === "ok" && line.t === "ev") send(line); };

  // ---- the connection ------------------------------------------------------------------------------------------------------------------------------------------------
  let sgen = 0, pgen = 0, ctl = null, pctl = null, idle = null, retry = null, polling = false, again = 0, wanted = 0, hold = null;
  const body = (full) => ({topics: TOPICS, since: full ? 0 : seq, epoch: full ? "" : epoch});
  const stop = (c) => { try { if (c) c.abort(); } catch (error) { /* gone already */ } };

  function streamFailed(mine) {
    if (mine !== sgen) return;
    sgen++; clearTimeout(idle); stop(ctl);
    if (link === "stream") link = "down";
    startPoll();
    clearTimeout(retry); retry = setTimeout(openStream, RETRY);
    changed();
  }
  function openStream(full) {
    if (!on || framed || typeof fetch !== "function" || typeof SERVE === "undefined" || !SERVE.wire) { if (on && !framed) setLink("down"); return; }
    const mine = ++sgen;
    stop(ctl); clearTimeout(idle); clearTimeout(retry);
    ctl = typeof AbortController === "function" ? new AbortController() : null;
    const quiet = () => { clearTimeout(idle); idle = setTimeout(() => streamFailed(mine), IDLE); };
    const reconnect = (fullAgain) => {  // the protocol asks for it: at once, but not for ever
      if (++again > 5) return streamFailed(mine);
      sgen++; stop(ctl); clearTimeout(idle);
      openStream(fullAgain);
    };
    quiet();
    SERVE.wire("/api/stream", body(full), ctl ? ctl.signal : undefined).then((response) => {
      if (mine !== sgen) return;
      if (!response.ok || !response.body || !response.body.getReader) throw new Error("no stream");
      const reader = response.body.getReader(), decoder = new TextDecoder();
      let buffer = "";
      const handle = (text) => {
        let line;
        try { line = JSON.parse(text); } catch (error) { return true; }  // one bad line is one bad item
        if (line && line.t === "resync") { reconnect(true); return false; }
        const result = take(line);
        if (result === "gap") { reconnect(line.t === "hello" && line.epoch !== epoch); return false; }
        if (line && line.t === "hello") { again = 0; polling = false; pgen++; stop(pctl); clearTimeout(retry); setLink("stream"); if (windows.length) send(hello()); }
        else if (line && line.t === "ev" && result === "ok") again = 0;
        forward(line, result);
        return true;
      };
      const pump = () => reader.read().then((chunk) => {
        if (mine !== sgen) { try { reader.cancel(); } catch (error) { /* gone */ } return; }
        if (chunk.done) return streamFailed(mine);
        quiet();
        buffer += decoder.decode(chunk.value, {stream: true});
        if (buffer.length > LINE && buffer.indexOf("\n") < 0) return streamFailed(mine);
        let at;
        while ((at = buffer.indexOf("\n")) >= 0) {
          const text = buffer.slice(0, at); buffer = buffer.slice(at + 1);
          if (text.trim() && !handle(text)) return;
        }
        return pump();
      });
      return pump();
    }).catch(() => streamFailed(mine));
  }

  function startPoll() {
    if (polling || framed) return;
    polling = true;
    const mine = ++pgen;
    if (link !== "stream") setLink("poll");
    let full = false;
    const round = () => {
      if (mine !== pgen || !polling) return;
      pctl = typeof AbortController === "function" ? new AbortController() : null;
      const ask = Object.assign(body(full), {wait: WAIT});
      full = false;
      SERVE.wire("/api/state", ask, pctl ? pctl.signal : undefined).then((response) => response.json().then((data) => {
        if (mine !== pgen) return;
        if (!response.ok || !data || data.off) throw new Error("no answer");
        if (link === "down") setLink("poll");
        if (data.snap) { if (!(data.epoch === epoch && Number(data.seq) < seq)) adopt(data, data.snap); }
        else for (const line of data.events || []) {
          const result = take(Object.assign({t: "ev"}, line));
          if (result === "gap") { full = true; break; }
          forward(line, result);
        }
        round();
      })).catch(() => {
        if (mine !== pgen) return;
        setLink("down");
        setTimeout(round, BACK);
      });
    };
    round();
  }

  // ---- the page inside a frame ---------------------------------------------------------------------------------------------------------------------------------------
  function ask() {
    try { window.parent.postMessage({harness: "want", topics: TOPICS}, location.origin); } catch (error) { /* no outer page */ }
    if (++wanted < 10 && link === "down") hold = setTimeout(ask, 3000);
  }
  function listen() {
    if (typeof addEventListener !== "function") return;
    addEventListener("message", (event) => {
      const data = event.data;
      if (!data || typeof data !== "object" || (event.origin && event.origin !== location.origin)) return;
      if (framed && data.harness === "store" && event.source === window.parent) {
        const result = take(data.msg);
        if (data.msg && data.msg.t === "hello") { link = "stream"; clearTimeout(hold); }
        if (result === "gap") { wanted = 0; ask(); }
      } else if (!framed && data.harness === "want" && event.source && !windows.includes(event.source)) {
        windows.push(event.source);
        send(hello());
        event.source.postMessage({harness: "store", msg: {t: "link", link}}, location.origin);
      } else if (!framed && data.harness === "want") send(hello());
    });
  }

  function start(data) {
    if (on || !data || data.core !== "hub") return;
    on = true;
    try { framed = window.parent !== window; } catch (error) { framed = true; }
    epoch = String(data.epoch || ""); seq = Number(data.seq) || 0;
    if (Array.isArray(data.rows)) {
      for (const row of data.rows) { if (row && row.name) { byName[row.name] = row; order.push(row.name); } }
      for (const key of ["hidden", "making"]) if (data[key] !== undefined) meta[key] = data[key];
    }
    listen();
    if (framed) ask(); else openStream(false);
    changed();
  }

  return {start, on: () => on, rows, get, watch, link: () => link, pend, fail, drop, meta: () => meta, epoch: () => epoch, seq: () => seq, onActs: (fn) => { if (typeof fn === "function") actors.push(fn); }};
})();
