"""1.9.x: the task page in parts (`taskparts`, `POST /api/part`, the first HTML of the hub core). The parts put together must be what `Board._desk` gives."""

from __future__ import annotations

import json
import re
import threading
import unittest
from typing import Any, Dict, List
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
from taskcase import NAME, TASK
from test_boardstream import HubCase

from core import tasks
from modules.task import boardserve, callrecord, evidence, taskdesk, taskfiles, taskparts, task as task_ops, taskreview, tasksnap, tasktrace

TIME_KEYS = ("as_of", "waited_s", "unheld_s", "waiting_s")
DATA = re.compile(r'<script type="application/json" id="data">(.*?)</script>', re.S)


def plain(value: Any) -> Any:
    """What a browser would get: JSON, without the keys that change with the clock."""
    return taskparts.steady(json.loads(json.dumps(value, default=str)))


class Staged(HubCase):
    """The board with the hub core and tasks of several kinds and states."""

    def make_link(self) -> Any:
        self.boards: List[Any] = []
        original = boardserve.Board.__init__

        def init(board: Any, *args: Any, **kwargs: Any) -> None:
            self.boards.append(board)
            original(board, *args, **kwargs)

        patch = mock.patch.object(boardserve.Board, "__init__", init)
        patch.start()
        self.addCleanup(patch.stop)
        return super().make_link()

    @property
    def board(self) -> Any:
        return self.boards[0]

    def stage(self) -> List[str]:
        """job1 (dev, open, with files, scripts, a requirement, review rounds), a dev task with an earlier round, a test task, an RCA, a design, a Q&A and a closed Q&A. Slow (a command each): the tests that need only job1 call `stage_job`."""
        names = self.stage_job()
        self.prompt("hello", session="s-two")
        self.new(name="two", kind="dev", session="s-two")
        with task_ops.locked(self.root, f"{tasks.TASKS_DIR}/two") as data:
            data["rounds"] = [{"round": 1, "started_at": "", "plan": {}, "promote": {"state": "done"}, "branch": "b1", "dev": "", "diff_file": "", "plan_file": "", "files": [], "deletes": []}]
            data["round"] = 2
            data["events"] = [{"at": "", "round": 1, "what": "review", "detail": "n=1"}]
        names.append("two")
        for name, kind in (("tst", "test"), ("rcaone", "rca"), ("designone", "design"), ("qaone", "qa"), ("doneone", "qa")):
            session = f"s-{name}"
            self.prompt("hello", session=session)
            self.new(name=name, kind=kind, session=session)
            names.append(name)
        (self.root / TASK.replace(NAME, "tst") / "TEST-GUIDE.md").write_text("# Guide\n\n- DEV\n- IST\n", encoding="utf-8")
        (self.root / TASK.replace(NAME, "rcaone") / "RCA.md").write_text("# RCA\n\nwhy\n", encoding="utf-8")
        (self.root / TASK.replace(NAME, "qaone") / "OTHER.md").write_text("# Other\n", encoding="utf-8")
        task_ops.close(self.root, "doneone")
        return names

    def stage_job(self) -> List[str]:
        (self.task / "TODO.md").write_text("- [x] a\n- [ ] b\n", encoding="utf-8")
        (self.task / "IMPACT.md").write_text("# Impact\n\nsome\n", encoding="utf-8")
        self.approve_plan()
        self.fetch("repo_b/src/a.sql")
        self.dev("repo_b/src/a.sql", "select 1, 2;\n")
        self.dev("_server/run.sql", "select 3;\n")
        (self.task / "RUNS" / "r1").mkdir(parents=True)
        digest = tasksnap.results_digest(self.root, TASK)
        folder = self.task / "REVIEW"
        for number, text in ((1, "# VERDICT: FAIL\n\n- `a.sql:3` wrong\n"), (2, "VERDICT: PASS\n")):
            (folder / f"round-{number:03d}").mkdir(parents=True)
            (folder / f"round-{number:03d}" / "verdict.md").write_text(text, encoding="utf-8")
        with task_ops.locked(self.root, TASK) as data:
            review = taskreview.state_of(data)
            review["n"] = 1
            review["rounds"] += [{"number": 1, "task_round": data["round"], "ordinal": 1, "verdict": "FAIL", "digest": "old", "started_at": "2026-10-20T01:00:00+00:00"},
                                 {"number": 2, "task_round": data["round"], "ordinal": 2, "verdict": "PASS", "digest": digest, "started_at": "2026-10-20T02:00:00+00:00"}]
        return [NAME]

    def post(self, path: str, body: Dict[str, Any], paired: bool = True) -> Any:
        status, data, headers = self.request("POST", path, body, cookie=self.pair() if paired else "")
        data.pop("language", None)  # every answer of the board says the language it speaks
        return status, data, headers

    def full(self, name: str, tree: bool = True) -> Dict[str, Any]:
        return self.board._desk(name, tree)

    def parts_of(self, name: str, which: Any = taskparts.PARTS) -> Dict[str, Dict[str, Any]]:
        return {part: self.board.part_value(name, part) for part in which}


