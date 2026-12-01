# Plan: Work logs (log entries in a database, live log files drawn from them, and a Logs page)

*Proposal written 2026-12-01 by Lumi for Edith. **Approved by Edith 2026-12-01** (answers in §8: every recommendation taken, Q1 = `tasks.db`,
Q6 adds a "my work logs" vs "everyone's" filter). Phase 1 started 2026-12-01. "We can rework after giving the tooling to work-lumi."
Copy in IT-OPS: Documentation/Software/Mnemerynne, "Mnemerynne Work Logs Feature Plan (2026-12-01).md" (file 7636).
Tracked as **MN-26** in the Mnemerynne list (7391, parent MN-25). Sister plan: Tasklists (MN-25, `docs/plans/tasklists.md`, 7628).*

Tasklists moved the task lists out of hand-edited Markdown into `tasks.db`: one writer, small item-sized changes,
times and names stamped by Mnemerynne, and live list files drawn from the database under the same file IDs. Edith
liked it and wants the same for the **work logs**, so Lumis can keep them current with less effort and without
clashing.

This plan does the same thing for the three kinds of log: the **daily work log**, the **app work logs** and the
**change logs**. Each piece of work becomes **one log entry** in the database. Every log is a view of those
entries: a daily log shows the day's entries, an app log shows that app's entries, and a change log shows the
changes to one system. **One tool call files the record in every right place**, and the entry shows up on the
task it belongs to.

---

## 1. How the logs are used today (studied 2026-12-01, read only)

### 1.1 The logs

