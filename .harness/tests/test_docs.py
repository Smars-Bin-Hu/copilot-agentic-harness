"""README, docs/ and the short commands (B11, M4-11): the documents agree with the code.

Checks: every relative link has a target, no document points at `.local/`, every command a document shows exists (`--help`
runs), every policy field in the reference exists and every top-level field is documented, every hook event and contract is
listed, and the launcher scripts work.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from support import ENGINE, REPO
from test_targets import SYMLINKS

DOCUMENTS = [REPO / "README.md", *sorted((REPO / "docs").glob("*.md")), REPO / ".workspace" / "README.md"]
REFERENCE = REPO / "docs" / "04-reference.md"
LINK = re.compile(r"\]\(([^)\s]+)\)")
LOCAL_FOLDER = re.compile(r"(?<![~\w])\.local/")
SUBCOMMANDS = {"level", "request", "target", "logs", "eval", "brief", "attempt", "handoff", "admin"}
CLI = ENGINE / "cli.py"


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def spans(content: str) -> List[str]:
    """Code: every fenced block line and every inline `code` span."""
    found: List[str] = []
    fenced = False
    for line in content.splitlines():
        if line.strip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            found.append(line.strip())
        else:
            found.extend(re.findall(r"`([^`]+)`", line))
    return found


def command_words(span: str) -> List[str]:
    """The command (and sub-command) after `cli.py`, `<cli>` or `harness`, or []."""
    match = re.search(r"(?:\.harness[/\\]engine[/\\]cli\.py|<cli>|(?:^|[\s/\\])harness(?:\.cmd)?)\s+([a-z][a-z-]*)(?:\s+([a-z][a-z-]*))?", span)
    if not match:
        return []
    words = [match.group(1)]
    if match.group(2) and words[0] in SUBCOMMANDS:
        words.append(match.group(2))
    return words


def runs(words: List[str]) -> bool:
    done = subprocess.run([sys.executable, str(CLI), *words, "--help"], capture_output=True, text=True)
    return done.returncode == 0


def section(content: str, title: str) -> str:
    start = content.index(f"## {title}")
    nxt = re.search(r"^## ", content[start + 3:], re.M)
    return content[start: start + 3 + nxt.start()] if nxt else content[start:]


class LinkTests(unittest.TestCase):
    def test_every_relative_link_has_a_target(self) -> None:
        broken: List[str] = []
        for document in DOCUMENTS:
            for target in LINK.findall(text(document)):
                if re.match(r"^(?:[a-z]+:|#)", target):
                    continue
                path = target.split("#", 1)[0]
                if path and not (document.parent / path).exists():
                    broken.append(f"{document.relative_to(REPO)} -> {target}")
        self.assertEqual(broken, [])

    def test_documents_do_not_point_at_the_local_folder(self) -> None:
        for document in DOCUMENTS:
            with self.subTest(document.name):
                self.assertIsNone(LOCAL_FOLDER.search(text(document)))

    def test_the_readme_links_every_doc(self) -> None:
        readme = text(REPO / "README.md")
        for doc in (REPO / "docs").glob("*.md"):
            self.assertTrue(f"docs/{doc.name}" in readme, doc.name)

    def test_the_seventeen_docs_exist(self) -> None:  # 14: what is not supported (the hook-extension release); 15: the gate list (1.9.4); 16: features and pain points
        names = sorted(item.name for item in (REPO / "docs").glob("*.md"))
        self.assertEqual(len(names), 17, names)



class RequirementConfirmedTests(unittest.TestCase):
    """Only the person fills in the "用户确认" line of REQ.md. Every file that speaks of it says the same."""

    def test_no_file_tells_the_agent_to_fill_it_in(self) -> None:
        self.assertIn("Only the user may change the confirmation line of `REQ.md`", text(REPO / "AGENTS.md"))
        self.assertIn("the harness fills the confirmation line, the agent never does", text(REPO / "docs" / "02-features.md"))  # 1.9.7: the lesson that also said it is retired

    def test_the_reviewer_does_not_fail_a_task_over_it(self) -> None:
        self.assertIn("An empty confirmation line in `REQ.md` is not a finding", text(REPO / ".github" / "agents" / "reviewer.agent.md"))
        self.assertIn("the review package tells the reviewer to treat the requirement as \"to be confirmed\"", text(REPO / "AGENTS.md"))


    def test_grill_me_asks_for_one_confirmation_in_a_task_and_none_in_qa(self) -> None:
        """1.9.8 (the person): a chat "confirmed" before REQ.md made the person confirm twice (chat, then the card) and cost one more turn; a QA task asked for it with nothing to confirm."""
        skill = text(REPO / ".github" / "skills" / "generic-grill-me" / "SKILL.md")
        step = skill[skill.index("7. **"):skill.index("8. **")]
        self.assertIn("That card is the only confirmation: do not ask for \"confirmed\" in the chat as well.", step)
        self.assertIn("**In a `qa` task**: no checklist and no confirmation.", step)
        self.assertIn("**With no task**", step)  # only there the chat checklist stays
        self.assertNotIn("do not ask for \"confirmed\"", step.split("**With no task**")[1])


class ReadmeStructureTests(unittest.TestCase):
    def test_the_readme_introduces_gets_the_reader_started_and_points_at_the_docs(self) -> None:
        readme = text(REPO / "README.md")
        self.assertTrue(readme.startswith("# GitHub Copilot Agentic Harness on VS Code\n"))
        self.assertEqual(re.findall(r"^## (.+)$", readme, re.M), ["Copilot alone vs. with the harness", "See it", "Get started", "Ask, don't read", "How it fits", "What you must plug in", "All features", "Docs", "Directory layout", "License"])
        start = section(readme, "Get started")
        self.assertIn("`/harness-help`", start)
        self.assertTrue((REPO / ".github" / "skills" / "harness-help" / "SKILL.md").is_file())
        self.assertIn("**Build a knowledge base**", start)  # the wizard is kept in .harness/skills/, so it has no `/` command: the board's button or plain words start it
        self.assertTrue((REPO / ".harness" / "skills" / "harness-rookie-new-knowledgebase" / "SKILL.md").is_file())
        compare = section(readme, "Copilot alone vs. with the harness")  # 1.9.9 (the person): one table per side, more work and easier to use
        self.assertEqual(compare.count("| | Copilot in VS Code, out of the box | With the harness |"), 2)

    def test_every_readme_picture_exists_in_both_themes(self) -> None:
        readme = text(REPO / "README.md")
        pictures = set(re.findall(r'(?:src|srcset)="(docs/images/[^"]+)"', readme))
        self.assertGreater(len(pictures), 10)
        self.assertEqual(sorted(path for path in pictures if not (REPO / path).is_file()), [])
        for path in pictures:
            if "-light." in path:
                self.assertIn(path.replace("-light.", "-dark."), pictures, path)

    def test_the_readme_shows_the_version_of_the_registry(self) -> None:
        readme = text(REPO / "README.md")
        version = json.loads(text(REPO / ".harness" / "registry.json"))["version"]
        self.assertIn(f"badge/version-{version.replace('-', '--')}-", readme)  # shields.io writes a dash of the text as two
        self.assertIn(f"Version {version} ·", readme)
        self.assertIn(f"## {version} (", text(REPO / "docs" / "07-release-notes.md"))

    def test_the_readme_has_the_directory_tree_with_both_parts(self) -> None:
        readme = text(REPO / "README.md")
        tree = readme[readme.index("## Directory layout"):]
        for needle in ("knowledge-base/", "knowledgebase.instructions.md", ".harness/", "engine/", ".workspace/", "repos_root", "Outside the harness"):
            self.assertIn(needle, tree, needle)

    def test_the_knowledge_base_instructions_must_be_connected_and_are_not_hidden(self) -> None:
        readme = text(REPO / "README.md")
        self.assertIn("(.github/instructions/knowledgebase.instructions.md)", readme)
        self.assertIn("must be plugged in", readme[readme.index("## What you must plug in"):])
        configure = text(REPO / "docs" / "03-configure.md")
        self.assertIn("must be plugged in", section(configure, "Knowledge base"))
        self.assertTrue((REPO / ".github" / "instructions" / "knowledgebase.instructions.md").is_file())


class PathIndexTests(unittest.TestCase):
    """The path index is the agent's map. It lives outside the README, so finding a file does not load the introduction."""

    INDEX = REPO / ".harness" / "INDEX.md"

    def paths(self) -> List[str]:
        found = []
        for line in text(self.INDEX).splitlines():
            if line.startswith("| `"):
                found.append(re.match(r"\| `([^`]+)`", line).group(1))
        return found

    def test_every_indexed_path_exists(self) -> None:
        paths = self.paths()
        self.assertGreater(len(paths), 15)
        shipped_without = {"knowledge-base/"}  # the harness ships without it: the folder is made when a knowledge base is imported (C12 N1)
        self.assertEqual([path for path in paths if path not in shipped_without and not (REPO / path).exists()], [])

    def test_every_shipped_skill_and_harness_folder_is_indexed(self) -> None:
        index = text(self.INDEX)
        for place in (".github/skills", ".harness/skills"):  # (1.9.44) the skills of one task kind live in .harness/skills
            for skill in sorted((REPO / place).glob("harness-*")):
                self.assertIn(f"`{place}/{skill.name}/`", index, skill.name)
        for folder in ("engine", "policies", "contracts", "bin", "eval", "tests"):
            self.assertIn(f"`.harness/{folder}/`", index, folder)

    def test_agents_md_points_at_the_index_and_the_readme_holds_no_copy(self) -> None:
        self.assertIn("(.harness/INDEX.md)", text(REPO / "AGENTS.md"))
        readme = text(REPO / "README.md")
        self.assertIn("(.harness/INDEX.md)", readme)
        self.assertNotIn("## Path index", readme)


