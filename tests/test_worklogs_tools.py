"""The connector's work log tools and live log files (mcp_server log_* tools, worklogs_files, editing's lock; MN-26):
one call files an entry everywhere and writes the files through, a planned change flips, text saves of a live log
are refused except the daily log's append-only fallback, "mine" vs everyone's, and a search-only connection can't
write."""

from __future__ import annotations

import pytest

from fakes import FakeDirectory, FakeEmbedder
from mnemerynne import api_tokens, db, editing, tasklists_store as TS, users, worklogs_files as F, \
    worklogs_store as L
from mnemerynne.ingest import store
from mnemerynne.mcp_server import Refused, Tools

from test_worklogs_format import CHANGE


@pytest.fixture
def setup(conn, settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("search", "assistant", "logs", "automations", "sync",
                                                                "tasks"))
    alice = users.create_user(conn, "alice", "password123")
    bob = users.create_user(conn, "bob", "password123")
    tools = Tools(settings, lambda: FakeEmbedder(), lambda: FakeDirectory({}, groups=[]))
    me = _caller(conn, alice)
    t = L.connection(settings.db_path)
    TS.import_text(t, "# MN\n## 🟠 This week\n- 🟧 **MN-26 Work logs.**\n", title="MN", user_id=alice)
    seed = tools.create_file(conn, me, "seed.md", content="seed\n")[0]                  # the Agents folder
    row = conn.execute("SELECT collection_id, folder_id FROM files WHERE id = ?", (seed["file_id"],)).fetchone()
    library, agents = row["collection_id"], row["folder_id"]
    L.set_side(t, library, daily_folder_id=agents)
    app = tools.create_log(conn, me, "app", "Mnemerynne", prefixes=["MN"])[0]
    net = tools.create_file(conn, me, "000 - NETWORK CHANGE LOG.md", content=CHANGE)[0]
    tools.import_log(conn, me, net["file_id"], prefixes=["NW"])
    t.close()
    return {"tools": tools, "alice": alice, "bob": bob, "me": me, "library": library, "app": app,
            "net": net["file_id"]}


def _caller(conn, user_id, name="laptop", can_edit=True):
    return api_tokens.verify(conn, api_tokens.create(conn, user_id, name, can_edit=can_edit)[1])


def _text(conn, settings, file_id):
    return store.content_path(conn, settings, file_id).read_bytes().decode("utf-8")


def test_log_entry_files_everywhere_and_writes_through(conn, settings, setup):
    tools, me = setup["tools"], setup["me"]
    out = tools.log_entry(conn, me, "Work logs Phase 2", text="Tools and files.", refs=["MN-26"], tested="yes",
                          tested_note="suite passes", name="Lumi", step="Phase 2 built.")[0]
    assert {p["kind"] for p in out["filed_in"]} == {"daily", "app"} and out["step_added_to"] == "MN-26"
    day = out["day"]
    daily = conn.execute("SELECT f.id, d.name AS day FROM files f JOIN folders d ON d.id = f.folder_id"
                         " WHERE f.display_name = ?", (f"{day}.md",)).fetchone()
    assert daily is not None and daily["day"] == day                                 # <yyyy>/<mm>/<day>/<day>.md
    text = _text(conn, settings, daily["id"])
    assert "### MN-26: Work logs Phase 2 (Lumi, " in text and "**Tested:** suite passes" in text
    assert "**Work logs Phase 2 (MN-26)**" in _text(conn, settings, setup["app"]["file_id"])
    assert editing.live_log_kind(conn, daily["id"]) == "daily"
    task = tools.get_task(conn, me, "MN-26")[0]
    assert task["log"][0]["title"] == "Work logs Phase 2" and task["steps"] == 1
    got = tools.get_log(conn, me)[0]
    assert got["day"] == day and got["entries"][0]["title"] == "Work logs Phase 2"


