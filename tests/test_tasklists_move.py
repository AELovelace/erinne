"""The one-shot move (mnemerynne/tasklists_move.py): files checked first, then moved into tasks.db keeping their IDs,
renamed .mtl.md and refused as text from then on; COMPLETE linked to its master; hit lists by their day."""

from __future__ import annotations

import io

import pytest

from mnemerynne import db, editing, hitlists, permissions, tasklists_move as M, tasklists_store as S, users
from mnemerynne.ingest import store

from test_hitlists import DAY
from test_tasklists_format import HARDENING, WORK


@pytest.fixture
def files(conn, settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("search", "assistant", "logs", "automations", "sync",
                                                                "tasks"))
    alice = users.create_user(conn, "alice", "password123")
    home = permissions.private_collection_id(conn, alice)

    def add(name, text):
        return store.add_file(conn, settings, store.receive(io.BytesIO(text.encode()), name, settings), home, alice)[0]
    return {"alice": alice, "work": add("000 - WORK TASKLIST.md", WORK),
            "done": add("000 - WORK TASKLIST (COMPLETE).md", "# Done\n\n## ✅ Completed\n\n- ✅ **W-01 Old.** *(done 2026-11-23, Edith, was 🟧)*\n"),
            "hard": add("000 - HARDENING TASKLIST.md", HARDENING),
            "dup": add("broken.md", "- 🟥 **W-1 A.**\n- 🟧 **W-1 B.**\n"),
            "hit": add("2026-12-01 - Hit list.md", DAY)}


def test_dry_run_changes_nothing(conn, settings, files):
    report = M.move(conn, settings, list_files=[files["work"], files["dup"]], hit_list_files=[files["hit"]],
                    user_id=files["alice"], dry_run=True)
    assert [m["new_name"] for m in report.moved] == ["000 - WORK TASKLIST.mtl.md", "2026-12-01 - Hit list.mtl.md"]
    assert report.failed[0]["name"] == "broken.md" and "used twice" in report.failed[0]["why"]
    assert not editing.is_live_tasklist(conn, files["work"])
    assert conn.execute("SELECT display_name FROM files WHERE id = ?", (files["work"],)).fetchone()[0].endswith("LIST.md")


def test_the_move(conn, settings, files):
    report = M.move(conn, settings, list_files=[files["done"], files["work"], files["hard"]],
                    hit_list_files=[files["hit"]], user_id=files["alice"])
    assert not report.failed and len(report.moved) == 4
    names = {r[0]: r[1] for r in conn.execute("SELECT id, display_name FROM files")}
    assert names[files["work"]] == "000 - WORK TASKLIST.mtl.md" and names[files["hit"]] == "2026-12-01 - Hit list.mtl.md"
    t = S.connection(settings.db_path)
    lists = {r["file_id"]: r for r in t.execute("SELECT * FROM task_lists")}
    assert S.export(t, lists[files["work"]]["id"]) == WORK                       # nothing lost
    assert lists[files["done"]]["kind"] == "complete" and lists[files["done"]]["parent_list_id"] == lists[files["work"]]["id"]
    assert hitlists.get(t, files["alice"], "2026-12-01")["file_id"] == files["hit"]
    t.close()
    for key in ("work", "hard", "hit"):
        assert editing.is_live_tasklist(conn, files[key])
    again = M.move(conn, settings, list_files=[files["work"]], hit_list_files=[files["hit"]], user_id=files["alice"])
    assert [s["why"] for s in again.skipped] == ["already a live list", "already a live hit list"]
