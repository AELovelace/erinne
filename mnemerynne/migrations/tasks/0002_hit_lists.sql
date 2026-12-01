-- Hit lists (docs/plans/tasklists.md §3.8, Edith 2026-12-01): one per person per day, in tasks.db, drawn extra
-- visibly (top of the Tasklists page, a menu badge, a morning notice) and carried over at the end of the day by
-- hitlists.carry_over, which replaces step 7 of the Nightly WorkLog Cleanup.
--
-- A hit list is a title, an intro, then groups ("## ↪ Carried over from 2026-11-30", "## 💻 New computers (W-58)"),
-- each with free text and/or a table of rows | # | What | Time | How |. A row names its tasklist items (W-14, T-67)
-- in `refs`; it counts as done when it is ticked itself or every item it names is done.

CREATE TABLE hit_lists (
    id          INTEGER PRIMARY KEY,
    owner_id    INTEGER NOT NULL,                    -- core user
    day         TEXT NOT NULL,                       -- the owner's own (Pacific) date, yyyy-mm-dd
    title       TEXT NOT NULL,
    intro       TEXT NOT NULL DEFAULT '',            -- the text under the title, before the first group
    file_id     INTEGER,                             -- its live file in the day's folder, when it has one
    carried_at  TEXT,                                -- when its open rows were carried to the next day (once)
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (owner_id, day)
);

CREATE TABLE hit_list_groups (
    id           INTEGER PRIMARY KEY,
    hit_list_id  INTEGER NOT NULL REFERENCES hit_lists(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,
    heading      TEXT NOT NULL DEFAULT '',           -- the ## heading's text, without the hashes ('' for none)
    before       TEXT NOT NULL DEFAULT '',           -- text above its table (or all of it when it has none)
    after        TEXT NOT NULL DEFAULT '',           -- text below its table
    has_table    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE hit_list_rows (
    id             INTEGER PRIMARY KEY,
    group_id       INTEGER NOT NULL REFERENCES hit_list_groups(id) ON DELETE CASCADE,
    position       INTEGER NOT NULL,
    mark           TEXT NOT NULL DEFAULT '',         -- the # cell as typed: 1, 2, ↪, ✅ ...
    what           TEXT NOT NULL,                    -- Markdown
    time           TEXT NOT NULL DEFAULT '',
    how            TEXT NOT NULL DEFAULT '',
    refs           TEXT NOT NULL DEFAULT '',         -- the items it names, comma separated: W-14,T-67
    done           INTEGER NOT NULL DEFAULT 0,       -- ticked on the hit list itself
    moved_to       TEXT,                             -- carried over to this day (the row stays as the record)
    carried_count  INTEGER NOT NULL DEFAULT 0,       -- how many days it has been carried (the "carried 3×" tag)
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX hit_list_rows_group ON hit_list_rows(group_id, position);
