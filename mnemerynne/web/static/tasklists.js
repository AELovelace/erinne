/* The Tasklists page (tasklists.html, web/tasklists.py, web/hitlists.py; docs/plans/tasklists.md §3.1, §3.2, MN-25).
   Laid out like Files (files.html, files.js) with its classes: the places on the far left (🎯 Today's hit list, All
   open, every list with its open counts and Health), the tasks in the middle (a toolbar with filters, a breadcrumb,
   rows grouped by colour section, done ones folded at the bottom), and the selected task's details on the right.
   The address says where you are: #hitlist, #open, #list/<id>, #list/<id>/<ref> (a task) or #list/<id>/source (the
   list as text). On a phone one pane shows at a time: the places are a drawer, the details a sheet with ‹ Tasks.
   Every change is one request about one task and is saved at once; the answer's task replaces what's drawn. The
   view is re-read every 20 s; the details aren't redrawn while you're typing in them. A claimed task (409 with a
   message) gets an in-page "change it anyway, because…" bar; a stale title edit (409 with {message, item}) gets
   "keep mine / take theirs". User text only ever goes in through textContent; the only HTML inserted is the
   server's rendering (`html`, `pre_html`, `*_html`), which escapes raw HTML. No native dialogs (alert/confirm/prompt):
   the desktop app's embedded browser blocks them. */
