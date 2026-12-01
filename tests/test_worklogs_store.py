"""Work logs in tasks.db (mnemerynne/worklogs_store.py, MN-26): logs read in and written out unchanged, one call
files an entry in every right place, the Pacific day, adds from many writers at once, flips, undo, the secrets
check, "my work logs" vs everyone's, and Health."""

from __future__ import annotations

import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from mnemerynne import db, tasklists_store as TS, worklogs_store as L

from test_tasklists_format import WORK
from test_worklogs_format import APP, CHANGE, DAILY

IT_OPS = 7


@pytest.fixture
def tconn(settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("tasks",))
    conn = L.connection(settings.db_path)
    yield conn
    conn.close()


@pytest.fixture
def logs(tconn):
    """A work list (W-) plus a Mnemerynne app log (MN) and a Network change log (NW)."""
    TS.import_text(tconn, WORK, title="Work")
    TS.import_text(tconn, "# MN\n## 🟠 This week\n- 🟧 **MN-26 Work logs.**\n- 🟧 **MN-25 Tasklists.**\n", title="MN")
    app = L.import_text(tconn, APP, kind="app", title="000 - MNEMERYNNE WORK LOG", file_id=7430,
                        library_id=IT_OPS, prefixes=["MN"], aliases=["Erynne"])
    change = L.import_text(tconn, CHANGE, kind="change", title="000 - NETWORK CHANGE LOG", file_id=7513,
                           library_id=IT_OPS, prefixes=["NW"])
    return {"app": app, "change": change}


def test_import_export_is_exact(tconn, logs):
    assert L.export(tconn, logs["app"]) == APP
    assert L.export(tconn, logs["change"]) == CHANGE
    day = L.import_text(tconn, DAILY, kind="daily", title="2026-12-01.md", file_id=7627, library_id=IT_OPS)
    assert L.export(tconn, day) == DAILY
    found = L.entries(tconn, book_id=logs["change"], newest_first=False)
    assert [e["change"]["status"] for e in found] == ["temporary", "done"]
    assert found[0]["at"] == "2026-11-30T19:33:00Z" and found[0]["who"].startswith("Edith")
    mn = L.entries(tconn, ref="MN-26")
    assert len(mn) == 1 and mn[0]["day"] == "2026-12-01" and mn[0]["via"] == "import"
    topic = L.entries(tconn, book_id=day, ref="MN-25")
    assert len(topic) == 2 and topic[0]["who"] == "Lumi"                # just the name (MN-26 feedback)
    assert topic[0]["who_note"] == "Lumi, Edith asked, ~15:40–16:07Z"       # the phrase as written, kept


def test_one_call_files_everywhere(tconn, logs):
    now = datetime(2026, 12, 2, 3, 30, tzinfo=timezone.utc)                       # 19:30 PST on 2026-12-01
    made = L.add_entry(tconn, title="Work logs Phase 1", text="Store and format.", library_id=IT_OPS,
                       refs=["mn-26"], tested="yes", tested_note="suite passes", links=["abc1234"], who="Lumi",
                       user_id=3, now=now)
    assert made["day"] == "2026-12-01"                                            # Edith's Pacific date, not UTC's
    kinds = sorted(p["kind"] for p in made["placements"])
    assert kinds == ["app", "daily"]
    app_text = L.export(tconn, logs["app"])
    assert app_text.split("\n")[8].startswith("- **Work logs Phase 1 (MN-26)** (")   # top of ## 2026-12-01
    daily = L.day_book(tconn, IT_OPS, "2026-12-01", create=False)
    text = L.export(tconn, daily["id"])
    assert text.startswith("# Work Log: Tuesday, 2026-12-01\n\n## ✅ Done\n\n### MN-26: Work logs Phase 1 (Lumi, ")
    assert "- **Work logs Phase 1** (" in text and "  - **Tested:** suite passes" in text
    assert "## 📌 To do\n\n- Still open from today's work: **MN-26** Work logs." in text
    second = L.add_entry(tconn, title="Write-through", library_id=IT_OPS, refs=["MN-26"], who="Edith", by_edith=True,
                         daily=True, apps=[], now=now)
    text = L.export(tconn, daily["id"])
    assert text.count("### MN-26") == 1 and "(Lumi, Edith, " in text
    assert "- **Write-through** (03:30Z, Edith)" in text                     # who already says Edith: no *(Edith)* twice
    assert second["id"] != made["id"]


