"""Calendar API routes, enabled only for profiles with the calendar module."""
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.repositories import calendar as cal

router = APIRouter()


def _to_frontend(event: dict) -> dict:
    return {
        "id": event["id"],
        "title": event["title"],
        "date": event["date"],
        "start": event["start_time"],
        "end": event["end_time"],
        "note": event.get("note", ""),
        "remind_minutes": event.get("remind_minutes", 0),
        "revision": event["revision"],
    }


def _from_frontend(data: dict) -> dict:
    return {
        "title": data.get("title", ""),
        "date": data.get("date", ""),
        "start_time": data.get("start", data.get("start_time", "")),
        "end_time": data.get("end", data.get("end_time", "")),
        "note": data.get("note", ""),
        "remind_minutes": data.get("remind_minutes", 0),
    }


@router.get("/api/events")
async def get_events(
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    week: Optional[str] = Query(default=None),
    days: int = Query(default=7),
    db: AsyncSession = Depends(get_db),
):
    try:
        if start_date or end_date:
            today = date.today()
            start = date.fromisoformat(start_date) if start_date else today
            end = date.fromisoformat(end_date) if end_date else start + timedelta(days=30)
        elif week:
            if not 1 <= days <= 42:
                raise cal.CalendarError("Khoảng thời gian không hợp lệ.")
            start = date.fromisoformat(week)
            end = start + timedelta(days=days - 1)
        else:
            start = date.today()
            end = start + timedelta(days=30)

        if end < start:
            raise cal.CalendarError("end_date phải lớn hơn hoặc bằng start_date.")
        events = await cal.list_events(db, start.isoformat(), end.isoformat(), device_id=None)
        return {"events": [_to_frontend(event) for event in events]}
    except ValueError:
        raise HTTPException(400, detail="Định dạng ngày không hợp lệ (cần YYYY-MM-DD).")
    except cal.CalendarError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("/api/events")
async def create_event(data: dict = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        event = await cal.create_event(db, _from_frontend(data), device_id=None)
        return _to_frontend(event)
    except cal.CalendarConflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except cal.CalendarError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.put("/api/events/{event_id}")
async def update_event(event_id: str, data: dict = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        revision = data.pop("revision", 1)
        event = await cal.update_event(
            db, event_id, _from_frontend(data), revision, device_id=None,
        )
        return _to_frontend(event)
    except cal.CalendarConflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except cal.CalendarError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.delete("/api/events/{event_id}")
async def delete_event(event_id: str, data: dict = Body(...), db: AsyncSession = Depends(get_db)):
    try:
        await cal.delete_event(db, event_id, data.get("revision", 1), device_id=None)
        return {"status": "ok"}
    except cal.CalendarConflict as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except cal.CalendarError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.get("/api/agenda")
async def get_agenda(db: AsyncSession = Depends(get_db)):
    today = datetime.now().strftime("%Y-%m-%d")
    upcoming_date = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
    events = await cal.list_events(db, today, upcoming_date, device_id=None)
    formatted = [_to_frontend(event) for event in events]
    return {
        "today": [event for event in formatted if event["date"] == today],
        "upcoming": formatted,
    }
