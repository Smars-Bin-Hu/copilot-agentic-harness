# Test guide: <task name>

Change under test: <one line>, branch `<branch>` of `<repository>`, written back by task `<development task>` ([CHANGES.diff](.workspace/sandbox/tasks/<development task>/CHANGES.diff)). DEV is not here unless the user asked: what the development task ran there is in [its runs](.workspace/sandbox/tasks/<development task>/RUNS/DEV/).

## <IST>

**Known about this environment**: <what the user, a connection or a domain skill says; UNKNOWN for the rest>

### Before you start

- <what must be deployed, loaded or switched on; exact name or command>

### Cases

1. **<name: what it shows>** (main)

   ```
   <the exact command, job or query, whole>
   ```

   - Expect: <a number, a row count, a state, a file>
2. **<name>** (regression)
   ...
3. **<name>** (failure)
   ...

A case the agent cannot run has, under its name, the line `- Run by: you (<why>; bring back: <the output as text, a screenshot>)`.

### Clean up

- <how to put the environment back, or "nothing to clean up">

## Not tested

- <a case thought of and left out>: <why>
- <a case the user dropped>: skipped, the user said so<: their reason>

## Optional: <UAT>

The users' own test. The task does not wait for it. To have its results judged, tell the agent.
