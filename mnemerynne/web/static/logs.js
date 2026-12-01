/* The Logs page (logs.html, web/worklogs.py; docs/plans/worklogs.md §3.2–3.4, MN-26).
   Laid out like Tasklists (and Files) with its classes: the places on the left (today, recent days, app work logs,
   change logs, saved views, Health), the entries in the middle (a day's grouped by topic, a log's by day), and the
   selected entry's details on the right. The address says where you are: #today, #day/<date>, #book/<id>,
   #view/<name>, #health or #settings, with /entry/<id> on the end for a selected entry. "Everyone's" / "My work
   logs" (Q6) and the Tested / Who / search filters apply to every view. Every change is one request about one
   entry; the answer's entry replaces what's drawn. The view is re-read every 30 s unless you're typing. User text
   only goes in through textContent; the only HTML inserted is the server's rendering (`html`), which escapes raw
   HTML. No native dialogs (the desktop app's embedded browser blocks them). */
(function () {
  "use strict";

  const { el, toast, drawer } = window.Erynne;                               // shared helpers (picker.js)
  const $ = function (id) { return document.getElementById(id); };          // a node by id
  const root = $("lg");
  if (!root) return;                                                        // not the Logs page

  const ADMIN = root.dataset.admin === "yes";
  const STATUS = { planned: "🕓 planned", done: "✅ done", undone: "↩️ undone", not_done: "⏹️ not done",
                   temporary: "⏳ temporary" };
  const TESTED = { yes: "✔ tested", partly: "◐ partly tested", no: "✗ not tested", "n/a": "— no test needed" };
  const VIEWS = { "not-tested": "🧪 Doesn't say if tested", untested: "✗ Not tested", planned: "🕓 Planned changes",
                  "this-week": "📆 This week" };
  const POLL_MS = 30000;
  const narrow = window.matchMedia("(max-width: 760px)");

  const state = {
    places: null,          // GET /api/logs
    view: "today",         // today | day | book | view | health | settings
    arg: null,             // the day, book id or view name
    data: null,            // what the middle shows: {entries, ...}
    sel: null,             // the selected entry id
    entry: null,           // GET /api/logs/entry/{id}
    mine: false,           // "My work logs" (Q6)
    filters: { tested: "", who: "", text: "" },
    formKind: null,        // "entry" | "change" while the add form is open
    pollTimer: null,
    filterTimer: null,
  };

  // ------------------------------------------------------------------ helpers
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

  function setStatus(text, kind) {
    const s = $("lg-status");
    s.textContent = text;
    s.className = "small tl-status " + (kind || "muted");
  }                                                                         // the status line ("Saved 16:31")

  function chip(text, cls, title) {
    const c = el("span", "tl-chip" + (cls ? " " + cls : ""), text);
    if (title) c.title = title;
    return c;
  }                                                                         // a small rounded label

  function hhmm(at) { return at ? at.slice(11, 16) + "Z" : ""; }          // "2026-12-01T20:05:00Z" -> "20:05Z"

  function local(at) {
    const t = Date.parse(at || "");
    return isNaN(t) ? "" : new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }                                                                         // the reader's own clock, for the title

  function isTyping(target) {
    return !!target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.tagName === "SELECT"
                        || target.isContentEditable);
  }                                                                         // is the key going into a field?

  function colourClass(colour) {
    return { "🟥": "red", "🟧": "orange", "🟨": "yellow", "⬜": "white", "🔚": "last" }[colour] || "none";
  }                                                                         // a CSS-friendly name for a box

  function refChip(r) {
    const mark = r.done ? "✅" : (r.colour || "");
    const c = chip((mark ? mark + " " : "") + r.ref, "lg-ref lg-ref-" + (r.done ? "done" : colourClass(r.colour)),
                   r.known ? r.ref + ": " + (r.title || "") + (r.done ? " (done)" : "") : r.ref + " (not in a list you can see)");
    return c;
  }                                                                         // a task chip with its live colour and ✅ (P5)

  function testedChip(e) {
    if (!e.tested) return chip("? tested", "lg-tested lg-tested-unset", "Doesn't say whether it was tested");
    return chip(TESTED[e.tested] || e.tested, "lg-tested lg-tested-" + e.tested.replace("/", ""), e.tested_note || "");
  }                                                                         // ✔ / ◐ / ✗ / — / ?

  function serverHtml(cls, html) {
    const d = el("div", cls);
    d.innerHTML = html || "";                                               // the server's rendering (raw HTML escaped)
    return d;
  }                                                                         // a block of server-rendered Markdown

  function query(params) {
    const q = new URLSearchParams();
    Object.keys(params).forEach(function (k) {
      const v = params[k];
      if (v !== null && v !== undefined && v !== "" && v !== false) q.set(k, v === true ? "true" : v);
    });
    const s = q.toString();
    return s ? "?" + s : "";
  }                                                                         // ?a=1&b=2 without the empty ones

  function common() {
    return { mine: state.mine, who: state.filters.who, tested: state.filters.tested, text: state.filters.text };
  }                                                                         // the filters every view takes

  // ------------------------------------------------------------------ routing
  function parseHash() {
    const h = decodeURIComponent((location.hash || "#today").slice(1));
    const parts = h.split("/");
    let sel = null;
    const at = parts.indexOf("entry");
    if (at >= 0) { sel = parseInt(parts[at + 1], 10) || null; parts.splice(at); }
    const view = parts[0] || "today";
    return { view: view, arg: parts[1] || null, sel: sel };
  }                                                                         // "#day/2026-12-01/entry/7" -> {day, 2026-12-01, 7}

  function hashFor(view, arg, sel) {
    let h = "#" + view + (arg ? "/" + arg : "");
    if (sel) h += "/entry/" + sel;
    return h;
  }                                                                         // the address for a view (and a selection)

  async function route() {
    const r = parseHash();
    const changed = r.view !== state.view || String(r.arg) !== String(state.arg);
    state.view = r.view;
    state.arg = r.arg;
    state.sel = r.sel;
    closeForm();
    $("lg-settings").hidden = state.view !== "settings";
    if (changed || !state.data) await loadView();
    renderTree();
    renderList();
    await loadEntry();
  }                                                                         // draw what the address says

  // -------------------------------------------------------------------- loads
  async function loadPlaces() {
    state.places = await call("GET", "/api/logs");
  }                                                                         // the left side

  async function loadView() {
    const f = common();
    try {
      if (state.view === "today" || state.view === "day") {
        state.data = await call("GET", "/api/logs/day" + query(Object.assign({ day: state.view === "day" ? state.arg : "today" }, f)));
      } else if (state.view === "book") {
        state.data = await call("GET", "/api/logs/book/" + encodeURIComponent(state.arg) + query(f));
      } else if (state.view === "view") {
        state.data = await call("GET", "/api/logs/find" + query(Object.assign({ view: state.arg }, f)));
      } else if (state.view === "search") {
        state.data = await call("GET", "/api/logs/find" + query(f));
      } else if (state.view === "health") {
        state.data = await call("GET", "/api/logs/health");
      } else {
        state.data = { entries: [] };
      }
      setStatus("");
    } catch (e) {
      state.data = { entries: [], error: e.message };
      if (e.status !== 400) failed(e);
    }
  }                                                                         // the middle pane's data

  async function loadEntry() {
    if (!state.sel) { state.entry = null; renderDetails(); return; }
    try {
      state.entry = await call("GET", "/api/logs/entry/" + state.sel);
    } catch (e) { state.entry = null; failed(e); }
    renderDetails();
    markSelection();
  }                                                                         // the right pane's entry

  async function refresh(opts) {
    try {
      await loadPlaces();
      await loadView();
      renderTree();
      renderList();
      if (!(opts && opts.keepDetails)) await loadEntry();
    } catch (e) { failed(e); }
  }                                                                         // everything again (after a change, or the poll)

  // --------------------------------------------------------------------- left
  function navNode(label, href, opts) {
    opts = opts || {};
    const li = el("li");
    li.setAttribute("role", "treeitem");
    const current = location.hash.split("/entry/")[0] === href || (href === "#today" && !location.hash);
    const row = el("div", "tree-row tl-nav" + (current ? " current" : ""));
    const btn = el("button", "tree-label tl-nav-label");
    btn.type = "button";
    btn.append(el("span", "tl-nav-name", label));
    if (current) btn.setAttribute("aria-current", "true");
    if (opts.title) btn.title = opts.title;
    if (opts.meta) {
      const meta = el("span", "tl-nav-meta");
      opts.meta.forEach(function (m) { meta.append(m); });
      btn.append(meta);
    }
    btn.addEventListener("click", function () {
      if (sideDrawer) sideDrawer.close();
      if (location.hash === href) route(); else location.hash = href;
    });
    row.append(btn);
    li.append(row);
    return li;
  }                                                                         // a place in the side (tree-row classes from Files)

  function groupHead(text) {
    const li = el("li", "tl-tree-group small muted", text);
    li.setAttribute("role", "presentation");
    return li;
  }                                                                         // "APP LOGS", "CHANGE LOGS"

  function renderTree() {
    const tree = $("lg-tree");
    tree.replaceChildren();
    const p = state.places || { sides: [], days: [], apps: [], changes: [] };
    const today = p.sides.length ? p.sides[0].today : null;
    tree.append(navNode("📅 Today", "#today", { title: today || "" }));
    tree.append(groupHead("Days"));
    const days = p.days.filter(function (d) { return d.day !== today; }).slice(0, 14);
    if (!days.length) tree.append(el("li", "muted small tl-tree-empty", "No earlier days yet."));
    days.forEach(function (d) {
      tree.append(navNode(d.day, "#day/" + d.day, { meta: [chip(String(d.entries), "tl-nav-count")] }));
    });
    tree.append(groupHead("App work logs"));
    if (!p.apps.length) tree.append(el("li", "muted small tl-tree-empty", "None yet."));
    p.apps.forEach(function (b) {
      tree.append(navNode(b.short || b.title, "#book/" + b.id, { title: b.title, meta: [chip(String(b.entries), "tl-nav-count")] }));
    });
    tree.append(groupHead("Change logs"));
    if (!p.changes.length) tree.append(el("li", "muted small tl-tree-empty", "None yet."));
    p.changes.forEach(function (b) {
      tree.append(navNode(b.short || b.title, "#book/" + b.id, { title: b.title, meta: [chip(String(b.entries), "tl-nav-count")] }));
    });
    tree.append(groupHead("Views"));
    Object.keys(VIEWS).forEach(function (k) {
      const meta = k === "planned" && p.planned ? [chip(String(p.planned), "tl-nav-count")] : [];
      tree.append(navNode(VIEWS[k], "#view/" + k, { meta: meta }));
    });
    tree.append(navNode("🩺 Health", "#health", { meta: p.health_count ? [chip(String(p.health_count), "tl-nav-count lg-warn")] : [] }));
    if (ADMIN) tree.append(navNode("⚙️ Where daily logs go", "#settings"));
  }                                                                         // the places, Tasklists-style

  // ------------------------------------------------------------------- middle
  function crumbs(parts) {
    const nav = $("lg-crumbs");
    nav.replaceChildren();
    parts.forEach(function (text, i) {
      if (i) nav.append(el("span", "sep", "›"));
      nav.append(el("span", i === parts.length - 1 ? "current" : "", text));
    });
  }                                                                         // "Logs › 2026-12-01"

  function viewTitle() {
    const d = state.data || {};
    if (state.view === "today") return ["Logs", "Today" + (d.day ? " · " + d.day : "")];
    if (state.view === "day") return ["Logs", state.arg];
    if (state.view === "book") return ["Logs", d.book ? d.book.title : "Log"];
    if (state.view === "view") return ["Logs", VIEWS[state.arg] || state.arg];
    if (state.view === "search") return ["Logs", "Search"];
    if (state.view === "health") return ["Logs", "🩺 Health"];
    if (state.view === "settings") return ["Logs", "Where daily logs go"];
    return ["Logs"];
  }                                                                         // the breadcrumb's words

  function entryRow(e, opts) {
    const row = el("div", "tl-row lg-row" + (e.struck ? " lg-struck" : "") + (state.sel === e.id ? " selected" : ""));
    row.tabIndex = 0;
    row.setAttribute("role", "option");
    row.dataset.id = e.id;
    const time = el("span", "lg-time small muted", opts && opts.withDay ? (e.day || "") + " " + hhmm(e.at) : hhmm(e.at));
    time.title = local(e.at) ? "Your time: " + local(e.at) : "";
    const main = el("span", "lg-row-main");
    const title = el("span", "lg-title", e.title || "(no title)");
    main.append(title);
    const meta = el("span", "lg-row-meta");
    if (e.change) meta.append(chip(STATUS[e.change.status] || "change", "lg-status lg-status-" + (e.change.status || "none"),
                                   "Change to " + (e.change.system_title || "")));
    if (e.who) meta.append(chip(e.who + (e.by_edith && e.who.indexOf("Edith") !== 0 ? " (Edith)" : ""),
                                "lg-who" + (e.mine ? " lg-mine" : "")));
    meta.append(testedChip(e));
    (e.refs || []).forEach(function (r) { meta.append(refChip(r)); });
    main.append(meta);
    row.append(time, main);
    row.addEventListener("click", function () { select(e.id); });
    row.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") select(e.id);
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); moveSelection(ev.key === "ArrowDown" ? 1 : -1); }
    });
    return row;
  }                                                                         // one entry in the middle

  function group(title, rows, cls) {
    const g = el("section", "lg-group" + (cls ? " " + cls : ""));
    const head = el("h3", "tl-sec-head lg-group-head", title);
    g.append(head);
    rows.forEach(function (r) { g.append(r); });
    return g;
  }                                                                         // a topic or a day with its entries

  function renderList() {
    const list = $("lg-list");
    const empty = $("lg-empty");
    list.replaceChildren();
    crumbs(viewTitle());
    const d = state.data || { entries: [] };
    const link = $("lg-file-link");
    const fileId = d.file_id || (d.book && d.book.file_id);
    link.hidden = !fileId;
    if (fileId) link.href = "/files/" + fileId + "/view";
    const canWrite = state.view === "today" || state.view === "day" ? !!d.can_write
      : (state.places && state.places.sides.some(function (s) { return s.can_write; }));
    $("lg-add-entry").disabled = !canWrite;
    $("lg-add-change").disabled = !canWrite || !(state.places && state.places.changes.some(function (b) { return b.can_write; }));
    if (state.view === "health") return renderHealth(d);
    if (state.view === "settings") { renderSettings(); empty.hidden = true; return; }
    const entries = d.entries || [];
    empty.hidden = entries.length > 0;
    empty.textContent = d.error ? d.error : (state.mine ? "None of your work logs here." : "Nothing logged here yet.");
    if (state.view === "today" || state.view === "day") {
      const topics = new Map();                                              // in the daily log's order: by topic
      const elsewhere = [];                                                  // that day's entries only in app/change logs
      entries.forEach(function (e) {
        if (!e.topic) { elsewhere.push(entryRow(e)); return; }
        if (!topics.has(e.topic)) topics.set(e.topic, []);
        topics.get(e.topic).push(entryRow(e));
      });
      topics.forEach(function (rows, t) { list.append(group(t, rows)); });
      if (elsewhere.length) list.append(group("Also that day, in app and change logs only", elsewhere, "lg-elsewhere"));
    } else if (state.view === "book") {
      const days = new Map();                                                // newest day first
      entries.forEach(function (e) {
        const k = e.day || "No date";
        if (!days.has(k)) days.set(k, []);
        days.get(k).push(entryRow(e));
      });
      days.forEach(function (rows, k) { list.append(group(k, rows)); });
    } else {
      entries.forEach(function (e) { list.append(entryRow(e, { withDay: true })); });
    }
  }                                                                         // the middle pane, from state.data

  function renderHealth(d) {
    const list = $("lg-list");
    const problems = d.problems || [];
    $("lg-empty").hidden = problems.length > 0;
    $("lg-empty").textContent = "Nothing to fix: every change is flipped, every deploy is in a change log, and every entry says whether it was tested.";
    problems.forEach(function (p) {
      const row = el("div", "tl-row lg-row lg-health");
      row.tabIndex = 0;
      row.append(el("span", "lg-time small muted", p.kind), el("span", "lg-row-main", (p.title || "") + ": " + p.problem));
      row.addEventListener("click", function () { select(p.entry_id); });
      list.append(row);
    });
  }                                                                         // Health (§3.4): it reports, it changes nothing

  function markSelection() {
    document.querySelectorAll("#lg-list .lg-row").forEach(function (r) {
      r.classList.toggle("selected", String(r.dataset.id) === String(state.sel));
    });
  }                                                                         // the selected row's highlight

  function select(id) {
    location.hash = hashFor(state.view, state.arg, id);
    if (narrow.matches) showDetailsPane(true);
  }                                                                         // select an entry (the address keeps it)

  function moveSelection(by) {
    const rows = Array.from(document.querySelectorAll("#lg-list .lg-row[data-id]"));
    if (!rows.length) return;
    let at = rows.findIndex(function (r) { return r.classList.contains("selected"); });
    at = at < 0 ? 0 : Math.max(0, Math.min(rows.length - 1, at + by));
    rows[at].focus();
    rows[at].click();
  }                                                                         // ↑ ↓ through the entries

  function showDetailsPane(on) { root.classList.toggle("show-details", !!on); }   // phones: the details sheet

  // ------------------------------------------------------------------ details
  function field(label, node) {
    const wrap = el("div", "lg-field");
    wrap.append(el("div", "small muted", label), node);
    return wrap;
  }                                                                         // a labelled block in the details

  async function patch(body, done) {
    try {
      const out = await call("PATCH", "/api/logs/entry/" + state.sel, body);
      state.entry = out;
      setStatus("Saved " + new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }), "ok");
      if (done) done();
      renderDetails();
      refresh({ keepDetails: true });
    } catch (e) {
      if (e.status === 409 && e.detail && e.detail.entry) {
        toast("Someone changed this entry meanwhile; it's shown as it is now. Make your change again.", true);
        await loadEntry();
      } else failed(e);
    }
  }                                                                         // one change to the selected entry

  function renderDetails() {
    const info = $("lg-info");
    info.replaceChildren();
    const e = state.entry;
    if (!e) {
      info.append(el("p", "muted small lg-hint", "Select an entry to see it in full, with its tasks, the logs it's filed in and its history."));
      return;
    }
    const back = el("button", "link tl-back", "‹ Entries");
    back.type = "button";
    back.addEventListener("click", function () { showDetailsPane(false); });
    info.append(back);
    const head = el("h2", "lg-detail-title" + (e.struck ? " lg-struck" : ""), e.title);
    info.append(head);
    const meta = el("p", "small muted");
    meta.textContent = (e.day || "") + " · " + hhmm(e.at) + (local(e.at) ? " (" + local(e.at) + " your time)" : "") +
      " · " + e.who + (e.for_whom ? ", for " + e.for_whom : "") + (e.via === "import" ? " · read in from the old text" : "");
    info.append(meta);
    if (e.struck) info.append(el("p", "small error", "Struck: " + (e.struck_reason || "")));

    if (e.change) {
      const c = e.change;
      const box = el("div", "lg-change");
      box.append(el("div", "lg-change-head", (STATUS[c.status] || "change") + " · " + (c.system_title || "")));
      [["Old", c.old_value], ["New", c.new_value], ["Undo", c.undo], ["Why", c.why]].forEach(function (kv) {
        if (kv[1]) { const p = el("p", "small"); p.append(el("strong", "", kv[0] + ": "), document.createTextNode(kv[1])); box.append(p); }
      });
      (c.flips || []).forEach(function (f) { box.append(el("p", "small muted", "Status: " + f)); });
      if (e.can_write) {
        const acts = el("div", "lg-actions");
        [["done", "✅ Mark done"], ["not_done", "⏹️ Not done"], ["undone", "↩️ Undone"], ["temporary", "⏳ Temporary"]].forEach(function (a) {
          if (a[0] === c.status) return;
          const b = el("button", "tool small", a[1]);
          b.type = "button";
          b.addEventListener("click", function () { patch({ status: a[0] }); });
          acts.append(b);
        });
        box.append(acts);
      }
      info.append(box);
    }

    if (e.body) info.append(serverHtml("lg-body md", e.html));

    const tested = el("div", "lg-tested-row");
    tested.append(testedChip(e));
    if (e.tested_note) tested.append(el("span", "small", " " + e.tested_note));
    info.append(field("Tested", tested));
    if (e.can_write) {
      const f = el("form", "lg-inline");
      const sel = el("select");
      [["", "Set tested…"], ["yes", "Yes"], ["partly", "Partly"], ["no", "No"], ["n/a", "Not needed"]].forEach(function (o) {
        const opt = el("option", "", o[1]); opt.value = o[0]; sel.append(opt);
      });
      sel.setAttribute("aria-label", "Tested");
      const note = el("input");
      note.placeholder = "How (what was checked)";
      note.maxLength = 2000;
      note.setAttribute("aria-label", "How it was tested");
      const go = el("button", "tool small", "Save");
      go.type = "submit";
      f.append(sel, note, go);
      f.addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (!sel.value && !note.value.trim()) return;
        patch({ tested: sel.value || null, tested_note: note.value.trim() || null });
      });
      info.append(f);
    }

    if (e.refs && e.refs.length) {
      const refs = el("div", "lg-refs");
      e.refs.forEach(function (r) {
        const a = el("a", "lg-ref-link");
        a.href = "/tasklists#open";
        a.title = "Open Tasklists";
        a.append(refChip(r));
        if (r.title) a.append(el("span", "small", " " + r.title));
        refs.append(a);
      });
      info.append(field("Tasks", refs));
    }
    if (e.links && e.links.length) {
      const links = el("div", "lg-links");
      e.links.forEach(function (l) {
        if (l.kind === "url") { const a = el("a", "", l.label || l.target); a.href = l.target; a.rel = "noopener"; a.target = "_blank"; links.append(a, document.createTextNode(" ")); }
        else if (l.kind === "file") { const a = el("a", "", l.label || "file " + l.target); a.href = "/files/" + encodeURIComponent(l.target) + "/view"; links.append(a, document.createTextNode(" ")); }
        else links.append(chip(l.kind === "commit" ? l.target : (l.label || l.target), "lg-link"));
      });
      info.append(field("Links", links));
    }
    const filed = el("ul", "lg-filed small");
    (e.placements || []).forEach(function (p) {
      const li = el("li");
      const label = { daily: "Daily log", app: "App log", change: "Change log" }[p.kind] + ": " + (p.kind === "daily" ? p.day : p.title);
      if (p.file_id) { const a = el("a", "", label); a.href = "/files/" + p.file_id + "/view"; li.append(a); }
      else li.append(el("span", "", label + " (its file is made on the next write)"));
      filed.append(li);
    });
    info.append(field("Filed in", filed));

    if (e.can_write && !e.struck) {
      const add = el("form", "lg-inline lg-add-line");
      const text = el("textarea");
      text.rows = 2;
      text.maxLength = 20000;
      text.placeholder = "Add a line (it's stamped with the time and your name)";
      text.setAttribute("aria-label", "Add a line");
      const go = el("button", "tool small", "Add line");
      go.type = "submit";
      add.append(text, go);
      add.addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (text.value.trim()) patch({ add_text: text.value.trim() });
      });
      info.append(add);

      const more = el("details", "lg-more");
      more.append(el("summary", "small", "Correct or strike"));
      const fix = el("form", "lg-inline lg-correct");
      const t = el("input"); t.value = e.title; t.maxLength = 500; t.setAttribute("aria-label", "Title");
      const b = el("textarea"); b.rows = 4; b.value = e.body || ""; b.setAttribute("aria-label", "Text");
      const save = el("button", "tool small", "Save correction"); save.type = "submit";
      fix.append(t, b, save);
      fix.addEventListener("submit", function (ev) {
        ev.preventDefault();
        patch({ title: t.value.trim(), text: b.value, revision: e.revision });
      });
      const strike = el("form", "lg-inline");
      const why = el("input"); why.placeholder = "Why strike it (e.g. filed twice)"; why.maxLength = 500;
      why.setAttribute("aria-label", "Why strike it");
      const s = el("button", "tool small", "Strike"); s.type = "submit";
      strike.append(why, s);
      strike.addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (why.value.trim()) patch({ strike: why.value.trim() });
      });
      more.append(fix, strike);
      info.append(more);
    }

    const hist = el("details", "tl-history lg-history");
    hist.append(el("summary", "small", "History (" + (e.history || []).length + ")"));
    const ul = el("ul", "small");
    (e.history || []).forEach(function (h) {
      const li = el("li");
      li.append(el("span", "muted", (h.at || "").replace("T", " ").slice(0, 16) + "Z · " + h.who + " · "), document.createTextNode(h.summary));
      if (e.can_write && !h.undone_by && h.op !== "undo" && h.op !== "import") {
        const u = el("button", "link small", "Undo");
        u.type = "button";
        u.addEventListener("click", async function () {
          try {
            const out = await call("POST", "/api/logs/events/" + h.id + "/undo");
            toast("Undone.");
            if (out && out.removed) location.hash = hashFor(state.view, state.arg, null);
            refresh();
          } catch (err) { failed(err); }
        });
        li.append(document.createTextNode(" "), u);
      } else if (h.undone_by) li.append(el("span", "muted", " (undone)"));
      ul.append(li);
    });
    hist.append(ul);
    info.append(hist);
  }                                                                         // the right pane

  // -------------------------------------------------------------- add a new one
  function openForm(kind) {
    state.formKind = kind;
    const f = $("lg-form");
    f.hidden = false;
    $("lg-form-title").textContent = kind === "change" ? "Add change" : "Add entry";
    $("lg-change-fields").hidden = kind !== "change";
    $("lg-form-error").hidden = true;
    if (kind === "change") {
      const sel = $("lg-f-system");
      sel.replaceChildren();
      (state.places.changes || []).filter(function (b) { return b.can_write; }).forEach(function (b) {
        const o = el("option", "", b.short || b.title); o.value = b.id; sel.append(o);
      });
      if (state.view === "book" && state.data && state.data.book && state.data.book.kind === "change") sel.value = state.data.book.id;
    }
    if (state.view === "book" && state.data && state.data.book && state.data.book.prefixes.length && !$("lg-f-refs").value) {
      $("lg-f-refs").placeholder = "e.g. " + state.data.book.prefixes[0] + "-01";
    }
    $("lg-f-title").focus();
  }                                                                         // + Add entry / + Add change

  function closeForm() {
    $("lg-form").hidden = true;
    state.formKind = null;
  }                                                                         // put the form away

  async function submitForm(ev) {
    ev.preventDefault();
    const err = $("lg-form-error");
    err.hidden = true;
    const body = {
      title: $("lg-f-title").value.trim(),
      text: $("lg-f-text").value,
      refs: $("lg-f-refs").value.split(/[\s,;]+/).filter(Boolean),
      tested: $("lg-f-tested-new").value || null,
      tested_note: $("lg-f-tested-note").value.trim() || null,
      links: $("lg-f-links").value.split(/\s+/).filter(Boolean),
      library_id: state.data && state.data.library_id ? state.data.library_id : null,
    };
    if (state.formKind === "change") {
      body.system_id = parseInt($("lg-f-system").value, 10) || null;
      body.status = $("lg-f-status").value;
      body.old = $("lg-f-old").value || null;
      body.new = $("lg-f-new").value || null;
      body.undo = $("lg-f-undo").value || null;
      body.why = $("lg-f-why").value || null;
    }
    try {
      const out = await call("POST", "/api/logs/entries", body);
      $("lg-form").reset();
      closeForm();
      toast("Logged.");
      await refresh({ keepDetails: true });
      select(out.id);
    } catch (e) {
      err.textContent = e.message;
      err.hidden = false;
    }
  }                                                                         // file it (in every right place)

  // ----------------------------------------------------------------- settings
  function renderSettings() {
    const ul = $("lg-sides-list");
    ul.replaceChildren();
    const sides = (state.places && state.places.sides) || [];
    if (!sides.length) ul.append(el("li", "muted small", "No library has daily work logs yet."));
    sides.forEach(function (s) {
      ul.append(el("li", "small", s.name + ": folder " + s.daily_folder_id + (s.live_from ? " (live from " + s.live_from + ")" : "") +
                   " · today is " + s.today + " (" + s.timezone + ")"));
    });
  }                                                                         // the sides, as set

  async function pickSide() {
    const err = $("lg-settings-error");
    err.hidden = true;
    try {
      const got = await window.Erynne.pickLocation({ title: "The Daily Work Logs folder", ok: "Daily logs go here", writableOnly: true });
      if (!got || !got.collection_id || !got.folder_id) return;
      await call("PUT", "/api/logs/sides", { library_id: got.collection_id, daily_folder_id: got.folder_id });
      toast("Saved: daily work logs go in " + (got.label || "that folder") + ".");
      await refresh();
    } catch (e) { err.textContent = e.message; err.hidden = false; }
  }                                                                         // an admin sets where a library's daily logs go

  // -------------------------------------------------------------------- wiring
  function applyFilters() {
    clearTimeout(state.filterTimer);
    state.filterTimer = setTimeout(async function () {
      await loadView();
      renderList();
    }, 250);
  }                                                                         // the filters, a moment after typing stops

  const sideDrawer = drawer($("lg-side"), { onClose: function () { $("lg-btn-tree").setAttribute("aria-expanded", "false"); } });
  $("lg-btn-tree").addEventListener("click", function () {
    sideDrawer.open();
    this.setAttribute("aria-expanded", "true");
  });
  $("lg-add-entry").addEventListener("click", function () { openForm("entry"); });
  $("lg-add-change").addEventListener("click", function () { openForm("change"); });
  $("lg-form-cancel").addEventListener("click", closeForm);
  $("lg-form").addEventListener("submit", submitForm);
  $("lg-side-pick").addEventListener("click", pickSide);
  $("lg-everyone").addEventListener("click", function () {
    state.mine = false;
    this.setAttribute("aria-pressed", "true");
    $("lg-mine").setAttribute("aria-pressed", "false");
    applyFilters();
  });
  $("lg-mine").addEventListener("click", function () {
    state.mine = true;
    this.setAttribute("aria-pressed", "true");
    $("lg-everyone").setAttribute("aria-pressed", "false");
    applyFilters();
  });
  $("lg-f-tested").addEventListener("change", function () { state.filters.tested = this.value; applyFilters(); });
  $("lg-f-who").addEventListener("input", function () { state.filters.who = this.value.trim(); applyFilters(); });
  $("lg-search").addEventListener("input", function () {
    state.filters.text = this.value.trim();
    if (state.filters.text && state.view !== "search" && state.view !== "book" && state.view !== "today" && state.view !== "day") {
      location.hash = "#search";
      return;
    }
    applyFilters();
  });
  window.addEventListener("hashchange", route);
  narrow.addEventListener("change", function () { if (!narrow.matches) showDetailsPane(false); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && !isTyping(ev.target)) { closeForm(); showDetailsPane(false); }
  });
  state.pollTimer = setInterval(function () {
    if (document.hidden || isTyping(document.activeElement) || state.formKind) return;
    refresh({ keepDetails: true });
  }, POLL_MS);

  (async function start() {
    try { await loadPlaces(); } catch (e) { failed(e); }
    state.view = null;                                                       // so route() loads the first view
    await route();
  })();
})();
