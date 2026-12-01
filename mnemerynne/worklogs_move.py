"""The one-shot move of the work logs (docs/plans/worklogs.md §5, MN-26; same pattern as tasklists_move): Markdown
change logs, app work logs and (optionally) a day's daily log in Files become live logs in tasks.db, keeping their
file IDs and names; their files are written through from then on (worklogs_files).

Each file is checked before anything changes: its text is read into a scratch tasks.db and written back out, and
the move only goes ahead when that gives the same text byte for byte. `dry_run` does only that check and reports.
After a real move every log is drawn out of the database again and compared with its file (the audit). A file that's
already a live log is skipped. Folders are searched with every subfolder; `00 - INDEX` and README files are left out.

Which task prefixes feed a log (MN → the Mnemerynne logs) is read from the task lists: a log named
"000 - NETWORK CHANGE LOG" takes the prefix of the list titled "NETWORK MASTER TASKLIST" (with or without "000 - ").
`prefixes` overrides that per log name.
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from mnemerynne import db, fs, worklogs_files, worklogs_store as L
from mnemerynne.config import Settings
from mnemerynne.ingest import store

_DAY_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")


@dataclass
class Report:
    moved: list[dict] = field(default_factory=list)       # {file_id, name, kind, entries, prefixes, book_id?}
    skipped: list[dict] = field(default_factory=list)     # {file_id, name, why}
    failed: list[dict] = field(default_factory=list)      # {file_id, name, why}
    audit: list[dict] = field(default_factory=list)       # {file_id, name, same}

    def lines(self) -> list[str]:
        out = [f"moved {len(self.moved)}, skipped {len(self.skipped)}, failed {len(self.failed)}"]
        out += [f"  OK   {m['file_id']} {m['name']} ({m['kind']}, {m['entries']} entries"
                f"{', prefixes ' + ','.join(m['prefixes']) if m['prefixes'] else ''})" for m in self.moved]
        out += [f"  SKIP {s['file_id']} {s['name']}: {s['why']}" for s in self.skipped]
        out += [f"  FAIL {f['file_id']} {f['name']}: {f['why']}" for f in self.failed]
        if self.audit:
            bad = [a for a in self.audit if not a["same"]]
            out.append(f"audit: {len(self.audit) - len(bad)}/{len(self.audit)} logs equal their files byte for byte")
            out += [f"  DIFF {a['file_id']} {a['name']}" for a in bad]
        return out


def kind_of(name: str) -> str | None:
    """A log's kind from its file name: change / app / daily, or None (not a log)."""
    upper = name.upper()
    if "CHANGE LOG" in upper:
        return "change"
    if "WORK LOG" in upper:
        return "app"
    if _DAY_NAME.match(name):
        return "daily"
    return None


