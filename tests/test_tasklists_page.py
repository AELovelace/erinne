"""The Tasklists page (web/templates/tasklists.html, static/tasklists.js) and the round trips it makes through the
JSON API (web/tasklists.py): the page renders with its hooks, a list is drawn by sections, every one-item change
answers with the item, a stale title edit answers 409 with the item now, a claimed item answers 409 until an
override, someone else's list is 403 to change (when shared read-only) or 404 (when not shared at all)."""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from fakes import FakeEmbedder
from mnemerynne import db, permissions, tasklists_store as S, users
from mnemerynne.ingest import store
from mnemerynne.web.app import Services, create_app

from test_tasklists_format import WORK


def _login(client, name):
    client.post("/login", data={"username": name, "password": "password123"})              # signs the client in


@pytest.fixture
def world(conn, settings):
    """alice owns the Work list (no live file); bob has a list in a library alice may only read, and a private one."""
    db.migrate_all(settings.db_path, settings.embed_dim, only=("search", "assistant", "logs", "automations", "sync",
                                                                "tasks"))
    alice = users.create_user(conn, "alice", "password123")
    bob = users.create_user(conn, "bob", "password123")
    shared = permissions.create_library(conn, "Ops")
    permissions.grant_user(conn, shared, alice)                                              # read-only for alice
    permissions.grant_user(conn, shared, bob, can_write=True)
    shared_file = store.add_file(conn, settings, store.receive(io.BytesIO(b"# ops\n"), "ops.mtl.md", settings),
                                 shared, None)[0]
    private_file = store.add_file(conn, settings, store.receive(io.BytesIO(b"# mine\n"), "bob.mtl.md", settings),
                                  permissions.private_collection_id(conn, bob), None)[0]
    t = S.connection(settings.db_path)
    try:
        work = S.import_text(t, WORK, title="Work", user_id=alice)
        ops = S.import_text(t, "## 🔴 Today\n\n- 🟥 **OP-1 Bob's ops item.**\n", title="Ops", user_id=bob,
                            file_id=shared_file)
        secret = S.import_text(t, "- 🟥 **B-1 Bob's own.**\n", title="Bob", user_id=bob, file_id=private_file)
    finally:
        t.close()
    return {"alice": alice, "bob": bob, "work": work, "ops": ops, "secret": secret}


@pytest.fixture
def app_client(settings, world):
    with TestClient(create_app(settings, Services(llm=None, embedder=FakeEmbedder()))) as c:
        yield c


