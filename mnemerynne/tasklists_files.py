"""Live list files: write-through (Edith, 2026-12-01; docs/plans/tasklists.md §2.3, MN-25).

A task list (or a hit list) that has a file keeps that file's ID and name in Files. tasks.db is the truth; after every
change, the list's current .mtl.md text is saved into the file as a new version ("edited via tasklists"), so Files,
search, the desktop drive, Versions and old prompts that read lists by file ID all see the list as it is now. Any
other text save of the file is refused (editing._tasklist_lock): lists change one item at a time.
"""

from __future__ import annotations

import logging
import sqlite3

from mnemerynne import db, editing, hitlists, tasklists_store as S
from mnemerynne.config import Settings

log = logging.getLogger("mnemerynne.tasklists")
VIA = "tasklists"


def write_list(conn: sqlite3.Connection, settings: Settings, tconn: sqlite3.Connection, list_id: int, *,
               actor_id: int | None, summary: str, via: str = "web") -> str | None:
    """Save list `list_id`'s current text into its live file (when it has one). Returns the file's new version,
    or None when the list has no file. `conn` is a core connection (it writes the file's row and version)."""
    row = S.get_list(tconn, list_id)
    if row["file_id"] is None:
        return None
    data = S.export(tconn, list_id).encode("utf-8")
    return _save(conn, settings, row["file_id"], data, actor_id or row["created_by"], summary, via)


def write_hit_list(conn: sqlite3.Connection, settings: Settings, tconn: sqlite3.Connection, hit_id: int, *,
                   actor_id: int | None, summary: str, via: str = "web") -> str | None:
    head = tconn.execute("SELECT * FROM hit_lists WHERE id = ?", (hit_id,)).fetchone()
    if head is None or head["file_id"] is None:
        return None
    data = hitlists.render(tconn, hit_id).encode("utf-8")
    return _save(conn, settings, head["file_id"], data, actor_id or head["owner_id"], summary, via)


def _save(conn, settings, file_id: int, data: bytes, actor_id: int, summary: str, via: str) -> str | None:
    exists = conn.execute("SELECT 1 FROM files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
    if exists is None:
        log.warning("Task list file %s is gone; the list stays in tasks.db.", file_id)
        return None
    with db.core_of(conn) as core:
        return editing.replace_content(core, settings, file_id, data, expected=None, actor_id=actor_id,
                                       via=via if via in ("web", "claude") else "web",
                                       summary=f"Tasklists: {summary}"[:2000], edited_via=VIA, tasklist_write=True)


def write_quietly(conn, settings, tconn, list_id: int, **kw) -> None:
    """write_list for after a change: the change is already saved in tasks.db, so a file that can't be written
    (the share away, a lock) is logged, not refused; the next change writes it again."""
    try:
        write_list(conn, settings, tconn, list_id, **kw)
    except Exception:
        log.exception("Couldn't write task list %s through to its file; the next change will.", list_id)


def hit_list_file_next_to(conn, settings, tconn, hit_id: int, like_hit_id: int) -> int | None:
    """Give hit list `hit_id` a live file in its day's folder, laid out like `like_hit_id`'s
    (Daily Work Logs/<yyyy>/<mm>/<yyyy-mm-dd>/<yyyy-mm-dd> - Hit list.mtl.md), making the year, month and day
    folders when missing. Only when the other list has a file in that layout; returns the new file's ID."""
    import io
    from mnemerynne import fs
    from mnemerynne.ingest import store

    head = tconn.execute("SELECT * FROM hit_lists WHERE id = ?", (hit_id,)).fetchone()
    like = tconn.execute("SELECT * FROM hit_lists WHERE id = ?", (like_hit_id,)).fetchone()
    if head is None or like is None or head["file_id"] is not None or like["file_id"] is None:
        return None
    file = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (like["file_id"],)).fetchone()
    if file is None or file["folder_id"] is None:
        return None
    chain, folder_id = [], file["folder_id"]
    for _ in range(3):                                   # day folder, month folder, year folder
        row = conn.execute("SELECT id, parent_id, name FROM folders WHERE id = ?", (folder_id,)).fetchone()
        if row is None:
            return None
        chain.append(row)
        folder_id = row["parent_id"]
    day_f, month_f, year_f = chain
    if (day_f["name"], month_f["name"], year_f["name"]) != (like["day"], like["day"][5:7], like["day"][:4]):
        return None                                      # not the Daily Work Logs layout: leave it alone
    day = head["day"]
    with db.core_of(conn) as core:
        target = fs.ensure_path(core, file["collection_id"], year_f["parent_id"], [day[:4], day[5:7], day],
                                head["owner_id"])
        data = hitlists.render(tconn, hit_id).encode("utf-8")
        received = store.receive(io.BytesIO(data), f"{day} - Hit list.mtl.md", settings)
        new_id = store.add_file(core, settings, received, file["collection_id"], head["owner_id"], folder_id=target)[0]
    with S._WRITE, db.transaction(tconn):
        tconn.execute("UPDATE hit_lists SET file_id = ? WHERE id = ?", (new_id, hit_id))
    return new_id


