"""The Atera sync (mnemerynne/tasklists_atera.py, docs/plans/tasklists.md §3.9): task_events → Atera calls through the
APIs page's Atera operations, auto or as one proposal batch, and Atera read back. Atera itself is a fake: apis.call
is replaced, so nothing leaves the test (every call's parameters are still checked against the real operation)."""

from __future__ import annotations

import json
from collections import defaultdict

import pytest

from mnemerynne import apis, db, tasklists_atera as A, tasklists_store as S

LIST = """# 000 - WORK TASKLIST

## 🔴 Today / next

- 🟥 **W-01 Fix the front desk printer.** Toner is low; call 509-555-0142 or mail bob@example.com. *(added 2026-11-30)*

## 🟠 This week

- 🟧 **W-02 Order the NVR drives.** For Kennewick. *(added 2026-11-30)*

## 🟢 When there's time

- [ ] **W-03 Tidy the cables.** *(added 2026-11-30)*
"""

HARD = """# 000 - Hardening tasklist

## 🔴 Today

- 🟥 **T-05 Turn on the anti-phish policy.** Detail. *(added 2026-11-30)*
"""


class FakeAtera:
    """Stands in for apis.call: keeps tickets and comments, answers like Atera, refuses what it's told to."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.tickets: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = defaultdict(list)
        self.refuse: set[str] = set()
        self.next = 600

    def add_ticket(self, title: str, status: str = "Open") -> int:
        n = self.next
        self.next += 1
        self.tickets[n] = {"TicketID": n, "TicketTitle": title, "TicketStatus": status, "TicketPriority": "Medium"}
        return n

    def actions(self) -> list[tuple[str, dict]]:
        return [(n, p) for n, p in self.calls if n in A.ACTIONS.values()]

    def __call__(self, conn, settings, op_id, params, *, user_id, via):
        op = conn.execute("SELECT o.*, a.name AS api_name FROM api_operations o JOIN apis a ON a.id = o.api_id"
                          " WHERE o.id = ?", (op_id,)).fetchone()
        params = apis.validate_params(apis.param_specs(op), params)       # what the real call would refuse
        name = op["name"]
        assert via == A.CALL_VIA
        self.calls.append((name, params))
        if name in self.refuse:
            return apis.CallResult(len(self.calls), False, "Atera", name, "", 400, None, "the API answered HTTP 400")
        data: object = {}
        if name == "Create ticket":
            n = self.add_ticket(params["title"])
            self.tickets[n].update(TicketPriority=params["priority"], Description=params["description"],
                                   TicketType=params["type"], TicketImpact=params["impact"])
            data = {"ActionID": n}
        elif name == "Customer's tickets":
            assert params["customerId"] == A.CUSTOMER_ID
            rows = list(self.tickets.values())
            page, size = params["page"], params["itemsInPage"]
            data = {"items": rows[(page - 1) * size:page * size], "totalPages": max(1, -(-len(rows) // size))}
        elif name == "Ticket":
            data = self.tickets.get(params["ticketId"], {})
        elif name == "Ticket comments":
            data = {"items": list(self.comments[params["ticketId"]])}
        elif name == "Add internal note":
            self.comments[params["ticketId"]].append({"Comment": params["text"], "TechnicianFullName": "Lumi",
                                                      "IsInternal": True, "Date": "2026-12-01T18:00:00"})
            self._touch(params["ticketId"])
        elif name == "Change ticket priority":
            self.tickets[params["ticketId"]]["TicketPriority"] = params["priority"]
        elif name == "Change ticket status":
            self.tickets[params["ticketId"]]["TicketStatus"] = params["status"]
        return apis.CallResult(len(self.calls), True, "Atera", name, "", 200, data)

    def _touch(self, n: int) -> None:
        self.tickets[n]["LastTechnicianCommentTimestamp"] = f"t{len(self.calls)}"

    def person_comment(self, n: int, text: str, who: str = "Joseph Diaz") -> None:
        first, last = who.split(" ", 1)
        self.comments[n].append({"Comment": text, "FirstName": first, "LastName": last, "Email": "jd@example.com",
                                 "IsInternal": False, "Date": "2026-12-01T19:00:00"})
        self.tickets[n]["LastEndUserCommentTimestamp"] = f"p{len(self.comments[n])}"


@pytest.fixture
def world(settings, monkeypatch):
    """Core (with an admin, the Atera API and its operations from the preset) and tasks.db, plus the fake."""
    db.migrate_all(settings.db_path, settings.embed_dim,
                   only=("search", "assistant", "logs", "automations", "sync", "tasks"))
    conn = db.connect(settings.db_path)
    conn.execute("INSERT INTO users(username, pw_hash, role) VALUES ('edith', 'x', 'admin')")
    preset = next(p for p in apis.PRESETS if p["key"] == "atera")
    api_id = conn.execute("INSERT INTO apis(name, base_url, auth_type, ad_group, secret_enc) VALUES ('Atera', ?, "
                          "'bearer', 'IT', ?)", (preset["base_url"], apis.encrypt_secret(settings, "tok"))).lastrowid
    for op in preset["operations"]:
        conn.execute("INSERT INTO api_operations(api_id, name, description, method, path, params, body, cache_seconds,"
                     " action) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (api_id, op["name"], op["description"], op.get("method", "GET"), op["path"],
                      json.dumps(op.get("params", [])), op.get("body", ""), op["cache_seconds"],
                      int(op.get("action", False))))
    tconn = S.connection(settings.db_path)
    fake = FakeAtera()
    monkeypatch.setattr(apis, "call", fake)
    yield conn, tconn, fake
    tconn.close()
    conn.close()


def _list(tconn, text=LIST, title="Work", mode="auto") -> int:
    list_id = S.import_text(tconn, text, title=title)
    tconn.execute("UPDATE task_lists SET atera = ? WHERE id = ?", (mode, list_id))
    return list_id


def _run(world, settings, **kw) -> dict:
    conn, tconn, _ = world
    kw.setdefault("poll", False)
    return A.sync(conn, settings, tconn, **kw)


def _with_tickets(world, settings, list_id) -> dict[str, int]:
    """Start the cursor, then give W-01 and W-02 existing tickets (as the import would have)."""
    conn, tconn, fake = world
    _run(world, settings)
    numbers = {}
    for ref in ("W-01", "W-02"):
        numbers[ref] = fake.add_ticket(f"[{ref}] something")
        S.set_field(tconn, list_id, ref, "ticket", str(numbers[ref]), who="import", via="import")
    fake.calls.clear()
    return numbers


# ------------------------------------------------------------- the mapping
def test_new_item_makes_a_ticket_and_saves_its_number(world, settings):
    conn, tconn, fake = world
    settings.public_url = "https://mnemerynne.io"
    list_id = _list(tconn)
    first = _run(world, settings)                                       # cursor starts here; nothing is sent
    assert first["queued"] == 0 and fake.calls == []
    S.add_item(tconn, list_id, colour="🟧", title="Replace the lobby switch", description="It drops links.",
               fields={"criticality": "high"}, who="Edith")
    out = _run(world, settings)
    assert out["sent"] == 1 and out["created"] == 1
    (name, params), = fake.actions()
    assert name == "Create ticket"
    assert params["title"] == "[W-04] Replace the lobby switch"
    assert params["description"].startswith('OPEN | W-04 from "Work" (Mnemerynne) | added ')
    assert params["description"].endswith(f"https://mnemerynne.io/tasklists#list/{list_id}/W-04")
    assert "It drops links." in params["description"]
    assert (params["priority"], params["type"], params["impact"], params["endUserId"]) == ("High", "Request", "Minor", 148)
    item = S.item_row(tconn, list_id, "W-04")
    assert item["ticket"] == "600"
    ev = S.events(tconn, list_id, "W-04")[0]
    assert (ev["via"], ev["who"], ev["op"]) == ("atera", "Atera sync", "field")
    assert A.item_log(tconn, list_id, "W-04")[0]["status"] == "sent"


def test_hardening_items_are_problems_and_critical_is_major(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn, HARD, title="Hardening")
    _run(world, settings)
    S.add_item(tconn, list_id, colour="🟥", title="Block legacy auth", who="Morning audit")
    _run(world, settings)
    (_, params), = fake.actions()
    assert (params["title"], params["priority"], params["type"], params["impact"]) == \
        ("[T-06] Block legacy auth", "Critical", "Problem", "Major")


def test_step_becomes_one_internal_note(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    numbers = _with_tickets(world, settings, list_id)
    S.add_step(tconn, list_id, "W-01", "Ordered toner; key is api_key=abcd1234secret", who="Edith")
    _run(world, settings)
    (name, params), = fake.actions()
    assert name == "Add internal note" and params["ticketId"] == numbers["W-01"]
    assert params["text"].startswith("Update 20") and "(Edith): Ordered toner" in params["text"]
    assert "abcd1234secret" not in params["text"] and params["text"].endswith("(Tasklists)")


def test_recolour_and_criticality_change_the_priority(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    numbers = _with_tickets(world, settings, list_id)
    S.recolour(tconn, list_id, "W-02", "🟥", who="Edith")
    _run(world, settings)
    assert [(n, p.get("priority")) for n, p in fake.actions()] == [("Change ticket priority", "Critical"),
                                                                  ("Add internal note", None)]
    assert fake.tickets[numbers["W-02"]]["TicketPriority"] == "Critical"
    assert "Priority High → Critical" in fake.actions()[1][1]["text"]
    fake.calls.clear()
    S.set_field(tconn, list_id, "W-02", "criticality", "low", who="Edith")
    _run(world, settings)
    assert [(n, p.get("priority")) for n, p in fake.actions()] == [("Change ticket priority", "Low"),
                                                                  ("Add internal note", None)]
    fake.calls.clear()
    S.set_field(tconn, list_id, "W-02", "owner", "Joseph", who="Edith")   # another field: nothing to say
    _run(world, settings)
    assert fake.actions() == []


def test_tick_resolves_and_an_exception_closes(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    numbers = _with_tickets(world, settings, list_id)
    S.tick(tconn, list_id, "W-01", who="Edith", closing_step="New toner in, prints fine.")
    S.tick(tconn, list_id, "W-02", who="Edith", closing_step="Accepted as exception EX-04, no budget.")
    _run(world, settings)
    got = fake.actions()
    assert [n for n, _ in got] == ["Add internal note", "Change ticket status"] * 2
    assert "Done " in got[0][1]["text"] and "New toner in, prints fine." in got[0][1]["text"]
    assert fake.tickets[numbers["W-01"]]["TicketStatus"] == "Resolved"
    assert fake.tickets[numbers["W-02"]]["TicketStatus"] == "Closed"


def test_reopen_and_retitle_are_notes_only(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    numbers = _with_tickets(world, settings, list_id)
    S.tick(tconn, list_id, "W-01", who="Edith")
    _run(world, settings)
    fake.calls.clear()
    S.reopen(tconn, list_id, "W-01", who="Edith")
    S.set_title(tconn, list_id, "W-01", "Fix both printers", who="Edith")
    _run(world, settings)
    got = fake.actions()
    assert [n for n, _ in got] == ["Add internal note", "Add internal note"]
    assert "reopened" in got[0][1]["text"] and "retitled" in got[1][1]["text"]
    assert fake.tickets[numbers["W-01"]]["TicketStatus"] == "Resolved"            # never reopened here
    assert fake.tickets[numbers["W-01"]]["TicketTitle"] == "[W-01] something"     # never retitled


def test_the_syncs_own_events_are_not_sent_back(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    _with_tickets(world, settings, list_id)
    S.add_step(tconn, list_id, "W-01", "From Atera", who="Atera sync", via="atera")
    S.set_field(tconn, list_id, "W-02", "criticality", "critical", who="Atera sync", via="atera")
    out = _run(world, settings)
    assert out["queued"] == 0 and fake.actions() == []


def test_a_second_run_sends_nothing(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    _with_tickets(world, settings, list_id)
    S.add_step(tconn, list_id, "W-01", "One.", who="Edith")
    assert _run(world, settings)["sent"] == 1
    fake.calls.clear()
    out = _run(world, settings)
    assert (out["queued"], out["sent"]) == (0, 0) and fake.calls == []


def test_off_lists_are_left_alone_and_restart_from_now(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn, mode="off")
    assert _run(world, settings)["lists"] == 0
    tconn.execute("UPDATE task_lists SET atera = 'auto' WHERE id = ?", (list_id,))
    _with_tickets(world, settings, list_id)
    tconn.execute("UPDATE task_lists SET atera = 'off' WHERE id = ?", (list_id,))
    S.add_step(tconn, list_id, "W-01", "While off.", who="Edith")
    _run(world, settings)
    tconn.execute("UPDATE task_lists SET atera = 'auto' WHERE id = ?", (list_id,))
    _run(world, settings)
    assert fake.actions() == []


def test_notes_wait_for_their_ticket(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    _run(world, settings)
    fake.refuse = {"Create ticket"}
    S.add_item(tconn, list_id, colour="🟨", title="New thing", who="Edith")
    S.add_step(tconn, list_id, "W-04", "Started.", who="Edith")
    _run(world, settings)
    assert [n for n, _ in fake.actions()] == ["Create ticket"]                   # the note didn't go first
    fake.refuse, fake.calls = set(), []
    _run(world, settings)
    assert [n for n, _ in fake.actions()] == ["Create ticket", "Add internal note"]


# ----------------------------------------------------------- auto failures
def test_a_refused_call_is_retried_then_given_up(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    _with_tickets(world, settings, list_id)
    fake.refuse = {"Add internal note"}
    S.add_step(tconn, list_id, "W-01", "Try me.", who="Edith")
    outs = [_run(world, settings) for _ in range(A.MAX_ATTEMPTS)]
    assert [o["retrying"] for o in outs] == [1] * (A.MAX_ATTEMPTS - 1) + [0]
    assert outs[-1]["gave_up"] == 1
    failed = A.failures(tconn, [list_id])
    assert len(failed) == 1 and failed[0]["attempts"] == A.MAX_ATTEMPTS and "HTTP 400" in failed[0]["last_error"]
    fake.calls.clear()
    fake.refuse = set()
    _run(world, settings)
    assert fake.actions() == []                                                    # given up stays given up


# ----------------------------------------------------------------- propose
def test_propose_mode_makes_one_batch_and_reads_its_outcome(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn, mode="propose")
    hard = _list(tconn, HARD, title="Hardening", mode="propose")
    numbers = _with_tickets(world, settings, list_id)
    S.add_step(tconn, list_id, "W-01", "One.", who="Edith")
    S.add_step(tconn, list_id, "W-02", "Two.", who="Edith")
    S.add_item(tconn, hard, colour="🟧", title="New finding", who="Morning audit")
    out = _run(world, settings)
    assert out["proposed"] == 3 and fake.actions() == []                          # nothing ran by itself
    batches = conn.execute("SELECT * FROM agent_proposals").fetchall()
    assert len(batches) == 1 and batches[0]["kind"] == "batch" and out["proposal_id"] == batches[0]["id"]
    items = json.loads(batches[0]["payload"])["items"]
    assert [i["operation"] for i in items] == ["Add internal note", "Add internal note", "Create ticket"]
    assert items[0]["params"]["ticketId"] == numbers["W-01"]
    assert _run(world, settings)["proposed"] == 0                                 # not proposed twice
    # Edith applies the notes and leaves the ticket out
    items[0]["status"], items[0]["result_url"] = "applied", "/apis/calls/77"
    items[1]["status"] = "applied"
    items[2]["status"] = "declined"
    conn.execute("UPDATE agent_proposals SET status = 'applied', payload = ? WHERE id = ?",
                 (json.dumps({"items": items}), batches[0]["id"]))
    out = _run(world, settings)
    assert out["sent"] == 2
    log = A.item_log(tconn, list_id, "W-01")
    assert (log[0]["status"], log[0]["call_id"]) == ("sent", 77)
    assert A.item_log(tconn, hard, "T-06")[0]["status"] == "declined"


# -------------------------------------------------------------------- poll
def test_existing_items_are_matched_by_title_prefix(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    _run(world, settings)
    w01 = fake.add_ticket("[W-1] Fix the front desk printer")                     # W-1 is W-01
    fake.add_ticket("[W-02] Order drives")
    fake.add_ticket("[W-02] Order drives (again)")
    orphan = fake.add_ticket("[W-77] Something nobody listed")
    for n in range(60):                                                           # a second page
        fake.add_ticket(f"Printer jam {n}")
    out = _run(world, settings, poll=True)
    assert out["matched"] == 1 and S.item_row(tconn, list_id, "W-01")["ticket"] == str(w01)
    assert out["duplicates"] == [{"list_id": list_id, "ref": "W-02", "tickets": ["601", "602"]}]
    assert S.item_row(tconn, list_id, "W-02")["ticket"] is None                   # never guessed
    assert [o["ticket"] for o in out["orphans"]] == [str(orphan)]
    flags = A.needs_attention(tconn, [list_id])
    assert [(f["item_ref"], f["reason"]) for f in flags] == [("W-02", "duplicate")]
    pages = [p["page"] for n, p in fake.calls if n == "Customer's tickets"]
    assert pages == [1, 2]
    # W-03 had no ticket at all: none is made (Edith: only new items; older ones go to a manual audit), it's listed
    assert [n for n, _ in fake.actions() if n == "Create ticket"] == []
    assert S.item_row(tconn, list_id, "W-03")["ticket"] is None
    assert {"list_id": list_id, "ref": "W-03"}.items() <= next(u for u in out["unlinked"] if u["ref"] == "W-03").items()
    fake.calls.clear()
    _run(world, settings, poll=True)
    assert [n for n, _ in fake.actions()] == []


def test_a_half_read_ticket_list_makes_no_tickets(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    _run(world, settings)
    fake.refuse = {"Customer's tickets"}
    out = _run(world, settings, poll=True)
    assert out["errors"] and not out["polled"] and fake.actions() == []
    assert S.item_row(tconn, list_id, "W-03")["ticket"] is None


def test_poll_flags_closed_tickets_and_keeps_peoples_comments(world, settings):
    conn, tconn, fake = world
    list_id = _list(tconn)
    numbers = _with_tickets(world, settings, list_id)
    fake.add_ticket("[W-03] Tidy the cables")
    S.add_step(tconn, list_id, "W-01", "Our own note.", who="Edith")
    _run(world, settings)                                                         # our note goes to the ticket
    fake.tickets[numbers["W-01"]]["TicketStatus"] = "Resolved"                    # someone resolved it in Atera
    fake.person_comment(numbers["W-01"], "Toner arrived, swapped it.")
    out = _run(world, settings, poll=True)
    assert out["needs_attention"] == 1
    (flag,) = A.needs_attention(tconn, [list_id])
    assert (flag["item_ref"], flag["reason"], flag["ticket"]) == ("W-01", "ticket_closed", str(numbers["W-01"]))
    comments = A.ticket_comments(tconn, list_id, "W-01")
    assert [(c["author"], c["text"]) for c in comments] == [("Joseph Diaz", "Toner arrived, swapped it.")]
    assert out["comments"] == 1
    fake.calls.clear()
    out = _run(world, settings, poll=True)                                        # nothing new: comments not re-read
    assert out["comments"] == 0
    assert numbers["W-01"] not in [p["ticketId"] for n, p in fake.calls if n == "Ticket comments"]
    S.tick(tconn, list_id, "W-01", who="Edith")                                   # Edith ticks it here too
    _run(world, settings, poll=True)
    assert A.needs_attention(tconn, [list_id]) == []


def test_clean_blanks_secrets_and_contacts():
    text = A.clean("**Call** 509-555-0142, mail bob@example.com, password: hunter2, see [doc](http://x/y) "
                   "token abcdefghijklmnopqrstuvwxyz0123456789")
    assert "509-555" not in text and "bob@" not in text and "hunter2" not in text and "0123456789" not in text
    assert text.startswith("Call [phone]") and "see doc" in text
