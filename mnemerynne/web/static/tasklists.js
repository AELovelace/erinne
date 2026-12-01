/* The Tasklists page (tasklists.html, web/tasklists.py; docs/plans/tasklists.md §3.1, §3.2, MN-25).
   Three views, picked by the address: #lists (a card per list), #open (the roll-up of open items across lists,
   with filters), #hitlist (the hit list on top) and #list/<id>[/<ref>] (one list in the editor frame, Visual or
   Source). Source saves the whole text (PUT …/source with the text it loaded as `base`; merged item by item).
   Items move by drag and drop (the ⠿ handle) or Alt+↑/↓; each item has a Board panel (its scratchpad board).
   Visual mode edits items in place and saves as you go: every change is one request about one item, and the
   answer's item replaces just that item on the page. The list is polled every 20 s; items someone else changed
   are redrawn unless you're editing them. A claimed item (409 with a message) gets an in-page "change it anyway,
   because…" bar; a stale title edit (409 with {message, item}) gets "keep mine / take theirs" on that item.
   User text only ever goes in through textContent; the only HTML inserted is the server's rendering of an item
   (`html`) or of a section's text (`pre_html`), which escapes raw HTML. No native dialogs (alert/confirm/prompt):
   the desktop app's embedded browser blocks them. */
(function () {
  "use strict";

  const { el, toast } = window.Erynne;                                       // shared helpers (picker.js)
  const $ = function (id) { return document.getElementById(id); };          // a node by id
  const root = $("tl");
  if (!root) return;                                                        // not the Tasklists page

  const COLOURS = (root.dataset.colours || "🟥 🟧 🟨 ⬜ 🔚").split(" ").filter(Boolean);   // the 5 open boxes
  const COLOUR_NAMES = { "🟥": "today", "🟧": "this week", "🟨": "this month", "⬜": "when there's time", "🔚": "last" };
  const CRIT_MARKS = { critical: "‼️", high: "❗", medium: "•", low: "•" };   // the criticality chip's mark
  const FIELD_KEYS = ["owner", "waiting", "criticality", "due", "ticket", "parent", "board", "links"];   // chips, in order
  const POLL_MS = 20000;                                                    // how often an open list is re-read
  const STEPS_SHOWN = 3;                                                    // steps shown before "show all N steps"

  const state = {
    view: "lists",        // lists | open | list
    lists: [],            // GET /api/tasklists
    list: null,           // the open list (GET /api/tasklists/{id}) without its items' nodes
    items: new Map(),     // ref -> item of the open list
    nodes: new Map(),     // ref -> its <article>
    mode: "visual",       // visual | source
    focusRef: null,       // an item to scroll to once the list is drawn (#list/<id>/<ref>)
    pollTimer: null,
    filterTimer: null,
    openColours: new Set(),   // All open: the colour toggles that are on
    menu: null,           // the open colour menu, if any
    sourceBase: null,     // Source: the text as loaded (sent back as `base` so the server can merge)
    sourceDirty: false,   // Source: typed changes not saved yet
    leaveTo: null,        // what to do once the person decides about unsaved Source text
    lastHash: "",         // the address the page shows now (to put it back when leaving is held)
    newListPlace: null,   // New list: the chosen {collection_id, folder_id, label}
  };

  // ------------------------------------------------------------------ helpers
  /* fetch JSON like Erynne.api, but keep the raw `detail` (a 409 can carry {message, item}). */
  async function call(method, url, body) {
    const opts = { method: method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(url, opts);
    let data = null;
    try { data = await resp.json(); } catch (e) { /* an empty or non-JSON answer */ }
    if (!resp.ok) {
      let detail = data && data.detail;
      let message = detail;
      if (Array.isArray(detail)) message = detail.map(function (d) { return d.msg; }).join("; ");
      else if (detail && typeof detail === "object") message = detail.message;
      const err = new Error(message || ("Request failed (" + resp.status + ")"));
      err.status = resp.status;
      err.detail = detail;
      throw err;
    }
    return data;
  }                                                                         // call(): JSON in and out, errors keep status + detail

  function failed(e) { toast(e.message || String(e), true); }              // an error, as an in-page toast

  function timeNow() {
    return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }                                                                         // "16:31"

  function setStatus(text, kind) {
    const s = $("tl-status");
    s.textContent = text;
    s.className = "small push-right " + (kind || "muted");
  }                                                                         // the editor bar's status line

  function minutesLeft(stamp) {
    const t = Date.parse(stamp);
    if (isNaN(t)) return null;
    return Math.max(0, Math.round((t - Date.now()) / 60000));
  }                                                                         // minutes until a claim ends

  function chip(text, cls, title) {
    const c = el("span", "tl-chip" + (cls ? " " + cls : ""), text);
    if (title) c.title = title;
    return c;
  }                                                                         // a small rounded label

  function colourChip(colour, count) {
    const c = chip(colour + " " + count, "tl-c-" + colourClass(colour), count + " " + (COLOUR_NAMES[colour] || ""));
    return c;
  }                                                                         // "🟥 3" for a card

  function colourClass(colour) {
    return { "🟥": "red", "🟧": "orange", "🟨": "yellow", "⬜": "white", "🔚": "last", "✅": "done" }[colour] || "none";
  }                                                                         // a CSS-friendly name for a box

  function isTyping(target) {
    return target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT"
                      || target.isContentEditable);
  }                                                                         // is the key going into a field?

  // ------------------------------------------------------------------- routing
  function route() {
    const hash = decodeURIComponent(location.hash.replace(/^#/, ""));
    const m = /^list\/(\d+)(?:\/(.+))?$/.exec(hash);
    const sameList = m && state.list && Number(m[1]) === state.list.id;
    if (state.view === "list" && state.mode === "source" && state.sourceDirty && !sameList) {
      const target = location.hash;
      history.replaceState(null, "", state.lastHash || "#lists");          // hold the page here…
      askLeave(function () { location.hash = target; });                   // …until the person decides
      return;
    }
    state.lastHash = location.hash;
    if (hash === "hitlist") {                                               // the flower menu's "Today's hit list"
      showView("lists");
      loadLists();
      const hit = $("tl-hitlist");
      hit.scrollIntoView({ block: "start" });
      hit.focus({ preventScroll: true });
      return;
    }
    if (m) {
      state.focusRef = m[2] || null;
      showView("list");
      openList(Number(m[1]));
    } else if (hash === "open") {
      showView("open");
      loadOpen();
    } else {
      showView("lists");
      loadLists();
    }
  }                                                                         // route(): the address picks the view

  function showView(view) {
    state.view = view;
    $("tl-lists-view").hidden = view !== "lists";
    $("tl-open-view").hidden = view !== "open";
    $("tl-list-view").hidden = view !== "list";
    document.querySelectorAll("#tl-tabs [role=tab]").forEach(function (tab) {
      tab.setAttribute("aria-selected", String(tab.dataset.view === view));
      tab.setAttribute("aria-pressed", String(tab.dataset.view === view));
    });
    $("tl-tab-list").hidden = view !== "list";
    if (view !== "list") stopPolling();
    closeMenu();
  }                                                                         // showView(): one panel at a time

  // --------------------------------------------------------------------- Lists
  async function loadLists() {
    try {
      state.lists = (await call("GET", "/api/tasklists")).lists;
    } catch (e) { failed(e); return; }
    renderLists();
    fillListFilter();
  }                                                                         // loadLists(): GET every visible list

  function renderLists() {
    const box = $("tl-lists");
    box.replaceChildren();
    if (!state.lists.length) {
      box.appendChild(el("p", "muted", "No task lists yet. Lists are read in from their files (see Help → Tasklists)."));
      return;
    }
    state.lists.forEach(function (l) {
      const card = el("a", "tl-card glass");
      card.href = "#list/" + l.id;
      const head = el("div", "tl-card-head");
      head.append(el("strong", "tl-card-title", l.title));
      if (l.atera && l.atera !== "off") {
        head.append(chip("Atera" + (l.atera === "propose" ? " (proposes)" : ""), "tl-atera",
                         l.atera === "auto" ? "Kept in sync with Atera" : "Changes are proposed to Atera"));
      }                                                                     // atera: off | propose | auto
      if (!l.can_change) head.append(chip("read only", "tl-readonly"));
      card.append(head);
      const meta = el("div", "tl-card-meta small muted");
      if (l.prefix) meta.append(el("span", null, "Prefix " + l.prefix + "-"));
      if (l.next_free) meta.append(el("span", null, "Next free " + l.next_free));
      meta.append(el("span", null, l.kind));
      card.append(meta);
      const counts = el("div", "tl-card-counts");
      let any = false;
      COLOURS.forEach(function (c) {
        const n = (l.open || {})[c];
        if (n) { counts.append(colourChip(c, n)); any = true; }
      });
      if (l.waiting) { counts.append(chip("⏸️ " + l.waiting + " waiting", "tl-waiting")); any = true; }
      if (!any) counts.append(el("span", "muted small", "Nothing open."));
      card.append(counts);
      box.append(card);
    });
  }                                                                         // renderLists(): one card per list

  function fillListFilter() {
    const sel = $("tl-f-list");
    const keep = sel.value;
    sel.replaceChildren(new Option("all lists", ""));
    state.lists.forEach(function (l) { sel.append(new Option(l.title, String(l.id))); });
    sel.value = keep;
  }                                                                         // the All open "List" choices

  // ------------------------------------------------------------------ All open
  function openQuery() {
    const q = new URLSearchParams();
    state.openColours.forEach(function (c) { q.append("colour", c); });
    if ($("tl-f-criticality").value) q.append("criticality", $("tl-f-criticality").value);
    if ($("tl-f-owner").value.trim()) q.append("owner", $("tl-f-owner").value.trim());
    if ($("tl-f-waiting").checked) q.append("waiting", "true");
    if ($("tl-f-text").value.trim()) q.append("text", $("tl-f-text").value.trim());
    if ($("tl-f-list").value) q.append("list_id", $("tl-f-list").value);
    return q.toString();
  }                                                                         // the filter bar as a query string

  async function loadOpen() {
    if (!state.lists.length) await loadLists();
    let items;
    try {
      items = (await call("GET", "/api/tasklists/open?" + openQuery())).items;
    } catch (e) { failed(e); return; }
    renderOpen(items);
  }                                                                         // loadOpen(): the roll-up with the filters

  function renderOpen(items) {
    const box = $("tl-open");
    box.replaceChildren();
    if (!items.length) {
      box.append(el("p", "muted", "Nothing open matches."));
      return;
    }
    const listIds = new Map(state.lists.map(function (l) { return [l.title, l.id]; }));
    COLOURS.forEach(function (colour) {
      const mine = items.filter(function (i) { return i.colour === colour; });
      if (!mine.length) return;
      const group = el("section", "tl-group glass tl-g-" + colourClass(colour));
      group.append(el("h2", "tl-group-head", colour + " " + capital(COLOUR_NAMES[colour] || "") + " (" + mine.length + ")"));
      const byList = new Map();
      mine.forEach(function (i) {
        const key = i.list_title || "";
        if (!byList.has(key)) byList.set(key, []);
        byList.get(key).push(i);
      });
      byList.forEach(function (rows, title) {
        group.append(el("h3", "tl-group-list small", title));
        const ul = el("ul", "tl-rows");
        rows.forEach(function (i) { ul.append(openRow(i, i.list_id || listIds.get(title))); });
        group.append(ul);
      });
      box.append(group);
    });
  }                                                                         // renderOpen(): by colour, then by list

  function capital(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }  // "today" -> "Today"

  function openRow(i, listId) {
    const li = el("li", "tl-row");
    const a = el("a", "tl-row-link");
    a.href = "#list/" + listId + "/" + encodeURIComponent(i.ref);
    a.append(el("span", "tl-row-box", i.box || i.colour), el("span", "tl-ref", i.ref));
    if (i.waiting) a.append(el("span", "tl-paused", "⏸️"));
    a.append(el("span", "tl-row-title", i.title || ""));
    li.append(a);
    const chips = el("span", "tl-chips");
    if (i.criticality) chips.append(critChip(i.criticality));
    if (i.owner) chips.append(chip("👤 " + i.owner, "tl-owner"));
    if (i.waiting) chips.append(chip("waiting on " + i.waiting, "tl-waiting"));
    if (i.due) chips.append(chip("due " + i.due, "tl-due"));
    if (i.ticket) chips.append(chip("#" + i.ticket, "tl-ticket"));
    if (i.claimed_by) chips.append(claimBadge(i));
    li.append(chips);
    return li;
  }                                                                         // one roll-up row (links into its list)

  function critChip(level) {
    return chip((CRIT_MARKS[level] || "•") + " " + level, "tl-crit tl-crit-" + level, "Criticality: " + level);
  }                                                                         // ‼️ critical, ❗ high, • medium/low

  function claimBadge(i) {
    const left = minutesLeft(i.claim_ends);
    return chip("🔒 " + i.claimed_by + (left !== null ? ", " + left + " min left" : ""), "tl-claim",
                "Claimed by " + i.claimed_by + " until " + i.claim_ends);
  }                                                                         // "claimed by work-lumi:x, 40 min left"

  function scheduleOpen() {
    clearTimeout(state.filterTimer);
    state.filterTimer = setTimeout(loadOpen, 300);
  }                                                                         // filters re-query after a short pause

  // ------------------------------------------------------------- one list
  async function openList(id) {
    if (!state.list || state.list.id !== id) {
      state.list = null;                                                    // nothing of the last list is re-read
      state.items.clear();
      state.nodes.clear();
      $("tl-visual").replaceChildren(el("p", "muted", "Loading…"));
      $("tl-list-title").textContent = "";
      setMode("visual");
    }
    $("tl-export").href = "/api/tasklists/" + id + "/export";
    await refresh(id, true);
    startPolling();
  }                                                                         // openList(): draw a list and keep it fresh

  async function refresh(id, first) {
    let data;
    try {
      data = await call("GET", "/api/tasklists/" + (id || state.list.id));
    } catch (e) {
      if (first) $("tl-visual").replaceChildren(el("p", "error", e.message));
      else setStatus("Couldn't refresh: " + e.message, "error");
      return;
    }
    state.list = data;
    $("tl-list-title").textContent = data.title;
    $("tl-tab-list").textContent = data.title;
    $("tl-list-meta").textContent = (data.prefix ? data.prefix + "-" : "") + (data.can_change ? "" : " · read only");
    $("tl-export").setAttribute("download", data.title.replace(/[\\/:*?"<>|]+/g, "_") + ".mtl.md");
    renderList(data);
    loadHealth();
    if (first) setStatus(data.can_change ? "Up to date" : "Read only");
    if (state.mode === "source" && !state.sourceDirty) loadSource();
    if (state.focusRef) {
      const node = state.nodes.get(state.focusRef);
      state.focusRef = null;
      if (node) { node.scrollIntoView({ block: "center" }); node.focus({ preventScroll: true }); node.classList.add("tl-flash"); }
    }
  }                                                                         // refresh(): re-read the list, redraw what changed

  function renderList(data) {
    const box = $("tl-visual");
    const fresh = [];
    const seen = new Set();
    box.classList.toggle("tl-readonly-list", !data.can_change);
    data.sections.forEach(function (s) {
      const sec = el("section", "tl-section tl-s-" + colourClass(s.colour));
      if (s.heading) {
        const level = (/^#+/.exec(s.heading) || ["##"])[0].length;
        sec.append(el(level <= 2 ? "h2" : "h3", "tl-section-head", s.heading.replace(/^#+\s*/, "")));
      }
      if (s.pre_html) {
        const pre = el("div", "tl-pre wiki-body");
        pre.innerHTML = s.pre_html;                                         // the server's rendering (raw HTML escaped)
        sec.append(pre);
      }
      const list = el("div", "tl-items");
      list.dataset.sectionId = String(s.id);                                // where a dropped item lands
      list.dataset.colour = s.colour || "";
      s.items.forEach(function (item) {
        seen.add(item.ref);
        const old = state.items.get(item.ref);
        const oldNode = state.nodes.get(item.ref);
        let node;
        if (oldNode && (isEditing(oldNode) || (old && old.revision === item.revision && old.claimed_by === item.claimed_by))) {
          node = oldNode;                                                   // unchanged, or being edited: keep it
          if (!isEditing(oldNode)) state.items.set(item.ref, item);
          else if (old && old.revision !== item.revision) oldNode.classList.add("tl-changed-elsewhere");
        } else {
          state.items.set(item.ref, item);
          node = itemNode(item);
          state.nodes.set(item.ref, node);
        }
        node.dataset.sectionId = String(s.id);
        list.append(node);
      });
      sec.append(list);
      if (data.can_change && data.prefix && COLOURS.indexOf(s.colour) >= 0) sec.append(addItemForm(s.colour));
      fresh.push(sec);
    });
    Array.from(state.items.keys()).forEach(function (ref) {
      if (!seen.has(ref)) { state.items.delete(ref); state.nodes.delete(ref); }
    });                                                                     // items gone (undone new ones)
    const active = document.activeElement;
    box.replaceChildren.apply(box, fresh);
    if (active && document.body.contains(active) === false && active.id) {
      const again = $(active.id);
      if (again) again.focus();
    }
  }                                                                         // renderList(): sections and items, reusing unchanged nodes

  function isEditing(node) {
    if (!node) return false;
    if (node.querySelector(".tl-bar-inline:not([hidden])")) return true;   // a conflict or override bar is open
    const active = document.activeElement;
    if (active && node.contains(active) && isTyping(active)) return true;
    return Array.from(node.querySelectorAll("input, textarea")).some(function (f) { return f.value.trim() !== "" && f.dataset.dirty === "1"; });
  }                                                                         // is someone typing in this item?

  // ---------------------------------------------------------------- an item
  function itemNode(item) {
    const can = state.list && state.list.can_change;
    const art = el("article", "tl-item tl-i-" + colourClass(item.colour) + (item.done ? " tl-done" : ""));
    art.dataset.ref = item.ref;
    art.tabIndex = 0;
    art.setAttribute("aria-label", item.ref + " " + (item.title || "") + (item.done ? " (done)" : ""));

    const head = el("div", "tl-item-head");
    let box;
    if (can) {
      box = el("button", "tl-box", item.box || item.colour);
      box.type = "button";
      box.setAttribute("aria-label", item.done ? "Reopen " + item.ref : "Tick " + item.ref + " (" + (COLOUR_NAMES[item.colour] || item.colour) + ")");
      box.title = item.done ? "Reopen (Ctrl+Enter)" : "Tick (Ctrl+Enter); right-click or long-press for the colour";
      box.addEventListener("click", function (e) {
        if (box.dataset.longPressed === "1") { box.dataset.longPressed = ""; e.preventDefault(); return; }
        toggleTick(item.ref);
      });
      box.addEventListener("contextmenu", function (e) { e.preventDefault(); openMenu(item.ref, box); });
      longPress(box, function () { openMenu(item.ref, box); });
    } else {
      box = el("span", "tl-box", item.box || item.colour);
      box.setAttribute("aria-label", item.done ? "done" : COLOUR_NAMES[item.colour] || item.colour);
    }
    if (can) {
      const handle = el("button", "tl-handle", "⠿");
      handle.type = "button";
      handle.setAttribute("aria-label", "Move " + item.ref + " (drag, or Alt+↑ / Alt+↓)");
      handle.title = "Drag to move; Alt+↑ / Alt+↓ on a selected item";
      handle.addEventListener("pointerdown", function (e) { startDrag(e, item.ref, handle); });
      head.append(handle);
    }
    head.append(box, el("span", "tl-ref", item.ref));
    if (item.waiting) head.append(el("span", "tl-paused", "⏸️"));
    const title = el("span", "tl-title", item.title || "");
    if (can) {
      title.tabIndex = 0;
      title.setAttribute("role", "button");
      title.setAttribute("aria-label", "Edit the title of " + item.ref);
      title.addEventListener("click", function () { editTitle(item.ref); });
      title.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.ctrlKey) { e.preventDefault(); editTitle(item.ref); }
      });
    }
    head.append(title);
    const chips = el("span", "tl-chips");
    fieldChips(item, can).forEach(function (c) { chips.append(c); });
    if (item.claimed_by) chips.append(claimBadge(item));
    if (item.done && item.done_on) chips.append(chip("✅ " + item.done_on + (item.done_by ? ", " + item.done_by : ""), "tl-done-chip"));
    head.append(chips);
    if (can) {
      const more = el("button", "tool tl-more", "⋯");
      more.type = "button";
      more.setAttribute("aria-label", "Colour menu for " + item.ref);
      more.setAttribute("aria-haspopup", "menu");
      more.addEventListener("click", function () { openMenu(item.ref, more); });
      head.append(more);
    }
    art.append(head);

    const bar = el("div", "tl-bar-inline");                                 // conflict / override bar (hidden)
    bar.hidden = true;
    bar.setAttribute("role", "alert");
    art.append(bar);

    const editor = el("div", "tl-field-editor");                            // the chip editor (hidden)
    editor.hidden = true;
    art.append(editor);

    const body = el("div", "tl-body wiki-body");
    body.innerHTML = item.html || "";                                       // the server's rendering (raw HTML escaped)
    tidyBody(body, item);
    art.append(body);

    if (can) art.append(stepForm(item.ref));
    art.append(boardBox(item, can));
    art.append(historyBox(item.ref, can));

    art.addEventListener("keydown", function (e) { itemKeys(e, item.ref); });
    return art;
  }                                                                         // itemNode(): one item, as the page draws it

  /* The server renders the whole item (box, bold ID and title, the [key:: value] line, steps). The head already
     shows the box, ID, title and fields, so those go from the body; long Steps taken lists fold. */
  function tidyBody(body, item) {
    const top = body.querySelector(":scope > ul > li") || body.querySelector("li");
    if (!top) return;
    const lead = (top.firstElementChild && top.firstElementChild.tagName === "P"
                  && !(top.firstChild.nodeType === 3 && top.firstChild.textContent.trim())) ? top.firstElementChild : top;   // a loose list wraps the line in <p>
    const first = lead.firstChild;
    if (first && first.nodeType === 3) first.textContent = first.textContent.replace(/^\s*(🟥|🟧|🟨|⬜|🔚|✅️?|\[[ xX]\])\s*/u, "");
    const strong = lead.querySelector(":scope > strong");
    if (strong && strong.textContent.indexOf(item.ref) === 0) strong.remove();
    Array.from(lead.childNodes).forEach(function (n) {
      if (n.nodeType === 3 && /\[[a-z][a-z0-9_]*:: [^\]]*\]/.test(n.textContent)) {
        n.textContent = n.textContent.replace(/\[[a-z][a-z0-9_]*:: [^\]]*\]\s*/g, "");
      }
    });
    if (lead.firstChild && lead.firstChild.nodeType === 3) lead.firstChild.textContent = lead.firstChild.textContent.replace(/^[\s:.\-–]+/, "");
    const parent = top.parentNode;
    while (top.firstChild) parent.insertBefore(top.firstChild, top);       // unwrap the item's own bullet
    top.remove();
    if (parent.tagName === "UL" && parent.parentNode === body) {
      const div = el("div", "tl-text");
      while (parent.firstChild) div.append(parent.firstChild);
      parent.replaceWith(div);
    }
    body.querySelectorAll("li").forEach(function (li) {
      const lead = (li.firstChild && li.firstChild.textContent || "").trim();
      if (!/^Steps taken:?$/i.test(lead.replace(/\*/g, ""))) return;
      const steps = li.querySelector(":scope > ul");
      if (!steps) return;
      li.classList.add("tl-steps");
      const all = Array.from(steps.children);
      if (all.length <= STEPS_SHOWN) return;
      const older = all.slice(0, all.length - STEPS_SHOWN);
      older.forEach(function (s) { s.hidden = true; });
      const toggle = el("button", "link small tl-steps-toggle", "show all " + all.length + " steps");
      toggle.type = "button";
      toggle.setAttribute("aria-expanded", "false");
      toggle.addEventListener("click", function () {
        const open = toggle.getAttribute("aria-expanded") !== "true";
        older.forEach(function (s) { s.hidden = !open; });
        toggle.setAttribute("aria-expanded", String(open));
        toggle.textContent = open ? "show the last " + STEPS_SHOWN + " steps" : "show all " + all.length + " steps";
      });
      li.insertBefore(toggle, steps);
    });
    if (!body.textContent.trim()) body.hidden = true;
  }                                                                         // tidyBody(): drop what the head shows, fold steps

  function fieldChips(item, can) {
    const values = { owner: item.owner, waiting: item.waiting, criticality: item.criticality, due: item.due,
                     ticket: item.ticket, parent: item.parent_ref, board: item.board };
    const out = [];
    FIELD_KEYS.forEach(function (key) {
      const value = values[key];
      if (!value) return;
      let label;
      if (key === "criticality") label = (CRIT_MARKS[value] || "•") + " " + value;
      else if (key === "owner") label = "👤 " + value;
      else if (key === "waiting") label = "waiting on " + value;
      else if (key === "due") label = "due " + value;
      else if (key === "ticket") label = "ticket " + value;
      else if (key === "parent") label = "parent " + value;
      else label = key + ": " + value;
      const cls = "tl-chip tl-f-" + key + (key === "criticality" ? " tl-crit tl-crit-" + value : "");
      if (key === "parent" && state.nodes.has(value) || key === "parent" && state.items.has(value)) {
        const a = el("a", cls, label);                                      // the parent is on this page: link to it
        a.href = "#list/" + state.list.id + "/" + encodeURIComponent(value);
        out.push(a);
        return;
      }
      if (can) {
        const b = el("button", cls + " tl-chip-button", label);
        b.type = "button";
        b.setAttribute("aria-label", "Edit " + key + " of " + item.ref + " (" + value + ")");
        b.addEventListener("click", function () { editField(item.ref, key, value); });
        out.push(b);
      } else {
        out.push(el("span", cls, label));
      }
    });
    if (can) {
      const add = el("button", "tl-chip tl-chip-button tl-chip-add", "+ field");
      add.type = "button";
      add.setAttribute("aria-label", "Add a field to " + item.ref);
      add.addEventListener("click", function () { editField(item.ref, "", ""); });
      out.push(add);
    }
    return out;
  }                                                                         // fieldChips(): owner, waiting, criticality, due, ticket, parent…

  function stepForm(ref) {
    const form = el("form", "tl-step-form");
    form.autocomplete = "off";
    const input = el("input", "tl-step-input");
    input.maxLength = 4000;
    input.placeholder = "+ step (Enter adds it, stamped with the time and you)";
    input.setAttribute("aria-label", "Add a step to " + ref);
    input.addEventListener("input", function () { input.dataset.dirty = input.value ? "1" : ""; });
    form.append(input);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      change(ref, "step", { text: text }).then(function (ok) { if (ok) { input.value = ""; input.dataset.dirty = ""; } });
    });
    return form;
  }                                                                         // "+ step" under an item

  function addItemForm(colour) {
    const form = el("form", "tl-add-item");
    form.autocomplete = "off";
    const input = el("input");
    input.maxLength = 300;
    input.placeholder = "+ item (" + colour + " " + (COLOUR_NAMES[colour] || "") + ")";
    input.setAttribute("aria-label", "New " + (COLOUR_NAMES[colour] || colour) + " item");
    form.append(input);
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      const title = input.value.trim();
      if (!title) return;
      setStatus("Saving…");
      try {
        const res = await call("POST", "/api/tasklists/" + state.list.id + "/items", { colour: colour, title: title });
        input.value = "";
        state.focusRef = res.item.ref;
        setStatus("Saved " + timeNow() + " · " + res.item.ref + " added", "ok");
        await refresh();
      } catch (err) { setStatus("Couldn't save: " + err.message, "error"); failed(err); }
    });
    return form;
  }                                                                         // "+ item" at the end of a colour section

  // ------------------------------------------------------------- changes
  /* One change to one item. Returns true when it saved. A 409 opens the item's bar; `retry` is how to send it
     again (with an override, or with the newer revision). */
  async function change(ref, op, body) {
    setStatus("Saving…");
    try {
      const res = await call("POST", "/api/tasklists/" + state.list.id + "/items/" + encodeURIComponent(ref) + "/" + op, body);
      const before = state.items.get(ref);
      setStatus("Saved " + timeNow(), "ok");
      if (op === "tick" || op === "reopen" || op === "colour") loadHitlist();   // its row on the hit list follows
      if (op === "move" || (before && res.item.colour !== before.colour)) {   // it moved: redraw the sections
        state.focusRef = ref;
        await refresh();
      } else {
        replaceItem(res.item);
      }
      return true;
    } catch (e) {
      if (e.status === 409 && e.detail && typeof e.detail === "object") {
        staleBar(ref, e.detail, op, body);
      } else if (e.status === 409) {
        overrideBar(ref, e.message, op, body);
      } else {
        failed(e);
      }
      setStatus("Not saved: " + e.message, "error");
      return false;
    }
  }                                                                         // change(): POST one operation, redraw the item

  function replaceItem(item) {
    const old = state.items.get(item.ref) || {};
    if (item.claimed_by === undefined) { item.claimed_by = old.claimed_by; item.claim_ends = old.claim_ends; }   // change answers don't carry the claim
    state.items.set(item.ref, item);
    const oldNode = state.nodes.get(item.ref);
    const node = itemNode(item);
    state.nodes.set(item.ref, node);
    if (oldNode && oldNode.parentNode) {
      const hadFocus = oldNode.contains(document.activeElement);
      node.dataset.sectionId = oldNode.dataset.sectionId || "";
      oldNode.replaceWith(node);
      ["tl-history", "tl-board"].forEach(function (cls) {                  // keep History / Board open
        const was = oldNode.querySelector("." + cls);
        const now = node.querySelector("." + cls);
        if (was && was.open && now) now.open = true;
      });
      if (hadFocus) node.focus();
    }
  }                                                                         // replaceItem(): swap just that item's DOM

  function toggleTick(ref) {
    const item = state.items.get(ref);
    if (!item) return;
    change(ref, item.done ? "reopen" : "tick", {});
  }                                                                         // click a box: tick, or reopen a ticked one

  function recolour(ref, colour) {
    closeMenu();
    const item = state.items.get(ref);
    if (!item || item.colour === colour && !item.done) return;
    change(ref, "colour", { colour: colour });
  }                                                                         // recolour(): the item moves sections

  function inlineBar(ref) {
    const node = state.nodes.get(ref);
    if (!node) return null;
    const bar = node.querySelector(".tl-bar-inline");
    bar.replaceChildren();
    bar.hidden = false;
    return bar;
  }                                                                         // the item's (cleared) bar

  function closeBar(bar) { bar.hidden = true; bar.replaceChildren(); }     // hide an item's bar

  function overrideBar(ref, message, op, body) {
    const bar = inlineBar(ref);
    if (!bar) { failed(new Error(message)); return; }
    bar.classList.add("tl-override");
    bar.append(el("span", "tl-bar-text", message));
    const form = el("form", "tl-bar-form");
    const reason = el("input");
    reason.maxLength = 300;
    reason.placeholder = "Why change it anyway?";
    reason.setAttribute("aria-label", "Reason for changing a claimed item");
    const go = el("button", "small", "Change it anyway");
    go.type = "submit";
    const cancel = el("button", "link small", "Cancel");
    cancel.type = "button";
    cancel.addEventListener("click", function () { closeBar(bar); setStatus("Not changed"); });
    form.append(reason, go, cancel);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      const why = reason.value.trim();
      if (!why) { reason.focus(); return; }
      closeBar(bar);
      change(ref, op, Object.assign({}, body, { override: why }));
    });
    bar.append(form);
    reason.focus();
  }                                                                         // a claimed item: "change it anyway, because…"

  function staleBar(ref, detail, op, body) {
    const bar = inlineBar(ref);
    if (!bar) { failed(new Error(detail.message)); return; }
    bar.classList.add("tl-stale");
    bar.append(el("span", "tl-bar-text", "Changed by someone else: " + (detail.message || "")));
    const mine = el("button", "small", "Keep mine");
    mine.type = "button";
    mine.addEventListener("click", function () {
      closeBar(bar);
      const newer = detail.item && detail.item.revision;
      change(ref, op, Object.assign({}, body, newer !== undefined ? { revision: newer } : {}));
    });
    const theirs = el("button", "small", "Take theirs");
    theirs.type = "button";
    theirs.addEventListener("click", function () {
      closeBar(bar);
      state.items.delete(ref);                                              // force a redraw of this item
      state.nodes.delete(ref);
      refresh();
    });
    bar.append(mine, theirs);
    mine.focus();
  }                                                                         // a stale edit: keep mine / take theirs

  // --------------------------------------------------------------- title
  function editTitle(ref) {
    const node = state.nodes.get(ref);
    const item = state.items.get(ref);
    if (!node || !item) return;
    const span = node.querySelector(".tl-title");
    const input = el("input", "tl-title-input");
    input.value = item.title || "";
    input.maxLength = 300;
    input.setAttribute("aria-label", "Title of " + ref + " (Enter saves, Escape cancels)");
    input.dataset.dirty = "1";
    let done = false;
    function finish(save) {
      if (done) return;
      done = true;
      const text = input.value.trim();
      input.replaceWith(span);
      if (save && text && text !== item.title) {
        change(ref, "title", { title: text, revision: item.revision });
      } else {
        span.focus();
      }
    }
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); finish(true); }
      else if (e.key === "Escape") { e.preventDefault(); finish(false); }
    });
    input.addEventListener("blur", function () { finish(true); });          // leaving the line saves it
    span.replaceWith(input);
    input.focus();
    input.select();
  }                                                                         // editTitle(): click to type, Enter saves, Escape cancels

  // --------------------------------------------------------------- fields
  function editField(ref, key, value) {
    const node = state.nodes.get(ref);
    if (!node) return;
    const box = node.querySelector(".tl-field-editor");
    box.replaceChildren();
    box.hidden = false;
    const form = el("form", "tl-field-form");
    form.autocomplete = "off";
    const keyInput = el("input", "tl-field-key");
    keyInput.value = key;
    keyInput.maxLength = 40;
    keyInput.placeholder = "field";
    keyInput.setAttribute("list", "tl-field-keys");
    keyInput.setAttribute("aria-label", "Field name");
    keyInput.readOnly = !!key;
    const valueInput = el("input", "tl-field-value");
    valueInput.value = value || "";
    valueInput.maxLength = 500;
    valueInput.placeholder = key === "criticality" ? "critical, high, medium or low" : "value (empty clears it)";
    valueInput.setAttribute("aria-label", "Value (empty clears it)");
    valueInput.dataset.dirty = "1";
    const save = el("button", "small", "Save");
    save.type = "submit";
    const cancel = el("button", "link small", "Cancel");
    cancel.type = "button";
    function close() { box.hidden = true; box.replaceChildren(); }
    cancel.addEventListener("click", close);
    form.addEventListener("keydown", function (e) { if (e.key === "Escape") { e.preventDefault(); close(); } });
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      const k = keyInput.value.trim().toLowerCase();
      if (!/^[a-z][a-z0-9_]*$/.test(k)) { keyInput.focus(); setStatus("A field name is lower-case letters, digits and _", "error"); return; }
      const v = valueInput.value.trim();
      close();
      change(ref, "field", { key: k, value: v || null });
    });
    form.append(keyInput, valueInput, save, cancel);
    box.append(form);
    (key ? valueInput : keyInput).focus();
  }                                                                         // a chip's small editor: key, value; empty clears

  function fieldKeyList() {
    const dl = el("datalist");
    dl.id = "tl-field-keys";
    FIELD_KEYS.forEach(function (k) { dl.append(new Option(k)); });
    document.body.append(dl);
  }                                                                         // suggestions for "+ field"

  // -------------------------------------------------------- colour menu
  function openMenu(ref, anchor) {
    closeMenu();
    const node = state.nodes.get(ref);
    if (!node) return;
    const menu = el("div", "tl-menu glass");
    menu.setAttribute("role", "menu");
    menu.setAttribute("aria-label", "Colour of " + ref);
    COLOURS.forEach(function (c, i) {
      const b = el("button", "tool", c + " " + capital(COLOUR_NAMES[c] || ""));
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.title = "Alt+" + (i + 1);
      b.addEventListener("click", function () { recolour(ref, c); });
      menu.append(b);
    });
    menu.addEventListener("keydown", function (e) {
      const items = Array.from(menu.querySelectorAll("button"));
      const at = items.indexOf(document.activeElement);
      if (e.key === "Escape") { e.preventDefault(); closeMenu(); anchor.focus(); }
      else if (e.key === "ArrowDown") { e.preventDefault(); items[(at + 1) % items.length].focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); items[(at - 1 + items.length) % items.length].focus(); }
    });
    node.querySelector(".tl-item-head").append(menu);
    state.menu = menu;
    menu.querySelector("button").focus();
  }                                                                         // openMenu(): 🟥 🟧 🟨 ⬜ 🔚 by the item

  function closeMenu() {
    if (state.menu) { state.menu.remove(); state.menu = null; }
  }                                                                         // closeMenu(): remove the colour menu

  function longPress(target, fn) {
    let timer = null;
    target.addEventListener("pointerdown", function (e) {
      if (e.pointerType !== "touch") return;
      timer = setTimeout(function () { target.dataset.longPressed = "1"; fn(); }, 550);
    });
    ["pointerup", "pointercancel", "pointerleave"].forEach(function (ev) {
      target.addEventListener(ev, function () { clearTimeout(timer); });
    });
  }                                                                         // a long press on a touch screen

  // ------------------------------------------------------------- keyboard
  function itemKeys(e, ref) {
    if (isTyping(e.target)) return;
    if (!state.list || !state.list.can_change) return;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      toggleTick(ref);
    } else if (e.altKey && /^[1-5]$/.test(e.key)) {
      e.preventDefault();
      recolour(ref, COLOURS[Number(e.key) - 1]);
    } else if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      e.preventDefault();
      nudge(ref, e.key === "ArrowUp" ? -1 : 1);
    }
  }                                                                         // Ctrl+Enter ticks; Alt+1…5 recolours

  // -------------------------------------------------------------- history
  function historyBox(ref, can) {
    const d = el("details", "tl-history");
    const s = el("summary", "small", "History");
    const body = el("div", "tl-history-body");
    d.append(s, body);
    d.addEventListener("toggle", function () { if (d.open) loadHistory(ref, body, can); });
    return d;
  }                                                                         // the item's History disclosure

  async function loadHistory(ref, body, can) {
    body.replaceChildren(el("p", "muted small", "Loading…"));
    let events;
    try {
      events = (await call("GET", "/api/tasklists/" + state.list.id + "/events?ref=" + encodeURIComponent(ref))).events;
    } catch (e) { body.replaceChildren(el("p", "error small", e.message)); return; }
    body.replaceChildren();
    if (!events.length) { body.append(el("p", "muted small", "No changes yet.")); return; }
    const ul = el("ul", "tl-events");
    events.forEach(function (ev) {
      const li = el("li", "tl-event" + (ev.undone_by ? " tl-undone" : ""));
      li.append(el("span", "tl-event-at muted small", (ev.at || "").replace(/(\d)T(\d)/, "$1 $2")),
                el("span", "tl-event-who small", ev.who + (ev.via ? " (" + ev.via + ")" : "")),
                el("span", "tl-event-summary", ev.summary || ev.op));
      if (ev.undone_by) li.append(chip("undone", "tl-undone-chip"));
      else if (can && ev.op !== "undo" && ev.op !== "import") {
        const undo = el("button", "link small", "Undo");
        undo.type = "button";
        undo.setAttribute("aria-label", "Undo: " + (ev.summary || ev.op));
        undo.addEventListener("click", async function () {
          undo.disabled = true;
          setStatus("Undoing…");
          try {
            const res = await call("POST", "/api/tasklists/" + state.list.id + "/events/" + ev.id + "/undo");
            setStatus("Undone " + timeNow(), "ok");
            const before = state.items.get(ref);
            if (res.item && before && res.item.colour === before.colour) {
              replaceItem(res.item);                                        // just that item (History stays open)
            } else {
              state.items.delete(ref);                                      // gone, or moved section: redraw the list
              state.nodes.delete(ref);
              state.focusRef = ref;
              await refresh();
              const node = state.nodes.get(ref);
              if (node) node.querySelector(".tl-history").open = true;      // keep the history open after the redraw
            }
            loadHitlist();
          } catch (e) { undo.disabled = false; setStatus("Not undone: " + e.message, "error"); failed(e); }
        });
        li.append(undo);
      }
      ul.append(li);
    });
    body.append(ul);
  }                                                                         // loadHistory(): newest first, each with Undo

  // --------------------------------------------------------------- source
  /* Source mode: the list's .mtl.md in CodeMirror (a plain textarea when it doesn't load). Save sends the text it
     was loaded from as `base`, so the server merges item by item and keeps what others changed meanwhile. */
  let cm = null;                                                            // the CodeMirror editor, once made
  function sourceEditor() {
    if (cm) return cm;
    const area = $("tl-source-text");
    if (window.CodeMirror && typeof window.CodeMirror.fromTextArea === "function") {
      const made = window.CodeMirror.fromTextArea(area, {
        mode: "markdown", lineNumbers: true, lineWrapping: true, viewportMargin: Infinity,
        extraKeys: { "Ctrl-S": function () { saveSource(); }, "Cmd-S": function () { saveSource(); } },
      });
      made.on("change", sourceChanged);
      cm = { getValue: function () { return made.getValue(); }, setValue: function (v) { made.setValue(v); },
             refresh: function () { made.refresh(); }, readOnly: function (on) { made.setOption("readOnly", on); },
             focus: function () { made.focus(); } };
    } else {
      area.addEventListener("input", sourceChanged);
      area.addEventListener("keydown", function (e) {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); saveSource(); }
      });
      cm = { getValue: function () { return area.value; }, setValue: function (v) { area.value = v; },
             refresh: function () {}, readOnly: function (on) { area.readOnly = on; }, focus: function () { area.focus(); } };
    }
    return cm;
  }                                                                         // sourceEditor(): CodeMirror or the textarea

  let settingSource = false;                                                // a load, not typing
  function sourceChanged() {
    if (settingSource) return;
    state.sourceDirty = cm.getValue() !== state.sourceBase;
    setStatus(state.sourceDirty ? "Unsaved changes" : "No changes", state.sourceDirty ? "muted" : "muted");
  }                                                                         // typing in Source marks it unsaved

  function setSourceText(text) {
    settingSource = true;
    sourceEditor().setValue(text);
    settingSource = false;
    state.sourceBase = text;
    state.sourceDirty = false;
  }                                                                         // load text as the new base

  function setMode(mode) {
    if (mode === state.mode) return;
    if (state.mode === "source" && state.sourceDirty) {                     // unsaved text: ask first, in the page
      askLeave(function () { setMode(mode); });
      return;
    }
    state.mode = mode;
    $("tl-visual").hidden = mode !== "visual";
    $("tl-source").hidden = mode !== "source";
    $("tl-show-visual").setAttribute("aria-pressed", String(mode === "visual"));
    $("tl-show-source").setAttribute("aria-pressed", String(mode === "source"));
    if (mode === "source" && state.list) {
      const ed = sourceEditor();
      ed.readOnly(!state.list.can_change);
      $("tl-source-save").hidden = !state.list.can_change;
      $("tl-source-result").hidden = true;
      loadSource().then(function () { ed.refresh(); });
    } else if (mode === "visual" && state.list) {
      refresh();                                                            // a Source save may have changed items
    }
  }                                                                         // Visual / Source switch

  async function loadSource() {
    try {
      const resp = await fetch("/api/tasklists/" + state.list.id + "/export");
      if (!resp.ok) throw new Error("Couldn't load the text (" + resp.status + ")");
      setSourceText(await resp.text());
    } catch (e) { failed(e); }
  }                                                                         // the list's .mtl.md as the editor's base

  async function saveSource() {
    if (!state.list || !state.list.can_change || state.mode !== "source") return false;
    const mine = cm.getValue();
    setStatus("Saving…");
    let res;
    try {
      res = await call("PUT", "/api/tasklists/" + state.list.id + "/source", { base: state.sourceBase, text: mine });
    } catch (e) {
      setStatus("Not saved: " + e.message, "error");
      showSourceResult(null, e.message, mine);                              // e.g. "These IDs are used twice…": text kept
      return false;
    }
    setSourceText(res.text);                                                // the list as it is now
    setStatus("Saved " + timeNow(), "ok");
    showSourceResult(res, null, mine);
    state.items.clear();                                                    // Visual redraws from scratch next time
    state.nodes.clear();
    loadHitlist();
    return true;
  }                                                                         // saveSource(): PUT the text, show what happened

  function showSourceResult(res, error, mine) {
    const box = $("tl-source-result");
    box.replaceChildren();
    box.hidden = false;
    box.className = "tl-source-result " + (error ? "tl-sr-error" : (res.conflicts && res.conflicts.length ? "tl-sr-conflict" : "tl-sr-ok"));
    if (error) {
      box.append(el("strong", null, "Not saved. "), el("span", null, error + " Your text is still in the editor."));
      return;
    }
    const parts = [];
    if (res.changed && res.changed.length) parts.push(res.changed.length + " changed");
    if (res.added && res.added.length) parts.push(res.added.length + " added");
    if (res.removed && res.removed.length) parts.push(res.removed.length + " removed");
    box.append(el("strong", null, parts.length ? "Saved: " + parts.join(", ") + "." : "Saved: nothing had changed."));
    const named = [].concat(res.changed || [], res.added || [], res.removed || []);
    if (named.length) box.append(el("span", "small muted", " " + named.join(", ")));
    if (res.conflicts && res.conflicts.length) {
      box.append(el("p", "small", "Not saved, because someone else changed these meanwhile (theirs was kept):"));
      const ul = el("ul", "small");
      res.conflicts.forEach(function (c) {
        ul.append(el("li", null, (c.ref === "list" ? "The header or headings" : c.ref) + ": " + (c.why || "changed by someone else")));
      });
      box.append(ul);
      const copy = el("button", "small", "Copy my version");
      copy.type = "button";
      copy.addEventListener("click", async function () {
        try { await navigator.clipboard.writeText(mine); toast("Your version is on the clipboard."); }
        catch (e) { toast("Couldn't reach the clipboard here.", true); }
      });
      box.append(copy);
    }
    const close = el("button", "link small", "✕");
    close.type = "button";
    close.setAttribute("aria-label", "Close this message");
    close.addEventListener("click", function () { box.hidden = true; });
    box.append(close);
  }                                                                         // the summary bar under Save

  function askLeave(then) {
    state.leaveTo = then;
    const bar = $("tl-leave");
    bar.hidden = false;
    $("tl-leave-save").focus();
  }                                                                         // "unsaved text: save / leave / stay"

  function leaveDecided(how) {
    const then = state.leaveTo;
    state.leaveTo = null;
    $("tl-leave").hidden = true;
    if (how === "stay" || !then) { if (cm) cm.focus(); return; }
    if (how === "save") {
      saveSource().then(function (ok) { if (ok) then(); });
      return;
    }
    state.sourceDirty = false;                                              // discard
    setSourceText(state.sourceBase || "");
    then();
  }                                                                         // what the leave bar's buttons do

  // ------------------------------------------------------------- moving
  /* Drag an item by its ⠿ handle (pointer events: mouse, pen and touch alike) within its section or into another
     one; dropping sends POST …/move {section_id, position}. Into another colour's section the item takes that colour. */
  function startDrag(e, ref, handle) {
    if (e.button !== undefined && e.button !== 0) return;
    const node = state.nodes.get(ref);
    if (!node) return;
    e.preventDefault();                                                     // moving the node drops pointer capture, so
    const from = { section: node.dataset.sectionId, next: node.nextSibling, parent: node.parentNode };
    node.classList.add("tl-dragging");
    document.body.classList.add("tl-drag-on");
    function move(ev) {
      if (ev.pointerId !== e.pointerId) return;
      const under = document.elementFromPoint(ev.clientX, ev.clientY);
      if (!under) return;
      const other = under.closest(".tl-item");
      const box = under.closest(".tl-items");
      if (other && other !== node && other.parentNode.classList.contains("tl-items")) {
        const r = other.getBoundingClientRect();
        other.parentNode.insertBefore(node, ev.clientY < r.top + r.height / 2 ? other : other.nextSibling);
      } else if (box && !other && box !== node.parentNode) {
        box.append(node);                                                   // an empty section, or its end
      }
      if (ev.clientY < 40) window.scrollBy(0, -12);                         // scroll near the edges
      else if (ev.clientY > window.innerHeight - 40) window.scrollBy(0, 12);
    }
    function end(ev) {
      if (ev && ev.pointerId !== undefined && ev.pointerId !== e.pointerId) return;
      document.removeEventListener("pointermove", move);                   // the document hears the drag instead
      document.removeEventListener("pointerup", end);
      document.removeEventListener("pointercancel", end);
      document.removeEventListener("keydown", esc, true);
      node.classList.remove("tl-dragging");
      document.body.classList.remove("tl-drag-on");
      const box = node.parentNode;
      const cancelled = ev === "cancel" || (ev && ev.type === "pointercancel");
      if (cancelled || !box || !box.dataset.sectionId) { from.parent.insertBefore(node, from.next); return; }
      const position = Array.from(box.querySelectorAll(":scope > .tl-item")).indexOf(node);
      if (box === from.parent && node.nextSibling === from.next) return;    // dropped where it was
      change(ref, "move", { section_id: Number(box.dataset.sectionId), position: position });
    }
    function esc(ev) { if (ev.key === "Escape") { ev.preventDefault(); end("cancel"); } }
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", end);
    document.addEventListener("pointercancel", end);
    document.addEventListener("keydown", esc, true);
  }                                                                         // startDrag(): drag and drop an item

  function nudge(ref, by) {
    const node = state.nodes.get(ref);
    if (!node || !node.parentNode) return;
    const siblings = Array.from(node.parentNode.querySelectorAll(":scope > .tl-item"));
    const at = siblings.indexOf(node);
    const to = at + by;
    if (to < 0 || to >= siblings.length) return;
    state.focusRef = ref;
    change(ref, "move", { section_id: Number(node.dataset.sectionId), position: to });
  }                                                                         // Alt+↑ / Alt+↓: one place up or down

  // -------------------------------------------------------------- health
  async function loadHealth() {
    if (!state.list) return;
    const box = $("tl-health");
    let found;
    try {
      found = (await call("GET", "/api/tasklists/" + state.list.id + "/health")).health || [];
    } catch (e) { box.hidden = true; return; }
    $("tl-health-sum").textContent = "Health (" + found.length + ")";
    box.hidden = !found.length;
    box.classList.toggle("tl-health-bad", found.length > 0);
    const ul = $("tl-health-list");
    ul.replaceChildren();
    found.forEach(function (h) {
      const li = el("li", "tl-health-" + h.kind);
      if (h.ref && state.nodes.has(h.ref)) {
        const a = el("a", null, h.text);
        a.href = "#list/" + state.list.id + "/" + encodeURIComponent(h.ref);
        li.append(a);
      } else {
        li.append(el("span", null, h.text));
      }
      ul.append(li);
    });
  }                                                                         // "Health (n)": what needs a look in the list

  // --------------------------------------------------------------- board
  function boardKeyFor(item) {
    const words = (item.title || "").toLowerCase().replace(/[^a-z0-9\s-]/g, " ").split(/[\s-]+/).filter(Boolean).slice(0, 5);
    return [item.ref.toLowerCase()].concat(words).join("-").slice(0, 60);
  }                                                                         // "w-58-set-up-three-computers"

  function boardBox(item, can) {
    const d = el("details", "tl-board");
    d.append(el("summary", "small", item.board ? "Board · " + item.board : "Board"));
    const body = el("div", "tl-board-body");
    d.append(body);
    d.addEventListener("toggle", function () { if (d.open) drawBoard(item, can, body); });
    return d;
  }                                                                         // the item's scratchpad Board disclosure

  async function drawBoard(item, can, body) {
    body.replaceChildren();
    if (!item.board) {
      body.append(el("p", "muted small", "No scratchpad board is linked to this item."));
      if (!can) return;
      const start = el("button", "small", "Start a board");
      start.type = "button";
      const key = boardKeyFor(item);
      start.title = key;
      start.addEventListener("click", function () { change(item.ref, "field", { key: "board", value: key }); });
      const form = el("form", "tl-board-link");
      form.autocomplete = "off";
      const input = el("input");
      input.maxLength = 60;
      input.placeholder = "an existing board, e.g. w-58-set-up-three-computers";
      input.setAttribute("aria-label", "Board to link");
      input.addEventListener("input", function () { input.dataset.dirty = input.value ? "1" : ""; });
      const link = el("button", "small", "Link a board");
      link.type = "submit";
      form.append(input, link);
      form.addEventListener("submit", function (e) {
        e.preventDefault();
        const v = input.value.trim().toLowerCase().replace(/\s+/g, "-");
        if (v) change(item.ref, "field", { key: "board", value: v });
      });
      body.append(start, form);
      return;
    }
    const open = el("a", "small", "Open on Scratchpad");
    open.href = "/scratchpad#b:" + encodeURIComponent(item.board);
    body.append(open);
    const notes = el("div", "tl-board-notes");
    notes.append(el("p", "muted small", "Loading…"));
    body.append(notes);
    let feed;
    try {
      feed = await call("GET", "/api/scratchpad/feed?board=" + encodeURIComponent(item.board));
    } catch (e) { notes.replaceChildren(el("p", "error small", e.message)); return; }
    notes.replaceChildren();
    const live = (feed.notes || []).filter(function (n) { return n.status === "open"; });
    if (!live.length) notes.append(el("p", "muted small", "No open notes on this board."));
    live.forEach(function (n) {
      const note = el("article", "tl-note" + (n.author === "person" ? " tl-note-you" : ""));
      const meta = el("div", "tl-note-meta small muted");
      meta.append(el("strong", null, n.author === "person" ? "You" : (n.agent || "")));
      if (n.claimed_by) meta.append(chip("🔒 " + n.claimed_by, "tl-claim"));
      meta.append(el("span", null, (n.at || "").replace(/(\d)T(\d)/, "$1 $2")));
      const text = el("div", "tl-note-text wiki-body");
      text.innerHTML = n.html || "";                                        // the server's rendering (raw HTML escaped)
      note.append(meta, text);
      notes.append(note);
    });
    const form = el("form", "tl-board-write");
    form.autocomplete = "off";
    const ta = el("textarea");
    ta.rows = 2;
    ta.maxLength = 8000;
    ta.placeholder = "Write a direction on the board (Markdown)";
    ta.setAttribute("aria-label", "Write on board " + item.board);
    ta.addEventListener("input", function () { ta.dataset.dirty = ta.value ? "1" : ""; });
    const send = el("button", "small", "Send");
    send.type = "submit";
    form.append(ta, send);
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      const text = ta.value.trim();
      if (!text) return;
      send.disabled = true;
      try {
        await call("POST", "/api/scratchpad/notes", { board: item.board, text: text });
        ta.value = "";
        ta.dataset.dirty = "";
        await drawBoard(item, can, body);
      } catch (err) { failed(err); } finally { send.disabled = false; }
    });
    body.append(form);
  }                                                                         // drawBoard(): open notes + a write box

  // ------------------------------------------------------------ new list
  function newListOpen(show) {
    $("tl-new-list").hidden = !show;
    $("tl-new-list-open").setAttribute("aria-expanded", String(show));
    $("tl-nl-error").hidden = true;
    if (show) $("tl-nl-title").focus();
  }                                                                         // show / hide the New list form

  function newListWhere() {
    const folder = document.querySelector("input[name=tl-nl-where]:checked").value === "folder";
    $("tl-nl-pick").hidden = !folder;
    $("tl-nl-place").textContent = folder ? (state.newListPlace ? state.newListPlace.label : "No folder chosen yet.") : "";
  }                                                                         // "No file" or "A live file in a folder"

  async function pickNewListPlace() {
    try {
      const got = await window.Erynne.pickLocation({ title: "Where its live file goes", ok: "Put it here", writableOnly: true });
      if (got && got.collection_id) state.newListPlace = got;
    } catch (e) { failed(e); }
    newListWhere();
  }                                                                         // the Files page's folder picker

  async function createList(e) {
    e.preventDefault();
    const err = $("tl-nl-error");
    err.hidden = true;
    const title = $("tl-nl-title").value.trim();
    const prefix = $("tl-nl-prefix").value.trim().toUpperCase();
    const folder = document.querySelector("input[name=tl-nl-where]:checked").value === "folder";
    function refuse(msg) { err.textContent = msg; err.hidden = false; }
    if (!title) return refuse("Give the list a title.");
    if (!/^[A-Z][A-Z0-9]{0,7}$/.test(prefix)) return refuse("The prefix is a capital letter, then up to 7 letters or digits (e.g. PR).");
    if (folder && !state.newListPlace) return refuse("Choose a folder for its live file, or pick \"No file\".");
    const body = { title: title, prefix: prefix };
    if (folder) { body.collection_id = state.newListPlace.collection_id; body.folder_id = state.newListPlace.folder_id || null; }
    try {
      const res = await call("POST", "/api/tasklists", body);
      newListOpen(false);
      $("tl-new-list").reset();
      state.newListPlace = null;
      newListWhere();
      toast("List made: " + title);
      location.hash = "list/" + res.id;
    } catch (ex) { refuse(ex.message); }
  }                                                                         // createList(): POST /api/tasklists, then open it

  // ------------------------------------------------------------- hit list
  /* Today's hit list (web/hitlists.py, §3.8): big cards with a progress bar. Done rows are struck through and
     sink to the bottom of their group; hot rows (🟥 or critical items) glow; carried 3× or more get a tag; rows
     moved to another day are faded with "↪ moved to <day>". */
  async function loadHitlist() {
    let data;
    try {
      data = await call("GET", "/api/hitlist");
    } catch (e) {
      $("tl-hitlist-body").replaceChildren(el("p", "muted small", e.status === 404 ? "Hit lists aren't on this server yet." : e.message));
      return;
    }
    renderHitlist(data);
  }                                                                         // loadHitlist(): GET today's hit list

  function renderHitlist(data) {
    const body = $("tl-hitlist-body");
    body.replaceChildren();
    $("tl-hit-day").textContent = data.day || "";
    const counts = data.counts || { open: 0, done: 0, red: 0 };
    const total = (counts.open || 0) + (counts.done || 0);
    const progress = $("tl-hit-progress");
    progress.hidden = !data.exists || !total;
    if (total) {
      const pct = Math.round(100 * (counts.done || 0) / total);
      $("tl-hit-fill").style.width = pct + "%";
      const bar = progress.querySelector("[role=progressbar]");
      bar.setAttribute("aria-valuemax", String(total));
      bar.setAttribute("aria-valuenow", String(counts.done || 0));
      $("tl-hit-count").textContent = counts.done + " of " + total + " done" + (counts.red ? " · " + counts.red + " 🟥" : "");
    }
    if (!data.exists) {
      body.append(el("p", "muted", "No hit list for today yet. Add the first row below."));
      return;
    }
    if (data.title) $("tl-hitlist-head").textContent = data.title;
    if (data.intro_html) body.append(serverHtml("tl-hit-intro wiki-body", data.intro_html));
    (data.groups || []).forEach(function (g) {
      const group = el("section", "tl-hit-group");
      if (g.heading) group.append(el("h3", "tl-hit-group-head", g.heading.replace(/^#+\s*/, "")));
      if (g.before_html) group.append(serverHtml("tl-hit-before wiki-body", g.before_html));
      if (g.has_table) {
        const rows = (g.rows || []).slice().sort(function (a, b) { return (a.done ? 1 : 0) - (b.done ? 1 : 0); });
        const cards = el("div", "tl-hit-cards");
        rows.forEach(function (r) { cards.append(hitCard(r, g)); });
        group.append(cards);
      }
      if (g.after_html) group.append(serverHtml("tl-hit-after wiki-body", g.after_html));
      body.append(group);
    });
  }                                                                         // renderHitlist(): groups of row cards

  function serverHtml(cls, html) {
    const d = el("div", cls);
    d.innerHTML = html;                                                     // the server's rendering (raw HTML escaped)
    return d;
  }                                                                         // a block of server-rendered Markdown

  function hitCard(r, g) {
    const card = el("article", "tl-hit-card" + (r.done ? " tl-hit-done" : "") + (r.hot ? " tl-hit-hot" : "")
                                + (r.moved_to ? " tl-hit-moved" : ""));
    const tick = el("button", "tl-hit-tick", r.done ? "✅" : (r.items && r.items.length ? (r.items[0].done ? "✅" : r.items[0].colour) : "⬜"));
    tick.type = "button";
    tick.disabled = !!r.done || !!r.moved_to;
    tick.setAttribute("aria-label", r.done ? "Done" : "Tick this row" + (r.refs && r.refs.length ? " (ticks " + r.refs.join(", ") + ")" : ""));
    tick.addEventListener("click", function () { tickHitRow(r, tick); });
    card.append(tick);
    const main = el("div", "tl-hit-main");
    main.append(serverHtml("tl-hit-what wiki-body", r.what_html || ""));
    const meta = el("div", "tl-hit-meta");
    if (r.time) meta.append(chip("🕓 " + r.time, "tl-hit-time"));
    (r.items || []).forEach(function (it) {
      const a = el("a", "tl-chip tl-hit-item tl-c-" + colourClass(it.done ? "✅" : it.colour),
                   (it.done ? "✅" : it.colour) + " " + it.ref + (it.waiting ? " ⏸️" : ""));
      a.href = "#list/" + it.list_id + "/" + encodeURIComponent(it.ref);
      a.title = "Open " + it.ref + " in its list";
      meta.append(a);
      if (it.criticality) meta.append(critChip(it.criticality));
    });
    if (r.carried_count >= 3) meta.append(chip("carried " + r.carried_count + "×", "tl-hit-carried"));
    if (r.moved_to) meta.append(chip("↪ moved to " + r.moved_to, "tl-hit-moved-chip"));
    if (meta.childNodes.length) main.append(meta);
    if (r.how_html) main.append(serverHtml("tl-hit-how wiki-body small", r.how_html));
    card.append(main);
    return card;
  }                                                                         // hitCard(): one row as a big card

  async function tickHitRow(r, button) {
    button.disabled = true;
    try {
      const open = (r.items || []).filter(function (it) { return !it.done; });
      if ((r.items || []).length) {
        for (const it of open) {
          await call("POST", "/api/tasklists/" + it.list_id + "/items/" + encodeURIComponent(it.ref) + "/tick", {});
        }
      } else {
        await call("PATCH", "/api/hitlist/rows/" + r.id, { done: true });
      }
      toast("Ticked" + (r.refs && r.refs.length ? " " + r.refs.join(", ") : ""));
      await loadHitlist();
      if (state.view === "list" && state.list) refresh();
    } catch (e) {
      button.disabled = false;
      failed(e);                                                            // a claimed item: tick it in its list (override bar there)
    }
  }                                                                         // tickHitRow(): tick its items, or the row itself

  // -------------------------------------------------------------- polling
  function startPolling() {
    stopPolling();
    state.pollTimer = setInterval(function () {
      if (state.view === "list" && state.list && !document.hidden && state.mode === "visual"
          && !document.body.classList.contains("tl-drag-on")) refresh();          // not mid-drag
    }, POLL_MS);
  }                                                                         // re-read the open list every 20 s

  function stopPolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = null;
  }                                                                         // stop re-reading

  // ----------------------------------------------------------------- wiring
  document.querySelectorAll("#tl-tabs [role=tab]").forEach(function (tab) {
    tab.addEventListener("click", function () {
      if (tab.dataset.view === "list") return;
      location.hash = tab.dataset.view;
    });
  });
  $("tl-back").addEventListener("click", function () { location.hash = "lists"; });
  $("tl-close").addEventListener("click", function () { location.hash = "lists"; });
  $("tl-show-visual").addEventListener("click", function () { setMode("visual"); });
  $("tl-show-source").addEventListener("click", function () { setMode("source"); });
  $("tl-source-save").addEventListener("click", saveSource);
  $("tl-leave-save").addEventListener("click", function () { leaveDecided("save"); });
  $("tl-leave-discard").addEventListener("click", function () { leaveDecided("discard"); });
  $("tl-leave-stay").addEventListener("click", function () { leaveDecided("stay"); });
  $("tl-new-list-open").addEventListener("click", function () { newListOpen($("tl-new-list").hidden); });
  $("tl-nl-cancel").addEventListener("click", function () { newListOpen(false); });
  $("tl-nl-pick").addEventListener("click", pickNewListPlace);
  $("tl-nl-prefix").addEventListener("input", function () { this.value = this.value.toUpperCase(); });
  document.querySelectorAll("input[name=tl-nl-where]").forEach(function (r) { r.addEventListener("change", newListWhere); });
  $("tl-new-list").addEventListener("submit", createList);
  document.querySelectorAll(".tl-colour-toggle").forEach(function (b) {
    b.addEventListener("click", function () {
      const on = b.getAttribute("aria-pressed") !== "true";
      b.setAttribute("aria-pressed", String(on));
      if (on) state.openColours.add(b.dataset.colour); else state.openColours.delete(b.dataset.colour);
      scheduleOpen();
    });
  });
  ["tl-f-criticality", "tl-f-list", "tl-f-waiting"].forEach(function (id) { $(id).addEventListener("change", scheduleOpen); });
  ["tl-f-owner", "tl-f-text"].forEach(function (id) { $(id).addEventListener("input", scheduleOpen); });
  $("tl-filters").addEventListener("submit", function (e) { e.preventDefault(); loadOpen(); });
  document.addEventListener("click", function (e) {
    if (state.menu && !state.menu.contains(e.target) && !e.target.closest(".tl-more, .tl-box")) closeMenu();
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && state.menu) closeMenu(); });
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden && state.view === "list" && state.list) refresh();
  });
  window.addEventListener("hashchange", route);
  $("tl-hit-add").addEventListener("submit", async function (e) {
    e.preventDefault();
    const what = $("tl-hit-what").value.trim();
    if (!what) return;
    try {
      await call("POST", "/api/hitlist/rows", { what: what, time: $("tl-hit-time").value.trim() });
      $("tl-hit-what").value = "";
      $("tl-hit-time").value = "";
      await loadHitlist();
    } catch (err) { failed(err); }
  });                                                                       // add a row to today's hit list
  document.addEventListener("visibilitychange", function () { if (!document.hidden) loadHitlist(); });
  fieldKeyList();
  loadHitlist();

  /* A hook for the hit list (another session; #tl-hitlist): open a list at an item, re-read the open list. */
  window.Erynne.tasklists = {
    open: function (listId, ref) { location.hash = "list/" + listId + (ref ? "/" + encodeURIComponent(ref) : ""); },
    refresh: function () { return state.list ? refresh() : loadLists(); },
  };

  route();
})();