class CommandTests(unittest.TestCase):
    def test_every_command_a_document_shows_runs(self) -> None:
        wanted: Dict[Tuple[str, ...], str] = {}
        for document in DOCUMENTS:
            for span in spans(text(document)):
                words = command_words(span)
                if words:
                    wanted.setdefault(tuple(words), document.name)
        self.assertGreater(len(wanted), 5)
        missing = [f"{' '.join(words)} (in {name})" for words, name in sorted(wanted.items()) if not runs(list(words))]
        self.assertEqual(missing, [])

    def test_the_command_tables_of_the_reference_list_real_commands(self) -> None:
        listed: Set[Tuple[str, ...]] = set()
        for title in ("Commands",):
            for line in section(text(REFERENCE), title).splitlines():
                if line.startswith("|"):
                    first = line.split("|")[1]
                    for item in re.findall(r"`([^`]+)`", first):
                        listed.add(tuple(item.split()))
        self.assertGreater(len(listed), 20)
        for words in sorted(listed):
            with self.subTest(" ".join(words)):
                self.assertTrue(runs(list(words)))

    def test_every_top_level_command_is_listed_in_the_reference(self) -> None:
        done = subprocess.run([sys.executable, str(CLI), "--help"], capture_output=True, text=True)
        names = re.search(r"\{([^}]+)\}", done.stdout).group(1).split(",")
        reference = text(REFERENCE)
        missing = [name for name in names if not re.search(rf"`{re.escape(name)}[ `]", reference)]
        self.assertEqual(missing, [])


