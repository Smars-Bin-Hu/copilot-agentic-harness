"""Front-end rework round 3: the brain slider and "Harness cost optimization" on the board (brain-route API sections 2, 3, 4, 7, 12, 13).

- the switch: Settings > You > Preference and the setup's Cost page write `models` (harness | me); its card says what On does and what both do, never "by stage", never a spending limit
- the highest level: read and set with `/api/think {step: "cap"}`; a refusal (409) puts the pick back with one line; a capped task stops at the cap and its card says why, its own level kept
- the setup's new step: after Copilot, skippable, in the review
- pickers vs slider: with the switch on, New task, the code windows and Say something show the slider and not Model / Thinking / Context; off, the three fields

The slider and modelPick are cut out of chat.js and run in node with a small fake page.
"""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "engine" / "modules" / "task" / "web"
CORE = Path(__file__).resolve().parents[1] / "engine" / "core"
NODE = shutil.which("node")
CHAT = (WEB / "chat.js").read_text(encoding="utf-8")
WIZARD = (WEB / "wizard.js").read_text(encoding="utf-8")
SETTINGS = (WEB / "settings.js").read_text(encoding="utf-8")
DESK = (WEB / "desk.js").read_text(encoding="utf-8")
SERVE = (WEB / "serve.js").read_text(encoding="utf-8")
BOARD = (WEB / "board.js").read_text(encoding="utf-8")
TEXTS = {code: json.loads((CORE / f"messages.{code}.json").read_text(encoding="utf-8")) for code in ("en", "zh")}

FAKE = r"""
"use strict";
const TEXT = %(texts)s;
const t = (key, values) => { let out = TEXT[key] === undefined ? key : TEXT[key]; for (const [k, v] of Object.entries(values || {})) out = out.split("{" + k + "}").join(String(v)); return out; };
const amount = (n) => String(n);
function node(tag) {
  const n = {tag, children: [], attrs: {}, style: {props: {}, setProperty(k, v) { this.props[k] = v; }}, dataset: {}, hidden: false, title: "", textContent: "", tabIndex: 0, listeners: {},
    classList: {set: new Set(), add(c) { this.set.add(c); }, remove(c) { this.set.delete(c); }, toggle(c, on) { if (on === undefined ? !this.set.has(c) : on) this.set.add(c); else this.set.delete(c); }, contains(c) { return this.set.has(c); }},
    setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k]; }, append(...kids) { this.children.push(...kids); }, replaceChildren(...kids) { this.children = kids; },
    addEventListener(kind, fn) { (this.listeners[kind] = this.listeners[kind] || []).push(fn); }, setPointerCapture() {}, hasPointerCapture() { return false; }, getBoundingClientRect() { return {left: 0, width: 132}; }};
  return n;
}
const h = (tag, attrs, ...kids) => { const n = node(tag); for (const [k, v] of Object.entries(attrs || {})) { if (v === null || v === undefined) continue; if (k === "class") String(v).split(" ").forEach((c) => c && n.classList.add(c)); else if (k === "hidden") n.hidden = true; else if (k === "title") n.title = v; else n.attrs[k] = String(v); } n.children = kids.flat().filter((k) => k !== null && k !== undefined); return n; };
globalThis.document = {createElementNS: (ns, tag) => node(tag)};
delete globalThis.BroadcastChannel;  // node has one, and an open channel keeps node running: the sync tests bring their own
const POSTS = [];
let ANSWER = null;  // what the fake server says to a read: a result, or an Error
globalThis.SERVE = {post: (path, body) => { POSTS.push([path, body, "post"]); return ANSWER instanceof Error ? Promise.reject(ANSWER) : Promise.resolve({result: ANSWER}); }};
globalThis.ACTIONS = {call: (path, body, mark) => { POSTS.push([path, body, mark && mark.act]); return Promise.resolve({result: ANSWER}); }};
const ask = (path, body, mark) => (mark ? ACTIONS.call(path, body, mark) : SERVE.post(path, body)).then((data) => data.result);
const shown = (error) => (error && error.message) || String(error);
function ownPick(task, opts) { return {own: true, node: h("div", {class: "fm-own"}), enable() {}, apply: () => Promise.resolve({own: true})}; }
%(code)s
const flat = (n, out) => { out = out || []; if (n && typeof n === "object") { out.push(n); (n.children || []).forEach((k) => flat(k, out)); } return out; };
const find = (root, cls) => flat(root).find((n) => n.classList && n.classList.contains(cls));
const tick = () => new Promise((go) => setTimeout(go, 0));
const LEVELS = [
  {level: 0, model: {id: "m-gen", name: "General One"}, effort: {id: "medium", name: "medium"}, context: 0, context_reason: "kept", multiplier: 1, switch_credits: 0, later: null, reason: "default"},
  {level: 1, model: {id: "m-gen", name: "General One"}, effort: {id: "high", name: "high"}, context: 0, context_reason: "kept", multiplier: 1.4, switch_credits: 0, later: null, reason: "same_model"},  // as `thinklevel.decide` answers since 2026-12-08: a new thinking level on the same model does not wait
  {level: 2, model: {id: "m-gen", name: "General One"}, effort: {id: "high", name: "high"}, context: 0, context_reason: "kept", multiplier: 1.4, switch_credits: 0, later: {model: {id: "m-big", name: "Complex One"}, effort: {id: "medium", name: "medium"}, multiplier: 2.2}, reason: "cache_warm_wait"},  // the model waits; its own model runs the step between
  {level: 3, model: {id: "m-big", name: "Complex One"}, effort: {id: "high", name: "high"}, context: "1M", context_reason: "compacted", multiplier: 2.4, switch_credits: 3.5, later: null, reason: "switch_now"},
];
const out = {};
(async () => {
  %(body)s
  console.log(JSON.stringify(out));
})().catch((error) => { console.log(JSON.stringify({error: String(error && error.stack || error)})); });
"""


