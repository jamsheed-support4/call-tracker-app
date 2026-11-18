"""Missed-call callback report: did the agent call the customer back, and how fast?

Pure logic, no DB or HTTP, so it can be tested directly. stats_service fetches the
calls and hands them to build_cases() / summarise().

Rules:
- A case starts with a missed/rejected call. Further misses from the same
  customer to the same agent join the open case (attempts += 1).
- The first of these, same agent + same number, resolves it:
    outgoing call                    -> "called_back" ("no answer" when it is
                                        unanswered: 0 s, constants.is_unanswered)
    incoming call answered (dur > 0) -> "customer_called_again"
- Nothing within 24h of the first miss -> "not_called_back";
  still under 24h old and unresolved     -> "waiting".
- A miss more than 24h after a case's first miss starts a new case.

Matching: the customer is the last 10 digits of the number, on either channel
(a WhatsApp miss can be resolved by a phone callback and the other way round).
A WhatsApp miss with no number is matched by its contact name instead (trimmed,
any case), and only WhatsApp calls with that name resolve it. A call with
neither a number nor a name can't be matched and is left out.
A case's channel is the channel of its first missed call.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Iterable, Optional

from app.core.constants import CHANNEL_PHONE, CHANNEL_WHATSAPP, is_missed, is_unanswered, normalize_direction

CASE_WINDOW = timedelta(hours=24)

# (key, upper bound in seconds, exclusive) for called_back response times.
BUCKETS = (
    ("under_5m", 5 * 60),
    ("5_30m", 30 * 60),
    ("30m_2h", 2 * 3600),
    ("2h_24h", None),
)

_NON_DIGITS = re.compile(r"\D")


def phone_key(number: Optional[str]) -> str:
    """Last 10 digits of a phone number, so +919645361976, 09645361976 and
    9645361976 all match. Empty string if there are no digits."""
    return _NON_DIGITS.sub("", number or "")[-10:]


def name_key(name: Optional[str]) -> str:
    """A contact name as matched for WhatsApp calls without a number: trimmed,
    inner spaces collapsed, case-folded. Empty string if there is no name."""
    return " ".join((name or "").split()).casefold()


@dataclass
class CallRow:
    """The fields of a call the report needs."""
    id: str
    user_id: str
    phone_number: Optional[str]
    contact_name: Optional[str]
    direction: Optional[str]
    started_at: datetime
    duration_sec: int
    channel: str = CHANNEL_PHONE


@dataclass
class Case:
    id: str  # the first missed call's id: stable across requests
    user_id: str
    phone_number: Optional[str]  # as stored on the first missed call; None for a name-matched case
    contact_name: Optional[str]
    first_missed_at: datetime
    channel: str = CHANNEL_PHONE  # the first missed call's
    attempts: int = 1
    status: str = "waiting"
    callback_seconds: Optional[int] = None
    callback_connected: Optional[bool] = None
    resolved_seconds: Optional[int] = None  # first miss -> resolving call (either kind)
    events: list[CallRow] = field(default_factory=list)  # the misses, then the resolving call


def _close_unresolved(case: Case, now: datetime) -> None:
    case.status = "not_called_back" if now - case.first_missed_at >= CASE_WINDOW else "waiting"


def _since_first_miss(case: Case, call: CallRow) -> int:
    return int((call.started_at - case.first_missed_at).total_seconds())


def _resolve(case: Case, call: CallRow) -> None:
    case.resolved_seconds = _since_first_miss(case, call)
    case.events.append(call)


def build_cases(calls: Iterable[CallRow], now: datetime) -> list[Case]:
    """Group calls into missed-call cases. `calls` can be in any order and may
    include calls for many agents and numbers."""
    # (agent, ("phone", last 10 digits) or ("name", name_key)) -> calls
    by_pair: dict[tuple[str, tuple[str, str]], list[CallRow]] = {}
    for c in calls:
        if c.started_at is None:
            continue
        number = phone_key(c.phone_number)
        if number:
            by_pair.setdefault((c.user_id, ("phone", number)), []).append(c)
        name = name_key(c.contact_name) if c.channel == CHANNEL_WHATSAPP else ""
        # A WhatsApp call with this name can resolve a no-number case, but a
        # miss with a number belongs to its number's cases only.
        if name and not (number and is_missed(c.direction)):
            by_pair.setdefault((c.user_id, ("name", name)), []).append(c)

    cases: list[Case] = []
    for pair_calls in by_pair.values():
        pair_calls.sort(key=lambda c: (c.started_at, c.id))
        # Best contact name for this customer: the latest non-empty one.
        names = [c.contact_name for c in pair_calls if c.contact_name]
        contact = names[-1] if names else None

        open_case: Optional[Case] = None
        for c in pair_calls:
            if open_case and c.started_at - open_case.first_missed_at >= CASE_WINDOW:
                open_case.status = "not_called_back"
                open_case = None

            d = normalize_direction(c.direction)
            if is_missed(c.direction):
                if open_case:
                    open_case.attempts += 1
                else:
                    open_case = Case(
                        id=str(c.id),
                        user_id=c.user_id,
                        phone_number=c.phone_number,
                        contact_name=contact,
                        first_missed_at=c.started_at,
                        channel=c.channel,
                    )
                    cases.append(open_case)
                open_case.events.append(c)
            elif open_case is None:
                continue  # e.g. an outgoing call before any miss: irrelevant
            elif d == "outgoing":
                open_case.status = "called_back"
                open_case.callback_seconds = _since_first_miss(open_case, c)
                # "No answer" is exactly the unanswered outcome (outgoing, 0 s).
                open_case.callback_connected = not is_unanswered(c.direction, c.duration_sec)
                _resolve(open_case, c)
                open_case = None
            elif d == "incoming" and (c.duration_sec or 0) > 0:
                open_case.status = "customer_called_again"
                _resolve(open_case, c)
                open_case = None

        if open_case:
            _close_unresolved(open_case, now)

    return cases


def _pct(part: int, whole: int) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


def _median(values: list[int]) -> Optional[float]:
    return float(median(values)) if values else None


def bucket_for(seconds: int) -> str:
    for name, limit in BUCKETS:
        if limit is None or seconds < limit:
            return name
    return BUCKETS[-1][0]


def summarise(cases: list[Case], agent_names: dict[str, str], now: datetime) -> dict:
    called_back = [c for c in cases if c.status == "called_back"]
    times = [c.callback_seconds for c in called_back]

    def count(status: str, among: list[Case]) -> int:
        return sum(1 for c in among if c.status == status)

    buckets = {name: 0 for name, _ in BUCKETS}
    for s in times:
        buckets[bucket_for(s)] += 1

    per_agent = []
    for user_id in sorted({c.user_id for c in cases}, key=lambda u: (agent_names.get(u) or "", u)):
        mine = [c for c in cases if c.user_id == user_id]
        mine_cb = [c.callback_seconds for c in mine if c.status == "called_back"]
        per_agent.append({
            "agent_id": user_id,
            "agent_name": agent_names.get(user_id),
            "missed_cases": len(mine),
            "called_back": len(mine_cb),
            "called_back_pct": _pct(len(mine_cb), len(mine)),
            "connected_callbacks": sum(
                1 for c in mine if c.status == "called_back" and c.callback_connected
            ),
            "customer_called_again": count("customer_called_again", mine),
            "median_callback_seconds": _median(mine_cb),
            "waiting": count("waiting", mine),
        })

    return {
        "summary": {
            "missed_cases": len(cases),
            "called_back": len(called_back),
            "called_back_pct": _pct(len(called_back), len(cases)),
            "connected_callbacks": sum(1 for c in called_back if c.callback_connected),
            "customer_called_again": count("customer_called_again", cases),
            "not_called_back": count("not_called_back", cases),
            "waiting": count("waiting", cases),
            "median_callback_seconds": _median(times),
        },
        "buckets": buckets,
        "per_agent": per_agent,
        "waiting": waiting_list(cases, agent_names, now),
    }


def waiting_list(cases: list[Case], agent_names: dict[str, str], now: datetime) -> list[dict]:
    """The cases in `cases` still waiting for a callback, oldest first."""
    waiting = sorted((c for c in cases if c.status == "waiting"), key=lambda c: c.first_missed_at)
    return [
        {
            "id": c.id,
            "agent_id": c.user_id,
            "agent_name": agent_names.get(c.user_id),
            "customer_number": c.phone_number,
            "contact_name": c.contact_name,
            "channel": c.channel,
            "first_missed_at": c.first_missed_at,
            "attempts": c.attempts,
            "waiting_seconds": int((now - c.first_missed_at).total_seconds()),
            "events": _events(c),
        }
        for c in waiting
    ]


def _events(case: Case) -> list[dict]:
    return [
        {
            "call_id": str(e.id),
            "at": e.started_at,
            "type": normalize_direction(e.direction),
            "duration_sec": e.duration_sec or 0,
        }
        for e in case.events
    ]


def case_list(cases: list[Case], agent_names: dict[str, str], limit: int) -> dict:
    """Newest cases first, at most `limit`, with each case's timeline."""
    newest = sorted(cases, key=lambda c: (c.first_missed_at, c.id), reverse=True)[:limit]
    return {
        "cases_total": len(cases),
        "cases": [
            {
                "id": c.id,
                "agent_id": c.user_id,
                "agent_name": agent_names.get(c.user_id),
                "customer_number": c.phone_number,
                "contact_name": c.contact_name,
                "channel": c.channel,
                "status": c.status,
                "first_missed_at": c.first_missed_at,
                "attempts": c.attempts,
                "callback_seconds": c.callback_seconds,
                "connected": c.callback_connected,
                "resolved_seconds": c.resolved_seconds,
                "events": _events(c),
            }
            for c in newest
        ],
    }
