"""The one-shot tidy of the task lists' holdovers from their Markdown days (Edith, 2026-12-01; MN-25).

When the lists moved into tasks.db they kept what the old way of working needed by hand:
- ✅ Done sections that point at a separate COMPLETE file, or hold a "_(nothing yet)_" placeholder;
- old "### Done before this list existed" sub-headings;
- "## Change log" sections, one hand-written line per change;
- header lines nobody keeps by hand any more ("Next free", "Last updated", "move ✅ items at the end of the day");
- ticked items still sitting under their colour's heading;
- the separate COMPLETE and CHANGELOG files (W 7357 / 7358, T 7276 / 7275).

`tidy` puts each list right: done items into ✅ Done (newest first), the Change log lines and the CHANGELOG file
into the list's history (task_events, op 'legacy', at the time each line names), the COMPLETE file's items into
✅ Done (skipping any ID the list already has), and the stubs out. `retire` then registers the old COMPLETE /
CHANGELOG files as part of their list (kind 'complete' / 'changelog'), so they're read-only from then on: the
drive marks them so and edit_text refuses them, like every live list.

Run it with `mnemerynne tasklists-tidy` (cli.py); `--dry-run` works on a copy of tasks.db and changes nothing.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from mnemerynne import db, tasklists as T, tasklists_store as S

# ---------------------------------------------------------------- the header
_HEADER_DROP_LINES = [
    re.compile(r"^\*\*Last updated:\*\*"),                                       # the hand-kept "Last updated"
    re.compile(r"^\*\*Next free:\*\*\s*[A-Z][A-Z0-9]*-\d+\s*$"),                 # VW's "**Next free:** VW-12"
    re.compile(r"^- Every change gets a line in the \*\*Change log\*\*"),        # the old how-to bullets
    re.compile(r"^- Finished items move to \*\*✅ Done\*\*"),
]
_HEADER_CUTS = [                                                                  # sentences taken out of a line
    re.compile(r" ?\*\*Next free:\*\* ?[A-Z][A-Z0-9]*-\d+\.?"),                  # PH's "**Next free:** PH-28."
    re.compile(r" ?\*\*Next free: [A-Z][A-Z0-9]*-\d+\.?\*\*"),                   # "**Next free: MN-26.**"
    re.compile(r" ?\*\*Open items only\.\*\*"),
    re.compile(r"Every change to this list gets a line in its \*\*Change log\*\*(?: at the bottom)?\. ?"),
    re.compile(r" ?Every change also gets a line in the CHANGELOG\."),
    re.compile(r" ?Finished items move to COMPLETE at the end of the day\."),
    re.compile(r" ?Every change gets a line in the Change log at the bottom\."),
    re.compile(r" ?Move ✅ items to Done at the end of the day\."),
    re.compile(r",? and a line in the Change log below"),
    re.compile(r"every change gets a line in the Change log below; "),
    re.compile(r" ?The audit moves finished items to .*?\(file \*\*7275\*\*\)\."),
]
_THREE_FILES = re.compile(r"\*\*The three files:\*\*\n\n(?:\|[^\n]*\n)+\n?")    # W's table of its three files
_HOW_TO = "**How to update:**"
_NOW = ("Ticked items move to **✅ Done** by themselves, and every change is kept in the item's history "
        "(Tasklists page, or `get_task`).")

# ------------------------------------------------------------ Done / Change log
_PLACEHOLDER = re.compile(r"^\s*(?:_\((?:nothing|none)[^)]*\)_|\*\((?:nothing|none)[^)]*\)\*|---)\s*$", re.I)
_DONE_STUB = re.compile(r"(?:\(COMPLETE\)|move the whole item there|move here at the end of the day)", re.I)
_LOG_HEADING = re.compile(r"change ?log", re.I)
_LOG_LINE = re.compile(
    r"^- (?P<date>\d{4}-\d{2}-\d{2})(?:[ T]~?(?P<time>\d{1,2}:\d{2})(?::\d{2})?\s*(?:Z|UTC)?)?"
    r"(?:\s*\((?P<who>[^)]*)\))?\s*:?\s*(?P<text>.*)$")


@dataclass
class ListReport:
    prefix: str
    moved_to_done: int = 0
    from_complete: int = 0
    skipped_from_complete: list[str] = field(default_factory=list)
    history_lines: int = 0
    sections_removed: list[str] = field(default_factory=list)
    header_lines_changed: int = 0
    notes: list[str] = field(default_factory=list)

    def line(self) -> str:
        bits = [f"{self.moved_to_done} done item(s) into ✅ Done"]
        if self.from_complete or self.skipped_from_complete:
            bits.append(f"{self.from_complete} from COMPLETE"
                        + (f" (skipped, already here: {', '.join(self.skipped_from_complete)})"
                           if self.skipped_from_complete else ""))
        bits.append(f"{self.history_lines} history line(s)")
        if self.sections_removed:
            bits.append("removed " + "; ".join(self.sections_removed))
        bits.append(f"{self.header_lines_changed} header line(s) changed")
        return f"{self.prefix}: " + ", ".join(bits) + ("".join(f"\n    ! {n}" for n in self.notes))


def tidy_header(text: str) -> str:
    """The header's text with the hand-kept lines and old how-to sentences out, and one line on how it works now."""
    text = _THREE_FILES.sub("", text)                                     # W's table of COMPLETE / CHANGELOG
    out = []
    lines = text.split("\n")
    for n, line in enumerate(lines):
        if any(rx.search(line) for rx in _HEADER_DROP_LINES):
            continue                                                      # a whole line nobody keeps by hand
        for rx in _HEADER_CUTS:
            line = rx.sub("", line)                                       # an old sentence out of a kept line
        if line.startswith(_HOW_TO) and _NOW not in text:
            if line.strip() == _HOW_TO:
                out.append(line)
                out.append("- " + _NOW)                                   # a bullet list follows: one more bullet
                continue
            line = line.rstrip() + " " + _NOW                             # one paragraph: one more sentence
        out.append(line)
    return "\n".join(out)                                                 # the header, tidied


