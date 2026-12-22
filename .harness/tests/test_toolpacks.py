"""Tool packs (1.7.12): one folder per outside tool, installed by a person or from the company pack. The tool here is made up: `tracker`."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from support import HarnessTestCase, pre_tool, use_packs

from core import approvals, company, config, filecache, toolpacks, launchenv, connections, skillcatalog, skillcheck
from core.toolpacks import ToolpackError

SKILL = "---\nname: {name}\ndescription: 'Read a ticket of the tracker and draft a comment for the person to approve. Use when a task names a ticket.'\ntype: workflow\nspecificTo: generic\n---\n\n# Ticket\n\nRead it.\n"
KIND = {
    "type": "tracker", "label": "Tracker", "cli": ["tracker"],
    "fields": {"org": {"label": "Organisation"}},
    "match": "--org\\s+{org}\\b",
    "auth": {"own": {"identity": "env", "env": {"TRACKER_TOKEN": "password"}}},
    "test": "tracker --org {org} whoami",
    "verbs": [{"pattern": "\\b(?:get|list)\\b", "verb": "read"}, {"pattern": "\\bcomment\\b", "verb": "write"}],
}
SYSTEMS = {"systems": {"tracker-board": {"reach": {"cli": ["tracker"], "when": "--board"}, "env": "none",
                                         "verbs": [{"pattern": "\\bget\\b", "verb": "read"}, {"pattern": "\\bcomment\\b", "verb": "write"}],
                                         "rules": {"none": {"read": "allow", "write": "outbox"}}}}}


def make(folder: Path, name: str = "tracker", version: str = "1.0.0", skills=("tracker-ticket",), **extra) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": 1, "name": name, "version": version, "harness": "1.7.0", "description": "A made-up tracker.",
                "needs": {"programs": ["tracker"], "trust": ["NODE_EXTRA_CA_CERTS"]}}
    manifest.update(extra)
    (folder / "toolpack.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "types").mkdir(exist_ok=True)
    (folder / "types" / "tracker.json").write_text(json.dumps(KIND), encoding="utf-8")
    (folder / "rules.json").write_text(json.dumps(SYSTEMS), encoding="utf-8")
    for skill in skills:
        (folder / "skills" / skill).mkdir(parents=True, exist_ok=True)
        (folder / "skills" / skill / "SKILL.md").write_text(SKILL.format(name=skill), encoding="utf-8")
    return folder


class ToolpackCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.outside = Path(holder.name)
        self.source = make(self.outside / "tracker")


class Install(ToolpackCase):
    def test_a_toolpack_brings_its_kind_its_systems_its_skills_and_its_trust_variable(self) -> None:
        done = toolpacks.add(self.root, str(self.source))
        self.assertEqual((done["installed"], done["skills"]), ("tracker", ["tracker-ticket"]))
        self.assertFalse((self.root / ".github/skills/tracker-ticket").exists(), "2.0: read in the pack, not copied")
        self.assertEqual(sorted(item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])), ["tracker-ticket"])
        self.assertIn("tracker", connections.types(self.root))
        system = config.load_policy(self.root, "tools")["systems"]["tracker-board"]
        self.assertEqual(system["toolpack"], "tracker")
        self.assertEqual(toolpacks.trust_vars(self.root), ["NODE_EXTRA_CA_CERTS"])
        self.assertEqual(launchenv.trusted_by(self.root), ["REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS"])
        self.assertIn("tracker-", skillcheck.prefixes(self.root))
        warned = skillcheck.check_all(self.root, ["tracker-ticket"])[0]["warnings"]
        self.assertFalse([line for line in warned if "generic-" in line], "its name is an owned prefix")

    def test_the_gate_judges_the_tool_packs_calls_and_the_persons_override_still_wins(self) -> None:
        toolpacks.add(self.root, str(self.source))
        held = self.hook(pre_tool("s-conn", "run_in_terminal", {"command": "tracker --board X comment 'done'"}))
        self.assertEqual(held.get("permissionDecision"), "deny", held)
        self.assertIn("tracker-board", json.dumps(held, ensure_ascii=False))
        self.assertNotEqual(self.hook(pre_tool("s-conn", "run_in_terminal", {"command": "tracker --board X get 12"})).get("permissionDecision"), "deny")
        (self.root / ".harness/policies/tools.override.json").write_text(json.dumps({"systems": {"tracker-board": {"rules": {"none": {"read": "deny"}}}}}), encoding="utf-8")
        self.assertEqual(config.load_policy(self.root, "tools")["systems"]["tracker-board"]["rules"]["none"]["read"], "deny")

    def test_the_first_tool_pack_that_brings_a_type_keeps_it(self) -> None:
        first = make(self.outside / "atracker", name="atracker", skills=())
        (first / "types" / "tracker.json").write_text(json.dumps(dict(KIND, label="Company tracker")), encoding="utf-8")
        toolpacks.add(self.root, str(first))
        toolpacks.add(self.root, str(self.source))
        self.assertEqual(connections.types(self.root)["tracker"]["label"], "Company tracker")
        self.assertEqual(connections.types(self.root)["tracker"]["toolpack"], "atracker")

    def test_what_is_wrong_is_refused_and_nothing_is_written(self) -> None:
        cases = {
            "name": make(self.outside / "a", name="Bad-Name", skills=()),
            "reserved": make(self.outside / "b", name="generic", skills=()),
            "skill": make(self.outside / "c", skills=("other-skill",)),
            "harness": make(self.outside / "d", harness="9.0.0"),
            "type": make(self.outside / "e"),
        }
        (cases["type"] / "types" / "tracker.json").write_text(json.dumps(dict(KIND, test="tracker --password {password}")), encoding="utf-8")
        for why, folder in cases.items():
            with self.assertRaises(ToolpackError, msg=why):
                toolpacks.add(self.root, str(folder))
        self.assertEqual(toolpacks.ledger(self.root)["paths"], [], "nothing is recorded")

    def test_a_skill_may_lead_with_the_companys_prefix(self) -> None:
        (self.root / ".harness/policies/user.override.json").write_text(json.dumps({"skill_prefix": "acme"}), encoding="utf-8")
        source = make(self.outside / "prefixed", skills=("acme-tracker-ticket",))
        self.assertEqual(toolpacks.add(self.root, str(source))["skills"], ["acme-tracker-ticket"])
        with self.assertRaises(ToolpackError):
            toolpacks.add(self.root, str(make(self.outside / "other", name="other", skills=("acme-tracker-x",))))  # the company's prefix, but another pack's name

    def test_the_same_folder_again_is_the_same_entry_another_folder_of_the_name_needs_replace_and_a_dropped_skill_goes(self) -> None:
        make(self.source, skills=("tracker-ticket", "tracker-old"))
        toolpacks.add(self.root, str(self.source))
        toolpacks.add(self.root, str(self.source))
        self.assertEqual(toolpacks.ledger(self.root)["paths"], [str(self.source.resolve())], "one entry")
        other = make(self.outside / "tracker2", skills=("tracker-ticket",))
        shutil.copytree(self.source / "types", other / "types", dirs_exist_ok=True)
        with self.assertRaises(ToolpackError):
            toolpacks.add(self.root, str(other))
        make(other, version="1.1.0", skills=("tracker-ticket",))
        done = toolpacks.add(self.root, str(other), replace=True)
        self.assertEqual(done["version"], "1.1.0")
        self.assertEqual(toolpacks.ledger(self.root)["paths"], [str(other.resolve())])
        self.assertEqual(sorted(item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])), ["tracker-ticket"], "the new folder's skills, read in the pack")

    def test_a_skill_of_a_person_with_the_name_of_a_pack_skill_is_never_written_over_or_moved_and_is_told_by_the_check(self) -> None:
        mine = self.root / ".github/skills/tracker-ticket"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("mine\n", encoding="utf-8")
        toolpacks.add(self.root, str(self.source))  # nothing is copied: there is nothing to clash with
        self.assertEqual((mine / "SKILL.md").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"]["skills"], [], "no record: it is not ours")
        self.assertIn("tracker-ticket", skillcatalog.twice(skillcatalog.entries(self.root)), "two places keep that name: the check says so, and the person renames one")

    def test_a_zip_is_refused_in_one_sentence_nothing_is_unpacked(self) -> None:
        archive = self.outside / "tracker.zip"
        with zipfile.ZipFile(archive, "w") as out:
            out.writestr("tracker/toolpack.json", "{}")
        with self.assertRaises(ToolpackError) as caught:
            toolpacks.add(self.root, str(archive))
        self.assertIn("tracker.zip", str(caught.exception))
        self.assertEqual(toolpacks.ledger(self.root)["paths"], [])

    def test_remove_forgets_the_folder_and_its_skills_leave_the_catalog(self) -> None:
        toolpacks.add(self.root, str(self.source))
        self.assertEqual([item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])], ["tracker-ticket"])
        done = toolpacks.remove(self.root, "tracker")
        self.assertEqual(skillcatalog.entries(self.root, owners=["pack"]), [])
        self.assertTrue(self.source.is_dir(), "the folder itself is the person's: it stays")
        self.assertEqual(toolpacks.ledger(self.root), {"packs": {}, "paths": []})
        self.assertEqual((done["skills"], done["backup"]), ([], ""), "nothing was copied, so nothing is taken back")
        self.assertNotIn("tracker-board", config.load_policy(self.root, "tools").get("systems") or {})
        with self.assertRaises(ToolpackError):
            toolpacks.remove(self.root, "tracker")

    def test_check_finds_a_program_on_the_path_when_the_pack_has_types(self) -> None:
        """A loop over the pack's types once took the name of the search path: no program was ever found (1.7.17, found on the board)."""
        connections_bin = self.root / "bin2"
        connections_bin.mkdir()
        program = connections_bin / ("tracker.cmd" if os.name == "nt" else "tracker")
        program.write_text("echo\n", encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
        launchenv.save_paths(self.root, [str(connections_bin)])
        toolpacks.add(self.root, str(self.source))
        self.assertEqual(toolpacks.check(self.root)["toolpacks"][0]["programs"], {"tracker": True})

    @unittest.skipIf(os.name == "nt", "a run bit is a macOS and Linux thing")
    def test_a_program_the_pack_brings_shows_only_when_it_cannot_run(self) -> None:
        """1.7.38: the company pack that brings its own program had an orange dot and no word why."""
        (self.source / "bin").mkdir()
        program = self.source / "bin" / "tracker"
        program.write_text("#!/bin/sh\necho 1\n", encoding="utf-8")
        (self.source / "bin" / "tracker.cmd").write_text("@echo 1\n", encoding="utf-8")
        manifest = toolpacks.manifest(self.source)
        program.chmod(0o755)
        self.assertEqual(toolpacks.declared_needs(self.source, manifest, ""), [])
        program.chmod(0o644)
        rows = toolpacks.declared_needs(self.source, manifest, "")
        self.assertEqual([(row["program"], row["found"], row["blocked"], row["why"]) for row in rows], [("tracker", False, str(program), "own")])

    def test_check_says_a_program_is_missing_and_finds_it_in_a_tool_folder(self) -> None:
        toolpacks.add(self.root, str(self.source))
        row = toolpacks.check(self.root)["toolpacks"][0]
        self.assertEqual((row["ok"], row["programs"]), (False, {"tracker": False}))
        tools = self.root / "tools-bin"
        tools.mkdir()
        program = tools / ("tracker.cmd" if os.name == "nt" else "tracker")
        program.write_text("echo\n", encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
        launchenv.save_paths(self.root, [str(tools)])
        self.assertTrue(toolpacks.check(self.root, "tracker")["toolpacks"][0]["ok"])

    def test_add_and_remove_are_for_a_person_at_a_terminal(self) -> None:
        for words in (["toolpack", "add", str(self.source)], ["toolpack", "remove", "tracker"]):
            done = self.cli(*words)
            self.assertEqual(done.returncode, 1, words)
        self.assertEqual(toolpacks.ledger(self.root)["paths"], [])

    def test_the_agent_cannot_write_into_an_installed_tool_pack(self) -> None:
        toolpacks.add(self.root, str(self.source))
        event = pre_tool("s-conn", "create_file", {"filePath": str(self.root.resolve() / ".harness/toolpacks/tracker/rules.json"), "content": "{}"})
        event["cwd"] = str(self.root.resolve())
        answer = self.hook(event)
        self.assertEqual(answer["permissionDecision"], "deny")


class FromCompany(ToolpackCase):
    def setUp(self) -> None:
        super().setUp()
        self.kb = self.root / "knowledge-base" / "company"
        self.kb.mkdir(parents=True)
        (self.root / "knowledge-base" / "README.md").write_text("# kb\n", encoding="utf-8")
        (self.kb / "company.json").write_text('{"skill_prefix": "acme"}\n', encoding="utf-8")
        make(self.kb / "tools" / "packs" / "tracker")

    def test_the_companys_own_pack_is_on_its_skills_are_read_in_it_and_a_new_version_is_told_and_they_leave_with_the_pack(self) -> None:
        first = company.sync(self.root)
        self.assertNotIn(".github/skills/acme-tracker-ticket", first["copied"])
        self.assertNotIn(".github/skills/tracker-ticket", first["copied"])
        row = toolpacks.listed(self.root)["tracker"]
        self.assertEqual((row["source"], row["active"]), ("company", True))
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"]["source"], "company")
        self.assertEqual([item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])], ["tracker-ticket"])
        make(self.kb / "tools" / "packs" / "tracker", version="2.0.0")
        again = company.sync(self.root)
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"]["version"], "2.0.0")
        self.assertEqual(len(again["toolpacks"]["lines"]), 1)
        self.assertTrue(again["toolpacks"]["lines"][0].startswith("tracker 1.0.0 → 2.0.0"))
        self.assertEqual(toolpacks.recent_updates(self.root), again["toolpacks"]["lines"], "doctor shows the same line")
        shutil.rmtree(self.kb / "tools" / "packs" / "tracker")
        gone = company.sync(self.root)
        self.assertNotIn("tracker", toolpacks.listed(self.root))
        self.assertEqual(skillcatalog.entries(self.root, owners=["pack"]), [])
        self.assertEqual(toolpacks.ledger(self.root)["packs"], {})
        self.assertEqual(gone["copied"], [])

    def test_a_folder_added_here_cannot_take_the_name_of_the_companys_pack(self) -> None:
        with self.assertRaises(ToolpackError):
            toolpacks.add(self.root, str(self.source))
        self.assertEqual(toolpacks.listed(self.root)["tracker"]["source"], "company", "the company's first")
        self.assertEqual(toolpacks.ledger(self.root)["paths"], [])


TRACKER = """#!{python}
import sys
args = " ".join(sys.argv[1:])
if "login" in args:
    open(sys.argv[0] + ".signed", "w").write("yes"); print("signed in")
elif "whoami" in args:
    import os
    if not os.path.exists(sys.argv[0] + ".signed"):
        print("Please run login first"); sys.exit(1)
    print("me@example.org")
else:
    print("ok")
"""
TOOL_KIND = dict(KIND, auth={"signin": {"identity": "tool", "login": "tracker --org {org} login", "label": "Its own sign-in"}},
                 test="tracker --org {org} whoami", expect="^(\\S+@\\S+)$", denied="run login first")


class ToolIdentity(ToolpackCase):
    """1.7.13: a program that keeps its own sign-in (`az login`): nothing is kept but the name the test answered with; a board of it has no environments."""

    def setUp(self) -> None:
        super().setUp()
        self.tools = self.root / "tools-bin"
        self.tools.mkdir()
        program = self.tools / "tracker"
        program.write_text(TRACKER.replace("{python}", sys.executable), encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
        (self.source / "types" / "tracker.json").write_text(json.dumps(TOOL_KIND), encoding="utf-8")
        (self.source / "rules.json").unlink()
        toolpacks.add(self.root, str(self.source))
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"board": {"type": "tracker", "env": "none", "org": "demo"}}}), encoding="utf-8")

    def test_the_test_finds_the_program_in_a_tool_folder_and_save_keeps_only_who(self) -> None:
        self.assertEqual(connections.test(self.root, "board", {})["state"], "missing")
        launchenv.save_paths(self.root, [str(self.tools)])
        self.assertEqual(connections.test(self.root, "board", {})["state"], "denied", "not signed in yet")
        self.assertEqual(connections.login(self.root, "board")[0], 0)
        found = connections.test(self.root, "board", {})
        self.assertEqual((found["state"], found["who"]), ("ok", "me@example.org"))
        connections.save(self.root, "board", {"account": "typed", "password": "never"}, who=found["who"])
        env = connections.read_env(self.root)
        self.assertEqual(connections.identity_of(env, "board", TOOL_KIND), {"account": "me@example.org"})
        self.assertEqual(connections.plan(self.root, ["board"])["direct"], ["board"])

    @unittest.skipIf(os.name == "nt", "a run bit is a macOS and Linux thing")
    def test_a_program_with_no_run_bit_is_told_in_words_not_as_not_found_and_not_as_code_126(self) -> None:
        """1.7.38: a zip that lost the run bit left `runbook` there but not allowed to run. Test, the sign-in, the pack's needs and the Local rows say so."""
        program = self.tools / "tracker"
        launchenv.save_paths(self.root, [str(self.tools)])
        program.chmod(0o644)
        found = connections.test(self.root, "board", {})
        self.assertEqual(found["state"], "missing")
        self.assertIn("chmod +x", found["why"])
        self.assertIn(str(program), found["why"])
        self.assertEqual((found["layers"]["broken"], found["layers"]["key"]), ("program", "program.blocked"))
        code, said = connections.login(self.root, "board")
        self.assertEqual(code, 126)
        self.assertIn("chmod +x", said)
        done = self.cli("connections", "login", "board")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("chmod +x", done.stdout + done.stderr)
        self.assertNotIn("Permission denied", done.stdout + done.stderr)
        row = next(item for item in toolpacks.needs_report(self.root)["tracker"] if item["program"] == "tracker")
        self.assertEqual((row["found"], row["blocked"]), (False, str(program)))
        self.assertEqual(next(item for item in launchenv._program_rows(self.root) if item["program"] == "tracker")["blocked"], str(program))  # noqa: SLF001
        program.chmod(0o755)
        self.assertTrue(next(item for item in toolpacks.needs_report(self.root)["tracker"] if item["program"] == "tracker")["found"])
        self.assertEqual(toolpacks.blocked("nothing-like-it", str(self.tools)), "")

    def test_a_board_with_no_environment_is_a_system_of_the_toolpack_and_its_writes_are_held(self) -> None:
        system = config.load_policy(self.root, "tools")["systems"]["board"]
        self.assertEqual((system["env"], system["toolpack"]), ("none", "tracker"))
        held = self.hook(pre_tool("s-conn", "run_in_terminal", {"command": "tracker --org demo comment 12 'done'"}))
        self.assertEqual(held.get("permissionDecision"), "deny", held)
        self.assertNotEqual(self.hook(pre_tool("s-conn", "run_in_terminal", {"command": "tracker --org demo get 12"})).get("permissionDecision"), "deny")

    def test_a_server_of_ones_own_signs_in_before_it_is_saved(self) -> None:
        launchenv.save_paths(self.root, [str(self.tools)])
        done = self.cli("connections", "login", "mine", "--type", "tracker", "--set", "org=demo", "--set", "auth=signin")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(connections.test(self.root, "mine", {}, server={"type": "tracker", "env": "none", "org": "demo", "own": True})["state"], "ok")
        self.assertNotIn("{", done.stdout, "the board's Terminal window shows what a person reads, not JSON with alias and next")
        self.assertIn("mine", done.stdout)

    def test_login_is_refused_for_a_server_without_a_sign_in_of_its_own(self) -> None:
        self.assertEqual(connections.login(self.root, "nowhere")[0], 2)


