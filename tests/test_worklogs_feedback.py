"""The fixes from the first day of using the work-log and task tools (MN-26 feedback, 2026-12-01): imported entries
take their time only from a heading or their own leading time, follow-on bullets ("Tested", "Next") stay with their
entry, `who` is a name (the phrase kept), steps can be corrected, `at` can be corrected, numeric links work, "edith"
gets its capital, likely doubles are flagged, and every log still reads in and writes out byte for byte."""

from __future__ import annotations

import pytest

from mnemerynne import db, tasklists as T, worklogs as W, worklogs_store as L

IT_OPS = 7

DAY = """# Work Log: Tuesday, 2026-12-01

## ✅ Done

### SY-18: NetSuite IDs (Edith ran it, Lumi read the result, ~19:05–19:12Z)
- **Stored the tran IDs** for "DAY-20250531-0042": 10/16 report re-sent at 16:00Z poll.
- **Tested:** 3 rows match

- **Next:** run it for November
- **22:33Z** moved the old rows
- Not checked by Lumi: the Dayton import

## 📌 To do
- See the work tasklist.
"""


@pytest.fixture
def tconn(settings):
    db.migrate_all(settings.db_path, settings.embed_dim, only=("tasks",))
    conn = L.connection(settings.db_path)
    yield conn
    conn.close()


# ----------------------------------------------------------------- reading a log
def test_follow_on_bullets_stay_with_their_entry_and_the_text_round_trips():
    doc = W.parse(DAY, "daily")
    assert W.render(doc) == DAY                                     # still byte for byte
    topic = next(s for s in doc.sections if s.heading and s.heading.startswith("### SY-18"))
    titles = [W.read_bullet(e.lines)["title"] for e in topic.entries]
    assert titles[0].startswith("Stored the tran IDs")
    assert "Tested" not in titles and "Next" not in titles           # folded into the entry above
    assert titles[1] == "moved the old rows"                         # a time-led bullet: the words after its time
    assert len(topic.entries) == 3


def test_times_come_from_the_heading_or_the_bullets_own_lead_never_the_text():
    doc = W.parse(DAY, "daily")
    topic = next(s for s in doc.sections if s.heading and s.heading.startswith("### SY-18"))
    first, timed, _ = topic.entries
    assert W.entry_at(first.lines[0], topic.heading, "2026-12-01") == "2026-12-01T19:05:00Z"   # not 2025-05-31 or 16:00
    assert W.entry_at(timed.lines[0], topic.heading, "2026-12-01") == "2026-12-01T22:33:00Z"
    assert W.entry_at("- plain", None, "2026-12-01") is None
    assert W.tested_in("Not checked by Lumi: the Dayton import") == "no"


def test_who_is_a_name_and_the_phrase_is_kept():
    assert L.who_name("Edith ran it, Lumi read the result, ~19:05–19:12Z") == (
        "Edith", "Edith ran it, Lumi read the result, ~19:05–19:12Z")
    assert L.who_name("Lumi, 15:40Z") == ("Lumi", None)
    assert L.who_name("edith") == ("Edith", None)
    assert L.nice_who("edith") == "Edith" and L.nice_who("work-lumi:mn-26") == "work-lumi:mn-26"


def test_an_import_fixes_times_who_mine_tested_and_the_dash(tconn):
    book = L.import_text(tconn, DAY, kind="daily", title="2026-12-01.md", library_id=IT_OPS, prefixes=["SY"],
                         user_id=5)
    assert L.export(tconn, book) == DAY
    found = L.entries(tconn, book_id=book, newest_first=False)
    first = next(e for e in found if e["title"].startswith("Stored the tran IDs"))
    assert first["at"] == "2026-12-01T19:05:00Z" and first["who"] == "Edith" and first["by_edith"]
    assert first["who_note"].startswith("Edith ran it")
    assert first["user_id"] == 5                                    # get_log(mine=true) finds it
    assert first["tested"] == "yes" and not first["body"].startswith("- ")
    last = next(e for e in found if "Dayton" in e["title"])
    assert last["tested"] == "no"
    assert L.entries(tconn, book_id=book, user_id=5)                # "mine" isn't empty any more


def test_entries_with_no_time_sort_last(tconn):
    book = L.import_text(tconn, DAY, kind="daily", title="2026-12-01.md", library_id=IT_OPS)
    found = L.entries(tconn, book_id=book, newest_first=True)
    times = [e["at"] for e in found]
    assert times[-1] is None and all(times[:-1])                     # the no-time "See the work tasklist" last


# ------------------------------------------------------------------- the tools
def test_links_take_a_file_id_as_a_number_and_refuse_nonsense():
    assert L._clean_links([7526]) == [{"kind": "file", "target": "7526", "label": None}]
    assert L._clean_links(["7638"])[0]["kind"] == "file"
    with pytest.raises(L.StoreError):
        L._clean_links([True])
    with pytest.raises(L.StoreError):
        L._clean_links([[1, 2]])


