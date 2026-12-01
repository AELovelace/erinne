"""Live log files: write-through for the work logs (docs/plans/worklogs.md §2.3, MN-26).

Every log keeps its file and its ID. tasks.db is the truth; after a change, the log's current text is drawn from the
database and saved into its file as a new version ("edited via worklogs"), so Files, search, the drive, Versions and
old prompts that read a log by ID keep working. Any other text save of the file is refused (editing._tasklist_lock),
except the append-only fallback for daily logs (Q3, editing._worklog_fallback).

**Batched:** a log written in the last BATCH_SECONDS isn't written again at once; the worker's sweep (every
SWEEP_SECONDS) writes whatever is still behind, so thirty entries in a busy hour don't make thirty versions in a row.

A daily log gets its file on its first write: <Daily Work Logs>/<yyyy>/<mm>/<yyyy-mm-dd>/<yyyy-mm-dd>.md, folders
made as needed (the side's daily folder: log_sides). A new app or change log gets `000 - <NAME> ….md` in its folder.
"""

from __future__ import annotations

import hashlib
import io
import logging
import sqlite3
from datetime import datetime, timedelta, timezone

from mnemerynne import db, editing, worklogs_store as L
from mnemerynne.config import Settings

log = logging.getLogger("mnemerynne.worklogs")
VIA = "worklogs"
BATCH_SECONDS = 20
SWEEP_SECONDS = 20


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_name(row) -> str:
    if row["kind"] == "daily":
        return f"{row['day']}.md"
    title = row["title"]
    return title if title.lower().endswith(".md") else f"{title}.md"


def _make_file(conn, settings: Settings, tconn, row, data: bytes, actor_id: int | None) -> int | None:
    """Give a log its file. A daily log: in its side's Daily Work Logs/<yyyy>/<mm>/<day>/; others: their folder.
    Refuses (returns None, logged) when a file of that name is already there and isn't this log's."""
    from mnemerynne import fs
    from mnemerynne.ingest import store

    collection_id = row["library_id"]
    if collection_id is None:
        return None
    owner = actor_id or row["created_by"]
    if owner is None:
        first = conn.execute("SELECT id FROM users WHERE role = 'admin' AND active = 1 ORDER BY id LIMIT 1").fetchone()
        owner = first["id"] if first else None
    with db.core_of(conn) as core:
        if row["kind"] == "daily":
            side = L.side(tconn, collection_id)
            if side["daily_folder_id"] is None:
                return None                                       # this side has no daily logs folder set yet
            day = row["day"]
            folder_id = fs.ensure_path(core, collection_id, side["daily_folder_id"], [day[:4], day[5:7], day], owner)
        else:
            folder_id = row["folder_id"]
        name = _file_name(row)
        clash = core.execute("SELECT id FROM files WHERE collection_id = ? AND folder_id IS ? AND display_name = ?"
                             " AND deleted_at IS NULL", (collection_id, folder_id, name)).fetchone()
        if clash is not None:
            log.warning("Log %s: a file %r (%s) is already in its folder and isn't this log's; not writing it. "
                        "Move it in with the log move, or rename it.", row["id"], name, clash["id"])
            return None
        received = store.receive(io.BytesIO(data), name, settings)
        file_id = store.add_file(core, settings, received, collection_id, owner, folder_id=folder_id)[0]
    with L._WRITE, db.transaction(tconn):
        tconn.execute("UPDATE log_books SET file_id = ?, folder_id = ? WHERE id = ?", (file_id, folder_id, row["id"]))
    return file_id


