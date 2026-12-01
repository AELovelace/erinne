"""Task lists: the `.mtl.md` format (read, write, change one item) for the Tasklists feature.

docs/plans/tasklists.md (MN-25). The lists live in tasks.db (tasklists_store.py); this module is the Markdown side:
it reads a list's text into sections and items, writes it back, and changes one item at a time.

The one rule everything here keeps: **reading a list and writing it straight back gives the same text, byte for
byte** (render(parse(text)) == text). Nothing is "tidied" on the way through, so a list moved into the database
loses nothing, and the move's audit can compare old and new exactly. An item that is changed (ticked, recoloured,
a step added) is rewritten only where the change is: every other line stays as it was typed.

The shape of a list (Edith's conventions, AGENT_HANDOFF 7379):

    ---                                         front matter (optional): kind, prefix, next, timezone, ...
    checkboxes: emoji
    ---
    # 000 - WORK TASKLIST (master)               the header: everything before the first ## heading
    **Purpose:** ...
    ## 🔴 Today / next                           a section: its heading, text before its first item, its items
    - 🟥 **W-57 Title.** Description *(added 2026-11-26)*      an item: its first line ...
      [owner:: Edith] [waiting:: Rob]           ... an optional fields line ...
      - [ ] a sub-task                          ... sub-tasks ...
      - **Steps taken:**                        ... and its steps (also "  Steps taken:" with the bullets
        - What was done. *(2026-11-26 22:41Z, Lumi)*       at the same indent, as in the hardening list)
    ## 🟠 This week

An item is a top-level bullet whose text starts with a box (🟥 🟧 🟨 ⬜ 🔚 ✅ [ ] [x]) and then **<PREFIX>-<n>.
It owns every following line that is indented, and blank lines that lead to more indented ones (the rule the
end-of-day move used, 7361 §1). Any other line at column 0 between items is kept as the item's `tail`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ------------------------------------------------------------------ the boxes
OPEN_BOXES = ("🟥", "🟧", "🟨", "⬜", "🔚")          # today, this week, this month, when there's time, last
DONE_BOXES = ("✅", "✅️", "[x]", "[X]")
PLAIN_OPEN = "[ ]"                                    # takes its section's colour
COLOUR_NAMES = {"🟥": "today", "🟧": "week", "🟨": "month", "⬜": "sometime", "🔚": "last"}
CRITICALITY = ("critical", "high", "medium", "low")
# A section heading's emoji -> the colour of its items (🔴 Today, 🟠 This week, ...).
HEADING_COLOURS = {"🔴": "🟥", "🟠": "🟧", "🟡": "🟨", "🟢": "⬜", "⚪": "⬜", "🔚": "🔚"}

_BOX = r"(?P<box>🟥|🟧|🟨|⬜|🔚|✅️?|\[ \]|\[[xX]\])"
_ITEM = re.compile(r"^- " + _BOX + r" \*\*(?P<prefix>[A-Z][A-Z0-9]*)-(?P<number>\d+)(?P<suffix>[a-z]?)(?![\d])")   # an item's first line
_HEADING = re.compile(r"^(?P<hashes>#{2,6})[ \t]+(?P<text>.*)$")      # ## and deeper start a section
_FRONT = re.compile(r"\A---[ \t]*\n(?P<body>.*?\n)---[ \t]*(?:\n|\Z)", re.S)
_FIELD = re.compile(r"\[(?P<key>[a-z][a-z0-9_]*):: (?P<value>[^\]]*)\]")
_FIELDS_LINE = re.compile(r"^(?P<indent>[ \t]+)(?:\[[a-z][a-z0-9_]*:: [^\]]*\][ \t]*)+$")
_DONE_STAMP = re.compile(r"\*\(done (?P<date>\d{4}-\d{2}-\d{2}), (?P<who>[^()*\n]*?)"
                         r"(?:, was (?P<was>🟥|🟧|🟨|⬜|🔚))?\)\*")
_ADDED = re.compile(r"\*\(added (?P<date>\d{4}-\d{2}-\d{2})(?P<note>[^)]*)\)\*")
_PARENT = re.compile(r"\(parent (?P<ref>[A-Z][A-Z0-9]*-\d+)")
_STEPS_HEAD = re.compile(r"^(?P<indent>[ \t]*)(?P<bullet>- )?(?:\*\*)?Steps taken:?(?:\*\*)?:?[ \t]*$")
_SUBTASK = re.compile(r"^(?P<indent>[ \t]+)- (?P<box>\[ \]|\[[xX]\]|✅️?) (?P<text>.*)$")
_BULLET = re.compile(r"^(?P<indent>[ \t]*)- ")
_STEP_STAMP = re.compile(r"\*\((?P<inside>[^()]*?)\)\*[ \t]*$")
_TITLE = re.compile(r"^\*\*[A-Z][A-Z0-9]*-\d+[a-z]?[ \t]+(?P<title>.*?)\*\*")   # the bold "ID title" at the start


class FormatError(ValueError):
    """The text can't be read as a task list, or a change doesn't fit the item; the message is safe to show."""


# ------------------------------------------------------------------- the model
@dataclass
class Item:
    """One task: its own lines (the first one is the bullet with the box and the ID), as typed, and the text
    after it at column 0 that isn't another item or a heading (`tail`), kept in place."""
    lines: list[str]
    tail: list[str] = field(default_factory=list)

    # ---- what the item says (read from its lines every time, so they can never disagree)
    @property
    def _head(self) -> re.Match:
        m = _ITEM.match(self.lines[0])
        if m is None:
            raise FormatError(f"Not an item line: {self.lines[0][:60]!r}")
        return m

    @property
    def box(self) -> str:
        return self._head.group("box")

    @property
    def prefix(self) -> str:
        return self._head.group("prefix")

    @property
    def number(self) -> int:
        return int(self._head.group("number"))

    @property
    def ref(self) -> str:
        """W-58, as typed: W-01 keeps its zero (the lists, tickets and boards all write it that way)."""
        return f"{self.prefix}-{self._head.group('number')}{self._head.group('suffix')}"   # TS-00a

    @property
    def done(self) -> bool:
        return self.box in DONE_BOXES

    @property
    def first_paragraph(self) -> int:
        """Index of the last line of the item's first paragraph (where a done stamp goes)."""
        last = 0
        for i in range(1, len(self.lines)):
            line = self.lines[i]
            if not line.strip() or _BULLET.match(line) or _FIELDS_LINE.match(line) or _STEPS_HEAD.match(line):
                break
            last = i
        return last

    @property
    def title(self) -> str:
        rest = self.lines[0][len("- ") + len(self.box) + 1:]
        m = _TITLE.match(rest)
        if not m:
            return rest.strip()
        return m.group("title").strip().rstrip(".").strip()

    def _search(self, pattern: re.Pattern, upto: int | None = None) -> re.Match | None:
        for line in self.lines[: (upto + 1) if upto is not None else None]:
            m = pattern.search(line)
            if m:
                return m
        return None

    @property
    def done_stamp(self) -> dict | None:
        m = self._search(_DONE_STAMP, self.first_paragraph)
        return m.groupdict() if m else None

    @property
    def was(self) -> str | None:
        stamp = self.done_stamp
        return stamp["was"] if stamp else None

    @property
    def added(self) -> dict | None:
        m = self._search(_ADDED)
        return {"date": m.group("date"), "note": m.group("note").lstrip(", ").strip()} if m else None

    @property
    def fields(self) -> dict[str, str]:
        found = {}
        for line in self.lines[1:]:
            if _FIELDS_LINE.match(line):
                for m in _FIELD.finditer(line):
                    found[m.group("key")] = m.group("value").strip()
                break
        return found

    @property
    def parent(self) -> str | None:
        if self.fields.get("parent"):
            return self.fields["parent"]
        m = self._search(_PARENT)
        return m.group("ref") if m else None

    @property
    def waiting(self) -> str | None:
        return self.fields.get("waiting") or None

    def steps_block(self) -> tuple[int, int, str, bool] | None:
        """(index of the "Steps taken" line, index after its last step, the steps' indent, bullet-style header)."""
        for i, line in enumerate(self.lines[1:], start=1):
            m = _STEPS_HEAD.match(line)
            if not m:
                continue
            head_indent = len(m.group("indent"))
            bulleted = bool(m.group("bullet"))
            end, step_indent = i + 1, None
            for j in range(i + 1, len(self.lines)):
                text = self.lines[j]
                if not text.strip():
                    if any(t.strip() and _indent(t) > head_indent - (0 if bulleted else 1) for t in self.lines[j + 1:j + 2]):
                        continue
                    break
                ind = _indent(text)
                if ind < head_indent or (bulleted and ind <= head_indent):
                    break
                if step_indent is None and _BULLET.match(text):
                    step_indent = ind
                end = j + 1
            if step_indent is None:
                step_indent = head_indent + 2 if bulleted else head_indent
            return i, end, " " * step_indent, bulleted
        return None

    @property
    def steps(self) -> list[dict]:
        """The Steps taken bullets, oldest first: {text, when, who} (when/who from the closing *( … )* stamp)."""
        block = self.steps_block()
        if block is None:
            return []
        start, end, indent, _ = block
        found, current = [], None
        for line in self.lines[start + 1:end]:
            if line.startswith(indent + "- ") and (len(line) - len(line.lstrip(" \t"))) == len(indent):
                current = [line[len(indent) + 2:]]
                found.append(current)
            elif current is not None:
                current.append(line.strip())
        steps = []
        for parts in found:
            text = " ".join(p for p in parts if p)
            m = _STEP_STAMP.search(text)
            when = who = ""
            if m:
                bits = [b.strip() for b in m.group("inside").split(",")]
                when, who = bits[0], ", ".join(bits[1:])
            steps.append({"text": text, "when": when, "who": who})
        return steps

    @property
    def subtasks(self) -> list[dict]:
        found = []
        block = self.steps_block()
        skip = range(block[0], block[1]) if block else range(0)
        for i, line in enumerate(self.lines[1:], start=1):
            if i in skip:
                continue
            m = _SUBTASK.match(line)
            if m and len(m.group("indent")) == 2:
                found.append({"line": i, "done": m.group("box") != "[ ]", "text": m.group("text")})
        return found

    def markdown(self) -> str:
        return "\n".join(self.lines)


