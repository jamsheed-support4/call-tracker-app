from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

from app.schemas.devices import RecordingSources

AgentStatus = Literal["online", "offline", "off_hours", "never_synced"]
CheckStatus = Literal["online", "offline", "never_synced"]
Severity = Literal["high", "medium", "low"]


class HealthIssue(BaseModel):
    code: str  # offline / frequent_offline / never_synced / recording_gaps / ... (health_issues.py)
    severity: Severity
    title: str
    detail: str
    fix: str


class PermissionStatus(BaseModel):
    key: str  # as the app sent it: call_log, contacts, battery_unrestricted, ...
    granted: bool
    label: str  # friendly name (health_issues.PERMISSION_LABELS); the key itself if unknown


class CheckPoint(BaseModel):
    slot_at: datetime  # IST
    status: CheckStatus


class AgentHealth(BaseModel):
    user_id: str
    name: str
    # Recording coverage of phone calls (WhatsApp calls: the whatsapp_* fields).
    answered_calls: int  # calls in the window that should have a recording
    recordings: int  # of those, uploaded
    missing: int  # answered_calls - recordings
    uploading: int  # pending calls received within the grace period (not counted as missing)
    coverage: Optional[float]  # recordings ÷ answered_calls (0..1); None if no answered calls
    recording_badge: str  # good / low / none / no_calls
    last_synced_at: Optional[datetime]  # last seen: heartbeat, call batch or upload (IST)
    last_call_at: Optional[datetime]  # newest call start time (IST), either channel
    # Live status: online / offline (office hours), off_hours, never_synced.
    status: AgentStatus
    offline_since: Optional[datetime]  # Offline only: last seen (IST)
    app_active: bool  # seen less than offline_after_minutes ago (shown off hours)
    offline_count_today: int  # offline episodes detected today
    offline_minutes_today: int  # office minutes offline today
    offline_count_7d: int
    online_rate_7d: Optional[float]  # online ÷ office-hour checks in 7 days (0..1); null if none
    calls_after_hours_7d: int  # answered phone calls outside office hours, last 7 days
    checks_today: list[CheckPoint]  # today's recorded status checks
    whatsapp_answered_calls: int
    whatsapp_recordings: int
    whatsapp_missing: int
    whatsapp_uploading: int
    whatsapp_coverage: Optional[float]
    whatsapp_recording_badge: str  # good / low / none / no_calls
    recording_sources: Optional[RecordingSources]  # last heartbeat report; null if never
    app_version: Optional[str]  # last heartbeat report; null if never
    # Contacts access, last heartbeat report (app v1.3.3+); null = unknown (older app).
    # Informational: never affects status.
    contacts_permission: Optional[bool] = None
    # The active phone's device_status (app v1.3.3+); null = never reported.
    # android_version / model / manufacturer may also come from pairing.
    # Informational: never affects status.
    app_build: Optional[int] = None  # versionCode
    android_version: Optional[str] = None  # "14"
    sdk_int: Optional[int] = None  # 34
    manufacturer: Optional[str] = None  # "samsung"
    model: Optional[str] = None  # "SM-A156E"
    permissions: Optional[list[PermissionStatus]] = None  # known keys first, then A-Z; null = not reported (old app)
    # The keys in permissions that are false and count (notification_listener
    # only while WhatsApp tracking is on).
    missing_permissions: list[str] = []
    device_status_at: Optional[datetime] = None  # when device_status was last reported (IST)
    issues: list[HealthIssue]  # worst first


class OfficeWindow(BaseModel):
    start: datetime  # IST
    end: datetime  # IST, exclusive


class HealthReport(BaseModel):
    days: int
    generated_at: datetime  # IST
    office_hours_now: bool
    offline_after_minutes: int
    today_slots: list[datetime]  # today's check slots (IST); empty on a day off
    office_hours_today: Optional[OfficeWindow]  # today's office hours (IST); null on a day off
    agents: list[AgentHealth]


class OfflineEpisodeOut(BaseModel):
    id: str
    started_at: datetime  # last seen when it went offline (IST)
    detected_at: datetime
    ended_at: Optional[datetime]  # null = still open
    duration_minutes: Optional[int]  # office minutes; for an open episode, so far


class StatusHistory(BaseModel):
    agent_id: str
    start: datetime
    end: datetime
    episodes: list[OfflineEpisodeOut]
    checks: list[CheckPoint]


AlertStatusFilter = Literal["open", "resolved", "all"]


class AlertOut(BaseModel):
    id: str
    agent_id: str
    agent_name: str
    type: Literal["agent_offline", "agent_offline_long", "frequent_offline", "never_synced"]
    severity: Severity
    title: str
    detail: Optional[str]
    created_at: datetime  # IST
    resolved_at: Optional[datetime]
    read_at: Optional[datetime]


class AlertPage(BaseModel):
    items: list[AlertOut]
    total: int
    unread: int  # open alerts not marked read


class UnreadCount(BaseModel):
    unread: int