COMMON = (WEB / "common.js").read_text(encoding="utf-8")


def cut() -> str:
    start = CHAT.index("  const BRAIN_KEYS = ")
    end = CHAT.index("  function ownPick(task, opts) {")
    label = COMMON[COMMON.index("function modelLabel("):COMMON.index("const plainWords")]  # 1.9.5 (U-f): models are named by common.js
    return label + "\n" + CHAT[start:end]


def run(body: str) -> dict:
    script = FAKE % {"texts": json.dumps(TEXTS["en"]), "code": cut(), "body": body}
    done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    found = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {"error": done.stderr}
    if "error" in found:
        raise AssertionError(found["error"])
    return found


@unittest.skipUnless(NODE, "node is not installed")
class SliderTest(unittest.TestCase):
    def test_harness_mode_shows_the_slider_and_its_level_goes_with_an_approval(self) -> None:
        found = run("""
          ANSWER = {mode: "harness", level: 1, set_level: 1, max_level: 3, max_reason: "", levels: LEVELS};
          const pick = modelPick("fix-the-tests", {button: true, act: true, think: {mode: "harness", level: 1, max_level: 3, max_reason: "", multiplier: 1.4}});
          await tick(); await tick();
          out.slider = Boolean(find(pick.node, "brain-slide"));
          out.own = Boolean(find(pick.node, "fm-own"));
          out.same = await pick.apply();
          const slide = find(pick.node, "brain-slide");
          slide.listeners.keydown[0]({key: "ArrowRight", preventDefault() {}});
          out.changed = await pick.apply();
          out.posts = POSTS.map((p) => [p[0], p[1].step, p[2]]);
        """)
        self.assertTrue(found["slider"])
        self.assertFalse(found["own"])  # no Model / Thinking / Context while the switch is on
        self.assertEqual(found["same"], {})
        self.assertEqual(found["changed"], {"think": 2})  # with the approval itself (API section 3): nothing kept before the code is checked
        self.assertEqual(found["posts"], [["/api/think", "read", "post"]])

    def test_say_something_keeps_a_changed_level_first_through_actions(self) -> None:
        found = run("""
          ANSWER = {mode: "harness", level: 0, set_level: 0, max_level: 3, max_reason: "", levels: LEVELS};
          const pick = modelPick("fix-the-tests", {button: true, think: {mode: "harness", level: 0, max_level: 3}});
          await tick(); await tick();
          find(pick.node, "brain-slide").listeners.keydown[0]({key: "End", preventDefault() {}});
          out.extra = await pick.apply();
          out.posts = POSTS.map((p) => [p[0], p[1].step, p[1].level, p[2]]);
        """)
        self.assertEqual(found["extra"], {})
        self.assertEqual(found["posts"][-1], ["/api/think", "set", 3, "setting"])

    def test_me_mode_and_an_older_board_show_the_three_fields(self) -> None:
        found = run("""
          const me = modelPick("fix-the-tests", {button: true, think: {mode: "me"}});
          await tick();
          out.me = Boolean(find(me.node, "fm-own")) && !find(me.node, "brain-slide");
          out.meReads = POSTS.length;
          ANSWER = {mode: "me", level: 0, max_level: 3, levels: LEVELS};
          const asked = modelPick("fix-the-tests", {button: true});
          await tick(); await tick();
          out.asked = Boolean(find(asked.node, "fm-own"));
          ANSWER = new Error("no route");
          const old = modelPick("fix-the-tests", {button: true});
          await tick(); await tick();
          out.old = Boolean(find(old.node, "fm-own"));
          ANSWER = {mode: "harness", level: 0, max_level: 3, levels: LEVELS};
          const on = modelPick("fix-the-tests", {button: true});
          await tick(); await tick();
          out.on = Boolean(find(on.node, "brain-slide"));
          const oneOff = modelPick("", {});
          out.oneOff = Boolean(oneOff.own);
        """)
        self.assertTrue(found["me"])
        self.assertEqual(found["meReads"], 0)  # the row says me: no read
        self.assertTrue(found["asked"])
        self.assertTrue(found["old"])  # no brain back end: the fields as before
        self.assertTrue(found["on"])
        self.assertTrue(found["oneOff"])  # a one-off chat has no task, no level

    def test_a_capped_task_stops_at_the_cap_and_keeps_its_own_level(self) -> None:
        found = run("""
          ANSWER = {mode: "harness", level: 1, set_level: 3, max_level: 1, max_reason: "capped", levels: LEVELS.slice(0, 2)};
          const s = brain({task: "fix-the-tests", think: {mode: "harness", level: 1, max_level: 1, max_reason: "capped"}});
          await s.loaded;
          const slide = find(s.node, "brain-slide");
          out.level = s.level();
          slide.listeners.keydown[0]({key: "End", preventDefault() {}});
          out.after = s.level();
          out.changed = s.changed();
          out.card = slide.title;
          out.max = slide.attrs["aria-valuemax"];
          out.dim = find(s.node, "track").children.filter((n) => n.classList.contains("off")).length;
        """)
        self.assertEqual(found["level"], 1)
        self.assertEqual(found["after"], 1)  # the slider stops at the cap
        self.assertFalse(found["changed"])  # nothing to keep: the task's own level (Max) stays
        self.assertEqual(found["max"], "1")
        self.assertEqual(found["dim"], 2)
        self.assertIn(TEXTS["en"]["ui.brain.max.capped"].replace("{level}", "Deep"), found["card"])
        self.assertIn(TEXTS["en"]["ui.brain.max.kept"].replace("{own}", "Max"), found["card"])

    def test_the_card_says_now_and_after_the_pause_and_never_caught_up(self) -> None:
        found = run("""
          ANSWER = {mode: "harness", level: 1, set_level: 1, max_level: 3, max_reason: "", levels: LEVELS, reread: 120000, compactions: 2};
          const s = brain({task: "fix-the-tests", think: {mode: "harness", level: 1, max_level: 3}});
          await s.loaded;
          const slide = find(s.node, "brain-slide");
          out.deep = slide.title;
          slide.listeners.keydown[0]({key: "ArrowRight", preventDefault() {}});
          out.smart = slide.title;
          out.cost = find(s.node, "brain-cost").textContent;
          slide.listeners.keydown[0]({key: "ArrowRight", preventDefault() {}});
          out.max = slide.title;
          s.enable(false);
          out.off = slide.title;
          ANSWER = {mode: "harness", level: 2, set_level: 2, max_level: 3, max_reason: "", levels: LEVELS.map((one) => (one.level === 2 ? {...one, model: null, effort: null, multiplier: null} : one))};
          const other = brain({task: "fix-the-tests", think: {mode: "harness", level: 2, max_level: 3}});
          await other.loaded;
          out.unlisted = find(other.node, "brain-slide").title;
        """)
        self.assertIn("Thinking: high", found["deep"])  # the same model: the new level runs with the next message, nothing waits
        self.assertIn(TEXTS["en"]["ui.brain.why.same_model"], found["deep"])
        self.assertNotIn("after the pause", found["deep"])
        self.assertIn("Thinking: now high, after the pause medium", found["smart"])  # B19: the step between now, the level's own after the pause
        self.assertIn("Model: now General One, after the pause Complex One", found["smart"])
        self.assertIn(TEXTS["en"]["ui.brain.why.cache_warm_wait"], found["smart"])
        self.assertIn("Thinking after the pause: medium", found["unlisted"])  # a chat on a model the host does not list: what runs now is not known, so it is not named
        self.assertIn("Model after the pause: Complex One", found["unlisted"])
        self.assertIn("→", found["cost"])  # "≈×1.4 → ×2.2"
        self.assertIn(TEXTS["en"]["ui.brain.why.switch_now"], found["max"])
        self.assertIn("Switch, once: about 3.5 credits", found["max"])
        self.assertIn("Context: 1M from the next message (Copilot compacted 2 times in this stage)", found["max"])  # B15
        self.assertIn(TEXTS["en"]["ui.brain.card.off"], found["off"])  # Don't wake the agent (B13)
        for card in (found["deep"], found["smart"], found["max"]):
            self.assertNotIn("caught up", card.lower())


