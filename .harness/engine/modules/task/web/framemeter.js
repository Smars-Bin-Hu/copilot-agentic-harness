// The frame check (1.9.5): open any page of the board with `?perf=1` at the end of its address and a small panel measures how smoothly this computer draws it. Start scrolls the
// view that scrolls the most and moves a pointer over the page for 10 s (move your own mouse too: only a real pointer starts the hover effects), counts the time between two drawn frames
// (requestAnimationFrame) and shows the median (p50), the slow end (p95) and how many frames took more than 50 ms. Nothing is sent anywhere. Without the parameter this file does nothing.
"use strict";

const FRAMES = (function () {
  const SECONDS = 10;
  const SLOW_MS = 50;
  const SPEED = 700;  // px per second of the scrolling
  let panel = null;
  let running = false;

  const wanted = () => new URLSearchParams(window.location.search).get("perf") === "1";

  // The element that scrolls the most (the list, the Live stream...), else the page itself.
  function scroller() {
    let best = document.scrollingElement || document.documentElement;
    let most = best.scrollHeight - best.clientHeight;
    for (const node of document.body.querySelectorAll("*")) {
      const room = node.scrollHeight - node.clientHeight;
      if (room <= most || node.clientHeight < 120) continue;
      const overflow = window.getComputedStyle(node).overflowY;
      if (overflow === "auto" || overflow === "scroll") {
        best = node;
        most = room;
      }
    }
    return best;
  }

  const rank = (sorted, share) => sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * share))];
  const ms = (value) => (Math.round(value * 10) / 10).toFixed(1);

  function summary(deltas) {
    const sorted = deltas.slice().sort((a, b) => a - b);
    if (!sorted.length) return null;
    return {frames: sorted.length, p50: rank(sorted, 0.5), p95: rank(sorted, 0.95), slow: sorted.filter((value) => value > SLOW_MS).length};
  }

  function shake(x, y) {
    const target = document.elementFromPoint(x, y) || document.body;
    for (const type of ["pointermove", "mousemove"]) target.dispatchEvent(new MouseEvent(type, {bubbles: true, clientX: x, clientY: y}));
  }

  function run(show) {
    if (running) return;
    running = true;
    const area = scroller();
    const room = Math.max(0, area.scrollHeight - area.clientHeight);
    const from = area.scrollTop;
    const deltas = [];
    let began = null;
    let last = null;
    const tick = (now) => {
      if (began === null) began = now;
      if (last !== null) deltas.push(now - last);
      last = now;
      const seconds = (now - began) / 1000;
      if (room) {
        const along = (seconds * SPEED) % (2 * room);
        area.scrollTop = along < room ? along : 2 * room - along;
      }
      const w = window.innerWidth, v = window.innerHeight;
      shake(w / 2 + Math.cos(seconds * 2) * w * 0.35, v / 2 + Math.sin(seconds * 3) * v * 0.35);
      if (seconds >= SECONDS) {
        area.scrollTop = from;
        running = false;
        show({done: summary(deltas), scrolled: room > 0});
        return;
      }
      show({left: Math.ceil(SECONDS - seconds)});
      window.requestAnimationFrame(tick);
    };
    window.requestAnimationFrame(tick);
  }

  function draw(state) {
    const lines = [h("b", {}, t("ui.frames.title"))];
    if (state.left !== undefined) {
      lines.push(h("span", {}, t("ui.frames.running", {left: state.left})));
    } else {
      if (state.done) {
        lines.push(h("span", {class: "pfm-n"}, t("ui.frames.p50", {ms: ms(state.done.p50)})), h("span", {class: "pfm-n"}, t("ui.frames.p95", {ms: ms(state.done.p95)})), h("span", {class: "pfm-n"}, t("ui.frames.slow", {slow: state.done.slow, frames: state.done.frames, limit: SLOW_MS})));
        if (!state.scrolled) lines.push(h("span", {class: "pfm-note"}, t("ui.frames.noscroll")));
      } else {
        lines.push(h("span", {class: "pfm-note"}, t("ui.frames.hint", {seconds: SECONDS})));
      }
      const start = h("button", {type: "button", class: "pfm-go"}, state.done ? t("ui.frames.again") : t("ui.frames.start"));
      start.addEventListener("click", () => run(draw));
      lines.push(start);
    }
    panel.replaceChildren(...lines);
  }

  function open() {
    panel = h("div", {class: "pfm", role: "status"});
    document.body.append(panel);
    draw({});
  }

  if (wanted()) open();
  return {summary};
})();