# ------------------------------------------------------------------- page
def test_page_needs_a_login(app_client):
    r = app_client.get("/tasklists", follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"] == "/login"


def test_page_renders_with_its_parts(app_client):
    _login(app_client, "alice")
    r = app_client.get("/tasklists")
    assert r.status_code == 200
    page = r.text
    # Laid out like Files: the places (side), the tasks (toolbar, breadcrumb, rows), the details (right).
    assert 'class="fm tl"' in page and 'class="fm-side glass" id="tl-side"' in page
    assert 'id="tl-tree"' in page and 'class="fm-toolbar tl-toolbar"' in page and 'id="tl-crumbs"' in page
    assert 'id="tl-list"' in page and 'role="listbox"' in page and 'class="fm-info glass tl-info" id="tl-info"' in page
    assert 'id="tl-btn-tree"' in page                                          # the places drawer on a phone
    assert 'id="tl-new-task"' in page and 'id="tl-new-list"' in page and 'id="tl-search"' in page
    assert 'id="tl-hit-add"' in page and 'id="tl-progress"' in page            # the 🎯 hit list view
    assert 'data-act="source"' in page and 'data-act="export"' in page          # the List ▾ menu
    assert "tasklists.js" in page and "picker.js" in page and "codemirror.min.js" in page
    assert 'id="tl-source-save"' in page and 'id="tl-leave"' in page                  # Source saves; leaving asks
    assert 'id="tl-lists"' not in page and 'id="tl-visual"' not in page        # the old tabs and cards are gone
    for colour in ("🟥", "🟧", "🟨", "⬜", "🔚"):
        assert colour in page                                                  # the colour filter toggles
    assert 'value="critical"' in page                                          # the criticality filter
    assert 'href="/tasklists"' in page                                         # the nav entry


def test_static_script_has_no_native_dialogs(app_client):
    js = app_client.get("/static/tasklists.js")
    assert js.status_code == 200
    for native in ("alert(", "confirm(", "prompt(", "insertAdjacentHTML"):
        assert native not in js.text


# ------------------------------------------------------------------- read
def test_lists_open_and_one_list(app_client, world):
    _login(app_client, "alice")
    lists = {l["title"]: l for l in app_client.get("/api/tasklists").json()["lists"]}
    assert set(lists) == {"Work", "Ops"}                                       # bob's private list stays hidden
    assert lists["Work"]["can_change"] is True and lists["Ops"]["can_change"] is False
    assert lists["Work"]["next_free"] == "W-59" and lists["Work"]["open"]["🟧"] >= 2

    items = app_client.get("/api/tasklists/open", params={"colour": ["🟥"]}).json()["items"]
    assert {i["ref"] for i in items} == {"W-57", "OP-1"} and all(i["list_title"] for i in items)

    one = app_client.get(f"/api/tasklists/{world['work']}").json()
    assert one["can_change"] is True and one["prefix"] == "W"
    w58 = next(i for s in one["sections"] for i in s["items"] if i["ref"] == "W-58")
    assert "<strong>W-58" in w58["html"] and w58["revision"] >= 0
    assert app_client.get(f"/api/tasklists/{world['secret']}").status_code == 404

    text = app_client.get(f"/api/tasklists/{world['work']}/export")
    assert text.status_code == 200 and text.headers["content-type"].startswith("text/markdown")
    assert "W-58" in text.text


# ----------------------------------------------------------------- change
def test_round_trips_answer_with_the_item(app_client, world):
    _login(app_client, "alice")
    base = f"/api/tasklists/{world['work']}"
    item = app_client.post(f"{base}/items/W-58/step", json={"text": "Joseph's laptop joined."}).json()["item"]
    assert item["steps"] == 1 and "Joseph's laptop joined." in item["html"] and "alice" in item["markdown"]
    item = app_client.post(f"{base}/items/W-58/field", json={"key": "owner", "value": "Edith"}).json()["item"]
    assert item["owner"] == "Edith"
    item = app_client.post(f"{base}/items/W-58/field", json={"key": "owner", "value": None}).json()["item"]
    assert item["owner"] is None                                               # empty clears
    item = app_client.post(f"{base}/items/W-58/colour", json={"colour": "🟥"}).json()["item"]
    assert item["colour"] == "🟥"
    item = app_client.post(f"{base}/items/W-58/tick", json={}).json()["item"]
    assert item["done"] is True and item["done_by"] == "alice"
    item = app_client.post(f"{base}/items/W-58/reopen", json={}).json()["item"]
    assert item["done"] is False and item["box"] == "🟥"

    new = app_client.post(f"{base}/items", json={"colour": "🟨", "title": "Order toner"}).json()["item"]
    assert new["ref"] == "W-59" and new["colour"] == "🟨"

    events = app_client.get(f"{base}/events", params={"ref": "W-58"}).json()["events"]
    assert [e["op"] for e in events][:4] == ["reopen", "tick", "recolour", "field"]
    undone = app_client.post(f"{base}/events/{events[0]['id']}/undo").json()["result"]
    assert undone["done"] is True                                              # back to ticked


def test_stale_title_edit_is_409_with_the_item(app_client, world):
    _login(app_client, "alice")
    base = f"/api/tasklists/{world['work']}"
    one = app_client.get(base).json()
    seen = next(i for s in one["sections"] for i in s["items"] if i["ref"] == "W-41")["revision"]
    first = app_client.post(f"{base}/items/W-41/title", json={"title": "Replace the NVR drives", "revision": seen})
    assert first.status_code == 200 and first.json()["item"]["title"].startswith("Replace the NVR drives")
    again = app_client.post(f"{base}/items/W-41/title", json={"title": "Mine instead", "revision": seen})
    assert again.status_code == 409
    detail = again.json()["detail"]
    assert isinstance(detail, dict) and "changed since you read it" in detail["message"]
    assert detail["item"]["ref"] == "W-41" and detail["item"]["revision"] > seen       # "take theirs" has it
    keep = app_client.post(f"{base}/items/W-41/title",                                 # "keep mine"
                           json={"title": "Mine instead", "revision": detail["item"]["revision"]})
    assert keep.status_code == 200 and keep.json()["item"]["title"].startswith("Mine instead")


def test_claimed_item_needs_an_override(app_client, world, settings):
    t = S.connection(settings.db_path)
    try:
        S.claim(t, world["work"], "W-57", agent="work-lumi:sy23")
    finally:
        t.close()
    _login(app_client, "alice")
    base = f"/api/tasklists/{world['work']}"
    one = app_client.get(base).json()
    w57 = next(i for s in one["sections"] for i in s["items"] if i["ref"] == "W-57")
    assert w57["claimed_by"] == "work-lumi:sy23" and w57["claim_ends"]
    refused = app_client.post(f"{base}/items/W-57/colour", json={"colour": "🟧"})
    assert refused.status_code == 409 and isinstance(refused.json()["detail"], str)
    assert "claimed by work-lumi:sy23" in refused.json()["detail"]
    ok = app_client.post(f"{base}/items/W-57/colour", json={"colour": "🟧", "override": "Edith asked"})
    assert ok.status_code == 200 and ok.json()["item"]["colour"] == "🟧"


def test_someone_elses_list(app_client, world):
    _login(app_client, "alice")
    ops = f"/api/tasklists/{world['ops']}"
    assert app_client.get(ops).json()["can_change"] is False                   # she sees it...
    r = app_client.post(f"{ops}/items/OP-1/step", json={"text": "Not mine to write."})
    assert r.status_code == 403 and "not change" in r.json()["detail"]         # ...but can't change it
    assert app_client.post(f"{ops}/items", json={"colour": "🟥", "title": "x"}).status_code == 403
    secret = f"/api/tasklists/{world['secret']}"
    assert app_client.post(f"{secret}/items/B-1/tick", json={}).status_code == 404       # not even seen


# --------------------------------------------------------------- hit list
def test_hit_list_box_round_trip(app_client, world):
    """What the hit-list cards on top of the page call (web/hitlists.py): none yet, add a row, tick it."""
    _login(app_client, "alice")
    first = app_client.get("/api/hitlist").json()
    assert first["exists"] is False and first["counts"]["open"] == 0
    row = app_client.post("/api/hitlist/rows", json={"what": "Call the printer people", "time": "09:00"}).json()["id"]
    now = app_client.get("/api/hitlist").json()
    assert now["exists"] is True and now["counts"]["open"] == 1
    rows = [r for g in now["groups"] for r in g["rows"]]
    assert [r["id"] for r in rows] == [row] and "printer" in rows[0]["what_html"]
    assert app_client.patch(f"/api/hitlist/rows/{row}", json={"done": True}).status_code == 200
    assert app_client.get("/api/hitlist").json()["counts"]["done"] == 1


# ------------------------------------------------------------- round 2
def _item(client, base, ref):
    one = client.get(base).json()
    return next(i for s in one["sections"] for i in s["items"] if i["ref"] == ref)


def test_source_save_merges_and_reports(app_client, world):
    _login(app_client, "alice")
    base = f"/api/tasklists/{world['work']}"
    loaded = app_client.get(f"{base}/export").text
    mine = loaded.replace("Register the phone numbers.", "Register the phone numbers today.")
    mine = mine.replace("## 🟢 When there's time\n", "## 🟢 When there's time\n\n- ⬜ **W-60 A new one from Source.**\n")
    mine = mine.replace("Waiting on the order.", "Waiting on the order (mine).")
    # Someone else changes W-41 meanwhile: Source's W-41 edit is a conflict, theirs is kept.
    app_client.post(f"{base}/items/W-41/step", json={"text": "Theirs meanwhile."})
    r = app_client.put(f"{base}/source", json={"base": loaded, "text": mine})
    assert r.status_code == 200, r.text
    out = r.json()
    assert "W-09" in out["changed"] and "W-60" in out["added"]
    assert [c["ref"] for c in out["conflicts"]] == ["W-41"] and out["conflicts"][0]["why"]
    assert "today." in out["text"] and "Theirs meanwhile." in out["text"] and "(mine)" not in out["text"]
    assert _item(app_client, base, "W-60")["title"].startswith("A new one from Source")

    twice = out["text"] + "\n- 🟥 **W-60 Twice.**\n"
    refused = app_client.put(f"{base}/source", json={"base": out["text"], "text": twice})
    assert refused.status_code == 400 and "used twice" in refused.json()["detail"]
    ops = f"/api/tasklists/{world['ops']}"
    assert app_client.put(f"{ops}/source", json={"base": "", "text": ""}).status_code == 403


def test_move_within_and_between_sections(app_client, world):
    _login(app_client, "alice")
    base = f"/api/tasklists/{world['work']}"
    one = app_client.get(base).json()
    week = next(s for s in one["sections"] if s["colour"] == "🟧")
    today = next(s for s in one["sections"] if s["colour"] == "🟥")
    refs = [i["ref"] for i in week["items"]]
    last = refs[-1]
    item = app_client.post(f"{base}/items/{last}/move", json={"section_id": week["id"], "position": 0}).json()["item"]
    assert item["ref"] == last and "claimed_by" in item
    week_now = next(s for s in app_client.get(base).json()["sections"] if s["id"] == week["id"])
    assert [i["ref"] for i in week_now["items"]][0] == last                     # Alt+↑ / drag within a section
    moved = app_client.post(f"{base}/items/W-58/move", json={"section_id": today["id"], "position": 0}).json()["item"]
    assert moved["colour"] == "🟥"                                              # into 🔴 Today: it takes 🟥


def test_health_new_list_and_undo_item(app_client, world, conn):
    _login(app_client, "alice")
    base = f"/api/tasklists/{world['work']}"
    health = app_client.get(f"{base}/health").json()["health"]
    assert isinstance(health, list) and all({"kind", "text"} <= set(h) for h in health)
    assert any(h["kind"] == "missing_parent" and h["ref"] == "W-41" for h in health)   # parent T-41 isn't here

    made = app_client.post("/api/tasklists", json={"title": "Printers", "prefix": "PR"})
    assert made.status_code == 200 and made.json()["file_id"] is None
    lst = app_client.get(f"/api/tasklists/{made.json()['id']}").json()
    assert lst["prefix"] == "PR" and lst["can_change"] is True
    assert app_client.post("/api/tasklists", json={"title": "Again", "prefix": "PR"}).status_code == 409
    assert app_client.post("/api/tasklists", json={"title": "Bad", "prefix": "pr"}).status_code == 422
    ops_library = conn.execute("SELECT id FROM collections WHERE name = 'Ops'").fetchone()[0]
    assert app_client.post("/api/tasklists", json={"title": "Ops 2", "prefix": "OPX",
                                                   "collection_id": ops_library}).status_code == 403

    app_client.post(f"{base}/items/W-58/field", json={"key": "board", "value": "w-58-set-up-three-computers"})
    events = app_client.get(f"{base}/events", params={"ref": "W-58"}).json()["events"]
    undone = app_client.post(f"{base}/events/{events[0]['id']}/undo").json()
    assert undone["item"]["board"] is None and "html" in undone["item"] and "claimed_by" in undone["item"]


def test_rename_a_list(app_client, world, conn, settings):
    _login(app_client, "alice")
    base = f"/api/tasklists/{world['work']}"
    r = app_client.patch(base, json={"title": "Work list", "rename_file": True})     # no live file: title only
    assert r.status_code == 200 and r.json()["title"] == "Work list" and r.json()["file_name"] is None
    assert app_client.get(base).json()["title"] == "Work list"
    assert "# Work list" in app_client.get(f"{base}/export").text
    assert app_client.get(f"{base}/events").json()["events"][0]["op"] == "rename"
    assert app_client.patch(base, json={"title": "a/b"}).status_code == 400
    assert app_client.patch(base, json={"title": ""}).status_code == 422
    assert app_client.patch(f"/api/tasklists/{world['ops']}", json={"title": "Mine"}).status_code == 403   # read-only
    assert app_client.patch(f"/api/tasklists/{world['secret']}", json={"title": "Mine"}).status_code == 404

    # bob renames his own live list and its file: same file ID, new name, the file's text written through
    _login(app_client, "bob")
    t = S.connection(settings.db_path)
    try:
        file_id = S.get_list(t, world["secret"])["file_id"]
    finally:
        t.close()
    r = app_client.patch(f"/api/tasklists/{world['secret']}", json={"title": "Bob's list", "rename_file": True})
    assert r.status_code == 200 and r.json()["file_name"] == "Bob's list.mtl.md"
    assert conn.execute("SELECT display_name FROM files WHERE id = ?", (file_id,)).fetchone()[0] == "Bob's list.mtl.md"
    assert app_client.patch(f"/api/tasklists/{world['secret']}",
                            json={"title": "Bob's list", "rename_file": True}).json()["file_name"] is None   # already so


def test_page_has_a_rename_action(app_client):
    _login(app_client, "alice")
    html = app_client.get("/tasklists").text
    assert 'data-act="rename"' in html and 'id="tl-rename-list"' in html
    js = app_client.get("/static/tasklists.js").text
    assert 'call("PATCH", "/api/tasklists/" + id' in js


# ---------------------------------------------------- Atera sync switch (admins)
def test_admins_switch_a_lists_atera_sync_and_others_cant(app_client, world, conn, settings):
    _login(app_client, "alice")                                                             # not an admin
    r = app_client.post(f"/api/tasklists/{world['work']}/atera", json={"mode": "auto"})
    assert r.status_code == 403
    users.create_user(conn, "boss", "password123", role="admin")
    app_client.post("/logout")
    _login(app_client, "boss")
    page = app_client.get("/tasklists").text
    assert 'data-act="atera-auto"' in page and 'data-act="atera-off"' in page               # the menu entries
    t = S.connection(settings.db_path)
    try:
        r = S.set_atera(t, world["work"], "auto", who="Edith")                                # the store directly
        assert r == {"id": world["work"], "atera": "auto", "old_atera": "off"}
        assert S.get_list(t, world["work"])["atera"] == "auto"
        with pytest.raises(S.StoreError):
            S.set_atera(t, world["work"], "sometimes", who="Edith")
        S.set_atera(t, world["work"], "off", who="Edith")
    finally:
        t.close()
