"""This computer (1.7.11): the tool folders and the CA bundle VS Code is started with. No test reaches the network: the chain and the check are given."""

from __future__ import annotations

import base64
import os
import stat
from pathlib import Path
from typing import List, Tuple
from unittest import mock

from support import HarnessTestCase

from core import launchenv, connections


def cert(n: int) -> str:
    """A PEM block with a body made of `n` (not a real certificate: the bundle code only reads and dedupes the blocks)."""
    return launchenv.der_to_pem(bytes([n]) * 300)


class LaunchEnvCase(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tools = self.root / "tools" / "az" / "bin"
        self.tools.mkdir(parents=True)
        program = self.tools / ("az.cmd" if os.name == "nt" else "az")
        program.write_text("echo az\n", encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
        certifi = self.root / "tools" / "az" / "Lib" / "site-packages" / "certifi"
        certifi.mkdir(parents=True)
        (certifi / "cacert.pem").write_text(cert(1) + cert(2), encoding="ascii")

    def chain(self, blocks: List[str], trust: str = "None"):
        def given(host: str, proxy: str) -> Tuple[List[str], str]:
            self.asked = (host, proxy)
            return blocks, trust
        return given


class ToolFolders(LaunchEnvCase):
    def test_a_folder_with_a_program_is_kept_and_goes_before_path(self) -> None:
        launchenv.save_paths(self.root, [str(self.tools), "  ", str(self.tools)])
        self.assertEqual(launchenv.settings(self.root)["paths"], [str(self.tools)])
        found = launchenv.extra(self.root, {"PATH": os.pathsep.join(["/usr/bin", str(self.tools)])})
        self.assertEqual(found["PATH"].split(os.pathsep), [str(self.tools), "/usr/bin"], "first, and not twice")

    def test_a_wrong_folder_is_refused_and_nothing_is_kept(self) -> None:
        for bad in ("relative/bin", str(self.root / "nowhere"), str(self.root / "tools")):
            with self.assertRaises(ValueError, msg=bad):
                launchenv.save_paths(self.root, [bad])
        self.assertEqual(launchenv.settings(self.root)["paths"], [])

    def test_a_folder_gone_since_is_left_out_and_an_empty_list_clears(self) -> None:
        launchenv.save_paths(self.root, [str(self.tools)])
        connections.write_env(self.root, {launchenv.PATH_KEY: os.pathsep.join([str(self.tools), str(self.root / "gone")])})
        self.assertEqual(launchenv.extra(self.root, {"PATH": "/usr/bin"})["PATH"].split(os.pathsep), [str(self.tools), "/usr/bin"])
        launchenv.save_paths(self.root, [])
        self.assertEqual(launchenv.extra(self.root, {"PATH": "/usr/bin"}), {})

    def test_the_identities_in_the_same_file_stay(self) -> None:
        connections.write_env(self.root, {"HARNESS_SERVER_DB_ACCOUNT": "me"})
        launchenv.save_paths(self.root, [str(self.tools)])
        self.assertEqual(connections.read_env(self.root)["HARNESS_SERVER_DB_ACCOUNT"], "me")


class Programs(LaunchEnvCase):
    """1.7.37: no more tool folders as a concept: a program that is not found gets "I installed it here"."""

    def test_the_folder_must_hold_the_program_that_asked_for_it(self) -> None:
        for bad, program in ((str(self.root / "nowhere"), "az"), (str(self.root / "tools"), "az"), (str(self.tools), "other"), ("relative", "az")):
            with self.assertRaises(ValueError, msg=bad):
                launchenv.add_folder(self.root, program, bad)
        self.assertEqual(launchenv.settings(self.root)["paths"], [])
        launchenv.add_folder(self.root, "az", ' "' + str(self.tools) + '" ')
        launchenv.add_folder(self.root, "az", str(self.tools))
        self.assertEqual(launchenv.settings(self.root)["paths"], [str(self.tools)], "once")

    def test_the_rows_say_who_needs_each_program_and_carry_the_companys_hint_for_a_missing_one(self) -> None:
        import json
        import tempfile
        from test_toolpacks import make

        recipe = {"tool_folders": [{"label": "Azure CLI", "hint": "C:\\tools\\az\\bin", "program": "tracker-nowhere"}, {"label": "Old", "hint": "an old entry without a program"}]}
        (self.root / launchenv.RECIPE).write_text(json.dumps(recipe), encoding="utf-8")
        with tempfile.TemporaryDirectory() as outside:
            from core import toolpacks

            toolpacks.add(self.root, str(make(Path(outside) / "tracker", needs={"programs": ["tracker-nowhere"], "trust": []})))
            shown = launchenv.state(self.root)
        rows = {row["program"]: row for row in shown["programs"]}
        self.assertEqual(list(rows)[0], "python")
        self.assertTrue(rows["python"]["found"])
        self.assertEqual((rows["tracker-nowhere"]["found"], rows["tracker-nowhere"]["hint"], rows["tracker-nowhere"]["needed_by"][0]["pack"]), (False, "C:\\tools\\az\\bin", "tracker"))
        self.assertEqual([item["label"] for item in shown["recipe"]["tool_folders"]], ["Azure CLI", "Old"], "an entry without a program still works")
        self.assertEqual(shown["recipe"]["tool_folders"][1].get("program"), None)

    def test_a_program_on_the_path_shows_no_hint_and_a_bad_program_name_in_the_recipe_is_named(self) -> None:
        self.assertTrue(any("program" in line for line in launchenv.recipe_errors({"tool_folders": [{"label": "x", "program": "a b!"}]})))
        self.assertEqual(launchenv.recipe_errors({"tool_folders": [{"label": "x", "program": "az"}]}), [])


class Bundle(LaunchEnvCase):
    def test_the_bundle_is_the_tools_roots_and_the_chain_but_the_site_once_each(self) -> None:
        launchenv.save_paths(self.root, [str(self.tools)])
        made = launchenv.make(self.root, "dev.example.org", "http://127.0.0.1:9000/", get_chain=self.chain([cert(9), cert(5), cert(2)]), verify=lambda *_: (True, ""))
        self.assertEqual(self.asked, ("dev.example.org", "127.0.0.1:9000"))
        self.assertTrue(made["ok"])
        self.assertIn("certifi", made["roots"])
        text = (self.root / launchenv.BUNDLE).read_text(encoding="ascii")
        self.assertEqual(launchenv.pem_blocks(text), [cert(1), cert(2), cert(5)], "the site's own (the first of the chain) left out; the root the tool has already, once")
        self.assertEqual(launchenv.extra(self.root, {"PATH": ""})["REQUESTS_CA_BUNDLE"], str(self.root / launchenv.BUNDLE))
        kept = launchenv.state(self.root)["bundle"]
        self.assertEqual((kept["n"], kept["host"], kept["proxy"]), (3, "dev.example.org", "127.0.0.1:9000"))

    def test_a_bundle_whose_check_fails_is_not_kept_and_the_old_one_stays(self) -> None:
        launchenv.make(self.root, "a.example.org", "", get_chain=self.chain([cert(9), cert(5)]), verify=lambda *_: (True, ""))
        before = (self.root / launchenv.BUNDLE).read_text(encoding="ascii")
        made = launchenv.make(self.root, "a.example.org", "", get_chain=self.chain([cert(9)]), verify=lambda *_: (False, "unable to get local issuer certificate"), own_roots=lambda: [])
        self.assertFalse(made["ok"])
        self.assertIn("issuer", made["why"])
        self.assertEqual((self.root / launchenv.BUNDLE).read_text(encoding="ascii"), before)
        self.assertFalse((self.root / launchenv.BUNDLE).with_suffix(".tmp").exists())

    def test_the_systems_own_roots_are_added_only_when_the_chain_alone_fails(self) -> None:
        tried = []

        def verify(path: Path, host: str, proxy: str):
            blocks = launchenv.pem_blocks(path.read_text(encoding="ascii"))
            tried.append(len(blocks))
            return cert(8) in blocks, "" if cert(8) in blocks else "unable to get local issuer certificate"
        launchenv.save_paths(self.root, [str(self.tools)])  # the tool's roots: 1 and 2
        made = launchenv.make(self.root, "c.example.org", "", get_chain=self.chain([cert(9)]), verify=verify, own_roots=lambda: [cert(8), cert(1)])
        self.assertEqual((made["ok"], made["system"], len(tried), tried[1] - tried[0]), (True, 1, 2, 1), "8 added, 1 not twice")
        asked = []
        launchenv.make(self.root, "c.example.org", "", get_chain=self.chain([cert(9), cert(8)]), verify=verify, own_roots=lambda: asked.append(1) or [])
        self.assertEqual(asked, [], "not read when the chain is enough")
        self.assertEqual(launchenv.system_roots("win32"), [])

    def test_the_check_is_made_with_the_new_file_through_the_same_proxy(self) -> None:
        seen = {}

        def verify(path: Path, host: str, proxy: str):
            seen.update(blocks=launchenv.pem_blocks(path.read_text(encoding="ascii")), host=host, proxy=proxy)
            return True, ""
        launchenv.make(self.root, "b.example.org", "10.0.0.1:8080", get_chain=self.chain([cert(9), cert(7)]), verify=verify)
        self.assertIn(cert(7), seen["blocks"])
        self.assertEqual((seen["host"], seen["proxy"]), ("b.example.org", "10.0.0.1:8080"))

    def test_remove_drops_the_file_and_the_variables(self) -> None:
        launchenv.make(self.root, "", "", get_chain=self.chain([cert(9), cert(7)]), verify=lambda *_: (True, ""))
        self.assertEqual(launchenv.settings(self.root)["host"], launchenv.DEFAULT_HOST)
        launchenv.drop_bundle(self.root)
        self.assertFalse((self.root / launchenv.BUNDLE).exists())
        self.assertNotIn("REQUESTS_CA_BUNDLE", launchenv.extra(self.root, {"PATH": ""}))

    def test_a_host_that_is_not_an_address_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            launchenv.make(self.root, "a b; rm", "", get_chain=self.chain([cert(9)]), verify=lambda *_: (True, ""))

    def test_a_host_may_carry_its_port_and_the_chain_is_asked_for_that_port(self) -> None:
        """1.7.38: the recipe's `host` can be `host:port`; Make used to reach port 443 only."""
        self.assertEqual(launchenv.split_host("dev.example.org"), ("dev.example.org", 443))
        self.assertEqual(launchenv.split_host(" dev.example.org:18443 "), ("dev.example.org", 18443))
        for bad in ("a:0", "a:70000", "a:b", "a:1:2", ":8", "a b:9", ""):
            with self.assertRaises(ValueError, msg=bad):
                launchenv.split_host(bad)
        made = launchenv.make(self.root, "localhost:18443", "", get_chain=self.chain([cert(9), cert(5)]), verify=lambda *_: (True, ""))
        self.assertEqual((self.asked, made["host"], launchenv.settings(self.root)["host"]), (("localhost:18443", ""), "localhost:18443", "localhost:18443"))
        with self.assertRaises(ValueError):
            launchenv.make(self.root, "localhost:99999", "", get_chain=self.chain([cert(9)]), verify=lambda *_: (True, ""))
        argv: list = []

        class Done:
            stdout, stderr = "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(bytes([4]) * 60).decode("ascii") + "\n-----END CERTIFICATE-----\nVerify return code: 0 (ok)\n", ""

        def run(command: list, **_kw: object) -> Done:
            argv.extend(command)
            return Done()
        with mock.patch.object(launchenv.shutil, "which", return_value="/usr/bin/openssl"):
            launchenv.chain_openssl("localhost:18443", "", run)
        self.assertEqual((argv[argv.index("-servername") + 1], argv[argv.index("-connect") + 1]), ("localhost", "localhost:18443"))
        script: list = []
        with self.assertRaises(ValueError):  # the made-up answer holds no TRUST line; the script it was given is what is looked at
            launchenv.chain_windows("localhost:18443", "127.0.0.1:9000", lambda command, **_kw: script.append(command[-1]) or Done())
        self.assertIn("$h = 'localhost'; $port = 18443;", script[0])
        self.assertNotIn("__PORT__", script[0])
        self.assertEqual(launchenv.recipe_errors({"ca_bundle": {"host": "localhost:18443", "proxy": "127.0.0.1:9000"}}), [])
        self.assertTrue(launchenv.recipe_errors({"ca_bundle": {"host": "localhost:abc"}}))

    def test_no_chain_because_nothing_answered_names_the_proxy_not_an_errno(self) -> None:
        class Down:
            stdout, stderr = "", "connect:errno=61\n"

        with mock.patch.object(launchenv.shutil, "which", return_value="/usr/bin/openssl"):
            with self.assertRaises(ValueError) as proxy:
                launchenv.chain_openssl("h.example.org", "127.0.0.1:9009", lambda *a, **k: Down())
            with self.assertRaises(ValueError) as host:
                launchenv.chain_openssl("h.example.org", "", lambda *a, **k: Down())
        self.assertIn("127.0.0.1:9009", str(proxy.exception))
        self.assertNotIn("errno", str(proxy.exception))
        self.assertIn("h.example.org", str(host.exception))
        self.assertNotIn("9009", str(host.exception))

        class Odd:
            stdout, stderr = "", "something else broke\n"

        with mock.patch.object(launchenv.shutil, "which", return_value="/usr/bin/openssl"):
            with self.assertRaises(ValueError) as other:
                launchenv.chain_openssl("h.example.org", "", lambda *a, **k: Odd())
        self.assertIn("something else broke", str(other.exception), "a failure that is not a missing answer keeps its words")

    def test_proxy_addresses_and_pem_reading(self) -> None:
        self.assertEqual(launchenv.proxy_address("http://user@127.0.0.1:9000/"), "127.0.0.1:9000")
        self.assertEqual(launchenv.proxy_address("nonsense"), "")
        for bad in ("p.example.org:99999", "p.example.org:0", "not a proxy:::"):  # W14-08: these were "Saved"
            self.assertEqual(launchenv.proxy_address(bad), "", bad)
        self.assertEqual(launchenv.proxy_address("p.example.org:65535"), "p.example.org:65535")
        self.assertEqual(launchenv.detect_proxy({"https_proxy": "http://p.example.org:3128"}), "p.example.org:3128")
        self.assertEqual(launchenv.detect_proxy({}), "")
        windows = cert(3).replace("\n", "\r\n")  # PowerShell's base64 breaks lines at 76 with CRLF
        self.assertEqual(launchenv.pem_blocks("noise\r\n" + windows), [cert(3)])
        self.assertEqual(launchenv.merge([cert(1), cert(2)], [cert(2), cert(3)]), [cert(1), cert(2), cert(3)])

    def test_the_windows_chain_is_read_from_powershell_output(self) -> None:
        body = base64.b64encode(bytes([4]) * 300).decode("ascii")
        out = "TRUST None\r\n-----BEGIN CERTIFICATE-----\r\n" + body + "\r\n-----END CERTIFICATE-----\r\n"

        class Done:
            stdout, stderr = out, ""
        seen = []
        blocks, trust = launchenv.chain_windows("h.example.org", "127.0.0.1:9000", run=lambda argv, **k: seen.append(argv) or Done())
        self.assertEqual((blocks, trust), ([cert(4)], "None"))
        script = seen[0][-1]
        self.assertIn("$h = 'h.example.org'; $port = 443; $p = '127.0.0.1:9000'", script, "the values are in the script itself: -Command passes it no $args")
        self.assertEqual(seen[0][-2], "-Command")

        class Empty:
            stdout, stderr = "TRUST \r\n", "Exception calling AuthenticateAsClient"
        with self.assertRaises(ValueError):  # no chain is a failure with its reason, not "the system trusts it"
            launchenv.chain_windows("h.example.org", "", run=lambda *a, **k: Empty())

        class Refused:
            stdout, stderr = "PROXY HTTP/1.1 403 Forbidden\r\n", ""
        with self.assertRaises(ValueError):
            launchenv.chain_windows("h.example.org", "127.0.0.1:9000", run=lambda *a, **k: Refused())


class ProxyForTheHost(LaunchEnvCase):
    """H5: the board's agent host gets the proxy Local knows when the board's own environment names none."""

    def test_a_proxy_in_the_environment_is_inherited_and_nothing_is_added(self) -> None:
        connections.write_env(self.root, {launchenv.PROXY_KEY: "10.0.0.1:8080"})
        found = launchenv.extra(self.root, {"PATH": "", "https_proxy": "http://proxy.example:3128"})
        self.assertFalse({"HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy"} & set(found))

    def test_the_proxy_the_bundle_was_made_with_goes_to_the_host(self) -> None:
        connections.write_env(self.root, {launchenv.PROXY_KEY: "10.0.0.1:8080"})
        found = launchenv.extra(self.root, {"PATH": ""})
        self.assertEqual((found["HTTPS_PROXY"], found["HTTP_PROXY"]), ("http://10.0.0.1:8080", "http://10.0.0.1:8080"))
        self.assertEqual(found["NO_PROXY"].split(","), ["localhost", "127.0.0.1", "::1"], "the board reaches its host on localhost; no system look with a given environment")
        if os.name != "nt":
            self.assertEqual((found["https_proxy"], found["no_proxy"]), (found["HTTPS_PROXY"], found["NO_PROXY"]))

    def test_the_company_recipe_proxy_when_none_was_kept(self) -> None:
        (self.root / launchenv.RECIPE).parent.mkdir(parents=True, exist_ok=True)
        (self.root / launchenv.RECIPE).write_text('{"ca_bundle": {"proxy": "proxy.corp.example:9000"}}', encoding="utf-8")
        self.assertEqual(launchenv.extra(self.root, {"PATH": ""})["HTTPS_PROXY"], "http://proxy.corp.example:9000")

    def test_a_no_proxy_of_the_environment_is_kept(self) -> None:
        connections.write_env(self.root, {launchenv.PROXY_KEY: "10.0.0.1:8080"})
        found = launchenv.extra(self.root, {"PATH": "", "NO_PROXY": "internal.example"})
        self.assertNotIn("NO_PROXY", found)
        self.assertIn("HTTPS_PROXY", found)

    def test_no_proxy_anywhere_adds_nothing(self) -> None:
        self.assertEqual(launchenv.extra(self.root, {"PATH": ""}), {})

    def test_the_system_setting_when_looked_at(self) -> None:
        with mock.patch.object(launchenv, "_system_proxies", return_value={"https": "http://sys.example:8080"}), mock.patch.object(launchenv, "system_bypass", return_value=["*.local", "localhost"]):
            found = launchenv.proxy_extra(self.root, {}, look=True)
        self.assertEqual(found["HTTPS_PROXY"], "http://sys.example:8080")
        self.assertEqual(found["NO_PROXY"].split(","), ["localhost", "127.0.0.1", "::1", "*.local"])

    def test_the_systems_answer_by_its_script_is_asked_on_windows_only(self) -> None:
        asked = []
        self.assertEqual(launchenv.script_proxy(platform="darwin", ask=lambda url: asked.append(url) or "p.example:1"), "")
        self.assertEqual(asked, [], "off Windows nothing is asked")
        self.assertEqual(launchenv.script_proxy(platform="win32", ask=lambda url: asked.append(url) or "127.0.0.1:9000;backup.example:8080"), "127.0.0.1:9000")
        self.assertEqual(asked, ["https://github.com/"])
        self.assertEqual(launchenv.script_proxy(platform="win32", ask=lambda url: ""), "", "direct, or no script")

        def broken(url: str) -> str:
            raise OSError("no such library")

        self.assertEqual(launchenv.script_proxy(platform="win32", ask=broken), "", "a call that fails is no proxy, never an error")

    def test_an_answer_that_never_comes_is_given_up(self) -> None:
        import threading

        gate = threading.Event()
        with mock.patch.object(launchenv, "LOOK_WAIT_S", 0.05):
            self.assertEqual(launchenv.script_proxy(platform="win32", ask=lambda url: gate.wait(5) and "late.example:1" or ""), "")
        gate.set()

    def test_the_first_proxy_of_a_system_answer(self) -> None:
        self.assertEqual(launchenv.first_proxy("http=a.example:80;https=b.example:443"), "b.example:443")
        self.assertEqual(launchenv.first_proxy("PROXY 10.0.0.1:8080; DIRECT"), "10.0.0.1:8080")
        self.assertEqual(launchenv.first_proxy("DIRECT"), "")
        self.assertEqual(launchenv.first_proxy(""), "")

    def test_the_proxy_of_the_persons_git_settings_is_read_from_the_file(self) -> None:
        one, two = self.root / "xdg-config", self.root / "gitconfig"
        self.assertEqual(launchenv.git_proxy([one, two]), "", "no file is no proxy")
        one.write_text("[user]\n\tname = A\n[http]\n\tproxy = http://old.example:3128\n", encoding="utf-8")
        self.assertEqual(launchenv.git_proxy([one, two]), "old.example:3128")
        two.write_text('[HTTP]\r\n\tsslBackend = schannel\r\n\tProxy = "http://127.0.0.1:9000"  # the local one\r\n[https]\r\n\tproxy = http://not-a-git-key.example:1\r\n', encoding="utf-8")
        self.assertEqual(launchenv.git_proxy([one, two]), "127.0.0.1:9000", "the later file wins; Windows line ends and a comment are read")
        two.write_text('[http "https://github.com"] proxy = http://gh.example:8080\n[http "https://other.example"]\n\tproxy = http://o.example:1\n[http]\n\tproxy = http://plain.example:2\n', encoding="utf-8")
        self.assertEqual(launchenv.git_proxy([one, two]), "gh.example:8080", "the one named for GitHub wins over the plain one")
        two.write_text("[http]\n\tproxy = socks5://127.0.0.1:1080\n", encoding="utf-8")
        one.unlink()
        self.assertEqual(launchenv.git_proxy([one, two]), "", "a SOCKS proxy is not given as an HTTP one")
        two.write_bytes(b"\xff\xfe[http]\x00 proxy")
        self.assertEqual(launchenv.git_proxy([one, two]), "", "a file that is not text is no proxy")
        self.assertEqual(launchenv.git_config_files({"GIT_CONFIG_GLOBAL": "/x/y"}, Path("/h")), [Path("/x/y")])
        self.assertEqual(launchenv.git_config_files({}, Path("/h")), [Path("/h/.config/git/config"), Path("/h/.gitconfig")])

    def test_the_slower_sources_are_asked_in_order_and_kept(self) -> None:
        calls = []
        with mock.patch.dict(launchenv._LOOKED, {"at": 0.0, "found": "", "by": ""}), \
                mock.patch.object(launchenv, "script_proxy", side_effect=lambda: calls.append("script") or ""), \
                mock.patch.object(launchenv, "git_proxy", side_effect=lambda: calls.append("git") or "g.example:9"):
            self.assertEqual(launchenv.looked_up(now=100.0), {"found": "g.example:9", "by": "git"})
            self.assertEqual(launchenv.looked_up(now=100.0 + launchenv.LOOK_KEEP_S - 1), {"found": "g.example:9", "by": "git"})
            self.assertEqual(calls, ["script", "git"], "kept: not asked again")
            launchenv.looked_up(now=100.0 + launchenv.LOOK_KEEP_S + 1)
            self.assertEqual(calls, ["script", "git"] * 2)
            launchenv.looked_up(now=100.0 + launchenv.LOOK_KEEP_S + 2, fresh=True)
            self.assertEqual(len(calls), 6, "`fresh` asks again")

    def test_the_launch_env_command_says_where_the_proxy_was_found(self) -> None:  # 1.9.23
        from modules.gate import commands

        with mock.patch.object(launchenv, "proxy_found", return_value=("127.0.0.1:9000", "script")):
            shown = commands._launch_state(self.root)
        self.assertEqual((shown["proxy"], shown["proxy_from"]), ("127.0.0.1:9000", "script"))

    def test_the_lookup_goes_environment_then_system_then_the_slower_sources(self) -> None:
        with mock.patch.object(launchenv.procenv, "environ", return_value={}), mock.patch.object(launchenv, "_system_proxies", return_value={}), \
                mock.patch.object(launchenv, "looked_up", return_value={"found": "127.0.0.1:9000", "by": "script"}) as slow:
            self.assertEqual(launchenv.detect_proxy(), "127.0.0.1:9000")
            self.assertEqual(launchenv.detect_proxy({}), "", "an environment that is passed looks at no system")
            self.assertEqual(slow.call_count, 1)
        with mock.patch.object(launchenv.procenv, "environ", return_value={}), mock.patch.object(launchenv, "_system_proxies", return_value={"https": "http://fixed.example:8080"}), \
                mock.patch.object(launchenv, "looked_up") as slow:
            self.assertEqual(launchenv.detect_proxy(), "fixed.example:8080")
            slow.assert_not_called()

    def test_a_bypass_list_that_cannot_be_read_is_empty(self) -> None:
        self.assertEqual(launchenv.system_bypass("plan9"), [])
