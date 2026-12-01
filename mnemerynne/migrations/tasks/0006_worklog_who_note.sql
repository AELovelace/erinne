-- Work-log fixes from the first day of use (MN-26 feedback, 2026-12-01).
-- An imported entry's `who` used to hold the whole phrase from its heading ("Edith ran it, Lumi read the result,
-- ~19:05–19:12Z"), so get_log(mine=true) and the who filter missed it. `who` now holds just the name (Lumi, Edith, an
-- agent's label) and the phrase as written is kept here, so nothing is lost.

ALTER TABLE log_entries ADD COLUMN who_note TEXT;          -- the stamp phrase as written in the imported log, if longer than a name
