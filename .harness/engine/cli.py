#!/usr/bin/env python3
"""Command line entry for agents and people: <python> .harness/engine/cli.py <command> (python on Windows, python3 elsewhere).

  doctor                       check that the harness files and config are consistent
  user                         the name of the person using this copy (for a change note that needs an author), and the prefix of the company's skills
  task ...                     tasks: new, open, upgrade, list, fetch, diff, promote, review, snapshot, close (task module)
  target list|show|refs|init-kb  the target repositories; refs: where names are used; init-kb: make the knowledge base a git repository (task module)
  reinstall --from <old copy> [--apply]  carry the tasks, runtime, overrides and knowledge base of an older copy over to this one; --apply: a person only
  company sync|pack|update     the company's content in the knowledge base: copy it where Copilot finds it, make a package of it, put a package in place (--apply: a person only)
  skill check [name|path ...]  is a skill well formed? (every skill of every place that keeps skills when none is named)
  skill list [--domain D] [--task T] [--owner O]  every skill, wherever it is kept, with what it fits and whether the company has taken it in
  skill show <name> [<name>]   the SKILL.md of one or more skills, wherever they are kept
  skill fit [--task T]         the skills of the whole catalog that fit the task's REQ.md, PLAN.md and TODO.md best, with the steps each fits
  skill budget                 what skills cost: the ones every chat carries, the ones every task is told of, the rest
  skill pin|unpin <name>       the skills the `/ Skill` menu of the board lists (a person only)
  skill intake [path]          take in a skill from outside: scan it into numbered paragraphs (in a kb task), or --check / --candidates a scan made before
  skill settle <task> <slug> ...  a person settles a conflict of a take-in (theirs or ours), or allows a draft with no attribute (a person only)
  approve-command              a person approves a git command the gate refused (gate module)
  admin on|off|status          a person switches admin mode on for one session: it may then change guardrail files (gate module)
  stats, logs prune            numbers from the session logs; delete old logs (observe module)
  speed [--days N]             where the time of the Copilot agents goes on this computer, and what is slow now (core/speed.py)
  eval list|show|check         fixed scenarios, judged from a finished run (evalcheck module)
  --version [--short]          the harness release, date and authors (from .harness/registry.json); --short prints one line

A result is text on a terminal and JSON on a pipe (`output.format` in the cli policy). `--json`, anywhere on the line,
always prints JSON. The commands only a person may run always print text.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))



def _cannot_load(error: BaseException) -> None:
    """A file of the engine that cannot be loaded (1.7.38, C13 FR2 5): one sentence with the file and the line, not a bare traceback. Standard library only."""
    import traceback

    here = Path(__file__).resolve().parent
    name, line = getattr(error, "filename", None), getattr(error, "lineno", None)
    if not name:
        frames = [frame for frame in traceback.extract_tb(error.__traceback__) if str(here) in str(frame.filename)]
        name, line = (frames[-1].filename, frames[-1].lineno) if frames else ("", None)
    try:
        name = Path(str(name)).resolve().relative_to(here).as_posix() if name else ""
    except (ValueError, OSError):
        name = str(name or "")
    where = f"{name}{':' + str(line) if line else ''}: " if name else ""
    print(f"harness: the engine cannot load: {where}{type(error).__name__}: {' '.join(str(getattr(error, 'msg', None) or error).split())[:200]}", file=sys.stderr)
    print("A file of the harness is faulty or missing. Put it back from the zip the harness came from, then run `harness doctor`.", file=sys.stderr)
    raise SystemExit(1)


try:
    from core import messages, output, pinpython  # noqa: E402
    from core.lazywork import LazyModule  # noqa: E402
    from core.paths import repo_root  # noqa: E402
    from modules.evalcheck import commands as eval_commands  # noqa: E402
    from modules.gate import commands as gate_commands  # noqa: E402
    from modules.observe import commands as observe_commands  # noqa: E402
    from modules.task import commands as task_commands  # noqa: E402
except Exception as _error:  # noqa: BLE001 - a syntax error, a conflict marker, a missing file
    _cannot_load(_error)

approval, company, domainskills, reinstall, render, skillcheck, toolpacks, user, doctor = (
    LazyModule(name, __package__) for name in "core.approval core.company core.domainskills core.reinstall core.render core.skillcheck core.toolpacks core.user doctor".split()
)


SHORT_FLAG = "--short"
JSON_FLAG = "--json"
ARGV = None  # the arguments main() was called with, when it was not the command line


class ShowVersion(argparse.Action):
    """`--version` reads the registry only when it is asked for: a broken registry must not break the other commands (doctor reports it)."""

    def __init__(self, option_strings, dest, **kwargs):
        super().__init__(option_strings, dest, nargs=0, help="show the harness version and exit")

    def __call__(self, parser, namespace, values, option_string=None):
        try:
            from core.registry import harness_version, version_banner  # only for --version

            if SHORT_FLAG in (ARGV if ARGV is not None else sys.argv[1:]):
                print(f"harness {harness_version(repo_root())}")  # one line, for scripts
            else:
                print(version_banner(repo_root(), sys.stdout))
        except Exception as error:
            print(messages.text("cli.version.unreadable", error=error), file=sys.stderr)
            parser.exit(1)
        parser.exit(0)


def check_skills(only):
    from core import skillcatalog

    results = skillcheck.check_all(repo_root(), only)
    unread = skillcatalog.not_read(repo_root())
    errors = sum(len(item["errors"]) for item in results)
    return {
        "checked": len(results),
        "errors": errors,
        "warnings": sum(len(item["warnings"]) for item in results),
        "skills": [item for item in results if item["errors"] or item["warnings"]],
        "not_read": unread,  # places with more folders than are read (skillcatalog.MAX_FOLDERS): said, never silent
        "next": messages.text("skill.next.errors" if errors else "skill.next.ok"),
        "exit_code": 1 if errors else 0,
    }


def list_domain_skills(only, task=None, owner=None):
    """`skill list`: every skill of every place the catalog reads (`all`), and the two lists older callers read: `skills` (domain skills) and `kind_skills` (`.harness/skills/`)."""
    from core import kindskills, skillcatalog

    root = repo_root()
    found = skillcatalog.entries(root)
    if task:
        facts = skillcatalog.facts_of_task(root, task)
        if facts is None:
            return {"error": messages.text("skill.list.no_task", name=task[:80]), "exit_code": 1}
        found = skillcatalog.for_task(root, facts, found)
    if owner:
        found = [item for item in found if item["owner"] == owner]
    if only:
        wanted = {name.lower() for name in only}
        found = [item for item in found if wanted & set(item["attrs"]["domains"])]
    domain_skills = domainskills.skills(root, only)
    kept = [] if only else kindskills.skills(root)  # the skills for one kind of task: not asked for with --domain
    legal, shown, left_out = skillcatalog.Legal(root), [], 0  # a skill the company has not taken in: a legal name, its place and legal attribute values only; the rest of its text is outside text
    for item in found:
        row = skillcatalog.shown(item) if item["taken_in"] else skillcatalog.shown_outside(item, legal)
        if row is None:
            left_out += 1
        else:
            shown.append(row)
    return {"domains": sorted(domainskills.domains(root), key=str.lower), "skills": domain_skills, "kind_skills": kept, "all": shown, "left_out": left_out, "not_read": skillcatalog.not_read(root),
            "next": messages.text("skill.list.next" if found else "domain.list.none")}


def show_skill(name):
    from core import skillcatalog

    root = repo_root()
    page = skillcatalog.page_of(root, name)
    if page is None:
        return {"error": messages.text("skill.show.none", name=name[:80]), "exit_code": 1}
    item = next((one for one in skillcatalog.entries(root) if one["folder"] == page.parent), {})
    return {"name": name, "path": domainskills.shown_path(root, page), "folder": domainskills.shown_path(root, page.parent), "owner": item.get("owner", ""), "owner_name": item.get("owner_name", ""),
            "taken_in": item.get("taken_in", True), "text": ("" if item.get("taken_in", True) else messages.text("skill.show.outside") + "\n\n") + page.read_text(encoding="utf-8", errors="replace"), "next": messages.text("skill.show.next")}


def show_skills(names):
    """`skill show <name> [<name> ...]`. One name: the answer of `show_skill`, as before. Several: each skill once, in the order asked, each with its own mark when it is from outside. A name that is none does not
    hide the others; the call fails only when no name is a skill."""
    names = list(dict.fromkeys(names))
    if len(names) == 1:
        return show_skill(names[0])
    found = [show_skill(name) for name in names]
    shown = [{key: value for key, value in item.items() if key != "next"} for item in found if "error" not in item]
    answer = {"skills": shown, "errors": [item["error"] for item in found if "error" in item], "next": messages.text("skill.show.next")}
    return answer if shown else {"error": " ".join(answer["errors"]), "exit_code": 1}


def fit_skills(task):
    """`skill fit`: the skills the task may use, ranked by the words of its REQ.md, PLAN.md and TODO.md. Reads only."""
    from core import skillfit
    from modules.task import task as task_ops

    root = repo_root()
    folder = task_ops.resolve(root, task or "")
    return skillfit.report(root, folder, task_ops.read(root, folder))


def skill_budget():
    from core import skillcatalog

    return {**skillcatalog.budget(repo_root()), "next": messages.text("skill.budget.next")}


def pin_skill(name, on):
    """`skill pin` / `skill unpin`: the person's list of skills for the `/ Skill` menu of the board. Only a person writes it (a skill from outside must not pin itself)."""
    from core import skillcatalog, skillpins

    approval.require_person("skill pin" if on else "skill unpin", typed=False)
    root = repo_root()
    if not skillcheck.NAME.match(name or ""):
        return {"error": messages.text("skill.pin.name", name=str(name)[:80]), "exit_code": 1}
    if on and skillcatalog.page_of(root, name) is None:
        return {"error": messages.text("skill.pin.none", name=name), "exit_code": 1}
    names = skillpins.set_pin(root, name, on)
    told = skillpins.tell_board(root)
    if on:
        said = messages.text("skill.pin.done", name=name)
    else:
        said = messages.text("skill.unpin.done", name=name, rest=messages.text("skill.unpin.rest", count=len(names)) if names else messages.text("skill.unpin.empty"))
    return {"name": name, "pinned": names, "board_told": told, "next": said}