@dataclass
class Section:
    """A ## (or deeper) heading, the text under it before its first item, and its items. The header (before the
    first heading) is a Section with no heading."""
    heading: str | None
    pre: list[str] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)

    @property
    def level(self) -> int:
        m = _HEADING.match(self.heading or "")
        return len(m.group("hashes")) if m else 0

    @property
    def colour(self) -> str | None:
        """The colour a [ ] item here takes (🔴 Today → 🟥), ✅ for a Done/Completed section, else None."""
        text = self.heading or ""
        for mark, colour in HEADING_COLOURS.items():
            if mark in text:
                return colour
        lowered = text.lower()
        if "✅" in text or "done" in lowered or "completed" in lowered or "moved here" in lowered:
            return "✅"
        return None


@dataclass
class TaskList:
    front: str | None                 # the front matter block as typed, with its --- lines and newline
    sections: list[Section]
    newline_at_end: bool = True
    crlf: bool = False

    @property
    def items(self) -> list[Item]:
        return [item for section in self.sections for item in section.items]

    @property
    def settings(self) -> dict[str, str]:
        """The front matter's simple key: value lines (lists of keys stay as text)."""
        found = {}
        if self.front:
            for line in self.front.split("\n")[1:-1]:
                m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)[ \t]*:[ \t]*(.*?)[ \t]*$", line)
                if m:
                    found[m.group(1)] = m.group(2).strip("\"'")
        return found

    def find(self, ref: str) -> tuple[Section, Item]:
        for section in self.sections:
            for item in section.items:
                if item.ref == ref:
                    return section, item
        raise FormatError(f"There's no {ref} in this list.")

    def colour_of(self, item: Item, section: Section) -> str:
        """The item's open colour: its own box, or its section's for [ ], else ⬜; for a done item, its `was`."""
        if item.box in OPEN_BOXES:
            return item.box
        if item.done:
            return item.was or (section.colour if section.colour in OPEN_BOXES else "⬜")
        return section.colour if section.colour in OPEN_BOXES else "⬜"


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


