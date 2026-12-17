# Code standards

This file ships empty. Better, write your company's standards in `<knowledge base>/company/standards/`: the rules there are used first, and this copy of the harness stays clean. There may be several files (`code-standards.md`, `sql.md`, `deployment.md`), and the skill `generic-build-company-standards` writes them from what you say. Or write them here, in this one file. The skill `generic-code-standards` checks the code of a task against every rule, fixes what does not comply, and leaves a verdict for each rule. With a rule here, a development or fix task gets no promote plan until that is done.

Only rules written as below are used. Anything in an HTML comment is ignored.

## How to write a rule

One rule, one `###` heading. Keep each rule short and checkable: a rule that says "write clean code" cannot be checked.

```markdown
### R1 Table names are lower snake case
- **Applies to**: `*.sql`
- **Rule**: Table and column names use lower_snake_case. No spaces, no quotes, no camelCase.
- **Check**: `sqlfluff lint {file} --rules CP02`   (or `read` when a person must read the code)
- **Fix**: auto   (or `manual`: a change that needs a decision)
- **Severity**: must   (or `should`)
- **Good**: `select order_id from sales.order_delay`
- **Bad**: `select OrderID from [Sales].[OrderDelay]`
```

- **Applies to**: file patterns the rule is for.
- **Rule**: may name a file the task itself does not change ("a new `.sql` file has a line in its project file"): the agent reads that file too.
- **Check**: a command that prints the problems (`{file}` stands for the file), or `read`. The command runs as written, on the files of the task only.
- **Fix**: `auto` when the change is mechanical and safe; `manual` when it needs a decision. The agent fixes `auto` rules and the clear `manual` ones; it asks about the rest.
- **Severity**: `must` is fixed; `should` is reported. A rule that still fails does not stop the promote: you are told before you approve it.
- **Why** (may be left out): what went wrong, when the rule comes from a mistake.
- A template or a longer example: a file of its own, linked from the rule.
- Start the heading with an id (`R1`, `SQL1`), each id once over all files.

Group rules under a `##` heading per language or area (SQL, Python, shell, configuration). Put long reasons and examples in other files in this folder and link them; the agent reads a linked file only when it needs it.

## Rules

<!-- Write your rules below this line. -->
