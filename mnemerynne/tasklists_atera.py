"""Tasklists ↔ Atera (docs/plans/tasklists.md §3.9, Edith 2026-12-01): replaces the nightly Atera ticket sync (7396).

The worker calls `sync(conn, settings, tconn)` every few minutes. For every list whose `atera` setting isn't 'off':

1. **Read the list's new task_events** (after its cursor in `atera_cursor`) and turn each into the Atera calls it
   needs, written to `atera_outbox` (one row per call, so nothing is sent twice):

   | task_events op                        | Atera                                                              |
   |---------------------------------------|--------------------------------------------------------------------|
   | add                                   | Create ticket in Automated Tickets: `[W-59] <title>`, description, |
   |                                       | priority, type, impact; the number is saved on the item            |
   | step                                  | Add internal note "Update <date> (<who>): <step>. (Tasklists)"     |
   | recolour, field (criticality)         | Change ticket priority (when the priority changes) + a short note  |
   | tick                                  | a note with the closing step, then status Resolved (Closed: EX-nn) |
   | reopen                                | a note only (a ticket is never reopened here)                      |
   | title                                 | a note only (titles stay as created)                               |
   | undo                                  | a note saying what was undone                                      |
   | import, move, legacy, other fields    | nothing                                                            |

   Events with via='atera' are the sync's own (saving a ticket number) and are never sent back: no loops.

2. **Send the pending rows.** `auto`: each call runs straight away through the APIs page's Atera operations
   (apis.call), and its outcome is kept on the row; a refused call is tried again on the next run, up to
   MAX_ATTEMPTS, then stays visible as 'failed' (`failures()`). `propose`: the rows of every propose-list go into
   ONE proposal batch per run (proposals.propose_batch), which Edith applies on her Proposals page; the next runs
   read the batch's outcome back onto the rows. A row for an item that has no ticket yet waits (and so do the rows
   after it for that item), so notes never go before the ticket exists.

3. **Poll Atera back** (every POLL_MINUTES): page through the Automated Tickets customer once. Items without a
   ticket are matched by their `[ID]` title prefix (exactly one match: the number is saved; more than one: a
   'duplicate' for Edith, never a guess; none and the item is open: a ticket is made). For linked tickets: Resolved
   or Closed while the item is open → `needs_attention()`; a comment a person added (not one of ours, which end
   "(Tasklists)") → `ticket_comments()`. A ticket whose `[X-nn]` prefix matches no item anywhere is reported in
   the result ("orphans").

Never: delete a ticket, change a title, reopen a ticket, change a contact or customer (only the four operations in
ACTIONS are ever called, and status only to Resolved or Closed). Text going to Atera passes through `clean()`,
which blanks passwords, keys, tokens, email addresses and phone numbers.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from mnemerynne import apis, db, tasklists as T, tasklists_store as S

WHO = "Atera sync"                     # the stamp name on what the sync writes into a list
VIA = "atera"                          # task_events.via of the sync's own changes (never sent back)
CUSTOMER_ID = 25                       # Atera's "Automated Tickets" customer
END_USER_ID = 148                      # its contact, whom every ticket is for
API_NAMES = ("Atera (read-write)", "Atera")   # the APIs page entries, tried in this order for each operation
# apis.call runs an action only with via 'apply' or 'test' (apis.ACTION_VIAS), and logs.db's api_calls.via allows
# only 'chat', 'claude', 'test', 'apply'. A setting Edith chose ('auto') is her standing approval, so the sync's
# calls are recorded as 'apply' until a 'tasklists' via exists (see the report: apis.ACTION_VIAS + logs migration).
CALL_VIA = "apply"
MAX_ATTEMPTS = 5                       # a refused call is tried this many times in all, then left 'failed'
POLL_MINUTES = 10                      # how often Atera is read back
MAX_PAGES = 50                         # Customer's tickets: up to 50 pages of 50
TICKET_LOOKUPS = 20                    # linked tickets outside Automated Tickets read one by one, per poll
TITLE_MAX = 110
NOTE_MAX = 1900                        # apis.TEXT_MAX is 2000
MARK = "(Tasklists)"                   # ends every note the sync writes: how its own comments are told apart

OP_CREATE, OP_NOTE, OP_PRIORITY, OP_STATUS = "Create ticket", "Add internal note", "Change ticket priority", \
    "Change ticket status"
ACTIONS = {"create": OP_CREATE, "note": OP_NOTE, "priority": OP_PRIORITY, "status": OP_STATUS}
OP_TICKETS, OP_TICKET, OP_COMMENTS = "Customer's tickets", "Ticket", "Ticket comments"
STATUSES = ("Resolved", "Closed")      # the only statuses the sync ever sets
CLOSED = {"resolved", "closed"}

PRIORITY_BY_CRITICALITY = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"}
PRIORITY_BY_COLOUR = {"🟥": "Critical", "🟧": "High", "🟨": "Medium", "⬜": "Low", "🔚": "Low"}

_PREFIX = re.compile(r"^\s*\[(?P<prefix>[A-Z][A-Z0-9]*)-(?P<number>\d+)(?P<suffix>[a-z]?)\]")   # "[W-59] title"
_REF = re.compile(r"^(?P<prefix>[A-Z][A-Z0-9]*)-(?P<number>\d+)(?P<suffix>[a-z]?)$")
_EXCEPTION = re.compile(r"\bEX-\d+\b")
_STAMP_TAIL = re.compile(r"\s*\*\([^()]*\)\*\s*$")              # a step's closing "*(2026-12-01 17:05Z, Lumi)*"
_STAMPS = re.compile(r"\*\((?:added|done)[^()]*\)\*")             # "*(added …)*", "*(done …)*"
_FIELDS = re.compile(r"\[[a-z][a-z0-9_]*:: [^\]]*\]")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w-])(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\w-])")
_LONG_TOKEN = re.compile(r"\b(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{32,}\b")


class SyncError(RuntimeError):
    """Something the sync can't do this run (no Atera operation set up, nobody to propose to)."""


