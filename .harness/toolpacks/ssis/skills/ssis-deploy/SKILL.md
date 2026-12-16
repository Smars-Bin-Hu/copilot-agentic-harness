---
name: ssis-deploy
description: 'Deploy an SSIS project to the SSIS catalog (SSISDB) of a DEV SQL Server, after a change to a .dtsx package, with one command: `ssis deploy`. It builds the whole project into an .ispac and deploys it, as the right-click Deploy of Visual Studio does, then shows the versions and the call that rolls back. QAT and PROD are the person''s. Keywords: SSIS, dtsx, dtproj, ispac, SSISDB, deploy the package, deploy the SSIS project, Integration Services.'
type: unit
specificTo: generic
---

# SSIS: deploy a project to DEV

`ssis deploy` does what a person does with Visual Studio's right-click Deploy: it builds the whole project (its default configuration) into an `.ispac`, deploys it to the SSIS catalog of a SQL Server connection, and reads back what landed.

## When to Use This Skill

- You changed a `.dtsx` (or the `.dtproj`, a connection manager, a parameter) and the change must run on DEV.
- The user says "deploy the package", "deploy the SSIS project", "push the dtsx to DEV".
- Not to run the package: that is the `sqlserver` pack's `sqlcmd` (`SSISDB.catalog.create_execution` and `catalog.start_execution`), after the deploy.

## Step-by-Step Workflows

1. **Find the connection and the place.** `harness connections find <words>` lists the SQL Server connections with their environment; take the DEV one (if two fit, ask the user which). Its server is `<host>,<port>`, as in its `sqlcmd` line. The project name in SSISDB is normally the `.dtproj` file's name. The SSISDB folder is the one the project is deployed in now: the knowledge base names it when it is written down (`harness kb show <project>`); otherwise ask the user. Never guess a folder.
2. **Deploy**, one command, from the repository root:

   ```
   ssis deploy --server <host>,<port> --project <path/to/Project.dtproj> --to /SSISDB/<folder>/<project>
   ```

   The whole project is deployed, never one package alone. On DEV and IST the gate holds it on a card until the user approves it, or runs it when the user opened that connection for the task. Do as the hold says. On QAT and PROD it is refused: the deploy there is the user's (`harness task handoff run --env <ENV> --what "deploy <project>"`), and stop.
3. **Read what it printed.** The last lines list the project's newest versions in SSISDB, the new one marked, and the one-line `sqlcmd` call that rolls back to the one before (none on a first deploy: there is nothing to go back to). Save the output whole in `RUNS/DEV/` and record it (`harness task run record --env DEV --run-by agent ...`).
4. **When a stage fails** (finding the tools, the build, the deploy, the read), the program prints the stage and the last lines of its log, and exits other than 0. Read the error and fix the cause; do not run it again unchanged. A build error is in the project (a package that does not validate, a missing reference); a deploy error is usually the folder (it must exist in SSISDB) or the account's rights.
5. **Roll back** only when the user asks: run the `sqlcmd` call the deploy printed (`EXEC SSISDB.catalog.restore_project ...`). It is held like any procedure.

## Notes

- `ssis --help` shows the options. The program finds `devenv.com` (Visual Studio with the SSIS extension) and `ISDeploymentWizard.exe` by itself; when it cannot, it says which, and the user sets the folder in Settings, Programs.
- Never call `ISDeploymentWizard`, `SSISDeploy`, `dtutil`, `devenv` or `catalog.deploy_project` yourself: the gate refuses the first four and points here. To check that the project builds, `ssis deploy` builds it first.
