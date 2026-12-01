# Plan: Tasklists (a task-list database, the `.mtl.md` format and a Tasklists page)

*Proposal written 2026-12-01 by Lumi for Edith. **Nothing is built.** No code changes until Edith approves.
Copy in IT-OPS: Documentation/Software/Mnemerynne, "Mnemerynne Tasklists Feature Plan (2026-12-01).md" (file 7628).
Tracked as MN-25 (7391).*

Edith uses task lists more than any other part of Mnemerynne. Today they are ordinary Markdown files, kept by
hand by Edith, several work-Lumi sessions, home Lumi and three automations, all following the strict rules in
AGENT_HANDOFF 7379 and 7441. This plan moves the lists into a database of their own (`tasks.db`, one writer, a queue
of small changes, so nothing collides), builds every view of a list from it, keeps `.mtl.md` Markdown as the
export/import format (and what old prompts see when they open a list by ID), and adds a WYSIWYG editor like the
Markdown editor. Mnemerynne then does the bookkeeping that people and agents now do by hand.

*Revised 2026-12-01 ~16:35Z after Edith's decisions: extension `.mtl.md`; the database is the truth, not the files.
Revised again ~16:45Z with Edith's answers to the open questions (§7): menu, scratchpad links, colours + criticality,
⏸️ kept, stamps, exports kept for good, a one-shot move + audit, hit lists in the database, SGC too; and Atera kept
in sync with the lists (§3.9).*

---

## 1. How task lists are used today (studied 2026-12-01, read only)

### 1.1 The lists

| What | Where | Notes |
|---|---|---|
| Work list (W-) | 7356 + COMPLETE 7357 + CHANGELOG 7358 | Edith's IT to-dos. Open items only, 161 lines today |
| Hardening (T-) | 7250 + 7276 + 7275 | Security work. 403 lines. The Morning Security Audit edits it every day |
| 13 app lists (MN-, SU-, SY-, GS-, TS-, NW-, DMZ-, TG-, BK-, PH-, WZ-, AD-, VW-) | *Task Lists/Infrastructure* 4049 and *Task Lists/Software* 4050 | One file each: open sections by colour, a ✅ Done section and a Change log at the bottom |
| Roll-up | 7454 | Read-only. Rebuilt every hour, 06:30–17:30 PT on weekdays, by Automator #6 (prompt 7455). It was on run 129 today, with 247 open items |
| Hit lists | `Work Logs/Daily Work Logs/<yyyy>/<mm>/<date>/<date> - Hit list.md` | The day's plan as table rows that name item IDs. The Nightly WorkLog Cleanup (7361 step 7) carries unfinished rows forward |
| Scratchpad boards | `read_scratchpad` | One board per item (`w-58-set-up-three-computers`), with CLAIM and STATE notes (rules 7441) |

SGC (home) uses the same layout on SadGirlsNAS: tasklist 360657 (S-) and the SNW-, SBK- and other S- lists.

### 1.2 The conventions

- **The file:** front matter `checkboxes: emoji`, a `# 000 - … TASKLIST` title, then a header of bold lines:
  **Records:** (links), **Scope:** with the prefix and **Next free: MN-25**, **Last updated:**, a **Legend**
  and **How to update**.
- **Sections by colour:** `## 🔴 Today / next`, `## 🟠 This week`, `## 🟡 This month`, `## 🟢 When there's time`,
  plus `📎` pointer sections and `## ✅ Done` / `## Change log` in app lists.
- **An item** is a top-level bullet: `- <box> **<PREFIX>-<n> <title>.** <description> *(added yyyy-mm-dd, log …)*`.
- **The box** is one of 🟥 today · 🟧 this week · 🟨 this month · ⬜ or `[ ]` when there's time · 🔚 last
  (hardening only) · ✅ done. In 7250 the same colours also mean *criticality* (critical, high, medium). The box
  and the section heading are supposed to agree. The MN change log has "Colour corrected to 🟨 to match its
  section", so sometimes they don't.
- **Done stamp:** `✅ … *(done YYYY-MM-DD, who, was 🟧)*` on the first line. Unticking puts the colour back from
  `was`. Never remove the `was` part.
- **Progress:** `**Steps taken:**` (sometimes without the bold) with one nested bullet per update, oldest
  first, ending `*(date time Z, who)*`. Corrections are written as ~~strike~~ plus "corrected …".
  Inline status markers: ⏸️ waiting, ▶️ unblocked, ⚠️ problem, ✅ step done, ⏹️ not done.
- **Links:** `(parent W-23)` / `(parent T-41)` on granular items. When the child finishes, add one Steps taken
  bullet to the parent. Also Atera tickets (`#538`), boards (`Board: w-35-…`), file IDs and other items
  (`see W-03`).
- **Sub-tasks:** nested `[ ]` bullets inside an item (W-58: three computers).
- **Who:** `(Lumi)`, `(Edith)`, `(Edith/Lumi)`, `(Lumi, for Edith)`, `run 18` for the audit.
- **Times:** UTC with a Z, read from a clock. Daily files use the Pacific date.

