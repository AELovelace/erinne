"""Work logs: the Markdown side of the three kinds of log (docs/plans/worklogs.md, MN-26).

The entries live in tasks.db (worklogs_store.py); this module reads a log's text into sections and entries, writes
it back, and draws new entries from their fields. Like tasklists.py it keeps one rule: **reading a log and writing it
straight back gives the same text, byte for byte** (render(parse(text, kind)) == text), so a log moved into the
database loses nothing and the move's audit can compare old and new exactly.

The three shapes (Edith's conventions, AGENT_HANDOFF 7379):

    change log                                  app work log                      daily work log
    # 000 - X CHANGE LOG       (header)         # 000 - X WORK LOG    (header)    # Work Log: Tuesday, 2026-12-01
    **What this is:** ...                       **What this is:** ...             ## ✅ Done            (a section)
    ## Entries                 (a section)      ## 2026-12-01         (a day)     ### MN-25: ... (Lumi, 15:40Z)
    ### 2026-12-01 19:04Z · ✅ done · T (Lumi)  - **Title (MN-26)**: ...  (entry) - a bullet           (an entry)
    - **Old:** ... **New:** ...   (the entry)     - nested lines (its own)        ## 📌 To do
    - **Undo:** ...                             ## 2026-11-26                     - MN-26 ...

A change-log entry is a `###` heading and every line up to the next heading of any level. A bullet entry (app and
daily logs) is a top-level bullet plus every indented line after it, and blank lines that lead to more indented ones
(the same rule as a task item). Anything else between entries is kept as the entry's `tail`; text after a heading and
before its first entry is the section's `pre`. Fenced code blocks never start a section or an entry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

KINDS = ("daily", "app", "change")
TESTED = ("yes", "partly", "no", "n/a")
# A change's status: its word (what the tools take) -> the emoji and the words the heading shows.
STATUSES = {"planned": ("🕓", "planned"), "done": ("✅", "done"), "undone": ("↩️", "undone"),
            "not_done": ("⏹️", "not done"), "temporary": ("⏳", "temporary")}
_STATUS_BY_EMOJI = {"🕓": "planned", "✅": "done", "↩": "undone", "⏹": "not_done", "⏳": "temporary"}

_FENCE = re.compile(r"^[ \t]*(```|~~~)")
_SECTION = {"change": re.compile(r"^##[ \t]"), "app": re.compile(r"^#{2}[ \t]"),
            "daily": re.compile(r"^#{2,3}[ \t]")}                        # headings that start a section
_ENDS_CHANGE = re.compile(r"^#{1,3}[ \t]")                              # what ends a change entry (#### stays in it)
_CHANGE_ENTRY = re.compile(r"^###[ \t]")
_BULLET_ENTRY = re.compile(r"^[-*+][ \t]")
_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_TIME = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})(?::(\d{2}))?Z")
_HEAD_RANGE = re.compile(r"(?<![\d:])(\d{1,2}):(\d{2})[–-]\d{1,2}:\d{2}Z")         # "15:40–16:05Z": its start
_REF = re.compile(r"(?<![A-Za-z0-9-])([A-Z][A-Z0-9]{0,4})-(\d{1,3}[a-z]?)(?![A-Za-z0-9])")
_LEAD_TITLE = re.compile(r"^[-*+][ \t]+\*\*(?P<title>.+?)\*\*")
_TESTED_YES = re.compile(r"\*\*Tested\b|(?<![Nn]ot )\bTested:", re.I)
_TESTED_NO = re.compile(r"\bnot (?:yet )?tested\b|\buntested\b|\bnot (?:yet )?checked\b", re.I)
_TESTED_PART = re.compile(r"\bpartly tested\b|\bpartially tested\b", re.I)
# A bullet that starts with its time: "- **22:33Z** did X", "- 19:23–19:33Z: did X", "- **~19:05Z:** did X".
_LEAD_TIME = re.compile(r"^[-*+][ \t]+(?:\*\*)?~?(?P<h>\d{1,2}):(?P<m>\d{2})(?:[–-]\d{1,2}:\d{2})?Z:?(?:\*\*)?:?[ \t]*")
# Bullets that only add to the entry above them (MN-26 feedback): "- **Tested:** …", "- **Next:** …", "- Details: …".
_FOLLOW_ON = ("tested", "not tested", "partly tested", "untested", "not checked", "checked", "next", "details",
              "steps", "steps taken", "files", "why", "undo", "result", "results", "note", "notes", "waiting",
              "left", "still to do", "links", "commit", "commits", "how", "where", "testing")
_FOLLOW_ON_LEAD = re.compile(r"^[-*+][ \t]+(?:\*\*(?P<bold>[^*]+?)\*\*|(?P<plain>[A-Za-z][A-Za-z ]{1,20}):)")
_NO_ENTRIES = re.compile(r"^_\(no [^)]*\)_[ \t]*$")                     # "_(no changes recorded since ...)_"


# ------------------------------------------------------------------- the model
@dataclass
class Entry:
    """One entry: its own lines as typed, and the text after it that isn't another entry or a heading (`tail`)."""
    lines: list[str]
    tail: list[str] = field(default_factory=list)


