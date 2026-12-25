"""Self-update, the part that moves files (contract: `.harness/contracts/update/README.md`).

  prepare  gets the package of a release (a zip from an `https://` URL or a local path; else `git clone` of the tag), checks it and unpacks it into
           `.harness/runtime/update/stage-<version>/`. It changes nothing outside `.harness/runtime/update/`.
  install  copies that tree over the root. What it overwrites is backed up first; any failure puts everything back and raises `UpdateError("write")`.
           It never writes or removes `knowledge-base/`, `.harness/runtime/`, `.git`, `*.override.json`, `*.company.json`, nor a file the package
           (and the last installed package) does not name.

Neither writes the state file: the board does, from `progress` and from `UpdateError.why`. Standard library only.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
import ssl
import stat
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Set

Progress = Optional[Callable[[str, Optional[int]], None]]

UPDATE_DIR = Path(".harness") / "runtime" / "update"
INSTALLED = "installed.json"
REGISTRY = ".harness/registry.json"
VERSION_FORM = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.\-]{0,40}$")
NET_SECONDS = 30
GIT_SECONDS = 180
LOCK_WAITS = (0.2, 0.5, 1.0, 2.0)  # 1.9.46: seconds between tries of a file Windows holds for a moment (antivirus or the indexer reading a file just written)
CHUNK = 64 * 1024
TEMP_SUFFIX = ".updnew"


class UpdateError(Exception):
    """A failure of the update; `why` is one of the codes of the contract (network, timeout, git, badzip, version, write, mixed)."""

    def __init__(self, why: str, detail: str = "") -> None:
        super().__init__(f"{why}: {detail}" if detail else why)
        self.why = why
        self.detail = detail


def update_dir(root: Path) -> Path:
    return Path(root) / UPDATE_DIR


def _say(progress: Progress, stage: str, percent: Optional[int]) -> None:
    if progress is not None:
        try:
            progress(stage, percent)
        except Exception:
            pass  # the board's note must not stop an update


def _rmtree(path: Path) -> None:
    """Remove a folder, also one with read-only files (a clone's `.git` objects on Windows)."""
    def writable(function: Callable[..., Any], target: str, _info: Any) -> None:
        os.chmod(target, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        function(target)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path, onerror=writable)


# --- the way to the package -----------------------------------------------------------------------------------------------------------------------------------

def _is_url(place: str) -> bool:
    return place.lower().startswith(("https://", "http://"))


def _grown(seconds: float, root: Path) -> float:
    """A limit of this file, grown on a slow computer (`pace`, read late like the rest); as written when the factor cannot be told."""
    try:
        from . import pace

        return pace.scaled(seconds, root)
    except Exception:
        return seconds


def _opener(root: Path) -> urllib.request.OpenerDirector:
    """An opener with the proxy and the CA bundle of this computer (`launchenv`)."""
    proxies: Dict[str, str] = dict(urllib.request.getproxies())
    context = ssl.create_default_context()
    try:
        from . import launchenv

        for key, value in launchenv.extra(root).items():
            low = key.lower()
            if low in ("http_proxy", "https_proxy", "no_proxy") and value:
                proxies[low.replace("_proxy", "")] = value
        bundle = launchenv.bundle_path(root)
        if bundle is not None:
            context.load_verify_locations(cafile=str(bundle))
    except Exception:
        pass  # the defaults still work on a computer without a proxy
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies), urllib.request.HTTPSHandler(context=context))