class PickersTest(unittest.TestCase):
    def test_new_task_sends_think_with_the_switch_on_and_the_three_fields_with_it_off(self) -> None:
        create = CHAT.split("  function create(preset) {")[1].split("\n  function ")[0]
        self.assertIn('const modelRow = h("div", {class: "fm-grid3", hidden: ""}', create)
        self.assertIn("brainRow.hidden = !harness(); modelRow.hidden = harness();", create)
        self.assertIn("...(harness() ? {think: slider.level()} : {model: model.value, thinking: thinking.value, context: sizes.chosen()})", create)  # API section 4
        self.assertIn("slider.kind(item)", create)  # the levels of the kind picked
        self.assertNotIn("BRAIN-ROUTE", CHAT + DESK + SETTINGS + SERVE)

    def test_code_windows_and_say_something_use_the_rows_mode(self) -> None:
        self.assertIn("CHAT.modelPick(row.name, {button: true, act: true, think: row.think})", SERVE)
        self.assertIn('...(extra && typeof extra.think === "number" ? {think: extra.think} : {})', SERVE)
        self.assertIn("modelPick(row.name, {button: true, think: row.think})", CHAT)
        say = DESK.split("  function settingsRow(own) {")[1].split("\n  }\n")[0]
        self.assertIn('desk.think && desk.think.mode === "harness"', say)
        self.assertIn("CHAT.brain({task: desk.name, think: desk.think, save: true})", say)
        win = DESK.split("  function openTaskSettings() {")[1]
        self.assertIn('ACTIONS.call("/api/think", {task: desk.name, step: "set", level: slider.level()}, {act: "setting"})', win)


