"""Ticked items move to ✅ Done and back (tasklists_store), and the one-shot tidy of the lists' holdovers
(mnemerynne/tasklists_tidy.py): stubs out, Change logs and the old CHANGELOG / COMPLETE files folded in."""

from __future__ import annotations

import pytest

from mnemerynne import db, tasklists as T, tasklists_store as S, tasklists_tidy as tidy


@pytest.fixture
def tconn(settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("tasks",))
    conn = S.connection(settings.db_path)
    yield conn
    conn.close()


APP = """# 000 - DEMO MASTER TASKLIST

**Scope:** demo things. Item prefix **DM-**. **Next free: DM-05.**
**Last updated:** 2026-11-26 20:06Z (Lumi): DM-04 added.

**How to update:**
- Click the box.
- Every change gets a line in the **Change log** at the bottom.
- Finished items move to **✅ Done** in this file (whole and unchanged) at the end of the day.

---

## 🔴 Today / next

- 🟥 **DM-01 Open today.** *(added 2026-11-20)*
- ✅ **DM-02 Done already.** *(done 2026-11-25, Lumi, was 🟥)*

## 🟢 When there's time

- ✅ **DM-03 Done earlier.** *(done 2026-11-21, Lumi, was ⬜)*
- ⬜ **DM-04 Someday.** *(added 2026-11-26)*

---

## ✅ Done

_(nothing yet)_

---

### Done before this list existed (recorded 2026-11-24)

- ✅ **DM-00a Ancient.** *(done 2026-11-01, Edith)*

## Change log (newest first)

- 2026-11-26 20:06Z (Lumi, for Edith): **added DM-04** (⬜). Next free DM-05.
  - and a sub-bullet under it
- 2026-11-25 (Lumi): **DM-02 ticked ✅**.
- 2026-11-24 (Lumi): list created; seeded DM-01 to DM-03.
"""

COMPLETE = """# DEMO (COMPLETE)

## ✅ Completed

### Moved here 2026-11-20 (Lumi, end-of-day move)

- ✅ **DM-90 From the old file.** *(done 2026-11-19, Lumi, was 🟧)*
- ✅ **DM-02 Already in the list.** *(done 2026-11-25, Lumi, was 🟥)*
"""

CHANGELOG = """# DEMO (CHANGELOG)

**What this is:** one line per change.

---

- 2026-11-19 23:15Z (Lumi): **DM-90** ticked.
- 2026-11-18 ~16:04Z (Lumi): added **DM-90**.
"""


def _sections(tconn, list_id):
    return [r["heading"] for r in tconn.execute("SELECT heading FROM task_sections WHERE list_id = ? ORDER BY position",
                                                (list_id,))]


def _done_refs(tconn, list_id):
    done = S.done_section(tconn, list_id, create=False)
    return [r["ref"] for r in tconn.execute("SELECT ref FROM task_items WHERE section_id = ? ORDER BY position",
                                            (done["id"],))]


def test_tick_moves_to_the_top_of_done_and_reopen_moves_back(tconn):
    list_id = S.import_text(tconn, APP, title="Demo")
    S.tick(tconn, list_id, "DM-04", who="Lumi")
    assert _done_refs(tconn, list_id)[0] == "DM-04"                 # newest first
    S.reopen(tconn, list_id, "DM-04", who="Lumi")
    row = S.item_row(tconn, list_id, "DM-04")
    assert tconn.execute("SELECT colour FROM task_sections WHERE id = ?", (row["section_id"],)).fetchone()[0] == "⬜"
    assert T.parse(S.export(tconn, list_id))                         # still reads as a list


def test_undoing_a_tick_puts_it_back_under_its_colour(tconn):
    list_id = S.import_text(tconn, APP, title="Demo")
    S.tick(tconn, list_id, "DM-01", who="Lumi")
    tick = S.events(tconn, list_id, "DM-01")[0]
    S.undo(tconn, tick["id"], who="Lumi")
    row = S.item_row(tconn, list_id, "DM-01")
    assert not row["done"]
    assert tconn.execute("SELECT colour FROM task_sections WHERE id = ?", (row["section_id"],)).fetchone()[0] == "🟥"


