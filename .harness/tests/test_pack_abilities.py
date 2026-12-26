"""The tool pack standard of docs/13, section 4: a pack `provides` an ability the harness asks for, and names the `company_files` it needs.

The pack here is made up (`tracker`, as in test_toolpacks). The harness core names no pack: it finds the provider by the remote's host, puts the templates when the
pack is turned on, and reports each file as missing, not filled, wrong or ok. The promote approval offers Push and Open a pull request from that.
"""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from support import GIT, run_git  # noqa: F401  (puts the engine on sys.path)
from test_toolpacks import ToolpackCase, make

from core import messages, toolpacks
from modules.task import task as task_ops
from modules.task.common import CommandError
from test_promote import BRANCH
from test_promote_push import MESSAGE, PushCase

REPORT = {"links": ["trk"], "command": "trk --conn {conn} report {id} --ref {ref} --file \"{file}\"", "attach": "--attach \"{file}\""}
PROVIDES = {"pull_request": {"skill": "pr", "remotes": ["git.example.test", "*.tracker.test"]}}
FILES = [{"path": "tools/tracker/approvers.json", "template": "templates/approvers.json", "label": "Approvers", "check": "tracker check {path}"}]
CHECKER = "#!/usr/bin/env python3\nimport json, sys\nif sys.argv[1:2] != ['check']:\n    sys.exit(2)\ndata = json.load(open(sys.argv[2]))\nif not data.get('approvers'):\n    print('no approver listed'); sys.exit(1)\nprint('ok')\n"
TEMPLATE = '{"approvers": []}\n'


def pack(folder: Path, **extra) -> Path:
    made = make(folder, skills=("tracker-ticket", "tracker-pr"), **extra)
    (made / "bin").mkdir(exist_ok=True)
    (made / "bin" / "tracker").write_text(CHECKER, encoding="utf-8")
    (made / "templates").mkdir(exist_ok=True)
    (made / "templates" / "approvers.json").write_text(TEMPLATE, encoding="utf-8")
    return made


