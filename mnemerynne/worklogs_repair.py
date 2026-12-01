"""Repair the work-log entries read in by the one-shot move on 2026-12-01 (MN-26 feedback).

The first import read times out of an entry's text (a "…-20250531-…" ID became 2025-05-31; "10/16 … 16:00Z poll"
became 2026-10-16 16:00), made follow-on bullets ("**Tested:**", "**Next:**") entries of their own, kept the whole
heading phrase in `who` (so get_log(mine=true) missed them), kept the leading "- " in their text, and didn't read
"Not checked" as not tested. The importer is fixed (worklogs.py, worklogs_store._import_entry); this fixes what it
already read in, entry by entry, without re-importing, because tools have filed new entries next to them since.

What it does, per book that has imported entries:
  1. fold a follow-on entry into the imported entry just above it in the same section (its lines join that entry's
     lines; the entry above keeps its tail), when nothing but blank lines sits between them;
  2. for every imported entry: the time from its own leading time or its daily topic heading only; `who` as a
     name, with the phrase in `who_note`; the owner (Lumi's and Edith's entries count as the importer's); the text
     without its leading "- "; `tested` read again (only where it wasn't set by hand since).
It never changes a log's text: each book is exported before and after and must come out byte for byte the same,
or nothing in that book is kept. Run it with --dry-run first (a copy in memory).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from mnemerynne import db, worklogs as W, worklogs_store as L


@dataclass
class Report:
    books: list[dict] = field(default_factory=list)      # {book_id, title, folded, retimed, renamed, same}
    failed: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        out = []
        for b in self.books:
            mark = "OK " if b["same"] else "DIFF"
            out.append(f"{mark} {b['title']} (book {b['book_id']}): {b['folded']} follow-on entries folded, "
                       f"{b['retimed']} times fixed, {b['renamed']} names fixed, {b['other']} other fields")
        out.extend(f"FAILED {f}" for f in self.failed)
        total = sum(b["folded"] + b["retimed"] + b["renamed"] + b["other"] for b in self.books)
        out.append(f"{len(self.books)} books looked at, {total} fixes, {len(self.failed)} failed.")
        return out


def _importer(tconn, book_id: int) -> int | None:
    """Who ran the move for this book (its 'import' event), for "my work logs"."""
    row = tconn.execute("SELECT user_id FROM log_events WHERE book_id = ? AND op = 'import' ORDER BY id LIMIT 1",
                        (book_id,)).fetchone()
    return row["user_id"] if row else None


def _fold(tconn, book_id: int) -> int:
    """Step 1: follow-on entries into the imported entry above them. Returns how many were folded."""
    folded = 0
    for section in tconn.execute("SELECT * FROM log_sections WHERE book_id = ? ORDER BY position", (book_id,)):
        if section["role"] == "header":                          # the text before the first heading has no entries
            continue
        rows = tconn.execute(
            "SELECT p.*, e.via FROM log_placements p JOIN log_entries e ON e.id = p.entry_id"
            " WHERE p.section_id = ? ORDER BY p.position", (section["id"],)).fetchall()
        above = None
        for row in rows:
            lines = row["markdown"].split("\n")
            if (above is not None and row["via"] == "import" and above["via"] == "import"
                    and W.is_follow_on(lines[0]) and not above["tail"].strip()):
                tail = L._lines(above["tail"], above["tail_lines"])
                merged = above["markdown"].split("\n") + tail + lines           # same lines, same order
                markdown, _ = L._join(merged)
                tconn.execute("UPDATE log_placements SET markdown = ?, tail = ?, tail_lines = ? WHERE id = ?",
                              (markdown, row["tail"], row["tail_lines"], above["id"]))
                tconn.execute("UPDATE log_entries SET body = ? WHERE id = ?",
                              (L.plain_body(markdown, "daily"), above["entry_id"]))
                for ref in tconn.execute("SELECT ref FROM log_refs WHERE entry_id = ?", (row["entry_id"],)):
                    tconn.execute("INSERT OR IGNORE INTO log_refs(entry_id, ref, position) VALUES (?, ?, 99)",
                                  (above["entry_id"], ref["ref"]))
                for table in ("log_placements", "log_refs", "log_links", "log_changes"):   # don't rely on a cascade:
                    tconn.execute(f"DELETE FROM {table} WHERE entry_id = ?", (row["entry_id"],))   # a copy may not
                tconn.execute("DELETE FROM log_entries WHERE id = ?", (row["entry_id"],))        # have foreign keys on
                above = dict(above, markdown=markdown, tail=row["tail"], tail_lines=row["tail_lines"])
                folded += 1
                continue
            above = dict(row)
    return folded


def _refresh(tconn, book: dict, importer: int | None) -> tuple[int, int, int]:
    """Step 2: time, who, owner, text and tested of every imported entry in this book."""
    retimed = renamed = other = 0
    rows = tconn.execute(
        "SELECT e.*, p.markdown, s.heading, s.day AS section_day FROM log_entries e"
        " JOIN log_placements p ON p.entry_id = e.id AND p.book_id = ? JOIN log_sections s ON s.id = p.section_id"
        " WHERE e.via = 'import'", (book["id"],)).fetchall()
    for row in rows:
        markdown = row["markdown"]
        first = markdown.split("\n", 1)[0]
        if book["kind"] == "change":
            head = W.read_change_heading(first)
            at, phrase = head["at"], head["who"]
        else:
            day = row["section_day"] or row["day"] or book["day"]
            at = W.entry_at(first, row["heading"], day)
            phrase = W.split_who(W.heading_text(row["heading"]))[1] if book["kind"] == "daily" and row["heading"] \
                else (row["who"] or "")
        who, who_note = L.who_name(phrase)
        owner = importer if who in ("Lumi", "Edith") else row["user_id"]
        by_edith = int("*(Edith)*" in markdown or who == "Edith")
        body = L.plain_body(markdown, book["kind"])
        title = W.read_bullet(markdown.split("\n"))["title"] if book["kind"] != "change" else row["title"]
        tested = row["tested"] if row["revision"] else W.tested_in(markdown)       # keep a tested set by hand since
        if at != row["at"]:
            retimed += 1
        if who != row["who"] or who_note != row["who_note"]:
            renamed += 1
        if (owner, by_edith, body, title[:500], tested) != (row["user_id"], row["by_edith"], row["body"], row["title"],
                                                            row["tested"]):
            other += 1
        tconn.execute("UPDATE log_entries SET at = ?, who = ?, who_note = ?, user_id = ?, by_edith = ?, body = ?,"
                      " title = ?, tested = ? WHERE id = ?",
                      (at, who[:200], who_note, owner, by_edith, body, title[:500], tested, row["id"]))
    return retimed, renamed, other


def repair(tconn, *, book_ids: list[int] | None = None) -> Report:
    """Repair every book with imported entries (or just `book_ids`). Each book is its own transaction and is only
    kept when its exported text is unchanged."""
    report = Report()
    sql = "SELECT * FROM log_books WHERE id IN (SELECT DISTINCT p.book_id FROM log_placements p JOIN log_entries e" \
          " ON e.id = p.entry_id WHERE e.via = 'import')"
    books = [dict(b) for b in tconn.execute(sql + " ORDER BY id")]
    if book_ids:
        books = [b for b in books if b["id"] in book_ids]
    for book in books:
        before = L.export(tconn, book["id"])
        try:
            with L._WRITE, db.transaction(tconn):
                folded = _fold(tconn, book["id"]) if book["kind"] != "change" else 0
                retimed, renamed, other = _refresh(tconn, book, _importer(tconn, book["id"]))
                after = L.export(tconn, book["id"])
                if after != before:
                    raise RuntimeError("its text would change")            # rolls this book back
                if folded or retimed or renamed or other:
                    tconn.execute("INSERT INTO log_events(book_id, who, via, op, summary) VALUES (?, 'repair',"
                                  " 'import', 'repair', ?)",
                                  (book["id"], f"import repaired: {folded} folded, {retimed} times, {renamed} names,"
                                               f" {other} other (MN-26 feedback)"))
            report.books.append({"book_id": book["id"], "title": book["title"], "folded": folded, "retimed": retimed,
                                 "renamed": renamed, "other": other, "same": True})
        except Exception as exc:                                               # this book only; the rest go on
            report.failed.append(f"{book['title']} (book {book['id']}): {exc}")
    return report