### 1.3 The bookkeeping one change costs today

To tick one W-item, an agent (after claiming its board) has to:

1. `open_file` 7356 right before editing, change the box, add the stamp and a Steps taken bullet;
2. rewrite the **Last updated** line (on 7356 it is now one ~6,000-character paragraph of "Earlier: …" history);
3. add a line to the CHANGELOG 7358;
4. maybe add a step to the parent item, or to a child in an app list;
5. update the daily log, the app work log, AGENT_HANDOFF and the scratchpad STATE, then resolve the board.

Then the roll-up (hourly) and the end-of-day move (22:30 PT) parse the Markdown again with long prompts. The
move copies each finished block to COMPLETE, checks it, deletes it from the master and logs it.

### 1.4 Pain points found

| # | Pain | Evidence |
|---|---|---|
| P1 | **Edit conflicts.** Every writer must open right before editing and retry on a version conflict. Agents edit whole lines by text match, and the roll-up and the move retry up to 3 times | Rules in 7361 §5, 7455 §6, CLAUDE.md |
| P2 | **Moving by hand.** No automation moves app-list items. Every app list's ✅ Done is "_(nothing yet)_" while items finish. Hit-list carry-over is done by an LLM parsing tables | 7379 "No automation does this yet"; 7391 Done section |
| P3 | **Numbering by hand.** "Next free" is edited by hand and goes stale. T-43 was used twice (one became T-88). The rules page still says "next W-24" and "next T-77". SY- numbers are split across two files | 7250 header; 7379 line 22; 7455 note on SY- |
| P4 | **Parsing Markdown with prompts.** The roll-up reads ~1,400 lines across 15 files every hour, 12 times a weekday, to rebuild a page that a database query could make. Its rules for "what is an item" are written three times (7455, 7361, the checkbox code) and differ slightly | 7455 §3, 7361 §1, `markdown._tasks` |
| P5 | **History in the header.** The "Last updated" lines carry every change ever made. CHANGELOG files repeat the same facts a third time | 7356 line 8; 7250 line 7 |
| P6 | **Guessed times.** Many stamps are later "corrected: a guessed time" | 7356 line 8, 7358 |
| P7 | **Colour vs section drift.** The box and the heading disagree; the roll-up has to choose | 7391 change log |
| P8 | **Claims live elsewhere.** Every item, even a one-line tick, needs a board and a claim first, in a separate tool, named by hand | 7441 §2.5 |
| P9 | **Items grow very long.** W-27 has 19 Steps taken bullets; W-14 has corrections on top of corrections. Nothing folds older steps away | 7356 |
| P10 | **Two meanings per colour** in 7250 (urgency and criticality), and "waiting on" lives only in prose (⏸️) | 7250 legend |
| P11 | **The existing ticking misses some boxes.** In `ingest/markdown.py`, ⬜ and 🔚 aren't open markers (only `[ ]`, 🟥, 🟧, 🟨). The stamp's "who" is the username (`edith`), not "Edith"/"Lumi", and the date is the box's date, not the Pacific date | `_COLOURS`, `_stamp_name`, `_today` |

### 1.5 What already exists in Mnemerynne

- **Clickable boxes** (2026-11-19): `markdown.render_html(tasks=True)` draws task items as checkboxes in the
  file view, the wiki and the editor preview. `markdown.toggle_task` re-parses the file and refuses a stale line,
  writes ✅ + `*(done …, who, was 🟧)*` and restores the colour on untick. `POST /api/files/{id}/tasks`
  saves it as a version (409 if the file changed). Front matter `checkboxes: emoji` turns on the coloured boxes.
- **Versions** for every save (`editing.replace_content`), the **scratchpad** (`scratchpad.py`, claims that run
  out after 120 minutes, directions), **proposals**, the **flower menu** (`web/templates/_nav.html`, the
  `nav_tabs` list), and the **desktop app**, which shows the same pages.

---

## 2. Where the lists live: the `tasks.db` database

**Decided by Edith (2026-12-01):** the lists are kept in a database of their own, and every view of a list is
built from it as it's needed. Markdown is the **export and import** format (`.mtl.md`), not a second copy kept
in step.

### 2.1 `tasks.db` is the truth

Its own SQLite file, like the other features in the services rewrite (`games.db`, `rooms.db`, `automations.db` …),
opened through `db.py`, so it runs in **WAL** mode like the rest: readers never wait for a writer.

