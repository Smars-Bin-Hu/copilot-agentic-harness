---
name: ado-pr
description: 'Open, read, update, comment on, link and merge Azure DevOps pull requests with the ado program: list the pull requests of a repository, read one with its reviewers and comments, open one after a promote pushed a feature branch, link it to the work item, ask to merge it. Use when the user asks to open a pull request, to see the state of one, or to merge one. Keywords: pull request, PR, merge, feature branch, promote, reviewer, complete, target branch.'
type: unit
specificTo: generic
---

# Azure DevOps pull requests with `ado pr`

Find the connection first: `harness connections find <words>` (system and environment). If two fit, ask the user which; never guess.

**Do not use `az repos pr`, `az rest` or `curl` for a pull request**: use `ado pr`. It knows the addresses and the versions, and it has no option that skips the branch policies.

## When to Use This Skill

- A promote pushed a feature branch and the user wants the pull request.
- The harness says, after a promote, that the person ticked **Open a pull request** and names this skill. It gives the branch, the base branch (`base_ref`), the remote and the task's linked items.
- The user asks which pull requests are open, what a pull request says, who reviewed it, or whether it can merge.
- The user asks to merge one.

## Step-by-Step Workflows

**Read** (runs without asking):

```
ado pr list --repo orders [--status all] [--target main]     the pull requests (active by default)
ado pr show 12                                               branches, reviewers and votes, work items, the latest comments
ado pr reviewers --repo orders                               the team's approvers (knowledge base file company/tools/ado/pr-reviewers.json) and whether a work item is needed
ado pr defaults --repo orders --target main                  what a pull request into that branch needs: from the branch policies when they can be read
```

**Asked by the harness after a promote.** The person ticked **Open a pull request** when they approved the promote, so the pull request itself is asked for; its details are not. Before step 1 below, ask the person once with the ask_user tool, in one question with these defaults filled in, and take their answer:
- the target branch: default the `base_ref` the harness gave (often `main`);
- the approvers: those `ado pr reviewers --repo <repo>` lists; when it lists none, ask who should approve;
- the work item: default the task's linked `ado:` item the harness gave; when the task has none, ask for one.
Then go on with step 1. The create is still held for the person's approval.

**Open a pull request after a promote.** The branch is on the server (the promote pushed it). Have a task with the work item linked (`harness task link add --task <task> ado:<id>`): `--work-item` of a write is refused when the task is not linked to it.

1. `ado pr list --repo <repo> --target <target>`: if one from the same branch is open, tell the user and stop; the server refuses a second one. Then `ado pr reviewers --repo <repo>` and `ado pr defaults --repo <repo> --target <target>`.
2. Write the description in a file of the task folder, `OUT/ado/pr/<yyyymmdd-hhmmss>-description.md` (the time from `date +%Y%m%d-%H%M%S`; one new file per pull request): what changed, why, how it was tested and what came back, the work item. Short bullets, in words a reviewer outside the harness knows: no evidence ids (`E1`), no `R1` or `T1`, no path of the task folder. The path is from the repository root: `.workspace/sandbox/tasks/<task>/OUT/ado/pr/<name>`.
3. `ado pr create --repo orders --source feature/late-files --target main --title "<what it does>" --description-file <that file> --work-item <id> --required-reviewer "Lee, Morgan" --reviewer "Ortiz, Sam"`. **Always link the task's work item** (`--work-item`): many repositories refuse a pull request without one. **Never invent an approver, and none is added for you**: the approval card shows exactly the reviewers on the command. When `ado pr reviewers --repo <repo>` lists approvers (the knowledge base file `company/tools/ado/pr-reviewers.json`), pass every one with `--reviewer "<displayName>"`, or `--required-reviewer "<displayName>"` for one it marks required; a create without them is refused before anything is sent. When no approver is listed and the repository needs one (`ado pr defaults`), ask the person who should approve with the ask_user tool, and pass their answer with `--reviewer <name or email>`; do not edit the file. When nothing lists or needs a reviewer, leave `--reviewer` out. Add `--draft` when the user wants a look first. The target is the branch the user named, never one you pick.
4. The gate holds it: do as the hold says (tell the user which branches and title wait, wait for the answer, and once it is approved run the line the wait gives you, `harness run <handle>`, alone).

**Other writes** (each is held the same way):

```
ado pr update 12 --title "..." --description-file <file> --ready      (--draft makes it a draft; --reviewer / --required-reviewer <name or email>)
ado pr comment 12 --text "line one\nline two"                         or --file <file>; --thread N replies in a thread
ado pr link 12 --work-item 300105                                     the pull request shows on the work item
```

**Merge.** `ado pr complete 12 --target main [--merge-type squash] [--delete-source]`. Only when the user asked for the merge in this task. The person approves it on the board: the card names the target branch and says that merging into it runs its pipeline. `--target` must be the branch the pull request merges into (`ado pr show 12` says); `ado` refuses a different one. After the approval, run the line the wait gives you, `harness run <handle>`, alone; then `ado runs <pipeline> --branch <target>` to watch the pipeline the merge started.

## Gotchas

- **There is no way around the branch policies.** If the merge is refused (reviewers, build validation, conflicts), say what the server said and stop: the policies are the team's. Do not look for another route (`az repos pr update`, `az rest`, `curl`): they are held or refused too.
- A draft cannot be completed: `ado pr update 12 --ready` first (also held).
- Merging into the main branch runs its pipeline, which may deploy: never ask for a merge the user did not ask for, and never batch it with other writes.
- `--text` and `--description`: `\n` is a line break, `\\` one backslash, any other backslash stays; a long text, a path or a pattern goes in a file.
- `ado: … 401 …`: ask the user to press **Sign in** (or set the token) for the connection in Get ready, Tools, Connections. Do not run `az login` yourself.
