"""The Tasklists page and its API (docs/plans/tasklists.md, MN-25): every list a person can see, the roll-up of open
items across them, one list with its sections and items, and changes to one item at a time.

The lists live in tasks.db (tasklists_store). A list with a live file is seen by whoever can see that file and
changed by whoever may change it (the same folder permissions as Files); a list without one only by its maker.
Every change is an operation on one item, applied to its newest text (tasklists_store.change), so two people or a
person and an agent never overwrite each other; a replace of text that is out of date answers 409 with the item.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from mnemerynne import db, fs, tasklists as T, tasklists_files, tasklists_store as S
from mnemerynne.ingest import markdown
from mnemerynne.web.deps import api_user, get_db, get_settings, is_admin, page_user

router = APIRouter()
MAX_TEXT = 4000


@contextmanager
def _tasks(conn: sqlite3.Connection):
    """tasks.db for this request (a lent connection; core's own before tasks.db exists)."""
    with db.lend(conn, S.FEATURE, "task_lists") as t:
        yield t


def _refuse(exc: S.StoreError) -> HTTPException:
    if isinstance(exc, S.Stale):
        return HTTPException(409, {"message": str(exc), "item": exc.item})
    return HTTPException(exc.status, str(exc))


def _who(user) -> str:
    """A person's stamp name: their display name, else their username."""
    keys = user.keys() if hasattr(user, "keys") else user
    name = (user["display_name"] if "display_name" in keys else "") or user["username"]
    return "".join(ch for ch in name if ch not in "()*[]\r\n").strip() or user["username"]


def visible_lists(conn, t, user_id: int) -> list[sqlite3.Row]:
    access = fs.Access.of(conn, user_id)
    found = []
    for row in t.execute("SELECT * FROM task_lists WHERE kind NOT IN ('complete', 'changelog') ORDER BY kind, title"):
        if row["file_id"] is None:                       # (an old COMPLETE / CHANGELOG file is kept read-only, not shown)
            if row["created_by"] == user_id:
                found.append(row)
            continue
        file = conn.execute("SELECT id, collection_id, folder_id, claude_hidden FROM files WHERE id = ? AND "
                            "deleted_at IS NULL", (row["file_id"],)).fetchone()
        if file is not None and access.can_reach_file(file):
            found.append(row)
    return found


def _list_for(conn, t, user_id: int, list_id: int, *, write: bool = False) -> sqlite3.Row:
    rows = {r["id"]: r for r in visible_lists(conn, t, user_id)}
    row = rows.get(list_id)
    if row is None:
        raise HTTPException(404, "There's no such list.")
    if write and not _can_change(conn, user_id, row):
        raise HTTPException(403, "You can see this list but not change it.")
    return row


def _can_change(conn, user_id: int, row) -> bool:
    if row["file_id"] is None:
        return row["created_by"] == user_id
    file = conn.execute("SELECT * FROM files WHERE id = ? AND deleted_at IS NULL", (row["file_id"],)).fetchone()
    return file is not None and fs.Access.of(conn, user_id).can_write_file(file)


def _item_out(row, *, html: bool = True) -> dict:
    out = S.item_dict(row)
    if html:
        out["html"] = markdown.render_html(row["markdown"], tasks=False)     # boxes are drawn by the page itself
    return out


# ------------------------------------------------------------------- page
@router.get("/tasklists", response_class=HTMLResponse)
def tasklists_page(request: Request, user=Depends(page_user), conn: sqlite3.Connection = Depends(get_db)):
    return request.app.state.templates.TemplateResponse(request, "tasklists.html", {
        "user": user, "is_admin": is_admin(request, conn, user), "active": "tasklists",
        "colours": T.OPEN_BOXES, "criticality": T.CRITICALITY})


# ------------------------------------------------------------------- read
@router.get("/api/tasklists")
def lists(user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """Every list the person can see, with open items per colour."""
    with _tasks(conn) as t:
        out = []
        for row in visible_lists(conn, t, user["id"]):
            counts = dict(t.execute("SELECT colour, count(*) FROM task_items WHERE list_id = ? AND done = 0 "
                                    "GROUP BY colour", (row["id"],)).fetchall())
            waiting = t.execute("SELECT count(*) FROM task_items WHERE list_id = ? AND done = 0 AND waiting IS NOT NULL",
                                (row["id"],)).fetchone()[0]
            group = None                                    # the folder its live file sits in (Task Lists, Software …)
            if row["file_id"] is not None:
                found = conn.execute("SELECT d.name FROM files f JOIN folders d ON d.id = f.folder_id WHERE f.id = ?",
                                     (row["file_id"],)).fetchone()
                group = found["name"] if found else None
            out.append({"id": row["id"], "title": row["title"], "kind": row["kind"], "prefix": row["prefix"],
                        "group": group or "My lists", "health_count": len(S.health(t, row["id"])),
                        "next_free": f"{row['prefix']}-{row['next_number']:0{row['number_width']}d}" if row["prefix"]
                        else None, "file_id": row["file_id"], "open": counts, "waiting": waiting,
                        "atera": row["atera"], "can_change": _can_change(conn, user["id"], row),
                        "revision": row["revision"]})
    return {"lists": out}


@router.get("/api/tasklists/open")
def open_items(colour: list[str] = Query(default=[]), criticality: list[str] = Query(default=[]),
               owner: str | None = None, waiting: bool | None = None, text: str | None = None,
               list_id: list[int] = Query(default=[]), user=Depends(api_user),
               conn: sqlite3.Connection = Depends(get_db)):
    """The roll-up: open items across the person's lists, today first, with the filters the page offers."""
    with _tasks(conn) as t:
        ids = [r["id"] for r in visible_lists(conn, t, user["id"]) if not list_id or r["id"] in list_id]
        rows = S.open_items(t, ids, colours=tuple(colour), criticality=tuple(criticality), owner=owner,
                            waiting=waiting, text=text)
        items = []
        for row in rows:
            item = _item_out(row, html=False)
            item["list_title"], item["claimed_by"], item["claim_ends"] = row["list_title"], row["claimed_by"], row["claim_ends"]
            items.append(item)
    return {"items": items}


@router.get("/api/tasklists/{list_id}")
def one_list(list_id: int, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """A list as the page draws it: its sections in order (heading, the text under it as HTML) and their items."""
    with _tasks(conn) as t:
        row = _list_for(conn, t, user["id"], list_id)
        sections = []
        for s in t.execute("SELECT * FROM task_sections WHERE list_id = ? ORDER BY position", (list_id,)):
            items = t.execute("SELECT i.*, c.agent AS claimed_by, c.expires_at AS claim_ends FROM task_items i"
                              " LEFT JOIN task_claims c ON c.item_id = i.id AND c.expires_at > ?"
                              " WHERE i.section_id = ? ORDER BY i.position", (S.now_utc(), s["id"])).fetchall()
            pre = s["pre"] if s["pre_lines"] else ""
            sections.append({"id": s["id"], "heading": s["heading"], "colour": s["colour"],
                             "pre_html": markdown.render_html(pre) if pre.strip() else "",
                             "items": [{**_item_out(i), "claimed_by": i["claimed_by"], "claim_ends": i["claim_ends"]}
                                       for i in items]})
        return {"id": row["id"], "title": row["title"], "kind": row["kind"], "prefix": row["prefix"],
                "revision": row["revision"], "can_change": _can_change(conn, user["id"], row),
                "front": row["front"] or "", "sections": sections}


@router.get("/api/tasklists/{list_id}/export", response_class=PlainTextResponse)
def export(list_id: int, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """The list's .mtl.md text, as it is now (Source mode, Export)."""
    with _tasks(conn) as t:
        _list_for(conn, t, user["id"], list_id)
        return PlainTextResponse(S.export(t, list_id), media_type="text/markdown; charset=utf-8")


@router.get("/api/tasklists/{list_id}/events")
def list_events(list_id: int, ref: str | None = None, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """The list's changes, newest first (the CHANGELOG view), or one item's."""
    with _tasks(conn) as t:
        _list_for(conn, t, user["id"], list_id)
        return {"events": [{k: e[k] for k in ("id", "item_ref", "at", "who", "via", "op", "summary", "undone_by")}
                           for e in S.events(t, list_id, ref)]}


# ----------------------------------------------------------------- change
class StepBody(BaseModel):
    text: str = Field(..., min_length=1, max_length=MAX_TEXT)


class TickBody(BaseModel):
    closing_step: str | None = Field(None, max_length=MAX_TEXT)
    override: str | None = Field(None, max_length=300)


class ColourBody(BaseModel):
    colour: str = Field(..., max_length=4)
    override: str | None = Field(None, max_length=300)


class FieldBody(BaseModel):
    key: str = Field(..., max_length=40)
    value: str | None = Field(None, max_length=500)


class TitleBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    revision: int | None = None
    override: str | None = Field(None, max_length=300)


class NewItemBody(BaseModel):
    colour: str = Field("⬜", max_length=4)
    title: str = Field(..., min_length=1, max_length=300)
    description: str = Field("", max_length=MAX_TEXT)
    fields: dict[str, str] = Field(default_factory=dict)


def _change(conn, user, list_id: int, fn, settings):
    """One change, then the list's live file written through (tasklists_files)."""
    with _tasks(conn) as t:
        _list_for(conn, t, user["id"], list_id, write=True)
        try:
            item = fn(t)
        except S.StoreError as exc:
            raise _refuse(exc) from None
        tasklists_files.write_quietly(conn, settings, t, list_id, actor_id=user["id"],
                                      summary=f"{item['ref']} changed ({_who(user)})")
        return {"item": _with_claim(t, _item_out(item))}


def _with_claim(t, item: dict) -> dict:
    """The item's live claim, as the list view shows it (🔒 who, until when)."""
    holder = S.claim_holder(t, item["id"])
    item["claimed_by"], item["claim_ends"] = (holder["agent"], holder["expires_at"]) if holder else (None, None)
    return item


@router.post("/api/tasklists/{list_id}/items/{ref}/step")
def add_step(list_id: int, ref: str, body: StepBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.add_step(t, list_id, ref, body.text, who=_who(user),
                                                              user_id=user["id"]))


@router.post("/api/tasklists/{list_id}/items/{ref}/tick")
def tick(list_id: int, ref: str, body: TickBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.tick(t, list_id, ref, who=_who(user), user_id=user["id"],
                                                          closing_step=body.closing_step, override=body.override))


@router.post("/api/tasklists/{list_id}/items/{ref}/reopen")
def reopen(list_id: int, ref: str, body: TickBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.reopen(t, list_id, ref, who=_who(user), user_id=user["id"],
                                                            override=body.override))


@router.post("/api/tasklists/{list_id}/items/{ref}/colour")
def recolour(list_id: int, ref: str, body: ColourBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.recolour(t, list_id, ref, body.colour, who=_who(user),
                                                              user_id=user["id"], override=body.override))


@router.post("/api/tasklists/{list_id}/items/{ref}/field")
def set_field(list_id: int, ref: str, body: FieldBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.set_field(t, list_id, ref, body.key, body.value, who=_who(user),
                                                               user_id=user["id"]))


@router.post("/api/tasklists/{list_id}/items/{ref}/title")
def set_title(list_id: int, ref: str, body: TitleBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.set_title(t, list_id, ref, body.title, who=_who(user),
                                                               user_id=user["id"], revision=body.revision,
                                                               override=body.override))


@router.post("/api/tasklists/{list_id}/items")
def add_item(list_id: int, body: NewItemBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.add_item(t, list_id, colour=body.colour, title=body.title,
                                                              description=body.description, fields=body.fields,
                                                              who=_who(user), user_id=user["id"]))


@router.post("/api/tasklists/{list_id}/events/{event_id}/undo")
def undo(list_id: int, event_id: int, user=Depends(api_user), conn=Depends(get_db),
         settings=Depends(get_settings)):
    with _tasks(conn) as t:
        _list_for(conn, t, user["id"], list_id, write=True)
        ev = t.execute("SELECT list_id FROM task_events WHERE id = ?", (event_id,)).fetchone()
        if ev is None or ev["list_id"] != list_id:
            raise HTTPException(404, "There's no such change in this list.")
        try:
            result = S.undo(t, event_id, who=_who(user), user_id=user["id"])
        except S.StoreError as exc:
            raise _refuse(exc) from None
        tasklists_files.write_quietly(conn, settings, t, list_id, actor_id=user["id"], summary=f"undo ({_who(user)})")
        if result.get("removed"):
            return {"result": result}
        return {"result": result, "item": _with_claim(t, _item_out(result))}


class SourceBody(BaseModel):
    base: str = Field(..., max_length=2_000_000)        # the text the editor loaded
    text: str = Field(..., max_length=2_000_000)        # the text it saves


@router.put("/api/tasklists/{list_id}/source")
def save_source(list_id: int, body: SourceBody, user=Depends(api_user), conn=Depends(get_db),
                settings=Depends(get_settings)):
    """Source mode's Save: merged item by item (tasklists_store.apply_source); `conflicts` says what wasn't saved."""
    with _tasks(conn) as t:
        _list_for(conn, t, user["id"], list_id, write=True)
        try:
            out = S.apply_source(t, list_id, body.base, body.text, who=_who(user), user_id=user["id"])
        except S.StoreError as exc:
            raise _refuse(exc) from None
        tasklists_files.write_quietly(conn, settings, t, list_id, actor_id=user["id"],
                                      summary=f"saved as text ({_who(user)})")
        out["text"] = S.export(t, list_id)
        return out


class MoveBody(BaseModel):
    section_id: int
    position: int = Field(..., ge=0, le=10_000)
    override: str | None = Field(None, max_length=300)


@router.post("/api/tasklists/{list_id}/items/{ref}/move")
def move(list_id: int, ref: str, body: MoveBody, user=Depends(api_user), conn=Depends(get_db),
         settings=Depends(get_settings)):
    """Drag and drop within the list (into another colour's section: that colour)."""
    return _change(conn, user, list_id, settings=settings, fn=lambda t: S.move_item(
        t, list_id, ref, body.section_id, body.position, who=_who(user), user_id=user["id"], override=body.override))


class RenameListBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=S.MAX_LIST_TITLE)
    rename_file: bool = False                           # also rename its live file to "<title>.mtl.md"


def rename_list_file(conn, user_id: int, file_id: int | None, title: str) -> str | None:
    """Rename a list's live file to "<title>.mtl.md" (Files' own rename, so its permissions and the share's disk
    name follow). Returns the new name, or None when there's no file or it already has that name."""
    if file_id is None:
        return None
    name = f"{title}.mtl.md"
    row = conn.execute("SELECT display_name FROM files WHERE id = ? AND deleted_at IS NULL", (file_id,)).fetchone()
    if row is None or row["display_name"] == name:
        return None
    return fs.rename(conn, fs.Access.of(conn, user_id), fs.Item("file", file_id), name)


@router.patch("/api/tasklists/{list_id}")
def rename_list(list_id: int, body: RenameListBody, user=Depends(api_user), conn=Depends(get_db),
                settings=Depends(get_settings)):
    """Rename a list (its title and the "# " heading in its file); `rename_file` renames its live file too.
    The file goes first, so a name that's taken there changes nothing."""
    try:
        title = S.clean_list_title(body.title)
    except S.StoreError as exc:
        raise _refuse(exc) from None
    with _tasks(conn) as t:
        row = _list_for(conn, t, user["id"], list_id, write=True)
        file_name = None
        if body.rename_file:
            try:
                file_name = rename_list_file(conn, user["id"], row["file_id"], title)
            except fs.FsError as exc:
                raise HTTPException(getattr(exc, "status", 409), str(exc)) from None
        try:
            out = S.rename_list(t, list_id, title, who=_who(user), user_id=user["id"])
        except S.StoreError as exc:
            raise _refuse(exc) from None
        tasklists_files.write_quietly(conn, settings, t, list_id, actor_id=user["id"],
                                      summary=f"list renamed ({_who(user)})")
        return {**out, "file_name": file_name}


class AteraBody(BaseModel):
    mode: str = Field(..., max_length=10)                   # off / propose / auto


@router.post("/api/tasklists/{list_id}/atera")
def set_list_atera(list_id: int, body: AteraBody, request: Request, user=Depends(api_user), conn=Depends(get_db)):
    """Switch a list's Atera sync (MN-25 follow-up: until now only SQL could). Mnemerynne admins only."""
    if not is_admin(request, conn, user):
        raise HTTPException(403, "Only Mnemerynne's admins can switch a list's Atera sync.")
    with _tasks(conn) as t:
        _list_for(conn, t, user["id"], list_id, write=True)
        try:
            return S.set_atera(t, list_id, body.mode, who=_who(user), user_id=user["id"])
        except S.StoreError as exc:
            raise _refuse(exc) from None


@router.get("/api/tasklists/{list_id}/health")
def list_health(list_id: int, user=Depends(api_user), conn=Depends(get_db)):
    with _tasks(conn) as t:
        _list_for(conn, t, user["id"], list_id)
        return {"health": S.health(t, list_id)}


class NewListBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    prefix: str = Field(..., pattern=r"^[A-Z][A-Z0-9]{0,7}$")
    folder_id: int | None = None                        # where its live file goes (None: no file, yours only)
    collection_id: int | None = None


@router.post("/api/tasklists")
def new_list(body: NewListBody, user=Depends(api_user), conn=Depends(get_db), settings=Depends(get_settings)):
    """A new, empty list (Edith's layout), with a live file in a folder the person may change, or none."""
    import io
    from mnemerynne.ingest import store
    text = S.new_list_text(body.title, body.prefix)
    file_id = folder_id = None
    with _tasks(conn) as t:                               # before any file is made: a taken prefix leaves nothing
        if t.execute("SELECT 1 FROM task_lists WHERE prefix = ? AND kind = 'list'", (body.prefix,)).fetchone():
            raise HTTPException(409, f"There's already a list with the prefix {body.prefix}-.")
    if body.collection_id is not None:
        if not fs.Access.of(conn, user["id"]).can_write(body.collection_id, body.folder_id):
            raise HTTPException(403, "You can't add files there.")
        received = store.receive(io.BytesIO(text.encode("utf-8")), f"{body.title}.mtl.md", settings)
        file_id = store.add_file(conn, settings, received, body.collection_id, user["id"], folder_id=body.folder_id)[0]
        folder_id = body.folder_id
    with _tasks(conn) as t:
        if t.execute("SELECT 1 FROM task_lists WHERE prefix = ? AND kind = 'list'", (body.prefix,)).fetchone():
            raise HTTPException(409, f"There's already a list with the prefix {body.prefix}-.")
        list_id = S.import_text(t, text, title=body.title, file_id=file_id, folder_id=folder_id, user_id=user["id"],
                                who=_who(user))
    return {"id": list_id, "file_id": file_id}