def _when(m: re.Match) -> str:
    """A Change log line's time as task_events.at ("2026-11-26 21:52Z" → 2026-11-26T21:52:00Z; no time → 00:00)."""
    time = m.group("time") or "00:00"
    hh, mm = time.split(":")
    return f"{m.group('date')}T{int(hh):02d}:{mm}:00Z"


def log_entries(lines: list[str], prefix: str) -> list[dict]:
    """A Change log's lines as history entries: each "- <date> (<who>): <text>" line is one, and the indented
    lines under it join it. A line that names exactly one of the list's IDs is that item's history."""
    entries: list[dict] = []
    ids = re.compile(rf"\b{re.escape(prefix)}-\d+[a-z]?\b") if prefix else None
    for line in lines:
        if not line.strip():
            continue
        m = _LOG_LINE.match(line)
        if m:
            entries.append({"at": _when(m), "who": (m.group("who") or "").strip() or "unknown",
                            "text": m.group("text").strip()})
        elif entries and (line.startswith(" ") or line.startswith("\t")):
            entries[-1]["text"] += " / " + line.strip().lstrip("-* ").strip()   # a sub-bullet: part of the line above
        elif line.startswith("- "):
            entries.append({"at": None, "who": "unknown", "text": line[2:].strip()})   # no date: kept, undated
        else:
            entries.append({"at": None, "who": "unknown", "text": line.strip()})
    for entry in entries:
        named = re.sub(r"[Nn]ext free:?\**:?\s*\**\s*[A-Z][A-Z0-9]*-\d+", "", entry["text"])   # not "Next free MN-27"
        refs = sorted(set(ids.findall(named))) if ids else []
        entry["ref"] = refs[0] if len(refs) == 1 else None
    return entries                                                        # oldest-last, as written


def _add_history(tconn, list_id: int, entries: list[dict], source: str, fallback_at: str) -> int:
    for entry in entries:
        tconn.execute(
            "INSERT INTO task_events(list_id, item_ref, at, who, via, op, summary) VALUES (?, ?, ?, ?, 'import', 'legacy', ?)",
            (list_id, entry["ref"], entry["at"] or fallback_at, entry["who"], f"{entry['text']} ({source})"))
    return len(entries)                                                   # lines added to the list's history


def _section_lines(row) -> list[str]:
    return S._lines(row["pre"], row["pre_lines"])


def _set_pre(tconn, section_id: int, lines: list[str]) -> None:
    while len(lines) > 1 and lines[-1] == "" and lines[-2] == "":
        lines.pop()                                                       # no run of blank lines at the end
    pre, n = S._join(lines)
    tconn.execute("UPDATE task_sections SET pre = ?, pre_lines = ? WHERE id = ?", (pre, n, section_id))


