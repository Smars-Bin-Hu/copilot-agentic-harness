"""CLI commands of the evalcheck module.

  eval list                          the fixed scenarios
  eval show <scenario>               the prompt to paste into Copilot, the setup, the manual checks
  eval check <scenario>              judge a finished run: its session log and the files it left
"""

from __future__ import annotations

import argparse
from typing import Any, Dict

from core import messages
from core.lazywork import LazyModule
from core.paths import cli_command, repo_root


render, checks, scenario = (LazyModule(name, __package__) for name in "core.render .checks .scenario".split())


def with_problems(result: Dict[str, Any], root: Any) -> Dict[str, Any]:
    """What is wrong with the scenario files (moved here from `doctor`, which no longer reads them): only when something is."""
    found = scenario.problems(root)
    return {**result, "problems": found} if found else result


def cmd_list(args: argparse.Namespace) -> Dict[str, Any]:
    root = repo_root()
    return with_problems({"scenarios": scenario.titles(root)}, root)


def cmd_show(args: argparse.Namespace) -> Dict[str, Any]:
    loaded = scenario.load(repo_root(), args.scenario)
    prompt = scenario.section(loaded["text"], "## Prompt")
    if prompt.startswith("```"):
        prompt = "\n".join(line for line in prompt.splitlines() if not line.startswith("```")).strip()
    return {
        "id": loaded["id"],
        "title": loaded["text"].splitlines()[0].lstrip("# ").strip(),
        "before": scenario.section(loaded["text"], scenario.SECTIONS[0]),
        "prompt": prompt,
        "manual_checks": loaded["manual"],
        "then": f"{cli_command()} eval check {loaded['id']}",
    }


def show_text(result: Dict[str, Any]) -> str:
    """`eval show` on a terminal. The prompt is printed as it is, not wrapped, so that it is pasted as it was written."""
    size = render.columns()
    lines = [result["title"], "", messages.text("eval.show.before")]
    lines += [line for part in result["before"].splitlines() for line in render.wrap(part, size, "  ")]
    lines += ["", messages.text("eval.show.prompt"), "", result["prompt"], "", messages.text("eval.show.checks")]
    lines += [line for item in result["manual_checks"] for line in render.wrap("- " + item, size, "  ")]
    lines += ["", messages.text("eval.show.then") + " `" + result["then"] + "`"]
    return "\n".join(lines)


def cmd_check(args: argparse.Namespace) -> Dict[str, Any]:
    root = repo_root()
    result = checks.run(root, scenario.load(root, args.scenario), args.surface, args.session_id)
    if not result["passed"]:
        result["exit_code"] = 1
    return with_problems(result, root)


def register(subparsers: Any) -> None:
    evaluate = subparsers.add_parser("eval", help="fixed scenarios, judged from the session log and the files it left")
    commands = evaluate.add_subparsers(dest="eval_command", required=True)
    commands.add_parser("list", help="list the scenarios").set_defaults(handler=cmd_list)
    show = commands.add_parser("show", help="print the prompt of a scenario, ready to paste, and what to do before and after")
    show.add_argument("scenario")
    show.set_defaults(handler=cmd_show, render=show_text)
    check = commands.add_parser("check", help="judge one finished run against a scenario")
    check.add_argument("scenario")
    check.add_argument("--session-id", default="", help="the session of the run; left out, the newest main session is used")
    check.add_argument("--surface", default="vscode", choices=["vscode"])
    check.set_defaults(handler=cmd_check)
