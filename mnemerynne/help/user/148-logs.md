# Logs

**Logs** in the flower menu (right after Tasklists) shows the work logs: each day's **daily work log**, every app's
**work log**, and every system's **change log**. They live in Mnemerynne's task database beside the task lists. Every
piece of work is one **log entry**, written once and shown in every log it belongs to: a deploy logged once appears in
the day's log, the app's work log, the system's change log and on its task.

## The layout

The page works like [Tasklists](tasklists.md) and [Files](files.md):

- **On the left**, the places: **📅 Today**, the recent **days**, the **app work logs**, the **change logs**, and the
  views: *Doesn't say if tested*, *Not tested*, **🕓 Planned changes** (changes written down before they were made and
  not yet marked done), *This week*, and **🩺 Health**.
- **In the middle**, the entries. A day's entries are grouped under their topics, as in the day's log file (one topic
  per task); an app or change log's entries are grouped by day, newest first. Each row shows the time (UTC), the
  title, who wrote it, whether it was tested (✔ tested, ◐ partly, ✗ not tested, *? tested* when it doesn't say), and
  a chip for each task it's about, in the task's colour now, with ✅ when the task is done.
- **On the right**, the entry you picked: its whole text, a change's old and new values, the tasks, links, every log
  it's filed in (with a link to each file), and its history.

On a phone one pane shows at a time: **📁** opens the places, tapping an entry opens it, and **‹ Entries** goes back.

## Everyone's or yours

**Everyone's** shows every entry you can see; **My work logs** shows only yours (what you wrote, and what your own
Claude sessions wrote with your token). The *Who* box narrows to one name, *Tested* to entries tested or not, and the
search box finds text in any log.

## Adding to a log

- **+ Add entry** logs a piece of work: a title, what happened, the tasks it's about (e.g. `MN-26, W-58`), whether it
  was tested and how, and links (commits, file IDs, addresses). It goes into today's log under the topic for its
  first task, and into the work log of every app its tasks belong to.
- **+ Add change** logs a change to a live system: pick the system's change log, the status, the **old value** (that's
  the undo), the new value, how to undo it and why. Write it as **🕓 planned** before you make the change, then open
  it and press **✅ Mark done** once it's live (or *Not done*, *Undone*, *Temporary*).
- The time and the day come from Mnemerynne's clock: a day's log is Edith's Pacific date, so evening work lands on
  the right day.
- **Never put a password or a key in a log.** Mnemerynne refuses text that looks like one (keep at most a key's last
  5 characters).

In an entry's details you can **add a line** (stamped with the time and your name), set **tested**, **correct** its
title or text, or **strike** it with a reason (it stays, crossed out). If someone else changed the entry while you
were correcting it, Mnemerynne shows you their version instead of overwriting it. Every change can be undone from the
entry's **History**.

## The log files

Each log keeps its file in Files, with the same ID as before (for example the Mnemerynne change log). Mnemerynne
writes the file from the entries after every change (a few seconds later on busy days, so it doesn't make a version
for every line). A day's log file is made on the day's first entry, in
*Daily Work Logs/&lt;yyyy&gt;/&lt;mm&gt;/&lt;yyyy-mm-dd&gt;/*.

You can't edit a live log's file as text: use this page or Claude's log tools. One exception, for older Claude
sessions: text added at the very **end** of a day's log file (without changing anything above it) is filed as a new
entry. If a Claude session says it can't see the log tools, reconnect the Mnemerynne connector (`/mcp`) in it.

## Fixing an entry

Claude can correct an entry it filed with `update_log_entry`: add a line, set *tested*, flip a planned change to
done, correct the title or text, strike it with a reason, add a link, or **correct its time** (`at`, e.g. `19:05Z`).
Every copy of the entry (the day's log, the app log, the change log) changes at once, and the history keeps the old
version, so you can undo it. When Claude files something with the same title as an entry already logged that day, it
gets a heads-up that it may be a double.

For the logs moved in on 2026-12-01, an admin runs `mnemerynne worklogs-repair` once on the box (dry run first) to
fix what the first import got wrong: lines like **Tested:** or **Next:** that had become entries of their own are back
with their entry, times come only from the heading (never from IDs or dates inside the text), and *who* is a name
(Lumi, Edith), so "my entries" finds them. The logs' text doesn't change.

## Ticked tasks

When a task is ticked ✅ in [Tasklists](tasklists.md), Mnemerynne logs it by itself within a minute: a line in that
day's log under **☑️ Completed tasks** (with the list and the task's closing step), and in the app's work log. If the
tick is undone, or the task is reopened, its line is struck. Ticks from before a library's daily logs started aren't
logged.

## On a task

In [Tasklists](tasklists.md), a task's details have a **Log** section: every entry about that task, newest first,
each a link to its day here.

## Health

**🩺 Health** lists what to look at, and changes nothing: changes still 🕓 planned after a day, entries that look like
a deploy but aren't in a change log, entries that don't say whether they were tested, and app log entries without a
task.

## For admins

**⚙️ Where daily logs go** sets each library's *Daily Work Logs* folder. A library has daily work logs only once
its folder is set.
