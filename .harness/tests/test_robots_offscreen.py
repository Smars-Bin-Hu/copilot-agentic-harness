"""1.9.7: a robot out of the window does not move (lobby.js `watch`, lobby.css `data-lb-off`).

- the CSS: one rule pauses the animations of a robot and of everything in it, marked by an attribute (update() writes a robot's class again, an attribute survives that);
  no animation of lobby.css belongs to a box around the robot (the slot, the dock, the scene), because a pause on the robot would not reach it
- the observer logic is cut out of lobby.js and run in node with a fake IntersectionObserver and fake nodes: out of the window gets the mark, back in loses it; a robot not yet in the page is
  not marked; a robot that left the page is let go (the count stays bounded over many redraws); without an IntersectionObserver nothing changes
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
NODE = shutil.which("node")
LOBBY = (WEB / "lobby.js").read_text(encoding="utf-8")
CSS = (WEB / "lobby.css").read_text(encoding="utf-8")

BEGIN = "  // --- robots out of view do not move (1.9.7)"
END = "  // --- end of: robots out of view"

# a box around a robot: an animation on it would not be paused by a rule for the robot (`.lb-bot`) and what is in it
CONTAINERS = {".lb-slot", ".lb-docked", ".lb-scene", ".lb-row", ".lb-zone", ".lb-shelf", ".lb-dock", ".lb-card", ".lb-making", ".br-av"}

FAKE = r"""
"use strict";
const timers = [];
globalThis.setTimeout = (fn, ms) => { timers.push({fn, ms}); return timers.length; };
const runTimers = () => { const due = timers.splice(0); due.forEach((t) => t.fn()); };
const tick = () => new Promise((go) => setImmediate(go));  // the microtask of `watch` has run
const observers = [];
class FakeObserver {
  constructor(callback, options) { this.callback = callback; this.options = options; this.targets = new Set(); observers.push(this); }
  observe(node) { this.targets.add(node); }
  unobserve(node) { this.targets.delete(node); }
  fire(list) { this.callback(list.map(([target, isIntersecting]) => ({target, isIntersecting}))); }
}
function node() {
  return {isConnected: false, attrs: {}, setAttribute(k, v) { this.attrs[k] = String(v); }, removeAttribute(k) { delete this.attrs[k]; }, hasAttribute(k) { return k in this.attrs; }};
}
%(setup)s
%(code)s
const out = {};
(async () => {
%(body)s
console.log(JSON.stringify(out));
})().catch((error) => { console.log(JSON.stringify({error: String(error && error.stack || error)})); });
"""


def cut() -> str:
    return LOBBY[LOBBY.index(BEGIN):LOBBY.index(END)]


def run(body: str, with_observer: bool = True) -> dict:
    setup = "globalThis.IntersectionObserver = FakeObserver;" if with_observer else ""
    script = FAKE % {"setup": setup, "code": cut(), "body": body}
    done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    if done.returncode != 0 or not done.stdout.strip():
        raise AssertionError(done.stderr or done.stdout)
    found = json.loads(done.stdout.strip().splitlines()[-1])
    if "error" in found:
        raise AssertionError(found["error"])
    return found


def rules(text: str):
    """(selector, body) of each plain rule of the CSS; the keyframes' inner steps have no selector worth reading and no `animation:`."""
    for match in re.finditer(r"([^{}@]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", text, flags=re.S)):
        yield match.group(1).strip(), match.group(2)


class CssTest(unittest.TestCase):
    def test_one_rule_pauses_the_robot_and_everything_in_it(self) -> None:
        found = [body for selector, body in rules(CSS) if "[data-lb-off]" in selector]
        self.assertEqual(len(found), 1, found)
        selectors = [s.strip() for s, body in rules(CSS) if "[data-lb-off]" in s][0].split(",")
        self.assertIn(".lb-bot[data-lb-off]", selectors)
        self.assertIn(".lb-bot[data-lb-off] *", selectors)  # the arms, the eyes, the bulb, the floating group, the spinner's circle
        self.assertIn("animation-play-state:paused!important", found[0].replace(" ", ""))  # a pose's `animation:` shorthand sets the play state again; only !important wins

    def test_it_is_an_attribute_not_a_class(self) -> None:
        self.assertNotIn(".lb-off", CSS)
        self.assertIsNone(re.search(r"(?<!data-)lb-off", LOBBY))
        self.assertIn('entry.bot.setAttribute("class", cls)', LOBBY)  # the reason: update() writes the class of a robot again when its pose changes
        self.assertIn('setAttribute("data-lb-off", "")', LOBBY)

    def test_every_animated_part_is_inside_the_robot(self) -> None:
        animated = []
        for selector, body in rules(CSS):
            found = re.search(r"animation:([^;}]*)", body)
            if not found or found.group(1).strip().startswith("none"):
                continue
            for one in selector.split(","):
                parts = re.split(r"\s*[+>~]\s*|\s+", one.strip())
                if parts[-1] in ("circle", "text", "path") and len(parts) > 1:  # `.lb-spin circle`: the animated thing is in the spinner
                    parts = parts[:-1]
                animated.append((one.strip(), re.sub(r":[a-z-]+(\([^)]*\))?", "", parts[-1])))  # the last compound, without :hover and :focus
        self.assertGreater(len(animated), 15, animated)
        for selector, subject in animated:
            self.assertNotIn(subject, CONTAINERS, selector)
            self.assertTrue(subject.startswith(".lb-"), selector)
        subjects = {subject for selector, subject in animated}
        for name in (".lb-floaty", ".lb-eye", ".lb-arm.lb-r", ".lb-bulb", ".lb-bubble", ".lb-zz", ".lb-core", ".lb-feet", ".lb-spin"):
            self.assertIn(name, subjects)

    def test_the_pop_runs_once(self) -> None:
        for selector, body in rules(CSS):
            if "lbpop" in body:
                self.assertNotIn("infinite", body, selector)  # a pause does not replay it; a loop would

    def test_robot_registers_each_drawing(self) -> None:
        body = LOBBY[LOBBY.index("  function robot(pose, kind, delay) {"):LOBBY.index("  // The health warning of a task")]
        self.assertIn("watch(root);", body)
        self.assertIn('class: "lb-bot lb-pose-" + pose', body)  # the rule is for `.lb-bot`
        self.assertIn("watching: () => watched.size", LOBBY)