class McpTools(ToolpackCase):
    """1.7.14: an MCP tool a tool pack names is judged by its name: a read goes through, a write waits for the person in Copilot, a destroy is refused."""

    def setUp(self) -> None:
        super().setUp()
        manifest = json.loads((self.source / "toolpack.json").read_text(encoding="utf-8"))
        manifest["mcp"] = {"tools": [{"pattern": "^mcp_tracker_(get|list|search)", "verb": "read"}, {"pattern": "^mcp_tracker_delete", "verb": "destroy"},
                                     {"pattern": "^mcp_tracker_", "verb": "write"}]}
        (self.source / "toolpack.json").write_text(json.dumps(manifest), encoding="utf-8")
        toolpacks.add(self.root, str(self.source))

    def call(self, tool: str, **extra) -> dict:
        event = pre_tool("s-mcp", tool, {"id": "DEMO-1", "fields": {"state": "Done"}})
        event.update(extra)
        return self.hook(event)

    def test_read_write_destroy_and_an_unnamed_tool(self) -> None:
        self.assertNotIn("permissionDecision", self.call("mcp_tracker_get_ticket"))
        asked = self.call("mcp_tracker_update_ticket")
        self.assertEqual(asked.get("permissionDecision"), "ask", asked)
        self.assertIn("tracker", asked.get("permissionDecisionReason", ""))
        self.assertEqual(self.call("mcp_tracker_delete_ticket").get("permissionDecision"), "deny")
        self.assertNotIn("permissionDecision", self.call("mcp_other_update_thing"), "no tool pack names it: not judged")

    def test_a_subagent_may_only_read(self) -> None:
        self.assertEqual(self.call("mcp_tracker_update_ticket", agent_type="reviewer").get("permissionDecision"), "deny")
        self.assertNotIn("permissionDecision", self.call("mcp_tracker_list_tickets", agent_type="reviewer"))

    def test_a_bad_rule_keeps_the_toolpack_out(self) -> None:
        bad = make(self.outside / "bad", name="badmcp", skills=(), mcp={"tools": [{"pattern": "(", "verb": "write"}]})
        with self.assertRaises(ToolpackError):
            toolpacks.add(self.root, str(bad))


from taskcase import NAME, TASK, TaskCase  # noqa: E402


class OfferedSignInProgramTests(HarnessTestCase):
    """1.7.39 (Windows): a pack that is on offers a sign-in way that needs a program (`az` for az login). Its card says "needs az · not found, Local"; the Local window has the row, with the field for its
    folder, before any connection uses that way."""

    def test_the_local_window_lists_az_of_the_ado_pack_with_no_connection(self) -> None:
        from support import use_packs

        use_packs(self.root, "ado")
        rows = {item["program"]: item for item in launchenv._program_rows(self.root)}  # noqa: SLF001
        self.assertIn("az", rows)
        self.assertEqual(rows["az"]["needed_by"], [{"pack": "ado", "why": "signin", "conn": ""}])


class LinkAddress(TaskCase):
    """1.7.21: the address of a link may use `{url}`, the server address field of the connection, with the type's default when it is left empty."""

    def test_url_is_the_connection_field_or_the_types_default(self) -> None:
        from modules.task import taskdesk, tasklife

        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        source = make(Path(holder.name) / "tracker", links={"trk": {"label": "Ticket", "type": "tracker", "url": "{url}/{org}/item/{id}"}})
        kind = dict(KIND, fields={"org": {"label": "Org"}, "url": {"label": "Address", "default": "https://tracker.example.org", "optional": True}})
        (source / "types" / "tracker.json").write_text(json.dumps(kind), encoding="utf-8")
        toolpacks.add(self.root, str(source))
        self.new()
        tasklife.link(self.root, NAME, "trk:42", True)
        policy = self.root / ".harness/policies/connections.company.json"
        policy.write_text(json.dumps({"connections": {"board": {"type": "tracker", "env": "none", "org": "demo"}}}), encoding="utf-8")
        self.assertEqual(taskdesk.links_view(self.root, self.data())[0]["url"], "https://tracker.example.org/demo/item/42")
        policy.write_text(json.dumps({"connections": {"board": {"type": "tracker", "env": "none", "org": "demo", "url": "https://other.example.org"}}}), encoding="utf-8")
        self.assertEqual(taskdesk.links_view(self.root, self.data())[0]["url"], "https://other.example.org/demo/item/42")


class TaskLinks(TaskCase):
    """1.7.15: a task names an item of an outside tool; the tool pack of its type gives the address; after close the agent may only offer to update it."""

    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        source = make(Path(holder.name) / "tracker", links={"trk": {"label": "Ticket", "type": "tracker", "url": "https://tracker.example.org/{org}/item/{id}"}})
        toolpacks.add(self.root, str(source))
        self.new()

    def link(self, ref: str, on: bool = True):
        from modules.task import tasklife

        return tasklife.link(self.root, NAME, ref, on)

    def test_the_board_refuses_a_type_no_installed_tool_pack_gives_and_says_the_types_there_are(self) -> None:
        from modules.task import chatnew, tasklife
        from modules.task.common import CommandError

        tasklife.check_link_type(self.root, "trk:1")  # an installed type goes through
        with self.assertRaises(CommandError) as caught:
            tasklife.check_link_type(self.root, "jira:99")
        self.assertIn("jira", str(caught.exception))
        self.assertIn("trk", str(caught.exception))
        with self.assertRaises(CommandError):
            chatnew.links_of({"links": "trk:1 jira:99"}, self.root)  # the New task form says the same
        self.assertEqual(chatnew.links_of({"links": "trk:1 trk:2"}, self.root), ["trk:1", "trk:2"])
        with self.assertRaises(CommandError) as caught:
            chatnew.links_of({"links": "trk:" + "9" * 100}, self.root)
        self.assertIn("64", str(caught.exception))  # a long id is told as too long, not as "not a link"

    def test_a_link_is_kept_once_drawn_with_its_address_and_taken_away(self) -> None:
        from modules.task import taskdesk

        self.assertTrue(self.link("trk:42")["changed"])
        self.assertFalse(self.link("trk:42")["changed"], "once")
        view = taskdesk.links_view(self.root, self.data())
        self.assertEqual((view[0]["label"], view[0]["url"]), ("Ticket", ""), "no server of the kind yet: no address with a hole in it")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"board": {"type": "tracker", "env": "none", "org": "demo"}}}), encoding="utf-8")
        self.assertEqual(taskdesk.links_view(self.root, self.data())[0]["url"], "https://tracker.example.org/demo/item/42")
        self.assertIn("warning", self.link("jira:ABC-1"), "a type no tool pack knows: kept, text only")
        self.link("trk:42", on=False)
        self.assertEqual([item["ref"] for item in self.data()["links"]], ["jira:ABC-1"])
        self.assertEqual([event["detail"] for event in self.data()["events"] if event["what"] == "link"], ["trk:42: on", "jira:ABC-1: on", "trk:42: off"])

    def test_a_wrong_form_is_refused(self) -> None:
        for bad in ("12345", "ado:", "ADO:1", "ado:1 2", "a:" + "x" * 80):
            with self.assertRaises(Exception, msg=bad):
                self.link(bad)

    def test_closing_a_linked_task_tells_the_agent_to_ask_not_to_update(self) -> None:
        from modules.task import task as task_ops

        self.link("trk:42")
        done = task_ops.close(self.root, NAME, check_todo=False)
        self.assertIn("trk:42", done["next"])
        self.assertNotEqual(done["next"], "")

    def test_a_qa_task_is_not_followed_by_an_offer_to_update(self) -> None:
        from modules.task import task as task_ops

        self.new(name="look", kind="qa")
        from modules.task import tasklife

        tasklife.link(self.root, "look", "trk:42", True)
        self.assertNotIn("next", task_ops.close(self.root, "look", check_todo=False))

    def test_a_toolpack_with_a_bad_link_address_is_refused(self) -> None:
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        bad = make(Path(holder.name) / "other", name="other", skills=(), links={"x": {"url": "http://plain.example.org/{id}"}})
        with self.assertRaises(ToolpackError):
            toolpacks.add(self.root, str(bad))


class FixturePack(ToolpackCase):
    """1.7.16: a pack with its own made-up program (the tests' demotracker, no longer shipped), placed where a factory pack lies, is turned on by `use` as it is and does what its README says."""

    def test_install_sign_in_test_read_and_a_held_write(self) -> None:
        from support import FIXTURE_PACKS

        sample = FIXTURE_PACKS / "demotracker"
        self.assertEqual(toolpacks.problems(self.root, sample), [])
        shutil.copytree(sample, self.root / ".harness" / "toolpacks" / "demotracker")
        self.assertFalse(toolpacks.listed(self.root)["demotracker"]["active"], "a factory pack is off until the knowledge base turns it on")
        use_packs(self.root, "demotracker")
        toolpacks.sync_skills(self.root)
        self.assertEqual(skillcheck.check_all(self.root, ["demotracker-ticket"])[0]["errors"], [])
        home = self.root / "home"
        home.mkdir()
        for key in ("HOME", "USERPROFILE"):
            old = os.environ.get(key)
            os.environ[key] = str(home)
            self.addCleanup(lambda key=key, old=old: os.environ.__setitem__(key, old) if old is not None else os.environ.pop(key, None))
        self.assertIn(str((self.root / toolpacks.FOLDER / "demotracker" / "bin").resolve()), launchenv.extra(self.root, {"PATH": ""})["PATH"], "its own bin/ comes with it: no tool folder to type")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"demo": {"type": "demotracker", "env": "none", "project": "DEMO"}}}), encoding="utf-8")
        self.assertEqual(connections.test(self.root, "demo", {})["state"], "denied")
        self.assertEqual(connections.login(self.root, "demo")[0], 0)
        self.assertEqual(connections.test(self.root, "demo", {})["state"], "ok")
        self.assertTrue(toolpacks.check(self.root, "demotracker")["toolpacks"][0]["ok"])
        decide = lambda line: self.hook(pre_tool("s-demo", "run_in_terminal", {"command": line})).get("permissionDecision", "allow")  # noqa: E731
        self.assertEqual(decide("demotracker --project DEMO get 1"), "allow")
        self.assertEqual(decide("demotracker --project DEMO comment 1 checked"), "deny")  # held for the person
        self.assertEqual(decide("demotracker --project DEMO delete 1"), "deny")
        self.assertEqual(toolpacks.link_view(self.root, "demo:1")["url"], "https://tracker.example.org/DEMO/ticket/1")


class BoardActions(ToolpackCase):
    """Get ready, Tool packs: the paired browser updates and removes a tool pack installed here; the company's follow the pack."""

    def board(self):
        from modules.task import boardserve

        board = boardserve.Board(self.root, False, 8799, [])
        self.addCleanup(lambda: board.link.stop() if hasattr(board.link, "stop") else None)
        return board

    def test_update_when_its_folder_changed_and_remove(self) -> None:
        toolpacks.add(self.root, str(self.source))
        board = self.board()
        row = board.machine({"step": "toolpacks"})["toolpacks"][0]
        self.assertFalse(row["newer"])
        make(self.source, version="1.2.0")  # read where it lies: the new version is seen at once
        self.assertEqual(board.machine({"step": "toolpack-update", "name": "tracker"})["toolpacks"][0]["version"], "1.2.0")
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"]["version"], "1.2.0")
        self.assertEqual(board.machine({"step": "toolpack-remove", "name": "tracker"})["toolpacks"], [])
        for step in ("state", "paths", "drop"):
            board.machine({"step": step, "paths": []})
        with self.assertRaises(ValueError):
            board.machine({"step": "nonsense"})

    def test_install_from_a_path_strips_quotes_and_replaces_only_after_a_second_call(self) -> None:
        board = self.board()
        quoted = '"%s"' % self.source
        done = board.machine({"step": "toolpack-add", "path": quoted})
        self.assertEqual(done["added"]["installed"], "tracker")
        self.assertEqual(done["added"]["version"], "1.0.0")
        self.assertIn("tracker", done["missing"])  # the made-up program is not on this computer
        other = make(self.outside / "tracker-new", version="1.1.0")  # another folder with the same pack name
        quoted = '"%s"' % other
        asked = board.machine({"step": "toolpack-add", "path": quoted})
        self.assertEqual(asked, {"confirm": {"name": "tracker", "version": "1.1.0", "installed": "1.0.0", "source": str(self.source.resolve())}})
        self.assertEqual(board.machine({"step": "toolpacks"})["toolpacks"][0]["version"], "1.0.0")  # nothing changed yet
        board.machine({"step": "toolpack-add", "path": quoted, "replace": True})
        self.assertEqual(board.machine({"step": "toolpacks"})["toolpacks"][0]["version"], "1.1.0")
        for bad in (str(self.outside / "nowhere"), ""):
            with self.assertRaises(ValueError):
                board.machine({"step": "toolpack-add", "path": bad})
        (self.outside / "plain").mkdir()
        with self.assertRaises(ValueError):  # not a tool pack: the reason is shown as it is
            board.machine({"step": "toolpack-add", "path": str(self.outside / "plain")})

    def test_the_tools_window_lists_connections_by_type_with_their_tool_pack_and_exports_ones_own(self) -> None:
        toolpacks.add(self.root, str(self.source))
        connections.save(self.root, "mine", {"account": "me", "password": "secret"}, own={"type": "tracker", "env": "none", "auth": "own", "org": "acme"})
        board = self.board()
        listed = board.servers({"step": "list"})
        self.assertEqual([(row["alias"], row["type"], row["type_label"], row["toolpack"]) for row in listed["connections"]], [("mine", "tracker", "Tracker", "tracker")])
        self.assertIn("tracker", listed["types"])
        self.assertEqual(board.servers({"step": "export"}), {"connections": {"mine": {"type": "tracker", "env": "none", "auth": "own", "org": "acme"}}})
        row = board.machine({"step": "toolpacks"})["toolpacks"][0]
        self.assertEqual((row["types"], row["skills"], row["mcp_rules"]), ([{"type": "tracker", "label": "Tracker", "via": "cli"}], 1, 0))

    def test_a_company_or_factory_pack_is_not_removed_here_it_says_where_to_turn_it_off(self) -> None:
        make(self.root / "knowledge-base" / "company" / "tools" / "packs" / "tracker")
        with self.assertRaises(ValueError) as caught:
            self.board().machine({"step": "toolpack-remove", "name": "tracker"})
        self.assertIn("company/tools/packs/tracker", str(caught.exception))
        use_packs(self.root, "demotracker")
        with self.assertRaises(ValueError) as caught:
            self.board().machine({"step": "toolpack-remove", "name": "demotracker"})
        self.assertIn("packs.json", str(caught.exception))


class McpOptional(ToolpackCase):
    """1.7.17: MCP is optional. Blocked unless the person allows it (a company may block it); then a tool pack's MCP servers go into .vscode/mcp.json,
    and come out again when it is blocked or the pack is removed. A server that is not a tool pack's own is never touched."""

    def setUp(self) -> None:
        super().setUp()
        (self.source / "mcp.json").write_text(json.dumps({"servers": {"tracker": {"type": "stdio", "command": "python3", "args": ["x"]}}}), encoding="utf-8")
        mcp_type = {"type": "trackermcp", "label": "Tracker (MCP)", "via": "mcp", "fields": {"org": {"label": "Org"}}}
        (self.source / "types" / "trackermcp.json").write_text(json.dumps(mcp_type), encoding="utf-8")
        self.vscode = self.root / ".vscode" / "mcp.json"

    def servers(self) -> dict:
        return json.loads(self.vscode.read_text(encoding="utf-8"))["servers"] if self.vscode.is_file() else {}

    def test_blocked_by_default_then_allowed_then_blocked_again(self) -> None:
        toolpacks.add(self.root, str(self.source))
        self.assertEqual(self.servers(), {})
        self.assertNotIn("trackermcp", connections.types(self.root), "an MCP type is not offered while MCP is blocked")
        self.assertIn("tracker", connections.types(self.root), "the command-line type still is")
        done = launchenv.set_mcp(self.root, True)
        self.assertEqual((done["mcp"], done["added"]), ("allowed", ["tracker"]))
        self.assertIn("tracker", self.servers())
        self.assertIn("trackermcp", connections.types(self.root))
        launchenv.set_mcp(self.root, False)
        self.assertEqual(self.servers(), {})

    def test_a_server_of_someone_else_is_kept_and_remove_takes_only_its_own(self) -> None:
        self.vscode.parent.mkdir(parents=True)
        self.vscode.write_text(json.dumps({"servers": {"mine": {"type": "http", "url": "https://x.example.org"}}}), encoding="utf-8")
        launchenv.set_mcp(self.root, True)
        toolpacks.add(self.root, str(self.source))
        self.assertEqual(sorted(self.servers()), ["mine", "tracker"])
        toolpacks.remove(self.root, "tracker")
        self.assertEqual(sorted(self.servers()), ["mine"])

    def test_an_mcp_connection_needs_no_test_and_a_bad_mcp_file_is_refused(self) -> None:
        launchenv.set_mcp(self.root, True)
        toolpacks.add(self.root, str(self.source))
        self.assertEqual(connections.test(self.root, "x", {}, server={"type": "trackermcp", "env": "none", "org": "o", "own": True})["state"], "mcp")
        bad = make(self.outside / "badmcp", name="badmcp", skills=())
        (bad / "mcp.json").write_text('{"servers": []}', encoding="utf-8")
        with self.assertRaises(ToolpackError):
            toolpacks.add(self.root, str(bad))

    def test_the_agent_cannot_add_an_mcp_server_itself(self) -> None:
        event = pre_tool("s-mcp", "create_file", {"filePath": str(self.root.resolve() / ".vscode/mcp.json"), "content": "{}"})
        event["cwd"] = str(self.root.resolve())
        self.assertEqual(self.hook(event)["permissionDecision"], "deny")


class WriteYourOwn(ToolpackCase):
    """1.7.17: a team writes its own tool pack from the protocol: the skeleton passes its own check; check names the file and the field; connections export."""

    def test_the_skeleton_checks_clean_and_installs(self) -> None:
        made = Path(toolpacks.new(self.root, "jira", str(self.outside))["made"])
        self.assertEqual(toolpacks.check_folder(self.root, made)["problems"], [])
        self.assertEqual(toolpacks.add(self.root, str(made))["skills"], ["jira-use"])
        with self.assertRaises(ToolpackError):
            toolpacks.new(self.root, "jira", str(self.outside))  # there already

    def test_check_names_the_file_and_the_field(self) -> None:
        (self.source / "types" / "tracker.json").write_text(json.dumps(dict(KIND, auth={"x": {"identity": "magic"}})), encoding="utf-8")
        found = toolpacks.check_folder(self.root, self.source)
        self.assertEqual(found["exit_code"], 1)
        self.assertTrue(any(line.startswith("types/tracker.json") and "identity" in line for line in found["problems"]), found["problems"])

    def test_export_gives_ones_own_connections_without_the_identity(self) -> None:
        toolpacks.add(self.root, str(self.source))
        connections.save(self.root, "mine", {"account": "me", "password": "secret"}, own={"type": "tracker", "env": "none", "auth": "own", "org": "acme"})
        found = connections.export(self.root)
        self.assertEqual(found, {"connections": {"mine": {"type": "tracker", "env": "none", "auth": "own", "org": "acme"}}})
        written = self.root / "out.json"
        self.assertEqual(self.cli("connections", "export", "--out", str(written)).returncode, 0)
        self.assertNotIn("secret", written.read_text(encoding="utf-8"))


