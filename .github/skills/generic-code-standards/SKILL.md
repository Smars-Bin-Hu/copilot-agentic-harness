---
name: generic-code-standards
description: 'Check the code of a task against every rule of the company''s standards, give each a verdict, and fix what does not comply. The rules are in <knowledge base>/company/standards/*.md; this skill only reads them (generic-build-company-standards writes them). Use when the code of a task is written, before its promote dry run (which needs it when there are rules), or when the user asks to check code style, naming or conventions. Keywords: code standards, coding conventions, style check, lint, naming rules, comply with the rules.'
type: workflow
specificTo: generic
board-opens: reply
board-place: task
board-label: 'Check code standards'
board-group: task
board-order: 5
---

# Check the code against the company's standards

The company writes its standards once, in a few files (code, one per language, where files go, testing, deployment). This skill goes through them rule by rule on the code a task produced, fixes what does not comply, and leaves a verdict for every rule. It reads code; running it on DEV is the self-test, another thing.

**Who starts it: you, without asking.** When there are rules, `task promote --dry-run` of a `dev` or `fix` task makes no plan without a verdict for every rule, not older than the code.

## When to Use This Skill

- The code of a `dev` or `fix` task is written: before the self-test on DEV (a fix here changes the code, and the self-test must show that code), `task diff` and the promote dry run.
- The dry run stopped with "The code standards come first".
- The user asks to check or fix style, naming or conventions of some code.

## Prerequisites

- The standards are every `.md` file directly in `<knowledge base>/company/standards/` that holds a rule; when there is none, `.harness/standards/code-standards.md`. `harness doctor` names the place in use and counts the rules. One `###` heading per rule, with `Applies to`, `Rule`, `Check`, `Fix`, `Severity`. If there is no rule, say that nothing is plugged in, name the place, and stop. Do not make rules up.
- To fix files, the plan is approved (`DEV/` is writable). Before that, only report.

## Step-by-Step Workflows

1. **Read every standards file.** Read linked files only for the rules that apply to the files in scope.
2. **Find the files in scope**: the files under the task's `DEV/` that were added, changed or marked to be deleted (`harness task diff` lists them; `ls` shows the rest). Match each rule's `Applies to` against them. A user who names other files adds them, to be read only.
3. **Go through every rule, one by one.**
   - `Check` is a command: run it as written on the files in scope (replace `{file}`), grouping files into one call where the tool allows. If the tool is not installed, say so and treat the rule as `read`.
   - `read`: read each file in scope against the rule.
   - **A rule may be about a file the task did not change** (a project file, a list, a deployment script): read that file too, where it is in the repository (no fetch: it is not changed). What is missing there is a fail of this task.
4. **Fix.** Apply `auto` fixes. For `manual` ones, fix those where the answer is clear and stays inside the approved plan, from the rule's template when it links one. Ask the user about the rest (a worker, or a run of autorun: hand back a `QUESTION:`). To change a file the task has not fetched, `harness task fetch` it first. Change only what breaks a rule.
5. **Check the changed files again**, against every rule that applies to them. Up to two rounds.
6. **Write `STANDARDS-CHECK.md`** at the root of the task folder from [standards-check.md](./templates/standards-check.md), after the last change of the code: one row per rule of every file, in their order.
   - The rule: its id (`R7`), or its whole title when it has no id.
   - The result: `pass`, `fail` or `not applicable`, as the code is now. What was fixed is a `pass`.
   - The evidence: the file and line you looked at. For `fail`, what is wrong and why it stays; for `not applicable`, why.
7. **Tell the user** the counts (pass, fail, not applicable), what you fixed, and every rule that still fails. Then run the self-test, `task diff` and the dry run.

## Gotchas

- **A verdict needs a look.** Do not fill a row from memory or from what the plan says. A rule you could not check is a `fail` that says so, never a `pass`.
- **Any later change of `DEV/` makes the table old**, a fix after a failed check too: check the rules again, save the table again.
- **With independent checks on, the reviewer judges the same rules itself** and takes your table as a claim. With them off, your own check is enough; do not suggest switching them on.
- **Minimal changes.** Fix the lines that break a rule. Do not reformat a file, rename things the rule does not name, or tidy what you were not asked to.
- **Old code is noted, not fixed.** A finding in lines the task did not change goes under "Existing" in the report, and stays; it does not make the rule a `fail`. Rewriting old code hides the real change in the diff and breaks what the plan covered.
- **Only the rules in the files.** "I would write it differently" is not a standard. Put such a thought in the report as a suggestion, marked as yours.
- **`must` is fixed; `should` is reported**, as a `fail` with its reason. Fix a `should` only when the user says so.
- **The standards are read only here.** If a rule looks wrong or two rules clash, say so and ask; a change goes through `generic-build-company-standards`, in a task of its own.
- **A `Check` command comes from a file a person wrote; run it as written, on the files in scope only.** Never with elevated rights. If it would delete or overwrite something outside `DEV/`, do not run it, and tell the user.
- **A fix that goes beyond the approved plan needs the plan to change first.** Say so, and stop at that finding.

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `harness doctor` says a rule lacks a field | The check needs `Applies to` and `Rule`. Tell the user which rules |
| A rule applies to a file type the task has no files of | Its row says `not applicable`, with the reason |
| The dry run says a rule has no verdict, and the row is there | The first cell is not the id or the whole title, the result is another word, or the evidence is empty |
