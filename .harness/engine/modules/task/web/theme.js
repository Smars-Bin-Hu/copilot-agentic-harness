// Sets data-theme on <html> before the page is drawn: the person's choice (localStorage "harness.theme": light or dark), else the system's, and follows the
// system while no choice is made. Where the browser keeps nothing (a file page in a private window), the system's theme is used. The settings panel (shell.js) calls
// harnessTheme.set("light" | "dark" | "") ("" = follow the system).
// Lite is the one switch for "no motion": the class `lite` on <html> (harness.lite = "1"). Every style that moves hangs on it; harnessTheme.setLite(true | false).
(function () {
  "use strict";
  const root = document.documentElement;
  const media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  let memory = "";
  let lite = false;
  // A task page inside the board's workbench frame or task window (desk.css `html.embed`): its own address says `?embed=1`, or (1.9.7) the frame that holds it was made with it: a page the frame went on to
  // (a link, an Answer that opens the reply panel) keeps the frame's look, not a second top bar inside the board.
  try { if (/[?&]embed=1(&|$)/.test(location.search) || (window.frameElement && /[?&]embed=1(&|#|$)/.test(window.frameElement.getAttribute("src") || ""))) root.classList.add("embed"); } catch (error) { /* no search, or a frame of another origin: a normal page */ }
  // The last round only (`?embed=1&part=round`, desk.css `html.embed-round`): the Super view's card opens the task page's own drawing of the agent's last turn in place (Expand), so nothing of Live is drawn twice.
  try { if (root.classList.contains("embed") && (/[?&]part=round(&|$)/.test(location.search) || (window.frameElement && /[?&]part=round(&|#|$)/.test(window.frameElement.getAttribute("src") || "")))) root.classList.add("embed-round"); } catch (error) { /* a normal page */ }
  function chosen() {
    try { const value = localStorage.getItem("harness.theme"); return value === "light" || value === "dark" ? value : ""; } catch (error) { return memory; }
  }
  function apply() {
    const theme = chosen() || (media && media.matches ? "dark" : "light");
    if (root.getAttribute("data-theme") !== theme) root.setAttribute("data-theme", theme);
  }
  function liteChosen() {
    try { return localStorage.getItem("harness.lite") === "1"; } catch (error) { return lite; }
  }
  function applyLite() { root.classList.toggle("lite", liteChosen()); }
  apply();
  applyLite();
  if (media && media.addEventListener) media.addEventListener("change", apply);
  window.addEventListener("storage", () => { apply(); applyLite(); });
  window.harnessTheme = {
    get: chosen,
    set(value) {
      memory = value === "light" || value === "dark" ? value : "";
      try { if (memory) localStorage.setItem("harness.theme", memory); else localStorage.removeItem("harness.theme"); } catch (error) { /* kept in memory only */ }
      apply();
    },
    getLite: liteChosen,
    setLite(value) {
      lite = Boolean(value);
      try { if (lite) localStorage.setItem("harness.lite", "1"); else localStorage.removeItem("harness.lite"); } catch (error) { /* kept in memory only */ }
      applyLite();
    },
  };
})();
