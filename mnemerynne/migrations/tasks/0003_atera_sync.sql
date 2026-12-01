-- The Atera sync (docs/plans/tasklists.md §3.9, Edith 2026-12-01; mnemerynne/tasklists_atera.py). Lists with
-- task_lists.atera 'auto' or 'propose' follow their task_events into Atera's Automated Tickets customer, and read
-- the tickets back. These tables are the sync's own bookkeeping: nothing here is the truth about an item (the
-- item's `ticket` field is the link), so they can be emptied and rebuilt (the cursor then starts at the newest event).

-- How far each list's task_events have been read (the last task_events.id turned into outbox rows).
CREATE TABLE atera_cursor (
    list_id     INTEGER PRIMARY KEY REFERENCES task_lists(id) ON DELETE CASCADE,
    event_id    INTEGER NOT NULL DEFAULT 0,
    matched_at  TEXT,                                -- when items without a ticket were last matched by [ID] prefix
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- One row per call the sync means to make in Atera, in order: the log of what was sent, refused or proposed.
-- An event can need more than one call (a tick: a note, then the status), so (event_id, seq) is the key.
-- A row made without an event (a missing ticket for an open item) has event_id NULL.
CREATE TABLE atera_outbox (
    id            INTEGER PRIMARY KEY,
    list_id       INTEGER NOT NULL REFERENCES task_lists(id) ON DELETE CASCADE,
    item_ref      TEXT NOT NULL,
    event_id      INTEGER REFERENCES task_events(id) ON DELETE SET NULL,
    seq           INTEGER NOT NULL DEFAULT 0,
    kind          TEXT NOT NULL CHECK (kind IN ('create', 'note', 'priority', 'status')),
    payload       TEXT NOT NULL DEFAULT '{}',        -- JSON: what to send; the ticket number is looked up when sent
    mode          TEXT NOT NULL CHECK (mode IN ('auto', 'propose')),
    status        TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'sent', 'proposed', 'failed', 'declined', 'skipped')),
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    ticket        TEXT,                              -- the ticket it went to (or the one it made)
    call_id       INTEGER,                           -- logs.db api_calls.id of the call that sent it
    proposal_id   INTEGER,                           -- core agent_proposals.id of the batch it went into
    proposal_item INTEGER,                           -- its index in that batch
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE UNIQUE INDEX atera_outbox_event ON atera_outbox(event_id, seq) WHERE event_id IS NOT NULL;
-- An item's ticket is made once, ever (a refused or declined one stays visible instead of being tried anew).
CREATE UNIQUE INDEX atera_outbox_create ON atera_outbox(list_id, item_ref) WHERE kind = 'create';
CREATE INDEX atera_outbox_open ON atera_outbox(list_id, status, id);

-- What the last poll saw of each linked ticket, so comments are read only when the ticket changed.
CREATE TABLE atera_tickets (
    ticket       TEXT PRIMARY KEY,
    list_id      INTEGER REFERENCES task_lists(id) ON DELETE CASCADE,
    item_ref     TEXT,
    title        TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT '',
    priority     TEXT NOT NULL DEFAULT '',
    fingerprint  TEXT NOT NULL DEFAULT '',           -- status + the last comment times, as Atera gave them
    seen_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Comments a person added in Atera (not the sync's own notes), shown on the item's panel with "add as a step".
CREATE TABLE atera_comments (
    id           INTEGER PRIMARY KEY,
    list_id      INTEGER NOT NULL REFERENCES task_lists(id) ON DELETE CASCADE,
    item_ref     TEXT NOT NULL,
    ticket       TEXT NOT NULL,
    comment_key  TEXT NOT NULL,                      -- Atera's comment id when it gives one, else a hash of it
    at           TEXT,                               -- when it was written, as Atera says
    author       TEXT NOT NULL DEFAULT '',           -- a name only, never an email address
    internal     INTEGER NOT NULL DEFAULT 0,
    text         TEXT NOT NULL,
    added_as_step INTEGER NOT NULL DEFAULT 0,        -- the page's "add as a step" was used
    seen_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (ticket, comment_key)
);
CREATE INDEX atera_comments_item ON atera_comments(list_id, item_ref, id);

-- Things the sync wants Edith to look at: a ticket Resolved/Closed in Atera while its item is open
-- ('ticket_closed'), an item whose [ID] prefix matches more than one ticket ('duplicate'). Cleared when it no
-- longer holds (cleared_at set; the row stays as the record).
CREATE TABLE atera_attention (
    id           INTEGER PRIMARY KEY,
    list_id      INTEGER NOT NULL REFERENCES task_lists(id) ON DELETE CASCADE,
    item_ref     TEXT NOT NULL,
    reason       TEXT NOT NULL CHECK (reason IN ('ticket_closed', 'duplicate')),
    ticket       TEXT,                               -- the ticket(s), comma separated
    detail       TEXT NOT NULL DEFAULT '',
    raised_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    cleared_at   TEXT
);
CREATE UNIQUE INDEX atera_attention_open ON atera_attention(list_id, item_ref, reason) WHERE cleared_at IS NULL;

-- Small run-wide values: when Atera was last polled.
CREATE TABLE atera_state (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