def test_a_planned_change_flips(conn, settings, setup):
    tools, me = setup["tools"], setup["me"]
    out = tools.log_change(conn, me, "NW", "Port 7 tagged", old="untagged", new="VLAN 50", undo="untag it",
                           status="planned", refs=["NW-28"], name="Lumi")[0]
    assert "update_log_entry" in out["note"] and out["status"] == "planned"
    with db.lend(conn, L.FEATURE, "log_books") as t:
        F.write_book(conn, settings, t, L.book_for_file(t, setup["net"])["id"], force=True)
    assert "· 🕓 planned · Port 7 tagged" in _text(conn, settings, setup["net"])
    found = tools.find_log_entries(conn, me, status="planned")[0]["entries"]
    assert [e["id"] for e in found] == [out["id"]]
    tools.update_log_entry(conn, me, out["id"], status="done", tested="yes", tested_note="ping ok", name="Lumi")
    with db.lend(conn, L.FEATURE, "log_books") as t:
        F.write_book(conn, settings, t, L.book_for_file(t, setup["net"])["id"], force=True)
    text = _text(conn, settings, setup["net"])
    assert "· ✅ done · Port 7 tagged" in text and "planned → done" in text
    assert tools.find_log_entries(conn, me, status="planned")[0]["count"] == 0


def test_text_saves_are_refused_but_the_daily_fallback_files_an_entry(conn, settings, setup):
    tools, me = setup["tools"], setup["me"]
    tools.log_entry(conn, me, "First", name="Lumi")
    with pytest.raises(editing.EditForbidden, match="live work log"):
        editing.replace_content(conn, settings, setup["net"], b"# overwritten\n", expected=None,
                                actor_id=setup["alice"], via="claude", summary="edit_text")
    with db.lend(conn, L.FEATURE, "log_books") as t:
        day = L.today(t, setup["library"])
        book_row = L.day_book(t, setup["library"], day, create=False)
    current = _text(conn, settings, book_row["file_id"])
    with pytest.raises(editing.EditForbidden):                                       # a change above the end
        editing.replace_content(conn, settings, book_row["file_id"], current.replace("First", "Changed").encode(),
                                expected=None, actor_id=setup["alice"], via="claude", summary="edit_text")
    added = current + "\n### MN-26: from an old session\n- Wrote this as text. **Not tested.**\n"
    editing.replace_content(conn, settings, book_row["file_id"], added.encode(), expected=None,
                            actor_id=setup["alice"], via="claude", summary="edit_text")
    text = _text(conn, settings, book_row["file_id"])
    assert "**MN-26: from an old session**" in text and text.count("Wrote this as text.") == 1
    found = tools.find_log_entries(conn, me, text="Wrote this as text")[0]["entries"][0]
    assert found["refs"] == ["MN-26"] and found["tested"] == "no"


def test_mine_and_everyones(conn, settings, setup):
    tools = setup["tools"]
    tools.log_entry(conn, setup["me"], "Alice's", name="Lumi")
    with db.lend(conn, L.FEATURE, "log_books") as t:                     # someone else's entry on the same day
        L.add_entry(t, title="Someone else's", library_id=setup["library"], who="Rob", user_id=setup["bob"])
    everyone = {e["title"] for e in tools.get_log(conn, setup["me"])[0]["entries"]}
    mine = {e["title"] for e in tools.get_log(conn, setup["me"], mine=True)[0]["entries"]}
    assert everyone == {"Alice's", "Someone else's"} and mine == {"Alice's"}


def test_search_only_and_strangers_are_refused(conn, settings, setup):
    reader = _caller(conn, setup["alice"], "reader", can_edit=False)
    with pytest.raises(Exception, match="only search"):
        setup["tools"].log_entry(conn, reader, "Nope")
    bob = _caller(conn, setup["bob"], "bobs")
    with pytest.raises(Refused):
        setup["tools"].log_entry(conn, bob, "Not his", library=setup["library"])


def test_secrets_are_refused_by_the_tool(conn, settings, setup):
    with pytest.raises(Refused, match="last 5 characters"):
        setup["tools"].log_entry(conn, setup["me"], "Key", text="api_key = sk-ant-" + "x" * 30)


def test_sweep_writes_what_the_batch_held_back(conn, settings, setup):
    tools, me = setup["tools"], setup["me"]
    tools.log_entry(conn, me, "One", refs=["MN-26"], name="Lumi")
    tools.log_entry(conn, me, "Two", refs=["MN-26"], name="Lumi")                    # inside the batch: not written
    app_file = setup["app"]["file_id"]
    assert "**Two (MN-26)**" not in _text(conn, settings, app_file)
    with db.lend(conn, L.FEATURE, "log_books") as t:
        assert F.sweep(conn, settings, t) >= 1
    assert "**Two (MN-26)**" in _text(conn, settings, app_file)


def test_the_drive_shows_live_logs_read_only(conn, settings, setup):
    from mnemerynne import drive
    assert setup["net"] in drive.tasklist_files(conn)
