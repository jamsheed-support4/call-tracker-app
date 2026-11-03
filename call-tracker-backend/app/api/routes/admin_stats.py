from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import models
from app.api.deps import get_db, require_admin, require_uuid
from app.core.constants import IST, is_missed_sql
from app.schemas.stats import DailyCount, StatsSummary, TopCaller
from app.services import missed_callbacks

router = APIRouter()


@router.get("/admin/stats")
def stats(db: Session = Depends(get_db),admin: models.User = Depends(require_admin)):
    rows = (
        db.query(
            models.Call.user_id,
            func.count(models.Call.id).label("total_calls"),
            func.coalesce(func.sum(models.Call.duration_sec), 0).label("total_seconds"),
        )
        .group_by(models.Call.user_id)
        .all()
    )
    return [
        {
            "user_id": r.user_id,
            "total_calls": r.total_calls,
            "total_minutes": round(r.total_seconds / 60, 1),
        }
        for r in rows
    ]


TREND_DAYS = 14


# Dashboard-wide stats. All aggregation happens in SQL; only ~14 small rows come back.
@router.get("/admin/stats/summary", response_model=StatsSummary)
def stats_summary(db: Session = Depends(get_db), admin: models.User = Depends(require_admin)):
    Call = models.Call

    totals = db.query(
        func.count(Call.id).label("total"),
        func.count(Call.id).filter(is_missed_sql(Call.direction)).label("missed"),
        func.avg(Call.duration_sec).filter(Call.duration_sec > 0).label("avg_duration"),
    ).one()
    total = totals.total or 0
    missed = totals.missed or 0

    top = (
        db.query(Call.user_id, models.User.name, func.count(Call.id).label("call_count"))
        .join(models.User, models.User.id == Call.user_id)
        .group_by(Call.user_id, models.User.name)
        .order_by(func.count(Call.id).desc(), models.User.name)
        .first()
    )

    # Bucket by the calendar day in India time, so days match what the admin sees.
    today = datetime.now(IST).date()
    first_day = today - timedelta(days=TREND_DAYS - 1)
    since = datetime(first_day.year, first_day.month, first_day.day, tzinfo=IST)
    ist_day = func.date(func.timezone("Asia/Kolkata", Call.started_at))
    rows = (
        db.query(ist_day.label("day"), func.count(Call.id).label("count"))
        .filter(Call.started_at >= since)
        .group_by(ist_day)
        .all()
    )
    by_day = {r.day: r.count for r in rows}
    daily = [
        DailyCount(date=d.isoformat(), count=by_day.get(d, 0))
        for d in (first_day + timedelta(days=i) for i in range(TREND_DAYS))
    ]

    return StatsSummary(
        total_calls=total,
        top_caller=TopCaller(user_id=top.user_id, name=top.name, call_count=top.call_count) if top else None,
        avg_duration_seconds=round(float(totals.avg_duration or 0), 1),
        missed_calls=missed,
        missed_call_rate=round(missed / total, 4) if total else 0.0,
        daily_counts=daily,
    )


MISSED_CALLBACK_DEFAULT_DAYS = 30
MISSED_CALLBACK_CASE_LIMIT = 200  # newest cases returned with their timelines


# Missed-call callback report (rules in missed_callbacks.py). Computed on request
# from the calls table. from/to filter on each case's FIRST missed call; calls up
# to 24h either side are also read so cases at the edges group and resolve correctly.
@router.get("/admin/stats/missed-callbacks")
def missed_callbacks_report(
    from_: Optional[datetime] = Query(default=None, alias="from"),
    to: Optional[datetime] = None,
    agent_id: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: models.User = Depends(require_admin),
):
    now = datetime.now(timezone.utc)
    # Naive times are India time, as in the calls list filters.
    if to is not None and to.tzinfo is None:
        to = to.replace(tzinfo=IST)
    if from_ is not None and from_.tzinfo is None:
        from_ = from_.replace(tzinfo=IST)
    to = to or now
    from_ = from_ or to - timedelta(days=MISSED_CALLBACK_DEFAULT_DAYS)
    if from_ > to:
        raise HTTPException(status_code=400, detail="'from' must be before 'to'")

    # The waiting list ignores from/to: it is every case still open now, so the
    # query also covers the last 24h (plus the 24h before, which can hold the
    # first miss of a case those calls belong to).
    window = missed_callbacks.CASE_WINDOW
    Call = models.Call
    q = db.query(
        Call.id, Call.user_id, Call.phone_number, Call.contact_name,
        Call.direction, Call.started_at, Call.duration_sec,
    ).filter(
        Call.phone_number.isnot(None),
        Call.started_at >= min(from_, now - window) - window,
        Call.started_at <= max(to + window, now),
    )
    if agent_id:
        q = q.filter(Call.user_id == require_uuid(agent_id, "agent_id"))
    # Times go out in India time, like the calls list. Converting the instant's
    # zone changes no comparison the case logic makes.
    rows = [
        missed_callbacks.CallRow(**{**r._asdict(), "started_at": r.started_at.astimezone(IST)})
        for r in q.all()
    ]

    all_cases = missed_callbacks.build_cases(rows, now)
    cases = [c for c in all_cases if from_ <= c.first_missed_at <= to]
    waiting = [c for c in all_cases if c.status == "waiting"]  # all under 24h old
    user_ids = {c.user_id for c in cases + waiting}
    names = dict(
        db.query(models.User.id, models.User.name).filter(models.User.id.in_(user_ids)).all()
    ) if user_ids else {}
    report = missed_callbacks.summarise(cases, names, now)
    report["waiting"] = missed_callbacks.waiting_list(waiting, names, now)
    report.update(missed_callbacks.case_list(cases, names, MISSED_CALLBACK_CASE_LIMIT))
    return report
