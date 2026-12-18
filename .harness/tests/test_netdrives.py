"""Windows server pack (`winserver`): the network drives the person added with `net use`, as connections of their own. The Windows calls are faked (`core.winnet.FakeNet`, a JSON
file named by HARNESS_LAB_DRIVES): letters, shares, accounts, error 1219, a wrong password, a server that never answers. What only a Windows computer can show is in `harness drives check`."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

from support import HarnessTestCase, payload, post_tool, pre_tool, use_packs
from taskcase import NAME, SESSION, TASK, TaskCase

from core import agenthost, connections, netdrives, netonly, winnet
from modules.gate import drives as drivegate
from modules.task import boardserve, tasklife
from modules.task.common import CommandError, say

ACC = "TESTCORP\\dev-user"
SECRET = "Pw-not-in-any-log-7731"
OTHER = "Other-pw-5512"


def fake(path: Path, **more: Any) -> Dict[str, Any]:
    data = {"drives": {"Y:": {"remote": "\\\\app-dev-01\\e$\\Feeds", "account": ACC}, "X:": {"remote": "\\\\app-ist-01\\feeds", "account": ACC}},
            "servers": {"app-dev-01": {"accounts": {ACC.lower(): SECRET}, "full": "app-dev-01.corp.example.invalid", "addresses": ["10.0.0.5"], "also": ["sql-dev-01.example.invalid"]},
                        "app-ist-01": {"accounts": {ACC.lower(): SECRET}, "full": "app-ist-01.corp.example.invalid", "addresses": ["10.0.1.5"]},
                        "app-ist-02": {"accounts": {ACC.lower(): SECRET}, "addresses": ["10.0.1.6"]},
                        "app-prod-01": {"accounts": {ACC.lower(): SECRET}, "addresses": ["10.9.0.5"]}}}
    data.update(more)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data


class DriveCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "winserver", "sqlserver")
        self.lab = self.root / "lab-drives.json"
        fake(self.lab)
        self.env[winnet.LAB] = str(self.lab)
        patcher = mock.patch.dict(os.environ, {winnet.LAB: str(self.lab), "HARNESS_ROOT": str(self.root)})
        patcher.start()
        self.addCleanup(patcher.stop)
        netdrives._DNS.clear()  # noqa: SLF001

    def keep(self, system: str, env: str, share: str, letter: str, folder: str = "", password: str = SECRET, old: str = "") -> str:
        own = {"type": netdrives.TYPE, "auth": "windows", "system": system, "env": env, "share": share, "letter": letter, "folder": folder}
        return netdrives.save(self.root, netdrives.name_for(self.root, system, env, keep=old), own, {"account": ACC, "password": password}, old)

    def lab_data(self) -> Dict[str, Any]:
        return json.loads(self.lab.read_text(encoding="utf-8"))

    def set_lab(self, change: Any) -> None:
        data = self.lab_data()
        change(data)
        self.lab.write_text(json.dumps(data), encoding="utf-8")


class Words(DriveCase):
    def test_windows_answers_have_one_word_each(self) -> None:
        self.assertEqual([winnet.word(code) for code in (0, 86, 1326, 1909, 1219, 85, 53, -1, 5, 2401, 2404, 999)],
                         ["ok", "denied", "denied", "denied", "other-account", "taken", "down", "down", "noaccess", "busy", "busy", "failed"])

    def test_a_folder_is_one_key_whichever_way_it_is_written(self) -> None:
        self.assertEqual(netdrives.norm("//APP-DEV-01/e$/Feeds/"), "\\\\app-dev-01\\e$\\feeds")
        self.assertEqual(winnet.letter_of("y:\\"), "Y:")
        self.assertEqual(netdrives.folder_guess("\\\\app-dev-01\\e$\\Feeds"), "E:\\Feeds")
        self.assertEqual(netdrives.folder_guess("\\\\app-dev-01\\e$"), "E:\\")
        self.assertEqual(netdrives.folder_guess("\\\\app-ist-01\\feeds"), "")  # a share's name hides its folder: the person types it


class Storage(DriveCase):
    def test_names_follow_system_and_environment_and_the_second_gets_2(self) -> None:
        self.assertEqual(self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds"), "sales-dev-files")
        self.assertEqual(self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Orders", "Z:"), "sales-dev-files-2")
        self.assertEqual(netdrives.name_for(self.root, "sales", "dev", keep="sales-dev-files-2"), "sales-dev-files-2")  # an edit keeps its own name
        self.assertEqual(netdrives.name_for(self.root, "orders", "ist"), "orders-ist-files")

    def test_kept_in_the_env_file_of_this_computer_only(self) -> None:
        name = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds")
        text = (self.root / ".harness/.env").read_text(encoding="utf-8")
        self.assertIn("HARNESS_CONNECTION_SALES_DEV_FILES_SHARE=", text)
        if os.name != "nt":
            self.assertEqual((self.root / ".harness/.env").stat().st_mode & 0o777, 0o600)
        self.assertNotIn(name, json.dumps(connections.export(self.root)))  # never in Export
        with self.assertRaises(ValueError):
            connections.share(self.root, [name])  # never in the company pack
        self.assertFalse((self.root / "knowledge-base/company/tools/connections.json").exists())

    def test_the_label_follows_the_folder_not_the_letter(self) -> None:
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds")
        self.set_lab(lambda data: data["drives"].update({"W:": data["drives"].pop("Y:")}))
        drive = netdrives.saved(self.root)["sales-dev-files"]
        self.assertEqual(netdrives.letter_now(drive, winnet.backend().letters()), ("W:", True))
        self.assertEqual(netdrives.which(self.root, "w")["alias"], "sales-dev-files")
        self.assertIsNone(netdrives.which(self.root, "y"))

    def test_a_letter_that_points_elsewhere_now_counts_as_not_set(self) -> None:
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds")
        self.set_lab(lambda data: data["drives"].update({"Y:": {"remote": "\\\\app-dev-01\\e$\\Other", "account": ACC}}))
        self.assertIsNone(netdrives.which(self.root, "y"))
        rows = {row["key"]: row for row in netdrives.view(self.root)["rows"]}
        self.assertEqual(rows["Y:"]["button"], "setup")
        self.assertIn("sales-dev-files", rows["Y:"]["tip"])
        self.assertEqual(rows["sales-dev-files"]["dot"], "failed")  # its letter is taken by another folder: left alone, said on hover


class Testing(DriveCase):
    def test_test_passes_with_the_right_password_and_lets_go_after(self) -> None:
        found = netdrives.test(self.root, "\\\\app-dev-01\\e$\\Feeds", {"account": ACC, "password": SECRET})
        self.assertEqual(found["state"], "ok")
        self.assertEqual(self.lab_data()["deviceless"], [])  # the test connection is taken away again

    def test_a_wrong_password_is_denied(self) -> None:
        self.assertEqual(netdrives.test(self.root, "\\\\app-dev-01\\e$\\Feeds", {"account": ACC, "password": "nope"})["state"], "denied")

    def test_two_drives_of_one_server_with_one_account_are_fine_and_another_account_is_1219(self) -> None:
        self.assertEqual(netdrives.test(self.root, "\\\\app-dev-01\\e$\\Orders", {"account": ACC, "password": SECRET})["state"], "ok")
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        self.set_lab(lambda data: data["servers"]["app-dev-01"]["accounts"].update({"testcorp\\other": OTHER}))
        found = netdrives.test(self.root, "\\\\app-dev-01\\e$\\Orders", {"account": "TESTCORP\\other", "password": OTHER})
        self.assertEqual(found["state"], "denied")
        self.assertEqual(found["why"], drivegate.say("drives.test.other", server="app-dev-01", account=ACC, letters="Y:"))  # who holds it, on which letter

    def test_a_server_that_never_answers_ends_at_the_limit(self) -> None:
        self.set_lab(lambda data: data["servers"]["app-ist-02"].update({"hang": 30}))
        with mock.patch.object(netdrives, "TEST_SECONDS", 0.5):
            started = time.time()
            found = netdrives.test(self.root, "\\\\app-ist-02\\e$\\Apps", {"account": ACC, "password": SECRET})
        self.assertLess(time.time() - started, 3)
        self.assertEqual(found["state"], "down")

    def test_the_connections_test_runs_the_drive_test(self) -> None:
        found = connections.test(self.root, "drive:x", {"account": ACC, "password": SECRET}, server={"type": "netdrive", "env": "dev", "share": "\\\\app-dev-01\\e$\\Feeds", "own": True})
        self.assertEqual(found["state"], "ok")


class Connecting(DriveCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_lab(lambda data: data["drives"].clear())  # nothing connected yet
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds")
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Orders", "Z:")
        self.keep("sales", "ist", "\\\\app-ist-01\\feeds", "X:", "D:\\Feeds")
        self.keep("sales", "prod", "\\\\app-prod-01\\e$", "P:", "E:\\")

    def test_dev_and_ist_connect_qat_and_prod_never(self) -> None:
        done = netdrives.connect_many(self.root, "board")
        self.assertEqual(done, {"sales-dev-files": "ok", "sales-dev-files-2": "ok", "sales-ist-files": "ok"})
        self.assertNotIn("P:", self.lab_data()["drives"])

    def test_a_refused_password_is_not_tried_again_and_its_server_waits_this_round(self) -> None:
        self.set_lab(lambda data: data["servers"]["app-dev-01"]["accounts"].update({ACC.lower(): "changed"}))
        first = netdrives.connect_many(self.root, "board")
        self.assertEqual(first["sales-dev-files"], "denied")
        self.assertEqual(first["sales-dev-files-2"], "skipped")  # the same server: not tried this round
        self.assertEqual(first["sales-ist-files"], "ok")
        tries = len(self.lab_data()["calls"])
        second = netdrives.connect_many(self.root, "board")
        self.assertEqual((second["sales-dev-files"], second["sales-dev-files-2"]), ("skipped", "skipped"))  # the same account on that server waits too
        self.assertEqual(len(self.lab_data()["calls"]), tries)  # nothing tried again by itself
        rows = {row["key"]: row for row in netdrives.view(self.root)["rows"]}
        self.assertEqual((rows["sales-dev-files"]["dot"], rows["sales-dev-files"]["button"]), ("failed", "signin"))

    def test_a_letter_in_use_for_another_folder_is_left_alone(self) -> None:
        self.set_lab(lambda data: data["drives"].update({"Y:": {"remote": "\\\\elsewhere-01\\x", "account": ACC}}))
        self.assertEqual(netdrives.connect_many(self.root, "board")["sales-dev-files"], "taken")
        self.assertEqual(self.lab_data()["drives"]["Y:"]["remote"], "\\\\elsewhere-01\\x")

    def test_the_board_start_is_not_delayed_by_a_server_that_hangs(self) -> None:
        self.set_lab(lambda data: [data["servers"][name].update({"hang": 30}) for name in ("app-dev-01", "app-ist-01")])
        with mock.patch.object(netdrives, "CONNECT_SECONDS", 0.5):
            started = time.time()
            thread = netdrives.autoconnect(self.root)
            self.assertLess(time.time() - started, 0.5)  # it returns at once
            thread.join(10)
        self.assertFalse(thread.is_alive())  # and ends by its time limits
        rows = {row["key"]: row for row in netdrives.view(self.root)["rows"]}
        self.assertEqual((rows["sales-dev-files"]["dot"], rows["sales-dev-files"]["button"]), ("paused", "connect"))

    def test_off_pack_connects_nothing(self) -> None:
        (self.root / "knowledge-base/company/tools/packs.json").write_text(json.dumps({"use": ["sqlserver"]}), encoding="utf-8")
        self.assertIsNone(netdrives.autoconnect(self.root))
        self.assertEqual(netdrives.view(self.root), {"on": False, "rows": []})
        self.assertEqual(netdrives.host_line(self.root), "")


class HostSession(DriveCase):
    def test_the_host_line_runs_the_helper_before_the_host_and_never_waits_for_it(self) -> None:
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        line = netdrives.host_line(self.root)
        self.assertIn("drives attach --session host", line)
        self.assertNotIn(SECRET, line)
        shell = netonly.host_line(["code", "agent", "host"], Path("out.txt"), line)
        self.assertTrue(shell.startswith('start "" /b '))
        self.assertIn(" & code agent host", shell)
        self.assertEqual(netonly.host_line(["code", "agent", "host"], Path("out.txt"), ""), 'code agent host > "out.txt" 2>&1')  # no drive: as before

    def test_the_host_starts_as_before_with_and_without_a_drive(self) -> None:
        given: list = []

        def netonly_popen(account: str, password: str, **more: Any) -> Any:
            given.append(more)

            def start(argv: Any, **options: Any) -> Any:
                return mock.Mock(pid=4242, stdout=iter(()), poll=lambda: None)
            return start

        for drives in ("", netdrives.helper_line(self.root, "host")):
            host = agenthost.Host(self.root, code="code", identities=lambda drives=drives: {"env": {}, "netonly": (ACC, SECRET), "mark": "m", "drives": drives}, netonly_popen=netonly_popen)
            with mock.patch.object(agenthost.Host, "adopt", return_value=False), mock.patch.object(agenthost.Host, "_read"):
                self.assertEqual(host._start()["state"], "starting")  # noqa: SLF001
        self.assertEqual(given[0], {})
        self.assertIn("drives attach", given[1]["before"])

    def test_attach_in_the_host_session_notes_what_the_chats_see(self) -> None:
        self.set_lab(lambda data: data["drives"].clear())
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        self.keep("sales", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        done = self.cli("drives", "attach", "--session", "host")
        self.assertEqual(done.returncode, 0, done.stderr)
        seen = netdrives.records(self.root)["host"]["_seen"]["letters"]
        self.assertEqual(seen, ["Y:"])

    def test_harness_as_connects_only_named_drives_of_its_account(self) -> None:
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        self.assertIn("--letter Y:", netdrives.as_prefix(self.root, "sqlcmd -i Y:\\x.sql", ACC))
        self.assertEqual(netdrives.as_prefix(self.root, "sqlcmd -i C:\\x.sql", ACC), "")
        self.assertEqual(netdrives.as_prefix(self.root, "sqlcmd -i Y:\\x.sql", "TESTCORP\\other"), "")


class HostGets(DriveCase):
    """The agent host runs in a Windows sign-in session of its own, with letters of its own (here: a second lab file). What the person connects reaches it at its next start, and the page and the agent say so until then."""

    def setUp(self) -> None:
        super().setUp()
        self.there = self.root / "lab-host.json"
        self.set_lab(lambda data: data["drives"].clear())
        self.there.write_text(self.lab.read_text(encoding="utf-8"), encoding="utf-8")
        patcher = mock.patch.object(netonly, "available", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        connections.save(self.root, "sales-dev", {"account": ACC, "password": SECRET}, {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.example.invalid", "auth": "windows"})
        self.assertEqual(connections.state(self.root)["primary"], "sales-dev")

    def mark(self) -> str:
        return connections.host_identities(self.root)["mark"]

    def start_host(self) -> List[str]:
        """The host starts: a new session with no letters, and the helper of `host_line` runs in it. The letters it has then."""
        data = json.loads(self.there.read_text(encoding="utf-8"))
        data["drives"].clear()
        self.there.write_text(json.dumps(data), encoding="utf-8")
        line = connections.host_identities(self.root)["drives"]
        words = line.split(" drives attach ", 1)[1].split()
        self.env[winnet.LAB] = str(self.there)
        try:
            done = self.cli("drives", "attach", *words)
        finally:
            self.env[winnet.LAB] = str(self.lab)
        self.assertEqual(done.returncode, 0, done.stderr)
        return sorted(json.loads(self.there.read_text(encoding="utf-8"))["drives"])

    def lacks(self, name: str) -> str:
        return netdrives.host_lacks(self.root, netdrives.records(self.root), name, netdrives.saved(self.root)[name])

    def says(self, name: str, chat: bool) -> str:
        """What `harness connections find` says in a chat of the board (`chat`), or in a terminal of the person."""
        with mock.patch.dict(os.environ, {netdrives.BOARD_VAR: "1"} if chat else {}):
            if not chat:
                os.environ.pop(netdrives.BOARD_VAR, None)
            return netdrives.find_fields(self.root, netdrives.saved(self.root)[name])["state"]

    def test_a_qat_drive_the_person_connects_reaches_the_chats_at_the_next_start_of_the_host(self) -> None:
        name = self.keep("sales", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        self.assertEqual(self.start_host(), [])  # never by itself
        before = self.mark()
        self.assertEqual(netdrives.join(self.root, name), "ok")
        self.assertNotEqual(self.mark(), before, "the running host is stale: the board restarts it once no chat works")
        self.assertEqual(self.lacks(name), "wait")
        self.assertEqual(self.says(name, True), say("drives.now.wait"))
        self.assertEqual(self.says(name, False), say("drives.now.wait.both"))
        settled = self.mark()
        self.assertEqual(self.start_host(), ["Q:"])
        self.assertEqual((self.lacks(name), self.mark()), ("", settled), "it has it, and is not restarted again")
        self.assertEqual(self.says(name, True), say("drives.now.connected"))
        self.assertEqual(netdrives.join(self.root, name), "already")
        self.assertEqual(self.mark(), settled, "a Connect for a drive the host has restarts nothing")

    def test_a_drive_that_drops_by_itself_restarts_nothing_and_a_new_sign_in_to_windows_takes_qat_away(self) -> None:
        name = self.keep("sales", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        netdrives.join(self.root, name)
        self.assertEqual(self.start_host(), ["Q:"])
        settled = self.mark()
        self.set_lab(lambda data: data["drives"].clear())
        self.assertEqual(self.mark(), settled)
        self.assertEqual(self.start_host(), [], "not here any more: not there either")
        thread = netdrives.autoconnect(self.root)
        assert thread is not None
        thread.join(10)
        self.assertEqual(netdrives.host_mark(self.root), {})
        self.assertNotIn("Q:", self.lab_data()["drives"])

    def test_a_dev_drive_saved_while_the_host_runs_waits_and_then_is_there(self) -> None:
        self.keep("orders", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        self.assertEqual(self.start_host(), [])
        before = self.mark()
        name = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        netdrives.join(self.root, name)
        self.assertNotEqual(self.mark(), before)
        self.assertEqual(self.lacks(name), "wait")
        self.assertEqual(self.start_host(), ["Y:"])
        self.assertEqual(self.lacks(name), "")

    def test_a_server_that_did_not_answer_the_host_is_asked_again_by_connect(self) -> None:
        name = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        data = json.loads(self.there.read_text(encoding="utf-8"))
        data["servers"]["app-dev-01"]["down"] = True
        self.there.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.start_host(), [])
        netdrives.connect_many(self.root, "board")
        self.assertEqual(self.lacks(name), "hostfail", "what the board's own session got does not make it true there")
        data["servers"]["app-dev-01"]["down"] = False
        self.there.write_text(json.dumps(data), encoding="utf-8")
        before = self.mark()
        self.assertEqual(netdrives.join(self.root, name), "already")
        self.assertNotEqual(self.mark(), before)
        self.assertEqual(self.lacks(name), "wait")
        self.assertEqual(self.start_host(), ["Y:"])
        self.assertEqual(self.lacks(name), "")

    def test_disconnected_and_connected_again(self) -> None:
        share = "\\\\app-dev-01\\e$\\Feeds"
        name = self.keep("sales", "dev", share, "Y:")
        netdrives.join(self.root, name)
        self.assertEqual(self.start_host(), ["Y:"])
        self.assertEqual(netdrives.disconnect(self.root, "Y:", share), "ok")
        self.assertEqual(self.start_host(), [], "what the person disconnected is not connected there by itself")
        before = self.mark()
        netdrives.join(self.root, name)
        self.assertNotEqual(self.mark(), before)
        self.assertEqual(self.start_host(), ["Y:"])

    def test_a_qat_drive_connected_in_windows_by_hand_asks_for_connect(self) -> None:
        name = self.keep("sales", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        self.assertEqual(self.start_host(), [])
        self.set_lab(lambda data: data["drives"].update({"Q:": {"remote": "\\\\app-ist-02\\e$\\Apps", "account": ACC, "connected": True}}))
        host = netdrives.records(self.root)["host"]
        self.assertIn("_seen", host)
        self.assertEqual(self.lacks(name), "press")
        self.assertEqual(self.says(name, True), say("drives.now.press"))

    def test_in_the_persons_own_session_nothing_waits(self) -> None:
        name = self.keep("sales", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        with mock.patch.object(netdrives, "_apart", return_value=False):
            netdrives.join(self.root, name)
            self.assertEqual((netdrives.host_mark(self.root), self.lacks(name)), ({}, ""))

    def row(self, name: str) -> Dict[str, Any]:
        return next(row for row in netdrives.view(self.root)["rows"] if row["alias"] == name)

    def test_the_page_shows_green_only_when_the_chats_have_it(self) -> None:
        qat = self.keep("sales", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        self.set_lab(lambda data: data["drives"].update({"Q:": {"remote": "\\\\app-ist-02\\e$\\Apps", "account": ACC, "connected": True}}))
        self.start_host()
        dev = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        netdrives.connect(self.root, dev, "board")
        self.assertEqual((self.row(qat)["dot"], self.row(qat)["button"], self.row(qat)["tip"]), ("paused", "connect", say("drives.st.hostpress")))
        self.assertEqual((self.row(dev)["dot"], self.row(dev)["button"], self.row(dev)["tip"]), ("paused", "", say("drives.st.hostwait")))
        board = boardserve.Board(self.root, False, 8799, [])
        self.addCleanup(lambda: board.link.stop() if hasattr(board.link, "stop") else None)
        with mock.patch.object(boardserve.Board, "apply_local", return_value={"state": "waiting", "busy": ["load-orders"]}) as applied:
            answer = board.servers({"step": "drive-connect", "alias": qat})
        self.assertEqual((answer["result"], answer["agent_host"]), ("already", {"state": "waiting", "busy": ["load-orders"]}))
        applied.assert_called_once()
        self.assertEqual((self.row(qat)["dot"], self.row(qat)["button"]), ("paused", ""))
        self.start_host()
        self.assertEqual([self.row(name)["dot"] for name in (qat, dev)], ["working", "working"])

    def test_a_server_that_did_not_answer_the_host_offers_connect(self) -> None:
        name = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        data = json.loads(self.there.read_text(encoding="utf-8"))
        data["servers"]["app-dev-01"]["down"] = True
        self.there.write_text(json.dumps(data), encoding="utf-8")
        self.start_host()
        netdrives.connect(self.root, name, "board")
        row = self.row(name)
        self.assertEqual((row["dot"], row["button"]), ("paused", "connect"))
        self.assertTrue(row["tip"].startswith(say("drives.st.hostfail", why="")[:20]))

    def test_the_kept_mark_of_the_board_moves_with_a_connect(self) -> None:
        from core import treewatch
        from modules.task import hostmemo

        name = self.keep("sales", "qat", "\\\\app-ist-02\\e$\\Apps", "Q:")
        treewatch.rest_on(self.root)
        self.addCleanup(treewatch.rest_off)
        memo = hostmemo.Memo(self.root)
        before = memo.get(self.mark)
        self.assertEqual(memo.get(self.mark), before)
        netdrives.join(self.root, name)
        self.assertNotEqual(memo.get(self.mark), before)


class NoSecret(DriveCase):
    def test_the_password_is_in_no_argument_log_record_page_or_text(self) -> None:
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds")
        self.set_lab(lambda data: data["drives"].pop("Y:"))
        netdrives.connect_many(self.root, "board")
        self.cli("drives", "attach", "--session", "host")
        self.hook(dict(payload("SessionStart", "s-secret"), cwd=str(self.root)))
        self.hook(dict(payload("UserPromptSubmit", "s-secret", prompt="copy it to Y:\\in"), cwd=str(self.root)))
        for command in ("Copy-Item a.csv Y:\\in\\a.csv", "Get-Content Y:\\in\\a.csv"):
            data = pre_tool("s-secret", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
            data["cwd"] = str(self.root)
            self.hook(data)
            after = post_tool("s-secret", "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False}, "ok")
            after["cwd"] = str(self.root)
            self.hook(after)
        found = [
            json.dumps(netdrives.view(self.root)), netdrives.check_text(self.root), netdrives.host_line(self.root), netdrives.details(self.root, "sales-dev-files"),
            json.dumps(self.lab_data()["calls"]), json.dumps(netdrives.records(self.root)), self.cli("connections", "find", "sales", "dev").stdout,
            self.cli("drives", "check").stdout, json.dumps(boardserve.servers_view(self.root, False)),
        ]
        for path in (self.root / ".harness").rglob("*"):
            if path.is_file() and path.name != ".env":
                found.append(path.read_text(encoding="utf-8", errors="replace"))
        for path in (self.root / ".workspace").rglob("*") if (self.root / ".workspace").exists() else []:
            if path.is_file():
                found.append(path.read_text(encoding="utf-8", errors="replace"))
        self.assertFalse([text[:120] for text in found if SECRET in text])


class Told(DriveCase):
    def start(self, session: str = "s-told") -> str:
        return self.hook(dict(payload("SessionStart", session), cwd=str(self.root))).get("additionalContext", "")

    def test_a_count_at_the_start_and_details_once_and_find_lists_both(self) -> None:
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "sales-ist": {"type": "sqlserver", "env": "ist", "host": "sql-ist-01.example.invalid", "port": "1433", "auth": "windows"}}}), encoding="utf-8")
        self.keep("sales", "ist", "\\\\app-ist-01\\feeds", "X:", "D:\\Feeds")
        self.assertIn("1 Windows network drive", self.start())
        first = self.hook(dict(payload("UserPromptSubmit", "s-told", prompt="Put the file in X:\\in please"), cwd=str(self.root))).get("additionalContext", "")
        self.assertIn("sales-ist-files", first)
        self.assertIn("D:\\Feeds", first)
        self.assertIn("\\\\app-ist-01\\feeds", first)
        again = self.hook(dict(payload("UserPromptSubmit", "s-told", prompt="and X:\\out too"), cwd=str(self.root))).get("additionalContext", "")
        self.assertNotIn("sales-ist-files:", again)
        listed = self.cli("connections", "find", "sales", "ist").stdout
        self.assertIn("sales-ist ", listed)
        self.assertIn("sales-ist-files", listed)
        self.assertIn("D:\\Feeds", listed.split("sales-ist-files", 1)[1].split("\n")[0])
        self.assertIn("X: =", listed)

    def test_pack_off_tells_nothing(self) -> None:
        self.keep("sales", "ist", "\\\\app-ist-01\\feeds", "X:", "D:\\Feeds")
        (self.root / "knowledge-base/company/tools/packs.json").write_text(json.dumps({"use": ["sqlserver"]}), encoding="utf-8")
        self.assertNotIn("network drive", self.start("s-off").lower())
        said = self.hook(dict(payload("UserPromptSubmit", "s-off", prompt="Put the file in X:\\in"), cwd=str(self.root))).get("additionalContext", "")
        self.assertNotIn("sales-ist-files", said)

    def test_the_same_server_as_a_connection_is_suggested(self) -> None:
        (self.root / ".harness/policies/connections.company.json").write_text(json.dumps({"connections": {
            "sales-dev": {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.example.invalid", "port": "1433", "auth": "windows"}}}), encoding="utf-8")
        rows = {row["key"]: row for row in netdrives.view(self.root)["rows"]}
        self.assertEqual(rows["Y:"]["guess"], {"from": "sales-dev", "system": "sales", "env": "dev", "host": "sql-dev-01.example.invalid"})
        self.assertEqual(rows["Y:"]["folder"], "E:\\Feeds")
        self.assertEqual(rows["Y:"]["account"], "")  # nothing is typed for the person: an account alone would ask for its password


class BoardSteps(DriveCase):
    """The Network drives block through the entry the page uses (`Board.servers`): test, save, connect, remove, undo; what the page and the agent are told (review round 1 of part B)."""

    def setUp(self) -> None:
        super().setUp()
        self.board = boardserve.Board(self.root, False, 8799, [])
        self.addCleanup(lambda: self.board.link.stop() if hasattr(self.board.link, "stop") else None)

    def step(self, step: str, password: str = SECRET, **more: Any) -> Dict[str, Any]:
        drive = {"system": "sales", "env": "dev", "share": "\\\\app-dev-01\\e$\\Feeds", "letter": "Y:", "folder": "E:\\Feeds", "about": ""}
        drive.update(more.pop("drive", {}))
        return self.board.servers(dict({"step": step, "drive": drive, "account": ACC, "password": password, "from": "", "old": ""}, **more))

    def calls(self) -> int:
        return len(self.lab_data().get("calls") or [])

    def test_test_save_connect_remove_and_undo(self) -> None:
        answers = []
        wrong = self.step("drive-test", "wrong-pw")
        answers.append(wrong)
        self.assertEqual(wrong["state"], "denied")
        self.assertIn("DOMAIN", wrong["why"])  # the next step: check the account, type the password again
        with self.assertRaises(ValueError):
            self.step("drive-save")  # no passed test
        answers.append(self.step("drive-test"))
        self.assertEqual(answers[-1]["state"], "ok")
        key = next(iter(self.board.tested))
        stamp, _at, who = self.board.tested[key]
        self.board.tested[key] = (stamp, time.time() - 1000, who)
        with self.assertRaises(ValueError):
            self.step("drive-save")  # an old stamp
        answers.append(self.step("drive-test"))
        with self.assertRaises(ValueError):
            self.step("drive-save", "another-pw")  # not the sign-in that was tested
        with self.assertRaises(ValueError):
            self.step("drive-save", drive={"share": "\\\\app-dev-01\\e$\\Orders"})  # not the folder that was tested
        saved = self.step("drive-save", drive={"folder": "E:\\Other", "about": "typed after the test"})  # words the test is not about
        answers.append(saved)
        self.assertEqual(saved["saved"], "sales-dev-files")
        self.assertIn("sales-dev-files", netdrives.saved(self.root))
        answers.append(self.board.servers({"step": "undo", "undo": saved["undo"]}))
        self.assertNotIn("sales-dev-files", netdrives.saved(self.root))
        answers.append(self.step("drive-test"))
        answers.append(self.step("drive-save"))
        self.set_lab(lambda data: data["drives"]["Y:"].update(connected=False))
        connected = self.board.servers({"step": "drive-connect", "alias": "sales-dev-files"})
        answers.append(connected)
        self.assertEqual(connected["result"], "ok")
        removed = self.board.servers({"step": "drive-remove", "alias": "sales-dev-files"})
        answers.append(removed)
        self.assertNotIn("sales-dev-files", netdrives.saved(self.root))
        answers.append(self.board.servers({"step": "undo", "undo": removed["undo"]}))
        self.assertIn("sales-dev-files", netdrives.saved(self.root))
        answers.append(self.board.servers({"step": "list"}))
        self.assertNotIn(SECRET, json.dumps(answers))
        for path in self.root.rglob("*"):  # no log, record or event holds it; only the .env keeps it
            if path.is_file() and path.name != ".env" and path != self.lab and path.suffix not in (".py", ".pyc"):  # the lab file is the fake server's own list of accounts
                try:
                    self.assertNotIn(SECRET, path.read_text(encoding="utf-8", errors="replace"), str(path))
                except OSError:
                    pass

    def test_a_refused_kept_password_is_not_sent_again(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        self.set_lab(lambda data: data["servers"]["app-dev-01"]["accounts"].update({ACC.lower(): "changed-on-the-server"}))
        before = self.calls()
        first = self.step("drive-test", "", old="sales-dev-files")  # Edit, the password kept
        self.assertEqual(first["state"], "denied")
        self.assertTrue(first.get("again"))
        self.assertEqual(self.calls(), before + 1)
        again = self.step("drive-test", "", old="sales-dev-files")
        self.assertEqual(again["state"], "denied")
        self.assertEqual(self.calls(), before + 1)  # not sent to Windows again: the person types it
        self.assertTrue(netdrives.refused(self.root, "sales-dev-files"))
        self.assertEqual(self.step("drive-test", "changed-on-the-server", old="sales-dev-files")["state"], "ok")

    def test_a_long_system_name_says_the_limit(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self.step("drive-test", drive={"system": "a" * (netdrives.SYSTEM_MAX + 1)})
        self.assertIn(str(netdrives.SYSTEM_MAX), str(caught.exception))
        self.assertEqual(self.step("drive-test", drive={"system": "a" * netdrives.SYSTEM_MAX})["state"], "ok")
        name = netdrives.name_for(self.root, "a" * netdrives.SYSTEM_MAX, "prod") + "-99"
        self.assertTrue(connections.ALIAS.match(name), name)  # the longest made name is still a name

    def test_a_drive_is_not_added_by_the_general_form(self) -> None:
        listed = self.board.servers({"step": "list"})
        self.assertNotIn(netdrives.TYPE, listed["types"])
        with self.assertRaises(ValueError):
            self.board.servers({"step": "test", "alias": "my-files", "account": ACC, "password": SECRET, "own": {"type": netdrives.TYPE, "env": "dev", "share": "\\\\app-dev-01\\e$"}})

    def test_a_broken_record_file_or_drives_block_never_takes_the_connections_away(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        for broken in ('{"board": 5}', '[1, 2]', '{"board": {"sales-dev-files": 7}, "host": {"x": {"state": 3}}}', "not json"):
            (self.root / netdrives.STATE).parent.mkdir(parents=True, exist_ok=True)
            (self.root / netdrives.STATE).write_text(broken, encoding="utf-8")
            view = netdrives.view(self.root)
            self.assertTrue(view["on"], broken)
            self.assertEqual(len([row for row in view["rows"] if row["alias"]]), 1, broken)
        with mock.patch.object(netdrives, "view", side_effect=RuntimeError("boom")):
            listed = self.board.servers({"step": "list"})
        self.assertIn("connections", listed)
        self.assertNotIn("boom", listed["drives"]["fault"])  # (review 2) plain words for the person, no Python text
        self.assertEqual(listed["drives"]["fault"], drivegate.say("drives.fault"))

    def test_an_environment_outside_the_four_is_prod_for_the_gate_and_asks_for_a_choice(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        connections.write_env(self.root, {connections.env_key("sales-dev-files", "env"): "uat"})
        row = next(row for row in netdrives.view(self.root)["rows"] if row["alias"] == "sales-dev-files")
        self.assertFalse(row["env_ok"])
        self.assertEqual(row["button"], "setup")
        self.assertEqual(drivegate.judge("Set-Content Y:\\a.txt 1", self.root, None)["verdict"], "refuse")
        self.assertIsNotNone(netdrives.may_open(self.root, "sales-dev-files"))

    def test_find_and_the_details_say_the_state_and_only_a_letter_that_is_there(self) -> None:
        from core import messages
        from modules.gate import commands

        self.step("drive-test")
        self.step("drive-save")
        connections.save(self.root, "sales-dev", {"account": ACC, "password": SECRET}, {"type": "sqlserver", "env": "dev", "host": "sql-dev-01.example.invalid", "auth": "windows"})
        text = commands.servers_find(self.root, ["sales", "dev"])["_text"]
        self.assertIn(messages.text("drives.now.connected"), text)
        self.assertNotIn(messages.text("drives.find.two"), text)  # a SQL Server connection and a drive: two ways to one system
        self.set_lab(lambda data: data["drives"]["Y:"].update(connected=False))
        self.assertIn(messages.text("drives.now.notconn"), commands.servers_find(self.root, ["sales", "dev"])["_text"])
        netdrives.record(self.root, "board", "sales-dev-files", "denied", "86")
        self.assertIn(messages.text("drives.now.denied"), netdrives.details(self.root, "sales-dev-files"))
        self.set_lab(lambda data: data["drives"].pop("Y:"))
        self.assertIn("network drive - =", netdrives.details(self.root, "sales-dev-files").replace("网络盘 - =", "network drive - ="))  # no letter now: none named
        self.step("drive-test", drive={"share": "\\\\app-dev-01\\e$\\Orders", "letter": "Z:"})
        self.step("drive-save", drive={"share": "\\\\app-dev-01\\e$\\Orders", "letter": "Z:"})
        self.assertIn(messages.text("drives.find.two"), commands.servers_find(self.root, ["sales", "dev"])["_text"])  # two drives: ask


class SaveWithoutTest(DriveCase):
    """A drive Windows has connected is set up and changed without a test; only a sign-in typed now is tested, also when Windows uses another account for that server (2026-12-17)."""

    def setUp(self) -> None:
        super().setUp()
        self.board = boardserve.Board(self.root, False, 8799, [])
        self.addCleanup(lambda: self.board.link.stop() if hasattr(self.board.link, "stop") else None)

    step = BoardSteps.step

    def row(self, key: str) -> Dict[str, Any]:
        return next(row for row in netdrives.view(self.root)["rows"] if row["key"] == key)

    def calls(self) -> list:
        return self.lab_data().get("calls") or []

    def other(self) -> None:
        self.set_lab(lambda data: data["servers"]["app-dev-01"]["accounts"].update({"testcorp\\other": OTHER}))

    def test_a_connected_drive_is_saved_with_no_account_and_no_test(self) -> None:
        saved = self.step("drive-save", "", account="")
        self.assertEqual(saved["saved"], "sales-dev-files")
        self.assertEqual(self.calls(), [])  # Windows was not asked
        self.assertEqual(netdrives.identity(self.root, "sales-dev-files").get("password", ""), "")
        row = self.row("sales-dev-files")
        self.assertEqual((row["dot"], row["button"], row["connected"], row["kept"]), ("working", "", True, False))
        self.assertIn(ACC, row["tip"])  # the account Windows uses
        self.assertEqual(self.board.servers({"step": "list"})["drives"]["apart"], "")

    def test_the_chats_need_a_sign_in_only_when_they_run_apart(self) -> None:
        self.step("drive-save", "", account="")
        drive = netdrives.saved(self.root)["sales-dev-files"]
        with mock.patch.object(connections, "state", return_value={"primary": "orders-dev"}):
            row = self.row("sales-dev-files")
            self.assertEqual((row["dot"], row["button"]), ("waits", "signin"))
            self.assertEqual(row["tip"], say("drives.st.nosignin.chats", alias="orders-dev"))
            self.assertEqual(netdrives.find_fields(self.root, drive)["state"], say("drives.now.nosignin.both"))
            self.assertEqual(netdrives.host_line(self.root), "")  # nothing to connect with
        self.assertEqual(netdrives.find_fields(self.root, drive)["state"], say("drives.now.connected"))

    def test_qat_and_prod_never_ask_for_a_sign_in_for_the_chats(self) -> None:
        self.set_lab(lambda data: data["drives"].update({"P:": {"remote": "\\\\app-prod-01\\feeds", "account": ACC}}))
        self.step("drive-save", "", account="", drive={"share": "\\\\app-prod-01\\feeds", "letter": "P:", "env": "prod"})
        with mock.patch.object(connections, "state", return_value={"primary": "orders-dev"}):
            row = self.row("sales-prod-files")
            self.assertEqual((row["dot"], row["button"]), ("working", ""))
            self.assertEqual(row["tip"], say("drives.st.ready.nochats", account=ACC))

    def test_a_drive_that_is_not_connected_is_not_saved_without_a_test(self) -> None:
        self.set_lab(lambda data: data["drives"]["Y:"].update(connected=False))
        with self.assertRaises(ValueError):
            self.step("drive-save", "", account="")
        with self.assertRaises(ValueError):
            self.step("drive-save", "", account="", drive={"share": "\\\\app-dev-01\\e$\\Nowhere"})

    def test_off_and_no_sign_in_asks_for_one(self) -> None:
        self.step("drive-save", "", account="")
        self.set_lab(lambda data: data["drives"]["Y:"].update(connected=False))
        row = self.row("sales-dev-files")
        self.assertEqual((row["dot"], row["button"]), ("paused", "signin"))
        self.assertEqual(netdrives.find_fields(self.root, netdrives.saved(self.root)["sales-dev-files"])["state"], say("drives.now.nosignin"))

    def test_a_saved_drive_is_changed_without_a_test_and_keeps_its_sign_in(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        before = len(self.calls())
        saved = self.step("drive-save", "", old="sales-dev-files", drive={"system": "orders", "env": "ist", "folder": "F:\\New", "about": "Nightly files"})
        self.assertEqual(saved["saved"], "orders-ist-files")
        self.assertEqual(list(netdrives.saved(self.root)), ["orders-ist-files"])
        self.assertEqual(netdrives.identity(self.root, "orders-ist-files")["password"], SECRET)
        row = self.row("orders-ist-files")
        self.assertEqual((row["folder"], row["about"], row["kept"]), ("F:\\New", "Nightly files", True))
        self.assertEqual(len(self.calls()), before)
        self.board.servers({"step": "undo", "undo": saved["undo"]})
        self.assertEqual(list(netdrives.saved(self.root)), ["sales-dev-files"])

    def test_a_changed_sign_in_or_folder_needs_a_test(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        for more in ({"password": "new-one"}, {"password": "", "account": "TESTCORP\\other"}, {"password": "", "drive": {"share": "\\\\app-dev-01\\e$\\Orders"}}):
            with self.assertRaises(ValueError, msg=str(more)):
                self.step("drive-save", old="sales-dev-files", **more)

    def test_the_sign_in_can_be_taken_out(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        self.step("drive-save", "", account="", old="sales-dev-files")
        self.assertEqual(netdrives.identity(self.root, "sales-dev-files").get("account", ""), "")
        self.assertEqual(netdrives.identity(self.root, "sales-dev-files").get("password", ""), "")

    def test_a_refused_password_stays_refused_after_an_edit(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        netdrives.record(self.root, "board", "sales-dev-files", "denied", "86")
        self.step("drive-save", "", old="sales-dev-files", drive={"about": "other words"})
        self.assertTrue(netdrives.refused(self.root, "sales-dev-files"))
        self.step("drive-save", "", old="sales-dev-files", drive={"system": "orders"})
        self.assertTrue(netdrives.refused(self.root, "orders-dev-files"))  # under its new name too: never sent again by itself

    def test_undo_brings_back_that_a_password_was_refused(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        netdrives.record(self.root, "host", "sales-dev-files", "denied", "86")
        moved = self.step("drive-save", "", old="sales-dev-files", drive={"system": "orders"})
        self.board.servers({"step": "undo", "undo": moved["undo"]})
        self.assertTrue(netdrives.refused(self.root, "sales-dev-files"))
        self.assertFalse(netdrives.refused(self.root, "orders-dev-files"))
        self.step("drive-test", old="sales-dev-files")  # a new sign-in that passed, taken back: the old password is the refused one again
        saved = self.step("drive-save", old="sales-dev-files")
        self.assertFalse(netdrives.refused(self.root, "sales-dev-files"))
        self.board.servers({"step": "undo", "undo": saved["undo"]}) if saved["undo"] else None
        self.assertEqual(netdrives.refused(self.root, "sales-dev-files"), bool(saved["undo"]))

    def test_a_kept_password_goes_to_no_other_folder(self) -> None:
        self.step("drive-test")
        self.step("drive-save")
        before = len(self.calls())
        found = self.step("drive-test", "", old="sales-dev-files", drive={"share": "\\\\app-ist-02\\Other"})
        self.assertEqual(found["state"], "denied")
        self.assertEqual(len(self.calls()), before)  # Windows was not asked
        with self.assertRaises(ValueError):
            self.step("drive-save", "", old="sales-dev-files", drive={"share": "\\\\app-ist-02\\Other"})

    def test_another_account_is_tested_in_a_session_of_its_own_and_the_drive_stays(self) -> None:
        self.other()
        with mock.patch.object(connections, "state", return_value={"primary": "orders-dev"}):
            found = self.step("drive-test", OTHER, account="TESTCORP\\other")
        self.assertEqual(found["state"], "ok", found)
        self.assertEqual(found["words"], say("drives.test.apart.chats", account="TESTCORP\\other", kept=ACC, letter="Y:"))
        self.assertEqual(self.lab_data()["drives"]["Y:"]["account"], ACC)
        self.assertEqual([bool(one.get("apart")) for one in self.calls()], [False, True])
        self.assertNotIn(OTHER, json.dumps(found))
        self.step("drive-save", OTHER, account="TESTCORP\\other")
        self.assertEqual(netdrives.identity(self.root, "sales-dev-files")["account"], "TESTCORP\\other")
        with mock.patch.object(connections, "state", return_value={"primary": "orders-dev"}):
            self.assertEqual(self.row("sales-dev-files")["tip"], say("drives.st.ready.two", account=ACC, chats="TESTCORP\\other"))

    def test_a_wrong_password_for_the_other_account_is_said_as_one(self) -> None:
        self.other()
        found = self.step("drive-test", "nope", account="TESTCORP\\other")
        self.assertEqual((found["state"], found["why"]), ("denied", say("drives.test.denied")))
        self.assertFalse(found.get("other"))
        self.assertEqual(self.lab_data()["drives"]["Y:"]["account"], ACC)

    def test_a_folder_the_other_account_may_not_open_does_not_pass(self) -> None:
        self.other()
        self.set_lab(lambda data: data["servers"]["app-dev-01"].update(walls=["\\\\app-dev-01\\e$\\Feeds"]))
        self.assertNotEqual(self.step("drive-test", OTHER, account="TESTCORP\\other")["state"], "ok")

    def test_when_the_session_cannot_start_the_conflict_is_the_answer(self) -> None:
        self.other()
        self.set_lab(lambda data: data.update(no_apart=True))
        found = self.step("drive-test", OTHER, account="TESTCORP\\other")
        self.assertEqual((found["state"], found["why"]), ("denied", say("drives.test.other", server="app-dev-01", account=ACC, letters="Y:")))
        self.assertTrue(found["other"])

    def test_the_password_is_on_no_command_line(self) -> None:
        self.other()
        seen = []
        real = winnet.FakeNet.apart

        def spy(net: Any, account: str, password: str, line: str, cwd: Path, extra: Dict[str, str], seconds: float) -> Any:
            seen.append((line, dict(extra), seconds))
            return real(net, account, password, line, cwd, extra, seconds)

        with mock.patch.object(winnet.FakeNet, "apart", spy):
            self.step("drive-test", OTHER, account="TESTCORP\\other")
        (line, extra, seconds), = seen
        self.assertNotIn(OTHER, line + json.dumps(extra))
        self.assertNotIn("app-dev-01", line)  # nor the folder: no character of it is read by the shell
        self.assertEqual(seconds, netdrives.TEST_SECONDS + netdrives.LOOK_SECONDS)

    def test_the_sign_ins_say_their_server(self) -> None:
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        self.assertEqual([(one["alias"], one["server"]) for one in netdrives.signins(self.root)], [("sales-dev-files", "app-dev-01")])


class AddAndDisconnect(DriveCase):
    """A drive the person adds on the page, and one they take off this computer there (2026-12-17): nothing is forced, nothing comes back by itself, and the test opens the folder."""

    def setUp(self) -> None:
        super().setUp()
        self.board = boardserve.Board(self.root, False, 8799, [])
        self.addCleanup(lambda: self.board.link.stop() if hasattr(self.board.link, "stop") else None)

    def step(self, step: str, password: str = SECRET, **drive: Any) -> Dict[str, Any]:
        made = dict({"system": "orders", "env": "ist", "share": "\\\\app-ist-02\\Orders", "letter": "Z:", "folder": "", "about": ""}, **drive)
        return self.board.servers({"step": step, "add": True, "drive": made, "account": ACC, "password": password, "from": "", "old": ""})

    def row(self, key: str) -> Dict[str, Any]:
        return next(row for row in netdrives.view(self.root)["rows"] if row["key"] == key)

    def cut(self, letter: str, share: str) -> Dict[str, Any]:
        return self.board.servers({"step": "drive-disconnect", "letter": letter, "share": share})

    def test_add_connects_and_saves_and_undo_takes_both_back(self) -> None:
        self.assertEqual(self.step("drive-test")["state"], "ok")
        self.assertNotIn("Z:", self.lab_data()["drives"])  # a test leaves nothing behind
        answer = self.step("drive-save")
        self.assertEqual((answer["saved"], answer["result"], answer["letter"]), ("orders-ist-files", "ok", "Z:"))
        self.assertTrue(self.lab_data()["drives"]["Z:"]["connected"])
        row = self.row("orders-ist-files")
        self.assertEqual((row["letter"], row["connected"], row["folder"], row["dot"]), ("Z:", True, "", "working"))
        undone = self.board.servers({"step": "undo", "undo": answer["undo"]})
        self.assertEqual((undone["undone"], undone["words"]), (True, ""))
        self.assertNotIn("Z:", self.lab_data()["drives"])
        self.assertNotIn("orders-ist-files", netdrives.saved(self.root))

    def test_undo_says_when_windows_keeps_the_letter(self) -> None:
        self.step("drive-test")
        answer = self.step("drive-save")
        self.set_lab(lambda data: data["drives"]["Z:"].update(busy=True))
        self.assertIn("Z:", self.board.servers({"step": "undo", "undo": answer["undo"]})["words"])
        self.assertIn("Z:", self.lab_data()["drives"])

    def test_an_undo_of_an_edit_leaves_the_letter(self) -> None:
        name = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds")
        more = {"drive": {"system": "sales", "env": "ist", "share": "\\\\app-dev-01\\e$\\Feeds", "letter": "Y:", "folder": "", "about": ""}, "account": ACC, "password": SECRET, "from": "", "old": name}
        self.board.servers({"step": "drive-test", **more})
        answer = self.board.servers({"step": "drive-save", **more})
        self.board.servers({"step": "undo", "undo": answer["undo"]})
        self.assertIn("Y:", self.lab_data()["drives"])
        self.assertIn(name, netdrives.saved(self.root))

    def test_add_refuses_a_folder_that_is_there_and_a_letter_that_is_not_free(self) -> None:
        for step in ("drive-test", "drive-save"):
            with self.assertRaises(ValueError) as caught:
                self.step(step, share="//APP-IST-01/feeds/")
            self.assertIn("X:", str(caught.exception))
        for letter in ("Y:", "C:", ""):
            with self.assertRaises(ValueError):
                self.step("drive-test", letter=letter)

    def test_the_letters_offered_are_free_and_no_saved_drive_waits_for_one(self) -> None:
        self.keep("sales", "ist", "\\\\app-ist-02\\Apps", "W:")
        self.set_lab(lambda data: data.update(disks=["D:", "E:"]))
        free = netdrives.view(self.root)["free"]
        self.assertEqual(free[:3], ["Z:", "V:", "U:"])  # Y: and X: are drives, W: is kept for the saved one
        self.assertEqual(free[-1], "F:")

    def test_an_account_that_may_not_open_the_folder_does_not_pass(self) -> None:
        self.set_lab(lambda data: data["servers"]["app-ist-02"].update(walls=["\\\\app-ist-02\\e$", "\\\\app-ist-02\\Orders"]))
        for at in ("", "look"):  # refused when Windows connects, and only when the folder is opened
            self.set_lab(lambda data: data["servers"]["app-ist-02"].update(wall_at=at))
            disk, share = self.step("drive-test", share="\\\\app-ist-02\\e$"), self.step("drive-test")
            self.assertEqual((disk["state"], share["state"]), ("failed", "failed"), at)
            self.assertIn("e$", disk["why"])
            self.assertIn("\\\\app-ist-02\\Feeds", disk["why"])
            self.assertNotIn("e$", share["why"])
            self.assertNotIn("error 5", disk["why"] + share["why"])
            self.assertEqual(self.lab_data().get("deviceless") or [], [])
            with self.assertRaises(ValueError):
                self.step("drive-save")

    def test_a_folder_that_never_opens_ends_at_the_limit(self) -> None:
        self.set_lab(lambda data: data["servers"]["app-ist-02"].update(hang_look=3))
        with mock.patch.object(netdrives, "LOOK_SECONDS", 0.3):
            started = time.time()
            answer = self.step("drive-test")
        self.assertEqual(answer["state"], "down")
        self.assertLess(time.time() - started, 2.5)

    def test_a_drive_the_person_disconnected_waits_for_connect(self) -> None:
        name = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Feeds")
        self.assertEqual(self.cut("Y:", "\\\\app-dev-01\\e$\\Feeds")["result"], "ok")
        self.assertNotIn("Y:", self.lab_data()["drives"])
        row = self.row(name)
        self.assertEqual((row["letter"], row["saved_letter"], row["dot"], row["button"]), ("", "Y:", "paused", "connect"))
        self.assertEqual(row["tip"], say("drives.st.off"))
        for where in ("board", "host"):  # the start of the board, and the sign-in session of its chats
            self.assertEqual(netdrives.connect_many(self.root, where), {})
        self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:", "E:\\Other", old=name)
        self.assertEqual(netdrives.connect_many(self.root, "board"), {})  # an edit does not bring it back
        self.assertEqual(self.board.servers({"step": "drive-connect", "alias": name})["result"], "ok")
        self.assertEqual(self.row(name)["dot"], "working")
        self.set_lab(lambda data: data["drives"]["Y:"].update(connected=False))
        self.assertEqual(netdrives.connect_many(self.root, "board"), {name: "ok"})  # from here on as before

    def test_connected_again_in_windows_counts_as_wanted(self) -> None:
        name = self.keep("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:")
        held = self.lab_data()["drives"]["Y:"]
        self.cut("Y:", "\\\\app-dev-01\\e$\\Feeds")
        self.set_lab(lambda data: data["drives"].update({"Y:": held}))
        self.assertEqual(self.row(name)["dot"], "working")
        self.assertFalse(netdrives.put_away(netdrives.records(self.root), name))

    def test_a_drive_that_is_not_set_up_goes_from_the_list(self) -> None:
        self.assertEqual(self.cut("X:", "\\\\app-ist-01\\feeds")["result"], "ok")
        self.assertEqual([row["letter"] for row in netdrives.view(self.root)["rows"]], ["Y:"])
        self.assertEqual(self.cut("X:", "\\\\app-ist-01\\feeds")["result"], "ok")  # gone already: no error

    def test_an_open_file_is_never_forced_and_another_folder_is_left_alone(self) -> None:
        self.set_lab(lambda data: data["drives"]["Y:"].update(busy=True))
        busy = self.cut("Y:", "\\\\app-dev-01\\e$\\Feeds")
        self.assertEqual(busy["result"], "busy")
        self.assertIn("Y:", busy["words"])
        self.assertEqual(self.cut("X:", "\\\\app-ist-01\\other")["result"], "moved")  # the page was old
        self.assertEqual(sorted(self.lab_data()["drives"]), ["X:", "Y:"])

    def test_the_chats_line_only_when_they_have_a_sign_in_session_of_their_own(self) -> None:
        netdrives.note_seen(self.root, "host", ["Y:"])
        with mock.patch.object(connections, "state", return_value={"primary": ""}):
            self.assertFalse(self.row("Y:")["host"])
        with mock.patch.object(netonly, "available", return_value=True), mock.patch.object(connections, "state", return_value={"primary": "sales-dev"}):
            self.assertTrue(self.row("Y:")["host"])
            self.assertFalse(self.row("X:")["host"])

    def test_with_no_folder_on_the_server_the_agent_is_told_what_is_known(self) -> None:
        name = self.keep("sales", "ist", "\\\\app-ist-01\\feeds", "X:")
        words = netdrives.details(self.root, name)
        self.assertIn("\\\\app-ist-01\\feeds", words)
        self.assertIn("X:\\ ", words)  # the letter is the root of the share
        self.assertNotIn(" - ", words)


class GateSetup(TaskCase):
    """Saved drives of DEV (Y:), IST (X:) and PROD (P:), and a drive with no label (U:), in a task."""

    def setUp(self) -> None:
        super().setUp()
        use_packs(self.root, "winserver")
        self.lab = self.root / "lab-drives.json"
        data = fake(self.lab)
        data["drives"].update({"P:": {"remote": "\\\\app-prod-01\\e$", "account": ACC}, "U:": {"remote": "\\\\app-ist-02\\e$\\Apps", "account": ACC, "dir": str(self.root / "u-share")}})
        data["drives"]["Y:"]["dir"] = str(self.root / "y-share")
        self.lab.write_text(json.dumps(data), encoding="utf-8")
        (self.root / "y-share").mkdir()
        self.env[winnet.LAB] = str(self.lab)
        patcher = mock.patch.dict(os.environ, {winnet.LAB: str(self.lab), "HARNESS_ROOT": str(self.root)})
        patcher.start()
        self.addCleanup(patcher.stop)
        for system, env, share, letter in (("sales", "dev", "\\\\app-dev-01\\e$\\Feeds", "Y:"), ("sales", "ist", "\\\\app-ist-01\\feeds", "X:"), ("sales", "prod", "\\\\app-prod-01\\e$", "P:")):
            own = {"type": netdrives.TYPE, "auth": "windows", "system": system, "env": env, "share": share, "letter": letter, "folder": ""}
            netdrives.save(self.root, netdrives.name_for(self.root, system, env), own, {"account": ACC, "password": SECRET})
        self.new()

    def term(self, command: str) -> Dict[str, Any]:
        data = pre_tool(SESSION, "run_in_terminal", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        return self.hook(data)

    def word(self, command: str) -> str:
        return self.term(command).get("permissionDecision") or "pass"

    def ps(self, command: str, mark: Any = None) -> str:
        data = pre_tool(SESSION, "powershell", {"command": command, "explanation": "t", "isBackground": False})
        data["cwd"] = str(self.root)
        if mark is not None:
            data["harness_checker"] = mark
        out = self.hook(data)
        if not out:
            return "pass"
        if "harnessCheck" in out:
            return "check"
        return "card" if "--approval W-" in out.get("permissionDecisionReason", "") else str(out.get("permissionDecision"))

    def pending(self) -> list:
        from core import approvals

        return approvals.pending(self.root, 10, file=approvals.ACTIONS)


class Gate(GateSetup):
    """Layer 1 of the drives (A10): facts, and a closed list of plain lines. The cases of the table are in `gate_fence/cases/drives.json` (test_gate_security); here what they do not show."""

    def test_the_closed_list(self) -> None:
        steps = drivegate.steps
        self.assertEqual(steps("Copy-Item -Path P:\\a -Destination:Y:\\b -Recurse"), [("read", "P:\\a"), ("write", "Y:\\b")])
        self.assertEqual(steps("robocopy .\\out Y:\\out /MIR /R:2"), [("read", ".\\out"), ("gone", "Y:\\out")])
        self.assertEqual(steps("Move-Item Y:\\a Y:\\b"), [("gone", "Y:\\a"), ("write", "Y:\\b")])
        self.assertEqual(steps("pwsh -ExecutionPolicy Bypass -File Y:\\x.ps1"), [("run", "Y:\\x.ps1")])
        self.assertEqual(steps("Set-Content '\\\\app-dev-01\\e$\\Feeds\\a b.txt' 'x y'"), [("write", "\\\\app-dev-01\\e$\\Feeds\\a b.txt")])
        self.assertEqual(steps("Get-Content P:\\a.log -Tail 20"), [("read", "P:\\a.log")])
        for line in ("robocopy P:\\a Y:\\a /MOV", "Copy-Item a Y:\\b -Filter x", "powershell -File Y:\\x.ps1 -Force", "powershell -ExecutionPolicy RemoteSigned -File Y:\\x.ps1",
                     "Set-Content $d\\a 1", "Set-Content Y:\\a\\..\\b 1", "Set-Content (\"Y:\\a\") 1", "Copy-Item a,b Y:\\", "Rename-Item Y:\\a b", "Set-Content Y:\\a 1; Get-Date", "Copy-Item a b c"):
            self.assertIsNone(steps(line), line)

    def test_dev_writes_wait_until_the_task_opens_the_drive_and_prod_is_refused_with_no_card(self) -> None:
        self.assertEqual(self.ps("Copy-Item a.csv Y:\\in\\a.csv"), "card")
        self.assertEqual(self.pending()[-1]["offers"], [{"system": "sales-dev-files", "env": "dev", "scope": "all"}])
        tasklife.set_allow(self.root, TASK, "sales-dev-files", True, interactive=True)
        for line in ("Copy-Item a.csv Y:\\in\\a.csv", "Copy-Item a.csv \\\\app-dev-01\\e$\\Feeds\\in\\a.csv", "Remove-Item Y:\\in\\old.csv"):
            self.assertEqual(self.ps(line), "pass", line)
        self.assertEqual(self.ps("Remove-Item -Recurse -Force Y:\\"), "card")  # the whole drive: the person's, even opened
        self.assertEqual(self.ps("Copy-Item Y:\\in\\a.csv .\\work\\a.csv"), "pass")  # a copy from the drive into the workspace
        for line in ("Copy-Item Y:\\in\\a.csv C:\\Windows\\a.csv", "Copy-Item Y:\\in\\a.csv C:\\Users\\x\\b.csv", "Copy-Item Y:\\in\\a.csv ../b.csv"):
            self.assertEqual(drivegate.judge(line, self.root, None, str(self.root))["verdict"], "unsure", line)  # outside the workspace: not sure, as with a local source
            self.assertEqual(self.ps(line), "card", line)
        self.assertEqual(drivegate.judge("Copy-Item Y:\\in\\a.csv b.csv", self.root, None, "Y:\\in")["verdict"], "unsure")  # the terminal's folder is on a drive
        cards = len(self.pending())
        for line in ("Copy-Item a.csv P:\\in\\a.csv", "Remove-Item \\\\app-prod-01\\e$\\x.txt", "powershell -ExecutionPolicy Bypass -File P:\\x.ps1", "Set-Content \\\\APP-PROD-01.corp.example.invalid\\e$\\a.txt 1"):
            out = self.term(line)
            self.assertEqual(out.get("permissionDecision"), "deny", line)
            self.assertIn("sales-prod-files", out["permissionDecisionReason"])
        self.assertEqual(len(self.pending()), cards)
        with self.assertRaises(CommandError):
            tasklife.set_allow(self.root, TASK, "sales-prod-files", True, interactive=True)

    def test_a_refusal_says_what_is_true(self) -> None:
        unknown = self.term("icacls P:\\logs /grant x:F")["permissionDecisionReason"]
        write = self.term("Set-Content P:\\a.txt 1")["permissionDecisionReason"]
        script = self.term("powershell -ExecutionPolicy Bypass -File P:\\x.ps1")["permissionDecisionReason"]
        self.assertIn("Copy-Item P:", unknown)  # what reads pass: a copy to this computer
        self.assertNotIn("Copy-Item P:", write)
        self.assertEqual(len({unknown.split("\n")[0], write.split("\n")[0], script.split("\n")[0]}), 3)
        self.assertTrue(netdrives.same_name("app-prod-01.corp.example.invalid", "APP-PROD-01"))
        self.assertFalse(netdrives.same_name("10.9.0.5", "app-prod-01"))  # an address is only itself (no DNS in the hook)

    def test_a_path_is_placed_by_its_full_form(self) -> None:
        data = json.loads(self.lab.read_text(encoding="utf-8"))
        data["drives"]["R:"] = {"remote": "\\\\app-dev-01\\e$", "account": ACC}
        self.lab.write_text(json.dumps(data), encoding="utf-8")
        own = {"type": netdrives.TYPE, "auth": "windows", "system": "orders", "env": "prod", "share": "\\\\app-dev-01\\e$\\Prod", "letter": "", "folder": ""}
        netdrives.save(self.root, netdrives.name_for(self.root, "orders", "prod"), own, {"account": ACC, "password": SECRET})
        self.assertEqual(netdrives.full("//APP-DEV-01/e$//Prod./ a /b. "), ("\\\\app-dev-01\\e$\\prod\\ a\\b", False))
        self.assertEqual(netdrives.full("Y:a.txt"), ("\\\\app-dev-01\\e$\\feeds\\a.txt", True))
        for name in ("Y:\\..\\x", "Y:\\in\\..\\..\\x", "\\\\app-dev-01\\e$\\..\\x", "C:\\x"):  # above the letter's folder or the share: no saved drive
            self.assertIsNone(netdrives.full(name), name)
        self.assertEqual(netdrives.which(self.root, "R:\\Prod\\a")["alias"], "orders-prod-files")  # the longest saved folder
        self.assertEqual(netdrives.which(self.root, "\\\\app-dev-01.corp.example.invalid\\e$\\Feeds\\a")["alias"], "sales-dev-files")
        self.assertIsNone(netdrives.which(self.root, "\\\\app-dev-01\\e$\\Feeds\\..\\Windows\\x"))
        self.assertEqual(drivegate.named(self.root, "x R:\\Prod\\a, \\\\?\\UNC\\app-dev-01\\e$\\Feeds\\b P:\\c Y:\\..\\d"), [("orders-prod-files", "PROD"), ("sales-dev-files", "DEV"), ("sales-prod-files", "PROD")])
        self.assertEqual(self.ps("Set-Content R:\\Prod\\a 1"), "deny")
        self.assertEqual(self.ps("Set-Content \\\\app-dev-01\\e$\\Feeds\\..\\Prod\\a 1"), "deny")  # not sure, and no checker: refused, it names PROD
        self.assertEqual(self.ps("Set-Content R:\\Windows\\x 1"), "card")  # no saved drive: the rule of shared folders

    def test_with_no_checker_what_is_not_sure_is_a_card_and_refused_on_prod(self) -> None:
        tasklife.set_allow(self.root, TASK, "sales-dev-files", True, interactive=True)
        for line, word in (("cd Y:\\in; del a.txt", "card"), ("Set-Content (\"Y:\\a\") 1", "card"), ("cd P:\\in; Set-Content a 1", "deny"), ("Rename-Item P:\\a b", "deny"),
                           ("Get-ChildItem P:\\in | Measure-Object", "pass"), ("Get-Content Y:\\a.csv | Sort-Object", "pass")):
            self.assertEqual(self.ps(line), word, line)

    def test_the_agent_may_not_connect_or_attach_drives(self) -> None:
        for command in ("harness drives connect sales-dev-files", "harness drives attach --session host"):
            self.assertEqual(self.word(command), "deny", command)
        self.assertEqual(self.word("harness drives attach --open"), "deny")
        self.assertEqual(self.word("harness drives check"), "pass")


def said(root: Path, command: str, ids: Any = ("1",), **one: Any) -> Dict[str, Any]:
    """The checker's answer for the parts `ids` of a line, as the extension puts it in the payload (A9: one answer per part)."""
    from modules.gate import checker

    base = {"kind": "read", "systems": [], "reason": "fine", "grave": False, "does": [], "deletes": []}
    base.update(one)
    return {"id": checker.ident(command, str(root)), "segments": [dict(base, id=key) for key in ids], "ms": 900}