def dotted(data: dict, path: str) -> bool:
    node = data
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


class PolicyFieldTests(unittest.TestCase):
    def rows(self) -> List[Tuple[str, str]]:
        found = []
        for line in section(text(REFERENCE), "Policy fields").splitlines():
            cells = [cell.strip() for cell in line.split("|")[1:-1]]
            if len(cells) >= 2 and cells[0].endswith(".json"):
                found.append((cells[0], cells[1].strip("`")))
        return found

    def test_every_documented_field_exists(self) -> None:
        rows = self.rows()
        self.assertGreater(len(rows), 25)
        for name, path in rows:
            with self.subTest(f"{name} {path}"):
                data = json.loads(text(REPO / ".harness" / "policies" / name))
                self.assertTrue(dotted(data, path))

    def test_every_top_level_field_is_documented(self) -> None:
        documented: Dict[str, Set[str]] = {}
        for name, path in self.rows():
            documented.setdefault(name, set()).add(path.split(".")[0])
        for policy in sorted((REPO / ".harness" / "policies").glob("*.json")):
            if policy.name.endswith(".override.json"):
                continue
            keys = set(json.loads(text(policy))) - {"schema_version", "description"}
            with self.subTest(policy.name):
                self.assertEqual(sorted(keys - documented.get(policy.name, set())), [])