| Table | What it holds |
|---|---|
| `task_lists` | One row per list: title, prefix (`W`), **next number**, timezone, the header text (Purpose, Legend, How to update, Records), the live file's ID (§2.3), the list's **revision** |
| `task_items` | One row per item: number, title, description (Markdown), colour, done + when + who + `was` colour, added + note, owner, due, waiting on, **criticality**, ticket, scratchpad board, parent, position in its section, other fields (JSON), the item's **revision** |
| `task_subtasks` | The nested `[ ]` / ✅ lines under an item, in order |
| `task_steps` | The **Steps taken** bullets: text (Markdown), time (UTC), who, "for whom", struck/corrected |
| `task_blocks` | Free Markdown that isn't an item: a list's 📎 pointer section, an item's "**Do:**" numbered list, notes |
| `task_events` | Append-only history: who, through what (page, tool, import, automation), when, list, item, operation, old → new |
| `task_claims` | Who holds an item and until when (§3.6) |
| `hit_lists`, `hit_list_rows` | One hit list per person per day: rows that point at items (or free text), their order, time, how, done/carried (§3.8) |

Item text stays Markdown: titles, descriptions and steps are drawn with the same renderer as the file view
(`markdown.render_html`). So links, `code`, **bold** and file IDs look the same as today.

### 2.2 One writer, a queue of small changes

- The **tasklists service** runs as **one process** (`single=True` in `services/registry.py`) and is the only
  thing that writes to `tasks.db`. The page, the MCP tools and the scheduled jobs send it **operations**, and it
  applies them one at a time, in order, each in its own transaction.
- **Operations, not texts:** add item, edit title/description/fields, recolour, move or reorder, add/edit a
  step, add/tick a sub-task, tick, reopen, claim, edit the header, import. Nobody sends a whole list back, so
  there is nothing to collide.
- **Next free number** is taken inside the same transaction that adds the item. Two writers can never get the
  same W-number again (P3).
- **Times and who** are filled in by the service from its own clock, which ends guessed times (P6). **Who**
  (Edith, 2026-12-01): a person's display name; an agent's stamp is **the name it claims** (e.g. "Lumi", if
  someone personalised their agent) when it gives one, otherwise its **agent label** (`work-lumi:teamsync`). Agents
  can add "for Edith" / "(Edith)".
