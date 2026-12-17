---
name: generic-build-company-standards
description: 'Turn what the user says into rules of the company standards: coding rules per language, where files go, deployment steps, and checks for mistakes an agent made. Writes them into <knowledge base>/company/standards/ through a kb task; also reviews the standards for repeats and contradictions. Use when the user says "add this to our standards", "the agent forgot this again, make it a check", "write our SQL standards", or "clean up the standards". Checking code against them is generic-code-standards. Keywords: company standards, coding rules, checklist, lessons, conventions.'
type: workflow
specificTo: generic
board-opens: task
board-place: kb
board-kind: kb
board-label: 'Add or review company standards'
board-group: kb
board-order: 14
board-step: keep
---

# Build the company's standards

The company keeps its standards as rules in a few files. `generic-code-standards` goes through every rule before the promote of a `dev` or `fix` task, so a rule added here is checked from the next task on. This skill writes the rules from what the user says, and keeps them few and true.

**Who starts it: you, when the user asks for a rule or a review.** When a task showed a mistake that a check would have caught, offer it in one line; go on only after a yes.

## When to Use This Skill

- The user describes a rule, a convention or a check in their own words.
- An agent missed something in development, testing or deployment, and the user wants it checked from now on.
- The user asks to review, shorten or clean up the standards.

## Prerequisites

- A task of kind `kb` ([harness-my-task](../harness-my-task/SKILL.md)): the files are in the knowledge base and change only through its plan and promote. In a task of another kind, propose a `kb` task with the user's words ([harness-who-does-it](../harness-who-does-it/SKILL.md), section D).

## The files

Every `.md` file directly in `<knowledge base>/company/standards/` that holds a rule is read. One file per area; make a file when its first rule comes, not before.

| File | Holds | Ids |
| --- | --- | --- |
| `code-standards.md` | What holds for any language | `R1` |
| `sql.md`, `python.md` ... | One language | `SQL1`, `PY1` |
| `repository.md` | Where files go, what must be registered where | `REPO1` |
| `testing.md` | What a test or its record must have | `TEST1` |
| `deployment.md` | What a release needs | `DEP1` |

Templates and long examples go in `company/standards/templates/`, linked from the rule. They are not read as rules.

## Add a rule

1. **Read all the standards files first.** When a rule says nearly the same, change that one. When one says the opposite, show the user both and ask which holds.
2. **Write the rule** from [standard.md](./templates/standard.md): the user's meaning, nothing of your own added. Look in the target repository for the real file names, and for one good example.
   - `Applies to` and `Rule` stay in English as field names: the harness finds rules by them. The text follows the language of the file.
   - **It must be checkable from files**: someone who reads the code can say pass or fail. "Deploy carefully" is no rule; "a new `.sql` file has a line in its project file" is.
   - The next free number of the file's ids. An id is never used for another rule later.
3. **From a mistake: write the check, not the story.** The rule says what must be true; `Why` says in one line what went wrong. Make it as wide as the cause, not as narrow as the case: "every new `.sql` file", not "the view of last week". There is no list of lessons beside the rules.
4. **Put it in the right file**, and say in the plan which rule goes where, with its full text, so the user approves the words.
5. **Try it** on one piece of code that should pass and, when there is one, on the code that went wrong. A rule that does not catch its own mistake is written again. `Applies to` covers the good example too.
6. **Finish the `kb` task** as `harness-my-task` says. Tell the user: the rules added or changed, how many rules there are in all, and the `Last reviewed` date of the file.

Something that cannot be checked from files (how to work, what to ask first) is no standard: it goes in `company/instructions/` or a skill. Say so and name the place.

## Review the standards

Do it when the user asks. Suggest it, in one line, when adding a rule shows a repeat or a contradiction, or when the files have grown long: every rule is read and answered before every promote, so each one costs time in every task.

1. Read all the files. List, with the ids: rules that say the same; rules that contradict each other; rules whose file, tool or folder is no longer there; rules nobody can check; rules a command could check in place of reading.
2. Propose for each: merge, reword, remove or keep, with the reason. **The user decides**; remove nothing they did not name.
3. Write the result in the same `kb` task and set `Last reviewed` in every file you went through.

## Gotchas

- **One rule, one check.** Two things joined with "and" are two rules, or a fail does not say which.
- **`must` only for what breaks something.** Taste is `should`, or is left out.
- **No rule for what a linter already stops** in the build, and none for what any engineer does anyway.
- **No names of people or customers, no values from data, no secrets** in a rule or an example.
- **A standards file outside the knowledge base** (`.harness/standards/code-standards.md`) is read only when `company/standards/` has no rule. Do not write there; tell the user when rules are left in it, because the first rule in the knowledge base takes it out of use.

## Troubleshooting

| Issue | Solution |
| --- | --- |
| A new rule is not counted by `harness doctor` | The file is in a subfolder, the heading is not `###`, or the rule is inside a comment or a code fence |
| `harness doctor` says an id is used twice | Give the newer rule the next free number |
| No target repository is the knowledge base | The rules cannot be promoted. Tell the user; write them in the task folder meanwhile |