@unittest.skipUnless(NODE, "node is not installed")
class ObserverTest(unittest.TestCase):
    def test_margin_and_one_observer(self) -> None:
        found = run("""
          const a = node(), b = node(); a.isConnected = b.isConnected = true;
          watch(a); watch(b); await tick();
          out.observers = observers.length; out.margin = observers[0].options.rootMargin; out.targets = observers[0].targets.size; out.watched = watched.size;
        """)
        self.assertEqual(found["observers"], 1)
        self.assertEqual(found["targets"], 2)
        self.assertEqual(found["watched"], 2)
        margin = found["margin"].split()
        self.assertGreaterEqual(int(margin[0].rstrip("px")), 200)  # moving again before it is in sight
        self.assertEqual(margin[1], "0px")

    def test_out_of_the_window_is_marked_and_back_in_is_not(self) -> None:
        found = run("""
          const bot = node(); bot.isConnected = true; watch(bot); await tick();
          const io = observers[0];
          io.fire([[bot, true]]); out.inView = bot.hasAttribute("data-lb-off");
          io.fire([[bot, false]]); out.away = bot.hasAttribute("data-lb-off");
          io.fire([[bot, true]]); out.back = bot.hasAttribute("data-lb-off");
        """)
        self.assertFalse(found["inView"])
        self.assertTrue(found["away"])
        self.assertFalse(found["back"])

    def test_a_robot_is_watched_only_when_it_is_in_the_page(self) -> None:
        found = run("""
          const inPage = node(), thrown = node(), late = node(), never = node();
          inPage.isConnected = true;
          watch(inPage); watch(thrown); watch(late); watch(never);
          out.before = watched.size;                       // nothing is looked at while the drawing code runs
          await tick();
          out.afterDraw = watched.size; out.waiting = timers.length;
          late.isConnected = true;                         // put in the page a moment later
          runTimers();
          out.afterRetry = watched.size; out.late = observers[0].targets.has(late); out.never = observers[0].targets.has(never); out.thrown = observers[0].targets.has(thrown);
          out.timerMs = null;
        """)
        self.assertEqual(found["before"], 0)
        self.assertEqual(found["afterDraw"], 1)  # the one in the page
        self.assertEqual(found["waiting"], 1)  # one timer for the rest, not one for each
        self.assertEqual(found["afterRetry"], 2)
        self.assertTrue(found["late"])
        self.assertFalse(found["never"])
        self.assertFalse(found["thrown"])

    def test_a_robot_that_left_the_page_is_let_go(self) -> None:
        found = run("""
          const stay = node(), gone = node();
          stay.isConnected = gone.isConnected = true;
          watch(stay); watch(gone); await tick();
          const io = observers[0];
          io.fire([[stay, true], [gone, false]]);
          gone.isConnected = false;      // the list drew again and this robot is not in it
          io.fire([[stay, true]]);
          out.watched = watched.size; out.targets = io.targets.size; out.kept = io.targets.has(stay); out.goneIn = io.targets.has(gone);
        """)
        self.assertEqual((found["watched"], found["targets"]), (1, 1))
        self.assertTrue(found["kept"])
        self.assertFalse(found["goneIn"])

    def test_the_count_stays_bounded_over_many_redraws(self) -> None:
        found = run("""
          // 300 redraws of a list of 50: every redraw draws 50 new robots and the 50 of the draw before leave the page. 40 of the 50 are out of the window and are never reported again
          // (the observer says nothing when a robot that is already out of the window leaves the page): the next look lets them go.
          // And a view that draws 100 robots in each redraw and throws them away before they are in the page.
          let rows = [], top = 0;
          for (let round = 0; round < 300; round++) {
            const fresh = [];
            for (let n = 0; n < 50; n++) { const bot = node(); bot.isConnected = true; watch(bot); fresh.push(bot); }
            for (let n = 0; n < 100; n++) watch(node());
            rows.forEach((bot) => { bot.isConnected = false; });
            await tick();
            observers[0].fire(fresh.map((bot, n) => [bot, n < 10]));
            if (round % 50 === 0) runTimers();
            rows = fresh; top = Math.max(top, watched.size);
          }
          runTimers();
          out.top = top; out.end = watched.size; out.targets = observers[0].targets.size;
          out.marked = rows.filter((bot) => bot.hasAttribute("data-lb-off")).length;
        """)
        self.assertLessEqual(found["top"], 100)  # the 50 of the last draw, and the 50 of the draw before until the look
        self.assertEqual(found["end"], 50)
        self.assertEqual(found["targets"], 50)
        self.assertEqual(found["marked"], 40)

    def test_without_an_observer_nothing_changes(self) -> None:
        found = run("""
          const bot = node(); bot.isConnected = true; watch(bot); await tick();
          out.watched = watched.size; out.marked = bot.hasAttribute("data-lb-off"); out.observers = observers.length; out.timers = timers.length;
        """, with_observer=False)
        self.assertEqual((found["watched"], found["marked"], found["observers"], found["timers"]), (0, False, 0, 0))


if __name__ == "__main__":
    unittest.main()
