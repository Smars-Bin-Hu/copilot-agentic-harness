# ssis: the SSIS tool pack (0.1.1)

Deploys an SSIS project to the SSIS catalog (SSISDB) of a SQL Server, the way Visual Studio's right-click Deploy does, with one command the agent runs: `ssis deploy`. For teams whose SSIS is in maintenance (small `.dtsx` changes), so it does one thing.

## What is in it

- `toolpack.json`: the program `ssis` and its one command `deploy`; it needs `sqlcmd` (the read after the deploy).
- `bin/ssis`, `lib/ssis_deploy.py`: `ssis deploy --server <host,port> --project <task>/DEV/<repo>/<path>.dtproj --to /SSISDB/<folder>/<project>`. It deploys the project as the task has it: a git worktree of the target repository at the commit the task fetched from (`targets` of its `task.json`), in a temp folder, with the task's changed and new files of `DEV/<repo>/` over it and its deletes removed; the `.dtproj` need not be fetched. A path outside a task's `DEV/` is refused (it would deploy the repository without the task's changes). The build runs in the worktree, which is removed after, also after a failure. It finds `devenv.com` (Visual Studio with the SSIS extension) and `ISDeploymentWizard.exe` by itself (`vswhere` and the usual install folders; else Settings, Programs), builds the whole project in its default configuration into an `.ispac` (an `.ispac` the repository holds is removed first), runs `ISDeploymentWizard /Silent /ModelType:Project`, then reads `SSISDB.catalog.object_versions`: the newest versions, the new one marked, and the `sqlcmd` call that rolls back to the one before (`catalog.restore_project`). A stage that fails prints its name and the last lines of its log.
- `types/ssis.json`: no connection type of its own. `"uses": "sqlserver"` makes it ride on the connections of the `sqlserver` pack: the same server, Windows account and sign-in. For each such connection the gate has a system `<connection>__ssis`: a deploy names the connection's server with `--server` (read like `sqlcmd -S`: an address that is no connection is refused with `harness connections find`), is an `exec`, waits for the person on DEV and IST, and runs when the person opened that connection for the task. On QAT and PROD it is refused, also when a read-only connection there is opened for its reads.
- `rules.json`: `ssis-other`: `ISDeploymentWizard`, `SSISDeploy`, `dtutil` and `devenv` called directly are refused, and the agent is told to use `ssis deploy`. `devenv` too, because `devenv /Deploy` deploys to the server written in the project, which the gate cannot see; `ssis deploy` builds anyway. `catalog.deploy_project` through `sqlcmd` is a procedure the `sqlserver` type holds.
- `ssis` takes no abbreviated option and one `--server`: the gate reads `--server` as written, so the program must not read anything else as a server.
- `skills/ssis-deploy/`: when to deploy, the one command, reading the result, rolling back.

## To use it

1. Turn on both packs: `{"use": ["sqlserver", "ssis"]}` in `company/tools/packs.json`, and list the DEV SQL Server in `company/tools/connections.json` as a `sqlserver` connection.
2. The computer needs Visual Studio with SQL Server Integration Services Projects, and `ISDeploymentWizard.exe` (it comes with SSIS or SSMS).
3. The SSISDB folder must exist; the deploy makes or replaces the project in it. SSISDB keeps earlier versions, so a deploy can be rolled back.
