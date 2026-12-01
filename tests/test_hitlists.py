"""Hit lists in tasks.db (mnemerynne/hitlists.py): read a day's file in, draw it back, rows done by their items,
the built-in carry-over (what step 7 of the Nightly WorkLog Cleanup did), and the counts for the menu badge."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from mnemerynne import db, hitlists as H, tasklists_store as S

from test_tasklists_format import WORK

DAY = """# Hit list: Tuesday 2026-12-01

*Started on Monday by Lumi. Each item links back to its list item; tick it there, not here.*

## ↪ Carried over from 2026-11-30

| # | What | Time | How |
|---|---|---|---|
| 1 | **Caller ID list back to Rob** (W-14, #527) | 15 min | Add Rob's lines, then call the carrier |
| 2 | **SNMP flood** (T-66 / W-58 / **WZ-07**) | 10 min | Untick `SNMP | Status` in the port |
| 3 | ~~**Already handled**~~ (W-57) | 2 min | nothing |
| 4 | **Archived DB copies** | 2 min | Keep or delete: Edith's call |

## 🗓️ Not today, but don't forget

- **W-17:** activate Office.

## 💻 New computers (W-58)

| # | What | Time | How |
|---|---|---|---|
| 1 | **Laptop for Joseph** (W-58a) | ~1 h | runbook 7264 |

When each one is done, tell Lumi.
"""


@pytest.fixture
def tconn(settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("tasks",))
    conn = S.connection(settings.db_path)
    yield conn
    conn.close()


def test_refs_in_a_row():
    assert H.refs_in("**SNMP flood** (T-66 / W-04 / SU-02 / **WZ-07**) and T-66 again, CVE-2026-1") == \
        ["T-66", "W-04", "SU-02", "WZ-07"]
    assert H.refs_in("**Laptop for Joseph** (W-58a)") == ["W-58a"]


def test_read_in_and_draw_back(tconn):
    hit = H.import_text(tconn, DAY, owner_id=1, day="2026-12-01")
    state = H.view(tconn, hit)
    groups = state["groups"]
    assert [g["heading"] for g in groups] == ["↪ Carried over from 2026-11-30", "🗓️ Not today, but don't forget",
                                             "💻 New computers (W-58)"]
    rows = groups[0]["rows"]
    assert [r["refs"] for r in rows] == [["W-14"], ["T-66", "W-58", "WZ-07"], ["W-57"], []]
    assert rows[1]["how"] == "Untick `SNMP | Status` in the port"           # a | inside How survives
    assert rows[2]["done"] and not rows[0]["done"]                          # struck through = done
    assert groups[1]["before"] == "- **W-17:** activate Office." and not groups[1]["has_table"]
    assert groups[2]["after"] == "When each one is done, tell Lumi."
    again = H.parse(H.render(tconn, hit))                                   # drawing back loses no row or text
    assert [[r["what"] for r in g["rows"]] for g in again["groups"]] == \
        [[r["what"] for r in g["rows"]] for g in groups]
    assert again["intro"] == state["intro"]
    with pytest.raises(H.HitListError):
        H.import_text(tconn, DAY, owner_id=1, day="2026-12-01")


def test_rows_are_done_when_their_items_are(tconn):
    list_id = S.import_text(tconn, WORK, title="Work")
    hit = H.import_text(tconn, DAY, owner_id=1, day="2026-12-01")
    before = H.view(tconn, hit)["counts"]
    S.tick(tconn, list_id, "W-58", who="Edith")
    # row 2 names T-66 and WZ-07 too (not in any list here): still open; the W-58a row isn't W-58
    assert H.view(tconn, hit)["counts"] == before
    rows = H.view(tconn, hit)["groups"][0]["rows"]
    assert rows[0]["items"] == [] and rows[1]["items"][0]["ref"] == "W-58" and rows[1]["items"][0]["done"]
    w14 = H.add_row(tconn, 1, "2026-12-01", "**Ship it** (W-57)", time="5 min")
    assert H.view(tconn, hit)["counts"]["open"] == before["open"] + 1        # W-57 is open in WORK
    S.tick(tconn, list_id, "W-57", who="Edith")
    assert H.view(tconn, hit)["counts"]["open"] == before["open"]
    H.update_row(tconn, 1, w14, done=False, how="later")


def test_hot_rows_and_badge(tconn):
    S.import_text(tconn, WORK, title="Work")                              # W-57 is 🟥
    H.add_row(tconn, 7, "2026-12-01", "**Merge** (W-57)")
    state = H.view(tconn, H.get(tconn, 7, "2026-12-01")["id"])
    assert state["counts"] == {"open": 1, "done": 0, "red": 1} and state["groups"][0]["rows"][0]["hot"]
    assert H.open_count(tconn, 7, "2026-12-01") == 1 and H.open_count(tconn, 7, "2026-12-02") == 0


def test_carry_over(tconn):
    hit = H.import_text(tconn, DAY, owner_id=1, day="2026-12-01")
    H.add_row(tconn, 1, "2026-12-02", "**Caller ID** (W-14)", group="Planned")   # tomorrow already has W-14
    made = H.carry_over(tconn, 1, "2026-12-01")
    tomorrow = H.view(tconn, H.get(tconn, 1, "2026-12-02")["id"])
    assert tomorrow["groups"][0]["heading"] == "↪ Carried over from 2026-12-01"   # on top
    carried = [r["what"] for r in tomorrow["groups"][0]["rows"]]
    assert carried == ["**SNMP flood** (T-66 / W-58 / **WZ-07**)", "**Archived DB copies**",
                       "**Laptop for Joseph** (W-58a)"]
    assert len(made) == 3 and all(r["carried_count"] == 1 for r in tomorrow["groups"][0]["rows"])
    today = H.view(tconn, hit)
    moved = [r for g in today["groups"] for r in g["rows"] if r["moved_to"]]
    assert {r["mark"] for r in moved} == {"↪"} and len(moved) == 4              # W-14's row too (it's tomorrow's)
    assert "→ moved to 2026-12-02" in H.render(tconn, hit)
    assert H.carry_over(tconn, 1, "2026-12-01") == []                          # never twice
    H.carry_over(tconn, 1, "2026-12-02")
    third = H.view(tconn, H.get(tconn, 1, "2026-12-03")["id"])
    assert max(r["carried_count"] for g in third["groups"] for r in g["rows"]) == 2


SAMPLES = os.environ.get("MNEMERYNNE_TASKLIST_SAMPLES")


@pytest.mark.skipif(not SAMPLES, reason="set MNEMERYNNE_TASKLIST_SAMPLES to a folder of real list copies")
def test_real_hit_lists_keep_every_row(tconn):
    for owner, path in enumerate(sorted(Path(SAMPLES).glob("*Hit list.md")), start=1):
        text = path.read_text("utf-8")
        table_rows = sum(1 for line in text.split("\n") if line.startswith("|")
                         and not H._TABLE_HEAD.match(line) and not H._TABLE_RULE.match(line))
        hit = H.import_text(tconn, text, owner_id=owner, day=re.search(r"\d{4}-\d{2}-\d{2}", path.name).group(0))
        rows = [r for g in H.view(tconn, hit)["groups"] for r in g["rows"]]
        assert len(rows) == table_rows, path.name


def test_the_nightly_sweep_carries_each_day_once(tconn):
    from datetime import datetime, timezone
    H.import_text(tconn, DAY, owner_id=1, day="2026-12-01")
    evening = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)            # 22:00 PST on 12-01: not yet
    assert H.sweep(tconn, evening) == {}
    late = datetime(2026, 12, 2, 6, 31, tzinfo=timezone.utc)              # 22:31 PST
    carried = H.sweep(tconn, late)
    assert list(carried.values()) == [4] and H.sweep(tconn, late) == {}  # once only
    assert H.get(tconn, 1, "2026-12-02") is not None
