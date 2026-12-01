"""Hit lists on the web (docs/plans/tasklists.md §3.8, MN-25): the person's own plan for a day, drawn at the top of
the Tasklists page. Only ever the signed-in person's own hit lists; a row ticks itself, or its items tick through
the task list API (web/tasklists.py)."""

from __future__ import annotations

import re
import sqlite3

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from mnemerynne import hitlists as H, tasklists_files, tasklists_store as S
from mnemerynne.ingest import markdown
from mnemerynne.web.deps import api_user, get_db, get_settings
from mnemerynne.web.tasklists import _tasks

router = APIRouter()
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _day(day: str | None) -> str:
    if day is None or day == "today":
        return S.today_in("America/Los_Angeles")
    if not _DAY.match(day):
        raise HTTPException(400, "A day is written yyyy-mm-dd.")
    return day


@router.get("/api/hitlist")
def hit_list(day: str | None = None, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """The person's hit list for a day (today by default), with each row's items' live state and the counts."""
    day = _day(day)
    with _tasks(conn) as t:
        head = H.get(t, user["id"], day)
        if head is None:
            return {"day": day, "exists": False, "groups": [], "counts": {"open": 0, "done": 0, "red": 0}}
        state = H.view(t, head["id"])
    for group in state["groups"]:
        group["before_html"] = markdown.render_html(group["before"]) if group["before"] else ""
        group["after_html"] = markdown.render_html(group["after"]) if group["after"] else ""
        for row in group["rows"]:
            row["what_html"] = markdown.render_html(row["what"])
            row["how_html"] = markdown.render_html(row["how"]) if row["how"] else ""
    state["intro_html"] = markdown.render_html(state["intro"]) if state["intro"] else ""
    return {"exists": True, **state}


class RowBody(BaseModel):
    what: str = Field(..., min_length=1, max_length=2000)
    time: str = Field("", max_length=40)
    how: str = Field("", max_length=2000)
    group: str = Field("", max_length=120)
    day: str | None = None


class RowChange(BaseModel):
    done: bool | None = None
    time: str | None = Field(None, max_length=40)
    how: str | None = Field(None, max_length=2000)
    what: str | None = Field(None, max_length=2000)
    position: int | None = Field(None, ge=0, le=500)


@router.post("/api/hitlist/rows")
def add_row(body: RowBody, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db),
            settings=Depends(get_settings)):
    day = _day(body.day)
    with _tasks(conn) as t:
        try:
            row_id = H.add_row(t, user["id"], day, body.what, time=body.time, how=body.how, group=body.group)
        except H.HitListError as exc:
            raise HTTPException(400, str(exc)) from None
        tasklists_files.write_hit_list_quietly(conn, settings, t, H.get(t, user["id"], day)["id"],
                                               actor_id=user["id"], summary="row added")
        return {"id": row_id}


@router.patch("/api/hitlist/rows/{row_id}")
def change_row(row_id: int, body: RowChange, user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db),
               settings=Depends(get_settings)):
    with _tasks(conn) as t:
        try:
            H.update_row(t, user["id"], row_id, done=body.done, time=body.time, how=body.how, what=body.what,
                         position=body.position)
        except H.HitListError as exc:
            raise HTTPException(404 if "no such" in str(exc) else 400, str(exc)) from None
        hit = t.execute("SELECT g.hit_list_id FROM hit_list_rows r JOIN hit_list_groups g ON g.id = r.group_id"
                        " WHERE r.id = ?", (row_id,)).fetchone()
        tasklists_files.write_hit_list_quietly(conn, settings, t, hit["hit_list_id"], actor_id=user["id"],
                                               summary="row changed")
    return {"status": "saved"}


@router.get("/api/hitlist/count")
def open_count(user=Depends(api_user), conn: sqlite3.Connection = Depends(get_db)):
    """Today's open rows: the flower menu's badge."""
    with _tasks(conn) as t:
        return {"open": H.open_count(t, user["id"], S.today_in("America/Los_Angeles"))}
