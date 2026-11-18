from typing import Optional

from pydantic import BaseModel


class TopCaller(BaseModel):
    user_id: str
    name: str
    call_count: int


class DailyCount(BaseModel):
    date: str  # YYYY-MM-DD, India time
    count: int


class ChannelTotals(BaseModel):
    total_calls: int
    total_minutes: float  # talk time (missed/rejected/blocked add 0)
    missed_calls: int     # missed or rejected
    unanswered_calls: int  # outgoing with 0 s (also counted in total_calls)


class ByChannel(BaseModel):
    phone: ChannelTotals
    whatsapp: ChannelTotals


class StatsSummary(BaseModel):
    total_calls: int
    top_caller: Optional[TopCaller]  # None when there are no calls yet
    avg_duration_seconds: float  # over calls with talk time > 0 (missed/rejected/blocked have none); 0 if none
    missed_calls: int
    missed_call_rate: float  # fraction 0..1 (missed ÷ total); 0 if no calls
    unanswered_calls: int  # outgoing with 0 s; not part of missed_calls
    by_channel: ByChannel  # the totals above split by channel
    daily_counts: list[DailyCount]  # last 14 days incl. today, oldest first