class MergeTests(Staged):
    def test_the_parts_put_together_are_the_desk_key_by_key_for_every_kind_and_state(self) -> None:
        names = self.stage()
        for name in names:
            seen: Dict[str, str] = {}
            for part, value in self.parts_of(name).items():  # every key of the desk is in one part and no key is in two
                for key in value:
                    if part != "tree":  # the tree goes inside `trace`
                        self.assertNotIn(key, seen, f"{name}: {key} in {part} and {seen.get(key)}")
                        seen[key] = part
            self.assertEqual(sorted(set(seen) - set(taskparts.NEW_KEYS)), sorted(self.full(name)), name)
            core = self.board.part_value(name, "core")  # the documents of the core are built as the documents part builds them
            whole = {item["name"]: item for item in self.board.part_value(name, "docs")["docs"]}
            for item in core["docs_core"]:
                self.assertEqual(item, whole[item["name"]], name)
            self.assertLessEqual({item["name"] for item in core["docs_core"]}, set(taskparts.CORE_DOCS))
            desk = plain(self.full(name))
            got = plain(taskparts.merged(self.parts_of(name)))
            self.assertEqual(sorted(got), sorted(desk), name)
            for key in desk:
                self.assertEqual(got[key], desk[key], f"{name}: {key}")
            without_tree = plain(taskparts.merged(self.parts_of(name, [part for part in taskparts.PARTS if part != "tree"])))
            self.assertEqual(without_tree["trace"], plain(self.full(name, False))["trace"], name)  # the desk of the first HTML has no tree
        job = [item["name"] for item in self.board.part_value(NAME, "core")["docs_core"]]
        self.assertEqual(job[:3], ["TASK.md", "REQ.md", "PLAN.md"])
        self.assertIn("TODO.md", job)
        self.assertNotIn("IMPACT.md", job)