def test_change_planned_then_flipped(tconn, logs):
    made = L.add_entry(tconn, title="VLAN 50 tagged on port 7", library_id=IT_OPS, refs=["W-58"], who="Lumi",
                       change={"system": "NW", "status": "planned", "old": "untagged", "new": "tagged 50",
                               "undo": "untag it", "why": "cameras"})
    text = L.export(tconn, logs["change"])
    assert "## Entries\n\n### " in text and "· 🕓 planned · VLAN 50 tagged on port 7 (Lumi; W-58)" in text
    assert "- **Undo:** untag it\n\n### 2026-11-30 ~19:33Z" in text              # a blank line before the next entry
    assert text.index("VLAN 50") < text.index("Hotel UXG")                       # newest first
    assert sorted(p["kind"] for p in made["placements"]) == ["change", "daily"]
    flipped = L.update_entry(tconn, made["id"], status="done", who="Lumi", tested="yes", tested_note="ping ok")
    text = L.export(tconn, logs["change"])
    assert "· ✅ done · VLAN 50" in text and "- **Status:** planned → done" in text and "**Tested:** ping ok" in text
    assert flipped["change"]["live_at"]
    imported = L.entries(tconn, book_id=logs["change"], status="temporary")[0]
    L.update_entry(tconn, imported["id"], status="undone", who="Edith")
    text = L.export(tconn, logs["change"])
    assert "### 2026-11-30 ~19:33Z · ↩️ undone · Hotel UXG" in text and "- **Status:** temporary → undone" in text


