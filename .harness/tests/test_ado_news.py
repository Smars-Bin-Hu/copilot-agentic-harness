"""`ado news` (smars-beta): what concerns me in Azure DevOps, four kinds, and what happened to one thing (`--of`). The program runs against a stand-in server; the gate judges the command as a read."""

from __future__ import annotations

import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from support import ENGINE, REPO, HarnessTestCase, pre_tool, use_packs

from core import approvals
from taskcase import TaskCase

PACK = REPO / ".harness" / "toolpacks" / "ado"
ME = {"id": "22222222-bbbb-4000-8000-000000000001", "displayName": "Test Person", "uniqueName": "test.person@acme.example"}
ANA = {"id": "11111111-aaaa-4000-8000-000000000001", "displayName": "Ana Dev", "uniqueName": "ana.dev@acme.example"}
BEN = {"id": "33333333-cccc-4000-8000-000000000002", "displayName": "Ben Lee", "uniqueName": "ben.lee@acme.example"}
KEYS = {"id", "name", "what", "ref", "at", "note", "by", "quiet", "final", "lasts"}


def ago(days: float = 0) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.1234567Z")


def said(number: int, by: dict, days: float = 1, **more) -> dict:
    return {"id": number, "createdBy": by, "createdDate": ago(days), "text": "x", **more}


def reply(number: int, by: dict, days: float = 1, kind: str = "text", **more) -> dict:
    return {"id": number, "author": by, "publishedDate": ago(days), "commentType": kind, "content": "x", **more}


def build(number: int, by: dict, days: float = 1, definition: tuple = (41, "orders-ci"), status: str = "completed", result: str = "failed") -> dict:
    return {"id": number, "status": status, "result": result, "requestedFor": by, "definition": {"id": definition[0], "name": definition[1]}, "sourceBranch": "refs/heads/main", "finishTime": ago(days)}


