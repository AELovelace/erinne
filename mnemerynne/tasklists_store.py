"""tasks.db: the task lists themselves (docs/plans/tasklists.md, MN-25).

The database is the truth. A list is rows (task_lists, task_sections, task_items); its .mtl.md text is drawn from
them (export) and read into them (import_text). Each item keeps its own Markdown as typed, so export(import_text(x))
gives back x byte for byte (tests/test_tasklists_store.py checks it on real lists).

**One writer, small changes.** Every change is an operation on one item ("tick W-58", "add a step to T-67"),
applied by `change()` under this process's write lock and one BEGIN IMMEDIATE transaction, to the item's *newest*
Markdown. Two agents changing different items, or both adding steps, never collide; nobody sends a whole list back.
Only an edit that *replaces* text (a title, a field) can be stale: it may carry the item's revision, and a newer
one answers Stale with the current item instead of overwriting it. The tasklists service runs as one process, so
the lock is the queue.

Every change is a task_events row with the item's Markdown before and after: the CHANGELOG view, "🟥 since", and
undo() come from there. Times come from this box's clock (UTC, with a Z), never from the caller.

Claims (§3.6, option C, Edith 2026-12-01): a claim is for work, not for single writes. A step or a tick on an item
someone *else* has claimed still goes through (it's recorded who did it); a recolour, a move, a retitle or a tick
needs `override` with a reason, else Claimed.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from mnemerynne import db, tasklists as T

FEATURE = "tasks"
CLAIM_MINUTES = 120
_WRITE = threading.Lock()                      # this process's queue: one change at a time
_NEXT_FREE = re.compile(r"Next free:?\**:?[ \t]*\**[ \t]*(?P<prefix>[A-Z][A-Z0-9]*)-(?P<number>\d+)")


class StoreError(ValueError):
    """Refused; the message is safe to show. status: what the web layer answers with."""
    status = 400


class NotFound(StoreError):
    status = 404


class Stale(StoreError):
    """The item changed since the caller read it; `item` is how it is now."""
    status = 409

    def __init__(self, message: str, item: dict | None = None) -> None:
        super().__init__(message)
        self.item = item


class Claimed(StoreError):
    """Someone else holds the item's claim and this change needs `override`."""
    status = 409


# ------------------------------------------------------------------- helpers
def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp_time() -> str:
    """The time a step is stamped with: 2026-12-01 17:05Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%MZ")


def local_now(tz: str, now: datetime | None = None) -> datetime:
    """The wall-clock time in a zone (naive), for "the end of the day" and the day's date."""
    now = now or datetime.now(timezone.utc)
    try:
        return now.astimezone(ZoneInfo(tz)).replace(tzinfo=None)
    except (ZoneInfoNotFoundError, ValueError):
        pass                                                    # Windows without the tzdata package
    if tz in ("America/Los_Angeles", "US/Pacific"):
        return (now + _pacific_offset(now)).replace(tzinfo=None)
    return now.replace(tzinfo=None)                             # any other zone we can't read: UTC


def today_in(tz: str, now: datetime | None = None) -> str:
    """The list's own day (Edith's lists: America/Los_Angeles), for done and added stamps."""
    return local_now(tz, now).date().isoformat()


def _pacific_offset(now: datetime) -> timedelta:
    """US Pacific without a zone database: -7 h from the second Sunday of March 10:00Z to the first Sunday of
    November 09:00Z (2 a.m. local), else -8 h."""
    year = now.year

    def sunday(month: int, nth: int) -> datetime:
        first = datetime(year, month, 1, tzinfo=timezone.utc)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (nth - 1))
    starts = sunday(3, 2) + timedelta(hours=10)
    ends = sunday(11, 1) + timedelta(hours=9)
    return timedelta(hours=-7) if starts <= now < ends else timedelta(hours=-8)


def _lines(text: str, count: int) -> list[str]:
    """Stored text back to lines: count says how many ("" with count 1 is one empty line)."""
    return text.split("\n") if count else []


def _join(lines: list[str]) -> tuple[str, int]:
    return "\n".join(lines), len(lines)


def connection(core_path) -> sqlite3.Connection:
    """A new connection to tasks.db (core attached read-only). The caller closes it."""
    return db.connect_feature(core_path, FEATURE)


# ----------------------------------------------------------------- import
def import_text(tconn: sqlite3.Connection, text: str, *, title: str, kind: str = "list", file_id: int | None = None,
                folder_id: int | None = None, user_id: int | None = None, who: str = "import",
                parent_list_id: int | None = None) -> int:
    """Read a list's text into new rows. Returns the list's id. Refuses a list with the same ID twice."""
    doc = T.parse(text)
    refs = Counter(item.ref for item in doc.items)
    twice = sorted(ref for ref, n in refs.items() if n > 1)
    if twice:
        raise StoreError(f"These IDs are used twice in the list: {', '.join(twice)}. Renumber one of each first.")
    settings = doc.settings
    prefixes = Counter(item.prefix for item in doc.items)
    prefix = settings.get("prefix") or (prefixes.most_common(1)[0][0] if prefixes else "")
    highest = max((item.number for item in doc.items if item.prefix == prefix), default=0)
    next_number = highest + 1
    header_text = "\n".join(doc.sections[0].pre)
    m = _NEXT_FREE.search(header_text)
    if m and m.group("prefix") == prefix:
        next_number = max(next_number, int(m.group("number")))
    if settings.get("next", "").isdigit():
        next_number = max(next_number, int(settings["next"]))
    widths = Counter(len(item._head.group("number")) for item in doc.items if item.prefix == prefix)
    width = widths.most_common(1)[0][0] if widths else 2
    plain = sum(1 for item in doc.items if (block := item.steps_block()) and not block[3])
    bulleted = sum(1 for item in doc.items if (block := item.steps_block()) and block[3])
    with _WRITE, db.transaction(tconn):
        list_id = tconn.execute(
            "INSERT INTO task_lists(title, kind, prefix, next_number, number_width, timezone, parent_list_id, file_id,"
            " folder_id, created_by, front, newline_at_end, crlf, steps_style)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (title, kind, prefix, next_number, width, settings.get("timezone") or "America/Los_Angeles",
             parent_list_id, file_id, folder_id, user_id, doc.front, int(doc.newline_at_end), int(doc.crlf),
             "plain" if plain > bulleted else "bullet")).lastrowid
        for position, section in enumerate(doc.sections):
            pre, pre_n = _join(section.pre)
            section_id = tconn.execute(
                "INSERT INTO task_sections(list_id, position, heading, pre, pre_lines, colour) VALUES (?, ?, ?, ?, ?, ?)",
                (list_id, position, section.heading, pre, pre_n, section.colour)).lastrowid
            for item_position, item in enumerate(section.items):
                _insert_item(tconn, list_id, section_id, item_position, item, section.colour)
        tconn.execute("INSERT INTO task_events(list_id, who, user_id, via, op, summary) VALUES (?, ?, ?, 'import', 'import', ?)",
                      (list_id, who, user_id, f"read in: {len(doc.items)} items, {len(doc.sections) - 1} sections"))
    return list_id


