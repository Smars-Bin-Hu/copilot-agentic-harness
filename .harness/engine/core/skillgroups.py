"""Which of three groups a skill belongs to, by its name alone (1.7.32). The Company tab and the skill list of the board both use this rule.

  harness-*, generic-*      come with the harness
  <prefix>-<pack>-<name>    the SOP of a tool pack, as the company named it (the pack is an active tool pack)
  <pack>-<name>             the same, with no company prefix
  <prefix>-<name>           the company's own SOP

Since 2.0 a skill is read where it is kept, so the owner says the group (`of_entry`, for an entry of `core.skillcatalog`); the name rule below stays for a name with no entry.

`active_packs` is the one place that reads which tool packs are active. Everything of the board that shows packs goes through it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Tuple

HARNESS_WORDS = ("harness", "generic")


def active_packs(root: Path) -> Dict[str, Dict[str, Any]]:
    """`{name: {folder, manifest, source, active}}` of the tool packs the agent can use now: the ones that are on (1.7.30: the factory packs `use` names,
    the company's own, the folders added on this computer)."""
    from . import toolpacks  # it reads the policies, which read this module's rule

    return toolpacks.active(root)


def group(name: str, prefix: str, packs: Any) -> Tuple[str, str]:
    """`(group, pack)`: group is `harness`, `pack` or `company`; pack is the pack's name, or ''."""
    first = name.split("-")[0]
    if first in HARNESS_WORDS:
        return "harness", ""
    rest = name[len(prefix) + 1:] if prefix and name.startswith(prefix + "-") else name
    for pack in sorted(packs, key=len, reverse=True):
        if rest.startswith(pack + "-"):
            return "pack", pack
    return "company", ""


def of_entry(entry: Dict[str, Any]) -> Tuple[str, str]:
    """`(group, pack)` of an entry of `core.skillcatalog`, by the place the skill is kept: the harness's two folders are `harness`, a tool pack's folder is `pack`, the rest (a company folder, a domain) is `company`."""
    if entry.get("owner") == "harness":
        return "harness", ""
    if entry.get("owner") == "pack":
        return "pack", str(entry.get("owner_name") or "")
    return "company", ""
