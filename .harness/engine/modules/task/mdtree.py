"""Markdown into a tree of blocks for the task page (M16): Python reads, the page draws with textContent only.

Task files are written by an agent, so their text is never markup: no HTML passes, a link is kept only when it is
http(s), mailto, an anchor, or a path, and the page builds every node itself (web/desk.js). Only what task files use
is read: headings, paragraphs, lists (nested, with `[ ]` / `[x]`), tables, fenced code, quotes, rules; inline code,
**bold**, *italic*, ~~strike~~ and [links](...). Anything else stays text.

  block  {"t": "h", "level", "spans"} | {"t": "p", "spans"} | {"t": "ul"|"ol", "start", "items": [{"check", "spans", "blocks"}]}
         | {"t": "code", "lang", "text"} | {"t": "quote", "blocks"} | {"t": "table", "head", "align", "rows"} | {"t": "hr"}
  span   {"t": "text", "v"} | {"t": "code", "v"} | {"t": "b"|"i"|"s", "c": [spans]} | {"t": "a", "href", "c": [spans]} | {"t": "br"}

Front-end rework (markdown gaps G1-G9; old pages ignore a key they do not know):
  G1 a placeholder `<...>` of a template: {"t": "ph", "c": [spans]} (not `a < b`, `<=`, `<-`, `<http`)
  G2 `[T1]` `[R1]` `[A1]`: {"t": "tag", "v"}; `[E7]`: {"t": "cite", "v"}
  G3 a bare http(s) URL and `<https://...>` / `<mailto:...>`: a link
  G4 `_italic_` (not inside snake_case)
  G5 a heading has "id" (lower case, dashes; the same text again gets -2)
  G6 a heading or a list item that starts with a date (`2026-11-16 10:08 | ...`): "date", "time" and the spans without them
  G7 a list whose every item is `**Key**: value`: "kind": "props", each item "key" and "value" (spans)
  G8 a ticked or open step that ends with `<- now`: "now": true, the mark taken out of its spans
  G9 a table rule may have one dash a column (`:-:`, `-:`)
"""

from __future__ import annotations

import functools
import re
from typing import Any, Dict, List, Optional, Tuple

Block = Dict[str, Any]
Span = Dict[str, Any]

MAX_LINES = 5000
BREAK = "\ue000"  # a private character `with_breaks` puts at a line end; `spans` draws it as a line break
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+.-]*)")
RULE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
ITEM = re.compile(r"^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
CHECK = re.compile(r"^\[([ xX])\]\s+(.*)$")
TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
TABLE_RULE_PIPED = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")  # G9: one dash is enough when the line has a pipe (`|:-:|-:|`)
TAG = re.compile(r"\[([TRA]\d{1,3})\]")
CITE = re.compile(r"\[(E\d{1,4})\]")
AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^\s<>]+)>", re.IGNORECASE)
BARE_URL = re.compile(r"https?://[^\s<>`]+", re.IGNORECASE)
DATED = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2})(?::\d{2})?)?\s*(?:\||\u2014|\u2013|-|:)\s+(\S.*)$")
NOW_MARK = re.compile(r"\s*(?:<-+|←)\s*(?:now|\u73b0\u5728)\s*$", re.IGNORECASE)  # `<- now`, and the zh template's arrow and word for now
PH_MAX = 400
SAFE_SCHEME = re.compile(r"^(https?:|mailto:)", re.IGNORECASE)
ANY_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


# --- inline ---------------------------------------------------------------------------------------------


def safe_href(raw: str) -> Optional[str]:
    """The link as given when it is http(s), mailto, an anchor or a path; None for any other scheme (javascript:, data:)."""
    href = raw.strip().strip("<>").split()[0] if raw.strip() else ""
    if not href:
        return None
    if SAFE_SCHEME.match(href) or href.startswith("#"):
        return href
    if ANY_SCHEME.match(href) and not re.match(r"^[a-zA-Z]:[\\/]", href):  # `C:\...` is a path, not a scheme
        return None
    return href


CLOSERS = ")]},.;:!?"


def table_rule(line: str) -> bool:
    return bool(TABLE_RULE.match(line) or ("|" in line and TABLE_RULE_PIPED.match(line)))


