"""core/netway.py: the way to GitHub, tried through a small real proxy on this computer and through none (1.9.22)."""

from __future__ import annotations

import socket
import ssl
import unittest
from unittest import mock

from support import HarnessTestCase

from core import connections, launchenv, netway


class FakeSocket:
    """A socket that answers a CONNECT with `status` and accepts everything else."""

    def __init__(self, status: bytes = b"HTTP/1.1 200 Connection established\r\n\r\n") -> None:
        self.status, self.sent, self.closed = status, b"", False

    def settimeout(self, value: float) -> None:
        pass

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def recv(self, size: int) -> bytes:
        out, self.status = self.status, b""
        return out

    def close(self) -> None:
        self.closed = True


class Wrapped:
    def close(self) -> None:
        pass


class Context:
    """Stands for `ssl.create_default_context()`: the handshake works, or the certificate is not trusted on the strict try."""

    def __init__(self, trusted: bool = True) -> None:
        self.trusted, self.check_hostname, self.verify_mode = trusted, True, ssl.CERT_REQUIRED

    def wrap_socket(self, sock: object, server_hostname: str = "") -> Wrapped:
        if not self.trusted and self.verify_mode != ssl.CERT_NONE:
            raise ssl.SSLCertVerificationError("unable to get local issuer certificate")
        return Wrapped()


