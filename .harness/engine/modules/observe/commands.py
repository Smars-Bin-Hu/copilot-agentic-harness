"""CLI commands of the observe module.

  stats                numbers from the session logs: prompts, refusals, review verdicts, hook time
  kb reads             which knowledge base files the tasks read, and which nobody read
  kb check [--domain]  is each domain in the standard form (core/kbstd.py)
  kb cicd [what]       how the code gets to each environment (core/kbcicd.py)
  kb domain <name>     the sheet of one domain: what to read first, where work starts, its code and pipelines (core/kbdomain.py)
  kb system [code]     the business systems: in each environment the server, its services and their connections (core/kbsystems.py)
  kb stale --domain D  which objects were learned from source files that changed since (--diff: what changed)
  kb stamp --path P    after a refresh: the sources count from the base branch now (only in a task's DEV/)
  kb survey / map      build the repository map (core/kbmap.py)
  kb near / split / gaps  questions on the map (core/kbgraph.py): every object and use, by script (core/kbmap.py)
  memory search / show  what happened lately, from the team memory (core/memory.py)
  logs prune           delete session logs not written to for N days (a person decides; no hook deletes anything)
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict

from core.lazywork import LazyModule
from core.paths import repo_root


kbaudit, kbcicd, kbdomain, kbgraph, kblearn, kbmap, kbmigrate, kbshow, kbstatus, kbstd, kbsystems, kbstats, memory, prune, stats = (LazyModule(name, __package__) for name in "core.kbaudit core.kbcicd core.kbdomain core.kbgraph core.kblearn core.kbmap core.kbmigrate core.kbshow core.kbstatus core.kbstd core.kbsystems .kbstats core.memory .prune .stats".split())
# What the parser shows of five of them (core/kbaudit.py and core/kblearn.py hold the values; test_cli_imports compares them)
PER_TYPE, MIN_SCORE, BATCH, BUDGET, FLOW_DEPTH, FLOW_PATHS = 5, 0.95, 20, 1500, 6, 50


def cmd_stats(args: argparse.Namespace) -> Dict[str, Any]:
    return stats.collect(repo_root(), args.session_id, args.surface, args.days)


def cmd_prune(args: argparse.Namespace) -> Dict[str, Any]:
    return prune.prune(repo_root(), args.days, args.dry_run)


def cmd_migrate(args: Any) -> Dict[str, Any]:
    try:
        return kbmigrate.migrate(repo_root(), Path(args.source), Path(args.target))
    except kbmigrate.MigrateError as error:
        raise RuntimeError(str(error)) from None


def cmd_stamp(args: Any) -> Dict[str, Any]:
    try:
        return kbstd.stamp(repo_root(), Path(args.path), args.id)
    except kbstd.KbError as error:
        raise RuntimeError(str(error)) from None


def cmd_show(args: Any) -> Dict[str, Any]:
    try:
        return kbshow.show(repo_root(), args.object, args.domain)
    except ValueError as error:
        raise RuntimeError(str(error)) from None


def cmd_stale(args: Any) -> Dict[str, Any]:
    try:
        return kbstd.stale(repo_root(), args.domain, args.diff)
    except ValueError as error:
        raise RuntimeError(str(error)) from None


def cmd_cicd(args: Any) -> Dict[str, Any]:
    try:
        return kbcicd.ask(repo_root(), args.what, args.step, args.stage, Path(args.path) if args.path else None)
    except ValueError as error:  # KbError too
        raise RuntimeError(str(error)) from None


def cmd_domain(args: Any) -> Dict[str, Any]:
    try:
        return kbdomain.sheet(repo_root(), args.name) if args.name.strip() else kbdomain.every(repo_root())
    except ValueError as error:  # KbError too
        raise RuntimeError(str(error)) from None


def cmd_system(args: Any) -> Dict[str, Any]:
    try:
        return kbsystems.ask(repo_root(), args.code, args.env, Path(args.path) if args.path else None)
    except ValueError as error:  # KbError too
        raise RuntimeError(str(error)) from None


def cmd_memory_search(args: Any) -> Dict[str, Any]:
    try:
        return memory.run_search(repo_root(), args.words, domain=args.domain, kind=args.kind, state=args.state, since=args.since, who=args.who, on=args.on)
    except ValueError as error:
        raise RuntimeError(str(error)) from None


def cmd_memory_show(args: Any) -> Dict[str, Any]:
    try:
        return memory.run_show(repo_root(), args.name, args.at, args.all)
    except ValueError as error:
        raise RuntimeError(str(error)) from None


def mapped(work: Any) -> Any:
    def run(args: Any) -> Dict[str, Any]:
        try:
            return work(args)
        except kbmap.MapError as error:
            raise RuntimeError(str(error)) from None
    return run


def register(subparsers: Any) -> None:
    stats_parser = subparsers.add_parser("stats", help="counts and times from the session logs")
    stats_parser.add_argument("--session-id", default="", help="only this session")
    stats_parser.add_argument("--surface", default="", choices=["", "vscode"])
    stats_parser.add_argument("--days", type=int, default=None, help="only the calls of the last N days")
    stats_parser.set_defaults(handler=cmd_stats)

    kb = subparsers.add_parser("kb", help="the knowledge base")
    kb_commands = kb.add_subparsers(dest="kb_command", required=True)
    reads = kb_commands.add_parser("reads", help="which knowledge base files were read, by which tasks, and which nobody read")
    reads.add_argument("--days", type=int, default=None, help="only the calls of the last N days")
    reads.add_argument("--task", default="", help="only what this task read")
    reads.set_defaults(handler=lambda a: kbstats.collect(repo_root(), a.days, a.task))
    # The form of the knowledge base (standard v1). Kept here because `kb` is here; the code is core/kbstd.py.
    form = kb_commands.add_parser("check", help="is each domain in the standard form? domain.yaml, objects/index.jsonl, cards and anchors, no local paths. Exit code 1 on an error")
    form.add_argument("--domain", action="append", default=None, help="only this domain (may be given more than once)")
    form.add_argument("--path", default="", help="check this one domain folder, or the cicd/ or systems/ folder, instead (in a task's DEV/)")
    form.set_defaults(handler=lambda a: kbstd.check_path(repo_root(), Path(a.path)) if a.path else kbstd.check(repo_root(), a.domain))
    way = kb_commands.add_parser("cicd", help="how the code gets to each environment, from the learned pipelines: the pipelines; the steps of one; one step with what it deploys, by domain; or the steps that carry one object")
    way.add_argument("what", nargs="?", default="", help="a pipeline, an object (sp:Db.dbo.usp_x or usp_x) or a file (<repository>/<path>); nothing: the pipelines")
    way.add_argument("--step", default="", help="with a pipeline: this step whole (its number or its name)")
    way.add_argument("--stage", default="", help="with a pipeline: only what runs in this stage")
    way.add_argument("--path", default="", help="a cicd/ folder in a task's DEV/, in place of the knowledge base's")
    way.set_defaults(handler=cmd_cicd)
    one = kb_commands.add_parser("domain", help="the sheet of one domain: the page to read first, where its work starts, the code it was learned from, the pipelines that deploy it, each with the next command")
    one.add_argument("name", nargs="?", default="", help="a domain (a folder under <knowledge base>/domains/), in any case; nothing: every domain, a line each")
    one.set_defaults(handler=cmd_domain)
    place = kb_commands.add_parser("system", help="where the code runs, from the learned systems: the systems; the system a server name belongs to; or one system with, for each environment, its server, the services on it and the connections into them")
    place.add_argument("code", nargs="?", default="", help="a system's code, or a host name of a server (its name, an alias, what a connection dials; a port behind it is left out); nothing: the systems")
    place.add_argument("--env", default="", help="with a code: only this environment (dev, ist, qat or prod)")
    place.add_argument("--path", default="", help="a systems/ folder in a task's DEV/, in place of the knowledge base's")
    place.set_defaults(handler=cmd_system)
    move = kb_commands.add_parser("migrate", help="a domain of before the standard (domain.yaml with object lists + objects/indexes.json) into the standard form, into a task's DEV/; prints what it could not map")
    move.add_argument("--from", dest="source", required=True, help="the domain folder in the old form")
    move.add_argument("--to", dest="target", required=True, help="where the new form goes: inside .workspace/sandbox/tasks/<task>/DEV/; may be the same folder as --from")
    move.set_defaults(handler=cmd_migrate)
    single = kb_commands.add_parser("show", help="what the knowledge base knows about an object: its card, its source and whether that changed since, what was seen of it in an environment, what is still asked. Reads one line and one card instead of whole files")
    single.add_argument("object", nargs="+", help="an id (sp:Db.dbo.usp_x), a name (usp_x) or a part of one; several may be given")
    single.add_argument("--domain", default="", help="only in this domain")
    single.set_defaults(handler=cmd_show)
    old = kb_commands.add_parser("stale", help="which objects of a domain were learned from source files that changed since (git, on the base branch)")
    old.add_argument("--domain", required=True)
    old.add_argument("--diff", action="store_true", help="with what changed in each source since its card was written (cut after 120 lines)")
    old.set_defaults(handler=cmd_stale)
    mark = kb_commands.add_parser("stamp", help="after checking cards against the code: set the sha of their sources to the base branch now. Only in a task's DEV/")
    mark.add_argument("--path", required=True, help="the domain folder inside .workspace/sandbox/tasks/<task>/DEV/")
    mark.add_argument("--id", action="append", default=None, help="only this object (may be given more than once); default: all")
    mark.set_defaults(handler=cmd_stamp)
    # The repository map (layer one of learning a code base): core/kbmap.py, extractors in core/kbextract.py.
    build = kb_commands.add_parser("map", help="map the target repositories with the toolkit of the knowledge base (<knowledge base>/toolkit/): every object and every use. Only changed files are read again; the known facts of the toolkit are checked")
    build.add_argument("--repo", action="append", default=None, help="only this repository (may be given more than once); default: all but the knowledge base")
    build.add_argument("--fresh", action="store_true", help="read every file again")
    build.add_argument("--toolkit", default="", help="try a toolkit being built in a task (a folder inside .workspace/sandbox/tasks/) instead of the knowledge base's")
    build.set_defaults(handler=mapped(lambda a: kbmap.build(repo_root(), a.repo, a.fresh, Path(a.toolkit) if a.toolkit else None)))
    look = kb_commands.add_parser("survey", help="what each target repository holds, before there is a toolkit: kinds of files, folders, a few sample files of each kind")
    look.add_argument("--repo", action="append", default=None, help="only this repository (may be given more than once)")
    look.add_argument("--samples", type=int, default=3, help="sample files per kind (1 to 10)")
    look.set_defaults(handler=mapped(lambda a: kbmap.survey(repo_root(), a.repo, a.samples)))
    close = kb_commands.add_parser("near", help="what one object uses and what uses it, from the map")
    close.add_argument("object", help="an id (sp:Db.dbo.usp_x) or a name (usp_x)")
    close.add_argument("--depth", type=int, default=1, choices=range(1, 6), help="how many steps out (1 to 5)")
    side = close.add_mutually_exclusive_group()
    side.add_argument("--up", dest="direction", action="store_const", const="up", help="only what uses it")
    side.add_argument("--down", dest="direction", action="store_const", const="down", help="only what it uses")
    close.set_defaults(handler=mapped(lambda a: kbgraph.near(repo_root(), a.object, a.depth, a.direction or "both")), direction=None)
    cut = kb_commands.add_parser("split", help="a first cut of the domains from the map: entry points and what they reach; objects reached from many entry points are shared")
    cut.add_argument("--shared-min", type=int, default=None, help="reached from this many entry points makes an object shared (default: from the profile, 3)")
    cut.set_defaults(handler=mapped(lambda a: kbgraph.split(repo_root(), a.shared_min)))
    hole = kb_commands.add_parser("gaps", help="what runs or is used but has no code in the repositories: missing names, retired code in use, files deleted in git; with --inventory, also what production runs that no repository holds")
    hole.add_argument("--inventory", default="", help="a list of production objects a person exported (ids, one per line, or CSV with an id column)")
    hole.set_defaults(handler=mapped(lambda a: kbgraph.gaps(repo_root(), Path(a.inventory) if a.inventory else None)))
    where = kb_commands.add_parser("status", help="how far the knowledge base is built: each step from code repositories to learned domains, done or not, and the next one")
    where.add_argument("--quick", action="store_true", help="only look at which files exist (no map, no order)")
    where.set_defaults(handler=mapped(lambda a: kbstatus.status(repo_root(), not a.quick)))
    check = kb_commands.add_parser("audit", help="how right the map is: a sample of objects of each type to read blind; with --answers, the readings against the map per type (recall, precision, every difference). Exit code 1 below the bar")
    check.add_argument("--per-type", type=int, default=PER_TYPE, help=f"objects per type in the sample (default {PER_TYPE})")
    check.add_argument("--type", action="append", default=None, help="only this type (may be given more than once); default: the types that use something")
    check.add_argument("--seed", type=int, default=1, help="another seed gives another sample")
    check.add_argument("--answers", default="", help="the readings: JSON lines {from, to, kind, line}; {from, none: true} for an object that uses nothing")
    check.add_argument("--min", type=float, default=MIN_SCORE, help=f"the bar for recall and precision of each type (default {MIN_SCORE})")
    check.set_defaults(handler=mapped(lambda a: kbaudit.score(repo_root(), Path(a.answers), a.min) if a.answers else kbaudit.sample(repo_root(), a.per_type, a.type, a.seed)))
    # Learning a domain from the map (M27): core/kblearn.py.
    plan = kb_commands.add_parser("order", help="what the entry points reach and the order to learn it in: bottom up, in batches of one type; what is shared, stopped at, missing or known only at run time")
    plan.add_argument("--entry", action="append", required=True, help="an entry point, id or name (may be given more than once)")
    plan.add_argument("--stop", action="append", default=None, help="do not learn this object or what is past it: a boundary (may be given more than once)")
    plan.add_argument("--batch", type=int, default=BATCH, help=f"objects per batch (default {BATCH})")
    plan.add_argument("--lines", type=int, default=BUDGET, help=f"lines of code per batch at most (default {BUDGET}); a longer object is a batch of its own")
    plan.add_argument("--shared-min", type=int, default=None, help="reached from this many entry points, one of them not given, makes an object shared (default: from the profile, 3)")
    plan.add_argument("--path", default="", help="a domain folder: objects already in its index are learned and left out")
    plan.set_defaults(handler=mapped(lambda a: kblearn.order(repo_root(), a.entry, a.stop, a.batch, a.shared_min, Path(a.path) if a.path else None, a.lines)))
    ways = kb_commands.add_parser("flows", help="the paths from each entry point through the map, for the Flows of architecture.md")
    ways.add_argument("--entry", action="append", required=True, help="an entry point, id or name (may be given more than once)")
    ways.add_argument("--depth", type=int, default=FLOW_DEPTH, choices=range(1, 13), help=f"steps at most (default {FLOW_DEPTH})")
    ways.add_argument("--stop", action="append", default=None, help="end paths at this object (may be given more than once)")
    ways.add_argument("--shared-min", type=int, default=None, help="as for kb order")
    ways.set_defaults(handler=mapped(lambda a: kblearn.flows(repo_root(), a.entry, a.depth, FLOW_PATHS, a.stop, a.shared_min)))
    enrol = kb_commands.add_parser("index", help="after the cards of a batch are written: their lines in objects/index.jsonl, from the map, stamped with the base branch now. Only in a task's DEV/")
    enrol.add_argument("--path", required=True, help="the domain folder inside .workspace/sandbox/tasks/<task>/DEV/")
    enrol.add_argument("--id", action="append", required=True, help="an object whose card was written (may be given more than once)")
    enrol.add_argument("--level", default="verified", choices=["verified", "supported", "inferred", "unknown", "conflict"], help="the level of the new lines (default verified)")
    enrol.set_defaults(handler=mapped(lambda a: kblearn.index(repo_root(), Path(a.path), a.id, a.level)))
    tally = kb_commands.add_parser("cardcheck", help="the Reads / Writes / Calls / Called by of the cards and the Flows of architecture.md, against the map. Exit code 1 on an error")
    tally.add_argument("--path", required=True, help="the domain folder (in the knowledge base, or in a task's DEV/)")
    tally.set_defaults(handler=mapped(lambda a: kblearn.cardcheck(repo_root(), Path(a.path))))

    team = subparsers.add_parser("memory", help="the team memory: what happened with a job, a ticket, a domain or a person")
    team_commands = team.add_subparsers(dest="memory_command", required=True)
    seek = team_commands.add_parser("search", help="with no words, one line per item; with words, the items that fit them best")
    seek.add_argument("words", nargs="*")
    for flag, text in (("domain", "of this domain"), ("kind", "job, intake, problem or note"), ("state", "open, in-progress, blocked or done"),
                       ("since", "changed on or after this day (2026-12-20, or 7d)"), ("who", "about this person"), ("on", "with something said of this day")):
        seek.add_argument("--" + flag, default="", help=text)
    seek.set_defaults(handler=cmd_memory_search)
    look_up = team_commands.add_parser("show", help="one item, or the items of a domain or a person")
    look_up.add_argument("name", help="an item's key or name, then a domain, then a person")
    look_up.add_argument("--all", action="store_true", help="the whole timeline")
    look_up.add_argument("--at", default=None, help="the state at the end of that day (2026-12-20, or 7d), and what changed since")
    look_up.set_defaults(handler=cmd_memory_show)

    logs = subparsers.add_parser("logs", help="the session logs")
    commands = logs.add_subparsers(dest="logs_command", required=True)
    prune_parser = commands.add_parser("prune", help="delete session logs not written to for N days")
    prune_parser.add_argument("--days", type=int, required=True)
    prune_parser.add_argument("--dry-run", action="store_true", help="list what would be deleted")
    prune_parser.set_defaults(handler=cmd_prune)