@dataclass
class Section:
    """A heading (None for the header, the text before the first section), the text under it before its first
    entry (`pre`), and its entries."""
    heading: str | None
    pre: list[str] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)


@dataclass
class LogDoc:
    kind: str
    sections: list[Section]
    newline_at_end: bool = True
    crlf: bool = False

    @property
    def entries(self) -> list[Entry]:
        return [e for s in self.sections for e in s.entries]


# ------------------------------------------------------------- read and write
def parse(text: str, kind: str) -> LogDoc:
    """Read a log of `kind` (daily / app / change). Never fails on odd text: whatever isn't an entry or a heading
    stays where it was."""
    if kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}")
    crlf = "\r\n" in text and text.count("\r\n") == text.count("\n")     # only all-CRLF text is written back as CRLF
    normal = text.replace("\r\n", "\n") if crlf else text
    newline_at_end = normal.endswith("\n")
    lines = normal.split("\n")
    if newline_at_end:
        lines = lines[:-1]
    if normal == "":
        lines, newline_at_end = [], False
    starts_section = _SECTION[kind]
    sections = [Section(heading=None)]
    current: Entry | None = None
    fenced = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if fenced:                                               # inside a code block: belongs where it is
            (current.tail if current is not None else sections[-1].pre).append(line)
            fenced = not _FENCE.match(line)
            i += 1
            continue
        if kind == "change" and _CHANGE_ENTRY.match(line):     # a ### entry owns every line up to the next heading
            current = Entry(lines=[line])
            sections[-1].entries.append(current)
            i += 1
            inner_fence = False
            while i < len(lines) and (inner_fence or not _ENDS_CHANGE.match(lines[i])):
                if _FENCE.match(lines[i]):
                    inner_fence = not inner_fence
                current.lines.append(lines[i])
                i += 1
            while len(current.lines) > 1 and current.lines[-1].strip() == "":   # trailing blank lines: its tail
                current.tail.insert(0, current.lines.pop())
            continue
        if starts_section.match(line):
            sections.append(Section(heading=line))
            current = None
        elif kind != "change" and _BULLET_ENTRY.match(line):
            if current is not None and current in sections[-1].entries and is_follow_on(line) \
                    and all(not t.strip() for t in current.tail):
                current.lines.extend(current.tail)                # blank lines between them become its own lines
                current.tail = []
                current.lines.append(line)                        # "- **Tested:** …" adds to the entry above
            else:
                current = Entry(lines=[line])
                sections[-1].entries.append(current)
            i += 1
            inner_fence = False
            while i < len(lines):                                # its own lines: indented, or blanks leading to more
                nxt = lines[i]
                if inner_fence:
                    current.lines.append(nxt)
                    inner_fence = not _FENCE.match(nxt)
                    i += 1
                    continue
                if nxt.strip() == "":
                    ahead = i
                    while ahead < len(lines) and lines[ahead].strip() == "":
                        ahead += 1
                    if ahead < len(lines) and lines[ahead][:1] in (" ", "\t"):
                        current.lines.extend(lines[i:ahead])
                        i = ahead
                        continue
                    break
                if nxt[:1] in (" ", "\t"):
                    if _FENCE.match(nxt):
                        inner_fence = True
                    current.lines.append(nxt)
                    i += 1
                    continue
                break
            continue
        else:
            if _FENCE.match(line):
                fenced = True
            (current.tail if current is not None else sections[-1].pre).append(line)
        i += 1
    return LogDoc(kind=kind, sections=sections, newline_at_end=newline_at_end, crlf=crlf)


