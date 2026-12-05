"""A model's name as a person reads it (1.9.5, U-f): the Python twin of `modelLabel` in `web/common.js`; a test keeps the two the same.

The host's own name when it gives one; else the id as words ("claude-sonnet-5-5" -> "Claude Sonnet 5.5", "gpt-6-luna" -> "GPT 6 Luna"). GPT and GLM stay in capitals, o1 and o3 stay as the vendor
writes them; a provider in front and a date at the end are dropped. `short`: without the word Claude."""

import re
from typing import Any, Optional

_ACRONYMS = {"gpt", "glm"}


def words(model_id: Any, name: Optional[str] = None, short: bool = False) -> str:
    raw = re.sub(r"^.*/", "", str(model_id or "").strip())
    text = str(name or "").strip()
    if not text:
        kept = re.sub(r"^claude[-_ ]?", "", re.sub(r"-\d{8}$", "", raw), flags=re.I)
        kept = re.sub(r"(\d)[-_](\d)", r"\1.\2", kept)
        parts = [part for part in re.split(r"[-_\s]+", kept) if part]
        done = [part.upper() if part.lower() in _ACRONYMS else part[0].upper() + part[1:] if re.match(r"[a-z]", part) and not re.match(r"o\d", part) else part for part in parts]
        text = " ".join(done) or raw
        if parts and re.match(r"claude", raw, re.I):
            text = "Claude " + text
    return re.sub(r"^claude\s+", "", text, flags=re.I) if short else text
