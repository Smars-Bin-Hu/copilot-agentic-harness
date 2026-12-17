"""1.9.x: the board asks every few seconds whether its agent host runs with older Local settings than now (`VsLink.host_stale`). The answer needs the tool folders, the CA bundle, the proxy, the tool packs and the
identities, which is some hundreds of file checks, and it is the same until one of those files moves. This keeps the mark that work gives, with a signature of the files it reads (size and change time, one
look each): it is worked out again when a signature moved, when one cannot be read, and in any case after `MAX_AGE` seconds (what no file shows: the system's proxy, a folder that was made, a pack's own file edited in place).

Only the board's own loop uses this. A hook, the gate and the commands never come here: `core.targets` and `core.launchenv` read the files as they are, every time.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple

from core import launchenv, targets, treewatch
from core.paths import policies_dir, runtime_dir

MAX_AGE = 60.0  # seconds a mark is kept when no signature moved
POLICY_FILES = ("target", "connections")  # each with its company and override layer
Signature = Tuple[Any, ...]


ABSENT = (-1, -1)  # a file that is not there: most settings files are not (no override), and its coming into being moves the signature


def stamp(path: Path) -> Tuple[int, int]:
    """(change time in ns, size) of a file or a folder; `ABSENT` when it is not there. Any other failure to look raises: a signature that cannot be read keeps nothing."""
    try:
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return ABSENT
    return info.st_mtime_ns, info.st_size


class Memo:
    """The mark of the host's settings, kept with the signature of its inputs. `get(compute)` gives the kept mark while the signature holds, else the result of `compute()`."""

    def __init__(self, root: Path, clock: Callable[[], float] = time.monotonic, max_age: float = MAX_AGE) -> None:
        self.root = Path(root)
        self.clock = clock
        self.max_age = max_age
        self.mark: Any = None
        self.signed: Optional[Signature] = None
        self.at = 0.0
        self.kb_signed: Optional[Signature] = None  # the policy files the list of knowledge bases comes from
        self.kb_found: List[Path] = []
        self.env_signed: Optional[Tuple[int, int]] = None  # the .env the CA bundle's path comes from
        self.bundle_path: Optional[Path] = None
        self.rest_in = 0  # 1.9.2 (P3): the generation of `treewatch.rest_gen` the mark was worked out or confirmed in

    def _policy_paths(self) -> List[Path]:
        folder = policies_dir(self.root)
        return [folder / f"{name}{suffix}" for name in POLICY_FILES for suffix in (".json", ".company.json", ".override.json")] + [self.root / launchenv.RECIPE]

    def _knowledge_bases(self) -> List[Path]:
        """The folders of the knowledge bases, worked out again only when a file of the target policy moved (one that cannot be looked at raises: the caller keeps nothing)."""
        key = tuple(stamp(path) for path in self._policy_paths()[:3])
        if key != self.kb_signed:
            self.kb_found = [Path(folder) for _name, folder in targets._knowledge_bases(self.root)]
            self.kb_signed = key
        return list(self.kb_found)

    def _bundle(self, env_stamp: Tuple[int, int]) -> Optional[Path]:
        if env_stamp != self.env_signed:
            try:
                kept = launchenv.settings(self.root)["bundle"]  # the path as set, there or not: a file that comes into being later moves the signature
                self.bundle_path = ((self.root / kept) if not Path(kept).is_absolute() else Path(kept)) if kept else None
            except Exception:  # noqa: BLE001 - a helper: no bundle path is no stamp; the age limit still holds
                self.bundle_path = None
                return None  # not remembered: the next look reads the settings again
            self.env_signed = env_stamp
        return self.bundle_path

    def signature(self) -> Optional[Signature]:
        """What the mark stands on. None when it cannot be told (an error): then the mark is not kept."""
        try:
            env = stamp(self.root / ".harness" / ".env")
            paths = self._policy_paths()
            paths += [runtime_dir(self.root) / "toolpacks.json", runtime_dir(self.root) / "drives.json", runtime_dir(self.root) / "state" / "identities.json", self.root / ".harness" / "toolpacks"]
            for folder in self._knowledge_bases():
                paths += [folder / "company" / "tools" / "packs.json", folder / "company" / "tools" / "packs"]
            bundle = self._bundle(env)
            if bundle is not None:
                paths.append(bundle)
            return (env,) + tuple((str(path), stamp(path)) for path in paths)
        except Exception:  # noqa: BLE001 - what cannot be signed is worked out again
            return None

    def get(self, compute: Callable[[], Any]) -> Any:
        """The kept mark, or `compute()` when the signature moved or cannot be read, nothing is kept yet, or `max_age` has passed.
        1.9.2 (P3): in the board's process the host's settings are among the files that rest (`treewatch`): the mark of the last generation stands, with no look at its input files (some 190 a minute), until the start, 4 hours
        have passed or the harness itself changed a setting (a Settings save, a connection saved, a pack installed, `doctor --accept`)."""
        gen = treewatch.rest_gen()
        if gen is not None and self.mark is not None and self.rest_in == gen:
            return self.mark
        signed = self.signature()  # before the work: a file that changes while it runs shows at the next look
        now = self.clock()
        if signed is not None and self.mark is not None and signed == self.signed and now - self.at < self.max_age:
            self.rest_in = gen if gen is not None and treewatch.rest_gen() == gen else 0
            return self.mark
        mark = compute()
        self.mark, self.signed, self.at = mark, signed, now
        self.rest_in = gen if gen is not None and treewatch.rest_gen() == gen else 0
        return mark

    def forget(self) -> None:
        self.mark = None