def intake_skill(path, task, check, candidates, attrs):
    """`skill intake`: scan an original (a path), judge a proposal (--check), or list the skills to compare with (--candidates). Nothing is merged: the promote of the task is the person's."""
    from core import skillcatalog, skillintake

    root = repo_root()
    if check or candidates:
        from modules.task import task as task_ops

        slug = check or candidates
        folder = task_ops.resolve(root, task)
        if check:
            return skillintake.check(root, folder, slug)
        wanted = {}
        for item in attrs or []:
            key, _sep, value = item.partition("=")
            field = next((name for name, label in skillcatalog.FIELD.items() if label == key.strip().lower()), "")
            if field:
                wanted[field] = [word.strip().lower() for word in value.split(",") if word.strip()]
        found, more = skillintake.rank(root, wanted or None, slug, skillintake.original_text(skillintake._task_dir(root, folder), slug))
        out = {"slug": slug, "candidates": found, "next": messages.text("skill.intake.candidates.next")}
        if more:
            out["more"] = messages.text("skill.intake.candidates.more", count=more)
        return out
    if not path:
        return {"error": messages.text("skill.intake.path.need"), "exit_code": 1}
    return skillintake.scan_into(root, task, path)


def settle_skill(task, slug, paragraph, keep, general):
    """`skill settle`: the person's choice for a conflict of a take-in, or a draft with no attribute they allow. A skill from outside must not settle for itself."""
    from core import skillintake

    approval.require_person("skill settle", typed=False)
    if general:
        return skillintake.mark_general(repo_root(), task, slug, general)
    if not paragraph or not keep:
        return {"error": messages.text("skill.intake.settle.args"), "exit_code": 1}
    return skillintake.settle(repo_root(), task, slug, paragraph, keep)