class SwitchAndCapTest(unittest.TestCase):
    def test_the_switch_card_is_api_section_13(self) -> None:
        brain = WIZARD.split("parts.brain = function")[1].split("parts.kb = function")[0]
        for key in ("ui.brain.opt.1", "ui.brain.opt.2", "ui.brain.opt.3", "ui.brain.opt.4", "ui.brain.opt.5", "ui.brain.opt.on", "ui.brain.opt.off", "ui.brain.opt.both"):
            self.assertIn('"' + key + '"', WIZARD)
            for code in ("en", "zh"):
                self.assertTrue(TEXTS[code].get(key), (code, key))
        words = " ".join(TEXTS["en"][key] for key in TEXTS["en"] if key.startswith("ui.brain.opt.")).lower()
        for banned in ("by stage", "per stage", "limits spending", "spending limit", "caught up"):
            self.assertNotIn(banned, words)
        self.assertIn('api.models(value)', brain)
        self.assertIn('send("/api/language", {models: who})', WIZARD)

    def test_the_highest_level_is_read_set_cleared_and_a_refusal_puts_it_back(self) -> None:
        self.assertIn("const CAPS = [0, 1, 2, 3, null];", WIZARD)
        self.assertIn('ACTIONS.call("/api/think", {step: "cap", cap: body.cap}, {act: "setup"})', WIZARD)  # 0-3 sets, null clears
        self.assertIn('send("/api/think", {step: "cap"})', WIZARD)  # the read
        brain = WIZARD.split("parts.brain = function")[1].split("parts.kb = function")[0]
        self.assertIn("b.cap = was; refuse(error);", brain)
        self.assertIn("Promise.resolve(pick(value)).catch(() => paint(was));", WIZARD)  # the pressed one goes back
        self.assertIn("on ? el(\"div\", \"wz-field\"", brain)  # only while On

    def test_settings_you_has_preference_under_the_language(self) -> None:
        you = SETTINGS.split("function youSection(id, env) {")[1].split("\n      }\n")[0]
        self.assertIn('WIZARD.mount("brain", prefBox', you)
        self.assertLess(you.index('"data-part": "preference"'), you.index('"data-part": "copilot"'))