# ------------------------------------------------------------------ helpers
def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(text: str | None) -> datetime | None:
    try:
        return datetime.strptime(text or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _day(lst, at: str | None) -> str:
    """The list's own date (Pacific for Edith's lists) of a task_events time."""
    return S.today_in(lst["timezone"], _parse_time(at) or datetime.now(timezone.utc))


def norm_ref(ref: str) -> str | None:
    """W-01 and W-1 are the same item: the number without its padding."""
    m = _REF.match((ref or "").strip())
    return f"{m['prefix']}-{int(m['number'])}{m['suffix']}" if m else None


def clean(text: str) -> str:
    """Plain text safe for a ticket: Markdown marks off, and no passwords, keys, tokens, email addresses or phone
    numbers (a plus, not a guarantee: the lists shouldn't hold them in the first place)."""
    text = _LINK.sub(r"\1", text or "")
    text = text.replace("**", "").replace("`", "").replace("~~", "")
    text = apis.redact_text(text)
    text = _EMAIL.sub("[email]", text)
    text = _PHONE.sub("[phone]", text)
    text = _LONG_TOKEN.sub("[redacted]", text)
    return text


def _one_line(text: str) -> str:
    return " ".join((text or "").split())


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _sentence(text: str) -> str:
    text = text.strip()
    return text if text.endswith((".", "!", "?", "…")) else text + "."


def _item(markdown: str | None) -> T.Item | None:
    return T.Item(lines=markdown.split("\n")) if markdown else None


def priority_of(item: T.Item | None, colour: str | None = None) -> str:
    """Criticality first; else the colour (🟥 Critical, 🟧 High, 🟨 Medium, ⬜/🔚 Low)."""
    if item is not None:
        crit = (item.fields.get("criticality") or "").strip().lower()
        if crit in PRIORITY_BY_CRITICALITY:
            return PRIORITY_BY_CRITICALITY[crit]
        if colour is None:
            colour = item.box if item.box in T.OPEN_BOXES else (item.was or None)
    return PRIORITY_BY_COLOUR.get(colour or "", "Low")


def _step_text(step: dict) -> str:
    return _STAMP_TAIL.sub("", step["text"]).strip()


def summary_of(item: T.Item) -> str:
    """The item's first paragraph without its bold ID + title, stamps and fields: a short plain-text summary."""
    first = item.lines[0][len("- ") + len(item.box) + 1:]
    first = re.sub(r"^\*\*[A-Z][A-Z0-9]*-\d+[a-z]?[ \t]+.*?\*\*:?", "", first)
    parts = [first] + [line.strip() for line in item.lines[1:item.first_paragraph + 1]]
    text = _FIELDS.sub("", _STAMPS.sub("", " ".join(parts)))
    return _cut(_one_line(clean(text)), 600)


def item_link(settings, list_id: int, ref: str) -> str:
    base = (getattr(settings, "public_url", "") or "").rstrip("/")
    return f"{base}/tasklists#list/{list_id}/{ref}"


# --------------------------------------------------------- Atera operations
def operation(conn: sqlite3.Connection, name: str) -> sqlite3.Row | None:
    """The enabled operation `name` on an enabled Atera API from the APIs page (API_NAMES first, then any API whose
    name starts with "Atera"), with api_name like allowed_operations gives it (propose_batch needs it)."""
    rows = conn.execute(
        "SELECT o.*, a.name AS api_name FROM api_operations o JOIN apis a ON a.id = o.api_id"
        " WHERE o.enabled = 1 AND a.enabled = 1 AND o.name = ? COLLATE NOCASE AND a.name LIKE 'Atera%'",
        (name,)).fetchall()
    order = {n.lower(): i for i, n in enumerate(API_NAMES)}
    rows.sort(key=lambda r: (order.get(r["api_name"].lower(), len(order)), r["api_name"].lower()))
    return rows[0] if rows else None


def _call(conn, settings, name: str, params: dict, user_id: int | None) -> apis.CallResult:
    op = operation(conn, name)
    if op is None:
        raise SyncError(f"There's no enabled Atera operation “{name}” on the APIs page.")
    return apis.call(conn, settings, op["id"], params, user_id=user_id, via=CALL_VIA)


def _items_of(data) -> list[dict]:
    """A list answer ({"items": [...]}, or a bare list) as its rows."""
    if isinstance(data, dict):
        for key in ("items", "Items", "data", "value"):
            if isinstance(data.get(key), list):
                return [r for r in data[key] if isinstance(r, dict)]
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _get(row: dict, *keys, default=None):
    lower = {str(k).lower(): v for k, v in row.items()}
    for key in keys:
        if lower.get(key.lower()) not in (None, ""):
            return lower[key.lower()]
    return default


def _new_ticket_number(data) -> str | None:
    """Create ticket's answer: Atera gives {"ActionID": 612}; other shapes are read too."""
    if isinstance(data, dict):
        found = _get(data, "ActionID", "TicketID", "TicketId", "id")
        if found is not None and str(found).isdigit():
            return str(found)
    return None


# ---------------------------------------------------------- event → calls
def calls_for(lst: sqlite3.Row, ev: sqlite3.Row, settings) -> list[tuple[str, dict]]:
    """The Atera calls one task_events row needs: [(kind, payload)], in order. [] for none."""
    if ev["via"] == VIA or not ev["item_ref"]:
        return []
    ref, op, who = ev["item_ref"], ev["op"], _one_line(ev["who"])
    day = _day(lst, ev["at"])
    before, after = _item(ev["before"]), _item(ev["after"])
    if op == "add" and after is not None:
        return [("create", create_payload(lst, after, settings, day))]
    if op == "step" and after is not None:
        old = len(before.steps) if before is not None else 0
        out = []
        for step in after.steps[old:]:
            text = clean(_one_line(_step_text(step)))
            out.append(("note", {"text": f"Update {day} ({_one_line(step['who']) or who}): {_sentence(text)} {MARK}"}))
        return out
    if op in ("recolour", "field") and before is not None and after is not None:
        if op == "field" and before.fields.get("criticality") == after.fields.get("criticality"):
            return []                                         # another field (ticket, owner, due …): nothing to say
        old, new = priority_of(before), priority_of(after)
        what = (f"recoloured {before.box} → {after.box}" if op == "recolour" else
                f"criticality {before.fields.get('criticality') or 'none'} → {after.fields.get('criticality') or 'none'}")
        if old == new:
            return [("note", {"text": f"{ref} {what} in Tasklists {day} ({who}); the priority stays {new}. {MARK}"})]
        return [("priority", {"priority": new}),
                ("note", {"text": f"Priority {old} → {new}: {ref} {what} in Tasklists {day} ({who}). {MARK}"})]
    if op == "tick" and after is not None:
        old = len(before.steps) if before is not None else 0
        closing = clean(_one_line(_step_text(after.steps[-1]))) if len(after.steps) > old else ""
        first = " ".join(after.lines[:after.first_paragraph + 1])
        status = "Closed" if _EXCEPTION.search(closing) or _EXCEPTION.search(first) else "Resolved"
        text = (f"Done {day} ({who}): {_sentence(closing)} {MARK}" if closing else
                f"Ticked done in Tasklists {day} ({who}). {MARK}")
        return [("note", {"text": text}), ("status", {"status": status})]
    if op == "reopen":
        return [("note", {"text": f"{ref} reopened in Tasklists {day} ({who}); the ticket's status is left as it "
                                  f"is. {MARK}"})]
    if op == "title" and after is not None:
        return [("note", {"text": f"{ref} retitled in Tasklists {day} ({who}): {clean(after.title)}. The ticket "
                                  f"keeps its title. {MARK}"})]
    if op == "undo" and ev["after"] is not None:
        return [("note", {"text": f"A change was undone in Tasklists {day} ({who}): "
                                  f"{clean(_one_line(ev['summary']))}. {MARK}"})]
    return []


def create_payload(lst: sqlite3.Row, item: T.Item, settings, day: str) -> dict:
    added = (item.added or {}).get("date") or day
    priority = priority_of(item)
    title = _cut(f"[{item.ref}] {_one_line(clean(item.title))}", TITLE_MAX)
    summary = summary_of(item)
    description = f'OPEN | {item.ref} from "{_one_line(lst["title"])}" (Mnemerynne) | added {added}\n\n' + \
        (f"{summary}\n\n" if summary else "") + item_link(settings, lst["id"], item.ref)
    return {"title": title, "description": description[:NOTE_MAX], "endUserId": END_USER_ID, "priority": priority,
            "type": "Problem" if item.prefix == "T" else "Request",
            "impact": "Major" if priority == "Critical" else "Minor"}


def _params(row: sqlite3.Row, ticket: str | None) -> dict:
    payload = json.loads(row["payload"] or "{}")
    if row["kind"] == "create":
        return payload
    if row["kind"] == "note":
        return {"ticketId": int(ticket), "text": _cut(payload["text"], NOTE_MAX)}
    if row["kind"] == "priority":
        return {"ticketId": int(ticket), "priority": payload["priority"]}
    if payload.get("status") not in STATUSES:                 # never reopen, never anything but Resolved/Closed
        raise SyncError(f"The sync only sets a ticket to {' or '.join(STATUSES)}.")
    return {"ticketId": int(ticket), "status": payload["status"]}


# ------------------------------------------------------------------- queue
def _queue(tconn, lst, settings) -> int:
    """New task_events of one list → outbox rows; the cursor moves past them. A list seen for the first time starts
    at its newest event (changes from now on; its existing items are matched or given tickets by the poll)."""
    cur = tconn.execute("SELECT event_id FROM atera_cursor WHERE list_id = ?", (lst["id"],)).fetchone()
    newest = tconn.execute("SELECT coalesce(max(id), 0) FROM task_events WHERE list_id = ?", (lst["id"],)).fetchone()[0]
    if cur is None:
        with db.transaction(tconn):
            tconn.execute("INSERT INTO atera_cursor(list_id, event_id) VALUES (?, ?)", (lst["id"], newest))
        return 0
    queued = 0
    events = tconn.execute("SELECT * FROM task_events WHERE list_id = ? AND id > ? ORDER BY id",
                           (lst["id"], cur["event_id"])).fetchall()
    with db.transaction(tconn):
        for ev in events:
            for seq, (kind, payload) in enumerate(calls_for(lst, ev, settings)):
                queued += tconn.execute(
                    "INSERT OR IGNORE INTO atera_outbox(list_id, item_ref, event_id, seq, kind, payload, mode)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (lst["id"], ev["item_ref"], ev["id"], seq, kind, json.dumps(payload, ensure_ascii=False),
                     lst["atera"])).rowcount
        if events:
            tconn.execute("UPDATE atera_cursor SET event_id = ?, updated_at = ? WHERE list_id = ?",
                          (events[-1]["id"], _now(), lst["id"]))
    return queued