def write_book(conn: sqlite3.Connection, settings: Settings, tconn: sqlite3.Connection, book_id: int, *,
               actor_id: int | None = None, summary: str = "updated", via: str = "web", force: bool = False) -> bool:
    """Write a log's current text into its file (making the file when it has none). Returns whether it wrote.
    Skipped (False) when the text is what was last written, or, unless `force`, when it was written in the last
    BATCH_SECONDS (the sweep writes it soon)."""
    row = L.book(tconn, book_id)
    revision = row["revision"]
    data = L.export(tconn, book_id).encode("utf-8")
    sha = _sha(data)
    if sha == row["written_sha"] and row["file_id"] is not None:
        _mark(tconn, book_id, revision, sha, touch_time=False)
        return False
    if not force and row["written_at"]:
        last = datetime.strptime(row["written_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - last < timedelta(seconds=BATCH_SECONDS):
            return False
    if row["file_id"] is None:
        if _make_file(conn, settings, tconn, row, data, actor_id) is None:
            return False
    else:
        exists = conn.execute("SELECT 1 FROM files WHERE id = ? AND deleted_at IS NULL", (row["file_id"],)).fetchone()
        if exists is None:
            log.warning("Log file %s is gone; the log stays in tasks.db.", row["file_id"])
            return False
        with db.core_of(conn) as core:
            editing.replace_content(core, settings, row["file_id"], data, expected=None,
                                    actor_id=actor_id or row["created_by"] or _any_admin(conn),
                                    via=via if via in ("web", "claude") else "web",
                                    summary=f"Work logs: {summary}"[:2000], edited_via=VIA, tasklist_write=True)
    _mark(tconn, book_id, revision, sha)
    return True


def _any_admin(conn) -> int | None:
    row = conn.execute("SELECT id FROM users WHERE role = 'admin' AND active = 1 ORDER BY id LIMIT 1").fetchone()
    return row["id"] if row else None


def _mark(tconn, book_id: int, revision: int, sha: str, touch_time: bool = True) -> None:
    with L._WRITE, db.transaction(tconn):
        if touch_time:
            tconn.execute("UPDATE log_books SET written_revision = ?, written_sha = ?, written_at = ? WHERE id = ?",
                          (revision, sha, L.now_utc(), book_id))
        else:
            tconn.execute("UPDATE log_books SET written_revision = ?, written_sha = ? WHERE id = ?",
                          (revision, sha, book_id))


def mark_current(tconn, book_id: int) -> None:
    """A log whose file already holds its text (just imported or made with that text): nothing to write."""
    row = L.book(tconn, book_id)
    _mark(tconn, book_id, row["revision"], _sha(L.export(tconn, book_id).encode("utf-8")), touch_time=False)


def write_quietly(conn, settings, tconn, book_ids, **kw) -> None:
    """write_book for after a change (already saved in tasks.db): a file that can't be written is logged, not
    refused; the sweep writes it again."""
    for book_id in dict.fromkeys(book_ids):
        try:
            write_book(conn, settings, tconn, book_id, **kw)
        except Exception:
            log.exception("Couldn't write log %s through to its file; the sweep will.", book_id)


def placed_books(found: dict) -> list[int]:
    return [p["book_id"] for p in found.get("placements", [])]


def sweep(conn, settings, tconn, now: datetime | None = None) -> int:
    """The worker's pass: write every log whose text is behind its file (changes inside a batch, today's daily log
    whose live To do moved with a task). Returns how many files were written."""
    written = 0
    ids = [r["id"] for r in L.unwritten(tconn)]
    for side in tconn.execute("SELECT DISTINCT library_id FROM log_books WHERE kind = 'daily'").fetchall():
        today = L.today(tconn, side["library_id"], now)
        row = tconn.execute("SELECT id FROM log_books WHERE kind = 'daily' AND library_id IS ? AND day = ?"
                            " AND file_id IS NOT NULL", (side["library_id"], today)).fetchone()
        if row is not None:
            ids.append(row["id"])                                # its To do follows the tasks
    for book_id in dict.fromkeys(ids):
        try:
            if write_book(conn, settings, tconn, book_id, summary="caught up", force=True):
                written += 1
        except Exception:
            log.exception("Couldn't write log %s through to its file.", book_id)
    return written
