"""A knowledge base with domains, a pipeline, systems and connections, for the tests of `harness kb domain` and `harness kb system` (smars-beta).

Its own file, and not in support.py: main has that file too, and this sample belongs to an ability only this line has."""

from __future__ import annotations

import json
import os
from pathlib import Path

from support import make_repo, run_git, use_packs

SAMPLE_CONNECTIONS = {
    "ords-dev": {"type": "sqlserver", "env": "dev", "auth": "windows", "host": "ordsdev01.example.local", "port": "1450", "database": "orders", "label": "Orders, DEV"},
    "ords-dev-stage": {"type": "sqlserver", "env": "dev", "auth": "windows", "host": "ordsdev01.example.local", "port": "1450", "database": "stage", "label": "Orders staging, DEV"},
    "ords-dev-files": {"type": "netdrive", "env": "dev", "auth": "windows", "system": "ORDS", "share": "\\\\ordsdev01\\Feeds", "letter": "O:"},
    "ords-ist": {"type": "sqlserver", "env": "ist", "auth": "windows", "host": "ordsist01.example.local", "port": "1450", "database": "orders", "label": "Orders, IST"},
    "whse-dev": {"type": "sqlserver", "env": "dev", "auth": "windows", "host": "whsedev01.example.local", "port": "1433", "database": "stock", "label": "Warehouse, DEV"},
}
SAMPLE_SYSTEMS = {
    "ords": {"schema_version": 1, "code": "ORDS", "name": "Orders platform", "what": "holds the orders databases and runs their nightly loads", "servers": [
        {"env": "dev", "name": "ORDSDEV01", "os": "Windows Server 2019 Standard", "level": "verified", "evidence": "SERVERPROPERTY and @@VERSION through ords-dev", "services": [
            {"connections": ["ords-dev", "ords-dev-stage"], "version": "SQL Server 2019", "what": "the orders databases and the agent jobs that load them"},
            {"connections": ["ords-dev-files"], "what": "the folders that incoming files land in"},
            {"kind": "iis", "port": 443, "what": "the orders web API; the team does not change it"}]},
        {"env": "ist", "name": "ORDSIST01", "os": "Windows Server 2019 Standard", "level": "verified", "evidence": "SERVERPROPERTY and @@VERSION through ords-ist", "services": [
            {"connections": ["ords-ist"], "version": "SQL Server 2019", "what": "the orders databases and the agent jobs that load them"}]},
        {"env": "qat", "name": "ORDSQAT01", "level": "supported", "evidence": "said by the person who runs it", "services": [
            {"kind": "sqlserver", "port": 1450, "what": "the orders databases and the agent jobs that load them"}]},
        {"env": "prod", "name": "ORDSPRD01", "level": "supported", "evidence": "said by the person who runs it", "services": [
            {"kind": "sqlserver", "port": 1450, "what": "the orders databases and the agent jobs that load them"}]}]},
    "whse": {"schema_version": 1, "code": "WHSE", "name": "Warehouse", "what": "keeps the stock and takes the orders that are ready to ship", "servers": [
        {"env": "dev", "name": "WHSEDEV01", "os": "Windows Server 2022 Standard", "level": "verified", "evidence": "SERVERPROPERTY and @@VERSION through whse-dev", "services": [
            {"connections": ["whse-dev"], "version": "SQL Server 2022", "what": "the stock database"}]},
        {"env": "prod", "name": "WHSEPRD01", "level": "supported", "evidence": "said by the person who runs it", "services": [
            {"kind": "sqlserver", "port": 1433, "what": "the stock database"}]}]},
}
SAMPLE_SYSTEM_PAGE = "# {code}\n\n{name}: what the team loads and reads there.\n\n## Who may get in\n\nDEV and IST: the agent may enter. QAT and PROD: a person only, with an account asked for per incident.\n\n## Traps\n\nNothing known.\n\n## Not known\n\nNothing known.\n"
SAMPLE_DOMAINS = {  # name: (description, the systems it names, entry points, [(id, type, path in shop_db)])
    "Orders": ("Loads the orders of the shop every night and hands the ready ones to the warehouse.", [("ORDS", "processing"), ("WHSE", "target")], ["job:Orders Nightly"],
               [("table:Shop.dbo.orders", "table", "Shop/Tables/orders.sql"), ("sp:Shop.dbo.load_orders", "sp", "Shop/Procs/load_orders.sql"), ("job:Orders Nightly", "job", "jobs/nightly.sql")]),
    "Sales": ("Keeps the customers of the shop.", [], [], [("table:Shop.dbo.customers", "table", "Shop/Tables/customers.sql")]),
}