def render(doc: LogDoc) -> str:
    """The log's text: render(parse(text, kind)) == text."""
    out: list[str] = []
    for section in doc.sections:
        if section.heading is not None:
            out.append(section.heading)
        out.extend(section.pre)
        for entry in section.entries:
            out.extend(entry.lines)
            out.extend(entry.tail)
    if not out:
        return ""
    body = "\n".join(out) + ("\n" if doc.newline_at_end else "")
    return body.replace("\n", "\r\n") if doc.crlf else body


# ------------------------------------------------------- what the text says
def heading_text(heading: str | None) -> str:
    """'### MN-25: Tasklists (Lumi)' -> 'MN-25: Tasklists (Lumi)'."""
    return re.sub(r"^#+[ \t]*", "", heading or "").strip()


def heading_level(heading: str | None) -> int:
    return len(heading) - len(heading.lstrip("#")) if heading else 0


def section_role(kind: str, heading: str | None) -> tuple[str, str | None]:
    """What a section is for: (role, day). Roles: header, done, completed (a daily log's ☑️ Completed tasks: the
    day's ticked tasks), todo, topic (daily ###), day (an app log's ## <date>), entries (a change log's ## Entries),
    other."""
    if heading is None:
        return "header", None
    text = heading_text(heading)
    level = heading_level(heading)
    if kind == "daily":
        if level == 3:
            return "topic", None
        if "completed" in text.lower():                       # before ✅: "☑️ Completed tasks" is its own section
            return "completed", None
        if "✅" in text or text.lower().startswith("done"):
            return "done", None
        if "📌" in text or text.lower().startswith("to do"):
            return "todo", None
        return "other", None
    if kind == "app":
        m = re.match(r"^(\d{4}-\d{2}-\d{2})\b", text)
        return ("day", m.group(1)) if m else ("other", None)
    if text.lower().startswith("entries"):
        return "entries", None
    return "other", None


def refs_in(text: str, prefixes: set[str] | None = None) -> list[str]:
    """Task IDs named in text (MN-25, SY-23, TS-00a), in order, once each. With `prefixes`, only those."""
    found: list[str] = []
    for m in _REF.finditer(text or ""):
        ref = f"{m.group(1)}-{m.group(2)}"
        if prefixes is not None and m.group(1) not in prefixes:
            continue
        if ref not in found:
            found.append(ref)
    return found


def is_follow_on(line: str) -> bool:
    """Is this bullet a follow-on line of the entry above ("- **Tested:** …", "- Next: …"), not an entry itself?"""
    m = _FOLLOW_ON_LEAD.match(line)
    if not m:
        return False
    label = (m.group("bold") or m.group("plain") or "").strip().rstrip(":.").strip().lower()
    return label in _FOLLOW_ON


def lead_time(line: str) -> tuple[str, str] | None:
    """A bullet's own leading time ('- **22:33Z** did X' -> ('22', '33')), else None."""
    m = _LEAD_TIME.match(line or "")
    return (m.group("h"), m.group("m")) if m else None


