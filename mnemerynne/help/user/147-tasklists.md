# Tasklists

**Tasklists** in the flower menu shows every task list you can see: the work list, the hardening list, each app's
master list and any list you made yourself. The lists live in Mnemerynne's own task database, so two people (or a
person and Claude) can change the same list at the same time without overwriting each other: every change is about
one item.

## Today's hit list

The top of the page is **today's hit list**: your plan for the day as big cards, with a bar showing how many are
done. A card that points at a 🟥 or critical item glows red; a row carried over three times or more says so; done rows
are struck through and sink to the bottom; rows moved to another day are faded with *↪ moved to …*.

- **Tick a card** to tick it. If it names items (W-58, T-67 …), those items are ticked in their lists.
- Click an item's chip to open it in its list.
- Add a row with the box at the bottom (an item's ID, or plain text, and a time if you like).
- **Today's hit list** in the flower menu (🎯 shows how many rows are still open) jumps straight here.

## Lists

**Lists** shows a card per list: its name, its ID prefix and the next free number, how many items are open in each
colour (🟥 today · 🟧 this week · 🟨 this month · ⬜ when there's time · 🔚 last), how many are waiting, and an
**Atera** badge when the list is kept in sync with Atera. A list marked *read only* is one you can see but not change
(you can read its folder but not write to it). Click a card to open the list.

**+ New list** makes an empty list: give it a title and an ID prefix (a capital letter, then up to 7 letters or
digits, such as `PR`; each prefix belongs to one list), and choose where it lives. **No file (just me)** keeps it
yours alone; **A live file in a folder** puts its `.mtl.md` file in a folder you may change, and everyone who can see
that folder sees the list.

## All open

**All open** is every open item from every list you can see in one place, grouped by colour and then by list. The
filter bar narrows it: click colours to show only those, pick a criticality or a list, type an owner, tick
**Waiting only**, or type words to look for. Click an item to open it in its list.

## Editing a list

An open list has a bar with its name, **Health** (when something needs a look), a status line ("Saved 16:31"), the
**Visual / Source** switch, **Export** and **Close**.

**Health (n)** lists what needs a look: items 🟥 for more than a day, a parent that isn't in any list, claims that
ran out on unfinished work, and a next free number that's already in use. Click a line to go to its item.

**Visual** shows the list as it reads, by colour sections, and you change it in place. There's no Save button:
every change is saved the moment you make it.

- **Tick:** click an item's box (or press **Ctrl+Enter** on a selected item). Click a ✅ box to reopen it.
- **Colour:** right-click the box (long-press on a phone), or use the **⋯** button, and pick 🟥 🟧 🟨 ⬜ 🔚. On a
  selected item, **Alt+1** to **Alt+5** do the same. The item moves to its colour's section.
- **Title:** click it and type; **Enter** saves, **Escape** cancels.
- **Steps:** type in **+ step** under an item and press Enter. The step is stamped with the time and your name.
  Long Steps taken lists show the last three; **show all N steps** opens the rest.
- **Fields:** the chips after the title (👤 owner, waiting on, ‼️ critical / ❗ high / • medium or low, due, ticket,
  parent) open a small editor; an empty value clears the field. **+ field** adds one. ⏸️ in front of a title means
  the item is waiting on someone. A parent chip on the same list jumps to the parent.
- **New item:** type its title in **+ item** at the end of a colour section. It gets the list's next free number.
- **Move:** drag an item by its **⠿** handle, within its section or into another one; dropped into another colour's
  section it takes that colour. On a selected item, **Alt+↑** and **Alt+↓** move it one place.
- **Board:** each item can have a scratchpad board, where agents leave each other notes about the work. **Board**
  under the item shows the board's open notes and a box to write a direction, plus **Open on Scratchpad**. With no
  board yet, **Start a board** makes one named after the item (`w-58-set-up-three-computers`), or **Link a board**
  takes the name of one that exists.
- **History** under each item lists every change to it, who made it and how (page, Claude, import). **Undo** puts
  the item back to how it was before that change (undo the newest change first).

Changes made by others show up on their own within about 20 seconds, except on the item you're typing in.

**When someone else is working on an item.** An agent can *claim* an item while it works on it (🔒 *claimed by …,
40 min left*). Adding a step to a claimed item is fine, but ticking, recolouring or retitling it asks you why first,
in a bar on the item: write a reason and press **Change it anyway**, or **Cancel**. The reason is kept in the item's
history so the agent sees it.

**When the item changed while you were editing its title**, a bar on the item offers **Keep mine** (save your title
over theirs) or **Take theirs** (drop yours and show the item as it is now).

**Source** shows the list's text (a `.mtl.md` file: Markdown with the coloured boxes, IDs and `[key:: value]`
fields) for big rewrites and pastes. **Save** (or **Ctrl+S**) sends it, and Mnemerynne compares it item by item with
the text you started from:

- items only you changed are saved, and items you added or removed are added or removed;
- an item that someone else changed while you were typing keeps **their** version. The message after saving lists
  each one and why; **Copy my version** puts your whole text on the clipboard so you can redo your change;
- an ID used twice stops the save with a message, and nothing is saved; your text stays in the editor to fix.

After a save the editor shows the list as it is now. If you switch to Visual or leave the list with unsaved text, a
bar asks whether to save it, leave without saving, or stay. **Export** downloads the same text as a file.
