"""The .mtl.md format (mnemerynne/tasklists.py): read, write back byte for byte, change one item at a time.

The real IT-OPS lists hold internal names and addresses, so they never go in the repo. Point
MNEMERYNNE_TASKLIST_SAMPLES at a folder of copies (e.g. C:\\Scripts\\erinne-tasklist-samples) and
test_real_lists_round_trip checks every one of them too."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mnemerynne import tasklists as T

WORK = """---
checkboxes: emoji
---

# 000 - WORK TASKLIST (master)

**Purpose:** the open items.
**Legend:** 🟥 today · 🟧 this week · 🟨 this month · ⬜ / `[ ]` when there's time · ✅ done

---

## 🔴 Today / next

- 🟥 **W-57 SynchroHRM combined merge (SY-18, SY-20).** *(Edith: "start the merge".)* Plan text. *(added 2026-11-26, log 2026-11-26)*
  - **Steps taken:**
    - **4 of 5 merged.** Suite 260 tests *(2026-11-26 22:41Z, Lumi)*
    - **Waiting on:** Edith's go *(2026-11-26 22:41Z, Lumi)*

## 🟠 This week

- 🟧 **W-58 Set up three computers** *(Edith, for Tue 2026-12-01)*: three machines. *(added 2026-11-30, log 2026-11-30)*
  - [ ] Joseph's laptop
  - [ ] Spare laptop
- 🟧 **W-41 Comfort Inn Kennewick: replace the NVR drives.** Waiting on the order. (parent T-41) *(added 2026-11-24)*

  Extra paragraph after a blank line, still the item's.
- 🟧 **TS-00a Box push fixed** (W-24): letters after the number.

## 🟢 When there's time

- [ ] **W-09 Register the phone numbers.** *(added 2026-11-23)*

## 📎 Waiting on you in the hardening list (status lives in 7250)

- **T-67:** anti-phish → Quarantine.
"""

HARDENING = """# 000 - Hardening tasklist (master)

## 🔴 Today

- 🟥 **T-67 NEW (run 5): the anti-phish policy.** Detail. *(added 2026-11-23)*
  Steps taken:
  - No new 100151 "Delivered" in 24 h. *(2026-11-23, run 10)*
  - **Fired again.** *(2026-11-24, run 11, raised 🟧→🟥, moved to Today)*
