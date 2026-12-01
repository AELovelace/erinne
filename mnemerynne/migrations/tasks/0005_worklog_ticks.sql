-- Ticked tasks in the work logs (MN-26; Edith 2026-12-01: "when a task is completed, it moves to a completed section
-- on the log"). worklogs_store.log_ticks reads task_events (op 'tick', not undone; never 'legacy' history) after a
-- cursor and files one entry per tick in that day's daily log (its ☑️ Completed tasks section) and the app's log.
-- The task lists' code doesn't call into the work logs: this table is the only link.

CREATE TABLE log_cursors (
    name   TEXT PRIMARY KEY,                           -- 'ticks': the last task_events id looked at
    value  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE log_task_ticks (
    event_id  INTEGER PRIMARY KEY,                     -- the task_events row of the tick (logged exactly once)
    entry_id  INTEGER REFERENCES log_entries(id) ON DELETE SET NULL,   -- NULL: skipped (no side, before live_from)
    list_id   INTEGER,
    ref       TEXT,
    closed    TEXT,                                    -- 'undone' / 'reopened' once the entry was struck
    at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX log_task_ticks_open ON log_task_ticks(closed, entry_id);
