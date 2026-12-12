"""The message table (M11-11): what the engine says to people and agents, by name.

Code names a message; the text lives in `messages.<language>.json` next to this file, one file per language with the
same names. The language is `user.json`'s `language` (`en` or `zh`); `HARNESS_LANGUAGE` in the environment wins over
it. A message that names a button, a tab or a window of the board writes `{@name}` for it: it is replaced, when the table is read, by the text of that message in the same language, so
the words always match what is on the screen (1.7.38). A name that is missing in one language is taken from the other; a name that is in neither, or a table that cannot
be read, gives the name itself back: a wrong text must not stop a command or a hook.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
import string
from typing import Any, Dict, Iterable, List, Optional, Pattern, Tuple

from . import procenv

LANGUAGES = ("en", "zh")
DEFAULT_LANGUAGE = "en"
ENVIRONMENT = "HARNESS_LANGUAGE"
POLICY_NAME = "user"
_TABLES: Dict[str, Dict[str, str]] = {}
_LANGUAGE: Optional[str] = None


def table_path(language: str = DEFAULT_LANGUAGE) -> Path:
    return Path(__file__).resolve().parent / f"messages.{language}.json"


_LINK = re.compile(r"\{@([A-Za-z0-9_.-]+)\}")


def _linked(words: Dict[str, str]) -> Dict[str, str]:
    """`{@name}` in a message becomes the message `name` of the same table (one that is not there stays as written: a test finds it). Twice, so that a name may itself hold one."""
    for _round in range(2):
        words = {key: _LINK.sub(lambda found: words.get(found.group(1), found.group(0)), value) if "{@" in value else value for key, value in words.items()}
    return words


def table(language: str = DEFAULT_LANGUAGE) -> Dict[str, str]:
    found = _TABLES.get(language)  # one look, and the answer is the one that was looked at: `fresh_table` may drop the kept table from a page's thread between a check and a second look (hook concurrency)
    if found is None:
        try:
            with table_path(language).open(encoding="utf-8-sig") as handle:
                data = json.load(handle)
            found = _linked({key: value for key, value in data.items() if isinstance(value, str)} if isinstance(data, dict) else {})
        except (OSError, ValueError):
            found = {}
        _TABLES[language] = found
    return found


_STAMPS: Dict[str, float] = {}


def fresh_table(language: str = DEFAULT_LANGUAGE) -> Dict[str, str]:
    """`table`, read again when its file changed since (1.8.23): a board that runs while the folder is updated sends the new pages with their new texts, not the
    names of texts its old table does not have. One `stat` per call; only the pages ask (a command or a hook reads the table once)."""
    try:
        stamp = table_path(language).stat().st_mtime
    except OSError:
        return table(language)
    if _STAMPS.get(language) != stamp:
        _TABLES.pop(language, None)
        _STAMPS[language] = stamp
    return table(language)


def configured(root: Optional[Path] = None) -> Any:
    """What `user.json` (with its override) says, as written. None when it cannot be read: that is doctor's to report."""
    from . import config, paths  # here, not at the top: every module imports this one

    return config.policy_or_empty(root or paths.repo_root(), POLICY_NAME).get("language")


def language(root: Optional[Path] = None) -> str:
    """The language of this process. Read once: one command or one hook call speaks one language. Under a `procenv` override (a hook judged inside the board) the environment is another process's, so the answer is
    worked out each time and never kept: the board's own language must not become the hook's, nor the hook's the board's."""
    global _LANGUAGE
    if procenv.active():
        wanted = (procenv.getenv(ENVIRONMENT) or "").strip().lower() or configured(root)
        return wanted if wanted in LANGUAGES else DEFAULT_LANGUAGE
    if _LANGUAGE is None or root is not None:
        wanted = (procenv.getenv(ENVIRONMENT) or "").strip().lower() or configured(root)
        found = wanted if wanted in LANGUAGES else DEFAULT_LANGUAGE
        if root is not None:
            return found
        _LANGUAGE = found
    return _LANGUAGE


def reset() -> None:
    """Forget the language that was read (tests change it between calls)."""
    global _LANGUAGE
    _LANGUAGE = None


def text(key: str, /, **values: Any) -> str:
    """The message `key` with `{placeholders}` filled in. Never raises."""
    spoken = language()
    template = table(spoken).get(key)
    if template is None:
        template = next((table(other)[key] for other in LANGUAGES if other != spoken and key in table(other)), None)
    if template is None:
        return key
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template


def pick(value: Any) -> str:
    """A text a policy file gives: one string, or one per language (`{"en": "...", "zh": "..."}`)."""
    if not isinstance(value, dict):
        return str(value)
    spoken = language()
    return str(value.get(spoken) or value.get(DEFAULT_LANGUAGE) or next(iter(value.values()), ""))


_SAID: Dict[str, List[Tuple["Pattern[str]", str]]] = {}


def _said(language: str, prefix: str) -> List[Tuple["Pattern[str]", str]]:
    """Each message of `language` whose name starts with `prefix`, as a pattern that matches its text with any values in it (built once)."""
    cached = _SAID.get(language + prefix)
    if cached is None:
        cached: List[Any] = []
        for key, template in table(language).items():
            if not key.startswith(prefix):
                continue
            try:
                parts, seen, said = [], [], ""
                for literal, name, spec, conversion in string.Formatter().parse(template):
                    parts.append(re.escape(literal))
                    said += literal.strip()
                    if name is None:
                        continue
                    if spec or conversion or not name.isidentifier():
                        raise ValueError(key)
                    parts.append(f"(?P={name})" if name in seen else f"(?P<{name}>.+?)")
                    seen.append(name)
                if len(said) >= 3:  # `"{text}"` would match any text in quotes
                    cached.append((re.compile("".join(parts), re.DOTALL), key, len(said)))
            except (ValueError, re.error):
                continue
        cached = [(regex, key) for regex, key, _size in sorted(cached, key=lambda item: -item[2])]  # the message with the most words of its own first: `{what}: {why}` only when no whole message matches
        _SAID[language + prefix] = cached
    return cached


def respoken(text: str, texts: Iterable[Any] = (), prefix: str = "gate.", depth: int = 0) -> str:
    """A reason kept from a process that spoke another language (the hold reason on a card: the hook that wrote it spoke zh, the board speaks en), said in this one: when it is a whole message whose name
    starts with `prefix` (its values said again too), or one of `texts` (a text a policy file gives per language: `{"en": ..., "zh": ...}`). Anything else is given back as written. Never raises."""
    spoken = language()
    plain = str(text or "").strip()
    try:
        if not plain or plain in table(spoken).values():
            return text
        for value in texts:
            if isinstance(value, dict) and value.get(spoken) and any(value.get(other) == plain for other in LANGUAGES if other != spoken):
                return str(value[spoken])
        for other in LANGUAGES:
            if other == spoken:
                continue
            for regex, key in _said(other, prefix):
                found = regex.fullmatch(plain)
                template = table(spoken).get(key) if found else None
                if template:
                    values = {name: (respoken(value, texts, prefix, depth + 1) if depth < 2 else value) for name, value in found.groupdict().items()}
                    return template.format(**values)
    except Exception:  # noqa: BLE001 - a text is said as written rather than not at all
        return text
    return text


def gap() -> str:
    """What stands between two sentences in one text for the agent (1.7.38, C12 RC-5): a space in English, nothing in Chinese, where the full stop already ends one."""
    return text("list.gap")


def joined(items: Any) -> str:
    """A list of names in one line, with the comma of the language."""
    return text("list.comma").join(str(item) for item in items)
