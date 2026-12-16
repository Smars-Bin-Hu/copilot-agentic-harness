"""Self-update, the board part (1.9.20): the `update` key of /api/ready, POST /api/update, the install after the server closed, and the tidy at start.
Packages are `git archive` zips of a small real repository (the one of test_updateapply); nothing asks a network."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)

os.environ["HARNESS_UPDATE_CHECK"] = "off"  # no board of these tests asks the real source

import test_updateapply as apply_tests
from test_boardserve import ServeCase

from core import messages, updateapply, updatecheck, updatestate
from core.updateapply import UpdateError
from modules.task import boardserve, ready

KEYS = {"version", "have", "busy", "stage", "percent", "why", "words", "code"}


def tagged_repo(base: Path, tag: str) -> Path:
    repo = base / "tagged"
    repo.mkdir()
    apply_tests.git(repo, "init", "-q")
    apply_tests.put(repo, "a.txt", "a\n")
    apply_tests.git(repo, "add", "-A")
    apply_tests.git(repo, "commit", "-q", "-m", "one")
    apply_tests.git(repo, "tag", tag)
    return repo


def apply_of(root: Path) -> Dict[str, Any]:
    return updatestate.read(root)["apply"]


def until(test: Any, check: Any, seconds: float = 15.0) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.02)
    test.fail("did not happen in time")


class UpdateOverHttp(ServeCase):
    """A board that serves: the answers of /api/ready and /api/update."""

    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(messages.reset)
        self.board = self.served_boards[0]
        self.have = self.board.version.split(" ")[0]
        self.cookie = self.pair()
        scratch = Path(tempfile.mkdtemp(prefix="harness-board-update-"))
        self.addCleanup(shutil.rmtree, scratch, True)
        self.repo = tagged_repo(scratch, "99.0.0")
        self.scratch = scratch

    def offer(self, zip_template: str = "") -> None:
        """What the check does when a release is offered: its own code, against a real local repository tagged 99.0.0."""
        source = {"repo": str(self.repo), "zip": zip_template or str(self.scratch / "nothing-{tag}.zip")}
        patcher = mock.patch.object(updatecheck, "source", return_value=source)
        patcher.start()
        self.addCleanup(patcher.stop)
        found = updatecheck.check(self.root)
        self.assertEqual((found["state"], found["version"]), ("new", "99.0.0"))

    def update(self) -> Dict[str, Any]:
        self.board.ready.busy_kept = None
        status, data, _headers = self.request("POST", "/api/ready", {}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertEqual(set(data["update"]), KEYS)
        return data["update"]

    def post(self, body: Dict[str, Any], cookie: Optional[str] = None) -> Tuple[int, Dict[str, Any]]:
        status, data, _headers = self.request("POST", "/api/update", body, cookie=self.cookie if cookie is None else cookie)
        return status, data

    def test_ready_says_nothing_when_nothing_is_offered(self) -> None:
        self.assertEqual(self.update(), {"version": "", "have": self.have, "busy": 0, "stage": "", "percent": None, "why": "", "words": "", "code": ""})

    def test_ready_says_the_offered_release_and_how_many_tasks_work(self) -> None:
        self.offer()
        self.board.working_tasks = lambda: ["a", "b"]  # type: ignore[method-assign]
        found = self.update()
        self.assertEqual((found["version"], found["have"], found["busy"], found["stage"]), ("99.0.0", self.have, 2, ""))

    def test_a_check_that_is_not_newer_than_this_process_is_no_offer(self) -> None:
        self.offer()
        self.board.ready.started = "99.0.0"
        self.assertEqual(self.update()["version"], "")

    def test_ready_follows_an_upgrade_that_runs(self) -> None:
        self.offer()
        self.board.update_write("download", "99.0.0", self.have, 40)
        found = self.update()
        self.assertEqual((found["version"], found["stage"], found["percent"], found["why"], found["words"], found["code"]), ("99.0.0", "download", 40, "", "", ""))
        self.board.update_write("check", "99.0.0", self.have)
        self.assertIsNone(self.update()["percent"])
        self.board.update_write("install", "99.0.0", self.have)
        self.board.next_code = "pair-me"
        found = self.update()
        self.assertEqual((found["stage"], found["code"]), ("install", "pair-me"))
        self.board.next_code = ""

    def test_a_failed_install_names_the_file(self) -> None:
        # 1.9.46: a failure on a work computer said only "mixed"; the error and the file now come with the words
        self.board.update_write("failed", "99.0.0", self.have, None, "mixed", "PermissionError: docs/x.md")
        for language in ("en", "zh"):
            with mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": language}):
                messages.reset()
                found = self.update()
                self.assertTrue(found["words"].startswith(messages.text("update.why.mixed")), found["words"])
                self.assertIn("PermissionError: docs/x.md", found["words"])
        self.board.update_write("failed", "99.0.0", self.have, None, "network", "PermissionError: docs/x.md")
        self.assertNotIn("docs/x.md", self.update()["words"])  # only a failed write says a file
        messages.reset()

    def test_a_failure_has_its_words_in_both_languages(self) -> None:
        for why in ("network", "timeout", "git", "badzip", "version", "write", "busy"):
            self.board.update_write("failed", "99.0.0", self.have, None, why)
            for language in ("en", "zh"):
                with mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": language}):
                    messages.reset()
                    found = self.update()
                    self.assertEqual((found["stage"], found["why"]), ("failed", why))
                    self.assertEqual(found["words"], messages.text("update.why." + why, n=found["busy"]))
                    self.assertNotIn("update.why", found["words"])
        self.board.update_write("failed", "99.0.0", self.have, None, "write")
        for language, word in (("en", "old version"), ("zh", "旧版本")):
            with mock.patch.dict(os.environ, {"HARNESS_LANGUAGE": language}):
                messages.reset()
                self.assertIn(word, self.update()["words"])
        messages.reset()

    def test_start_is_refused_while_a_task_works(self) -> None:
        self.offer()
        self.board.working_tasks = lambda: ["a", "b", "c"]  # type: ignore[method-assign]
        status, data = self.post({"op": "start"})
        self.assertEqual((status, data["busy"]), (409, 3))
        self.assertEqual(data["error"], messages.text("update.why.busy", n=3))
        self.assertEqual(apply_of(self.root), {})

    def test_start_is_refused_when_nothing_is_offered(self) -> None:
        status, data = self.post({"op": "start"})
        self.assertEqual(status, 409)
        self.assertEqual(data["error"], messages.text("update.nothing"))
        self.assertEqual(apply_of(self.root), {})

    def test_start_is_refused_while_an_upgrade_runs(self) -> None:
        self.offer()
        self.board.update_write("download", "99.0.0", self.have, 10)
        status, data = self.post({"op": "start"})
        self.assertEqual((status, data["error"]), (409, messages.text("update.running")))

    def test_an_unpaired_browser_cannot_start_or_dismiss(self) -> None:
        self.offer()
        for body in ({"op": "start"}, {"op": "dismiss"}):
            status, data = self.post(body, cookie="")
            self.assertEqual(status, 403)
            self.assertTrue(data["unpaired"])
        self.assertEqual(apply_of(self.root), {})

    def test_a_start_whose_download_fails_ends_failed_with_its_code_and_dismiss_clears_it(self) -> None:
        self.offer()
        status, data = self.post({"op": "start"})
        self.assertEqual((status, data["result"]), (200, {"stage": "download", "version": "99.0.0"}))
        until(self, lambda: apply_of(self.root).get("stage") == "failed")
        found = self.update()
        self.assertEqual((found["stage"], found["version"]), ("failed", "99.0.0"))
        self.assertIn(found["why"], ("network", "timeout", "git", "badzip", "version", "write"))
        self.assertTrue(found["words"])
        self.assertIsNone(self.board.update_stage)
        status, data = self.post({"op": "dismiss"})
        self.assertEqual((status, data["result"]), (200, {"stage": ""}))
        self.assertEqual(apply_of(self.root), {})
        self.assertEqual(self.update()["stage"], "")

    def test_dismiss_leaves_a_stage_that_is_not_over(self) -> None:
        self.board.update_write("download", "99.0.0", self.have, 5)
        status, data = self.post({"op": "dismiss"})
        self.assertEqual((status, data["result"]), (200, {"stage": "download"}))
        self.assertEqual(apply_of(self.root)["stage"], "download")

    def test_an_unknown_op_is_a_bad_request(self) -> None:
        self.assertEqual(self.post({"op": "nope"})[0], 400)


class StartCalls(ServeCase):
    def setUp(self) -> None:
        self.checked: List[Path] = []
        self.tidied: List[Path] = []
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("HARNESS_UPDATE_CHECK", None)
        for target, record in ((updatecheck, "start"), (boardserve, "tidy_update")):
            patcher = mock.patch.object(target, record, lambda root, found=self.checked if record == "start" else self.tidied: found.append(root))
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()

    def test_the_board_tidies_the_state_and_starts_the_check_once(self) -> None:
        self.assertEqual(self.tidied, [self.root])
        self.assertEqual(self.checked, [self.root])


class TidyAtStart(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="harness-tidy-"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def tidy(self, stage: str) -> Dict[str, Any]:
        updatestate.write(self.root, "apply", {"stage": stage, "version": "1.1.0", "from": "1.0.0", "percent": None, "why": "network" if stage == "failed" else "", "at": "x"})
        boardserve.tidy_update(self.root)
        return apply_of(self.root)

    def test_done_is_cleared(self) -> None:
        self.assertEqual(self.tidy("done"), {})

    def test_a_stage_that_the_ended_process_did_not_finish_is_failed(self) -> None:
        for stage in ("download", "check", "install", "restart"):
            found = self.tidy(stage)
            self.assertEqual((found["stage"], found["why"], found["version"]), ("failed", "write", "1.1.0"))

    def test_failed_stays_and_nothing_stays_nothing(self) -> None:
        self.assertEqual(self.tidy("failed")["why"], "network")
        updatestate.write(self.root, "apply", {})
        boardserve.tidy_update(self.root)
        self.assertEqual(apply_of(self.root), {})


class FakeServer:
    def __init__(self) -> None:
        self.closed = threading.Event()

    def shutdown(self) -> None:
        self.closed.set()


class UpdateFlow(unittest.TestCase):
    """The whole way on a board object without a port: check, start, download, the restart as the server closes, install, and what each failure leaves."""

    repo: apply_tests.Repo
    shared: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.shared = Path(tempfile.mkdtemp(prefix="harness-update-repo-"))
        cls.repo = apply_tests.Repo.build(cls.shared)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="harness-update-board-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.root = self.work / "copy"
        self.root.mkdir()
        with zipfile.ZipFile(self.repo.zips["1.0.0"]) as archive:
            for info in archive.infolist():
                if not info.is_dir():
                    target = self.root / info.filename.split("/", 1)[1]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(info))
        apply_tests.put(self.root, "knowledge-base/x.md", "my kb\n")
        self.source = {"repo": str(self.repo.repo), "zip": str(self.shared / (apply_tests.NAME + "-{tag}.zip"))}
        patcher = mock.patch.object(updatecheck, "source", return_value=self.source)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(updatecheck.registry, "harness_version", lambda root: json.loads((Path(root) / ".harness/registry.json").read_text(encoding="utf-8"))["version"])  # the small package has a registry.json with a version only
        patcher.start()
        self.addCleanup(patcher.stop)
        timing = mock.patch.object(boardserve, "UPDATE_RESTART_AFTER", 0.05)
        timing.start()
        self.addCleanup(timing.stop)
        board = self.board = boardserve.Board.__new__(boardserve.Board)
        board.root = self.root
        board.version = "1.0.0 stamp"
        board.update_stage = None
        board.update_lock = threading.Lock()
        board.next_code = ""
        board.server = FakeServer()
        board.working_tasks = lambda: []  # type: ignore[method-assign]

    def version(self) -> str:
        return json.loads((self.root / ".harness/registry.json").read_text(encoding="utf-8"))["version"]

    def offered(self) -> None:
        found = updatecheck.check(self.root)
        self.assertEqual((found["state"], found["version"], found["have"]), ("new", "1.1.0", "1.0.0"))

    def test_start_download_restart_then_install_leaves_the_new_version(self) -> None:
        self.offered()
        status, data = self.board.update_start()
        self.assertEqual((status, data), (200, {"result": {"stage": "download", "version": "1.1.0"}}))
        until(self, lambda: apply_of(self.root).get("stage") == "install")
        self.assertIsNotNone(self.board.update_stage)
        self.assertTrue(self.board.update_stage.is_dir())
        self.assertTrue(self.board.next_code)  # the page can read the code while the stage is `install`
        self.assertTrue(self.board.server.closed.wait(5))
        self.assertEqual(self.version(), "1.0.0")  # nothing is changed until the server is closed
        stage = self.board.update_stage
        self.board.install_update()
        self.assertEqual(self.version(), "1.1.0")
        found = apply_of(self.root)
        self.assertEqual((found["stage"], found["version"], found["from"], found["why"]), ("done", "1.1.0", "1.0.0", ""))
        self.assertFalse(stage.exists())
        self.assertIsNone(self.board.update_stage)
        self.assertEqual((self.root / "knowledge-base/x.md").read_text(encoding="utf-8"), "my kb\n")
        boardserve.tidy_update(self.root)  # the next process clears `done`
        self.assertEqual(apply_of(self.root), {})

    def test_the_page_can_read_the_stage_install_before_the_server_goes(self) -> None:
        self.assertGreaterEqual(boardserve.UPDATE_RESTART_AFTER, 0.05)
        with mock.patch.object(boardserve, "UPDATE_RESTART_AFTER", 4.0):
            self.offered()
            self.board.update_start()
            until(self, lambda: apply_of(self.root).get("stage") == "install")
            self.assertFalse(self.board.server.closed.is_set())  # a poll every 3 s still reads it
            self.board.update_stage = None
            self.board.server = FakeServer()  # the timer holds the old one

    def test_a_failing_prepare_ends_failed_with_its_code(self) -> None:
        self.offered()
        with mock.patch.object(updateapply, "prepare", side_effect=UpdateError("badzip")):
            self.assertEqual(self.board.update_start()[0], 200)
            until(self, lambda: apply_of(self.root).get("stage") == "failed")
        found = apply_of(self.root)
        self.assertEqual((found["why"], found["version"], found["from"]), ("badzip", "1.1.0", "1.0.0"))
        self.assertIsNone(self.board.update_stage)
        self.assertFalse(self.board.server.closed.wait(0.2))

    def test_any_other_error_in_the_thread_is_write(self) -> None:
        self.offered()
        with mock.patch.object(updateapply, "prepare", side_effect=RuntimeError("boom")):
            self.board.update_start()
            until(self, lambda: apply_of(self.root).get("stage") == "failed")
        self.assertEqual(apply_of(self.root)["why"], "write")

    def test_a_task_that_began_during_the_download_stops_the_restart(self) -> None:
        self.offered()
        calls = [[], ["a"]]  # none at the start, one when the package is ready
        self.board.working_tasks = lambda: calls.pop(0) if len(calls) > 1 else calls[0]  # type: ignore[method-assign]
        self.board.update_start()
        until(self, lambda: apply_of(self.root).get("stage") == "failed")
        self.assertEqual(apply_of(self.root)["why"], "busy")
        self.assertFalse((self.root / ".harness/runtime/update/stage-1.1.0").exists())
        self.assertEqual(self.version(), "1.0.0")

    def test_a_failing_install_is_failed_and_the_folder_goes(self) -> None:
        self.offered()
        self.board.update_start()
        until(self, lambda: apply_of(self.root).get("stage") == "install")
        stage = self.board.update_stage
        with mock.patch.object(updateapply, "install", side_effect=UpdateError("write")):
            self.board.install_update()
        self.assertEqual((apply_of(self.root)["stage"], apply_of(self.root)["why"]), ("failed", "write"))
        self.assertFalse(stage.exists())
        self.assertEqual(self.version(), "1.0.0")
        with mock.patch.object(updateapply, "install", side_effect=MemoryError()):  # whatever it is, it never leaves the restart
            self.board.update_stage = self.work / "other-stage"
            self.board.update_stage.mkdir()
            self.board.install_update()
        self.assertEqual(apply_of(self.root)["why"], "write")

    def test_the_forced_exit_does_not_install(self) -> None:
        self.offered()
        self.board.update_start()
        until(self, lambda: apply_of(self.root).get("stage") == "install")
        stage = self.board.update_stage
        self.board.abandon_update()
        self.assertEqual((apply_of(self.root)["stage"], apply_of(self.root)["why"]), ("failed", "write"))
        self.assertFalse(stage.exists())
        self.assertEqual(self.version(), "1.0.0")
        self.assertIsNone(self.board.update_stage)

    def test_install_without_a_stage_does_nothing(self) -> None:
        self.board.install_update()
        self.board.abandon_update()
        self.assertEqual(apply_of(self.root), {})


class ReadyView(unittest.TestCase):
    """`Ready.update_view` alone: the busy count is kept, and asked only when there is something to offer."""

    def test_the_count_is_kept_for_a_few_seconds_and_not_asked_when_nothing_is_offered(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="harness-readyview-"))
        self.addCleanup(shutil.rmtree, root, True)
        asked: List[int] = []
        view = ready.Ready(root, None)
        view.started = "1.0.0"
        view.busy_of = lambda: asked.append(1) or ["a"]
        self.assertEqual(view.update_view()["busy"], 0)
        self.assertEqual(asked, [])
        updatestate.write(root, "check", {"state": "new", "have": "1.0.0", "version": "1.0.1", "why": "", "at": "x"})
        self.assertEqual(view.update_view()["busy"], 1)
        self.assertEqual(view.update_view()["busy"], 1)
        self.assertEqual(len(asked), 1)


if __name__ == "__main__":
    unittest.main()