class SetupStepTest(unittest.TestCase):
    def test_the_cost_page_comes_after_copilot_and_can_be_skipped(self) -> None:
        pages = re.findall(r'"([a-z]+)"', re.search(r"const PAGES = \[(.*?)\]", WIZARD).group(1))
        self.assertEqual(pages, ["welcome", "you", "programs", "copilot", "brain", "kb", "repos", "review"])
        self.assertIn('"wizard.s.brain"', re.search(r"const SEGMENTS = \[(.*?)\]", WIZARD).group(1))
        brain = WIZARD.split("parts.brain = function")[1].split("parts.kb = function")[0]
        self.assertIn('later: {note: t("wizard.b.skipnote")}', brain)  # Skip, like the other steps
        self.assertIn('api.models(pick.models).then(() => (pick.models === "me" ? null : api.cap({cap: pick.cap})))', brain)
        self.assertIn('brain: [4]', WIZARD)  # the review's Set up goes back to it
        self.assertIn('id: "brain", done: true, label: t("wizard.v.brain")', WIZARD)
        for code in ("en", "zh"):
            for key in ("wizard.s.brain", "wizard.b.title", "wizard.b.sub", "wizard.b.skipnote", "wizard.v.brain"):
                self.assertTrue(TEXTS[code].get(key), (code, key))

    def test_the_fake_setup_answers_the_cap_with_a_refusal_on_demand(self) -> None:
        self.assertIn('if (F.cap === 9 || !(body.cap === null || [0, 1, 2, 3].includes(body.cap))) return fail(', WIZARD)


class MenuTest(unittest.TestCase):
    def test_the_row_menu_holds_pause_rename_and_close_only(self) -> None:
        menu = BOARD.split("  function rowMenu(row, got, button, byKey) {")[1].split("\n  }\n")[0]  # 1.9.5: Tell the agent left the menu (Say something on the task page); Open is a click on the row
        self.assertNotIn("br.tell", menu)
        self.assertNotIn("br.open", menu)
        self.assertIn('["pause", "resume"].includes(item.action)', menu)
        self.assertIn('t("desk.menu.rename")', menu)
        self.assertIn("got.danger", menu)
        self.assertNotIn("br.tell", TEXTS["en"])


ROUTE_FAKE = r"""
"use strict";
const keep = (kids) => kids.flat(Infinity).filter((kid) => kid !== null && kid !== undefined && kid !== false);
const h = (tag, props, ...kids) => { const node = {tag, props: props || {}, kids: keep(kids)}; node.append = (...more) => { node.kids.push(...keep(more)); }; return node; };
h.text = (node) => (typeof node === "string" || typeof node === "number" ? String(node) : node && node.kids ? node.kids.map(h.text).join("") : "");
const t = (key, values) => key + (values ? JSON.stringify(values) : "");
const amount = (value) => (value === null || value === undefined ? "-" : String(value));
const percent = (value) => Math.round(value * 100) + "%";
const bar = (parts) => h("bar", {parts});
const th = (text) => h("th", null, text || ""), num = (text) => h("td", {class: "num"}, text);
const table = (head, rows) => h("table", null, h("tr", null, head), rows);
const when = (stamp) => String(stamp), timeSpan = (stamp) => h("span", null, String(stamp)), timeWords = (stamp) => String(stamp), uiIcon = (name) => h("svg", {name});
const find = (node, test, out = []) => { if (node && node.kids) { if (test(node)) out.push(node); for (const kid of node.kids) find(kid, test, out); } return out; };
const cls = (name) => (node) => String(node.props.class || "").split(" ").includes(name);
"""


