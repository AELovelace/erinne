# Tasklists

**Tasklists** in the flower menu shows every task list you can see: the work list, the hardening list, each app's
master list and any list you made yourself. The lists live in Mnemerynne's own task database, so two people (or a
person and Claude) can change the same list at the same time without overwriting each other: every change is about
one task.

## The layout

The page works like [Files](files.md):

- **On the left**, the places: **🎯 Today's hit list**, **📋 All open**, and then every list. Under each list are
  small chips with how many tasks are open in each colour (🟥 today · 🟧 this week · 🟨 this month · ⬜ when there's
  time · 🔚 last), how many are waiting (⏸️), **⚠ n** when its Health has something to look at, and *read only* when
  you can see the list but not change it.
- **In the middle**, the tasks of the place you picked, under a toolbar and a breadcrumb (*Tasklists › Work › W-58*).
  A list's tasks are grouped under their colour sections (🔴 Today, 🟠 This week …); click a section's heading to fold
  it. Finished tasks are folded together in **✅ Done** at the bottom: ticking a task moves it there (to the top,
  newest first) in the list's file too, and reopening it puts it back under its colour. Each row shows the box, the ID, the title
  (⏸️ in front when it's waiting on someone), chips for criticality, owner, a claim (🔒) and the ticket, how many steps
  it has (📝) and when it last changed.
- **On the right**, the details of the task you picked. With no task picked it shows the list's overview: its prefix
  and next free number, its open counts, its **Health** and the text at the top of the list.

On a phone one pane shows at a time: **📁** opens the places, tapping a task opens its details, and **‹ Tasks**
goes back.

The address follows what you look at, so you can bookmark or share it: `/tasklists#hitlist`, `/tasklists#open`, or a
list with a task picked such as `/tasklists#list/3/W-58`.

## The toolbar

- **+ New task** adds a task to the list you're in: type its title, pick its colour, press Enter. It gets the list's
  next free number and is picked straight away.
- **+ New list** makes an empty list: give it a title and an ID prefix (a capital letter, then up to 7 letters or
  digits, such as `PR`; each prefix belongs to one list), and choose where it lives. **No file (just me)** keeps it
  yours alone; **A live file in a folder** puts its `.mtl.md` file in a folder you may change, and everyone who can
  see that folder sees the list.
- **Filters:** click colours to show only those, pick a criticality, type an owner, press **⏸️ Waiting** for tasks
  waiting on someone, or type in **Search tasks**. They work in a list and in All open.
- **List ▾** (next to the breadcrumb, in a list): **Overview and health**, **Rename…**, **Edit as text (Source)** and
  **Export**.

## Renaming a list

**List ▾ → Rename…** changes a list's title (on lists you may change). The `# ` heading at the top of its text
changes with it: when the heading holds the old title, only that part is swapped (`# 000 - WORK TASKLIST (master)`
becomes `# WORK TASKLIST (master)`); any other heading becomes the new title. Tick **Rename its live file to match**
to rename the list's file in Files to `<title>.mtl.md` as well; its file ID stays the same, so links and prompts that
open it by ID keep working. A title can't have `/` or `\` in it. The rename shows in the list's history but can't be
undone there: rename it back instead. Agents use the connector's `rename_tasklist` tool.

## Atera sync (admins)

A list can follow its tasks into Atera's Automated Tickets: **List ▾ → Atera sync** (admins only) switches it
**Off**, to **Propose changes** (each change waits for a person's OK) or to **Keep in sync (auto)**. When it's on, a
new task gets a ticket (older tasks don't: Health lists the ones without one, for a manual check), steps become
ticket notes, recolouring changes the priority and ticking closes the ticket. The task's 🎫 field shows its ticket.
Before switching it on, an admin sets up the Atera API in Access → APIs (see the admin help on internal APIs).

## Today's hit list

**🎯 Today's hit list** is your plan for the day, with a bar showing how many rows are done. A row that points at a
🟥 or critical task glows red; a row carried over three times or more says so; done rows are struck through and sink
to the bottom; rows moved to another day are faded with *↪ moved to …*.

- **Tick a row** with its box (or **Space**). If it names tasks (W-58, T-67 …), those tasks are ticked in their lists.
- Pick a row to see its task on the right.
- Add a row with the box at the bottom (a task's ID, or plain text, and a time if you like).
- **Today's hit list** in the flower menu (🎯 shows how many rows are still open) jumps straight here.

## All open

**📋 All open** is every open task from every list you can see in one place, grouped by colour, with the list's name
as a column. Pick a task to see and change it on the right.

## Working on a task

Everything is saved the moment you do it; there's no Save button.

- **Tick:** click the box (in the row or in the details), press **Space** on a picked row, or **Ctrl+Enter**. Click a
  ✅ box to reopen it.
- **Colour:** right-click the box (long-press on a phone), or use **⋯** in the details, and pick 🟥 🟧 🟨 ⬜ 🔚.
  **Alt+1** to **Alt+5** do the same. The task moves to its colour's section.
- **Move:** drag a row by its **⠿** handle, within its section or into another one; dropped into another colour's
  section it takes that colour. **Alt+↑** and **Alt+↓** move the picked task one place.
- **Keyboard in the list:** **↑ / ↓** pick the next or previous task, **Enter** or **→** goes to its details,
  **Escape** in the details comes back.
- **Title:** click it in the details and type; **Enter** saves, **Escape** cancels.
- **Fields:** the chips under the title (👤 owner, ⏸️ waiting on, ‼️ critical / ❗ high / • medium or low, 📅 due,
  🎫 ticket, ↑ parent, board) open a small editor; an empty value clears the field. **+ field** adds one.
- **Parent and children:** the details link to the task's parent and list the tasks that have it as their parent.
- **Steps:** type in **+ step** and press Enter. The step is stamped with the time and your name. Long Steps taken
  lists show the last three; **show all N steps** opens the rest. Claude can correct a step it got wrong (`edit_step`:
  a typo fixed, or the step crossed out with a reason). The step keeps its first stamp and the correction is stamped
  after it, and History can undo it.
- **Board:** each task can have a scratchpad board, where agents leave each other notes about the work. **Board**
  shows the board's open notes and a box to write a direction, plus **Open on Scratchpad**. With no board yet,
  **Start a board** makes one named after the task (`w-58-set-up-three-computers`), or **Link a board** takes the
  name of one that exists.
- **History** lists every change to the task, who made it and how (page, Claude, import). **Undo** puts the task
  back to how it was before that change (undo the newest change first). It also holds the lines from the lists' old
  hand-written *Change log* sections and CHANGELOG files (shown as imported history, at the time each line named;
  these can't be undone). There's no separate COMPLETE or CHANGELOG file any more: the old ones are kept read-only.

Changes made by others show up on their own within about 20 seconds, except in the details while you're typing.

**When someone else is working on a task.** An agent can *claim* a task while it works on it (🔒 *claimed by …,
40 min left*). Adding a step to a claimed task is fine, but ticking, recolouring, moving or retitling it asks you why
first, in a bar in the details: write a reason and press **Change it anyway**, or **Cancel**. The reason is kept in
the task's history so the agent sees it.

**When the task changed while you were editing its title**, a bar offers **Keep mine** (save your title over
theirs) or **Take theirs** (drop yours and show the task as it is now).

## Health

A list's **Health** (in its overview, and **⚠ n** on the left) lists what needs a look: tasks 🟥 for more than a day,
a parent that isn't in any list, claims that ran out on unfinished work, and a next free number that's already in
use. Click a line to go to its task.

## A list as text (Source)

**Edit as text** (in **List ▾**, the overview, or **Open in Source** on a task) shows the whole list's text (a
`.mtl.md` file: Markdown with the coloured boxes, IDs and `[key:: value]` fields) in place of the tasks, for big
rewrites and pastes. **Save** (or **Ctrl+S**) sends it, and Mnemerynne compares it task by task with the text you
started from:

- tasks only you changed are saved, and tasks you added or removed are added or removed;
- a task that someone else changed while you were typing keeps **their** version. The message after saving lists
  each one and why; **Copy my version** puts your whole text on the clipboard so you can redo your change;
- an ID used twice stops the save with a message, and nothing is saved; your text stays in the editor to fix.

After a save the editor shows the list as it is now. If you leave (**‹ Tasks**, or anywhere else) with unsaved text,
a bar asks whether to save it, leave without saving, or stay. **Export** downloads the same text as a file.