class PlaceholderTests(Staged):
    def test_every_placeholder_has_the_type_and_the_keys_of_the_real_value(self) -> None:
        holders = taskparts.placeholders()
        self.assertEqual(sorted(holders), sorted(key for part, keys in taskparts.KEYS.items() for key in keys if part != "tree"))
        for name in self.stage():
            desk = self.full(name)
            for key, holder in holders.items():
                real = desk[key]
                if holder is None:  # a key that is None when there is nothing: scripts, test, intake, commit
                    self.assertTrue(real is None or isinstance(real, dict), (name, key))
                    continue
                self.assertIsNotNone(real, (name, key))
                self.assertIs(type(holder), type(real), (name, key))
                if isinstance(holder, dict):
                    optional = {"sources", "tree"} if key == "trace" else set()
                    self.assertEqual(sorted(set(holder) - optional), sorted(set(real) - optional), (name, key))
                    for inner, value in holder.items():
                        if value is not None and inner in real and real[inner] is not None:
                            self.assertIs(type(value), type(real[inner]), (name, key, inner))

    def test_the_placeholders_are_new_each_time(self) -> None:
        taskparts.placeholders()["files"].append(1)
        self.assertEqual(taskparts.placeholders()["files"], [])

    def test_the_first_page_has_the_core_and_the_placeholders_and_the_versions(self) -> None:
        self.stage_job()
        page = self.request("GET", "/task/" + NAME)[1]["text"]
        desk = json.loads(DATA.search(page).group(1))["desk"]
        core = self.board.part_value(NAME, "core")
        for key in core:
            if key not in ("parts", "as_of"):
                self.assertEqual(plain(desk[key]), plain(core[key]), key)
        for key, holder in taskparts.placeholders().items():
            self.assertEqual(desk[key], holder, key)
        self.assertEqual(sorted(desk["parts"]), sorted(taskparts.PARTS))
        self.assertEqual([part for part, v in desk["parts"].items() if v], ["core"])
        self.assertEqual(self.post("/api/part", {"task": NAME, "part": "core", "have": desk["parts"]["core"]})[1], {"same": True}, "the page's core is the version the board kept")


class VersionTests(Staged):
    def setUp(self) -> None:
        super().setUp()
        self.stage_job()

    def test_the_same_value_is_the_same_version_and_a_changed_file_a_higher_one(self) -> None:
        first = self.board.part(NAME, "files", 0)
        self.assertGreater(first["v"], 0)
        self.assertEqual(self.board.part(NAME, "files", first["v"]), {"same": True})
        self.assertEqual(self.board.part(NAME, "files", 0)["v"], first["v"], "no version held: the value, not `same`")
        (self.task / "new_note.txt").write_text("x", encoding="utf-8")
        second = self.board.part(NAME, "files", first["v"])
        self.assertGreater(second["v"], first["v"])
        self.assertIn("new_note.txt", [item["path"] for item in second["value"]["files"]])
        self.assertEqual(self.board.part(NAME, "files", second["v"]), {"same": True})

    def test_a_version_the_board_does_not_know_gets_the_value(self) -> None:
        v = self.board.part(NAME, "review", 0)["v"]
        for have in (v + 7, -1, "x", None, True, v + 0.5):
            got = self.board.part(NAME, "review", have)
            self.assertEqual(got["v"], v, have)
            self.assertIn("review", got["value"])

    def test_each_part_reads_its_own_files(self) -> None:
        for part, change in (("docs", lambda: (self.task / "IMPACT.md").write_text("# Impact\n\nother\n", encoding="utf-8")),
                             ("changes", lambda: self.dev("repo_b/src/a.sql", "select 1, 2, 3;\n")),
                             ("scripts", lambda: self.dev("_server/run.sql", "select 4, 5, 6;\n")),
                             ("core", lambda: (self.task / "TODO.md").write_text("- [x] a\n- [x] b\n", encoding="utf-8")),
                             ("intake", lambda: (self.task / "REQ" / "n.md").parent.mkdir(exist_ok=True) or (self.task / "REQ" / "n.md").write_text("n", encoding="utf-8"))):
            v = self.board.part(NAME, part, 0)["v"]
            self.assertEqual(self.board.part(NAME, part, v), {"same": True}, part)
            change()
            got = self.board.part(NAME, part, v)
            self.assertGreater(got.get("v") or 0, v, part)

    def test_the_value_of_the_core_carries_the_versions_known_now(self) -> None:
        files = self.board.part(NAME, "files", 0)["v"]
        core = self.board.part(NAME, "core", 0)
        self.assertEqual((core["value"]["parts"]["core"], core["value"]["parts"]["files"], core["value"]["parts"]["trace"]), (core["v"], files, 0))
        self.board.part(NAME, "files", 0)
        self.assertEqual(self.board.part(NAME, "core", core["v"]), {"same": True}, "asking for another part does not change the core")