def check_after_reinstall(names):
    """After the copy: doctor (short command, user, targets, knowledge base) and the state of every task that came over."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = doctor.run(repo_root())
    lines = [line for line in buffer.getvalue().splitlines() if line.startswith(("[ERROR]", "[WARN]"))]
    found = reinstall.check_tasks(repo_root(), names)
    found.update(doctor_errors=sum(line.startswith("[ERROR]") for line in lines), doctor_exit_code=code, doctor_problems=lines)
    return found


def _toolpack_add(source: str, replace: bool) -> dict:
    approval.require_person("toolpack add", typed=False)
    return toolpacks.add(repo_root(), source, replace=replace)


def _toolpack_remove(name: str) -> dict:
    approval.require_person("toolpack remove", typed=False)
    return toolpacks.remove(repo_root(), name)


def _speed():
    from core import speed  # loaded only for `harness speed`

    return speed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="harness", description="Harness CLI")
    parser.add_argument("--version", action=ShowVersion)
    parser.add_argument(SHORT_FLAG, action="store_true", help="with --version: only `harness <version>`, one line")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("doctor", help="check harness files and config")
    check.add_argument("--accept", action="store_true", help="accept the guardrail files (engine, policies, hooks, bin, packs) as they are now: the list the hook checks them against is made again. A person at a terminal only")
    check.add_argument("--accept-hooks", action="store_true", help="acknowledge the preToolUse hooks Copilot stopped waiting for, up to the newest one in its record (they stay a warning in the report; a newer one is an error again). A person at a terminal only")
    check.set_defaults(handler=None)
    name = commands.add_parser("user", help="the name of the person using this copy (user.override.json, else git config user.name), and skill_prefix: the word the company's own skills start with")
    name.set_defaults(handler=lambda _args: user.who(repo_root()))
    skill = commands.add_parser("skill", help="the skills in .github/skills/")
    skill_commands = skill.add_subparsers(dest="skill_command", required=True)
    skill_check = skill_commands.add_parser("check", help="is a skill well formed? name, description, size, links, files nobody points at. Exit code 1 when there is an error")
    skill_check.add_argument("skills", nargs="*", help="a skill folder name under .github/skills/, or a path; none means every skill")
    skill_check.set_defaults(handler=lambda a: check_skills(a.skills))
    skill_list = skill_commands.add_parser("list", help="every skill in every place that keeps skills (.github/skills/, .harness/skills/, the knowledge base, the tool packs, the repositories): where it is, who keeps it, what it fits, whether the company has taken it in, path, when to use it")
    skill_list.add_argument("--domain", action="append", default=None, help="only skills of this domain (may be given more than once)")
    skill_list.add_argument("--task", default=None, help="only the skills that fit this task (its folder name under .workspace/sandbox/tasks/), the closest first; those Copilot lists itself are left out")
    skill_list.add_argument("--owner", choices=("harness", "company", "domain", "pack", "repo"), default=None, help="only skills kept by this owner")
    skill_list.set_defaults(handler=lambda a: list_domain_skills(a.domain, a.task, a.owner))
    skill_show = skill_commands.add_parser("show", help="the SKILL.md of one or more skills by name, wherever they are kept, and their folders")
    skill_show.add_argument("names", nargs="+", metavar="name", help="the skill's name; several names give several skills in one call")
    skill_show.set_defaults(handler=lambda a: show_skills(a.names))
    skill_fit = skill_commands.add_parser("fit", help="the skills of the whole catalog that the task may use, ranked by the words of its REQ.md, PLAN.md and TODO.md: the 12 that fit best (name, description, score) and the 1 or 2 steps of TODO.md each fits best. Reads only")
    skill_fit.add_argument("--task", default="", help="the task (its folder or name); left out, the one open task")
    skill_fit.set_defaults(handler=lambda a: fit_skills(a.task))
    skill_budget_cmd = skill_commands.add_parser("budget", help="what skills cost: the skills Copilot loads into every chat, those named in every task (no attribute), and the rest, named only where they fit: count and bytes of names and descriptions")
    skill_budget_cmd.set_defaults(handler=lambda a: skill_budget())
    skill_pin = skill_commands.add_parser("pin", help="pin a skill: the `/ Skill` menu of the board lists only the pinned skills (none pinned: all). It does not change what an agent is told. A person at a terminal only")
    skill_pin.add_argument("name", help="the skill's name")
    skill_pin.set_defaults(handler=lambda a: pin_skill(a.name, True), person_only=True)
    skill_unpin = skill_commands.add_parser("unpin", help="take a skill out of the pins of the `/ Skill` menu. A person at a terminal only")
    skill_unpin.add_argument("name", help="the skill's name")
    skill_unpin.set_defaults(handler=lambda a: pin_skill(a.name, False), person_only=True)
    skill_intake = skill_commands.add_parser("intake", help="take in a skill from outside (a file, a folder, a repository's skill) in a kb task: the harness cuts it into numbered paragraphs (INTAKE/<slug>/paragraphs.md); an agent sorts them in PROPOSAL.md; --check judges the proposal. Nothing is merged: the promote of the task is the person's")
    skill_intake.add_argument("path", nargs="?", default="", help="the original: an absolute path of a file or a folder")
    skill_intake.add_argument("--task", default="", help="the kb task (its folder or name); left out, the one open task")
    skill_intake.add_argument("--check", default="", metavar="SLUG", help="judge the proposal of this take-in: one row for each paragraph, legal drafts, conflicts with both sentences")
    skill_intake.add_argument("--candidates", default="", metavar="SLUG", help="the skills of the catalog to compare this take-in with, nearest first by the words the original shares with them (at most 15, and how many more)")
    skill_intake.add_argument("--attr", action="append", default=None, help="with --candidates: an attribute of the new skill, task-kind=dev (may be given more than once); only when the original names it")
    skill_intake.set_defaults(handler=lambda a: intake_skill(a.path, a.task, a.check, a.candidates, a.attr))
    skill_settle = skill_commands.add_parser("settle", help="a person settles a conflict of a take-in: keep their sentence (theirs) or the company's (ours); or --general allows a draft with no attribute. A person at a terminal only")
    skill_settle.add_argument("task", help="the take-in's task (its folder or name)")
    skill_settle.add_argument("slug", help="the take-in's name (INTAKE/<slug>)")
    skill_settle.add_argument("paragraph", nargs="?", default="", help="the paragraph of the conflict, p7")
    skill_settle.add_argument("keep", nargs="?", default="", choices=["", "theirs", "ours"], help="theirs: the outside sentence stays; ours: the company's")
    skill_settle.add_argument("--general", default="", metavar="NAME", help="allow this draft to have no task-* attribute: every task is told its name")
    skill_settle.set_defaults(handler=lambda a: settle_skill(a.task, a.slug, a.paragraph, a.keep, a.general), person_only=True)
    again = commands.add_parser("reinstall", help="carry the tasks, reports, goals, runtime, *.override.json and knowledge base of an older copy of the harness over to this one. Without --apply it only says what would be copied")
    again.add_argument("--from", dest="source", required=True, help="the old copy: an absolute path")
    again.add_argument("--apply", action="store_true", help="copy. A person at a terminal only. Never overwrites: what is here already is skipped and listed")
    again.set_defaults(handler=lambda a: reinstall.run(repo_root(), a.source, a.apply, check=check_after_reinstall))
    group = commands.add_parser("company", help="the company's content in <knowledge base>/company/: standards, skills, instructions")
    group_commands = group.add_subparsers(dest="company_command", required=True)
    compare = group_commands.add_parser("diff", help="compare <knowledge base>/company/ with its copies in .github/: what a sync would add, change or remove")
    compare.set_defaults(handler=lambda _args: company.diff(repo_root()))
    sync = group_commands.add_parser("sync", help="copy the company's skills and instructions to .github/, where Copilot finds them. A skill of the company's word that left company/ moves to .harness/runtime/company-backup/. Touches no other file")
    sync.set_defaults(handler=lambda _args: company.sync(repo_root(), remove=True))
    pack = group_commands.add_parser("pack", help="the owner: make a zip of what git has in the knowledge base, after checking it. The working tree must be clean")
    pack.add_argument("--out", required=True, help="the folder for the zip: an absolute path outside the knowledge base")
    pack.set_defaults(handler=lambda a: company.pack(repo_root(), a.out))
    update = group_commands.add_parser("update", help="put a package in the knowledge base. Without --apply it only says what would change")
    update.add_argument("--from", dest="source", required=True, help="the zip: an absolute path")
    update.add_argument("--apply", action="store_true", help="do it. A person at a terminal only. Files changed here are copied to .harness/runtime/company-backup/ first; then `company sync` runs")
    update.set_defaults(handler=lambda a: company.update(repo_root(), a.source, a.apply))
    link = commands.add_parser("toolpack", help="tool packs: what lets the agent work with one outside tool (its types, rules, skills, program). The factory packs are in .harness/toolpacks/; the knowledge base turns them on (company/tools/packs.json, `use`)")
    link_commands = link.add_subparsers(dest="toolpack_command", required=True)
    link_add = link_commands.add_parser("add", help="try a pack from a folder on this computer: its path is recorded and the pack is read where it lies (a person at a terminal only: its rules are the gate's rules)")
    link_add.add_argument("source", help="the folder that holds toolpack.json: an absolute path")
    link_add.add_argument("--replace", action="store_true", help="take this folder in place of the one added before under the same name")
    link_add.set_defaults(handler=lambda a: _toolpack_add(a.source, a.replace), person_only=True)
    link_list = link_commands.add_parser("list", help="the packs this computer knows: where each lies (harness, company, a folder), whether it is on, and whether it has what it needs: its files, its programs, a CA bundle")
    link_list.set_defaults(handler=lambda _a: toolpacks.check(repo_root()))
    link_check = link_commands.add_parser("check", help="check a tool pack: one known here by its name (all when none is given), or a folder before you add it. Exit code 1 when one is not ready")
    link_check.add_argument("name", nargs="?", default="", help="a name, or the path of a folder")
    link_check.set_defaults(handler=lambda a: toolpacks.check_folder(repo_root(), Path(a.name).expanduser()) if a.name and Path(a.name).expanduser().is_dir() else toolpacks.check(repo_root(), a.name))
    link_new = link_commands.add_parser("new", help="the skeleton of a tool pack to fill in (.harness/contracts/toolpack/README.md): in the company pack's tools/packs/ when there is one")
    link_new.add_argument("name", help="one word of small letters and digits")
    link_new.add_argument("--out", default="", help="the folder to make it in, instead")
    link_new.set_defaults(handler=lambda a: toolpacks.new(repo_root(), a.name, a.out))
    link_remove = link_commands.add_parser("remove", help="forget a folder added with `toolpack add` and take back the skills it put (to .harness/runtime/toolpack-backup/). A factory pack is turned off by taking it out of `use` in the knowledge base (a person at a terminal only)")
    link_remove.add_argument("name", help="the pack's name, or the folder")
    link_remove.set_defaults(handler=lambda a: _toolpack_remove(a.name), person_only=True)
    timing = commands.add_parser("speed", help="where the time of the Copilot agents goes on this computer: the model, the network, starting processes, the tools, CPU and memory. Each run is kept and shown next to the one before")
    timing.add_argument("--days", type=int, default=None, help="the history of the last N days (default 7)")
    timing.set_defaults(handler=lambda a: _speed().run(repo_root(), a.days), render=lambda result: _speed().render(result))
    task_commands.register(commands)
    gate_commands.register(commands)
    observe_commands.register(commands)
    eval_commands.register(commands)
    return parser


def safe_streams() -> None:
    """A character the terminal encoding cannot show (a Chinese text on a Windows pipe) must not kill the command.

    On a pipe it is printed as UTF-8 (`output.encoding: auto` in the cli policy), on a terminal as \\uXXXX.
    `native` keeps the encoding of the pipe too, for a reader that does not decode UTF-8.
    """
    for name, stream in (("stdout", sys.stdout), ("stderr", sys.stderr)):
        try:
            encoding = output.encoding_for(stream)
            before = stream.encoding
            if encoding:
                stream.reconfigure(encoding=encoding, errors="backslashreplace")
                if output.setting() == output.AUTO:
                    output.REPLACED[name] = before
            else:
                stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError, LookupError):
            pass


def main(argv=None) -> int:
    global ARGV
    ARGV = argv
    if argv is None:  # the `harness` command itself (not a test calling main): run on the Python the policy names, if one is
        pinpython.restart_if_pinned(repo_root())
    if argv is None:  # 1.9.x: a real command may tell the board a task changed (core/notify.py); a test calling main must not
        from core import notify

        notify.outbound(True)
    safe_streams()
    words = list(sys.argv[1:] if argv is None else argv)
    forced_json = JSON_FLAG in words
    args = build_parser().parse_args([word for word in words if word != JSON_FLAG])
    if args.command == "doctor":
        try:
            return doctor.run(repo_root(), accept=bool(getattr(args, "accept", False)), accept_hooks=bool(getattr(args, "accept_hooks", False)))
        except Exception as error:  # noqa: BLE001
            if getattr(error, "harness_load", False):
                _cannot_load(error)
            if isinstance(error, approval.Refused):  # W6-09: --accept and --accept-hooks without a person: one line, as every person-only command
                print(f"harness: {error}", file=sys.stderr)
                return 1
            raise
    try:
        result = args.handler(args)
        code = result.pop("exit_code", 0) if isinstance(result, dict) else 0
        if isinstance(result, dict) and "_text" in result:  # a command for a person's eyes (`task list --text`)
            if result["_text"]:
                print(result["_text"])
            return code
        compact = isinstance(result, dict) and result.pop("_compact", False)  # a result an agent reads in bulk: no indentation
        person_next = result.pop("_next_person", None) if isinstance(result, dict) else None  # a command an agent and a person both run: what to tell each
        if output.as_text(sys.stdout, forced_json, getattr(args, "person_only", False)):
            if person_next:
                result["next"] = person_next
            shown = getattr(args, "render", None)  # a command's own text (the task list as a table), else the generic one
            print(shown(result) if shown else render.render(result))
            return code
        print(json.dumps(result, indent=None if compact else 2, separators=(",", ":") if compact else None, sort_keys=True, ensure_ascii=False))
        return code
    except Exception as error:
        if getattr(error, "harness_load", False):  # a module of the engine that cannot be loaded: the same sentence as at start
            _cannot_load(error)
        said = f"harness: {error}"
        try:
            if sys.stderr.isatty():  # a person reads it: lines that fit, with commands kept whole
                said = "\n".join(render.wrap(said, render.columns(), "  "))
        except Exception:  # noqa: BLE001 - the error itself must always come out
            pass
        print(said, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
