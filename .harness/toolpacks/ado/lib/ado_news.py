"""ado news (smars-beta): what there is now in Azure DevOps that concerns me, or what happened to one thing (`--of item:N | pr:N | run:N`). A read; the answer is always JSON.

One object for each thing: {id, name, what, ref, at, note, by, quiet, final, lasts}. The id stays the same at every look and something new has a new one, so whoever asks works out
what is new; there is no time argument. A request that fails makes the whole command fail: never a shorter list. The program's own requests and readers are used (`bind`).
"""

from __future__ import annotations

import json
import re
import types
import urllib.parse
from datetime import datetime, timedelta, timezone

m = None  # the names of bin/ado
DAYS = 7  # how far back comments of my work items and failed runs are looked for
MOST = 200  # objects in one answer, and rows in one request
COMMENTS_OF_ONE = 50  # the newest comments of a work item that are read
OF = re.compile(r"(item|pr|run):([0-9]{1,12})")


def bind(names: dict) -> None:
    global m
    m = types.SimpleNamespace(**names)


def of_word(text: str) -> str:
    """`--of`, checked by the parser, before any request."""
    import argparse

    if not OF.fullmatch(text):
        raise argparse.ArgumentTypeError(f"{text!r} is not item:<number>, pr:<number> or run:<number>")
    return text


def register(add) -> None:
    one = add("news", "what there is now that concerns me: work items assigned to me and comments on them, comments and votes on my pull requests, failed runs; JSON")
    one.add_argument("--pipeline", action="append", default=[], help="also the failed runs of this pipeline, whoever asked for them (may be given more than once)")
    one.add_argument("--of", type=of_word, default=None, metavar="item:N|pr:N|run:N", help="only this one, whoever it belongs to")


def listed(answer: dict, key: str = "value") -> list:
    """The list of an answer. An answer without one is an error, not an empty list."""
    rows = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        raise m.Stop(f"Azure DevOps answered without the list `{key}`")
    return rows


def myself(ado) -> dict:
    user = m.signed_in(ado)
    if not user.get("id"):
        raise m.Stop("it is not known who is signed in (Azure DevOps gave no id), so what concerns you cannot be told")
    return {"id": str(user["id"]).lower(), "name": str((user.get("properties") or {}).get("Account", {}).get("$value") or "").lower()}


def is_me(me: dict, person) -> bool:
    """By id; by uniqueName only where the person has no id."""
    if not isinstance(person, dict):
        return False
    if person.get("id"):
        return str(person["id"]).lower() == me["id"]
    return bool(me["name"]) and str(person.get("uniqueName") or "").lower() == me["name"]


def stamp(text) -> str:
    """A time of Azure DevOps (UTC, with any number of decimals) as 2026-12-27T12:05:00Z; "" when there is none."""
    found = re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", str(text or ""))
    return found.group(0) + "Z" if found else ""


def one(found_id: str, name: str, what: str, ref, at, by, note: str = "", quiet: bool = False, final: bool = False, lasts: bool = False) -> dict:
    """`lasts`: a state that holds now (assigned to me, a vote), not something that happened once: gone and back again, it is news again."""
    return {"id": found_id, "name": name, "what": what, "ref": str(ref), "at": stamp(at), "note": "".join(c for c in note if c.isprintable())[:80], "by": m.who(by), "quiet": quiet, "final": final, "lasts": lasts}


# --- work items --------------------------------------------------------------------------------------------------------------------------------------------

def comments_by_others(ado, me: dict, number) -> list:
    """The newest comments of a work item that somebody else wrote, the newest first."""
    rows = listed(m.comment_rows(ado, number, {"$top": COMMENTS_OF_ONE, "order": "desc"}), "comments")
    rows = [row for row in rows if not row.get("isDeleted") and not is_me(me, row.get("createdBy"))]
    return sorted(rows, key=lambda row: -int(row["id"]))


def comment_news(number, row: dict) -> dict:
    return one(f"c{number}-{row['id']}", str(number), "comment", number, row.get("createdDate"), row.get("createdBy"))