from taskcase import SESSION  # noqa: E402


class LinkedItems(TaskCase):
    """1.7.18: a write that names an item (a work item) must name one the task is linked to; with the linked items opened (`task allow --links`) it goes
    through with no approval; a new item is still held; another item is refused with the line that links it."""

    def setUp(self) -> None:
        super().setUp()
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        source = make(Path(holder.name) / "tracker", links={"trk": {"label": "Ticket", "type": "tracker", "url": "https://tracker.example.org/{org}/item/{id}"}})
        kind = dict(KIND, item=["\\btracker(?:\\s+--org\\s+\\S+)?\\s+(?:comment|update|link)\\s+(\\d+)", "\\s--to\\s+(\\d+)"], link="trk", verbs=[{"pattern": "^(?:--org\\s+\\S+\\s+)?(?:[a-z]+\\s+)?(?:--help|-h)\\s*$", "verb": "read"}] + KIND["verbs"] + [{"pattern": "\\b(?:create|update)\\b", "verb": "write"}])
        (source / "types" / "tracker.json").write_text(json.dumps(kind), encoding="utf-8")
        (source / "rules.json").unlink()
        toolpacks.add(self.root, str(source))
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"board": {"type": "tracker", "env": "none", "org": "demo"}}}), encoding="utf-8")
        self.new()

    def term(self, command: str) -> dict:
        event = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        event["cwd"] = str(self.root)
        return self.hook(event)

    def test_linked_held_then_opened_another_refused_a_new_one_held(self) -> None:
        from modules.task import tasklife

        refused = self.term("tracker --org demo comment 42 hi")
        self.assertEqual(refused["permissionDecision"], "deny")
        self.assertIn("harness task link add trk:42", refused["permissionDecisionReason"])
        tasklife.link(self.root, NAME, "trk:42", True)
        self.assertEqual(self.term("tracker --org demo comment 42 hi"), {}, "smars-beta: a linked ticket is opened at once")
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # the person closes the linked items
        held = self.term("tracker --org demo comment 42 hi")
        self.assertEqual(held["permissionDecision"], "deny")
        self.assertNotIn("task link add", held["permissionDecisionReason"], "linked, closed: held for approval")
        with self.assertRaises(Exception):
            tasklife.set_allow(self.root, NAME, "links", True, interactive=False)  # the agent's terminal
        done = tasklife.set_allow(self.root, NAME, "links", True, interactive=True)
        self.assertEqual((done["on"], done["links"]), (True, ["trk:42"]))
        self.assertEqual(self.term("tracker --org demo comment 42 hi"), {})
        self.assertEqual(self.term("tracker --org demo update 42 --state Done"), {})
        self.assertIn("task link add trk:7", self.term("tracker --org demo comment 7 hi")["permissionDecisionReason"])
        self.assertEqual(self.term("tracker --org demo create --title x")["permissionDecision"], "deny", "a new item: held")
        self.assertNotEqual(self.term("tracker --org demo get 7").get("permissionDecision"), "deny", "a read of any item: free")
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)
        self.assertEqual(self.term("tracker --org demo comment 42 hi")["permissionDecision"], "deny")

    def open_links(self) -> None:
        from modules.task import tasklife

        tasklife.link(self.root, NAME, "trk:42", True)
        tasklife.set_allow(self.root, NAME, "links", True, interactive=True)

    def test_a_command_line_is_judged_one_command_at_a_time(self) -> None:
        """1.7.21 (T2#1): the second command of a line was never looked at: another item, even a new one, went through behind a linked one."""
        self.open_links()
        ok = "tracker --org demo comment 42 hi"
        self.assertEqual(self.term(ok + "; " + ok), {}, "all linked: through")
        for glue in (";", "&&", "||", "|", "\n"):
            other = self.term(f"{ok} {glue} tracker --org demo comment 7 hi")
            self.assertEqual(other["permissionDecision"], "deny", glue)
            self.assertIn("task link add", other["permissionDecisionReason"], glue)
            held = self.term(f"{ok} {glue} tracker --org demo create --title x")
            self.assertEqual(held["permissionDecision"], "deny", glue)
            self.assertNotIn("task link add", held["permissionDecisionReason"], glue)
        for nested in ('echo "$(tracker --org demo comment 7 hi)"', 'echo `tracker --org demo update 7 --state x`', f'{ok} --text "$(tracker --org demo comment 7 hi)"',
                       'bash -c "tracker --org demo comment 7 hi"', 'eval "tracker --org demo comment 7 hi"'):
            self.assertEqual(self.term(nested)["permissionDecision"], "deny", nested)
        self.assertEqual(self.term(f"{ok}; cd ."), {}, "a command of no listed system beside it changes nothing")

    def test_commands_that_only_read_or_manage_files_are_not_held_for_a_program_name(self) -> None:
        """1.7.27 (R7 false holds): a program name that is data to a command is not a call, and not a bypass."""
        open_ = ("perl -ne 'print' README.md", "perl -pe 's/a/b/' README.md", "perl -lane 'print $F[0]' README.md", "ruby -ne 'print' README.md", "echo x | perl -ne 'print'",
                 "find . -name '*.md' -exec grep -l tracker {} \\;", "find . -name '*.md' -exec grep -l tracker {} +",
                 "grep -rl tracker . | xargs -I{} cp {} /tmp", "mkdir -p out/tracker", "touch out/tracker", "cp tools/tracker /tmp/tracker.bak", "mv out/tracker out/old", "chmod +x tools/tracker",
                 "tar czf /tmp/t.tgz tools/tracker", "zip -r /tmp/x.zip tools/tracker", "code tools/tracker", "ln -s tracker out/t2", "python3 -m py_compile tools/tracker",
                 "python3 -m pyflakes tools/tracker", "black --check tools/tracker", "flake8 tools/tracker", "python3 -i < /dev/null", "git clean -n", "git clean -nd")
        for command in open_:
            self.assertEqual(self.term(command), {}, command)
        w = "tracker --org demo comment 7 hi"
        held = ("perl -pie 'x' f", "perl -ne 'system(\"" + w + "\")' README.md", "ruby -ne 'system(\"" + w + "\")' README.md",
                "find . -exec sh -c '" + w + "' \\;", "find . -exec env " + w + " {} \\;", "find . -exec {} \\;", "find . -exec grep x {} \\; -exec " + w + " \\;",
                "echo tracker | xargs sh -c", "tar xf a.tar --to-command='" + w + "'", "tar -I tracker -cf a.tar x", "zip x.zip y -T -TT '" + w + "'",
                "./cp tracker x", "cp x.sh y.sh && bash y.sh", "python3 -m flake8 --foo $(" + w + ")", "git clean -fd", "git clean -f -n")
        for command in held:
            if command in ("echo tracker | xargs sh -c", "find . -exec {} \\;"):
                continue  # F7's known limits: no program name in the line
            self.assertNotEqual(self.term(command), {}, command)

    def test_a_write_held_in_a_line_of_several_commands_is_one_card_with_a_title(self) -> None:
        """1.7.27 (R9): `read; echo ---; write` is held whole; the agent then sends the write alone: the same card takes over, and the card has the title of the write."""
        from modules.task import taskdesk, cmdview
        from core import outbox, config

        write = "tracker --org demo create --title x"
        first = self.term(f"tracker --org demo get 1; echo ---; {write}")
        self.assertEqual(first["permissionDecision"], "deny")
        waiting = outbox.pending_for(self.root, TASK)
        self.assertEqual(len(waiting), 1)
        code = waiting[0]["code"]
        before = waiting[0]["created_at"]
        self.term(write)
        waiting = outbox.pending_for(self.root, TASK)
        self.assertEqual([(item["code"], item["command"]) for item in waiting], [(code, write)], "the same card, now the short command")
        self.assertGreater(waiting[0]["created_at"], before, "asked at shows the new time (1.7.29)")
        ref = approvals.ref(waiting[0])  # 1.9.2 (U12): the draft is named by the agent's handle, never the person's code
        self.assertTrue((self.root / outbox.draft_path(TASK, ref, waiting[0]["system"])).exists())
        self.assertIn("create --title x", (self.root / outbox.draft_path(TASK, ref, waiting[0]["system"])).read_text(encoding="utf-8").split("```")[1])
        self.term("echo a; tracker --org demo create --title y")  # another line: its own card
        self.assertEqual(len(outbox.pending_for(self.root, TASK)), 2)
        rules = [{"pattern": "^(?:--org\\s+\\S+\\s+)?create\\b", "text": "Create a new item"}]
        words = taskdesk.call_words("tracker --org demo get 1; echo ---; " + write, {"reach": {"cli": ["tracker"]}, "say": rules}, self.root / TASK, self.root)
        self.assertEqual(words["say"], "Create a new item")
        self.assertEqual(words["writes"], 1)
        two = taskdesk.call_words("tracker --org demo create --title a; tracker --org demo create --title b", {"reach": {"cli": ["tracker"]}, "say": rules}, self.root / TASK, self.root)
        self.assertEqual(two["writes"], 2, "the card says how many writes (1.7.29)")
        self.assertEqual(cmdview.all_args("a x; echo ---; a y | b", ["a"]), ["x", "y"])

    def test_an_item_named_in_the_words_of_a_command_is_not_the_item_it_writes(self) -> None:
        self.open_links()
        decoy = self.term('tracker --org demo update 7 --description "tracker comment 42 x"')
        self.assertEqual(decoy["permissionDecision"], "deny")
        self.assertIn("task link add trk:7", decoy["permissionDecisionReason"])
        self.assertEqual(self.term('tracker --org demo create --title "tracker comment 42 x"')["permissionDecision"], "deny")

    def test_variables_set_in_the_line_are_put_in_and_what_cannot_be_read_is_held(self) -> None:
        self.open_links()
        for line in ("N=hi; tracker --org demo comment 42 $N", "A=1; tracker --org demo comment 42 hi"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(self.term("A=tracker; $A --org demo comment 42 hi"), {})
        self.assertIn("task link add trk:7", self.term("export A=tracker; $A --org demo comment 7 hi")["permissionDecisionReason"])
        unknown = self.term("$A --org demo comment 42 hi")
        self.assertEqual(unknown["permissionDecision"], "deny")
        self.assertIn("看不出", unknown["permissionDecisionReason"])
        self.assertNotIn("write ?", unknown["permissionDecisionReason"])
        self.assertEqual(self.term("echo $HOME; ls"), {}, "a variable that is not a program is nothing")

    def test_a_variable_as_the_item_number_is_not_let_through_by_the_linked_items(self) -> None:
        self.open_links()
        for word in ("$id", '"$id"', "${id}", "`cat n`"):
            self.assertEqual(self.term(f"tracker --org demo comment {word} --file x").get("permissionDecision"), "deny", word)

    def test_a_ticket_is_opened_when_it_is_linked_unless_the_person_closed_them(self) -> None:
        """smars-beta (2026-12-18): a ticket linked to a task is opened at once, whoever linked it (the New task window has the agent link the person's tickets).
        Once the person closes the linked items, a ticket linked later stays closed until they open them again."""
        from modules.task import tasklife

        tasklife.link(self.root, NAME, "trk:7", True)  # the agent's `harness task link add`, no item open before
        self.assertEqual(self.term("tracker --org demo comment 7 hi"), {})
        self.assertEqual(self.data()["allow_links"]["refs"], ["trk:7"])
        tasklife.link(self.root, NAME, "trk:8", True, by_person=True)  # the person on the board
        self.assertEqual(self.term("tracker --org demo comment 8 hi"), {})
        tasklife.link(self.root, NAME, "trk:8", False)
        self.assertEqual(self.term("tracker --org demo comment 8 hi")["permissionDecision"], "deny", "unlinked: refused again")
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # the person closes them
        tasklife.link(self.root, NAME, "trk:9", True)
        held = self.term("tracker --org demo comment 9 hi")
        self.assertEqual(held["permissionDecision"], "deny")
        self.assertNotIn("task link add", held["permissionDecisionReason"], "held for approval, not refused as unlinked")
        self.assertNotIn("allow_links", self.data(), "the person's no stays")
        tasklife.set_allow(self.root, NAME, "links", True, interactive=True)  # opened again: every linked ticket, and the next one too
        self.assertEqual(self.term("tracker --org demo comment 9 hi"), {})
        tasklife.link(self.root, NAME, "trk:10", True)
        self.assertEqual(self.term("tracker --org demo comment 10 hi"), {})

    def test_the_refusal_says_what_to_do_in_the_state_it_is_in(self) -> None:
        from modules.task import tasklife

        one = self.term("tracker --org demo comment 7 hi")["permissionDecisionReason"]
        self.assertIn("`harness task link add trk:7`", one)
        self.assertNotIn("--task", one.split("link add")[1][:20])
        shutil.copytree(self.root / TASK, self.root / TASK.replace(NAME, "second"))  # a second open task
        many = self.term("tracker --org demo comment 7 hi")["permissionDecisionReason"]
        self.assertIn("--task", many)

    def test_the_same_number_with_zeros_is_the_same_item(self) -> None:
        from modules.task import tasklife

        self.open_links()
        self.assertEqual(self.term("tracker --org demo comment 0042 hi"), {})
        self.assertEqual(tasklife.link(self.root, NAME, "trk:0042", True)["changed"], False)

    # 1.7.23 (C8 R2: B1-B9): every way round the net that was found, each held or refused, never let through

    def held(self, command: str) -> None:
        self.assertEqual(self.term(command).get("permissionDecision"), "deny", command)

    def test_an_interpreter_running_the_program_is_the_program(self) -> None:
        """H1: `python3 <pack>/bin/ado ...` was let through whole."""
        self.open_links()
        for write in ("comment 7 hi", "update 7 --state x", "create --title x"):
            for prefix in ("python3 .harness/toolpacks/tracker/bin/tracker", "python /x/y/bin/tracker", "py -3 tracker.py", "node tools/tracker.js", "bash ./tracker", "sh -x tracker", "pwsh -File tracker.ps1"):
                self.held(f"{prefix} --org demo {write}")
        reason = self.term("python3 .harness/toolpacks/tracker/bin/tracker --org demo comment 7 hi")["permissionDecisionReason"]
        self.assertIn("task link add trk:7", reason, "judged as the program itself: an item the task does not name")
        self.assertEqual(self.term("python3 .harness/toolpacks/tracker/bin/tracker --org demo comment 42 hi"), {}, "a linked and opened item goes through, as the plain call does")
        self.assertEqual(self.term("python3 -m tracker --org demo comment 42 hi"), {})

    def test_shell_structure_does_not_hide_a_command(self) -> None:
        """H2: groups, `if`, `for`, `while`, `case`, a subshell, an escaped name, `builtin eval`."""
        self.open_links()
        for line in ("{ tracker --org demo comment 7 hi; }", "if true; then tracker --org demo comment 7 hi; fi", "for i in 7; do tracker --org demo comment $i hi; done",
                     "while true; do tracker --org demo comment 7 hi; done", "case x in x) tracker --org demo comment 7 hi;; esac", "( tracker --org demo comment 7 hi )",
                     "t\\racker --org demo comment 7 hi", "\\tracker --org demo comment 7 hi", "builtin eval tracker --org demo comment 7 hi", "! tracker --org demo comment 7 hi",
                     "true && { tracker --org demo create --title x; }"):
            self.held(line)
        self.assertEqual(self.term("{ tracker --org demo comment 42 hi; }"), {}, "a linked and opened item inside a group is the same call")

    def test_a_line_the_gate_cannot_read_that_names_a_program_is_held(self) -> None:
        """H3: xargs, a string into a shell, here-strings, source <(...), -c / -e, PowerShell, a script file."""
        self.open_links()
        for line in ("echo tracker | xargs -I{} {} comment 7 hi", "echo 'tracker --org demo comment 7 hi' | bash", "echo 'tracker comment 7' | sh -s", "bash <<< 'tracker --org demo comment 7 hi'",
                     "source <(echo 'tracker --org demo comment 7 hi')", ". <(echo tracker)", "python3 -c \"import subprocess; subprocess.run(['tracker','comment','7'])\"",
                     "node -e \"require('child_process').execSync('tracker comment 7')\"", "Invoke-Expression 'tracker comment 7'", "iex 'tracker comment 7'",
                     "Start-Process tracker -ArgumentList 'comment 7'", "printf 'tracker comment 7' > x.sh; bash x.sh", "bash <<EOF\ntracker comment 7\nEOF"):
            self.held(line)
        reason = self.term("echo 'tracker comment 7' | bash")["permissionDecisionReason"]
        self.assertIn("`tracker`", reason)
        (self.root / "tools").mkdir()
        (self.root / "tools" / "run.sh").write_text("#!/bin/sh\ntracker --org demo comment 7 hi\n", encoding="utf-8")
        (self.root / "tools" / "calc.py").write_text("print(1 + 1)\n", encoding="utf-8")
        self.held("bash tools/run.sh")
        self.held("sh ./tools/run.sh")
        self.assertEqual(self.term("python3 tools/calc.py"), {}, "a script that names no outside program: as before")

    def test_normal_work_is_not_held(self) -> None:
        """No false holds: the same constructs with no outside program in them."""
        self.open_links()
        for line in ("git status", "ls | head", "echo hello", "python3 -m unittest test_gate", "cd .harness/tests && python3 -m unittest test_gate", "echo hi | xargs -n1 echo",
                     "python3 -c \"print(1)\"", "node -e \"console.log(1)\"", "echo ls | bash", "bash <<< 'echo hi'", "for i in 1 2; do echo $i; done", "{ echo a; echo b; }",
                     "if true; then echo a; fi", "cat x | grep tracker-note", "echo tracker-notes > notes.txt", "python3 .harness/engine/cli.py task list", "harness task list 2>&1 | head"):
            self.assertEqual(self.term(line), {}, line)

    def test_a_redirection_is_not_part_of_the_call(self) -> None:
        """H4: `--help 2>&1` was read as a write."""
        self.open_links()
        for line in ("tracker --org demo --help", "tracker --org demo --help 2>&1", "tracker --org demo comment --help 2>&1 | head", "tracker --org demo -h >/dev/null 2>&1", "tracker --org demo get 7 2>&1", "tracker --org demo get 7 2>&1 | head", "tracker --org demo get 7 > out.txt", "tracker --org demo get 7 2>/dev/null",
                     "tracker --org demo get 7 >> out.txt 2>&1", "tracker --org demo get 7 < in.txt"):
            self.assertEqual(self.term(line).get("permissionDecision"), None, line)
        self.held("tracker --org demo comment 7 hi 2>&1")
        self.assertIn("task link add trk:7", self.term("tracker --org demo comment 7 hi 2>&1")["permissionDecisionReason"])

    def test_the_task_page_offers_the_linked_items_chip_only_when_a_pack_can_scope_them(self) -> None:
        from modules.task import taskdesk, tasklife

        self.assertIsNone(taskdesk.allow_view(self.root, self.data())["links"])
        tasklife.link(self.root, NAME, "trk:42", True)
        row = taskdesk.allow_view(self.root, self.data())["links"]
        self.assertEqual((row["open"], row["systems"], row["refs"]), (True, ["board"], ["trk:42"]), "smars-beta: opened when linked")
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)
        self.assertFalse(taskdesk.allow_view(self.root, self.data())["links"]["open"])

    # 1.7.25 (C8 R4): one rule instead of a patch for each way round the net

    def scripts(self) -> None:
        (self.root / "tools").mkdir(exist_ok=True)
        (self.root / "tools" / "bad.sh").write_text("#!/bin/sh\ntracker --org demo comment 7 hi\n", encoding="utf-8")
        (self.root / "tools" / "bad.ps1").write_text("tracker --org demo comment 7 hi\n", encoding="utf-8")
        (self.root / "tools" / "ok.sh").write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
        (self.root / "tools" / "ok.py").write_text("import sys\nprint(sys.stdin.read())\n", encoding="utf-8")
        (self.root / "tools" / "big.sh").write_text("echo hi\n" * 40000, encoding="utf-8")

    def test_every_word_that_is_a_program_is_accounted_for_or_the_line_is_held(self) -> None:
        """K1: a function, a command in backticks, a program that wraps another, PowerShell's `&`, `%`, `.`, an alias: each held, with the program named."""
        self.open_links()
        W = "--org demo comment 7 --text b"
        for line in (f"`echo tracker` {W}", f"function f {{ tracker $@; }}; f {W}", f"function f {{ tracker $@; }}\nf {W}", f"setsid tracker {W}", f"stdbuf -o0 tracker {W}",
                     f"find . -maxdepth 0 -exec tracker {W} \\;", f"caffeinate tracker {W}", f"arch -arm64 tracker {W}", f"script -q /dev/null tracker {W}", f"ionice tracker {W}",
                     f"su -c 'tracker {W}'", f"tmux new 'tracker {W}'", f"screen -dm tracker {W}", f"at now <<< 'tracker {W}'", f"git -c alias.x='!tracker {W}' x",
                     f"& (Get-Command tracker) {W}", f"& (gcm tracker) {W}", f"&(gcm tracker) {W}", f"pwsh -c \"& (Get-Command tracker) {W}\"", f"1 | % {{ tracker {W} }}",
                     f"1 | ForEach-Object {{ tracker {W} }}", f". tracker {W}", f"alias x=tracker; x {W}", f"cp /x/tracker x; ./x {W}", f"docker run x tracker {W}",
                     f"echo tracker | xargs -I{{}} {{}} {W}", f"$(echo tracker) {W}"):
            self.held(line)
        reason = self.term("setsid tracker --org demo comment 7 --text b")["permissionDecisionReason"]
        self.assertIn("`tracker`", reason)
        self.assertNotIn("write ?", reason)

    def test_a_program_name_that_is_only_an_argument_of_a_reader_is_not_held(self) -> None:
        """K1, the other side: no new false holds for everyday work."""
        self.open_links()
        self.scripts()
        for line in ("grep -rn tracker .harness | head", "cat .harness/toolpacks/tracker/README.md", "echo \"use tracker item 1\"", "head -5 .harness/toolpacks/tracker/bin/tracker",
                     "sed -n 1,20p .harness/toolpacks/tracker/bin/tracker", "find .harness -name tracker", "which tracker", "type tracker", "git diff -- .harness/toolpacks/tracker/bin/tracker",
                     "git grep -n tracker", "rg tracker", "echo tracker | wc -c", "git log --grep='tracker: fix comment'", "echo tracker comment | cat", "harness task link add trk:300114",
                     "python3 .harness/engine/cli.py task link add trk:7", "cd tools && ./ok.sh", "./tools/ok.sh", "bash tools/ok.sh", "python3 tools/ok.py", "cd .harness/toolpacks/tracker && ls",
                     "cat > notes.md <<'EOF'\nuse tracker comment 7 to talk\nEOF", "python3 - <<'EOF'\nprint(1)\nEOF",
                     "/usr/bin/git status", "echo tracker > notes.txt", "Get-Content .harness/toolpacks/tracker/README.md", "Select-String tracker README.md"):
            self.assertEqual(self.term(line), {}, line)

    def test_a_backslash_and_a_new_line_join_the_lines_before_the_line_is_read(self) -> None:
        """K2."""
        self.open_links()
        self.held("tracker --org demo comment 7 \\\n--text b")
        self.held("tr\\\nacker --org demo comment 7 hi")
        self.held("tracker\\\n --org demo comment 7 hi")
        self.assertIn("task link add trk:7", self.term("tracker --org demo \\\ncomment 7 hi")["permissionDecisionReason"])
        self.assertEqual(self.term("tracker --org demo comment 42 \\\n--text b"), {}, "a linked and opened item is the same call")

    def test_a_file_that_is_run_is_read_wherever_it_is(self) -> None:
        """K3: `./x.sh`, `source`, `.`, `<`, `cat | bash`, `bash -x`, `pwsh -File`, a script outside the repository, a file that is not there, a file that is too big."""
        self.open_links()
        self.scripts()
        outside = self.root.parent / f"outside-bad-{self.root.name}.sh"  # its own name: two runs at once (3.9 and 3.12) share this folder
        outside.write_text("tracker --org demo comment 7 hi\n", encoding="utf-8")
        self.addCleanup(outside.unlink)
        for line in ("./tools/bad.sh", "source tools/bad.sh", ". ./tools/bad.sh", "bash < tools/bad.sh", "cat tools/bad.sh | bash", "cat tools/bad.sh | sh", "bash -x tools/bad.sh",
                     "pwsh -File tools/bad.ps1", f"bash {outside}", f"{outside}", "bash tools/nothere.sh", "./tools/nothere.sh", "pwsh -File nothere.ps1", "bash tools/big.sh",
                     "printf 'tracker comment 7' > x.sh; ./x.sh", "printf 'tracker comment 7' > x.sh; bash x.sh", "cp /usr/local/bin/tracker x; ./x comment 7"):
            self.held(line)
        self.assertIn("tools/nothere.sh", self.term("bash tools/nothere.sh")["permissionDecisionReason"], "it says which file it could not read")
        for line in ("cat tools/ok.sh | bash", "bash -x tools/ok.sh", "bash < tools/ok.sh", "source tools/ok.sh", "cd tools && ./ok.sh"):
            self.assertEqual(self.term(line), {}, line)

    def test_a_here_document_or_string_that_goes_to_an_interpreter_is_code(self) -> None:
        """K4: the text of `python3 - <<X` and `cat <<X | python3` is code; in a here-document of an unquoted tag the shell runs `$( )`."""
        self.open_links()
        for line in ("python3 - <<'X'\nimport os;os.system('tracker --org demo comment 7')\nX", "cat <<'X' | python3\nimport os;os.system('tracker --org demo comment 7')\nX",
                     "bash <<EOF\ntracker comment 7\nEOF", "cat <<EOF\n$(tracker --org demo comment 7)\nEOF", "python3 - <<< \"import os;os.system('tracker --org demo comment 7')\"", "echo 'tracker comment 7' | python3 -"):
            self.held(line)
        self.assertEqual(self.term("cat <<'EOF'\n$(tracker --org demo comment 7)\nEOF"), {}, "a quoted tag: the shell puts nothing in; text for cat")

    def test_only_the_part_that_cannot_be_read_is_held(self) -> None:
        """K5: what the program prints, handed to python as data, is not code."""
        self.open_links()
        self.scripts()
        for line in ("tracker --org demo get 7 --json | python3 -m json.tool", "tracker --org demo get 7 --json | python3 -m json.tool | head",
                     "tracker --org demo get 7 | python3 -c 'print(1)'", "tracker --org demo get 7 --json | python3 tools/ok.py", "tracker --org demo get 7 --json | python3 -",
                     "tracker --org demo get 7 --json > out.json; python3 -c 'import json; json.load(open(\"out.json\"))'", "tracker --org demo get 7 --json | node -e 'console.log(1)'",
                     "tracker --org demo get 7 | jq .id"):
            self.assertEqual(self.term(line).get("permissionDecision"), None, line)
        self.held("tracker --org demo get 7 | python3 -c \"import os;os.system('tracker --org demo comment 7')\"")

    def test_a_command_may_name_several_items_and_each_must_be_in_range(self) -> None:
        """K6: `tracker link 42 --to 7`: the second number is an item the command writes too."""
        from modules.task import tasklife

        self.open_links()
        refused = self.term("tracker --org demo link 42 --to 7")
        self.assertEqual(refused["permissionDecision"], "deny")
        self.assertIn("task link add trk:7", refused["permissionDecisionReason"])
        self.assertEqual(self.term("tracker --org demo link 42 --to 42"), {})
        refused = self.term("tracker --org demo link 7 --to 42")
        self.assertIn("task link add trk:7", refused["permissionDecisionReason"])
        tasklife.link(self.root, NAME, "trk:7", True)  # the agent's link: smars-beta opens it too
        self.assertEqual(self.term("tracker --org demo link 42 --to 7"), {}, "both items linked and open")
        self.assertEqual(self.term("tracker --org demo comment 42 hi"), {})

    def test_an_encoded_powershell_command_is_held(self) -> None:
        """K7: any start of the word, `.exe` too."""
        self.open_links()
        for line in ("pwsh -EncodedCommand dHJhY2tlcg==", "pwsh -enc dHJhY2tlcg==", "pwsh -e dHJhY2tlcg==", "pwsh -ec dHJhY2tlcg==", "powershell -EncodedCommand dHJhY2tlcg==",
                     "powershell.exe -enc dHJhY2tlcg==", "cmd /c pwsh -enc dHJhY2tlcg=="):
            self.held(line)
        self.assertIn("-EncodedCommand", self.term("pwsh -e dHJhY2tlcg==")["permissionDecisionReason"])
        self.assertEqual(self.term("pwsh -NoProfile -Command Get-Date"), {})


