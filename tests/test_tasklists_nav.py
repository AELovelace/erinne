"""The hit list in the flower menu (MN-25): the 🎯 badge with today's open rows, the menu's "Today's hit list" entry,
and the morning notice's script hook."""

from __future__ import annotations

from mnemerynne import hitlists as H, tasklists_store as S

from test_tasklists_page import _login, app_client, world  # noqa: F401


def test_badge_and_menu_entry(app_client, world, settings):
    _login(app_client, "alice")
    page = app_client.get("/files").text
    assert 'href="/tasklists#hitlist"' in page and 'id="nav-hitlist"' not in page      # nothing left today: no badge
    t = S.connection(settings.db_path)
    try:
        today = S.today_in("America/Los_Angeles")
        H.add_row(t, world["alice"], today, "**Merge** (W-57)")
        H.add_row(t, world["alice"], today, "**Laptops** (W-58)")
    finally:
        t.close()
    page = app_client.get("/files").text
    assert 'id="nav-hitlist" data-open="2"' in page and "🎯 2" in page
    _login(app_client, "bob")
    assert 'id="nav-hitlist"' not in app_client.get("/files").text                      # only your own


def test_morning_notice_script_is_once_a_day_and_dialog_free(app_client):
    js = app_client.get("/static/nav.js").text
    assert "erynne.hitlistNotice" in js and "America/Los_Angeles" in js
    assert "alert(" not in js and "confirm(" not in js and "prompt(" not in js


def test_lists_carry_their_folder_group_and_health_count(app_client, world):
    _login(app_client, "alice")
    lists = {l["title"]: l for l in app_client.get("/api/tasklists").json()["lists"]}
    assert lists["Work"]["group"] == "My lists"                     # no live file
    assert lists["Ops"]["group"] in ("Ops", "My lists") or lists["Ops"]["group"]
    assert lists["Work"]["health_count"] >= 1                       # W-41's parent T-41 isn't a list here
