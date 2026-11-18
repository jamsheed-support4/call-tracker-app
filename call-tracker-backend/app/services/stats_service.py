"""Dashboard stats: per-agent totals (/admin/stats), the summary card and its
14-day trend (/admin/stats/summary), and the missed-call callback report
(/admin/stats/missed-callbacks).

Takes a DB session and plain values (dates as datetime, ids as UUID), never
FastAPI types. Failures are raised as app.services.errors exceptions; the
routes map them to HTTP.

Every function works for any date range and any agent, so a daily report or
an insights job can call them directly. Ranges are [since, until): since is
inclusive, until exclusive, so back-to-back days never count a call twice.
Naive datetimes are India time, as in the calls list filters. None means
"no limit" (or "all agents").

Nothing after `now` (default: the current time) is ever counted: a phone with
a wrong clock can store calls dated in the future, and those stay out of every
figure until their time comes. Stored data is not changed.
"""
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Query, Session

from app import models
from app.core.constants import (
    CHANNEL_WHATSAPP, CHANNELS, IST, as_ist, is_missed_sql, is_unanswered_sql, talk_seconds_sql,
)
from app.services import missed_callbacks
from app.services.errors import ValidationFailed

# Days in the dashboard's trend chart, today included.
TREND_DAYS = 14

MISSED_CALLBACK_DEFAULT_DAYS = 30
MISSED_CALLBACK_CASE_LIMIT = 200  # newest cases returned with their timelines
FROM_AFTER_TO = "'from' must be before 'to'"
FROM_IN_FUTURE = "'from' cannot be in the future"


# ---------- IST days ----------