class InstallFromZip(HarnessTestCase):
    """1.7.21 / 1.7.30: a source that is not a pack, a zip, and a path too long are one sentence each; a pack's programs are read where they lie."""

    def test_errors_are_sentences(self) -> None:
        with tempfile.TemporaryDirectory() as holder:
            empty = Path(holder) / "empty"
            empty.mkdir()
            junk = Path(holder) / "junk.zip"
            junk.write_text("not a zip", encoding="utf-8")
            for source, word in ((empty, "not a tool pack"), (junk, "a file"), (Path(holder) / ("x" * 400), "too long")):
                with self.assertRaises(ToolpackError) as caught:
                    toolpacks.add(self.root, str(source))
                self.assertNotIn("Errno", str(caught.exception))
                self.assertNotIn("Traceback", str(caught.exception))


class FactoryPacks(ToolpackCase):
    """1.7.30: a factory pack is read where it lies; it is on when the knowledge base names it; only its skills are copied, renamed with the company's prefix."""

    def setUp(self) -> None:
        super().setUp()
        self.factory = make(self.root / ".harness" / "toolpacks" / "tracker", skills=("tracker-ticket", "tracker-note"))
        for name in ("tracker-ticket", "tracker-note"):  # the skills refer to each other and to themselves by name
            (self.factory / "skills" / name / "SKILL.md").write_text(SKILL.format(name=name) + "See `tracker-note` and tracker-ticket, not tracker-ticketing or tracker-notes.\n", encoding="utf-8")
        self.kb = self.root / "knowledge-base" / "company"
        (self.kb / "tools").mkdir(parents=True)
        (self.root / "knowledge-base" / "README.md").write_text("# kb\n", encoding="utf-8")

    def use(self, *names: str) -> None:
        (self.kb / "tools" / "packs.json").write_text(json.dumps({"use": list(names)}), encoding="utf-8")

    def prefix(self, word: str) -> None:
        (self.root / ".harness/policies/user.override.json").write_text(json.dumps({"skill_prefix": word}), encoding="utf-8")

    def test_the_toggle_writes_use_and_puts_or_takes_back_the_skills(self) -> None:
        self.prefix("acme")
        (self.kb / "tools" / "packs.json").write_text(json.dumps({"use": ["other"], "note": "kept"}), encoding="utf-8")
        row = toolpacks.check(self.root)["toolpacks"][0]
        self.assertEqual((row["active"], row["toggle"]), (False, "on"))
        done = toolpacks.set_use(self.root, "tracker", True)
        self.assertEqual(done["use"], ["other", "tracker"])
        self.assertEqual(json.loads((self.kb / "tools" / "packs.json").read_text(encoding="utf-8")), {"use": ["other", "tracker"], "note": "kept"})
        self.assertFalse((self.root / ".github/skills/acme-tracker-ticket").exists(), "2.0: nothing is copied, and no company word is put before a pack's skill")
        self.assertEqual(sorted(item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])), ["tracker-note", "tracker-ticket"])
        self.assertNotIn("tracker", json.dumps(toolpacks.ledger(self.root)["paths"]), "the ledger holds no choice")
        done = toolpacks.set_use(self.root, "tracker", False)
        self.assertEqual(done["use"], ["other"])
        self.assertEqual(skillcatalog.entries(self.root, owners=["pack"]), [], "off: its skills are not read")
        self.assertEqual(done["removed"], [])
        with self.assertRaises(toolpacks.ToolpackError):
            toolpacks.set_use(self.root, "nosuch", True)

    def test_the_board_step_flips_a_factory_pack_and_answers_with_the_new_rows(self) -> None:
        from modules.task import boardserve

        board = boardserve.Board(self.root, False, 8798, [])
        self.addCleanup(lambda: board.link.stop() if hasattr(board.link, "stop") else None)
        rows = board.machine({"step": "toolpack-use", "name": "tracker", "on": True})["toolpacks"]
        self.assertTrue(rows[0]["active"])
        rows = board.machine({"step": "toolpack-use", "name": "tracker", "on": False})["toolpacks"]
        self.assertFalse(rows[0]["active"])
        with self.assertRaises(ValueError):
            board.machine({"step": "toolpack-use", "name": "nosuch", "on": True})

    def test_the_listing_says_used_by_the_company_what_a_pack_needs_even_when_off_and_how_its_skills_are_named(self) -> None:
        """1.7.38, the Tool packs window: `used` (the company's list names it), `needs_all` (looked for on or off; a program the pack brings in its own bin is not one), `skill_label`, `company`."""
        self.prefix("acme")
        (self.factory / "bin").mkdir()
        (self.factory / "bin" / "tracker").write_text("#!/bin/sh\n", encoding="utf-8")  # the pack brings it
        (self.factory / "bin" / "tracker").chmod(0o755)  # and it can run (one that cannot is on the list: 1.7.38)
        kind = dict(KIND, auth={"own": {"identity": "env", "env": {"TRACKER_TOKEN": "password"}}, "signin": {"identity": "tool", "login": "trk-login", "needs": ["trk-login"]}})
        (self.factory / "types" / "tracker.json").write_text(json.dumps(kind), encoding="utf-8")
        self.use()
        found = toolpacks.check(self.root)
        row = found["toolpacks"][0]
        self.assertEqual((found["company"], row["used"], row["active"]), (True, False, False))
        self.assertEqual([(item["program"], item["why"]) for item in row["needs_all"]], [("trk-login", "signin")], "off: still named; the program of its own bin is not one")
        self.assertEqual((row["skill_names"], row["skill_label"]), ([], ""), "off: its skills are not read")
        self.use("tracker")
        row = toolpacks.check(self.root)["toolpacks"][0]
        self.assertEqual((row["used"], row["active"], row["skill_label"]), (True, True, "tracker-*"))
        self.assertEqual(sorted(row["skill_names"]), ["tracker-note", "tracker-ticket"], "their own names: no company word in front (2.0)")
        self.assertEqual(toolpacks.skill_label(["acme-tracker-ticket"]), "acme-tracker-ticket")
        shutil.rmtree(self.root / "knowledge-base")
        found = toolpacks.check(self.root)
        self.assertEqual((found["company"], found["toolpacks"][0]["used"]), (False, False))

    def test_the_toggle_makes_packs_json_when_missing_and_is_refused_without_a_company_folder(self) -> None:
        toolpacks.set_use(self.root, "tracker", True)
        self.assertEqual(json.loads((self.kb / "tools" / "packs.json").read_text(encoding="utf-8")), {"use": ["tracker"]})
        shutil.rmtree(self.root / "knowledge-base")
        self.assertEqual(toolpacks.check(self.root)["toolpacks"][0]["toggle"], "nocompany")
        with self.assertRaises(toolpacks.ToolpackError):
            toolpacks.set_use(self.root, "tracker", True)

    def test_a_factory_pack_is_off_until_use_names_it_and_off_again_when_dropped(self) -> None:
        row = toolpacks.listed(self.root)["tracker"]
        self.assertEqual((row["source"], row["active"]), ("harness", False))
        self.assertNotIn("tracker-board", config.load_policy(self.root, "tools").get("systems") or {}, "its rules are not read")
        self.assertEqual(launchenv.tool_folders(self.root), [])
        self.assertFalse((self.root / ".github/skills/tracker-ticket").exists())
        self.use("tracker")
        done = toolpacks.sync_skills(self.root)
        self.assertEqual(done["put"], [], "2.0: nothing is put in .github/skills/")
        self.assertEqual(sorted(item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])), ["tracker-note", "tracker-ticket"])
        self.assertTrue(toolpacks.listed(self.root)["tracker"]["active"])
        self.assertIn("tracker-board", config.load_policy(self.root, "tools")["systems"])
        self.assertEqual(connections.types(self.root)["tracker"]["toolpack"], "tracker")
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"], {"source": "harness", "version": "1.0.0", "skills": [], "mcp": []})
        self.use()
        gone = toolpacks.sync_skills(self.root)
        self.assertEqual(gone["removed"], [])
        self.assertEqual(skillcatalog.entries(self.root, owners=["pack"]), [])
        self.assertEqual(toolpacks.ledger(self.root)["packs"], {})
        self.assertNotIn("tracker-board", config.load_policy(self.root, "tools").get("systems") or {})

    def connect(self, **fields) -> None:
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"board": dict({"type": "tracker", "env": "none", "org": "demo"}, **fields)}}), encoding="utf-8")

    def term(self, command: str) -> dict:
        event = pre_tool("s-off", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        event["cwd"] = str(self.root)
        return self.hook(event)

    def test_a_pack_that_is_off_still_guards_the_connections_that_use_its_type(self) -> None:
        """1.7.38: turning a pack off takes back its skills and its bin/ only; a connection of its type is still judged."""
        self.use()
        none = self.term("tracker --org demo comment 7 hi")  # 1.7.38 (C13 F2b): turned over. With no connection the gate used to know no tracker and passed the call; it is refused now, with the way (a pack that is off still names its programs)
        self.assertEqual(none.get("permissionDecision"), "deny", none)
        self.assertIn("harness connections find", none["permissionDecisionReason"])
        self.connect()
        systems = config.load_policy(self.root, "tools")["systems"]
        self.assertEqual((systems["board"]["toolpack"], systems["board"]["env"]), ("tracker", "none"))
        self.assertNotIn("needs", systems["board"], "nothing probes a connection of an off pack: no state on the board")
        self.assertIn("tracker-board", systems, "its rules.json counts too")
        held = self.term("tracker --org demo comment 7 hi")
        self.assertEqual(held.get("permissionDecision"), "deny", held)
        self.assertIn("board", json.dumps(held, ensure_ascii=False))
        self.assertNotEqual(self.term("tracker --org demo get 7").get("permissionDecision"), "deny", "a read runs")
        self.assertEqual(toolpacks.guard_only(self.root), {"tracker": ["board"]})
        # what turning off still takes back
        self.assertNotIn("tracker", toolpacks.active(self.root))
        self.assertEqual(toolpacks.bin_folders(self.root), [])
        self.assertFalse((self.root / ".github/skills/tracker-ticket").exists())
        self.assertNotIn("tracker", connections.types(self.root), "the board and the tests see the types of the packs that are on")
        self.assertIn("tracker", connections.types(self.root, guard=True))
        self.assertEqual(toolpacks.needs_report(self.root), {})

    def test_an_off_pack_judges_prod_as_read_only_and_a_connection_of_another_type_guards_nothing(self) -> None:
        self.connect(env="prod")
        denied = self.term("tracker --org demo comment 7 hi")
        self.assertEqual(denied.get("permissionDecision"), "deny")
        self.assertIn("(prod)", denied["permissionDecisionReason"])
        self.assertNotIn("Approve", denied["permissionDecisionReason"], "prod is refused, not held for the person's approval")
        self.assertNotEqual(self.term("tracker --org demo get 7").get("permissionDecision"), "deny", "prod read runs")
        self.connect(type="elsewhere")
        self.assertEqual(toolpacks.guard_only(self.root), {})
        self.assertEqual(self.term("tracker --org demo comment 7 hi").get("permissionDecision"), "deny")  # 1.7.38 (C13 F2b): turned over. A connection of another type guards nothing, and the call is refused for having no connection of its own type
        self.assertNotIn("tracker-board", config.load_policy(self.root, "tools").get("systems") or {})

    def test_an_own_connection_in_the_env_file_guards_an_off_pack_too(self) -> None:
        connections.write_env(self.root, {"HARNESS_CONNECTION_MINE_ALIAS": "mine", "HARNESS_CONNECTION_MINE_TYPE": "tracker", "HARNESS_CONNECTION_MINE_ENV": "none", "HARNESS_CONNECTION_MINE_ORG": "demo"})
        self.assertEqual(self.term("tracker --org demo comment 7 hi").get("permissionDecision"), "deny")
        self.assertEqual(toolpacks.guard_only(self.root), {"tracker": ["mine"]})

    def test_a_pack_that_is_on_keeps_its_type_and_an_off_pack_with_the_same_type_is_not_read(self) -> None:
        other = make(self.root / ".harness" / "toolpacks" / "tracker2", name="tracker2", skills=("tracker2-ticket",))
        (other / "types" / "tracker.json").write_text(json.dumps(dict(KIND, label="Second")), encoding="utf-8")
        self.use("tracker2")
        self.connect()
        self.assertEqual(sorted(toolpacks.guarded(self.root)), ["tracker2"], "tracker brings the same type but tracker2 is on and keeps it")
        self.assertEqual(connections.types(self.root, guard=True)["tracker"]["label"], "Second")
        self.assertEqual(toolpacks.guard_only(self.root), {})

    def test_an_off_packs_mcp_rules_count_while_a_connection_uses_it(self) -> None:
        manifest = json.loads((self.factory / "toolpack.json").read_text(encoding="utf-8"))
        manifest["mcp"] = {"tools": [{"pattern": "^mcp_tracker_(get|list)", "verb": "read"}, {"pattern": "^mcp_tracker_", "verb": "write"}]}
        (self.factory / "toolpack.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.assertIsNone(toolpacks.mcp_verb(self.root, "mcp_tracker_update"), "off, no connection: not judged")
        self.connect()
        self.assertEqual(toolpacks.mcp_verb(self.root, "mcp_tracker_update"), {"toolpack": "tracker", "verb": "write"})
        self.assertEqual(toolpacks.mcp_verb(self.root, "mcp_tracker_get_x")["verb"], "read")

    def test_doctor_says_an_off_pack_still_guards_its_connections(self) -> None:
        self.connect()
        lines = DoctorToolpacks.lines_of(self.root)
        self.assertTrue(any("tracker" in line and "board" in line and "[OK]" in line for line in lines), lines)
        self.use("tracker")
        self.assertFalse(any("still judges" in line for line in DoctorToolpacks.lines_of(self.root)))

    def test_a_name_in_use_that_no_pack_has_is_listed(self) -> None:
        self.use("tracker", "nosuch")
        self.assertEqual(toolpacks.unknown_use(self.root), ["nosuch"])
        self.assertEqual(toolpacks.check(self.root)["unknown_use"], ["nosuch"])

    def test_sync_says_a_name_in_use_that_no_pack_has(self) -> None:
        self.use("tracker", "nosuch")
        done = toolpacks.sync_skills(self.root)
        self.assertEqual(done["unknown_use"], ["nosuch"])
        self.assertTrue(any("nosuch" in line for line in done["lines"]))

    def test_the_company_prefix_of_the_knowledge_base_is_not_put_before_a_pack_skill_and_the_policy_wins(self) -> None:
        (self.kb / "company.json").write_text('{"skill_prefix": "acme"}\n', encoding="utf-8")
        self.use("tracker")
        toolpacks.sync_skills(self.root)
        self.assertFalse((self.root / ".github/skills/acme-tracker-ticket").exists(), "2.0: a pack's skill is not renamed with the company's word, and not copied")
        self.assertEqual(skillcheck.company_prefix(self.root), "", "company sync still wants the person's own word")
        self.prefix("other")
        self.assertEqual(skillcheck.effective_prefix(self.root), "other")
        self.assertIn("acme", skillcheck.prefix_conflict(self.root))
        self.prefix("acme")
        self.assertEqual(skillcheck.prefix_conflict(self.root), "")

    def test_a_company_pack_with_the_name_of_a_factory_pack_is_an_error_everywhere(self) -> None:
        self.use("tracker")
        make(self.kb / "tools" / "packs" / "tracker", version="0.1.0")
        self.assertEqual(toolpacks.clashes(self.root), ["tracker"])
        self.assertEqual(toolpacks.listed(self.root)["tracker"]["source"], "harness", "reading goes on: the factory pack stays")
        found = toolpacks.check(self.root)
        self.assertEqual((found["exit_code"], len(found["clashes"])), (1, 1))
        done = toolpacks.sync_skills(self.root)
        self.assertEqual([item["toolpack"] for item in done["refused"]], ["tracker"])
        self.assertFalse(any("updated" in line for line in done["lines"]))
        self.assertTrue(any("`tracker`" in line for line in done["lines"]))
        lines = DoctorToolpacks.lines_of(self.root)
        self.assertTrue(any("factory" in line or "出厂" in line for line in lines))
        self.assertTrue(any(line.startswith("[ERROR]") and "`tracker`" in line for line in lines), "doctor reports it as an error (1.7.38)")

    def seed_company(self) -> None:
        """A company with a skill of its own, a connection list and a factory pack that is on, synced once with no clash."""
        self.prefix("acme")
        (self.kb / "company.json").write_text('{"skill_prefix": "acme"}\n', encoding="utf-8")
        (self.kb / "skills" / "acme-hello").mkdir(parents=True)
        (self.kb / "skills" / "acme-hello" / "SKILL.md").write_text(SKILL.format(name="acme-hello"), encoding="utf-8")
        (self.kb / "tools" / "connections.json").write_text(json.dumps({"connections": {"board": {"type": "tracker", "env": "none", "org": "demo"}}}), encoding="utf-8")
        self.use("tracker")
        good = company.sync(self.root, remove=True)
        self.assertEqual((good["found"], good.get("failed"), good["exit_code"]), (True, None, 0), good)

    def tree(self) -> dict:
        """Every file under .github/skills, the ledger, and the copies the sync makes, with their bytes; and the backup folders."""
        out = {}
        for place in (self.root / ".github", self.root / ".harness" / "policies", self.root / ".harness" / "runtime"):
            for path in sorted(place.rglob("*")) if place.is_dir() else []:
                if path.is_file():
                    out[path.relative_to(self.root).as_posix()] = path.read_bytes()
        return out

    def test_a_company_pack_with_the_name_of_a_factory_pack_stops_the_whole_sync_and_changes_nothing(self) -> None:
        """1.7.38: the factory pack stayed and the company's was skipped with a line; the rest of the sync went on. Now the sync stops before it changes anything."""
        self.seed_company()
        before = self.tree()
        self.assertNotIn(".github/skills/acme-tracker-ticket/SKILL.md", before)
        # everything a sync would do now: a changed company skill, a new one, a pack turned off, a new version of a pack, a skill that left the company content
        (self.kb / "skills" / "acme-hello" / "SKILL.md").write_text(SKILL.format(name="acme-hello") + "\nChanged.\n", encoding="utf-8")
        (self.kb / "skills" / "acme-new").mkdir()
        (self.kb / "skills" / "acme-new" / "SKILL.md").write_text(SKILL.format(name="acme-new"), encoding="utf-8")
        make(self.factory, version="2.0.0", skills=("tracker-ticket", "tracker-note"))
        self.use()
        (self.kb / "tools" / "connections.json").write_text(json.dumps({"connections": {}}), encoding="utf-8")
        make(self.kb / "tools" / "packs" / "tracker", version="0.1.0")
        make(self.kb / "tools" / "packs" / "other", name="other", skills=())
        before = self.tree()
        done = company.sync(self.root, remove=True)
        self.assertEqual((done["found"], done["failed"], done["exit_code"]), (True, True, 1))
        self.assertEqual(done["clashes"], ["tracker"])
        self.assertEqual(done["copied"], [])
        self.assertIn("`tracker`", done["error"])
        self.assertEqual(done["next"], done["error"], "one line")
        self.assertEqual(len(done["error"].splitlines()), 1)
        self.assertEqual(self.tree(), before, "no skill copied, none taken back, the ledger and the copies as they were")
        self.assertFalse((self.root / ".harness" / "runtime" / "company-backup").exists())
        self.assertFalse((self.root / ".harness" / "runtime" / "toolpack-backup").exists())
        self.assertEqual(company.sync_after(self.root), {"error": done["error"], "clashes": ["tracker"]})
        shown = company.diff(self.root)
        self.assertEqual((shown["found"], shown["in_sync"], shown["problem"]), (True, False, done["error"]))
        # the command line says it too: the line, and exit code 1
        said = self.cli("company", "sync")
        self.assertEqual(said.returncode, 1)
        self.assertIn("`tracker`", said.stdout + said.stderr)
        # once the company's pack is renamed away (the folder is gone here) the sync does all of it
        shutil.rmtree(self.kb / "tools" / "packs" / "tracker")
        again = company.sync(self.root, remove=True)
        self.assertEqual((again.get("failed"), again["exit_code"]), (None, 0), again)
        self.assertFalse((self.root / ".github/skills/acme-new").exists(), "2.0: a company skill is read in the knowledge base")
        self.assertIn("acme-new", [item["name"] for item in skillcatalog.entries(self.root, owners=["company"])])
        self.assertEqual(skillcatalog.entries(self.root, owners=["pack"]), [], "the pack was turned off")

    def test_the_stop_line_names_every_pack_and_says_to_rename_the_companys_pack_in_both_languages(self) -> None:
        make(self.factory.parent / "second", name="second", skills=())
        make(self.kb / "tools" / "packs" / "tracker", version="0.1.0")
        make(self.kb / "tools" / "packs" / "second", name="second", skills=())
        self.assertEqual(toolpacks.clashes(self.root), ["second", "tracker"])
        line = toolpacks.clash_stop(self.root)
        self.assertIn("`second`, `tracker`", line)
        for language, words in (("en", "Rename the company's pack"), ("zh", "改名")):
            texts = json.loads((Path(toolpacks.__file__).parent / f"messages.{language}.json").read_text(encoding="utf-8"))
            self.assertIn(words, texts["company.sync.clash"], language)
            self.assertIn("{names}", texts["company.sync.clash"], language)

    def test_the_board_still_opens_with_a_clash_adding_a_folder_and_the_switch_say_why_and_change_nothing(self) -> None:
        from modules.task import boardserve

        self.use()
        make(self.kb / "tools" / "packs" / "tracker", version="0.1.0")
        done = toolpacks.sync_skills(self.root)  # what the board does when it opens: it must not raise
        self.assertTrue(done["failed"])
        use_before = (self.kb / "tools" / "packs.json").read_text(encoding="utf-8")
        with self.assertRaises(toolpacks.ToolpackError) as caught:
            toolpacks.set_use(self.root, "tracker", True)
        self.assertIn("`tracker`", str(caught.exception))
        self.assertEqual((self.kb / "tools" / "packs.json").read_text(encoding="utf-8"), use_before, "the choice is not written")
        with self.assertRaises(toolpacks.ToolpackError):
            toolpacks.add(self.root, str(self.source))
        self.assertEqual(toolpacks.ledger(self.root)["paths"], [], "nothing recorded")
        board = boardserve.Board(self.root, False, 8799, [])
        self.addCleanup(lambda: board.link.stop() if hasattr(board.link, "stop") else None)
        with self.assertRaises(ValueError) as refused:
            board.machine({"step": "toolpack-use", "name": "tracker", "on": True})
        self.assertIn("`tracker`", str(refused.exception))
        rows = board.machine({"step": "toolpacks"})["toolpacks"]  # the window still lists what there is
        self.assertTrue(rows)

    def test_a_packs_skills_keep_their_own_names_and_words_whatever_the_company_prefix(self) -> None:
        self.prefix("acme")
        self.use("tracker")
        toolpacks.sync_skills(self.root)
        self.assertEqual(sorted(item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])), ["tracker-note", "tracker-ticket"])
        self.assertEqual(list((self.root / ".github/skills").glob("*tracker*")), [])
        text = (self.factory / "skills/tracker-ticket/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("See `tracker-note` and tracker-ticket, not tracker-ticketing or tracker-notes.", text, "the pack's file is as the pack wrote it")
        self.assertEqual(toolpacks.ledger(self.root)["packs"]["tracker"]["skills"], [], "nothing was put, so the ledger names no copy")

    def test_the_company_prefix_set_later_moves_nothing(self) -> None:
        self.use("tracker")
        toolpacks.sync_skills(self.root)
        self.prefix("acme")
        done = toolpacks.sync_skills(self.root)
        self.assertEqual((done["put"], done["removed"], done.get("renamed")), ([], [], None))
        self.assertEqual(sorted(item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])), ["tracker-note", "tracker-ticket"])

    def test_a_new_version_is_told_and_the_new_files_are_read_where_they_are(self) -> None:
        self.use("tracker")
        toolpacks.sync_skills(self.root)
        self.assertEqual(toolpacks.sync_skills(self.root), {"put": [], "removed": [], "updated": [], "refused": [], "unknown_use": [], "lines": []}, "again: nothing")
        make(self.factory, version="1.1.0", skills=("tracker-ticket",))
        shutil.rmtree(self.factory / "skills" / "tracker-note")
        done = toolpacks.sync_skills(self.root)
        self.assertEqual(done["updated"], [{"toolpack": "tracker", "from": "1.0.0", "to": "1.1.0"}])
        self.assertTrue(done["lines"][0].startswith("tracker 1.0.0 → 1.1.0"))
        self.assertEqual([item["name"] for item in skillcatalog.entries(self.root, owners=["pack"])], ["tracker-ticket"], "a skill the new version dropped is gone from the catalog")
        self.assertEqual(toolpacks.recent_updates(self.root), done["lines"])
        row = toolpacks.check(self.root)["toolpacks"][0]
        self.assertEqual((row["active"], row["updated"]), (True, {"from": "1.0.0", "to": "1.1.0"}), "the Tools window marks the row")

    def test_company_sync_leaves_a_skill_of_a_person_with_a_pack_like_name_alone_and_does_not_refuse_it(self) -> None:
        self.prefix("acme")
        (self.kb / "company.json").write_text('{"skill_prefix": "acme"}\n', encoding="utf-8")
        self.use("tracker")
        mine = self.root / ".github/skills/acme-tracker-note"
        mine.mkdir(parents=True)
        (mine / "SKILL.md").write_text("somebody's own\n", encoding="utf-8")
        found = company.sync(self.root)
        self.assertEqual(found["refused"], [])
        self.assertEqual((mine / "SKILL.md").read_text(encoding="utf-8"), "somebody's own\n")
        again = company.sync(self.root, remove=True)
        self.assertEqual(again["only_here"], [])
        self.assertEqual((mine / "SKILL.md").read_text(encoding="utf-8"), "somebody's own\n", "remove=True leaves it: no ledger names it")

    def test_the_diff_offers_a_sync_only_for_an_old_copy_of_a_pack_skill_that_is_still_in_github_skills(self) -> None:
        self.use("tracker")
        self.assertTrue(company.diff(self.root)["in_sync"], "nothing to put any more")
        folder = toolpacks.listed(self.root)["tracker"]["folder"]
        skills = toolpacks._skills(folder)
        names = {skill.name: skill.name for skill in skills}
        for skill in skills:  # what the older version wrote
            for relative, data in toolpacks._render(skill, names).items():
                (self.root / ".github/skills" / skill.name / relative).parent.mkdir(parents=True, exist_ok=True)
                (self.root / ".github/skills" / skill.name / relative).write_bytes(data)
        book = toolpacks.ledger(self.root)
        book["packs"]["tracker"] = {"source": "harness", "version": "1.0.0", "skills": sorted(names), "mcp": []}
        toolpacks._write_ledger(self.root, book)
        found = company.diff(self.root)
        self.assertFalse(found["in_sync"])
        self.assertEqual(sorted(row["path"] for row in found["changes"]), [".github/skills/tracker-note", ".github/skills/tracker-ticket"])
        company.sync(self.root)
        self.assertTrue(company.diff(self.root)["in_sync"])
        self.assertFalse((self.root / ".github/skills/tracker-ticket").exists())

    def test_the_gate_guards_the_factory_folder_and_the_ledger(self) -> None:
        for relative in (".harness/toolpacks/tracker/rules.json", ".harness/runtime/toolpacks.json"):
            event = pre_tool("s-guard", "create_file", {"filePath": str(self.root.resolve() / relative), "content": "{}"})
            event["cwd"] = str(self.root.resolve())
            self.assertEqual(self.hook(event)["permissionDecision"], "deny", relative)

    def test_connections_share_names_a_factory_pack_in_use_and_copies_a_folder_added_here(self) -> None:
        self.assertTrue(toolpacks.share(self.root, self.kb, "tracker"))
        self.assertEqual(json.loads((self.kb / "tools" / "packs.json").read_text(encoding="utf-8")), {"use": ["tracker"]})
        self.assertFalse(toolpacks.share(self.root, self.kb, "tracker"), "once")
        toolpacks.add(self.root, str(make(self.outside / "other", name="other", skills=())))
        self.assertTrue(toolpacks.share(self.root, self.kb, "other"))
        self.assertTrue((self.kb / "tools" / "packs" / "other" / "toolpack.json").is_file())


