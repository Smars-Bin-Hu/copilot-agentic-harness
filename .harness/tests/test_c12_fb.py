"""1.7.38, the fixes after the real-task test C12 (TB-01 ... TB-19). The tests of the tasks themselves are with the code they test; the small ones that cross files are here."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

import support  # noqa: F401 - the engine on sys.path
from support import HarnessTestCase, pre_tool, use_packs
from taskcase import NAME, SESSION, TASK, TaskCase
from test_accept import SUMMARY, AcceptCase
from test_connection_find import LISTED, FindCase
from test_connections import ConnectionsCase

from core import approvals, config, connections, messages, outbox, pinfiles, toolpacks
from modules.gate import external
from modules.task import accept, cmdview, taskdesk

ENGINE = Path(__file__).resolve().parents[1] / "engine"
WEB = ENGINE / "modules" / "task" / "web"
NODE = shutil.which("node")


def run_node(script: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "check.js"
        file.write_text(script, encoding="utf-8")
        return subprocess.run([NODE, str(file)], capture_output=True, text=True, check=False)


def messages_language() -> str:
    return messages.language()


def real_pack(name: str) -> Dict[str, Any]:
    """A factory pack of this repository as `toolpacks.listed` gives it (the temporary copies of the tests carry none)."""
    folder = ENGINE.parent / "toolpacks" / name
    return {"folder": folder, "manifest": json.loads((folder / "toolpack.json").read_text(encoding="utf-8"))}


def between(source: str, start: str, end: str) -> str:
    return source[source.index(start): source.index(end)]


@unittest.skipUnless(NODE, "node is not installed")
class ApprovedCardTests(unittest.TestCase):
    def test_the_green_card_follows_how_far_the_board_got_in_telling_the_agent_and_a_call_the_agent_has_has_none(self) -> None:
        """C12 TB-02, 1.8.55 (work PC, FD5668), 1.9.2 (N5): a card stays only while the board is telling the agent, or when it could not (with the button). The calls the agent has (it heard, or the call ran)
        have no card any more: the held look (the stamp, the seal, the Undo ring) was their receipt, and the 15 s count after the send, which looked like an Undo window and was none, is gone."""
        desk = (WEB / "desk.js").read_text(encoding="utf-8")
        source = between(desk, "  const approvedCalls = new Map();", "  function greenCard(")
        script = r"""
const assert = require("assert");
const store = {};
global.localStorage = {getItem: (key) => (key in store ? store[key] : null), setItem: (key, value) => { store[key] = value; }};
let now = 1_000_000_000_000;
Date.now = () => now;
const desk = {name: "task-a", approved: [], opened: [], ran: []};
const DATA = {};  // the page's data: no `pace` in it, a computer as fast as the limits were written for
const iso = (ms) => new Date(ms).toISOString();
""" + source + r"""
greenCard = (kind, group, items, key, since) => ({kind, group, codes: items.map((item) => item.code), key, since, dataset: {}});
const cards = () => greenCards("approved").map((card) => card.group + ":" + card.codes.join(","));
// clicked: the server has not listed it yet; the answer said the agent waited: it has it, no card
approvedCalls.set("AB12CD", {at: now, how: "wait", title: "x"});
assert.deepStrictEqual(cards(), []);
// the board tells it in the background
approvedCalls.set("AB12CD", {at: now, how: "telling", title: "x"});
desk.approved = [{code: "AB12CD", title: "x", told: "telling", told_at: "", told_why: ""}];
assert.deepStrictEqual(cards(), ["telling:AB12CD"]);
// steered: the agent has it, no card, and no count runs
desk.approved = [{code: "AB12CD", title: "x", told: "steer", told_at: iso(now), told_why: ""}];
now += 5000;
assert.deepStrictEqual(cards(), []);
// it ran: the server lists it as ran: no card
desk.approved = [];
desk.ran = [{code: "AB12CD", ran_at: iso(now), opened: false, told: "steer", told_at: iso(now - 5000), told_why: ""}];
assert.deepStrictEqual(cards(), []);
assert.strictEqual(typeof countTick, "undefined"); assert.strictEqual(typeof COUNT_MS, "undefined");   // nothing counts down
approvedCalls.delete("AB12CD");                                                                          // the click of this page is let go once the server lists the call as ran
// the board could not tell it: the card stays, with no count
desk.ran = [];
desk.approved = [{code: "EF34AB", title: "y", told: "failed", told_at: "", told_why: "VS Code is closed."}];
// approved, ran, and the program did not write: an orange card of its own, which stays
desk.ran = [{code: "NW12RT", ran_at: iso(now - 3600000), unwritten: 1, written: 0, title: "w", told: "steer", told_at: "", told_why: ""}];
assert.deepStrictEqual(cards(), ["unwritten:NW12RT", "stuck:EF34AB"]);
closeApproved(["NW12RT"], null);                                                                         // its earlier card was closed: the news still shows
assert.deepStrictEqual(cards(), ["unwritten:NW12RT", "stuck:EF34AB"]);
closeApproved(["!NW12RT"], null);
greenCards("opened");                                                                                    // the other kind shares the closed list: it must not forget this one
assert.deepStrictEqual(cards(), ["stuck:EF34AB"]);
desk.ran = [];
assert.deepStrictEqual(cards(), ["stuck:EF34AB"]);
assert.strictEqual(greenCards("approved")[0].since, null);
now += 600000;
assert.deepStrictEqual(cards(), ["stuck:EF34AB"]);
// the button was pressed: telling until the server says how it went
tellingNow.set("EF34AB", now);
assert.deepStrictEqual(cards(), ["telling:EF34AB"]);
now += 9000;
assert.deepStrictEqual(cards(), ["stuck:EF34AB"]);
// the agent ran a call the board could not tell it about: it ran: no card
desk.approved = [];
desk.ran = [{code: "EF34AB", ran_at: iso(now), opened: false, told: "failed", told_at: "", told_why: "x"}];
assert.deepStrictEqual(cards(), []);
// a call the board said nothing of keeps its card; and an opened call is not an approved one
desk.ran = [];
desk.approved = [{code: "GH56IJ", title: "z", told: "", told_at: "", told_why: ""}];
desk.opened = [{code: "KL78MN", title: "o", names: ["tickets"], shown: ["tickets"], told: "message", told_at: iso(now), told_why: ""}];
assert.deepStrictEqual(cards(), ["stuck:GH56IJ"]);
assert.deepStrictEqual(greenCards("opened").map((one) => one.group + ":" + one.codes.join(",")), []);
// x closes the card; the approval stands
closeApproved(["GH56IJ"], null);
assert.deepStrictEqual(cards(), []);
// a click the server never listed: kept a moment, then dropped (it ran or ran out)
desk.approved = [];
approvedCalls.set("ZZ99ZZ", {at: now, how: "telling", title: "q"});
now += 7000;
assert.deepStrictEqual(cards(), ["telling:ZZ99ZZ"]);
now += 2000;
assert.deepStrictEqual(cards(), []);
// three approved together and told together: the agent has them: no card
desk.approved = ["A1", "B2", "C3"].map((code, i) => ({code, title: code, told: "steer", told_at: iso(now - 3000 + i * 1000), told_why: ""}));
assert.deepStrictEqual(cards(), []);
"""
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_close_button_hides_the_green_card_per_task_and_forgets_a_code_that_is_gone(self) -> None:
        """1.7.42: × on the Approved card. Only the card goes (the approval stands); kept per task in this browser; a code no longer approved is dropped; no storage: kept while the page is open."""
        desk = (WEB / "desk.js").read_text(encoding="utf-8")
        source = between(desk, "  const CLOSED_KEY = ", "  const agentWord = ")
        script = r"""