def placeholder_end(text: str, start: int) -> int:
    """G1: where the placeholder that opens at `start` (a `<`) closes, one level of `<...>` inside it allowed; -1 when it is not one."""
    after = text[start + 1:start + 2]
    if not after or after.isspace() or after in "=<-/>" or text[start + 1:start + 5].lower() == "http" or text[start + 1:start + 8].lower() == "mailto:":
        return -1
    if start > 0 and not (text[start - 1].isspace() or text[start - 1] in "([{\"'`/*_|,"):
        return -1  # `a<b>`: generic code, not a template's gap
    depth, index = 0, start
    while index < len(text) and index - start <= PH_MAX:
        char = text[index]
        if char == "<":
            depth += 1
            if depth > 2:
                return -1
        elif char == ">":
            depth -= 1
            if depth == 0:
                return index if index > start + 1 and not text[index - 1].isspace() else -1
        elif char == "\n":
            return -1
        index += 1
    return -1


HTML_TAGS = {"a", "abbr", "b", "body", "br", "button", "code", "details", "div", "em", "embed", "form", "h1", "h2", "h3", "head", "hr", "html", "i", "iframe", "img", "input", "kbd", "li", "link", "meta",
             "object", "ol", "p", "pre", "s", "script", "span", "strong", "style", "sub", "summary", "sup", "svg", "table", "td", "th", "tr", "u", "ul", "video", "audio", "source", "template", "textarea"}


def html_like(text: str, start: int, end: int) -> bool:
    """`<script>`, `<div class="x">`, `<br/>`: a tag of HTML, kept as plain text (it is never markup on the page), not shown as a template's gap."""
    word = re.match(r"/?([A-Za-z][A-Za-z0-9]*)", text[start + 1:end])
    return bool(word) and (word.group(1).lower() in HTML_TAGS or f"</{word.group(1)}" in text[end:])


def bare_url_end(text: str, start: int) -> int:
    """G3: the end of a bare http(s) URL at `start`; a closing mark at its end (`.`, `,`, an unbalanced `)`) is not part of it."""
    found = BARE_URL.match(text, start)
    if not found:
        return -1
    end = found.end()
    while end > start and text[end - 1] in ".,;:!?'\"*_~":
        end -= 1
    while end > start and text[end - 1] == ")" and text[start:end].count("(") < text[start:end].count(")"):
        end -= 1
    return end


def closing(text: str, start: int, mark: str) -> int:
    """Where `mark` closes, after `start`, with no space right before it; -1 when it does not."""
    index = text.find(mark, start)
    while index != -1:
        if index > start and not text[index - 1].isspace():
            return index
        index = text.find(mark, index + 1)
    return -1


def spans(text: str) -> List[Span]:
    """The inline parts of one paragraph, table cell or item."""
    out: List[Span] = []
    plain: List[str] = []

    def flush() -> None:
        if plain:
            out.append({"t": "text", "v": "".join(plain)})
            plain.clear()

    index, size = 0, len(text)
    while index < size:
        char = text[index]
        if char == "\\" and index + 1 < size and text[index + 1] in "\\`*_[]()#+-.!|~<>":
            plain.append(text[index + 1])
            index += 2
            continue
        if char == "`":
            ticks = len(text[index:]) - len(text[index:].lstrip("`"))
            end = text.find("`" * ticks, index + ticks)
            if end != -1:
                flush()
                out.append({"t": "code", "v": text[index + ticks:end].replace(BREAK, "").strip()})
                index = end + ticks
                continue
        if char == "\n" or char == BREAK:
            flush()
            out.append({"t": "br"})
            index += 1
            continue
        if char == "!" and text.startswith("[", index + 1):
            found = link_at(text, index + 1)
            if found:  # an image: only a path (the page resolves it against the task folder); any scheme is shown as its description
                alt, src, end = found
                flush()
                path = src.strip().strip("<>")
                out.append({"t": "img", "alt": alt, "src": path} if path and not ANY_SCHEME.match(path) and not path.startswith("//") else {"t": "text", "v": alt})
                index = end
                continue
        if char == "<":
            auto = AUTOLINK.match(text, index)
            if auto:  # G3
                flush()
                href = safe_href(auto.group(1))
                out.append({"t": "a", "href": href, "c": [{"t": "text", "v": auto.group(1)}]} if href else {"t": "text", "v": auto.group(1)})
                index = auto.end()
                continue
            end = placeholder_end(text, index)
            if end != -1 and html_like(text, index, end):
                end = -1
            if end != -1:  # G1
                flush()
                out.append({"t": "ph", "c": spans(text[index + 1:end])})
                index = end + 1
                continue
        if char in "hH" and (index == 0 or not (text[index - 1].isalnum() or text[index - 1] in "/:.")):
            end = bare_url_end(text, index)
            if end != -1:  # G3
                flush()
                url = text[index:end]
                out.append({"t": "a", "href": url, "c": [{"t": "text", "v": url}]})
                index = end
                continue
        if char == "[":
            found = link_at(text, index)
            if found:
                label, href, end = found
                flush()
                safe = safe_href(href)
                out.append({"t": "a", "href": safe, "c": spans(label)} if safe else {"t": "text", "v": label})
                index = end
                continue
            for pattern, kind in ((TAG, "tag"), (CITE, "cite")):  # G2
                mark = pattern.match(text, index)
                if mark:
                    break
            if mark:
                flush()
                out.append({"t": kind, "v": mark.group(1)})
                index = mark.end()
                continue
        if char == "_" and (index == 0 or not text[index - 1].isalnum()) and index + 1 < size and not text[index + 1].isspace() and text[index + 1] != "_":
            end = closing(text, index + 1, "_")
            while end != -1 and (end + 1 < size and (text[end + 1].isalnum() or text[end + 1] == "_")):
                end = closing(text, end + 1, "_")
            if end != -1:  # G4: `_italic_`; snake_case stays a name
                flush()
                out.append({"t": "i", "c": spans(text[index + 1:end])})
                index = end + 1
                continue
        for mark, kind in (("**", "b"), ("__", "b"), ("~~", "s"), ("*", "i")):
            if text.startswith(mark, index) and index + len(mark) < size and not text[index + len(mark)].isspace():
                if mark == "__" and index > 0 and text[index - 1].isalnum():
                    continue  # snake__case is a name, not bold
                if text[index + len(mark)] in CLOSERS:
                    continue  # `COUNT(*)`: a mark that closes a bracket at once opens nothing (B62: two of them on a line made italics)
                end = closing(text, index + len(mark), mark)
                if end != -1:
                    flush()
                    out.append({"t": kind, "c": spans(text[index + len(mark):end])})
                    index = end + len(mark)
                    break
        else:
            plain.append(char)
            index += 1
    flush()
    return out


