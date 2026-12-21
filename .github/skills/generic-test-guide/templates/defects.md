# Defects: <task name>

One section for each defect, in this form. The heading is read by the harness: keep it exactly, and write **`[open]`** always. `harness task defects sync` changes it to `[fixed]` when the results of the environment say PASS; do not change it yourself.

## D1 [open] <environment>: <what failed, in one line>

- Case: <the case of TEST-GUIDE.md and what it expected>
- Evidence: <the quote or number from `TEST/results-<environment>.md`, with the run>
- Cause (a guess): <what you think, marked as a guess>
- Where to fix: <the development task and the file, when known>
