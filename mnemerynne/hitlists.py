"""Hit lists: a person's plan for one day, in tasks.db (docs/plans/tasklists.md §3.8, MN-25).

Edith's hit lists are a title, an intro, then groups ("## ↪ Carried over from 2026-11-30", "## 🗓️ Not today, but
don't forget", "## 💻 New computers (W-58)"), each with free text and/or a table of rows | # | What | Time | How |.
A row's What names the tasklist items it is about in bold ("**Caller ID list back to Rob** (W-14, #527)").

Here a hit list is rows in hit_lists / hit_list_groups / hit_list_rows. import_text reads one of today's files in,
render draws it back (the same layout; the rows' text as typed), and carry_over does what step 7 of the Nightly
WorkLog Cleanup did: at the end of the day every row that isn't done is copied into tomorrow's list under
"↪ Carried over from <day>" and marked "↪ → moved to <tomorrow>" here. A row is done when it is ticked on the
hit list, or struck through, or every item it names is done in its task list.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta

from mnemerynne import db, tasklists as T, tasklists_store as S

_REF = re.compile(r"(?<![A-Za-z0-9-])([A-Z][A-Z0-9]*-\d+[a-z]?)(?![\d])")
_TABLE_HEAD = re.compile(r"^\|\s*#\s*\|\s*What\s*\|\s*Time\s*\|\s*How\s*\|\s*$", re.I)
_TABLE_RULE = re.compile(r"^\|(\s*:?-+:?\s*\|)+\s*$")
_MOVED = re.compile(r"[ \t]*→ moved to (\d{4}-\d{2}-\d{2})[ \t]*$")
CARRIED = "↪ Carried over from {day}"


class HitListError(ValueError):
    status = 400


def refs_in(text: str) -> list[str]:
    """The task IDs a row names, in order, once each ("(T-66 / W-04 / SU-02 / **WZ-07**)" → four)."""
    seen = []
    for ref in _REF.findall(text or ""):
        if ref not in seen and not re.fullmatch(r"(?:CVE|EX|HP)-\d+", ref):
            seen.append(ref)
    return seen


def _cells(line: str) -> list[str]:
    """A table row's cells; a How with | in it keeps them (everything past the 4th cell joins the last)."""
    parts = [p.strip() for p in line.strip().strip("|").split("|")]
    if len(parts) > 4:
        parts = parts[:3] + [" | ".join(parts[3:])]
    return (parts + ["", "", "", ""])[:4]


# ------------------------------------------------------------------- read in
def parse(text: str) -> dict:
    """{title, intro, groups: [{heading, before, after, has_table, rows: [{mark, what, time, how}]}]}"""
    lines = text.replace("\r\n", "\n").rstrip("\n").split("\n")
    title, start = "", 0
    if lines and lines[0].startswith("# "):
        title, start = lines[0][2:].strip(), 1
    doc = T.parse("\n".join(lines[start:]) + "\n")
    intro = "\n".join(doc.sections[0].pre).strip("\n")
    groups = []
    for section in doc.sections[1:]:
        heading = re.sub(r"^#{2,6}[ \t]+", "", section.heading or "").strip()
        body = list(section.pre)
        for item in section.items:                    # a hit list has no task items, but keep any text whole
            body.extend(item.lines + item.tail)
        before, after, rows, has_table, i = [], [], [], False, 0
        while i < len(body):
            if not has_table and _TABLE_HEAD.match(body[i]) and i + 1 < len(body) and _TABLE_RULE.match(body[i + 1]):
                has_table, i = True, i + 2
                while i < len(body) and body[i].startswith("|"):
                    mark, what, time_, how = _cells(body[i])
                    rows.append({"mark": mark, "what": what, "time": time_, "how": how})
                    i += 1
                continue
            (after if has_table else before).append(body[i])
            i += 1
        groups.append({"heading": heading, "before": "\n".join(before).strip("\n"),
                       "after": "\n".join(after).strip("\n"), "has_table": has_table, "rows": rows})
    return {"title": title, "intro": intro, "groups": groups}


def _row_done(row: dict) -> bool:
    what = row["what"]
    return row["mark"].startswith("✅") or (what.startswith("~~") and "~~" in what[2:])


