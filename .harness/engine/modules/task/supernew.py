"""What the super agent presets on a `new` proposal (1.9.18): the fields of the New task form it may fill, so the person checks them in the form and presses Create.

  of(item)            `of(item) -> [preset]` (pure, `superact.new_of`): the presets the item names, in the card's order, one entry per value: `{key, value}`; a value of the wrong shape is
                      `{key, value: None, ok: False, why: "shape"}`. Keys: `source` (fork from this task), `domain` (one knowledge base domain), `link` (one ticket `<type>:<id>`), `title`
                      (display name), `lang` (`en` or `zh`), `write` (one connection opened for writes), `review`, `workers`, `credits` (numbers), `autorun` (true). At most MAX_EACH values of a list key.
  judge(root, presets, kind)  each preset checked now by the New task form's own checks (`chatnew`): `ok: True`, or `ok: False` with `why`, the form's own words. A preset that fails is left
                      out of the form; the others still go.
  form(presets)       what the card's Create gives the New task form (`chat.js` `create(preset)`): `{source?, domains?, display?, lang?, settings?: {writes, review, workers, credits, autorun, tickets}}`.

The agent never creates the task: the card opens the form, and the person presses Create there."""

from __future__ import annotations

from typing import Any, Dict, List

from .common import CommandError

ORDER = ("source", "domain", "link", "title", "lang", "write", "review", "workers", "credits", "autorun")
MAX_EACH = 10  # values of one list key (domains, links, writes)
LANGS = ("en", "zh")


def _bad(key: str) -> Dict[str, Any]:
    return {"key": key, "value": None, "ok": False, "why": "shape"}


def _text(value: Any, limit: int = 200) -> Any:
    return value.strip() if isinstance(value, str) and value.strip() and len(value.strip()) <= limit else None


def of(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The presets of a `new` item, unjudged (see the head). Missing keys give nothing."""
    out: List[Dict[str, Any]] = []
    if "source" in item:
        value = _text(item.get("source"), 120)
        out.append({"key": "source", "value": value} if value else _bad("source"))
    for key, field in (("domain", "domains"), ("link", "links")):
        if field not in item:
            continue
        raw = item.get(field)
        if not isinstance(raw, list) or not raw or len(raw) > MAX_EACH:
            out.append(_bad(key))
            continue
        for one in dict.fromkeys(x for x in raw if isinstance(x, str)):
            value = _text(one, 120)
            out.append({"key": key, "value": value} if value else _bad(key))
        if not all(isinstance(x, str) for x in raw):
            out.append(_bad(key))  # the text values still go; the rest is one bad entry
    if "title" in item:
        value = _text(item.get("title"), 200)
        out.append({"key": "title", "value": value} if value else _bad("title"))
    if "lang" in item:
        out.append({"key": "lang", "value": item["lang"]} if item.get("lang") in LANGS else _bad("lang"))
    settings = item.get("settings")
    if "settings" in item and not isinstance(settings, dict):
        out.append(_bad("settings"))
    elif isinstance(settings, dict):
        if "writes" in settings:
            raw = settings.get("writes")
            if not isinstance(raw, list) or not raw or len(raw) > MAX_EACH or not all(isinstance(x, str) and x.strip() for x in raw):
                out.append(_bad("write"))
            else:
                out.extend({"key": "write", "value": " ".join(x.split()).lower()} for x in dict.fromkeys(raw))
        for key in ("review", "workers", "credits"):
            if key in settings:
                value = settings.get(key)
                if value in (0, None) or (key == "workers" and value == 1):
                    continue  # the default (no checks, no workers, no limit): nothing to fill in
                out.append({"key": key, "value": value} if isinstance(value, int) and not isinstance(value, bool) and value > 0 else _bad(key))
        if "autorun" in settings and settings.get("autorun") is not False:
            out.append({"key": "autorun", "value": True} if settings.get("autorun") is True else _bad("autorun"))
    rank = {key: at for at, key in enumerate(ORDER)}
    return sorted(out, key=lambda one: rank.get(one["key"], len(ORDER)))


def _check(root: Any, one: Dict[str, Any], kind: str) -> str:
    """'' when the form takes this value now, else the form's words for why not."""
    from . import chatnew

    key, value = one["key"], one["value"]
    try:
        if key == "source":
            if value not in chatnew.known_names(root):
                raise chatnew.refusal("source", source=value)
        elif key == "domain":
            found = chatnew.domains_of(root, {"domains": [value], "kind": kind})
            if found:
                one["value"] = found[0]  # as the knowledge base's folder writes it: the form ticks that one
        elif key == "link":
            chatnew.links_of({"links": [value]}, root)
        elif key == "title":
            chatnew.title_of({"title": value})
        elif key == "write":
            chatnew.settings_of(root, {"writes": [value]})
        elif key in ("review", "workers", "credits"):
            chatnew.settings_of(root, {key: value})
        return ""
    except CommandError as error:
        return str(error) or "refused"


def judge(root: Any, presets: List[Dict[str, Any]], kind: str = "") -> List[Dict[str, Any]]:
    """Each preset with `ok` (and `why` when not): checked by the form's own code now. A check that cannot run does not pass."""
    out = []
    for one in presets:
        if one.get("ok") is False:
            out.append(dict(one))
            continue
        try:
            one = dict(one)
            why = _check(root, one, kind)
        except Exception:  # noqa: BLE001 - what cannot be judged does not pass
            why = "refused"
        out.append(dict(one, ok=not why, **({"why": why} if why else {})))
    return out


def form(presets: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The ok presets as the New task form's preset takes them (see the head)."""
    good = [one for one in presets if one.get("ok")]
    pick = lambda key: [one["value"] for one in good if one["key"] == key]  # noqa: E731
    out: Dict[str, Any] = {}
    for key, name in (("source", "source"), ("title", "display"), ("lang", "lang")):
        if pick(key):
            out[name] = pick(key)[0]
    if pick("domain"):
        out["domains"] = pick("domain")
    settings: Dict[str, Any] = {}
    if pick("write"):
        settings["writes"] = pick("write")
    if pick("link"):
        settings["tickets"] = pick("link")
    for key in ("review", "workers", "credits"):
        if pick(key):
            settings[key] = pick(key)[0]
    if pick("autorun"):
        settings["autorun"] = True
    if settings:
        out["settings"] = settings
    return out
