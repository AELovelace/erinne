"""The connector's task tools (mcp_server.Tools): lists by permission, one-item changes, the next free ID, claims
with guard rails, stamps with the agent's own name, and no editing for a search-only connection."""

from __future__ import annotations

import io

import pytest

from fakes import FakeDirectory, FakeEmbedder
from mnemerynne import api_tokens, db, permissions, tasklists_store as S, users
from mnemerynne.ingest import store
from mnemerynne.mcp_server import Refused, Tools

from test_tasklists_format import WORK


@pytest.fixture
def setup(conn, settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("search", "assistant", "logs", "automations", "sync",
                                                                "tasks"))
    alice = users.create_user(conn, "alice", "password123")
    bob = users.create_user(conn, "bob", "password123")
    t = S.connection(settings.db_path)
    own = S.import_text(t, WORK, title="Work", user_id=alice)                  # no live file: alice's own
    bobs_file = store.add_file(conn, settings, store.receive(io.BytesIO(b"# list\n"), "bob.mtl.md", settings),
                               permissions.private_collection_id(conn, bob), None)[0]
    bobs = S.import_text(t, "- 🟥 **B-1 Bob's.**\n", title="Bob", user_id=bob, file_id=bobs_file)
    t.close()
    tools = Tools(settings, lambda: FakeEmbedder(), lambda: FakeDirectory({}, groups=[]))
    return {"tools": tools, "alice": alice, "bob": bob, "own": own, "bobs": bobs}


def _caller(conn, user_id, name="laptop", can_edit=True):
    return api_tokens.verify(conn, api_tokens.create(conn, user_id, name, can_edit=can_edit)[1])


def test_lists_and_items_by_permission(conn, setup):
    tools, me = setup["tools"], _caller(conn, setup["alice"])
    lists = tools.list_tasklists(conn, me)[0]["lists"]
    assert [(l["title"], l["next_free"]) for l in lists] == [("Work", "W-59")]          # not bob's
    items = tools.list_tasks(conn, me)[0]["items"]
    assert items[0]["ref"] == "W-57" and items[0]["list"] == "Work" and "markdown" not in items[0]
    assert [i["ref"] for i in tools.list_tasks(conn, me, colours=["🟧"])[0]["items"]] == ["W-58", "W-41", "TS-00a"]
    got = tools.get_task(conn, me, "w-58")[0]
    assert got["title"] == "Set up three computers" and got["list"]["title"] == "Work"
    assert got["history"] == []                                         # only the list's import so far
    with pytest.raises(Refused) as exc:
        tools.get_task(conn, me, "B-1")
    assert exc.value.code == "not_found"
    assert tools.get_task(conn, me, "ts-00A")[0]["ref"] == "TS-00a"


def test_changes_one_item_at_a_time(conn, setup):
    tools, me = setup["tools"], _caller(conn, setup["alice"])
    out = tools.add_step(conn, me, "W-58", "Joseph's laptop joined.", name="Lumi", for_whom="Edith")[0]
    assert out["steps"] == 1 and ", Lumi, for Edith)*" in out["markdown"]
    out = tools.update_task(conn, me, "W-58", colour="🟥", fields={"criticality": "High", "waiting": "Rob"})[0]
    assert (out["colour"], out["criticality"], out["waiting"]) == ("🟥", "high", "Rob")
    out = tools.add_task(conn, me, setup["own"], "Order toner", colour="🟨", name="Lumi")[0]
    assert out["ref"] == "W-59" and "next free" in out["note"]
    out = tools.tick_task(conn, me, "W-41", closing_step="Drives installed.")[0]
    assert out["done"] and "parent is T-41" in out["note"]
    assert tools.reopen_task(conn, me, "W-41")[0]["box"] == "🟧"
    text = tools.export_tasklist(conn, me, setup["own"])[0]["text"]
    assert "**W-59 Order toner.**" in text and "*(done" not in text.split("**W-41")[1].split("\n")[0]
    stamped = tools.get_task(conn, me, "W-59")[0]["history"][0]["who"]
    assert stamped == "Lumi"
    unnamed = tools.add_step(conn, me, "W-59", "No name given.")[0]
    assert ", laptop #" in unnamed["markdown"]                           # the agent label signs it


def test_claims_guard_other_agents(conn, setup):
    tools, me = setup["tools"], _caller(conn, setup["alice"])
    tools.claim_task(conn, me, "W-58", plan="laptops", agent="work-lumi:pc")
    with pytest.raises(Refused) as exc:
        tools.claim_task(conn, me, "W-58", agent="work-lumi:other")
    assert exc.value.code == "conflict"
    tools.add_step(conn, me, "W-58", "From another session.", agent="work-lumi:other")    # recorded, allowed
    with pytest.raises(Refused, match="override"):
        tools.tick_task(conn, me, "W-58", agent="work-lumi:other")
    assert tools.tick_task(conn, me, "W-58", agent="work-lumi:other", override="Edith confirmed")[0]["done"]
    assert tools.get_task(conn, me, "W-58")[0]["claim"]["agent"] == "work-lumi:pc"


