"""The one-shot work log move (mnemerynne/worklogs_move.py, `mnemerynne worklogs-move`; MN-26 phase 4): a dry run
changes nothing, the move keeps IDs and names, every moved log equals its file byte for byte (the audit), prefixes
come from the task lists' titles, index files are left out, and a second run skips what's already live."""

from __future__ import annotations

import io

import pytest

from mnemerynne import db, editing, fs, permissions, tasklists_store as TS, users, worklogs_move as M, \
    worklogs_store as L
from mnemerynne.ingest import store

from test_worklogs_format import APP, CHANGE, DAILY


@pytest.fixture
def world(conn, settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("search", "assistant", "logs", "automations", "sync",
                                                                "tasks"))
    alice = users.create_user(conn, "alice", "password123", role="admin")
    ops = permissions.create_library(conn, "IT-OPS")
    permissions.grant_user(conn, ops, alice, can_write=True)
    changes = fs.ensure_path(conn, ops, None, ["Changelogs", "Infrastructure", "Network"], alice)
    apps = fs.ensure_path(conn, ops, None, ["Work Logs", "App Work Logs", "Mnemerynne"], alice)
    day = fs.ensure_path(conn, ops, None, ["Work Logs", "Daily Work Logs", "2026", "12", "2026-12-01"], alice)

    def add(text, name, folder):
        return store.add_file(conn, settings, store.receive(io.BytesIO(text.encode()), name, settings), ops, alice,
                              folder_id=folder)[0]
    net = add(CHANGE, "000 - NETWORK CHANGE LOG.md", changes)
    app = add(APP, "000 - MNEMERYNNE WORK LOG.md", apps)
    add("# Index\n", "00 - INDEX - Changelogs.md", changes)
    daily = add(DAILY, "2026-12-01.md", day)
    t = TS.connection(settings.db_path)
    TS.import_text(t, "- 🟥 **NW-1 Net.**\n", title="000 - NETWORK MASTER TASKLIST")
    TS.import_text(t, "- 🟥 **MN-1 App.**\n", title="MNEMERYNNE MASTER TASKLIST")
    t.close()
    root = conn.execute("SELECT parent_id FROM folders WHERE id = ?", (changes,)).fetchone()["parent_id"]
    return {"alice": alice, "net": net, "app": app, "daily": daily, "changelogs": root, "apps": apps}


def _text(conn, settings, file_id):
    return store.content_path(conn, settings, file_id).read_bytes().decode("utf-8")


def test_dry_run_then_move_then_skip(conn, settings, world):
    files = M.files_in(conn, [world["changelogs"], world["apps"]])
    assert sorted(files) == sorted([world["net"], world["app"]])                 # the index file is left out
    dry = M.move(conn, settings, file_ids=files, user_id=world["alice"], dry_run=True, daily_file=world["daily"])
    assert not dry.failed and len(dry.moved) == 3 and not dry.audit
    assert not editing.live_log_kind(conn, world["net"])                          # nothing changed
    real = M.move(conn, settings, file_ids=files, user_id=world["alice"], daily_file=world["daily"])
    assert not real.failed and all(a["same"] for a in real.audit) and len(real.audit) == 3
    prefixes = {m["name"]: m["prefixes"] for m in real.moved}
    assert prefixes["000 - NETWORK CHANGE LOG.md"] == ["NW"] and prefixes["000 - MNEMERYNNE WORK LOG.md"] == ["MN"]
    assert editing.live_log_kind(conn, world["net"]) == "change"
    assert editing.live_log_kind(conn, world["daily"]) == "daily"
    assert _text(conn, settings, world["net"]) == CHANGE                          # same file, same text
    again = M.move(conn, settings, file_ids=files, user_id=world["alice"])
    assert len(again.skipped) == 2 and not again.moved


def test_moved_logs_take_new_entries(conn, settings, world):
    M.move(conn, settings, file_ids=[world["net"]], user_id=world["alice"])
    t = L.connection(settings.db_path)
    try:
        L.add_entry(t, title="Port 7", who="Lumi", daily=False, change={"system": "NW", "status": "done"})
        assert "· ✅ done · Port 7" in L.export(t, L.book_for_file(t, world["net"])["id"])
    finally:
        t.close()


def test_prefix_overrides():
    assert M.parse_prefixes(["MAILWATCH=MW", "NETWORK=NW,DMZ"]) == {"MAILWATCH": ["MW"], "NETWORK": ["NW", "DMZ"]}
    assert M._subject("000 - NETWORK CHANGE LOG (archive 2026).md") == "NETWORK"
    assert M.kind_of("2026-12-01.md") == "daily" and M.kind_of("README.md") is None
