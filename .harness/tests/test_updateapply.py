"""Self-update, the file part (`core/updateapply.py`): packages are `git archive` zips of a real small repository with two tags; the root starts as the first tag."""

from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple
from unittest import mock

import support  # noqa: F401  (puts the engine on sys.path)

from core import updateapply
from core.updateapply import UpdateError

NAME = "harness"


def git(cwd: Path, *arguments: str) -> None:
    environment = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *arguments], cwd=str(cwd), check=True,
                   capture_output=True, env=environment)


def put(base: Path, rel: str, text: str, executable: bool = False) -> None:
    path = base / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if executable:
        path.chmod(0o755)


def snapshot(base: Path) -> Dict[str, Tuple[bytes, int]]:
    found = {}
    for current, _dirs, names in os.walk(base):
        for name in names:
            path = Path(current) / name
            found[path.relative_to(base).as_posix()] = (path.read_bytes(), path.stat().st_mode & 0o777)
    return found


class Repo:
    """A real git repository with tags `1.0.0` and `1.1.0`, built once."""

    base: Path
    zips: Dict[str, Path]

    @classmethod
    def build(cls, base: Path) -> "Repo":
        self = cls()
        self.base = base
        repo = base / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        put(repo, ".harness/registry.json", json.dumps({"version": "1.0.0"}))
        put(repo, ".harness/engine/core/a.py", "A = 1\n")
        put(repo, ".harness/engine/core/old.py", "OLD = 1\n")
        put(repo, ".harness/bin/harness", "#!/bin/sh\necho one\n", executable=True)
        put(repo, "Start Harness.cmd", "@echo one\r\n")
        put(repo, "docs/Überblick 日本.md", "one\n")
        put(repo, ".harness/policies/task.json", '{"v": 1}\n')
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "one")
        git(repo, "tag", "1.0.0")
        put(repo, ".harness/registry.json", json.dumps({"version": "1.1.0"}))
        put(repo, ".harness/engine/core/a.py", "A = 2\n")
        put(repo, ".harness/engine/core/new.py", "NEW = 1\n")
        put(repo, ".harness/bin/harness", "#!/bin/sh\necho two\n", executable=True)
        put(repo, "Start Harness.cmd", "@echo two\r\n")
        put(repo, ".harness/policies/task.json", '{"v": 2}\n')
        put(repo, "knowledge-base/x.md", "package kb\n")
        put(repo, ".harness/runtime/y", "package runtime\n")
        put(repo, ".harness/policies/task.override.json", '{"pkg": true}\n')
        put(repo, ".harness/policies/gate.company.json", '{"pkg": true}\n')
        git(repo, "rm", "-q", "--cached", ".harness/engine/core/old.py")
        (repo / ".harness/engine/core/old.py").unlink()
        git(repo, "add", "-A", "-f")
        git(repo, "commit", "-q", "-m", "two")
        git(repo, "tag", "1.1.0")
        git(repo, "tag", "line-b-1.0.0", "1.0.0")  # the same two releases on a line of its own (`tag_prefix`)
        git(repo, "tag", "line-b-1.1.0", "1.1.0")
        self.repo = repo
        self.zips = {}
        for tag in ("1.0.0", "1.1.0", "line-b-1.0.0", "line-b-1.1.0"):
            target = base / f"{NAME}-{tag}.zip"
            git(repo, "archive", "--format=zip", f"--prefix={NAME}-{tag}/", "-o", str(target), tag)
            self.zips[tag] = target
        return self