def my_items(ado, me: dict, since: str) -> list:
    args = types.SimpleNamespace(mine=True, assigned="", type="", iteration="", area="", tag="", column="", state="", all=False)
    found = listed(ado.call("POST", ado.api + "wit/wiql", {"api-version": m.API, "$top": MOST}, {"query": m.wiql_text(args)}), "workItems")
    ids = [str(entry["id"]) for entry in found][:MOST]
    out = []
    if not ids:
        return out
    for row in listed(m.work_rows(ado, ids, "System.ChangedBy,System.ChangedDate,System.CommentCount")):
        fields, number = row.get("fields") or {}, row["id"]
        by, at, mine = fields.get("System.ChangedBy"), fields.get("System.ChangedDate"), False
        if is_me(me, by):  # the last change is mine, which is not who gave it to me: a comment of mine on a new ticket must not hide it
            if stamp(at) >= since:
                by, at = assigned_by(ado, number) or (by, at)
            mine = is_me(me, by)
        out.append(one(f"a{number}", str(number), "assigned", number, at, by, quiet=mine, lasts=True))
        if fields.get("System.CommentCount") and stamp(fields.get("System.ChangedDate")) >= since:
            out += [comment_news(number, comment) for comment in comments_by_others(ado, me, number) if stamp(comment.get("createdDate")) >= since]  # all of them: with the newest only, an old one would look new when a newer one is deleted
    return out


def every_update(ado, number) -> list:
    out = []
    while True:
        rows = listed(m.update_rows(ado, number, len(out)))
        out += rows
        if len(rows) < MOST:
            return out


def time_of(row: dict):
    return ((row.get("fields") or {}).get("System.ChangedDate") or {}).get("newValue") or row.get("revisedDate")  # revisedDate of the latest revision is 9999-01-01


def assigned_by(ado, number):
    """(who, when) of the last change of the assignee, the creation too; None when the history shows none."""
    rows = [row for row in every_update(ado, number) if (row.get("fields") or {}).get("System.AssignedTo")]
    return (rows[-1].get("revisedBy"), time_of(rows[-1])) if rows else None


def item_changes(ado, me: dict, number) -> list:
    """Every change of State or of the assignee that somebody else made."""
    out = []
    for row in every_update(ado, number):
        fields = row.get("fields") or {}
        state, assigned = fields.get("System.State"), fields.get("System.AssignedTo")
        if row.get("rev") == 1 or not (state or assigned) or is_me(me, row.get("revisedBy")):  # rev 1 is the creation, not a change
            continue
        note = f"{state.get('oldValue', '')} -> {state.get('newValue', '')}" if state else ""
        out.append(one(f"u{number}-{row['rev']}", str(number), "assigned" if assigned else "comment", number, time_of(row), row.get("revisedBy"), note))
    return out


# --- pull requests -----------------------------------------------------------------------------------------------------------------------------------------

def threads_of(ado, found: dict) -> list:
    repo = (found.get("repository") or {}).get("id", "")
    return listed(m.pr_threads(ado, repo, found["pullRequestId"]))


def pr_comments(me: dict, number, threads: list) -> list:
    """The comments others wrote, the newest first: [(thread id, comment)]."""
    rows = [(thread["id"], comment) for thread in threads if not thread.get("isDeleted") for comment in thread.get("comments") or []
            if not comment.get("isDeleted") and comment.get("commentType") != "system" and not is_me(me, comment.get("author"))]
    return sorted(rows, key=lambda row: (stamp(row[1].get("publishedDate")), int(row[0]), int(row[1]["id"])), reverse=True)


def pr_comment_news(number, thread, comment: dict) -> dict:
    return one(f"p{number}-{thread}-{comment['id']}", f"PR {number}", "pr", number, comment.get("publishedDate"), comment.get("author"))


def vote_news(me: dict, found: dict, threads: list) -> list:
    number, out = found["pullRequestId"], []
    for reviewer in found.get("reviewers") or []:
        vote = reviewer.get("vote") or 0
        if not vote or reviewer.get("isContainer") or is_me(me, reviewer):  # a group's vote is that of one of its members, who is listed too (it may be mine)
            continue
        key = re.sub(r"[^0-9a-f]", "", str(reviewer.get("id") or "").lower())[:8]
        if not key:
            raise m.Stop(f"a reviewer of pull request {number} has no id")
        word = m.VOTES.get(vote, f"vote {vote}")
        # a vote has no time of its own: the system comment that Azure DevOps writes for it, else the pull request's
        said = [comment.get("publishedDate") for thread in threads for comment in thread.get("comments") or []
                if comment.get("commentType") == "system" and str((comment.get("author") or {}).get("id")) == str(reviewer.get("id"))]
        at = max(said, key=stamp) if said else found.get("creationDate")
        out.append(one(f"v{number}-{key}-{word.replace(' ', '-')}", f"PR {number}", "pr", number, at, reviewer, word, lasts=True))
    return out


