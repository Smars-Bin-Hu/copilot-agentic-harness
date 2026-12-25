# Copilot instructions

The core rules are in [AGENTS.md](../AGENTS.md). This file adds what applies while you run.

- At the top of every user prompt a hook injects the current session id and the rules. Do as they say.
- For a task of a domain, read the knowledge base before the code, and note knowledge the code shows to be wrong, stale or missing: [knowledgebase.instructions.md](instructions/knowledgebase.instructions.md). The instructions there apply to every read of the knowledge base, not only to edits of its files.
- A question about a pipeline or a release (how a file or an object gets to an environment, what a step does, whether it may run again): run `harness kb cicd` first. It says what was learned, per pipeline, step or object; the CI system has the live state.
- A question about where something runs (a server, an environment, a port, how to get in): run `harness kb system <code>`, with the code the sheet of the domain names (`harness kb domain <domain>`; `harness task set-domain` answers with the same sheet). Do not search the knowledge base files for it. It says what was learned of the structure; what a server holds right now is read through a connection.

## After a hook refuses

- Do the next step the refusal gives.
- Do not retry the same call, and do not look for a way around it (a terminal command in place of the refused write, or a change to a state file).
- When the reason does not make the next step clear, stop and ask the user.
- When the reason says to stop retrying, stop at once and tell the user what stopped you.
- When a terminal command needs the user to confirm, wait for the user to decide. Do not get around it with another command.

## Approvals

- The user approves a plan, confirms a requirement, approves a promote and decides on a held call to an outside system on the board. Do not tell the user to run a command for it, and do not describe where to press.

## git commands

- Read-only git commands (`status`, `diff`, `log`, `show`, `branch`, `fetch`) run directly.
- A git command that changes the repository (`pull`, `merge`, `rebase`, `checkout`, `commit`, `git push` of a named branch that is not protected) waits for the user's approval. The refusal gives you a handle and says how to wait for the approval: do that. You cannot approve it yourself.
- A push to a protected branch (`main`, `master`, `develop`, `release/*` by default), any force, tags, deletes, `gh pr`, `reset --hard`, `clean` and `branch -D` can never be approved and get no card: read the reason and push your own branch with `git push origin <branch>` instead.
- Do not write anything into a `.git` folder.