class ApplyCase(unittest.TestCase):
    repo: Repo
    shared: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.shared = Path(tempfile.mkdtemp(prefix="harness-update-repo-"))
        cls.repo = Repo.build(cls.shared)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.shared, ignore_errors=True)

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="harness-update-test-"))
        self.addCleanup(shutil.rmtree, self.work, True)
        self.root = self.work / "my copy ü"
        self.root.mkdir()
        with zipfile.ZipFile(self.repo.zips["1.0.0"]) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                rel = info.filename.split("/", 1)[1]
                target = self.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(info))
                target.chmod((info.external_attr >> 16) & 0o777 or 0o644)
        put(self.root, "knowledge-base/x.md", "my kb\n")
        put(self.root, ".harness/runtime/y", "my runtime\n")
        put(self.root, ".harness/runtime/tasks/t1/note.md", "a task\n")
        put(self.root, ".harness/policies/task.override.json", '{"mine": true}\n')
        put(self.root, ".harness/policies/gate.company.json", '{"mine": true}\n')
        put(self.root, "my own notes.txt", "mine\n")

    def source(self, tag: str) -> Dict[str, str]:
        return {"zip": str(self.repo.zips[tag].parent / (NAME + "-{tag}.zip")), "repo": ""}

    def version(self) -> str:
        return json.loads((self.root / ".harness/registry.json").read_text(encoding="utf-8"))["version"]

    def upgrade(self, tag: str) -> None:
        updateapply.install(self.root, updateapply.prepare(self.root, tag, self.source(tag)))

    def make_zip(self, name: str, entries: List[Tuple[str, str]]) -> Path:
        path = self.work / name
        with zipfile.ZipFile(path, "w") as archive:
            for entry, text in entries:
                archive.writestr(entry, text)
        return path

    def test_normal_upgrade(self) -> None:
        seen: List[Tuple[str, object]] = []
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"), lambda step, percent: seen.append((step, percent)))
        self.assertEqual(stage, self.root / ".harness/runtime/update/stage-1.1.0")
        self.assertEqual([step for step, _ in seen if step in ("download", "check")][0], "download")
        self.assertEqual(seen[-1][0], "check")
        self.assertLess(max(i for i, (s, _) in enumerate(seen) if s == "download"), min(i for i, (s, _) in enumerate(seen) if s == "check"))
        self.assertFalse((self.root / ".harness/runtime/update/1.1.0.zip.part").exists())
        updateapply.install(self.root, stage)
        self.assertEqual(self.version(), "1.1.0")
        self.assertEqual((self.root / ".harness/engine/core/a.py").read_text(encoding="utf-8"), "A = 2\n")
        self.assertEqual((self.root / ".harness/engine/core/new.py").read_text(encoding="utf-8"), "NEW = 1\n")
        self.assertEqual((self.root / "Start Harness.cmd").read_bytes().strip(), b"@echo two")
        self.assertTrue(os.access(self.root / ".harness/bin/harness", os.X_OK) or os.name == "nt")
        self.assertEqual((self.root / ".harness/bin/harness").read_text(encoding="utf-8"), "#!/bin/sh\necho two\n")
        self.assertFalse((self.root / ".harness/engine/core/old.py").exists())  # the first upgrade read the list of the old release from its package
        self.assertTrue((self.root / "my own notes.txt").exists())
        backup = self.root / ".harness/runtime/update/backup-1.0.0"
        self.assertEqual((backup / ".harness/engine/core/a.py").read_text(encoding="utf-8"), "A = 1\n")
        self.assertFalse((backup / ".harness/engine/core/new.py").exists())
        installed = json.loads((self.root / ".harness/runtime/update/installed.json").read_text(encoding="utf-8"))
        self.assertEqual(installed["version"], "1.1.0")
        self.assertIn("Start Harness.cmd", installed["files"])
        self.assertNotIn(".harness/engine/core/old.py", installed["files"])

    def test_first_upgrade_without_the_old_package_removes_nothing(self) -> None:
        only = self.work / "only"
        only.mkdir()
        shutil.copyfile(self.repo.zips["1.1.0"], only / (NAME + "-1.1.0.zip"))
        source = {"zip": str(only / (NAME + "-{tag}.zip")), "repo": ""}
        updateapply.install(self.root, updateapply.prepare(self.root, "1.1.0", source))
        self.assertEqual(self.version(), "1.1.0")
        self.assertTrue((self.root / ".harness/engine/core/old.py").exists())
        self.assertFalse((self.root / ".harness/runtime/update/old.zip.part").exists())

    def test_the_version_is_written_last(self) -> None:
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        order: List[str] = []
        real = updateapply._copy_file

        def watch(source: Path, target: Path) -> None:
            if stage in source.parents:
                order.append(target.relative_to(self.root).as_posix())
            real(source, target)

        with mock.patch.object(updateapply, "_copy_file", watch):
            updateapply.install(self.root, stage)
        self.assertEqual(order[-1], ".harness/registry.json")
        self.assertGreater(len(order), 3)

    def test_a_list_with_paths_that_leave_the_folder_removes_nothing_outside(self) -> None:
        outside = self.work / "outside.txt"
        outside.write_text("not the harness\n", encoding="utf-8")
        folder = self.root / ".harness/runtime/update"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "installed.json").write_text(json.dumps({"version": "1.0.0", "files": ["../outside.txt", str(outside), "C:/x.txt", ".harness/engine/core/old.py", 7]}), encoding="utf-8")
        self.assertEqual(updateapply._read_installed(folder), [".harness/engine/core/old.py"])
        self.upgrade("1.1.0")
        self.assertTrue(outside.exists())
        self.assertFalse((self.root / ".harness/engine/core/old.py").exists())

    def test_a_put_back_that_fails_is_said(self) -> None:
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        real = updateapply._copy_file
        calls = {"n": 0}

        def flaky(source: Path, target: Path) -> None:
            calls["n"] += 1
            if calls["n"] >= 4:  # the fourth new file fails, and so does every old file on its way back
                raise OSError("held by a program")
            real(source, target)

        with mock.patch.object(updateapply, "_copy_file", flaky):
            with self.assertRaises(UpdateError) as caught:
                updateapply.install(self.root, stage)
        self.assertEqual(caught.exception.why, "mixed")
        self.assertEqual(self.version(), "1.0.0")  # the version is the last file: a mixed copy still says the old one

    def test_executable_bit_kept_in_stage(self) -> None:
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        if os.name != "nt":
            self.assertTrue(os.stat(stage / ".harness/bin/harness").st_mode & stat.S_IXUSR)
            self.assertFalse(os.stat(stage / ".harness/engine/core/a.py").st_mode & stat.S_IXUSR)

    def test_second_upgrade_removes_what_the_last_package_had(self) -> None:
        # the first package is installed over itself (it records its files), then the second one drops old.py
        self.upgrade("1.0.0")
        self.assertTrue((self.root / ".harness/engine/core/old.py").exists())
        self.upgrade("1.1.0")
        self.assertFalse((self.root / ".harness/engine/core/old.py").exists())
        self.assertTrue((self.root / ".harness/runtime/update/backup-1.0.0/.harness/engine/core/old.py").exists())
        self.assertEqual((self.root / "my own notes.txt").read_text(encoding="utf-8"), "mine\n")

    def test_only_the_newest_backup_is_kept(self) -> None:
        self.upgrade("1.0.0")
        self.upgrade("1.1.0")
        folders = sorted(path.name for path in (self.root / ".harness/runtime/update").glob("backup-*"))
        self.assertEqual(folders, ["backup-1.0.0"])  # one folder: the one the last install made (the old version was still 1.0.0 then)
        stale = self.root / ".harness/runtime/update/backup-0.9.0"
        stale.mkdir()
        self.upgrade("1.1.0")  # the root is now 1.1.0: this backup is named for it, and the older ones go
        self.assertEqual(sorted(path.name for path in (self.root / ".harness/runtime/update").glob("backup-*")), ["backup-1.1.0"])

    def test_protected_and_foreign_files_untouched(self) -> None:
        before = snapshot(self.root)
        self.upgrade("1.1.0")
        after = snapshot(self.root)
        for rel in ("knowledge-base/x.md", ".harness/runtime/y", ".harness/runtime/tasks/t1/note.md", ".harness/policies/task.override.json",
                    ".harness/policies/gate.company.json", "my own notes.txt"):
            self.assertEqual(after[rel], before[rel], rel)
        stage_files = updateapply._tree(self.root / ".harness/runtime/update/stage-1.1.0")
        self.assertIn("knowledge-base/x.md", stage_files)  # the package did carry them
        installed = json.loads((self.root / ".harness/runtime/update/installed.json").read_text(encoding="utf-8"))["files"]
        for rel in installed:
            self.assertFalse(updateapply.protected(rel), rel)

    def test_broken_zip(self) -> None:
        broken = self.work / "harness-1.1.0.zip"
        broken.write_bytes(b"this is not a zip")
        before = snapshot(self.root)
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.1.0", {"zip": str(self.work / "harness-{tag}.zip")})
        self.assertEqual(caught.exception.why, "badzip")
        self.assertEqual(snapshot(self.root), before)

    def test_two_top_folders(self) -> None:
        path = self.make_zip("harness-1.1.0.zip", [("a/.harness/registry.json", '{"version": "1.1.0"}'), ("b/x.txt", "x")])
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.1.0", {"zip": str(path.parent / "harness-{tag}.zip")})
        self.assertEqual(caught.exception.why, "badzip")

    def test_path_that_leaves_the_folder(self) -> None:
        path = self.make_zip("harness-1.1.0.zip", [("top/.harness/registry.json", '{"version": "1.1.0"}'), ("top/../../evil.txt", "x")])
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.1.0", {"zip": str(path.parent / "harness-{tag}.zip")})
        self.assertEqual(caught.exception.why, "badzip")
        self.assertFalse((self.work / "evil.txt").exists())
        path = self.make_zip("harness-1.2.0.zip", [("/abs/.harness/registry.json", '{"version": "1.2.0"}')])
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.2.0", {"zip": str(path.parent / "harness-{tag}.zip")})
        self.assertEqual(caught.exception.why, "badzip")

    def test_symlink_entry(self) -> None:
        path = self.work / "harness-1.1.0.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("top/.harness/registry.json", '{"version": "1.1.0"}')
            link = zipfile.ZipInfo("top/link")
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, "/etc/passwd")
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.1.0", {"zip": str(self.work / "harness-{tag}.zip")})
        self.assertEqual(caught.exception.why, "badzip")

    def test_no_registry(self) -> None:
        path = self.make_zip("harness-1.1.0.zip", [("top/readme.txt", "x")])
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.1.0", {"zip": str(path.parent / "harness-{tag}.zip")})
        self.assertEqual(caught.exception.why, "badzip")

    def test_version_is_not_the_tag(self) -> None:
        shutil.copyfile(self.repo.zips["1.1.0"], self.work / "harness-1.2.0.zip")
        before = snapshot(self.root)
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.2.0", {"zip": str(self.work / "harness-{tag}.zip")})
        self.assertEqual(caught.exception.why, "version")
        self.assertEqual(snapshot(self.root), before)

    def test_missing_source(self) -> None:
        before = snapshot(self.root)
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.1.0", {"zip": str(self.work / "nowhere-{tag}.zip")})
        self.assertEqual(caught.exception.why, "network")
        self.assertEqual(snapshot(self.root), before)

    def test_failure_in_the_middle_puts_everything_back(self) -> None:
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        before = snapshot(self.root)
        real = updateapply._copy_file
        calls = {"n": 0}

        def flaky(source: Path, target: Path) -> None:
            calls["n"] += 1
            if calls["n"] == 4:
                raise OSError("held by a program")
            real(source, target)

        with mock.patch.object(updateapply, "_copy_file", flaky):
            with self.assertRaises(UpdateError) as caught:
                updateapply.install(self.root, stage)
        self.assertGreaterEqual(calls["n"], 4)
        self.assertEqual(caught.exception.why, "write")
        after = snapshot(self.root)
        after = {rel: value for rel, value in after.items() if not rel.startswith(".harness/runtime/update/")}
        self.assertEqual(after, {rel: value for rel, value in before.items() if not rel.startswith(".harness/runtime/update/")})
        self.assertFalse((self.root / ".harness/engine/core/new.py").exists())
        self.assertEqual(json.loads((self.root / ".harness/runtime/update/installed.json").read_text(encoding="utf-8"))["version"], "1.0.0")  # the list of the old release, read at the first upgrade
        self.assertEqual(self.version(), "1.0.0")

    def test_failure_keeps_the_old_installed_list_and_removed_files(self) -> None:
        self.upgrade("1.0.0")
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        listed = (self.root / ".harness/runtime/update/installed.json").read_bytes()
        before = {rel: value for rel, value in snapshot(self.root).items() if not rel.startswith(".harness/runtime/update/")}
        with mock.patch.object(updateapply.os, "replace", side_effect=OSError("no room")):
            with self.assertRaises(UpdateError) as caught:
                updateapply.install(self.root, stage)
        self.assertEqual(caught.exception.why, "write")
        self.assertEqual((self.root / ".harness/runtime/update/installed.json").read_bytes(), listed)
        after = {rel: value for rel, value in snapshot(self.root).items() if not rel.startswith(".harness/runtime/update/")}
        self.assertEqual(after, before)

    def test_failure_after_a_removal_restores_the_removed_file(self) -> None:
        self.upgrade("1.0.0")
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        before = {rel: value for rel, value in snapshot(self.root).items() if not rel.startswith(".harness/runtime/update/")}
        real = os.replace

        def late(source: object, target: object) -> None:
            if str(target).endswith("installed.json"):
                raise OSError("no room")
            real(source, target)  # type: ignore[arg-type]

        with mock.patch.object(updateapply.os, "replace", late):
            with self.assertRaises(UpdateError):
                updateapply.install(self.root, stage)
        self.assertTrue((self.root / ".harness/engine/core/old.py").exists())
        after = {rel: value for rel, value in snapshot(self.root).items() if not rel.startswith(".harness/runtime/update/")}
        self.assertEqual(after, before)

    def test_unreadable_stage(self) -> None:
        empty = self.work / "empty-stage"
        empty.mkdir()
        before = snapshot(self.root)
        with self.assertRaises(UpdateError) as caught:
            updateapply.install(self.root, empty)
        self.assertEqual(caught.exception.why, "badzip")
        self.assertEqual(snapshot(self.root), before)

    def test_http_source(self) -> None:
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

        handler = functools.partial(Quiet, directory=str(self.repo.zips["1.1.0"].parent))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        seen: List[Tuple[str, object]] = []
        url = f"http://127.0.0.1:{server.server_address[1]}/{NAME}-{{tag}}.zip"
        with mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            stage = updateapply.prepare(self.root, "1.1.0", {"zip": url, "repo": ""}, lambda step, percent: seen.append((step, percent)))
            updateapply.install(self.root, stage)
            self.assertEqual(self.version(), "1.1.0")
            self.assertEqual(seen[0][0], "download")
            self.assertEqual(seen[-1][0], "check")
            self.assertIn(("download", 100), seen)
            with self.assertRaises(UpdateError) as caught:
                updateapply.prepare(self.root, "1.9.9", {"zip": url, "repo": ""})
            self.assertEqual(caught.exception.why, "network")

    # --- a release line of its own (`prefix` in the source) ---

    def lined(self, folder: Path) -> Dict[str, str]:
        folder.mkdir(exist_ok=True)
        for tag in ("line-b-1.0.0", "line-b-1.1.0"):  # only the packages of the line: a plain `{tag}` finds nothing here
            shutil.copyfile(self.repo.zips[tag], folder / f"{NAME}-{tag}.zip")
        return {"zip": str(folder / (NAME + "-{tag}.zip")), "repo": "", "prefix": "line-b-"}

    def test_prefixed_line_upgrade(self) -> None:
        source = self.lined(self.work / "packages")
        stage = updateapply.prepare(self.root, "1.1.0", source)
        self.assertEqual(stage, self.root / ".harness/runtime/update/stage-1.1.0")  # the number names the folder, not the tag
        updateapply.install(self.root, stage)
        self.assertEqual(self.version(), "1.1.0")
        self.assertFalse((self.root / ".harness/engine/core/old.py").exists())  # the old release's list was read from `line-b-1.0.0`
        self.assertEqual(json.loads((self.root / ".harness/runtime/update/installed.json").read_text(encoding="utf-8"))["version"], "1.1.0")

    def test_prefixed_line_never_reads_a_plain_package(self) -> None:
        folder = self.work / "plain only"
        folder.mkdir()
        shutil.copyfile(self.repo.zips["1.1.0"], folder / f"{NAME}-1.1.0.zip")
        before = snapshot(self.root)
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.1.0", {"zip": str(folder / (NAME + "-{tag}.zip")), "repo": "", "prefix": "line-b-"})
        self.assertEqual(caught.exception.why, "network")
        self.assertEqual(snapshot(self.root), before)

    def test_prefixed_package_of_another_number(self) -> None:
        folder = self.work / "wrong"
        folder.mkdir()
        shutil.copyfile(self.repo.zips["line-b-1.1.0"], folder / f"{NAME}-line-b-1.2.0.zip")
        with self.assertRaises(UpdateError) as caught:
            updateapply.prepare(self.root, "1.2.0", {"zip": str(folder / (NAME + "-{tag}.zip")), "repo": "", "prefix": "line-b-"})
        self.assertEqual(caught.exception.why, "version")

    def test_prefix_that_makes_no_tag(self) -> None:
        for bad in ("a b-", "../", "x" * 60):
            with self.assertRaises(UpdateError) as caught:
                updateapply.prepare(self.root, "1.1.0", {"zip": str(self.work / "p-{tag}.zip"), "repo": "", "prefix": bad})
            self.assertEqual(caught.exception.why, "version", bad)

    def test_git_fallback_asks_for_the_prefixed_tag(self) -> None:
        url = "http://127.0.0.1:1/missing-{tag}.zip"
        real = subprocess.run
        asked: List[List[str]] = []

        def run(command, *args, **kwargs):  # type: ignore[no-untyped-def]
            asked.append(list(command))
            return real(command, *args, **kwargs)

        with mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}), mock.patch.object(updateapply.subprocess, "run", side_effect=run):
            stage = updateapply.prepare(self.root, "1.1.0", {"zip": url, "repo": str(self.repo.repo), "prefix": "line-b-"})
        clone = [command for command in asked if "clone" in command][0]
        self.assertEqual(clone[clone.index("--branch") + 1], "line-b-1.1.0")
        self.assertEqual(json.loads((stage / ".harness/registry.json").read_text(encoding="utf-8"))["version"], "1.1.0")

    def test_git_fallback_when_the_download_fails(self) -> None:
        url = "http://127.0.0.1:1/missing-{tag}.zip"
        with mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            stage = updateapply.prepare(self.root, "1.1.0", {"zip": url, "repo": str(self.repo.repo)})
        self.assertFalse((stage / ".git").exists())
        self.assertEqual(json.loads((stage / ".harness/registry.json").read_text(encoding="utf-8"))["version"], "1.1.0")
        updateapply.install(self.root, stage)
        self.assertEqual(self.version(), "1.1.0")
        with mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            with self.assertRaises(UpdateError) as caught:  # the clone fails too: the first error is raised
                updateapply.prepare(self.root, "9.9.9", {"zip": url, "repo": str(self.repo.repo)})
        self.assertEqual(caught.exception.why, "network")
        self.assertEqual([p.name for p in (self.root / ".harness/runtime/update").glob("clone-*")], [])


    # 1.9.46: an upgrade failed on a work computer with "mixed", and a minute later no file was held and every file was the old one again.
    @mock.patch.object(updateapply, "LOCK_WAITS", (0, 0, 0))  # 1.9.46: a held file is tried again; no waiting in tests
    def test_a_file_the_release_did_not_change_is_not_written(self) -> None:
        self.upgrade("1.0.0")
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        written: List[str] = []
        real = updateapply._copy_file

        def watch(source: Path, target: Path) -> None:
            written.append(target.relative_to(self.root).as_posix())
            real(source, target)

        with mock.patch.object(updateapply, "_copy_file", watch):
            updateapply.install(self.root, stage)
        self.assertEqual(self.version(), "1.1.0")
        same = [rel for rel in updateapply._tree(stage) if not updateapply.protected(rel) and rel not in written]
        self.assertTrue(same, "the test release keeps some files as they were")
        backup = self.root / ".harness/runtime/update/backup-1.0.0"
        for rel in same:
            self.assertFalse((backup / rel).exists(), rel)  # nothing to keep for a file that is not written
        for rel in written:
            self.assertEqual((self.root / rel).read_bytes(), (stage / rel).read_bytes())
        installed = json.loads((self.root / ".harness/runtime/update/installed.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(installed["files"]), sorted(rel for rel in updateapply._tree(stage) if not updateapply.protected(rel)))  # the list is still the whole package

    @mock.patch.object(updateapply, "LOCK_WAITS", (0, 0, 0))  # 1.9.46: a held file is tried again; no waiting in tests
    def test_a_file_held_for_a_moment_is_tried_again(self) -> None:
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        real = os.replace
        held = {"n": 0}

        def replace(source, target) -> None:
            if str(target).endswith("a.py") and held["n"] < 2:
                held["n"] += 1
                raise PermissionError(13, "The process cannot access the file because it is being used by another process")
            real(source, target)

        with mock.patch.object(updateapply.os, "replace", replace):
            updateapply.install(self.root, stage)
        self.assertEqual(held["n"], 2)
        self.assertEqual(self.version(), "1.1.0")
        self.assertEqual((self.root / ".harness/engine/core/a.py").read_text(encoding="utf-8"), "A = 2\n")

    @mock.patch.object(updateapply, "LOCK_WAITS", (0, 0, 0))  # 1.9.46: a held file is tried again; no waiting in tests
    def test_a_file_held_for_good_is_named_and_everything_goes_back(self) -> None:
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        before = (self.root / ".harness/engine/core/a.py").read_bytes()
        real = os.replace

        def replace(source, target) -> None:
            if str(target).endswith("a.py") and str(source).endswith(updateapply.TEMP_SUFFIX) and stage.as_posix() not in Path(source).as_posix():
                raise PermissionError(13, "held")
            real(source, target)

        with mock.patch.object(updateapply.os, "replace", replace):
            with self.assertRaises(UpdateError) as caught:
                updateapply.install(self.root, stage)
        self.assertEqual(caught.exception.why, "write")
        self.assertEqual(caught.exception.detail, "PermissionError: .harness/engine/core/a.py")
        self.assertEqual((self.root / ".harness/engine/core/a.py").read_bytes(), before)
        self.assertEqual(self.version(), "1.0.0")

    @mock.patch.object(updateapply, "LOCK_WAITS", (0, 0, 0))  # 1.9.46: a held file is tried again; no waiting in tests
    def test_a_put_back_that_fails_on_a_file_already_old_is_no_mixed(self) -> None:
        stage = updateapply.prepare(self.root, "1.1.0", self.source("1.1.0"))
        real = updateapply._copy_file
        calls = {"n": 0}

        def flaky(source: Path, target: Path) -> None:
            if stage in source.parents:
                calls["n"] += 1
                if calls["n"] == 3:
                    raise PermissionError(13, "held")
                real(source, target)
                return
            real(source, target)  # the put-back lands, and then reports a failure (a lock on the temp file left beside it)
            raise PermissionError(13, "held after the copy")

        with mock.patch.object(updateapply, "_copy_file", flaky):
            with self.assertRaises(UpdateError) as caught:
                updateapply.install(self.root, stage)
        self.assertEqual(caught.exception.why, "write")  # every file is the old one: not "mixed"
        self.assertTrue(caught.exception.detail.startswith("PermissionError: "))
        self.assertEqual(self.version(), "1.0.0")


if __name__ == "__main__":
    unittest.main()
