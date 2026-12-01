-- Work logs (docs/plans/worklogs.md, MN-26; Edith 2026-12-01: "beside the lists", so turning work logs into task
-- lists is easy to automate). Every piece of work is one log entry; every log is a view of entries.
--
-- A log is a book: a day's daily log, an app work log or a change log, each with its live file (same ID as before
-- the move). A book's text is its sections in order; a section's entries are placements: an entry's lines as they
-- appear in that book. An imported entry keeps its Markdown as typed (rendered = 0), so a log read in and written
-- back out is the same text byte for byte; an entry made by the tools is drawn from its fields (rendered = 1) and
-- redrawn when it changes, in every book it was filed in.

CREATE TABLE log_books (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN ('daily', 'app', 'change')),
    title           TEXT NOT NULL,
    library_id      INTEGER,                           -- the side's library (IT-OPS, SGC-OPS): daily logs are per side
    folder_id       INTEGER,                           -- core folder (permissions; a daily log's day folder)
    file_id         INTEGER,                           -- the live file in core's files, once it has one
    day             TEXT,                              -- a daily log's (Pacific) date, yyyy-mm-dd
    prefixes        TEXT NOT NULL DEFAULT '',          -- task prefixes that feed an app or change log: MN,SY
    aliases         TEXT NOT NULL DEFAULT '',          -- other names tools may use for it: Mnemerynne,Erynne
    timezone        TEXT NOT NULL DEFAULT 'America/Los_Angeles',
    newline_at_end  INTEGER NOT NULL DEFAULT 1,
    crlf            INTEGER NOT NULL DEFAULT 0,
    created_by      INTEGER,                           -- core user
    revision        INTEGER NOT NULL DEFAULT 0,        -- bumped by every change that shows in this book
    written_revision INTEGER NOT NULL DEFAULT -1,      -- the revision last written to its file (write-through)
    written_at      TEXT,                              -- when its file was last written (batches rewrites)
    written_sha     TEXT,                              -- the SHA-256 of the text last written (a live To do that changed)
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE UNIQUE INDEX log_books_file ON log_books(file_id) WHERE file_id IS NOT NULL;
CREATE UNIQUE INDEX log_books_day ON log_books(library_id, day) WHERE kind = 'daily';

-- Where a side's daily logs go: Work Logs/Daily Work Logs (<yyyy>/<mm>/<yyyy-mm-dd>/<yyyy-mm-dd>.md).
CREATE TABLE log_sides (
    library_id      INTEGER PRIMARY KEY,
    daily_folder_id INTEGER,                           -- the Daily Work Logs folder
    timezone        TEXT NOT NULL DEFAULT 'America/Los_Angeles',
    live_from       TEXT                               -- the first day whose daily log is live (the cut-over)
);

-- The header (heading NULL, position 0), then each heading with the text under it before its first entry.
CREATE TABLE log_sections (
    id         INTEGER PRIMARY KEY,
    book_id    INTEGER NOT NULL REFERENCES log_books(id) ON DELETE CASCADE,
    position   INTEGER NOT NULL,
    heading    TEXT,                                   -- as typed (or drawn, for a topic the tools made)
    pre        TEXT NOT NULL DEFAULT '',
    pre_lines  INTEGER NOT NULL DEFAULT 0,
    role       TEXT NOT NULL DEFAULT 'other',          -- header, done, todo, topic, day, entries, other
    day        TEXT,                                   -- an app log's ## <date>
    topic_ref  TEXT,                                   -- a daily topic's main task ID
    rendered   INTEGER NOT NULL DEFAULT 0,             -- 1: its heading is drawn from its entries (a topic the tools made)
    title      TEXT                                    -- a drawn topic's title
);
CREATE INDEX log_sections_book ON log_sections(book_id, position);

CREATE TABLE log_entries (
    id            INTEGER PRIMARY KEY,
    kind          TEXT NOT NULL DEFAULT 'work' CHECK (kind IN ('work', 'change')),
    at            TEXT,                                -- UTC, from this box's clock (an imported entry: read from it, or NULL)
    day           TEXT,                                -- the side's (Pacific) date it belongs to
    library_id    INTEGER,
    who           TEXT NOT NULL DEFAULT '',            -- the stamp name: Lumi, Edith, an agent's label
    for_whom      TEXT,
    user_id       INTEGER,                             -- core user behind it ("my work logs")
    by_edith      INTEGER NOT NULL DEFAULT 0,          -- shown as *(Edith)*
    via           TEXT NOT NULL DEFAULT 'tool' CHECK (via IN ('page', 'tool', 'import', 'automation', 'fallback')),
    title         TEXT NOT NULL DEFAULT '',
    body          TEXT NOT NULL DEFAULT '',            -- Markdown as typed (an imported entry: its lines)
    tested        TEXT CHECK (tested IS NULL OR tested IN ('yes', 'partly', 'no', 'n/a')),
    tested_note   TEXT,
    struck        INTEGER NOT NULL DEFAULT 0,
    struck_reason TEXT,
    handoff       INTEGER NOT NULL DEFAULT 0,          -- for AGENT_HANDOFF's Recent changes (phase 5)
    revision      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX log_entries_day ON log_entries(library_id, day, at);
CREATE INDEX log_entries_who ON log_entries(who, at);
CREATE INDEX log_entries_user ON log_entries(user_id, at);

-- The change-log part of an entry.
CREATE TABLE log_changes (
    entry_id   INTEGER PRIMARY KEY REFERENCES log_entries(id) ON DELETE CASCADE,
    book_id    INTEGER REFERENCES log_books(id) ON DELETE SET NULL,     -- the system's change log
    status     TEXT CHECK (status IS NULL OR status IN ('planned', 'done', 'undone', 'not_done', 'temporary')),
    old_value  TEXT,
    new_value  TEXT,
    undo       TEXT,
    why        TEXT,
    flips      TEXT NOT NULL DEFAULT '',               -- "planned → done 2026-12-01 20:30Z (Lumi)" lines
    live_at    TEXT                                    -- when it went live (flipped to done)
);
CREATE INDEX log_changes_status ON log_changes(status);

CREATE TABLE log_refs (
    entry_id  INTEGER NOT NULL REFERENCES log_entries(id) ON DELETE CASCADE,
    ref       TEXT NOT NULL,                           -- W-58, MN-25 ...
    position  INTEGER NOT NULL DEFAULT 0,              -- 0 = the main one (its topic)
    PRIMARY KEY (entry_id, ref)
);
CREATE INDEX log_refs_ref ON log_refs(ref);

CREATE TABLE log_links (
    id        INTEGER PRIMARY KEY,
    entry_id  INTEGER NOT NULL REFERENCES log_entries(id) ON DELETE CASCADE,
    kind      TEXT NOT NULL DEFAULT 'url' CHECK (kind IN ('commit', 'file', 'url', 'ticket', 'entry', 'release', 'other')),
    target    TEXT NOT NULL,
    label     TEXT
);
CREATE INDEX log_links_entry ON log_links(entry_id);

CREATE TABLE log_placements (
    id          INTEGER PRIMARY KEY,
    entry_id    INTEGER NOT NULL REFERENCES log_entries(id) ON DELETE CASCADE,
    book_id     INTEGER NOT NULL REFERENCES log_books(id) ON DELETE CASCADE,
    section_id  INTEGER NOT NULL REFERENCES log_sections(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    markdown    TEXT NOT NULL,                         -- its lines in this book
    tail        TEXT NOT NULL DEFAULT '',
    tail_lines  INTEGER NOT NULL DEFAULT 0,
    rendered    INTEGER NOT NULL DEFAULT 0,            -- 1: drawn from the entry's fields, redrawn when it changes
    UNIQUE (entry_id, book_id)
);
CREATE INDEX log_placements_section ON log_placements(section_id, position);
CREATE INDEX log_placements_book ON log_placements(book_id);

-- Every change, append-only: the entry (fields + placements) before and after as JSON, so any one change can be undone.
CREATE TABLE log_events (
    id         INTEGER PRIMARY KEY,
    book_id    INTEGER,
    entry_id   INTEGER,
    at         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    who        TEXT NOT NULL,
    user_id    INTEGER,
    via        TEXT NOT NULL DEFAULT 'tool',
    op         TEXT NOT NULL,                          -- import, add, change, text, tested, status, correct, strike, move, undo
    summary    TEXT NOT NULL DEFAULT '',
    before     TEXT,
    after      TEXT,
    undone_by  INTEGER REFERENCES log_events(id) ON DELETE SET NULL
);
CREATE INDEX log_events_entry ON log_events(entry_id, id);
CREATE INDEX log_events_book ON log_events(book_id, id);