class ReferenceCoverageTests(unittest.TestCase):
    def test_every_hook_event_is_listed(self) -> None:
        table = text(REPO / ".github" / "extensions" / "harness" / "hooks.mjs")
        events = re.findall(r'^\s+on\w+: "(\w+)",$', table[table.index("export const HOOKS"):], re.M)
        self.assertEqual(len(events), 9)
        reference = section(text(REFERENCE), "Hook events")
        for event in events:
            self.assertIn(f"`{event}`", reference, event)

    def test_every_task_template_is_listed(self) -> None:
        reference = section(text(REFERENCE), "Templates (contracts)")
        templates = sorted(path.name for path in (REPO / ".harness" / "contracts" / "templates" / "task" / "en").glob("*.md"))
        self.assertEqual(templates, ["INTAKE.md", "LOG.md", "REQ.md", "TASK.md", "TEST.md", "TODO.md"])
        for name in templates:
            self.assertIn(f"`{name}`", reference)

    def test_every_guardrail_the_features_doc_names_is_a_guardrail(self) -> None:
        policy = json.loads(text(REPO / ".harness" / "policies" / "gate.json"))
        features = text(REPO / "docs" / "02-features.md")
        for path in policy["guardrail_paths"]:
            shown = path[:-3] if path.endswith("/**") else path
            self.assertIn(shown, features, path)


def shell_command(launcher: Path) -> Optional[List[str]]:
    """The command that runs a shell launcher. macOS and Linux run the file itself. Windows cannot, so it runs under the
    bash that comes with Git for Windows (found next to git). None when that bash is not installed."""
    if os.name != "nt":
        return [str(launcher)]
    git = shutil.which("git")
    bash = Path(git).resolve().parents[1] / "bin" / "bash.exe" if git else None
    return [str(bash), str(launcher)] if bash and bash.exists() else None