def import_text(tconn: sqlite3.Connection, text: str, *, owner_id: int, day: str, file_id: int | None = None) -> int:
    """Read a hit list file into the database (refused when the person already has one for that day)."""
    parsed = parse(text)
    with S._WRITE, db.transaction(tconn):
        if tconn.execute("SELECT 1 FROM hit_lists WHERE owner_id = ? AND day = ?", (owner_id, day)).fetchone():
            raise HitListError(f"There's already a hit list for {day}.")
        hit_id = tconn.execute("INSERT INTO hit_lists(owner_id, day, title, intro, file_id) VALUES (?, ?, ?, ?, ?)",
                               (owner_id, day, parsed["title"] or _title(day), parsed["intro"], file_id)).lastrowid
        for g_pos, group in enumerate(parsed["groups"]):
            group_id = tconn.execute(
                "INSERT INTO hit_list_groups(hit_list_id, position, heading, before, after, has_table)"
                " VALUES (?, ?, ?, ?, ?, ?)", (hit_id, g_pos, group["heading"], group["before"], group["after"],
                                               int(group["has_table"]))).lastrowid
            for r_pos, row in enumerate(group["rows"]):
                moved = _MOVED.search(row["what"])
                what = _MOVED.sub("", row["what"]) if moved else row["what"]
                tconn.execute(
                    "INSERT INTO hit_list_rows(group_id, position, mark, what, time, how, refs, done, moved_to)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (group_id, r_pos, row["mark"], what, row["time"], row["how"], ",".join(refs_in(row["what"])),
                     int(_row_done(row)), moved.group(1) if moved else None))
        return hit_id


def _title(day: str) -> str:
    d = date.fromisoformat(day)
    return f"Hit list: {d.strftime('%A')} {day}"


# ------------------------------------------------------------------ reading
def get(tconn, owner_id: int, day: str) -> sqlite3.Row | None:
    return tconn.execute("SELECT * FROM hit_lists WHERE owner_id = ? AND day = ?", (owner_id, day)).fetchone()


def ensure(tconn, owner_id: int, day: str, intro: str = "") -> int:
    """The person's hit list for a day, made (empty) when there isn't one."""
    found = get(tconn, owner_id, day)
    if found is not None:
        return found["id"]
    with S._WRITE, db.transaction(tconn):
        found = get(tconn, owner_id, day)
        if found is not None:
            return found["id"]
        return tconn.execute("INSERT INTO hit_lists(owner_id, day, title, intro) VALUES (?, ?, ?, ?)",
                             (owner_id, day, _title(day), intro)).lastrowid


def item_states(tconn, refs: list[str]) -> dict[str, sqlite3.Row]:
    """ref → its task item (colour, done, criticality, waiting, title), for the refs that exist."""
    if not refs:
        return {}
    marks = ",".join("?" * len(refs))
    return {r["ref"]: r for r in tconn.execute(
        f"SELECT ref, title, colour, done, criticality, waiting, list_id FROM task_items WHERE ref IN ({marks})", refs)}


def row_is_done(row, states: dict) -> bool:
    if row["done"]:
        return True
    refs = [r for r in (row["refs"] or "").split(",") if r]
    return bool(refs) and all(ref in states and states[ref]["done"] for ref in refs)


def view(tconn, hit_id: int) -> dict:
    """The hit list as the page draws it: groups, rows with their items' live state, and the counts."""
    head = tconn.execute("SELECT * FROM hit_lists WHERE id = ?", (hit_id,)).fetchone()
    if head is None:
        raise HitListError("There's no such hit list.")
    groups, all_refs = [], set()
    rows_by_group = {}
    for g in tconn.execute("SELECT * FROM hit_list_groups WHERE hit_list_id = ? ORDER BY position", (hit_id,)):
        rows = tconn.execute("SELECT * FROM hit_list_rows WHERE group_id = ? ORDER BY position", (g["id"],)).fetchall()
        rows_by_group[g["id"]] = rows
        for r in rows:
            all_refs.update(x for x in (r["refs"] or "").split(",") if x)
    states = item_states(tconn, sorted(all_refs))
    open_rows = done_rows = red = 0
    for g in tconn.execute("SELECT * FROM hit_list_groups WHERE hit_list_id = ? ORDER BY position", (hit_id,)):
        out_rows = []
        for r in rows_by_group[g["id"]]:
            refs = [x for x in (r["refs"] or "").split(",") if x]
            done = row_is_done(r, states)
            items = [{"ref": ref, "colour": states[ref]["colour"], "done": bool(states[ref]["done"]),
                      "criticality": states[ref]["criticality"], "waiting": states[ref]["waiting"],
                      "list_id": states[ref]["list_id"]} for ref in refs if ref in states]
            hot = any(i["colour"] == "🟥" or i["criticality"] == "critical" for i in items if not i["done"])
            if r["moved_to"] is None:
                if done:
                    done_rows += 1
                else:
                    open_rows += 1
                    red += int(hot)
            out_rows.append({"id": r["id"], "mark": r["mark"], "what": r["what"], "time": r["time"], "how": r["how"],
                             "refs": refs, "items": items, "done": done, "moved_to": r["moved_to"],
                             "carried_count": r["carried_count"], "hot": hot})
        groups.append({"id": g["id"], "heading": g["heading"], "before": g["before"], "after": g["after"],
                       "has_table": bool(g["has_table"]), "rows": out_rows})
    return {"id": head["id"], "day": head["day"], "title": head["title"], "intro": head["intro"],
            "file_id": head["file_id"], "groups": groups,
            "counts": {"open": open_rows, "done": done_rows, "red": red}}


