"""Live list files, write-through (mnemerynne/tasklists_files.py; Edith 2026-12-01): after every change the list's
file holds its current text as a new version, and any other text save of that file is refused."""

from __future__ import annotations

import io

import pytest

from mnemerynne import db, editing, permissions, tasklists_files as F, tasklists_store as S, users
from mnemerynne.ingest import store

from test_tasklists_format import WORK


@pytest.fixture
def live(conn, settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("search", "assistant", "logs", "automations", "sync",
                                                                "tasks"))
    alice = users.create_user(conn, "alice", "password123")
    file_id = store.add_file(conn, settings, store.receive(io.BytesIO(WORK.encode()), "000 - WORK TASKLIST.mtl.md",
                                                           settings), permissions.private_collection_id(conn, alice),
                             alice)[0]
    t = S.connection(settings.db_path)
    list_id = S.import_text(t, WORK, title="Work", user_id=alice, file_id=file_id)
    yield {"t": t, "list_id": list_id, "file_id": file_id, "alice": alice}
    t.close()


def _text(conn, settings, file_id):
    return store.content_path(conn, settings, file_id).read_bytes().decode("utf-8")


def test_changes_write_through_as_versions(conn, settings, live):
    t, list_id, file_id = live["t"], live["list_id"], live["file_id"]
    S.add_step(t, list_id, "W-58", "Joseph's laptop joined.", who="Edith")
    version = F.write_list(conn, settings, t, list_id, actor_id=live["alice"], summary="W-58 step")
    assert version and _text(conn, settings, file_id) == S.export(t, list_id)
    row = conn.execute("SELECT edited_via FROM files WHERE id = ?", (file_id,)).fetchone()
    assert row["edited_via"] == "tasklists"
    kept = conn.execute("SELECT summary FROM file_versions WHERE file_id = ?", (file_id,)).fetchall()
    assert [k["summary"] for k in kept] == ["Tasklists: W-58 step"]
    assert F.write_list(conn, settings, t, list_id, actor_id=live["alice"], summary="same") == version  # no change


def test_text_saves_of_a_live_list_are_refused(conn, settings, live):
    assert editing.is_live_tasklist(conn, live["file_id"])
    with pytest.raises(editing.EditForbidden, match="live task list"):
        editing.replace_content(conn, settings, live["file_id"], b"# overwritten\n", expected=None,
                                actor_id=live["alice"], via="claude", summary="edit_text")
    assert _text(conn, settings, live["file_id"]) == WORK


def test_a_list_without_a_file_writes_nothing(conn, settings, live):
    other = S.import_text(live["t"], "- 🟥 **X-1 Only here.**\n", title="X", user_id=live["alice"])
    assert F.write_list(conn, settings, live["t"], other, actor_id=live["alice"], summary="x") is None


def test_carry_over_writes_today_and_makes_tomorrows_file(conn, settings, live):
    from mnemerynne import fs, hitlists
    from test_hitlists import DAY
    home = permissions.private_collection_id(conn, live["alice"])
    day_folder = fs.ensure_path(conn, home, None, ["Daily Work Logs", "2026", "12", "2026-12-01"], live["alice"])
    file_id = store.add_file(conn, settings, store.receive(io.BytesIO(DAY.encode()), "2026-12-01 - Hit list.mtl.md",
                                                           settings), home, live["alice"], folder_id=day_folder)[0]
    t = live["t"]
    hit = hitlists.import_text(t, DAY, owner_id=live["alice"], day="2026-12-01", file_id=file_id)
    hitlists.carry_over(t, live["alice"], "2026-12-01")
    F.carried_files(conn, settings, t, hit)
    assert "→ moved to 2026-12-02" in _text(conn, settings, file_id)
    nxt = hitlists.get(t, live["alice"], "2026-12-02")
    row = conn.execute("SELECT f.display_name, d.name AS day, m.name AS month FROM files f JOIN folders d ON d.id = f.folder_id"
                       " JOIN folders m ON m.id = d.parent_id WHERE f.id = ?", (nxt["file_id"],)).fetchone()
    assert (row["display_name"], row["day"], row["month"]) == ("2026-12-02 - Hit list.mtl.md", "2026-12-02", "12")
    assert "↪ Carried over from 2026-12-01" in _text(conn, settings, nxt["file_id"])
    assert editing.is_live_tasklist(conn, nxt["file_id"])


def test_nightly_exports_once_into_the_family_root(conn, settings, live):
    from datetime import datetime, timezone
    from mnemerynne import fs
    home = permissions.private_collection_id(conn, live["alice"])
    lists_root = fs.ensure_path(conn, home, None, ["Task Lists"], live["alice"])
    infra = fs.ensure_path(conn, home, lists_root, ["Infrastructure"], live["alice"])
    conn.execute("UPDATE files SET folder_id = ? WHERE id = ?", (lists_root, live["file_id"]))
    app_file = store.add_file(conn, settings, store.receive(io.BytesIO(b"- \xf0\x9f\x9f\xa5 **NW-1 Net.**\n"),
                                                            "000 - NETWORK.mtl.md", settings), home, live["alice"],
                              folder_id=infra)[0]
    S.import_text(live["t"], "- 🟥 **NW-1 Net.**\n", title="NW", user_id=live["alice"], file_id=app_file)
    early = datetime(2026, 12, 2, 6, 30, tzinfo=timezone.utc)                  # 22:30 PST: not yet
    assert F.export_all(conn, settings, live["t"], early) == 0
    late = datetime(2026, 12, 2, 7, 5, tzinfo=timezone.utc)                    # 23:05 PST
    assert F.export_all(conn, settings, live["t"], late) == 2
    assert F.export_all(conn, settings, live["t"], late) == 0                  # once a day
    rows = conn.execute("SELECT f.display_name, d.name AS day, e.name AS top FROM files f JOIN folders d ON d.id = f.folder_id"
                        " JOIN folders m ON m.id = d.parent_id JOIN folders y ON y.id = m.parent_id"
                        " JOIN folders e ON e.id = y.parent_id WHERE d.name = '2026-12-01'").fetchall()
    assert sorted((r["display_name"], r["top"]) for r in rows) == [("000 - NETWORK.mtl.md", "_exports"),
                                                                    ("000 - WORK TASKLIST.mtl.md", "_exports")]
    parent = conn.execute("SELECT parent_id FROM folders WHERE name = '_exports'").fetchall()
    assert [p["parent_id"] for p in parent] == [lists_root]                    # one _exports, in Task Lists


def test_the_drive_says_live_lists_are_read_only(conn, settings, live):
    from mnemerynne import drive, fs
    access = fs.Access.of(conn, live["alice"])
    home = permissions.private_collection_id(conn, live["alice"])
    files = {f["id"]: f for f in drive.listing(conn, access, home, None)["files"]}
    assert files[live["file_id"]]["can_write"] is False and files[live["file_id"]]["live_tasklist"] is True
