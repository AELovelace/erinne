"""The Logs page (web/templates/logs.html, static/logs.js) and its JSON API (web/worklogs.py, MN-26): the page renders
with its hooks and sits in the menu after Tasklists, a day is drawn by topic, adding an entry or a change files it in
every right place, "my work logs" vs everyone's, flips and corrections (409 when stale), undo, Health, a task's Log
section, a reader who can't write gets 403, and only an admin sets where daily logs go."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from fakes import FakeEmbedder
from mnemerynne import db, fs, permissions, tasklists_store as TS, users, worklogs_store as L
from mnemerynne.web.app import Services, create_app

from test_worklogs_format import CHANGE


def _login(client, name):
    client.post("/login", data={"username": name, "password": "password123"})              # signs the client in


@pytest.fixture
def world(conn, settings):
    """IT-OPS: alice (admin) and bob write it, carol only reads it. Daily logs in IT-OPS/Daily Work Logs; an app log
    for MN and a change log for NW, both without files yet (so only alice, who made them, sees them)."""
    db.migrate_all(settings.db_path, settings.embed_dim, only=("search", "assistant", "logs", "automations", "sync",
                                                                "tasks"))
    alice = users.create_user(conn, "alice", "password123", role="admin")
    bob = users.create_user(conn, "bob", "password123")
    carol = users.create_user(conn, "carol", "password123")
    ops = permissions.create_library(conn, "IT-OPS")
    permissions.grant_user(conn, ops, alice, can_write=True)
    permissions.grant_user(conn, ops, bob, can_write=True)
    permissions.grant_user(conn, ops, carol)
    daily = fs.ensure_path(conn, ops, None, ["Work Logs", "Daily Work Logs"], alice)
    t = L.connection(settings.db_path)
    try:
        TS.import_text(t, "# MN\n## 🟠 This week\n- 🟧 **MN-26 Work logs.**\n", title="MN", user_id=alice)
        L.set_side(t, ops, daily_folder_id=daily)
        app = L.create_log(t, kind="app", title="Mnemerynne", library_id=ops, prefixes=["MN"], who="Lumi",
                           user_id=alice)
        net = L.import_text(t, CHANGE, kind="change", title="000 - NETWORK CHANGE LOG", library_id=ops,
                            prefixes=["NW"], user_id=alice)
    finally:
        t.close()
    return {"alice": alice, "bob": bob, "carol": carol, "ops": ops, "daily": daily, "app": app, "net": net}


@pytest.fixture
def app_client(settings, world):
    with TestClient(create_app(settings, Services(llm=None, embedder=FakeEmbedder()))) as c:
        yield c


def test_page_renders_and_is_in_the_menu(app_client):
    r = app_client.get("/logs", follow_redirects=False)
    assert r.status_code in (302, 303)
    _login(app_client, "alice")
    page = app_client.get("/logs").text
    assert 'id="lg"' in page and "logs.js" in page and 'id="lg-mine"' in page and 'data-admin="yes"' in page
    assert page.index('href="/tasklists"') < page.index('href="/logs"')                 # right after Tasklists


def test_add_an_entry_and_read_the_day(app_client, world):
    _login(app_client, "alice")
    places = app_client.get("/api/logs").json()
    assert [s["name"] for s in places["sides"]] == ["IT-OPS"] and places["sides"][0]["can_write"]
    made = app_client.post("/api/logs/entries", json={"title": "Phase 3 page", "text": "The **Logs** page.",
                                                      "refs": ["MN-26"], "tested": "yes",
                                                      "tested_note": "browser preview"}).json()
    assert {p["kind"] for p in made["placements"]} == {"daily", "app"}
    assert made["refs"][0] == {"ref": "MN-26", "title": "Work logs.", "colour": "🟧", "done": False, "known": True} \
        or made["refs"][0]["ref"] == "MN-26"
    day = app_client.get("/api/logs/day").json()
    assert day["can_write"] and day["entries"][0]["topic"].startswith("MN-26: Phase 3 page")
    assert "<strong>Logs</strong>" in day["entries"][0]["html"]
    assert app_client.get(f"/api/logs/book/{world['app']}").json()["entries"][0]["title"] == "Phase 3 page"
    assert app_client.get("/api/logs/ref/MN-26").json()["entries"][0]["id"] == made["id"]   # the task's Log


def test_mine_vs_everyone(app_client, world):
    _login(app_client, "alice")
    app_client.post("/api/logs/entries", json={"title": "Alice's"})
    _login(app_client, "bob")
    app_client.post("/api/logs/entries", json={"title": "Bob's"})
    everyone = {e["title"] for e in app_client.get("/api/logs/day").json()["entries"]}
    mine = [e["title"] for e in app_client.get("/api/logs/day?mine=true").json()["entries"]]
    assert everyone == {"Alice's", "Bob's"} and mine == ["Bob's"]


def test_a_change_flips_corrects_and_undoes(app_client, world):
    _login(app_client, "alice")
    made = app_client.post("/api/logs/entries", json={"title": "Port 7", "system_id": world["net"], "status": "planned",
                                                      "old": "untagged", "new": "VLAN 50", "refs": ["NW-28"]}).json()
    assert made["change"]["status"] == "planned"
    assert [e["id"] for e in app_client.get("/api/logs/find?view=planned").json()["entries"]] == [made["id"]]
    out = app_client.patch(f"/api/logs/entry/{made['id']}", json={"status": "done"}).json()
    assert out["change"]["status"] == "done" and out["history"][0]["op"] == "status"
    stale = app_client.patch(f"/api/logs/entry/{made['id']}", json={"title": "Port 7 tagged",
                                                                     "revision": made["revision"]})
    assert stale.status_code == 409 and stale.json()["detail"]["entry"]["status"] == "done"
    undo = app_client.post(f"/api/logs/events/{out['history'][0]['id']}/undo")
    assert undo.status_code == 200 and undo.json()["change"]["status"] == "planned"


def test_readers_cant_write_and_strangers_cant_see(app_client, world, conn):
    _login(app_client, "alice")
    made = app_client.post("/api/logs/entries", json={"title": "Alice's"}).json()
    _login(app_client, "carol")
    assert app_client.get("/api/logs/day").json()["can_write"] is False
    assert app_client.post("/api/logs/entries", json={"title": "Carol's"}).status_code == 403
    assert app_client.patch(f"/api/logs/entry/{made['id']}", json={"add_text": "x"}).status_code == 403
    users.create_user(conn, "dave", "password123")
    _login(app_client, "dave")
    assert app_client.get("/api/logs").json()["sides"] == []
    assert app_client.get(f"/api/logs/entry/{made['id']}").status_code == 404


def test_health_and_settings(app_client, world):
    _login(app_client, "bob")
    app_client.post("/api/logs/entries", json={"title": "No tested said"})
    problems = app_client.get("/api/logs/health").json()["problems"]
    assert any(p["kind"] == "tested-unset" for p in problems)
    assert app_client.put("/api/logs/sides", json={"library_id": world["ops"],
                                                   "daily_folder_id": world["daily"]}).status_code == 403
    _login(app_client, "alice")
    assert app_client.put("/api/logs/sides", json={"library_id": world["ops"],
                                                   "daily_folder_id": world["daily"]}).status_code == 200


def test_secrets_refused_on_the_page(app_client, world):
    _login(app_client, "alice")
    r = app_client.post("/api/logs/entries", json={"title": "x", "text": "password: correcthorsebattery"})
    assert r.status_code == 400 and "last 5 characters" in r.json()["detail"]