def open_count(tconn, owner_id: int, day: str) -> int:
    """Today's open rows, for the menu badge."""
    head = get(tconn, owner_id, day)
    return view(tconn, head["id"])["counts"]["open"] if head is not None else 0


# ----------------------------------------------------------------- changes
def add_row(tconn, owner_id: int, day: str, what: str, *, time: str = "", how: str = "", group: str = "") -> int:
    """A row at the end of a group (made when missing; "" = a group with no heading), numbered after its last."""
    what = " ".join((what or "").split())
    if not what:
        raise HitListError("A row needs some text.")
    hit_id = ensure(tconn, owner_id, day)
    with S._WRITE, db.transaction(tconn):
        g = tconn.execute("SELECT * FROM hit_list_groups WHERE hit_list_id = ? AND heading = ? ORDER BY position LIMIT 1",
                          (hit_id, group)).fetchone()
        if g is None:
            pos = tconn.execute("SELECT coalesce(max(position), -1) + 1 FROM hit_list_groups WHERE hit_list_id = ?",
                                (hit_id,)).fetchone()[0]
            group_id = tconn.execute("INSERT INTO hit_list_groups(hit_list_id, position, heading, has_table)"
                                     " VALUES (?, ?, ?, 1)", (hit_id, pos, group)).lastrowid
        else:
            group_id = g["id"]
            tconn.execute("UPDATE hit_list_groups SET has_table = 1 WHERE id = ?", (group_id,))
        last = tconn.execute("SELECT coalesce(max(position), -1), count(*) FROM hit_list_rows WHERE group_id = ?",
                             (group_id,)).fetchone()
        return tconn.execute("INSERT INTO hit_list_rows(group_id, position, mark, what, time, how, refs)"
                             " VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (group_id, last[0] + 1, str(last[1] + 1), what, " ".join(time.split()),
                              " ".join(how.split()), ",".join(refs_in(what)))).lastrowid


def _own_row(tconn, owner_id: int, row_id: int) -> sqlite3.Row:
    row = tconn.execute("SELECT r.*, h.owner_id, h.day FROM hit_list_rows r JOIN hit_list_groups g ON g.id = r.group_id"
                        " JOIN hit_lists h ON h.id = g.hit_list_id WHERE r.id = ?", (row_id,)).fetchone()
    if row is None or row["owner_id"] != owner_id:
        raise HitListError("There's no such row on your hit lists.")
    return row


def update_row(tconn, owner_id: int, row_id: int, *, done: bool | None = None, time: str | None = None,
               how: str | None = None, what: str | None = None, position: int | None = None) -> None:
    with S._WRITE, db.transaction(tconn):
        row = _own_row(tconn, owner_id, row_id)
        sets, params = [], []
        if done is not None:
            sets.append("done = ?"), params.append(int(done))
        if time is not None:
            sets.append("time = ?"), params.append(" ".join(time.split()))
        if how is not None:
            sets.append("how = ?"), params.append(" ".join(how.split()))
        if what is not None:
            what = " ".join(what.split())
            if not what:
                raise HitListError("A row needs some text.")
            sets.extend(["what = ?", "refs = ?"]), params.extend([what, ",".join(refs_in(what))])
        if position is not None:
            others = [r["id"] for r in tconn.execute("SELECT id FROM hit_list_rows WHERE group_id = ? AND id != ?"
                                                    " ORDER BY position", (row["group_id"], row_id))]
            others.insert(max(0, min(position, len(others))), row_id)
            for pos, rid in enumerate(others):
                tconn.execute("UPDATE hit_list_rows SET position = ? WHERE id = ?", (pos, rid))
        if sets:
            sets.append("updated_at = ?"), params.append(S.now_utc())
            tconn.execute(f"UPDATE hit_list_rows SET {', '.join(sets)} WHERE id = ?", (*params, row_id))


