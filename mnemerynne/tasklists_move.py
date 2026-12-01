"""The one-shot move (docs/plans/tasklists.md §2.5, MN-25; Edith: "oneshot it, then run an audit"): Markdown task lists
and hit lists in Files go into tasks.db, keeping their file IDs, and their files become live list files (renamed
`.mtl.md`, written through from then on: tasklists_files).

Each file is checked before anything changes: its text is read into a scratch tasks.db and written back out, and the
move only goes ahead when that gives the same text byte for byte (lists) or keeps every row (hit lists). `dry_run`
does only that check and reports. A file that's already a live list is skipped. Run it with the automations that
edit lists paused (the roll-up, the Nightly WorkLog Cleanup, the Atera sync, the Morning Security Audit).

COMPLETE and CHANGELOG files come in as lists of their own (kind 'complete' / 'changelog'), linked to their master
list by name, so nothing is lost and their files keep their IDs.
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from mnemerynne import db, fs, hitlists, tasklists_store as S
from mnemerynne.config import Settings
from mnemerynne.ingest import store

_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


@dataclass
class Report:
    moved: list[dict] = field(default_factory=list)       # {file_id, name, new_name, list_id|hit_list_id, items|rows}
    skipped: list[dict] = field(default_factory=list)     # {file_id, name, why}
    failed: list[dict] = field(default_factory=list)      # {file_id, name, why}

    def lines(self) -> list[str]:
        out = [f"moved {len(self.moved)}, skipped {len(self.skipped)}, failed {len(self.failed)}"]
        out += [f"  OK   {m['file_id']} {m['name']} → {m['new_name']} ({m.get('items', m.get('rows'))} "
                f"{'items' if 'items' in m else 'rows'})" for m in self.moved]
        out += [f"  SKIP {s['file_id']} {s['name']}: {s['why']}" for s in self.skipped]
        out += [f"  FAIL {f['file_id']} {f['name']}: {f['why']}" for f in self.failed]
        return out


def _kind(name: str) -> str:
    upper = name.upper()
    if "(COMPLETE)" in upper:
        return "complete"
    if "(CHANGELOG)" in upper:
        return "changelog"
    return "list"


def _new_name(name: str) -> str:
    """000 - WORK TASKLIST.md → 000 - WORK TASKLIST.mtl.md (the suffix stays .md, so the rename is allowed)."""
    if name.lower().endswith(".mtl.md"):
        return name
    stem = name[: -len(PurePosixPath(name).suffix)] if PurePosixPath(name).suffix else name
    return f"{stem}.mtl.md"


def _master_key(name: str) -> str:
    """The name a COMPLETE / CHANGELOG file shares with its master: "000 - WORK TASKLIST"."""
    base = re.sub(r"\.mtl\.md$|\.md$", "", name, flags=re.I)
    return re.sub(r"\s*\((COMPLETE|CHANGELOG)\)\s*$", "", base, flags=re.I).strip().upper()


def _check_list(text: str, title: str) -> tuple[bool, str, int]:
    """Read into a scratch tasks.db and back out: (same text?, why not, items)."""
    with tempfile.TemporaryDirectory() as tmp:
        core = Path(tmp) / "core.db"
        db.connect(core, features=False).close()                 # an empty core file for the attachment
        conn = db.connect_feature(core, S.FEATURE)
        try:
            db.migrate_feature(conn, S.FEATURE)
            try:
                list_id = S.import_text(conn, text, title=title)
            except S.StoreError as exc:
                return False, str(exc), 0
            items = conn.execute("SELECT count(*) FROM task_items").fetchone()[0]
            same = S.export(conn, list_id) == text
            return same, "" if same else "writing it back out doesn't give the same text", items
        finally:
            conn.close()


def move(conn: sqlite3.Connection, settings: Settings, *, list_files: list[int], hit_list_files: list[int],
         user_id: int, dry_run: bool = False) -> Report:
    """Move these files (by ID). `conn`: a core connection; `user_id`: who does it (and whose hit lists they are)."""
    report = Report()
    access = fs.Access.of(conn, user_id)
    tconn = db.connect_feature(settings.db_path, S.FEATURE)
    try:
        masters: dict[str, int] = {}
        rows = []
        for file_id in list_files:
            row = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
            if row is None:
                report.failed.append({"file_id": file_id, "name": "?", "why": "no such file"})
                continue
            rows.append(row)
        rows.sort(key=lambda r: _kind(r["display_name"]) != "list")   # masters first, so COMPLETE can link to them
        for row in rows:
            name = row["display_name"]
            if tconn.execute("SELECT 1 FROM task_lists WHERE file_id = ?", (row["id"],)).fetchone():
                report.skipped.append({"file_id": row["id"], "name": name, "why": "already a live list"})
                continue
            if not access.can_write_file(row):
                report.failed.append({"file_id": row["id"], "name": name, "why": "you can't change this file"})
                continue
            text = store.content_path(conn, settings, row["id"]).read_bytes().decode("utf-8")
            title = re.sub(r"\.mtl\.md$|\.md$", "", name, flags=re.I)
            ok, why, items = _check_list(text, title)
            if not ok:
                report.failed.append({"file_id": row["id"], "name": name, "why": why})
                continue
            new_name = _new_name(name)
            if dry_run:
                report.moved.append({"file_id": row["id"], "name": name, "new_name": new_name, "items": items,
                                     "dry_run": True})
                continue
            kind = _kind(name)
            parent = masters.get(_master_key(name)) if kind != "list" else None
            list_id = S.import_text(tconn, text, title=title, kind=kind, file_id=row["id"],
                                    folder_id=row["folder_id"], user_id=user_id, parent_list_id=parent)
            if kind == "list":
                masters[_master_key(name)] = list_id
            if new_name != name:
                fs.rename(conn, access, fs.Item("file", row["id"]), new_name)
            report.moved.append({"file_id": row["id"], "name": name, "new_name": new_name, "list_id": list_id,
                                 "items": items})
        for file_id in hit_list_files:
            row = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
            if row is None:
                report.failed.append({"file_id": file_id, "name": "?", "why": "no such file"})
                continue
            name = row["display_name"]
            day = _DATE.search(name)
            if day is None:
                report.failed.append({"file_id": file_id, "name": name, "why": "no yyyy-mm-dd in the name"})
                continue
            if tconn.execute("SELECT 1 FROM hit_lists WHERE file_id = ?", (file_id,)).fetchone():
                report.skipped.append({"file_id": file_id, "name": name, "why": "already a live hit list"})
                continue
            if hitlists.get(tconn, user_id, day.group(1)) is not None:
                report.failed.append({"file_id": file_id, "name": name, "why": f"there's already a hit list for {day.group(1)}"})
                continue
            text = store.content_path(conn, settings, file_id).read_bytes().decode("utf-8")
            parsed = hitlists.parse(text)
            table_rows = sum(1 for line in text.split("\n") if line.startswith("|") and not hitlists._TABLE_HEAD.match(line)
                             and not hitlists._TABLE_RULE.match(line))
            got = sum(len(g["rows"]) for g in parsed["groups"])
            if got != table_rows:
                report.failed.append({"file_id": file_id, "name": name, "why": f"read {got} of {table_rows} rows"})
                continue
            new_name = _new_name(name)
            if dry_run:
                report.moved.append({"file_id": file_id, "name": name, "new_name": new_name, "rows": got, "dry_run": True})
                continue
            hit_id = hitlists.import_text(tconn, text, owner_id=user_id, day=day.group(1), file_id=file_id)
            if new_name != name:
                fs.rename(conn, access, fs.Item("file", file_id), new_name)
            report.moved.append({"file_id": file_id, "name": name, "new_name": new_name, "hit_list_id": hit_id,
                                 "rows": got})
    finally:
        tconn.close()
    return report