class Abilities(ToolpackCase):
    def setUp(self) -> None:
        super().setUp()
        self.factory = pack(self.root / ".harness" / "toolpacks" / "tracker", provides=PROVIDES, company_files=FILES)
        self.kb = self.root / "knowledge-base" / "company"
        (self.kb / "tools").mkdir(parents=True)
        (self.root / "knowledge-base" / "README.md").write_text("# kb\n", encoding="utf-8")
        toolpacks._CHECKED.clear()

    def rewrite(self, **changes) -> None:
        manifest = json.loads((self.factory / "toolpack.json").read_text(encoding="utf-8"))
        manifest.update(changes)
        (self.factory / "toolpack.json").write_text(json.dumps(manifest), encoding="utf-8")

    def test_a_right_pack_has_no_problem(self) -> None:
        self.assertEqual(toolpacks.problems(self.root, self.factory), [])

    def test_the_pack_that_posts_a_report_is_found_by_the_type_of_the_connection(self) -> None:
        links = {"trk": {"label": "Ticket", "type": "tracker", "url": "https://tracker.example.test/{id}", "id": "[A-Z]+-\\d+", "example": "AB-1"}}
        self.rewrite(provides={"report_post": REPORT}, links=links)
        self.assertIsNone(toolpacks.report_post(self.root, "tracker"), "the pack is off")
        toolpacks.add(self.root, str(self.factory))
        self.assertEqual(toolpacks.report_post(self.root, "tracker"), {"pack": "tracker", "command": REPORT["command"], "attach": REPORT["attach"], "id": "[A-Z]+-\\d+", "url": "https://tracker.example.test/{id}", "label": "Ticket"})
        self.assertIsNone(toolpacks.report_post(self.root, "sqlserver"))

    def test_each_wrong_field_is_one_line(self) -> None:
        cases = [
            ({"provides": []}, "toolpack.provides.bad", {}),
            ({"provides": {"deploy": {"skill": "pr"}}}, "toolpack.provides.unknown", {"ability": "deploy", "known": "pull_request, report_post, ticket_note"}),
            ({"provides": {"pull_request": {"skill": "nosuch", "remotes": ["a"]}}}, "toolpack.provides.noskill", {"ability": "pull_request", "skill": "tracker-nosuch"}),
            ({"provides": {"report_post": {"links": ["trk"], "command": "trk report {id}"}}}, "toolpack.provides.report", {"key": "command", "holes": "{conn}, {file}, {id}, {ref}"}),
            ({"provides": {"report_post": dict(REPORT, command=REPORT["command"] + " | tee x")}}, "toolpack.provides.report", {"key": "command", "holes": "{conn}, {file}, {id}, {ref}"}),
            ({"provides": {"report_post": dict(REPORT, attach="--attach {id}")}}, "toolpack.provides.report", {"key": "attach", "holes": "{file}"}),
            ({"provides": {"pull_request": {"skill": "pr", "remotes": []}}}, "toolpack.provides.match", {"ability": "pull_request", "key": "remotes"}),
            ({"company_files": [{"path": "../x.json", "template": "templates/approvers.json", "label": "A"}]}, "toolpack.files.path", {"where": "company_files[0]"}),
            ({"company_files": [{"path": "/etc/x", "template": "templates/approvers.json", "label": "A"}]}, "toolpack.files.path", {"where": "company_files[0]"}),
            ({"company_files": [{"path": "tools/x.json", "template": "templates/none.json", "label": "A"}]}, "toolpack.files.template", {"where": "company_files[0]", "template": "templates/none.json"}),
            ({"company_files": [{"path": "tools/x.json", "template": "templates/approvers.json", "label": "A", "check": "nosuch {path}"}]}, "toolpack.files.check", {"where": "company_files[0]"}),
            ({"company_files": [{"path": "tools/x.json", "template": "templates/approvers.json"}]}, "toolpack.files.entry", {"where": "company_files[0]"}),
        ]
        for change, key, values in cases:
            with self.subTest(key=key, change=change):
                self.rewrite(**{"provides": PROVIDES, "company_files": FILES, **change})
                self.assertEqual(toolpacks.problems(self.root, self.factory), [messages.text(key, **values)])

    def test_the_provider_is_found_by_the_remote_host_only_while_the_pack_is_on(self) -> None:
        self.assertIsNone(toolpacks.provider(self.root, "pull_request", "https://git.example.test/team/repo.git"))
        toolpacks.set_use(self.root, "tracker", True)
        for url in ("https://git.example.test/team/repo.git", "git@git.example.test:team/repo.git", "ssh://me@eu.tracker.test:22/team/repo", "https://user@GIT.EXAMPLE.TEST/x"):
            with self.subTest(url=url):
                self.assertEqual(toolpacks.provider(self.root, "pull_request", url), {"pack": "tracker", "skill": "tracker-pr"})
        for url in ("https://github.com/a/b.git", "/tmp/remotes/b.git", "", "https://tracker.test.evil.example/x"):
            with self.subTest(url=url):
                self.assertIsNone(toolpacks.provider(self.root, "pull_request", url))
        self.assertIsNone(toolpacks.provider(self.root, "deploy", "https://git.example.test/x"))

    def test_the_skill_name_is_the_packs_own_whatever_the_company_prefix(self) -> None:
        (self.root / ".harness/policies/user.override.json").write_text(json.dumps({"skill_prefix": "acme"}), encoding="utf-8")
        toolpacks.set_use(self.root, "tracker", True)
        self.assertEqual(toolpacks.provider(self.root, "pull_request", "https://git.example.test/x")["skill"], "tracker-pr")  # 2.0: read in the pack, under its own name

    def test_two_packs_match_the_one_first_in_use_wins(self) -> None:
        other = pack(self.root / ".harness" / "toolpacks" / "other", provides=PROVIDES)
        manifest = json.loads((other / "toolpack.json").read_text(encoding="utf-8"))
        manifest["name"] = "other"
        (other / "toolpack.json").write_text(json.dumps(manifest), encoding="utf-8")
        for skill in ("tracker-ticket", "tracker-pr"):
            (other / "skills" / skill).rename(other / "skills" / skill.replace("tracker", "other"))
        (self.kb / "tools" / "packs.json").write_text(json.dumps({"use": ["other", "tracker"]}), encoding="utf-8")
        self.assertEqual(toolpacks.provider(self.root, "pull_request", "https://git.example.test/x")["pack"], "other")
        (self.kb / "tools" / "packs.json").write_text(json.dumps({"use": ["tracker", "other"]}), encoding="utf-8")
        self.assertEqual(toolpacks.provider(self.root, "pull_request", "https://git.example.test/x")["pack"], "tracker")

    def test_turning_the_pack_on_puts_the_template_and_never_overwrites(self) -> None:
        done = toolpacks.set_use(self.root, "tracker", True)
        target = self.kb / "tools" / "tracker" / "approvers.json"
        self.assertEqual(done["files"], ["company/tools/tracker/approvers.json"])
        self.assertEqual(target.read_text(encoding="utf-8"), TEMPLATE)
        target.write_text('{"approvers": ["lee"]}\n', encoding="utf-8")
        toolpacks.set_use(self.root, "tracker", False)
        again = toolpacks.set_use(self.root, "tracker", True)
        self.assertEqual(again["files"], [])
        self.assertEqual(target.read_text(encoding="utf-8"), '{"approvers": ["lee"]}\n')
        self.assertEqual(toolpacks.set_use(self.root, "tracker", False)["files"], [])

    def test_the_board_toggle_answers_with_the_files_it_put(self) -> None:
        from modules.task import boardserve

        board = boardserve.Board(self.root, False, 8798, [])
        self.addCleanup(lambda: board.link.stop() if hasattr(board.link, "stop") else None)
        found = board.machine({"step": "toolpack-use", "name": "tracker", "on": True})
        self.assertEqual(found["files_put"], ["company/tools/tracker/approvers.json"])
        row = next(one for one in found["toolpacks"] if one["name"] == "tracker")
        self.assertEqual([(one["label"], one["state"]) for one in row["files"]], [("Approvers", "empty")])

    def test_each_file_is_missing_not_filled_wrong_or_ok(self) -> None:
        toolpacks.set_use(self.root, "tracker", True)
        target = self.kb / "tools" / "tracker" / "approvers.json"
        states = lambda: [(one["state"], one["problem"]) for one in toolpacks.company_files(self.root)]  # noqa: E731
        self.assertEqual(states(), [("empty", "")])
        target.write_text('{"approvers": [], "note": 1}\n', encoding="utf-8")
        self.assertEqual(states(), [("wrong", "no approver listed")])
        target.write_text('{"approvers": ["lee"]}\n', encoding="utf-8")
        self.assertEqual(states(), [("ok", "")])
        target.unlink()
        self.assertEqual(states(), [("missing", "")])
        self.assertEqual(toolpacks.company_files(self.root)[0]["path"], "company/tools/tracker/approvers.json")

    def test_a_knowledge_base_path_with_spaces_is_one_word_for_the_check(self) -> None:
        spaced = self.root / "my kb" / "company"
        (spaced / "tools").mkdir(parents=True)
        (self.root / "my kb" / "README.md").write_text("# kb\n", encoding="utf-8")
        with mock.patch("core.targets.company_folder", return_value=spaced):
            toolpacks.set_use(self.root, "tracker", True)
            (spaced / "tools" / "tracker" / "approvers.json").write_text('{"approvers": ["lee"]}\n', encoding="utf-8")
            self.assertEqual([(one["state"], one["problem"]) for one in toolpacks.company_files(self.root)], [("ok", "")])

    def test_a_path_that_is_the_folder_itself_is_refused(self) -> None:
        self.rewrite(company_files=[{"path": ".", "template": "templates/approvers.json", "label": "A"}])
        self.assertEqual(toolpacks.problems(self.root, self.factory), [messages.text("toolpack.files.path", where="company_files[0]")])

    def test_the_check_runs_again_only_when_the_file_changed(self) -> None:
        toolpacks.set_use(self.root, "tracker", True)
        (self.kb / "tools" / "tracker" / "approvers.json").write_text('{"approvers": ["lee"]}\n', encoding="utf-8")
        import subprocess

        real = subprocess.run
        with mock.patch("subprocess.run", side_effect=real) as ran:
            toolpacks.company_files(self.root)
            toolpacks.company_files(self.root)
        self.assertEqual(ran.call_count, 1)

    def test_the_review_row_of_the_guide_says_which_file_is_missing(self) -> None:
        """H9: the guide's Review said "The tools of a pack whose program is missing cannot run" while the programs were found and a company file of the pack was missing."""
        from core import readyitems, wizard

        (self.factory / "bin" / "tracker").chmod(0o755)  # the program is found and runs: only the file is missing, as on the person's computer
        patcher = mock.patch.dict("os.environ", {messages.ENVIRONMENT: "en"})
        patcher.start()
        messages.reset()
        self.addCleanup(messages.reset)
        self.addCleanup(patcher.stop)
        toolpacks.set_use(self.root, "tracker", True)
        (self.kb / "tools" / "tracker" / "approvers.json").unlink()
        known = readyitems.packs_item(self.root)["problems"][0]["text"]
        self.assertEqual(known, messages.text("ready.p.file.missing", label="Approvers", path="company/tools/tracker/approvers.json"))
        row = {row["id"]: row for row in wizard.summary(self.root, {"rows": []}, {})["rows"]}["packs"]
        self.assertFalse(row["done"])
        self.assertEqual(row["effect"], known)
        self.assertNotEqual(row["effect"], messages.text("ready.effect.packs"))

    def test_ready_and_doctor_tell_a_file_that_is_not_right(self) -> None:
        from core import readyitems

        toolpacks.set_use(self.root, "tracker", True)
        found = readyitems.packs_item(self.root)
        self.assertEqual(found["state"], "yellow")
        self.assertIn(messages.text("ready.p.file.empty", label="Approvers", path="company/tools/tracker/approvers.json"), [one["text"] for one in found["problems"]])
        (self.kb / "tools" / "tracker" / "approvers.json").write_text('{"approvers": ["lee"]}\n', encoding="utf-8")
        self.assertFalse([one for one in readyitems.packs_item(self.root)["problems"] if "approvers" in one["text"].lower()])
        (self.kb / "tools" / "tracker" / "approvers.json").write_text('{"approvers": []}', encoding="utf-8")
        from test_toolpacks import DoctorToolpacks

        self.assertIn(messages.text("doctor.toolpacks.file.wrong", pack="tracker", label="Approvers", path="company/tools/tracker/approvers.json", problem="no approver listed"), json.dumps(DoctorToolpacks.lines_of(self.root), ensure_ascii=False))