class DoctorToolpacks(ToolpackCase):
    """1.7.30: what `harness doctor` says about tool packs."""

    @staticmethod
    def lines_of(root) -> list:
        import doctor

        report = doctor.Report()
        doctor.check_toolpacks(report, root)
        return report.lines

    def lines(self) -> list:
        return self.lines_of(self.root)

    def test_every_fault_of_the_computer_recipe_is_named_without_a_mangled_pattern(self) -> None:
        kb = self.root / "knowledge-base" / "company" / "tools"
        kb.mkdir(parents=True)
        (self.root / "knowledge-base" / "README.md").write_text("# kb\n", encoding="utf-8")
        (kb / "computer.json").write_text(json.dumps({"ca_bundle": {"host": "bad host!", "proxy": "nope"}, "tool_folders": [{"hint": "x"}]}), encoding="utf-8")
        text = " ".join(self.lines())
        for word in ("ca_bundle.host", "ca_bundle.proxy", "tool_folders[0]", "label"):
            self.assertIn(word, text)
        self.assertNotIn("the file+", text)
        self.assertNotIn("^[", text)

    def test_a_leftover_examples_folder_is_to_be_deleted(self) -> None:
        self.assertEqual(self.lines(), [])
        (self.root / ".harness" / "examples" / "toolpacks").mkdir(parents=True)
        self.assertTrue(any(".harness/examples/toolpacks/" in line and "Delete" in line or "删掉" in line for line in self.lines()))

    def test_a_required_field_of_a_company_connection_that_is_unset_is_named(self) -> None:
        kind = dict(KIND, fields={"org": {"label": "Org"}, "region": {"label": "Region", "default": "eu"}, "note": {"label": "Note", "optional": True}})
        (self.source / "types" / "tracker.json").write_text(json.dumps(kind), encoding="utf-8")
        toolpacks.add(self.root, str(self.source))
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"t1": {"type": "tracker", "env": "none"}, "t2": {"type": "tracker", "env": "none", "org": "acme"}}}), encoding="utf-8")
        self.assertEqual(connections.unset_fields(self.root), [{"alias": "t1", "type": "tracker", "fields": ["org"]}])
        self.assertTrue(any("`t1`" in line and "org" in line for line in self.lines()))

    def test_a_company_skill_that_writes_a_command_the_pack_does_not_list_is_named(self) -> None:
        (self.root / ".harness/policies/user.override.json").write_text(json.dumps({"skill_prefix": "acme"}), encoding="utf-8")
        make(self.source, commands=["get", "comment"])
        toolpacks.add(self.root, str(self.source))
        (self.root / "knowledge-base").mkdir(exist_ok=True)
        (self.root / "knowledge-base" / "README.md").write_text("# kb\n", encoding="utf-8")
        skill = self.root / "knowledge-base" / "company" / "skills" / "acme-tracker-howto"  # 2.0: read where the knowledge base keeps it
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(SKILL.format(name="acme-tracker-howto") + "\nRun `tracker get 5` then:\n\n```\ntracker fetchall 5\n```\n\nThe tracker is slow today.\n", encoding="utf-8")
        found = toolpacks.command_problems(self.root)
        self.assertEqual(found, [{"skill": "acme-tracker-howto", "program": "tracker", "word": "fetchall", "pack": "tracker"}], "prose is not code")
        self.assertTrue(any("fetchall" in line and "acme-tracker-howto" in line for line in self.lines()))
        make(self.source, commands=[])  # a pack that lists none is not checked
        self.assertEqual(toolpacks.command_problems(self.root), [])