def _download(root: Path, url: str, part: Path, progress: Progress) -> None:
    try:
        with _opener(root).open(url, timeout=_grown(NET_SECONDS, root)) as response, part.open("wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            last: Optional[int] = -1
            _say(progress, "download", 0 if total else None)
            while True:
                chunk = response.read(CHUNK)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                percent = min(100, done * 100 // total) if total else None
                if percent != last:
                    last = percent
                    _say(progress, "download", percent)
            if total and done < total:
                raise UpdateError("network", "the download stopped")
    except UpdateError:
        raise
    except (socket.timeout, TimeoutError):
        raise UpdateError("timeout", url) from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, (socket.timeout, TimeoutError)):
            raise UpdateError("timeout", url) from None
        raise UpdateError("network", str(error.reason)) from None
    except (OSError, ValueError, ssl.SSLError, http.client.HTTPException) as error:
        raise UpdateError("network", type(error).__name__) from None


def _fetch(root: Path, place: str, part: Path, progress: Progress) -> None:
    """The package at `place` into the file `part`: downloaded, or copied from a local path."""
    part.parent.mkdir(parents=True, exist_ok=True)
    try:
        if _is_url(place):
            _download(root, place, part, progress)
        else:
            _say(progress, "download", None)
            source = Path(place)
            if not source.is_file():
                raise UpdateError("network", "no such file")
            shutil.copyfile(source, part)
            _say(progress, "download", 100)
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    except OSError as error:
        part.unlink(missing_ok=True)
        raise UpdateError("network", type(error).__name__) from None


# --- the check of a package -----------------------------------------------------------------------------------------------------------------------------------

def _clean_name(name: str) -> List[str]:
    """The parts of an entry's path; UpdateError("badzip") for an absolute path or one that leaves the folder."""
    flat = name.replace("\\", "/")
    if flat.startswith("/") or re.match(r"^[A-Za-z]:", flat) or "\x00" in flat:
        raise UpdateError("badzip", "absolute path")
    parts = [part for part in flat.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise UpdateError("badzip", "path leaves the folder")
    return parts


def _read_version(text: bytes) -> str:
    try:
        version = json.loads(text.decode("utf-8")).get("version")
    except (ValueError, AttributeError, UnicodeDecodeError):
        raise UpdateError("badzip", "registry.json cannot be read") from None
    if not isinstance(version, str) or not version:
        raise UpdateError("badzip", "registry.json has no version")
    return version


def _check_zip(archive: zipfile.ZipFile, version: str) -> str:
    """The top folder of a sound package whose registry version is `version`; UpdateError otherwise."""
    top = ""
    for info in archive.infolist():
        parts = _clean_name(info.filename)
        if not parts:
            continue
        if (info.external_attr >> 16) & 0o170000 == stat.S_IFLNK:
            raise UpdateError("badzip", "a link inside the package")
        if not top:
            top = parts[0]
        elif parts[0] != top:
            raise UpdateError("badzip", "more than one top folder")
        if len(parts) == 1 and not info.is_dir():
            raise UpdateError("badzip", "a file outside the top folder")
    if not top:
        raise UpdateError("badzip", "empty package")
    try:
        found = archive.read(f"{top}/{REGISTRY}")
    except KeyError:
        raise UpdateError("badzip", "no registry.json") from None
    if _read_version(found) != version:
        raise UpdateError("version", "the package is not this release")
    return top


def _unpack(archive: zipfile.ZipFile, top: str, stage: Path) -> None:
    for info in archive.infolist():
        parts = _clean_name(info.filename)
        if len(parts) < 2 and not (parts and info.is_dir()):
            continue
        target = stage.joinpath(*parts[1:])
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as source, target.open("wb") as out:
            shutil.copyfileobj(source, out)
        mode = (info.external_attr >> 16) & 0o777
        if mode & 0o111:
            target.chmod(target.stat().st_mode | (mode & 0o111))


def _stage_from_zip(zip_path: Path, version: str, stage: Path) -> None:
    try:
        with zipfile.ZipFile(zip_path) as archive:
            top = _check_zip(archive, version)
            _rmtree(stage)
            stage.mkdir(parents=True)
            _unpack(archive, top, stage)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, NotImplementedError, RuntimeError) as error:
        _rmtree(stage)
        raise UpdateError("badzip", type(error).__name__) from None
    except UpdateError:
        _rmtree(stage)
        raise
    except OSError as error:
        _rmtree(stage)
        raise UpdateError("write", type(error).__name__) from None


def _stage_from_git(root: Path, repo: str, version: str, stage: Path, tag: str = "") -> None:
    folder = update_dir(root) / f"clone-{os.getpid()}"
    _rmtree(folder)
    from . import procenv

    environment = dict(procenv.environ())
    try:
        from . import launchenv

        environment.update(launchenv.extra(root))
    except Exception:
        pass
    environment["GIT_TERMINAL_PROMPT"] = "0"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        done = subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", tag or version, "--", repo, str(folder)], capture_output=True, env=environment,
                              timeout=_grown(GIT_SECONDS, root), creationflags=flags, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        _rmtree(folder)
        raise UpdateError("timeout", "git") from None
    except (OSError, subprocess.SubprocessError):
        _rmtree(folder)
        raise UpdateError("git", "git cannot run") from None
    if done.returncode != 0:
        _rmtree(folder)
        raise UpdateError("git", "git clone failed")
    try:
        _rmtree(folder / ".git")
        for current, dirs, names in os.walk(folder):  # the zip way refuses links; so does this one
            if any((Path(current) / name).is_symlink() for name in dirs + names):
                raise UpdateError("badzip", "a link inside the package")
        registry = folder / REGISTRY
        if not registry.is_file():
            raise UpdateError("badzip", "no registry.json")
        if _read_version(registry.read_bytes()) != version:
            raise UpdateError("version", "the package is not this release")
        _rmtree(stage)
        os.replace(folder, stage)
    except UpdateError:
        _rmtree(folder)
        raise
    except OSError as error:
        _rmtree(folder)
        raise UpdateError("write", type(error).__name__) from None


def _tag(source: Dict[str, str], version: str) -> str:
    prefix = source.get("prefix")
    return (prefix if isinstance(prefix, str) else "") + version


def prepare(root: Path, version: str, source: Dict[str, str], progress: Progress = None) -> Path:
    """Get, check and unpack the package of release `version`; the folder that holds the new tree. UpdateError on any failure."""
    root = Path(root)
    tag = _tag(source, str(version))  # the release's tag: its number, after the prefix of this copy's line when the source names one
    if not VERSION_FORM.match(str(version)) or not VERSION_FORM.match(tag):
        raise UpdateError("version", "not a release")
    place = str(source.get("zip", "")).replace("{tag}", tag)
    folder = update_dir(root)
    stage = folder / f"stage-{version}"
    part = folder / f"{version}.zip.part"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if not place:
            raise UpdateError("network", "no source")
        try:
            _fetch(root, place, part, progress)
        except UpdateError as first:
            repo = str(source.get("repo", ""))
            if first.why not in ("network", "timeout") or not repo or not _is_url(place):
                raise
            try:
                _stage_from_git(root, repo, version, stage, tag)
            except UpdateError:
                raise first from None
            return stage
        _say(progress, "check", None)
        _stage_from_zip(part, version, stage)
        _seed_installed(root, source, folder)
        return stage
    except OSError as error:
        raise UpdateError("write", type(error).__name__) from None
    finally:
        try:
            part.unlink()
        except OSError:
            pass


def _seed_installed(root: Path, source: Dict[str, str], folder: Path) -> None:
    """A copy that was unzipped by hand has no list of what its release held, so its first upgrade could not remove the files the new release dropped. The list is read
    from the package of the release this copy is on (one more download, only that once). Best effort: on any failure there is no list and nothing is removed."""
    if (folder / INSTALLED).is_file():
        return
    old = _old_version(root)
    part = folder / "old.zip.part"
    try:
        if not VERSION_FORM.match(old):
            return
        _fetch(root, str(source.get("zip", "")).replace("{tag}", _tag(source, old)), part, None)
        with zipfile.ZipFile(part) as archive:
            top = _check_zip(archive, old)
            files = sorted("/".join(_clean_name(info.filename)[1:]) for info in archive.infolist() if not info.is_dir() and _clean_name(info.filename)[:1] == [top] and len(_clean_name(info.filename)) > 1)
        temp = folder / (INSTALLED + TEMP_SUFFIX)
        temp.write_bytes(json.dumps({"version": old, "files": files}, indent=2).encode("utf-8"))
        os.replace(temp, folder / INSTALLED)
    except Exception:
        pass
    finally:
        try:
            part.unlink()
        except OSError:
            pass


# --- the install ----------------------------------------------------------------------------------------------------------------------------------------------

def protected(rel: str) -> bool:
    """A relative posix path the update never writes or removes."""
    parts = PurePosixPath(rel).parts
    if not parts:
        return True
    if parts[0] == "knowledge-base" or ".git" in parts:
        return True
    if len(parts) >= 2 and parts[0] == ".harness" and parts[1] == "runtime":
        return True
    return parts[-1].endswith((".override.json", ".company.json"))


def _tree(base: Path) -> List[str]:
    """The files under `base` as relative posix paths (links are not followed, and are not listed as folders)."""
    found: List[str] = []
    for current, dirs, names in os.walk(base):
        dirs[:] = [name for name in dirs if name != ".git"]
        for name in names:
            found.append((Path(current) / name).relative_to(base).as_posix())
    return sorted(found)


def _patient(step: Callable[[], Any]) -> Any:
    """Run a step on a file again after a short wait while it fails with PermissionError: on Windows a file is often held for a moment by antivirus or the
    indexer right after it was written (1.9.46: an upgrade failed on a work computer, and a minute later nothing held any file). Other errors are raised at once."""
    for wait in LOCK_WAITS:
        try:
            return step()
        except PermissionError:
            time.sleep(wait)
    return step()


def _same_file(source: Path, target: Path) -> bool:
    """The target already is the source: same bytes and the same mode (1.9.46: a file the release did not change is not written again)."""
    try:
        if not target.is_file() or target.is_symlink() or source.stat().st_size != target.stat().st_size:
            return False
        if stat.S_IMODE(source.stat().st_mode) != stat.S_IMODE(target.stat().st_mode):
            return False
        return source.read_bytes() == target.read_bytes()
    except OSError:
        return False


def _copy_file(source: Path, target: Path) -> None:
    """Copy through a temp name beside the target, keeping the mode; the target is replaced in one step, tried again while a held file lets go."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + TEMP_SUFFIX)
    try:
        _patient(lambda: shutil.copyfile(source, temp))
        shutil.copymode(source, temp)
        _patient(lambda: os.replace(temp, target))
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def _old_version(root: Path) -> str:
    try:
        from . import registry

        return registry.harness_version(root)
    except Exception:
        try:
            return _read_version((root / REGISTRY).read_bytes())
        except (OSError, UpdateError):
            return "unknown"


def _read_installed(folder: Path) -> Optional[List[str]]:
    try:
        data = json.loads((folder / INSTALLED).read_text(encoding="utf-8"))
        files = data.get("files")
        if not isinstance(files, list):
            return None
        clean: List[str] = []
        for item in files:  # the list decides what is removed: a path that is absolute or leaves the folder is not taken (the file sits where an agent can write)
            if not isinstance(item, str):
                continue
            try:
                parts = _clean_name(item)
            except UpdateError:
                continue
            if parts:
                clean.append("/".join(parts))
        return clean
    except (OSError, ValueError, AttributeError):
        return None


def install(root: Path, stage: Path) -> None:
    """Copy the tree of `stage` over `root`. On any failure everything is put back and UpdateError("write") is raised; UpdateError("mixed") when not every
    old file could be put back. The registry (the version) is written last: a process killed in the middle leaves a copy that still says the old version, so the
    upgrade is offered again and a second run completes it."""
    root, stage = Path(root), Path(stage)
    try:
        new_version = _read_version((stage / REGISTRY).read_bytes())
    except OSError:
        raise UpdateError("badzip", "no registry.json") from None
    folder = update_dir(root)
    old_version = _old_version(root)
    package = [rel for rel in _tree(stage) if not protected(rel)]
    package = [rel for rel in package if rel != REGISTRY] + [rel for rel in package if rel == REGISTRY]
    wanted: Set[str] = set(package)
    changed = [rel for rel in package if not _same_file(stage / rel, root / rel)]  # 1.9.46: only what the release changes is written (9 of 1,173 files in one release): fewer files a lock can stop
    last = _read_installed(folder)
    gone = [rel for rel in (last or []) if rel not in wanted and not protected(rel) and (root / rel).is_file()]
    backup = folder / f"backup-{old_version}"
    saved: List[str] = []  # relative paths that were copied into the backup
    touched: Set[str] = set()  # relative paths this run replaced or removed: only these are put back
    created: List[Path] = []  # files that did not exist
    made_dirs: List[Path] = []  # folders that did not exist
    previous = (folder / INSTALLED).read_bytes() if (folder / INSTALLED).is_file() else None
    doing = ""  # the file at hand, named in the error
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _rmtree(backup)
        backup.mkdir(parents=True)  # there even when the release changes no file: it names the version this install came from

        def keep(rel: str) -> None:
            target = root / rel
            if target.is_file() or target.is_symlink():
                copy = backup / rel
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(target, copy)
                shutil.copymode(target, copy)
                saved.append(rel)

        for rel in changed:
            doing = rel
            keep(rel)
        for rel in gone:
            doing = rel
            keep(rel)
        for rel in changed:
            doing = rel
            target = root / rel
            missing = [parent for parent in reversed(target.parents) if root in parent.parents and not parent.exists()]
            existed = target.exists() or target.is_symlink()
            made_dirs.extend(missing)
            _copy_file(stage / rel, target)
            touched.add(rel)
            if not existed:
                created.append(target)
        for rel in gone:
            doing = rel
            _patient((root / rel).unlink)
            touched.add(rel)
        doing = INSTALLED
        record = json.dumps({"version": new_version, "files": sorted(package)}, indent=2).encode("utf-8")
        temp = folder / (INSTALLED + TEMP_SUFFIX)
        temp.write_bytes(record)
        os.replace(temp, folder / INSTALLED)
    except Exception as error:
        whole = _roll_back(root, backup, [rel for rel in saved if rel in touched], created, made_dirs, folder, previous)
        raise UpdateError("write" if whole else "mixed", f"{type(error).__name__}: {doing or 'backup'}") from None  # 1.9.46: which file, so the next failure names it
    for rel in gone:  # a folder the removed files leave empty goes too (a skill that moved leaves `.github/skills/<name>/`, which `skill check` would call a skill with no file)
        for parent in (root / rel).parents:
            if parent == root or root not in parent.parents:
                break
            try:
                parent.rmdir()  # only an empty folder goes
            except OSError:
                break
    for other in folder.glob("backup-*"):  # only the newest backup is kept
        if other != backup:
            try:
                _rmtree(other)
            except OSError:
                pass


def _roll_back(root: Path, backup: Path, saved: List[str], created: List[Path], made_dirs: List[Path], folder: Path, previous: Optional[bytes]) -> bool:
    """Put the old files back, delete the new ones; every step on its own, so that one that fails does not stop the others. False when a file could not be put
    back or a new one could not be taken away: the copy then holds old and new files together."""
    whole = True
    for rel in saved:
        try:
            _copy_file(backup / rel, root / rel)
        except Exception:
            if not _same_file(backup / rel, root / rel):  # 1.9.46: a file that already is the old one was put back, whatever the copy said
                whole = False
    for path in created:
        try:
            _patient(path.unlink)
        except FileNotFoundError:
            pass
        except OSError:
            whole = False
    for path in sorted(set(made_dirs), key=lambda item: len(item.parts), reverse=True):
        try:
            path.rmdir()
        except OSError:
            pass
    try:
        if previous is None:
            (folder / INSTALLED).unlink()
        else:
            (folder / INSTALLED).write_bytes(previous)
    except OSError:
        pass
    try:
        (folder / (INSTALLED + TEMP_SUFFIX)).unlink()
    except OSError:
        pass
    return whole
