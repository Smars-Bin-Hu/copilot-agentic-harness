// Task pages in tabs, one iframe of `/task/<name>?embed=1` each (1.8.36): what the workbench's Task pane and the board's task window (taskwin.js) share.
// A frame that is not shown is hidden, never destroyed or moved (a moved iframe reloads), so a tab switch is instant; a hidden frame asks nothing (common.js `unseen`) and looks again when it shows (`wake`).
// At most MAX frames stay loaded: past it, the one seen longest ago is unloaded and its tab stays, faded (`cold`); a click loads it again. `warm(name)` loads one page ahead (a hover), kept WARM_MS unless it is opened.
// 1.9: a closed tab does not destroy its loaded frame: it is parked (hidden, with the time) and opening the task again takes that frame back, no reload, and tells its page with `harness:reshown`. At most PARKED_MAX parked, counted inside MAX with the frames of open tabs; the one parked longest ago goes first, and a frame of an open tab never goes for a parked one.
// The caller gives the two nodes (the tab strip, the box of the frames) and the class prefix of its look (`wb` or `tw`: `<p>-tab`, `<p>-tab-n`, `<p>-tab-x`, `<p>-frame`).
// 1.9 front-end rework: `decorate(tab)` lets the caller draw a tab its own way (the task window's rail draws a robot avatar); `deselect()` leaves no task tab on (the pinned Super pane is shown).
// Needs common.js (h, t, spinner, shownName, stateTag), and store.js when the board runs the 1.9 core.
"use strict";