class LauncherTests(unittest.TestCase):
    bin = REPO / ".harness" / "bin"

    def test_the_shell_launcher_runs_the_cli_from_any_folder(self) -> None:
        launcher = self.bin / "harness"
        command = shell_command(launcher)
        if command is None:
            self.skipTest("Windows: the shell launcher runs under Git Bash, which is not installed")
        if os.name != "nt":
            self.assertTrue(os.stat(launcher).st_mode & stat.S_IXUSR, "harness must be executable")  # Windows keeps no execute bit
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([*command, "target", "--help"], capture_output=True, text=True, cwd=folder)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("list", done.stdout)
            self.assertEqual(subprocess.run([*command, "no-such-command"], capture_output=True, text=True, cwd=folder).returncode, 2)

    @unittest.skipUnless(SYMLINKS, "this account cannot make symlinks (on Windows: turn on Developer Mode or run as admin)")
    def test_the_shell_launcher_works_through_a_link(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            link = Path(folder) / "h"
            os.symlink(self.bin / "harness", link)
            command = shell_command(link)
            if command is None:
                self.skipTest("Windows: the shell launcher runs under Git Bash, which is not installed")
            done = subprocess.run([*command, "logs", "--help"], capture_output=True, text=True, cwd=folder)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("prune", done.stdout)

    def test_the_windows_launcher_calls_the_cli_and_keeps_its_exit_code(self) -> None:
        content = (self.bin / "harness.cmd").read_bytes().decode("utf-8")
        self.assertIn("\r\n", content, "harness.cmd needs CRLF line endings")
        self.assertNotRegex(content, r"(?<!\r)\n")
        self.assertIn(r"%~dp0..\engine\cli.py", content)
        self.assertIn("%*", content)
        self.assertIn("exit /b %errorlevel%", content)
        self.assertIn("python", content)
        self.assertNotRegex(content, r"(?im)^\s*where\b", "every program started costs a second or more where security software checks each start")
        self.assertIn("%%~$PATH:P", content)  # cmd finds python.exe in PATH itself

    @unittest.skipUnless(os.name == "nt", "harness.cmd runs on Windows only")
    def test_the_windows_launcher_runs_from_any_folder_also_one_with_a_space(self) -> None:
        launcher = str(self.bin / "harness.cmd")
        with tempfile.TemporaryDirectory() as folder:
            spaced = Path(folder) / "a b"
            spaced.mkdir()
            done = subprocess.run(["cmd", "/c", launcher, "target", "--help"], capture_output=True, text=True, cwd=spaced)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("list", done.stdout)
            self.assertEqual(subprocess.run(["cmd", "/c", launcher, "no-such-command"], capture_output=True, text=True, cwd=spaced).returncode, 2)

    def test_git_keeps_the_line_endings_the_launchers_need(self) -> None:
        attributes = text(REPO / ".gitattributes")
        self.assertRegex(attributes, r"harness\.cmd\s+text eol=crlf")
        self.assertRegex(attributes, r"\.harness/bin/harness\s+text eol=lf")

    def test_the_launchers_are_guardrails_and_registered(self) -> None:
        registry = json.loads(text(REPO / ".harness" / "registry.json"))
        files = registry["modules"]["gate"]["files"]
        self.assertIn(".harness/bin/harness", files)
        self.assertIn(".harness/bin/harness.cmd", files)
        policy = json.loads(text(REPO / ".harness" / "policies" / "gate.json"))
        self.assertIn(".harness/bin/**", policy["guardrail_paths"])


class NoReviewMarkHint(unittest.TestCase):
    """Nothing tells the agent or the person to write `[review]=n`: checks are switched on in the Subagents window or on the task page.
    The mark is still read by the hook (a silent shortcut), so the parser and the reference table of marks are not covered here."""

    def test_no_hint_in_shipped_text(self) -> None:
        root = REPO / ".github"
        files = [p for p in root.rglob("*") if p.is_file() and p.suffix in (".md", ".json")]
        files += [REPO / "AGENTS.md", REPO / "README.md"]
        files += [p for p in (REPO / "docs").glob("*.md") if p.name not in ("07-release-notes.md", "04-reference.md")]
        bad = [str(p.relative_to(REPO)) for p in files if "[review]=" in p.read_text(encoding="utf-8", errors="replace")]
        self.assertEqual(bad, [])
        for lang in ("en", "zh"):
            msgs = json.loads((ENGINE / "core" / ("messages.%s.json" % lang)).read_text(encoding="utf-8"))
            for key, text in msgs.items():
                # rules.review.no_task states a fact about the prompt the person wrote (the shortcut is still read); it is no hint
                # propose.text.mark (1.9.25) refuses a mark the agent itself wrote into a proposed task's text: it names what to take out
                if key not in ("rules.review.no_task", "propose.text.mark"):
                    self.assertNotIn("[review]=", text, key)

    def test_no_hint_in_the_help_of_the_commands(self) -> None:  # 1.9.25: an agent that runs `task review --help` read the mark there
        source = (ENGINE / "modules" / "task" / "commands.py").read_text(encoding="utf-8")
        helps = re.findall(r'help="([^"]*)"', source)
        self.assertGreater(len(helps), 50)
        self.assertEqual([text for text in helps if "[review]" in text], [])


class NoBoardHowToForTheAgent(unittest.TestCase):
    """The board shows every decision as a card, so what the agent is told never names the buttons or the page to press them on."""

    KEYS = ("promote.not_approved", "task.step.approve", "task.step.approve_req", "task.step.plan", "gate.task.plan_first", "gate.task.plan_req",
            "outbox.draft.how", "gate.external.outbox", "gate.git.needs_approval", "gate.terminal.needs_approval", "task.handoff.next", "task.handoff.next.run",
            "task.test.next.fail", "task.test.next.fail.carded", "review.runs_missing", "review.limit", "review.limit.changed", "promote.dry.ask", "autorun.next.promote",
            "task.promote.partial.first", "task.promote.partial.open", "promote.partial.before", "promote.partial.recover", "wait.approval.timeout", "wait.approval.spent",
            "gate.action.terminal_only", "gate.person.button", "gate.approvals.too_many",
            "files.req.template", "files.lapsed.req", "files.lapsed.req.plan", "files.lapsed.plan", "files.guide.part", "files.promote.stale", "files.autorun.need", "files.autorun.plan",
            "files.autorun.todo", "files.todo.empty", "task.step.plan.todo", "task.handoff.no_part")

    def test_no_button_name_and_no_task_page_in_the_agent_texts(self) -> None:
        for lang in ("en", "zh"):
            msgs = json.loads((ENGINE / "core" / ("messages.%s.json" % lang)).read_text(encoding="utf-8"))
            for key in self.KEYS:
                text = msgs[key]
                self.assertNotIn("{@board.action.", text, (lang, key))
                self.assertNotIn("{@desk.outbox.approve}", text, (lang, key))
                self.assertNotIn("{url}", text, (lang, key))
                self.assertNotIn("task page", text.lower(), (lang, key))
                self.assertNotIn("任务页", text, (lang, key))
            self.assertNotIn("task.step.page", msgs)


if __name__ == "__main__":
    unittest.main()