def test_adds_from_many_writers_never_lose_an_entry(tconn, settings, logs):
    errors, made = [], []

    def add(n):
        conn = L.connection(settings.db_path)
        try:
            made.append(L.add_entry(conn, title=f"Thing {n}", library_id=IT_OPS, refs=["MN-25"], who=f"Lumi {n}")["id"])
        except Exception as exc:                                                 # pragma: no cover - the failure
            errors.append(exc)
        finally:
            conn.close()
    threads = [threading.Thread(target=add, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(set(made)) == 10
    day = L.day_book(tconn, IT_OPS, L.today(tconn, IT_OPS), create=False)
    text = L.export(tconn, day["id"])
    assert all(f"**Thing {n}**" in text for n in range(10)) and text.count("### MN-25") == 1
    assert sum(f"**Thing {n} (MN-25)**" in L.export(tconn, logs["app"]) for n in range(10)) == 10


def test_back_filling_needs_a_reason(tconn, logs):
    with pytest.raises(L.StoreError, match="say why"):
        L.add_entry(tconn, title="Late", library_id=IT_OPS, who="Lumi", day="2026-11-01")
    made = L.add_entry(tconn, title="Late", library_id=IT_OPS, who="Lumi", day="2026-11-01",
                       day_reason="forgot to log it")
    assert made["day"] == "2026-11-01"
    assert "forgot to log it" in L.events(tconn, entry_id=made["id"])[0]["summary"]
    with pytest.raises(L.StoreError):
        L.add_entry(tconn, title="Future", library_id=IT_OPS, who="Lumi", day="2999-01-01", day_reason="x")


@pytest.mark.parametrize("text", ["password: hunter2hunter2", "key ghp_" + "a" * 36, "AKIAABCDEFGHIJKLMNOP",
                                  "-----BEGIN RSA PRIVATE KEY-----", "api key = sk-ant-" + "b" * 30])
def test_secrets_are_refused(tconn, logs, text):
    with pytest.raises(L.SecretError, match="last 5 characters"):
        L.add_entry(tconn, title="Oops", text=text, library_id=IT_OPS, who="Lumi")


@pytest.mark.parametrize("text", ["password set (Edith)", "the password is stored in Vaultwarden", "key …d6:8b",
                                  "token: …b1c6ee3", "secret not recorded here"])
def test_harmless_mentions_are_fine(tconn, logs, text):
    L.add_entry(tconn, title="Fine", text=text, library_id=IT_OPS, who="Lumi")


def test_undo_an_add_and_a_change(tconn, logs):
    before_app = L.export(tconn, logs["app"])
    made = L.add_entry(tconn, title="Mistake", library_id=IT_OPS, refs=["MN-26"], who="Lumi")
    day = L.day_book(tconn, IT_OPS, made["day"], create=False)
    add_event = L.events(tconn, entry_id=made["id"])[0]["id"]
    L.update_entry(tconn, made["id"], add_text="one more line", who="Lumi")
    with pytest.raises(L.StoreError, match="later change first"):
        L.undo(tconn, add_event, who="Edith")
    L.undo(tconn, L.events(tconn, entry_id=made["id"])[0]["id"], who="Edith")
    assert "one more line" not in L.export(tconn, day["id"])
    assert L.undo(tconn, add_event, who="Edith") == {"entry_id": made["id"], "removed": True}
    assert L.export(tconn, logs["app"]) == before_app
    assert "### MN-26" not in L.export(tconn, day["id"])
    imported = L.entries(tconn, book_id=logs["app"], ref="MN-24")[0]
    L.update_entry(tconn, imported["id"], tested="partly", tested_note="box not checked", who="Lumi")
    L.undo(tconn, L.events(tconn, entry_id=imported["id"])[0]["id"], who="Edith")
    assert L.export(tconn, logs["app"]) == before_app


def test_stale_correct_and_strike(tconn, logs):
    made = L.add_entry(tconn, title="Typo", text="teh text", library_id=IT_OPS, who="Lumi")
    L.update_entry(tconn, made["id"], add_text="later note", who="Edith")
    with pytest.raises(L.Stale):
        L.update_entry(tconn, made["id"], text="the text", who="Lumi", revision=made["revision"])
    fixed = L.update_entry(tconn, made["id"], text="the text", who="Lumi", revision=made["revision"] + 1)
    assert fixed["body"] == "the text"
    struck = L.update_entry(tconn, made["id"], strike="filed twice", who="Lumi")
    day = L.day_book(tconn, IT_OPS, made["day"], create=False)
    assert struck["struck"] and "~~**Typo**" in L.export(tconn, day["id"])


def test_mine_vs_everyone(tconn, logs):
    L.add_entry(tconn, title="Mine", library_id=IT_OPS, who="Lumi", user_id=3)
    L.add_entry(tconn, title="Hers", library_id=IT_OPS, who="Edith", user_id=1)
    day = L.today(tconn, IT_OPS)
    assert {e["title"] for e in L.entries(tconn, day=day) if e["via"] != "import"} == {"Mine", "Hers"}
    assert [e["title"] for e in L.entries(tconn, day=day, user_id=3)] == ["Mine"]
    assert [e["title"] for e in L.entries(tconn, day=day, who="edith")] == ["Hers"]


def test_find_book_and_new_logs(tconn, logs):
    assert L.find_book(tconn, "Network", kind="change")["id"] == logs["change"]
    assert L.find_book(tconn, "7513")["id"] == logs["change"]
    assert L.find_book(tconn, "erynne", kind="app")["id"] == logs["app"]
    with pytest.raises(L.NotFound):
        L.find_book(tconn, "Nope", kind="change")
    new = L.create_log(tconn, kind="change", title="Suricata", library_id=IT_OPS, prefixes=["SU-"], who="Lumi")
    L.add_entry(tconn, title="Rule loaded", library_id=IT_OPS, who="Lumi", daily=False,
                change={"system": "SU", "status": "done", "old": "off", "new": "on"})
    text = L.export(tconn, new)
    assert text.startswith("# 000 - SURICATA CHANGE LOG\n") and "## Entries\n\n### " in text


def test_no_entries_note_goes_on_the_first_change(tconn):
    text = "# 000 - S CHANGE LOG\n\n---\n\n## Entries\n\n_(no changes recorded since the log started)_\n"
    book_id = L.import_text(tconn, text, kind="change", title="000 - S CHANGE LOG", prefixes=["SU"])
    assert L.export(tconn, book_id) == text
    L.add_entry(tconn, title="First", who="Lumi", daily=False, change={"system": "SU", "status": "done"})
    out = L.export(tconn, book_id)
    assert "_(no changes" not in out and out.count("\n\n\n") == 0


def test_health_reports(tconn, logs):
    now = datetime.now(timezone.utc)
    L.add_entry(tconn, title="Deployed abc1234", library_id=IT_OPS, refs=["MN-26"], links=["abc1234"], who="Lumi")
    kinds = {h["kind"] for h in L.health(tconn, [IT_OPS], now=now)}
    assert {"no-change-log", "tested-unset"} <= kinds


def test_entries_for_a_task(tconn, logs):
    L.add_entry(tconn, title="Step on MN-26", library_id=IT_OPS, refs=["MN-26"], who="Lumi")
    found = L.entries_for_ref(tconn, "MN-26")
    assert found[0]["title"] == "Step on MN-26" and len(found) == 2


SAMPLES = os.environ.get("MNEMERYNNE_WORKLOG_SAMPLES")


@pytest.mark.skipif(not SAMPLES, reason="set MNEMERYNNE_WORKLOG_SAMPLES to a folder of real log copies")
def test_real_logs_through_the_database(tconn):
    seen = 0
    for kind in ("change", "app", "daily"):
        for path in sorted((Path(SAMPLES) / kind).glob("*.md")):
            text = path.read_bytes().decode("utf-8")
            book_id = L.import_text(tconn, text, kind=kind, title=path.name, library_id=IT_OPS,
                                    day=path.stem if kind == "daily" else None)
            assert L.export(tconn, book_id) == text, path.name
            seen += 1
    assert seen
