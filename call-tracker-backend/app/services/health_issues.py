"""The specific problems ("issues") listed per agent on /admin/health, and the
wording helpers they share with alerts.

build_issues() is pure: it gets one agent's numbers and returns the issues,
worst first. Each issue has a code, severity (high / medium / low), title,
detail and how to fix it.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional, Sequence

from app.core import config, office_hours

HIGH, MEDIUM, LOW = "high", "medium", "low"
SEVERITY_RANK = {HIGH: 0, MEDIUM: 1, LOW: 2}
GOOD_COVERAGE = 0.8

FIX_OFFLINE = ("Open Dialync on the phone and tap Sync. If it still doesn't sync, re-run Setup "
               "(battery optimisation off, autostart on).")
FIX_FREQUENT = ("Re-run Setup on the phone: battery optimisation off (\"Unrestricted\"), autostart on, "
                "and check mobile data / Wi-Fi stays on.")
FIX_NEVER = "Pair the phone with the agent's connect code, open Dialync and tap Sync."
FIX_RECORDINGS = ("Check call recording is on in the phone's dialer (or Cube ACR) and Dialync has "
                  "All files access, then tap Sync. Missing recordings upload on the next sync.")
FIX_TOO_LARGE = ("These recordings are over the upload size limit and won't be retried. Lower the "
                 "recorder's quality setting on the phone.")
FIX_NO_CALLS = ("Check Dialync still has call log permission and the right SIM is tracked; "
                "re-run Setup if needed.")
FIX_NOTIFICATIONS = "On the phone: Settings → Notifications → Notification access → turn on Dialync."
FIX_WA_NOTIFICATIONS = "In WhatsApp: Settings → Notifications → turn call notifications on."
FIX_NO_WA_CALLS = ("If the agent uses WhatsApp for calls, check WhatsApp call notifications are on "
                   "and Dialync still has notification access.")
FIX_NO_WA_RECORDINGS = "Check Cube ACR is installed, recording WhatsApp calls, and its folder is selected in Dialync."
FIX_SETUP = "Update Dialync to the latest version and open it once so it reports the phone's setup."
FIX_CONTACTS = "On the phone: Settings → Apps → Dialync → Permissions → Contacts → Allow."
FIX_OUTDATED = "Install the latest Dialync APK on the phone, then open it once."
FIX_CUBE_KEPT_RECORDING = ("In Cube ACR on the phone, check WhatsApp call recording stops when the call "
                           "ends (update Cube ACR if it doesn't). The extra audio was not stored.")
FIX_PERMISSIONS = ("Open Dialync on the phone and run Setup to grant the missing items "
                   "(or Settings → Apps → Dialync → Permissions).")

# Friendly names for the app's permission keys: the one place they live
# (/admin/health sends them with each permission). An unknown key is shown as it is.
PERMISSION_LABELS = {
    # The keys app 1.3.3 sends:
    "call_log": "Call log",
    "contacts": "Contacts",
    "all_files_access": "Files: All files access",
    "battery_unrestricted": "Battery: Unrestricted",
    "notification_listener": "Notification access",
    "cube_installed": "Cube ACR installed",
    # Not sent by 1.3.3; kept in case a later app sends them.
    "phone_state": "Phone state",
    "notifications": "Notifications",
    "audio_files": "Audio files",
}
# "Cube kept recording after call": a WhatsApp upload trimmed by more than this
# (or withheld), on the active phone in the last CUBE_OVERRUN_DAYS days.
CUBE_OVERRUN_TRIM_SEC = 5 * 60
CUBE_OVERRUN_DAYS = 7

# Without these, calls (call log) or recordings (all files access) don't sync.
CRITICAL_PERMISSIONS = ("call_log", "all_files_access")


def permission_label(key: str) -> str:
    return PERMISSION_LABELS.get(key, key)


def _ordered_keys(permissions: dict) -> list[str]:
    """Known keys in PERMISSION_LABELS order, then unknown ones A-Z. (JSONB
    doesn't keep the order the app sent, so the order is fixed here.)"""
    known = [k for k in PERMISSION_LABELS if k in permissions]
    return known + sorted(k for k in permissions if k not in PERMISSION_LABELS)


def permission_list(permissions: Optional[dict]) -> Optional[list[dict]]:
    """devices.permissions as /admin/health returns it: [{key, granted,
    label}] in _ordered_keys order; None = never reported."""
    if permissions is None:
        return None
    return [{"key": k, "granted": permissions[k], "label": permission_label(k)} for k in _ordered_keys(permissions)]


def missing_permission_keys(permissions: Optional[dict], recording_sources: Optional[dict] = None) -> list[str]:
    """The keys reported false, in _ordered_keys order. notification_listener
    only counts when WhatsApp tracking is on (it is only needed to see
    WhatsApp calls)."""
    tracking = (recording_sources or {}).get("whatsapp_tracking") is True
    return [k for k in _ordered_keys(permissions or {})
            if permissions[k] is False and (k != "notification_listener" or tracking)]


@dataclass
class Issue:
    code: str
    severity: str
    title: str
    detail: str
    fix: str


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def format_duration(d: timedelta) -> str:
    """45 min / 3 h 20 min / 4 days."""
    minutes = max(0, int(d.total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 24 * 60:
        h, m = divmod(minutes, 60)
        return f"{h} h {m} min" if m else f"{h} h"
    return _plural(minutes // (24 * 60), "day")


def _clock(local: datetime) -> str:
    return local.strftime("%I:%M %p").lstrip("0")


def format_seen(at: datetime, now: datetime) -> str:
    """"today, 11:20 AM" or "Thu 13 Nov, 2:10 PM" (office time zone)."""
    zone = office_hours.tz()
    local, today = at.astimezone(zone), now.astimezone(zone).date()
    if local.date() == today:
        return f"today, {_clock(local)}"
    return f"{local.strftime('%a')} {local.day} {local.strftime('%b')}, {_clock(local)}"


@dataclass
class IssueInput:
    status: str                        # agent_status_service status
    last_seen_at: Optional[datetime]
    agent_created_at: Optional[datetime]
    offline_count_today: int
    offline_minutes_today: int
    days: int                          # the report window
    answered_calls: int                # phone, in window
    recordings: int                    # phone, uploaded
    missing: int
    phone_calls_any: int               # phone calls of any direction, in window
    too_large: int                     # recordings rejected as too large, in window
    whatsapp_calls_any: int
    whatsapp_uploaded_any: int
    recording_sources: Optional[dict]
    app_version: Optional[str]
    contacts_permission: Optional[bool] = None  # None: not reported (older app)
    missing_permissions: Sequence[str] = ()  # device_status keys reported false
    # WhatsApp uploads on the active phone in the last CUBE_OVERRUN_DAYS days:
    # trimmed by more than CUBE_OVERRUN_TRIM_SEC, and withheld (Cube-only call).
    cube_trimmed_long: int = 0
    cube_withheld: int = 0


def build_issues(i: IssueInput, now: datetime,
                 settings: Optional[config.OfficeSettings] = None) -> list[Issue]:
    s = settings or config.office_settings
    issues: list[Issue] = []

    if i.status == "never_synced":
        since = f"Added {format_seen(i.agent_created_at, now)}; " if i.agent_created_at else ""
        issues.append(Issue("never_synced", HIGH, "Never synced since onboarding",
                            f"{since}the phone hasn't contacted the server yet.", FIX_NEVER))
        return issues  # nothing else can be judged without data from the phone

    if i.status == "offline" and i.last_seen_at is not None:
        issues.append(Issue("offline", HIGH, f"Offline for {format_duration(now - i.last_seen_at)}",
                            f"Last seen {format_seen(i.last_seen_at, now)}", FIX_OFFLINE))

    if i.offline_count_today >= s.alert_frequent_offline_count:
        issues.append(Issue(
            "frequent_offline", MEDIUM, f"Went offline {i.offline_count_today} times today",
            f"{format_duration(timedelta(minutes=i.offline_minutes_today))} offline in office hours today.",
            FIX_FREQUENT))

    if i.missing > 0:
        coverage = i.recordings / i.answered_calls if i.answered_calls else 0
        severity = HIGH if i.recordings == 0 else MEDIUM if coverage < GOOD_COVERAGE else LOW
        issues.append(Issue(
            "recording_gaps", severity,
            f"{i.missing} of {_plural(i.answered_calls, 'call')} {'has' if i.missing == 1 else 'have'} no recording",
            f"Answered phone calls in the last {_plural(i.days, 'day')}; calls still uploading aren't counted.",
            FIX_RECORDINGS))

    if i.too_large > 0:
        issues.append(Issue(
            "recording_upload_failed", MEDIUM,
            f"{_plural(i.too_large, 'recording')} failed to upload",
            f"Over the upload size limit (last {_plural(i.days, 'day')}).", FIX_TOO_LARGE))

    if i.phone_calls_any == 0:
        issues.append(Issue("no_calls", MEDIUM, f"No calls in the last {_plural(i.days, 'day')}",
                            "No phone call of any kind was synced from this phone.", FIX_NO_CALLS))

    src = i.recording_sources or {}
    tracking = src.get("whatsapp_tracking")
    if tracking is None:
        issues.append(Issue("setup_not_reported", LOW, "Phone setup not reported — app may be outdated",
                            "Dialync 1.3.0 and later report the phone's setup with every heartbeat.",
                            FIX_SETUP))
    elif tracking:
        if src.get("notification_access") is False:
            issues.append(Issue("notification_access_off", HIGH,
                                "Notification access is off — WhatsApp calls aren't tracked",
                                "Dialync reads WhatsApp call notifications to log WhatsApp calls.",
                                FIX_NOTIFICATIONS))
        else:
            if src.get("whatsapp_notifications_suspect") is True:
                issues.append(Issue("whatsapp_notifications_off", MEDIUM,
                                    "WhatsApp call notifications may be off",
                                    "Cube recorded WhatsApp calls that Dialync never saw a notification for.",
                                    FIX_WA_NOTIFICATIONS))
            if src.get("notification_access") is True and i.whatsapp_calls_any == 0:
                issues.append(Issue("no_whatsapp_calls", LOW,
                                    f"No WhatsApp call in {_plural(i.days, 'day')}",
                                    "WhatsApp tracking is on but no WhatsApp call was synced.",
                                    FIX_NO_WA_CALLS))
    if src.get("whatsapp_recording") and i.whatsapp_uploaded_any == 0:
        issues.append(Issue("no_whatsapp_recordings", LOW,
                            f"No WhatsApp recording in {_plural(i.days, 'day')}",
                            "WhatsApp recording is on but no WhatsApp recording was uploaded.",
                            FIX_NO_WA_RECORDINGS))

    if i.contacts_permission is False:
        issues.append(Issue("contacts_permission_missing", MEDIUM,
                            "Contacts access is missing",
                            "Without it, WhatsApp calls with saved contacts are synced without a number.",
                            FIX_CONTACTS))

    # Contacts has its own issue above; notification access too, when it fired.
    already = {"contacts"} | ({"notification_listener"}
                              if any(x.code == "notification_access_off" for x in issues) else set())
    missing = [k for k in i.missing_permissions if k not in already]
    if missing:
        critical = any(k in CRITICAL_PERMISSIONS for k in missing)
        issues.append(Issue(
            "permissions_missing", HIGH if critical else MEDIUM,
            f"Missing on the phone: {', '.join(permission_label(k) for k in missing)}",
            "Calls or recordings don't sync without call log / all files access." if critical
            else "Reported by Dialync's last heartbeat.",
            FIX_PERMISSIONS))

    if i.cube_trimmed_long or i.cube_withheld:
        parts = []
        if i.cube_trimmed_long:
            parts.append(f"{_plural(i.cube_trimmed_long, 'recording')} trimmed by over "
                         f"{CUBE_OVERRUN_TRIM_SEC // 60} min")
        if i.cube_withheld:
            parts.append(f"{_plural(i.cube_withheld, 'recording')} withheld (call not confirmed)")
        issues.append(Issue(
            "cube_kept_recording", MEDIUM, "Cube kept recording after call",
            f"Last {_plural(CUBE_OVERRUN_DAYS, 'day')} on this phone: {', '.join(parts)}.",
            FIX_CUBE_KEPT_RECORDING))

    latest = config.parse_version(s.latest_app_version)
    current = config.parse_version(i.app_version)
    if latest and current and current < latest:
        issues.append(Issue("app_outdated", MEDIUM,
                            f"App version {i.app_version} — latest is {s.latest_app_version}",
                            "Older versions may miss fixes for sync and recordings.", FIX_OUTDATED))

    issues.sort(key=lambda x: SEVERITY_RANK[x.severity])  # stable: check order within a severity
    return issues
