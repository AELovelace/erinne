"""The Logs page and its API (docs/plans/worklogs.md §3.2–3.4, MN-26): days, app work logs and change logs as views
of log entries in tasks.db, one entry's details with its tasks and history, adding and changing entries one at a
time, and Health.

Permissions are the logs' files' (the same folder permissions as Files): a log with a live file is seen by whoever
can see that file and written by whoever may change it; a day's log without a file yet by whoever can see (write)
its side's Daily Work Logs folder. Every change is one small operation (worklogs_store), so two people or a person
and an agent never overwrite each other; a correction that is out of date answers 409 with the entry.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from mnemerynne import db, fs, worklogs as W, worklogs_files, worklogs_store as L
from mnemerynne.ingest import markdown
from mnemerynne.web.deps import api_user, get_db, get_settings, is_admin, page_user
from mnemerynne.web.tasklists import _who

router = APIRouter()
MAX_TEXT = 20000


@contextmanager
def _logs(conn: sqlite3.Connection):
    """tasks.db for this request (a lent connection; core's own before tasks.db exists)."""
    with db.lend(conn, L.FEATURE, "log_books") as t:
        yield t


def _refuse(exc: L.StoreError) -> HTTPException:
    if isinstance(exc, L.Stale):
        return HTTPException(409, {"message": str(exc), "entry": exc.item})
    return HTTPException(exc.status, str(exc))


# --------------------------------------------------------------- permissions
def visible_books(conn, t, user_id: int) -> list[sqlite3.Row]:
    """The logs this person can read."""
    access = fs.Access.of(conn, user_id)
    found = []
    for row in t.execute("SELECT * FROM log_books ORDER BY kind, day DESC, title"):
        if row["file_id"] is not None:
            file = conn.execute("SELECT id, collection_id, folder_id, claude_hidden FROM files WHERE id = ? AND "
                                "deleted_at IS NULL", (row["file_id"],)).fetchone()
            if file is not None and access.can_reach_file(file):
                found.append(row)
        elif row["kind"] == "daily":
            side = L.side(t, row["library_id"])
            if row["library_id"] is not None and access.can_read(row["library_id"], side["daily_folder_id"]):
                found.append(row)
        elif row["created_by"] == user_id:
            found.append(row)
    return found


def visible_sides(conn, t, user_id: int) -> list[dict]:
    """The sides (libraries with a Daily Work Logs folder) this person can read, with whether they may write."""
    access = fs.Access.of(conn, user_id)
    out = []
    for r in t.execute("SELECT * FROM log_sides WHERE daily_folder_id IS NOT NULL ORDER BY library_id"):
        if not access.can_read(r["library_id"], r["daily_folder_id"]):
            continue
        name = conn.execute("SELECT name FROM collections WHERE id = ?", (r["library_id"],)).fetchone()
        out.append({"library_id": r["library_id"], "name": name["name"] if name else f"Library {r['library_id']}",
                    "daily_folder_id": r["daily_folder_id"], "timezone": r["timezone"], "live_from": r["live_from"],
                    "today": L.today(t, r["library_id"]),
                    "can_write": access.can_write(r["library_id"], r["daily_folder_id"])})
    return out


def _can_write_book(conn, t, user_id: int, row) -> bool:
    access = fs.Access.of(conn, user_id)
    if row["file_id"] is not None:
        file = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (row["file_id"],)).fetchone()
        return file is not None and access.can_write_file(file)
    if row["kind"] == "daily":
        side = L.side(t, row["library_id"])
        return row["library_id"] is not None and access.can_write(row["library_id"], side["daily_folder_id"])
    return row["created_by"] == user_id


def _side_for(conn, t, user_id: int, library_id: int | None, *, write: bool = False) -> int:
    sides = visible_sides(conn, t, user_id)
    if library_id is None:
        if len(sides) != 1:
            raise HTTPException(400, "Say which library (library_id).")
        library_id = sides[0]["library_id"]
    side = next((s for s in sides if s["library_id"] == library_id), None)
    if side is None:
        raise HTTPException(404, "There are no work logs there you can see.")
    if write and not side["can_write"]:
        raise HTTPException(403, "You can read these work logs but not add to them.")
    return library_id