class WayTests(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.no_dns = mock.patch.object(netway.speednet, "_resolve", lambda *a, **k: None)
        self.no_dns.start()
        self.addCleanup(self.no_dns.stop)
        self.tls = mock.patch.object(netway.speednet.ssl, "create_default_context", lambda: Context())
        self.tls.start()
        self.addCleanup(self.tls.stop)

    def found(self, address: str, by: str):
        return mock.patch.object(launchenv, "proxy_found", return_value=(address, by))

    def test_a_direct_way_that_works(self) -> None:
        asked = []
        with self.found("", ""):
            got = netway.way(self.root, connect=lambda target, timeout: asked.append(target) or FakeSocket())
        self.assertEqual((got["state"], got["why"], got["proxy"], got["by"], got["trust"], got["saved"]), ("ok", "", "", "", True, False))
        self.assertEqual(asked, [("github.com", 443)])

    def test_the_proxy_the_computer_names_is_used_and_named(self) -> None:
        socks = []
        with self.found("127.0.0.1:9000", "script"):
            got = netway.way(self.root, connect=lambda target, timeout: socks.append((target, FakeSocket())) or socks[-1][1])
        self.assertEqual((got["state"], got["proxy"], got["by"], got["saved"]), ("ok", "127.0.0.1:9000", "script", False))
        self.assertEqual(socks[0][0], ("127.0.0.1", 9000))
        self.assertIn(b"CONNECT github.com:443", socks[0][1].sent)
        self.assertEqual(launchenv.settings(self.root)["proxy"], "", "a proxy that was found is not written down")

    def test_each_failure_has_its_word(self) -> None:
        def refuse(target, timeout):
            raise ConnectionRefusedError(61, "Connection refused")

        def silent(target, timeout):
            raise socket.timeout("timed out")

        def nameless(target, timeout):
            raise socket.gaierror(8, "nodename nor servname provided, or not known")

        def other(target, timeout):
            raise OSError(51, "Network is unreachable")

        with self.found("127.0.0.1:9", "system"):
            self.assertEqual(netway.way(self.root, connect=refuse)["why"], "refused")
            self.assertEqual(netway.way(self.root, connect=silent)["why"], "timeout")
            self.assertEqual(netway.way(self.root, connect=nameless)["why"], "name")
            self.assertEqual(netway.way(self.root, connect=other)["why"], "network")
            got = netway.way(self.root, connect=lambda target, timeout: FakeSocket(b"HTTP/1.1 403 Forbidden\r\n\r\n"))
            self.assertEqual((got["state"], got["why"]), ("fail", "proxy"))
            self.assertIn("403", got["detail"])

    def test_a_typed_proxy_that_works_is_kept_for_this_computer(self) -> None:
        got = netway.way(self.root, proxy=" http://proxy.example.org:8080/ ", connect=lambda target, timeout: FakeSocket())
        self.assertEqual((got["state"], got["proxy"], got["by"], got["saved"]), ("ok", "proxy.example.org:8080", "typed", True))
        self.assertEqual(launchenv.settings(self.root)["proxy"], "proxy.example.org:8080")
        self.assertEqual(launchenv.proxy_found(self.root, {}, look=False), ("proxy.example.org:8080", "saved"))
        self.assertEqual(launchenv.extra(self.root, {"PATH": ""})["HTTPS_PROXY"], "http://proxy.example.org:8080", "gh and the agent host get it")

    def test_a_typed_proxy_that_fails_is_not_kept_and_one_that_is_no_address_is_refused(self) -> None:
        def refuse(target, timeout):
            raise ConnectionRefusedError(61, "Connection refused")

        got = netway.way(self.root, proxy="proxy.example.org:8080", connect=refuse)
        self.assertEqual((got["state"], got["why"], got["saved"]), ("fail", "refused", False))
        self.assertEqual(launchenv.settings(self.root)["proxy"], "")
        with self.assertRaises(ValueError) as told:
            netway.way(self.root, proxy="not an address", connect=refuse)
        self.assertIn("host:port", str(told.exception))

    def test_a_certificate_python_does_not_trust_is_told_and_is_no_failure(self) -> None:
        with mock.patch.object(netway.speednet.ssl, "create_default_context", lambda: Context(trusted=False)), self.found("127.0.0.1:9000", "script"):
            got = netway.way(self.root, connect=lambda target, timeout: FakeSocket())
        self.assertEqual((got["state"], got["trust"]), ("ok", False))

    def test_the_words_of_a_sign_in_that_failed_on_the_network(self) -> None:
        self.assertTrue(netway.about_network('gh ended (exit 1): failed to authenticate via web browser: Post "https://github.com/login/device/code": dial tcp 192.0.2.3:443: connectex: A connection attempt failed'))
        self.assertTrue(netway.about_network("proxyconnect tcp: dial tcp 127.0.0.1:9000: connect: connection refused"))
        self.assertTrue(netway.about_network("tls: failed to verify certificate: x509: certificate signed by unknown authority"))
        self.assertFalse(netway.about_network("gh ended (exit 1): error: the device code was denied"))
        self.assertFalse(netway.about_network(""))


class FoundTests(HarnessTestCase):
    def test_where_the_proxy_was_found_in_order(self) -> None:
        self.assertEqual(launchenv.proxy_found(self.root, {}, look=False), ("", ""))
        self.assertEqual(launchenv.proxy_found(self.root, {"https_proxy": "http://env.example:1"}, look=False), ("env.example:1", "environment"))
        with mock.patch.object(launchenv, "_system_proxies", return_value={}), mock.patch.object(launchenv, "looked_up", return_value={"found": "127.0.0.1:9000", "by": "script"}) as slow:
            self.assertEqual(launchenv.proxy_found(self.root, {}), ("127.0.0.1:9000", "script"))
            launchenv.proxy_found(self.root, {}, fresh=True)
            self.assertEqual(slow.call_args.kwargs, {"fresh": True})
            with mock.patch.object(launchenv, "_system_proxies", return_value={"https": "http://fixed.example:8080"}):
                self.assertEqual(launchenv.proxy_found(self.root, {}), ("fixed.example:8080", "system"))
            connections.write_env(self.root, {launchenv.PROXY_KEY: "saved.example:3128"})
            self.assertEqual(launchenv.proxy_found(self.root, {}), ("saved.example:3128", "saved"))
        with self.assertRaises(ValueError):
            launchenv.save_proxy(self.root, "nonsense")


if __name__ == "__main__":
    unittest.main()