def _skip_cursor(tconn, lst) -> None:
    """A list with the sync off: its cursor follows its newest event, so turning it on later starts from then."""
    with db.transaction(tconn):
        tconn.execute("UPDATE atera_cursor SET event_id = (SELECT coalesce(max(id), 0) FROM task_events"
                      " WHERE list_id = ?), updated_at = ? WHERE list_id = ?", (lst["id"], _now(), lst["id"]))


def _mark(tconn, row_id: int, **values) -> None:
    values["updated_at"] = _now()
    cols = ", ".join(f"{k} = ?" for k in values)
    with db.transaction(tconn):
        tconn.execute(f"UPDATE atera_outbox SET {cols} WHERE id = ?", (*values.values(), row_id))


def _refused(tconn, row, error: str, out: dict) -> None:
    attempts = row["attempts"] + 1
    gave_up = attempts >= MAX_ATTEMPTS
    _mark(tconn, row["id"], attempts=attempts, last_error=_cut(error, 500),
          status="failed" if gave_up else "pending")
    out["gave_up" if gave_up else "retrying"] += 1


def _save_ticket(tconn, list_id: int, ref: str, ticket: str) -> None:
    S.set_field(tconn, list_id, ref, "ticket", ticket, who=WHO, via=VIA)


# -------------------------------------------------------------------- send
def _send(conn, settings, tconn, lists: list, user_id: int | None, out: dict) -> None:
    """Pending outbox rows: run now (auto) or into this run's one proposal batch (propose)."""
    batch: list[tuple[sqlite3.Row, dict, int]] = []           # (operation, params, outbox id)
    limit = getattr(settings, "proposal_batch_max", 25)
    for lst in lists:
        waiting: set[str] = set()                             # items whose earlier row hasn't gone yet
        rows = tconn.execute("SELECT * FROM atera_outbox WHERE list_id = ? AND status = 'pending' ORDER BY id",
                             (lst["id"],)).fetchall()
        for row in rows:
            ref = row["item_ref"]
            if ref in waiting:
                continue
            item = tconn.execute("SELECT * FROM task_items WHERE list_id = ? AND ref = ?", (lst["id"], ref)).fetchone()
            if item is None:
                _mark(tconn, row["id"], status="skipped", last_error="The item is gone.")
                out["skipped"] += 1
                continue
            ticket = item["ticket"] if item["ticket"] and str(item["ticket"]).isdigit() else None
            if row["kind"] == "create" and ticket:
                _mark(tconn, row["id"], status="skipped", ticket=ticket, last_error="It already has a ticket.")
                out["skipped"] += 1
                continue
            if row["kind"] != "create" and not ticket:
                waiting.add(ref)                              # its ticket is still to be made (or matched)
                continue
            try:
                params = _params(row, ticket)
            except SyncError as exc:
                _mark(tconn, row["id"], status="failed", last_error=str(exc))
                out["failed"] += 1
                continue
            name = ACTIONS[row["kind"]]
            if lst["atera"] == "propose":
                op = operation(conn, name)
                if op is None:
                    out["errors"].append(f"There's no enabled Atera operation “{name}” on the APIs page.")
                    waiting.add(ref)
                    continue
                if len(batch) < limit:
                    batch.append((op, params, row["id"]))
                waiting.add(ref)                              # the rest of this item waits for the batch's outcome
                continue
            try:
                result = _call(conn, settings, name, params, user_id)
            except (SyncError, apis.ApiError) as exc:
                _refused(tconn, row, str(exc), out)
                waiting.add(ref)
                continue
            if not result.ok:
                _refused(tconn, row, f"{result.api_name} refused it: {result.error}", out)
                waiting.add(ref)
                continue
            made = _new_ticket_number(result.data) if row["kind"] == "create" else None
            _mark(tconn, row["id"], status="sent", mode="auto", attempts=row["attempts"] + 1, last_error=None,
                  call_id=result.call_id or None, ticket=made or ticket)
            out["sent"] += 1
            if row["kind"] == "create":
                if made:
                    _save_ticket(tconn, lst["id"], ref, made)
                    out["created"] += 1
                else:                                         # the poll matches it by its [ID] prefix
                    waiting.add(ref)
    if batch:
        _propose(conn, settings, tconn, batch, user_id, out)


