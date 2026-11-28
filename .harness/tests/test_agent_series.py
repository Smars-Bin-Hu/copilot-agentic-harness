"""The model lists of the shipped agent files keep the rules of `policies/agents.json`: a fallback stays inside one series, except for the agents under
`any_series`, and the roles of a `different_series` group do not share one. `harness doctor` checked this on every computer until the doctor-split work;
the files ship with the harness, so the repository's tests check them once, here."""

from __future__ import annotations

import ast
import json
import re
import unittest
from pathlib import Path
from typing import Dict, List, Optional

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

    def test_the_roles_of_a_group_do_not_share_a_series(self) -> None:
        chosen = self.chosen()
        for group in self.policy.get("different_series", []):
            present = [chosen[name] for name in group if name in chosen]
            self.assertEqual(len(present), len(set(present)), f"{group} share a series")

    def test_the_rules_catch_a_mixed_list(self) -> None:
        series = self.policy["series"]
        self.assertEqual({series_of(name, series) for name in ["Claude Sonnet 5.5", "Claude Haiku 5.5"]}, {"sonnet", "haiku"})
        self.assertEqual(series_of("GPT-9", series), "")


if __name__ == "__main__":
    unittest.main()