def tidy(tconn: sqlite3.Connection, list_id: int, *, complete_text: str | None = None,
         changelog_text: str | None = None, complete_name: str = "COMPLETE file",
         changelog_name: str = "CHANGELOG file") -> ListReport:
    """Tidy one list (see the module's docstring). Runs as one transaction: all or nothing."""
    lst = S.get_list(tconn, list_id)
    report = ListReport(lst["prefix"] or lst["title"])
    with S._WRITE, db.transaction(tconn):
        sections = tconn.execute("SELECT * FROM task_sections WHERE list_id = ? ORDER BY position", (list_id,)).fetchall()
        # 1. the header
        header = sections[0]
        old = "\n".join(_section_lines(header))
        new = tidy_header(old)
        if new != old:
            report.header_lines_changed = sum(1 for a, b in zip(old.split("\n"), new.split("\n")) if a != b) \
                + abs(len(old.split("\n")) - len(new.split("\n")))
            _set_pre(tconn, header["id"], new.split("\n"))
        # 2. Change log sections: their lines become history, the section goes
        for row in sections[1:]:
            if row["colour"] is None and _LOG_HEADING.search(row["heading"] or ""):
                if tconn.execute("SELECT 1 FROM task_items WHERE section_id = ?", (row["id"],)).fetchone():
                    report.notes.append(f"kept “{row['heading']}”: it has items in it")
                    continue
                entries = log_entries(_section_lines(row), lst["prefix"])
                report.history_lines += _add_history(tconn, list_id, entries, "from the list's Change log",
                                                     lst["created_at"])
                tconn.execute("DELETE FROM task_sections WHERE id = ?", (row["id"],))
                report.sections_removed.append(row["heading"])
        # 3. the CHANGELOG file
        if changelog_text:
            lines = changelog_text.split("\n")
            body = [line for line in lines if line.startswith("- ") or line.startswith("  ")]
            report.history_lines += _add_history(tconn, list_id, log_entries(body, lst["prefix"]),
                                                 f"from {changelog_name}", lst["created_at"])
        # 4. ✅ Done: one section, its stub text out
        done = S.done_section(tconn, list_id)
        kept = [line for line in _section_lines(done)
                if not _PLACEHOLDER.match(line) and not _DONE_STUB.search(line)]
        if not kept or kept[0] != "":
            kept.insert(0, "")                                            # one blank line under the heading
        _set_pre(tconn, done["id"], kept)
        for row in tconn.execute("SELECT * FROM task_sections WHERE list_id = ? AND colour = '✅' AND id != ?"
                                 " ORDER BY position", (list_id, done["id"])).fetchall():
            text = [line for line in _section_lines(row) if line.strip()]
            if text:
                _add_history(tconn, list_id, [{"at": None, "who": "unknown", "ref": None, "text": " ".join(text)}],
                             f"from “{row['heading'].lstrip('# ')}”", lst["created_at"])
            for item in tconn.execute("SELECT id FROM task_items WHERE section_id = ?", (row["id"],)).fetchall():
                tconn.execute("UPDATE task_items SET section_id = ? WHERE id = ?", (done["id"], item["id"]))
            tconn.execute("DELETE FROM task_sections WHERE id = ?", (row["id"],))
            report.sections_removed.append(row["heading"])
        # 5. the COMPLETE file's items into ✅ Done (an ID the list already has is skipped)
        if complete_text:
            for item in T.parse(complete_text).items:
                if tconn.execute("SELECT 1 FROM task_items WHERE list_id = ? AND ref = ?", (list_id, item.ref)).fetchone():
                    report.skipped_from_complete.append(item.ref)
                    continue
                item.tail = []
                S._insert_item(tconn, list_id, done["id"], 10**6 + report.from_complete, item, "✅")
                report.from_complete += 1
        # 6. every done item into ✅ Done, then Done in order: newest first (by its stamp's date)
        for row in tconn.execute("SELECT * FROM task_items WHERE list_id = ? AND done = 1 AND section_id != ?"
                                 " ORDER BY section_id, position", (list_id, done["id"])).fetchall():
            S._hand_on_tail(tconn, row)
            tconn.execute("UPDATE task_items SET section_id = ?, position = ? WHERE id = ?",
                          (done["id"], 10**7 + row["id"], row["id"]))
            report.moved_to_done += 1
        rows = tconn.execute("SELECT * FROM task_items WHERE section_id = ? ORDER BY position", (done["id"],)).fetchall()
        ordered = sorted(enumerate(rows), key=lambda p: (p[1]["done_on"] or "", -p[0]), reverse=True)
        for position, (_, row) in enumerate(ordered):
            rule_only = all(not line.strip() or line.strip() == "---" for line in (row["tail"] or "").split("\n"))
            tail, n = ("", 0) if rule_only else (row["tail"], row["tail_lines"])   # no stray "---" inside Done
            tconn.execute("UPDATE task_items SET position = ?, tail = ?, tail_lines = ? WHERE id = ?",
                          (position, tail, n, row["id"]))
        # 7. one line in the list's own history
        S._event(tconn, list_id, None, "Lumi", None, "import", "tidy",
                 "tidied: " + report.line().split(": ", 1)[1].split("\n")[0], None, None)
    return report                                                         # what changed, for the CLI to print


def retire(tconn: sqlite3.Connection, list_id: int, file_row: sqlite3.Row, kind: str, user_id: int | None) -> bool:
    """Register an old COMPLETE / CHANGELOG file as part of its list, so it's read-only like every live list
    (the drive and edit_text see a task list's file). False when it already is."""
    if tconn.execute("SELECT 1 FROM task_lists WHERE file_id = ?", (file_row["id"],)).fetchone():
        return False
    with S._WRITE, db.transaction(tconn):
        tconn.execute(
            "INSERT INTO task_lists(title, kind, prefix, parent_list_id, file_id, folder_id, created_by)"
            " VALUES (?, ?, '', ?, ?, ?, ?)",
            (re.sub(r"\.mtl\.md$|\.md$", "", file_row["display_name"], flags=re.I), kind, list_id, file_row["id"],
             file_row["folder_id"], user_id))
    return True                                                           # now read-only, kept as it is