class RoutingRecordTests(unittest.TestCase):
    """The routing record of the task report (task.js routingCard; brain-button API sections 14 and 15)."""

    TASK = (WEB / "task.js").read_text(encoding="utf-8")

    def cut(self) -> str:
        """The small helpers of the report (card, figure, tag, ...) and the routing card, as the page has them (the page's own IIFE is not run)."""
        helpers = self.TASK[self.TASK.index("  // ---- small helpers"):self.TASK.index("  // ---- the head")]
        return helpers + self.TASK[self.TASK.index("  const LEVEL_KEYS = "):self.TASK.index("  // ---- Gate: every deny")]

    def card(self, body: str) -> None:
        if not NODE:
            self.skipTest("node is not installed")
        script = ROUTE_FAKE + "let info, credits = null, priced = true;\nconst DASH = '\\u2013';\n" + self.cut() + "\nconst assert = require('assert');\n" + body
        done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

    def test_the_page_reads_only_what_the_record_writes(self) -> None:
        import sys
        sys.path.insert(0, str(CORE.parent))
        from modules.task import thinkfacts
        written = set(thinkfacts.entry_of({"level": 1, "reason": "default"}, {})) | {"place", "saved", "saved_how", "check"}  # entry_of writes the line; sent_thinks adds place; the report adds the last three
        cut = self.TASK[self.TASK.index("  const LEVEL_KEYS = "):self.TASK.index("  // ---- Gate: every deny")]
        read = set(re.findall(r"\bthink\.(\w+)", cut))
        self.assertTrue(read)
        self.assertEqual(read - written, set())
        for key in ("window", "history", "cache", "saved", "saved_how", "check", "place", "level", "model", "effort", "reason"):
            self.assertIn(key, read)
        self.assertIn("toolsCard(), routingCard(), gateCard()", self.TASK)  # in the report, after the tools

    def test_no_decision_means_no_card_and_a_missing_number_leaves_its_place_empty(self) -> None:
        self.card(r"""
const prompt = (n, think) => ({n, at: "t" + n, text: "say " + n, aiu: 1, think});
info = {routing: null, prompts: [prompt(1, null)]};
assert.strictEqual(routingCard(), null);
info = {routing: {differs: 0, failed: 0, compactions: 0, new_chats: 0, switches: 0, saved: null, paid: null}, prompts: [prompt(1, null)]};
assert.strictEqual(routingCard(), null);  // decisions the record shows no prompt for
const old = {level: 1, reason: "same_model", model: "m-a", effort: "high", cache: null, history: null, window: null, place: null, saved: null, saved_how: null, check: null};
info = {routing: {differs: 0, failed: 0, compactions: 0, new_chats: 0, switches: 0, saved: null, paid: null}, prompts: [prompt(1, old), prompt(2, null)]};
const view = routingCard();
const titles = (node) => find(node, (n) => n.props.title).map((n) => n.props.title).join("\n");
assert.strictEqual(find(view, cls("good")).length, 0);          // no figure: no saved sum
assert.ok(!h.text(view).includes("%"));                         // no window: no percent, not 0%
assert.ok(!h.text(view).includes("\u2248"));                    // null is blank, never 0
assert.strictEqual(find(view, cls("rp-r2")).length, 1);         // only the messages the board sent are rows; the one typed in the editor is not
assert.ok(titles(view).includes("report.route.sent"));          // nothing could be compared: it does not say "as asked"
""")

    def test_figures_marks_and_the_two_sums(self) -> None:
        self.card(r"""
const prompt = (n, think) => ({n, at: "t" + n, text: "say " + n, aiu: 1, think});
const base = {level: 0, reason: "default", model: "m-a", effort: "medium", cache: "warm", history: 50000, window: 200000, place: null, saved: null, saved_how: null, check: "same"};
info = {routing: {differs: 1, failed: 1, compactions: 1, new_chats: 1, switches: 1, saved: 5.3, paid: 3.7}, prompts: [
  prompt(1, {...base, place: {chat: "compact", reason: "x"}, saved: 3.4, saved_how: {kind: "compact", before: 158000, after: 61000, calls: 14, cost: 0.6}}),
  prompt(2, {...base, level: 2, reason: "cache_warm_wait", saved: 1.9, saved_how: {kind: "wait", before: 96000, after: null, calls: 6, cost: null}}),
  prompt(3, {...base, level: 2, reason: "cache_warm_wait"}),  // the same wait: only the first has the figure
  prompt(4, {...base, model: "m-b", cache: "cold", place: {chat: "new", reason: "x"}, saved_how: null, check: "differs"}),
  prompt(5, {...base, model: "m-b", level: 3, reason: "switch_now", saved: -3.2, saved_how: {kind: "switch", before: 88000, after: null, calls: null, cost: 3.2}}),
  prompt(6, {...base, model: "m-b", place: {chat: "compact", reason: "x"}, saved: -0.46, saved_how: {kind: "compact", before: 59781, after: 59118, calls: 2, cost: 0.18}}),
  prompt(7, {...base, model: "", effort: "", reason: "failed", check: null})]};
const view = routingCard(), words = h.text(view), titles = find(view, (n) => n.props.title).map((n) => n.props.title).join("\n");
assert.ok(titles.includes('report.route.differs{"k":1,"n":7}') && words.includes('report.route.failed{"n":1}'));
const total = find(view, cls("good"))[0];
assert.ok(h.text(total).includes("\u2248 5.30"));                                    // the sum is what was saved ...
assert.ok(total.props.title.includes('report.route.paid.tip{"n":"3.7"}'));          // ... what was paid is beside it, in the hover
assert.ok(!words.includes("1.6"));                                                // never one set against the other
const rows = find(view, cls("rp-r2"));
assert.strictEqual(rows.length, 7);
const figures = find(view, (n) => cls("v")(n) && h.text(n).startsWith("\u2248"));
assert.deepStrictEqual(figures.map(h.text), ["\u22483.40", "\u22481.90", "\u2248\u22123.20", "\u2248\u22120.46"]);
assert.ok(figures[0].props.title.includes("report.route.how.compact") && figures[1].props.title.includes("report.route.how.wait"));
assert.ok(figures[2].props.title.includes("report.route.how.switch") && figures[3].props.title.includes("report.route.how.compact"));  // a loss says what it was, by its kind
assert.ok(figures.slice(2).every((node) => node.props.title.includes("report.route.lost")));
assert.ok(!h.text(rows[2]).includes("\u2248"));                                    // the second message of the wait: blank
assert.strictEqual(find(view, (node) => node.tag === "svg" && node.props.name === "snow").length, 1);  // the cold cache of the fourth message
assert.strictEqual(find(rows[3], cls("bad")).length, 1);                           // ran on something else: one red mark
assert.ok(titles.includes("report.route.failed.one") && find(rows[6], cls("bad")).length === 0);  // the decision failed: a grey mark, not red
assert.ok(find(rows[0], (n) => n.props.title && n.props.title.includes('"pct":"25%"')).length === 1);
""")


