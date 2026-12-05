# What it waits for

The `waiting_why` of each task in `harness task list`, and what the user should do next. Each next step is a button on the task page (the board names it). The commands in brackets do the same in a terminal; only the user can run them, so do not ask the user to type one.

| `waiting_why` | What the board says | Meaning | The user's next step |
| --- | --- | --- | --- |
| `recover` | the promote failed halfway and waits for you to recover | The write-back failed partway, and the target repository may be half written | **Recover the repository** (`harness task recover --task <task name>`) |
| `promote` | the write-back waits for your approval | The write-back plan (dry run) is made | Read `PROMOTE-PLAN.diff` in the task folder first, then **Approve promote** (`harness task approve-promote --task <task name>`) |
| `plan` | the plan waits for your approval | `PLAN.md` is written, or it changed after the approval | Read `PLAN.md` first, then **Approve plan** (`harness task approve-plan --task <task name>`) |
| `review` | the checks are used up and wait for your decision | The independent checks did not reach enough passes, and they are used up | Read the last `REVIEW/round-NNN/verdict.md`, then pick **More checks** (`harness task review extend --checks 2`) or **Waive checks** (`harness task review waive`) |
| `autorun` | autorun stopped and waits for you (the reason is in brackets) | The task had autorun on, and it stopped by the facts: done, the Credits limit, an integrity problem, relay errors, the person stopped it, or the agent said going on would do harm; or the run did all it could and waits in `questions` | Read the reason in the brackets. If it is done, read the write-back plan; if questions wait, answer them all (the board, or `harness task autorun answer`) and the run goes on by itself; to start it again after a stop: the Subagents window, or `harness task autorun on` with the three picks |
| `stopped` | the agent stopped and waits for you | The agent of that session has finished speaking; it is the user's turn | Go back to that session and read what it said. If the task is done, press **Accept and close** on the task page |
| empty, `state` `working` | working | A session holds the task and made a hook call in the last 5 minutes | Nothing to do |
| empty, `state` `quiet` | quiet | A session holds the task, but 5 minutes with no call and no stop: a long step is running, or the window was closed | If the window is closed, open a session and name the task |
| empty, `state` `unheld` | no session | Open, nothing waits for the user, and no session holds it (the session moved on to another task, or its state file is gone) | Open a session and ask for the task by name, or close it |
| empty, with a value in `paused_since` | paused | The user ran `task pause` and leaves it for now | Do not push. When the user wants to go on: **Resume** on the task page, or a prompt in its session |

The board texts above are the English ones; with `language` set to `zh` the board shows them in Chinese.

## Order

- Tasks waiting for the user come first, the largest `waited_s` on top.
- When several of the reasons above hold at once, only the one that blocks most is reported, in the order of the table from the top.

## Which to look at first

1. One with `recover` first of all: the repository may be half written.
2. The one that has waited longest.
3. `stopped` ones last: mostly the agent has just finished answering.
