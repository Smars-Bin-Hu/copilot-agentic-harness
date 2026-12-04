# Copilot instructions

The core rules are in [AGENTS.md](../AGENTS.md). This file adds what applies while you run.

- At the top of every user prompt a hook injects the current session id and the rules. Do as they say.
- For a task of a domain, read the knowledge base before the code, and note knowledge the code shows to be wrong, stale or missing: [knowledgebase.instructions.md](instructions/knowledgebase.instructions.md). The instructions there apply to every read of the knowledge base, not only to edits of its files.

## After a hook refuses

- Do the next step the refusal gives.
- Do not retry the same call, and do not look for a way around it (a terminal command in place of the refused write, or a change to a state file).
- When the reason does not make the next step clear, stop and ask the user.
- When the reason says to stop retrying, stop at once and tell the user what stopped you.
- When a terminal command needs the user to confirm, wait for the user to decide. Do not get around it with another command.

## Approvals

- The user approves a plan, confirms a requirement, approves a promote and decides on a held call to an outside system by pressing a button on the task page of the board. Say which button. Do not tell the user to run a command for it.

## git commands

- Read-only git commands (`status`, `diff`, `log`, `show`, `branch`, `fetch`) run directly. Other git commands are refused, and the reason has the whole command and a code.
- Tell the user the whole command and the code, and ask the user to run `approve-command` in their own terminal. After the approval, run the same command once more. You cannot approve it yourself.
- `git push` of a named branch that is not protected gets a code like any write. A push to a protected branch (`main`, `master`, `develop`, `release/*` by default), any force, tags, deletes, `gh pr`, `reset --hard`, `clean` and `branch -D` can never be approved and get no code: read the reason and push your own branch with `git push origin <branch>` instead.
- Do not write anything into a `.git` folder.
