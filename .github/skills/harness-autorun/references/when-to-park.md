# When to park, and when to stop

A step you cannot settle is **parked**: mark it `[?]`, write the question into `QUESTIONS.md` (`took: none`; the line format is in [SKILL.md](../SKILL.md#c-park-do-not-stop)), and go on with the next step. The questions are asked together at the end, and the person answers them all at once. This is the normal way. Do not stop the run for it.

## Park the step

| Case | Example |
| --- | --- |
| A trade-off the plan does not cover and that changes the result | Both tables have the field, defined differently, and the plan does not say which to use |
| Information is missing, and a guess may be wrong | The knowledge base has no definition of this metric |
| A step cannot be done | The file to change does not exist in the target repository |
| The worker reports `took: none` | Park the step |
| The gate refuses a command only the user could approve | Not a stop and not a question. A hook writes `[held: ...]` with the reason, and parks the step when the worker's call ends with no `DONE:`. The worker finished the step another way: check and tick it. It replies `REFUSED:` only: write nothing, the step stays parked for the user. Go on |
| A worker call is refused because autorun is off | Do not park: stop at once and tell the user |
| A worker call fails twice | Mark `[?]` with the error as the question |
| The checks of a checkpoint are used up | The harness parks it and writes the question `(check N)`. Go on; do not check it again. The person's answer gives it more checks |
| You want to change `PLAN.md` | It is refused in autorun. Write the change as a question; mark the steps it touches `[?]` |
| A step needs a run outside the harness | `harness task handoff run` parks it with a question; go on |
| A step leans on a parked one | Do it, and end its line with `(needs: <n>)`. It is not parked. When step `<n>` is done or dropped, check this step against its result, fix it if needed, remove the note yourself and add one line to `LOG.md` |
| The person says a step is not needed | Only then: change its line to `- [-] <step> (dropped: <why>)`. Never drop a step by your own choice: park it with a question |

## Stop the run

Run this **only when going on would do harm**:

```bash
harness task autorun off --reason "<which step, why, what the user has to decide>"
```

| Case | Example |
| --- | --- |
| Going on would damage something | The next steps would overwrite work the user made |
| The plan itself is wrong in a way that harms | Following it would overwrite work or contradict the requirement. A plan that only needs a change is a question, not a stop |
| Something out of scope has to be touched | A git write command, a file outside the task |

Then tell the user in a sentence or two, and stop.

## Do not park or stop

| Case | What to do |
| --- | --- |
| A small implementation choice | The worker decides it and says so; the step's `LOG.md` line carries the decision and its reason |
| One tool call fails | The worker tries once more another way |
| The reviewer did not pass it, and the problem is clear | Send the findings to the worker. Do not fix them yourself |

## How to write a question or a reason

For the user who comes back: which step, why, and what they have to decide.

- Good: `Step 3: orders and orders_v2 both have updated_at, defined differently, and the plan does not say which to use.`
- Bad: `Ran into a problem`