def _propose(conn, settings, tconn, batch, user_id, out) -> None:
    from mnemerynne import proposals

    if user_id is None:
        out["errors"].append("Nobody to propose the Atera changes to (no admin user); they wait.")
        return
    caller = SimpleNamespace(user_id=user_id, conversation_id=None)
    try:
        proposal_id = proposals.propose_batch(conn, caller, [(op, params) for op, params, _ in batch], settings)
    except (apis.ApiError, proposals.ProposalError) as exc:
        out["errors"].append(f"The Atera proposal wasn't made: {exc}")
        return
    for index, (_, params, row_id) in enumerate(batch):
        _mark(tconn, row_id, status="proposed", mode="propose", proposal_id=proposal_id, proposal_item=index)
    out["proposed"] += len(batch)
    out["proposal_id"] = proposal_id


def _read_proposals(conn, tconn, out: dict) -> None:
    """What Edith did with earlier batches: applied rows are sent; declined ones stay declined; a failed or expired
    one goes back to pending (it counts as an attempt)."""
    rows = tconn.execute("SELECT * FROM atera_outbox WHERE status = 'proposed' ORDER BY id").fetchall()
    cache: dict[int, sqlite3.Row | None] = {}
    for row in rows:
        pid = row["proposal_id"]
        if pid not in cache:
            cache[pid] = conn.execute("SELECT status, payload FROM agent_proposals WHERE id = ?", (pid,)).fetchone()
        prop = cache[pid]
        if prop is None:
            _refused(tconn, row, "Its proposal is gone.", out)
            continue
        items = json.loads(prop["payload"] or "{}").get("items", [])
        entry = items[row["proposal_item"]] if row["proposal_item"] is not None and \
            row["proposal_item"] < len(items) else {}
        state = entry.get("status", "pending")
        if state == "applied":
            call_id = (entry.get("result_url") or "").rsplit("/", 1)[-1]
            _mark(tconn, row["id"], status="sent", call_id=int(call_id) if call_id.isdigit() else None)
            out["sent"] += 1
        elif state == "declined" or (state == "pending" and prop["status"] in ("dismissed", "rejected")):
            _mark(tconn, row["id"], status="declined", last_error="Edith left it out of the batch.")
        elif state == "failed":
            _refused(tconn, row, entry.get("error") or "Atera refused it.", out)
        elif prop["status"] in ("expired", "stale"):
            _refused(tconn, row, f"The proposal {prop['status']} before it was applied.", out)