# ------------------------------------------------------------- read and write
def parse(text: str) -> TaskList:
    """Read a list. Never fails on odd text: whatever isn't an item or a heading is kept where it was."""
    crlf = "\r\n" in text
    normal = text.replace("\r\n", "\n")
    front = None
    m = _FRONT.match(normal)
    if m:
        front, normal = m.group(0), normal[m.end():]
    newline_at_end = normal.endswith("\n")
    lines = normal.split("\n")
    if newline_at_end:
        lines = lines[:-1]
    sections = [Section(heading=None)]
    current: Item | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if _HEADING.match(line):
            sections.append(Section(heading=line))
            current = None
        elif _ITEM.match(line):
            current = Item(lines=[line])
            sections[-1].items.append(current)
            i += 1
            while i < len(lines):                       # the item's own lines: indented, or blank ones leading to more
                nxt = lines[i]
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
                    current.lines.append(nxt)
                    i += 1
                    continue
                break
            continue
        elif current is not None:
            current.tail.append(line)
        else:
            sections[-1].pre.append(line)
        i += 1
    return TaskList(front=front, sections=sections, newline_at_end=newline_at_end, crlf=crlf)


def render(doc: TaskList) -> str:
    """The list's text: parse(render(doc)) reads the same, and render(parse(text)) == text."""
    out: list[str] = []
    for section in doc.sections:
        if section.heading is not None:
            out.append(section.heading)
        out.extend(section.pre)
        for item in section.items:
            out.extend(item.lines)
            out.extend(item.tail)
    body = "\n".join(out) + ("\n" if doc.newline_at_end else "")
    text = (doc.front or "") + body
    return text.replace("\n", "\r\n") if doc.crlf else text