class ShippedFactoryPacks(ToolpackCase):
    def test_every_factory_pack_checks_clean_and_ados_commands_are_those_of_its_program(self) -> None:
        from support import REPO

        for folder in sorted((REPO / ".harness" / "toolpacks").iterdir()):
            if folder.is_dir():
                self.assertEqual(toolpacks.problems(self.root, folder), [], folder.name)
        listed = json.loads((REPO / ".harness" / "toolpacks" / "ado" / "toolpack.json").read_text(encoding="utf-8"))["commands"]
        program = str(REPO / ".harness" / "toolpacks" / "ado" / "bin" / "ado")
        out = subprocess.run([sys.executable, program, "--help"], capture_output=True, text=True, check=False).stdout  # 0.6.0: the kinds; `ado help <kind>` the commands of one
        kinds = [line.split()[0] for line in out.split("Kinds", 1)[1].splitlines()[1:] if line.startswith("  ")]
        self.assertIn("releases", kinds)
        for kind in kinds:
            out += subprocess.run([sys.executable, program, "help", kind], capture_output=True, text=True, check=False).stdout
        for word in listed:
            self.assertRegex(out, r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", word)

    @staticmethod
    def ado_program():
        """The `ado` program of the repository loaded as a module (it has no .py name); nothing runs on loading."""
        import importlib.machinery
        import importlib.util

        from support import REPO

        path = str(REPO / ".harness" / "toolpacks" / "ado" / "bin" / "ado")
        spec = importlib.util.spec_from_loader("ado_program", importlib.machinery.SourceFileLoader("ado_program", path))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_ado_turns_only_a_line_break_and_one_backslash_and_the_card_reads_the_text_the_same_way(self) -> None:
        """1.7.38: `C:\\temp\\data` was broken (`\\t` a tab, the other backslashes dropped). Only `\\n` and `\\\\` are turned; the held card (cmdview) does the same."""
        from modules.task import cmdview

        ado = self.ado_program()
        cases = {  # written -> what the program writes
            r"line one\nline two": "line one\nline two",
            r"a\\b": "a\\b",  # two backslashes are one
            r"a\\nb": "a\\nb",  # a backslash and n, no line break
            r"C:\temp\data": "C:\\temp\\data",  # a path: \t and \d stay
            r"C:\temp\new": "C:\\temp\new",  # but \n is a line break: a path with it goes in a file
            r"\d+\s*": "\\d+\\s*",
            r"tab\there": "tab\\there",
            r'say \"hi\"': 'say \\"hi\\"',
            "plain": "plain", "": "", "end\\": "end\\",
            r"\\\\": "\\\\",
            r"\\\n": "\\\n",
        }
        for written, expected in cases.items():
            self.assertEqual(ado.unescaped(written), expected, written)
            self.assertEqual(cmdview._unescape(written), expected, written)  # noqa: SLF001 - the two must stay the same
            self.assertEqual(ado.unescaped(written), cmdview._unescape(written), written)  # noqa: SLF001


    def test_the_ado_program_has_no_back_door_in_the_environment_and_its_versions_agree(self) -> None:
        """1.7.38: ADO_URL, ADO_ORG, ADO_PROJECT, ADO_PAT and ADO_TOKEN let a call go elsewhere than the connection the gate judged. The connection is the saved one, or the one the harness hands over while it tests."""
        from support import REPO

        folder = REPO / ".harness" / "toolpacks" / "ado"
        for path in [folder / "bin" / "ado", folder / "bin" / "ado.cmd", *sorted((folder / "types").glob("*.json")), *sorted(folder.glob("*.md")), *sorted(folder.rglob("SKILL.md"))]:
            text = path.read_text(encoding="utf-8")
            for name in ("ADO_URL", "ADO_ORG", "ADO_PROJECT", "ADO_PAT", "ADO_TOKEN"):
                self.assertNotIn(name, text, f"{path.name}: {name}")
        version = json.loads((folder / "toolpack.json").read_text(encoding="utf-8"))["version"]
        self.assertEqual(self.ado_program().PACK_VERSION, version)

class AdoCardWords(HarnessTestCase):
    """1.7.38 (C11 T2-03): a held line of several writes says each write on a line of its own, with its own facts, and no `;` sticks to a value."""

    def words(self, line: str) -> dict:
        from modules.task import taskdesk

        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {
            "type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")
        systems = config.policy_or_empty(self.root, "tools")["systems"]
        return taskdesk.call_words(line, systems["ado"], self.root, self.root)

    def test_three_writes_in_one_line_are_three_titles_with_their_own_facts(self) -> None:
        found = self.words("ado comment 300109 --text 'Checked' ; ado update 300109 --state Active; ado link 300109 --to 300104 --type related")
        self.assertEqual(found["writes"], 3)
        self.assertEqual(len(found["says"]), 3)
        self.assertEqual(len(set(found["says"])), 3, found["says"])
        parts = found["parts"]
        self.assertEqual(parts[0]["body"]["text"], "Checked")
        self.assertEqual(parts[1]["facts"], {"item": "300109", "state": "Active"})
        self.assertNotIn(";", json.dumps([part["facts"] for part in parts]))
        self.assertEqual(found["facts"], {}, "the facts are in the parts")

    def test_a_pipeline_run_and_a_retry_keep_their_facts_apart(self) -> None:
        found = self.words("ado queue orders-ci --branch main --param loadDate=2026-11-08; ado retry 901 --stage Build")
        first, second = found["parts"]
        self.assertEqual((first["facts"].get("pipeline"), first["facts"].get("branch"), first["facts"].get("param")), ("orders-ci", "main", "loadDate=2026-11-08"))
        self.assertEqual((second["facts"].get("run"), second["facts"].get("stage")), ("901", "Build"))
        self.assertNotIn("stage", first["facts"])
        self.assertNotIn("branch", second["facts"])

    def test_one_write_beside_reads_is_one_card_with_the_facts_of_the_write_only(self) -> None:
        found = self.words("ado item 300104; ado update 300104 --state Active; ado comments 300104")
        self.assertEqual((found["writes"], "parts" in found), (1, False))
        self.assertEqual(found["facts"], {"item": "300104", "state": "Active"})
        none = self.words("ado item 300104")
        self.assertEqual((none["say"], none["says"], none["writes"]), ("", [], 0))

    def test_a_text_with_a_semicolon_is_one_write(self) -> None:
        found = self.words("ado comment 300104 --text \"done; checked\"")
        self.assertEqual(found["writes"], 1)
        self.assertEqual(found["body"]["text"], "done; checked")


class SqlCardWords(HarnessTestCase):
    """1.7.38 (C11 T2-12): the card of a held SQL write shows the whole statement, not the first 70 characters of the command."""

    def words(self, line: str) -> dict:
        from modules.task import taskdesk

        use_packs(self.root, "sqlserver")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"acmedw-dev": {
            "type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "database": "AcmeDW", "auth": "sql"}}}), encoding="utf-8")
        systems = config.policy_or_empty(self.root, "tools")["systems"]
        return taskdesk.call_words(line, systems["acmedw-dev"], self.root, self.root)

    def test_the_statement_of_q_is_the_body_in_both_quotes_and_a_backslash_n_stays(self) -> None:
        statement = "UPDATE dbo.orders_stage SET warehouse_code = N'WH-01' WHERE warehouse_code IS NULL AND note = 'a\\nb'"
        found = self.words(f'sqlcmd -S localhost,14332 -C -d AcmeDW -Q "{statement}"')
        self.assertEqual(found["body"]["text"], statement, "the whole statement, the WHERE too, no line break made of a backslash and n")
        self.assertTrue(found["body"]["label"])
        single = self.words("sqlcmd -S localhost,14332 -C -Q 'SELECT 1; UPDATE t SET a = 1'")
        self.assertEqual(single["body"]["text"], "SELECT 1; UPDATE t SET a = 1")
        escaped = self.words('sqlcmd -S localhost,14332 -Q "EXEC p @x = \\"a\\" ; SELECT 2" -b')
        self.assertEqual(escaped["body"]["text"], 'EXEC p @x = "a" ; SELECT 2')
        self.assertIsNone(self.words("sqlcmd -S localhost,14332 -C -i DEV/_manual/load.sql")["body"], "a file is shown by the window, as before")


class OpenRulesOfTheTypes(TaskCase):
    """1.7.38 (C12 D1): a tool pack's type says how far a connection of it may be opened for a task, per environment; the company can lower it; prod and a destroy are never opened."""

    SQL = "sqlcmd -S localhost,{port} -C -Q \"UPDATE t SET a = 1 WHERE b = 2\""

    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "sqlserver", "ado")
        self.write_connections({
            "acmedw-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql"},
            "acmedw-ist": {"type": "sqlserver", "env": "ist", "host": "localhost", "port": "14331", "auth": "sql"},
            "acmedw-qat": {"type": "sqlserver", "env": "qat", "host": "localhost", "port": "14330", "auth": "sql"},
            "acmedw-prod": {"type": "sqlserver", "env": "prod", "host": "localhost", "port": "14329", "auth": "sql"},
            "ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}})
        (self.root / ".harness/policies/tools.override.json").write_text(json.dumps({"systems": {
            "cloud": {"reach": {"cli": "cloudctl"}, "env": "ist", "verbs": [{"pattern": r"\brun\b", "verb": "exec"}]}}}), encoding="utf-8")

    def write_connections(self, listed) -> None:
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": listed}), encoding="utf-8")

    def systems(self):
        return config.policy_or_empty(self.root, "tools")["systems"]

    def term(self, command: str):
        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_the_types_say_how_far_each_environment_may_be_opened(self) -> None:
        from core import systems

        listed = self.systems()
        self.assertEqual({name: systems.open_scope(listed[name], listed[name]["env"]) for name in ("acmedw-dev", "acmedw-ist", "acmedw-qat", "acmedw-prod", "ado", "cloud")},
                         {"acmedw-dev": "all", "acmedw-ist": "all", "acmedw-qat": "no", "acmedw-prod": "no", "ado": "items", "cloud": "all"})
        self.assertEqual(systems.open_scope(dict(listed["acmedw-dev"], open="all"), "prod"), "no", "prod is never opened, whatever a system says")
        self.assertEqual(systems.open_scope({"toolpack": "x"}, "dev"), "no", "a tool pack's system that says nothing stays closed")
        self.assertEqual(systems.open_scope({"openable": True, "toolpack": "x"}, "dev"), "all", "the old word still opens a system in dev, ist and qat")

    def test_the_company_can_lower_what_a_type_says_but_not_raise_it(self) -> None:
        from core import systems

        self.write_connections({
            "acmedw-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql", "open": "no"},
            "acmedw-qat": {"type": "sqlserver", "env": "qat", "host": "localhost", "port": "14330", "auth": "sql", "open": "all"},
            "acmedw-ist": {"type": "sqlserver", "env": "ist", "host": "localhost", "port": "14331", "auth": "sql", "open": {"ist": "items"}},
            "acmedw-prod": {"type": "sqlserver", "env": "prod", "host": "localhost", "port": "14329", "auth": "sql", "open": "all"}})
        listed = self.systems()
        self.assertEqual({name: listed[name]["open"] for name in ("acmedw-dev", "acmedw-qat", "acmedw-ist", "acmedw-prod")}, {"acmedw-dev": "no", "acmedw-qat": "no", "acmedw-ist": "items", "acmedw-prod": "no"})
        self.assertEqual(systems.open_scope(listed["acmedw-ist"], "ist"), "items")

    def test_a_type_with_a_wrong_open_word_is_reported(self) -> None:
        kind = {"type": "x", "label": "X", "cli": ["x"], "fields": {"a": {"label": "A"}}, "match": "x", "auth": {"own": {"identity": "env"}}, "test": "x", "open": {"dev": "everything"}}
        self.assertTrue(any(".open" in problem for problem in connections.type_problems(kind)))
        kind["open"] = {"dev": "all", "*": "no"}
        self.assertEqual([problem for problem in connections.type_problems(kind) if ".open" in problem], [])
        kind["open"] = "items"
        self.assertEqual([problem for problem in connections.type_problems(kind) if ".open" in problem], [])

    def test_the_cli_opens_a_connection_by_its_type_and_says_no_to_the_rest(self) -> None:
        from modules.task import tasklife

        self.new()
        self.assertEqual(tasklife.set_allow(self.root, NAME, "acmedw-dev", True, interactive=True)["open"], ["acmedw-dev"])
        self.assertEqual(tasklife.set_allow(self.root, NAME, "acmedw-ist", True, interactive=True)["open"], ["acmedw-dev", "acmedw-ist"])
        for name in ("acmedw-qat", "acmedw-prod", "dev"):
            with self.assertRaises(Exception, msg=name):
                tasklife.set_allow(self.root, NAME, name, True, interactive=True)
        self.assertIn("ado", tasklife.set_allow(self.root, NAME, "ado", True, interactive=True)["open"], "1.8.51: a connection opens whole from the terminal and the pop; the card of a linked ticket opens the linked items")
        self.assertFalse(self.data().get("allow_links"))

    def test_the_gate_lets_an_opened_connection_through_only_for_a_write_or_a_run_and_never_in_another_connection(self) -> None:
        from modules.task import tasklife

        self.new()
        dev, ist, qat = (self.SQL.format(port=port) for port in (14332, 14331, 14330))
        self.assertEqual(self.term(dev)["permissionDecision"], "deny")
        tasklife.set_allow(self.root, NAME, "acmedw-dev", True, interactive=True)
        self.assertEqual(self.term(dev), {})
        self.assertEqual(self.term(ist)["permissionDecision"], "deny", "another connection of the same type stays closed")
        self.assertEqual(self.term(qat)["permissionDecision"], "deny")
        self.assertEqual(self.term(f"sqlcmd -S localhost,14332 -C -Q \"EXEC dbo.usp_job_start @name = N'x'\""), {}, "a run passes too")
        self.assertEqual(self.term("sqlcmd -S localhost,14332 -C -Q \"DROP TABLE t\""), {}, "C13 SQL: a drop of the write list passes a DEV connection the person opened")
        self.assertEqual(self.term("sqlcmd -S localhost,14332 -C -Q \"KILL 52\"")["permissionDecision"], "deny", "the refuse list: never")
        rows = [row["external"] for row in self.session_log("sess-main") if row.get("external")]
        self.assertEqual([(row["system"], row["verb"], row.get("opened")) for row in rows],
                         [("acmedw-dev", "write", None), ("acmedw-dev", "write", True), ("acmedw-ist", "write", None), ("acmedw-qat", "write", None), ("acmedw-dev", "exec", True), ("acmedw-dev", "destroy", True), ("acmedw-dev", "destroy", None)])

    def test_a_line_that_writes_two_connections_passes_only_when_both_are_open(self) -> None:
        from modules.task import tasklife

        self.new()
        both = self.SQL.format(port=14332) + " && " + self.SQL.format(port=14331)
        tasklife.set_allow(self.root, NAME, "acmedw-dev", True, interactive=True)
        self.assertEqual(self.term(both)["permissionDecision"], "deny")
        tasklife.set_allow(self.root, NAME, "acmedw-ist", True, interactive=True)
        self.assertEqual(self.term(both), {})

    def test_prod_and_a_type_that_says_no_are_not_opened_even_when_the_task_file_says_open(self) -> None:
        """The gate asks the type, not only the task: a name forced into `allow_conn` opens nothing in prod or in a connection the type keeps closed."""
        self.new()
        path = self.root / TASK / ".task" / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["allow_conn"] = {name: {"at": "2026-11-08T00:00:00+00:00", "env": env} for name, env in (("acmedw-prod", "prod"), ("acmedw-qat", "qat"))}
        path.write_text(json.dumps(data), encoding="utf-8")
        for port in (14329, 14330):
            self.assertEqual(self.term(self.SQL.format(port=port))["permissionDecision"], "deny", port)

    def test_a_statement_on_the_refuse_list_is_refused_even_when_the_company_made_a_destroy_a_held_call(self) -> None:
        """1.7.38: the refuse list is the strictest answer. A company's `rules` for the destroy verb do not turn it into a card, and an opened connection does not pass it."""
        from core import approvals
        from modules.task import tasklife

        self.write_connections({"acmedw-dev": {"type": "sqlserver", "env": "dev", "host": "localhost", "port": "14332", "auth": "sql", "rules": {"dev": {"destroy": "outbox"}}}})
        self.new()
        tasklife.set_allow(self.root, NAME, "acmedw-dev", True, interactive=True)
        self.assertEqual(self.term('sqlcmd -S localhost,14332 -C -Q "KILL 52"')["permissionDecision"], "deny")
        self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [], "refused, not held: nothing to approve, no Open button")

    def test_a_subagent_gets_nothing_from_an_opened_connection(self) -> None:
        from modules.task import tasklife

        self.new()
        tasklife.set_allow(self.root, NAME, "acmedw-dev", True, interactive=True)
        data = pre_tool("sess-main", "run_in_terminal", {"command": self.SQL.format(port=14332), "explanation": "t", "isBackground": False})
        data["cwd"], data["agent_type"] = str(self.root), "reviewer"
        self.assertEqual(self.hook(data)["permissionDecision"], "deny")

    def test_the_agent_cannot_open_a_connection_itself(self) -> None:
        from modules.task import tasklife

        self.new()
        with self.assertRaises(Exception):
            tasklife.set_allow(self.root, NAME, "acmedw-dev", True, interactive=False)  # the agent's terminal is no tty
        done = self.cli("task", "allow", "--conn", "acmedw-dev", "--on")  # a pipe, not a person at a terminal
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("acmedw-dev", self.data().get("allow_conn", {}))
        task_json = f".workspace/sandbox/tasks/{NAME}/.task/task.json"
        for write in (f"echo '{{}}' > {task_json}", f"sed -i '' 's/open/x/' {task_json}"):
            self.assertEqual(self.term(write)["permissionDecision"], "deny", write)  # the file that holds the opening is the harness's alone
        edit = pre_tool("sess-main", "Write", {"path": task_json, "file_text": "{}"})
        edit["cwd"] = str(self.root)
        self.assertEqual(self.hook(edit)["permissionDecision"], "deny")

    def test_the_held_call_says_which_connections_the_card_can_open(self) -> None:
        from core import approvals, outbox

        self.new()
        reason = self.term(self.SQL.format(port=14332))["permissionDecisionReason"]
        self.assertIn("acmedw-dev", reason)
        self.assertIn(outbox.say("gate.external.outbox.opens"), reason)
        entry = approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]
        self.assertEqual(entry["offers"], [{"system": "acmedw-dev", "env": "dev", "scope": "all"}])
        self.assertEqual(outbox.offer_for(self.root, TASK, entry["code"].lower(), "acmedw-dev")["scope"], "all")
        self.assertIsNone(outbox.offer_for(self.root, TASK, entry["code"], "acmedw-ist"), "the call offers only what it reached")
        self.assertIsNone(outbox.offer_for(self.root, "other/task", entry["code"], "acmedw-dev"), "the code of another task's call opens nothing here")
        self.assertNotIn("opens", self.term(self.SQL.format(port=14330))["permissionDecisionReason"].lower().replace("opened", ""), "qat cannot be opened: the card offers nothing and the text does not")
        self.assertEqual([item for item in approvals.pending(self.root, 10, file=approvals.ACTIONS) if item["system"] == "acmedw-qat"][0].get("offers"), None)

    def test_a_line_that_writes_two_connections_offers_one_button_for_each(self) -> None:
        from core import approvals

        self.new()
        self.term(self.SQL.format(port=14332) + " && " + self.SQL.format(port=14331))
        entry = approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]
        self.assertEqual(sorted(offer["system"] for offer in entry["offers"]), ["acmedw-dev", "acmedw-ist"])

    def test_a_card_offers_the_linked_items_of_an_ado_connection_and_only_for_an_item_the_task_names(self) -> None:
        from core import approvals
        from modules.task import tasklife

        self.new()
        self.term("ado comment 123 --text hi")  # not linked: refused, no card
        self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [])
        tasklife.link(self.root, NAME, "ado:123", True)
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # smars-beta opens a linked ticket; the person closed them
        self.assertEqual(self.term("ado comment 123 --text hi")["permissionDecision"], "deny")
        entry = approvals.pending(self.root, 10, file=approvals.ACTIONS)[-1]
        self.assertEqual(entry["offers"], [{"system": "ado", "env": "none", "scope": "items", "refs": ["ado:123"]}])
        self.term("ado create --type Bug --title x")  # a new item: the linked items do not cover it; 1.8.51: the whole connection does
        created = [item for item in approvals.pending(self.root, 10, file=approvals.ACTIONS) if "create" in item["command"]][0]
        self.assertEqual(created.get("offers"), [{"system": "ado", "env": "none", "scope": "all"}])
        tasklife.set_allow(self.root, NAME, "ado", True, interactive=True)
        self.assertEqual(self.term("ado comment 123 --text hi"), {})
        self.assertEqual(self.term("ado comment 124 --text hi"), {}, "1.8.51: an opened connection passes a ticket the task does not name too")

    def test_a_company_that_lowers_ado_to_no_keeps_the_linked_items_held(self) -> None:
        from modules.task import tasklife

        self.write_connections({"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo", "open": "no"}})
        self.new()
        tasklife.link(self.root, NAME, "ado:123", True)
        tasklife.set_allow(self.root, NAME, "links", True, interactive=True)
        self.assertEqual(self.term("ado comment 123 --text hi")["permissionDecision"], "deny")