# -------------------------------------------------------------------- poll
def _all_tickets(conn, settings, user_id) -> list[dict]:
    """Every ticket of Automated Tickets, page by page. Raises SyncError when a page can't be read (a half list
    must never lead to new tickets)."""
    found: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        result = _call(conn, settings, OP_TICKETS, {"customerId": CUSTOMER_ID, "page": page, "itemsInPage": 50}, user_id)
        if not result.ok:
            raise SyncError(f"Atera's ticket list couldn't be read: {result.error}")
        rows = _items_of(result.data)
        found.extend(rows)
        total = _get(result.data, "totalPages", "TotalPages") if isinstance(result.data, dict) else None
        if len(rows) < 50 or (isinstance(total, int) and page >= total):
            break
    return found


def _ticket_no(t: dict) -> str | None:
    found = _get(t, "TicketID", "TicketId", "TicketNumber")
    return str(found) if found is not None else None


def _fingerprint(t: dict) -> str:
    return "|".join(str(_get(t, k, default="")) for k in
                    ("TicketStatus", "LastEndUserCommentTimestamp", "LastTechnicianCommentTimestamp",
                     "LastModified", "ModifiedDate", "LastModifiedDate"))


def _attention(tconn, list_id: int, ref: str, reason: str, ticket: str, detail: str) -> bool:
    """Raise a flag once (True when it is new)."""
    with db.transaction(tconn):
        return bool(tconn.execute(
            "INSERT OR IGNORE INTO atera_attention(list_id, item_ref, reason, ticket, detail) VALUES (?, ?, ?, ?, ?)",
            (list_id, ref, reason, ticket, detail)).rowcount)