def link_at(text: str, start: int) -> Optional[Tuple[str, str, int]]:
    """`[label](href)` at `start`: (label, href, the index after it). Brackets inside the label may nest once."""
    depth, index = 0, start
    while index < len(text):
        if text[index] == "[":
            depth += 1
        elif text[index] == "]":
            depth -= 1
            if depth == 0:
                break
        index += 1
    else:
        return None
    if not text.startswith("(", index + 1):
        return None
    depth, end = 1, index + 2
    while end < len(text) and depth:  # a link may hold balanced parentheses: `(https://x/a_(b))`
        depth += {"(": 1, ")": -1}.get(text[end], 0)
        end += 1
    if depth:
        return None
    return text[start + 1:index], text[index + 2:end - 1], end


# --- blocks ---------------------------------------------------------------------------------------------


def cells(line: str) -> List[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    parts, current, index = [], "", 0
    while index < len(body):
        if body[index] == "\\" and body[index + 1:index + 2] == "|":
            current += "|"
            index += 2
            continue
        if body[index] == "|":
            parts.append(current.strip())
            current = ""
        else:
            current += body[index]
        index += 1
    parts.append(current.strip())
    return parts


def align_of(cell: str) -> str:
    cell = cell.strip()
    if cell.startswith(":") and cell.endswith(":"):
        return "center"
    return "right" if cell.endswith(":") else "left" if cell.startswith(":") else ""


def indent_of(line: str) -> int:
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip(" "))


def starts_block(line: str) -> bool:
    return bool(HEADING.match(line) or FENCE.match(line) or RULE.match(line) or ITEM.match(line) or line.lstrip().startswith(">"))