- 🟥 **T-95 NEW (run 14): a Tofsee JA3.** *(added 2026-11-27, run 14)*
"""


# ------------------------------------------------------------ read and write back
@pytest.mark.parametrize("text", [WORK, HARDENING, WORK.replace("\n", "\r\n"), WORK.rstrip("\n"), "", "# just a title\n",
                                  "---\nkind: tasklist\n---\n", "- 🟥 **W-1 Only an item.**"])
def test_round_trip_is_exact(text):
    assert T.render(T.parse(text)) == text


def test_reads_items_sections_and_details():
    doc = T.parse(WORK)
    assert [i.ref for i in doc.items] == ["W-57", "W-58", "W-41", "TS-00a", "W-09"]
    section, w57 = doc.find("W-57")
    assert section.colour == "🟥" and w57.title == "SynchroHRM combined merge (SY-18, SY-20)"
    assert w57.added == {"date": "2026-11-26", "note": "log 2026-11-26"}
    assert [s["who"] for s in w57.steps] == ["Lumi", "Lumi"] and w57.steps[0]["when"] == "2026-11-26 22:41Z"
    _, w58 = doc.find("W-58")
    assert [s["text"] for s in w58.subtasks] == ["Joseph's laptop", "Spare laptop"]
    _, w41 = doc.find("W-41")
    assert w41.parent == "T-41" and w41.lines[-1].startswith("  Extra paragraph")
    section, w09 = doc.find("W-09")
    assert w09.box == "[ ]" and doc.colour_of(w09, section) == "⬜"       # [ ] takes its section's colour
    assert doc.sections[-1].items == [] and doc.sections[-1].pre[1].startswith("- **T-67:**")   # pointers stay text
    assert doc.settings == {"checkboxes": "emoji"}


def test_hardening_style_steps():
    _, t67 = T.parse(HARDENING).find("T-67")
    assert len(t67.steps) == 2 and t67.steps[1]["who"] == "run 11, raised 🟧→🟥, moved to Today"


# ----------------------------------------------------------- one item changed
def test_tick_and_reopen_put_the_colour_back():
    doc = T.parse(WORK)
    section, w58 = doc.find("W-58")
    T.tick(w58, who="Edith", day="2026-12-01", colour=doc.colour_of(w58, section))
    assert w58.lines[0].startswith("- ✅ **W-58") and w58.lines[0].endswith("*(done 2026-12-01, Edith, was 🟧)*")
    assert w58.done and w58.was == "🟧"
    with pytest.raises(T.FormatError):
        T.tick(w58, who="Edith", day="2026-12-01", colour="🟧")
    assert T.reopen(w58) == "🟧"
    assert T.render(doc) == WORK                                       # exactly as before


def test_tick_stamp_goes_after_the_first_paragraph_and_who_is_cleaned():
    doc = T.parse("- 🟨 **X-1 Title.** First line\n  continues here.\n  - [ ] sub\n")
    _, item = doc.find("X-1")
    T.tick(item, who="Lumi (work*)", day="2026-12-01", colour="🟨")
    assert item.lines[1] == "  continues here. *(done 2026-12-01, Lumi work, was 🟨)*"


def test_add_step_in_both_styles_and_new_blocks():
    doc = T.parse(WORK + HARDENING)
    _, w57 = doc.find("W-57")
    T.add_step(w57, "Deployed.", stamp="2026-12-01 17:05Z, Edith")
    assert w57.lines[-1] == "    - Deployed. *(2026-12-01 17:05Z, Edith)*" and len(w57.steps) == 3
    _, t67 = doc.find("T-67")
    T.add_step(t67, "Quiet for 3 days.", stamp="2026-12-01, run 18")
    assert t67.lines[-1] == "  - Quiet for 3 days. *(2026-12-01, run 18)*"
    _, w09 = doc.find("W-09")                                          # no steps yet: a block is made
    T.add_step(w09, "Started.", stamp="2026-12-01 17:00Z, Lumi")
    assert w09.lines[1:] == ["  - **Steps taken:**", "    - Started. *(2026-12-01 17:00Z, Lumi)*"]
    with pytest.raises(T.FormatError):
        T.add_step(w09, "   ", stamp="x")


def test_new_steps_block_goes_before_a_closing_added_line():
    _, item = T.parse("- 🟨 **MN-9 Thing.** Text\n  *(added 2026-11-24)*\n").find("MN-9")
    T.add_step(item, "Did it.", stamp="2026-12-01, Lumi")
    assert item.lines[-1] == "  *(added 2026-11-24)*" and item.lines[1] == "  - **Steps taken:**"


def test_fields_line_set_change_clear():
    doc = T.parse(WORK)
    _, w58 = doc.find("W-58")
    T.set_field(w58, "owner", "Edith")
    assert w58.lines[1] == "  [owner:: Edith]"                      # right under the first paragraph
    T.set_field(w58, "waiting", "Rob [order]")
    assert w58.fields == {"owner": "Edith", "waiting": "Rob (order)"} and w58.waiting == "Rob (order)"
    T.set_field(w58, "owner", "Lumi")
    assert w58.lines[1] == "  [owner:: Lumi] [waiting:: Rob (order)]"
    T.set_field(w58, "owner", None)
    T.set_field(w58, "waiting", "")
    assert all("::" not in line for line in w58.lines)
    with pytest.raises(T.FormatError):
        T.set_field(w58, "Bad Key", "x")


def test_parent_field_wins_over_text():
    _, w41 = T.parse(WORK).find("W-41")
    T.set_field(w41, "parent", "W-23")
    assert w41.parent == "W-23"


def test_recolour_title_and_moving_section():
    doc = T.parse(WORK)
    _, w58 = doc.find("W-58")
    T.recolour(w58, "🟥")
    T.move_to_colour_section(doc, "W-58")
    section, _ = doc.find("W-58")
    assert section.colour == "🟥" and section.items[-1] is w58
    T.set_title(w58, "Set up **four** computers")
    assert w58.lines[0].startswith("- 🟥 **W-58 Set up four computers.** *(Edith")
    with pytest.raises(T.FormatError):
        T.recolour(w58, "🟦")


def test_new_item():
    item = T.new_item("W-59", "🟧", "Order **toner**.", description="For the  front desk.", added="2026-12-01",
                      fields={"owner": "Edith"})
    assert item.lines == ["- 🟧 **W-59 Order toner.** For the front desk. *(added 2026-12-01)*", "  [owner:: Edith]"]
    assert T.parse(item.markdown()).items[0].ref == "W-59"


# --------------------------------------------------------------- the real lists
SAMPLES = os.environ.get("MNEMERYNNE_TASKLIST_SAMPLES")


@pytest.mark.skipif(not SAMPLES, reason="set MNEMERYNNE_TASKLIST_SAMPLES to a folder of real list copies")
def test_real_lists_round_trip():
    files = sorted(Path(SAMPLES).glob("*.md"))
    assert files
    for path in files:
        text = path.read_bytes().decode("utf-8")
        doc = T.parse(text)
        assert T.render(doc) == text, path.name
        for item in doc.items:                                  # every item's details read without errors
            item.title, item.steps, item.subtasks, item.fields, item.added, item.done_stamp