def _clear(tconn, list_id: int, ref: str, reason: str) -> None:
    with db.transaction(tconn):
        tconn.execute("UPDATE atera_attention SET cleared_at = ? WHERE list_id = ? AND item_ref = ? AND reason = ?"
                      " AND cleared_at IS NULL", (_now(), list_id, ref, reason))


def _poll(conn, settings, tconn, lists: list, user_id, out: dict) -> None:
    tickets = _all_tickets(conn, settings, user_id)
    by_ref: dict[str, list[dict]] = defaultdict(list)
    by_no: dict[str, dict] = {}
    for t in tickets:
        no = _ticket_no(t)
        if no:
            by_no[no] = t
        m = _PREFIX.match(str(_get(t, "TicketTitle", "Title", default="")))
        if m:
            by_ref[f"{m['prefix']}-{int(m['number'])}{m['suffix']}"].append(t)
    known = {norm_ref(r[0]) for r in tconn.execute("SELECT ref FROM task_items")}
    for ref, found in sorted(by_ref.items()):
        if ref not in known:
            for t in found:
                out["orphans"].append({"ticket": _ticket_no(t), "ref": ref,
                                       "title": str(_get(t, "TicketTitle", "Title", default="")),
                                       "status": str(_get(t, "TicketStatus", default=""))})
    lookups = 0
    for lst in lists:
        items = tconn.execute("SELECT * FROM task_items WHERE list_id = ? ORDER BY id", (lst["id"],)).fetchall()
        for item in items:
            ticket = item["ticket"] if item["ticket"] and str(item["ticket"]).isdigit() else None
            if ticket is None:
                _match(conn, settings, tconn, lst, item, by_ref.get(norm_ref(item["ref"]) or "", []), out)
                continue
            t = by_no.get(ticket)
            if t is None and lookups < TICKET_LOOKUPS:        # linked to a ticket outside Automated Tickets
                lookups += 1
                result = _call(conn, settings, OP_TICKET, {"ticketId": int(ticket)}, user_id)
                t = result.data if result.ok and isinstance(result.data, dict) else None
            if t is None:
                continue
            _follow(conn, settings, tconn, lst, item, ticket, t, user_id, out)
        with db.transaction(tconn):
            tconn.execute("UPDATE atera_cursor SET matched_at = ? WHERE list_id = ?", (_now(), lst["id"]))