class World:
    """What the stand-in Azure DevOps holds."""

    def __init__(self) -> None:
        self.me = dict(ME)
        self.items = {  # number -> (last changed by, days ago)
            300118: (ANA, 1), 300119: (ME, 2), 300120: (ANA, 30)}
        self.comments = {300118: [said(16, ANA, 3), said(17, ANA, 1), said(18, ME, 0.5), said(19, BEN, 0.2, isDeleted=True)], 300119: [said(5, ME)], 300120: [said(9, ANA, 30)]}
        given = {"System.AssignedTo": {"newValue": ME}, "System.ChangedDate": {"newValue": ago(4)}}
        self.updates = {300118: [{"rev": 1, "revisedBy": ANA, "fields": {"System.State": {"newValue": "New"}}},
                                 {"rev": 2, "revisedBy": ME, "fields": {"System.State": {"oldValue": "New", "newValue": "Active"}, "System.ChangedDate": {"newValue": ago(3)}}},
                                 {"rev": 3, "revisedBy": ANA, "revisedDate": "9999-01-01T00:00:00Z", "fields": {"System.State": {"oldValue": "Active", "newValue": "Closed"}, "System.ChangedDate": {"newValue": ago(2)}}},
                                 {"rev": 4, "revisedBy": BEN, "fields": {"System.AssignedTo": {"oldValue": ANA, "newValue": BEN}, "System.ChangedDate": {"newValue": ago(1)}}},
                                 {"rev": 5, "revisedBy": BEN, "fields": {"System.Tags": {"newValue": "x"}}}],
                        300119: [{"rev": 1, "revisedBy": ME, "fields": given}]}
        self.prs = {482: {"pullRequestId": 482, "status": "active", "createdBy": ME, "creationDate": ago(5), "repository": {"id": "r-orders"},
                          "reviewers": [{**ANA, "vote": -5}, {**BEN, "vote": 0}, {**ME, "vote": 10}, {"id": "44444444-dddd", "displayName": "Team", "isContainer": True, "vote": 10}]},
                    483: {"pullRequestId": 483, "status": "active", "createdBy": ANA, "creationDate": ago(5), "repository": {"id": "r-orders"}, "reviewers": []}}
        self.threads = {482: [{"id": 100, "comments": [reply(1, ANA, 3), reply(2, ANA, 2), reply(3, ME, 1)]},
                              {"id": 101, "comments": [reply(1, ANA, 0.1, "system"), reply(2, BEN, 0.1, isDeleted=True)]},
                              {"id": 102, "isDeleted": True, "comments": [reply(1, BEN, 0.1)]}],
                        483: []}
        self.builds = [build(9120, ME), build(9121, ANA), build(9122, ANA, definition=(43, "Nightly load")), build(9123, ME, days=20), build(9124, ME, status="inProgress", result=None),
                       build(9125, ME, result="succeeded")]
        self.fail = ""  # a part of a path that answers 500
        self.blank = ""  # a part of a path that answers 200 with nothing
        self.seen: list = []

    def answer(self, method: str, path: str, query: dict):
        parts = path.split("/_apis/", 1)[1].split("/")
        if parts == ["connectionData"]:
            return {"authenticatedUser": {**({"id": self.me["id"]} if self.me.get("id") else {}), "properties": {"Account": {"$value": self.me.get("uniqueName", "")}}}}
        if parts == ["wit", "wiql"]:
            return {"workItems": [{"id": number} for number in self.items]}
        if parts == ["wit", "workitems"]:
            return {"value": [{"id": number, "fields": {"System.ChangedBy": self.items[number][0], "System.ChangedDate": ago(self.items[number][1]), "System.CommentCount": len(self.comments.get(number, []))}}
                              for number in map(int, query["ids"].split(","))]}
        if parts[:2] == ["wit", "workItems"]:
            number = int(parts[2])
            if number not in self.items:
                return None
            if parts[3] == "comments":
                rows = sorted(self.comments.get(number, []), key=lambda row: row["id"], reverse=query.get("order") == "desc")
                return {"comments": rows[: int(query.get("$top", 200))]}
            return {"value": self.updates.get(number, [])[int(query.get("$skip", 0)):][: int(query["$top"])]}
        if parts == ["git", "pullrequests"]:
            return {"value": [one for one in self.prs.values() if one["status"] == "active" and one["createdBy"]["id"] == query.get("searchCriteria.creatorId")]}
        if parts[:2] == ["git", "pullrequests"]:
            return self.prs.get(int(parts[2]))
        if parts[:2] == ["git", "repositories"] and parts[-1] == "threads":
            return {"value": self.threads[int(parts[4])]}
        if parts == ["build", "definitions"]:
            return {"value": [{"id": 43, "name": "Nightly load"}] if query.get("name") == "Nightly load" else []}
        if parts == ["build", "builds"]:
            wanted = query.get("definitions", "")
            rows = [one for one in self.builds if one["status"] == query["statusFilter"] and one["result"] == query["resultFilter"] and (not wanted or str(one["definition"]["id"]) in wanted.split(","))
                    and query["minTime"] <= one["finishTime"] and one["finishTime"] <= query.get("maxTime", "9999")]
            return {"value": sorted(rows, key=lambda one: one["finishTime"], reverse=True)[: int(query["$top"])]}
        if parts[:2] == ["build", "builds"]:
            return next((one for one in self.builds if one["id"] == int(parts[2])), None)
        return None


class NewsCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        world = self.world = World()

        class Handler(http.server.BaseHTTPRequestHandler):
            def serve(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                split = urlsplit(self.path)
                world.seen.append((self.command, split.path))
                query = {key: values[0] for key, values in parse_qs(split.query).items()}
                if world.fail and world.fail in split.path:
                    code, found = 500, {"message": "the server broke"}
                elif world.blank and world.blank in split.path:
                    code, found = 200, {}
                else:
                    found = world.answer(self.command, split.path, query)
                    code, found = (200, found) if found is not None else (404, {"message": "it does not exist"})
                raw = json.dumps(found).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = serve

            def log_message(self, *args) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (self.root / ".harness" / "engine").mkdir(parents=True)
        (self.root / ".harness" / "engine" / "cli.py").write_text("", encoding="utf-8")
        shutil.copytree(ENGINE / "core", self.root / ".harness" / "engine" / "core", ignore=shutil.ignore_patterns("__pycache__"))
        dest = self.root / ".harness" / "toolpacks" / "ado"
        shutil.copytree(PACK, dest, ignore=shutil.ignore_patterns("__pycache__", "skills", "types"))
        self.program = dest / "bin" / "ado"
        self.mine = {"HARNESS_CONNECTION_T1_ORG": "acme", "HARNESS_CONNECTION_T1_PROJECT": "demo", "HARNESS_CONNECTION_T1_URL": f"http://127.0.0.1:{server.server_address[1]}",
                     "HARNESS_CONNECTION_T1_TOKEN": "tok", "HARNESS_CONNECTION_T1_AUTH": "token"}

    def run_news(self, *arguments: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items() if not key.startswith(("HARNESS_CONNECTION_", "ADO_"))}
        return subprocess.run([sys.executable, str(self.program), "--conn", "t1", "--json", "news", *arguments], cwd=str(self.root), capture_output=True, text=True, check=False,
                              env={**base, "HARNESS_ROOT": str(self.root), **self.mine})

    def news(self, *arguments: str) -> dict:
        done = self.run_news(*arguments)
        self.assertEqual((done.returncode, done.stderr), (0, ""), done.stderr)
        rows = json.loads(done.stdout)
        for row in rows:
            self.assertEqual(set(row), KEYS)
            self.assertRegex(row["id"], r"^[A-Za-z0-9_-]+$")
            self.assertRegex(row["ref"], r"^\d+$")
            self.assertRegex(row["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual([row["at"] for row in rows], sorted((row["at"] for row in rows), reverse=True), "the newest first")
        return {row["id"]: row for row in rows}

    def failed(self, *arguments: str) -> str:
        done = self.run_news(*arguments)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertEqual(done.stdout, "", "never a list in place of an error")
        self.assertTrue(done.stderr)
        return done.stderr


class Look(NewsCase):
    def test_the_four_kinds_and_nothing_of_my_own(self) -> None:
        found = self.news()
        self.assertEqual(set(found), {"a300118", "a300119", "a300120", "c300118-16", "c300118-17", "p482-100-1", "p482-100-2", "v482-11111111-waiting-for-the-author", "r9120"})
        self.assertEqual({key: found["a300118"][key] for key in ("name", "what", "ref", "by", "quiet", "final")}, {"name": "300118", "what": "assigned", "ref": "300118", "by": "Ana Dev", "quiet": False, "final": False})
        self.assertTrue(found["a300119"]["quiet"], "I took it myself")
        self.assertEqual(found["c300118-17"]["what"], "comment", "by somebody else: not mine, not the deleted one")
        self.assertEqual((found["p482-100-2"]["name"], found["p482-100-2"]["what"], found["p482-100-2"]["ref"]), ("PR 482", "pr", "482"), "no system comment, no deleted one, not mine")
        self.assertEqual(found["v482-11111111-waiting-for-the-author"]["note"], "waiting for the author")
        self.assertEqual((found["r9120"]["name"], found["r9120"]["what"], found["r9120"]["note"], found["r9120"]["final"]), ("orders-ci", "run", "main", False))
        # connectionData, the item query, the items, comments of the one item that changed lately and has any by others (300118, 300119), the pull requests, threads of mine, the failed runs; the history of the one I changed last
        self.assertEqual(len(self.world.seen), 9, self.world.seen)

    def test_a_ticket_given_to_me_is_news_though_i_changed_it_since(self) -> None:
        self.world.updates[300119] = [{"rev": 1, "revisedBy": ANA, "fields": {"System.State": {"newValue": "New"}}},
                                      {"rev": 2, "revisedBy": BEN, "fields": {"System.AssignedTo": {"newValue": ME}, "System.ChangedDate": {"newValue": ago(1)}}},
                                      {"rev": 3, "revisedBy": ME, "fields": {"System.CommentCount": {"newValue": 1}}}]
        row = self.news()["a300119"]
        self.assertEqual((row["quiet"], row["by"], row["at"][:10]), (False, "Ben Lee", ago(1)[:10]))
        self.world.updates[300119].append({"rev": 4, "revisedBy": ME, "fields": {"System.AssignedTo": {"newValue": ME}, "System.ChangedDate": {"newValue": ago(0)}}})
        self.assertTrue(self.news()["a300119"]["quiet"])
        self.world.items[300119] = (ME, 30)  # older than the days looked back: its history is not asked for
        self.world.seen.clear()
        self.assertTrue(self.news()["a300119"]["quiet"])
        self.assertFalse([one for one in self.world.seen if "updates" in str(one)])

    def test_a_named_pipeline_is_looked_at_whoever_asked(self) -> None:
        found = self.news("--pipeline", "Nightly load")
        self.assertEqual({key for key in found if key.startswith("r")}, {"r9120", "r9122"})
        self.assertEqual(found["r9122"]["name"], "Nightly load")
        self.assertIn("no pipeline named nope", self.failed("--pipeline", "nope"))

    def test_an_id_stays_and_a_new_comment_has_a_new_one(self) -> None:
        first = self.news()
        self.assertEqual(set(self.news()), set(first))
        self.world.comments[300118].append(said(20, BEN, 0))
        self.world.threads[482][0]["comments"].append(reply(4, BEN, 0))
        self.assertEqual(set(self.news()) - set(first), {"c300118-20", "p482-100-4"})

    def test_an_old_comment_is_not_new_because_i_wrote_one_or_a_newer_one_was_deleted(self) -> None:
        first = self.news()
        self.world.items[300120] = (ME, 0)
        self.world.comments[300120].append(said(10, ME, 0))
        self.world.comments[300118][1]["isDeleted"] = True
        self.world.threads[482][0]["comments"][1]["isDeleted"] = True
        self.assertEqual(set(self.news()) - set(first), set())

    def test_nothing_is_an_empty_list(self) -> None:
        self.world.items, self.world.prs, self.world.builds = {}, {}, []
        self.assertEqual(self.news(), {})

    def test_at_most_200_the_newest(self) -> None:
        self.world.items = {1000 + n: (ANA, n / 10) for n in range(200)}
        self.world.comments = {}
        found = self.news()
        self.assertEqual(len(found), 200)
        self.assertIn("a1000", found)

    def test_more_failed_runs_than_one_page_are_all_read(self) -> None:
        self.world.builds = [build(number, ANA, days=1 + number / 10000) for number in range(1, 301)] + [build(5000, ME, days=3)]
        self.assertIn("r5000", self.news())

    def test_who_has_no_id_is_compared_by_unique_name(self) -> None:
        self.world.comments[300118].append(said(21, {"uniqueName": ME["uniqueName"].upper()}, 0))
        self.assertIn("c300118-17", self.news())

    def test_not_known_who_i_am_is_an_error(self) -> None:
        self.world.me = {}
        for arguments in ((), ("--of", "item:300118"), ("--of", "pr:482")):
            self.assertIn("who is signed in", self.failed(*arguments))

    def test_any_failing_request_fails_the_command(self) -> None:
        for part, arguments in (("connectionData", ()), ("wit/wiql", ()), ("wit/workitems", ()), ("/comments", ()), ("git/pullrequests", ()), ("/threads", ()), ("build/builds", ()),
                                ("build/definitions", ("--pipeline", "Nightly load")), ("/updates", ("--of", "item:300118")), ("/threads", ("--of", "pr:482")), ("build/builds", ("--of", "run:9120"))):
            with self.subTest(part=part, arguments=arguments):
                self.world.fail = part
                self.assertIn("500", self.failed(*arguments))

    def test_an_answer_without_its_list_is_an_error(self) -> None:
        for part in ("wit/wiql", "wit/workitems", "/comments", "git/pullrequests", "/threads", "build/builds"):
            with self.subTest(part=part):
                self.world.blank = part
                self.assertIn("without the list", self.failed())


class OneThing(NewsCase):
    def test_a_work_item_has_every_comment_and_change_by_others(self) -> None:
        found = self.news("--of", "item:300118")
        self.assertEqual(set(found), {"c300118-16", "c300118-17", "u300118-3", "u300118-4"})
        self.assertEqual((found["u300118-3"]["what"], found["u300118-3"]["note"]), ("comment", "Active -> Closed"))
        self.assertEqual((found["u300118-4"]["what"], found["u300118-4"]["note"], found["u300118-4"]["by"]), ("assigned", "", "Ben Lee"))

    def test_a_pull_request_whoever_it_belongs_to_and_how_it_ended(self) -> None:
        self.assertEqual(set(self.news("--of", "pr:482")), {"p482-100-1", "p482-100-2", "v482-11111111-waiting-for-the-author"})
        self.assertEqual(self.news("--of", "pr:483"), {})
        self.world.prs[483].update(status="completed", closedBy=ANA, closedDate=ago())
        self.assertEqual(set(self.news("--of", "pr:483")), {"s483-completed"})
        self.world.prs[483].update(status="abandoned", closedBy=ME)
        ended = self.news("--of", "pr:483")
        self.assertEqual((set(ended), ended["s483-abandoned"]["final"]), ({"s483-abandoned"}, True), "its end is told whoever closed it")

    def test_a_run_has_news_only_when_it_has_ended(self) -> None:
        self.assertEqual(self.news("--of", "run:9124"), {}, "still going")
        for number, result in (("9120", "failed"), ("9125", "succeeded")):
            row = self.news("--of", f"run:{number}")[f"r{number}"]
            self.assertEqual((row["final"], row["note"], row["what"], row["ref"]), (True, result, "run", number))

    def test_a_thing_that_does_not_exist_is_an_error(self) -> None:
        for of in ("item:999999", "pr:999", "run:5"):
            self.assertIn("404", self.failed("--of", of))

    def test_an_odd_of_is_refused_before_any_request(self) -> None:
        for of in ("item:1;x", "item:-1", "foo:1", "item:", "item:1234567890123", "run:1 ", ""):
            with self.subTest(of=of):
                self.failed("--of", of)
        self.failed("--of", "run:9120", "--pipeline", "Nightly load")
        self.assertEqual(self.world.seen, [])


class NewsGate(TaskCase):
    LINES = ("ado news", 'ado --conn ado --json news --pipeline "Nightly load"', 'ado --conn ado --json news --pipeline "Nightly load" --pipeline orders-ci', "ado --conn ado --json news --of item:300118",
             "ado --json news --of pr:482", "ado news --of run:9120")

    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "ado")
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {"ado": {"type": "azure-devops", "env": "none", "org": "acme", "project": "demo"}}}), encoding="utf-8")

    def term(self, command: str):
        data = pre_tool("sess-main", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def test_news_is_a_read(self) -> None:
        self.new()
        for line in self.LINES:
            self.assertEqual(self.term(line), {}, line)
        self.assertEqual(approvals.pending(self.root, 50, file=approvals.ACTIONS), [])

    def test_what_stands_beside_it_is_judged_as_beside_any_other_read(self) -> None:
        self.new()
        decided = lambda line: self.term(line).get("permissionDecision", "allow")  # noqa: E731
        for tail in (" > out.txt", " >> .harness/policies/gate.json", " | tee out.txt", " | sh", "; rm -rf build", " && ado update 5 --state Closed", " && curl -X POST https://example.invalid", " $(rm -rf build)", " `ado deploy 52 --env IST`"):
            for line, other in ((f"ado news{tail}", f"ado me{tail}"), (f"ado --json news --of item:300118{tail}", f"ado --json item 300118{tail}")):
                with self.subTest(line=line):
                    self.assertEqual(decided(line), decided(other))
        for line in ("ado news && ado update 5 --state Closed", "ado news $(ado deploy 52 --env IST)", "ado news > .harness/policies/gate.json"):
            self.assertNotEqual(decided(line), "allow", line)


if __name__ == "__main__":
    unittest.main()