class HubRowTests(Staged):
    """A part but `core` takes the task's folder and whether it is open from the row the hub holds: building the row again walks the whole task folder."""

    def test_with_the_hubs_row_every_part_is_the_same_and_the_row_is_not_built_again(self) -> None:
        self.stage_job()
        row = taskdesk.row_of(self.root, NAME)
        plain = {part: taskparts.part_value(self.root, NAME, part, self.board.served) for part in taskparts.KEYS}
        with mock.patch.object(taskdesk, "row_of", side_effect=AssertionError("the row was built again")):
            for part in taskparts.KEYS:
                self.assertEqual(json.dumps(taskparts.steady(taskparts.part_value(self.root, NAME, part, self.board.served, dict(row))), sort_keys=True, default=str),
                                 json.dumps(taskparts.steady(plain[part]), sort_keys=True, default=str), part)

    def test_a_row_of_another_name_or_of_a_folder_that_is_gone_is_not_trusted(self) -> None:
        self.stage_job()
        row = taskdesk.row_of(self.root, NAME)
        calls: List[str] = []
        real = taskdesk.row_of
        with mock.patch.object(taskdesk, "row_of", side_effect=lambda root, name: (calls.append(name), real(root, name))[1]):
            taskparts.part_value(self.root, NAME, "files", self.board.served, dict(row, name="another"))
            taskparts.part_value(self.root, NAME, "files", self.board.served, dict(row, task="tasks/not-there"))
            taskparts.part_value(self.root, NAME, "files", self.board.served, {})
            taskparts.part_value(self.root, NAME, "files", self.board.served, None)
        self.assertEqual(calls, [NAME] * 4)

    def test_the_board_gives_the_hubs_row_and_none_without_a_hub(self) -> None:
        self.stage_job()
        self.assertIsNone(boardserve.Board(self.root, False, 0, []).hub_row(NAME))
        row = taskdesk.row_of(self.root, NAME)

        class Hub:
            def current(self) -> Dict[str, Any]:
                return {"rows": {NAME: row}}

        board = boardserve.Board(self.root, False, 0, [])
        board.hub = Hub()
        self.assertEqual(board.hub_row(NAME)["task"], row["task"])
        self.assertIsNone(board.hub_row("nobody"))