def _match(conn, settings, tconn, lst, item, found: list[dict], out: dict) -> None:
    """An item with no ticket: one [ID] match → saved; several → flagged; none and open → a ticket is made."""
    ref = item["ref"]
    numbers = sorted({n for n in (_ticket_no(t) for t in found) if n}, key=int)
    if len(numbers) == 1:
        _save_ticket(tconn, lst["id"], ref, numbers[0])
        _clear(tconn, lst["id"], ref, "duplicate")
        out["matched"] += 1
        return
    if len(numbers) > 1:
        _attention(tconn, lst["id"], ref, "duplicate", ",".join(numbers),
                   f"[{ref}] is the title prefix of tickets {', '.join('#' + n for n in numbers)}; "
                   f"set the item's ticket by hand.")
        out["duplicates"].append({"list_id": lst["id"], "ref": ref, "tickets": numbers})
        return
    # No match: nothing is made (Edith, 2026-12-01: "only new items"; tasks that predate the sync get their tickets
    # in a manual audit). Items added after the sync was switched on get theirs from their 'add' event; older open
    # ones without a ticket are listed in `unlinked` (and by unlinked()) for that audit.
    if not item["done"]:
        out.setdefault("unlinked", []).append({"list_id": lst["id"], "ref": ref, "title": item["title"]})


