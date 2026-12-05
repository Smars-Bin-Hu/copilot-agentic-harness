# 8. Permissions and sandbox

## In one sentence

Permissions in this repository rest on two things: the **deny** of a hook (hard), and a person typing a confirmation code on the task page (the agent cannot get around it). The platform's own "ask first" does not count as a limit.

## Chunks

### 8.1 Why "asking" is not a limit

Copilot's approval rules go no further than "ask the user". But:

- With the permission set to **Allow all**, no box pops up, and the action just runs.
- After one click on **Allow in this Session**, the same session is not asked again.
- Under **Autopilot** the box pops up as usual, but the person is often not there.

Only **deny works in every mode** (default, Allow all, Autopilot; measured). So what must hold uses deny. The "needs confirmation" of the gate (`terminal.ask`) is only a reminder.

### 8.2 Why a person approves, and where

A pop-up can be switched off with "allow for this session". A code a person types cannot:

- It is typed on the task page of the board, in a browser that was paired with the board program. (A person may also type it in a real terminal; a pipe or a script will not do.) A held call is a card there: the agent gets a handle (`W-...`), never the code, and waits with `harness wait --approval <handle>` in the foreground. When an agent runs a command only a person may run, or sends a request to the board, the gate refuses; the refusal names the board button.
- The code is bound to the sha256 of the plan (or the command): if the plan changes after the approval, the approval ends.
- The content is read in the editor (plans and diffs are hard to read in a small box); the card shows the path and the code, and **View** opens the whole text.

When two held calls or more wait, the board gives one box with a tick for each and one code made from exactly the ticked calls; a script you did not view cannot be ticked, and the board checks it again (1.7.38). Every decision lands in the **Agent actions** tab at its time.

What only a person approves, on the task page: **Approve plan**, **Confirm requirement**, **Approve promote** and the card of a held call (each asks for a code; the agent never asks you to run a command for them); and **Recover the repository**, **More checks**, **Waive checks**, **Pause** and **Resume** (the last two need no code). `admin on` has no button: the person decides it in their own terminal, and the agent is told only that the person decides. The buttons have commands too (`task approve-plan`, `task confirm-req`, `task approve-promote`, `approve-action`, `approve-command`), which only a person at a terminal can run.

### 8.3 Grading by consequence

The harness does not guard by "how hard the task is". It guards by "how much a mistake costs", and code judges that from paths and commands:

| Consequence | Example | How it is guarded |
| --- | --- | --- |
| Read only | Q&A, looking things up in the knowledge base | Not stopped |
| Changes the task folder | Writing an RCA, a design, a plan | Not stopped |
| Changes a target repository | Code, the knowledge base | Only the task's `DEV/` can be written; the plan and the write-back need a person's approval |
| Touches git or production | Committing, pushing, changing branches | Reads pass; a change is a card a person approves; a push to a protected branch, a force push and the like are always refused |

### 8.4 git commands

The git guard is always on, in three tiers (1.9.4). **Pass**: reads (`status`, `diff`, `log` ...) and `git fetch`. **Card**: `pull`, `merge`, `rebase`, `checkout`, `commit`, and `push` of a named branch that is not protected: the command waits as a card on the task page, and the user approves it within a time limit. **Refused**, with no card: a push to a protected branch (`protected_branches` in `target.json`: `main`, `master`, `develop`, `release/*` by default), a force push, tags, a delete or mirror push, a push with no branch named, `gh pr`, `reset --hard`, `clean`, `branch -D`. The agent pushes its own branch and opens a pull request instead.

### 8.5 The gate is not a sandbox

The honest limits:

- The stop on the edit tools is hard.
- The gate guards against an agent's mistakes, not against an agent set on getting around it. The agent and the user are the same system user.
- **A terminal command is not limited to the task folder** (the person decided to keep it so in 1.9.4). The gate refuses a write to a guardrail file or `.git`, and holds what an outside system or git would change; other files a command may write.
- Terminal commands are judged by reading the text of the command. It can see: a write that spells out the path, and a write by a relative path after a `cd`. It cannot see: a path built from variables, or a script written first and then run.
- The approval records are kept in the task's `.task/`, so in theory a spelling it cannot see could forge an approval.
- The reviewer has no edit tools but has a terminal.
- "The task folder is the sandbox" is held by gate rules, not by isolation at the level of the operating system.

For strong isolation, use the operating system or a container (devcontainer). That is beyond the harness.

### 8.6 Admin mode: rights that follow the session

Extending the harness means changing guardrails. A hook cannot see which agent is the current one, so the ground for handing over rights is the admin switch in the session state:

```text
harness admin on --session-id <id>   # the user, in the terminal, typing a code
harness admin off --session-id <id>
harness admin status
```

In admin mode: guardrails can be changed, `.harness/runtime/` stays locked; no task can be opened; no subagent can be called; the log has `admin: true`. Admin can change the engine, so its floor is not hard: switch it off when done, and read the diff of the changes with git.

### 8.7 The special protection of target repositories

The harness leaves your working tree, your current branch and your existing commits alone: it reads the local main with `git`, and after the changes it writes the files on a **new branch** and **does not commit**. When something goes wrong, recover with `task recover` or with git commands.

### 8.8 The board can speak to the chat, and only you can press it

The served board wakes the agent with a "go on" message when you confirm the requirement, approve the plan or approve the write-back (no second click; when the chat cannot take it, the button **Send to agent** stays), and can steer or stop a working agent, allow a command and answer a question. Each is a request from your paired browser; no command and no agent can make it, and the gate refuses an agent that tries. The board sends only when it is sure which chat is the task's and the chat is in the right state; otherwise it says why and gives you the text to paste. A chat made from the board lets every tool run by default, so the gate is then the only brake. The gate review in the task report shows what it blocked, and you judge each block.

## Hands on

- Read `terminal` and `git` in `.harness/policies/gate.json`.
- Run `harness admin status`.
- (Do not run approval commands in a demonstration.)

## Where to look

- The parts of [02-features.md](../../../../docs/02-features.md) about the gate, git commands and admin
- `.harness/engine/core/approval.py` (how the terminal approval is built)

## Common questions

- **"Can the agent approve itself?"** No. The approval is a code a person types, on the paired task page (or in a real terminal). The gate also refuses when an agent runs the commands or sends a request to the board.
- **"Does Autopilot get around it?"** A deny is not got around. Only the "needs confirmation" kind is.