| Log | Where | Shape | Example |
|---|---|---|---|
| **Daily work log** | IT-OPS `Work Logs/Daily Work Logs/<yyyy>/<mm>/<yyyy-mm-dd>/<yyyy-mm-dd>.md`, one folder per day (with the day's hit list beside it) | `# Work Log: <Weekday>, <date>`, `## ✅ Done` with one `###` per topic, a short `## 📌 To do` pointing at task IDs | **7627** (today): 175 lines, **29 topics**, written by Edith's records + three Lumi sessions at once |
| **App work logs** | IT-OPS `Work Logs/App Work Logs/<App>/000 - <APP> WORK LOG.md` (README 7432) | Header (what it is, where it runs, open tasks, docs), then `## <date>` per day, **newest first**, one bullet per piece of work | TicketGal 7426, TeamSync 7427, SynchroHRM 7428, GSRM 7429, **Mnemerynne 7430** (139 lines, some single bullets over 2,000 characters), MailWatch 7632 |
| **Change logs** | IT-OPS root `Changelogs/Infrastructure/<item>/` or `Changelogs/Software/<item>/` (index 7579) | Header (what, how to add, status words), then `### <UTC time Z> · <status> · <title> (<who>)` + Old / New / Undo / Why / Tested, **newest first** | 15 logs, e.g. **Mnemerynne 7521**, Network 7513, PBX 7482 (read by ID by automations) |

The same conventions are kept on the SGC side (BeepDrive / SadGirlsNAS, SGC-OPS) with their own IDs.

### 1.2 The conventions (all from 7379 and Edith's CLAUDE.md)

- **Daily log file name = Edith's Pacific date** (America/Los_Angeles), including evening work after 16:00 PST when
  the UTC date is already tomorrow. **Times inside are UTC with a Z**, read from a clock, never guessed.
- **One `###` per topic**, with who and a time span in the heading (`(Lumi, Edith asked, ~15:40–16:07Z)`), then
  bullets: what changed, file paths, commits, and **whether it was tested** (said plainly when it wasn't).
- **`*(Edith)*`** marks what Edith did herself. She is "Edith" in every shared file. **No secrets** (at most the
  last 5 characters of a key).
- **`## 📌 To do` only points at task IDs**; to-dos live in the task lists, never in a log.
- **App logs:** newest first, one `##` per day, a short entry for any work on that app **in the same pass** as the
  daily log; what changed (files, commits, deploys) and whether it was tested.
- **Change logs:** every change to a **live** system; entry heading `### <UTC> · <🕓 planned / ✅ done / ↩️ undone /
  ⏹️ not done / ⏳ temporary> · <title> (<who>)`; **old value → new value** (the undo), why, tested; the old value is
  written **before** a planned change; newest first; rotated by hand into `(archive <yyyy>)` files that keep the
  live file's ID.
- **Same pass:** one piece of work is written into the daily log, the app log, the change log, a Steps taken bullet
  on the task, the scratchpad board's STATE note, and (when notable) AGENT_HANDOFF's START HERE.

### 1.3 What one piece of work costs today

Today's SY-23 deploy (SynchroHRM `9b92dc7`, 18:45Z) was written up in: the daily log 7627, the SynchroHRM app
log 7428, **two** change logs (7518 SynchroHRM, 7521 Mnemerynne for the API operation), SY-23's steps in 7393,
and the board `sy-23-resent-reports-dont-update-netsuite`. That is **six places** for one deploy, each opened,
read whole, edited and saved, with the time and the "tested" line typed again each time.

### 1.4 Pain points found

| # | Pain point | Seen where |
|---|---|---|
| P1 | **The same work written into 3–6 places**, by hand, in different words | §1.3; MN-25 is in 7627, 7430, 7521, 7391, START HERE 7385 and its board |
| P2 | **Edit conflicts.** A log is one file; every writer reads it all and saves it all. Three Lumis wrote 7627 at once today and one got a conflict. A save based on an older copy can undo someone's change (it happened to plan 7629 today) | 7627, 7629 |
| P3 | **Dates and times typed by hand.** `~15:40–16:07Z` spans are estimates; the Pacific-date rule is easy to get wrong (2026-11-23 evening work sits in 2026-11-24's file); the year/month/day folders have to be found or made first | 7627, 7379 "Times and dates" |
| P4 | **Long files.** Reading a log to add one line costs the whole file (7627: 175 lines; 7430: 139 lines of very long bullets). Change logs need rotating by hand | 7627, 7430, 7579 |
| P5 | **Log entries and task IDs aren't linked.** "MN-25" in a log is just text: from MN-25 you can't see its log entries, and from an entry you can't see whether MN-25 is still open | every log |
| P6 | **Stale lines.** An entry that says "not deployed yet" stays wrong after the deploy (7430's Phase 1 bullet); 7627's 📌 To do still points at MW-02/MW-03, which were ticked hours ago. Planned change-log entries have to be found and flipped by hand | 7430, 7627 |
| P7 | **Format drift.** `Tested:` / `**Tested:**` / `Not tested:` / buried in a sentence; topics out of time order; who-marks written differently | 7627, 7430 |
| P8 | **"Same pass" is only a rule.** Nothing notices a live change with no change-log entry, or an app entry with no daily entry | 7379 ("a live change with no change-log entry is a bug") |
| P9 | **No way to ask the logs a question** short of reading files: "what wasn't tested this week?", "which changes are still 🕓 planned?", "everything on NW-28" | — |

### 1.5 What already exists in Mnemerynne (to reuse)

- **`tasks.db`** (`migrations/tasks/0001–0003`, `tasklists_store.py`): a feature database, one transaction per
  change (`BEGIN IMMEDIATE`), times and names stamped by the server, an append-only `task_events` history with undo,
  item revisions for stale-edit refusal.
- **Byte-exact Markdown round trip** (`tasklists.py`): items keep their Markdown as typed plus columns read from it,
  so a list read in and written back out is the same text. Proven on all 25 real lists before the move.
- **Live files** (`tasklists_files.py`): after each change the current text is saved into the list's file as a new
  version, so Files, search, the drive, Versions and `open_file` by ID keep working; **text saves are refused**
  (`editing._tasklist_lock`).
- **The one-shot move** (`tasklists_move.py`, `mnemerynne tasklists-move --dry-run`) with a byte-for-byte audit.
- **The worker's day jobs** (`hitlists.sweep` at 22:30 PT already makes tomorrow's day folder and hit-list file).
- **The Tasklists page** laid out like Files (places left, items middle, details right; one pane on phones).
- **MCP task tools** (connector 1.11.0) with `name=` / `for_whom=` stamps.

---

## 2. Where the entries live

### 2.1 A log entry is the unit

One **entry** = one piece of work worth recording (what a bullet or a `###` paragraph is today). It's written
once and shown in every log it belongs to.

**Recommended: new tables in `tasks.db`** (migration `tasks/0004_worklogs.sql`) rather than a new `logs.db`:
entries point at task items all the time (P5), the task page shows them, and both share the stamping, history and
live-file code. One database means those joins are ordinary SQL. (A separate `logs.db` is the alternative; see Q1.)

| Table | What it holds |
|---|---|
| `log_books` | One row per **log**: kind (`daily` / `app` / `change`), title, the side's library (IT-OPS / SGC-OPS), its folder, its **live file ID** (7430, 7521 … unchanged), the header text (the "What this is" block), which task-list prefixes feed it (`MN` → Mnemerynne app log + change log), its timezone, a revision |
| `log_days` | One row per **daily log**: the Pacific date, its book, its day folder and live file (7627 …), its intro line if any |
| `log_topics` | A **topic** on a day = today's `###`: its heading, its main task ref, its position. Entries about the same thing on the same day gather under one topic |
| `log_entries` | One row per entry: **time (UTC, server clock)**, the **Pacific day** it belongs to, **who** (stamp name), **for whom**, **by Edith** flag (renders *(Edith)*), via (page / tool / import / automation), the topic, a title, the body (Markdown, as typed), **tested** (`yes` / `partly` / `no` / `n/a`) + the tested note, struck/corrected, a revision |
| `log_changes` | The change-log part of an entry (one row when the entry is a change): **system** (the change log's book), **status** (🕓 ✅ ↩️ ⏹️ ⏳), **old value**, **new value**, **undo**, **why**, when it went live |
| `log_refs` | The task IDs an entry is about (`W-58`, `MN-25`, `SY-23` …), so an entry shows on its task and the task's state shows on the entry |
| `log_links` | Links: commits (`9b92dc7`), releases, files (by ID), tickets, URLs, other entries |
| `log_placements` | Which books an entry appears in (daily, one or more app logs, one or more change logs) |
| `log_events` | Append-only history like `task_events`: who changed which entry, when, before → after; any change can be undone |

Like the task items, an entry keeps its **Markdown as typed** (so imported entries come back out byte for byte) plus
columns read from it. New entries are written from their fields, so every new entry looks the same (P7).

### 2.2 Writing: small changes, never whole files

- Every change is **one small operation** in its own transaction: add an entry, add a line to an entry, set
  tested, flip a change's status, correct or strike an entry, move it to another topic. Nobody sends a whole log
  back, so two Lumis writing the same day never collide (P2).
- **Appends never conflict.** An edit that replaces text carries the entry's revision; if someone changed that
  entry in between, the edit comes back with the current entry instead of overwriting it.
- **Times and days come from Mnemerynne's clock** (P3). The day is Edith's Pacific date, worked out by the
  server, so evening work lands in the right file without anyone thinking about it. A topic's time span
  (`15:40–16:07Z`) is drawn from its first and last entry, so there are no more `~` guesses. A `day` can only be
  given to back-fill a past day, with a reason, and that shows in the history.
- **Who:** the same stamp rule as Tasklists (a person's display name; an agent's claimed name, e.g. "Lumi", or
  its label). `by_edith=true` (or Edith writing on the page) renders *(Edith)*.
- **Secrets check:** before saving, the text is scanned for things that look like keys, passwords or tokens
  (the same kinds of patterns the security feeds already know). A hit is refused with "looks like a secret: keep
  at most the last 5 characters".

### 2.3 Live log files: every file ID keeps working

Each log keeps its file and its ID. Whenever an entry changes, the log's current text is **drawn from the
database and saved into the file** (write-through, like the live task lists), so Files, the wiki, search, the
desktop drive, Versions and `open_file` by ID all keep working, and old prompts that read 7482 or a day's log by
ID see the same layout as today.

| Log | Its live file shows |
|---|---|
| Daily log | The day's file in its day folder, made by Mnemerynne on the day's first entry (year, month and day folders made too). `# Work Log: <Weekday>, <date>` → `## ✅ Done` → topics in **time order** (`### <title> (<who>, <first>–<last>Z)`) with their entries as bullets, *Tested* in the same place every time → `## 📌 To do` **drawn live** from the day's task refs that are still open plus a pointer to the hit list (P6) |
| App log | Its header, then `## <date>` per day, newest first, the app's entries as bullets |
| Change log | Its header, then `### <UTC Z> · <status> · <title> (<who>)` + Old / New / Undo / Why / Tested, newest first. The status shown is the entry's **current** status |

- **Text saves of a live log are refused** (the same lock as task lists), with a message pointing to the tools and
  the page. See Q3 for an append-only fallback for sessions that can't see the new tools yet.
- **Rotation becomes a view:** the live change-log file can show everything, or the last N months with a pointer
  to yearly archive views (`… (archive 2026)`, same naming as today's rule). Nothing is moved by hand. See Q9.
- Rewrites are **batched**: an entry change queues a rewrite of each affected file, and the queue writes each file
  once after a short pause (a few seconds), so 30 entries in a busy hour don't make 30 versions in a row.

---

## 3. The Work logs feature

### 3.1 MCP tools (connector 1.12)

One call files the record in every right place (P1). Same `name=` / `for_whom=` stamps as the task tools.

| Tool | What it does |
|---|---|
| **`log_entry`**(title, text, refs=[…], tested=`yes/partly/no/n-a`, tested_note, links=[…], apps=[…], topic=None, by_edith=false, step=None) | Adds a work entry to **today's daily log** (under the topic for its main ref, or a new topic), to the **app log** of every app its refs or `apps` name (`MN-25` → Mnemerynne 7430, `SY-23` → SynchroHRM 7428), and links it to each ref. Returns the entry ID and every place it was filed |
| **`log_change`**(system, title, old, new, undo, why, status=`planned/done/temporary/…`, tested, tested_note, refs, links, by_edith) | Adds a **change-log entry** to that system's change log (by name or prefix: `Network`, `NW`, `7513`), and the matching line in today's daily log and app log, in one call. `status="planned"` keeps it 🕓 until flipped |
| **`update_log_entry`**(entry_id, add_text / tested / status / correct / strike / link / refs / at, revision, full) | Adds a line to an entry, sets tested, **flips a planned change to done / not done / undone** (P6), corrects/strikes it, or corrects its time (`at`, 1.14). `full=true` answers with the whole text. The history keeps the old wording |
| **`get_log`**(day="today" / date, side, who, ref, app) | The day's log as short entry summaries with IDs (not the whole text unless asked), so reading costs little (P4). `app=` gives an app log's recent days; `system=` a change log's recent entries |
| **`find_log_entries`**(text, ref, app, system, who, since, tested, status) | Questions over every log: "not tested since Monday", "changes still 🕓 planned", "everything on NW-28" (P9) |
| **`create_log`**(kind, title, library, folder, prefixes) / **`import_log`**(file_id, dry_run) | A new app log or change log (a new app the same day, as the rules ask), or turn one written as a plain file into a live log, same ID: the same pattern as `create_tasklist` / `import_tasklist` |

`step=` on `log_entry` / `log_change` (optional) also adds a **Steps taken** bullet to the ref's task with
`add_step`, so the task list (and the Atera sync) gets the one-line version in the same call (see Q5).

**Before vs after for one deploy:** today six opens/edits/saves (§1.3). After: one `log_change(system="SynchroHRM",
…, refs=["SY-23"], step="Deployed 9b92dc7")`, plus `update_log_entry` once it's checked.

### 3.2 The page (flower menu → **Logs**, right after Tasklists)

Laid out like Files and Tasklists: places left, entries in the middle, details right; one pane at a time on phones.

- **Left (places):** *Today*, *Yesterday*, a small calendar of days; **App logs** (Mnemerynne, SynchroHRM, …);
  **Change logs** grouped *Infrastructure* / *Software*; saved views: **Not tested**, **Planned changes**,
  **Edith's**, **This week**.
- **Middle:** the chosen day or log as topics and entries, newest first or in time order (toggle). Each entry
  shows its time, who, a **tested** badge, **ref chips** that carry the task's colour and ✅ (P5), and link chips
  (commits, files). Filters: who, ref, app, tested, status, text.
- **Right (details):** the whole entry, its links, the tasks it refers to (with their state), the places it's
  filed, its history with undo, and **Edit** (fields + a Markdown body with Visual/Source, like the editor).
- **Write:** an *Add entry* form for people (Edith's entries are marked *(Edith)* by her sign-in); *Add change*
  with Old / New / Undo / Why. Quick actions on a planned change: *Mark done*, *Not done*, *Undone*.

### 3.3 Logs on the tasks

- The **Tasklists details pane** gets a **Log** section: every entry that names the item, newest first, with its
  day and who, so a task's whole story is one click away.
- **`get_task`** returns the item's last few log entries (IDs + one line each).
- A **hit-list row** shows a small "logged today" mark when its task has an entry today.

### 3.4 Keeping "same pass" honest (P8)

A **Health** view (like Tasklists' Health) lists: change entries still 🕓 planned after a day; deploy-looking
entries (a commit or "deployed") with no change-log placement; entries with `tested` not set; app entries with no
ref. It reports; it doesn't change anything.

### 3.5 Permissions and sides

- Same model as today: whoever can edit the log's folder can add entries to it; whoever can read it can read them.
- **SGC** (BeepDrive / SadGirlsNAS) gets the same feature in its own Mnemerynne, with its own books (SGC daily
  logs, SNW/SBK/… change logs). The two sides never mix, as Hard rule 21 says.

### 3.6 What stays as it is

- **Task lists** stay the home of to-dos; a log never holds one.
- **The scratchpad** stays the fast lane (claims, STATE notes). A `DONE` note can name the entry ID instead of a
  log file.
- **AGENT_HANDOFF** stays text for now. Later (phase 5, Q8) START HERE's *Recent changes* could be drawn from
  entries marked `handoff=true`.

---

## 4. What changes for agents and automations

- The CLAUDE.md sections on daily logs, app work logs and change logs shrink to: **"after each meaningful task,
  `log_entry`; for every live change, `log_change` (planned first, then flip it); read a day with `get_log`."**
  No more finding the day's file, making folders, opening files before editing, or typing times.
- 7379 (record keeping), 7456 (people's guide), README 7432, index 7579 and START HERE 7385 get a "since <date>"
  section, like the task lists did.
- **Automations that read logs by ID** (the handoff refresh 7386, the morning audit 7277 reading change logs, the
  roll-up) keep working, because the files keep their IDs and layout. Each one gets checked in the move's dry run.
- A session whose connector predates 1.12 can't see the tools. Its text edit is refused with a clear message, or
  takes the append-only fallback if Edith picks it (Q3).

---

## 5. Moving the logs over

Same pattern as the task-list move: **dry run, byte-for-byte audit, one-shot move at a quiet time, same IDs.**

| Log | Recommended |
|---|---|
| **Change logs** (15 + archives) | **Imported in place.** Their entries are already regular (`### time · status · title (who)` + bullets), so each becomes an entry with its change fields read from it, Markdown kept as typed. The file is drawn back out and must equal the original byte for byte before the move |
| **App logs** (6) | **Imported in place**: each `## <date>` and its top-level bullets become entries (nested lines kept as typed). Refs are read from the text (`MN-25`, `SY-23`) to link old entries to their tasks |
| **Daily logs** | **Past days stay as they are** (closed days, ordinary text files, still searchable). Live daily logs start on the **cut-over day**, chosen as a day boundary (after the 22:30 PT carry-over), so no day is half text and half live. Optionally import the last few weeks so the task Log sections aren't empty (Q4) |

- Before the move: a backup of every file to Edith's PC (as for the lists), then `mnemerynne worklogs-move
  --dry-run` (every log through the database and back, compared byte for byte), then the move, then the audit.
- **Undo:** delete the log rows and the files are already the current text; every file's Versions also has it.

---

## 6. Phases

| Phase | What | Done when |
|---|---|---|
| 1 | **Store + format:** `0004_worklogs.sql`, `worklogs.py` (read/write the three layouts byte-exact), `worklogs_store.py` (add, update, flip, strike, undo, placements, refs, day from the Pacific clock) | Every real change log, app log and the last 30 daily logs (copies outside the repo) go through the database and back byte for byte; concurrent adds to one day never lose an entry |
| 2 | **Tools + live files:** connector 1.12 (`log_entry`, `log_change`, `update_log_entry`, `get_log`, `find_log_entries`, `create_log`, `import_log`), write-through with batching, the text-save lock, day-folder creation, the secrets check | Full suite passes (parallel); a dry run against copies of the real logs |
| 3 | **Page + task links:** the Logs page, the Log section on tasks, `get_task` entries, Health | Checked in a browser preview at desktop and 375 px |
| 4 | **The move:** dry run, move at a day boundary, audit; rules docs (CLAUDE.md, 7379, 7456, 7432, 7579, START HERE); automations checked | Audit passes; one real day logged only through the tools |
| 5 | **Extras:** handoff *Recent changes* as a view, SGC/BeepDrive, yearly archive views, hit-list marks | As Edith picks |

### 6.1 Build status (2026-12-01, phases 1–3 built, uncommitted, not deployed)

- **Phase 1 ✅** `mnemerynne/migrations/tasks/0004_worklogs.sql` (log_books, log_sides, log_sections, log_entries,
  log_changes, log_refs, log_links, log_placements, log_events), `FeatureDb("tasks")` user/folder columns,
  `mnemerynne/worklogs.py` (parse/render byte-exact, change headings, refs, tested, drawing new entries),
  `mnemerynne/worklogs_store.py` (import/export, add_entry filing daily + app + change logs in one transaction,
  update_entry: add line, tested, status flip, correct with revision, strike, link, refs; move, undo, Health, the
  secrets check, the Pacific day). **All 15 change logs, 6 app logs and 9 daily logs (copies outside the repo in
  `C:\Scripts\erinne-worklog-samples`) go through the database and back byte for byte;** 10 concurrent adds lose
  nothing. *Built differently from §2.1:* one `log_books` row per **day's** daily log (kind daily + day) instead of a
  separate `log_days` table, and a `log_sides` table for each library's Daily Work Logs folder.
- **Phase 2 ✅** connector **1.12.0**: `log_entry`, `log_change`, `update_log_entry`, `get_log` (with `mine`),
  `find_log_entries`, `create_log`, `import_log` (connector-only: in `agent.CONNECTOR_ONLY_TOOLS`), `get_task` shows a
  task's last log entries, server instructions; `mnemerynne/worklogs_files.py` (write-through, batched: a log written
  in the last 20 s waits for the worker's sweep, every 20 s; day folders made on the day's first write; today's live
  📌 To do follows the tasks); `editing.live_log_kind` + `_worklog_lock` (text saves refused) + `_worklog_fallback`
  (Q3: text appended at the end of a daily log becomes an entry); the drive shows live logs read-only; the Claude
  Desktop extension's manifest lists the tools.
- **Phase 3 ✅** the **Logs** page (`web/worklogs.py`, `templates/logs.html`, `static/logs.js`, CSS, help
  user/148): places (today, days, app logs, change logs, views, Health, admins' *Where daily logs go*), entries by
  topic or day, details with flip/tested/add line/correct/strike/undo, **Everyone's / My work logs** (Q6), Who,
  Tested and search filters; the **Log** section on tasks in Tasklists. Checked in a browser preview at desktop and
  375 px (`python/logs_preview.py`, launch config `mnemerynne-preview-logs`, port 8789).
- **Deployed `ebbd071` 2026-12-01 22:11Z** after Edith checked phase 3 in the local preview.
- **Ticked tasks (Edith, 2026-12-01, via the Tasklists session):** "when a task is completed, it moves to a completed
  section on the log". `tasks/0005_worklog_ticks.sql` (log_cursors, log_task_ticks) + `worklogs_store.log_ticks`, run
  by the worker every 20 s: each `task_events` tick after the cursor (never `legacy` history) becomes one entry in that
  day's daily log under **☑️ Completed tasks** (above 📌 To do; the list and the closing step) and in the app's log,
  exactly once; an undone tick or a later reopen strikes it; ticks with no side, or before the side's `live_from`
  (a new side starts the day it's set up), are passed over. The task lists' code doesn't call into the logs.
- **Before it's useful on the box (phase 4):** set IT-OPS's Daily Work Logs folder on the page (admins), and import the
  change and app logs (`import_log`, dry run first). Until then the page is empty and nothing changes for anyone.

---

### 6.2 Fixes from the first day of use (connector 1.14, MN-26 feedback 2026-12-01)

Four work Lumis used the tools all afternoon and wrote up what went wrong (MN-26 steps). Fixed:

- **Import:** times only from a heading or a bullet's own leading time (`worklogs.entry_at`), never from IDs or dates
  in the text; follow-on bullets (**Tested:**, **Next:**, Details …) stay lines of the entry above
  (`worklogs.is_follow_on`); a time-led bullet's title is the words after its time; *who* is a name, with the phrase
  kept in `log_entries.who_note` (`tasks/0006_worklog_who_note.sql`); Lumi's and Edith's imported entries belong to
  the importer, so `get_log(mine=true)` finds them; the text is stored without its leading "- "; "Not checked" reads
  as not tested. Still byte for byte.
- **Repair:** `mnemerynne worklogs-repair [--book N] [--dry-run]` (`worklogs_repair.py`) fixes the entries already
  read in, book by book, and keeps a book only if its text comes out byte for byte the same.
- **Tools:** `edit_step` (correct or strike a task's step), `update_log_entry(at=…, full=…)`, numeric file IDs in
  `links` (they failed with an empty error), a heads-up on a likely double (same title the same day), "edith" stamped
  "Edith", `get_log` puts entries with no time last, `update_hit_list` says when the tasks decide `done`, and the
  refusal for a live log or list says to reconnect the connector when the tools are missing.
- **Not reproduced:** code spans losing their backticks (entry 568). They survive the store and the drawing, so the
  text probably lost them before it reached Mnemerynne. Worth checking against that entry on the box.

## 7. Risks

| Risk | What we do about it |
|---|---|
| Old free text doesn't parse cleanly (app logs have very long, nested bullets) | Entries keep their Markdown as typed; only the columns are read from it. The byte-for-byte audit must pass before anything moves |
| Too many tiny entries make the daily log noisy | Entries gather under topics (one `###` per ref per day); `update_log_entry(add_text=…)` adds a line to an entry instead of a new one |
| Version spam on busy days | Batched write-through (§2.3) |
| Agents in older sessions can't see the tools (this happened today with the task tools) | A clear refusal message, and optionally the append-only fallback (Q3) |
| Automations that parse log files break | Same IDs and layout; each one checked in the dry run (§4) |
| `log_entry` filing into an app log wrongly (a ref that doesn't map to an app) | The prefix → book map is shown and edited on the page; the tool's answer lists every place it filed, so a wrong one is seen at once and can be moved |
| A secret slips into an entry | The secrets check on save (§2.2); entries can be struck, and the history is admin-only for struck text |
| Two databases' worth of load on `tasks.db` | Log writes are small appends; WAL readers never wait. If it ever matters, the tables move to their own `logs.db` without changing the tools (Q1) |

---

## 8. Open questions for Edith (answered 2026-12-01)

| # | Question | Recommended | Edith (2026-12-01) |
|---|---|---|---|
| Q1 | Entries in **`tasks.db`** beside the lists, or a new **`logs.db`**? | `tasks.db` (entries and tasks are joined all the time) | **Beside the lists, in `tasks.db`**: it makes it easier to automate turning work logs into task lists |
| Q2 | The page: its own **Logs** item after Tasklists, or a pane inside Tasklists? | Its own page, plus the Log section on each task | Recommended (own Logs page + Log section on tasks) |
| Q3 | Text edits to a live log: **refused** like task lists, or allow an **append-only fallback** (text added at the end of a day's file becomes a new entry) for sessions without the tools? | Refused, plus the append-only fallback for daily logs only | Recommended (refused + append-only fallback, daily logs only) |
| Q4 | Past daily logs: leave them as archives, or **import the last few weeks** so tasks show their history? | Leave them; import from 2026-11-24 (when the day-folder layout began) if you want task history | Recommended (leave them; import from 2026-11-24 for task history) |
| Q5 | Should `log_entry` also add a **Steps taken** bullet to the task (the Atera sync posts steps to tickets)? | Only when `step=` is given; the task's Log section shows the rest | Recommended (only when `step=` is given) |
| Q6 | **One shared daily log** per side per day (as now, everyone in one file), or one per person? | One shared, with a *who* filter on the page | Recommended (one shared log per side per day), **plus a filter for "my work logs" vs "everyone's"** on the page and in `get_log` / `find_log_entries` |
| Q7 | The daily **📌 To do**: drawn live from the day's open refs + the hit list? | Yes | Recommended ("the rest are fine") |
| Q8 | AGENT_HANDOFF **Recent changes / Handoff log** drawn from entries marked `handoff`, now or later? | Later (phase 5) | Recommended ("the rest are fine") |
| Q9 | Live change-log files: show **everything**, or the **last 12 months** with yearly archive views (no more rotating by hand)? | Last 12 months + yearly archive views | Recommended ("the rest are fine") |
| Q10 | A planned change that goes live: **flip the same entry** (history keeps "planned at …") or add a second ✅ entry? | Flip the same entry | Recommended ("the rest are fine") |
| Q11 | The secrets check: **refuse** the save, or save and warn? | Refuse, with the reason | Recommended ("the rest are fine") |
| Q12 | SGC/BeepDrive at the same time as IT-OPS, or after? | After the IT-OPS move has run for a week | Recommended ("the rest are fine") |
