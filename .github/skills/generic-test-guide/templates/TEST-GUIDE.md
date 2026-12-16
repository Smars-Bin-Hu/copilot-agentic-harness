# Test guide: <task name>

Written for: <user name>. Change under test: <one line>, branch `<branch>` of `<repository>`, written back by task `<development task>` ([REQ.md](.workspace/sandbox/tasks/<development task>/REQ.md), [CHANGES.diff](.workspace/sandbox/tasks/<development task>/CHANGES.diff)).

Environment: IST, the first after DEV. DEV is not in this guide, unless the user asked to test it again (then `## DEV` comes first and this sentence goes): what the development task ran there is in its plan's line `Self-test on DEV:` and [its runs](.workspace/sandbox/tasks/<development task>/RUNS/DEV/). Send the results back in VS Code; the list "Send back" says what.

## <IST>

Runner: <agent | person>

**Known about this environment**: <what the user, a connection or a domain skill says; UNKNOWN for the rest>

### Before you start

- <what must be deployed, loaded or switched on; exact name or command>

### Steps

1. <one action, in words>

   ```
   <the exact command, job or query: copied whole from here>
   ```

   - Expect: <a number, a row count, a state, a file>
2. ...

### Pass when

- [ ] <criterion with a number or an observable fact>
- [ ] ...

### Fail or unclear

- <what a wrong result looks like, and what to capture before you touch anything>

### Clean up

- <how to put the environment back, or "nothing to clean up">

### Send back

- <output of step N, copied as text, and a screenshot of it: paste it into the chat>
- <the numbers asked for above>
- <anything unexpected, even if it looks harmless>

## Optional: <UAT>

The users' own test. Run it if you want: the task does not wait for it. To have its results judged, tell the agent; it makes this section a step of the task first.

(same sections as above, without `Runner:`)
