/* The top bar on every page: measures how much of the screen the bar and the announcement cards
   take (--chrome, which the full-height pages subtract from the viewport, phone or not), runs the
   flower menu (the brand button: the tabs, the username, Help and Sign out; the Help page's ☰ too), and closes the
   collapsible side lists (details.ax-side) on narrow screens. Nothing here uses innerHTML. */
(function () {
  "use strict";

  const root = document.documentElement;
  const bar = document.querySelector(".topbar");
  const strip = document.querySelector(".tv-strip");   // a screen box's small bar (base.html)
  const notices = document.getElementById("notices");
  const narrow = window.matchMedia("(max-width: 760px)");

  // --chrome: the bar's height plus the notices block (0 when hidden), as the layout sees it.
  function measure() {
    let px = 0;
    if (bar) px += bar.getBoundingClientRect().height;
    if (strip) {                                         // 0 where the full top bar hides it
      const h = strip.getBoundingClientRect().height;
      px += h;
      root.style.setProperty("--tv-strip", Math.ceil(h) + "px");   // a page's own bar sticks under it
    }
    if (notices && !notices.hidden) px += notices.getBoundingClientRect().height + 8;   // its top margin
    root.style.setProperty("--chrome", Math.ceil(px) + "px");
  }
  if ((bar || strip) && "ResizeObserver" in window) {
    const watch = new ResizeObserver(measure);
    if (bar) watch.observe(bar);
    if (strip) watch.observe(strip);
    if (notices) watch.observe(notices);
  }
  measure();
  window.addEventListener("load", measure);
  if (notices) new MutationObserver(measure).observe(notices, { attributes: true, attributeFilter: ["hidden"], childList: true });

  // The flower menu (_nav.html: 🌸 + name opens it, on every screen size), and the Help page's ☰ (phones).
  const menuButton = document.getElementById("nav-menu");
  const more = document.getElementById("nav-more");
  if (menuButton && more) {
    function setOpen(open) {
      more.classList.toggle("open", open);
      menuButton.setAttribute("aria-expanded", String(open));
    }
    menuButton.addEventListener("click", function (e) {
      e.stopPropagation();
      setOpen(!more.classList.contains("open"));
    });
    document.addEventListener("click", function (e) {
      if (more.classList.contains("open") && !more.contains(e.target)) setOpen(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || !more.classList.contains("open")) return;
      setOpen(false);
      menuButton.focus();                                // back on the flower, so the keyboard isn't lost
    });
    narrow.addEventListener("change", function () { setOpen(false); });
  }

  // Signed in on a screen box's TV (its top bar): untouched for KIOSK_IDLE_MS, back to the TV page, which
  // signs out (web/media.py screen_page), so nobody is left signed in on a TV people walk past.
  const KIOSK_IDLE_MS = 10 * 60 * 1000;
  const kioskBack = document.querySelector("[data-kiosk-back]");
  if (kioskBack) {
    let idle = null;
    const awake = function () {
      clearTimeout(idle);
      idle = setTimeout(function () { location.href = kioskBack.href; }, KIOSK_IDLE_MS);
    };
    ["pointerdown", "pointermove", "keydown", "wheel", "touchstart"].forEach(function (name) {
      window.addEventListener(name, awake, { capture: true, passive: true });
    });
    awake();
  }

  // A screen box's ‹ › (the small bar, or the top bar on the TV): the kiosk has no browser buttons.
  document.querySelectorAll("[data-tv-go]").forEach(function (b) {
    b.addEventListener("click", function () { if (b.dataset.tvGo === "back") history.back(); else history.forward(); });
  });

  // Side lists (wiki pages, help contents, Access trees) start closed on a phone; a desktop shows them open.
  function foldSides() {
    document.querySelectorAll("details.ax-side").forEach(function (d) { d.open = !narrow.matches; });
  }
  foldSides();
  narrow.addEventListener("change", foldSides);
})();

/* The morning hit-list notice (docs/plans/tasklists.md §3.8, MN-25): the first page you open each day with open
   rows on today's hit list shows one card in the notices area; "Got it" or opening the list keeps it away until
   tomorrow. The count comes from the 🎯 badge the server drew (_nav.html), so nothing is fetched here. */
(function () {
  "use strict";
  const badge = document.getElementById("nav-hitlist");
  const host = document.getElementById("notices");
  if (!badge || !host) return;
  const open = Number(badge.dataset.open || 0);
  const today = new Date().toLocaleDateString("en-CA", { timeZone: "America/Los_Angeles" });   // yyyy-mm-dd
  const key = "erynne.hitlistNotice";
  let seen = "";
  try { seen = localStorage.getItem(key) || ""; } catch (e) { /* private mode: show it */ }
  if (!open || seen === today || location.pathname === "/tasklists") return;
  const card = document.createElement("div");
  card.className = "notice glass hitlist-notice";
  const head = document.createElement("div");
  head.className = "notice-head";
  const icon = document.createElement("span");
  icon.className = "notice-icon";
  icon.textContent = "🎯";
  const title = document.createElement("strong");
  title.textContent = "Your hit list for today: " + open + (open === 1 ? " thing left" : " things left");
  head.append(icon, title);
  const foot = document.createElement("div");
  foot.className = "notice-actions";
  function dismiss() {
    try { localStorage.setItem(key, today); } catch (e) { /* fine */ }
    card.remove();
    if (!host.childElementCount) host.hidden = true;
  }
  const go = document.createElement("a");
  go.className = "small";
  go.href = "/tasklists#hitlist";
  go.textContent = "Open it";
  go.addEventListener("click", dismiss);
  const ok = document.createElement("button");
  ok.type = "button";
  ok.className = "small";
  ok.textContent = "Got it";
  ok.addEventListener("click", dismiss);
  foot.append(go, ok);
  card.append(head, foot);
  host.appendChild(card);
  host.hidden = false;
})();