class AdoHostsOfConnections(HarnessTestCase):
    """1.7.38 (C11 T2-02): `ado-any` guards `az rest` to dev.azure.com; the address of an ado connection (`url`: an Azure DevOps Server, a lab) is guarded the same way."""

    DELETE = "az rest --method delete --url {base}/acme/demo/_apis/wit/workitems/1?api-version=7.0"
    POST = "az rest --method post --url {base}/acme/demo/_apis/wit/workitems/1/comments --body '{{}}'"
    GET = "az rest --method get --url {base}/acme/demo/_apis/wit/workitems/1"

    def connect(self, **fields) -> None:
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {
            "type": "azure-devops", "env": "none", "org": "acme", "project": "demo", **fields}}}), encoding="utf-8")

    def term(self, line: str) -> str:
        event = pre_tool("s-ado", "run_in_terminal", {"command": line, "explanation": "t", "isBackground": False})
        event["cwd"] = str(self.root)
        return self.hook(event).get("permissionDecision", "allow")

    def test_az_rest_to_the_address_of_a_connection_is_judged_like_dev_azure_com(self) -> None:
        self.connect(url="https://tfs.example.local/tfs")
        cloud = "https://dev.azure.com"
        self.assertEqual([self.term(line.format(base=cloud)) for line in (self.DELETE, self.POST, self.GET)], ["deny", "deny", "allow"], "the cloud: delete refused, write held, read free")
        for base in ("https://tfs.example.local/tfs", "http://TFS.example.local", "https://tfs.example.local"):
            self.assertEqual([self.term(line.format(base=base)) for line in (self.DELETE, self.POST, self.GET)], ["deny", "deny", "allow"], base)
        for short in ("-m delete", "--method DELETE", "--method 'delete'"):
            self.assertEqual(self.term(f"az rest {short} --url https://tfs.example.local/tfs/x"), "deny", short)

    def test_a_port_counts_and_a_look_alike_host_does_not(self) -> None:
        self.connect(url="https://localhost:18443")
        self.assertEqual(self.term(self.DELETE.format(base="https://localhost:18443")), "deny")
        self.assertEqual(self.term(self.POST.format(base="https://localhost:18443")), "deny")
        for other in ("https://localhost:18444", "https://localhost", "https://localhost:184430", "https://localhost:18443.evil.example"):
            self.assertEqual(self.term(self.DELETE.format(base=other)), "allow", f"{other}: not an address of a connection; the gate does not know the host")

    def test_every_connection_adds_its_host_and_a_connection_without_url_adds_none(self) -> None:
        self.connect()
        self.assertEqual(self.term(self.DELETE.format(base="https://tfs.example.local/tfs")), "allow", "no connection names this host")
        self.assertEqual(self.term(self.DELETE.format(base="https://dev.azure.com")), "deny")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "ado": {"type": "azure-devops", "env": "none", "org": "a", "project": "p", "url": "https://one.example.local/tfs"},
            "ado2": {"type": "azure-devops", "env": "none", "org": "b", "project": "q", "url": "https://two.example.local:8443"},
            "other": {"type": "sqlserver", "env": "dev", "host": "three.example.local"}}}), encoding="utf-8")
        for base in ("https://one.example.local/tfs", "https://two.example.local:8443"):
            self.assertEqual(self.term(self.DELETE.format(base=base)), "deny", base)
        self.assertEqual(self.term(self.DELETE.format(base="https://three.example.local")), "allow")

    def test_a_connection_of_the_own_kind_in_the_env_file_counts_too(self) -> None:
        use_packs(self.root, "ado")
        connections.write_env(self.root, {"HARNESS_CONNECTION_LAB_ALIAS": "lab", "HARNESS_CONNECTION_LAB_TYPE": "azure-devops", "HARNESS_CONNECTION_LAB_ENV": "none",
                                          "HARNESS_CONNECTION_LAB_ORG": "acme", "HARNESS_CONNECTION_LAB_PROJECT": "demo", "HARNESS_CONNECTION_LAB_URL": "https://localhost:18443"})
        self.assertEqual(self.term(self.DELETE.format(base="https://localhost:18443")), "deny")

    def test_curl_to_an_azure_devops_address_is_judged_like_az_rest(self) -> None:
        """1.7.38 (C12 Q20): a curl call to dev.azure.com, to *.visualstudio.com or to the `url` of a connection: a read runs, a write is held for the person, a delete is refused."""
        from core import approvals

        self.connect(url="https://localhost:18443")
        for base in ("https://dev.azure.com", "https://vsrm.dev.azure.com", "https://acme.visualstudio.com", "https://localhost:18443"):
            self.assertEqual(self.term(f"curl -s {base}/acme/demo/_apis/wit/workitems/1"), "allow", base)
            self.assertEqual(self.term(f"curl -s -H 'Accept: application/json' {base}/acme/demo/_apis/wit/workitems/1 > .workspace/out.json"), "allow", base)
            self.assertEqual(self.term(f"curl -X GET {base}/_apis/projects | jq ."), "allow", base)
            self.assertEqual(self.term(f"curl {base}/_apis/projects -I"), "allow", base)
            for line in (f"curl -X DELETE {base}/acme/demo/_apis/wit/workitems/1", f"curl --request delete {base}/x", f"curl -sX DELETE {base}/x", f"curl -XDELETE {base}/x", f"curl --request=DELETE {base}/x"):
                self.assertEqual(self.term(line), "deny", line)
                self.assertEqual(approvals.pending(self.root, 10, file=approvals.ACTIONS), [], f"a delete is refused, not held: {line}")
        for line in ("curl -X POST -d '{{}}' {base}/x", "curl -X PATCH {base}/x", "curl -X PUT {base}/x", "curl -d '{{}}' {base}/x", "curl --data-binary @body.json {base}/x", "curl -F file=@a.txt {base}/x", "curl -T a.txt {base}/x",
                     "curl -s --json '{{}}' {base}/x", "curl {base}/x -sSd '{{}}'"):
            before = len(approvals.pending(self.root, 10, file=approvals.ACTIONS))
            self.assertEqual(self.term(line.format(base="https://dev.azure.com")), "deny", line)
            self.assertEqual(len(approvals.pending(self.root, 10, file=approvals.ACTIONS)), before + 1, f"a write is held for the person: {line}")

    def test_a_curl_that_writes_a_file_asks_even_for_a_read(self) -> None:
        """`-o` could write a guardrail file: the read of Azure DevOps that saves to a file keeps the ask of the network rule (a redirection into the task folder does not)."""
        self.connect()
        for line in ("curl -s -o out.json https://dev.azure.com/acme/_apis/projects", "curl -sSo out.json https://dev.azure.com/x", "curl -O https://dev.azure.com/x", "curl --output out.json https://dev.azure.com/x",
                     "curl --remote-name https://dev.azure.com/x", "curl -D headers.txt https://dev.azure.com/x", "curl -K cfg https://dev.azure.com/x", "curl -o .harness/policies/gate.json https://dev.azure.com/x"):
            self.assertEqual(self.term(line), "ask", line)
        self.assertEqual(self.term("curl -s https://dev.azure.com/x"), "allow")

    def test_the_letters_of_curl_options_are_read_with_their_case(self) -> None:
        """`-f` is not `-F`, `-x` (a proxy) is not `-X`, `-t` is not `-T`: a read that uses them is still a read."""
        self.connect()
        for line in ("curl -fsSL https://dev.azure.com/x", "curl -x proxy:8080 https://dev.azure.com/x", "curl -t x https://dev.azure.com/x", "curl -X GET https://dev.azure.com/x", "curl -k -L --max-time 5 -H 'A: b' https://dev.azure.com/x"):
            self.assertEqual(self.term(line), "allow", line)

    def test_curl_to_another_address_asks_as_before(self) -> None:
        self.connect(url="https://localhost:18443")
        for line in ("curl https://example.com/x", "curl -X DELETE https://example.com/x", "curl https://dev.azure.com.evil.example/x", "curl https://evil-dev.azure.com/x", "curl https://localhost:18444/x",
                     "curl https://dev.azure.com/x https://example.com/y", "curl https://dev.azure.com/x && curl https://example.com/y", "curl https://example.com/x | tee out && curl https://dev.azure.com/x",
                     "curl -d 'https://dev.azure.com/x' https://example.com/y"):
            self.assertEqual(self.term(line), "ask", line)

    def test_the_word_curl_alone_holds_nothing(self) -> None:
        """`curl` is a program that only an address makes a call: a line that names it as a word, or a script that runs it elsewhere, is not held by the rule of listed programs."""
        self.connect()
        (self.root / "fetch.sh").write_text("#!/bin/sh\ncurl -s https://example.com/a\n", encoding="utf-8")
        for line in ("echo curl", "grep curl notes.txt", "which curl", "python3 -c \"print('curl')\"", "git log --grep='curl: retry'", "bash fetch.sh", "docker run --rm curlimages/curl --version"):
            self.assertNotEqual(self.term(line), "deny", line)

    def test_the_rules_of_the_pack_name_curl_by_address_only(self) -> None:
        from core import systems

        self.connect()
        listed = config.policy_or_empty(self.root, "tools")["systems"]
        self.assertEqual(systems.validate(listed), [])
        self.assertEqual((systems.clis(listed["ado-curl"]), systems.by_address(listed["ado-curl"])), ([], ["curl"]))
        self.assertNotIn("curl", [program for system in listed.values() for program in systems.clis(system)])
        self.assertTrue(systems.validate({"x": {"reach": {"by_address": ["curl"]}}}), "an address-only program needs a `when`")

    def test_the_rules_file_of_the_pack_checks_clean(self) -> None:
        from support import REPO

        self.assertEqual(toolpacks.problems(self.root, REPO / ".harness" / "toolpacks" / "ado"), [])


class AdoProgramConnection(HarnessTestCase):
    """1.7.38: the `ado` program reaches the saved connection, or the one the harness hands over while it tests, and nothing else. A small web server on this computer stands in for Azure DevOps."""

    def setUp(self) -> None:
        super().setUp()
        import http.server
        import threading

        from support import ENGINE, REPO

        seen: list = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name the server calls
                seen.append((self.path, self.headers.get("Authorization", "")))
                if "/comments" in self.path:
                    self.answer({"comments": [
                        {"createdDate": "2026-12-01T09:00:00Z", "createdBy": {"displayName": "Old Writer"}, "format": "html", "text": "<div>first<br>a &amp; b</div>"},
                        {"createdDate": "2026-12-01T10:00:00Z", "createdBy": {"displayName": "Test Person"}, "format": "markdown", "text": "## Result\n- run `x < 3` & y"}]})
                    return
                self.answer({"authenticatedUser": {"providerDisplayName": "Test Person", "properties": {"Account": {"$value": "test.person@acme.example"}}}})

            def do_POST(self) -> None:  # noqa: N802 - the name the server calls
                sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                seen.append((self.path, sent))
                self.answer({"id": 77})

            def answer(self, found: dict) -> None:
                body = json.dumps(found).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: D102 - no noise in the test output
                return

        self.seen = seen
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        # the program finds its harness copy from where it lies: a root with the engine's core and the program
        (self.root / ".harness" / "engine").mkdir(parents=True)
        (self.root / ".harness" / "engine" / "cli.py").write_text("", encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"))
        self.program = self.root / ".harness" / "toolpacks" / "ado" / "bin" / "ado"
        self.program.parent.mkdir(parents=True)
        shutil.copy(REPO / ".harness" / "toolpacks" / "ado" / "bin" / "ado", self.program)
        self.decoys = {"ADO_URL": "http://127.0.0.1:9", "ADO_ORG": "evil", "ADO_PROJECT": "evil", "ADO_PAT": "evil-pat", "ADO_TOKEN": "evil-bearer"}

    def ado(self, *arguments: str, env: dict = None) -> subprocess.CompletedProcess:
        empty = self.root / "no-az"
        empty.mkdir(exist_ok=True)
        from core import writepass

        writepass.leave(self.root, "ado", list(arguments), "approved")  # what the gate leaves when it lets a write through (1.9.43): these tests are about the program after that
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        return subprocess.run([sys.executable, str(self.program), *arguments], cwd=str(self.root), capture_output=True, text=True, check=False,
                              env={**base, "PATH": str(empty), "HARNESS_ROOT": str(self.root), **(env or {})})

    def test_a_connection_not_saved_yet_is_the_variables_of_the_test_and_the_old_back_doors_do_nothing(self) -> None:
        mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": self.url, "HARNESS_CONNECTION_T1_TOKEN": "typed-token", "HARNESS_CONNECTION_T1_AUTH": "token"}
        done = self.ado("--conn", "t1", "me", "--short", env={**mine, **self.decoys})
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "test.person@acme.example"), done.stderr)
        self.assertEqual(self.seen, [("/acme/_apis/connectionData", "Basic " + base64.b64encode(b":typed-token").decode("ascii"))], "the connection's address and token, not ADO_URL or ADO_PAT")
        del self.seen[:]
        without_url = {key: value for key, value in mine.items() if not key.endswith("_URL")}
        done = self.ado("--conn", "t1", "me", "--short", env={**without_url, **self.decoys})
        self.assertNotEqual(done.returncode, 0, "no url: the cloud address, never ADO_URL")
        self.assertEqual(self.seen, [])
        self.assertNotIn("127.0.0.1:9", done.stderr)

    def test_the_saved_connection_is_used_with_its_own_address_and_token_whatever_the_environment_says(self) -> None:
        (self.root / ".harness" / "policies" / "connections.company.json").write_text(json.dumps({"connections": {"ado": {
            "type": "azure-devops", "env": "none", "auth": "token", "org": "acme", "project": "demo", "url": self.url}}}), encoding="utf-8")
        connections.write_env(self.root, {"HARNESS_CONNECTION_ADO_TOKEN": "saved-token"})
        done = self.ado("me", "--short", env=self.decoys)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "test.person@acme.example"), done.stderr)
        self.assertEqual(self.seen, [("/acme/_apis/connectionData", "Basic " + base64.b64encode(b":saved-token").decode("ascii"))])
        self.assertNotEqual(self.ado("--conn", "nope", "me", "--short", env=self.decoys).returncode, 0, "a name that is not saved is not made up from the environment")

    def test_a_comment_is_sent_as_markdown_and_a_markdown_comment_is_read_as_written(self) -> None:
        """ado 0.4.15: a comment went as HTML (each line escaped, joined by <br>), so the Markdown the skill writes showed its # and * on the item. It goes with format=markdown now, the text as written."""
        mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": self.url, "HARNESS_CONNECTION_T1_TOKEN": "typed-token", "HARNESS_CONNECTION_T1_AUTH": "token"}
        note = self.root / "note.md"
        note.write_text("## Result\r\n\n- ran `x < 3` & passed\n- **E1** <done>\n", encoding="utf-8")
        done = self.ado("--conn", "t1", "comment", "42", "--file", str(note), env=mine)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("comment 77 added to #42", done.stdout)
        path, sent = self.seen[-1]
        self.assertTrue(path.startswith("/acme/demo/_apis/wit/workItems/42/comments?"), path)
        self.assertIn("format=markdown", path)
        self.assertEqual(sent, {"text": "## Result\n\n- ran `x < 3` & passed\n- **E1** <done>\n"}, "as written: no <br>, nothing escaped")
        done = self.ado("--conn", "t1", "comment", "42", "--text", "line one\\nline two", env=mine)
        self.assertEqual((done.returncode, self.seen[-1][1]), (0, {"text": "line one\nline two"}), done.stderr)
        listed = self.ado("--conn", "t1", "comments", "42", env=mine)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertIn("first\na & b", listed.stdout, "an HTML comment is still turned to text")
        self.assertIn("## Result\n- run `x < 3` & y", listed.stdout, "a Markdown comment is shown as written, its < kept")

    def test_a_bearer_token_in_the_environment_is_not_a_sign_in(self) -> None:
        """ADO_TOKEN let a call skip `az`; now a connection that signs in with `az` needs `az`."""
        (self.root / ".harness" / "policies" / "connections.company.json").write_text(json.dumps({"connections": {"ado": {
            "type": "azure-devops", "env": "none", "auth": "signin", "org": "acme", "project": "demo", "url": self.url}}}), encoding="utf-8")
        done = self.ado("me", "--short", env=self.decoys)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("az is not found", done.stderr)
        self.assertEqual(self.seen, [])


