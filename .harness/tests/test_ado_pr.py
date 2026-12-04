"""ado 0.4.17: pull request commands. The gate judges each one (reads pass, writes are held on the board, a bypass of the branch policies is refused), the held card names what it needs,
and the program sends the right requests to a stand-in server."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import unittest

from support import HarnessTestCase, use_packs

from core import approvals, config
from taskcase import NAME, TaskCase


class AdoPrGate(TaskCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")

    def term(self, command: str):
        from support import pre_tool

        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def held(self) -> list:
        return approvals.pending(self.root, 50, file=approvals.ACTIONS)

    def test_the_reads_pass(self) -> None:
        self.new()
        for line in ("ado pr list", "ado pr list --repo orders --status all --target main", "ado pr show 12", "ado --json pr show 12", "ado --conn ado pr list", "ado pr --help", "ado pr complete --help"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(self.held(), [])

    def test_every_write_is_held_for_the_person_and_named_as_a_write(self) -> None:
        self.new()
        from modules.task import tasklife

        tasklife.link(self.root, NAME, "ado:123", True)
        lines = ["ado pr create --repo orders --source feature/late-files --target main --title t --work-item 123", "ado pr update 12 --title t", "ado pr comment 12 --text hi",
                 "ado pr link 12 --work-item 123", "ado pr complete 12 --target main", "ado pr complete 12 --target main --merge-type squash --delete-source"]
        for line in lines:
            before = len(self.held())
            self.assertEqual(self.term(line)["permissionDecision"], "deny", line)
            self.assertEqual(len(self.held()), before + 1, f"a card for: {line}")
        for entry in self.held():
            self.assertEqual((entry["system"], entry["verb"]), ("ado", "write"), entry["command"])
            self.assertNotIn("named", entry, "a named verb, not the unnamed floor")

    def test_a_bypass_of_the_policies_is_refused_and_no_card_is_made(self) -> None:
        self.new()
        for line in ("ado pr complete 12 --target main --bypass-policy", "ado pr complete 12 --target main --bypass-policy=true", "ado pr complete 12 --target main --bypass", "ado --json pr complete 12 --bypass-policy --target main",
                     "az repos pr update --id 12 --status completed --bypass-policy true", "az repos pr update --id 12 --bypass-policy",
                     "curl -X PATCH -d '{\"completionOptions\":{\"bypassPolicy\":true}}' https://dev.azure.com/acme/demo/_apis/git/pullrequests/12",
                     "az rest --method patch --url https://dev.azure.com/acme/demo/_apis/git/pullrequests/12 --body '{\"completionOptions\": {\"bypassPolicy\": true}}'"):
            self.assertEqual(self.term(line)["permissionDecision"], "deny", line)
        self.assertEqual(self.held(), [], "refused, not held")
        self.assertEqual(self.term("ado pr delete 12")["permissionDecision"], "deny")
        self.assertEqual(self.held(), [])

    def test_a_title_that_says_bypass_is_not_a_bypass(self) -> None:
        self.new()
        self.assertEqual(self.term("ado pr create --repo orders --source a --target b --title 'no bypass of the cache'")["permissionDecision"], "deny")
        self.assertEqual(len(self.held()), 1, "held for the person, not refused")

    def test_az_repos_pr_reads_pass_and_its_writes_are_held_with_the_hint_to_use_ado(self) -> None:
        self.new()
        for line in ("az repos pr list --repository orders", "az repos pr show --id 12", "az repos pr reviewer list --id 12", "az repos pr work-item list --id 12"):
            self.assertEqual(self.term(line), {}, line)
        for line in ("az repos pr create --source-branch x --target-branch main --title t", "az repos pr update --id 12 --status completed", "az repos pr set-vote --id 12 --vote approve", "az repos pr work-item add --id 12 --work-items 5"):
            found = self.term(line)
            self.assertEqual(found["permissionDecision"], "deny", line)
            self.assertIn("ado", found["permissionDecisionReason"], line)
        self.assertTrue(all(entry["verb"] == "write" and "named" not in entry for entry in self.held()), self.held())

    def test_pr_link_and_pr_create_follow_the_rule_of_ado_link_the_work_item_must_be_linked_to_the_task(self) -> None:
        from modules.task import tasklife

        self.new()
        for line in ("ado pr link 12 --work-item 123", "ado pr create --repo orders --source a --target main --title t --work-item 123", "ado pr create --repo orders --source a --target main --title t --work-item 123 --work-item 124"):
            self.assertEqual(self.term(line)["permissionDecision"], "deny", line)
        self.assertEqual(self.held(), [], "no work item of the task: refused, no card")
        tasklife.link(self.root, NAME, "ado:123", True)
        self.assertEqual(self.term("ado pr link 12 --work-item 123")["permissionDecision"], "deny")
        self.assertEqual(len(self.held()), 1, "linked: held for the person")
        self.term("ado pr create --repo orders --source a --target main --title t --work-item 123 --work-item 124")
        self.assertEqual(len(self.held()), 1, "the second work item is not linked: the whole call is refused")
        self.term("ado pr create --repo orders --source a --target main --title t")
        self.assertEqual(len(self.held()), 2, "no work item named: held as a write")
        self.term("ado pr comment 123 --text hi")
        self.term("ado pr complete 123 --target main")
        self.assertEqual(len(self.held()), 4, "a pull request number is not a work item: not judged as one")

    def test_the_card_names_the_branches_the_title_the_work_item_and_the_merge(self) -> None:
        from modules.task import taskdesk

        systems = config.policy_or_empty(self.root, "tools")["systems"]
        create = taskdesk.call_words('ado pr create --repo orders --source feature/late-files --target main --title "Handle late files" --description "Waits for the file.\\nChecked." --work-item 300105 --draft', systems["ado"], self.root, self.root)
        self.assertEqual(create["say"], "新建 pull request：feature/late-files -> main")
        self.assertEqual(create["facts"], {"source": "feature/late-files", "target": "main", "title": "Handle late files", "repo": "orders", "workitem": "300105"})
        self.assertEqual(create["body"]["text"], "Waits for the file.\nChecked.")
        done = taskdesk.call_words("ado pr complete 12 --target main --merge-type squash --delete-source", systems["ado"], self.root, self.root)
        self.assertEqual(done["say"], "合并 pull request 12 到 main")
        self.assertEqual(done["note"], "合并到 main 会触发 main 的 pipeline")  # 1.9.4: the warning is a line of its own under the facts, not part of the title
        self.assertEqual(done["facts"], {"pr": "12", "target": "main", "merge": "squash"})
        link = taskdesk.call_words("ado pr link 12 --work-item 300105", systems["ado"], self.root, self.root)
        self.assertEqual((link["say"], link["facts"]), ("把 pull request 12 关联到 work item 300105", {"pr": "12", "workitem": "300105"}))
        text = taskdesk.call_words("ado pr comment 12 --text 'Checked on DEV'", systems["ado"], self.root, self.root)
        self.assertEqual((text["say"], text["body"]["text"], text["facts"]), ("给 pull request 12 加评论", "Checked on DEV", {"pr": "12"}))
        update = taskdesk.call_words("ado update 12 --state Active", systems["ado"], self.root, self.root)
        self.assertEqual(update["facts"], {"item": "12", "state": "Active"})
        self.assertNotIn("item", taskdesk.call_words("ado pr comment 12 --text hi", systems["ado"], self.root, self.root)["facts"], "a pull request number is not shown as a work item")

    def test_the_say_texts_of_the_pull_request_commands_have_both_languages(self) -> None:
        from support import REPO

        kind = json.loads((REPO / ".harness/toolpacks/ado/types/azure-devops.json").read_text(encoding="utf-8"))
        rows = [one for one in kind["say"] if "pr\\s+" in one["pattern"]]
        self.assertGreaterEqual(len(rows), 8)
        for one in rows:
            self.assertEqual(sorted(one["text"]), ["en", "zh"])
            self.assertEqual(sorted(set(__import__("re").findall(r"\{\d\}", one["text"]["en"]))), sorted(set(__import__("re").findall(r"\{\d\}", one["text"]["zh"]))), one["pattern"])
        merge = [one for one in rows if "complete" in one["pattern"]]
        self.assertIn("Merging into {2} runs {2}'s pipeline", merge[0]["note"]["en"])
        for one in merge:
            self.assertEqual(sorted(one["note"]), ["en", "zh"])
            self.assertNotIn("pipeline", one["text"]["en"])

    def test_the_company_view_lists_the_pull_request_writes_and_the_refusals_in_words(self) -> None:
        from modules.task import companyview
        from support import REPO

        kinds = companyview._kinds(REPO / ".harness" / "toolpacks" / "ado")
        writes = [one["text"] for one in companyview._lines(kinds, "write", "en")]
        self.assertIn("Change a pull request (open, update, comment, link or merge it)", writes)
        self.assertEqual([one["text"] for one in companyview._lines(kinds, "destroy", "en")], ["Complete a pull request without the branch policies (never)", "Delete or abandon a pull request (never)"])

    def test_the_rules_of_the_pack_still_check_clean(self) -> None:
        from core import toolpacks
        from support import REPO

        self.assertEqual(toolpacks.problems(self.root, REPO / ".harness" / "toolpacks" / "ado"), [])


class AdoPrProgram(HarnessTestCase):
    """The `ado pr` program against a small web server that records each request."""

    def setUp(self) -> None:
        super().setUp()
        import http.server

        from support import ENGINE, REPO

        seen: list = []
        pr = {"pullRequestId": 12, "status": "active", "isDraft": False, "title": "T", "sourceRefName": "refs/heads/feature/late-files", "targetRefName": "refs/heads/main", "mergeStatus": "succeeded",
              "lastMergeSourceCommit": {"commitId": "abc123"}, "repository": {"id": "r-1", "name": "orders", "project": {"id": "p-1"}}, "createdBy": {"displayName": "Test Person"}, "reviewers": [], "creationDate": "2026-12-04T10:00:00Z"}
        state = {"pr": pr}

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                sent = json.loads(self.rfile.read(size) or b"{}") if size else None
                seen.append((self.command, self.path, sent))
                path = self.path.split("?")[0]
                if path.endswith("/git/repositories"):
                    self.answer({"value": [{"id": "r-1", "name": "orders"}]})
                elif path.endswith("/pullrequests") and self.command == "POST":
                    self.answer({**state["pr"], "pullRequestId": 13, "title": sent["title"], "isDraft": sent.get("isDraft", False)})
                elif path.endswith("/pullrequests/12") and self.command in ("GET", "PATCH"):
                    self.answer(state["pr"])
                elif path.endswith("/threads") and self.command == "GET":
                    self.answer({"value": []})
                elif path.endswith("/threads") and self.command == "POST":
                    self.answer({"id": 100})
                elif "/workitems/" in path.lower() and self.command == "GET":
                    self.answer({"id": 123, "rev": 1, "fields": {"System.Id": 123, "System.WorkItemType": "Task", "System.Title": "x", "System.State": "Active"}, "relations": []})
                elif "/workitems" in path.lower() and self.command == "GET":
                    self.answer({"value": [{"id": 123, "fields": {"System.WorkItemType": "Task", "System.Title": "x", "System.State": "Active"}}]})
                elif "/workitems/" in path.lower() and self.command == "PATCH":
                    self.answer({"id": 123})
                else:
                    self.answer({"message": "no such path " + path}, 404)

            do_GET = do_POST = do_PATCH = do_PUT = handle_any  # noqa: N815 - the names the server calls

            def answer(self, found: dict, code: int = 200) -> None:
                body = json.dumps(found).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:  # noqa: D102 - no noise
                return

        self.seen, self.state = seen, state
        import http.server as hs

        server = hs.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        (self.root / ".harness" / "engine").mkdir(parents=True)
        (self.root / ".harness" / "engine" / "cli.py").write_text("", encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"))
        self.program = self.root / ".harness" / "toolpacks" / "ado" / "bin" / "ado"
        self.program.parent.mkdir(parents=True)
        shutil.copy(REPO / ".harness" / "toolpacks" / "ado" / "bin" / "ado", self.program)
        self.mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": self.url, "HARNESS_CONNECTION_T1_TOKEN": "tok", "HARNESS_CONNECTION_T1_AUTH": "token"}

    def ado(self, *arguments: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        return subprocess.run([sys.executable, str(self.program), "--conn", "t1", *arguments], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.mine})

    def sent(self, method: str) -> list:
        return [(path, body) for verb, path, body in self.seen if verb == method]

    def test_create_sends_branches_title_description_draft_and_work_item_refs(self) -> None:
        note = self.root / "d.md"
        note.write_text("line one\r\nline two\n", encoding="utf-8")
        done = self.ado("pr", "create", "--repo", "orders", "--source", "feature/late-files", "--target", "main", "--title", "Handle late files", "--description-file", str(note), "--work-item", "123", "--draft")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("PR 13 created (feature/late-files -> main, draft)", done.stdout)
        path, body = self.sent("POST")[0]
        self.assertTrue(path.startswith("/acme/demo/_apis/git/repositories/orders/pullrequests?"), path)
        self.assertEqual(body, {"sourceRefName": "refs/heads/feature/late-files", "targetRefName": "refs/heads/main", "title": "Handle late files", "description": "line one\nline two\n", "isDraft": True, "workItemRefs": [{"id": "123"}]})

    def test_create_refuses_the_same_branch_a_long_description_and_a_missing_repo_choice(self) -> None:
        self.assertNotEqual(self.ado("pr", "create", "--source", "main", "--target", "refs/heads/main", "--title", "t").returncode, 0)
        done = self.ado("pr", "create", "--source", "a", "--target", "b", "--title", "t", "--description", "x" * 4001)
        self.assertIn("at most 4000", done.stderr)
        self.assertEqual(self.sent("POST"), [])
        done = self.ado("pr", "create", "--source", "a", "--target", "b", "--title", "t")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.sent("POST")[0][0].startswith("/acme/demo/_apis/git/repositories/r-1/pullrequests"), "the project's only repository")

    def test_complete_sends_the_source_commit_and_never_a_bypass(self) -> None:
        done = self.ado("pr", "complete", "12", "--target", "main", "--merge-type", "squash", "--delete-source")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("starts the pipelines that build main", done.stdout)
        path, body = self.sent("PATCH")[0]
        self.assertEqual(body, {"status": "completed", "lastMergeSourceCommit": {"commitId": "abc123"}, "completionOptions": {"deleteSourceBranch": True, "mergeStrategy": "squash"}})
        self.assertNotIn("bypass", json.dumps(self.seen).lower())

    def test_complete_refuses_a_bypass_a_wrong_target_a_draft_and_a_pull_request_that_is_not_active(self) -> None:
        for option in ("--bypass-policy", "--bypass-policy=true", "--bypassPolicy", "--bypass"):
            done = self.ado("pr", "complete", "12", "--target", "main", option)
            self.assertEqual((done.returncode, "no option that skips" in done.stderr), (2, True), option)
        done = self.ado("pr", "complete", "12", "--target", "develop")
        self.assertIn("merges into main, not develop", done.stderr)
        self.state["pr"] = dict(self.state["pr"], isDraft=True)
        self.assertIn("is a draft", self.ado("pr", "complete", "12", "--target", "main").stderr)
        self.state["pr"] = dict(self.state["pr"], isDraft=False, status="completed")
        self.assertIn("only an active pull request", self.ado("pr", "complete", "12", "--target", "main").stderr)
        self.state["pr"] = dict(self.state["pr"], status="active", mergeStatus="conflicts")
        self.assertIn("cannot be merged now", self.ado("pr", "complete", "12", "--target", "main").stderr)
        self.assertEqual(self.sent("PATCH"), [], "nothing was sent")

    def test_comment_link_and_update(self) -> None:
        done = self.ado("pr", "comment", "12", "--text", "Checked\\non DEV")
        self.assertEqual(done.returncode, 0, done.stderr)
        path, body = self.sent("POST")[0]
        self.assertTrue(path.startswith("/acme/demo/_apis/git/repositories/r-1/pullrequests/12/threads?"), path)
        self.assertEqual(body, {"comments": [{"parentCommentId": 0, "content": "Checked\non DEV", "commentType": 1}], "status": "active"})
        done = self.ado("pr", "link", "12", "--work-item", "123")
        self.assertEqual(done.returncode, 0, done.stderr)
        path, ops = self.sent("PATCH")[0]
        self.assertEqual(ops[0]["value"], {"rel": "ArtifactLink", "url": "vstfs:///Git/PullRequestId/p-1%2Fr-1%2F12", "attributes": {"name": "Pull Request"}})
        done = self.ado("pr", "update", "12", "--ready", "--title", "New")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.sent("PATCH")[1][1], {"title": "New", "isDraft": False})
        self.assertIn("nothing to change", self.ado("pr", "update", "12").stderr)

    def test_list_and_show_send_only_gets(self) -> None:
        self.state["pr"] = dict(self.state["pr"])
        done = self.ado("pr", "show", "12")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("feature/late-files -> main", done.stdout)
        self.assertEqual(json.loads(self.ado("--json", "pr", "show", "12").stdout)["pullRequest"]["pullRequestId"], 12)
        self.assertTrue(all(verb == "GET" for verb, _path, _body in self.seen), self.seen)


if __name__ == "__main__":
    unittest.main()
