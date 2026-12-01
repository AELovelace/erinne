"""tasks.db (mnemerynne/tasklists_store.py): lists read in and written out unchanged, changes one item at a time,
next free numbers that can't clash, stale edits refused, claims with guard rails (option C), undo."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from mnemerynne import db, tasklists_store as S

from test_tasklists_format import HARDENING, WORK


@pytest.fixture
def tconn(settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("tasks",))
    conn = S.connection(settings.db_path)
    yield conn
    conn.close()


def test_import_export_is_exact_and_reads_the_header(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    assert S.export(tconn, list_id) == WORK
    lst = S.get_list(tconn, list_id)
    assert (lst["prefix"], lst["next_number"], lst["number_width"], lst["steps_style"]) == ("W", 59, 2, "bullet")
    w58 = S.item_row(tconn, list_id, "W-58")
    assert (w58["colour"], w58["done"], w58["added_on"], w58["title"]) == ("🟧", 0, "2026-11-30", "Set up three computers")
    assert S.item_row(tconn, list_id, "W-57")["red_since"] is not None
    assert S.item_row(tconn, list_id, "W-09")["colour"] == "⬜"            # [ ] under 🟢
    hard = S.import_text(tconn, HARDENING, title="Hardening")
    assert S.get_list(tconn, hard)["steps_style"] == "plain"


def test_next_free_line_in_the_header_counts(tconn):
    text = "# L\n**Scope:** prefix MN-. **Next free: MN-25.**\n## 🟠 This week\n- 🟧 **MN-02 Two.**\n"
    list_id = S.import_text(tconn, text, title="MN")
    assert S.get_list(tconn, list_id)["next_number"] == 25


def test_duplicate_ids_are_refused(tconn):
    with pytest.raises(S.StoreError, match="W-1"):
        S.import_text(tconn, "- 🟥 **W-1 A.**\n- 🟧 **W-1 B.**\n", title="dup")


def test_tick_step_reopen_and_events(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    item = S.add_step(tconn, list_id, "W-58", "Joseph's laptop joined.", who="Edith")
    assert item["steps"] == 1 and "Joseph's laptop joined. *(" in item["markdown"] and ", Edith)*" in item["markdown"]
    item = S.tick(tconn, list_id, "W-58", who="Lumi", closing_step="All three handed over.")
    assert item["done"] and item["done_by"] == "Lumi" and item["steps"] == 2 and item["colour"] == "🟧"
    assert item["markdown"].split("\n")[0].endswith("was 🟧)*")
    item = S.reopen(tconn, list_id, "W-58", who="Edith")
    assert not item["done"] and item["box"] == "🟧"
    ops = [e["op"] for e in S.events(tconn, list_id)]
    assert ops[:4] == ["reopen", "tick", "step", "import"]


def test_recolour_moves_section_and_red_since(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    item = S.recolour(tconn, list_id, "W-58", "🟥", who="Edith")
    assert item["colour"] == "🟥" and item["red_since"]
    text = S.export(tconn, list_id)
    today = text.index("## 🔴 Today"), text.index("## 🟠 This week")
    assert today[0] < text.index("**W-58 ") < today[1]
    item = S.recolour(tconn, list_id, "W-58", "🟨", who="Edith")
    assert item["red_since"] is None


def test_add_item_numbers_never_clash(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    made, errors = [], []

    def add(n):
        try:
            made.append(S.add_item(tconn, list_id, colour="🟨", title=f"Thing {n}", who="Lumi")["ref"])
        except Exception as exc:                       # pragma: no cover - would be the failure
            errors.append(exc)
    threads = [threading.Thread(target=add, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and sorted(made) == [f"W-{n}" for n in range(59, 67)]
    assert S.get_list(tconn, list_id)["next_number"] == 67
    row = S.item_row(tconn, list_id, "W-59")
    section = tconn.execute("SELECT colour FROM task_sections WHERE id = ?", (row["section_id"],)).fetchone()
    assert section["colour"] in ("🟨", "⬜")                   # WORK has no 🟡 section: the last open one


def test_stale_replace_is_refused_but_appends_are_not(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    seen = S.item_row(tconn, list_id, "W-58")["revision"]
    S.add_step(tconn, list_id, "W-58", "Someone else's step.", who="Lumi", revision=None)
    with pytest.raises(S.Stale) as exc:
        S.set_title(tconn, list_id, "W-58", "New title", who="Edith", revision=seen)
    assert exc.value.item["steps"] == 1
    S.add_step(tconn, list_id, "W-58", "Mine too.", who="Edith")              # appends never conflict


def test_claims_have_guard_rails(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    S.claim(tconn, list_id, "W-58", agent="work-lumi:pc", plan="set up the laptops")
    with pytest.raises(S.Claimed):
        S.claim(tconn, list_id, "W-58", agent="work-lumi:other")
    S.add_step(tconn, list_id, "W-58", "A note from another session.", who="Lumi", agent="work-lumi:other")
    with pytest.raises(S.Claimed):
        S.tick(tconn, list_id, "W-58", who="Lumi", agent="work-lumi:other")
    item = S.tick(tconn, list_id, "W-58", who="Lumi", agent="work-lumi:other", override="Edith said it's done")
    assert item["done"]
    assert "override: Edith said it's done" in S.events(tconn, list_id, "W-58")[0]["summary"]
    S.reopen(tconn, list_id, "W-58", who="Lumi", agent="work-lumi:pc")       # the holder needs no override
    S.claim(tconn, list_id, "W-58", agent="work-lumi:pc", release=True)
    S.recolour(tconn, list_id, "W-58", "🟥", who="Lumi", agent="work-lumi:other")


def test_undo_one_change_and_a_new_item(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    S.tick(tconn, list_id, "W-58", who="Edith")
    tick_event = S.events(tconn, list_id, "W-58")[0]["id"]
    S.undo(tconn, tick_event, who="Edith")
    back = S.item_row(tconn, list_id, "W-58")                               # its text as before, back under 🟠
    assert back["markdown"] in WORK and not back["done"]
    assert S._section_colour(tconn, back["section_id"]) == "🟧"            # (at the end of it: a tick moved it to Done)
    with pytest.raises(S.StoreError):
        S.undo(tconn, tick_event, who="Edith")
    before = S.export(tconn, list_id)
    made = S.add_item(tconn, list_id, colour="🟥", title="Oops", who="Lumi")
    add_event = S.events(tconn, list_id, made["ref"])[0]["id"]
    assert S.undo(tconn, add_event, who="Edith") == {"ref": made["ref"], "removed": True}
    assert S.export(tconn, list_id) == before


def test_criticality_and_fields(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    item = S.set_field(tconn, list_id, "W-58", "criticality", "High", who="Edith")
    assert item["criticality"] == "high"
    item = S.set_field(tconn, list_id, "W-58", "waiting", "Rob", who="Edith")
    assert item["waiting"] == "Rob"
    with pytest.raises(S.StoreError):
        S.set_field(tconn, list_id, "W-58", "criticality", "spicy", who="Edith")
    rows = S.open_items(tconn, [list_id], criticality=("high",))
    assert [r["ref"] for r in rows] == ["W-58"]
    assert [r["ref"] for r in S.open_items(tconn, [list_id], waiting=True)] == ["W-58"]
    assert [r["ref"] for r in S.open_items(tconn, [list_id])][0] == "W-57"      # today first


SAMPLES = os.environ.get("MNEMERYNNE_TASKLIST_SAMPLES")


@pytest.mark.skipif(not SAMPLES, reason="set MNEMERYNNE_TASKLIST_SAMPLES to a folder of real list copies")
def test_real_lists_through_the_database(tconn):
    for path in sorted(Path(SAMPLES).glob("*.md")):
        text = path.read_bytes().decode("utf-8")
        list_id = S.import_text(tconn, text, title=path.stem)
        assert S.export(tconn, list_id) == text, path.name


def test_pacific_day_without_a_zone_database():
    from datetime import datetime, timezone
    assert S._pacific_offset(datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)).total_seconds() == -8 * 3600
    assert S._pacific_offset(datetime(2026, 7, 1, tzinfo=timezone.utc)).total_seconds() == -7 * 3600
    assert S._pacific_offset(datetime(2026, 3, 8, 9, 59, tzinfo=timezone.utc)).total_seconds() == -8 * 3600
    assert S._pacific_offset(datetime(2026, 3, 8, 10, 0, tzinfo=timezone.utc)).total_seconds() == -7 * 3600
    assert S.today_in("America/Los_Angeles", datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)) == "2026-12-01"


# ------------------------------------------------------------ Source saves
def _edit(text, old, new):
    assert old in text
    return text.replace(old, new, 1)


def test_source_save_my_changes_only(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    base = S.export(tconn, list_id)
    mine = _edit(base, "**W-58 Set up three computers**", "**W-58 Set up four computers**")
    mine = _edit(mine, "## 🟢 When there's time\n", "## 🟢 When there's time\n\n- ⬜ **W-60 Typed by hand.**\n")
    out = S.apply_source(tconn, list_id, base, mine, who="Edith")
    assert out["changed"] == ["W-58"] and out["added"] == ["W-60"] and not out["conflicts"]
    assert S.export(tconn, list_id) == mine
    assert S.get_list(tconn, list_id)["next_number"] == 61


def test_source_save_keeps_theirs_on_a_clash_and_their_new_items(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    base = S.export(tconn, list_id)
    S.add_step(tconn, list_id, "W-58", "Their step.", who="Lumi")              # someone else, meanwhile
    S.add_item(tconn, list_id, colour="🟥", title="Their new item", who="Lumi")
    mine = _edit(base, "**W-58 Set up three computers**", "**W-58 Renamed by me**")
    mine = _edit(mine, "**W-41 Comfort Inn Kennewick", "**W-41 Comfort Inn KENNEWICK")
    out = S.apply_source(tconn, list_id, base, mine, who="Edith")
    assert out["changed"] == ["W-41"] and [c["ref"] for c in out["conflicts"]] == ["W-58"]
    now = S.export(tconn, list_id)
    assert "Their step." in now and "Renamed by me" not in now and "KENNEWICK" in now and "Their new item" in now


def test_source_save_removal_is_undoable_and_duplicates_are_refused(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    base = S.export(tconn, list_id)
    start = base.index("- [ ] **W-09")
    mine = base[:start] + base[base.index("\n", start) + 1:]
    out = S.apply_source(tconn, list_id, base, mine, who="Edith")
    assert out["removed"] == ["W-09"] and "W-09" not in S.export(tconn, list_id)
    S.undo(tconn, S.events(tconn, list_id, "W-09")[0]["id"], who="Edith")
    assert S.item_row(tconn, list_id, "W-09")["box"] == "[ ]"
    with pytest.raises(S.StoreError, match="used twice"):
        S.apply_source(tconn, list_id, base, base + "- 🟥 **W-57 Again.**\n", who="Edith")


def test_source_save_header_clash(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    base = S.export(tconn, list_id)
    theirs = _edit(base, "**Purpose:** the open items.", "**Purpose:** theirs.")
    S.apply_source(tconn, list_id, base, theirs, who="Lumi")
    mine = _edit(base, "**Purpose:** the open items.", "**Purpose:** mine.")
    out = S.apply_source(tconn, list_id, base, mine, who="Edith")
    assert out["conflicts"][0]["ref"] == "list" and "theirs." in S.export(tconn, list_id)


def test_move_item_recolours_by_section_and_health(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    today = tconn.execute("SELECT id FROM task_sections WHERE list_id = ? AND colour = '🟥'", (list_id,)).fetchone()[0]
    item = S.move_item(tconn, list_id, "W-58", today, 0, who="Edith")
    assert item["colour"] == "🟥" and S.export(tconn, list_id).index("**W-58") < S.export(tconn, list_id).index("**W-57")
    tconn.execute("UPDATE task_items SET red_since = '2026-01-01T00:00:00Z' WHERE ref = 'W-57'")
    tconn.execute("UPDATE task_lists SET next_number = 3 WHERE id = ?", (list_id,))
    kinds = {h["kind"] for h in S.health(tconn, list_id)}
    assert {"stuck_today", "next_free", "missing_parent"} <= kinds            # W-41's parent T-41 isn't here


def test_new_list_text_reads_as_a_list(tconn):
    list_id = S.import_text(tconn, S.new_list_text("Printers", "PR"), title="Printers")
    assert S.get_list(tconn, list_id)["prefix"] == "PR"
    assert S.add_item(tconn, list_id, colour="🟧", title="Toner", who="Edith")["ref"] == "PR-01"


def test_items_without_a_ticket_for_the_manual_audit(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    assert not any(h["kind"] == "no_ticket" for h in S.health(tconn, list_id))       # sync off: no nagging
    tconn.execute("UPDATE task_lists SET atera = 'auto' WHERE id = ?", (list_id,))
    S.set_field(tconn, list_id, "W-58", "ticket", "612", who="Edith")
    missing = {h["ref"] for h in S.health(tconn, list_id) if h["kind"] == "no_ticket"}
    assert "W-58" not in missing and "W-57" in missing
    assert "W-58" not in [r["ref"] for r in S.open_items(tconn, [list_id], no_ticket=True)]


def test_rename_list_title_heading_event_and_no_undo(tconn):
    list_id = S.import_text(tconn, WORK, title="000 - WORK TASKLIST")
    before = S.get_list(tconn, list_id)["revision"]
    out = S.rename_list(tconn, list_id, "  WORK   TASKLIST ", who="Lumi", via="tool")
    assert out["title"] == "WORK TASKLIST" and out["old_title"] == "000 - WORK TASKLIST" and out["heading_changed"]
    assert out["revision"] == before + 1 and S.get_list(tconn, list_id)["title"] == "WORK TASKLIST"
    text = S.export(tconn, list_id)
    assert "# WORK TASKLIST (master)\n" in text and "000 - WORK" not in text     # what's around the title stays
    assert text == WORK.replace("# 000 - WORK TASKLIST (master)", "# WORK TASKLIST (master)")
    ev = S.events(tconn, list_id)[0]
    assert (ev["item_ref"], ev["op"], ev["who"], ev["via"]) == (None, "rename", "Lumi", "tool")
    assert ev["summary"] == "renamed: 000 - WORK TASKLIST → WORK TASKLIST"
    with pytest.raises(S.StoreError, match="rename it back"):
        S.undo(tconn, ev["id"], who="Edith")
    assert S.rename_list(tconn, list_id, "WORK TASKLIST", who="Lumi")["revision"] == out["revision"]   # no change
    S.rename_list(tconn, list_id, "Work", who="Lumi")
    assert "# WORK TASKLIST (master)" not in S.export(tconn, list_id) and "# Work (master)\n" in S.export(tconn, list_id)
    for bad in ("", "a/b", "a\\b", "a\x08b", "x" * 121):
        with pytest.raises(S.StoreError):
            S.rename_list(tconn, list_id, bad, who="Lumi")
    with pytest.raises(S.NotFound):
        S.rename_list(tconn, 9999, "Nope", who="Lumi")


def test_rename_list_other_heading_or_none(tconn):
    other = S.import_text(tconn, "# Something else\n\n## 🔴 Today\n\n- 🟥 **Q-1 One.**\n", title="Q list")
    S.rename_list(tconn, other, "Queue", who="Lumi")
    assert S.export(tconn, other).startswith("# Queue\n")
    bare = S.import_text(tconn, "## 🔴 Today\n\n- 🟥 **Z-1 One.**\n", title="Z")
    out = S.rename_list(tconn, bare, "Zed", who="Lumi")
    assert out["heading_changed"] is False and S.get_list(tconn, bare)["title"] == "Zed"
    assert S.export(tconn, bare) == "## 🔴 Today\n\n- 🟥 **Z-1 One.**\n"