def _derived(item: T.Item, section_colour: str | None) -> dict:
    """The columns read from an item's Markdown."""
    if item.box in T.OPEN_BOXES:
        colour = item.box
    elif item.done:
        colour = item.was or (section_colour if section_colour in T.OPEN_BOXES else "⬜")
    else:
        colour = section_colour if section_colour in T.OPEN_BOXES else "⬜"
    fields = item.fields
    stamp = item.done_stamp
    added = item.added
    criticality = (fields.get("criticality") or "").lower() or None
    if criticality not in T.CRITICALITY:
        criticality = None
    return {"ref": item.ref, "prefix": item.prefix, "number": item.number, "title": item.title, "box": item.box,
            "colour": colour, "done": int(item.done), "done_on": stamp["date"] if stamp else None,
            "done_by": stamp["who"] if stamp else None, "added_on": added["date"] if added else None,
            "parent_ref": item.parent, "owner": fields.get("owner"), "waiting": item.waiting,
            "criticality": criticality, "due": fields.get("due"), "ticket": fields.get("ticket"),
            "board": fields.get("board"), "steps": len(item.steps)}


def _insert_item(tconn, list_id: int, section_id: int, position: int, item: T.Item, section_colour) -> int:
    d = _derived(item, section_colour)
    markdown, _ = _join(item.lines)
    tail, tail_n = _join(item.tail)
    return tconn.execute(
        "INSERT INTO task_items(list_id, section_id, position, ref, prefix, number, markdown, tail, tail_lines, title, box,"
        " colour, done, done_on, done_by, added_on, parent_ref, owner, waiting, criticality, due, ticket, board, steps,"
        " red_since) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (list_id, section_id, position, d["ref"], d["prefix"], d["number"], markdown, tail, tail_n, d["title"],
         d["box"], d["colour"], d["done"], d["done_on"], d["done_by"], d["added_on"], d["parent_ref"], d["owner"],
         d["waiting"], d["criticality"], d["due"], d["ticket"], d["board"], d["steps"],
         now_utc() if d["colour"] == "🟥" and not d["done"] else None)).lastrowid


# ----------------------------------------------------------------- export
def get_list(tconn, list_id: int) -> sqlite3.Row:
    row = tconn.execute("SELECT * FROM task_lists WHERE id = ?", (list_id,)).fetchone()
    if row is None:
        raise NotFound("There's no such list.")
    return row


def load(tconn, list_id: int) -> T.TaskList:
    """The list as a tasklists.TaskList, built from its rows."""
    row = get_list(tconn, list_id)
    sections = []
    for s in tconn.execute("SELECT * FROM task_sections WHERE list_id = ? ORDER BY position", (list_id,)):
        section = T.Section(heading=s["heading"], pre=_lines(s["pre"], s["pre_lines"]))
        for i in tconn.execute("SELECT markdown, tail, tail_lines FROM task_items WHERE section_id = ? ORDER BY position",
                               (s["id"],)):
            section.items.append(T.Item(lines=i["markdown"].split("\n"), tail=_lines(i["tail"], i["tail_lines"])))
        sections.append(section)
    return T.TaskList(front=row["front"], sections=sections, newline_at_end=bool(row["newline_at_end"]),
                      crlf=bool(row["crlf"]))


def export(tconn, list_id: int) -> str:
    """The list's .mtl.md text, as it is now."""
    return T.render(load(tconn, list_id))


# ---------------------------------------------------------------- reading
def item_row(tconn, list_id: int, ref: str) -> sqlite3.Row:
    row = tconn.execute("SELECT * FROM task_items WHERE list_id = ? AND ref = ?", (list_id, ref)).fetchone()
    if row is None:
        raise NotFound(f"There's no {ref} in this list.")
    return row


def find_item(tconn, ref: str, list_ids: list[int] | None = None) -> sqlite3.Row:
    """An item by its ID across lists (W-58 lives in exactly one list; a list's COMPLETE view is the same list)."""
    rows = tconn.execute("SELECT * FROM task_items WHERE ref = ?", (ref,)).fetchall()
    if list_ids is not None:
        rows = [r for r in rows if r["list_id"] in list_ids]
    if not rows:
        raise NotFound(f"There's no {ref} in any list you can see.")
    if len(rows) > 1:
        raise StoreError(f"{ref} is in more than one list ({', '.join(str(r['list_id']) for r in rows)}); say which.")
    return rows[0]


def item_dict(row: sqlite3.Row, *, with_markdown: bool = True) -> dict:
    found = {k: row[k] for k in row.keys() if with_markdown or k not in ("markdown", "tail")}
    found["done"] = bool(found["done"])
    return found


def open_items(tconn, list_ids: list[int], *, colours: tuple[str, ...] = (), criticality: tuple[str, ...] = (),
               owner: str | None = None, waiting: bool | None = None, text: str | None = None,
               include_done: bool = False, limit: int = 1000, no_ticket: bool = False) -> list[sqlite3.Row]:
    """Items across lists, for the roll-up and list_tasks: open ones by default, today first."""
    if not list_ids:
        return []
    where = [f"i.list_id IN ({','.join('?' * len(list_ids))})"]
    params: list = list(list_ids)
    if not include_done:
        where.append("i.done = 0")
    if colours:
        where.append(f"i.colour IN ({','.join('?' * len(colours))})")
        params.extend(colours)
    if criticality:
        where.append(f"i.criticality IN ({','.join('?' * len(criticality))})")
        params.extend(criticality)
    if owner:
        where.append("lower(i.owner) = lower(?)")
        params.append(owner)
    if waiting is not None:
        where.append("i.waiting IS NOT NULL" if waiting else "i.waiting IS NULL")
    if no_ticket:
        where.append("(i.ticket IS NULL OR i.ticket = '')")
    if text:
        where.append("(i.title LIKE ? OR i.ref LIKE ? OR i.markdown LIKE ?)")
        params.extend([f"%{text}%"] * 3)
    order = "CASE i.colour WHEN '🟥' THEN 0 WHEN '🟧' THEN 1 WHEN '🟨' THEN 2 WHEN '⬜' THEN 3 ELSE 4 END"
    params.append(limit)
    return tconn.execute(
        f"SELECT i.*, l.title AS list_title, l.prefix AS list_prefix, c.agent AS claimed_by, c.expires_at AS claim_ends"
        f" FROM task_items i JOIN task_lists l ON l.id = i.list_id"
        f" LEFT JOIN task_claims c ON c.item_id = i.id AND c.expires_at > ?"
        f" JOIN task_sections s ON s.id = i.section_id"
        f" WHERE {' AND '.join(where)} ORDER BY {order}, l.id, s.position, i.position LIMIT ?",
        [now_utc(), *params]).fetchall()


