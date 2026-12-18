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
from core import writepass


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
        for line in ("ado pr defaults --repo orders --target main", "ado pr reviewers", "ado pr reviewers --repo orders --json", "ado pr list", "ado pr list --repo orders --status all --target main", "ado pr show 12", "ado --json pr show 12", "ado --conn ado pr list", "ado pr --help", "ado pr complete --help"):
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(self.held(), [])

    def test_every_write_is_held_for_the_person_and_named_as_a_write(self) -> None:
        self.new()
        from modules.task import tasklife

        tasklife.link(self.root, NAME, "ado:123", True)
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # smars-beta opens a linked ticket at once; the person closed them, so a write is held
        lines = ["ado pr create --repo orders --source feature/late-files --target main --title t --work-item 123 --required-reviewer ana.dev@acme.example", "ado pr update 12 --title t", "ado pr comment 12 --text hi",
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
        tasklife.set_allow(self.root, NAME, "links", False, interactive=True)  # smars-beta opens a linked ticket at once; the person closed them, so a write is held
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
        withwho = taskdesk.call_words("ado pr create --repo orders --source a --target main --title t --work-item 5 --required-reviewer ana.dev@acme.example --reviewer 'Ben Lee'", systems["ado"], self.root, self.root)
        self.assertEqual((withwho["facts"]["reviewers"], withwho["facts"]["required"]), ("Ben Lee", "ana.dev@acme.example"), "the card says which are required")
        named = taskdesk.call_words('ado pr create --repo orders --source a --target main --title t --work-item 5 --reviewer "Lee, Morgan"', systems["ado"], self.root, self.root)
        self.assertEqual(named["facts"]["reviewers"], "Lee, Morgan")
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
        state = {"pr": pr, "policy": None}

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                sent = json.loads(self.rfile.read(size) or b"{}") if size else None
                seen.append((self.command, self.path, sent))
                path = self.path.split("?")[0]
                if path.endswith("/identities"):
                    text = (__import__("urllib.parse").parse.parse_qs(self.path.split("?")[1]).get("filterValue") or [""])[0].lower()
                    people = [{"id": "aaaaaaaa-0000-4000-8000-00000000000" + str(at), "providerDisplayName": name, "isActive": True, "properties": {"Account": {"$value": mail}}}
                              for at, (name, mail) in enumerate([("Ana Dev", "ana.dev@acme.example"), ("Cara Park", "cara.park@acme.example"), ("Cara Stone", "cara.stone@acme.example"), ("Lee, Morgan", "morgan.lee@example.com")], 1)]
                    self.answer({"value": [one for one in people if text in one["providerDisplayName"].lower() or text in one["properties"]["Account"]["$value"]]})
                elif path.endswith("/policy/configurations"):
                    self.answer({"value": state["policy"]}) if state["policy"] is not None else self.answer({"message": "no policy"}, 404)
                elif path.endswith("/git/repositories/orders") or path.endswith("/git/repositories/r-1"):
                    self.answer({"id": "r-1", "name": "orders"})
                elif path.endswith("/git/repositories"):
                    self.answer({"value": [{"id": "r-1", "name": "orders"}]})
                elif path.endswith("/pullrequests") and self.command == "POST":
                    self.answer({**state["pr"], "pullRequestId": 13, "title": sent["title"], "isDraft": sent.get("isDraft", False)})
                elif path.endswith("/pullrequests/12") and self.command in ("GET", "PATCH"):
                    self.answer(state["pr"])
                elif "/reviewers/" in path and self.command == "PUT":
                    self.answer({"id": path.rsplit("/", 1)[1]})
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
        writepass.leave(self.root, "ado", ["--conn", "t1", *arguments], "approved")  # what the gate leaves when it lets the write through (1.9.43): these tests are about the program after that
        return subprocess.run([sys.executable, str(self.program), "--conn", "t1", *arguments], cwd=str(self.root), capture_output=True, text=True, check=False, env={**base, "HARNESS_ROOT": str(self.root), **self.mine})

    def sent(self, method: str) -> list:
        return [(path, body) for verb, path, body in self.seen if verb == method]

    def test_create_sends_branches_title_description_draft_and_work_item_refs(self) -> None:
        note = self.root / "d.md"
        note.write_text("line one\r\nline two\n", encoding="utf-8")
        done = self.ado("pr", "create", "--repo", "orders", "--source", "feature/late-files", "--target", "main", "--title", "Handle late files", "--description-file", str(note), "--work-item", "123", "--draft", "--required-reviewer", "ana.dev@acme.example")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("PR 13 created (feature/late-files -> main, draft, reviewers: Ana Dev (required))", done.stdout)
        path, body = self.sent("POST")[0]
        self.assertTrue(path.startswith("/acme/demo/_apis/git/repositories/r-1/pullrequests?"), path)
        self.assertEqual(body, {"sourceRefName": "refs/heads/feature/late-files", "targetRefName": "refs/heads/main", "title": "Handle late files", "description": "line one\nline two\n", "isDraft": True, "workItemRefs": [{"id": "123"}], "reviewers": [{"id": "aaaaaaaa-0000-4000-8000-000000000001", "isRequired": True}]})

    def test_create_refuses_the_same_branch_a_long_description_and_a_missing_repo_choice(self) -> None:
        self.assertNotEqual(self.ado("pr", "create", "--source", "main", "--target", "refs/heads/main", "--title", "t").returncode, 0)
        done = self.ado("pr", "create", "--source", "a", "--target", "b", "--title", "t", "--description", "x" * 4001)
        self.assertIn("at most 4000", done.stderr)
        self.assertEqual(self.sent("POST"), [])
        done = self.ado("pr", "create", "--source", "a", "--target", "b", "--title", "t", "--work-item", "123")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.sent("POST")[0][0].startswith("/acme/demo/_apis/git/repositories/r-1/pullrequests"), "the project's only repository")

    POLICIES = [{"isEnabled": True, "isBlocking": True, "type": {"id": "fa4e907d-c16b-4a4c-9dfa-4906e5d171dd"}, "settings": {"scope": [{"repositoryId": "r-1", "refName": "refs/heads/main", "matchKind": "Exact"}]}},
                {"isEnabled": True, "isBlocking": True, "type": {"id": "40e92b44-2fe1-4dd6-b3d8-74a9c21d0c6e"}, "settings": {"scope": [{"repositoryId": "r-1", "refName": "refs/heads/main", "matchKind": "Exact"}]}}]

    def create(self, *more: str, env: dict = None, target: str = "main"):
        mine = dict(self.mine)
        mine.update(env or {})
        keep, self.mine = self.mine, mine
        try:
            return self.ado("pr", "create", "--repo", "orders", "--source", "feature/late-files", "--target", target, "--title", "T", *more)
        finally:
            self.mine = keep

    def test_a_reviewer_is_looked_up_by_name_or_email_and_a_missing_or_double_match_is_refused(self) -> None:
        done = self.create("--work-item", "123", "--reviewer", "Ana Dev", "--reviewer", "ana.dev@acme.example", "--reviewer", "aaaaaaaa-0000-4000-8000-000000000009")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([one["id"] for one in self.sent("POST")[-1][1]["reviewers"]], ["aaaaaaaa-0000-4000-8000-000000000001", "aaaaaaaa-0000-4000-8000-000000000009"], "one person once; an identity id goes as it is")
        self.assertEqual([one["isRequired"] for one in self.sent("POST")[-1][1]["reviewers"]], [False, False])
        before = len(self.sent("POST"))
        none = self.create("--work-item", "123", "--reviewer", "Nobody Here")
        self.assertEqual(none.returncode, 1)
        self.assertIn("no person named Nobody Here", none.stderr)
        two = self.create("--work-item", "123", "--reviewer", "cara")
        self.assertEqual(two.returncode, 1)
        self.assertIn("more than one person", two.stderr)
        self.assertIn("cara.park@acme.example", two.stderr)
        self.assertEqual(len(self.sent("POST")), before, "refused before anything was sent")

    def kb(self, data) -> "Path":
        folder = self.root / "knowledge-base" / "company" / "tools" / "ado"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "pr-reviewers.json"
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    GOOD = {"schema_version": 1, "default": {"reviewers": [{"displayName": "Ana Dev", "uniqueName": "ana.dev@acme.example", "isRequired": False}], "workItemRequired": True},
            "repos": {"orders": {"reviewers": [{"displayName": "Lee, Morgan", "uniqueName": "morgan.lee@example.com", "isRequired": True}], "workItemRequired": False}}}

    def test_a_create_without_reviewers_is_refused_when_the_file_lists_some_and_none_is_added_for_you(self) -> None:
        self.kb(self.GOOD)
        done = self.create("--work-item", "123")
        self.assertEqual(done.returncode, 1)
        for word in ("ado pr reviewers --repo orders", '--reviewer "<displayName>"', "--required-reviewer", "none is added for you", "pr-reviewers.json"):
            self.assertIn(word, done.stderr)
        self.assertEqual(self.sent("POST"), [], "nothing was sent")
        self.kb({"schema_version": 1, "default": {"reviewers": []}})
        self.assertEqual(self.create("--work-item", "123").returncode, 0, "nothing lists or needs one: it goes as written")
        self.assertNotIn("reviewers", self.sent("POST")[-1][1])

    def test_the_knowledge_base_file_names_the_people_and_each_is_required_as_the_command_says(self) -> None:
        self.kb(self.GOOD)
        done = self.create("--required-reviewer", "Lee, Morgan", "--reviewer", "Ana Dev")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.sent("POST")[-1][1]["reviewers"], [{"id": "aaaaaaaa-0000-4000-8000-000000000001", "isRequired": False}, {"id": "aaaaaaaa-0000-4000-8000-000000000004", "isRequired": True}],
                         "a displayName of the file is looked up by its email; required per person")
        self.assertIn("Lee, Morgan (required)", done.stdout)
        self.assertNotIn("workItemRefs", self.sent("POST")[-1][1], "workItemRequired false for orders")
        before = len(self.sent("POST"))
        wrong = self.create("--reviewer", "Lee, Morgan")
        self.assertEqual(wrong.returncode, 1)
        self.assertIn("is a required reviewer in the knowledge base file: pass --required-reviewer", wrong.stderr)
        self.assertEqual(len(self.sent("POST")), before)
        done = self.create("--reviewer", "Cara Park")
        self.assertEqual([one["id"] for one in self.sent("POST")[-1][1]["reviewers"]], ["aaaaaaaa-0000-4000-8000-000000000002"], "the command may name another person")
        shown = self.ado("pr", "reviewers", "--repo", "orders")
        self.assertEqual(shown.returncode, 0, shown.stderr)
        for word in ("pr-reviewers.json", "repos.orders", "Lee, Morgan <morgan.lee@example.com> (required)", "not required by the file", "--required-reviewer"):
            self.assertIn(word, shown.stdout)
        self.assertEqual(json.loads(self.ado("--json", "pr", "reviewers").stdout)["reviewers"][0]["uniqueName"], "morgan.lee@example.com")

    def test_without_the_file_it_is_not_set_and_the_work_item_is_needed(self) -> None:
        shown = self.ado("pr", "reviewers", "--repo", "orders")
        self.assertIn("not set", shown.stdout)
        self.assertIn("ask_user", shown.stdout)
        before = len(self.sent("POST"))
        done = self.create()
        self.assertEqual(done.returncode, 1)
        self.assertIn("pass the task's linked work item with --work-item", done.stderr)
        self.assertEqual(self.create("--work-item", "123").returncode, 0, "no policy read, no file: the server decides, nothing is invented")
        self.assertNotIn("reviewers", self.sent("POST")[-1][1])
        self.assertEqual(len(self.sent("POST")), before + 1)

    def test_a_broken_file_is_refused_as_a_whole_with_the_file_and_the_entry_named(self) -> None:
        good = dict(self.GOOD)
        row = {"displayName": "X", "uniqueName": "x@example.com"}
        cases = [({**good, "extra": 1}, "unknown key(s) extra"), ({**good, "schema_version": 2}, "schema_version must be 1"),
                 ({**good, "repos": {"web": {"reviewers": [{"displayName": "X"}]}}}, "repos.web.reviewers[0] has no uniqueName"),
                 ({**good, "repos": {"web": {"reviewers": [row, {"uniqueName": "not-an-email"}]}}}, "repos.web.reviewers[1].uniqueName 'not-an-email' is not an email"),
                 ({**good, "default": {"reviewers": [dict(row, isRequired="yes")]}}, "default.reviewers[0].isRequired must be true or false"),
                 ({**good, "repos": {"web": {"workItemRequired": "no"}}}, "repos.web.workItemRequired must be true or false"),
                 ({**good, "default": {"reviewers": [dict(row, mail="x")]}}, "unknown key(s) mail"), ("{not json", "cannot be read")]
        for data, word in cases:
            path = self.kb(data)
            for command in (("pr", "reviewers", "--repo", "orders"),):
                done = self.ado(*command)
                self.assertEqual(done.returncode, 1, word)
                self.assertIn(word, done.stderr)
                self.assertIn(str(path), done.stderr, "names the file")
            done = self.create("--work-item", "123")
            self.assertEqual(done.returncode, 1, word)
            self.assertEqual(self.sent("POST"), [], f"nothing half-used: {word}")

    def test_when_a_reviewer_is_needed_and_the_file_gives_none_the_agent_is_told_to_ask(self) -> None:
        self.state["policy"] = self.POLICIES
        self.kb({"schema_version": 1, "default": {"reviewers": []}})
        need = self.create("--work-item", "123")
        self.assertEqual(need.returncode, 1)
        for word in ("ask the person who should approve", "ask_user", "company/tools/ado/pr-reviewers.json"):
            self.assertIn(word, need.stderr)
        self.assertEqual(self.sent("POST"), [])
        self.kb(self.GOOD)
        refused = self.create("--work-item", "123")
        self.assertEqual(refused.returncode, 1, "the file lists one: it must be on the command")
        self.assertIn("ado pr reviewers --repo orders", refused.stderr)
        self.assertEqual(self.create("--work-item", "123", "--required-reviewer", "Lee, Morgan").returncode, 0)

    def test_the_branch_policies_decide_when_they_can_be_read(self) -> None:
        self.state["policy"] = self.POLICIES
        need = self.create("--work-item", "123")
        self.assertEqual(need.returncode, 1)
        self.assertIn("needs an approver", need.stderr)
        self.assertIn("the branch policies", need.stderr)
        self.assertEqual(self.sent("POST"), [])
        self.assertIn("needs a work item", self.create("--reviewer", "Ana Dev").stderr)
        self.assertEqual(self.create("--work-item", "123", "--required-reviewer", "Ana Dev").returncode, 0)
        self.assertEqual(self.sent("POST")[-1][1]["reviewers"][0]["isRequired"], True)
        other = self.create(target="develop")
        self.assertEqual(other.returncode, 0, "no policy applies to develop: the policies decide, not the setting")
        defaults = self.ado("pr", "defaults", "--repo", "orders", "--target", "main")
        self.assertIn("needs a reviewer   yes", defaults.stdout)
        self.assertIn("minimum reviewers, work item linking", defaults.stdout)
        self.state["policy"] = None
        self.assertIn("could not be read", self.ado("pr", "defaults", "--repo", "orders", "--target", "main").stdout)

    def test_the_servers_refusal_is_printed_plainly(self) -> None:
        import http.server  # noqa: F401 - the stub answers 404 for an unknown path: a plain line, no traceback
        done = self.ado("pr", "create", "--repo", "nope-repo", "--source", "a", "--target", "b", "--title", "t", "--work-item", "123")
        self.assertEqual(done.returncode, 1)
        self.assertNotIn("Traceback", done.stderr)
        self.assertTrue(done.stderr.startswith("ado: Azure DevOps said 404"), done.stderr)

    def test_update_resolves_a_reviewer_by_name(self) -> None:
        done = self.ado("pr", "update", "12", "--required-reviewer", "Ana Dev")
        self.assertEqual(done.returncode, 0, done.stderr)
        path, body = [(path, body) for verb, path, body in self.seen if verb == "PUT"][0]
        self.assertIn("/pullrequests/12/reviewers/aaaaaaaa-0000-4000-8000-000000000001", path)
        self.assertEqual(body, {"vote": 0, "isRequired": True})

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