def test_at_can_be_corrected_and_full_text_kept(tconn):
    L.set_side(tconn, IT_OPS, timezone_name="America/Los_Angeles")
    made = L.add_entry(tconn, title="Moved the logs", text="Uses `log_change` and `work_log`.", library_id=IT_OPS,
                       who="edith")
    assert made["who"] == "Edith"                                    # a bare username gets its capital
    assert "`log_change`" in made["body"]                            # code spans kept as typed
    changed = L.update_entry(tconn, made["id"], who="Lumi", at="19:05Z")
    assert changed["at"] == f"{made['day']}T19:05:00Z"
    changed = L.update_entry(tconn, made["id"], who="Lumi", at="2026-11-30T08:01Z")
    assert changed["at"] == "2026-11-30T08:01:00Z"
    for bad in ("25:00Z", "yesterday", "2026-13-01T01:00Z"):
        with pytest.raises(L.StoreError):
            L.update_entry(tconn, made["id"], who="Lumi", at=bad)
    L.update_entry(tconn, made["id"], who="Lumi", link=7526)         # a number as a link, on an update too
    assert L.entry(tconn, made["id"])["links"][-1]["target"] == "7526"


def test_a_likely_double_is_found_by_title(tconn):
    L.set_side(tconn, IT_OPS, timezone_name="America/Los_Angeles")
    made = L.add_entry(tconn, title="Restarted  the Wazuh manager", library_id=IT_OPS, who="Lumi")
    twins = L.similar_entries(tconn, library_id=IT_OPS, title="restarted the wazuh manager")
    assert [t["id"] for t in twins] == [made["id"]]
    assert L.similar_entries(tconn, library_id=IT_OPS, title="Something else") == []


# ------------------------------------------------------------- correcting a step
ITEM = """- 🟧 **SY-48 Merged hotel stats labels.**
  - **Steps taken:**
    - Fixed the labels\\" in the report *(2026-12-01 20:10Z, Lumi)*
    - Checked the merge *(2026-12-01 20:30Z, Lumi)*
"""


def test_a_step_can_be_corrected_or_struck_keeping_its_first_stamp():
    doc = T.parse(ITEM)
    _, item = doc.find("SY-48")
    old = T.edit_step(item, 1, stamp="2026-12-01 21:00Z, Lumi", text="Fixed the labels in the report")
    assert old.startswith("Fixed the labels\\\"")
    steps = item.steps
    assert steps[0]["text"].startswith("Fixed the labels in the report *(2026-12-01 20:10Z, Lumi)*")
    assert "(corrected 2026-12-01 21:00Z, Lumi)" in steps[0]["text"]
    T.edit_step(item, 2, stamp="2026-12-01 21:01Z, Lumi", strike="wrong task")
    assert item.steps[1]["text"].startswith("~~Checked the merge~~ *(2026-12-01 20:30Z, Lumi)*")
    assert "struck 2026-12-01 21:01Z, Lumi: wrong task" in item.steps[1]["text"]
    for bad in (dict(number=3, text="x"), dict(number=1), dict(number=1, text="x", strike="y")):
        number = bad.pop("number")
        with pytest.raises(T.FormatError):
            T.edit_step(item, number, stamp="now", **bad)


# ------------------------------------------------- repairing what the first import read in
def test_the_repair_fixes_an_old_import_without_changing_a_byte(tconn, monkeypatch):
    from mnemerynne import worklogs_repair as R
    # Read the day in the way the first import did: no follow-on folding, times out of the text, the whole phrase
    # as who, no owner, the leading "- " kept.
    with monkeypatch.context() as m:
        m.setattr(W, "is_follow_on", lambda line: False)
        m.setattr(W, "entry_at", lambda first, heading, day: W.first_time(first, day)[1])
        m.setattr(L, "who_name", lambda phrase: (phrase or "", None))
        m.setattr(L, "plain_body", lambda markdown, kind: markdown)
        book = L.import_text(tconn, DAY, kind="daily", title="2026-12-01.md", library_id=IT_OPS, user_id=5)
    old = L.entries(tconn, book_id=book, newest_first=False)
    assert any(e["title"] in ("Tested:", "Tested") for e in old)              # the bug, reproduced
    assert any((e["at"] or "").endswith("T16:00:00Z") for e in old)          # the "16:00Z poll" in its text

    tconn.execute("PRAGMA foreign_keys = OFF")              # like a dry-run copy: no cascades to lean on
    report = R.repair(tconn)
    assert not report.failed and report.books[0]["same"]
    assert L.export(tconn, book) == DAY                                       # the log's text didn't move a byte
    fixed = L.entries(tconn, book_id=book, newest_first=False)
    assert not any(e["title"].startswith(("Tested", "Next")) for e in fixed)   # folded into their entry
    assert not any((e["at"] or "").endswith("T16:00:00Z") for e in fixed)
    first = next(e for e in fixed if e["title"].startswith("Stored the tran IDs"))
    assert first["at"] == "2026-12-01T19:05:00Z" and first["who"] == "Edith" and first["user_id"] == 5
    assert not first["body"].startswith("- ")
    again = R.repair(tconn)                                                   # running it twice changes nothing more
    assert all(b["folded"] == b["retimed"] == b["renamed"] == b["other"] == 0 for b in again.books)


def test_the_short_summary_keeps_code_spans_and_underscores():
    # MN-26 feedback: summaries dropped every * ` _, so `who_note` read "whonote" and the text looked eaten.
    found = {"id": 1, "at": None, "day": "2026-12-01", "who": "Lumi", "title": "t", "refs": [], "tested": None,
             "revision": 0, "body": "**Tested:** kept in `who_note` and `log_change`, *(Edith)* snake_case",
             "placements": []}
    text = L.summary(found)["text"]
    assert "`who_note`" in text and "`log_change`" in text and "snake_case" in text
    assert "**" not in text and "(Edith)" in text