def entry_at(first_line: str, heading: str | None, day: str | None) -> str | None:
    """When an imported bullet entry happened: its own leading time, else the time in its daily topic heading
    ('### MN-25: … (Lumi, 15:40–16:05Z)' -> 15:40), on `day`. Never a time or date from the text itself: IDs like
    "…-20250531-…" and "10/16 … 16:00Z poll" aren't when the work was done (MN-26 feedback)."""
    if not day:
        return None
    own = lead_time(first_line)
    if own:
        return f"{day}T{int(own[0]):02d}:{own[1]}:00Z"
    if heading and heading_level(heading) == 3:                # only a daily topic heading carries the entry's time
        text = heading_text(heading)
        tail = text.rsplit("(", 1)[-1] if "(" in text else text      # the closing (who, time) part
        t = _HEAD_RANGE.search(tail) or _TIME.search(tail)
        if t:
            return f"{day}T{int(t.group(1)):02d}:{t.group(2)}:00Z"
    return None


def tested_in(text: str) -> str | None:
    """What the text says about testing: yes / partly / no, or None when it doesn't say."""
    if _TESTED_PART.search(text):
        return "partly"
    no = bool(_TESTED_NO.search(text))
    yes = bool(_TESTED_YES.search(re.sub(r"\*\*Not tested\b|\bnot (?:yet )?tested\b", "", text, flags=re.I)))
    if yes and no:
        return "partly"
    if no:
        return "no"
    if yes:
        return "yes"
    return None


def first_time(text: str, default_day: str | None = None) -> tuple[str | None, str | None]:
    """(day, UTC time 'YYYY-MM-DDTHH:MM:SSZ') from text like '2026-12-01 ~19:20Z'. Either may be None."""
    d = _DATE.search(text or "")
    day = d.group(1) if d else default_day
    t = _TIME.search(text or "")
    if day and t:
        return day, f"{day}T{int(t.group(1)):02d}:{t.group(2)}:{t.group(3) or '00'}Z"
    return day, None


def split_who(rest: str) -> tuple[str, str]:
    """'Deploy `a` → `b`: thing (Lumi, Edith asked)' -> ('Deploy `a` → `b`: thing', 'Lumi, Edith asked'):
    the last balanced (...) at the end is who."""
    rest = rest.rstrip()
    if not rest.endswith(")"):
        return rest, ""
    depth = 0
    for i in range(len(rest) - 1, -1, -1):
        if rest[i] == ")":
            depth += 1
        elif rest[i] == "(":
            depth -= 1
            if depth == 0:
                return rest[:i].rstrip(), rest[i + 1:-1].strip()
    return rest, ""


def read_change_heading(line: str) -> dict:
    """A change-log entry's heading -> {when, day, at, status, status_text, title, who}. Never fails."""
    text = heading_text(line)
    parts = [p.strip() for p in text.split(" · ")]
    when = parts[0] if parts else ""
    status_text = parts[1] if len(parts) > 2 else ""
    rest = " · ".join(parts[2:]) if len(parts) > 2 else " · ".join(parts[1:])
    title, who = split_who(rest)
    status = None
    for emoji, word in _STATUS_BY_EMOJI.items():
        if status_text.startswith(emoji):
            status = word
            break
    day, at = first_time(when)
    return {"when": when, "day": day, "at": at, "status": status, "status_text": status_text, "title": title,
            "who": who}


def read_bullet(lines: list[str]) -> dict:
    """A bullet entry -> {title, text}: the bold lead (**Title (MN-26)**) when it has one, else its first words."""
    first = lines[0] if lines else ""
    timed = _LEAD_TIME.match(first)
    if timed:                                                  # "- **22:33Z** did X": the title is "did X"
        first = "- " + first[timed.end():]
    m = _LEAD_TITLE.match(first)
    if m:
        title = m.group("title").rstrip(":").strip()
    else:
        plain = re.sub(r"^[-*+][ \t]+", "", first)
        plain = re.sub(r"[*_`]", "", plain).strip()
        title = plain[:80] + ("…" if len(plain) > 80 else "")
    return {"title": title, "text": "\n".join(lines)}


def weekday_title(day: str) -> str:
    """'2026-12-01' -> 'Work Log: Tuesday, 2026-12-01'."""
    return f"Work Log: {date.fromisoformat(day).strftime('%A')}, {day}"


def is_no_entries_note(line: str) -> bool:
    return bool(_NO_ENTRIES.match(line))