def sample_kb(root: Path) -> Path:
    """A whole small knowledge base under `root`: two repositories, the domains `Orders` (over two systems) and `Sales` (no system named), the pipeline `shop-release` in `cicd/`,
    the systems `ORDS` and `WHSE` in `systems/` ([systems.md](../contracts/kb/systems.md)), and the connections they name. `harness kb check` passes on it. Returns the knowledge base folder."""
    repos = root / "repos"
    shop = make_repo(repos / "shop_db", {"Shop/Tables/orders.sql": "t", "Shop/Tables/customers.sql": "t", "Shop/Procs/load_orders.sql": "p", "jobs/nightly.sql": "j", "docs/a.md": "x"})
    make_repo(repos / "tools", {"run.py": "r", "sql/load.sql": "l"})
    commit = run_git(shop, "rev-parse", "HEAD").strip()
    policies = root / ".harness" / "policies"
    policies.mkdir(parents=True, exist_ok=True)
    (policies / "target.override.json").write_text(json.dumps({"repos_root": str(repos)}), encoding="utf-8")
    use_packs(root, "sqlserver", "winserver")
    (policies / "connections.company.json").write_text(json.dumps({"connections": SAMPLE_CONNECTIONS}), encoding="utf-8")
    kb = root / "knowledge-base"
    for name, (description, systems, entry_points, objects) in SAMPLE_DOMAINS.items():
        folder = kb / "domains" / name
        (folder / "objects").mkdir(parents=True)
        named = "".join(f"  - name: {code}\n    role: {role}\n    level: verified\n" for code, role in systems)
        (folder / "domain.yaml").write_text(f"schema_version: 1\ndomain: {name}\ndescription: {description}\nsources:\n  - repo: shop_db\n    branch: main\n    commit: {commit}\n"
                                            f"entry_points: {json.dumps(entry_points)}\n" + (f"systems:\n{named}" if named else ""), encoding="utf-8")
        (folder / "architecture.md").write_text(f"# {name}\n\n## Purpose\n\n{description}\n", encoding="utf-8")
        for kind in sorted({kind for _ident, kind, _path in objects}):
            (folder / "objects" / f"{kind}.md").write_text(f"# {kind}\n" + "".join(f"\n## {ident}\n\ntext\n" for ident, its, _path in objects if its == kind), encoding="utf-8")
        (folder / "objects" / "index.jsonl").write_text("".join(json.dumps({"id": ident, "type": kind, "repo": "shop_db", "sources": [{"path": path, "sha": ""}], "card": f"objects/{kind}.md#{ident}", "level": "verified"}) + "\n"
                                                                for ident, kind, path in objects), encoding="utf-8")
    cicd = kb / "cicd"
    pipe = cicd / "shop-release"
    pipe.mkdir(parents=True)
    (cicd / "_snapshots").mkdir()
    step = {"does": "x", "rerun": "unknown", "level": "inferred", "evidence": "its name"}
    taken = [{"n": n, "job": "J", "name": name, "on": True, "mark": "a"} for n, name in (("1", "Publish"), ("2", "Make jobs"))]
    files = {
        cicd / "index.jsonl": json.dumps({"pipeline": "shop-release", "what": "deploys the shop", "kind": "classic release", "definition": 7, "revision": 3, "repos": ["shop_db", "tools"],
                                          "stages": ["DEV", "IST", "PRD"], "card": "shop-release/pipeline.md"}) + "\n",
        cicd / "shared.jsonl": "",
        pipe / "pipeline.json": json.dumps({"definition": 7, "revision": 3, "artifacts": [{"alias": "_shop", "built_by": "shop-ci", "packs": [{"file": "drop/Shop.dacpac", "from": ["shop_db/Shop/**"]}]}, {"alias": "_tools", "repo": "tools"}],
                                            "stages": [{"name": "DEV", "starts": "now", "servers": ["ORDSDEV01"], "servers_from": "variable SqlServer", "steps": "own"},
                                                       {"name": "IST", "starts": "after DEV", "servers": ["ORDSIST01"], "servers_from": "variable SqlServer", "steps": "same as DEV"},
                                                       {"name": "PRD", "starts": "after IST", "servers": ["ORDSPRD01"], "servers_from": "said by the person who runs it", "steps": "same as IST"}],
                                            "uses": [], "variables": [], "secrets": []}),
        pipe / "steps.jsonl": "".join(json.dumps(row) + "\n" for row in ({"stage": "DEV", "n": "1", "step": "Publish", **step, "deploys": ["_shop/drop/Shop.dacpac"]},
                                                                         {"stage": "DEV", "n": "2", "step": "Make jobs", **step, "deploys": ["shop_db/jobs/*.sql"]})),
        pipe / "pipeline.md": "# shop-release\n\nDeploys the shop.\n\n## When you change something\n\n- A table: nothing.\n\n## Traps\n\nNothing known.\n\n## Not known\n\nNothing known.\n",
        cicd / "_snapshots" / "shop-release.json": json.dumps({"definition": 7, "revision": 3, "stages": {name: {"steps": taken} for name in ("DEV", "IST", "PRD")}}),
    }
    for path, text in files.items():
        path.write_text(text, encoding="utf-8")
    for folder, facts in SAMPLE_SYSTEMS.items():
        (kb / "systems" / folder).mkdir(parents=True)
        (kb / "systems" / folder / "system.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
        (kb / "systems" / folder / "system.md").write_text(SAMPLE_SYSTEM_PAGE.format(code=facts["code"], name=facts["name"]), encoding="utf-8")
    return kb