class CheckerSide(GateSetup):
    """Layer 2 (A10): what layer 1 is not sure of goes to the checker, and the same table decides from its answer and the drives the code finds in the part."""

    def setUp(self) -> None:
        super().setUp()
        path = self.root / ".harness/policies/gate.json"
        policy = json.loads(path.read_text(encoding="utf-8"))
        policy["checker"] = True
        path.write_text(json.dumps(policy), encoding="utf-8")
        (self.root / "y-share" / "mixed.ps1").write_text("Copy-Item Y:\\in\\a.csv Y:\\done\\a.csv\npython3 tidy.py\n", encoding="utf-8")
        tasklife.set_allow(self.root, TASK, "sales-dev-files", True, interactive=True)

    def test_the_table_on_the_checkers_answer(self) -> None:
        line = "cd Y:\\in; Remove-Item a.txt"
        self.assertEqual(self.ps(line, {"can": True}), "check")
        self.assertEqual(self.ps(line, said(self.root, line, ["1", "2"], kind="destroy", systems=["Y:\\in"])), "pass")  # it runs in the opened drive
        line = "cd X:\\in; Remove-Item a.txt"
        self.assertEqual(self.ps(line, said(self.root, line, ["1", "2"], kind="destroy", systems=["X:\\in"])), "card")
        line = "cd P:\\in; Set-Content a 1"
        self.assertEqual(self.ps(line, said(self.root, line, ["1", "2"], kind="external_write", systems=["P:\\in"])), "deny")
        line = "robocopy C:\\empty Y:\\ /MIR; Get-Date"
        self.assertEqual(self.ps(line, said(self.root, line, ["1", "2"], kind="destroy", systems=["Y:\\"], grave=True)), "card")  # the whole drive: grave, even opened
        line = "Get-Content P:\\a | Set-Content C:\\work\\a.txt"
        self.assertEqual(self.ps(line, said(self.root, line, ["1"], kind="read", systems=["P:\\a"])), "card")  # the floor: PROD, a word that writes, and "read"
        line = "Set-Content \\\\app-dev-01\\e$\\Feeds\\..\\Other\\a 1"
        self.assertEqual(self.ps(line, said(self.root, line, ["1"], kind="external_write", systems=["\\\\app-dev-01\\e$\\Feeds\\..\\Other"])), "card")  # it left the saved folder

    def test_a_script_on_a_drive_goes_to_the_checker_with_its_text(self) -> None:
        from modules.gate import checker

        line = "powershell -ExecutionPolicy Bypass -File Y:\\mixed.ps1"
        self.assertEqual(self.ps(line, {"can": True}), "check")
        self.assertIn("python3 tidy.py", "\n".join(item["text"] for item in checker.files(line, self.root, str(self.root))))
        self.assertEqual(self.ps(line, said(self.root, line, kind="external_write", systems=["Y: drive"])), "pass")  # it changes only the opened drive
        self.assertEqual(self.ps(line, said(self.root, line, kind="external_write", systems=[])), "card")  # no place named, no way to a database
        self.assertEqual(self.ps("powershell -File P:\\x.ps1", {"can": True}), "deny")  # PROD: layer 1 refuses, nothing to read

    def test_one_time_limit_for_the_whole_call(self) -> None:
        data = json.loads(self.lab.read_text(encoding="utf-8"))
        data["servers"]["app-dev-01"]["hang_read"] = 30
        self.lab.write_text(json.dumps(data), encoding="utf-8")
        for name in ("a.ps1", "b.ps1"):
            (self.root / "y-share" / name).write_text("Get-Date\n", encoding="utf-8")
        began = time.monotonic()
        word = self.ps("powershell -File Y:\\a.ps1; powershell -File Y:\\b.ps1", {"can": True})
        self.assertLess(time.monotonic() - began, drivegate.LIMIT + 12)  # far below the 30 s of one hanging read, with room for a busy machine
        self.assertEqual(word, "check")  # not sure: the checker is told it could not see them
        reads = json.loads(self.lab.read_text(encoding="utf-8")).get("reads", [])
        self.assertEqual([item for item in reads if item.endswith(".ps1")], ["y:\\a.ps1"])  # the server that did not answer is not asked again