def my_pull_requests(ado, me: dict, since: str) -> list:
    out = []
    for found in listed(m.pr_rows(ado, "", {"searchCriteria.status": "active", "searchCriteria.creatorId": me["id"], "$top": MOST})):
        if not is_me(me, found.get("createdBy")):
            continue
        number = found["pullRequestId"]
        threads = threads_of(ado, found)
        out += [pr_comment_news(number, thread, comment) for thread, comment in pr_comments(me, number, threads) if stamp(comment.get("publishedDate")) >= since]
        out += vote_news(me, found, threads)
    return out


def of_pull_request(ado, me: dict, number: str) -> list:
    found = m.pr_head(ado, number)
    if not found.get("pullRequestId"):
        raise m.Stop(f"no pull request {number} in the answer of Azure DevOps")
    threads = threads_of(ado, found)
    out = [pr_comment_news(number, thread, comment) for thread, comment in pr_comments(me, number, threads)] + vote_news(me, found, threads)
    status = found.get("status")
    if status in ("completed", "abandoned"):  # whoever closed it, me too: it is the end that is asked about, and with auto-complete it is the one who set it
        out.append(one(f"s{number}-{status}", f"PR {number}", "pr", number, found.get("closedDate"), found.get("closedBy"), status, final=True))
    return out


# --- runs --------------------------------------------------------------------------------------------------------------------------------------------------

def failed_runs(ado, since: str, definitions: str = "") -> list:
    """Every failed run that ended after `since` (of these definitions, or of the project). A full page is followed by the runs before its oldest one."""
    found, until = {}, ""
    while True:
        rows = listed(m.build_rows(ado, {"definitions": definitions, "statusFilter": "completed", "resultFilter": "failed", "queryOrder": "finishTimeDescending", "minTime": since, "maxTime": until, "$top": MOST}))
        new = [row for row in rows if row["id"] not in found]
        found.update({row["id"]: row for row in new})
        if len(rows) < MOST:
            return [row for row in found.values() if stamp(row.get("finishTime")) >= since]
        if not new:
            raise m.Stop("too many failed runs at one time to read them all")
        until = min(str(row.get("finishTime") or "") for row in rows)


def run_news(row: dict, note: str, final: bool = False) -> dict:
    return one(f"r{row['id']}", str((row.get("definition") or {}).get("name") or ""), "run", row["id"], row.get("finishTime"), row.get("requestedFor"), note, final=final)


def my_runs(ado, me: dict, since: str, pipelines: list) -> list:
    named = [m.definition(ado, name) for name in dict.fromkeys(pipelines)]  # first: a wrong name fails the command
    rows = {row["id"]: row for row in failed_runs(ado, since) if is_me(me, row.get("requestedFor"))}
    if named:
        rows.update({row["id"]: row for row in failed_runs(ado, since, ",".join(named))})
    return [run_news(row, m.short_branch(row.get("sourceBranch"))) for row in rows.values()]


def of_run(ado, number: str) -> list:
    found = ado.call("GET", ado.api + f"build/builds/{urllib.parse.quote(number)}", {"api-version": m.API})
    if not found.get("id"):
        raise m.Stop(f"no run {number} in the answer of Azure DevOps")
    if found.get("status") != "completed":
        return []
    return [run_news(found, str(found.get("result") or ""), final=True)]


# --- the command -------------------------------------------------------------------------------------------------------------------------------------------

def news(ado, args) -> str:
    if args.of and args.pipeline:
        raise m.Stop("give --of or --pipeline, not both")
    if args.of:
        kind, number = OF.fullmatch(args.of).groups()
        number = str(int(number))
        if kind == "run":  # nothing of it depends on who I am
            out = of_run(ado, number)
        elif kind == "pr":
            out = of_pull_request(ado, myself(ado), number)
        else:
            me = myself(ado)
            out = [comment_news(number, row) for row in comments_by_others(ado, me, number)] + item_changes(ado, me, number)
    else:
        me = myself(ado)
        since = (datetime.now(timezone.utc) - timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        out = my_items(ado, me, since) + my_pull_requests(ado, me, since) + my_runs(ado, me, since, args.pipeline)
    return json.dumps(sorted(out, key=lambda row: (row["at"], row["id"]), reverse=True)[:MOST], indent=2)