def write_hit_list_quietly(conn, settings, tconn, hit_id: int, **kw) -> None:
    try:
        write_hit_list(conn, settings, tconn, hit_id, **kw)
    except Exception:
        log.exception("Couldn't write hit list %s through to its file; the next change will.", hit_id)


def carried_files(conn, settings, tconn, hit_id: int) -> None:
    """After the nightly carry-over of `hit_id`: write its file (the ↪ marks) and the next day's, making the next
    day's file next to it when it has none. Never fails the sweep."""
    from datetime import date, timedelta
    try:
        head = tconn.execute("SELECT * FROM hit_lists WHERE id = ?", (hit_id,)).fetchone()
        nxt = hitlists.get(tconn, head["owner_id"], (date.fromisoformat(head["day"]) + timedelta(days=1)).isoformat())
        write_hit_list(conn, settings, tconn, hit_id, actor_id=head["owner_id"], summary="carried over")
        if nxt is not None:
            if nxt["file_id"] is None:
                hit_list_file_next_to(conn, settings, tconn, nxt["id"], hit_id)
            else:
                write_hit_list(conn, settings, tconn, nxt["id"], actor_id=head["owner_id"], summary="carried in")
    except Exception:
        log.exception("Couldn't write the carried-over hit lists' files (hit list %s).", hit_id)


# ------------------------------------------------------------- nightly exports
EXPORT_AFTER = (23, 0)                                   # Pacific: after the 22:30 carry-over
EXPORTS = "_exports"


def _export_root(conn, folder_id: int | None, list_folders: set[int]) -> int | None:
    """The folder whose `_exports` takes a list's snapshot: go up from the list's folder while the parent folder
    holds lists too (IT-OPS: Task Lists/Infrastructure → Task Lists), so one list family shares one _exports."""
    current = folder_id
    while current is not None:
        parent = conn.execute("SELECT parent_id FROM folders WHERE id = ?", (current,)).fetchone()
        if parent is None or parent["parent_id"] not in list_folders:
            return current
        current = parent["parent_id"]
    return current


def export_all(conn, settings, tconn, now=None) -> int:
    """After 23:00 Pacific, once a day: a readable .mtl.md copy of every list with a live file, in
    <root>/_exports/<yyyy>/<mm>/<yyyy-mm-dd>/ (kept for good, Edith 2026-12-01). A copy already there for the
    day is not written again. Returns how many were written."""
    import io
    from mnemerynne import fs
    from mnemerynne.ingest import store

    local = S.local_now(hitlists.TIMEZONE, now)
    if (local.hour, local.minute) < EXPORT_AFTER:
        return 0
    day = local.date().isoformat()
    lists = tconn.execute("SELECT * FROM task_lists WHERE file_id IS NOT NULL AND kind NOT IN ('complete', 'changelog')"
                          ).fetchall()                          # an old, read-only COMPLETE / CHANGELOG file isn't exported
    files = {}
    for row in lists:
        f = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (row["file_id"],)).fetchone()
        if f is not None:
            files[row["id"]] = f
    list_folders = {f["folder_id"] for f in files.values() if f["folder_id"] is not None}
    written = 0
    for row in lists:
        f = files.get(row["id"])
        if f is None:
            continue
        try:
            root = _export_root(conn, f["folder_id"], list_folders)
            with db.core_of(conn) as core:
                target = fs.ensure_path(core, f["collection_id"], root, [EXPORTS, day[:4], day[5:7], day],
                                        row["created_by"])
                if core.execute("SELECT 1 FROM files WHERE folder_id = ? AND display_name = ? AND deleted_at IS NULL",
                                (target, f["display_name"])).fetchone():
                    continue                                 # today's copy is there already
                data = S.export(tconn, row["id"]).encode("utf-8")
                store.add_file(core, settings, store.receive(io.BytesIO(data), f["display_name"], settings),
                               f["collection_id"], row["created_by"], folder_id=target)
            written += 1
        except Exception:
            log.exception("Couldn't export task list %s for %s.", row["id"], day)
    return written