def list_block(lines: List[str], index: int) -> Tuple[Block, int]:
    """A list from `index`: its items, each with what is indented under it parsed as blocks of its own."""
    first = ITEM.match(lines[index])
    base = indent_of(lines[index])
    ordered = first.group(2)[0].isdigit()
    block: Block = {"t": "ol" if ordered else "ul", "start": int(first.group(2)[:-1]) if ordered else 1, "items": []}
    while index < len(lines):
        match = ITEM.match(lines[index])
        if not match or indent_of(lines[index]) != base or match.group(2)[0].isdigit() != ordered:
            break
        text = match.group(3)
        check: Optional[bool] = None
        ticked = CHECK.match(text)
        if ticked:
            check, text = ticked.group(1) != " ", ticked.group(2)
        index += 1
        body: List[str] = []
        while index < len(lines):
            line = lines[index]
            if not line.strip():
                if index + 1 < len(lines) and lines[index + 1].strip() and indent_of(lines[index + 1]) > base:
                    body.append("")
                    index += 1
                    continue
                break
            if indent_of(line) <= base and (ITEM.match(line) or starts_block(line) or not body):
                if not ITEM.match(line) and not starts_block(line) and not body:
                    text += "\n" + line.strip()  # a lazy line of the item's own text
                    index += 1
                    continue
                break
            body.append(line)
            index += 1
        inner = [line[min(indent_of(line), base + 2):] if line.strip() else "" for line in body]
        lead: List[str] = []
        while inner and inner[0].strip() and not starts_block(inner[0]):
            lead.append(inner.pop(0).strip())
        if lead:
            text += "\n" + "\n".join(lead)
        line_text = text.replace("\n", " ")
        item: Dict[str, Any] = {"check": check}
        if check is not None and NOW_MARK.search(line_text):  # G8
            line_text, item["now"] = NOW_MARK.sub("", line_text), True
        dated = DATED.match(line_text)
        if dated:  # G6
            item["date"], line_text = dated.group(1), dated.group(3)
            if dated.group(2):
                item["time"] = dated.group(2)
        item.update(spans=spans(line_text), blocks=blocks(inner) if inner else [])
        block["items"].append(item)
        while index < len(lines) and not lines[index].strip() and index + 1 < len(lines) and ITEM.match(lines[index + 1]) and indent_of(lines[index + 1]) == base:
            index += 1  # a blank line between two items of the same list
    props(block)
    return block, index


def props(block: Block) -> None:
    """G7: a list whose every item is `**Key**: value` (no box, nothing under it) is a list of properties: "kind": "props", and each item its "key" and "value"."""
    items = block["items"]
    if not items or any(item["check"] is not None or item["blocks"] or item.get("date") for item in items):
        return
    found = []
    for item in items:
        parts = item["spans"]
        if len(parts) < 2 or parts[0]["t"] != "b" or parts[1]["t"] != "text" or not parts[1]["v"].startswith(":"):
            return
        key = "".join(span.get("v", "") for span in parts[0]["c"]).strip()
        rest = parts[1]["v"][1:].lstrip()
        found.append((key, ([{"t": "text", "v": rest}] if rest else []) + parts[2:]))
    block["kind"] = "props"
    for item, (key, value) in zip(items, found):
        item["key"], item["value"] = key, value


def heading_ids(found: List[Block]) -> None:
    """G5: an id on every heading, from its words: lower case, letters, digits and dashes; the same id again gets -2, -3."""
    seen: Dict[str, int] = {}

    def words(parts: List[Span]) -> str:
        return "".join(span.get("v", "") if "v" in span else words(span.get("c", [])) for span in parts)

    for block in found:
        if block.get("t") != "h":
            continue
        base = re.sub(r"[^\w\- ]+", "", words(block["spans"]).strip().lower(), flags=re.UNICODE).strip().replace(" ", "-")
        base = re.sub(r"-{2,}", "-", base) or "section"
        count = seen.get(base, 0) + 1
        seen[base] = count
        block["id"] = base if count == 1 else f"{base}-{count}"


def blocks(lines: List[str]) -> List[Block]:
    out: List[Block] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        fence = FENCE.match(line)
        if fence:
            marker, code = fence.group(2), []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith(marker):
                code.append(lines[index])
                index += 1
            out.append({"t": "code", "lang": fence.group(3), "text": "\n".join(code)})
            index += 1
            continue
        heading = HEADING.match(line)
        if heading:
            words, head = heading.group(2), {"t": "h", "level": len(heading.group(1))}
            dated = DATED.match(words)
            if dated:  # G6
                head["date"], words = dated.group(1), dated.group(3)
                if dated.group(2):
                    head["time"] = dated.group(2)
            head["spans"] = spans(words)
            out.append(head)
            index += 1
            continue
        if RULE.match(line):
            out.append({"t": "hr"})
            index += 1
            continue
        if ITEM.match(line):
            block, index = list_block(lines, index)
            out.append(block)
            continue
        if line.lstrip().startswith(">"):
            quoted = []
            while index < len(lines) and lines[index].lstrip().startswith(">"):
                quoted.append(re.sub(r"^\s*>\s?", "", lines[index]))
                index += 1
            out.append({"t": "quote", "blocks": blocks(quoted)})
            continue
        if "|" in line and index + 1 < len(lines) and table_rule(lines[index + 1]):
            head = cells(line)
            aligns = [align_of(cell) for cell in cells(lines[index + 1])]
            index += 2
            rows = []
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                row = cells(lines[index])
                rows.append([spans(cell) for cell in (row + [""] * len(head))[:len(head)]])
                index += 1
            out.append({"t": "table", "head": [spans(cell) for cell in head], "align": (aligns + [""] * len(head))[:len(head)], "rows": rows})
            continue
        paragraph = [line.strip()]
        index += 1
        while index < len(lines) and lines[index].strip() and not starts_block(lines[index]) and not ("|" in lines[index] and index + 1 < len(lines) and table_rule(lines[index + 1])):
            paragraph.append(lines[index].strip())
            index += 1
        text = " ".join(paragraph)
        out.append({"t": "p", "spans": spans(text)})
    return out