def _follow(conn, settings, tconn, lst, item, ticket: str, t: dict, user_id, out: dict) -> None:
    """A linked ticket: its status against the item's, and new comments from people."""
    status = str(_get(t, "TicketStatus", "Status", default=""))
    ref = item["ref"]
    if status.lower() in CLOSED and not item["done"]:
        _attention(tconn, lst["id"], ref, "ticket_closed", ticket,
                   f"Ticket #{ticket} is {status} in Atera but {ref} is open: tick it here, or reopen the ticket.")
    else:
        _clear(tconn, lst["id"], ref, "ticket_closed")
    fp = _fingerprint(t)
    seen = tconn.execute("SELECT fingerprint FROM atera_tickets WHERE ticket = ?", (ticket,)).fetchone()
    with db.transaction(tconn):
        tconn.execute(
            "INSERT INTO atera_tickets(ticket, list_id, item_ref, title, status, priority, fingerprint, seen_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(ticket) DO UPDATE SET list_id = excluded.list_id,"
            " item_ref = excluded.item_ref, title = excluded.title, status = excluded.status,"
            " priority = excluded.priority, seen_at = excluded.seen_at",
            (ticket, lst["id"], ref, str(_get(t, "TicketTitle", "Title", default="")), status,
             str(_get(t, "TicketPriority", "Priority", default="")), seen["fingerprint"] if seen else "", _now()))
    if seen is not None and seen["fingerprint"] == fp:
        return                                                # nothing new on it since the last look
    result = _call(conn, settings, OP_COMMENTS, {"ticketId": int(ticket)}, user_id)
    if not result.ok:
        out["errors"].append(f"Comments of #{ticket} couldn't be read: {result.error}")
        return
    for c in _items_of(result.data):
        text = str(_get(c, "Comment", "CommentText", "Text", "HtmlComment", default="")).strip()
        if not text or MARK in text:
            continue                                          # empty, or one of the sync's own notes
        author = _get(c, "TechnicianFullName", "EndUserFullName", "Author", "CreatorName")
        if author is None:
            author = " ".join(str(_get(c, k, default="")) for k in ("FirstName", "LastName")).strip()
        author = _EMAIL.sub("[email]", str(author or ""))
        at = str(_get(c, "Date", "CreatedOn", "CommentDate", "Timestamp", default="")) or None
        key = _get(c, "CommentID", "CommentId", "ID", "Id")
        if key is None:
            key = hashlib.sha1(f"{at}|{author}|{text}".encode()).hexdigest()
        internal = bool(_get(c, "IsInternal", "Internal", default=False))
        with db.transaction(tconn):
            out["comments"] += tconn.execute(
                "INSERT OR IGNORE INTO atera_comments(list_id, item_ref, ticket, comment_key, at, author, internal, text)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (lst["id"], ref, ticket, str(key), at, author, int(internal), text[:4000])).rowcount
    with db.transaction(tconn):
        tconn.execute("UPDATE atera_tickets SET fingerprint = ? WHERE ticket = ?", (fp, ticket))


# --------------------------------------------------------------------- run
def _owner(conn, lists: list) -> int | None:
    """Who the sync acts as (and proposes to): the first list's maker, else the first Mnemerynne admin."""
    for lst in lists:
        if lst["created_by"]:
            return lst["created_by"]
    row = conn.execute("SELECT id FROM users WHERE role = 'admin' ORDER BY id LIMIT 1").fetchone()
    return row["id"] if row else None


def _due_poll(tconn) -> bool:
    row = tconn.execute("SELECT value FROM atera_state WHERE key = 'polled_at'").fetchone()
    last = _parse_time(row["value"]) if row else None
    return last is None or datetime.now(timezone.utc) - last >= timedelta(minutes=POLL_MINUTES)


def sync(conn: sqlite3.Connection, settings, tconn: sqlite3.Connection, *, poll: bool | None = None,
         user_id: int | None = None) -> dict:
    """One run (the worker calls it every few minutes). `poll`: read Atera back now (True), not (False), or when
    POLL_MINUTES have passed (None). `user_id`: who the calls and the proposal belong to (default: the lists' maker,
    else the first admin). Returns what it did."""
    out = {"lists": 0, "queued": 0, "sent": 0, "created": 0, "proposed": 0, "proposal_id": None, "retrying": 0,
           "gave_up": 0, "failed": 0, "skipped": 0, "matched": 0, "duplicates": [], "needs_attention": 0,
           "comments": 0, "orphans": [], "polled": False, "errors": []}
    all_lists = tconn.execute("SELECT * FROM task_lists WHERE kind = 'list' ORDER BY id").fetchall()
    on = [lst for lst in all_lists if lst["atera"] in ("auto", "propose")]
    for lst in all_lists:
        if lst["atera"] == "off" and tconn.execute("SELECT 1 FROM atera_cursor WHERE list_id = ?",
                                                   (lst["id"],)).fetchone():
            _skip_cursor(tconn, lst)
    out["lists"] = len(on)
    if not on:
        return out
    owner = user_id if user_id is not None else _owner(conn, on)
    _read_proposals(conn, tconn, out)
    for lst in on:
        out["queued"] += _queue(tconn, lst, settings)
    _send(conn, settings, tconn, on, owner, out)
    if poll or (poll is None and _due_poll(tconn)):
        try:
            _poll(conn, settings, tconn, on, owner, out)
            out["polled"] = True
            with db.transaction(tconn):
                tconn.execute("INSERT INTO atera_state(key, value) VALUES ('polled_at', ?) ON CONFLICT(key)"
                              " DO UPDATE SET value = excluded.value", (_now(),))
        except (SyncError, apis.ApiError) as exc:
            out["errors"].append(str(exc))
        if out["queued"]:                                     # tickets the poll found missing go out in this run
            _send(conn, settings, tconn, on, owner, out)
    out["needs_attention"] = len(needs_attention(tconn, [lst["id"] for lst in on]))
    return out


# ------------------------------------------------------------- for the page
def needs_attention(tconn, list_ids: list[int]) -> list[dict]:
    """Open "Needs Edith" flags: a ticket closed in Atera while its item is open, or an [ID] on several tickets."""
    if not list_ids:
        return []
    rows = tconn.execute(
        f"SELECT * FROM atera_attention WHERE cleared_at IS NULL AND list_id IN ({','.join('?' * len(list_ids))})"
        f" ORDER BY id", list(list_ids)).fetchall()
    return [dict(r) for r in rows]


def ticket_comments(tconn, list_id: int, ref: str) -> list[dict]:
    """Comments people added to the item's ticket in Atera, oldest first."""
    rows = tconn.execute("SELECT * FROM atera_comments WHERE list_id = ? AND item_ref = ? ORDER BY id",
                         (list_id, ref)).fetchall()
    return [dict(r) for r in rows]


def failures(tconn, list_ids: list[int]) -> list[dict]:
    """Calls Atera refused MAX_ATTEMPTS times (for Health and the item's panel)."""
    if not list_ids:
        return []
    rows = tconn.execute(
        f"SELECT * FROM atera_outbox WHERE status = 'failed' AND list_id IN ({','.join('?' * len(list_ids))})"
        f" ORDER BY id", list(list_ids)).fetchall()
    return [dict(r) for r in rows]


def item_log(tconn, list_id: int, ref: str) -> list[dict]:
    """Everything the sync did or means to do for one item ("Atera #612: note added"), oldest first."""
    rows = tconn.execute("SELECT * FROM atera_outbox WHERE list_id = ? AND item_ref = ? ORDER BY id",
                         (list_id, ref)).fetchall()
    return [dict(r) for r in rows]
