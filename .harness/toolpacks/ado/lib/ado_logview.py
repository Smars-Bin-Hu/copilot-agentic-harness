"""A long log made short enough to read, with nothing taken away in silence (smars-beta): used by `ado why` and `ado release-why`.

Which line is the error is for the reader to say: logs come from every language and tool, and a list of error words or of error formats is never whole. This file knows only three things,
and none of them is a language:

  repeats    lines that differ only in numbers, times or ids are one kind of line: the first and the last of a kind are shown, the rest counted
  the good   the log of the same step the last time it succeeded: a kind of line that is there too is background, a kind that is not is marked `+` and comes first
  ##[...]    the marks Azure DevOps itself puts into a log: `##[error]` says where it gave up (often only "exit code 1"), so the lines near it are kept

Every line keeps its number in the whole log. Where lines are left out, a line says which, how many, and why.
"""

import re

LINES, CHARS = 120, 16000  # what one log may take of the reader
HEAD, TAIL = 400, 300  # a long line keeps its two ends
NEAR = 2  # lines of context at each side of a line that counts

STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:?\d\d)? ?")  # Azure DevOps puts it before each line
COLOUR = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
IDS = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}|\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{7,64}\b|\d+")
MARK = "##[error]"


def clean(line: str) -> str:
    return COLOUR.sub("", STAMP.sub("", line)).rstrip()


def kind(line: str) -> str:
    """What is left of a line without its numbers, times, ids and spaces: two lines of one kind say the same thing about two things."""
    return " ".join(IDS.sub("#", line).split())


def short(line: str) -> str:
    if len(line) <= HEAD + TAIL + 40:
        return line
    return f"{line[:HEAD]} [... {len(line) - HEAD - TAIL} characters left out ...] {line[-TAIL:]}"


def ends_first(items: list) -> list:
    """The items from both ends inwards: first, last, second, last but one."""
    out, low, high = [], 0, len(items) - 1
    while low <= high:
        out.append(items[low])
        if high > low:
            out.append(items[high])
        low, high = low + 1, high - 1
    return out


def view(text: str, good: str = "", lines: int = LINES, chars: int = CHARS) -> dict:
    """{text, total, shown, over}: the log as the reader gets it; `good` is the log of the same step when it succeeded ("" when there is none); `over` counts the lines left out only because of the limit."""
    every = [clean(line) for line in text.splitlines()]
    total = len(every)
    kinds = [kind(line) for line in every]
    places: dict = {}
    for at, name in enumerate(kinds):
        places.setdefault(name, []).append(at)
    known = {kind(clean(line)) for line in good.splitlines()}
    blank = {at for at, name in enumerate(kinds) if not name}
    ends = {at for name, where in places.items() if name for at in (where[0], where[-1])}  # the first and the last of each kind
    marks = [at for at, line in enumerate(every) if line.startswith(MARK)]
    fresh = [at for at in sorted(ends) if kinds[at] not in known] if known else []

    wanted: list = []
    wanted += [at for at in ends_first([at for at in marks if at in ends])]
    if known:
        wanted += ends_first(fresh)
        wanted += [near for at in fresh for near in range(max(0, at - NEAR), min(total, at + NEAR + 1))]
        wanted += [near for at in marks[:1] + marks[-1:] for near in range(max(0, at - 10), min(total, at + NEAR + 1))]
        wanted += list(range(max(0, total - 5), total))
    else:
        kept = sorted(ends)
        before = [at for at in kept if marks and at < marks[0]][::-1]  # from the first mark backwards
        last, first = kept[::-1], kept
        for step in range(len(kept)):  # in turn: back from the mark, back from the end, and on from the start at a third of the pace
            wanted += before[step:step + 1] + last[step:step + 1] + (first[step // 3:step // 3 + 1] if step % 3 == 0 else [])

    chosen, size = set(), 0
    for at in wanted:
        if at in chosen or at in blank:
            continue
        cost = len(short(every[at])) + 8
        if len(chosen) >= lines or size + cost > chars:
            break
        chosen.add(at)
        size += cost

    out, over, gap = [], 0, []

    def close() -> None:
        nonlocal over
        told = [at for at in gap if at not in blank]
        if told:
            again = sum(1 for at in told if at not in ends)
            same = sum(1 for at in told if at in ends and kinds[at] in known)
            left = len(told) - again - same
            over += left
            why = [f"{again} like a line shown or counted elsewhere" if again else "", f"{same} also in the log of the success" if same else "", f"{left} OVER THE LIMIT, not read" if left else ""]
            span = f"line {told[0] + 1}" if len(told) == 1 else f"lines {told[0] + 1}-{told[-1] + 1}"
            out.append(f"       ... {span} left out: " + ", ".join(part for part in why if part))
        gap.clear()

    for at in range(total):
        if at not in chosen:
            gap.append(at)
            continue
        close()
        where = places[kinds[at]]
        many = f"   [{len(where)} lines like this, to line {where[-1] + 1}]" if len(where) > 2 and at == where[0] else ""
        out.append(f"{at + 1:>6}{'+' if known and kinds[at] not in known else ' '} {short(every[at])}{many}")
    close()
    return {"text": "\n".join(out), "total": total, "shown": len(chosen), "over": over, "new": len(fresh), "compared": bool(known)}