(function () {
  "use strict";

  const { el, toast, drawer } = window.Erynne;                               // shared helpers (picker.js)
  const $ = function (id) { return document.getElementById(id); };          // a node by id
  const root = $("tl");
  if (!root) return;                                                        // not the Tasklists page

  const COLOURS = (root.dataset.colours || "🟥 🟧 🟨 ⬜ 🔚").split(" ").filter(Boolean);   // the 5 open boxes
  const COLOUR_NAMES = { "🟥": "today", "🟧": "this week", "🟨": "this month", "⬜": "when there's time", "🔚": "last" };
  const SECTION_NAMES = { "🟥": "🔴 Today", "🟧": "🟠 This week", "🟨": "🟡 This month", "⬜": "🟢 When there's time", "🔚": "🔚 Last" };
  const CRIT_MARKS = { critical: "‼️", high: "❗", medium: "•", low: "•" };   // the criticality chip's mark
  const FIELD_KEYS = ["owner", "waiting", "criticality", "due", "ticket", "parent", "board", "links"];   // chips, in order
  const POLL_MS = 20000;                                                    // how often the view is re-read
  const STEPS_SHOWN = 3;                                                    // steps shown before "show all N steps"
  const narrow = window.matchMedia("(max-width: 760px)");                   // a phone: one pane at a time

  const state = {
    view: "hitlist",      // hitlist | open | list
    listId: null,         // the list shown (view "list")
    lists: [],            // GET /api/tasklists
    health: new Map(),    // list id -> GET …/health
    data: new Map(),      // list id -> GET /api/tasklists/{id} (sections and items)
    openItems: [],        // GET /api/tasklists/open (view "open")
    hit: null,            // GET /api/hitlist (view "hitlist")
    sel: null,            // the selected task {listId, ref}
    hitSel: null,         // the selected hit-list row id (a row without tasks)
    collapsed: new Set(), // section groups folded by the person ("<list>:<section>")
    unfolded: new Set(),  // Done groups opened by the person
    detailOpen: new Set(),// Board / History kept open across redraws
    filters: { colours: new Set(), crit: "", owner: "", waiting: false, text: "" },
    mode: "tasks",        // tasks | source
    sourceListId: null,
    sourceBase: null,     // Source: the text as loaded (sent back as `base` so the server can merge)
    sourceDirty: false,   // Source: typed changes not saved yet
    leaveTo: null,        // what to do once the person decides about unsaved Source text
    lastHash: "",         // the address the page shows now (to put it back when leaving is held)
    menu: null,           // the open colour menu, if any
    newListPlace: null,   // New list: the chosen {collection_id, folder_id, label}
    pollTimer: null,
    filterTimer: null,
    dragging: false,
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
      const detail = data && data.detail;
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
    ["tl-status", "tl-source-status"].forEach(function (id) {
      const s = $(id);
      s.textContent = text;
      s.className = "small tl-status " + (kind || "muted");
    });
  }                                                                         // the status line ("Saved 16:31")

  function ago(stamp) {
    const t = Date.parse(stamp || "");
    if (isNaN(t)) return "";
    const mins = Math.round((Date.now() - t) / 60000);
    if (mins < 1) return "just now";
    if (mins < 60) return mins + " min ago";
    if (mins < 24 * 60) return Math.round(mins / 60) + " h ago";
    return new Date(t).toLocaleDateString();
  }                                                                         // "5 min ago", "3 h ago", a date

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

  function colourClass(colour) {
    return { "🟥": "red", "🟧": "orange", "🟨": "yellow", "⬜": "white", "🔚": "last", "✅": "done" }[colour] || "none";
  }                                                                         // a CSS-friendly name for a box

  function critChip(level) {
    return chip((CRIT_MARKS[level] || "•") + " " + level, "tl-crit tl-crit-" + level, "Criticality: " + level);
  }                                                                         // ‼️ critical, ❗ high, • medium/low

  function claimBadge(i) {
    const left = minutesLeft(i.claim_ends);
    return chip("🔒 " + i.claimed_by + (left !== null ? ", " + left + " min left" : ""), "tl-claim",
                "Claimed by " + i.claimed_by + " until " + i.claim_ends);
  }                                                                         // "🔒 work-lumi:x, 40 min left"

  function capital(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }  // "today" -> "Today"

  function isTyping(target) {
    return !!target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT"
                        || target.isContentEditable);
  }                                                                         // is the key going into a field?

  function serverHtml(cls, html) {
    const d = el("div", cls);
    d.innerHTML = html || "";                                               // the server's rendering (raw HTML escaped)
    return d;
  }                                                                         // a block of server-rendered Markdown

  function stamp(s) { return (s || "").replace(/(\d)T(\d)/, "$1 $2"); }    // "2026-12-01T17:05:00Z" -> "2026-12-01 17:05:00Z"

  // ------------------------------------------------------------------- data
  function listMeta(id) { return state.lists.find(function (l) { return l.id === id; }) || null; }   // a list's card data

  function canChange(listId) {
    const d = state.data.get(listId);
    if (d) return !!d.can_change;
    const l = listMeta(listId);
    return !!(l && l.can_change);
  }                                                                         // may the person change this list?

  function findItem(listId, ref) {
    const d = state.data.get(listId);
    if (!d) return null;
    for (const s of d.sections) for (const i of s.items) if (i.ref === ref) return i;
    return null;
  }                                                                         // a task from a loaded list

  function sectionOf(listId, ref) {
    const d = state.data.get(listId);
    if (!d) return null;
    return d.sections.find(function (s) { return s.items.some(function (i) { return i.ref === ref; }); }) || null;
  }                                                                         // the section a task sits in

  function putItem(listId, item) {
    const s = sectionOf(listId, item.ref);
    if (!s) return false;
    const at = s.items.findIndex(function (i) { return i.ref === item.ref; });
    const old = s.items[at];
    if (item.claimed_by === undefined) { item.claimed_by = old.claimed_by; item.claim_ends = old.claim_ends; }
    if (item.html === undefined) item.html = old.html;
    s.items[at] = item;
    return true;
  }                                                                         // swap a task's data for a newer one

  async function loadLists() {
    try { state.lists = (await call("GET", "/api/tasklists")).lists; }
    catch (e) { failed(e); return; }
    renderTree();
  }                                                                         // every list the person can see

  async function loadAllHealth() {
    renderTree();                                                         // counts come with /api/tasklists (health_count)
  }                                                                         // Health (n) for each list in the side

  async function loadList(id) {
    const d = await call("GET", "/api/tasklists/" + id);
    state.data.set(id, d);
    return d;
  }                                                                         // one list's sections and tasks

  function openQuery() {
    const q = new URLSearchParams();
    const f = state.filters;
    f.colours.forEach(function (c) { q.append("colour", c); });
    if (f.crit) q.append("criticality", f.crit);
    if (f.owner) q.append("owner", f.owner);
    if (f.waiting) q.append("waiting", "true");
    if (f.text) q.append("text", f.text);
    return q.toString();
  }                                                                         // the toolbar's filters as a query string

  async function loadOpen() {
    state.openItems = (await call("GET", "/api/tasklists/open?" + openQuery())).items;
  }                                                                         // the roll-up across lists

  async function loadHit() {
    try { state.hit = await call("GET", "/api/hitlist"); }
    catch (e) { state.hit = { exists: false, groups: [], counts: { open: 0, done: 0, red: 0 }, error: e.message }; }
  }                                                                         // today's hit list

  // ------------------------------------------------------------------- routing
  function route() {
    const hash = decodeURIComponent(location.hash.replace(/^#/, ""));
    const m = /^list\/(\d+)(?:\/(.+))?$/.exec(hash);
    const toSource = !!(m && m[2] === "source" && Number(m[1]) === state.sourceListId);
    if (state.mode === "source" && state.sourceDirty && !toSource) {
      const target = location.hash;
      history.replaceState(null, "", state.lastHash || "#hitlist");        // hold the page here…
      askLeave(function () { location.hash = target; });                   // …until the person decides
      return;
    }
    state.lastHash = location.hash;
    closeMenu();
    closeListMenu();
    if (sideDrawer) sideDrawer.close();
    if (m && m[2] === "source") { openSource(Number(m[1])); return; }
    showSource(false);
    if (m) openListView(Number(m[1]), m[2] || null);
    else if (hash === "open") openOpenView();
    else openHitView();
  }                                                                         // route(): the address picks the view

  function setHash(h) {
    if (location.hash === h) return;
    history.replaceState(null, "", h);
    state.lastHash = h;
  }                                                                         // change the address without re-routing

  async function openListView(id, ref) {
    const changed = state.view !== "list" || state.listId !== id;
    state.view = "list";
    state.listId = id;
    state.hitSel = null;
    if (ref) state.sel = { listId: id, ref: ref };
    else if (changed || (state.sel && state.sel.listId !== id)) state.sel = null;
    if (changed) { $("tl-list").replaceChildren(el("p", "muted small tl-loading", "Loading…")); showDetailsPane(!!ref); }
    try { await loadList(id); }
    catch (e) {
      renderAll();
      $("tl-list").replaceChildren(el("p", "error", e.message));
      return;
    }
    renderAll();
    if (ref) { scrollToRow(id, ref); if (narrow.matches) showDetailsPane(true); }
  }                                                                         // a list: its tasks, maybe one selected

  async function openOpenView() {
    state.view = "open";
    state.listId = null;
    state.hitSel = null;
    renderAll();
    try { await loadOpen(); } catch (e) { failed(e); }
    renderLeft();
    renderDetails();
  }                                                                         // All open: the roll-up

  async function openHitView() {
    state.view = "hitlist";
    state.listId = null;
    renderAll();
    await loadHit();
    renderAll();
    if (location.hash === "#hitlist") $("tl-list").focus({ preventScroll: false });
  }                                                                         // 🎯 Today's hit list

  // --------------------------------------------------------------- drawing
  function renderAll() {
    renderTree();
    renderCrumbs();
    renderToolbar();
    renderLeft();
    renderDetails();
  }                                                                         // the whole page from the state

  function navNode(label, opts) {
    const li = el("li");
    li.setAttribute("role", "treeitem");
    const row = el("div", "tree-row tl-nav" + (opts.current ? " current" : ""));
    const btn = el("button", "tree-label tl-nav-label");
    btn.type = "button";
    btn.append(el("span", "tl-nav-name", label));
    if (opts.current) btn.setAttribute("aria-current", "true");
    if (opts.title) btn.title = opts.title;
    btn.addEventListener("click", function () {
      if (sideDrawer) sideDrawer.close();
      if (location.hash === opts.href) route(); else location.hash = opts.href;
    });
    if (opts.meta && opts.meta.length) {
      const meta = el("span", "tl-nav-meta");
      opts.meta.forEach(function (m) { meta.append(m); });
      btn.append(meta);
    }
    row.append(btn);
    li.append(row);
    return li;
  }                                                                         // a place in the side (tree-row classes from Files)

  function renderTree() {
    const tree = $("tl-tree");
    tree.replaceChildren();
    const hitOpen = state.hit && state.hit.counts ? state.hit.counts.open : null;
    tree.append(navNode("🎯 Today's hit list", { href: "#hitlist", current: state.view === "hitlist",
      meta: hitOpen ? [chip(hitOpen + " open", "tl-nav-count")] : [] }));
    let total = 0;
    state.lists.forEach(function (l) { COLOURS.forEach(function (c) { total += (l.open || {})[c] || 0; }); });
    tree.append(navNode("📋 All open", { href: "#open", current: state.view === "open",
      meta: total ? [chip(total + " open", "tl-nav-count")] : [] }));
    if (!state.lists.length) {
      const head = el("li", "tl-tree-group small muted", "Lists");
      head.setAttribute("role", "presentation");
      tree.append(head, el("li", "muted small tl-tree-empty", "No lists yet."));
    }
    // Grouped by the folder each list's file sits in, like Files (Task Lists first, then A-Z, "My lists" last).
    function groupRank(g) { return g === "Task Lists" ? "0" : g === "My lists" ? "2" : "1" + g.toLowerCase(); }
    let lastGroup = null;
    state.lists.slice().sort(function (a, b) {
      const ga = groupRank(a.group || "My lists"), gb = groupRank(b.group || "My lists");
      return ga === gb ? a.title.localeCompare(b.title) : ga.localeCompare(gb);
    }).forEach(function (l) {
      const group = l.group || "My lists";
      if (group !== lastGroup) {
        const head = el("li", "tl-tree-group small muted", group);
        head.setAttribute("role", "presentation");
        tree.append(head);
        lastGroup = group;
      }
      const meta = [];
      COLOURS.forEach(function (c) {
        const n = (l.open || {})[c];
        if (n) meta.push(chip(c + n, "tl-mini tl-c-" + colourClass(c), n + " " + COLOUR_NAMES[c]));
      });
      if (l.waiting) meta.push(chip("⏸️" + l.waiting, "tl-mini", l.waiting + " waiting"));
      const known = state.health.get(l.id);
      const issues = known ? known.length : (l.health_count || 0);
      if (issues) meta.push(chip("⚠ " + issues, "tl-mini tl-health-chip", "Health: " + issues + " to look at"));
      if (!l.can_change) meta.push(chip("read only", "tl-mini tl-readonly"));
      tree.append(navNode("📄 " + l.title, { href: "#list/" + l.id, current: state.view === "list" && state.listId === l.id,
                                            title: l.title + (l.prefix ? " (" + l.prefix + "-)" : ""), meta: meta }));
    });
  }                                                                         // renderTree(): hit list, All open, every list

  function crumb(text, onClick, current) {
    const b = el("button", "crumb" + (current ? " current" : ""), text);
    b.type = "button";
    if (current) b.setAttribute("aria-current", "page");
    if (onClick) b.addEventListener("click", onClick);
    return b;
  }                                                                         // one breadcrumb (Files' .crumb)

  function renderCrumbs() {
    const nav = $("tl-crumbs");
    nav.replaceChildren();
    const parts = [];
    parts.push(crumb("Tasklists", function () { location.hash = "open"; }, false));
    if (state.view === "hitlist") parts.push(crumb("🎯 Today's hit list", null, true));
    else if (state.view === "open") parts.push(crumb("All open", function () { selectNone(); }, !state.sel));
    else {
      const d = state.data.get(state.listId) || listMeta(state.listId) || { title: "…" };
      parts.push(crumb(d.title, function () { selectNone(); }, !state.sel));
    }
    if (state.sel && state.view !== "hitlist") parts.push(crumb(state.sel.ref, null, true));
    parts.forEach(function (p, i) {
      if (i) nav.append(el("span", "crumb-sep", "›"));
      nav.append(p);
    });
    $("tl-list-menu-wrap").hidden = state.view !== "list";
  }                                                                         // Tasklists › Work › W-58

  function renderToolbar() {
    const can = state.view === "list" && canChange(state.listId) && !!(state.data.get(state.listId) || {}).prefix;
    $("tl-new-task").disabled = !can;
    $("tl-new-task").title = can ? "A new task in this list" : "Open a list you may change to add a task";
    if (!can) $("tl-new-task-form").hidden = true;
    const filters = state.view !== "hitlist";
    document.querySelectorAll(".tl-colour-toggle, #tl-f-criticality, #tl-f-owner, #tl-f-waiting, #tl-search")
      .forEach(function (n) { n.disabled = !filters; });
    $("tl-hit-add").hidden = state.view !== "hitlist";
    $("tl-progress").hidden = state.view !== "hitlist" || !(state.hit && state.hit.exists);
  }                                                                         // what the toolbar offers here

  function filtersActive() {
    const f = state.filters;
    return f.colours.size > 0 || !!f.crit || !!f.owner || f.waiting || !!f.text;
  }                                                                         // is anything filtered?

  function passes(i) {
    const f = state.filters;
    if (f.colours.size && !f.colours.has(i.colour)) return false;
    if (f.crit && i.criticality !== f.crit) return false;
    if (f.owner && (i.owner || "").toLowerCase().indexOf(f.owner.toLowerCase()) < 0) return false;
    if (f.waiting && !i.waiting) return false;
    if (f.text) {
      const hay = ((i.ref || "") + " " + (i.title || "") + " " + (i.markdown || "")).toLowerCase();
      if (hay.indexOf(f.text.toLowerCase()) < 0) return false;
    }
    return true;
  }                                                                         // does a task pass the filters (list view)?

  function renderLeft() {
    const box = $("tl-list");
    const hadFocus = box.contains(document.activeElement);
    box.replaceChildren();
    box.className = "fm-list tl-list" + (state.view === "open" ? " with-list" : "") + (state.view === "hitlist" ? " tl-hit" : "");
    let rows = 0;
    if (state.view === "list") rows = renderListRows(box);
    else if (state.view === "open") rows = renderOpenRows(box);
    else rows = renderHitRows(box);
    const empty = $("tl-empty");
    empty.hidden = rows > 0 || state.view === "hitlist";
    empty.textContent = filtersActive() ? "Nothing here matches the filters." : "Nothing open here.";
    markSelection();
    if (hadFocus) {
      const r = box.querySelector(".tl-row[aria-selected=true]");
      (r || box).focus({ preventScroll: true });
    }
  }                                                                         // the middle pane, for the view

  function group(box, key, title, count, colour, collapsedByDefault) {
    const folded = collapsedByDefault ? !state.unfolded.has(key) : state.collapsed.has(key);
    const head = el("button", "tl-sec-head tl-s-" + colourClass(colour));
    head.type = "button";
    head.setAttribute("aria-expanded", String(!folded));
    head.append(el("span", "tl-sec-arrow", folded ? "▸" : "▾"), el("span", "tl-sec-name", title),
                el("span", "tl-sec-count small muted", String(count)));
    head.addEventListener("click", function () {
      if (collapsedByDefault) { if (state.unfolded.has(key)) state.unfolded.delete(key); else state.unfolded.add(key); }
      else if (state.collapsed.has(key)) state.collapsed.delete(key); else state.collapsed.add(key);
      renderLeft();
    });
    const items = el("div", "tl-sec-items");
    items.setAttribute("role", "group");
    items.setAttribute("aria-label", title);
    items.hidden = folded;
    box.append(head, items);
    return items;
  }                                                                         // a collapsible section of rows

  function renderListRows(box) {
    const d = state.data.get(state.listId);
    if (!d) return 0;
    const can = d.can_change;
    const done = [];
    let count = 0;
    d.sections.forEach(function (s) {
      if (!s.heading) return;                                               // the header: in the overview
      const open = s.items.filter(function (i) { return !i.done; });
      s.items.filter(function (i) { return i.done; }).forEach(function (i) { done.push(i); });
      if (s.colour === "✅" && !open.length) return;                       // the list's own ✅ Done: its items show in the Done group below
      const shown = open.filter(passes);
      if (!shown.length && filtersActive()) return;
      if (!open.length && !s.pre_html && !s.colour) return;
      const items = group(box, d.id + ":" + s.id, s.heading.replace(/^#+\s*/, ""), shown.length, s.colour, false);
      items.dataset.sectionId = String(s.id);
      if (!open.length && s.pre_html) items.append(serverHtml("tl-sec-note wiki-body small", s.pre_html));
      shown.forEach(function (i) { items.append(taskRow(i, { can: can, drag: can })); count++; });
    });
    const doneShown = done.filter(passes);
    if (doneShown.length) {
      const items = group(box, d.id + ":done", "✅ Done", doneShown.length, "✅", true);
      doneShown.forEach(function (i) { items.append(taskRow(i, { can: can, drag: false })); count++; });
    }
    return count;
  }                                                                         // a list's rows by section; done at the bottom

  function renderOpenRows(box) {
    let count = 0;
    COLOURS.forEach(function (colour) {
      const mine = state.openItems.filter(function (i) { return i.colour === colour; });
      if (!mine.length) return;
      const items = group(box, "open:" + colour, SECTION_NAMES[colour] || colour, mine.length, colour, false);
      mine.forEach(function (i) { items.append(taskRow(i, { can: canChange(i.list_id), drag: false, listTitle: i.list_title })); count++; });
    });
    return count;
  }                                                                         // All open: by colour, the list as a column

  function taskRow(item, opts) {
    const row = el("div", "row tl-row tl-r-" + colourClass(item.colour) + (item.done ? " tl-done" : ""));
    row.setAttribute("role", "option");
    row.dataset.ref = item.ref;
    row.dataset.list = String(item.list_id);
    row.tabIndex = -1;
    if (opts.drag) {
      const handle = el("button", "tl-handle", "⠿");
      handle.type = "button";
      handle.tabIndex = -1;
      handle.setAttribute("aria-label", "Move " + item.ref + " (drag, or Alt+↑ / Alt+↓)");
      handle.title = "Drag to move; Alt+↑ / Alt+↓ on a selected task";
      handle.addEventListener("pointerdown", function (e) { startDrag(e, item, handle, row); });
      handle.addEventListener("click", function (e) { e.stopPropagation(); });
      row.append(handle);
    } else {
      row.append(el("span", "tl-handle-gap"));
    }
    row.append(boxControl(item, opts.can, row));
    row.append(el("span", "tl-ref", item.ref));
    const name = el("div", "c-name tl-c-name");
    name.append(el("span", "nm", (item.waiting ? "⏸️ " : "") + (item.title || "")));   // ⏸️ in front when waiting
    const chips = el("span", "tl-chips");
    if (item.criticality) chips.append(critChip(item.criticality));
    if (item.owner) chips.append(chip("👤 " + item.owner, "tl-owner"));
    if (item.claimed_by) chips.append(claimBadge(item));
    if (item.ticket) chips.append(chip("🎫 " + item.ticket, "tl-ticket"));
    if (item.due) chips.append(chip("due " + item.due, "tl-due"));
    name.append(chips);
    row.append(name);
    if (opts.listTitle !== undefined) row.append(el("span", "c-where tl-c-list", opts.listTitle || ""));
    row.append(el("span", "c-size tl-c-steps", item.steps ? "📝 " + item.steps : ""));
    const when = el("span", "c-date tl-c-date", ago(item.updated_at));
    when.title = stamp(item.updated_at);
    row.append(when);
    row.setAttribute("aria-label", item.ref + " " + (item.title || "") + (item.done ? ", done" : ", " + (COLOUR_NAMES[item.colour] || "")));
    row.addEventListener("click", function () { select(item.list_id, item.ref, { open: true }); });
    return row;
  }                                                                         // one task row (Files' .row)

  function shownBox(item) {
    if (item.done) return "✅";
    return COLOURS.indexOf(item.box) >= 0 ? item.box : item.colour;
  }                                                                         // a "[ ]" shows its section's colour

  function boxControl(item, can, anchor) {
    if (!can) {
      const s = el("span", "tl-box", shownBox(item));
      s.setAttribute("aria-label", item.done ? "done" : COLOUR_NAMES[item.colour] || item.colour);
      return s;
    }
    const box = el("button", "tl-box", shownBox(item));
    box.type = "button";
    box.tabIndex = -1;
    box.setAttribute("aria-label", item.done ? "Reopen " + item.ref : "Tick " + item.ref + " (" + (COLOUR_NAMES[item.colour] || item.colour) + ")");
    box.title = item.done ? "Reopen" : "Tick (Space); right-click or long-press for the colour";
    box.addEventListener("click", function (e) {
      e.stopPropagation();
      if (box.dataset.longPressed === "1") { box.dataset.longPressed = ""; return; }
      toggleTick(item.list_id, item.ref);
    });
    box.addEventListener("contextmenu", function (e) { e.preventDefault(); e.stopPropagation(); openMenu(item.list_id, item.ref, anchor); });
    longPress(box, function () { openMenu(item.list_id, item.ref, anchor); });
    return box;
  }                                                                         // the clickable emoji box (tick / reopen)

  function markSelection() {
    document.querySelectorAll("#tl-list .tl-row").forEach(function (r) {
      const on = state.sel && r.dataset.ref === state.sel.ref && Number(r.dataset.list) === state.sel.listId
                 || (r.dataset.hit && Number(r.dataset.hit) === state.hitSel);
      r.classList.toggle("selected", !!on);
      r.setAttribute("aria-selected", String(!!on));
      r.tabIndex = on ? 0 : -1;
    });
  }                                                                         // highlight the selected row

  function scrollToRow(listId, ref) {
    const r = document.querySelector('#tl-list .tl-row[data-list="' + listId + '"][data-ref="' + CSS.escape(ref) + '"]');
    if (r) r.scrollIntoView({ block: "nearest" });
  }                                                                         // bring a row into view

  // ------------------------------------------------------------- hit list
  /* 🎯 Today's hit list (web/hitlists.py, §3.8) in the middle pane: a progress bar on top, rows grouped by their
     heading; done rows struck through and sunk; hot rows (🟥 or critical tasks) glow; carried 3× or more get a
     tag; rows moved to another day are faded with "↪ moved to <day>". */
  function renderHitRows(box) {
    const data = state.hit;
    if (!data) { box.append(el("p", "muted small tl-loading", "Loading today's hit list…")); return 0; }
    const counts = data.counts || { open: 0, done: 0, red: 0 };
    const total = (counts.open || 0) + (counts.done || 0);
    if (total) {
      $("tl-hit-fill").style.width = Math.round(100 * (counts.done || 0) / total) + "%";
      const bar = $("tl-progress").querySelector("[role=progressbar]");
      bar.setAttribute("aria-valuemax", String(total));
      bar.setAttribute("aria-valuenow", String(counts.done || 0));
      $("tl-hit-count").textContent = counts.done + " of " + total + " done" + (counts.red ? " · " + counts.red + " 🟥" : "");
    }
    $("tl-progress").hidden = !data.exists || !total;
    if (data.error) { box.append(el("p", "muted", data.error)); return 0; }
    if (!data.exists) {
      box.append(el("p", "muted tl-hit-none", "No hit list for today yet. Add the first row below."));
      return 0;
    }
    if (data.intro_html) box.append(serverHtml("tl-hit-intro wiki-body small", data.intro_html));
    let count = 0;
    (data.groups || []).forEach(function (g, n) {
      const title = (g.heading || (n ? "More" : (data.title || "Today"))).replace(/^#+\s*/, "");
      const rows = (g.rows || []).slice().sort(function (a, b) { return (a.done ? 1 : 0) - (b.done ? 1 : 0); });
      const items = group(box, "hit:" + (g.id || n), title, rows.filter(function (r) { return !r.done; }).length, null, false);
      if (g.before_html) items.append(serverHtml("tl-sec-note wiki-body small", g.before_html));
      if (g.has_table) rows.forEach(function (r) { items.append(hitRow(r)); count++; });
      if (g.after_html) items.append(serverHtml("tl-sec-note wiki-body small", g.after_html));
    });
    return count;
  }                                                                         // the hit list's rows by group

  function hitRow(r) {
    const first = (r.items || [])[0];
    const row = el("div", "row tl-row tl-hit-row" + (r.done ? " tl-done" : "") + (r.hot ? " tl-hot" : "") + (r.moved_to ? " tl-moved" : ""));
    row.setAttribute("role", "option");
    row.tabIndex = -1;
    row.dataset.hit = String(r.id);
    if (first) { row.dataset.ref = first.ref; row.dataset.list = String(first.list_id); }
    const tick = el("button", "tl-box", r.done ? "✅" : (first ? (first.done ? "✅" : first.colour) : "⬜"));
    tick.type = "button";
    tick.tabIndex = -1;
    tick.disabled = !!r.done || !!r.moved_to;
    tick.setAttribute("aria-label", r.done ? "Done" : "Tick this row" + (r.refs && r.refs.length ? " (ticks " + r.refs.join(", ") + ")" : ""));
    tick.addEventListener("click", function (e) { e.stopPropagation(); tickHitRow(r, tick); });
    row.append(el("span", "tl-handle-gap"), tick, el("span", "tl-ref tl-hit-time", r.time || ""));
    const name = el("div", "c-name tl-c-name");
    name.append(serverHtml("nm tl-hit-what", r.what_html || ""));
    const chips = el("span", "tl-chips");
    (r.items || []).forEach(function (it) {
      chips.append(chip((it.done ? "✅" : it.colour) + " " + it.ref + (it.waiting ? " ⏸️" : ""), "tl-c-" + colourClass(it.done ? "✅" : it.colour)));
      if (it.criticality) chips.append(critChip(it.criticality));
    });
    if (r.carried_count >= 3) chips.append(chip("carried " + r.carried_count + "×", "tl-carried"));
    if (r.moved_to) chips.append(chip("↪ moved to " + r.moved_to, "tl-moved-chip"));
    name.append(chips);
    row.append(name, el("span", "c-size"), el("span", "c-date"));
    row.addEventListener("click", function () {
      if (first) { state.hitSel = r.id; select(first.list_id, first.ref, { open: true }); }
      else { state.sel = null; state.hitSel = r.id; markSelection(); renderDetails(true, r); if (narrow.matches) showDetailsPane(true); }
    });
    row._hit = r;
    return row;
  }                                                                         // one hit-list row

  async function tickHitRow(r, button) {
    if (button) button.disabled = true;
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
      await afterChange((r.items || [])[0] ? r.items[0].list_id : null);
    } catch (e) {
      if (button) button.disabled = false;
      failed(e);                                                            // a claimed task: tick it from its details (override bar)
    }
  }                                                                         // tick its tasks, or the row itself

  // -------------------------------------------------------------- selection
  async function select(listId, ref, opts) {
    state.sel = { listId: listId, ref: ref };
    if (state.view === "list" && state.listId === listId) setHash("#list/" + listId + "/" + encodeURIComponent(ref));
    markSelection();
    renderCrumbs();
    if (!state.data.has(listId)) {
      $("tl-info").replaceChildren(el("p", "muted small", "Loading…"));
      try { await loadList(listId); } catch (e) { $("tl-info").replaceChildren(el("p", "error", e.message)); return; }
    }
    renderDetails(true);
    if (opts && opts.open && narrow.matches) showDetailsPane(true);
  }                                                                         // select(): show a task's details

  function selectNone() {
    state.sel = null;
    state.hitSel = null;
    if (state.view === "list") setHash("#list/" + state.listId);
    markSelection();
    renderCrumbs();
    renderDetails(true);
    if (narrow.matches) showDetailsPane(true);
  }                                                                         // no task: the list's overview

  function showDetailsPane(on) {
    root.classList.toggle("show-details", !!on);
  }                                                                         // phones: the details sheet over the list

  function moveSelection(by) {
    const rows = Array.from(document.querySelectorAll("#tl-list .tl-sec-items:not([hidden]) > .tl-row"));
    if (!rows.length) return;
    let at = rows.findIndex(function (r) { return r.classList.contains("selected"); });
    at = at < 0 ? (by > 0 ? 0 : rows.length - 1) : Math.max(0, Math.min(rows.length - 1, at + by));
    const r = rows[at];
    r.focus();
    r.scrollIntoView({ block: "nearest" });
    r.click();
  }                                                                         // ↑ / ↓ in the list

  function selectedRow() { return document.querySelector("#tl-list .tl-row.selected"); }   // the highlighted row

  // ---------------------------------------------------------------- details
  function isEditing(node) {
    if (!node) return false;
    if (node.querySelector(".tl-bar-inline:not([hidden]), .tl-field-editor:not([hidden])")) return true;
    const active = document.activeElement;
    if (active && node.contains(active) && isTyping(active)) return true;
    return Array.from(node.querySelectorAll("input, textarea")).some(function (f) { return f.value.trim() !== "" && f.dataset.dirty === "1"; });
  }                                                                         // is someone typing in the details?

  function backButton() {
    const b = el("button", "link tl-back", "‹ Tasks");
    b.type = "button";
    b.setAttribute("aria-label", "Back to the tasks");
    b.addEventListener("click", function () {
      showDetailsPane(false);
      const r = selectedRow();
      (r || $("tl-list")).focus();
    });
    return b;
  }                                                                         // the sheet's way back (phones)

  /* The right pane. force: redraw even when the same revision is drawn (after a change, or a new selection). */
  function renderDetails(force, hitRowData) {
    const pane = $("tl-info");
    if (state.mode === "source") return;
    if (!hitRowData && !state.sel && state.hitSel && state.view === "hitlist" && state.hit) {
      (state.hit.groups || []).forEach(function (g) {
        (g.rows || []).forEach(function (r) { if (r.id === state.hitSel) hitRowData = r; });
      });                                                                   // a picked hit-list row with no task
    }
    const item = state.sel ? findItem(state.sel.listId, state.sel.ref) : null;
    const key = item ? item.list_id + ":" + item.ref : (hitRowData ? "hit:" + hitRowData.id : "none:" + state.view + ":" + (state.listId || ""));
    const rev = item ? item.revision + "|" + (item.claimed_by || "") + "|" + item.done + "|" + item.colour : "";
    if (!force && pane.dataset.key === key && pane.dataset.rev === rev) return;
    if (!force && isEditing(pane)) {
      if (pane.dataset.key === key) {
        const d = pane.querySelector(".tl-detail");
        if (d) d.classList.add("tl-changed-elsewhere");
      }
      return;
    }
    pane.dataset.key = key;
    pane.dataset.rev = rev;
    pane.replaceChildren(backButton());
    if (hitRowData) { pane.append(hitDetails(hitRowData)); return; }
    if (state.sel && !item) {
      pane.append(el("p", "muted", state.data.has(state.sel.listId) ? "This task isn't in the list any more." : "Loading…"));
      return;
    }
    if (!item) { pane.append(overview()); return; }
    pane.append(detailNode(item, canChange(item.list_id)));
  }                                                                         // renderDetails(): the task, or an overview

  function hitDetails(r) {
    const box = el("div", "tl-detail");
    const head = el("div", "info-head");
    head.append(el("span", "ico big", r.done ? "✅" : "🎯"), el("h3", null, "Hit list row"));
    box.append(head, serverHtml("tl-body wiki-body", r.what_html));
    if (r.time) box.append(el("p", "small", "🕓 " + r.time));
    if (r.how_html) box.append(el("h4", "small muted", "How"), serverHtml("tl-body wiki-body small", r.how_html));
    if (!r.done && !r.moved_to) {
      const tick = el("button", null, "Tick it");
      tick.type = "button";
      tick.addEventListener("click", function () { tickHitRow(r, tick); });
      box.append(tick);
    }
    return box;
  }                                                                         // a hit-list row with no task

  function overview() {
    const box = el("div", "tl-overview");
    if (state.view === "hitlist") {
      const h = state.hit || {};
      box.append(el("h3", null, h.title || "🎯 Today's hit list"));
      if (h.intro_html) box.append(serverHtml("wiki-body small", h.intro_html));
      box.append(el("p", "muted small", "Your plan for today. Tick a row to tick its tasks; pick a row to see its task here."));
      return box;
    }
    if (state.view === "open") {
      box.append(el("h3", null, "All open"), el("p", "muted small",
        "Every open task in every list you can see, by colour. Use the toolbar to filter; pick a task to see it here."));
      return box;
    }
    const d = state.data.get(state.listId);
    const meta = listMeta(state.listId) || {};
    if (!d) { box.append(el("p", "muted", "Loading…")); return box; }
    const head = el("div", "info-head");
    head.append(el("span", "ico big", "📄"), el("h3", null, d.title));
    box.append(head);
    const dl = el("dl");
    function row(k, v) { if (v === undefined || v === null || v === "") return; dl.append(el("dt", null, k), el("dd", null, String(v))); }
    row("Prefix", d.prefix ? d.prefix + "-" : "none");
    row("Next free", meta.next_free);
    row("Changes", d.can_change ? "you can change this list" : "read only");
    if (meta.atera && meta.atera !== "off") row("Atera", meta.atera === "auto" ? "kept in sync" : "changes are proposed");
    box.append(dl);
    const counts = el("div", "tl-chips");
    COLOURS.forEach(function (c) { const n = (meta.open || {})[c]; if (n) counts.append(chip(c + " " + n, "tl-c-" + colourClass(c), n + " " + COLOUR_NAMES[c])); });
    if (meta.waiting) counts.append(chip("⏸️ " + meta.waiting + " waiting"));
    box.append(counts);
    const health = state.health.get(d.id) || [];
    const hbox = el("section", "tl-overview-health");
    hbox.append(el("h4", null, "Health (" + health.length + ")"));
    if (!health.length) hbox.append(el("p", "muted small", "Nothing needs a look."));
    else {
      const ul = el("ul", "small");
      health.forEach(function (h) {
        const li = el("li", "tl-health-" + h.kind);
        if (h.ref && findItem(d.id, h.ref)) {
          const a = el("a", null, h.text);
          a.href = "#list/" + d.id + "/" + encodeURIComponent(h.ref);
          li.append(a);
        } else li.append(el("span", null, h.text));
        ul.append(li);
      });
      hbox.append(ul);
    }
    box.append(hbox);
    const header = d.sections.find(function (s) { return !s.heading; });
    if (header && header.pre_html) box.append(serverHtml("tl-overview-text wiki-body small", header.pre_html));
    const actions = el("div", "info-actions");
    const src = el("a", "button-like soft", d.can_change ? "Edit as text" : "View as text");
    src.href = "#list/" + d.id + "/source";
    const exp = el("a", "button-like soft", "Export");
    exp.href = "/api/tasklists/" + d.id + "/export";
    exp.setAttribute("download", d.title.replace(/[\\/:*?"<>|]+/g, "_") + ".mtl.md");
    actions.append(src, exp);
    box.append(actions);
    return box;
  }                                                                         // overview(): the list (or view) with nothing picked

  function detailNode(item, can) {
    const art = el("article", "tl-detail tl-i-" + colourClass(item.colour) + (item.done ? " tl-done" : ""));
    art.dataset.ref = item.ref;
    art.dataset.list = String(item.list_id);

    const head = el("div", "info-head tl-detail-head");
    const box = boxControl(item, can, head);
    box.classList.add("tl-box-big");
    box.tabIndex = 0;
    head.append(box);
    const h = el("h3", "tl-detail-title");
    h.append(el("span", "tl-ref", item.ref + " "));
    if (item.waiting) h.append(el("span", "tl-paused", "⏸️ "));
    const title = el("span", "tl-title", item.title || "");
    if (can) {
      title.tabIndex = 0;
      title.setAttribute("role", "button");
      title.setAttribute("aria-label", "Edit the title of " + item.ref);
      title.title = "Click to edit; Enter saves, Escape cancels";
      title.addEventListener("click", function () { editTitle(item); });
      title.addEventListener("keydown", function (e) { if (e.key === "Enter" && !e.ctrlKey) { e.preventDefault(); editTitle(item); } });
    }
    h.append(title);
    head.append(h);
    if (can) {
      const more = el("button", "tool tl-more", "⋯");
      more.type = "button";
      more.setAttribute("aria-label", "Colour menu for " + item.ref);
      more.setAttribute("aria-haspopup", "menu");
      more.addEventListener("click", function () { openMenu(item.list_id, item.ref, head); });
      head.append(more);
    }
    art.append(head);

    const chips = el("div", "tl-chips tl-detail-chips");
    fieldChips(item, can).forEach(function (c) { chips.append(c); });
    if (item.claimed_by) chips.append(claimBadge(item));
    if (item.done && item.done_on) chips.append(chip("✅ " + item.done_on + (item.done_by ? ", " + item.done_by : ""), "tl-done-chip"));
    art.append(chips);

    const bar = el("div", "tl-bar-inline");                                 // conflict / override bar (hidden)
    bar.hidden = true;
    bar.setAttribute("role", "alert");
    const editor = el("div", "tl-field-editor");                            // the chip editor (hidden)
    editor.hidden = true;
    art.append(bar, editor);

    const dl = el("dl", "tl-detail-facts");
    function fact(k, v) { if (!v) return; dl.append(el("dt", null, k), v instanceof Node ? (function () { const dd = el("dd"); dd.append(v); return dd; })() : el("dd", null, v)); }
    const meta = listMeta(item.list_id);
    if (meta && (state.view !== "list" || state.listId !== item.list_id)) {
      const a = el("a", null, meta.title);
      a.href = "#list/" + item.list_id + "/" + encodeURIComponent(item.ref);
      fact("List", a);
    }
    fact("Colour", (COLOUR_NAMES[item.colour] ? item.colour + " " + COLOUR_NAMES[item.colour] : item.colour));
    if (item.parent_ref) {
      const p = findItemAnywhere(item.parent_ref);
      if (p) { const a = el("a", null, (p.done ? "✅ " : p.colour + " ") + p.ref + " " + (p.title || "")); a.href = "#list/" + p.list_id + "/" + encodeURIComponent(p.ref); fact("Parent", a); }
      else fact("Parent", item.parent_ref + " (not in a list you can see)");
    }
    const kids = childrenOf(item.ref);
    if (kids.length) {
      const ul = el("ul", "tl-children");
      kids.forEach(function (k) {
        const li = el("li");
        const a = el("a", null, (k.done ? "✅" : k.colour) + " " + k.ref + " " + (k.title || ""));
        a.href = "#list/" + k.list_id + "/" + encodeURIComponent(k.ref);
        li.append(a);
        ul.append(li);
      });
      fact("Children", ul);
    }
    fact("Added", item.added_on);
    fact("Changed", item.updated_at ? ago(item.updated_at) + " (" + stamp(item.updated_at) + ")" : "");
    art.append(dl);

    const body = el("div", "tl-body wiki-body");
    body.innerHTML = item.html || "";                                       // the server's rendering (raw HTML escaped)
    tidyBody(body, item);
    art.append(body);

    if (can) art.append(stepForm(item));
    art.append(boardBox(item, can));
    art.append(logBox(item));                                               // its work log entries (MN-26)
    art.append(historyBox(item, can));
    const actions = el("div", "info-actions");
    const src = el("a", "button-like soft", "Open in Source");
    src.href = "#list/" + item.list_id + "/source";
    src.title = "The whole list as text";
    actions.append(src);
    art.append(actions);

    art.addEventListener("keydown", function (e) { taskKeys(e, item.list_id, item.ref); });
    return art;
  }                                                                         // detailNode(): one task, as the right pane shows it

  function findItemAnywhere(ref) {
    for (const d of state.data.values()) for (const s of d.sections) for (const i of s.items) if (i.ref === ref) return i;
    return state.openItems.find(function (i) { return i.ref === ref; }) || null;
  }                                                                         // a task in any loaded list

  function childrenOf(ref) {
    const out = new Map();
    for (const d of state.data.values()) for (const s of d.sections) for (const i of s.items) if (i.parent_ref === ref) out.set(i.list_id + ":" + i.ref, i);
    state.openItems.forEach(function (i) { if (i.parent_ref === ref && !out.has(i.list_id + ":" + i.ref)) out.set(i.list_id + ":" + i.ref, i); });
    return Array.from(out.values());
  }                                                                         // tasks whose parent is this one

  /* The server renders the whole task (box, bold ID and title, the [key:: value] line, steps). The head already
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
    while (top.firstChild) parent.insertBefore(top.firstChild, top);       // unwrap the task's own bullet
    top.remove();
    if (parent.tagName === "UL" && parent.parentNode === body) {
      const div = el("div", "tl-text");
      while (parent.firstChild) div.append(parent.firstChild);
      parent.replaceWith(div);
    }
    body.querySelectorAll("li").forEach(function (li) {
      const lead2 = (li.firstChild && li.firstChild.textContent || "").trim();
      if (!/^Steps taken:?$/i.test(lead2.replace(/\*/g, ""))) return;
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
      else if (key === "waiting") label = "⏸️ waiting on " + value;
      else if (key === "due") label = "📅 due " + value;
      else if (key === "ticket") label = "🎫 ticket " + value;
      else if (key === "parent") label = "↑ parent " + value;
      else label = key + ": " + value;
      const cls = "tl-chip tl-f-" + key + (key === "criticality" ? " tl-crit tl-crit-" + value : "");
      if (can) {
        const b = el("button", cls + " tl-chip-button", label);
        b.type = "button";
        b.setAttribute("aria-label", "Edit " + key + " of " + item.ref + " (" + value + ")");
        b.addEventListener("click", function () { editField(item, key, value); });
        out.push(b);
      } else {
        out.push(el("span", cls, label));
      }
    });
    if (can) {
      const add = el("button", "tl-chip tl-chip-button tl-chip-add", "+ field");
      add.type = "button";
      add.setAttribute("aria-label", "Add a field to " + item.ref);
      add.addEventListener("click", function () { editField(item, "", ""); });
      out.push(add);
    }
    return out;
  }                                                                         // fieldChips(): owner, waiting, criticality, due, ticket, parent…

  function stepForm(item) {
    const form = el("form", "tl-step-form");
    form.autocomplete = "off";
    const input = el("input", "tl-step-input");
    input.maxLength = 4000;
    input.placeholder = "+ step (Enter adds it, stamped with the time and you)";
    input.setAttribute("aria-label", "Add a step to " + item.ref);
    input.addEventListener("input", function () { input.dataset.dirty = input.value ? "1" : ""; });
    form.append(input);
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      change(item.list_id, item.ref, "step", { text: text }).then(function (ok) {
        if (ok) {
          const again = document.querySelector("#tl-info .tl-step-input");
          if (again) again.focus();                                         // ready for the next step
        }
      });
    });
    return form;
  }                                                                         // "+ step" in the details

  // ------------------------------------------------------------- changes
  /* One change to one task. Returns true when it saved. A 409 opens the task's bar (the task is selected first). */
  async function change(listId, ref, op, body) {
    setStatus("Saving…");
    try {
      const res = await call("POST", "/api/tasklists/" + listId + "/items/" + encodeURIComponent(ref) + "/" + op, body);
      const before = findItem(listId, ref);
      setStatus("Saved " + timeNow(), "ok");
      if (op === "move" || !before || res.item.colour !== before.colour) await loadList(listId).catch(function () {});
      else putItem(listId, res.item);
      if (state.sel && state.sel.listId === listId && state.sel.ref === ref) renderDetails(true);
      renderLeft();
      afterChange(listId);
      return true;
    } catch (e) {
      if (e.status === 409) {
        if (!state.sel || state.sel.listId !== listId || state.sel.ref !== ref) await select(listId, ref, { open: true });
        if (e.detail && typeof e.detail === "object") staleBar(listId, ref, e.detail, op, body);
        else overrideBar(listId, ref, e.message, op, body);
      } else {
        failed(e);
      }
      setStatus("Not saved: " + e.message, "error");
      return false;
    }
  }                                                                         // change(): POST one operation, redraw

  async function afterChange(listId) {
    const jobs = [loadLists(), loadHit()];
    if (state.view === "open") jobs.push(loadOpen().catch(function () {}));
    if (listId && state.view === "list" && state.listId !== listId) jobs.push(loadList(state.listId).catch(function () {}));
    if (listId && state.view !== "list") jobs.push(loadList(listId).catch(function () {}));
    await Promise.all(jobs);
    renderTree();
    renderToolbar();
    renderLeft();
    renderDetails();
    if (listId) {
      call("GET", "/api/tasklists/" + listId + "/health").then(function (r) { state.health.set(listId, r.health || []); renderTree(); }).catch(function () {});
    }
  }                                                                         // counts, the roll-up and the hit list follow a change

  function toggleTick(listId, ref) {
    const item = findItem(listId, ref) || state.openItems.find(function (i) { return i.ref === ref && i.list_id === listId; });
    if (!item) return;
    change(listId, ref, item.done ? "reopen" : "tick", {});
  }                                                                         // click a box or Space: tick, or reopen a ticked one

  function recolour(listId, ref, colour) {
    closeMenu();
    const item = findItem(listId, ref) || state.openItems.find(function (i) { return i.ref === ref && i.list_id === listId; });
    if (!item || (item.colour === colour && !item.done)) return;
    change(listId, ref, "colour", { colour: colour });
  }                                                                         // recolour(): the task moves sections

  function detailFor(listId, ref) {
    const d = document.querySelector("#tl-info .tl-detail");
    return d && d.dataset.ref === ref && Number(d.dataset.list) === listId ? d : null;
  }                                                                         // the details node, if it shows this task

  function inlineBar(listId, ref) {
    const node = detailFor(listId, ref);
    if (!node) return null;
    const bar = node.querySelector(".tl-bar-inline");
    bar.replaceChildren();
    bar.className = "tl-bar-inline";
    bar.hidden = false;
    return bar;
  }                                                                         // the task's (cleared) bar

  function closeBar(bar) { bar.hidden = true; bar.replaceChildren(); }     // hide a task's bar

  function overrideBar(listId, ref, message, op, body) {
    const bar = inlineBar(listId, ref);
    if (!bar) { failed(new Error(message)); return; }
    bar.classList.add("tl-override");
    bar.append(el("span", "tl-bar-text", message));
    const form = el("form", "tl-bar-form");
    const reason = el("input");
    reason.maxLength = 300;
    reason.placeholder = "Why change it anyway?";
    reason.setAttribute("aria-label", "Reason for changing a claimed task");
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
      change(listId, ref, op, Object.assign({}, body, { override: why }));
    });
    bar.append(form);
    reason.focus();
  }                                                                         // a claimed task: "change it anyway, because…"

  function staleBar(listId, ref, detail, op, body) {
    const bar = inlineBar(listId, ref);
    if (!bar) { failed(new Error(detail.message)); return; }
    bar.classList.add("tl-stale");
    bar.append(el("span", "tl-bar-text", "Changed by someone else: " + (detail.message || "")));
    const mine = el("button", "small", "Keep mine");
    mine.type = "button";
    mine.addEventListener("click", function () {
      closeBar(bar);
      const newer = detail.item && detail.item.revision;
      change(listId, ref, op, Object.assign({}, body, newer !== undefined ? { revision: newer } : {}));
    });
    const theirs = el("button", "small", "Take theirs");
    theirs.type = "button";
    theirs.addEventListener("click", async function () {
      closeBar(bar);
      await loadList(listId).catch(function () {});
      renderLeft();
      renderDetails(true);
    });
    bar.append(mine, theirs);
    mine.focus();
  }                                                                         // a stale edit: keep mine / take theirs

  // --------------------------------------------------------------- title
  function editTitle(item) {
    const node = detailFor(item.list_id, item.ref);
    if (!node) return;
    const span = node.querySelector(".tl-title");
    const input = el("input", "tl-title-input");
    input.value = item.title || "";
    input.maxLength = 300;
    input.setAttribute("aria-label", "Title of " + item.ref + " (Enter saves, Escape cancels)");
    input.dataset.dirty = "1";
    let done = false;
    function finish(save) {
      if (done) return;
      done = true;
      const text = input.value.trim();
      input.replaceWith(span);
      if (save && text && text !== item.title) change(item.list_id, item.ref, "title", { title: text, revision: item.revision });
      else span.focus();
    }
    input.addEventListener("keydown", function (e) {
      if (e.key === "Enter") { e.preventDefault(); finish(true); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finish(false); }
    });
    input.addEventListener("blur", function () { finish(true); });          // leaving the line saves it
    span.replaceWith(input);
    input.focus();
    input.select();
  }                                                                         // editTitle(): click to type, Enter saves, Escape cancels

  // --------------------------------------------------------------- fields
  function editField(item, key, value) {
    const node = detailFor(item.list_id, item.ref);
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
    form.addEventListener("keydown", function (e) { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); } });
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      const k = keyInput.value.trim().toLowerCase();
      if (!/^[a-z][a-z0-9_]*$/.test(k)) { keyInput.focus(); setStatus("A field name is lower-case letters, digits and _", "error"); return; }
      const v = valueInput.value.trim();
      close();
      change(item.list_id, item.ref, "field", { key: k, value: v || null });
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
  function openMenu(listId, ref, anchor) {
    closeMenu();
    const menu = el("div", "menu tl-menu");
    menu.setAttribute("role", "menu");
    menu.setAttribute("aria-label", "Colour of " + ref);
    COLOURS.forEach(function (c, i) {
      const b = el("button", null, c + " " + capital(COLOUR_NAMES[c] || ""));
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.title = "Alt+" + (i + 1);
      b.addEventListener("click", function (e) { e.stopPropagation(); recolour(listId, ref, c); });
      menu.append(b);
    });
    menu.addEventListener("keydown", function (e) {
      const items = Array.from(menu.querySelectorAll("button"));
      const at = items.indexOf(document.activeElement);
      e.stopPropagation();
      if (e.key === "Escape") { e.preventDefault(); closeMenu(); anchor.focus && anchor.focus(); }
      else if (e.key === "ArrowDown") { e.preventDefault(); items[(at + 1) % items.length].focus(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); items[(at - 1 + items.length) % items.length].focus(); }
    });
    anchor.classList.add("tl-menu-anchor");
    anchor.append(menu);
    state.menu = menu;
    menu.querySelector("button").focus();
  }                                                                         // openMenu(): 🟥 🟧 🟨 ⬜ 🔚 by the task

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
  function taskKeys(e, listId, ref) {
    if (isTyping(e.target)) return false;
    if (!canChange(listId)) return false;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      toggleTick(listId, ref);
    } else if (e.altKey && /^[1-5]$/.test(e.key)) {
      e.preventDefault();
      recolour(listId, ref, COLOURS[Number(e.key) - 1]);
    } else if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) {
      e.preventDefault();
      nudge(listId, ref, e.key === "ArrowUp" ? -1 : 1);
    } else return false;
    e.stopPropagation();
    return true;
  }                                                                         // Ctrl+Enter ticks; Alt+1…5 recolours; Alt+↑/↓ moves

  function listKeys(e) {
    if (isTyping(e.target) || state.menu) return;
    const row = selectedRow();
    if (row && row.dataset.ref && row.dataset.list && !row.dataset.hit) {
      if (taskKeys(e, Number(row.dataset.list), row.dataset.ref)) return;
    }
    if (e.key === "ArrowDown") { e.preventDefault(); moveSelection(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); moveSelection(-1); }
    else if ((e.key === "Enter" || e.key === "ArrowRight") && row) {
      e.preventDefault();
      if (narrow.matches) showDetailsPane(true);
      const target = $("tl-info").querySelector(".tl-title[role=button], .tl-box-big") || $("tl-info");
      target.focus();
    } else if (e.key === " " && row) {
      e.preventDefault();
      if (row.dataset.hit && row._hit) tickHitRow(row._hit, row.querySelector(".tl-box"));
      else if (canChange(Number(row.dataset.list))) toggleTick(Number(row.dataset.list), row.dataset.ref);
    }
  }                                                                         // ↑/↓ select, Enter/→ details, Space ticks

  // -------------------------------------------------------------- work log
  function logBox(item) {
    const d = el("details", "tl-history tl-log");
    d.append(el("summary", "small", "Log"));
    const body = el("div", "tl-history-body");
    d.append(body);
    d.addEventListener("toggle", function () {
      if (d.open) { state.detailOpen.add("log"); loadLog(item, body); } else state.detailOpen.delete("log");
    });
    if (state.detailOpen.has("log")) d.open = true;
    return d;
  }                                                                         // the task's Log disclosure: its work log entries

  async function loadLog(item, body) {
    body.replaceChildren(el("p", "muted small", "Loading…"));
    let entries;
    try {
      entries = (await call("GET", "/api/logs/ref/" + encodeURIComponent(item.ref))).entries;
    } catch (e) {
      body.replaceChildren(el("p", "muted small", e.message));
      return;
    }
    body.replaceChildren();
    if (!entries.length) {
      body.append(el("p", "muted small", "Nothing logged on " + item.ref + " yet."));
      return;
    }
    const ul = el("ul", "small");
    entries.forEach(function (e) {
      const li = el("li");
      const a = el("a", "", e.title);
      a.href = "/logs#day/" + encodeURIComponent(e.day || "") + "/entry/" + e.id;
      if (e.struck) a.style.textDecoration = "line-through";
      const when = [(e.day || "") + (e.at ? " " + e.at.slice(11, 16) + "Z" : ""), e.who].filter(Boolean).join(" · ");
      li.append(el("span", "muted", when + " · "), a);                     // "2026-12-01 21:54Z · Lumi · <title>"
      if (e.status) li.append(el("span", "muted", " (" + e.status.replace("_", " ") + ")"));
      if (e.tested) li.append(el("span", "muted", " · tested: " + e.tested));
      ul.append(li);
    });
    body.append(ul);
  }                                                                         // newest first, each a link to its day on the Logs page

  // -------------------------------------------------------------- history
  function historyBox(item, can) {
    const d = el("details", "tl-history");
    d.append(el("summary", "small", "History"));
    const body = el("div", "tl-history-body");
    d.append(body);
    d.addEventListener("toggle", function () {
      if (d.open) { state.detailOpen.add("history"); loadHistory(item, body, can); } else state.detailOpen.delete("history");
    });
    if (state.detailOpen.has("history")) d.open = true;
    return d;
  }                                                                         // the task's History disclosure

  async function loadHistory(item, body, can) {
    body.replaceChildren(el("p", "muted small", "Loading…"));
    let events;
    try {
      events = (await call("GET", "/api/tasklists/" + item.list_id + "/events?ref=" + encodeURIComponent(item.ref))).events;
    } catch (e) { body.replaceChildren(el("p", "error small", e.message)); return; }
    body.replaceChildren();
    if (!events.length) { body.append(el("p", "muted small", "No changes yet.")); return; }
    const ul = el("ul", "tl-events");
    events.forEach(function (ev) {
      const li = el("li", "tl-event" + (ev.undone_by ? " tl-undone" : ""));
      li.append(el("span", "tl-event-at muted small", stamp(ev.at)),
                el("span", "tl-event-who small", ev.who + (ev.via ? " (" + ev.via + ")" : "")),
                el("span", "tl-event-summary", ev.summary || ev.op));
      if (ev.undone_by) li.append(chip("undone", "tl-undone-chip"));
      else if (can && ev.op !== "undo" && ev.op !== "import" && ev.op !== "rename") {
        const undo = el("button", "link small", "Undo");
        undo.type = "button";
        undo.setAttribute("aria-label", "Undo: " + (ev.summary || ev.op));
        undo.addEventListener("click", async function () {
          undo.disabled = true;
          setStatus("Undoing…");
          try {
            const res = await call("POST", "/api/tasklists/" + item.list_id + "/events/" + ev.id + "/undo");
            setStatus("Undone " + timeNow(), "ok");
            const before = findItem(item.list_id, item.ref);
            if (res.item && before && res.item.colour === before.colour) putItem(item.list_id, res.item);
            else await loadList(item.list_id).catch(function () {});
            renderLeft();
            renderDetails(true);
            afterChange(item.list_id);
          } catch (e) { undo.disabled = false; setStatus("Not undone: " + e.message, "error"); failed(e); }
        });
        li.append(undo);
      }
      ul.append(li);
    });
    body.append(ul);
  }                                                                         // loadHistory(): newest first, each with Undo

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
    d.addEventListener("toggle", function () {
      if (d.open) { state.detailOpen.add("board"); drawBoard(item, can, body); } else state.detailOpen.delete("board");
    });
    if (state.detailOpen.has("board")) d.open = true;
    return d;
  }                                                                         // the task's scratchpad Board disclosure

  async function drawBoard(item, can, body) {
    body.replaceChildren();
    if (!item.board) {
      body.append(el("p", "muted small", "No scratchpad board is linked to this task."));
      if (!can) return;
      const start = el("button", "small", "Start a board");
      start.type = "button";
      const key = boardKeyFor(item);
      start.title = key;
      start.addEventListener("click", function () { change(item.list_id, item.ref, "field", { key: "board", value: key }); });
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
        if (v) { input.dataset.dirty = ""; change(item.list_id, item.ref, "field", { key: "board", value: v }); }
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
      meta.append(el("span", null, stamp(n.at)));
      note.append(meta, serverHtml("tl-note-text wiki-body", n.html));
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

  // ------------------------------------------------------------- moving
  /* Drag a task by its ⠿ handle (pointer events: mouse, pen and touch alike) within its section or into another;
     dropping sends POST …/move {section_id, position}. Into another colour's section the task takes that colour.
     The document hears the drag: moving the row in the page drops pointer capture. */
  function startDrag(e, item, handle, row) {
    if (e.button !== undefined && e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    const from = { parent: row.parentNode, next: row.nextSibling };
    row.classList.add("tl-dragging");
    document.body.classList.add("tl-drag-on");
    state.dragging = true;
    function move(ev) {
      if (ev.pointerId !== e.pointerId) return;
      const under = document.elementFromPoint(ev.clientX, ev.clientY);
      if (!under) return;
      const other = under.closest(".tl-row");
      const box = under.closest(".tl-sec-items");
      const head = under.closest(".tl-sec-head");
      if (other && other !== row && other.parentNode.dataset.sectionId) {
        const r = other.getBoundingClientRect();
        other.parentNode.insertBefore(row, ev.clientY < r.top + r.height / 2 ? other : other.nextSibling);
      } else if (box && box.dataset.sectionId && !other && box !== row.parentNode) {
        box.append(row);                                                    // an empty section, or its end
      } else if (head && head.nextSibling && head.nextSibling.dataset && head.nextSibling.dataset.sectionId) {
        const items = head.nextSibling;
        if (!items.hidden) items.insertBefore(row, items.firstChild);       // the top of a section
      }
      const list = $("tl-list");
      const lr = list.getBoundingClientRect();
      if (ev.clientY < lr.top + 30) list.scrollTop -= 12;                    // scroll near the edges
      else if (ev.clientY > lr.bottom - 30) list.scrollTop += 12;
    }
    function end(ev) {
      if (ev && ev.pointerId !== undefined && ev.pointerId !== e.pointerId) return;
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", end);
      document.removeEventListener("pointercancel", end);
      document.removeEventListener("keydown", esc, true);
      row.classList.remove("tl-dragging");
      document.body.classList.remove("tl-drag-on");
      state.dragging = false;
      const box = row.parentNode;
      const cancelled = ev === "cancel" || (ev && ev.type === "pointercancel");
      if (cancelled || !box || !box.dataset.sectionId) { from.parent.insertBefore(row, from.next); return; }
      if (box === from.parent && row.nextSibling === from.next) return;      // dropped where it was
      const sectionId = Number(box.dataset.sectionId);
      change(item.list_id, item.ref, "move", { section_id: sectionId, position: dropPosition(item, sectionId, row) });
    }
    function esc(ev) { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); end("cancel"); } }
    document.addEventListener("pointermove", move);
    document.addEventListener("pointerup", end);
    document.addEventListener("pointercancel", end);
    document.addEventListener("keydown", esc, true);
  }                                                                         // startDrag(): drag and drop a task

  function dropPosition(item, sectionId, row) {
    const d = state.data.get(item.list_id);
    const s = d && d.sections.find(function (x) { return x.id === sectionId; });
    if (!s) return 0;
    const others = s.items.filter(function (i) { return i.ref !== item.ref; });
    let prev = row.previousElementSibling;
    while (prev && !prev.classList.contains("tl-row")) prev = prev.previousElementSibling;
    if (prev) return others.findIndex(function (i) { return i.ref === prev.dataset.ref; }) + 1;
    let next = row.nextElementSibling;
    while (next && !next.classList.contains("tl-row")) next = next.nextElementSibling;
    if (next) return Math.max(0, others.findIndex(function (i) { return i.ref === next.dataset.ref; }));
    return 0;
  }                                                                         // where a dropped row goes among all the section's tasks

  function nudge(listId, ref, by) {
    if (state.view !== "list") return;
    const s = sectionOf(listId, ref);
    if (!s) return;
    const open = s.items.filter(function (i) { return !i.done; });          // done tasks sit in Done, out of sight
    const at = open.findIndex(function (i) { return i.ref === ref; });
    const neighbour = open[at + by];
    if (at < 0 || !neighbour) return;
    const others = s.items.filter(function (i) { return i.ref !== ref; });
    const n = others.findIndex(function (i) { return i.ref === neighbour.ref; });
    change(listId, ref, "move", { section_id: s.id, position: by > 0 ? n + 1 : n }).then(function () {
      const r = document.querySelector('#tl-list .tl-row[data-ref="' + CSS.escape(ref) + '"]');
      if (r) r.focus();
    });
  }                                                                         // Alt+↑ / Alt+↓: one place up or down

  // ------------------------------------------------------------ new task
  function newTaskOpen(show) {
    const form = $("tl-new-task-form");
    form.hidden = !show;
    if (!show) return;
    const sel = state.sel && findItem(state.sel.listId, state.sel.ref);
    $("tl-nt-colour").value = sel && !sel.done ? sel.colour : "🟧";
    $("tl-nt-title").focus();
  }                                                                         // show / hide the New task form

  async function createTask(e) {
    e.preventDefault();
    const title = $("tl-nt-title").value.trim();
    if (!title || state.view !== "list") return;
    setStatus("Saving…");
    try {
      const res = await call("POST", "/api/tasklists/" + state.listId + "/items", { colour: $("tl-nt-colour").value, title: title });
      $("tl-nt-title").value = "";
      newTaskOpen(false);
      setStatus("Saved " + timeNow() + " · " + res.item.ref + " added", "ok");
      await loadList(state.listId);
      state.sel = { listId: state.listId, ref: res.item.ref };
      setHash("#list/" + state.listId + "/" + encodeURIComponent(res.item.ref));
      renderLeft();
      renderCrumbs();
      renderDetails(true);
      scrollToRow(state.listId, res.item.ref);
      afterChange(state.listId);
    } catch (err) { setStatus("Couldn't save: " + err.message, "error"); failed(err); }
  }                                                                         // createTask(): POST …/items, then select it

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
      await loadLists();
      location.hash = "list/" + res.id;
    } catch (ex) { refuse(ex.message); }
  }                                                                         // createList(): POST /api/tasklists, then open it

  // --------------------------------------------------------------- source
  /* Source: a whole list's .mtl.md in CodeMirror (a plain textarea when it doesn't load), in place of the tasks and
     the details. Save sends the text it was loaded from as `base`, so the server merges item by item and keeps what
     others changed meanwhile. */
  let cm = null;                                                            // the editor, once made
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
    setStatus(state.sourceDirty ? "Unsaved changes" : "No changes");
  }                                                                         // typing in Source marks it unsaved

  function setSourceText(text) {
    settingSource = true;
    sourceEditor().setValue(text);
    settingSource = false;
    state.sourceBase = text;
    state.sourceDirty = false;
  }                                                                         // load text as the new base

  function showSource(on) {
    state.mode = on ? "source" : "tasks";
    root.classList.toggle("source-on", on);
    $("tl-source").hidden = !on;
    $("tl-main").hidden = on;
    $("tl-info").hidden = on;
  }                                                                         // Source in place of tasks + details

  async function openSource(listId) {
    state.sourceListId = listId;
    state.view = "list";
    state.listId = listId;
    showSource(true);
    renderTree();
    if (!state.data.has(listId)) await loadList(listId).catch(function () {});
    const d = state.data.get(listId) || listMeta(listId) || { title: "" };
    $("tl-source-title").textContent = d.title;
    const ed = sourceEditor();
    const can = canChange(listId);
    ed.readOnly(!can);
    $("tl-source-save").hidden = !can;
    $("tl-source-result").hidden = true;
    try {
      const resp = await fetch("/api/tasklists/" + listId + "/export");
      if (!resp.ok) throw new Error("Couldn't load the text (" + resp.status + ")");
      setSourceText(await resp.text());
      setStatus(can ? "Up to date" : "Read only");
    } catch (e) { failed(e); }
    ed.refresh();
  }                                                                         // openSource(): the list's .mtl.md as the editor's base

  async function saveSource() {
    if (state.mode !== "source" || !canChange(state.sourceListId)) return false;
    const listId = state.sourceListId;
    const mine = cm.getValue();
    setStatus("Saving…");
    let res;
    try {
      res = await call("PUT", "/api/tasklists/" + listId + "/source", { base: state.sourceBase, text: mine });
    } catch (e) {
      setStatus("Not saved: " + e.message, "error");
      showSourceResult(null, e.message, mine);                              // e.g. "These IDs are used twice…": text kept
      return false;
    }
    setSourceText(res.text);                                                // the list as it is now
    setStatus("Saved " + timeNow(), "ok");
    showSourceResult(res, null, mine);
    state.data.delete(listId);                                              // the tasks are read again on the way back
    loadLists();
    loadHit();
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
    $("tl-leave").hidden = false;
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
    setSourceText(state.sourceBase || "");                                  // discard
    then();
  }                                                                         // what the leave bar's buttons do

  // ------------------------------------------------------------- list menu
  function closeListMenu() {
    $("tl-list-menu").hidden = true;
    $("tl-list-menu-btn").setAttribute("aria-expanded", "false");
  }                                                                         // hide the List ▾ menu

  function listMenuAct(act) {
    closeListMenu();
    if (!state.listId) return;
    if (act === "overview") selectNone();
    else if (act === "rename") renameOpen(true);
    else if (act === "source") location.hash = "list/" + state.listId + "/source";
    else if (act.indexOf("atera-") === 0) setAtera(act.slice(6));
    else if (act === "export") {
      const d = state.data.get(state.listId) || listMeta(state.listId) || { title: "list" };
      const a = el("a");
      a.href = "/api/tasklists/" + state.listId + "/export";
      a.setAttribute("download", d.title.replace(/[\\/:*?"<>|]+/g, "_") + ".mtl.md");
      document.body.append(a);
      a.click();
      a.remove();
    }
  }                                                                         // Overview / Rename / Source / Export

  async function setAtera(mode) {
    try {
      const res = await call("POST", "/api/tasklists/" + state.listId + "/atera", { mode: mode });
      toast(res.atera === "off" ? "Atera sync is off for this list."
        : res.atera === "auto" ? "Atera sync is on: new tasks get tickets, and changes follow them."
        : "Atera sync proposes changes for a person to OK.");
      await loadLists();
      renderAll();
    } catch (ex) { toast(ex.message, true); }
  }                                                                         // setAtera(): POST /api/tasklists/{id}/atera (admins)

  function markAteraMenu() {
    const meta = listMeta(state.listId) || {};
    document.querySelectorAll('#tl-list-menu [data-act^="atera-"]').forEach(function (b) {
      b.setAttribute("aria-checked", String(b.dataset.act === "atera-" + (meta.atera || "off")));
    });
  }                                                                         // tick the current Atera mode in List ▾

  function renameOpen(show) {
    const form = $("tl-rename-list");
    $("tl-rn-error").hidden = true;
    if (show && !canChange(state.listId)) { toast("You can see this list but not change it.", true); show = false; }
    form.hidden = !show;
    if (!show) return;
    const d = state.data.get(state.listId) || listMeta(state.listId) || { title: "" };
    const meta = listMeta(state.listId) || {};
    $("tl-rn-title").value = d.title || "";
    $("tl-rn-file").checked = false;
    $("tl-rn-file-wrap").hidden = !meta.file_id;                            // no live file: nothing to rename there
    renameFileHint();
    $("tl-rn-title").focus();
    $("tl-rn-title").select();
  }                                                                         // show / hide the Rename form

  function renameFileHint() {
    const t = $("tl-rn-title").value.trim().replace(/\s+/g, " ");
    $("tl-rn-file-name").textContent = t ? "(" + t + ".mtl.md)" : "";
  }                                                                         // what the file would be called

  async function renameList(e) {
    e.preventDefault();
    const err = $("tl-rn-error");
    err.hidden = true;
    const id = state.listId;
    const title = $("tl-rn-title").value.trim();
    function refuse(msg) { err.textContent = msg; err.hidden = false; }
    if (!title) return refuse("Give the list a title.");
    if (/[\\/]/.test(title)) return refuse("A list's title can't have / or \\ in it.");   // it may become a file name
    try {
      const res = await call("PATCH", "/api/tasklists/" + id, { title: title, rename_file: $("tl-rn-file").checked });
      renameOpen(false);
      toast("Renamed: " + res.title + (res.file_name ? " (file: " + res.file_name + ")" : ""));
      await Promise.all([loadLists(), loadList(id)]);
      renderAll();
      if (!state.sel) renderDetails(true);                                  // the overview shows the title and heading too
    } catch (ex) { refuse(ex.message); }
  }                                                                         // renameList(): PATCH /api/tasklists/{id}, then redraw

  // -------------------------------------------------------------- polling
  async function poll() {
    if (document.hidden || state.mode !== "tasks" || state.dragging || state.menu) return;
    const jobs = [loadLists(), loadHit()];
    if (state.view === "list" && state.listId) jobs.push(loadList(state.listId).catch(function () {}));
    if (state.view === "open") jobs.push(loadOpen().catch(function () {}));
    if (state.sel && state.sel.listId !== state.listId) jobs.push(loadList(state.sel.listId).catch(function () {}));
    await Promise.all(jobs);
    if (state.mode !== "tasks" || state.dragging) return;
    renderTree();
    renderToolbar();
    if (!document.querySelector("#tl-new-task-form:not([hidden]) input:focus")) renderLeft();
    renderDetails();
  }                                                                         // re-read the view every 20 s

  function scheduleFilters() {
    clearTimeout(state.filterTimer);
    state.filterTimer = setTimeout(async function () {
      if (state.view === "open") { try { await loadOpen(); } catch (e) { failed(e); } }
      renderLeft();
    }, 250);
  }                                                                         // filters apply after a short pause

  // ----------------------------------------------------------------- wiring
  const sideDrawer = drawer($("tl-side"), { onClose: function () { $("tl-btn-tree").setAttribute("aria-expanded", "false"); } });
  $("tl-btn-tree").addEventListener("click", function () {
    sideDrawer.toggle();
    $("tl-btn-tree").setAttribute("aria-expanded", String(sideDrawer.isOpen()));
  });
  $("tl-list").addEventListener("keydown", listKeys);
  $("tl-info").addEventListener("keydown", function (e) {
    if (e.key === "Escape" && !isTyping(e.target) && !state.menu) {
      if (narrow.matches) showDetailsPane(false);
      const r = selectedRow();
      (r || $("tl-list")).focus();
    }
  });
  $("tl-new-task").addEventListener("click", function () { newTaskOpen($("tl-new-task-form").hidden); });
  $("tl-nt-cancel").addEventListener("click", function () { newTaskOpen(false); });
  $("tl-new-task-form").addEventListener("submit", createTask);
  $("tl-new-task-form").addEventListener("keydown", function (e) { if (e.key === "Escape") newTaskOpen(false); });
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
      if (on) state.filters.colours.add(b.dataset.colour); else state.filters.colours.delete(b.dataset.colour);
      scheduleFilters();
    });
  });
  $("tl-f-criticality").addEventListener("change", function () { state.filters.crit = this.value; scheduleFilters(); });
  $("tl-f-owner").addEventListener("input", function () { state.filters.owner = this.value.trim(); scheduleFilters(); });
  $("tl-search").addEventListener("input", function () { state.filters.text = this.value.trim(); scheduleFilters(); });
  $("tl-f-waiting").addEventListener("click", function () {
    state.filters.waiting = !state.filters.waiting;
    this.setAttribute("aria-pressed", String(state.filters.waiting));
    scheduleFilters();
  });
  $("tl-list-menu-btn").addEventListener("click", function (e) {
    e.stopPropagation();
    const open = $("tl-list-menu").hidden;
    $("tl-list-menu").hidden = !open;
    this.setAttribute("aria-expanded", String(open));
    if (open) { markAteraMenu(); $("tl-list-menu").querySelector("button").focus(); }   // current Atera mode ticked
  });
  $("tl-list-menu").addEventListener("click", function (e) {
    const b = e.target.closest("button[data-act]");
    if (b) listMenuAct(b.dataset.act);
  });
  $("tl-list-menu").addEventListener("keydown", function (e) { if (e.key === "Escape") { closeListMenu(); $("tl-list-menu-btn").focus(); } });
  $("tl-rename-list").addEventListener("submit", renameList);
  $("tl-rn-cancel").addEventListener("click", function () { renameOpen(false); });
  $("tl-rn-title").addEventListener("input", renameFileHint);
  $("tl-rename-list").addEventListener("keydown", function (e) { if (e.key === "Escape") renameOpen(false); });
  $("tl-source-back").addEventListener("click", function () { location.hash = "list/" + state.sourceListId; });
  $("tl-source-save").addEventListener("click", saveSource);
  $("tl-leave-save").addEventListener("click", function () { leaveDecided("save"); });
  $("tl-leave-discard").addEventListener("click", function () { leaveDecided("discard"); });
  $("tl-leave-stay").addEventListener("click", function () { leaveDecided("stay"); });
  $("tl-hit-add").addEventListener("submit", async function (e) {
    e.preventDefault();
    const what = $("tl-hit-what").value.trim();
    if (!what) return;
    try {
      await call("POST", "/api/hitlist/rows", { what: what, time: $("tl-hit-time").value.trim() });
      $("tl-hit-what").value = "";
      $("tl-hit-time").value = "";
      await loadHit();
      renderTree();
      renderToolbar();
      renderLeft();
    } catch (err) { failed(err); }
  });                                                                       // add a row to today's hit list
  document.addEventListener("click", function (e) {
    if (state.menu && !state.menu.contains(e.target)) closeMenu();
    if (!$("tl-list-menu").hidden && !e.target.closest("#tl-list-menu-wrap")) closeListMenu();
  });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape" && state.menu) closeMenu(); });
  document.addEventListener("visibilitychange", function () { if (!document.hidden) poll(); });
  narrow.addEventListener("change", function () { if (!narrow.matches) showDetailsPane(false); });
  window.addEventListener("hashchange", route);
  fieldKeyList();

  /* A hook for other scripts: open a list at a task, or re-read everything. */
  window.Erynne.tasklists = {
    open: function (listId, ref) { location.hash = "list/" + listId + (ref ? "/" + encodeURIComponent(ref) : ""); },
    refresh: poll,
  };

  state.pollTimer = setInterval(poll, POLL_MS);
  loadLists().then(loadAllHealth);
  loadHit().then(function () { renderTree(); });
  route();
})();