def test_a_list_without_done_gets_one_and_the_rule_line_stays_behind(tconn):
    text = "# L\n\n## 🟠 This week\n\n- 🟧 **X-01 A.**\n- 🟧 **X-02 B.**\n\n---\n\n## 📎 Pointers\n\nsee T-1\n"
    list_id = S.import_text(tconn, text, title="L")
    S.tick(tconn, list_id, "X-02", who="Lumi")
    out = S.export(tconn, list_id)
    assert out.rstrip().endswith("## ✅ Done\n\n- ✅ **X-02 B.** " + out.rstrip().split("**X-02 B.** ")[1])
    assert "- 🟧 **X-01 A.**\n\n---\n\n## 📎 Pointers" in out          # X-01 took over the "---" before the heading


def test_tidy_folds_everything_in(tconn):
    list_id = S.import_text(tconn, APP, title="Demo")
    report = tidy.tidy(tconn, list_id, complete_text=COMPLETE, changelog_text=CHANGELOG)
    out = S.export(tconn, list_id)
    assert _sections(tconn, list_id) == [None, "## 🔴 Today / next", "## 🟢 When there's time", "## ✅ Done"]
    assert _done_refs(tconn, list_id) == ["DM-02", "DM-03", "DM-90", "DM-00a"]   # newest first, by the stamp
    assert report.moved_to_done == 2 and report.from_complete == 1 and report.skipped_from_complete == ["DM-02"]
    assert report.history_lines == 5
    for gone in ("Next free", "Last updated", "_(nothing yet)_", "Change log", "end of the day", "Done before"):
        assert gone not in out, gone
    assert "- " + tidy._NOW in out and "- Click the box." in out
    assert "- ⬜ **DM-04 Someday.** *(added 2026-11-26)*\n\n---\n\n## ✅ Done\n\n- ✅ **DM-02" in out
    history = S.events(tconn, list_id)
    legacy = [e for e in history if e["op"] == "legacy"]
    assert {e["item_ref"] for e in legacy} >= {"DM-04", "DM-02", "DM-90"}
    added = next(e for e in legacy if e["item_ref"] == "DM-04")
    assert added["at"] == "2026-11-26T20:06:00Z" and added["who"] == "Lumi, for Edith"
    assert "a sub-bullet under it" in added["summary"]
    assert next(e for e in legacy if "added **DM-90**" in e["summary"])["at"] == "2026-11-18T16:04:00Z"
    with pytest.raises(S.StoreError, match="history"):
        S.undo(tconn, legacy[0]["id"], who="Lumi")


def test_tidy_twice_changes_nothing_more(tconn):
    list_id = S.import_text(tconn, APP, title="Demo")
    tidy.tidy(tconn, list_id)
    once = S.export(tconn, list_id)
    tidy.tidy(tconn, list_id)
    assert S.export(tconn, list_id) == once


@pytest.mark.parametrize("line, expect", [
    ("**Scope:** x. Item prefix **MN-**. **Next free: MN-26.**", "**Scope:** x. Item prefix **MN-**."),
    ("**Prefix:** PH-. **Next free:** PH-28.", "**Prefix:** PH-."),
    ("**Purpose:** a. **Open items only.** b.", "**Purpose:** a. b."),
])
def test_header_cuts(line, expect):
    assert tidy.tidy_header(line) == expect


def test_header_how_to_paragraph_gets_one_sentence():
    line = ("**How to update:** click the box. Every change also gets a line in the CHANGELOG. "
            "Finished items move to COMPLETE at the end of the day.")
    assert tidy.tidy_header(line) == "**How to update:** click the box. " + tidy._NOW