const TASKFRAMES = (function () {
  const MAX = 6;
  const WARM_MS = 20000;
  const PARKED_MAX = 4;
  const url = (name) => "/task/" + encodeURIComponent(name);

  // A hidden frame asked nothing: it looks again at once when it shows (common.js pollEvery listens to visibilitychange).
  // A parked frame is shown again: its page is told once (it looks again at once and says how old its numbers are).
  // Told after the caller has laid the frame out (as `wake`, and before it): at the moment of the call the window around the frame may still be hidden, and a page that takes itself for unseen asks nothing.
  function reshown(frame) { setTimeout(() => { try { frame.contentDocument.dispatchEvent(new Event("harness:reshown")); } catch (error) { /* not reachable: wake still makes it look */ } }, 0); }
  function wake(frame) { setTimeout(() => { try { frame.contentDocument.dispatchEvent(new Event("visibilitychange")); } catch (error) { /* not loaded yet: it asks on its next round */ } }, 0); }

  // options: {tabs, frames, prefix, changed(), closed(name), title(name)}
  function create(options) {
    const p = options.prefix;
    let tabs = [], active = "", warm = null, shown = true;
    let parked = [];  // {name, frame, at}, the one parked longest ago first
    const changed = () => { if (options.changed) options.changed(); };
    const find = (name) => tabs.find((tab) => tab.name === name) || null;

    // 1.9.x: with the store on, the overlay also tells the board's last known name and state of the task (the List's own state tag, common.js `stateTag`), so a click shows who it is at once; a change of the row while the page loads draws it again
    const stored = () => typeof STORE !== "undefined" && STORE.on();
    const waiting = new Set();
    function head(frame) {
      if (!frame.wait) return;
      const row = stored() ? STORE.get(frame.taskName) : null;
      const old = frame.wait.querySelector("." + p + "-wait-h");
      if (!row) { if (old) old.remove(); return; }
      const node = h("div", {class: p + "-wait-h"}, h("span", {class: p + "-wait-n"}, shownName(row)), stateTag(row, true));
      if (old) old.replaceWith(node); else frame.wait.prepend(node);
    }
    function settled(frame) { waiting.delete(frame); if (frame.wait) { frame.wait.remove(); frame.wait = null; } }
    if (typeof STORE !== "undefined" && STORE.on()) STORE.watch(() => { for (const frame of waiting) head(frame); });

    // F8: until the page of a frame has loaded, the board's turning circle shows over it (`<p>-wait`, shown only beside a frame that is not hidden): the first load of a task page can take many seconds on a slow computer
    function makeFrame(name) {
      const frame = h("iframe", {class: p + "-frame", src: url(name) + "?embed=1", "aria-label": options.title ? options.title(name) : name, hidden: ""});  // aria-label, not title: a title shows as a tooltip anywhere over the page
      frame.wait = h("div", {class: p + "-wait", role: "status", "aria-label": t("board.serve.working")}, spinner());
      frame.taskName = name;
      frame.addEventListener("load", () => { frame.loaded = true; settled(frame); });
      waiting.add(frame);
      head(frame);
      options.frames.append(frame, frame.wait);
      return frame;
    }
    function drop(frame) { settled(frame); frame.remove(); }
    // parking: only a frame whose page has loaded is worth keeping (one that never fired `load` failed or is still loading: it is dropped, and a reopen starts clean)
    function unpark(name) { const i = parked.findIndex((one) => one.name === name); return i < 0 ? null : parked.splice(i, 1)[0].frame; }
    function park(frame) {
      if (!frame.loaded) { drop(frame); return; }
      const old = unpark(frame.taskName);
      if (old) drop(old);
      frame.hidden = true;
      parked.push({name: frame.taskName, frame, at: Date.now()});
      while (parked.length > PARKED_MAX) drop(parked.shift().frame);
    }
    // a parked frame is taken back only while its document is still the task's page: one that navigated away (a link, the home page) or that cannot be read is dropped
    function still(frame) {
      try { return decodeURIComponent(frame.contentWindow.location.pathname) === decodeURIComponent(url(frame.taskName)); } catch (error) { return false; }
    }
    function load(tab) {
      if (tab.frame) return;
      let back = unpark(tab.name);
      if (back && !still(back)) { drop(back); back = null; }
      if (back) { tab.frame = back; back.retaken = true; } else if (warm && warm.name === tab.name) { tab.frame = warm.frame; clearTimeout(warm.timer); warm = null; } else tab.frame = makeFrame(tab.name);
      tab.node.classList.remove("cold");
      for (;;) {  // the frames of the other tabs and the parked ones are at most MAX - 1: the parked one longest ago goes first, a frame of an open tab only when none is parked
        const loaded = tabs.filter((one) => one.frame && one !== tab);
        if (loaded.length + parked.length < MAX) return;
        if (parked.length) { drop(parked.shift().frame); continue; }
        const oldest = loaded.sort((a, b) => a.seen - b.seen)[0];
        drop(oldest.frame);
        oldest.frame = null;
        oldest.node.classList.add("cold");
      }
    }
    function sync() {
      const one = find(active);
      if (one && shown) { load(one); one.seen = Date.now(); }
      for (const tab of tabs) {
        const on = tab === one;
        if (tab.frame) {
          const was = tab.frame.hidden;
          tab.frame.hidden = !on;
          if (on && was && shown) {
            if (tab.frame.retaken) { tab.frame.retaken = false; reshown(tab.frame); }
            wake(tab.frame);
          }
        }
        tab.node.classList.toggle("on", on);
        tab.label.setAttribute("aria-selected", on ? "true" : "false");
      }
      if (one) one.node.scrollIntoView({block: "nearest", inline: "nearest"});
      changed();
    }
    function close(name) {
      const tab = find(name);
      if (!tab) return;
      if (tab.frame) park(tab.frame);
      tab.node.remove();
      tabs = tabs.filter((one) => one !== tab);
      if (active === name) active = tabs.length ? tabs[tabs.length - 1].name : "";
      sync();
      if (options.closed) options.closed(name);
    }
    function add(name) {  // a tab with no frame yet
      const label = h("button", {type: "button", class: p + "-tab-n", role: "tab", title: name}, name);
      const x = h("button", {type: "button", class: p + "-tab-x", title: t("super.wb.task.tab.close"), "aria-label": t("super.wb.task.tab.close")}, "✕");
      const node = h("div", {class: p + "-tab cold"}, label, x);
      const tab = {name, frame: null, node, label, x, seen: 0};
      label.addEventListener("click", () => select(name));
      x.addEventListener("click", () => close(name));
      node.addEventListener("auxclick", (event) => { if (event.button === 1) { event.preventDefault(); close(name); } });  // the middle button closes, as in a browser
      tabs.push(tab);
      options.tabs.append(node);
      if (options.decorate) options.decorate(tab);
      return tab;
    }
    // `hash` (1.9 front-end rework, S10): the tab of the task page to show ("req", "plan"): a loaded page follows its hash, a page that loads starts there.
    function open(name, hash) {
      if (!find(name)) add(name);
      active = name;
      sync();
      const tab = find(name);
      if (!hash || !tab || !tab.frame) return;
      if (tab.frame.loaded) { try { tab.frame.contentWindow.location.hash = hash; } catch (error) { /* not reachable: the page stays where it is */ } }
      else tab.frame.src = url(name) + "?embed=1#" + encodeURIComponent(hash);
    }
    function select(name) { if (find(name)) { active = name; sync(); } }
    return {
      open, select, close,
      deselect() { active = ""; sync(); },
      closeAll() { for (const tab of tabs.slice().sort((a, b) => a.seen - b.seen)) { if (tab.frame) park(tab.frame); tab.node.remove(); } tabs = []; active = ""; changed(); },  // the last seen are parked last: they stay when more than PARKED_MAX
      restore(names, at) { for (const name of names) if (name && !find(name)) add(name); if (find(at)) active = at; else if (tabs.length && !find(active)) active = tabs[tabs.length - 1].name; for (const tab of tabs) tab.node.classList.toggle("on", tab.name === active); },  // tabs only: nothing loads until one shows
      warm(name) {  // load a page ahead of a click; one at a time
        if (!name || find(name) || (warm && warm.name === name) || parked.some((one) => one.name === name)) return;  // a parked frame of the task is already loaded: never both
        if (warm) { clearTimeout(warm.timer); drop(warm.frame); }
        const frame = makeFrame(name);
        warm = {name, frame, timer: setTimeout(() => { if (warm && warm.frame === frame) { drop(frame); warm = null; } }, WARM_MS)};
      },
      setShown(value) { shown = Boolean(value); if (shown) sync(); },  // the box is on screen again: the active tab loads and looks again
      wakeActive() { const one = find(active); if (one && one.frame) wake(one.frame); },
      names: () => tabs.map((tab) => tab.name),
      active: () => (find(active) ? active : ""),
      count: () => tabs.length,
    };
  }
  return {create, url, wake, MAX, PARKED_MAX};
})();