# ------------------------------------------------------------ change one item
def _set_box(item: Item, box: str) -> None:
    head = item._head
    item.lines[0] = item.lines[0][:head.start("box")] + box + item.lines[0][head.end("box"):]


def tick(item: Item, *, who: str, day: str, colour: str) -> None:
    """✅ + "*(done YYYY-MM-DD, who, was 🟧)*" at the end of the first paragraph (the stamp the lists ask for).
    `colour`: the item's open colour (TaskList.colour_of), kept in the stamp so reopening puts it back."""
    if item.done:
        raise FormatError(f"{item.ref} is already ticked.")
    _set_box(item, "✅")
    last = item.first_paragraph
    who = _clean_who(who)
    item.lines[last] = item.lines[last].rstrip() + f" *(done {day}, {who}, was {colour})*"


def reopen(item: Item, *, section_colour: str | None = None) -> str:
    """The box back to the colour in its stamp (or [ ] when there is none) and the stamp off. Returns the box."""
    if not item.done:
        raise FormatError(f"{item.ref} is already open.")
    stamp = item.was
    box = stamp or (PLAIN_OPEN if section_colour not in OPEN_BOXES else section_colour)
    last = item.first_paragraph
    item.lines[last] = re.sub(r"[ \t]*" + _DONE_STAMP.pattern, "", item.lines[last], count=1).rstrip()   # only our stamp
    _set_box(item, box)
    return box


def recolour(item: Item, colour: str) -> None:
    if colour not in OPEN_BOXES:
        raise FormatError(f"Colours are {' '.join(OPEN_BOXES)}.")
    if item.done:
        raise FormatError(f"{item.ref} is ticked; reopen it to change its colour.")
    _set_box(item, colour)


def add_step(item: Item, text: str, *, stamp: str, bullet_header: bool = True) -> None:
    """One more Steps taken bullet at the end of the steps, ending "*(<stamp>)*" (e.g. "2026-12-01 17:05Z, Lumi").
    An item with no steps yet gets "  - **Steps taken:**" (or the list's other habit, "  Steps taken:")."""
    text = " ".join(text.split())
    if not text:
        raise FormatError("A step needs some text.")
    line_text = f"{text} *({stamp})*"
    block = item.steps_block()
    if block is None:
        at = _steps_insert_point(item)
        if bullet_header:
            new = ["  - **Steps taken:**", f"    - {line_text}"]
        else:
            new = ["  Steps taken:", f"  - {line_text}"]
        item.lines[at:at] = new
        return
    _, end, indent, _ = block
    while end > 0 and not item.lines[end - 1].strip():
        end -= 1
    item.lines.insert(end, f"{indent}- {line_text}")


def _step_spans(item: Item) -> list[tuple[int, int]]:
    """Where each Steps taken bullet sits: (first line, line after its last), oldest first."""
    block = item.steps_block()
    if block is None:
        return []
    start, end, indent, _ = block
    spans: list[list[int]] = []
    for i in range(start + 1, end):
        line = item.lines[i]
        if line.startswith(indent + "- ") and (len(line) - len(line.lstrip(" \t"))) == len(indent):
            spans.append([i, i + 1])
        elif spans and line.strip():
            spans[-1][1] = i + 1                                  # a step's own wrapped lines
    return [(a, b) for a, b in spans]


