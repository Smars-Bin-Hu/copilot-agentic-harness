# Home of the super agent

This folder is what the super agent knows about you and your work. It is made as you use the board. It is not in git. Copy it whole to take it to another copy of the harness (`harness reinstall` does it).

## Files you may edit by hand

- `INSTRUCTIONS.md`: the house rules. One short rule per line.
- `memory/fact-*.md`: one fact each.
- `skills/<name>/SKILL.md` and `skills/<name>/template.md`: how it does one kind of thing, and the text it sends to a task.
- `orders.md`: long-term rules in your own words. Nothing runs it yet.

The agent edits the four kinds of file above too, and tells you in the chat when it does. If you change one of them yourself, the chat says so and lets you put the old text back.

## Files code owns

Do not edit the rest: `home.json`, `settings.json`, `MEMORY.md`, `memory/names.json`, `memory/archive/`, `skills/*/steps.json`, `loops.json` and `journal/`. The board reads them and acts on them. A change made outside the board is not trusted: names are forgotten and steps go back to trial.

The folder holds no absolute path, no machine name and no chat id.