def without_comments(lines: List[str]) -> List[str]:
    """Lines that are only an HTML comment are notes for the writer, such as the mark in LOG.md. In a code fence they stay."""
    kept: List[str] = []
    fenced = False
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        if fenced or not re.fullmatch(r"\s*<!--.*-->\s*", line):
            kept.append(line)
    return kept


def parse(text: str) -> Dict[str, Any]:
    """{"blocks": [...], "cut": True when the text was longer than MAX_LINES (the rest is not shown)}."""
    text = text[1:] if text.startswith("\ufeff") else text  # a file written by Windows PowerShell or Notepad starts with a BOM: it would hide the first heading
    lines = without_comments(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"))
    cut = len(lines) > MAX_LINES
    found = blocks(lines[:MAX_LINES])
    heading_ids(found)
    return {"blocks": found, "cut": cut}


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}  # no svg: it can carry a script


def with_breaks(text: str) -> str:
    """The text with each line end inside a paragraph or a list item kept (as `BREAK`): a question or a message is written line by line, and was shown so before it was drawn as Markdown. Code, tables and headings are left as they are."""
    lines, fenced = text.replace(BREAK, "").replace("\r\n", "\n").replace("\r", "\n").split("\n"), False
    for index, line in enumerate(lines[:-1]):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        after = lines[index + 1]
        if fenced or not line.strip() or not after.strip() or "|" in line or line.lstrip().startswith("<!--") or starts_block(after) or (starts_block(line) and not ITEM.match(line)):
            continue
        lines[index] = line.rstrip() + " " + BREAK
    return "\n".join(lines)


@functools.lru_cache(maxsize=512)
def _tree(text: str, breaks: bool) -> List[Block]:
    found = parse(with_breaks(text) if breaks else text)["blocks"]
    while found and found[-1].get("t") == "code" and not str(found[-1].get("text") or "").strip():
        found.pop()  # a code fence left empty at the end: what stays when the proposals block was cut out of it
    return found


def blocks_of(text: Any, breaks: bool = False) -> List[Block]:
    """The words of an agent as the tree the page draws, so every place that shows them draws headings, lists, code and tables. Parsed once per text: the talk and the rows are read every few seconds and their
    words rarely change. `breaks`: keep the line ends (`with_breaks`). The list is shared: read it, never change it."""
    return _tree(text, breaks) if isinstance(text, str) and text.strip() else []


def drawn(entry: Dict[str, Any], key: str = "text", into: str = "blocks", breaks: bool = False) -> Dict[str, Any]:
    """A copy of the entry with the tree of its words under `into`; the entry itself when it has no words."""
    found = blocks_of(entry.get(key), breaks)
    return {**entry, into: found} if found else entry


def task_path(base: str, src: str) -> str:
    """`src` as written in a document of the folder `base` (relative to the task folder), as a path from the task folder; "" when it leaves the task folder
    or is not an image of a type the page shows."""
    import posixpath

    raw = src.replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[a-zA-Z]:", raw) or "\x00" in raw:
        return ""
    joined = posixpath.normpath(posixpath.join(base, raw))
    if joined.startswith("..") or joined in (".", "") or posixpath.splitext(joined)[1].lower() not in IMAGE_TYPES:
        return ""
    return joined


def resolve_images(node: Any, base: str) -> Any:
    """Every image of a parsed document with its path made relative to the task folder (`base`: the folder of the document in it, "" for the root).
    An image that leaves the task folder, or is not a picture type, becomes its description."""
    if isinstance(node, list):
        return [resolve_images(item, base) for item in node]
    if isinstance(node, dict):
        if node.get("t") == "img":
            path = task_path(base, str(node.get("src", "")))
            return {"t": "img", "alt": node.get("alt", ""), "src": path} if path else {"t": "text", "v": node.get("alt", "") or node.get("src", "")}
        return {key: resolve_images(value, base) for key, value in node.items()}
    return node