# ------------------------------------------------------------------ shapes
def _task_states(t, refs: list[str]) -> list[dict]:
    """Ref chips: each task's title, colour and whether it's done (P5)."""
    out = []
    for ref in refs:
        row = t.execute("SELECT ref, title, colour, done FROM task_items WHERE ref = ?", (ref,)).fetchone()
        out.append({"ref": ref, "title": row["title"] if row else None, "colour": row["colour"] if row else None,
                    "done": bool(row["done"]) if row else None, "known": row is not None})
    return out


def _entry_out(t, found: dict, *, user_id: int, html: bool = True, topic: str | None = None) -> dict:
    out = {k: found[k] for k in ("id", "kind", "at", "day", "who", "for_whom", "by_edith", "via", "title", "body",
                                 "tested", "tested_note", "struck", "struck_reason", "revision", "links")}
    out["mine"] = found["user_id"] == user_id
    out["refs"] = _task_states(t, found["refs"])
    out["change"] = found["change"]
    out["placements"] = found["placements"]
    if topic is not None:
        out["topic"] = topic
    if html:
        out["html"] = markdown.render_html(found["body"] or "", tasks=False)
    return out


def _topic_of(t, entry_id: int, book_id: int) -> str | None:
    row = t.execute("SELECT s.heading, s.role FROM log_placements p JOIN log_sections s ON s.id = p.section_id"
                    " WHERE p.entry_id = ? AND p.book_id = ?", (entry_id, book_id)).fetchone()
    return W.heading_text(row["heading"]) if row and row["role"] in ("topic", "completed") else None   # ☑️ ticks too


# --------------------------------------------------------------------- page
@router.get("/logs", response_class=HTMLResponse)
def logs_page(request: Request, user=Depends(page_user), conn: sqlite3.Connection = Depends(get_db)):
    return request.app.state.templates.TemplateResponse(request, "logs.html", {
        "user": user, "is_admin": is_admin(request, conn, user), "active": "logs",
        "statuses": [(k, *v) for k, v in W.STATUSES.items()], "tested": W.TESTED})