- **Same-item edits:** an edit that replaces text (title, description, a step) carries the item revision it was
  based on. If someone changed that item in between, the edit comes back with the current item ("changed by Lumi
  12 s ago") instead of overwriting it. Appends (a new step, a tick, a new item) never conflict.
- Waiting writers just wait their turn in the queue; they never get "database is locked".

### 2.3 Live list files: every file ID keeps working

Each list keeps **its file entry and its ID** in IT-OPS (7356 stays 7356), renamed to `000 - WORK TASKLIST.mtl.md`.
The file has no stored text of its own: whenever it's opened, Mnemerynne **draws it from `tasks.db`** in the
`.mtl.md` format (§2.4).

| Who opens it | What happens |
|---|---|
| Files, the file view, the wiki | The list as it is right now, with clickable boxes (each click is an operation) and an **Edit** button that opens the tasklist editor (§3.2) |
| `open_file` (agents, prompts) | The current `.mtl.md` text. Old prompts that read by ID keep working |
| `edit_text`, the drive, a text upload | **Refused outright** (Edith, 2026-12-01), with a pointer to the task tools and the editor |
| Search | Re-indexed after each change, so search and Erynne find items as before |
| Download, the desktop drive | The current text, read-only |
| Versions | Replaced by the item history (`task_events`) with per-change undo, plus the nightly exports |

COMPLETE (7357, 7276), CHANGELOG (7358, 7275) and the roll-up (7454) become **live views** the same way. They
keep their IDs, and they're drawn from the done items and the history (§3.4).

### 2.4 The `.mtl.md` format (export, import, and what `open_file` shows)

**Extension `.mtl.md`** (Edith's choice): `.mtl` says Mnemerynne Task List, and because the name still ends in
`.md`, an exported list opens as Markdown everywhere (Notepad, GitHub, the editor, search). A bare `.mtl`
also clashes with 3D material files (Wavefront OBJ).

It is today's Markdown with a small structured layer. An export can be imported again with no loss:

```yaml
---
kind: tasklist
checkboxes: emoji
prefix: W
next: 59
timezone: America/Los_Angeles
revision: 1843                 # the list's revision when it was drawn (the Source editor sends it back)
exported: 2026-12-01T16:30Z
---
```

```markdown
- 🟧 **W-58 Set up three computers.** Follow the New PC provisioning runbook (7264) for each. *(added 2026-11-30, log 2026-11-30)*
  [owner:: Edith] [due:: 2026-12-01] [ticket:: 538] [board:: w-58-set-up-three-computers]
  - [ ] Joseph's laptop
  - [ ] Spare laptop
  - [ ] New exec chef's computer
  - **Steps taken:**
    - Joseph's laptop joined to the domain. *(2026-12-01 17:05Z, Edith)*
```

- **ID, title, colour box, done stamp `*(done …, who, was 🟧)*`, added stamp, sub-tasks, Steps taken:** exactly
  as today, so the exports read like the lists Edith knows.
- **Fields:** one optional `[key:: value]` line (Dataview style): `owner`, `due`, `parent` (the old
  `(parent W-23)` is still read), `waiting`, `criticality`, `ticket`, `board`, `links`. Unknown keys are kept.
- **Colour = when, criticality = how bad** (Edith, 2026-12-01). Every item's box says *when* (🟥 today · 🟧 this
  week · 🟨 this month · ⬜ when there's time · 🔚 last). **Criticality** is its own field, on any list: critical /
  high / medium / low, drawn as a small chip (‼️ critical, ❗ high …) next to the title and filterable. The hardening
  list's colours move to it on import (its 🟥 = critical today, so both start the same and can then drift apart).
- **Waiting:** a `waiting` field (who or what it waits on, with a "waiting on" filter). **⏸️ stays** (Edith): an
  item with `waiting` set shows ⏸️ in front of its title, and ⏸️ / ▶️ / ⚠️ inside steps are kept as they are.
- **Sections** are drawn from the colours (🔴 Today / 🟠 This week / 🟡 This month / 🟢 When there's time / 🔚),
  so box and section can't disagree (P7). 📎 and note sections come from `task_blocks`.
- **Header:** Purpose, Legend and How to update come from the list's header text. **Last updated** is one line
  drawn from the newest event. History lives in `task_events`, not in the header (P5).
- **⬜ and 🔚** are real open boxes (P11).

**A real item converted (W-46, from 7356):**

```markdown
- 🟧 **W-46 Cameras upstairs: their own fiber strand, physically separate from the LAN (BiDi SFP pair).** The fiber from upstairs is one pair … *(added 2026-11-25, Edith asked; log 2026-11-25)*
  [waiting:: Rob (order the BiDi SFPs, plan 7527)] [links:: NW-26, 7527] [board:: w-46-camera-fiber-bidi-link]
  - **Do:** …
  - **Steps taken:**
    - …
```

**Exports:**
- On demand: **Export** on the page, or the `export_tasklist` tool. It saves a real `.mtl.md` file where you
  choose, or downloads it.
- **Nightly snapshot** of every list (and its COMPLETE/CHANGELOG views) into
  `Task Lists/_exports/<yyyy>/<mm>/<yyyy-mm-dd>/`: a readable copy that doesn't need the database, and a
  restore point. **Kept indefinitely** (Edith: they're small and the drive is huge).

### 2.5 Moving the lists over

1. **Importer + exporter first** (Phase 1), with round-trip tests on copies of every real list (7356, 7357, 7358,
   7250, 7276, 7275, the 13 app lists, 7454): import → export must equal the original, apart from the
   agreed normalising (front matter, a one-line Last updated, sections from colours).
2. **One shot (Edith, 2026-12-01): every list moves at once.** A quiet evening, after the 22:30 PT cleanup:
   - **dry run** of the importer on every list the day before: a report of items, steps and anything it couldn't
     place, for Edith to glance at;
   - pause Automator #6, the Nightly WorkLog Cleanup, the Atera ticket sync and the Morning Security Audit;
   - a **final export** of every list's old text (kept next to the new exports for good);
   - import every list (work, hardening, their COMPLETE and CHANGELOG, the 13 app lists, today's and tomorrow's
     hit lists), turn their files into live list files (same IDs, renamed `.mtl.md`);
   - switch the prompts and rules (7455 retired; 7361 retired; the Morning Security Audit, 7379, 7441, 7456, 7463,
     7378, 7385, 7580, CLAUDE.md, memory) to the task tools in the same pass, then unpause.
3. **Then an audit of what was missed:** for every list, compare the old text with the new export item by item
   (every ID, colour, stamp, step, sub-task, field, note) and list every difference; an agent reads the report
   and fixes or explains each one, and Health shows anything left. The audit report goes in
   *Documentation/Software/Mnemerynne*.
4. **SGC too** (Edith): the home lists on SadGirlsNAS (360657 and the S- lists) move the same way, on that
   instance, right after IT-OPS, with their own audit.
5. **Way back** if something is badly wrong: switch the live list files off, and the final exports become the
   lists again (plain `.mtl.md` files), with the automations unpaused.

---

## 3. The Tasklists feature

### 3.1 The page (flower menu → **Tasklists**)

A new row in `_nav.html` `nav_tabs`: `('tasklists', '/tasklists', 'Tasklists', true)`, placed right after
**Files** and **visible to everyone** (Edith, 2026-12-01). The desktop app gets it for free. **Today's hit list**
sits at the top of the page (§3.8).

- **Lists:** every list the person can see, grouped by library and folder, with counts per colour, claimed items
  and waiting items. **New list** (prefix, where its live file goes).
- **All open (the roll-up):** every open item from every visible list, grouped by colour, then by list (7454's
  order). Filters: colour, criticality, list or prefix, owner, waiting on, claimed or free, has a parent, due before, text.
  "🟥 since" and "stuck today" come from `task_events`. This is one query, so it **replaces Automator #6**.
- **A list:** opens in the editor (§3.2).
- **An item:** its text, fields, sub-tasks, steps, parent and children, claim and board, ticket, and its full
  history with undo.
- **Health:** imports that couldn't place something, a `parent` that doesn't exist, items 🟥 for more than a day,
  claims that ran out on unfinished work.
- Phone layout like the other pages (coarse-pointer sizes, a drawer for the item).

### 3.2 The tasklist editor (WYSIWYG, like the Markdown editor)

Same frame as today's Markdown editor (`/edit/{id}`, `editor.html` + `mdeditor.js`): the top bar with the list's
name, a status ("Saved 16:31"), the **Visual / Source** switch, Close. Two ways to edit the same list:

**Visual (the default, WYSIWYG).** The list looks exactly like the file view (sections by colour, emoji boxes,
stamps, chips, steps), and you edit it in place:
- **Click to type:** a title, description, step or sub-task turns into an editable line where it sits, with a
  small Markdown toolbar (bold, italic, code, link, bullet list). What you type is drawn as you type.
- **Boxes:** click to tick (stamp filled in); right-click or long-press for the colour menu (🟥 🟧 🟨 ⬜ 🔚). The
  item moves to its colour's section.
- **Steps:** "+ step" under an item, or Enter at the end of the last step, adds one stamped with the time and
  you. Older steps fold behind "show all 19 steps" (P9).
- **Items:** "+ item" at the end of each section adds one with the **next free number**, shown as soon as it's
  saved. A drag handle reorders it, or moves it to another section (recolour) or another list.
- **Fields** as chips (owner, due, waiting, ticket, parent…), each with a small editor. A parent chip links to
  the parent.
- **Saving as you go** (Edith, 2026-12-01): each change is an operation sent when you leave the line (or after a short pause), so
  there's no Save button in Visual mode and nothing to lose. Changes by others show up live on the items you
  aren't editing. If someone changes the item you're in, a bar on **that item** offers "keep mine / take theirs".
- Keyboard: Ctrl+S (save the current line now), Ctrl+Enter (tick), Alt+1…5 (colour), Tab/Shift+Tab (nest a step).

**Source.** CodeMirror with the list's `.mtl.md` text, as in the Markdown editor, for big rewrites and pastes.
- **Save** sends the text with the `revision` it was drawn from. The service imports it: parses it, compares it
  **item by item** with the list at that revision, and turns only the differences into operations.
- Items someone else changed since then get a per-item conflict bar (theirs / mine), like the file conflict bar
  today but for one item. Everything else saves.
- Text the importer can't place stops the save with the line number and why. Nothing is half-saved.
- Preview pane = the Visual view, read-only, as you type (the server's renderer, as now).

**Reuse:** `markdown.render_html` (item text, boxes), `tasks.js` (boxes), the CodeMirror setup and conflict bar
from `mdeditor.js`, `_width_picker.html`, the editor's CSS.

### 3.3 Permissions (unchanged model)

- A list belongs to its live file's folder. You see a list if you can see that file, and the roll-up shows only
  lists you can see.
- You can change a list if you may change files in that folder.
- **Claude** (the connector) changes a list only where **Claude can edit**, as today. The tools refuse elsewhere
  and offer `request_edit_access`.
- Every operation is in `task_events` with who and through what. Undo of one change (or one item back to a point
  in time) is on the item's history. A whole list can be restored from a nightly export (as a Source import).

### 3.4 Finished items, COMPLETE and CHANGELOG (views, no moving)

- A ticked item **stays in `tasks.db`**. The list shows it ticked until the end of its day (the list's timezone),
  then only in **Done**. Nothing is cut or pasted, so nothing can be lost in a move.
- **COMPLETE** (7357, 7276 and each app list's ✅ Done) is a view: done items grouped by day, newest first, in the
  same `### Done YYYY-MM-DD` shape as today. Reopening an item brings it back, with its colour from `was`.
- **CHANGELOG** (7358, 7275 and each app list's Change log) is a view of `task_events`: one line per change,
  newest first, `- 2026-12-01 17:05Z (Lumi, for Edith): W-58 step: …`.
- This **retires steps 1–4 of the end-of-day move** (7361) for every list, including the app lists nobody moves
  today (P2). The compaction log (step 6) becomes a view of the day's events.

### 3.5 Parent and child links

- `parent` links a granular item to its coarse one, across lists. The parent shows its children with their
  colours.
- When a child is ticked, the editor and `tick_task` **offer** one Steps taken line on the parent ("MN-22 done,
  see 7391"). The person or agent confirms it, because the rules want one meaningful line, not an automatic echo.
- The roll-up can show children under their parents, or flat (a filter).

### 3.6 Scratchpad boards and claims

**A scratchpad board per task (Edith, 2026-12-01).** Every item can be linked to a scratchpad board:
- **On the item:** a *Board* panel shows the board's open notes (STATE, DECISION, QUESTION, directions), who's
  around, and a box to write a note, the same as the Scratchpad page. **Open board** jumps to it there.
- **Linking:** *Start a board* makes one named the rule-7441 way (`w-58-set-up-three-computers`, from the ID and
  title; never renamed). *Link a board* picks an existing one (old boards from before the move are linked by the
  ID at the start of their name during the import). The link is the item's `board` field.
- **Both ways:** the Scratchpad page shows the item's ID, colour and title on its board (a chip that opens the
  item), and a board with no item gets a "link to a task" button.
- **Tools:** `link_board` (link, unlink, start), and `get_task` returns the board's open notes. `read_scratchpad`
  and `write_scratchpad` still work on boards directly.

**Claims** live on the item (`task_claims`, 120 minutes, as now) and show on it: "claimed by
work-lumi:pc-setup, 40 min left". Claiming an item also claims its board's STATE note, so the Scratchpad page and
the item agree.

**When is a claim needed? Decided (Edith, 2026-12-01): option C, guard rails.** The options as they were laid out: Today every change, even a one-line tick, needs a board
and a claim first (rule 7441 §2.5), because two agents editing the same Markdown file could overwrite each other.
In the database that danger is gone for single changes: the queue applies them one at a time, and a stale
replacement of text comes back as a conflict. What claims still protect is **work**: two agents both setting up
Joseph's laptop, or both writing the same firewall rule. So:

| Option | What an agent does | Good | Bad |
|---|---|---|---|
| **A. Claim first, always** (today's rule) | `claim_task` before any change, even a tick | Nothing changes for agents; the claim shows who touched what | Most claims are for one-line changes the database already makes safe; noise on every item |
| **B. Claim for work, not for writes** | A tick, a step, a recolour or a new item needs no claim. Start of real work (anything taking more than one call, or touching a live system) → `claim_task` | Fewer calls; claims mean "someone is working on this" | Two agents could each add a step at the same moment (harmless: both steps are kept, in order) |
| **C. B, plus guard rails** | As B, and every write to an item **someone else** has claimed comes back with "claimed by X (STATE: …)": a step or tick still goes through (it's recorded who did it), but `update_task`, `move_task` and `tick_task` need `override: "<reason>"` | Claims actually protect the item; the holder sees what changed in the item's history | One more parameter for agents to learn |

**Chosen: C.** It keeps claims meaningful, it doesn't slow down routine record keeping, and the claim
holder can't be surprised: every change by someone else shows on the item, and on the board as an automatic note
("Lumi (work-lumi:sy23) added a step while you held the claim").

### 3.7 MCP tools (connector 1.11)

| Tool | What it does |
|---|---|
| `list_tasklists` | Every list you can see: ID, prefix, next free, counts per colour, whether you can edit it |
| `list_tasks` | Filtered items across lists (open by default): colour, list or prefix, owner, waiting, claimed, parent, text. This is the roll-up for agents |
| `get_task` | One item by ID (`W-58`): text, fields, sub-tasks, steps, parent/children, claim, recent history, revision |
| `add_task` | New item in a list: title, colour, description, fields, parent. **Returns the ID it got** |
| `update_task` | Recolour, retitle, set/clear fields, edit the description (with the item revision) |
| `add_step` | One Steps taken line; time from the service clock, who from the connection, optional `for` |
| `tick_task` / `reopen_task` | With an optional closing step; returns the offered parent step |
| `claim_task` | Claim or release by ID (claims the board's STATE note too) |
| `link_board` | Link an item to a scratchpad board, unlink it, or start a new board for it |
| `get_hit_list` / `add_to_hit_list` / `update_hit_list` | Today's (or a day's) hit list: read it, add an item or a free-text row, reorder, set time and how, mark done |
| `move_task` | Move an item to another list (keeps its ID; both lists' history say so) |
| `export_tasklist` | A list (or COMPLETE/CHANGELOG view) as `.mtl.md`: returned, or saved as a file |
| `import_tasklist` | A `.mtl.md` text as a **proposal**: what would change, applied when Edith approves |

`open_file` on a live list file keeps returning the current text, so agents can still read lists the old way.

### 3.8 Hit lists (in the database, extra visible)

**Decided (Edith, 2026-12-01):** hit lists live in `tasks.db` too, with special rules to make them stand out.

- **What a hit list is:** one per person per day (their Pacific day): rows in order, each pointing at an item
  (W-14, T-67, SY-18 …) or plain text, with **Time** and **How** as today. A row shows its item's live colour,
  criticality and ⏸️, and ticking the row ticks the item (a free-text row just ticks itself).
- **Extra visible:**
  - **top of the Tasklists page**, above everything, as big cards: today's rows, done ones struck through and
    sunk to the bottom, with a progress bar ("4 of 15 done");
  - a **badge on the flower menu** (🌸) with the number of today's open rows, next to the proposals count, and a
    *Today's hit list* entry at the top of the menu;
  - a **morning notice** the first time you open Mnemerynne each day ("Your hit list for Tuesday: 15 things,
    3 🟥"), the same kind of notice as announcements;
  - rows whose item is 🟥 or critical glow red; rows carried over more than twice get a "carried 3×" tag so
    nothing quietly rots;
  - the *Not today, but don't forget* section and headed groups (like *New computers (W-58)*) stay, drawn as
    their own blocks.
- **Carry-over is built in:** at the end of the day (22:30 in the person's timezone) open rows move to tomorrow's
  list under *Carried over from …*, today's are marked ↪, and nothing is copied twice. It replaces 7361 step 7, so
  **the whole Nightly WorkLog Cleanup retires**.
- **Making tomorrow's list:** Lumi (`add_to_hit_list` with a date) or Edith on the page (drag items from All open
  onto it).
- **Live files:** each day's hit list keeps a file in its day folder
  (`Daily Work Logs/<yyyy>/<mm>/<date>/<date> - Hit list.mtl.md`), drawn from the database like the lists, so the
  daily folder still has it, and the work log keeps linking to it.

---

### 3.9 Atera kept in sync (Edith, 2026-12-01)

Today the nightly *Atera ticket sync* automation (prompt 7396, 22:00 PT) reads the work and hardening lists, finds
each item's ticket in the **Automated Tickets** customer (25, contact 148) by the `[W-nn]` / `[T-nn]` title prefix,
and **proposes** a batch: create missing tickets, resolve/close finished ones, change priorities, add progress
notes. Edith applies the proposal. TicketGal's automated-tickets filter (TG-13) keeps those tickets out of people's
way. Matching by title is fragile (T-43 was used twice: #489 and #495) and everything waits for the night.

In the database the link is exact, and the sync can follow the changes as they happen:

- **The link is the item's `ticket` field.** A new item gets its ticket created and the number saved on the item.
  The import fills `ticket` for every existing item from today's `[W-nn]` titles (duplicates go to the audit),
  so title matching is no longer needed. **Only new items get tickets made** (Edith, 2026-12-01): an older open
  item with no ticket and no `[ID]` match is listed (Health "no Atera ticket yet", `list_tasks no_ticket`) for a
  **manual audit** that creates its ticket; the sync never makes one for it.
- **Driven by `task_events`,** through the **APIs** page's Atera connection (the same `query_api` /
  `propose_api_action` path as now):

| In the tasklist | In Atera |
|---|---|
| New item (on a list with sync on) | Ticket in Automated Tickets: `[W-59] <title>`, description with the item's text + a link to the item, priority from criticality (or from the colour if there's none), type Request (W) / Problem (T) as today |
| A step | One internal note: "Update <date> (<who>): <step>" |
| Recolour / criticality change | Priority change + a short note |
| Ticked | Resolved (or Closed when it ended as an accepted exception, EX-nn), with the closing step as the note |
| Reopened | A note; the ticket's status is left to Edith (as today: never reopen automatically) |
| Title change | A note (titles stay as created, as today) |

- **And back from Atera** (polled every few minutes): a ticket Resolved/Closed in Atera while its item is open →
  a **Needs Edith** flag on the item (tick it here too, or reopen the ticket); a reply or note a **person** added
  in Atera → shown on the item's panel, with "add as a step"; a ticket someone filed under Automated Tickets with
  no item → offered as a new item in Health.
- **Proposal or automatic, per list** (setting `atera: off | propose | auto`):
  - `auto` (**decided, Edith 2026-12-01**): applied straight away by the service, each one logged in the item's
    history ("Atera #612: note added"); a call Atera refuses is retried, then shown in Health and on the item;
  - `propose`: changes collect into **one proposal** (every hour, or on demand), which Edith applies, as today;
  - work and hardening lists start on **`auto`**; the app lists start `off` (as today: their items stay in
    Mnemerynne), and any list can be switched on.
- Same rules as 7396: never delete tickets, change titles, reopen tickets or change contacts; no passwords, keys,
  phone numbers or personal email addresses in tickets; summarise, don't copy outside people's mail.
- **Retires the Atera ticket sync automation** (7396) after the move. The item panel shows the ticket's number,
  status and a link, and All open gets a "ticket status" filter.

## 4. What changes for agents and automations

| Who / what | Today | After |
|---|---|---|
| Work Lumi, home Lumi | open → edit text → Last updated → CHANGELOG → parent → board claim | `get_task`, `add_step`, `tick_task`, `add_task` (and `claim_task` for long work). Daily log, app log and change logs stay as now (they aren't task lists) |
| Automator #6 roll-up (7455), 12 runs a weekday | LLM rebuilds 7454 | **Retired.** 7454 is a live view |
| Nightly cleanup (7361) | LLM moves ✅ items, writes the compaction log, carries the hit list | **Retired entirely**: done items are a view, the compaction log is a view of the day's events, hit-list carry-over is built in (§3.8) |
| Atera ticket sync (7396), nightly | LLM matches tickets by title and proposes a batch | **Retired**: built into the service (§3.9), following changes as they happen, applied automatically (`auto`) |
| Morning Security Audit | Edits 7250's text, header and changelog | `add_task`, `add_step`, `update_task`; keeps its report file |
| AGENT_HANDOFF end-of-day refresh | Reads lists by ID for its snapshots | Same IDs (live files), or `list_tasks` |
| Rules pages | 7379, 7441, 7456, CLAUDE.md spell out the text format | Shorter: "change lists and hit lists with the task tools; the format is in *Tasklist format* (new 04 - procedures page)". Text edits are refused |
| Scratchpad rules (7441) | A board + claim before any change | Boards are linked to items (§3.6); claims are for work, with guard rails on others' claims (option C, §3.6). 7441 §2.5 ("board + claim before any change") is rewritten to match |

---

## 5. Phases

| Phase | What | Done when |
|---|---|---|
| **0** | This proposal; Edith answers the open questions | Edith approves |
| **1. Build** | Everything, tested on copies of the real lists (nothing live changes): `tasks.db` and the one-process service with its queue; importer + exporter with round-trip tests on every real list; the Tasklists page (hit list on top, Lists, All open, item view with board panel, Health); the editor (Visual + Source); live list files and views (COMPLETE, CHANGELOG, roll-up, hit lists); `task_events` + undo; criticality and ⏸️; scratchpad links and claims; hit lists with their badge, notice and carry-over; the Atera sync (both ways, `auto` for work and hardening); nightly exports; the MCP tools; help pages; the nav entry | Every real list round-trips; All open matches 7454 item for item; a dry-run import report Edith has seen |
| **2. One-shot move** | §2.5: pause automations, final exports, import every IT-OPS list and hit list, live files on, prompts and rules switched, unpause. Then SGC the same way | Every list and hit list is live from `tasks.db` |
| **3. Audit** | The item-by-item comparison of old text and new exports (§2.5 step 3) on both instances; fix or explain every difference | An audit report with nothing left open |

---

## 6. Risks

- **The database is the only live copy.** Mitigation: `tasks.db` goes into the box's backups like the other
  feature databases, a nightly `.mtl.md` export of every list sits in IT-OPS, and every change is in
  `task_events` (so a list can be rebuilt or rolled back).
- **The service is down → lists can't be changed.** Live list files then draw from the last export (read-only,
  with a notice), and the page says so. One small single-process service with no heavy work is easy to keep up.
- **Import fidelity.** The real lists have years of hand habits (bold or plain "Steps taken:", strikes,
  corrections, nested "Do:" lists). Mitigation: round-trip tests on every real list before anything moves;
  anything the importer can't place is kept as a free Markdown block and shown in Health, never dropped.
- **Agents with old habits** use `edit_text` on a list. It's refused outright, and the refusal names the tool to
  use; CLAUDE.md, 7379 and the prompts change in the same pass as the move.
- **One-shot move:** everything changes on one evening, so a bug hits every list at once. Mitigation: the dry run
  the day before, the final exports, the audit right after, and the way back (§2.5 step 5).
- **Bigger build** than the file-based plan (the editor, the service, hit lists). Mitigation: it's all built and
  tested on copies of the real lists before anything live changes.

---

## 7. Open questions for Edith

1. ~~**Extension**~~ **Decided (Edith, 2026-12-01): `.mtl.md`.**
2. ~~**Database or files**~~ **Decided (Edith, 2026-12-01): `tasks.db` is the truth; lists are built from it;
   `.mtl.md` is export/import; a WYSIWYG editor like the Markdown one.**
3. ~~**Menu place**~~ **Decided:** right after Files, visible to everyone; plus a way to link a scratchpad board
   to a task (§3.6).
4. ~~**`edit_text` on a moved list**~~ **Decided:** rejected outright.
5. ~~**Claims**~~ **Decided:** option C (§3.6): claim for work, not for single writes; writes to an item someone
   else has claimed are recorded and shown to them, and recolour / move / tick need an `override` reason.
6. ~~**Visual editor saving**~~ **Decided:** save as you go.
7. ~~**Colours**~~ **Decided:** colour = when, plus a criticality field on every list.
8. ~~**Waiting**~~ **Decided:** a `waiting` field, and ⏸️ stays (shown on waiting items, kept in steps).
9. ~~**Stamps**~~ **Decided:** the name an agent claims if it gives one, otherwise its agent label; people by name.
10. ~~**Nightly exports**~~ **Decided:** kept indefinitely.
11. ~~**Order of the move**~~ **Decided:** one shot, then an audit of what was missed.
12. ~~**Hit lists**~~ **Decided:** in the database, with special rules to make them extra visible (§3.8).
13. ~~**SGC**~~ **Decided:** yes, the home lists move too.

14. ~~**Atera sync**~~ **Decided:** `auto` (applied straight away, logged on the item) for the work and
    hardening lists.

**Every question is answered; the plan is ready for Edith's go to build.**

*Answers from Edith, 2026-12-01.*