@unittest.skipUnless(GIT, "git is not installed")
class PromoteChoices(PushCase):
    """The approval window's two choices: Push (on by default) and Open a pull request (off; only with Push and a pack that provides it)."""

    FOUND = {"pack": "tracker", "skill": "acme-tracker-pr"}

    def approve_with(self, task: str, **choice) -> io.StringIO:
        plan = self.data(task)["promote"]["plan_sha256"]
        out = io.StringIO()
        task_ops.approve_promote(self.root, task, reader=lambda _q: plan[:6], interactive=True, out=out, **choice)
        return out

    def prepared(self) -> str:
        task = self.go({"repo_b/src/a.sql": "select 1, 2;\n"})
        self.dry_run(task)
        return task

    def test_the_window_offers_push_and_says_why_a_pull_request_cannot_be_opened(self) -> None:
        out = self.approve_with(self.prepared())
        self.assertEqual(out.options, {"push": True, "pr": False, "pr_why": messages.text("promote.option.nopr", repos="repo_b"), "push_steps": [2]})

    def test_with_a_provider_the_pull_request_is_offered(self) -> None:
        with mock.patch("core.toolpacks.provider", return_value=self.FOUND) as asked:
            out = self.approve_with(self.prepared())
        self.assertTrue(out.options["pr"])
        self.assertEqual(out.options["providers"], [{"repo": "repo_b", "base_ref": "main", "remote": "origin", **self.FOUND}])
        self.assertEqual(asked.call_args[0][1:], ("pull_request", str(self.bare)))

    def test_a_secret_keeps_push_offered_and_the_pull_request_off(self) -> None:
        task = self.go({"repo_b/src/a.sql": "select 1;\n-- password = 'hunter22xyz'\n"})
        self.dry_run(task)
        with mock.patch("core.toolpacks.provider", return_value=self.FOUND):
            out = self.approve_with(task)
        self.assertEqual(out.options, {"push": True, "pr": False, "pr_why": messages.text("promote.option.secret", repos="repo_b"), "push_steps": []})
        self.promote_now(task)
        record = self.data(task)["promote"]
        self.assertEqual((record["pushed"], record.get("held"), record["secret"]), (False, None, ["repo_b/src/a.sql:2"]))  # the secret holds it, not the person's choice

    def test_no_push_commits_and_keeps_it_here(self) -> None:
        task = self.prepared()
        self.approve_with(task, push=False)
        self.assertIs(self.data(task)["promote"]["push"], False)
        self.promote_now(task)
        record = self.data(task)["promote"]
        self.assertEqual((record["state"], record["pushed"], record.get("held")), ("done", False, True))
        self.assertNotIn("push_error", record)
        self.assertEqual(record["repos"]["repo_b"]["held"], True)
        self.assertNotIn(BRANCH, run_git(self.bare, "branch", "--format=%(refname:short)").split())
        self.assertEqual(run_git(self.repo_b, "rev-parse", BRANCH), record["commit"])
        result = {"repos": [{"name": "repo_b", "base_ref": "main", "commit": record["commit"]}], "branch": BRANCH}
        self.assertIn(messages.text("promote.done.held", name="repo_b", branch=BRANCH, commit=record["commit"][:12], remote="origin"), task_ops.promoted_text(result, record))
        self.assertIn(messages.text("promote.summary.held", name="repo_b", branch=BRANCH, commit=record["commit"][:12]), self.data(task)["deliver"]["summary"])

    def test_the_pages_say_not_pushed_as_you_chose(self) -> None:
        from modules.task import accept, tasklife

        task = self.prepared()
        self.approve_with(task, push=False)
        self.promote_now(task)
        data = self.data(task)
        self.assertEqual(accept.pushed_view(data)["state"], "held")
        self.assertEqual(tasklife.promoted_wait(data, "accept"), "held")
        self.assertEqual(tasklife.waiting_text(data, "accept"), messages.text("task.waiting.accept.held"))
        self.assertTrue(tasklife.promoted_tip(data).startswith(messages.text("desk.accept.pushed.tip.held", remote="origin", branch=BRANCH, commit=data["promote"]["commit"][:12], at="")[:20]))

    def test_a_pull_request_is_handed_over_only_for_a_repository_whose_push_went_through(self) -> None:
        record = {"pr": [{"repo": "a", "pack": "tracker", "skill": "s", "base_ref": "main", "remote": "origin"}, {"repo": "b", "pack": "tracker", "skill": "s", "base_ref": "main", "remote": "origin"}],
                  "pushed": False, "repos": {"a": {"pushed": True}, "b": {"pushed": False, "push_error": "rejected"}}, "patch": "x.patch"}
        result = {"repos": [], "branch": BRANCH}
        text = task_ops.promoted_text(result, record)
        self.assertIn(messages.text("promote.done.pr", repo="a", skill="s", pack="tracker", branch=BRANCH, base_ref="main", remote="origin", links=messages.text("promote.done.pr.nolinks")), text)
        self.assertIn(messages.text("promote.done.pr.notpushed", repo="b"), text)

    def test_a_pull_request_needs_push_and_a_provider(self) -> None:
        task = self.prepared()
        with self.assertRaises(CommandError):
            self.approve_with(task, pr=True)  # no provider for a local remote
        with mock.patch("core.toolpacks.provider", return_value=self.FOUND), self.assertRaises(CommandError):
            self.approve_with(task, push=False, pr=True)
        self.assertNotIn("approved_plan_sha256", self.data(task)["promote"])

    def test_the_pull_request_is_handed_over_with_general_facts_only(self) -> None:
        task = self.prepared()
        self.run_cli("task", "link", "add", "--task", task, "tracker:12")
        with mock.patch("core.toolpacks.provider", return_value=self.FOUND):
            self.approve_with(task, pr=True)
        self.promote_now(task)
        record = self.data(task)["promote"]
        self.assertTrue(record["pushed"])
        self.assertEqual(record["pr"], [{"repo": "repo_b", "base_ref": "main", "remote": "origin", **self.FOUND}])
        result = {"repos": [{"name": "repo_b", "base_ref": "main", "commit": record["commit"]}], "branch": BRANCH}
        text = task_ops.promoted_text(result, record, self.data(task).get("links"))
        self.assertIn("acme-tracker-pr", text)
        self.assertIn(messages.text("promote.done.pr", repo="repo_b", skill="acme-tracker-pr", pack="tracker", branch=BRANCH, base_ref="main", remote="origin", links="tracker:12"), text)
        self.assertNotIn(messages.text("promote.done.nopr"), text)

    def test_without_the_tick_the_agent_opens_none(self) -> None:
        task = self.prepared()
        self.approve_with(task)
        self.promote_now(task)
        record = self.data(task)["promote"]
        result = {"repos": [{"name": "repo_b", "base_ref": "main", "commit": record["commit"]}], "branch": BRANCH}
        self.assertIn(messages.text("promote.done.nopr"), task_ops.promoted_text(result, record))
        self.assertNotIn("pr", record)

    def test_the_board_preview_carries_the_options_and_the_act_the_choices(self) -> None:
        from modules.task import boardserve

        task = self.prepared()
        board = boardserve.Board(self.root, False, 8798, ["approve-promote"])
        self.addCleanup(lambda: board.link.stop() if hasattr(board.link, "stop") else None)
        shown = board.act("approve-promote", task, "preview")
        self.assertEqual(shown["options"]["push"], True)
        code = self.data(task)["promote"]["plan_sha256"][:6]
        board.wake_soon = lambda *_a, **_k: None
        board.act("approve-promote", task, "act", code, push=False, pr=False)
        self.assertIs(self.data(task)["promote"]["push"], False)


class NoSystemInTheCore(unittest.TestCase):
    def test_the_core_messages_and_code_name_no_pack_command(self) -> None:
        engine = Path(__file__).resolve().parents[1] / "engine"
        hits = []
        for path in list(engine.rglob("*.py")) + list(engine.rglob("*.js")) + list(engine.glob("core/messages.*.json")):
            text = path.read_text(encoding="utf-8")
            for word in ("ado pr ", "`ado-pr`", "skill ado-pr"):
                if word in text:
                    hits.append(f"{path.name}: {word}")
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