def edit_step(item: Item, number: int, *, stamp: str, text: str | None = None, strike: str | None = None) -> str:
    """Correct step `number` (1 = oldest) to `text`, or cross it out with the reason `strike`. Its original stamp
    stays, and the change is stamped after it, so the record shows what happened (MN-26 feedback: steps couldn't
    be corrected). Returns the step's old text."""
    spans = _step_spans(item)
    if not 1 <= number <= len(spans):
        raise FormatError(f"There's no step {number}: this task has {len(spans)}.")
    if (text is None) == (strike is None):
        raise FormatError("Give either text (the corrected step) or strike (why it's wrong).")
    first, after = spans[number - 1]
    indent = item.lines[first][:len(item.lines[first]) - len(item.lines[first].lstrip(" \t"))]
    old = " ".join(ln.strip() for ln in item.lines[first:after])[2:].strip()   # without its "- "
    m = _STEP_STAMP.search(old)
    words, original = (old[:m.start()].rstrip(), m.group(0).strip()) if m else (old, "")
    if text is not None:
        new = " ".join(text.split())
        if not new:
            raise FormatError("A corrected step needs some text.")
        line = f"{new} {original} *(corrected {stamp})*".replace("  ", " ")
    else:
        reason = " ".join(strike.split()) or "no reason given"
        line = f"~~{words}~~ {original} *(struck {stamp}: {reason})*".replace("  ", " ")
    item.lines[first:after] = [f"{indent}- {line.strip()}"]
    return old


def _steps_insert_point(item: Item) -> int:
    """Where a new Steps taken block goes: before a closing "  *(added …)*" line, else at the end."""
    end = len(item.lines)
    while end > 1 and not item.lines[end - 1].strip():
        end -= 1
    if end > 1 and _ADDED.fullmatch(item.lines[end - 1].strip()):
        return end - 1
    return end


def set_field(item: Item, key: str, value: str | None) -> None:
    """Set (or with None/"" clear) one [key:: value] on the item's fields line, made right under the first
    paragraph when there isn't one."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", key or ""):
        raise FormatError("A field's name is lowercase letters, digits and _.")
    value = " ".join((value or "").replace("[", "(").replace("]", ")").split())   # one line, no brackets to break the field
    for i, line in enumerate(item.lines[1:], start=1):
        m = _FIELDS_LINE.match(line)
        if not m:
            continue
        pairs = [(f.group("key"), f.group("value")) for f in _FIELD.finditer(line)]
        if any(k == key for k, _ in pairs):                    # change it in place (or drop it), keeping the order
            pairs = [(k, value) if k == key else (k, v) for k, v in pairs if k != key or value]
        elif value:
            pairs.append((key, value))                         # a new key goes at the end
        if pairs:
            item.lines[i] = m.group("indent") + " ".join(f"[{k}:: {v}]" for k, v in pairs)
        else:
            del item.lines[i]                                  # the last field gone: the line goes too
        return
    if value:
        item.lines.insert(item.first_paragraph + 1, f"  [{key}:: {value}]")   # no fields line yet: right under the first paragraph


def set_title(item: Item, title: str) -> None:
    title = " ".join(title.split()).replace("**", "")
    if not title:
        raise FormatError("A title can't be empty.")
    head = item._head
    start = head.start("prefix") - 2                      # the opening ** before the ID
    rest = item.lines[0][start:]
    m = re.match(r"\*\*[A-Z][A-Z0-9]*-\d+[a-z]?[ \t]+.*?\*\*", rest)   # the old bold "ID title", replaced whole
    end = start + (m.end() if m else len(rest))
    item.lines[0] = item.lines[0][:start] + f"**{item.ref} {title.rstrip('.')}.**" + item.lines[0][end:]


def new_item(ref: str, colour: str, title: str, *, description: str = "", added: str,
             fields: dict[str, str] | None = None) -> Item:
    if colour not in OPEN_BOXES and colour != PLAIN_OPEN:
        raise FormatError(f"Colours are {' '.join(OPEN_BOXES)}.")
    title = " ".join(title.split()).replace("**", "").rstrip(".")
    if not title:
        raise FormatError("A new item needs a title.")
    first = f"- {colour} **{ref} {title}.**"
    description = " ".join(description.split())
    if description:
        first += f" {description}"
    first += f" *(added {added})*"
    item = Item(lines=[first])
    for key, value in (fields or {}).items():
        set_field(item, key, value)
    return item


def _clean_who(who: str) -> str:
    """No characters that would end a stamp early."""
    return "".join(ch for ch in (who or "") if ch not in "()*\r\n").strip() or "someone"


def section_for(doc: TaskList, colour: str) -> Section | None:
    """The first section whose heading means this colour (🟧 → ## 🟠 This week)."""
    for section in doc.sections:
        if section.colour == colour:
            return section
    return None


def move_to_colour_section(doc: TaskList, ref: str) -> None:
    """Put an open item in the section its colour belongs to (end of it), when the list has one."""
    section, item = doc.find(ref)
    colour = doc.colour_of(item, section)
    target = section_for(doc, colour)
    if target is None or target is section or item.done:
        return
    section.items.remove(item)
    target.items.append(item)
