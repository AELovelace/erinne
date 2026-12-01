"""Work logs' Markdown side (mnemerynne/worklogs.py, MN-26): the three shapes read and written back byte for byte,
and what's read from them (change headings, refs, tested)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mnemerynne import worklogs as W

CHANGE = """# 000 - NETWORK CHANGE LOG

**What this is:** one entry per change. **Newest first.**

**Status words:** 🕓 planned · ✅ done · ↩️ undone · ⏹️ not done · ⏳ temporary

---

## Entries

### 2026-11-30 ~19:33Z · ⏳ temporary (still on) · Hotel UXG: IPS → IDS (Edith; recorded 2026-12-01 by Lumi; T-99)
- **Old:** Notify and Block. **New:** Notify only.
- **Undo:** set it back.

```
### not a heading inside code
```

### 2026-11-30 22:54Z · ✅ done · New camera firewall (W-27): allow NVRs outbound (Lumi, Edith: "just allow outbound")
- **Tested:** NVR reached the app.
#### a sub-heading stays in the entry
"""

APP = """# 000 - MNEMERYNNE WORK LOG

**What this is:** one running log.
- **Where it runs:** mnemerynne-server.

---

## 2026-12-01
- **Work logs feature proposal (MN-26, plan 7636)**: proposed things. **Uncommitted.**
- **Tasklists Phase 1 built (MN-25)**: lots.
  - **App:** nested line.

  - after a blank, still its own
Some column-0 text after it.

## 2026-11-26
- **ONLYOFFICE (MN-24)**: front door. **Tested:** 71 pass; not run on a real box.
"""

DAILY = """# Work Log: Tuesday, 2026-12-01

## ✅ Done

### MN-25: Tasklists feature proposal (Lumi, Edith asked, ~15:40–16:07Z)
- Studied the lists.
- **Nothing built; waiting on Edith's review.**

### IT-Dashboard panel
- *(Edith: show the ticket number.)*
- **Tested:** compiles clean. **Not yet checked on screen.**

## 📌 To do
- See the work tasklist.
"""


@pytest.mark.parametrize("text,kind", [(CHANGE, "change"), (APP, "app"), (DAILY, "daily"), ("", "daily"),
                                       ("no newline", "app"), ("# T\r\n\r\n## 2026-12-01\r\n- a\r\n", "app"),
                                       ("# mixed\r\n- a\n", "app")])
def test_round_trip_is_exact(text, kind):
    assert W.render(W.parse(text, kind)) == text


def test_shapes_split_as_expected():
    change = W.parse(CHANGE, "change")
    assert [len(s.entries) for s in change.sections] == [0, 2]
    first = change.sections[1].entries[0]
    assert any("not a heading inside code" in line for line in first.lines)
    assert change.sections[1].entries[1].lines[-1].startswith("####")
    app = W.parse(APP, "app")
    assert [W.section_role("app", s.heading) for s in app.sections] == [("header", None), ("day", "2026-12-01"),
                                                                       ("day", "2026-11-26")]
    second = app.sections[1].entries[1]
    assert second.lines[-1] == "  - after a blank, still its own" and second.tail[0] == "Some column-0 text after it."
    daily = W.parse(DAILY, "daily")
    assert [W.section_role("daily", s.heading)[0] for s in daily.sections] == ["header", "done", "topic", "topic",
                                                                              "todo"]


def test_change_heading_is_read():
    head = W.read_change_heading("### 2026-11-30 ~19:33Z · ⏳ temporary (still on) · Hotel UXG: IPS (Edith; T-99)")
    assert head["status"] == "temporary" and head["at"] == "2026-11-30T19:33:00Z" and head["who"] == "Edith; T-99"
    assert head["title"] == "Hotel UXG: IPS"
    odd = W.read_change_heading("### 2026-11-24 evening (time not recorded) · ✅ done · port moved (Edith)")
    assert odd["day"] == "2026-11-24" and odd["at"] is None and odd["status"] == "done"
    nested = W.read_change_heading('### 2026-11-30 22:54Z · ✅ done · Firewall (W-27): x (Lumi, Edith: "go (now)")')
    assert nested["who"] == 'Lumi, Edith: "go (now)"' and nested["title"] == "Firewall (W-27): x"


def test_refs_and_tested():
    assert W.refs_in("MN-25 and SY-23, TS-00a, UTF-8, MN-25 again") == ["MN-25", "SY-23", "TS-00a", "UTF-8"]
    assert W.refs_in("MN-25 and UTF-8", {"MN"}) == ["MN-25"]
    assert W.tested_in("**Tested:** 12 pass") == "yes"
    assert W.tested_in("**Not tested:** on the box") == "no"
    assert W.tested_in("**Tested:** compiles. **Not yet checked on screen.** Not tested on a phone.") == "partly"
    assert W.tested_in("nothing said") is None


def test_drawing_entries():
    entry = {"at": "2026-12-01T20:05:00Z", "who": "Lumi", "title": "Deploy", "body": "line one\nline two",
             "refs": ["MN-26"], "tested": "yes", "tested_note": "suite passes", "links": [{"kind": "commit",
                                                                                         "target": "abc1234"}]}
    daily = W.draw_daily_entry(entry)
    assert daily[0] == "- **Deploy** (20:05Z, Lumi): line one" and daily[1] == "  line two"
    assert "  - **Tested:** suite passes" in daily and "  - Links: `abc1234`" in daily
    assert W.draw_daily_entry(entry, topic_who="Lumi")[0].startswith("- **Deploy** (20:05Z): ")
    app = W.draw_app_entry(entry)
    assert app[0].startswith("- **Deploy (MN-26)** (20:05Z, Lumi): line one")
    change = W.draw_change_entry({**entry, "change": {"status": "planned", "old_value": "a", "new_value": "b",
                                                      "undo": "put a back", "why": "because", "system_title": "Net"}})
    assert change[0] == "### 2026-12-01 20:05Z · 🕓 planned · Deploy (Lumi; MN-26)"
    assert "- **Old:** a **New:** b" in change and "- **Undo:** put a back" in change
    assert W.draw_topic_heading("Work logs", ["MN-26", "MN-25"], ["Lumi", "Lumi", "Edith"], "2026-12-01T20:05:00Z",
                                "2026-12-01T20:30:00Z") == "### MN-26: Work logs (MN-25) (Lumi, Edith, 20:05–20:30Z)"
    assert W.weekday_title("2026-12-01") == "Work Log: Tuesday, 2026-12-01"


SAMPLES = os.environ.get("MNEMERYNNE_WORKLOG_SAMPLES")


@pytest.mark.skipif(not SAMPLES, reason="set MNEMERYNNE_WORKLOG_SAMPLES to a folder of real log copies "
                                        "(change/, app/, daily/)")
def test_real_logs_round_trip():
    seen = 0
    for kind in W.KINDS:
        for path in sorted((Path(SAMPLES) / kind).glob("*.md")):
            text = path.read_bytes().decode("utf-8")
            assert W.render(W.parse(text, kind)) == text, path.name
            seen += 1
    assert seen
