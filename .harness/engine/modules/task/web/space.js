// The Enter screen's 3D space (1.6.19, B89; since 1.9.5 on the Enter screen only): the stage (#sp) with a floor grid, a horizon and two layers of dust. The look is in space.css.
// The board, the task page and Super have no stage (1.9.5): the stage is shown, and moves, only while the Enter screen is open (`html.en-open`).
// The world turns with the pointer: +-8 deg. Two smoothing steps make it glide, never overshoot, never jitter (about 1.4 s to follow, about 4 s
// to come back to the centre once the pointer has left). One requestAnimationFrame, and only the transform of #sp-world changes. The loop stops when the angles have settled, when the page is hidden, in Lite,
// under reduced motion, when the motion switch of the settings is off and when the Enter screen is not open. Panels, rows and text are not in the stage: they never move.
// While it moves the frame time is measured. When it stays poor for a few seconds, a small note offers Lite once per page (not while the wizard or Settings is open; "Not now" keeps it away 30 days). It never switches by itself.
// The Enter screen (enter.js) has its own loop while it is open: it calls SPACE.step() each frame instead, so there is still one frame callback, and tilts its wordmark with SPACE.ax / SPACE.ay.
"use strict";

const SPACE = (function () {
  const root = document.documentElement;
  const reduceQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const memory = {};
  const keep = {
    get(name) { try { const value = localStorage.getItem(name); return value === null ? (name in memory ? memory[name] : null) : value; } catch (error) { return name in memory ? memory[name] : null; } },
    set(name, value) { memory[name] = value; try { localStorage.setItem(name, value); } catch (error) { /* kept in memory only */ } },
  };
  const MOTION = "harness.motion";  // "0": off. Anything else: on (the default).
  const ASKED = "harness.slow.asked";  // the time (ms) "Not now" was pressed on the note about slow motion: not offered again for 30 days (1.8.32; before, a "1" for good)
  const SNOOZE = 30 * 24 * 3600 * 1000;

  // ---------- the stage ----------
  const div = (id, cls) => { const node = document.createElement("div"); if (id) node.id = id; if (cls) node.className = cls; return node; };
  const stage = div("sp"), world = div("sp-world");
  stage.setAttribute("aria-hidden", "true");
  const dust = [div("sp-d1", "sp-dust"), div("sp-d2", "sp-dust")];
  world.append(div("sp-studio"), div("sp-grid"), div("sp-horizon"), ...dust);
  stage.append(world);
  document.body.prepend(stage);

  // Fine dust: many tiny soft dots in one background each, made once with a fixed seed (the same every time, so a still of the page can be compared).
  (function () {
    let seed = 7;
    const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
    function paint(node, count, size, alpha) {
      const parts = [];
      for (let i = 0; i < count; i++) {
        const s = (size * (.6 + rnd() * .9)).toFixed(1);
        parts.push("radial-gradient(" + s + "px " + s + "px at " + (rnd() * 100).toFixed(1) + "% " + (rnd() * 100).toFixed(1) + "%,rgba(var(--sp-rgb)," + (alpha * (.5 + rnd() * .5)).toFixed(2) + ") 0,rgba(var(--sp-rgb),0) 100%)");
      }
      node.style.backgroundImage = parts.join(",");
    }
    paint(dust[0], 84, 3.4, .75);
    paint(dust[1], 34, 5.2, .8);
  })();

  // ---------- the angles ----------
  const S = {ax: 0, ay: 0, sx: 0, sy: 0, tx: 0, ty: 0, raf: 0, leaving: false, hosted: null, onTilt: null, frame: 0};
  const reduced = () => Boolean(reduceQuery && reduceQuery.matches);
  const motionChosen = () => keep.get(MOTION) !== "0";
  const lite = () => root.classList.contains("lite");
  const entered = () => root.classList.contains("en-open");
  const on = () => motionChosen() && !lite() && !reduced() && entered();  // the stage turns on the Enter screen only
  const max = () => (entered() ? 8 : 4);
  function sync() { root.classList.toggle("sp-still", !on()); }

  function apply() {
    world.style.transform = "rotateX(" + S.ax.toFixed(3) + "deg) rotateY(" + S.ay.toFixed(3) + "deg)";
    if (S.onTilt) S.onTilt();
  }
  // One step towards the target. Returns whether it still moves. `now` (a frame time) feeds the frame-rate check.
  function step(now) {
    const rate = S.leaving ? .03 : .06;
    S.sx += (S.tx - S.sx) * rate; S.sy += (S.ty - S.sy) * rate; S.ax += (S.sx - S.ax) * rate; S.ay += (S.sy - S.ay) * rate;
    const moving = Math.abs(S.tx - S.ax) > .01 || Math.abs(S.ty - S.ay) > .01 || Math.abs(S.sx - S.ax) > .004 || Math.abs(S.sy - S.ay) > .004;
    if (!moving) { S.ax = S.sx = S.tx; S.ay = S.sy = S.ty; }
    apply();
    measure(moving ? now : 0);
    return moving;
  }
  function tick(now) {
    S.raf = 0;
    if (!on() || document.hidden) { measure(0); return; }
    if (step(now)) S.raf = requestAnimationFrame(tick);
  }
  function kick() {
    if (!on() || document.hidden || S.raf) return;
    if (S.hosted && S.hosted()) return;  // the Enter screen's loop is running a frame: it calls step() itself
    S.raf = requestAnimationFrame(tick);
  }
  function stop() {
    cancelAnimationFrame(S.raf); S.raf = 0; measure(0);
  }
  function reset() {
    stop();
    S.ax = S.ay = S.sx = S.sy = S.tx = S.ty = 0;
    world.style.transform = "";
    if (S.onTilt) S.onTilt();
  }
  function set(ax, ay, immediately) {  // for a still of the page (tests and screenshots) and for a script: the target angles
    S.tx = ax; S.ty = ay;
    if (immediately) { S.ax = S.sx = ax; S.ay = S.sy = ay; apply(); } else kick();
  }

  document.addEventListener("pointermove", (event) => {
    if (!on() || event.pointerType === "touch") return;
    const m = max();
    S.leaving = false;
    S.tx = -(event.clientY / innerHeight - .5) * 2 * m; S.ty = (event.clientX / innerWidth - .5) * 2 * m;
    kick();
  });
  root.addEventListener("mouseleave", () => { S.leaving = true; S.tx = S.ty = 0; kick(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) stop(); else kick(); });

  // ---------- the frame rate ----------
  // Only frames of the moving background count, and only the time between two frames in a row (a gap over 250 ms is a pause, not a slow frame). After 4 s of moving, when more than
  // 60 in 100 of those frames took longer than 34 ms (below 30 per second), the page offers Lite once. The check starts again every 4 s of moving.
  const F = {last: 0, n: 0, slow: 0, time: 0};
  function measure(now) {
    if (!now) { F.last = 0; return; }
    if (F.last && now > F.last && now - F.last < 250) {
      const dt = now - F.last;
      F.n++; F.time += dt; if (dt > 34) F.slow++;
      if (F.time >= 4000) {
        const poor = F.n > 20 && F.slow / F.n > .6;
        F.n = F.slow = F.time = 0;
        if (poor) offer();
      }
    }
    F.last = now;
  }
  let note = null, asked = false;
  const snoozed = () => { const at = Number(keep.get(ASKED)); return at > 1 && Date.now() - at < SNOOZE && at <= Date.now() + 60000; };
  // Not while the setup wizard runs, the Settings window or any dialog is open (1.8.32): the note would sit on top of what the person is doing. The check goes on, so it may come later.
  // Not on the first visit of this browser to the Enter screen either (1.8.32): enter.js sets `harness.enter.visited` once it is open, and this script loads first, so the key is read now.
  const firstVisit = (() => { try { return localStorage.getItem("harness.enter.visited") !== "1"; } catch (error) { return true; } })();
  const busy = () => document.body.classList.contains("wz-doc") || Boolean(document.querySelector(".wz-top")) || (typeof SETTINGS !== "undefined" && SETTINGS.isOpen()) || document.body.classList.contains("has-dialog");  // a dialog (New task ...) is open: the note would sit over its buttons (F9)
  function offer() {
    if (asked || note || firstVisit || lite() || !on() || snoozed() || busy() || typeof harnessTheme === "undefined" || typeof t !== "function") return;
    asked = true;
    const go = h("button", {type: "button", class: "go"}, t("board.space.slow.lite"));
    const no = h("button", {type: "button"}, t("board.space.slow.keep"));
    note = h("div", {class: "sp-slow", role: "status"}, h("p", null, t("board.space.slow")), h("div", {class: "row"}, no, go));
    document.body.append(note);
    const close = () => { note.remove(); note = null; };
    // Settings or the wizard opens while the note is up (1.8.32): it goes away, and may be offered again later (not asked, not snoozed). A timer chain, not an interval.
    const watch = () => { if (!note) return; if (busy()) { close(); asked = false; return; } setTimeout(watch, 300); };
    setTimeout(watch, 300);
    go.addEventListener("click", () => { harnessTheme.setLite(true); close(); });
    no.addEventListener("click", () => { keep.set(ASKED, String(Date.now())); close(); });
  }

  // ---------- the switch ----------
  // The motion switch of the settings panel (shell.js puts it in): the Enter screen's background moves with the pointer, or stays still. Disabled in Lite and under reduced motion.
  let motionBox = null, motionNode = null;
  function section() {
    if (motionBox) return motionBox;
    motionNode = h("input", {type: "checkbox"});
    motionBox = h("div", {class: "sp-bg"}, h("label", {class: "sp-check"}, motionNode, h("span", null, t("board.space.motion"))), h("p", {class: "sp-note"}, t("board.space.motion.hint")));
    motionNode.addEventListener("change", () => setMotion(motionNode.checked));
    mark();
    return motionBox;
  }
  function mark() { if (motionNode) { motionNode.checked = motionChosen(); motionNode.disabled = lite() || reduced(); } }
  function setMotion(value) {
    keep.set(MOTION, value ? "1" : "0");
    sync(); mark();
    if (!on()) reset(); else kick();
  }
  // Lite is the class `lite` on <html> (theme.js): the stage follows it, whoever switched it.
  if (window.MutationObserver) new MutationObserver(() => { sync(); mark(); if (!on()) reset(); else kick(); }).observe(root, {attributes: true, attributeFilter: ["class"]});
  if (reduceQuery && reduceQuery.addEventListener) reduceQuery.addEventListener("change", () => { sync(); if (!on()) reset(); });
  sync();

  // A still for a test or a screenshot: #tilt=4,-4 puts the world at those angles (it stays: no pointer, no motion).
  (function () {
    const found = /[#&]tilt=(-?[\d.]+),(-?[\d.]+)/.exec(location.hash || "");
    if (found) set(parseFloat(found[1]) || 0, parseFloat(found[2]) || 0, true);
  })();

  Object.assign(S, {step, kick, stop, reset, set, setMotion, section, mark, on, motion: motionChosen, still: () => !on(), reduced, offer, frames: F});
  return S;
})();