CHANNEL = r"""
const SENT = [];
globalThis.BroadcastChannel = class { constructor(name) { this.name = name; globalThis.CHANNEL = this; } postMessage(m) { SENT.push(m); } };
globalThis.MutationObserver = class { constructor(fn) { globalThis.WATCH = fn; } observe() {} disconnect() { globalThis.WATCH = null; } };
document.body = {};
"""


def run_synced(body: str) -> dict:
    """`run` with a fake BroadcastChannel and MutationObserver, made before chat.js's code runs (the slider sync is set up when the file loads)."""
    script = FAKE % {"texts": json.dumps(TEXTS["en"]), "code": CHANNEL + cut(), "body": body}
    done = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=60)
    found = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {"error": done.stderr}
    if "error" in found:
        raise AssertionError(found["error"])
    return found


@unittest.skipUnless(NODE, "node is not installed")
class SyncTest(unittest.TestCase):
    """1.9.8 (the person): every Brain slider of a task moves together, in the page and across windows; only the one moved keeps the level, by its own rule."""

    START = """
      ANSWER = {mode: "harness", level: 1, set_level: 1, max_level: 3, max_reason: "", levels: LEVELS};
      const think = {mode: "harness", level: 1, max_level: 3, max_reason: ""};
      const say = brain({task: "fix-the-tests", think, save: true});
      const answer = brain({task: "fix-the-tests", think, save: false});
      const other = brain({task: "another-task", think, save: true});
      await tick(); await tick();
      const now = (s) => find(s.node, "brain-slide").attrs["aria-valuenow"];
      const key = (s, k) => find(s.node, "brain-slide").listeners.keydown[0]({key: k, preventDefault() {}});
    """

    def test_a_draft_moves_the_others_at_once_and_a_closed_draft_puts_them_back(self) -> None:
        found = run_synced(self.START + """
          answer.node.isConnected = true;
          key(answer, "End");
          out.say = now(say); out.other = now(other);
          const plan = brainPlan("fix-the-tests");
          out.plan = [plan.level, plan.kept, plan.facts.model.id];
          out.sent = SENT.map((m) => [m.task, m.level, m.kept]);
          out.posts = POSTS.filter((p) => p[1].step === "set").length;
          WATCH(); answer.node.isConnected = false; WATCH();
          out.back = now(say);
          const after = brainPlan("fix-the-tests");
          out.after = [after.level, after.kept];
        """)
        self.assertEqual((found["say"], found["other"]), ("3", "1"))  # the same task follows; another task does not
        self.assertEqual(found["plan"], [3, False, "m-big"])  # the model mark can name what the next message runs on
        self.assertEqual(found["sent"], [["fix-the-tests", 3, False]])  # and the board's other windows hear it
        self.assertEqual(found["posts"], 0)  # a draft keeps nothing by moving
        self.assertEqual(found["back"], "1")
        self.assertEqual(found["after"], [1, True])

    def test_a_kept_move_is_kept_once_and_the_draft_takes_it_as_kept(self) -> None:
        found = run_synced(self.START + """
          ANSWER = {mode: "harness", level: 2, set_level: 2, max_level: 3, max_reason: "", levels: LEVELS};
          key(say, "ArrowRight");
          out.answer = now(answer);
          await new Promise((go) => setTimeout(go, 450)); await say.settled();
          out.sets = POSTS.filter((p) => p[1].step === "set").map((p) => p[1].level);
          out.changed = answer.changed();
          out.kept = SENT.map((m) => [m.level, m.kept]);
        """)
        self.assertEqual(found["answer"], "2")
        self.assertEqual(found["sets"], [2])  # only the slider that was moved keeps it
        self.assertFalse(found["changed"])  # the draft would not send it again
        self.assertEqual(found["kept"], [[2, False], [2, True]])

    def test_another_window_moves_this_pages_sliders_without_sending_it_back(self) -> None:
        found = run_synced(self.START + """
          CHANNEL.onmessage({data: {task: "fix-the-tests", level: 0, kept: true, facts: null}});
          out.say = now(say); out.answer = now(answer); out.sent = SENT.length;
          out.changed = answer.changed();
        """)
        self.assertEqual((found["say"], found["answer"]), ("0", "0"))
        self.assertEqual(found["sent"], 0)
        self.assertFalse(found["changed"])

    def test_an_approval_or_answer_that_went_marks_its_level_kept(self) -> None:
        found = run_synced(self.START + """
          const pick = modelPick("fix-the-tests", {button: true, act: true, think});
          await tick(); await tick();
          find(pick.node, "brain-slide").listeners.keydown[0]({key: "End", preventDefault() {}});
          out.went = await pick.apply();
          const plan = brainPlan("fix-the-tests");
          out.plan = [plan.level, plan.kept];
          out.say = now(say);
        """)
        self.assertEqual(found["went"], {"think": 3})
        self.assertEqual(found["plan"], [3, True])
        self.assertEqual(found["say"], "3")

    def test_the_model_mark_shows_the_next_model_in_its_own_colour(self) -> None:
        self.assertIn("CHAT.brainPlan(desk.name)", DESK)
        self.assertIn('classList.toggle("is-next"', DESK)
        self.assertIn('addEventListener("harness:brain"', DESK)
        self.assertIn(".then(() => slider.applied())", DESK)  # This task's Apply
        css = (WEB / "desk.css").read_text(encoding="utf-8")
        self.assertIn(".tk-model-slot.is-next{color:var(--run)", css)
        for code in ("en", "zh"):
            self.assertIn("{now}", TEXTS[code]["desk.mark.next.still"])


if __name__ == "__main__":
    unittest.main()