# --------------------------------------------------------------------- read
@router.get("/api/logs")
def places(user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """The left side: the sides with their recent days, every app log and change log, and the Health count."""
    with _logs(conn) as t:
        books = visible_books(conn, t, user["id"])
        sides = visible_sides(conn, t, user["id"])
        library_ids = [s["library_id"] for s in sides]
        days = [d for d in L.days(t, library_ids, limit=60)]
        groups: dict[str, list] = {"app": [], "change": []}
        for row in books:
            if row["kind"] == "daily":
                continue
            folder = None
            if row["file_id"] is not None:
                found = conn.execute("SELECT d.name FROM files f JOIN folders d ON d.id = f.folder_id WHERE f.id = ?",
                                     (row["file_id"],)).fetchone()
                folder = found["name"] if found else None
            count = t.execute("SELECT count(*) FROM log_placements WHERE book_id = ?", (row["id"],)).fetchone()[0]
            groups[row["kind"]].append({"id": row["id"], "title": row["title"], "short": L._system_name(row["title"]),
                                        "file_id": row["file_id"], "prefixes": L._from_csv(row["prefixes"]),
                                        "group": folder, "entries": count,
                                        "can_write": _can_write_book(conn, t, user["id"], row)})
        planned = t.execute("SELECT count(*) FROM log_changes c JOIN log_entries e ON e.id = c.entry_id"
                            " WHERE c.status = 'planned' AND e.struck = 0").fetchone()[0]
        health = len(L.health(t, library_ids))
    return {"sides": sides, "days": days, "apps": groups["app"], "changes": groups["change"],
            "planned": planned, "health_count": health, "me": {"id": user["id"], "who": _who(user)}}


def _filters(user_id: int, mine: bool, who: str | None) -> dict:
    return {"user_id": user_id if mine else None, "who": (who or None)}


@router.get("/api/logs/day")
def day_view(library_id: int | None = None, day: str | None = None, mine: bool = False, who: str | None = None,
             text: str | None = None, tested: str | None = None, ref: str | None = None,
             user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """A day: its entries in time order, each with the topic it's under in the daily log."""
    with _logs(conn) as t:
        library_id = _side_for(conn, t, user["id"], library_id)
        today = L.today(t, library_id)
        if day in (None, "", "today"):
            day = today
        elif day == "yesterday":
            day = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
        try:
            date.fromisoformat(day)
        except ValueError:
            raise HTTPException(400, "A day is yyyy-mm-dd.") from None
        book_row = L.day_book(t, library_id, day, create=False)
        found = L.entries(t, library_ids=[library_id], day=day, text=text, tested=tested, ref=ref,
                          newest_first=False, limit=1000, **_filters(user["id"], mine, who))
        entries = [_entry_out(t, e, user_id=user["id"], topic=_topic_of(t, e["id"], book_row["id"]) if book_row
                              else None) for e in found]
        can_write = any(s["can_write"] for s in visible_sides(conn, t, user["id"]) if s["library_id"] == library_id)
    return {"day": day, "today": today, "library_id": library_id, "entries": entries,
            "file_id": book_row["file_id"] if book_row else None, "can_write": can_write}


@router.get("/api/logs/book/{book_id}")
def book_view(book_id: int, mine: bool = False, who: str | None = None, text: str | None = None,
              tested: str | None = None, status: str | None = None, ref: str | None = None, limit: int = 300,
              user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """An app work log or a change log: its entries, newest first."""
    with _logs(conn) as t:
        rows = {r["id"]: r for r in visible_books(conn, t, user["id"])}
        row = rows.get(book_id)
        if row is None:
            raise HTTPException(404, "There's no such log.")
        found = L.entries(t, book_id=book_id, text=text, tested=tested, status=status or None, ref=ref,
                          limit=max(1, min(limit, 2000)), **_filters(user["id"], mine, who))
        entries = [_entry_out(t, e, user_id=user["id"]) for e in found]
        return {"book": {"id": row["id"], "kind": row["kind"], "title": row["title"], "file_id": row["file_id"],
                         "short": L._system_name(row["title"]), "prefixes": L._from_csv(row["prefixes"]),
                         "can_write": _can_write_book(conn, t, user["id"], row)},
                "entries": entries}


VIEWS = {"not-tested": {"tested": "unset"}, "untested": {"tested": "no"}, "planned": {"status": "planned"},
         "changes": {"kind": "change"}}


@router.get("/api/logs/find")
def find(view: str | None = None, text: str | None = None, ref: str | None = None, mine: bool = False,
         who: str | None = None, since: str | None = None, tested: str | None = None, status: str | None = None,
         user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """The saved views (Not tested, Planned changes, This week, Mine) and the search across every log."""
    kw: dict = dict(VIEWS.get(view or "", {}))
    if view == "this-week":
        kw["since"] = (date.today() - timedelta(days=7)).isoformat()
    if tested:
        kw["tested"] = tested
    if status:
        kw["status"] = status
    if since:
        kw["since"] = since
    with _logs(conn) as t:
        books = visible_books(conn, t, user["id"])
        visible = {r["id"] for r in books}
        libraries = sorted({r["library_id"] for r in books if r["library_id"] is not None})
        try:
            found = L.entries(t, library_ids=libraries, text=text, ref=ref, include_struck=False, limit=300,
                              **_filters(user["id"], mine, who), **kw)
        except L.StoreError as exc:
            raise _refuse(exc) from None
        found = [e for e in found if any(p["book_id"] in visible for p in e["placements"])]
        return {"entries": [_entry_out(t, e, user_id=user["id"]) for e in found]}


@router.get("/api/logs/entry/{entry_id}")
def one_entry(entry_id: int, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """An entry's details: its text, tasks, links, every log it's filed in, and its history (for undo)."""
    with _logs(conn) as t:
        found = _readable_entry(conn, t, user["id"], entry_id)
        out = _entry_out(t, found, user_id=user["id"])
        out["history"] = L.events(t, entry_id=entry_id, limit=50)
        out["can_write"] = _entry_writable(conn, t, user["id"], found)
    return out


@router.get("/api/logs/ref/{ref}")
def for_task(ref: str, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """A task's log entries, newest first (the Log section in Tasklists' details)."""
    with _logs(conn) as t:
        visible = {r["id"] for r in visible_books(conn, t, user["id"])}
        found = [e for e in L.entries(t, ref=ref.strip().upper(), limit=50)
                 if any(p["book_id"] in visible for p in e["placements"])]
        return {"ref": ref.upper(), "entries": [{"id": e["id"], "at": e["at"], "day": e["day"], "who": e["who"],
                                                 "title": e["title"], "tested": e["tested"],
                                                 "status": (e["change"] or {}).get("status"),
                                                 "struck": e["struck"]} for e in found]}


@router.get("/api/logs/health")
def health(user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    with _logs(conn) as t:
        sides = [s["library_id"] for s in visible_sides(conn, t, user["id"])]
        return {"problems": L.health(t, sides)}


def _readable_entry(conn, t, user_id: int, entry_id: int) -> dict:
    try:
        found = L.entry(t, entry_id)
    except L.StoreError as exc:
        raise _refuse(exc) from None
    visible = {r["id"] for r in visible_books(conn, t, user_id)}
    if not any(p["book_id"] in visible for p in found["placements"]):
        raise HTTPException(404, "There's no such entry.")
    return found


def _entry_writable(conn, t, user_id: int, found: dict) -> bool:
    rows = {r["id"]: r for r in visible_books(conn, t, user_id)}
    return all(p["book_id"] in rows and _can_write_book(conn, t, user_id, rows[p["book_id"]])
               for p in found["placements"])


# ------------------------------------------------------------------- write
class NewEntryBody(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(default="", max_length=MAX_TEXT)
    refs: list[str] = Field(default_factory=list, max_length=20)
    tested: str | None = None
    tested_note: str | None = Field(default=None, max_length=2000)
    links: list[str] = Field(default_factory=list, max_length=20)
    library_id: int | None = None
    topic: str | None = Field(default=None, max_length=300)
    # a change (Add change): its system's log id and the change's fields
    system_id: int | None = None
    status: str | None = None
    old: str | None = Field(default=None, max_length=4000)
    new: str | None = Field(default=None, max_length=4000)
    undo: str | None = Field(default=None, max_length=4000)
    why: str | None = Field(default=None, max_length=4000)


@router.post("/api/logs/entries")
def add(body: NewEntryBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    """Add an entry from the page (or a change, with system_id): filed like log_entry / log_change."""
    with _logs(conn) as t:
        library_id = _side_for(conn, t, user["id"], body.library_id, write=True)
        change = None
        if body.system_id is not None:
            rows = {r["id"]: r for r in visible_books(conn, t, user["id"])}
            system = rows.get(body.system_id)
            if system is None or system["kind"] != "change":
                raise HTTPException(404, "There's no such change log.")
            if not _can_write_book(conn, t, user["id"], system):
                raise HTTPException(403, "You can read this change log but not add to it.")
            change = {"system": str(system["id"]), "status": body.status or "done", "old": body.old, "new": body.new,
                      "undo": body.undo, "why": body.why}
        try:
            apps = L._app_books_for(t, L._clean_refs(body.refs), (), library_id)
        except L.StoreError as exc:
            raise _refuse(exc) from None
        for row in apps:
            if not _can_write_book(conn, t, user["id"], row):
                raise HTTPException(403, f"You can't add to {row['title']}.")
        try:
            found = L.add_entry(t, title=body.title, text=body.text, library_id=library_id, refs=body.refs,
                                tested=body.tested, tested_note=body.tested_note, links=body.links, topic=body.topic,
                                who=_who(user), user_id=user["id"], via="page", change=change)
        except L.StoreError as exc:
            raise _refuse(exc) from None
        worklogs_files.write_quietly(conn, settings, t, worklogs_files.placed_books(found), actor_id=user["id"],
                                     summary=f"entry {found['id']} ({_who(user)})")
        return _entry_out(t, found, user_id=user["id"])


class ChangeBody(BaseModel):
    add_text: str | None = Field(default=None, max_length=MAX_TEXT)
    tested: str | None = None
    tested_note: str | None = Field(default=None, max_length=2000)
    status: str | None = None
    title: str | None = Field(default=None, max_length=500)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    strike: str | None = Field(default=None, max_length=500)
    revision: int | None = None


@router.patch("/api/logs/entry/{entry_id}")
def change(entry_id: int, body: ChangeBody, user=Depends(api_user), conn=Depends(get_db),
           settings=Depends(get_settings)):
    """One change to an entry: add a line, tested, flip a change's status, correct (with revision), strike."""
    with _logs(conn) as t:
        found = _readable_entry(conn, t, user["id"], entry_id)
        if not _entry_writable(conn, t, user["id"], found):
            raise HTTPException(403, "You can see this entry but not change it.")
        try:
            found = L.update_entry(t, entry_id, who=_who(user), user_id=user["id"], via="page",
                                   add_text=body.add_text, tested=body.tested, tested_note=body.tested_note,
                                   status=body.status, title=body.title, text=body.text, strike=body.strike,
                                   revision=body.revision)
        except L.StoreError as exc:
            raise _refuse(exc) from None
        worklogs_files.write_quietly(conn, settings, t, worklogs_files.placed_books(found), actor_id=user["id"],
                                     summary=f"entry {entry_id} ({_who(user)})")
        out = _entry_out(t, found, user_id=user["id"])
        out["history"] = L.events(t, entry_id=entry_id, limit=50)
        out["can_write"] = True
        return out


@router.post("/api/logs/events/{event_id}/undo")
def undo(event_id: int, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    with _logs(conn) as t:
        ev = t.execute("SELECT entry_id FROM log_events WHERE id = ?", (event_id,)).fetchone()
        if ev is None or ev["entry_id"] is None:
            raise HTTPException(404, "There's no such change.")
        found = _readable_entry(conn, t, user["id"], ev["entry_id"])
        if not _entry_writable(conn, t, user["id"], found):
            raise HTTPException(403, "You can see this entry but not change it.")
        books = worklogs_files.placed_books(found)
        try:
            result = L.undo(t, event_id, who=_who(user), user_id=user["id"])
        except L.StoreError as exc:
            raise _refuse(exc) from None
        worklogs_files.write_quietly(conn, settings, t, books, actor_id=user["id"], summary=f"undo ({_who(user)})")
        return result


# ------------------------------------------------------------- settings
class SideBody(BaseModel):
    library_id: int
    daily_folder_id: int
    live_from: str | None = None


@router.put("/api/logs/sides")
def set_side(body: SideBody, request: Request, user=Depends(api_user), conn=Depends(get_db)):
    """An admin sets where a library's daily work logs go (its Daily Work Logs folder)."""
    if not is_admin(request, conn, user):
        raise HTTPException(403, "Only an admin sets where daily work logs go.")
    folder = conn.execute("SELECT collection_id FROM folders WHERE id = ? AND deleted_at IS NULL",
                          (body.daily_folder_id,)).fetchone()
    if folder is None or folder["collection_id"] != body.library_id:
        raise HTTPException(400, "That folder isn't in that library.")
    with _logs(conn) as t:
        return L.set_side(t, body.library_id, daily_folder_id=body.daily_folder_id,
                          live_from=body.live_from if body.live_from is not None else None)