class ReviewTwoWords(DriveCase):
    """Review 2 of part B, points 9 to 12: what the agent and the person are told."""

    def setUp(self) -> None:
        super().setUp()
        self.board = boardserve.Board(self.root, False, 8799, [])
        self.addCleanup(lambda: self.board.link.stop() if hasattr(self.board.link, "stop") else None)

    step = BoardSteps.step

    def test_9_find_and_details_say_what_the_boards_chats_can_reach(self) -> None:
        from core import messages

        self.step("drive-test")
        self.step("drive-save")
        drive = netdrives.saved(self.root)["sales-dev-files"]
        self.assertEqual(netdrives.find_fields(self.root, drive)["state"], messages.text("drives.now.connected"))
        patcher = mock.patch.object(netdrives, "_apart", return_value=True)  # the chats run in a sign-in session of their own: in the person's session a letter is one for both
        patcher.start()
        self.addCleanup(patcher.stop)
        for state in ("other-account", "noaccess"):  # (a password refused in the board's chats is a refused password: Sign in, as the page says)
            netdrives.record(self.root, "host", "sales-dev-files", state)
            with mock.patch.dict(os.environ, {netdrives.BOARD_VAR: "1"}):
                self.assertEqual(netdrives.find_fields(self.root, drive)["state"], messages.text("drives.now.away"), state)  # in the board's chat: that chat's truth
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(netdrives.BOARD_VAR, None)
                said = netdrives.find_fields(self.root, drive)["state"]
                self.assertEqual(said, messages.text("drives.now.away.both"), state)  # not known where it runs: both, in one sentence
                self.assertIn(said, netdrives.details(self.root, "sales-dev-files"))
        netdrives.record(self.root, "host", "sales-dev-files", "down")
        with mock.patch.dict(os.environ, {netdrives.BOARD_VAR: "1"}):
            self.assertEqual(netdrives.find_fields(self.root, drive)["state"], messages.text("drives.now.hostfail"))

    def test_10_1219_names_the_account_and_its_letter_and_keeps_the_password(self) -> None:
        self.set_lab(lambda data: data["servers"]["app-dev-01"]["accounts"].update({"testcorp\\other": OTHER}))
        found = netdrives.test(self.root, "\\\\app-dev-01\\e$\\Orders", {"account": "TESTCORP\\other", "password": OTHER})  # Y: holds app-dev-01 with another account; no drive saved
        self.assertEqual(found["state"], "denied")
        self.assertTrue(found.get("other"))
        self.assertEqual(found["why"], drivegate.say("drives.test.other", server="app-dev-01", account=ACC, letters="Y:"))
        self.assertNotIn("net use", found["why"])  # what to do is on the page
        self.set_lab(lambda data: (data["drives"].pop("Y:"), data["deviceless"].append({"remote": "\\\\app-dev-01\\e$", "account": ACC})) if "deviceless" in data else None)
        found = netdrives.test(self.root, "\\\\app-dev-01\\e$\\Orders", {"account": "TESTCORP\\other", "password": OTHER})  # held with no letter
        self.assertEqual(found["why"], drivegate.say("drives.test.other.none", server="app-dev-01"))
        self.step("drive-test", drive={"share": "\\\\app-ist-01\\feeds", "letter": "X:", "env": "ist"})
        self.step("drive-save", drive={"share": "\\\\app-ist-01\\feeds", "letter": "X:", "env": "ist"})
        self.set_lab(lambda data: (data["servers"]["app-ist-01"]["accounts"].update({"testcorp\\third": OTHER}),
                                   data["drives"].update({"W:": {"remote": "\\\\app-ist-01\\other", "account": "testcorp\\third", "connected": True}}),
                                   data["drives"].pop("X:", None)))
        again = self.step("drive-test", "", drive={"share": "\\\\app-ist-01\\feeds", "letter": "X:", "env": "ist"}, old="sales-ist-files")  # Edit, the kept password: 1219
        self.assertEqual(again["state"], "denied")
        self.assertTrue(again.get("other"))
        self.assertFalse(again.get("again"))
        self.assertFalse(netdrives.refused(self.root, "sales-ist-files"), "1219 is no refused password: it is not cleared or asked for again")

    def test_12_chinese_says_the_words_on_the_screen(self) -> None:
        zh = json.loads((Path(__file__).resolve().parents[1] / "engine/core/messages.zh.json").read_text(encoding="utf-8"))
        drives_zh = {key: value for key, value in zh.items() if key.startswith("drives.")}
        self.assertNotEqual(drives_zh["drives.setup"], "设置")  # the button Set up is not the word of Settings
        for key, value in drives_zh.items():
            self.assertNotIn("设置、Connections", value, key)
            self.assertNotIn("“设置”", value, key)
            self.assertNotIn("服务器", value, key)  # one spelling: server
        self.assertIn("设置 → 连接", drives_zh["drives.now.notconn"])