class VersionUnitTests(unittest.TestCase):
    def test_the_numbers_start_where_the_board_says_so_a_run_never_gives_a_number_of_the_run_before(self) -> None:
        before, after = taskparts.Versions(base=1000), taskparts.Versions(base=5000)
        self.assertEqual(before.note("a", "core", {"x": 1}), 1001)
        self.assertEqual(before.note("a", "core", {"x": 2}), 1002)
        self.assertEqual(after.note("a", "core", {"x": 3}), 5001)  # the page held 1001 or 1002: neither is "the same"
        self.assertGreater(taskparts.answer(after, "a", "docs", {"docs": []}, 1001)["v"], 5001)

    def test_a_task_dropped_from_the_store_and_asked_again_gets_a_higher_number_than_any_before(self) -> None:
        versions = taskparts.Versions(kept=1)
        first = [versions.note("a", "core", {"x": n}) for n in range(5)][-1]
        versions.note("b", "core", {"x": 0})  # `a` is dropped
        self.assertGreater(versions.note("a", "core", {"x": 4}), first)  # a page of `a` that still holds `first` takes this answer

    def test_the_clock_alone_is_no_change(self) -> None:
        versions = taskparts.Versions()
        self.assertEqual(versions.note("a", "core", {"as_of": "1", "waited_s": 1.0, "chat": {"waiting_s": 2, "x": 1}, "unheld_s": 3}), 1)
        self.assertEqual(versions.note("a", "core", {"as_of": "2", "waited_s": 9.0, "chat": {"waiting_s": 5, "x": 1}, "unheld_s": 4}), 1)
        self.assertEqual(versions.note("a", "core", {"as_of": "2", "chat": {"x": 2}}), 2)

    def test_only_the_last_sixty_tasks_are_kept_and_a_use_renews_a_task(self) -> None:
        versions = taskparts.Versions()
        for number in range(60):
            versions.note(f"t{number}", "core", {"n": number})
        versions.note("t0", "core", {"n": 0})  # used again: no longer the oldest
        versions.note("t60", "core", {"n": 60})
        self.assertEqual(versions.current("t0")["core"], 1)
        self.assertEqual(versions.current("t1")["core"], 0, "the least recently used one is forgotten")
        self.assertEqual(len(versions.tasks), 60)

    def test_many_threads_asking_do_not_break_the_numbers(self) -> None:
        versions = taskparts.Versions()
        errors: List[Exception] = []

        def work(seed: int) -> None:
            try:
                for turn in range(200):
                    versions.note(f"t{turn % 80}", taskparts.PARTS[turn % len(taskparts.PARTS)], {"s": seed, "t": turn})
                    versions.current(f"t{turn % 80}")
            except Exception as error:  # noqa: BLE001 - the test reports it
                errors.append(error)

        threads = [threading.Thread(target=work, args=(seed,)) for seed in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(errors, [])
        self.assertLessEqual(len(versions.tasks), 60)


class MergeUnitTests(unittest.TestCase):
    def test_merging_puts_the_core_documents_over_the_same_names(self) -> None:
        core = {"docs_core": [{"name": "TASK.md", "blocks": ["new"], "cut": False}], "x": 1, "hints": {}, "parts": {}}
        self.assertEqual(taskparts.merged({"core": core})["docs"], core["docs_core"])
        both = taskparts.merged({"core": core, "docs": {"docs": [{"name": "TASK.md", "blocks": ["old"], "cut": False}, {"name": "A.md", "blocks": [], "cut": False}]}})
        self.assertEqual([item["blocks"] for item in both["docs"]], [["new"], []])
        self.assertEqual(sorted(both), ["docs", "x"])


def own_tabs(desk: Dict[str, Any]) -> List[str]:
    """The tabs `ownTab` of desk.js shows for the whole desk of a task of a served page, not an earlier round (the rules written again here on purpose)."""
    names = {item["name"]: item for item in desk["docs"]}
    kind, open_ = desk["kind"], desk["status"] == "open"
    files = {"overview": "TASK.md", "req": "REQ.md", "plan": "PLAN.md", "todo": "TODO.md", "log": "LOG.md", "design": "DESIGN.md", "rca": "RCA.md"}
    writes_back = kind in ("dev", "kb")
    found = {"live", "overview", "history"}
    for tab in ("design", "rca"):
        if files[tab] in names or (kind == tab and open_):
            found.add(tab)
    if writes_back or (kind != "test" and "PLAN.md" in names):
        found.add("plan")
    if writes_back:
        found.add("changes")
    for tab in ("todo", "log", "req"):
        if files[tab] in names:
            found.add(tab)
    if desk["scripts"]:
        found.add("scripts")
    if desk["test"]:
        found.add("test")
    if desk["evidence"] or desk["calls"]:
        found.add("evidence")
    review = desk["review"]
    if review["n"] > 0 or review["rounds"] or review["after"]:
        found.add("review")
    if desk["files"]:
        found.add("files")
    if desk["trace"] and desk["trace"]["entries"]:
        found.add("trace")
    if desk["intake"]:
        found.add("intake")
    extra = [item for item in desk["docs"] if not any(files[tab] == item["name"] and tab in found for tab in files) and item["name"] != "REQ.md" and not (desk["test"] and item["name"] == "TEST-GUIDE.md") and not (desk["commit"] and item["name"] == "COMMIT-MESSAGE.md")]
    if extra:
        found.add("docs")
    return sorted(found)


class HintTests(Staged):
    def test_a_tab_that_is_there_has_its_hint_and_a_hint_without_a_tab_is_rare(self) -> None:
        shown, wrong = set(), []
        names = self.stage()
        for name in names:
            desk = self.full(name)
            hints = self.board.part_value(name, "core")["hints"]
            self.assertTrue(all(value is True for value in hints.values()), name)
            there = own_tabs(desk)
            for tab in there:
                self.assertTrue(hints.get(tab), f"{name}: tab {tab} is there, its hint is not ({sorted(hints)})")
                shown.add(tab)
            wrong += [(name, tab) for tab in hints if tab not in there]
        self.assertGreaterEqual(shown, {"live", "overview", "req", "plan", "todo", "changes", "scripts", "test", "rca", "review", "files", "docs", "history", "intake"})
        self.assertEqual({tab for _name, tab in wrong}, {"trace"}, wrong)  # the one guess that can be wrong: a session whose log has no tool call yet (every staged task has such a log)
        qa = self.board.part_value("qaone", "core")["hints"]
        for tab in ("changes", "test", "review", "scripts", "plan"):
            self.assertNotIn(tab, qa)
        self.assertIn("test", self.board.part_value("tst", "core")["hints"])

    def test_hints_read_no_content(self) -> None:
        row, task, data = taskparts.context(self.root, NAME)
        with mock.patch.object(taskfiles, "listing", side_effect=AssertionError("listing")), mock.patch("pathlib.Path.read_text", side_effect=AssertionError("read_text")), \
                mock.patch("pathlib.Path.read_bytes", side_effect=AssertionError("read_bytes")):
            self.assertTrue(taskparts.hints(self.root, row, task, data)["files"])


class CoreCostTests(Staged):
    def test_the_core_runs_none_of_the_expensive_builders(self) -> None:
        names = self.stage()
        boom = AssertionError("an expensive builder ran for the core")
        with mock.patch.object(taskdesk, "changed", side_effect=boom), mock.patch.object(taskfiles, "listing", side_effect=boom), mock.patch.object(taskdesk, "reviews", side_effect=boom), \
                mock.patch.object(taskdesk, "documents", side_effect=boom), mock.patch.object(tasktrace, "of_task", side_effect=boom), mock.patch.object(tasktrace, "held_tree", side_effect=boom), \
                mock.patch.object(evidence, "listing", side_effect=boom), mock.patch.object(callrecord, "listing", side_effect=boom), mock.patch.object(taskdesk, "past_rounds", side_effect=boom), \
                mock.patch.object(taskdesk, "testing", side_effect=boom), mock.patch.object(taskdesk, "intake_view", side_effect=boom), mock.patch.object(taskdesk, "scripts", side_effect=boom):
            for name in names:
                self.assertEqual(self.board.part(name, "core", 0)["value"]["name"], name)
                self.assertEqual(self.post("/api/part", {"task": name, "part": "core"})[0], 200)
                self.assertEqual(self.request("GET", "/task/" + name)[0], 200)

    def test_a_part_does_not_run_the_builders_of_another_one(self) -> None:
        self.stage_job()
        boom = AssertionError("a builder of another part ran")
        with mock.patch.object(taskdesk, "changed", side_effect=boom), mock.patch.object(tasktrace, "of_task", side_effect=boom), mock.patch.object(taskdesk, "past_rounds", side_effect=boom):
            self.assertIn("files", self.board.part(NAME, "files", 0)["value"])
            self.assertIn("review", self.board.part(NAME, "review", 0)["value"])
            self.assertIn("docs", self.board.part(NAME, "docs", 0)["value"])


class EndpointTests(Staged):
    def setUp(self) -> None:
        super().setUp()
        self.stage_job()

    def test_an_unknown_part_is_a_bad_request_and_an_unknown_task_is_gone(self) -> None:
        self.assertEqual(self.post("/api/part", {"task": NAME, "part": "nope"})[0], 400)
        self.assertEqual(self.post("/api/part", {"task": NAME})[0], 400)
        self.assertEqual(self.post("/api/part", {"task": NAME, "part": "tree "})[0], 400)
        status, data, _ = self.post("/api/part", {"task": "no_such_task", "part": "files"})
        self.assertEqual((status, data.get("gone")), (404, True))
        status, data, _ = self.post("/api/part", {"task": "no_such_task", "part": "core"})
        self.assertEqual((status, data.get("gone")), (404, True))
        self.assertEqual(self.post("/api/part", {"task": "", "part": "core"})[0], 404)

    def test_an_unpaired_browser_is_refused(self) -> None:
        status, data, _ = self.post("/api/part", {"task": NAME, "part": "core"}, paired=False)
        self.assertEqual((status, data.get("unpaired")), (403, True))
        self.assertEqual(self.request("POST", "/api/part", {"task": NAME, "part": "core"}, cookie=self.pair(), header=False)[0], 403)

    def test_the_answers_over_http(self) -> None:
        status, data, _ = self.post("/api/part", {"task": NAME, "part": "files", "have": 0})
        self.assertEqual(status, 200)
        self.assertTrue(data["value"]["files"])
        self.assertEqual(self.post("/api/part", {"task": NAME, "part": "files", "have": data["v"]})[1], {"same": True})
        self.assertEqual(self.post("/api/part", {"task": NAME, "part": "files", "have": data["v"] + 9})[1]["v"], data["v"])
        self.assertEqual(self.post("/api/part", {"task": NAME, "part": "tree"})[1]["value"].keys(), {"tree"})

    def test_the_path_is_a_read_and_the_hub_is_not_touched(self) -> None:
        self.assertIn("/api/part", boardserve.KNOWN_POST)
        self.assertIn("/api/part", boardserve.READ_ONLY)
        self.hub.touched.clear()
        for part in taskparts.PARTS:
            self.post("/api/part", {"task": NAME, "part": part})
        self.assertEqual(self.hub.touched, [])

    def test_a_core_that_disagrees_with_the_hubs_row_tells_the_hub(self) -> None:
        self.hub.rows[NAME] = {"name": NAME, "state": "an-old-state", "waiting": "x", "waiting_why": "y"}
        self.hub.touched.clear()
        self.post("/api/part", {"task": NAME, "part": "core"})
        self.assertEqual(self.hub.touched, [(NAME, "state")])
        self.post("/api/part", {"task": NAME, "part": "core"})
        self.assertEqual(self.hub.touched, [(NAME, "state")], "once for each difference")

    def test_the_desk_endpoint_is_as_before(self) -> None:
        status, data, _ = self.post("/api/desk", {"task": NAME})
        self.assertEqual(status, 200)
        self.assertEqual(plain(data["desk"]), plain(self.full(NAME, False)))
        self.assertNotIn("parts", data["desk"])


class ClassicTests(Staged):
    core = "classic"

    def setUp(self) -> None:
        super().setUp()
        self.stage_job()

    def test_with_the_classic_core_the_page_and_the_desk_are_what_they_were(self) -> None:
        self.assertIsNone(self.board.hub)
        page = self.request("GET", "/task/" + NAME)[1]["text"]
        desk = json.loads(DATA.search(page).group(1))["desk"]
        self.assertEqual(plain(desk), plain(self.board.desk(NAME)))
        for key in ("parts", "hints", "docs_core"):
            self.assertNotIn(key, desk)
        self.assertTrue(desk["docs"] and desk["files"] is not None and "evidence" in desk)
        data = self.post("/api/desk", {"task": NAME})[1]["desk"]
        self.assertEqual(plain(data), plain(self.board.desk(NAME)))
        self.assertLessEqual(set(taskdesk.desk(self.root, NAME)), set(data))  # the board adds its own keys
        self.assertEqual(self.post("/api/part", {"task": NAME, "part": "core"})[0], 404)
        self.assertEqual(self.board.versions.tasks, {}, "nothing is kept with the classic core")


if __name__ == "__main__":
    unittest.main()