const assert = require("assert");
let store = {};
let broken = false;
global.localStorage = {getItem: (key) => { if (broken) throw new Error("no"); return key in store ? store[key] : null; }, setItem: (key, value) => { if (broken) throw new Error("no"); store[key] = value; }};
const desk = {name: "task-a"};
""" + source + r"""
closeApproved(["AB12CD"], new Set(["AB12CD", "EF34AB"]));
assert.deepStrictEqual([...closedApproved()], ["AB12CD"]);
desk.name = "task-b";
assert.deepStrictEqual([...closedApproved()], []);  // another task's card is not closed
desk.name = "task-a";
closeApproved([], new Set(["EF34AB"]));  // AB12CD ran or ran out: forgotten
assert.deepStrictEqual([...closedApproved()], []);
assert.deepStrictEqual(JSON.parse(store["tk-approved-closed"]), {});
broken = true;  // a browser that keeps nothing: closed while the page is open
closeApproved(["GH56IJ"], null);
assert.deepStrictEqual([...closedApproved()], ["GH56IJ"]);
"""
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr)
        card = between(desk, "  function greenCard(", "  // The card folds away")
        self.assertIn('shut.addEventListener("click", () => { closeApproved(items.map(closeKey), null); fold(card); });', card)
        self.assertNotIn("/api/", card.split("shut.addEventListener", 1)[1].split("\n", 1)[0])  # the × asks the server nothing: the approval stands

    def test_a_withdrawn_call_is_one_line_for_thirty_seconds(self) -> None:
        desk = (WEB / "desk.js").read_text(encoding="utf-8")
        source = between(desk, "  const GONE_MS = ", "  // The box over two held calls or more")
        script = r"""
