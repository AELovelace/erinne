"""Ticked tasks into the work logs (worklogs_store.log_ticks, MN-26; Edith: "when a task is completed, it moves to a
completed section on the log"): each tick logged exactly once under ☑️ Completed tasks (and in the app's log) with
its closing step, legacy history left out, undone or reopened ticks struck, ticks before the cut-over passed over."""

from __future__ import annotations

import pytest

from mnemerynne import db, tasklists_store as TS, worklogs_store as L

IT_OPS = 7
MN = "# MN\n## 🟠 This week\n- 🟧 **MN-26 Work logs.**\n- 🟧 **MN-27 Ticks in the log.**\n"


@pytest.fixture
def t(settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("tasks",))
    conn = L.connection(settings.db_path)
    yield conn
    conn.close()


@pytest.fixture
def mn(t):
    list_id = TS.import_text(t, MN, title="MN")
    L.set_side(t, IT_OPS, daily_folder_id=99)                  # a new side starts today (live_from)
    L.create_log(t, kind="app", title="Mnemerynne", library_id=IT_OPS, prefixes=["MN"], who="Lumi")
    return list_id


def _today_text(t):
    return L.export(t, L.day_book(t, IT_OPS, L.today(t, IT_OPS), create=False)["id"])


def test_a_tick_is_logged_once_under_completed(t, mn):
    L.add_entry(t, title="Worked on it", library_id=IT_OPS, refs=["MN-26"], who="Lumi")
    TS.tick(t, mn, "MN-26", who="Lumi", closing_step="Phases 1–3 deployed.")
    assert L.log_ticks(t) == {"logged": 1, "skipped": 0, "struck": 0}
    assert L.log_ticks(t) == {"logged": 0, "skipped": 0, "struck": 0}             # exactly once
    text = _today_text(t)
    assert text.index("### MN-26") < text.index("## ☑️ Completed tasks") < text.index("## 📌 To do")
    line = next(ln for ln in text.split("\n") if "✅ MN-26" in ln)
    assert "Work logs" in line and "Ticked in *MN*: Phases 1–3 deployed." in line
    app = L.export(t, L.find_book(t, "Mnemerynne", kind="app")["id"])
    assert "✅ MN-26 Work logs" in app
    L.add_entry(t, title="A later topic", library_id=IT_OPS, refs=["MN-27"], who="Lumi")
    text = _today_text(t)
    assert text.index("### MN-27") < text.index("## ☑️ Completed tasks")         # new topics stay above it


def test_legacy_history_is_left_out(t, mn):
    t.execute("INSERT INTO task_events(list_id, item_ref, who, via, op, summary) VALUES (?, 'MN-26', 'import',"
              " 'import', 'legacy', 'old history')", (mn,))
    t.commit()
    assert L.log_ticks(t)["logged"] == 0


def test_undone_and_reopened_ticks_are_struck(t, mn):
    TS.tick(t, mn, "MN-26", who="Lumi")
    TS.tick(t, mn, "MN-27", who="Edith")
    assert L.log_ticks(t)["logged"] == 2
    tick_26 = TS.events(t, mn, "MN-26")[0]["id"]
    TS.undo(t, tick_26, who="Edith")
    TS.reopen(t, mn, "MN-27", who="Edith")
    assert L.log_ticks(t)["struck"] == 2
    struck = [e for e in L.entries(t, library_id=IT_OPS) if e["struck"]]
    assert sorted(e["struck_reason"] for e in struck) == ["the task was reopened", "the tick was undone"]
    TS.tick(t, mn, "MN-27", who="Edith", closing_step="Done for real.")         # ticked again: a new entry
    assert L.log_ticks(t) == {"logged": 1, "skipped": 0, "struck": 0}
    assert "Done for real." in _today_text(t)


def test_ticks_before_the_cut_over_or_without_a_side_are_passed_over(t):
    list_id = TS.import_text(t, MN, title="MN")
    TS.tick(t, list_id, "MN-26", who="Lumi")
    assert L.log_ticks(t) == {"logged": 0, "skipped": 1, "struck": 0}             # no side yet
    L.set_side(t, IT_OPS, daily_folder_id=99, live_from="2999-01-01")
    TS.tick(t, list_id, "MN-27", who="Lumi")
    assert L.log_ticks(t) == {"logged": 0, "skipped": 1, "struck": 0}             # before live_from
    assert L.log_ticks(t)["skipped"] == 0                                         # and not looked at again
