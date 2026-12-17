"""core/updatecheck.py: the check of the self-update, against a real local bare git repository."""

from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from typing import Iterable
from unittest import mock

from support import HarnessTestCase, IDENTITY, run_git

from core import updatecheck, updatestate


class UpdateCheckTest(HarnessTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.set_version("1.9.19")
        self.remote = self.make_remote(["1.9.18", "1.9.19"])

    def set_version(self, version: str) -> None:
        path = self.root / ".harness" / "registry.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["version"] = version
        path.write_text(json.dumps(data), encoding="utf-8")

    def make_remote(self, tags: Iterable[str]) -> Path:
        work = self.root / "work"
        work.mkdir()
        run_git(work, "init", "-q")
        (work / "a.txt").write_text("x\n", encoding="utf-8")
        run_git(work, "add", "-A")
        run_git(work, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "one")
        for tag in tags:
            run_git(work, "tag", tag)
        bare = self.root / "remote.git"
        subprocess.run(["git", "clone", "-q", "--bare", str(work), str(bare)], check=True, capture_output=True, env={**os.environ, **IDENTITY})
        return bare

    def tag(self, *tags: str) -> None:
        for tag in tags:
            run_git(self.remote, "tag", tag)

    def tag_once(self, tag: str) -> None:
        if not (self.remote / "refs" / "tags" / tag).exists():
            self.tag(tag)

    def configure(self, **update: object) -> None:
        body = {"update": {"enabled": True, "repo": str(self.remote), "zip": "x/{tag}.zip", "tag_prefix": "", **update}}  # "" : the plain numbers, whatever line this copy's policy names
        (self.root / ".harness" / "policies" / "task.override.json").write_text(json.dumps(body), encoding="utf-8")

    def test_newer_release(self) -> None:
        self.configure()
        self.tag("1.9.20")
        got = updatecheck.check(self.root)
        self.assertEqual((got["state"], got["have"], got["version"], got["why"]), ("new", "1.9.19", "1.9.20", ""))
        self.assertTrue(got["at"])

    def test_already_current(self) -> None:
        self.configure()
        got = updatecheck.check(self.root)
        self.assertEqual((got["state"], got["version"]), ("current", ""))

    def test_only_a_beta_is_newer(self) -> None:
        self.configure()
        self.tag("1.9.20-beta", "v2")
        self.assertEqual(updatecheck.check(self.root)["state"], "current")

    def test_installed_beta_counts_as_its_number(self) -> None:
        self.set_version("1.9.20-beta")
        self.configure()
        self.tag("1.9.20")
        self.assertEqual(updatecheck.check(self.root)["state"], "current")
        self.tag("1.9.21")
        self.assertEqual(updatecheck.check(self.root)["version"], "1.9.21")

    def test_tags_out_of_order(self) -> None:
        self.configure()
        self.tag("1.9.9", "1.9.10", "1.9.2")
        self.set_version("1.9.1")
        got = updatecheck.check(self.root)
        self.assertEqual(got["version"], "1.9.19")
        self.set_version("1.9.9")
        self.tag("1.9.30")
        self.assertEqual(updatecheck.check(self.root)["version"], "1.9.30")

    def test_timeout(self) -> None:
        self.configure()
        with mock.patch.object(updatecheck.procrun, "run", side_effect=subprocess.TimeoutExpired("git", 1)):
            got = updatecheck.check(self.root, timeout=1)
        self.assertEqual((got["state"], got["why"]), ("failed", "timeout"))

    def test_source_not_reachable(self) -> None:
        self.configure(repo=str(self.root / "nowhere.git"))
        got = updatecheck.check(self.root)
        self.assertEqual((got["state"], got["why"]), ("failed", "network"))

    def test_git_not_found(self) -> None:
        self.configure()
        empty = self.root / "empty"
        empty.mkdir()
        with mock.patch.object(updatecheck.procenv, "environ", return_value={"PATH": str(empty)}):
            got = updatecheck.check(self.root)
        self.assertEqual((got["state"], got["why"]), ("failed", "git"))

    def test_checkout_has_no_source(self) -> None:
        self.configure()
        (self.root / ".git").mkdir()
        with mock.patch.object(updatecheck.procrun, "run") as ran:
            got = updatecheck.check(self.root)
        self.assertEqual(got["state"], "off")
        ran.assert_not_called()
        self.assertIsNone(updatecheck.source(self.root))

    def test_git_file_counts_too(self) -> None:
        self.configure()
        (self.root / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        self.assertEqual(updatecheck.check(self.root)["state"], "off")

    def test_disabled(self) -> None:
        self.configure(enabled=False)
        with mock.patch.object(updatecheck.procrun, "run") as ran:
            got = updatecheck.check(self.root)
        self.assertEqual(got["state"], "off")
        ran.assert_not_called()

    def test_no_repo(self) -> None:
        self.configure(repo="")
        self.assertEqual(updatecheck.check(self.root)["state"], "off")

    def test_source_keys(self) -> None:
        self.configure()
        self.assertEqual(updatecheck.source(self.root), {"repo": str(self.remote), "zip": "x/{tag}.zip"})

    # --- a release line of its own (`tag_prefix`) ---

    def test_prefix_follows_only_its_own_tags(self) -> None:
        self.set_version("2.0.0")
        self.configure(tag_prefix="line-b-")
        self.tag("line-b-2.0.0", "line-b-2.0.1", "2.0.5", "3.0.0", "other-2.0.9", "line-b-2.0.2-beta", "line-b-v3", "xline-b-2.1.0")
        got = updatecheck.check(self.root)
        self.assertEqual((got["state"], got["have"], got["version"]), ("new", "2.0.0", "2.0.1"))  # the number, without the prefix
        self.assertEqual(updatecheck.source(self.root), {"repo": str(self.remote), "zip": "x/{tag}.zip", "prefix": "line-b-"})

    def test_prefix_with_nothing_newer(self) -> None:
        self.set_version("2.0.1")
        self.configure(tag_prefix="line-b-")
        self.tag("line-b-2.0.1", "9.9.9")
        self.assertEqual(updatecheck.check(self.root)["state"], "current")

    def test_plain_copy_is_never_offered_a_prefixed_tag(self) -> None:
        self.configure()
        self.tag("line-b-2.0.0", "line-b-2.0.1", "smars-beta-2.0.0")
        got = updatecheck.check(self.root)
        self.assertEqual((got["state"], got["version"]), ("current", ""))

    def test_prefix_of_a_wrong_form_is_no_source(self) -> None:
        for bad in ("-x", "a b", "a/", "1.", 7, ["a-"], "x" * 40, "é-"):
            self.configure(tag_prefix=bad)
            self.tag_once("9.9.9")
            with mock.patch.object(updatecheck.procrun, "run") as ran:
                got = updatecheck.check(self.root)
            self.assertEqual(got["state"], "off", bad)  # never a fall back to the plain numbers
            ran.assert_not_called()
            self.assertIsNone(updatecheck.source(self.root), bad)

    def test_prefix_null_is_the_plain_line(self) -> None:
        self.configure(tag_prefix=None)
        self.tag("1.9.20")
        self.assertEqual(updatecheck.check(self.root)["version"], "1.9.20")
        self.assertNotIn("prefix", updatecheck.source(self.root) or {})

    def test_newest_with_a_prefix(self) -> None:
        tags = ["p-1.0.0", "p-1.0.10", "p-1.0.9", "1.5.0", "p-1.1.0-rc", "q-9.0.0"]
        self.assertEqual(updatecheck.newest(tags, "1.0.0", "p-"), "1.0.10")
        self.assertEqual(updatecheck.newest(tags, "1.0.10", "p-"), "")
        self.assertEqual(updatecheck.newest(tags, "1.0.0"), "1.5.0")
        self.assertEqual(updatecheck.newest(["1.0.10"], "1.0.0"), "1.0.10")  # the board's second look at an offered number takes no prefix

    def test_the_shipped_policy_names_this_line(self) -> None:
        from core import config

        (self.root / ".harness" / "policies" / "task.override.json").unlink(missing_ok=True)
        self.assertEqual(config.load_policy(self.root, "task")["update"].get("tag_prefix"), "smars-beta-")

    def test_state_file_holds_the_result(self) -> None:
        self.configure()
        self.tag("1.9.20")
        got = updatecheck.check(self.root)
        self.assertEqual(updatestate.read(self.root)["check"], got)

    def test_never_raises(self) -> None:
        with mock.patch.object(updatecheck.registry, "harness_version", side_effect=RuntimeError("x")):
            got = updatecheck.check(self.root)
        self.assertEqual(got["state"], "failed")

    def test_start_returns_at_once_and_writes(self) -> None:
        self.configure()
        self.tag("1.9.20")
        seen = []
        real = updatecheck.check
        with mock.patch.object(updatecheck, "check", side_effect=lambda root, *a: seen.append(real(root))):
            updatecheck.start(self.root)
            for thread in __import__("threading").enumerate():
                if thread.name == "update-check":
                    thread.join(20)
        self.assertEqual(seen[0]["version"], "1.9.20")


class NewestTest(unittest.TestCase):
    def test_pure(self) -> None:
        self.assertEqual(updatecheck.newest(["1.9.9", "1.9.10", "1.9.20-beta", "v3", "2.0"], "1.9.1"), "1.9.10")
        self.assertEqual(updatecheck.newest(["1.9.19"], "1.9.19"), "")
        self.assertEqual(updatecheck.newest([], "1.9.19"), "")
        self.assertEqual(updatecheck.newest(["1.9.20"], "1.9.20-beta"), "")


if __name__ == "__main__":
    unittest.main()


class PersonsTimeLimitsTest(unittest.TestCase):
    """(the person, 2026-12-17) Every time limit is the person's call, never the agent's. These are the values they set for a slow work computer: a change needs their word first."""

    def test_the_values_the_person_set(self) -> None:
        from core import ghauth, toolpacks
        from modules.task import hookserve

        self.assertEqual(updatecheck.CHECK_SECONDS, 120.0)  # git ls-remote of the self-update check (was 8 s: it timed out at every board start)
        self.assertEqual(updatecheck.check.__defaults__, (120.0,))
        self.assertEqual(hookserve.PRESENT_TIMEOUT, 30.0)  # a Copilot extension's beat (was 5 s)
        self.assertEqual(toolpacks.CHECK_TIMEOUT, 120)  # a pack's check of one company file (was 15 s)
        self.assertEqual(ghauth.RUN_TIMEOUT, 120)  # one gh run (was 30 s)