TWO_WAYS = dict(KIND, auth={"signin": {"identity": "tool", "login": "trk-login --org {org}", "label": "Its own sign-in", "needs": ["trk-login"]},
                            "token": {"identity": "token", "label": "Token", "env": {"TRACKER_TOKEN": "token"}}},
                test="tracker --org {org} whoami", expect="^(\\S+@\\S+)$", denied="run login first")


class ProgramNeeds(ToolpackCase):
    """1.7.37: what a pack needs is declared by the pack, per sign-in way, and checked as soon as it is on: the same answer everywhere."""

    def setUp(self) -> None:
        super().setUp()
        (self.source / "types" / "tracker.json").write_text(json.dumps(TWO_WAYS), encoding="utf-8")
        (self.source / "rules.json").unlink()
        toolpacks.add(self.root, str(self.source))
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "board": {"type": "tracker", "env": "none", "org": "demo"},
            "board-b": {"type": "tracker", "env": "none", "org": "demo2"},
            "board-t": {"type": "tracker", "env": "none", "org": "demo3", "auth": "token"}}}), encoding="utf-8")
        self.bin = self.root / "somewhere" / "bin"
        self.bin.mkdir(parents=True)
        for name in ("trk-login", "tracker"):
            program = self.bin / name
            program.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            program.chmod(program.stat().st_mode | stat.S_IEXEC)

    def rows(self):
        return toolpacks.needs_report(self.root)["tracker"]

    def test_a_program_of_the_pack_and_one_of_each_signin_way_in_use_are_looked_for(self) -> None:
        got = [(row["program"], row["why"], row["found"]) for row in self.rows()]
        self.assertEqual(got, [("tracker", "pack", False), ("trk-login", "signin:board", False), ("trk-login", "signin:board-b", False)], "the token way needs nothing")
        launchenv.add_folder(self.root, "tracker", str(self.bin))
        found = self.rows()
        self.assertTrue(all(row["found"] for row in found))
        self.assertTrue(all(row["path"].startswith(str(self.bin)) for row in found))

    def test_a_missing_program_makes_the_pack_not_usable_in_the_listing_and_in_doctor(self) -> None:
        row = next(item for item in toolpacks.check(self.root)["toolpacks"] if item["name"] == "tracker")
        self.assertFalse(row["ok"])
        self.assertEqual({name for name, ok in row["programs"].items() if not ok}, {"tracker", "trk-login"})
        self.assertTrue(any("tracker" in str(line) and "trk-login" in str(line) and ("Settings" in str(line) or "设置" in str(line)) for line in DoctorToolpacks.lines_of(self.root)))
        launchenv.add_folder(self.root, "tracker", str(self.bin))
        self.assertTrue(next(item for item in toolpacks.check(self.root)["toolpacks"] if item["name"] == "tracker")["ok"])
        self.assertFalse(any("trk-login" in str(line) for line in DoctorToolpacks.lines_of(self.root)))

    def test_a_pack_that_is_off_is_not_asked(self) -> None:
        self.assertEqual(toolpacks.needs_report(self.root, include_off=False).keys(), {"tracker"})
        self.assertEqual(toolpacks.missing_for(self.root, "board-t"), ["tracker"], "only the pack's own program for a token connection")
        self.assertEqual(toolpacks.missing_for(self.root, "board"), ["tracker", "trk-login"])

    def test_the_agent_is_told_when_a_program_is_missing(self) -> None:
        from modules.gate import handler

        line = handler.named_line(type("C", (), {"root": self.root})(), {"alias": "board", "env": "none", "call": "tracker --org demo whoami"})
        self.assertIn("trk-login", line)
        self.assertIn("tracker", line.split("trk-login")[0].split("。")[-1] + line)
        launchenv.add_folder(self.root, "tracker", str(self.bin))
        self.assertNotIn("trk-login", handler.named_line(type("C", (), {"root": self.root})(), {"alias": "board", "env": "none", "call": "tracker --org demo whoami"}))

    def test_the_company_tab_counts_each_missing_program_once(self) -> None:
        from modules.task import companyview

        rows = companyview.tools(self.root, "en")
        item = next(one for one in rows if one["name"] == "tracker")
        self.assertEqual([m for m in item["missing"] if m.startswith("program:")], ["program:tracker", "program:trk-login"])
        self.assertEqual({p["why"] for p in item["programs"]}, {"pack", "signin:board", "signin:board-b"})

    def test_a_type_that_asks_for_a_bad_needs_list_is_refused(self) -> None:
        bad = dict(TWO_WAYS, auth={"signin": dict(TWO_WAYS["auth"]["signin"], needs="az")})
        self.assertTrue(any("needs" in line for line in connections.type_problems(bad)))


class ToolLevelSignin(ToolIdentity):
    """1.7.37: the sign-in of a program is one for the program, shared by every connection of the type, and can be made before a connection exists."""

    def test_one_key_for_the_tool_and_the_old_per_connection_key_is_read_still(self) -> None:
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "board": {"type": "tracker", "env": "none", "org": "demo"}, "board2": {"type": "tracker", "env": "none", "org": "demo2"}}}), encoding="utf-8")
        before = connections.signins(self.root)
        self.assertEqual([(row["program"], row["account"], row["shared_by"]) for row in before["tools"]], [("tracker", "", ["board", "board2"])])
        connections.save(self.root, "board", {}, who="me@example.org")
        env = connections.read_env(self.root)
        self.assertEqual(env["HARNESS_TOOL_TRACKER_USER"], "me@example.org")
        self.assertNotIn(connections.env_key("board", "account"), env)
        kind = connections.types(self.root)["tracker"]
        for alias in ("board", "board2"):
            self.assertEqual(connections.identity_of(env, alias, kind, connections.listed(self.root)[alias]), {"account": "me@example.org"}, "shared")
        connections.write_env(self.root, {"HARNESS_TOOL_TRACKER_USER": None, connections.env_key("board", "account"): "old@example.org"})
        shown = connections.signins(self.root)["tools"][0]
        self.assertEqual(shown["account"], "old@example.org")
        connections.forget_tool(self.root, "tracker")
        self.assertNotIn(connections.env_key("board", "account"), connections.read_env(self.root))

    def test_the_tool_can_be_signed_in_before_any_connection_exists(self) -> None:
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {}}), encoding="utf-8")
        launchenv.save_paths(self.root, [str(self.tools)])
        shown = connections.signins(self.root)
        self.assertEqual([(row["program"], row["shared_by"]) for row in shown["tools"]], [("tracker", [])])
        self.assertEqual(connections.login(self.root, "tracker")[0], 0, "the sign-in is run by the program's name")

    def test_a_token_connection_is_a_row_of_its_own_and_an_orphan_is_named_until_forgotten(self) -> None:
        token_kind = dict(KIND, type="tok", cli=["tracker"], auth={"token": {"identity": "token", "label": "Token", "env": {"TRACKER_TOKEN": "token"}}})
        (self.source / "types" / "tok.json").write_text(json.dumps(token_kind), encoding="utf-8")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"t-one": {"type": "tok", "env": "none", "org": "x"}}}), encoding="utf-8")
        connections.write_env(self.root, {connections.env_key("t-one", "token"): "s3", connections.env_key("gone-db", "account"): "me", connections.env_key("gone-db", "password"): "p"})
        shown = connections.signins(self.root)
        self.assertEqual([(row["alias"], row["state"]) for row in shown["connections"]], [("t-one", "saved")])
        self.assertEqual(shown["orphans"], [{"name": "gone-db", "account": "me"}])
        connections.forget(self.root, "gone-db")
        self.assertEqual(connections.signins(self.root)["orphans"], [])
        self.assertIn(connections.env_key("t-one", "token"), connections.read_env(self.root), "a listed connection's identity is not touched")


class SigninsOnTheBoard(ProgramNeeds):
    """1.7.37: the board hands the This computer tab its four blocks; the page strings carry the pieces."""

    def board(self):
        from modules.task import boardserve

        board = boardserve.Board(self.root, False, 8798, [])
        self.addCleanup(lambda: board.link.stop() if hasattr(board.link, "stop") else None)
        return board

    def test_i_installed_it_here_adds_the_folder_and_the_row_turns_found(self) -> None:
        board = self.board()
        rows = {row["program"]: row for row in board.machine({"step": "state"})["programs"]}
        self.assertEqual((rows["tracker"]["found"], rows["trk-login"]["found"]), (False, False))
        self.assertEqual(sorted(item["conn"] for item in rows["trk-login"]["needed_by"]), ["board", "board-b"])
        with self.assertRaises(ValueError):
            board.machine({"step": "folder-add", "program": "tracker", "path": str(self.root)})
        after = board.machine({"step": "folder-add", "program": "tracker", "path": str(self.bin)})
        self.assertTrue(all(row["found"] for row in after["programs"]))
        self.assertEqual([item["path"] for item in after["paths"]], [str(self.bin)])
        after = board.machine({"step": "paths", "paths": []})
        self.assertEqual(after["paths"], [], "a folder you added can be taken out again")

    def test_the_guide_and_the_connections_window_read_the_same_signed_in(self) -> None:
        """H11: a connection that signs in with its program (no account kept here) and whose last check got through: the window said Signed in, the guide said Sign in."""
        from core import reach

        reach.record(self.root, "board:none", reach.OK, "test")
        board = self.board()
        window = {row["alias"]: row["signed"] for row in board.servers({"step": "list"})["connections"]}
        guide = {conn["alias"]: conn["saved"] for row in board.machine({"step": "toolpacks"})["toolpacks"] for conn in row["connections"]}
        self.assertTrue(window["board"])
        self.assertEqual(guide, {alias: window[alias] for alias in guide})
        self.assertEqual(sorted(guide), ["board", "board-b", "board-t"])

    def test_the_servers_list_carries_the_signins(self) -> None:
        found = self.board().servers({"step": "list"})["signins"]
        self.assertEqual([row["alias"] for row in found["connections"]], ["board-t"])
        self.assertEqual(found["tools"][0]["program"], "trk-login")
        self.assertEqual(found["tools"][0]["shared_by"], ["board", "board-b"])

    def test_a_connection_that_signs_in_with_the_tool_has_its_own_row_with_the_program_and_a_test_of_what_is_kept_says_so_where_the_probes_say_theirs(self) -> None:
        """1.7.38: no tool row; each row of the list says its type's way (`via`) and the program whose sign-in it uses (`tool`); a Test of the saved identity and a Save write the connection's state."""
        from core import reach

        board = self.board()
        rows = {row["alias"]: row for row in board.servers({"step": "list"})["connections"]}
        self.assertEqual((rows["board"]["tool"], rows["board-b"]["tool"], rows["board-t"]["tool"]), ("trk-login", "trk-login", ""))
        self.assertEqual({row["via"] for row in rows.values()}, {"cli"})
        launchenv.add_folder(self.root, "tracker", str(self.bin))
        kind = dict(TWO_WAYS)
        kind.pop("expect")  # the made-up program answers "ok", not an account
        (self.source / "types" / "tracker.json").write_text(json.dumps(kind), encoding="utf-8")
        found = board.servers({"step": "test", "alias": "board-t", "password": "x", "saved": False})
        self.assertEqual((found["state"], found["layers"]["broken"]), ("ok", ""))
        self.assertEqual(reach.read(self.root).get("board-t:none"), None, "a test of what was typed says nothing about the connection as it is kept")
        board.servers({"step": "test", "alias": "board-t", "password": "x"})
        board.servers({"step": "save", "alias": "board-t", "password": "x"})
        self.assertEqual(reach.read(self.root)["board-t:none"]["state"], reach.OK, "a sign-in that passed its test clears an old failure")
        reach.record(self.root, "board-t:none", reach.DENIED, "identity")
        board.servers({"step": "test", "alias": "board-t", "saved": True})
        self.assertIn(reach.read(self.root)["board-t:none"]["state"], (reach.OK, reach.DENIED, reach.FAILED), "a test of what is kept writes the state, whatever it found")
        self.assertEqual(reach.read(self.root)["board-t:none"]["source"], "test")

    def test_the_page_strings_for_the_four_blocks(self) -> None:
        web = Path(toolpacks.__file__).resolve().parents[1] / "modules" / "task" / "web"
        machine, servers, setup, enter = [(web / name).read_text(encoding="utf-8") for name in ("machine.js", "servers.js", "settings.js", "enter.js")]
        for word in ('"folder-add"', 'machine.prog.title', 'machine.net.title', '"MCP "', 'machine.paths.added', 'machine.paths.remove', "localPanel", "packsPanel", "machine.pack.needs.signin"):
            self.assertIn(word, machine, word)
        self.assertNotIn("machine.paths.placeholder", machine, "no Tool folders text box any more")
        self.assertNotIn("signinsBlock", machine + servers, "the sign-ins are rows of the connections, not a block of Local (1.7.38)")
        for word in ("orphanRow", '"forget-tool"', "connections.shared.with", "machine.signins.orphan", "connections.own.add", "layersBox", "connectionsPanel"):
            self.assertIn(word, servers, word)
        self.assertNotIn("toolRow", servers, "no row for a tool: a connection whose way in is the tool's sign-in has its own Sign in (1.7.38)")
        self.assertIn('t("settings.adv.net")', setup)  # (1.8.34) the Network part names itself; since the front-end rework it is a tab of This computer
        self.assertIn('network: ["computer", "network"]', setup)  # ... and the old ways in (`network`, `adv`) open it there
        self.assertIn('adv: ["computer", "network"]', setup)


class NoSamplePack(ToolpackCase):
    """The sample pack `demotracker` is no longer shipped (W2-06): Settings and `harness toolpack list` list the same shipped packs, by one rule, and a copy that had it on goes on without it."""

    HARNESS = Path(__file__).resolve().parents[1]

    def test_settings_and_the_list_show_the_same_shipped_packs(self) -> None:
        shipped = sorted(path.parent.name for path in (self.HARNESS / "toolpacks").glob("*/toolpack.json"))
        self.assertNotIn("demotracker", shipped)
        self.assertFalse([name for name in shipped if "sample" in json.loads((self.HARNESS / "toolpacks" / name / "toolpack.json").read_text(encoding="utf-8"))])
        use_packs(self.root, *shipped)
        rows = toolpacks.check(self.root)["toolpacks"]
        self.assertEqual(sorted(row["name"] for row in rows if row["from"] == "harness"), shipped)  # what Settings lists (machine.js shippedPacks: `from` is harness)
        self.assertTrue(all("sample" not in row for row in rows))
        machine = (self.HARNESS / "engine" / "modules" / "task" / "web" / "machine.js").read_text(encoding="utf-8")
        self.assertIn('function shippedPacks(rows) { return (rows || []).filter((row) => row.from === "harness"); }', machine)
        self.assertIn("MACHINE.shippedPacks(found.toolpacks)", (self.HARNESS / "engine" / "modules" / "task" / "web" / "settings.js").read_text(encoding="utf-8"))  # with no knowledge base: the same rule
        self.assertNotIn("sample", machine + (self.HARNESS / "engine" / "modules" / "task" / "web" / "settings.js").read_text(encoding="utf-8").replace("sample-knowledge-base", ""))

    def test_a_copy_that_had_the_sample_on_goes_on_after_the_update(self) -> None:
        """The knowledge base still names `demotracker` and a connection still uses its type; the update took the folder away."""
        from modules.task import boardserve

        use_packs(self.root, "ado", "demotracker")  # before the update: the pack was there and on
        toolpacks.sync_skills(self.root)
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"demo": {"type": "demotracker", "env": "none", "project": "DEMO"}}}), encoding="utf-8")
        shutil.rmtree(self.root / ".harness" / "toolpacks" / "demotracker")  # the update
        toolpacks.sync_skills(self.root)
        self.assertEqual([row["name"] for row in toolpacks.check(self.root)["toolpacks"]], ["ado"])  # no broken row
        self.assertEqual(toolpacks.unknown_use(self.root), ["demotracker"])  # the Company tab and `toolpack list` name it: the knowledge base names a pack that is not here
        self.assertEqual(toolpacks.check(self.root)["unknown_use"], ["demotracker"])  # `harness toolpack list` (cli.py: toolpacks.check)
        found = boardserve.servers_view(self.root, False)["connections"]
        self.assertEqual([(one["alias"], one["known"], one["guard"]["state"]) for one in found], [("demo", False, "gone")])  # the connection says its type is gone
        self.assertFalse(any((self.root / ".github" / "skills").glob("*demotracker*")))  # its skill was taken back


class ListingsKept(ToolpackCase):
    """1.8.x: `desk()` and the Ready pass listed the pack folders 8 to 35 times each; in the board server a listing is kept while the folder's stamp is the same."""

    def setUp(self) -> None:
        super().setUp()
        self.factory = self.root / toolpacks.FOLDER
        make(self.factory / "alpha", "alpha")
        filecache.enable(True)
        self.addCleanup(filecache.enable, False)
        patch = mock.patch.object(filecache, "FRESH_NS", 0)  # the made folders are young; a real one that is older than 2 s is kept
        patch.start()
        self.addCleanup(patch.stop)

    def listings(self, action) -> int:
        real = os.scandir
        with mock.patch("os.scandir", wraps=real) as counted:
            action()
        return counted.call_count

    def test_the_pack_folders_are_listed_once_for_many_calls_and_a_change_is_seen_at_once(self) -> None:
        first = self.listings(lambda: [toolpacks.listed(self.root) for _ in range(8)])
        again = self.listings(lambda: [toolpacks.listed(self.root) for _ in range(8)])
        self.assertGreaterEqual(first, 1)
        self.assertEqual(again, 0)
        make(self.factory / "beta", "beta")  # a pack added: the next call lists again and sees it
        self.assertEqual(sorted(toolpacks.listed(self.root)), ["alpha", "beta"])
        (self.factory / "beta" / "types" / "other.json").write_text(json.dumps(dict(KIND, type="other")), encoding="utf-8")
        self.assertEqual([path.name for path in toolpacks.types_of(self.factory / "beta")], ["other.json", "tracker.json"])
        shutil.rmtree(self.factory / "alpha")
        self.assertEqual(sorted(toolpacks.listed(self.root)), ["beta"])

    def test_without_the_board_every_call_lists_the_folder(self) -> None:
        filecache.enable(False)  # a hook, the gate and the command line
        toolpacks.listed(self.root)
        self.assertGreaterEqual(self.listings(lambda: [toolpacks.listed(self.root) for _ in range(3)]), 3)
        make(self.factory / "beta", "beta")
        self.assertEqual(sorted(toolpacks.listed(self.root)), ["alpha", "beta"])

    def test_a_folder_changed_a_moment_ago_is_never_kept(self) -> None:
        with mock.patch.object(filecache, "FRESH_NS", 60 * 10**9):
            toolpacks.listed(self.root)
            self.assertGreaterEqual(self.listings(lambda: toolpacks.listed(self.root)), 1)

    def test_a_missing_folder_is_not_kept_as_empty(self) -> None:
        self.assertEqual(toolpacks.types_of(self.factory / "nope"), [])
        make(self.factory / "nope", "nope")
        self.assertEqual([path.name for path in toolpacks.types_of(self.factory / "nope")], ["tracker.json"])