def _subject(name: str) -> str:
    """'000 - NETWORK CHANGE LOG (archive 2026).md' / 'NETWORK MASTER TASKLIST.mtl.md' -> 'NETWORK'."""
    s = re.sub(r"\.mtl\.md$|\.md$", "", name, flags=re.I)
    s = re.sub(r"\s*\(archive[^)]*\)\s*$", "", s, flags=re.I)
    s = re.sub(r"^\d+\s*-\s*", "", s)
    s = re.sub(r"\s*(CHANGE LOG|WORK LOG|MASTER TASKLIST|TASKLIST)\s*$", "", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip().upper()


def list_prefixes(tconn) -> dict[str, list[str]]:
    """Task lists' subjects -> their prefixes (NETWORK -> [NW]), for every list with a prefix."""
    found: dict[str, list[str]] = {}
    for row in tconn.execute("SELECT title, prefix FROM task_lists WHERE prefix != '' AND kind = 'list'"):
        found.setdefault(_subject(row["title"]), []).append(row["prefix"])
    return found


def _check(text: str, kind: str, title: str, day: str | None) -> tuple[bool, str, int]:
    """Read into a scratch tasks.db and back out: (same text?, why not, entries)."""
    with tempfile.TemporaryDirectory() as tmp:
        core = Path(tmp) / "core.db"
        db.connect(core, features=False).close()                 # an empty core file for the attachment
        conn = db.connect_feature(core, L.FEATURE)
        try:
            db.migrate_feature(conn, L.FEATURE)
            try:
                book_id = L.import_text(conn, text, kind=kind, title=title, day=day)
            except L.StoreError as exc:
                return False, str(exc), 0
            entries = conn.execute("SELECT count(*) FROM log_placements").fetchone()[0]
            same = L.export(conn, book_id) == text
            return same, "" if same else "writing it back out doesn't give the same text", entries
        finally:
            conn.close()


def files_in(conn: sqlite3.Connection, folder_ids: list[int]) -> list[int]:
    """Every log file (by its name) in these folders and their subfolders, oldest ID first."""
    found: list[int] = []
    for folder_id in folder_ids:
        below = fs.subtree(conn, folder_id)
        marks = ",".join("?" * len(below))
        for row in conn.execute(f"SELECT id, display_name FROM files WHERE folder_id IN ({marks}) AND deleted_at IS NULL"
                                f" ORDER BY id", below):
            name = row["display_name"]
            if name.upper().startswith("00 - INDEX") or name.upper().startswith("README"):
                continue
            if kind_of(name) in ("change", "app") and row["id"] not in found:
                found.append(row["id"])
    return found


def move(conn: sqlite3.Connection, settings: Settings, *, file_ids: list[int], user_id: int, dry_run: bool = False,
         prefixes: dict[str, list[str]] | None = None, daily_file: int | None = None) -> Report:
    """Move these log files (by ID; `daily_file`: a day's daily log too). `conn`: a core connection; `user_id`: who
    does it (their permissions)."""
    report = Report()
    access = fs.Access.of(conn, user_id)
    tconn = db.connect_feature(settings.db_path, L.FEATURE)
    try:
        by_subject = list_prefixes(tconn)
        for subject, pfx in (prefixes or {}).items():
            by_subject[_subject(subject)] = [p.strip().upper().rstrip("-") for p in pfx if p.strip()]
        wanted = [(f, None) for f in file_ids] + ([(daily_file, "daily")] if daily_file else [])
        for file_id, forced in wanted:
            row = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
            if row is None:
                report.failed.append({"file_id": file_id, "name": "?", "why": "no such file"})
                continue
            name = row["display_name"]
            kind = forced or kind_of(name)
            if kind is None:
                report.failed.append({"file_id": file_id, "name": name, "why": "not a change, work or daily log name"})
                continue
            if L.book_for_file(tconn, file_id) is not None:
                report.skipped.append({"file_id": file_id, "name": name, "why": "already a live log"})
                continue
            if not access.can_write_file(row):
                report.failed.append({"file_id": file_id, "name": name, "why": "you can't change this file"})
                continue
            try:
                text = store.content_path(conn, settings, file_id).read_bytes().decode("utf-8")
            except UnicodeDecodeError:
                report.failed.append({"file_id": file_id, "name": name, "why": "not UTF-8 text"})
                continue
            title = re.sub(r"\.md$", "", name, flags=re.I)
            day = _DAY_NAME.match(name).group(1) if kind == "daily" and _DAY_NAME.match(name) else None
            if kind == "daily" and day is None:
                report.failed.append({"file_id": file_id, "name": name, "why": "a daily log is named <yyyy-mm-dd>.md"})
                continue
            ok, why, entries = _check(text, kind, title, day)
            if not ok:
                report.failed.append({"file_id": file_id, "name": name, "why": why})
                continue
            archive = "(ARCHIVE" in name.upper()
            pfx = [] if kind == "daily" or archive else by_subject.get(_subject(name), [])
            item = {"file_id": file_id, "name": name, "kind": kind, "entries": entries, "prefixes": pfx}
            if dry_run:
                report.moved.append({**item, "dry_run": True})
                continue
            try:
                book_id = L.import_text(tconn, text, kind=kind, title=title, file_id=file_id,
                                        folder_id=row["folder_id"], library_id=row["collection_id"], day=day,
                                        prefixes=pfx, aliases=[_subject(name).title()] if kind != "daily" else (),
                                        user_id=user_id, who="move")
            except L.StoreError as exc:
                report.failed.append({"file_id": file_id, "name": name, "why": str(exc)})
                continue
            worklogs_files.mark_current(tconn, book_id)        # its file already holds this text
            report.moved.append({**item, "book_id": book_id})
        if not dry_run:
            for m in report.moved:                              # the audit: every moved log against its file
                current = store.content_path(conn, settings, m["file_id"]).read_bytes().decode("utf-8")
                report.audit.append({"file_id": m["file_id"], "name": m["name"],
                                     "same": L.export(tconn, m["book_id"]) == current})
    finally:
        tconn.close()
    return report


def parse_prefixes(values: list[str] | None) -> dict[str, list[str]]:
    """['MAILWATCH=MW', 'NETWORK=NW,DMZ'] -> {'MAILWATCH': ['MW'], 'NETWORK': ['NW', 'DMZ']}."""
    out: dict[str, list[str]] = {}
    for value in values or ():
        if "=" not in value:
            raise ValueError(f"--prefix takes NAME=PREFIX[,PREFIX], not {value!r}")
        name, pfx = value.split("=", 1)
        out[name.strip()] = [p for p in pfx.split(",") if p.strip()]
    return out