const assert = require("assert");
let now = 1_000_000_000_000, timers = [];
Date.now = () => now;
global.setTimeout = (run, ms) => { timers.push(ms); return timers.length; };
global.clearTimeout = () => {};
const h = (tag, props, ...kids) => ({tag, props: props || {}, kids: kids.flat().filter(Boolean)});
const t = (key, values) => key + (values && values.n ? ":" + values.n : "");
const timeWords = (at) => at;
const paintLive = () => {};
const words = (node) => (typeof node === "string" ? node : [node.props.title || "", ...node.kids.map(words)].join(" "));
const desk = {withdrawn: []};
""" + source + r"""
assert.strictEqual(goneLine(), null);
desk.withdrawn = [{title: "comment 7", command: "tk comment T-7 x", created_at: "10:00", since: now / 1000 - 10}];
assert.strictEqual(goneLine().props.class, "wd-line");
assert.match(words(goneLine()), /desk\.outbox\.gone .*tk comment T-7 x comment 7/);  // the whole command is on hover
assert.strictEqual(timers.pop(), 20050);  // drawn again when the 30 s are over, however often the page was redrawn
desk.withdrawn.push({title: "b", command: "tk comment T-8 y", created_at: "10:00", since: now / 1000 - 1});
assert.match(words(goneLine()), /desk\.outbox\.gone\.many:2/);
assert.match(words(goneLine()), /tk comment T-7 x\n\ntk comment T-8 y/);
now += 40000;
assert.strictEqual(goneLine(), null);
desk.past = true; now -= 40000;
assert.strictEqual(goneLine(), null);  // a saved copy has no such line
"""
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_answer_to_approve_says_whether_the_agent_waited_and_the_card_uses_it(self) -> None:
        desk = (WEB / "desk.js").read_text(encoding="utf-8")
        self.assertIn("how: agentWord(data && data.result && data.result.agent)", desk)  # wait or telling: the card is green at once, before the next poll
        self.assertIn("landed([item.code]); SERVE.done();", desk)
        self.assertIn('ACTIONS.call("/api/tell", {task: desk.name, codes, opened: kind === "opened"}, {act: "tell"})', desk)  # the button: the board steers or sends, as it can (1.8.55); 1.9.x: worked out behind (actions.js)


SYSTEMS: Dict[str, Any] = {
    "sqlsys": {"reach": {"cli": ["sqlctl"]}, "env": "dev", "verbs": [{"pattern": r"\b-Q\b", "verb": "read"}, {"pattern": r"\b-i\b", "verb": "write"}], "rules": {"dev": {"write": "outbox"}}},
    "adosys": {
        "reach": {"cli": ["ado"]}, "env": "none", "toolpack": "ado",
        "commands": ["item", "comment", "update", "me"], "command": r"^(?:--json\s+|--(?:conn|org|project)\s+\S+\s+)*([a-z][\w-]*)",
        "verbs": [{"pattern": r"^(?:--json\s+|--(?:conn|org|project)\s+\S+\s+)*(?:[a-z]+\s+)?(?:--help|-h|--version)\s*$", "verb": "read"},
                  {"pattern": r"^(?:--json\s+|--(?:conn|org|project)\s+\S+\s+)*(?:comment|update)\b", "verb": "write"},
                  {"pattern": r"^(?:--json\s+|--(?:conn|org|project)\s+\S+\s+)*(?:item|me)\b", "verb": "read"}],
    },
}


class UnknownCommandTests(TaskCase):
    """C12 TB-03: an `ado` word the program does not have (the agent made it up) is refused with one line: not held on a card, not run."""

    def configure(self) -> None:
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")

    def term(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_a_made_up_command_is_denied_not_held(self) -> None:
        judged = external.classify("ado workitem 300105 --title x", SYSTEMS)
        self.assertEqual([(item.system, item.why, item.target, decision) for item, decision in judged], [("adosys", "command", "workitem", external.DENY)])

    def test_a_known_command_is_judged_by_the_verbs_as_before(self) -> None:
        for command, verb, decision in (("ado item 5", "read", external.ALLOW), ("ado comment 5 --text x", "write", external.OUTBOX), ("ado --json item 5", "read", external.ALLOW),
                                        ("ado --conn x comment 5", "write", external.OUTBOX), ("ado --help", "read", external.ALLOW), ("ado", "write", external.OUTBOX)):
            found = external.classify(command, SYSTEMS)
            self.assertEqual([(item.verb, item.why, decision) for item, decision in found], [(verb, "", decision)], command)

    def test_a_made_up_command_after_options_and_in_a_line_of_several_is_found(self) -> None:
        self.assertEqual([item.why for item, _ in external.classify("ado --conn x --json workitem 5", SYSTEMS)], ["command"])
        found = external.classify("ado item 5; ado commit 5", SYSTEMS)
        self.assertEqual([(item.why, decision) for item, decision in found], [("", external.ALLOW), ("command", external.DENY)])

    def test_a_system_that_lists_no_commands_is_left_as_it_was(self) -> None:
        plain = {"adosys": {k: v for k, v in SYSTEMS["adosys"].items() if k not in ("commands", "command")}}
        found = external.classify("ado workitem 5", plain)
        self.assertEqual([(item.why, item.verb, item.named) for item, _ in found], [("", "write", False)])

    def test_the_hook_says_one_line_and_leaves_no_card(self) -> None:
        self.configure()
        self.new()
        denied = self.term("ado workitem 300105 --title x")
        self.assertEqual(denied["permissionDecision"], "deny")
        reason = denied["permissionDecisionReason"]
        self.assertIn("`ado`", reason)
        self.assertIn("`workitem`", reason)
        self.assertIn("ado --help", reason)
        self.assertNotIn("\n", reason.strip())
        self.assertNotIn("approve", reason.lower())
        self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [], "no card, no code")
        self.assertEqual(outbox.pending_for(self.root, TASK), [])
        self.assertEqual(self.term("ado item 5"), {})

    def test_the_real_ado_pack_lists_its_commands_for_its_own_program_only(self) -> None:
        ado = real_pack("ado")
        kind = json.loads((ado["folder"] / "types" / "azure-devops.json").read_text(encoding="utf-8"))
        own = toolpacks.own_commands(ado, kind)
        self.assertIn("comment", own)
        self.assertNotIn("workitem", own)
        self.assertEqual(own, ado["manifest"]["commands"])
        sql = real_pack("sqlserver")
        sql_kind = json.loads(next((sql["folder"] / "types").glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(toolpacks.own_commands(sql, sql_kind), [], "a program the pack does not bring has no word list")
        self.assertEqual(toolpacks.own_commands(ado, dict(kind, cli=["az"])), [], "az is not the pack's own program")

    def test_the_real_ado_types_command_pattern_finds_the_word_after_the_global_options(self) -> None:
        import re

        ado = real_pack("ado")
        kind = json.loads((ado["folder"] / "types" / "azure-devops.json").read_text(encoding="utf-8"))
        system = {"commands": ado["manifest"]["commands"], "command": kind["command"]}
        for args, word in (("workitem 5", "workitem"), ("--json why 7", ""), ("--conn x --org y --json run 7", ""), ("--conn x deploy 3", ""), ("--help", ""), ("--conn x commit 7", "commit")):
            self.assertEqual(external.unknown_command(system, args), word, args)
        self.assertTrue(re.compile(kind["command"]))


class RealAdoPackTests(HarnessTestCase):
    """The ado pack as it ships, turned on with a connection: what the gate and the card read from it."""

    def systems(self) -> Dict[str, Any]:
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")
        return config.policy_or_empty(self.root, "tools")["systems"]

    def test_the_system_of_the_ado_connection_carries_the_commands_of_its_program_and_the_gate_refuses_a_made_up_one(self) -> None:
        systems = self.systems()
        self.assertIn("comment", systems["ado"]["commands"])
        self.assertEqual(external.validate(systems), [])
        for command in ("ado workitem 300105", "ado --conn ado commit 300105", "ado --json workitems 5"):
            found = external.classify(command, systems)
            self.assertEqual([(item.why, decision) for item, decision in found], [("command", external.DENY)], command)
        for command, decision in (("ado item 5", external.ALLOW), ("ado --conn ado comment 5 --text x", external.OUTBOX), ("ado queue orders-ci", external.OUTBOX), ("ado --version", external.ALLOW)):
            self.assertEqual([(item.why, d) for item, d in external.classify(command, systems)], [("", decision)], command)

    def test_a_curl_write_shows_what_it_sends_on_its_card(self) -> None:
        """C12 TB-16: `curl -d '...'` held with no word of what it writes."""
        systems = self.systems()
        base = "https://dev.azure.com/acme/demo/_apis/wit/workItems/300110/comments?api-version=7.1-preview.4"
        for line, text in ((f"""curl -s -X POST -H 'Content-Type: application/json' -d '{{"text":"C12 curl test"}}' {base}""", '{"text":"C12 curl test"}'),
                           (f"""curl -X POST --data "{{\\"text\\": \\"two words\\"}}" {base}""", '{"text": "two words"}'),
                           (f"curl -X POST {base} --json '{{\"a\": 1}}'", '{"a": 1}'),
                           (f"curl -X POST -d plain {base}", "plain")):
            found = taskdesk.call_words(line, systems["ado-curl"], self.root, self.root)
            self.assertEqual(found["body"]["text"], text, line)
        folder = self.root / "t1"
        folder.mkdir()
        (self.root / "body.json").write_text('{"text":"outside"}', encoding="utf-8")
        (folder / "body.json").write_text('{"text":"from a file"}', encoding="utf-8")
        outside = taskdesk.call_words(f"curl -X POST --data-binary @body.json {base}", systems["ado-curl"], folder, self.root)
        self.assertTrue(outside["body"]["missing"], "a file outside the task folder is not read for the card")
        inside = taskdesk.call_words(f"curl -X POST --data-binary @t1/body.json {base}", systems["ado-curl"], folder, self.root)
        self.assertEqual((inside["body"]["from"], inside["body"]["text"]), ("file", '{"text":"from a file"}'))
        self.assertIsNone(taskdesk.call_words(f"curl -s {base}", systems["ado-curl"], folder, self.root)["body"], "a read says no body")


SCRIPT = "DEV/_manual/load.sql"


class PinnedFilesTests(TaskCase):
    """C12 TB-05: the card shows the script `sqlcmd -i <path from the repository root>` runs, and the approval keeps what the file held: a file that changed after the person approved is held again."""

    def configure(self) -> None:
        (self.root / ".harness" / "policies" / "tools.override.json").write_text(json.dumps({"systems": SYSTEMS}), encoding="utf-8")

    def term(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def script(self, text: str = "UPDATE orders SET w = 'WH-01' WHERE w IS NULL;\n") -> Path:
        path = self.root / TASK / SCRIPT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def approve(self) -> str:
        code = approvals.pending(self.root, 10, file=approvals.ACTIONS)[0]["code"]
        outbox.approve_action(self.root, reader=lambda _prompt: code, interactive=True, out=io.StringIO())
        return code

    @property
    def line(self) -> str:
        return f"sqlctl -S h -i {TASK}/{SCRIPT} -v Day=1"

    def test_the_path_from_the_repository_root_is_found_and_the_card_shows_the_script(self) -> None:
        self.configure()
        self.new()
        self.script()
        self.assertEqual(self.term(self.line)["permissionDecision"], "deny")
        card = taskdesk.outbox_view(self.root, TASK)[0]
        shown = card["layout"]["script"]
        self.assertIsNotNone(shown, "the card showed the command and no script")
        self.assertEqual((shown["path"], shown["lines"]), (f"{TASK}/{SCRIPT}", 1))
        self.assertIn("WH-01", shown["text"])

    def test_a_bare_name_a_path_from_the_terminal_and_a_cd_are_found_too_and_a_file_outside_is_not(self) -> None:
        self.new()
        self.script()
        folder = self.root / TASK
        for command, cwd in ((f"sqlctl -i {SCRIPT}", ""), (f"sqlctl -i load.sql", str(folder / "DEV" / "_manual")), (f"cd {TASK}/DEV/_manual && sqlctl -i load.sql", ""), (f"sqlctl -i {TASK}/{SCRIPT}", str(self.root))):
            found = cmdview.layout(command, folder, self.root, cwd)["script"]
            self.assertIsNotNone(found, command)
            self.assertIn("WH-01", found["text"])
        (self.root / "outside.sql").write_text("select 1;\n", encoding="utf-8")
        self.assertIsNone(cmdview.layout("sqlctl -i outside.sql", folder, self.root, "")["script"])
        self.assertIsNone(cmdview.layout("sqlctl -i ../../../outside.sql", folder, self.root, "")["script"])
        self.assertEqual(pinfiles.pins("sqlctl -i outside.sql", self.root, TASK), {})

    def test_what_the_file_held_at_the_approval_is_kept_and_the_command_runs_while_it_is_the_same(self) -> None:
        self.configure()
        self.new()
        self.script()
        self.term(self.line)
        self.approve()
        kept = approvals.approved(self.root, SESSION, 10, file=approvals.ACTIONS)[0]["files"]
        self.assertEqual(list(kept), [SCRIPT])
        self.assertEqual(len(kept[SCRIPT]), 64)
        self.assertEqual(self.term(self.line), {}, "the same file: the approved command runs once")
        self.assertEqual(self.term(self.line)["permissionDecision"], "deny", "once")

    def test_a_file_that_changed_after_the_approval_is_held_again_with_the_reason(self) -> None:
        self.configure()
        self.new()
        path = self.script()
        self.term(self.line)
        first = self.approve()
        path.write_text("DELETE FROM orders;\n", encoding="utf-8")  # the agent edits the script after the person read it
        denied = self.term(self.line)
        self.assertEqual(denied["permissionDecision"], "deny")
        self.assertIn(SCRIPT, denied["permissionDecisionReason"])
        pending = approvals.pending(self.root, 10, file=approvals.ACTIONS)
        self.assertEqual(len(pending), 1)
        self.assertNotEqual(pending[0]["code"], first, "a new call, a new code")
        self.assertEqual(approvals.approved(self.root, SESSION, 10, file=approvals.ACTIONS), [], "the approval was spent on the old file")
        self.assertIn("DELETE FROM", taskdesk.outbox_view(self.root, TASK)[0]["layout"]["script"]["text"], "the new card shows the file as it is now")
        self.approve()
        self.assertEqual(self.term(self.line), {}, "approved again, as the file is now")

    def test_a_file_that_appears_or_goes_after_the_approval_is_a_change_too(self) -> None:
        self.configure()
        self.new()
        self.term(self.line)  # the script is not there yet: the person approves a command that names a file that is missing
        self.approve()
        self.script()
        self.assertEqual(self.term(self.line)["permissionDecision"], "deny")
        self.approve()
        self.assertEqual(self.term(self.line), {})
        self.term(self.line)
        self.approve()
        (self.root / TASK / SCRIPT).unlink()
        self.assertEqual(self.term(self.line)["permissionDecision"], "deny")

    def test_a_command_that_names_no_file_is_not_held_to_one_and_an_old_approval_keeps_working(self) -> None:
        self.configure()
        self.new()
        self.term("sqlctl -S h -v Day=1 -x")
        self.approve()
        self.assertEqual(approvals.approved(self.root, SESSION, 10, file=approvals.ACTIONS)[0]["files"], {})
        self.assertEqual(self.term("sqlctl -S h -v Day=1 -x"), {})
        self.assertEqual(pinfiles.changed(None, {"a": "1"}), [], "an approval of before 1.7.38 kept no files")
        self.assertEqual(pinfiles.changed({}, {"a": "1"}), ["a"])
        self.assertEqual(pinfiles.changed({"a": "1", "b": "2"}, {"a": "1", "b": "3", "c": "4"}), ["b", "c"])


class WordsToTheAgentTests(HarnessTestCase):
    """C12 TB-09 (no doubled stops where the person's line meets the template) and TB-10 (the code is for the wait, never for the chat)."""

    NOTES = ("Use this text instead: 'C12 dismiss test two.'", "Do not write, just SELECT with a SELECT.", "do not write", "换成 'two'。", "ends with a quote'")

    def entry(self, reason: str, note: str) -> Dict[str, Any]:
        return {"code": "AB12CD", "reason": reason, "note": note, "state": "dismissed"}

    def test_the_persons_line_is_quoted_on_a_line_of_its_own_and_no_stop_is_doubled(self) -> None:
        import re

        for note in self.NOTES:
            for text in (outbox.decided(self.entry("command", note))["next"], outbox.owed_dismissed(self.entry("command", note))):
                self.assertIn(note, text)
                rest = text.replace(note, "")
                self.assertNotRegex(rest, r"[.。]\s*[.。]", (note, text))
                self.assertNotRegex(rest, r"[.。]['\"”]\s*[.。]", (note, text))
                self.assertIn(f'"{note}"' if messages_language() == "en" else f"“{note}”", text)
        for text in (outbox.decided(self.entry("later", ""))["next"], outbox.owed_dismissed(self.entry("", ""))):
            self.assertNotIn("..", text)
            self.assertNotIn("。。", text)
            self.assertNotIn("The user wrote", text)
            self.assertNotIn("用户写的是", text)

    def test_the_history_and_draft_line_keeps_the_kind_and_the_line_as_before(self) -> None:
        self.assertTrue(outbox.reason_text("command", "two").endswith(": two"))
        self.assertEqual(outbox.reason_text("later"), outbox.reason_words("later"))

    def test_the_held_call_tells_the_agent_to_keep_the_code_for_its_wait(self) -> None:
        action = external.Action("tickets", "none", "write", "", "tk comment T-1 x")
        from modules.gate import rules

        text = rules.external_outbox(action, "tk comment T-1 x", "AB12CD", 10, "")
        self.assertIn("wait --approval AB12CD", text)
        self.assertEqual(text.count("AB12CD"), 1, "1.9.2 (U12): the code stands only in the wait command, which the agent must run; no sentence says it again")
        tail = text[text.index("wait --approval") + 20:]
        self.assertTrue("Do not write it in the chat" in tail or "不要把它写进聊天" in tail, tail)
        self.assertTrue("do not tell it to the user" in tail or "也不要告诉用户" in tail, tail)
        self.assertNotIn("AB12CD", messages.text("wait.approval.timeout", seconds=540, code="AB12CD"), "the end-your-turn text no longer asks for the code")
        self.assertIn("never write its code", messages.text("wait.approval.timeout", seconds=540, code="X")) if messages_language() == "en" else None


class WaitingForAPersonIsNotToolTimeTests(unittest.TestCase):
    """C12 TB-04: `harness wait --approval` and a question to the person were counted as tools running; the report of a task that waited nine minutes said the tools ran nine minutes."""

    def parse(self, rows: list) -> dict:
        from core import copilot_events

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events.jsonl"
            path.write_text("\n".join(json.dumps(item) for item in rows) + "\n", encoding="utf-8")
            return copilot_events.read(path)

    def rows(self, tool: str, arguments: dict, seconds: float = 539.0) -> list:
        from datetime import datetime, timezone

        from test_taskboard import row

        start = datetime(2026, 1, 1, 10, 0, 0, tzinfo=timezone.utc)
        return [
            row("user.message", start, 0, content="go", delivery="idle"),
            row("assistant.turn_start", start, 0),
            row("assistant.message", start, 5, model="m1"),
            row("tool.execution_start", start, 5, toolCallId="t1", toolName=tool, arguments=arguments),
            row("tool.execution_complete", start, 5 + seconds, toolCallId="t1", success=True),
            row("assistant.turn_end", start, 5 + seconds),
        ]

    def test_a_wait_for_the_approval_is_the_persons_time(self) -> None:
        from modules.task import taskinsight

        for command in ("harness wait --approval E773B7", "python3 .harness/engine/cli.py wait --approval E773B7 --timeout 540", "cd x && harness.cmd wait --approval AB12CD"):
            prompt = self.parse(self.rows("bash", {"command": command}))["prompts"][0]
            self.assertEqual(round(prompt["approval_s"]), 539, command)
            self.assertEqual(prompt["tools"][0]["seconds"], 0.0)
            split = taskinsight.split(dict(prompt, next_at=None))
            self.assertEqual((round(split["approval_s"]), round(split["tool_s"])), (539, 0), command)

    def test_a_question_to_the_person_is_too(self) -> None:
        prompt = self.parse(self.rows("ask_user", {"question": "Which?", "choices": ["a"]}, 132.0))["prompts"][0]
        self.assertEqual(round(prompt["approval_s"]), 132)

    def test_a_command_that_only_mentions_the_words_and_other_waits_are_tools(self) -> None:
        for command in ("harness wait --run 'sqlcmd -Q x' --until DONE", "grep -n 'wait --approval' notes.md", "harness approve-action"):
            prompt = self.parse(self.rows("bash", {"command": command}, 40.0))["prompts"][0]
            self.assertEqual(prompt["approval_s"], 0.0, command)
            self.assertEqual(round(prompt["tools"][0]["seconds"]), 40, command)


class FindByEnvironmentTests(FindCase):
    """C12 TB-06 (an environment word filters) and TB-07 (the line at the start of a chat and `find` count the same connections) and TB-08 (do not preselect PROD)."""

    def names(self, words: str, **extra: Any) -> list:
        return [one["alias"] for one in connections.find(self.root, words, **extra)["matches"]]

    def test_an_environment_word_leaves_out_the_other_environments_but_keeps_what_has_none(self) -> None:
        self.assertEqual(self.names("sales warehouse dev"), ["orders-dev", "hr-dev"])
        self.assertEqual(self.names("work items dev")[0], "ado", "a ticket board has no environment: it stays when it fits another word, and comes first (it fits the most)")
        self.assertNotIn("orders-ist", self.names("work items dev"))
        self.assertEqual(self.names("sales prod"), [], "no connection in that environment: nothing, so the agent says so and asks")
        self.assertEqual(sorted(self.names("dev ist")), ["hr-dev", "orders-dev", "orders-ist"], "two environments asked: both")
        found = connections.find(self.root, "sales dev")
        self.assertEqual(found["envs"], ["dev"])
        self.assertEqual(connections.find(self.root, "sales")["envs"], [])

    def test_a_word_that_is_not_an_environment_of_the_harness_filters_nothing(self) -> None:
        self.assertEqual(self.names("sales uat"), ["orders-dev", "orders-ist"])

    def test_the_line_at_the_start_of_a_chat_and_find_see_the_same_connections_all_of_them(self) -> None:
        """C12 FB-3, H6: every connection counts and is found, none is marked: the host holds what is saved, the rest works through `harness as`."""
        self.company(dict(LISTED, **{"orders-prod": {"type": "sqlserver", "env": "prod", "host": "localhost", "port": "14333", "auth": "sql", "about": "Sales orders, production"}}))
        self.assertEqual(sorted(connections.window_aliases(self.root)), ["ado", "hr-dev", "orders-dev", "orders-ist", "orders-prod"])
        told = self.start()
        self.assertIn("4 SQL Server", told)
        self.assertNotIn("orders-prod", told, "layer 0 names no connection")
        done = self.cli("connections", "find", "sales", "prod").stdout
        self.assertIn("orders-prod", done)
        self.assertNotIn("away", done.lower())

    def test_when_more_than_one_fits_the_agent_is_told_not_to_preselect_prod(self) -> None:
        text = self.cli("connections", "find", "sales", "orders").stdout
        self.assertIn(messages.text("connections.ask"), text)
        one = self.cli("connections", "find", "people").stdout
        self.assertNotIn(messages.text("connections.ask"), one)
        for reason in ("connection",):
            self.assertIn(messages.text("connections.ask"), outbox.follow_text(reason))
        for reason in ("command", "later", "other_way", ""):
            self.assertNotIn(messages.text("connections.ask"), outbox.follow_text(reason))


class BoardClosesByItselfTests(AcceptCase):
    """C12 TB-12: a promoted task closed only while a page of the board was open, and its TASK.md still said "waiting for the user to check and promote"."""

    def status(self) -> str:
        text = (self.task / "TASK.md").read_text(encoding="utf-8")
        return next(line for line in text.splitlines() if line.startswith(("- **Status", "- **状态")))

    def test_the_server_does_not_close_a_promoted_task_on_its_own_clock(self) -> None:
        self.promoted()
        self.stop()
        board = self.board()
        calls = iter([False, False, True])  # two looks, then the server stops
        board.sweep_loop(wait=lambda _seconds: next(calls))
        self.assertEqual(self.data()["status"], "open")  # 1.9.4: it waits for the person's Accept

    def test_the_loop_ends_with_the_server_and_a_look_that_fails_does_not_end_it(self) -> None:
        board = self.board()
        board.apply_local = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[assignment]
        calls = iter([False, False, False, True])
        board.sweep_loop(wait=lambda _seconds: next(calls))
        board.sweeping.set()
        board.sweep_loop(wait=board.sweeping.wait)  # already set: returns at once

    def today(self) -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def test_the_status_of_task_md_says_it_was_promoted_and_waits_for_the_accept(self) -> None:
        self.promoted()
        self.assertIn(messages.text("accept.status.committed", date=self.today()), self.status())
        updated = next(line for line in (self.task / "TASK.md").read_text(encoding="utf-8").splitlines() if line.startswith(("- **Updated", "- **更新")))
        self.assertIn(self.today(), updated)

    def test_accept_and_close_writes_the_status_too_and_other_lines_are_left_alone(self) -> None:
        self.new(kind="rca")
        before = (self.task / "TASK.md").read_text(encoding="utf-8")
        self.deliver("--summary", SUMMARY)
        self.stop()
        self.board().act("accept", NAME, "act")
        after = (self.task / "TASK.md").read_text(encoding="utf-8")
        self.assertIn(messages.text("accept.status.accepted", date=self.today()), self.status())
        mine = lambda text: [line for line in text.splitlines() if not line.startswith(("- **Status", "- **状态", "- **Updated", "- **更新"))]  # noqa: E731
        self.assertEqual(mine(before), mine(after))

    def test_a_task_md_with_no_status_line_is_left_as_it_is(self) -> None:
        self.new(kind="rca")
        (self.task / "TASK.md").write_text("# my own notes\n\nnothing like the template\n", encoding="utf-8")
        self.assertFalse(accept.mark_done(self.root, TASK, "accept.status.accepted"))
        self.assertEqual((self.task / "TASK.md").read_text(encoding="utf-8"), "# my own notes\n\nnothing like the template\n")
        (self.task / "TASK.md").unlink()
        self.assertFalse(accept.mark_done(self.root, TASK, "accept.status.accepted"))


@unittest.skipUnless(NODE, "node is not installed")
class FooterOfTheLiveTabTests(unittest.TestCase):
    def test_a_busy_chat_whose_agent_waits_on_a_held_call_does_not_say_working(self) -> None:
        """C12 TB-15: the header said "an outside call waits for your approval" and the foot said "Working . 54 s"."""
        source = between((WEB / "live.js").read_text(encoding="utf-8"), "  // 1.9.2 (U8): the task's one state, the same the list and the head draw", "  // The calm states")
        script = r"""
const assert = require("assert");
const t = (key) => key;
const st = {needs: [], answer: false};
const classes = new Set();
const root = {classList: {toggle(name, on) { if (on) classes.add(name); else classes.delete(name); }}};
const life = {hidden: false}, lifeLabel = {}, lifeSep = {hidden: false}, lifeRun = {hidden: false}, lifeMark = {hidden: true};
const stateWord = (state) => "word." + state;  // common.js: the one word of a state (here its key)
const whyWord = (why) => (why ? "why." + why : "");
const stuckTip = () => "stuck";
const STATEV = {take: (row) => row};
const stateInfo = (row) => ({state: row.state, why: row.state_why || "", word: stateWord(row.state), working: row.state === "working", starting: row.state_why === "starting", stuck: row.state_why === "stuck", since: row.working_since ? Date.parse(row.working_since) : NaN});
let kind = "", label = "", clock = "";
const setClass = (node, value) => { kind = value; }, setText = (node, value) => { if (node === lifeLabel) label = value; };  // lifeDoing and lifeBack (B15/B16) are set too
const running = () => { clock = "run"; }, stopped = () => { clock = "stop"; };
const lifeDoing = {hidden: false}, lifeBack = {hidden: false}, backList = {hidden: false, dataset: {}, replaceChildren() {}};  // B15/B16: what it does now, shells that run on
const order = () => [], wordOf = () => "";
const JOBS = {list: () => []};  // common.js: the watched jobs (1.9.33); none here
st.full = new Map(); st.skew = 0; st.task = "t/a";
""" + source + r"""
paintBack = () => {};  // the line of background work and watched jobs is not what this test looks at
const busy = {bound: true, state: "busy", started: "2026-11-08T10:00:00Z"};
paintLife(busy);
assert.strictEqual(label, "word.working");
assert.ok(kind.includes("run") && classes.has("is-busy") && clock === "run");
st.answer = true;  // the agent sits in `harness wait --approval`
paintLife(busy);
assert.strictEqual(label, "desk.live.approval");
assert.ok(kind.includes("paused") && !classes.has("is-busy") && clock === "stop" && lifeRun.hidden);
st.answer = false;
paintLife({bound: true, state: "idle"});
assert.strictEqual(label, "word.quiet");
st.answer = true;  // a wait without a busy chat changes nothing
paintLife({bound: true, state: "idle"});
assert.strictEqual(label, "word.quiet");
// 1.9.2 (U8): with the row's own state the line says that state and nothing else, whatever the chat says
st.answer = false;
st.row = {name: "a", state: "waiting", state_why: "accept", state_v: 5, working_since: ""};
paintLife(busy);  // the chat is busy (the turn is still writing), the task waits: the line says Waits, with its reason as the second word, and no running clock
assert.strictEqual(label, "word.waiting");
assert.ok(kind.includes("paused") && !classes.has("is-busy") && clock === "stop" && lifeRun.hidden && lifeMark.hidden);
st.row = {name: "a", state: "working", state_why: "turn", state_v: 6, working_since: "2026-11-08T10:00:00Z"};
paintLife({bound: true, state: "idle"});  // the chat says idle, the row says Working: the row wins; the clock runs from `working_since`
assert.strictEqual(label, "word.working");
assert.ok(kind.includes("run") && classes.has("is-busy") && clock === "run" && !lifeRun.hidden);
st.row = {name: "a", state: "working", state_why: "stuck", state_v: 7, working_since: "2026-11-08T10:00:00Z"};
paintLife(busy);
assert.strictEqual(label, "word.working");  // stuck is a mark on Working, not another word
assert.strictEqual(lifeMark.hidden, false);
"""
        done = run_node(script)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_page_tells_the_live_tab_when_the_agent_waits_and_the_words_exist(self) -> None:
        from core import messages

        self.assertIn('answer: (desk.outbox || []).some((item) => item.agent === "wait")', (WEB / "desk.js").read_text(encoding="utf-8"))
        for language in ("en", "zh"):
            self.assertIn("desk.live.approval", messages.table(language))

    def test_the_bar_never_steps_aside_it_has_room_instead(self) -> None:
        """C12 TB-14 was fixed by fading the bar; 1.9.5 (U-d) keeps it always and ends the page above it."""
        css = (WEB / "live.css").read_text(encoding="utf-8")
        self.assertNotIn(".rp-bar.aside", css)
        self.assertIn("scroll-padding-bottom:96px", css)


class TheHooksProbeDoesNotOverwriteTheBoardsAnswerTests(ConnectionsCase):
    """C12 TB-13: a few minutes after a connection passed its test, the board said "1 connection does not answer". The probe of a chat's first step runs in VS Code's environment, which has no identity
    for a connection signed in on the board; it wrote "denied" over the board's "ok"."""

    def states(self) -> dict:
        from core import reach

        return {key: line["state"] for key, line in reach.read(self.root).items()}

    def test_the_run_started_by_a_chat_checks_a_signed_in_connection_the_way_the_board_does(self) -> None:
        from modules.gate import commands

        connections.save(self.root, "db-dev", {"account": "alice", "password": "right"})
        found = commands.tools_reach(self.root, True)
        lines = {(line["system"], line["env"]): line["state"] for line in found["envs"]}
        self.assertEqual(lines[("db-dev", "dev")], "ok", "it has the identity kept here")
        self.assertEqual(lines[("db-ist", "ist")], "denied", "no identity is kept for this one: the answer of VS Code's own environment, as before")

    def test_a_probe_that_the_board_ran_stays_ok_when_the_hooks_run_comes_after(self) -> None:
        from modules.gate import commands

        connections.save(self.root, "db-dev", {"account": "alice", "password": "right"})
        connections.probe_all(self.root)
        self.assertEqual(self.states()["db-dev:dev"], "ok")
        commands.tools_reach(self.root, True)
        self.assertEqual(self.states()["db-dev:dev"], "ok")

    def test_a_warning_line_before_the_answer_is_not_another_identity(self) -> None:
        from core import reach

        needs = {"expect": r"^(\S+)\s*$"}
        self.assertEqual(reach._judge(needs, 0, "UserWarning: something\ntest.person@acme.example\n"), (reach.OK, "", "test.person@acme.example"))  # noqa: SLF001
        self.assertEqual(reach._judge(needs, 0, "two words\n")[0], reach.DENIED)  # noqa: SLF001


class ShippedKnowledgeBaseTests(HarnessTestCase):
    """C12 TB-17: an unzip over a copy replaced the imported knowledge base's `README.md` with the shipped placeholder."""

    def test_the_repository_ships_no_knowledge_base_folder_at_all(self) -> None:
        """C12 N1 (FC): an empty `.gitkeep` made an imported git knowledge base dirty (Pack for colleagues refused, doctor said uncommitted). Nothing is shipped there now: the folder is made when one is imported."""
        import subprocess

        top = ENGINE.parents[1]
        listed = subprocess.run(["git", "-C", str(top), "ls-files", "--", "knowledge-base"], capture_output=True, text=True, check=False)
        if listed.returncode != 0:
            self.skipTest("not a git checkout")
        self.assertEqual(listed.stdout.strip(), "", "a file of the repository in knowledge-base/")

    def test_a_copy_made_before_still_counts_as_empty_and_a_gitkeep_is_no_content(self) -> None:
        from core import company, reinstall
        from modules.task import setupjob

        (self.root / "knowledge-base").mkdir(exist_ok=True)
        (self.root / "knowledge-base" / ".gitkeep").write_text("", encoding="utf-8")
        self.assertEqual(setupjob.held_in(self.root), [])
        (self.root / "knowledge-base" / "README.md").write_text("# Knowledge Base\n", encoding="utf-8")
        self.assertEqual(setupjob.held_in(self.root), [])
        self.assertTrue(reinstall.is_placeholder(self.root / "knowledge-base"))
        self.assertEqual(company.PLACEHOLDER, {"README.md", ".gitkeep"})


class SqlServerSkillTests(unittest.TestCase):
    def test_no_example_of_the_skill_uses_a_windows_sign_in_the_connection_may_not_have(self) -> None:
        """C12 TB-18: the example said `sqlcmd -E`; the agent copied it, and the connection (a SQL account) did not take it."""
        import re

        text = (ENGINE.parent / "toolpacks" / "sqlserver" / "skills" / "sqlserver-jobs" / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"sqlcmd[^\n`]* -E\b", text), [], "an example with -E")
        self.assertIn("A SQL account has no `-E`", text)
        self.assertIn("harness connections find", text)


if __name__ == "__main__":
    unittest.main()
