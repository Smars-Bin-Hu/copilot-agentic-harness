"""The model lists of the shipped agent files keep the rules of `policies/agents.json`: a fallback stays inside one series, except for the agents under
`any_series`, and the roles of a `different_series` group do not share one. `harness doctor` checked this on every computer until the doctor-split work;
the files ship with the harness, so the repository's tests check them once, here. The same goes for the lines between the `---` marks of every shipped agent,
skill and instruction file: Copilot reads them as YAML and drops an agent whose lines are not YAML, without a word (`mapper`, 2026-10-13 to 2026-11-26)."""

from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from support import REPO


def models(path: Path) -> Optional[List[str]]:
    """The `model` line of an .agent.md front matter: a list of names, or None when there is none."""
    front = re.match(r"^---\s*\n(.*?)\n---", path.read_text(encoding="utf-8"), re.DOTALL)
    for line in (front.group(1).splitlines() if front else []):
        if line.startswith("model:"):
            value = line.split(":", 1)[1].strip()
            if not value:
                return None
            try:
                parsed = ast.literal_eval(value)
            except (ValueError, SyntaxError):
                return [value.strip("'\"")]
            return parsed if isinstance(parsed, list) else [str(parsed)]
    return None


def series_of(name: str, series: Dict[str, List[str]]) -> str:
    return next((label for label, words in series.items() if any(word.lower() in name.lower() for word in words)), "")


FRONT_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"\\]|\\.)*\"")  # one value in quotes, from its first mark to its last
FRONT_COLON = re.compile(r":(?:[ \t]|$)")  # where YAML ends a key
FRONT_HASH = re.compile(r"[ \t]#")  # where YAML starts a comment
FRONT_TEXT = re.compile(r"[|>][0-9+-]{0,2}(?:[ \t]+#.*)?$")  # `>` or `|`: the deeper lines under it are text, taken as written
FRONT_SAID = {"colon": "doctor.agents.front.colon", "hash": "doctor.agents.front.hash"}


def plain_fault(text: str) -> str:
    """What YAML makes of a text with no quotes round it: "colon" (a key starts in it), "hash" (a comment starts in it), or "" (the text)."""
    return "colon" if FRONT_COLON.search(text) else "hash" if FRONT_HASH.search(text) else ""


def front_faults(text: str) -> List[Tuple[int, str]]:
    """(line of the file, "colon" or "hash") for each line between the `---` marks that YAML reads another way than it is written.

    Copilot reads those lines as YAML. In a value with no quotes round it, a colon followed by a space starts a second key: the lines are not YAML any more, and Copilot drops the whole agent and says nothing (`mapper` was in no chat from 2026-10-13 to 2026-11-26). A space followed by `#` starts a comment: the rest of the line is not read.
    Not a YAML reader. It knows these two traps, and which lines are text: a value in quotes (also one that runs over lines) and the lines under `>` or `|`.
    """
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return []
    found: List[Tuple[int, str]] = []
    quote = ""  # the mark of a value in quotes that has not ended yet
    under: Optional[Tuple[int, bool]] = None  # (the indent of a value that goes on in the deeper lines under it, whether those lines are text as written)
    for number, raw in enumerate(lines[1:], 2):
        if raw.rstrip() == "---":
            break
        line = raw.strip()
        if quote:
            if quote in (line.replace("''", "") if quote == "'" else re.sub(r"\\.", "", line)):
                quote = ""
            continue
        if not line or line.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if under and indent > under[0]:
            if not under[1] and plain_fault(line):  # a value with no quotes that goes on: a key cannot start in it
                found.append((number, plain_fault(line)))
            continue
        under = None
        column = indent
        while line.startswith("- "):  # an item of a list: `- label: text`
            column += len(line) - len(line[2:].lstrip())
            line = line[2:].lstrip()
        key = None if line[0] in "'\"[{" else FRONT_COLON.search(line)
        if key:
            indent = column  # a value with a key goes on in the lines deeper than the key; an item with none, in those deeper than its dash
        rest = line[key.start() + 1:] if key else " " + line  # with the space before it: a value that starts with `#` is a comment too
        value = rest.strip()
        if not value or value == "-":
            continue  # the value is the lines under it
        if FRONT_TEXT.match(value):
            under = (indent, True)
        elif value[0] in "'\"":
            if not FRONT_QUOTED.match(value):
                quote = value[0]
        elif value[0] in "[{":
            if FRONT_HASH.search(FRONT_QUOTED.sub("", value)):  # a list on one line: a colon is part of its grammar, a `#` outside the quotes of its items still cuts it
                found.append((number, "hash"))
        else:
            under = (indent, False)
            if plain_fault(rest):
                found.append((number, plain_fault(rest)))
    return found


class AgentSeriesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = json.loads((REPO / ".harness" / "policies" / "agents.json").read_text(encoding="utf-8"))
        self.files = sorted((REPO / ".github" / "agents").glob("*.agent.md"))

    def chosen(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for path in self.files:
            agent, names = path.name[: -len(".agent.md")], models(path)
            if not names:
                continue
            labels = {series_of(name, self.policy["series"]) for name in names}
            with self.subTest(agent=agent):
                self.assertNotIn("", labels, f"{agent}: a model of no series in agents.json: {names}")
                if agent not in self.policy.get("any_series", []):
                    self.assertEqual(len(labels), 1, f"{agent} falls back across series: {sorted(labels)}")
                    out[agent] = next(iter(labels))
        return out

    def test_every_fallback_stays_in_one_series(self) -> None:
        self.assertTrue(self.files)
        self.chosen()

    def test_the_agents_agree_on_the_newest_model_of_a_series_and_name_it_first(self) -> None:
        """2026-12-22: Sonnet 5.6 came out and the files named 5.5 only. The mapper gets no model from the hook (a worker and a reviewer do), so it stayed on the old one. A new version goes into every file, before the older ones."""
        newest: Dict[str, Dict[str, List[int]]] = {}
        for path in self.files:
            agent, seen = path.name[: -len(".agent.md")], {}  # type: str, Dict[str, List[List[int]]]
            for name in models(path) or []:
                version = re.search(r"\d+(?:\.\d+)*", name)
                if version:
                    seen.setdefault(series_of(name, self.policy["series"]), []).append([int(part) for part in version.group(0).split(".")])
            for label, versions in seen.items():
                self.assertEqual(versions, sorted(versions, reverse=True), f"{agent}: an older {label} before a newer one")
                newest.setdefault(label, {})[agent] = versions[0]
        self.assertTrue({"sonnet", "opus"} <= set(newest))
        for label, found in newest.items():
            self.assertEqual(len({tuple(version) for version in found.values()}), 1, f"{label}: the agents name different newest versions: {found}")

    def test_the_roles_of_a_group_do_not_share_a_series(self) -> None:
        chosen = self.chosen()
        for group in self.policy.get("different_series", []):
            present = [chosen[name] for name in group if name in chosen]
            self.assertEqual(len(present), len(set(present)), f"{group} share a series")

    def test_the_rules_catch_a_mixed_list(self) -> None:
        series = self.policy["series"]
        self.assertEqual({series_of(name, series) for name in ["Claude Sonnet 5.5", "Claude Haiku 5.5"]}, {"sonnet", "haiku"})
        self.assertEqual(series_of("GPT-9", series), "")


class AgentFrontMatterTests(unittest.TestCase):
    """An agent file Copilot would drop, or a line it would lose the end of. Each row is what a YAML parser does with it (PyYAML 6.0.1, compared 2026-11-26)."""

    def faults(self, lines: str) -> list:
        return front_faults(f"---\nname: x\n{lines}\n---\nThe body: any text #here\n")

    def test_copilot_can_read_every_agent_file(self) -> None:
        """The description of `mapper` had a colon followed by a space from 2026-10-13: no chat had the mapper among its agent types (measured 2026-11-26), and the model test above passed all that time, because it reads the file as text."""
        files = sorted((REPO / ".github" / "agents").glob("*.agent.md"))
        self.assertIn("mapper.agent.md", [path.name for path in files])
        for path in files:
            self.assertEqual(front_faults(path.read_text(encoding="utf-8")), [], path.name)

    def test_the_other_shipped_files_with_front_matter_have_neither(self) -> None:
        """Skills and instruction files open with the same kind of lines. What Copilot does with a broken one was not measured; a line cut at a `#` is wrong for any reader."""
        files = [*REPO.glob(".github/skills/*/SKILL.md"), *REPO.glob(".github/instructions/*.instructions.md"), *REPO.glob(".harness/skills/*/SKILL.md"), *REPO.glob(".harness/toolpacks/*/skills/*/SKILL.md")]
        self.assertGreater(len(files), 30)  # a floor that the scan finds the files (39 in 1.9.44, after the skills of one task kind moved to .harness/skills)
        self.assertEqual([(path.relative_to(REPO).as_posix(), found) for path in files for found in front_faults(path.read_text(encoding="utf-8"))], [])

    def test_a_colon_and_a_space_in_a_value_with_no_quotes_is_not_yaml(self) -> None:
        for lines, line in (
            ("description: calls several in parallel: each reads a part", 3),  # the line the mapper had
            ("description: it ends with a colon:", 3),
            ("description: the user's part: the agent's part", 3),  # a quote mark inside a value with no quotes is plain text
            ("description: the first line\n  goes on: here", 4),  # a value that goes on in the next line: no key can start in it
            ("handoffs:\n  - label: Go: now\n    agent: y", 4),
            ("tools:\n  - read\n      and: more", 5),
        ):
            self.assertEqual(self.faults(lines), [(line, "colon")], lines)

    def test_a_space_and_a_hash_in_a_value_with_no_quotes_cut_the_line(self) -> None:
        for lines, line in (
            ("description: reads ticket #12 and answers", 3),  # YAML gives `reads ticket`
            ("description: #1 reader", 3),  # YAML gives nothing
            ("user-invocable: false  # not in the list", 3),  # a comment that was meant: it goes on a line of its own
            ("tools: ['read', 'search'] # no edit", 3),
            ("tools:\n  - read #x", 4),
        ):
            self.assertEqual(self.faults(lines), [(line, "hash")], lines)

    def test_what_yaml_reads_as_it_is_written_is_left_alone(self) -> None:
        for lines in (
            "description: at 10:30 it reads https://example.com/a#b",  # no space after the colon, none before the `#`
            "description: 'in parallel: each a part #1'",
            'description: "in parallel: each \\" a part #1"',
            "description: 'the first line\n  goes on: here #1'\nmodel: y",  # quotes that close on a later line
            "description: >\n  in parallel: each a part #1\nmodel: y",  # the lines under `>` and `|` are text
            "description: |-\n  in parallel: each a part #1\n\n  more: text\nmodel: y",
            "tools: ['read: x', 'se #arch']",
            "handoffs: [{label: Go, agent: y}]",  # in a list on one line a colon is part of the grammar
            "handoffs:\n  - label: Go now\n    agent: y\n    prompt: >\n      Do this: now #1\n    send: false",  # the keys of an item stand under each other
            "tools:\n  - read\n  - search",
            "# a comment: on a line of its own #1",
            "description: the first line\n  goes on here",
        ):
            self.assertEqual(self.faults(lines), [], lines)

    def test_a_file_with_no_front_matter_and_the_text_after_it_are_not_read(self) -> None:
        self.assertEqual(front_faults("The body: any text #here\n"), [])
        self.assertEqual(front_faults(""), [])
        self.assertEqual(front_faults("\ufeff---\r\nname: x\r\ndescription: a: b\r\n---\r\nbody\r\n"), [(3, "colon")])  # a file saved on Windows


if __name__ == "__main__":
    unittest.main()
