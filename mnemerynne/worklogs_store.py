"""Work logs in tasks.db (docs/plans/worklogs.md, MN-26): entries, the logs drawn from them, and every change.

The database is the truth. A log is a **book** (a day's daily log, an app work log, a change log) made of sections
and placements; a **log entry** is one piece of work, written once and placed in every book it belongs to. A book's
text is drawn from its rows (export) and read into them (import_text); an imported entry keeps its Markdown as
typed, so export(import_text(x)) == x byte for byte. Entries made by the tools are drawn from their fields
(worklogs.draw_*) and redrawn in every book when they change.

**One writer, small changes**, the same as the task lists (and the same lock, since it's the same file): every
change is one operation in one BEGIN IMMEDIATE transaction under tasklists_store._WRITE. Adding entries never
conflicts; an edit that replaces text (correct) may carry the entry's revision and gets Stale if someone changed it
in between. Times come from this box's clock (UTC, with a Z) and the day is the side's own (Pacific) date, so
evening work lands in the right day without anyone thinking about it. Every change is a log_events row with the
entry before and after, so any one change can be undone.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

from mnemerynne import db, tasklists_store as S, worklogs as W
from mnemerynne.tasklists_store import NotFound, Stale, StoreError, now_utc, today_in

FEATURE = "tasks"
_WRITE = S._WRITE                          # tasks.db has one writer queue, shared with the task lists
DEFAULT_TZ = "America/Los_Angeles"

__all__ = ["StoreError", "NotFound", "Stale", "SecretError"]


class SecretError(StoreError):
    """The text looks like it holds a secret (Q11: refuse, with the reason)."""


# Things that look like keys, passwords or tokens. A hit is refused; keep at most the last 5 characters.
_SECRETS = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "a private key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "an AWS access key"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"), "a GitHub token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"), "a GitHub token"),
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b"), "a Slack token"),
    (re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}\b"), "an API key"),
    (re.compile(r"\b(?:fbt|mnt|mcp)_[A-Za-z0-9_-]{24,}\b"), "a Mnemerynne token"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), "a JWT"),
    (re.compile(r"(?i)\b(?:password|passwd|pwd|passphrase|secret|api[_ -]?key|token|client[_ -]?secret)\b"
                r"[ \t]*(?:[:=]|is)[ \t]*[`'\"]?(?!\*|…|\.\.\.|<|\(|not\b|none\b|n/a\b|set\b|in\b|from\b|the\b|"
                r"stored\b|kept\b|recorded\b|changed\b|rotated\b|redacted\b)[^\s`'\"]{8,}"), "a password or key"),
]


def check_secrets(*texts: str | None) -> None:
    """Refuse text that looks like it holds a secret."""
    for text in texts:
        if not text:
            continue
        for pattern, what in _SECRETS:
            if pattern.search(text):
                raise SecretError(f"That looks like {what}: keep at most the last 5 characters of a key, and never "
                                  f"a password, in a log.")


def connection(core_path) -> sqlite3.Connection:
    return db.connect_feature(core_path, FEATURE)


def _lines(text: str, count: int) -> list[str]:
    return text.split("\n") if count else []


def _join(lines: list[str]) -> tuple[str, int]:
    return "\n".join(lines), len(lines)


def _csv(values) -> str:
    return ",".join(v.strip() for v in (values or []) if v and v.strip())


def _from_csv(text: str | None) -> list[str]:
    return [v for v in (text or "").split(",") if v]


# --------------------------------------------------------------- the sides
def side(tconn, library_id: int | None) -> dict:
    """A side's settings (its daily logs' folder, timezone, cut-over day)."""
    row = tconn.execute("SELECT * FROM log_sides WHERE library_id IS ?", (library_id,)).fetchone()
    if row is None:
        return {"library_id": library_id, "daily_folder_id": None, "timezone": DEFAULT_TZ, "live_from": None}
    return dict(row)


def set_side(tconn, library_id: int, *, daily_folder_id: int | None = None, timezone_name: str | None = None,
             live_from: str | None = None) -> dict:
    with _WRITE, db.transaction(tconn):
        made = tconn.execute("INSERT INTO log_sides(library_id) VALUES (?) ON CONFLICT(library_id) DO NOTHING",
                             (library_id,)).rowcount
        if made and live_from is None:                       # a new side starts today: older ticks stay out of it
            tconn.execute("UPDATE log_sides SET live_from = ? WHERE library_id = ?",
                          (today_in(timezone_name or DEFAULT_TZ), library_id))
        if daily_folder_id is not None:
            tconn.execute("UPDATE log_sides SET daily_folder_id = ? WHERE library_id = ?", (daily_folder_id, library_id))
        if timezone_name:
            tconn.execute("UPDATE log_sides SET timezone = ? WHERE library_id = ?", (timezone_name, library_id))
        if live_from is not None:
            tconn.execute("UPDATE log_sides SET live_from = ? WHERE library_id = ?", (live_from or None, library_id))
    return side(tconn, library_id)


def today(tconn, library_id: int | None, now: datetime | None = None) -> str:
    """The side's own date (Edith's Pacific date for IT-OPS)."""
    return today_in(side(tconn, library_id)["timezone"], now)


# ----------------------------------------------------------------- import
def import_text(tconn, text: str, *, kind: str, title: str, file_id: int | None = None, folder_id: int | None = None,
                library_id: int | None = None, day: str | None = None, prefixes=(), aliases=(),
                user_id: int | None = None, who: str = "import") -> int:
    """Read a log's text into a new book. Returns its id. A daily log needs its day."""
    if kind not in W.KINDS:
        raise StoreError(f"A log's kind is one of: {', '.join(W.KINDS)}.")
    if kind == "daily" and not day:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", title)
        day = m.group(1) if m else None
        if not day:
            raise StoreError("A daily log needs its day (yyyy-mm-dd).")
    doc = W.parse(text, kind)
    known = known_prefixes(tconn) | set(prefixes or ())
    with _WRITE, db.transaction(tconn):
        if kind == "daily" and tconn.execute("SELECT 1 FROM log_books WHERE kind = 'daily' AND library_id IS ? "
                                             "AND day = ?", (library_id, day)).fetchone():
            raise StoreError(f"There's already a daily log for {day} on this side.")
        if file_id is not None and tconn.execute("SELECT 1 FROM log_books WHERE file_id = ?", (file_id,)).fetchone():
            raise StoreError(f"File {file_id} is already a live log.")
        book_id = tconn.execute(
            "INSERT INTO log_books(kind, title, library_id, folder_id, file_id, day, prefixes, aliases, created_by,"
            " newline_at_end, crlf) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, title, library_id, folder_id, file_id, day, _csv(prefixes), _csv(aliases), user_id,
             int(doc.newline_at_end), int(doc.crlf))).lastrowid
        count = 0
        current_day = day
        for position, section in enumerate(doc.sections):
            role, section_day = W.section_role(kind, section.heading)
            topic_ref = None
            if role == "topic":
                refs = W.refs_in(W.heading_text(section.heading), known)
                topic_ref = refs[0] if refs else None
            if section_day:
                current_day = section_day
            pre, pre_n = _join(section.pre)
            section_id = tconn.execute(
                "INSERT INTO log_sections(book_id, position, heading, pre, pre_lines, role, day, topic_ref)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (book_id, position, section.heading, pre, pre_n, role, section_day, topic_ref)).lastrowid
            for entry_position, entry in enumerate(section.entries):
                _import_entry(tconn, book_id, kind, section_id, entry_position, entry, section, current_day,
                              library_id, known, topic_ref, user_id)
                count += 1
        _bump(tconn, [book_id])
        tconn.execute("INSERT INTO log_events(book_id, who, user_id, via, op, summary) VALUES (?, ?, ?, 'import',"
                      " 'import', ?)", (book_id, who, user_id,
                                        f"read in: {count} entries, {len(doc.sections) - 1} sections"))
    return book_id


_NAMES = ("Lumi", "Edith", "Mnemerynne")


def who_name(phrase: str | None) -> tuple[str, str | None]:
    """A stamp phrase -> (the name, the phrase when it says more than the name). 'Edith ran it, Lumi read the
    result, ~19:05Z' -> ('Edith', that phrase); 'Lumi, 15:40Z' -> ('Lumi', None); 'edith' -> ('Edith', None)."""
    raw = " ".join((phrase or "").split())
    if not raw:
        return "", None
    first = None
    for name in _NAMES:                                         # the first known name in the phrase wins
        m = re.search(rf"\b{name}\b", raw, re.I)
        if m and (first is None or m.start() < first[0]):
            first = (m.start(), name)
    if first:
        name = first[1]
    else:
        word = re.split(r"[,;(~]| for | via ", raw, maxsplit=1)[0].strip()
        name = nice_who(word) or raw[:40]
    rest = re.sub(r"[\s,;]*~?\d{1,2}:\d{2}(?:[–-]\d{1,2}:\d{2})?Z", "", raw).strip(" ,;")   # times aren't news
    return name, (raw if rest.lower() != name.lower() else None)


def nice_who(who: str | None) -> str:
    """A stamp name as people write it: a bare lowercase username ('edith') gets its capital; labels with a colon or
    a dash ('work-lumi:mn-26') stay as they are."""
    who = (who or "").strip()
    if who and who.islower() and re.fullmatch(r"[a-z]+", who):
        return who.capitalize()
    return who


def plain_body(markdown: str, kind: str) -> str:
    """An imported bullet entry's text as new entries store it: without its own leading "- " (MN-26 feedback, so
    full=true reads look alike). A change-log entry keeps its heading and lines."""
    if kind == "change":
        return markdown
    return re.sub(r"^[-*+][ \t]+", "", markdown, count=1)


def _import_entry(tconn, book_id, kind, section_id, position, entry: W.Entry, section: W.Section, day, library_id,
                  known, topic_ref, user_id: int | None = None) -> int:
    markdown, _ = _join(entry.lines)
    tail, tail_n = _join(entry.tail)
    refs = W.refs_in(markdown, known)
    if kind == "change":
        head = W.read_change_heading(entry.lines[0])
        title, phrase, at, entry_day = head["title"], head["who"], head["at"], head["day"] or day
        entry_kind = "change"
    else:
        bullet = W.read_bullet(entry.lines)
        title, phrase = bullet["title"], ""
        entry_day = day
        at = W.entry_at(entry.lines[0], section.heading, entry_day)     # never a time out of the text itself
        if kind == "daily" and section.heading:
            _, phrase = W.split_who(W.heading_text(section.heading))
            refs = list(dict.fromkeys(([topic_ref] if topic_ref else []) + refs))
        entry_kind = "work"
    who, who_note = who_name(phrase)                                   # "Edith ran it, Lumi read …" -> Edith (+ phrase)
    by_edith = int("*(Edith)*" in markdown or who == "Edith")
    owner = user_id if who in ("Lumi", "Edith") else None              # Lumi's and Edith's work is the importer's
    entry_id = tconn.execute(
        "INSERT INTO log_entries(kind, at, day, library_id, who, who_note, user_id, by_edith, via, title, body,"
        " tested) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'import', ?, ?, ?)",
        (entry_kind, at, entry_day, library_id, who[:200], who_note, owner, by_edith, title[:500],
         plain_body(markdown, kind), W.tested_in(markdown))).lastrowid
    if kind == "change":
        tconn.execute("INSERT INTO log_changes(entry_id, book_id, status) VALUES (?, ?, ?)",
                      (entry_id, book_id, head["status"]))
    for i, ref in enumerate(refs):
        tconn.execute("INSERT OR IGNORE INTO log_refs(entry_id, ref, position) VALUES (?, ?, ?)", (entry_id, ref, i))
    tconn.execute("INSERT INTO log_placements(entry_id, book_id, section_id, position, markdown, tail, tail_lines)"
                  " VALUES (?, ?, ?, ?, ?, ?, ?)", (entry_id, book_id, section_id, position, markdown, tail, tail_n))
    return entry_id


def known_prefixes(tconn) -> set[str]:
    """Task prefixes worth reading as refs: every list's, and every log's."""
    found = {r[0] for r in tconn.execute("SELECT DISTINCT prefix FROM task_lists WHERE prefix != ''")}
    for (text,) in tconn.execute("SELECT prefixes FROM log_books WHERE prefixes != ''"):
        found.update(_from_csv(text))
    return found or {"W", "T", "MN"}


# ----------------------------------------------------------------- export
def book(tconn, book_id: int) -> sqlite3.Row:
    row = tconn.execute("SELECT * FROM log_books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        raise NotFound("There's no such log.")
    return row


def book_for_file(tconn, file_id: int) -> sqlite3.Row | None:
    return tconn.execute("SELECT * FROM log_books WHERE file_id = ?", (file_id,)).fetchone()


def load(tconn, book_id: int) -> W.LogDoc:
    row = book(tconn, book_id)
    sections = []
    for s in tconn.execute("SELECT * FROM log_sections WHERE book_id = ? ORDER BY position", (book_id,)):
        pre = _lines(s["pre"], s["pre_lines"])
        if s["role"] == "todo" and s["rendered"]:
            pre = _todo_lines(tconn, row)
        section = W.Section(heading=s["heading"], pre=pre)
        for p in tconn.execute("SELECT markdown, tail, tail_lines FROM log_placements WHERE section_id = ?"
                               " ORDER BY position", (s["id"],)):
            section.entries.append(W.Entry(lines=p["markdown"].split("\n"), tail=_lines(p["tail"], p["tail_lines"])))
        sections.append(section)
    return W.LogDoc(kind=row["kind"], sections=sections, newline_at_end=bool(row["newline_at_end"]),
                    crlf=bool(row["crlf"]))


def export(tconn, book_id: int) -> str:
    """The log's text as it is now."""
    return W.render(load(tconn, book_id))


def _todo_lines(tconn, book_row) -> list[str]:
    """A live daily log's 📌 To do (Q7): the day's task refs that are still open, and the hit list."""
    rows = tconn.execute(
        "SELECT DISTINCT r.ref, i.title FROM log_refs r JOIN log_placements p ON p.entry_id = r.entry_id"
        " JOIN task_items i ON i.ref = r.ref AND i.done = 0 WHERE p.book_id = ? ORDER BY r.ref",
        (book_row["id"],)).fetchall()
    out = [""]
    if rows:
        out.append("- Still open from today's work: " + "; ".join(f"**{r['ref']}** {r['title']}".rstrip()
                                                                  for r in rows) + ".")
    else:
        out.append("- Nothing from today's work is still open.")
    out.append(f"- The day's hit list: *{book_row['day']} - Hit list* (`get_hit_list`); every open item: `list_tasks`.")
    return out


# ---------------------------------------------------------------- reading
def books(tconn, *, kind: str | None = None, library_id: int | None = None, library_ids: list[int] | None = None,
          limit: int = 500) -> list[dict]:
    where, params = [], []
    if kind:
        where.append("kind = ?")
        params.append(kind)
    if library_id is not None:
        where.append("library_id = ?")
        params.append(library_id)
    if library_ids is not None:
        if not library_ids:
            return []
        where.append(f"library_id IN ({','.join('?' * len(library_ids))})")
        params.extend(library_ids)
    sql = "SELECT b.*, (SELECT count(*) FROM log_placements p WHERE p.book_id = b.id) AS entries FROM log_books b"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY CASE kind WHEN 'daily' THEN 0 WHEN 'app' THEN 1 ELSE 2 END, day DESC, title LIMIT ?"
    return [dict(r) for r in tconn.execute(sql, [*params, limit])]


def find_book(tconn, name: str | int, *, kind: str | None = None, library_id: int | None = None) -> sqlite3.Row:
    """A log by its id, its file's ID, a task prefix it's fed by (NW), a name or an alias (Network)."""
    rows = tconn.execute("SELECT * FROM log_books" + (" WHERE kind = ?" if kind else ""),
                         (kind,) if kind else ()).fetchall()
    if library_id is not None:
        rows = [r for r in rows if r["library_id"] in (library_id, None)]
    text = str(name).strip()
    if text.isdigit():
        number = int(text)
        for r in rows:
            if r["file_id"] == number:
                return r
        for r in rows:
            if r["id"] == number:
                return r
    low = text.lower()
    for test in (lambda r: low in [p.lower() for p in _from_csv(r["prefixes"])],
                 lambda r: low in [a.lower() for a in _from_csv(r["aliases"])],
                 lambda r: _short(r["title"]) == low,
                 lambda r: low in r["title"].lower()):
        hits = [r for r in rows if test(r)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise StoreError(f"{name!r} could be: " + ", ".join(f"{h['title']} ({h['file_id'] or h['id']})"
                                                                for h in hits[:6]) + ". Say which.")
    what = {"change": "change log", "app": "app work log", "daily": "daily log"}.get(kind or "", "log")
    raise NotFound(f"There's no {what} called {name!r}.")


def _short(title: str) -> str:
    """'000 - NETWORK CHANGE LOG' -> 'network'."""
    t = re.sub(r"^\d+\s*-\s*", "", title)
    t = re.sub(r"\s*(CHANGE LOG|WORK LOG)\s*$", "", t, flags=re.I)
    t = re.sub(r"\.md$", "", t)
    return t.strip().lower()


def entry(tconn, entry_id: int) -> dict:
    """An entry with its refs, links, change and placements."""
    row = tconn.execute("SELECT * FROM log_entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise NotFound(f"There's no log entry {entry_id}.")
    found = dict(row)
    found["by_edith"] = bool(found["by_edith"])
    found["struck"] = bool(found["struck"])
    found["refs"] = [r[0] for r in tconn.execute("SELECT ref FROM log_refs WHERE entry_id = ? ORDER BY position, ref",
                                                 (entry_id,))]
    found["links"] = [dict(r) for r in tconn.execute("SELECT kind, target, label FROM log_links WHERE entry_id = ?"
                                                     " ORDER BY id", (entry_id,))]
    change = tconn.execute("SELECT c.*, b.title AS system_title FROM log_changes c LEFT JOIN log_books b"
                           " ON b.id = c.book_id WHERE c.entry_id = ?", (entry_id,)).fetchone()
    if change:
        change = dict(change)
        change["system_title"] = _system_name(change.get("system_title") or "")
        change["flips"] = [f for f in (change.get("flips") or "").split("\n") if f]
    found["change"] = change
    found["placements"] = [dict(r) for r in tconn.execute(
        "SELECT p.id, p.book_id, p.section_id, p.position, p.rendered, b.kind, b.title, b.file_id, b.day"
        " FROM log_placements p JOIN log_books b ON b.id = p.book_id WHERE p.entry_id = ? ORDER BY b.kind, b.id",
        (entry_id,))]
    return found


def _system_name(title: str) -> str:
    """'000 - NETWORK CHANGE LOG' -> 'Network'."""
    short = _short(title)
    return short.title() if short and short == short.lower() and title.isupper() else (short or title)


def entries(tconn, *, library_id: int | None = None, library_ids: list[int] | None = None, day: str | None = None,
            book_id: int | None = None, ref: str | None = None, who: str | None = None, user_id: int | None = None,
            text: str | None = None, since: str | None = None, until: str | None = None, tested: str | None = None,
            status: str | None = None, kind: str | None = None, include_struck: bool = True,
            limit: int = 200, newest_first: bool = True) -> list[dict]:
    """Entries across logs, for get_log, find_log_entries and the page. `who`/`user_id` give "my work logs" (Q6);
    tested='unset' finds entries that don't say. A day's entries are its daily log's and any others of that day."""
    where, params = ["1 = 1"], []
    if library_ids is not None:
        if not library_ids:
            return []
        where.append(f"(e.library_id IN ({','.join('?' * len(library_ids))}) OR e.id IN (SELECT p.entry_id FROM"
                     f" log_placements p JOIN log_books b ON b.id = p.book_id WHERE b.library_id IN"
                     f" ({','.join('?' * len(library_ids))})))")
        params.extend(library_ids)
        params.extend(library_ids)
    if library_id is not None:
        where.append("e.library_id = ?")
        params.append(library_id)
    if day:
        where.append("e.day = ?")
        params.append(day)
    if book_id is not None:
        where.append("e.id IN (SELECT entry_id FROM log_placements WHERE book_id = ?)")
        params.append(book_id)
    if ref:
        where.append("e.id IN (SELECT entry_id FROM log_refs WHERE ref = ?)")
        params.append(ref.strip().upper())
    if who or user_id is not None:
        mine = []
        if who:
            mine.append("lower(e.who) = lower(?) OR lower(e.who) LIKE lower(?)")
            params.extend([who, f"{who},%"])
        if user_id is not None:
            mine.append("e.user_id = ?")
            params.append(user_id)
        where.append("(" + " OR ".join(mine) + ")")
    if text:
        where.append("(e.title LIKE ? OR e.body LIKE ? OR e.tested_note LIKE ?)")
        params.extend([f"%{text}%"] * 3)
    if since:
        where.append("coalesce(e.at, e.day) >= ?")
        params.append(since)
    if until:
        where.append("coalesce(e.at, e.day) <= ?")
        params.append(until)
    if tested == "unset":
        where.append("e.tested IS NULL")
    elif tested:
        where.append("e.tested = ?")
        params.append(tested)
    if status:
        where.append("e.id IN (SELECT entry_id FROM log_changes WHERE status = ?)")
        params.append(status)
    if kind:
        where.append("e.kind = ?")
        params.append(kind)
    if not include_struck:
        where.append("e.struck = 0")
    order = "DESC" if newest_first else "ASC"
    rows = tconn.execute(f"SELECT e.id FROM log_entries e WHERE {' AND '.join(where)}"
                         f" ORDER BY (e.at IS NULL), coalesce(e.at, e.day || 'T') {order}, e.id {order} LIMIT ?",
                         [*params, limit]).fetchall()
    return [entry(tconn, r["id"]) for r in rows]


def _plain_preview(text: str) -> str:
    """Text for a short preview: bold/italic marks out, but code spans and underscores inside words kept. (It used to
    drop every * ` _, so `who_note` read "whonote" and Lumis thought their text had been eaten: MN-26 feedback.)"""
    text = re.sub(r"\*\*|__", "", text)                                   # **bold** and __bold__
    return re.sub(r"(?<![\w*])\*(?=\S)|(?<=\S)\*(?![\w*])|(?<!\w)_(?=\S)|(?<=\S)_(?!\w)", "", text)   # *italic*, _italic_


def summary(found: dict, *, length: int = 160) -> dict:
    """An entry in a few fields, for tool answers that shouldn't cost the whole text (P4)."""
    body = " ".join(_plain_preview(found.get("body") or "").split())
    out = {"id": found["id"], "at": found["at"], "day": found["day"], "who": found["who"], "title": found["title"],
           "refs": found["refs"], "tested": found["tested"], "revision": found["revision"],
           "text": body[:length] + ("…" if len(body) > length else "")}
    if found.get("change"):
        out["status"] = found["change"]["status"]
        out["system"] = found["change"]["system_title"]
    if found.get("struck"):
        out["struck"] = True
    out["filed_in"] = [{"log": p["title"], "kind": p["kind"], "file_id": p["file_id"]} for p in found["placements"]]
    return out


def events(tconn, *, entry_id: int | None = None, book_id: int | None = None, limit: int = 100) -> list[dict]:
    if entry_id is not None:
        rows = tconn.execute("SELECT * FROM log_events WHERE entry_id = ? ORDER BY id DESC LIMIT ?", (entry_id, limit))
    elif book_id is not None:
        rows = tconn.execute("SELECT * FROM log_events WHERE book_id = ? OR entry_id IN (SELECT entry_id FROM"
                             " log_placements WHERE book_id = ?) ORDER BY id DESC LIMIT ?", (book_id, book_id, limit))
    else:
        rows = tconn.execute("SELECT * FROM log_events ORDER BY id DESC LIMIT ?", (limit,))
    return [{k: r[k] for k in r.keys() if k not in ("before", "after")} for r in rows]


def entries_for_ref(tconn, ref: str, limit: int = 20) -> list[dict]:
    """A task's log entries, newest first (the Log section on tasks, get_task)."""
    return [summary(e) for e in entries(tconn, ref=ref, limit=limit)]


def days(tconn, library_ids: list[int] | None = None, limit: int = 60) -> list[dict]:
    """The days that have a daily log, newest first."""
    sql = ("SELECT b.id, b.day, b.file_id, b.library_id, (SELECT count(*) FROM log_placements p WHERE p.book_id = b.id)"
           " AS entries FROM log_books b WHERE b.kind = 'daily'")
    params: list = []
    if library_ids is not None:
        if not library_ids:
            return []
        sql += f" AND b.library_id IN ({','.join('?' * len(library_ids))})"
        params.extend(library_ids)
    return [dict(r) for r in tconn.execute(sql + " ORDER BY b.day DESC LIMIT ?", [*params, limit])]


# ----------------------------------------------------------- the changes
def _bump(tconn, book_ids) -> None:
    for book_id in set(b for b in book_ids if b is not None):
        tconn.execute("UPDATE log_books SET revision = revision + 1, updated_at = ? WHERE id = ?", (now_utc(), book_id))


def _snapshot(tconn, entry_id: int) -> dict | None:
    row = tconn.execute("SELECT * FROM log_entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        return None
    change = tconn.execute("SELECT * FROM log_changes WHERE entry_id = ?", (entry_id,)).fetchone()
    return {"entry": dict(row), "change": dict(change) if change else None,
            "refs": [dict(r) for r in tconn.execute("SELECT ref, position FROM log_refs WHERE entry_id = ?", (entry_id,))],
            "links": [dict(r) for r in tconn.execute("SELECT kind, target, label FROM log_links WHERE entry_id = ?",
                                                     (entry_id,))],
            "placements": [dict(r) for r in tconn.execute("SELECT * FROM log_placements WHERE entry_id = ?",
                                                          (entry_id,))]}


def _event(tconn, entry_id, book_id, who, user_id, via, op, summary_text, before, after) -> int:
    return tconn.execute(
        "INSERT INTO log_events(book_id, entry_id, at, who, user_id, via, op, summary, before, after)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (book_id, entry_id, now_utc(), who, user_id, via, op, summary_text,
         json.dumps(before, ensure_ascii=False) if before is not None else None,
         json.dumps(after, ensure_ascii=False) if after is not None else None)).lastrowid


def _insert_section(tconn, book_id: int, position: int, **cols) -> int:
    """A new section at `position` (later ones move down one)."""
    tconn.execute("UPDATE log_sections SET position = position + 1 WHERE book_id = ? AND position >= ?",
                  (book_id, position))
    cols = {"pre": "", "pre_lines": 0, "role": "other", **cols}
    names = ", ".join(cols)
    return tconn.execute(f"INSERT INTO log_sections(book_id, position, {names}) VALUES (?, ?, "
                         f"{', '.join('?' * len(cols))})", (book_id, position, *cols.values())).lastrowid


def _sections(tconn, book_id: int) -> list[sqlite3.Row]:
    return tconn.execute("SELECT * FROM log_sections WHERE book_id = ? ORDER BY position", (book_id,)).fetchall()


def _placements(tconn, section_id: int) -> list[sqlite3.Row]:
    return tconn.execute("SELECT * FROM log_placements WHERE section_id = ? ORDER BY position", (section_id,)).fetchall()


def _place(tconn, entry_id: int, book_id: int, section_id: int, *, at_top: bool, lines: list[str]) -> int:
    """Put an entry's lines into a section, first or last. Appending after an entry that ends in blank lines moves
    those blanks after the new one, so the gap stays below the group."""
    existing = _placements(tconn, section_id)
    tail: list[str] = []
    section = tconn.execute("SELECT * FROM log_sections WHERE id = ?", (section_id,)).fetchone()
    later = tconn.execute("SELECT 1 FROM log_sections WHERE book_id = ? AND position > ?",
                          (book_id, section["position"])).fetchone() is not None
    pre = _lines(section["pre"], section["pre_lines"])
    if not existing and section["heading"] is not None and section["role"] != "topic" and (not pre or pre[-1].strip() != ""):
        t, n = _join(pre + [""])                                # a blank line between the heading and the first entry
        tconn.execute("UPDATE log_sections SET pre = ?, pre_lines = ? WHERE id = ?", (t, n, section_id))
    if at_top:
        tconn.execute("UPDATE log_placements SET position = position + 1 WHERE section_id = ?", (section_id,))
        position = 0
        heading_entries = tconn.execute("SELECT kind FROM log_books WHERE id = ?", (book_id,)).fetchone()["kind"] \
            == "change"                                          # ### entries are kept apart by a blank line
        if (not existing and later) or (existing and heading_entries):
            tail = [""]
    else:
        position = (existing[-1]["position"] + 1) if existing else 0
        if existing:
            last = existing[-1]
            last_tail = _lines(last["tail"], last["tail_lines"])
            blanks: list[str] = []
            while last_tail and last_tail[-1].strip() == "":
                blanks.insert(0, last_tail.pop())
            if blanks:
                t, n = _join(last_tail)
                tconn.execute("UPDATE log_placements SET tail = ?, tail_lines = ? WHERE id = ?", (t, n, last["id"]))
                tail = blanks
        elif later:
            tail = [""]
    t, n = _join(tail)
    return tconn.execute("INSERT INTO log_placements(entry_id, book_id, section_id, position, markdown, tail,"
                         " tail_lines, rendered) VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                         (entry_id, book_id, section_id, position, "\n".join(lines), t, n)).lastrowid


def day_book(tconn, library_id: int | None, day: str, *, who: str = "Mnemerynne", create: bool = True) -> sqlite3.Row | None:
    """A side's daily log for a day; made (without a file yet: write-through makes it) on the day's first entry.
    Call inside the write lock when `create`."""
    row = tconn.execute("SELECT * FROM log_books WHERE kind = 'daily' AND library_id IS ? AND day = ?",
                        (library_id, day)).fetchone()
    if row is not None or not create:
        return row
    doc = W.parse(W.new_daily_text(day), "daily")
    book_id = tconn.execute("INSERT INTO log_books(kind, title, library_id, day) VALUES ('daily', ?, ?, ?)",
                            (f"{day}.md", library_id, day)).lastrowid
    for position, section in enumerate(doc.sections):
        role, _ = W.section_role("daily", section.heading)
        pre, pre_n = _join(section.pre)
        tconn.execute("INSERT INTO log_sections(book_id, position, heading, pre, pre_lines, role, rendered)"
                      " VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (book_id, position, section.heading, pre, pre_n, role, int(role == "todo")))
    tconn.execute("INSERT INTO log_events(book_id, who, via, op, summary) VALUES (?, ?, 'automation', 'create', ?)",
                  (book_id, who, f"daily log for {day} started"))
    return book(tconn, book_id)


def _topic_section(tconn, book_row, ref: str | None, title: str, topic: str | None) -> tuple[int, bool]:
    """The topic (### under ✅ Done) an entry goes under: one named by `topic`, else the day's topic for its main
    ref, else a new one at the end of ✅ Done (so topics read in time order). Returns (section id, made)."""
    rows = _sections(tconn, book_row["id"])
    if topic:
        for r in rows:
            if r["role"] == "topic" and (str(r["id"]) == str(topic) or (r["title"] or "") == topic
                                         or W.heading_text(r["heading"]) == topic):
                return r["id"], False
    elif ref:
        for r in rows:
            if r["role"] == "topic" and r["topic_ref"] == ref:
                return r["id"], False
    done_at = next((i for i, r in enumerate(rows) if r["role"] == "done"), None)
    if done_at is None:                                          # an odd day file: a ✅ Done before any To do
        todo_at = next((i for i, r in enumerate(rows) if r["role"] == "todo"), len(rows))
        position = rows[todo_at]["position"] if todo_at < len(rows) else len(rows)
        _insert_section(tconn, book_row["id"], position, heading="## ✅ Done", pre="", pre_lines=1, role="done")
        rows = _sections(tconn, book_row["id"])
        done_at = next(i for i, r in enumerate(rows) if r["role"] == "done")
    end = done_at + 1
    while end < len(rows) and W.heading_level(rows[end]["heading"]) >= 3:
        end += 1
    position = rows[end]["position"] if end < len(rows) else (rows[-1]["position"] + 1)
    _ensure_gap_before(tconn, book_row["id"], position)
    section_id = _insert_section(tconn, book_row["id"], position, heading=f"### {topic or title}", role="topic",
                                 topic_ref=ref, rendered=1, title=topic or title)
    return section_id, True


def _ensure_gap_before(tconn, book_id: int, position: int) -> None:
    """A new heading at `position` gets a blank line above it: the text before it ends with one."""
    if position == 0:
        return
    prev = tconn.execute("SELECT * FROM log_sections WHERE book_id = ? AND position < ? ORDER BY position DESC LIMIT 1",
                         (book_id, position)).fetchone()
    if prev is None:
        return
    last = tconn.execute("SELECT * FROM log_placements WHERE section_id = ? ORDER BY position DESC LIMIT 1",
                         (prev["id"],)).fetchone()
    if last is not None:
        tail = _lines(last["tail"], last["tail_lines"])
        if not tail or tail[-1].strip() != "":
            t, n = _join(tail + [""])
            tconn.execute("UPDATE log_placements SET tail = ?, tail_lines = ? WHERE id = ?", (t, n, last["id"]))
        return
    pre = _lines(prev["pre"], prev["pre_lines"])
    if prev["heading"] is None and not pre:
        return
    if not pre or pre[-1].strip() != "":
        t, n = _join(pre + [""])
        tconn.execute("UPDATE log_sections SET pre = ?, pre_lines = ? WHERE id = ?", (t, n, prev["id"]))


def _completed_section(tconn, book_id: int) -> int:
    """A daily log's ☑️ Completed tasks section (the day's ticked tasks), made above 📌 To do when it isn't there."""
    rows = _sections(tconn, book_id)
    for r in rows:
        if r["role"] == "completed":
            return r["id"]
    todo = next((r for r in rows if r["role"] == "todo"), None)
    position = todo["position"] if todo else len(rows)
    _ensure_gap_before(tconn, book_id, position)
    return _insert_section(tconn, book_id, position, heading=W.COMPLETED_HEADING, pre="", pre_lines=1,
                           role="completed")


def _app_day_section(tconn, book_id: int, day: str) -> int:
    """An app log's ## <day>, made above the newest day when it isn't there."""
    rows = _sections(tconn, book_id)
    for r in rows:
        if r["role"] == "day" and r["day"] == day:
            return r["id"]
    first_day = next((r for r in rows if r["role"] == "day"), None)
    position = first_day["position"] if first_day else len(rows)
    _ensure_gap_before(tconn, book_id, position)
    return _insert_section(tconn, book_id, position, heading=f"## {day}", role="day", day=day)


def _change_section(tconn, book_id: int) -> int:
    """Where a new change goes: the ## Entries section (made when the log has none)."""
    rows = _sections(tconn, book_id)
    for r in rows:
        if r["role"] == "entries":
            pre = _lines(r["pre"], r["pre_lines"])
            if any(W.is_no_entries_note(line) for line in pre):          # "_(no changes recorded …)_" goes
                kept = [line for line in pre if not W.is_no_entries_note(line)]
                while len(kept) > 1 and kept[-1].strip() == "" and kept[-2].strip() == "":
                    kept.pop()
                t, n = _join(kept)
                tconn.execute("UPDATE log_sections SET pre = ?, pre_lines = ? WHERE id = ?", (t, n, r["id"]))
            return r["id"]
    position = len(rows)
    _ensure_gap_before(tconn, book_id, position)
    return _insert_section(tconn, book_id, position, heading="## Entries", pre="", pre_lines=1, role="entries")


def _app_books_for(tconn, refs: list[str], apps, library_id) -> list[sqlite3.Row]:
    """The app logs an entry goes in: every one whose prefixes take one of its refs, and any named in `apps`."""
    found: dict[int, sqlite3.Row] = {}
    prefixes = {r.split("-")[0] for r in refs}
    for row in tconn.execute("SELECT * FROM log_books WHERE kind = 'app'"):
        if library_id is not None and row["library_id"] not in (library_id, None):
            continue
        if prefixes & set(_from_csv(row["prefixes"])):
            found[row["id"]] = row
    for name in apps or ():
        row = find_book(tconn, name, kind="app", library_id=library_id)
        found[row["id"]] = row
    return list(found.values())


def _redraw(tconn, entry_id: int) -> list[int]:
    """Draw an entry again in every book it's drawn in (rendered placements), and those books' drawn topic
    headings. Returns the books touched."""
    found = entry(tconn, entry_id)
    touched = []
    for p in tconn.execute("SELECT p.*, b.kind FROM log_placements p JOIN log_books b ON b.id = p.book_id"
                           " WHERE p.entry_id = ?", (entry_id,)).fetchall():
        touched.append(p["book_id"])
        if not p["rendered"]:
            continue
        lines = _draw(tconn, found, p["kind"], p["section_id"])
        tconn.execute("UPDATE log_placements SET markdown = ? WHERE id = ?", ("\n".join(lines), p["id"]))
        if p["kind"] == "daily":
            _redraw_topic(tconn, p["section_id"])
    return touched


def _draw(tconn, found: dict, kind: str, section_id: int) -> list[str]:
    if kind == "change":
        return W.draw_change_entry(found)
    if kind == "app":
        return W.draw_app_entry(found)
    first = tconn.execute("SELECT e.who, e.for_whom FROM log_placements p JOIN log_entries e ON e.id = p.entry_id"
                          " WHERE p.section_id = ? ORDER BY p.position LIMIT 1", (section_id,)).fetchone()
    topic_who = W.who_words(dict(first)) if first else None
    section = tconn.execute("SELECT rendered FROM log_sections WHERE id = ?", (section_id,)).fetchone()
    return W.draw_daily_entry(found, topic_who=topic_who if section and section["rendered"] else None)


def _redraw_topic(tconn, section_id: int) -> None:
    s = tconn.execute("SELECT * FROM log_sections WHERE id = ?", (section_id,)).fetchone()
    if s is None or not s["rendered"] or s["role"] != "topic":
        return
    rows = tconn.execute("SELECT e.id, e.at, e.who, e.for_whom FROM log_placements p JOIN log_entries e"
                         " ON e.id = p.entry_id WHERE p.section_id = ? ORDER BY p.position", (section_id,)).fetchall()
    if not rows:
        return
    refs: list[str] = [s["topic_ref"]] if s["topic_ref"] else []
    for r in rows:
        for (ref,) in tconn.execute("SELECT ref FROM log_refs WHERE entry_id = ? ORDER BY position", (r["id"],)):
            if ref not in refs:
                refs.append(ref)
    times = sorted(r["at"] for r in rows if r["at"])
    whos = [W.who_words(dict(r)) for r in rows]
    heading = W.draw_topic_heading(s["title"] or "", refs, whos, times[0], times[-1]) if times else s["heading"]
    tconn.execute("UPDATE log_sections SET heading = ? WHERE id = ?", (heading, section_id))
    for r in rows:                                               # who shows on a bullet only when it isn't the topic's
        p = tconn.execute("SELECT p.id, p.rendered FROM log_placements p WHERE p.section_id = ? AND p.entry_id = ?",
                          (section_id, r["id"])).fetchone()
        if p and p["rendered"]:
            lines = W.draw_daily_entry(entry(tconn, r["id"]), topic_who=whos[0])
            tconn.execute("UPDATE log_placements SET markdown = ? WHERE id = ?", ("\n".join(lines), p["id"]))


def _clean_refs(refs) -> list[str]:
    out = []
    for ref in refs or ():
        ref = str(ref).strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9]{0,4}-\d{1,4}[A-Z]?", ref):
            raise StoreError(f"{ref!r} isn't a task ID (like W-58 or MN-25).")
        ref = ref[:-1] + ref[-1].lower() if ref[-1].isalpha() and ref[-2].isdigit() else ref
        if ref not in out:
            out.append(ref)
    return out


def _clean_links(links) -> list[dict]:
    out = []
    for link in links or ():
        if isinstance(link, bool):
            raise StoreError("A link is a file ID, a commit, a URL, or {kind, target, label}.")
        if isinstance(link, (int, float)):                       # links=[7526]: a file ID as a number
            link = str(int(link))
        if isinstance(link, str):
            text = link.strip()
            if re.fullmatch(r"[0-9a-f]{7,40}", text):
                link = {"kind": "commit", "target": text}
            elif re.fullmatch(r"\d+", text):
                link = {"kind": "file", "target": text}
            elif text.startswith(("http://", "https://")):
                link = {"kind": "url", "target": text}
            else:
                link = {"kind": "other", "target": text}
        if not isinstance(link, dict):
            raise StoreError("A link is a file ID, a commit, a URL, or {kind, target, label}.")
        kind = link.get("kind") or "url"
        if kind not in ("commit", "file", "url", "ticket", "entry", "release", "other"):
            raise StoreError("A link's kind is one of: commit, file, url, ticket, entry, release, other.")
        if not str(link.get("target") or "").strip():
            raise StoreError("A link needs a target.")
        out.append({"kind": kind, "target": str(link["target"]).strip(), "label": link.get("label")})
    return out


def _clean_at(value: str, day: str | None) -> str:
    """A corrected time: 'YYYY-MM-DDTHH:MM[:SS]Z' (or with a space), or 'HH:MM[Z]' on the entry's own day."""
    text = (value or "").strip().replace(" ", "T").rstrip("Z").rstrip("z")
    m = re.fullmatch(r"(?:(\d{4}-\d{2}-\d{2})T)?(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if not m:
        raise StoreError("at is a UTC time like 2026-12-01T19:05Z, or 19:05Z on the entry's own day.")
    when_day = m.group(1) or day
    if not when_day:
        raise StoreError("This entry has no day, so give the full date: 2026-12-01T19:05Z.")
    hour, minute = int(m.group(2)), int(m.group(3))
    if hour > 23 or minute > 59:
        raise StoreError("at's time isn't a real time of day.")
    try:
        date.fromisoformat(when_day)
    except ValueError:
        raise StoreError("at's date isn't a real date.") from None
    return f"{when_day}T{hour:02d}:{minute:02d}:{m.group(4) or '00'}Z"


def _tested(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    value = {"n-a": "n/a", "na": "n/a", "none": "n/a", "true": "yes", "false": "no", "partial": "partly"}.get(
        str(value).lower(), str(value).lower())
    if value not in W.TESTED:
        raise StoreError("tested is one of: yes, partly, no, n/a.")
    return value


def _status(value: str | None) -> str:
    value = (value or "done").lower().replace(" ", "_").replace("-", "_")
    value = {"notdone": "not_done", "temp": "temporary", "plan": "planned"}.get(value, value)
    if value not in W.STATUSES:
        raise StoreError("status is one of: planned, done, temporary, undone, not_done.")
    return value


def add_entry(tconn, *, title: str, text: str = "", library_id: int | None = None, refs=(), tested: str | None = None,
              tested_note: str | None = None, links=(), apps=(), topic: str | None = None, by_edith: bool = False,
              who: str, for_whom: str | None = None, user_id: int | None = None, via: str = "tool",
              day: str | None = None, day_reason: str | None = None, change: dict | None = None,
              daily: bool = True, handoff: bool = False, now: datetime | None = None,
              completed: bool = False, at: str | None = None) -> dict:
    """One piece of work, filed in every right place in one transaction: the side's daily log for today (under the
    topic for its main ref), the app log of every app its refs or `apps` name, and, for a change (`change` =
    {system, status, old, new, undo, why}), that system's change log. Returns the entry and where it was filed."""
    title = (title or "").strip()
    if not title:
        raise StoreError("An entry needs a title (a few words: what was done).")
    who = nice_who(who)                                          # "edith" (a bare username) -> "Edith"
    if not who:
        raise StoreError("An entry needs who wrote it (name=).")
    check_secrets(title, text, tested_note, *(change or {}).values() if change else ())
    refs = _clean_refs(refs)
    links = _clean_links(links)
    tested = _tested(tested)
    if via not in ("page", "tool", "import", "automation", "fallback"):
        via = "tool"
    stamp = at or (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")   # `at`: a tick's own time
    with _WRITE, db.transaction(tconn):
        own_day = today(tconn, library_id, now)
        if day and day != own_day:
            if not (day_reason or "").strip():
                raise StoreError(f"Today is {own_day}; to file this under {day}, say why (day_reason).")
            if day > own_day:
                raise StoreError("An entry can't be filed under a day that hasn't come yet.")
        day = day or own_day
        system = None
        if change is not None:
            if not str(change.get("system") or "").strip():
                raise StoreError("A change needs its system (the change log: a name like Network, a prefix like NW, "
                                 "or the log's file ID).")
            system = find_book(tconn, change["system"], kind="change", library_id=library_id)
        entry_id = tconn.execute(
            "INSERT INTO log_entries(kind, at, day, library_id, who, for_whom, user_id, by_edith, via, title, body,"
            " tested, tested_note, handoff) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("change" if change is not None else "work", stamp, day, library_id, who.strip(), for_whom, user_id,
             int(bool(by_edith)), via, title, (text or "").strip(), tested, tested_note, int(bool(handoff)))).lastrowid
        for i, ref in enumerate(refs):
            tconn.execute("INSERT INTO log_refs(entry_id, ref, position) VALUES (?, ?, ?)", (entry_id, ref, i))
        for link in links:
            tconn.execute("INSERT INTO log_links(entry_id, kind, target, label) VALUES (?, ?, ?, ?)",
                          (entry_id, link["kind"], link["target"], link["label"]))
        if change is not None:
            status = _status(change.get("status"))
            tconn.execute("INSERT INTO log_changes(entry_id, book_id, status, old_value, new_value, undo, why, live_at)"
                          " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (entry_id, system["id"], status, change.get("old"), change.get("new"), change.get("undo"),
                           change.get("why"), stamp if status == "done" else None))
        found = entry(tconn, entry_id)
        touched: list[int] = []
        if change is not None:
            section_id = _change_section(tconn, system["id"])
            _place(tconn, entry_id, system["id"], section_id, at_top=True, lines=W.draw_change_entry(found))
            touched.append(system["id"])
        if daily:
            day_row = day_book(tconn, library_id, day, who=who)
            if completed:                                        # a ticked task: the day's ☑️ Completed tasks
                section_id = _completed_section(tconn, day_row["id"])
            else:
                section_id, _ = _topic_section(tconn, day_row, refs[0] if refs else None, title, topic)
            _place(tconn, entry_id, day_row["id"], section_id, at_top=False,
                   lines=_draw(tconn, found, "daily", section_id))
            _redraw_topic(tconn, section_id)
            touched.append(day_row["id"])
        for app in _app_books_for(tconn, refs, apps, library_id):
            section_id = _app_day_section(tconn, app["id"], day)
            _place(tconn, entry_id, app["id"], section_id, at_top=True, lines=W.draw_app_entry(found))
            touched.append(app["id"])
        if not touched:
            raise StoreError("This entry has nowhere to go: give daily=True, an app, or a change's system.")
        _bump(tconn, touched)
        after = _snapshot(tconn, entry_id)
        after["made_sections"] = _empty_made_sections(tconn, entry_id)
        op = "change" if change is not None else "add"
        what = f"{status_words_short(found)}{title}"
        if day_reason:
            what += f" (filed under {day}: {day_reason.strip()})"
        _event(tconn, entry_id, touched[0], who.strip(), user_id, via, op, what[:300], None, after)
        result = entry(tconn, entry_id)
    return result


def similar_entries(tconn, *, library_id: int | None, title: str, system: str | None = None,
                    now: datetime | None = None) -> list[dict]:
    """Entries already filed today on this side with the same title (case and spacing ignored), and for a change
    the same system: a heads-up before filing a double (MN-26 feedback 7). Never stops anything."""
    wanted = " ".join((title or "").lower().split())
    if not wanted:
        return []
    day = today(tconn, library_id, now)
    rows = tconn.execute("SELECT id, title, kind FROM log_entries WHERE day = ? AND library_id IS ? AND struck = 0",
                         (day, library_id)).fetchall()
    found = [dict(r) for r in rows if " ".join((r["title"] or "").lower().split()) == wanted]
    if system and found:
        try:
            book_id = find_book(tconn, system, kind="change", library_id=library_id)["id"]
        except StoreError:
            return found
        same = {r[0] for r in tconn.execute("SELECT entry_id FROM log_changes WHERE book_id = ?", (book_id,))}
        found = [e for e in found if e["id"] in same]
    return found


def status_words_short(found: dict) -> str:
    change = found.get("change")
    return f"{W.status_words(change['status'])} " if change and change.get("status") else ""


def _empty_made_sections(tconn, entry_id: int) -> list[int]:
    """Sections this entry is alone in that the tools made (a new topic, a new app day): undo takes them away."""
    out = []
    for p in tconn.execute("SELECT section_id FROM log_placements WHERE entry_id = ?", (entry_id,)).fetchall():
        others = tconn.execute("SELECT count(*) FROM log_placements WHERE section_id = ? AND entry_id != ?",
                               (p["section_id"], entry_id)).fetchone()[0]
        s = tconn.execute("SELECT role, rendered FROM log_sections WHERE id = ?", (p["section_id"],)).fetchone()
        if others == 0 and s and (s["rendered"] or s["role"] == "day"):
            out.append(p["section_id"])
    return out


def update_entry(tconn, entry_id: int, *, who: str, user_id: int | None = None, via: str = "tool",
                 add_text: str | None = None, tested: str | None = None, tested_note: str | None = None,
                 status: str | None = None, title: str | None = None, text: str | None = None,
                 strike: str | None = None, revision: int | None = None, link=None, refs=None,
                 at: str | None = None) -> dict:
    """One change to an entry, in every book it's in: add a line, set tested, flip a change's status, correct the
    title/text (carries `revision`; a newer one is Stale), strike it with a reason, add a link, set its refs,
    correct its time (`at`: 'YYYY-MM-DDTHH:MMZ', or 'HH:MMZ' on the entry's own day; MN-26 feedback)."""
    check_secrets(add_text, tested_note, title, text, strike)
    with _WRITE, db.transaction(tconn):
        before = _snapshot(tconn, entry_id)
        if before is None:
            raise NotFound(f"There's no log entry {entry_id}.")
        row = before["entry"]
        if revision is not None and revision != row["revision"]:
            raise Stale(f"Entry {entry_id} changed since you read it (revision {row['revision']}, you had {revision}).",
                        summary(entry(tconn, entry_id)))
        ops, said = [], []
        stamp_text = f"{now_utc()[:10]} {now_utc()[11:16]}Z"
        if add_text and add_text.strip():
            body = (row["body"] or "").rstrip()
            line = f"{add_text.strip()} *({stamp_text}, {who})*"
            tconn.execute("UPDATE log_entries SET body = ? WHERE id = ?",
                          (f"{body}\n{line}" if body else line, entry_id))
            _append_to_typed(tconn, entry_id, f"{add_text.strip()} *({stamp_text}, {who})*")
            ops.append("text")
            said.append(f"added: {add_text.strip()[:80]}")
        if tested is not None or tested_note is not None:
            value = _tested(tested) if tested is not None else row["tested"]
            tconn.execute("UPDATE log_entries SET tested = ?, tested_note = ? WHERE id = ?",
                          (value, tested_note if tested_note is not None else row["tested_note"], entry_id))
            words = W.tested_words(value, tested_note if tested_note is not None else row["tested_note"])
            if words:
                _append_to_typed(tconn, entry_id, f"{words} *({stamp_text}, {who})*")
            ops.append("tested")
            said.append(f"tested: {value}")
        if status is not None:
            change = before["change"]
            if change is None:
                raise StoreError(f"Entry {entry_id} isn't a change, so it has no status.")
            new = _status(status)
            old = change["status"] or "?"
            if new != old:
                flip = f"{W.STATUSES[old][1] if old in W.STATUSES else old} → {W.STATUSES[new][1]} {stamp_text} ({who})"
                flips = "\n".join(f for f in [(change["flips"] or "").strip(), flip] if f)
                tconn.execute("UPDATE log_changes SET status = ?, flips = ?, live_at = coalesce(live_at, ?)"
                              " WHERE entry_id = ?", (new, flips, now_utc() if new == "done" else None, entry_id))
                _flip_typed_heading(tconn, entry_id, new, f"**Status:** {flip}")
                ops.append("status")
                said.append(f"{W.STATUSES[new][0]} {flip}")
        if title is not None or text is not None:
            if title is not None and not title.strip():
                raise StoreError("A title can't be empty.")
            tconn.execute("UPDATE log_entries SET title = coalesce(?, title), body = coalesce(?, body) WHERE id = ?",
                          (title.strip() if title is not None else None, text.strip() if text is not None else None,
                           entry_id))
            if row["via"] == "import":                           # an entry as typed: its text is its Markdown
                for p in tconn.execute("SELECT id, rendered FROM log_placements WHERE entry_id = ?", (entry_id,)):
                    if not p["rendered"] and text is not None:
                        tconn.execute("UPDATE log_placements SET markdown = ? WHERE id = ?", (text.rstrip(), p["id"]))
            ops.append("correct")
            said.append("corrected")
        if strike is not None:
            reason = strike.strip() or "no reason given"
            tconn.execute("UPDATE log_entries SET struck = 1, struck_reason = ? WHERE id = ?", (reason, entry_id))
            _append_to_typed(tconn, entry_id, f"~~Struck~~ *({stamp_text}, {who})*: {reason}")
            ops.append("strike")
            said.append(f"struck: {reason}")
        if at is not None:
            new_at = _clean_at(at, row["day"])
            tconn.execute("UPDATE log_entries SET at = ? WHERE id = ?", (new_at, entry_id))
            ops.append("at")
            said.append(f"time: {row['at'] or 'none'} → {new_at}")
        if link:
            for item in _clean_links([link] if isinstance(link, (str, dict, int, float)) else link):
                tconn.execute("INSERT INTO log_links(entry_id, kind, target, label) VALUES (?, ?, ?, ?)",
                              (entry_id, item["kind"], item["target"], item["label"]))
            ops.append("link")
            said.append("link added")
        if refs is not None:
            tconn.execute("DELETE FROM log_refs WHERE entry_id = ?", (entry_id,))
            for i, ref in enumerate(_clean_refs(refs)):
                tconn.execute("INSERT INTO log_refs(entry_id, ref, position) VALUES (?, ?, ?)", (entry_id, ref, i))
            ops.append("refs")
            said.append("refs: " + ", ".join(_clean_refs(refs)))
        if not ops:
            raise StoreError("Nothing to change: give add_text, tested, status, title/text, strike, link, refs"
                             " or at.")
        tconn.execute("UPDATE log_entries SET revision = revision + 1, updated_at = ? WHERE id = ?",
                      (now_utc(), entry_id))
        touched = _redraw(tconn, entry_id)
        _bump(tconn, touched)
        _event(tconn, entry_id, touched[0] if touched else None, who, user_id, via,
               ops[0] if len(ops) == 1 else "change", f"{row['title'][:80]}: " + "; ".join(said)[:220],
               before, _snapshot(tconn, entry_id))
        return entry(tconn, entry_id)


def _append_to_typed(tconn, entry_id: int, line: str) -> None:
    """An entry kept as typed gets the new line at its end (a bullet under it); drawn ones are redrawn instead."""
    for p in tconn.execute("SELECT p.id, p.markdown, b.kind FROM log_placements p JOIN log_books b"
                           " ON b.id = p.book_id WHERE p.entry_id = ? AND p.rendered = 0", (entry_id,)).fetchall():
        bullet = f"- {line}" if p["kind"] == "change" else f"  - {line}"
        tconn.execute("UPDATE log_placements SET markdown = ? WHERE id = ?",
                      (p["markdown"].rstrip("\n") + "\n" + bullet, p["id"]))


def _flip_typed_heading(tconn, entry_id: int, status: str, line: str) -> None:
    """A change kept as typed: its heading's status part becomes the new one, and a Status line records the flip."""
    for p in tconn.execute("SELECT p.id, p.markdown, b.kind FROM log_placements p JOIN log_books b"
                           " ON b.id = p.book_id WHERE p.entry_id = ? AND p.rendered = 0", (entry_id,)).fetchall():
        lines = p["markdown"].split("\n")
        if p["kind"] == "change" and lines and " · " in lines[0]:
            parts = lines[0].split(" · ")
            if len(parts) >= 3:
                parts[1] = W.status_words(status)
                lines[0] = " · ".join(parts)
        lines.append(f"- {line}" if p["kind"] == "change" else f"  - {line}")
        tconn.execute("UPDATE log_placements SET markdown = ? WHERE id = ?", ("\n".join(lines), p["id"]))


def move_entry(tconn, entry_id: int, *, topic: str, who: str, user_id: int | None = None, via: str = "tool") -> dict:
    """Move an entry to another topic of its day (a topic's title or id; a new title makes a new topic)."""
    with _WRITE, db.transaction(tconn):
        before = _snapshot(tconn, entry_id)
        if before is None:
            raise NotFound(f"There's no log entry {entry_id}.")
        p = tconn.execute("SELECT p.*, b.kind FROM log_placements p JOIN log_books b ON b.id = p.book_id"
                          " WHERE p.entry_id = ? AND b.kind = 'daily'", (entry_id,)).fetchone()
        if p is None:
            raise StoreError("Only an entry in a daily log can move to another topic.")
        if not p["rendered"]:
            raise StoreError("This entry was read in from the old text; it stays where it was typed.")
        book_row = book(tconn, p["book_id"])
        old_section = p["section_id"]
        section_id, _ = _topic_section(tconn, book_row, None, topic, topic)
        if section_id == old_section:
            return entry(tconn, entry_id)
        tconn.execute("DELETE FROM log_placements WHERE id = ?", (p["id"],))
        found = entry(tconn, entry_id)
        _place(tconn, entry_id, book_row["id"], section_id, at_top=False, lines=_draw(tconn, found, "daily", section_id))
        for s in (old_section, section_id):
            _redraw_topic(tconn, s)
        _drop_if_empty(tconn, old_section)
        _bump(tconn, [book_row["id"]])
        _event(tconn, entry_id, book_row["id"], who, user_id, via, "move", f"moved to topic {topic}"[:300], before,
               _snapshot(tconn, entry_id))
        return entry(tconn, entry_id)


def _drop_if_empty(tconn, section_id: int) -> None:
    s = tconn.execute("SELECT * FROM log_sections WHERE id = ?", (section_id,)).fetchone()
    if s is None or not (s["rendered"] or s["role"] == "day"):
        return
    if tconn.execute("SELECT 1 FROM log_placements WHERE section_id = ?", (section_id,)).fetchone():
        return
    tconn.execute("DELETE FROM log_sections WHERE id = ?", (section_id,))
    tconn.execute("UPDATE log_sections SET position = position - 1 WHERE book_id = ? AND position > ?",
                  (s["book_id"], s["position"]))


def undo(tconn, event_id: int, *, who: str, user_id: int | None = None) -> dict:
    """Undo one change: an added entry goes (with a topic or day it alone made); any other change puts the entry
    back as it was before it. Refused when the entry changed again since (undo the later change first)."""
    with _WRITE, db.transaction(tconn):
        ev = tconn.execute("SELECT * FROM log_events WHERE id = ?", (event_id,)).fetchone()
        if ev is None:
            raise NotFound("There's no such change.")
        if ev["undone_by"]:
            raise StoreError("That change was undone already.")
        if ev["entry_id"] is None or ev["op"] in ("import", "create", "undo"):
            raise StoreError("That change can't be undone here.")
        later = tconn.execute("SELECT 1 FROM log_events WHERE entry_id = ? AND id > ? AND undone_by IS NULL"
                              " AND op != 'undo'", (ev["entry_id"], event_id)).fetchone()
        if later:
            raise StoreError("This entry changed again since; undo the later change first.")
        entry_id = ev["entry_id"]
        current = _snapshot(tconn, entry_id)
        books_before = [p["book_id"] for p in (current or {}).get("placements", [])]
        before = json.loads(ev["before"]) if ev["before"] else None
        after = json.loads(ev["after"]) if ev["after"] else {}
        if before is None:                                      # undo an add: the entry goes
            sections = [p["section_id"] for p in (current or {}).get("placements", [])]
            tconn.execute("DELETE FROM log_entries WHERE id = ?", (entry_id,))
            for section_id in sections:
                if section_id in (after.get("made_sections") or []):
                    _drop_if_empty(tconn, section_id)
                else:
                    _redraw_topic(tconn, section_id)
            result = {"entry_id": entry_id, "removed": True}
        else:
            _restore(tconn, before)
            for p in before["placements"]:
                _redraw_topic(tconn, p["section_id"])
            result = entry(tconn, entry_id)
        _bump(tconn, books_before)
        new_id = _event(tconn, entry_id, ev["book_id"], who, user_id, "page", "undo",
                        f"undid: {ev['summary']}"[:300], current, before)
        tconn.execute("UPDATE log_events SET undone_by = ? WHERE id = ?", (new_id, event_id))
        return result


def _restore(tconn, snap: dict) -> None:
    e = snap["entry"]
    cols = [k for k in e if k != "id"]
    tconn.execute(f"UPDATE log_entries SET {', '.join(f'{c} = ?' for c in cols)} WHERE id = ?",
                  [e[c] for c in cols] + [e["id"]])
    tconn.execute("DELETE FROM log_changes WHERE entry_id = ?", (e["id"],))
    if snap["change"]:
        c = snap["change"]
        tconn.execute(f"INSERT INTO log_changes({', '.join(c)}) VALUES ({', '.join('?' * len(c))})", list(c.values()))
    tconn.execute("DELETE FROM log_refs WHERE entry_id = ?", (e["id"],))
    for r in snap["refs"]:
        tconn.execute("INSERT INTO log_refs(entry_id, ref, position) VALUES (?, ?, ?)", (e["id"], r["ref"], r["position"]))
    tconn.execute("DELETE FROM log_links WHERE entry_id = ?", (e["id"],))
    for link in snap["links"]:
        tconn.execute("INSERT INTO log_links(entry_id, kind, target, label) VALUES (?, ?, ?, ?)",
                      (e["id"], link["kind"], link["target"], link["label"]))
    wanted = {p["id"]: p for p in snap["placements"]}
    for p in tconn.execute("SELECT id FROM log_placements WHERE entry_id = ?", (e["id"],)).fetchall():
        if p["id"] not in wanted:
            tconn.execute("DELETE FROM log_placements WHERE id = ?", (p["id"],))
    for p in wanted.values():
        if tconn.execute("SELECT 1 FROM log_sections WHERE id = ?", (p["section_id"],)).fetchone() is None:
            continue
        tconn.execute("INSERT OR REPLACE INTO log_placements(id, entry_id, book_id, section_id, position, markdown,"
                      " tail, tail_lines, rendered) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (p["id"], p["entry_id"], p["book_id"], p["section_id"], p["position"], p["markdown"], p["tail"],
                       p["tail_lines"], p["rendered"]))


# ------------------------------------------------------------- new logs
def create_log(tconn, *, kind: str, title: str, library_id: int | None = None, folder_id: int | None = None,
               prefixes=(), aliases=(), what: str = "", user_id: int | None = None, who: str) -> int:
    """A new app work log or change log (its file is made by the write-through). Returns its book id."""
    if kind not in ("app", "change"):
        raise StoreError("create_log makes an app work log or a change log (daily logs make themselves).")
    title = title.strip()
    if not title:
        raise StoreError("A log needs a title (the app or system's name).")
    text = W.new_app_text(title, what) if kind == "app" else W.new_change_text(title, what)
    file_title = f"000 - {title.upper()} {'WORK LOG' if kind == 'app' else 'CHANGE LOG'}"
    return import_text(tconn, text, kind=kind, title=file_title, folder_id=folder_id, library_id=library_id,
                       prefixes=[p.strip().upper().rstrip("-") for p in prefixes or ()],
                       aliases=list(aliases or ()) + [title], user_id=user_id, who=who)


def set_book(tconn, book_id: int, *, prefixes=None, aliases=None, file_id: int | None = None,
             folder_id: int | None = None, title: str | None = None) -> dict:
    """Change a log's settings (which prefixes feed it, its names, its file once made)."""
    with _WRITE, db.transaction(tconn):
        book(tconn, book_id)
        if prefixes is not None:
            tconn.execute("UPDATE log_books SET prefixes = ? WHERE id = ?",
                          (_csv([p.strip().upper().rstrip("-") for p in prefixes]), book_id))
        if aliases is not None:
            tconn.execute("UPDATE log_books SET aliases = ? WHERE id = ?", (_csv(aliases), book_id))
        if file_id is not None:
            tconn.execute("UPDATE log_books SET file_id = ? WHERE id = ?", (file_id, book_id))
        if folder_id is not None:
            tconn.execute("UPDATE log_books SET folder_id = ? WHERE id = ?", (folder_id, book_id))
        if title:
            tconn.execute("UPDATE log_books SET title = ? WHERE id = ?", (title, book_id))
        return dict(book(tconn, book_id))


# ------------------------------------------------------- write-through support
def unwritten(tconn) -> list[sqlite3.Row]:
    """Books whose text changed since it was last written to their file."""
    return tconn.execute("SELECT * FROM log_books WHERE revision != written_revision ORDER BY id").fetchall()


def mark_written(tconn, book_id: int, revision: int) -> None:
    with _WRITE, db.transaction(tconn):
        tconn.execute("UPDATE log_books SET written_revision = ? WHERE id = ?", (revision, book_id))


def touch(tconn, book_id: int) -> None:
    """Ask for a book's file to be written again (its live To do changed with a task)."""
    with _WRITE, db.transaction(tconn):
        _bump(tconn, [book_id])


# ------------------------------------------------------------ ticked tasks
TICKS = "ticks"                                              # log_cursors name: the last task_events id looked at


def _tick_side(tconn, list_row) -> int | None:
    """The side (library) a list's ticks are logged on: its folder's library, else the only side there is."""
    if list_row["folder_id"] is not None:
        for table in ("core.folders", "folders"):              # core is attached to tasks.db's connections
            try:
                found = tconn.execute(f"SELECT collection_id FROM {table} WHERE id = ?",
                                      (list_row["folder_id"],)).fetchone()
            except sqlite3.OperationalError:
                continue
            if found is not None:
                return found["collection_id"]
    sides = [r[0] for r in tconn.execute("SELECT library_id FROM log_sides WHERE daily_folder_id IS NOT NULL")]
    return sides[0] if len(sides) == 1 else None


def _closing_step(after: str | None) -> str:
    """The last Steps taken bullet of the item as ticked, without its *(stamp)*."""
    if not after:
        return ""
    from mnemerynne import tasklists as T
    try:
        steps = T.Item(lines=after.split("\n")).steps
    except Exception:                                          # an odd item: log the tick without a step
        return ""
    if not steps:
        return ""
    return re.sub(r"\s*\*\([^()]*\)\*\s*$", "", steps[-1]["text"]).strip()


def log_ticks(tconn, now: datetime | None = None, limit: int = 500) -> dict:
    """Ticked tasks into the work logs (Edith 2026-12-01): every task_events row with op 'tick' after the cursor
    (never 'legacy' history) becomes one entry in that day's daily log, under ☑️ Completed tasks, and in its app's
    work log, exactly once. A tick that was later undone, or a task reopened after it, gets its entry struck.
    Ticks on a side with no daily logs, or before its live_from day, are passed over. Returns the counts."""
    out = {"logged": 0, "skipped": 0, "struck": 0}
    row = tconn.execute("SELECT value FROM log_cursors WHERE name = ?", (TICKS,)).fetchone()
    cursor = row["value"] if row else 0
    high = tconn.execute("SELECT coalesce(max(id), 0) FROM task_events").fetchone()[0]   # read first: no tick slips by
    ticks = tconn.execute("SELECT * FROM task_events WHERE id > ? AND id <= ? AND op = 'tick' ORDER BY id LIMIT ?",
                          (cursor, high, limit)).fetchall()
    last = high if len(ticks) < limit else ticks[-1]["id"]
    for ev in ticks:
        if tconn.execute("SELECT 1 FROM log_task_ticks WHERE event_id = ?", (ev["id"],)).fetchone():
            continue                                           # logged already (a sweep that stopped half way)
        entry_id = None
        lst = tconn.execute("SELECT * FROM task_lists WHERE id = ?", (ev["list_id"],)).fetchone()
        library_id = _tick_side(tconn, lst) if lst is not None else None
        side_row = side(tconn, library_id) if library_id is not None else None
        day = today_in((side_row or {}).get("timezone") or DEFAULT_TZ,
                       datetime.strptime(ev["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc))
        usable = (side_row is not None and side_row["daily_folder_id"] is not None and not ev["undone_by"]
                  and (side_row["live_from"] is None or day >= side_row["live_from"]))
        if usable:
            item = tconn.execute("SELECT title FROM task_items WHERE list_id = ? AND ref = ?",
                                 (ev["list_id"], ev["item_ref"])).fetchone()
            title = item["title"] if item else (ev["summary"] or ev["item_ref"])
            step = _closing_step(ev["after"])
            text = f"Ticked in *{lst['title']}*" + (f": {step}" if step else ".")
            own_day = today(tconn, library_id, now)
            try:
                found = add_entry(tconn, title=f"✅ {ev['item_ref']} {title}", text=text, library_id=library_id,
                                  refs=[ev["item_ref"]], tested="n/a", who=ev["who"] or "someone",
                                  user_id=ev["user_id"], via="automation", day=day,
                                  day_reason=None if day == own_day else "ticked that day (logged by the sweep)",
                                  completed=True, at=ev["at"], now=now)
                entry_id = found["id"]
                out["logged"] += 1
            except StoreError:                                 # e.g. an ID the log can't take: pass it over
                out["skipped"] += 1
        else:
            out["skipped"] += 1
        with _WRITE, db.transaction(tconn):
            tconn.execute("INSERT OR IGNORE INTO log_task_ticks(event_id, entry_id, list_id, ref) VALUES (?, ?, ?, ?)",
                          (ev["id"], entry_id, ev["list_id"], ev["item_ref"]))
            tconn.execute("INSERT INTO log_cursors(name, value) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET"
                          " value = excluded.value", (TICKS, ev["id"]))
    if last > cursor and (not ticks or last > ticks[-1]["id"]):
        with _WRITE, db.transaction(tconn):                    # nothing after the last tick: move past it all
            tconn.execute("INSERT INTO log_cursors(name, value) VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET"
                          " value = max(value, excluded.value)", (TICKS, last))
    # Ticks taken back: undone, or the task reopened later (and not ticked again by that same tick).
    for t in tconn.execute("SELECT * FROM log_task_ticks WHERE closed IS NULL AND entry_id IS NOT NULL").fetchall():
        ev = tconn.execute("SELECT undone_by FROM task_events WHERE id = ?", (t["event_id"],)).fetchone()
        why = None
        if ev is None or ev["undone_by"]:
            why = ("undone", "the tick was undone")
        elif tconn.execute("SELECT 1 FROM task_events WHERE list_id = ? AND item_ref = ? AND op = 'reopen' AND id > ?"
                           " AND undone_by IS NULL", (t["list_id"], t["ref"], t["event_id"])).fetchone():
            why = ("reopened", "the task was reopened")
        if why is None:
            continue
        try:
            update_entry(tconn, t["entry_id"], who="Mnemerynne", via="automation", strike=why[1])
        except StoreError:
            pass                                               # the entry was removed by hand: nothing to strike
        with _WRITE, db.transaction(tconn):
            tconn.execute("UPDATE log_task_ticks SET closed = ? WHERE event_id = ?", (why[0], t["event_id"]))
        out["struck"] += 1
    return out


# ----------------------------------------------------------------- health
def health(tconn, library_ids: list[int] | None = None, *, now: datetime | None = None) -> list[dict]:
    """Keeping "same pass" honest (§3.4): it reports, it changes nothing."""
    now = now or datetime.now(timezone.utc)
    day_ago = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found: list[dict] = []
    scope = ""
    params: list = []
    if library_ids is not None:
        if not library_ids:
            return []
        scope = f" AND (e.library_id IN ({','.join('?' * len(library_ids))}) OR e.library_id IS NULL)"
        params = list(library_ids)
    for r in tconn.execute("SELECT e.id, e.title, e.at FROM log_entries e JOIN log_changes c ON c.entry_id = e.id"
                           " WHERE c.status = 'planned' AND e.at < ? AND e.struck = 0" + scope, [day_ago, *params]):
        found.append({"entry_id": r["id"], "kind": "planned", "title": r["title"],
                      "problem": f"still 🕓 planned since {r['at'][:16]}Z: flip it to done, not done or undone"})
    for r in tconn.execute("SELECT e.id, e.title, e.body FROM log_entries e WHERE e.kind = 'work' AND e.via != 'import'"
                           " AND e.at >= ? AND e.struck = 0" + scope, [week_ago, *params]):
        words = f"{r['title']} {r['body']}".lower()
        deployed = "deployed" in words or re.search(r"\bdeploy\b", words)
        commit = tconn.execute("SELECT 1 FROM log_links WHERE entry_id = ? AND kind = 'commit'", (r["id"],)).fetchone()
        if deployed and commit:
            found.append({"entry_id": r["id"], "kind": "no-change-log", "title": r["title"],
                          "problem": "looks like a deploy, but isn't in a change log: log_change it"})
    for r in tconn.execute("SELECT e.id, e.title FROM log_entries e WHERE e.via != 'import' AND e.tested IS NULL"
                           " AND e.at >= ? AND e.struck = 0" + scope, [week_ago, *params]):
        found.append({"entry_id": r["id"], "kind": "tested-unset", "title": r["title"],
                      "problem": "doesn't say whether it was tested"})
    for r in tconn.execute("SELECT e.id, e.title FROM log_entries e WHERE e.via != 'import' AND e.at >= ?"
                           " AND e.struck = 0 AND e.id IN (SELECT p.entry_id FROM log_placements p JOIN log_books b"
                           " ON b.id = p.book_id WHERE b.kind = 'app') AND e.id NOT IN (SELECT entry_id FROM log_refs)"
                           + scope, [week_ago, *params]):
        found.append({"entry_id": r["id"], "kind": "no-ref", "title": r["title"],
                      "problem": "is in an app log without a task ID"})
    return found
