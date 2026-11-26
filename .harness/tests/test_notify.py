"""1.9.x: core/notify.py: listeners in the board's process, one small request out of a command, nothing anywhere else."""

from __future__ import annotations

import builtins
import json
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)
from core import notify


class NotifyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(setattr, notify, "_listeners", list(notify._listeners))
        self.addCleanup(notify.outbound, False)
        notify._listeners = []
        notify.outbound(False)
        self.root = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.root, ".harness", "runtime"))

    def write_port(self, port: int) -> None:
        with open(os.path.join(self.root, ".harness", "runtime", "board-serve.json"), "w") as handle:
            json.dump({"port": port}, handle)

    def server(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(5)
        got = []

        def take() -> None:
            try:
                conn, _ = srv.accept()
                conn.settimeout(2)
                data = b""
                while b"\r\n\r\n" not in data:
                    data += conn.recv(4096)
                head, _, rest = data.partition(b"\r\n\r\n")
                length = int([l for l in head.decode().split("\r\n") if l.lower().startswith("content-length")][0].split(":")[1])
                while len(rest) < length:
                    rest += conn.recv(4096)
                got.append((head.decode(), rest))
                conn.close()
            except Exception as error:  # noqa: BLE001
                got.append(error)

        thread = threading.Thread(target=take)
        thread.start()
        self.addCleanup(srv.close)
        return srv, thread, got

    def test_listeners_are_called_and_one_that_raises_is_skipped(self) -> None:
        seen = []

        def bad(task, part):
            raise RuntimeError("x")

        notify.listen(bad)
        notify.listen(lambda task, part: seen.append((task, part)))
        notify.changed(self.root, "t1", "files")
        notify.changed(self.root, "t2")
        self.assertEqual(seen, [("t1", "files"), ("t2", "state")])

    def test_listening_process_does_not_send_even_with_outbound(self) -> None:
        notify.listen(lambda task, part: None)
        notify.outbound(True)
        with mock.patch("socket.create_connection") as conn:
            notify.changed(self.root, "t")
        conn.assert_not_called()

    def test_outbound_sends_one_well_formed_request(self) -> None:
        srv, thread, got = self.server()
        self.write_port(srv.getsockname()[1])
        notify.outbound(True)
        notify.changed(self.root, "my-task", "calls")
        thread.join(5)
        head, body = got[0]
        lines = head.split("\r\n")
        self.assertEqual(lines[0], "POST /api/notice HTTP/1.1")
        self.assertIn("X-Harness-Board: 1", lines)
        self.assertEqual(json.loads(body), {"task": "my-task", "part": "calls"})

    def test_plain_process_reads_no_file_and_opens_no_socket(self) -> None:
        self.write_port(1)
        with mock.patch.object(builtins, "open", side_effect=AssertionError("read a file")) as opened, mock.patch("socket.create_connection", side_effect=AssertionError("socket")), mock.patch("socket.socket", side_effect=AssertionError("socket")):
            notify.changed(self.root, "t")
        opened.assert_not_called()

    def test_missing_port_file_and_dead_port_never_raise(self) -> None:
        notify.outbound(True)
        notify.changed(self.root, "t")  # no file
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.close()
        self.write_port(port)
        notify.changed(self.root, "t")  # nobody there
        with open(os.path.join(self.root, ".harness", "runtime", "board-serve.json"), "w") as handle:
            handle.write("not json")
        notify.changed(self.root, "t")
        notify.changed(None, "t")

    def test_unlisten(self) -> None:
        seen = []
        fn = lambda task, part: seen.append(task)  # noqa: E731
        notify.listen(fn)
        notify.unlisten(fn)
        notify.unlisten(fn)
        notify.changed(self.root, "t")
        self.assertEqual(seen, [])


if __name__ == "__main__":
    unittest.main()