def ist_today(now: Optional[datetime] = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(IST).date()


def ist_day_start(day: date) -> datetime:
    """Midnight India time at the start of `day` (18:30 UTC the day before)."""
    return datetime(day.year, day.month, day.day, tzinfo=IST)


def ist_day_range(day: date) -> tuple[datetime, datetime]:
    """[since, until) covering one India-time calendar day."""
    return ist_day_start(day), ist_day_start(day + timedelta(days=1))


def _scoped(
    q: Query,
    since: Optional[datetime],
    until: Optional[datetime],
    agent_id: Optional[uuid.UUID],
    now: Optional[datetime],
) -> Query:
    Call = models.Call
    if since is not None:
        q = q.filter(Call.started_at >= as_ist(since))
    if until is not None:
        q = q.filter(Call.started_at < as_ist(until))
    q = q.filter(Call.started_at <= (now or datetime.now(timezone.utc)))  # never the future
    if agent_id is not None:
        q = q.filter(Call.user_id == str(agent_id))
    return q


# ---------- per channel ----------

@dataclass
class ChannelTotals:
    total_calls: int = 0
    total_minutes: float = 0.0   # talk time; missed/rejected/blocked add 0
    missed_calls: int = 0        # missed or rejected
    unanswered_calls: int = 0    # outgoing with 0 s (is_unanswered); still in total_calls


def _channel_rows(q: Query, *group_by) -> Query:
    """q (selecting from calls) with, per group_by + channel: calls, talk
    seconds, missed calls and unanswered calls."""
    Call = models.Call
    talk = talk_seconds_sql(Call.direction, Call.duration_sec)
    return q.add_columns(
        Call.channel.label("channel"),
        func.count(Call.id).label("calls"),
        func.coalesce(func.sum(talk), 0).label("seconds"),
        func.count(Call.id).filter(is_missed_sql(Call.direction)).label("missed"),
        func.count(Call.id).filter(is_unanswered_sql(Call.direction, Call.duration_sec)).label("unanswered"),
    ).group_by(*group_by, Call.channel)


def _by_channel(rows) -> dict[str, ChannelTotals]:
    """{"phone": ChannelTotals, "whatsapp": ChannelTotals} from _channel_rows
    rows; a channel without calls is all zeros."""
    out = {}
    for channel in CHANNELS:
        mine = [r for r in rows if r.channel == channel]
        out[channel] = ChannelTotals(
            total_calls=sum(r.calls for r in mine),
            total_minutes=round(sum(r.seconds for r in mine) / 60, 1),
            missed_calls=sum(r.missed for r in mine),
            unanswered_calls=sum(r.unanswered for r in mine),
        )
    return out


# ---------- /admin/stats ----------

def agent_totals(
    db: Session,
    *,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    agent_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> list[dict]:
    """Calls, talk time and unanswered calls per agent (only agents with calls
    in range), in total and by_channel ({"phone": ..., "whatsapp": ...}, each
    with total_calls, total_minutes, missed_calls, unanswered_calls). Missed,
    rejected and blocked calls add 0 seconds."""
    Call = models.Call
    rows = _channel_rows(_scoped(db.query(Call.user_id), since, until, agent_id, now), Call.user_id).all()
    per_user: dict[str, list] = {}
    for r in rows:
        per_user.setdefault(r.user_id, []).append(r)
    return [
        {
            "user_id": user_id,
            "total_calls": sum(r.calls for r in mine),
            "total_minutes": round(sum(r.seconds for r in mine) / 60, 1),
            "unanswered_calls": sum(r.unanswered for r in mine),
            "by_channel": {ch: vars(t) for ch, t in _by_channel(mine).items()},
        }
        for user_id, mine in per_user.items()
    ]


# ---------- /admin/stats/summary ----------

@dataclass
class TopCaller:
    user_id: str
    name: str
    call_count: int


@dataclass
class CallTotals:
    total_calls: int
    top_caller: Optional[TopCaller]  # None when there are no calls
    avg_duration_seconds: float      # over calls with talk time > 0; 0 if none
    missed_calls: int
    missed_call_rate: float          # fraction 0..1 (missed ÷ total); 0 if no calls
    unanswered_calls: int            # outgoing with 0 s; not part of missed_calls
    by_channel: dict[str, ChannelTotals]  # "phone" / "whatsapp"


@dataclass
class DailyCount:
    date: str  # YYYY-MM-DD, India time
    count: int


@dataclass
class Summary(CallTotals):
    daily_counts: list[DailyCount]  # oldest first


def call_totals(
    db: Session,
    *,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    agent_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> CallTotals:
    """Headline numbers for the calls in range. All aggregation is in SQL.

    avg_duration_seconds averages talk time over the calls that have some
    (talk time > 0), not over all calls. Missed, rejected and blocked calls
    have none, whatever duration they store."""
    Call = models.Call
    talk = talk_seconds_sql(Call.direction, Call.duration_sec)
    totals = _scoped(db.query(
        func.count(Call.id).label("total"),
        func.count(Call.id).filter(is_missed_sql(Call.direction)).label("missed"),
        func.avg(talk).filter(talk > 0).label("avg_duration"),
        func.count(Call.id).filter(is_unanswered_sql(Call.direction, Call.duration_sec)).label("unanswered"),
    ), since, until, agent_id, now).one()
    total = totals.total or 0
    missed = totals.missed or 0
    by_channel = _by_channel(_channel_rows(
        _scoped(db.query().select_from(Call), since, until, agent_id, now)).all())

    top = (
        _scoped(
            db.query(Call.user_id, models.User.name, func.count(Call.id).label("call_count"))
            .join(models.User, models.User.id == Call.user_id),
            since, until, agent_id, now,
        )
        .group_by(Call.user_id, models.User.name)
        # Ties: by name, then by agent id, so the same data always gives the same answer.
        .order_by(func.count(Call.id).desc(), models.User.name, Call.user_id)
        .first()
    )

    return CallTotals(
        total_calls=total,
        top_caller=TopCaller(user_id=top.user_id, name=top.name, call_count=top.call_count) if top else None,
        avg_duration_seconds=round(float(totals.avg_duration or 0), 1),
        missed_calls=missed,
        missed_call_rate=round(missed / total, 4) if total else 0.0,
        unanswered_calls=totals.unanswered or 0,
        by_channel=by_channel,
    )


def daily_counts(
    db: Session,
    first_day: date,
    last_day: date,
    *,
    agent_id: Optional[uuid.UUID] = None,
    now: Optional[datetime] = None,
) -> list[DailyCount]:
    """Calls per India-time calendar day, first_day..last_day inclusive, oldest
    first, with 0 for days without calls. Days match what the admin sees."""
    if last_day < first_day:
        return []
    Call = models.Call
    ist_day = func.date(func.timezone("Asia/Kolkata", Call.started_at))
    since, until = ist_day_start(first_day), ist_day_start(last_day + timedelta(days=1))
    rows = (
        _scoped(db.query(ist_day.label("day"), func.count(Call.id).label("count")),
                since, until, agent_id, now)
        .group_by(ist_day)
        .all()
    )
    by_day = {r.day: r.count for r in rows}
    days = (first_day + timedelta(days=i) for i in range((last_day - first_day).days + 1))
    return [DailyCount(date=d.isoformat(), count=by_day.get(d, 0)) for d in days]


def summary(
    db: Session,
    *,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    agent_id: Optional[uuid.UUID] = None,
    trend_end: Optional[date] = None,
    trend_days: int = TREND_DAYS,
    now: Optional[datetime] = None,
) -> Summary:
    """The dashboard summary: totals over [since, until) plus a trend of
    `trend_days` IST days ending on `trend_end` (default: today in India).

    The dashboard calls it with no range: all-time totals, last 14 days."""
    now = now or datetime.now(timezone.utc)
    trend_end = trend_end or ist_today(now)
    totals = call_totals(db, since=since, until=until, agent_id=agent_id, now=now)
    trend = daily_counts(db, trend_end - timedelta(days=trend_days - 1), trend_end,
                         agent_id=agent_id, now=now)
    return Summary(**vars(totals), daily_counts=trend)


# ---------- /admin/stats/missed-callbacks ----------

def missed_callback_report(
    db: Session,
    *,
    from_: Optional[datetime] = None,
    to: Optional[datetime] = None,
    agent_id: Optional[uuid.UUID] = None,
    channel: Optional[str] = None,
    now: Optional[datetime] = None,
    case_limit: int = MISSED_CALLBACK_CASE_LIMIT,
) -> dict:
    """Missed-call callback report (rules in missed_callbacks.py), computed from
    the calls table. from/to (inclusive) filter on each case's FIRST missed
    call; default: the 30 days up to now. A `to` after now is read as now.
    Calls up to 24h either side are also read (never past now) so cases at the
    edges group and resolve correctly. channel ("phone" / "whatsapp") keeps the
    cases whose first missed call was on that channel; a callback on the other
    channel still resolves them.

    Raises ValidationFailed if from is in the future, or after to."""
    now = now or datetime.now(timezone.utc)
    if from_ is not None and as_ist(from_) > now:
        raise ValidationFailed(FROM_IN_FUTURE)
    to = min(as_ist(to), now) if to is not None else now
    from_ = as_ist(from_) if from_ is not None else to - timedelta(days=MISSED_CALLBACK_DEFAULT_DAYS)
    if from_ > to:
        raise ValidationFailed(FROM_AFTER_TO)

    # The waiting list ignores from/to: it is every case still open now, so the
    # query also covers the last 24h (plus the 24h before, which can hold the
    # first miss of a case those calls belong to). It stops at now: calls
    # dated later (a wrong phone clock) are never read.
    window = missed_callbacks.CASE_WINDOW
    Call = models.Call
    q = db.query(
        Call.id, Call.user_id, Call.phone_number, Call.contact_name,
        Call.direction, Call.started_at, Call.duration_sec, Call.channel,
    ).filter(
        # Something to match the customer by: a number, or a WhatsApp contact name.
        or_(Call.phone_number.isnot(None),
            and_(Call.channel == CHANNEL_WHATSAPP, Call.contact_name.isnot(None))),
        Call.started_at >= min(from_, now - window) - window,
        Call.started_at <= now,
    )
    if agent_id is not None:
        q = q.filter(Call.user_id == str(agent_id))
    # Times go out in India time, like the calls list. Converting the instant's
    # zone changes no comparison the case logic makes.
    rows = [
        missed_callbacks.CallRow(**{**r._asdict(), "started_at": r.started_at.astimezone(IST)})
        for r in q.all()
    ]

    all_cases = missed_callbacks.build_cases(rows, now)
    if channel is not None:
        all_cases = [c for c in all_cases if c.channel == channel]
    cases = [c for c in all_cases if from_ <= c.first_missed_at <= to]
    waiting = [c for c in all_cases if c.status == "waiting"]  # all under 24h old
    user_ids = {c.user_id for c in cases + waiting}
    names = dict(
        db.query(models.User.id, models.User.name).filter(models.User.id.in_(user_ids)).all()
    ) if user_ids else {}
    report = missed_callbacks.summarise(cases, names, now)
    report["waiting"] = missed_callbacks.waiting_list(waiting, names, now)
    report.update(missed_callbacks.case_list(cases, names, case_limit))
    return report
