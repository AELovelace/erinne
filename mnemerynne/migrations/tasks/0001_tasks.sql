-- tasks.db: the Tasklists feature (docs/plans/tasklists.md, MN-25). The database is the truth for every task list;
-- the .mtl.md text is drawn from these rows (tasklists_store.export) and read into them (tasklists_store.import_text).
--
-- An item keeps its own Markdown as typed (`markdown`, its lines; `tail`, text after it at column 0), so a list read
-- in and written back out is the same text byte for byte. The other item columns are read from that Markdown
-- (tasklists.Item) whenever it changes, for the page's filters and the roll-up; they never disagree with it.
-- Core's users and files are referred to by id only: SQLite can't follow a reference into another file.

CREATE TABLE task_lists (
    id              INTEGER PRIMARY KEY,
    title           TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'list' CHECK (kind IN ('list', 'complete', 'changelog', 'hitlist')),
    prefix          TEXT NOT NULL DEFAULT '',          -- W, T, MN ... ('' for a hit list or a changelog)
    next_number     INTEGER NOT NULL DEFAULT 1,        -- the next free number (taken in the same transaction as the item)
    number_width    INTEGER NOT NULL DEFAULT 2,        -- W-01: numbers are written zero-padded to this width
    timezone        TEXT NOT NULL DEFAULT 'America/Los_Angeles',
    parent_list_id  INTEGER REFERENCES task_lists(id) ON DELETE SET NULL,   -- a COMPLETE / CHANGELOG list's master
    file_id         INTEGER,                           -- the live list file in core's files (same ID as before the move)
    folder_id       INTEGER,                           -- core folder the list belongs to (permissions)
    created_by      INTEGER,                           -- core user
    front           TEXT,                              -- the front matter block as typed (with its --- lines), or NULL
    newline_at_end  INTEGER NOT NULL DEFAULT 1,
    crlf            INTEGER NOT NULL DEFAULT 0,
    steps_style     TEXT NOT NULL DEFAULT 'bullet' CHECK (steps_style IN ('bullet', 'plain')),   -- "- **Steps taken:**" or "Steps taken:"
    atera           TEXT NOT NULL DEFAULT 'off' CHECK (atera IN ('off', 'propose', 'auto')),
    revision        INTEGER NOT NULL DEFAULT 0,        -- bumped by every change to the list or one of its items
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE UNIQUE INDEX task_lists_file ON task_lists(file_id) WHERE file_id IS NOT NULL;

-- The header (heading NULL, position 0) and each ## (or deeper) heading with the text under it before its first item.
CREATE TABLE task_sections (
    id        INTEGER PRIMARY KEY,
    list_id   INTEGER NOT NULL REFERENCES task_lists(id) ON DELETE CASCADE,
    position  INTEGER NOT NULL,
    heading   TEXT,
    pre       TEXT NOT NULL DEFAULT '',              -- its lines joined with \n ('' when none; pre_lines says how many)
    pre_lines INTEGER NOT NULL DEFAULT 0,
    colour    TEXT,                                  -- what the heading means: 🟥 🟧 🟨 ⬜ 🔚, ✅ (Done), or NULL
    UNIQUE (list_id, position)
);

CREATE TABLE task_items (
    id           INTEGER PRIMARY KEY,
    list_id      INTEGER NOT NULL REFERENCES task_lists(id) ON DELETE CASCADE,
    section_id   INTEGER NOT NULL REFERENCES task_sections(id) ON DELETE CASCADE,
    position     INTEGER NOT NULL,                   -- order inside its section
    ref          TEXT NOT NULL,                      -- W-58 (as typed: W-01, TS-00a)
    prefix       TEXT NOT NULL,
    number       INTEGER NOT NULL,
    markdown     TEXT NOT NULL,                      -- the item's own lines, as typed
    tail         TEXT NOT NULL DEFAULT '',           -- column-0 text after it before the next item or heading
    tail_lines   INTEGER NOT NULL DEFAULT 0,
    -- read from the Markdown (tasklists.Item) on every change:
    title        TEXT NOT NULL DEFAULT '',
    box          TEXT NOT NULL,                      -- 🟥 🟧 🟨 ⬜ 🔚 [ ] ✅ [x]
    colour       TEXT NOT NULL,                      -- its open colour (a [ ] takes its section's; a done item its `was`)
    done         INTEGER NOT NULL DEFAULT 0,
    done_on      TEXT,                               -- the stamp's date
    done_by      TEXT,
    added_on     TEXT,
    parent_ref   TEXT,
    owner        TEXT,
    waiting      TEXT,
    criticality  TEXT CHECK (criticality IS NULL OR criticality IN ('critical', 'high', 'medium', 'low')),
    due          TEXT,
    ticket       TEXT,                               -- the Atera ticket number
    board        TEXT,                               -- the scratchpad board's key
    steps        INTEGER NOT NULL DEFAULT 0,         -- how many Steps taken bullets
    red_since    TEXT,                               -- when it last became 🟥 (the roll-up's "🟥 since")
    revision     INTEGER NOT NULL DEFAULT 0,
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (list_id, ref)
);
CREATE INDEX task_items_section ON task_items(section_id, position);
CREATE INDEX task_items_open ON task_items(done, colour);
CREATE INDEX task_items_ref ON task_items(ref);

-- Every change, append-only: the item's Markdown before and after, so any one change can be undone, and the
-- CHANGELOG view and "🟥 since" come from here.
CREATE TABLE task_events (
    id         INTEGER PRIMARY KEY,
    list_id    INTEGER NOT NULL REFERENCES task_lists(id) ON DELETE CASCADE,
    item_ref   TEXT,                                 -- NULL for a change to the list itself
    at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    who        TEXT NOT NULL,                        -- the stamp name: a person's display name, an agent's claimed name or label
    user_id    INTEGER,                              -- core user behind it
    via        TEXT NOT NULL DEFAULT 'page' CHECK (via IN ('page', 'tool', 'import', 'automation', 'atera', 'undo')),
    op         TEXT NOT NULL,                        -- add, tick, reopen, recolour, step, field, title, move, import, legacy, undo
    summary    TEXT NOT NULL DEFAULT '',             -- one line, as the CHANGELOG shows it
    before     TEXT,                                 -- the item's Markdown before (NULL for a new item)
    after      TEXT,                                 -- and after (NULL when it was removed)
    undone_by  INTEGER REFERENCES task_events(id) ON DELETE SET NULL
);
CREATE INDEX task_events_list ON task_events(list_id, id);
CREATE INDEX task_events_item ON task_events(list_id, item_ref, id);

-- Who is working on an item (docs/plans/tasklists.md §3.6, option C): lapses like the scratchpad's claims.
CREATE TABLE task_claims (
    item_id     INTEGER PRIMARY KEY REFERENCES task_items(id) ON DELETE CASCADE,
    agent       TEXT NOT NULL,
    user_id     INTEGER,
    claimed_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    expires_at  TEXT NOT NULL,
    plan        TEXT NOT NULL DEFAULT ''
);