def test_search_only_connections_and_other_peoples_lists_are_refused(conn, setup):
    tools = setup["tools"]
    reader = _caller(conn, setup["alice"], "reader", can_edit=False)
    with pytest.raises(Exception, match="only search"):
        tools.add_step(conn, reader, "W-58", "x")
    bob = _caller(conn, setup["bob"])
    with pytest.raises(Refused):
        tools.add_task(conn, bob, setup["own"], "Sneaky")
    with pytest.raises(Refused):
        tools.update_task(conn, _caller(conn, setup["alice"]), "W-58")     # nothing to change


def test_hit_list_tools(conn, setup):
    tools, me = setup["tools"], _caller(conn, setup["alice"])
    assert tools.get_hit_list(conn, me, "2026-12-01")[0]["exists"] is False
    added = tools.add_to_hit_list(conn, me, "**Laptops** (W-58)", day="2026-12-01", time="1 h")[0]
    assert added["refs"] == ["W-58"]
    got = tools.get_hit_list(conn, me, "2026-12-01")[0]
    assert got["counts"]["open"] == 1 and got["groups"][0]["rows"][0]["items"][0]["ref"] == "W-58"
    tools.tick_task(conn, me, "W-58")
    assert tools.get_hit_list(conn, me, "2026-12-01")[0]["counts"] == {"open": 0, "done": 1, "red": 0}
    bob = _caller(conn, setup["bob"])
    with pytest.raises(Refused):
        tools.update_hit_list(conn, bob, added["row_id"], done=True)      # someone else's row
    assert tools.get_hit_list(conn, bob, "2026-12-01")[0]["exists"] is False


def test_lumis_make_and_import_lists(conn, setup, settings):
    tools, me = setup["tools"], _caller(conn, setup["alice"])
    made = tools.create_tasklist(conn, me, "MailWatch master tasklist", "mw")[0]
    assert made["prefix"] == "MW" and made["next_free"] == "MW-01"
    assert tools.add_task(conn, me, made["list_id"], "Decide D1-D5", colour="🟧")[0]["ref"] == "MW-01"
    with pytest.raises(Refused) as exc:
        tools.create_tasklist(conn, me, "Again", "MW")
    assert exc.value.code == "conflict"
    # A list someone wrote as a plain file becomes live in place
    plain = tools.create_file(conn, me, "000 - PRINTERS MASTER TASKLIST.md",
                              content="# Printers\n\n## 🟠 This week\n\n- 🟧 **PR-01 Toner.** *(added 2026-12-01)*\n")[0]
    checked = tools.import_tasklist(conn, me, plain["file_id"], dry_run=True)[0]
    assert checked["dry_run"] and checked["items"] == 1
    live = tools.import_tasklist(conn, me, plain["file_id"])[0]
    assert live["prefix"] == "PR" and live["next_free"] == "PR-02" and live["file"].endswith(".mtl.md")
    assert tools.import_tasklist(conn, me, plain["file_id"])[0]["status"] == "already live"
    assert tools.add_step(conn, me, "PR-01", "Ordered.")[0]["steps"] == 1
    broken = tools.create_file(conn, me, "dup.md", content="- 🟥 **X-1 A.**\n- 🟧 **X-1 B.**\n")[0]
    with pytest.raises(Refused, match="used twice"):
        tools.import_tasklist(conn, me, broken["file_id"])


def test_rename_tasklist(conn, setup):
    tools, me = setup["tools"], _caller(conn, setup["alice"])
    made = tools.create_tasklist(conn, me, "000 - MAILWATCH MASTER TASKLIST", "MW")[0]
    out, touched = tools.rename_tasklist(conn, me, made["list_id"], "MAILWATCH MASTER TASKLIST", rename_file=True,
                                         name="Lumi")
    assert out["title"] == "MAILWATCH MASTER TASKLIST" and out["old_title"] == "000 - MAILWATCH MASTER TASKLIST"
    assert out["file_name"] == "MAILWATCH MASTER TASKLIST.mtl.md" and touched == [made["file_id"]]
    assert conn.execute("SELECT display_name FROM files WHERE id = ?", (made["file_id"],)).fetchone()[0] \
        == "MAILWATCH MASTER TASKLIST.mtl.md"
    text = tools.export_tasklist(conn, me, made["list_id"])[0]["text"]
    assert "# MAILWATCH MASTER TASKLIST\n" in text and "000 -" not in text
    assert [l["title"] for l in tools.list_tasklists(conn, me)[0]["lists"] if l["id"] == made["list_id"]] \
        == ["MAILWATCH MASTER TASKLIST"]
    with pytest.raises(Refused) as exc:
        tools.rename_tasklist(conn, me, setup["bobs"], "Mine")              # not one she can see
    assert exc.value.code == "not_found"
    with pytest.raises(Refused):
        tools.rename_tasklist(conn, me, made["list_id"], "a/b")
    search_only = _caller(conn, setup["alice"], "phone", can_edit=False)
    with pytest.raises(Exception, match="only search"):
        tools.rename_tasklist(conn, search_only, made["list_id"], "Nope")