# ------------------------------------------------- drawing entries from fields
def _indent_body(text: str, indent: str = "  ") -> list[str]:
    """An entry's text under its bullet: the first line goes on the bullet, the rest indented."""
    lines = (text or "").strip("\n").split("\n")
    return [lines[0]] + [(indent + ln) if ln.strip() else "" for ln in lines[1:]]


def tested_words(tested: str | None, note: str | None) -> str | None:
    """'**Tested:** 12 pass' / '**Not tested:** …' / '**Partly tested:** …'; None when it says nothing."""
    note = (note or "").strip()
    if tested == "yes":
        return f"**Tested:** {note}" if note else "**Tested.**"
    if tested == "no":
        return f"**Not tested:** {note}" if note else "**Not tested.**"
    if tested == "partly":
        return f"**Partly tested:** {note}" if note else "**Partly tested.**"
    if tested == "n/a" and note:
        return f"**Testing:** {note}"
    return None


def links_words(links: list[dict]) -> str | None:
    if not links:
        return None
    shown = []
    for link in links:
        kind, target, label = link.get("kind"), link.get("target", ""), link.get("label")
        if kind == "commit":
            shown.append(f"`{target}`")
        elif kind == "file":
            shown.append(f"{label} ({target})" if label else f"file {target}")
        elif kind == "url":
            shown.append(f"[{label or target}]({target})")
        elif kind == "entry":
            shown.append(f"entry {target}")
        else:
            shown.append(f"{label or target}")
    return "Links: " + ", ".join(shown)


def status_words(status: str) -> str:
    emoji, words = STATUSES[status]
    return f"{emoji} {words}"


def hhmm(at: str) -> str:
    """'2026-12-01T20:05:09Z' -> '20:05'."""
    return at[11:16]


def who_words(entry: dict) -> str:
    who = entry.get("who") or ""
    if entry.get("for_whom"):
        who = f"{who}, for {entry['for_whom']}"
    return who


def draw_daily_entry(entry: dict, *, topic_who: str | None = None) -> list[str]:
    """One entry under its topic in the daily log."""
    title = entry.get("title") or ""
    bits = [hhmm(entry["at"]) + "Z"]
    who = who_words(entry)
    if who and who != topic_who:
        bits.append(who)
    lead = f"- **{title}**" if title else "-"
    if entry.get("by_edith") and not who.startswith("Edith"):
        lead += " *(Edith)*"
    change = entry.get("change")
    if change:
        lead += f" ({status_words(change['status'])}, {', '.join(bits)})"
        body = f"change to {change['system_title']}"
        if change.get("old_value") or change.get("new_value"):
            body += f": {change.get('old_value') or '—'} → {change.get('new_value') or '—'}"
        text = (entry.get("body") or "").strip()
        body = f"{body}. {text}" if text else body + "."
    else:
        lead += f" ({', '.join(bits)})"
        body = (entry.get("body") or "").strip()
    out = _indent_body(f"{lead}: {body}" if body else lead)
    for extra in (tested_words(entry.get("tested"), entry.get("tested_note")), links_words(entry.get("links") or [])):
        if extra:
            out.append(f"  - {extra}")
    if entry.get("struck"):
        out[0] = f"- ~~{out[0][2:]}~~ *(struck: {entry.get('struck_reason') or 'no reason given'})*"
    return out


def draw_topic_heading(title: str, refs: list[str], whos: list[str], first: str, last: str) -> str:
    """'### MN-26: Work logs (Lumi, 20:05–20:30Z)'."""
    lead = f"{refs[0]}: {title}" if refs and not title.startswith(refs[0]) else title
    extra = [r for r in refs[1:] if r not in lead]
    if extra:
        lead += f" ({', '.join(extra)})"
    span = f"{hhmm(first)}Z" if hhmm(first) == hhmm(last) else f"{hhmm(first)}–{hhmm(last)}Z"
    people = ", ".join(dict.fromkeys(w for w in whos if w))
    return f"### {lead} ({people + ', ' if people else ''}{span})"