def carry_over(tconn, owner_id: int, day: str) -> list[int]:
    """End of the day: every row of `day` that isn't done (and wasn't moved already) is copied into the next day's
    list under "↪ Carried over from <day>" (top of it), and marked moved here. Rows naming items tomorrow's list
    already has are not copied twice. Returns the new rows' ids."""
    head = get(tconn, owner_id, day)
    if head is None:
        return []
    tomorrow = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    state = view(tconn, head["id"])
    moving = [(g, r) for g in state["groups"] for r in g["rows"] if not r["done"] and r["moved_to"] is None]
    if not moving:
        return []
    next_id = ensure(tconn, owner_id, tomorrow)
    made = []
    with S._WRITE, db.transaction(tconn):
        present = set()
        for r in tconn.execute("SELECT r.refs, r.what FROM hit_list_rows r JOIN hit_list_groups g ON g.id = r.group_id"
                               " WHERE g.hit_list_id = ?", (next_id,)):
            present.update(x for x in (r["refs"] or "").split(",") if x)
        heading = CARRIED.format(day=day)
        g = tconn.execute("SELECT id FROM hit_list_groups WHERE hit_list_id = ? AND heading = ?",
                          (next_id, heading)).fetchone()
        if g is None:
            tconn.execute("UPDATE hit_list_groups SET position = position + 1 WHERE hit_list_id = ?", (next_id,))
            group_id = tconn.execute("INSERT INTO hit_list_groups(hit_list_id, position, heading, has_table)"
                                     " VALUES (?, 0, ?, 1)", (next_id, heading)).lastrowid
        else:
            group_id = g["id"]
        n = tconn.execute("SELECT count(*) FROM hit_list_rows WHERE group_id = ?", (group_id,)).fetchone()[0]
        for _, r in moving:
            if r["refs"] and all(ref in present for ref in r["refs"]):
                tconn.execute("UPDATE hit_list_rows SET moved_to = ?, mark = '↪', updated_at = ? WHERE id = ?",
                              (tomorrow, S.now_utc(), r["id"]))   # tomorrow already has it: not copied twice
                continue
            n += 1
            made.append(tconn.execute(
                "INSERT INTO hit_list_rows(group_id, position, mark, what, time, how, refs, carried_count)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (group_id, n - 1, str(n), r["what"], r["time"], r["how"], ",".join(r["refs"]),
                 r["carried_count"] + 1)).lastrowid)
            tconn.execute("UPDATE hit_list_rows SET moved_to = ?, mark = '↪', updated_at = ? WHERE id = ?",
                          (tomorrow, S.now_utc(), r["id"]))
    return made


# ------------------------------------------------------------- the night
END_OF_DAY = (22, 30)                         # Edith's Nightly WorkLog Cleanup ran at 22:30 PT
TIMEZONE = "America/Los_Angeles"


def sweep(tconn, now=None) -> dict[int, int]:
    """Carry over every hit list whose day has ended (22:30 on its day, Pacific, or any earlier day) and hasn't
    been carried yet; each list once (carried_at). The worker calls this every minute. Returns {hit list id: rows
    carried}."""
    local = S.local_now(TIMEZONE, now)
    today = local.date().isoformat()
    past_end = (local.hour, local.minute) >= END_OF_DAY
    done = {}
    for head in tconn.execute("SELECT id, owner_id, day FROM hit_lists WHERE carried_at IS NULL AND day <= ?"
                              " ORDER BY day", (today,)).fetchall():
        if head["day"] == today and not past_end:
            continue
        done[head["id"]] = len(carry_over(tconn, head["owner_id"], head["day"]))
        with S._WRITE, db.transaction(tconn):
            tconn.execute("UPDATE hit_lists SET carried_at = ? WHERE id = ?", (S.now_utc(), head["id"]))
    return done


# ------------------------------------------------------------------ write out
def render(tconn, hit_id: int) -> str:
    """The hit list as Markdown, in the files' layout (moved rows keep "↪ → moved to <day>")."""
    state = view(tconn, hit_id)
    out = [f"# {state['title']}", ""]
    if state["intro"]:
        out += [state["intro"], ""]
    for g in state["groups"]:
        if g["heading"]:
            out += [f"## {g['heading']}", ""]
        if g["before"]:
            out += [g["before"], ""]
        if g["has_table"]:
            out += ["| # | What | Time | How |", "|---|---|---|---|"]
            for r in g["rows"]:
                what = r["what"] + (f" → moved to {r['moved_to']}" if r["moved_to"] else "")
                mark = r["mark"] or ("✅" if r["done"] else "")
                out.append(f"| {mark} | {what} | {r['time']} | {r['how']} |")
            out.append("")
        if g["after"]:
            out += [g["after"], ""]
    return "\n".join(out).rstrip("\n") + "\n"