def events(tconn, list_id: int, item_ref: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
    if item_ref:
        return tconn.execute("SELECT * FROM task_events WHERE list_id = ? AND item_ref = ? ORDER BY at DESC, id DESC"
                             " LIMIT ?", (list_id, item_ref, limit)).fetchall()      # newest first, old history in its place
    return tconn.execute("SELECT * FROM task_events WHERE list_id = ? ORDER BY at DESC, id DESC LIMIT ?",
                         (list_id, limit)).fetchall()


# ---------------------------------------------------------------- changes
def claim_holder(tconn, item_id: int) -> sqlite3.Row | None:
    return tconn.execute("SELECT * FROM task_claims WHERE item_id = ? AND expires_at > ?",
                         (item_id, now_utc())).fetchone()


def _section_colour(tconn, section_id: int) -> str | None:
    return tconn.execute("SELECT colour FROM task_sections WHERE id = ?", (section_id,)).fetchone()["colour"]


def change(tconn, list_id: int, ref: str, op: str, apply, *, who: str, summary: str, user_id: int | None = None,
           via: str = "page", agent: str | None = None, revision: int | None = None, guarded: bool = False,
           override: str | None = None) -> dict:
    """Apply `apply(item, row)` to one item's newest Markdown and save it, with its event. Returns the item.
    `revision`: the item's revision the caller saw (an edit that replaces text): a newer one raises Stale.
    `guarded`: a change that needs `override` when someone else (not `agent`) holds the item's claim."""
    with _WRITE, db.transaction(tconn):
        row = item_row(tconn, list_id, ref)
        if revision is not None and revision != row["revision"]:
            raise Stale(f"{ref} changed since you read it (revision {row['revision']}, you had {revision}).",
                        item_dict(row))
        holder = claim_holder(tconn, row["id"])
        if guarded and holder is not None and holder["agent"] != (agent or "") and not (override or "").strip():
            raise Claimed(f"{ref} is claimed by {holder['agent']} until {holder['expires_at']}. Pass override with "
                          f"a reason to change it anyway.")
        item = T.Item(lines=row["markdown"].split("\n"), tail=_lines(row["tail"], row["tail_lines"]))
        try:
            apply(item, row)
        except T.FormatError as exc:
            raise StoreError(str(exc)) from None
        if item.ref != ref:
            raise StoreError("A change can't renumber an item.")
        _save_item(tconn, row, item, _section_colour(tconn, row["section_id"]))
        if override and holder is not None and holder["agent"] != (agent or ""):
            summary += f" (claim held by {holder['agent']}; override: {override.strip()})"
        _event(tconn, list_id, ref, who, user_id, via, op, summary, row["markdown"], "\n".join(item.lines))
        if op == "recolour" or op == "reopen":
            _move_to_colour_section(tconn, list_id, ref)          # open again: back under its colour's heading
        elif op == "tick":
            move_to_done(tconn, list_id, ref)                       # finished: to the top of ✅ Done
        return item_dict(item_row(tconn, list_id, ref))


def _save_item(tconn, row, item: T.Item, section_colour) -> None:
    d = _derived(item, section_colour)
    red_since = row["red_since"]
    if d["colour"] == "🟥" and not d["done"]:
        red_since = red_since or now_utc()
    else:
        red_since = None
    tail, tail_n = _join(item.tail)
    tconn.execute(
        "UPDATE task_items SET markdown = ?, tail = ?, tail_lines = ?, title = ?, box = ?, colour = ?, done = ?,"
        " done_on = ?, done_by = ?, added_on = ?, parent_ref = ?, owner = ?, waiting = ?, criticality = ?, due = ?,"
        " ticket = ?, board = ?, steps = ?, red_since = ?, revision = revision + 1, updated_at = ? WHERE id = ?",
        ("\n".join(item.lines), tail, tail_n, d["title"], d["box"], d["colour"], d["done"], d["done_on"],
         d["done_by"], d["added_on"], d["parent_ref"], d["owner"], d["waiting"], d["criticality"], d["due"],
         d["ticket"], d["board"], d["steps"], red_since, now_utc(), row["id"]))


def _event(tconn, list_id, ref, who, user_id, via, op, summary, before, after) -> int:
    tconn.execute("UPDATE task_lists SET revision = revision + 1, updated_at = ? WHERE id = ?", (now_utc(), list_id))
    return tconn.execute(
        "INSERT INTO task_events(list_id, item_ref, at, who, user_id, via, op, summary, before, after)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (list_id, ref, now_utc(), who, user_id, via, op, summary, before, after)).lastrowid


def _move_to_colour_section(tconn, list_id: int, ref: str) -> None:
    """An open item goes to the end of the first section whose heading means its colour (when the list has one)."""
    row = item_row(tconn, list_id, ref)
    if row["done"]:
        return
    target = tconn.execute("SELECT id FROM task_sections WHERE list_id = ? AND colour = ? ORDER BY position LIMIT 1",
                           (list_id, row["colour"])).fetchone()
    here = _section_colour(tconn, row["section_id"])
    if target is None and here == "✅":                    # reopened, and the list has no heading for its colour:
        target = tconn.execute(                          # out of Done, into the first open-colour section
            f"SELECT id FROM task_sections WHERE list_id = ? AND colour IN ({','.join('?' * len(T.OPEN_BOXES))})"
            " ORDER BY position LIMIT 1", (list_id, *T.OPEN_BOXES)).fetchone()
    if target is None or target["id"] == row["section_id"]:
        return
    _hand_on_tail(tconn, row)
    last = tconn.execute("SELECT coalesce(max(position), -1) FROM task_items WHERE section_id = ?",
                         (target["id"],)).fetchone()[0]
    tconn.execute("UPDATE task_items SET section_id = ?, position = ? WHERE id = ?", (target["id"], last + 1, row["id"]))


def done_section(tconn, list_id: int, *, create: bool = True) -> sqlite3.Row | None:
    """The list's ✅ Done section: the first ✅ heading at level 2 (else any ✅ heading). With `create`, a list
    without one gets "## ✅ Done" at its end."""
    rows = tconn.execute("SELECT * FROM task_sections WHERE list_id = ? AND colour = '✅' ORDER BY position",
                         (list_id,)).fetchall()
    for row in rows:
        if (row["heading"] or "").startswith("## "):
            return row
    if rows:
        return rows[0]
    if not create:
        return None
    last = tconn.execute("SELECT coalesce(max(position), 0) FROM task_sections WHERE list_id = ?",
                         (list_id,)).fetchone()[0]
    section_id = tconn.execute("INSERT INTO task_sections(list_id, position, heading, pre, pre_lines, colour)"
                               " VALUES (?, ?, '## ✅ Done', '', 1, '✅')", (list_id, last + 1)).lastrowid
    return tconn.execute("SELECT * FROM task_sections WHERE id = ?", (section_id,)).fetchone()


def _hand_on_tail(tconn, row: sqlite3.Row) -> None:
    """An item leaving its section leaves behind any text after it that isn't blank (a "---" before the next
    heading): the item now last there takes it, or the section's own text when none is left."""
    if not (row["tail"] or "").strip():
        return
    before = tconn.execute("SELECT * FROM task_items WHERE section_id = ? AND id != ? ORDER BY position DESC LIMIT 1",
                           (row["section_id"], row["id"])).fetchone()
    if before is not None and before["position"] < row["position"]:
        if not (before["tail"] or "").strip():
            tconn.execute("UPDATE task_items SET tail = ?, tail_lines = ? WHERE id = ?",
                          (row["tail"], row["tail_lines"], before["id"]))
    elif before is None:
        section = tconn.execute("SELECT * FROM task_sections WHERE id = ?", (row["section_id"],)).fetchone()
        lines = _lines(section["pre"], section["pre_lines"]) + _lines(row["tail"], row["tail_lines"])
        pre, n = _join(lines)
        tconn.execute("UPDATE task_sections SET pre = ?, pre_lines = ? WHERE id = ?", (pre, n, section["id"]))
    tconn.execute("UPDATE task_items SET tail = '', tail_lines = 0 WHERE id = ?", (row["id"],))


def move_to_done(tconn, list_id: int, ref: str, *, top: bool = True) -> None:
    """A finished item goes to ✅ Done (the top, newest first; `top=False` for the end)."""
    row = item_row(tconn, list_id, ref)
    if not row["done"]:
        return
    target = done_section(tconn, list_id)
    if target["id"] == row["section_id"]:
        return
    _hand_on_tail(tconn, row)
    if top:
        tconn.execute("UPDATE task_items SET position = position + 1 WHERE section_id = ?", (target["id"],))
        position = 0
    else:
        position = tconn.execute("SELECT coalesce(max(position), -1) + 1 FROM task_items WHERE section_id = ?",
                                 (target["id"],)).fetchone()[0]
    tconn.execute("UPDATE task_items SET section_id = ?, position = ? WHERE id = ?", (target["id"], position, row["id"]))


# -- the operations (each one change)
def tick(tconn, list_id: int, ref: str, *, who: str, closing_step: str | None = None, **kw) -> dict:
    tz = get_list(tconn, list_id)["timezone"]

    def apply(item, row):
        if closing_step:
            T.add_step(item, closing_step, stamp=f"{stamp_time()}, {who}", bullet_header=_bulleted(tconn, list_id))
        T.tick(item, who=who, day=today_in(tz), colour=row["colour"])
    return change(tconn, list_id, ref, "tick", apply, who=who, summary=f"{ref} ticked ✅", guarded=True, **kw)


def reopen(tconn, list_id: int, ref: str, *, who: str, **kw) -> dict:
    def apply(item, row):
        T.reopen(item, section_colour=_section_colour(tconn, row["section_id"]))
    return change(tconn, list_id, ref, "reopen", apply, who=who, summary=f"{ref} reopened", guarded=True, **kw)


def recolour(tconn, list_id: int, ref: str, colour: str, *, who: str, **kw) -> dict:
    def apply(item, row):
        T.recolour(item, colour)
    return change(tconn, list_id, ref, "recolour", apply, who=who, summary=f"{ref} → {colour}", guarded=True, **kw)


def add_step(tconn, list_id: int, ref: str, text: str, *, who: str, for_whom: str | None = None, **kw) -> dict:
    name = f"{who}, for {for_whom}" if for_whom else who

    def apply(item, row):
        T.add_step(item, text, stamp=f"{stamp_time()}, {name}", bullet_header=_bulleted(tconn, list_id))
    short = " ".join(text.split())
    return change(tconn, list_id, ref, "step", apply, who=name,
                  summary=f"{ref} step: {short[:140]}{'…' if len(short) > 140 else ''}", **kw)


def edit_step(tconn, list_id: int, ref: str, number: int, *, text: str | None = None, strike: str | None = None,
              who: str, for_whom: str | None = None, **kw) -> dict:
    """Correct or strike one Steps taken line (the history keeps the old text; the person can undo it)."""
    name = f"{who}, for {for_whom}" if for_whom else who

    def apply(item, row):
        T.edit_step(item, int(number), stamp=f"{stamp_time()}, {name}", text=text, strike=strike)
    what = f"struck: {' '.join((strike or '').split())[:120]}" if strike is not None else "corrected"
    return change(tconn, list_id, ref, "step", apply, who=name, summary=f"{ref} step {number} {what}", **kw)


def set_field(tconn, list_id: int, ref: str, key: str, value: str | None, *, who: str, **kw) -> dict:
    if key == "criticality" and value and value.lower() not in T.CRITICALITY:
        raise StoreError(f"Criticality is one of: {', '.join(T.CRITICALITY)}.")

    def apply(item, row):
        T.set_field(item, key, value.lower() if key == "criticality" and value else value)
    summary = f"{ref} {key}: {value}" if value else f"{ref} {key} cleared"
    return change(tconn, list_id, ref, "field", apply, who=who, summary=summary, **kw)


def set_title(tconn, list_id: int, ref: str, title: str, *, who: str, **kw) -> dict:
    def apply(item, row):
        T.set_title(item, title)
    return change(tconn, list_id, ref, "title", apply, who=who, summary=f"{ref} retitled: {title}", guarded=True, **kw)


def _bulleted(tconn, list_id: int) -> bool:
    return get_list(tconn, list_id)["steps_style"] != "plain"


def add_item(tconn, list_id: int, *, colour: str, title: str, description: str = "", fields: dict | None = None,
             who: str, user_id: int | None = None, via: str = "page") -> dict:
    """A new item with the list's next free number, taken in the same transaction (two writers never get the same
    number). It goes at the end of its colour's section, or the last open section."""
    with _WRITE, db.transaction(tconn):
        lst = get_list(tconn, list_id)
        if not lst["prefix"]:
            raise StoreError("This list has no ID prefix, so it can't number new items.")
        number = lst["next_number"]
        while tconn.execute("SELECT 1 FROM task_items WHERE list_id = ? AND prefix = ? AND number = ?",
                            (list_id, lst["prefix"], number)).fetchone():
            number += 1                                   # never reuse a number someone typed by hand
        ref = f"{lst['prefix']}-{number:0{lst['number_width']}d}"
        try:
            item = T.new_item(ref, colour, title, description=description, added=today_in(lst["timezone"]),
                              fields=fields)
        except T.FormatError as exc:
            raise StoreError(str(exc)) from None
        section = tconn.execute("SELECT * FROM task_sections WHERE list_id = ? AND colour = ? ORDER BY position LIMIT 1",
                                (list_id, colour)).fetchone() or tconn.execute(
            "SELECT * FROM task_sections WHERE list_id = ? AND colour IN ('🟥','🟧','🟨','⬜','🔚')"
            " ORDER BY position DESC LIMIT 1", (list_id,)).fetchone() or tconn.execute(
            "SELECT * FROM task_sections WHERE list_id = ? ORDER BY position DESC LIMIT 1", (list_id,)).fetchone()
        last = tconn.execute("SELECT coalesce(max(position), -1) FROM task_items WHERE section_id = ?",
                             (section["id"],)).fetchone()[0]
        _insert_item(tconn, list_id, section["id"], last + 1, item, section["colour"])
        tconn.execute("UPDATE task_lists SET next_number = ? WHERE id = ?", (number + 1, list_id))
        _event(tconn, list_id, ref, who, user_id, via, "add", f"added {ref} {colour}: {title}", None,
               "\n".join(item.lines))
        return item_dict(item_row(tconn, list_id, ref))


def undo(tconn, event_id: int, *, who: str, user_id: int | None = None) -> dict:
    """Put one item back to how it was before one change (a change after it to the same item is refused: undo that
    first). A new item that is undone is removed."""
    with _WRITE, db.transaction(tconn):
        ev = tconn.execute("SELECT * FROM task_events WHERE id = ?", (event_id,)).fetchone()
        if ev is not None and ev["op"] == "rename":       # a list-level change, not an item's
            raise StoreError("A list's rename can't be undone; rename it back instead.")
        if ev is None or ev["item_ref"] is None:
            raise NotFound("There's no such change to undo.")
        if ev["undone_by"] is not None:
            raise StoreError("That change was already undone.")
        if ev["op"] in ("legacy", "import", "tidy"):
            raise StoreError("That's history brought in from the old files; there's nothing to undo.")
        later = tconn.execute("SELECT id FROM task_events WHERE list_id = ? AND item_ref = ? AND id > ? AND undone_by IS NULL"
                              " AND op NOT IN ('undo', 'legacy')", (ev["list_id"], ev["item_ref"], event_id)).fetchone()
        if later is not None:
            raise StoreError("The item changed again after that; undo the later change first.")
        if ev["op"] == "remove":                          # removed as text: it comes back, at the end of its colour's section
            item = T.Item(lines=ev["before"].split("\n"))
            colour = item.box if item.box in T.OPEN_BOXES else (item.was or "⬜")
            section = tconn.execute("SELECT * FROM task_sections WHERE list_id = ? AND colour = ? ORDER BY position LIMIT 1",
                                    (ev["list_id"], colour)).fetchone() or tconn.execute(
                "SELECT * FROM task_sections WHERE list_id = ? ORDER BY position DESC LIMIT 1", (ev["list_id"],)).fetchone()
            last = tconn.execute("SELECT coalesce(max(position), -1) FROM task_items WHERE section_id = ?",
                                 (section["id"],)).fetchone()[0]
            _insert_item(tconn, ev["list_id"], section["id"], last + 1, item, section["colour"])
            undo_id = _event(tconn, ev["list_id"], ev["item_ref"], who, user_id, "undo", "undo",
                             f"undid: {ev['summary']}", None, ev["before"])
            tconn.execute("UPDATE task_events SET undone_by = ? WHERE id = ?", (undo_id, event_id))
            return item_dict(item_row(tconn, ev["list_id"], ev["item_ref"]))
        row = item_row(tconn, ev["list_id"], ev["item_ref"])
        if ev["before"] is None:                          # it was new: it goes
            tconn.execute("DELETE FROM task_items WHERE id = ?", (row["id"],))
            undo_id = _event(tconn, ev["list_id"], ev["item_ref"], who, user_id, "undo", "undo",
                             f"undid: {ev['summary']}", row["markdown"], None)
            result = {"ref": ev["item_ref"], "removed": True}
        else:
            item = T.Item(lines=ev["before"].split("\n"), tail=_lines(row["tail"], row["tail_lines"]))
            _save_item(tconn, row, item, _section_colour(tconn, row["section_id"]))
            undo_id = _event(tconn, ev["list_id"], ev["item_ref"], who, user_id, "undo", "undo",
                             f"undid: {ev['summary']}", row["markdown"], ev["before"])
            if ev["op"] in ("recolour", "tick", "reopen"):
                if item.done:
                    move_to_done(tconn, ev["list_id"], ev["item_ref"])     # an undone reopen: back to ✅ Done
                else:
                    _move_to_colour_section(tconn, ev["list_id"], ev["item_ref"])   # an undone tick: back to its colour
            result = item_dict(item_row(tconn, ev["list_id"], ev["item_ref"]))
        tconn.execute("UPDATE task_events SET undone_by = ? WHERE id = ?", (undo_id, event_id))
        return result


# ----------------------------------------------------------------- claims
def claim(tconn, list_id: int, ref: str, *, agent: str, user_id: int | None = None, plan: str = "",
          release: bool = False, minutes: int = CLAIM_MINUTES) -> dict:
    """Claim (or release) an item for an agent label. Someone else's live claim refuses with Claimed."""
    with _WRITE, db.transaction(tconn):
        row = item_row(tconn, list_id, ref)
        holder = claim_holder(tconn, row["id"])
        if release:
            if holder is None or holder["agent"] != agent:
                raise StoreError(f"You don't hold {ref}'s claim.")
            tconn.execute("DELETE FROM task_claims WHERE item_id = ?", (row["id"],))
            return {"ref": ref, "claimed_by": None}
        if holder is not None and holder["agent"] != agent:
            raise Claimed(f"{ref} is claimed by {holder['agent']} until {holder['expires_at']}.")
        ends = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        tconn.execute("INSERT INTO task_claims(item_id, agent, user_id, claimed_at, expires_at, plan)"
                      " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(item_id) DO UPDATE SET agent = excluded.agent,"
                      " user_id = excluded.user_id, claimed_at = excluded.claimed_at, expires_at = excluded.expires_at,"
                      " plan = excluded.plan", (row["id"], agent, user_id, now_utc(), ends, plan.strip()[:500]))
        return {"ref": ref, "claimed_by": agent, "until": ends}


# ------------------------------------------------------------ Source saves
def apply_source(tconn, list_id: int, base: str, text: str, *, who: str, user_id: int | None = None,
                 via: str = "page") -> dict:
    """Save a whole list's text from the editor's Source mode, merged item by item against the text the editor
    loaded (`base`) and the list as it is now:
    - an item you changed that nobody else did: saved; one you didn't change: left as it is now;
    - an item both you and someone else changed: theirs is kept, and it's listed in `conflicts`;
    - an item you added: added (its ID must be free); one you removed that nobody changed: removed (undoable);
    - items someone else added meanwhile: kept, at the end of their colour's section;
    - the header and headings: yours, unless someone else changed them too (then a `conflicts` entry "list").
    Text that can't be read as a list (an ID used twice) is refused whole: nothing is half-saved."""
    def items_of(doc):
        return {item.ref: "\n".join(item.lines + ([""] if False else [])) for item in doc.items}

    try:
        mine_doc, base_doc = T.parse(text), T.parse(base)
    except T.FormatError as exc:
        raise StoreError(str(exc)) from None
    refs = Counter(item.ref for item in mine_doc.items)
    twice = sorted(r for r, n in refs.items() if n > 1)
    if twice:
        raise StoreError(f"These IDs are used twice: {', '.join(twice)}. Nothing was saved.")

    def skeleton(doc):
        return (doc.front, [(s.heading, s.pre) for s in doc.sections],
                [(i.ref, i.tail) for i in doc.items])

    with _WRITE, db.transaction(tconn):
        lst = get_list(tconn, list_id)
        cur_doc = load(tconn, list_id)
        base_items = {i.ref: i.lines for i in base_doc.items}
        cur_rows = {r["ref"]: r for r in tconn.execute("SELECT * FROM task_items WHERE list_id = ?", (list_id,))}
        cur_items = {ref: r["markdown"].split("\n") for ref, r in cur_rows.items()}
        mine_items = {i.ref: i for i in mine_doc.items}
        conflicts, changed, added, removed = [], [], [], []
        skeleton_ok = skeleton(cur_doc)[:2] == skeleton(base_doc)[:2] or skeleton(mine_doc)[:2] == skeleton(base_doc)[:2]
        if not skeleton_ok:
            conflicts.append({"ref": "list", "why": "the header or headings changed meanwhile; yours weren't saved"})
            structure = cur_doc
        else:
            structure = mine_doc if skeleton(mine_doc)[:2] != skeleton(base_doc)[:2] else cur_doc
        # the final text of each item, by ref
        final: dict[str, list[str]] = {}
        for ref, item in mine_items.items():
            mine, was, now = item.lines, base_items.get(ref), cur_items.get(ref)
            if was is None:                                  # new in my text
                if now is not None and now != mine:
                    conflicts.append({"ref": ref, "why": f"{ref} was added by someone else meanwhile; yours wasn't"})
                    final[ref] = now
                    continue
                final[ref] = mine
                if now is None:
                    added.append(ref)
            elif now is None:                                # someone removed it meanwhile
                if mine != was:
                    conflicts.append({"ref": ref, "why": f"{ref} was removed meanwhile; your change wasn't saved"})
            elif mine == was or mine == now:
                final[ref] = now
            elif now == was:
                final[ref] = mine
                changed.append(ref)
            else:
                conflicts.append({"ref": ref, "why": f"{ref} was changed by someone else too; theirs is kept",
                                  "theirs": "\n".join(now)})
                final[ref] = now
        for ref, now in cur_items.items():                   # in the list now but not in my text
            if ref in mine_items:
                continue
            if ref in base_items and now == base_items[ref]:
                removed.append(ref)                          # I removed it, nobody touched it
            elif ref in base_items:
                conflicts.append({"ref": ref, "why": f"{ref} was changed meanwhile, so it wasn't removed"})
                final[ref] = now
            else:
                final[ref] = now                             # added by someone else meanwhile: keep it
        # Lay the list out in `structure`'s sections. The order and spacing come from my text (its sections matched
        # to the structure's by heading, else by colour, else the last); items it doesn't have keep theirs.
        tails = {i.ref: i.tail for i in cur_doc.items}
        tails.update({i.ref: i.tail for i in mine_doc.items})
        colours = [s.colour for s in structure.sections]
        headings = {s.heading: n for n, s in enumerate(structure.sections)}
        laid: list[tuple[int, str]] = []
        placed = set()
        for section in mine_doc.sections:
            s_pos = headings.get(section.heading)
            if s_pos is None:
                s_pos = colours.index(section.colour) if section.colour in colours else len(structure.sections) - 1
            for item in section.items:
                if item.ref in final:
                    laid.append((s_pos, item.ref))
                    placed.add(item.ref)
        for s_pos, section in enumerate(cur_doc.sections):     # the rest: where they are now
            for item in section.items:
                if item.ref in final and item.ref not in placed:
                    target = headings.get(section.heading)
                    laid.append((target if target is not None else s_pos, item.ref))
                    placed.add(item.ref)
        for ref in final:
            if ref not in placed:
                colour = cur_rows[ref]["colour"] if ref in cur_rows else "⬜"
                s_pos = colours.index(colour) if colour in colours else len(structure.sections) - 1
                laid.append((s_pos, ref))
        # Write: sections first (the header row stays position 0), then items.
        tconn.execute("UPDATE task_lists SET front = ? WHERE id = ?", (structure.front, list_id))
        old_sections = [r["id"] for r in tconn.execute("SELECT id FROM task_sections WHERE list_id = ? ORDER BY position",
                                                       (list_id,))]
        tconn.execute("UPDATE task_sections SET position = -1 - position WHERE list_id = ?", (list_id,))
        section_ids = []
        for s_pos, section in enumerate(structure.sections):
            pre, pre_n = _join(section.pre)
            if s_pos < len(old_sections):
                sid = old_sections[s_pos]
                tconn.execute("UPDATE task_sections SET position = ?, heading = ?, pre = ?, pre_lines = ?, colour = ?"
                              " WHERE id = ?", (s_pos, section.heading, pre, pre_n, section.colour, sid))
            else:
                sid = tconn.execute("INSERT INTO task_sections(list_id, position, heading, pre, pre_lines, colour)"
                                    " VALUES (?, ?, ?, ?, ?, ?)", (list_id, s_pos, section.heading, pre, pre_n,
                                                                    section.colour)).lastrowid
            section_ids.append(sid)
        positions: dict[int, int] = {}
        for s_pos, ref in laid:
            sid = section_ids[s_pos]
            pos = positions.get(sid, 0)
            positions[sid] = pos + 1
            item = T.Item(lines=final[ref], tail=tails.get(ref, []))
            colour = structure.sections[s_pos].colour
            if ref in cur_rows:
                row = cur_rows[ref]
                tconn.execute("UPDATE task_items SET section_id = ?, position = ? WHERE id = ?", (sid, pos, row["id"]))
                if final[ref] != cur_items[ref] or item.tail != _lines(row["tail"], row["tail_lines"]):
                    _save_item(tconn, row, item, colour)
                    _event(tconn, list_id, ref, who, user_id, via, "edit", f"{ref} edited as text", row["markdown"],
                           "\n".join(final[ref]))
                elif colour != _section_colour(tconn, row["section_id"]) and row["box"] == T.PLAIN_OPEN:
                    _save_item(tconn, item_row(tconn, list_id, ref), item, colour)
            else:
                _insert_item(tconn, list_id, sid, pos, item, colour)
                _event(tconn, list_id, ref, who, user_id, via, "add", f"added {ref} as text", None, "\n".join(final[ref]))
        for ref in removed:
            row = cur_rows[ref]
            tconn.execute("DELETE FROM task_items WHERE id = ?", (row["id"],))
            _event(tconn, list_id, ref, who, user_id, via, "remove", f"{ref} removed as text", row["markdown"], None)
        for sid in old_sections[len(structure.sections):]:
            tconn.execute("DELETE FROM task_sections WHERE id = ?", (sid,))
        if added and lst["prefix"]:
            highest = max([r["number"] for r in tconn.execute("SELECT number FROM task_items WHERE list_id = ? AND prefix = ?",
                                                             (list_id, lst["prefix"]))] or [0])
            tconn.execute("UPDATE task_lists SET next_number = max(next_number, ?) WHERE id = ?", (highest + 1, list_id))
        return {"changed": changed, "added": added, "removed": removed, "conflicts": conflicts,
                "revision": get_list(tconn, list_id)["revision"]}


def move_item(tconn, list_id: int, ref: str, section_id: int, position: int, *, who: str,
              user_id: int | None = None, via: str = "page", agent: str | None = None,
              override: str | None = None) -> dict:
    """Drag and drop: put an item at `position` in a section of its list. Into a section of another colour, an open
    item takes that colour (a recolour, with its event)."""
    with _WRITE, db.transaction(tconn):
        row = item_row(tconn, list_id, ref)
        target = tconn.execute("SELECT * FROM task_sections WHERE id = ? AND list_id = ?", (section_id, list_id)).fetchone()
        if target is None:
            raise NotFound("There's no such section in this list.")
        holder = claim_holder(tconn, row["id"])
        if holder is not None and holder["agent"] != (agent or "") and not (override or "").strip() \
                and target["colour"] != row["colour"] and target["colour"] in T.OPEN_BOXES:
            raise Claimed(f"{ref} is claimed by {holder['agent']}. Pass override with a reason to recolour it.")
        others = [r["id"] for r in tconn.execute("SELECT id FROM task_items WHERE section_id = ? AND id != ? ORDER BY position",
                                                (section_id, row["id"]))]
        others.insert(max(0, min(position, len(others))), row["id"])
        for pos, item_id in enumerate(others):
            tconn.execute("UPDATE task_items SET section_id = ?, position = ? WHERE id = ?", (section_id, pos, item_id))
        summary = f"{ref} moved"
        if not row["done"] and target["colour"] in T.OPEN_BOXES and target["colour"] != row["colour"] \
                and row["box"] != T.PLAIN_OPEN:
            item = T.Item(lines=row["markdown"].split("\n"), tail=_lines(row["tail"], row["tail_lines"]))
            T.recolour(item, target["colour"])
            _save_item(tconn, item_row(tconn, list_id, ref), item, target["colour"])
            summary = f"{ref} → {target['colour']} (moved)"
        elif row["box"] == T.PLAIN_OPEN:
            _save_item(tconn, item_row(tconn, list_id, ref),
                       T.Item(lines=row["markdown"].split("\n"), tail=_lines(row["tail"], row["tail_lines"])),
                       target["colour"])
        after = item_row(tconn, list_id, ref)
        _event(tconn, list_id, ref, who, user_id, via, "move", summary, row["markdown"], after["markdown"])
        return item_dict(after)


_H1 = re.compile(r"^#[ \t]+\S")                  # a "# Title" line (one #: the list's own heading)
MAX_LIST_TITLE = 120


def clean_list_title(title: str) -> str:
    """A list title as it is stored: one line, spaces squeezed, no slashes (it may become a file name)."""
    title = " ".join((title or "").split())
    if not title:
        raise StoreError("Give the list a title.")
    if any(ch in title for ch in "/\\"):
        raise StoreError("A list's title can't have / or \\ in it.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in title):   # control characters (they'd break the heading line)
        raise StoreError("A list's title can't have control characters in it.")
    if len(title) > MAX_LIST_TITLE:
        raise StoreError(f"A list's title is at most {MAX_LIST_TITLE} characters.")
    return title


def rename_list(tconn, list_id: int, title: str, *, who: str, user_id: int | None = None, via: str = "page") -> dict:
    """Rename a list: its stored title and the "# " heading in its header (the first section's text), so export()
    shows the new name too. A heading that holds the old title keeps what's around it (the old title is swapped
    for the new one); any other heading becomes the new title. One list-level event ("renamed: old → new"); the list's revision goes up. Returns
    {"id", "title", "old_title", "revision", "heading_changed"}. Undo refuses it: rename it back instead."""
    title = clean_list_title(title)
    with _WRITE, db.transaction(tconn):
        lst = get_list(tconn, list_id)
        old = lst["title"]
        header = tconn.execute("SELECT id, pre, pre_lines FROM task_sections WHERE list_id = ? AND position = 0",
                               (list_id,)).fetchone()
        heading_changed = False
        if header is not None and header["pre_lines"]:
            lines = _lines(header["pre"], header["pre_lines"])
            for n, line in enumerate(lines):
                if _H1.match(line):                            # the first "# " line is the list's heading
                    end = "\r" if line.endswith("\r") else ""  # keep a CRLF list's line ends as they are
                    text = line[1:].rstrip("\r").strip()
                    if old and old in text:                    # "# 000 - WORK TASKLIST (master)": keep what's around it
                        new_line = f"# {text.replace(old, title, 1)}{end}"
                    else:
                        new_line = f"# {title}{end}"
                    if new_line != line:
                        lines[n] = new_line
                        pre, pre_n = _join(lines)
                        tconn.execute("UPDATE task_sections SET pre = ?, pre_lines = ? WHERE id = ?",
                                      (pre, pre_n, header["id"]))
                        heading_changed = True
                    break
        if title == old and not heading_changed:
            return {"id": list_id, "title": title, "old_title": old, "revision": lst["revision"],
                    "heading_changed": False}
        tconn.execute("UPDATE task_lists SET title = ? WHERE id = ?", (title, list_id))
        _event(tconn, list_id, None, who, user_id, via, "rename", f"renamed: {old} → {title}", old, title)
        revision = get_list(tconn, list_id)["revision"]
        return {"id": list_id, "title": title, "old_title": old, "revision": revision,
                "heading_changed": heading_changed}


ATERA_MODES = ("off", "propose", "auto")


def set_atera(tconn, list_id: int, mode: str, *, who: str, user_id: int | None = None, via: str = "page") -> dict:
    """Switch a list's Atera sync (docs/plans/tasklists.md §3.9): off, propose (changes wait for a person's OK) or
    auto (applied straight away). Only new items get tickets made. One list-level event; returns the list."""
    mode = (mode or "").strip().lower()
    if mode not in ATERA_MODES:
        raise StoreError(f"Atera sync is one of: {', '.join(ATERA_MODES)}.")
    with _WRITE, db.transaction(tconn):
        lst = get_list(tconn, list_id)
        old = lst["atera"] or "off"
        if mode != old:
            tconn.execute("UPDATE task_lists SET atera = ? WHERE id = ?", (mode, list_id))
            _event(tconn, list_id, None, who, user_id, via, "field", f"Atera sync: {old} → {mode}", old, mode)
        return {"id": list_id, "atera": mode, "old_atera": old}


def new_list_text(title: str, prefix: str, timezone_name: str = "America/Los_Angeles") -> str:
    """A new list's first text: Edith's layout (front matter, title, legend, the colour sections)."""
    return (f"---\nkind: tasklist\ncheckboxes: emoji\nprefix: {prefix}\nnext: 1\ntimezone: {timezone_name}\n---\n\n"
            f"# {title}\n\n**Legend:** 🟥 today · 🟧 this week · 🟨 this month · ⬜ when there's time · ✅ done\n\n---\n\n"
            "## 🔴 Today / next\n\n## 🟠 This week\n\n## 🟡 This month\n\n## 🟢 When there's time\n")


def health(tconn, list_id: int) -> list[dict]:
    """What needs a look in a list: items 🟥 for more than a day, parents that don't exist, claims that ran out on
    open items, and a next free number below one in use."""
    found = []
    lst = get_list(tconn, list_id)
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for row in tconn.execute("SELECT ref, title, red_since FROM task_items WHERE list_id = ? AND done = 0 AND colour = '🟥'"
                             " AND red_since IS NOT NULL AND red_since < ?", (list_id, day_ago)):
        found.append({"ref": row["ref"], "kind": "stuck_today", "text": f"{row['ref']} has been 🟥 since {row['red_since'][:10]}"})
    refs = {r[0] for r in tconn.execute("SELECT ref FROM task_items")}
    for row in tconn.execute("SELECT ref, parent_ref FROM task_items WHERE list_id = ? AND parent_ref IS NOT NULL", (list_id,)):
        if row["parent_ref"] not in refs:
            found.append({"ref": row["ref"], "kind": "missing_parent",
                          "text": f"{row['ref']}'s parent {row['parent_ref']} isn't in any list here"})
    for row in tconn.execute("SELECT i.ref, c.agent, c.expires_at FROM task_claims c JOIN task_items i ON i.id = c.item_id"
                             " WHERE i.list_id = ? AND i.done = 0 AND c.expires_at <= ?", (list_id, now_utc())):
        found.append({"ref": row["ref"], "kind": "claim_ran_out",
                      "text": f"{row['agent']}'s claim on {row['ref']} ran out at {row['expires_at']}; check its board"})
    if lst["atera"] != "off":                               # for the manual ticket audit (Edith, 2026-12-01)
        for row in tconn.execute("SELECT ref FROM task_items WHERE list_id = ? AND done = 0 AND (ticket IS NULL OR ticket = '')",
                                 (list_id,)):
            found.append({"ref": row["ref"], "kind": "no_ticket",
                          "text": f"{row['ref']} has no Atera ticket yet (the sync only makes them for new items)"})
    if lst["prefix"]:
        top = tconn.execute("SELECT max(number) FROM task_items WHERE list_id = ? AND prefix = ?",
                            (list_id, lst["prefix"])).fetchone()[0] or 0
        if lst["next_number"] <= top:
            found.append({"ref": None, "kind": "next_free", "text": f"next free is {lst['next_number']} but {top} is used"})
    return found