def draw_app_entry(entry: dict) -> list[str]:
    """One bullet in an app work log (newest first under the day)."""
    refs = entry.get("refs") or []
    title = entry.get("title") or "Entry"
    head = f"{title} ({', '.join(refs)})" if refs and not all(r in title for r in refs) else title
    meta = [hhmm(entry["at"]) + "Z", who_words(entry)]
    lead = f"- **{head}**"
    if entry.get("by_edith") and not who_words(entry).startswith("Edith"):
        lead += " *(Edith)*"
    change = entry.get("change")
    body = (entry.get("body") or "").strip()
    if change:
        what = f"{status_words(change['status'])} change to {change['system_title']}"
        if change.get("old_value") or change.get("new_value"):
            what += f": {change.get('old_value') or '—'} → {change.get('new_value') or '—'}"
        body = f"{what}. {body}" if body else what + "."
    parts = [f"{lead} ({', '.join(m for m in meta if m)})"]
    text = f"{parts[0]}: {body}" if body else parts[0]
    extras = [w for w in (tested_words(entry.get("tested"), entry.get("tested_note")),
                          links_words(entry.get("links") or [])) if w]
    if extras:
        text = text.rstrip() + " " + " ".join(extras)
    out = _indent_body(text)
    if entry.get("struck"):
        out[0] = f"- ~~{out[0][2:]}~~ *(struck: {entry.get('struck_reason') or 'no reason given'})*"
    return out


def draw_change_entry(entry: dict) -> list[str]:
    """A change-log entry: heading + Old/New, Why, Undo, Tested, Links."""
    change = entry["change"]
    who = who_words(entry)
    if entry.get("by_edith") and "Edith" not in who:
        who = f"Edith; recorded by {who}" if who else "Edith"
    refs = entry.get("refs") or []
    if refs:
        who = f"{who}; {', '.join(refs)}" if who else ", ".join(refs)
    when = f"{entry['at'][:10]} {hhmm(entry['at'])}Z"
    title = entry.get("title") or ""
    if entry.get("struck"):
        title = f"~~{title}~~ (struck: {entry.get('struck_reason') or 'no reason given'})"
    out = [f"### {when} · {status_words(change['status'])} · {title}" + (f" ({who})" if who else "")]
    old, new = (change.get("old_value") or "").strip(), (change.get("new_value") or "").strip()
    if old or new:
        out.append(f"- **Old:** {old or '—'} **New:** {new or '—'}")
    for label, value in (("Why", change.get("why")), ("Undo", change.get("undo"))):
        if (value or "").strip():
            out.extend(_indent_body(f"- **{label}:** {value.strip()}"))
    body = (entry.get("body") or "").strip()
    if body:
        out.extend(_indent_body(f"- {body}"))
    tested = tested_words(entry.get("tested"), entry.get("tested_note"))
    if tested:
        out.append(f"- {tested}")
    links = links_words(entry.get("links") or [])
    if links:
        out.append(f"- {links}")
    for flip in change.get("flips") or []:
        out.append(f"- **Status:** {flip}")
    return out


COMPLETED_HEADING = "## ☑️ Completed tasks"


def new_daily_text(day: str) -> str:
    """A new day's log before its first entry."""
    return f"# {weekday_title(day)}\n\n## ✅ Done\n\n## 📌 To do\n"


def new_app_text(title: str, what: str = "") -> str:
    what = what or f"one running log of the work on **{title}**, newest first, one `##` per day."
    return (f"# 000 - {title.upper()} WORK LOG\n\n**What this is:** {what}\n\nMark things Edith did with *(Edith)*. "
            f"No secrets.\n\n---\n")


def new_change_text(title: str, what: str = "") -> str:
    what = what or (f"one entry per change made to **{title}**: what changed, the old and new state, why, who did "
                    f"it, and whether it was tested. **Newest first.**")
    return (f"# 000 - {title.upper()} CHANGE LOG\n\n**What this is:** {what}\n\n**How to add an entry:** "
            f"`log_change` (planned first, then flip it); no keys or passwords.\n\n**Status words:** 🕓 planned · "
            f"✅ done · ↩️ undone · ⏹️ not done · ⏳ temporary\n\n---\n\n## Entries\n")
