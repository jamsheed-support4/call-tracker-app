const BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export type Call = {
  id: string;
  phone_number: string | null;
  contact_name: string | null;
  direction: string;
  started_at: string | null;
  duration_sec: number;
  recording_status: string;
  agent_name: string | null;
  // Absent from backends older than the WhatsApp release: treat as "phone".
  channel?: Channel;
  source?: string | null; // WhatsApp: "notification" / "cube"
  // WhatsApp group call (app v1.3.3+); null = not reported. Absent from older backends.
  is_group?: boolean | null;
  // Derived by the backend: "unanswered" for an outgoing call with 0 s, otherwise
  // the direction (trimmed, lower-case). Absent from older backends.
  outcome?: string;
  // What the Recording column shows, decided by the backend. Absent from older backends.
  recording_state?: RecordingState;
  // Why there is no audio when the backend chose not to store it ("No confirmed
  // call" for a withheld WhatsApp recording); null otherwise. Absent from older backends.
  recording_reason?: string | null;
};

export type RecordingState =
  | "uploaded"
  | "pending"
  | "no_recording"
  | "not_found"
  | "too_large"
  | "withheld"
  | "none";

// The outcome values the calls list and export can filter on.
export type Outcome = "unanswered";

export type Channel = "phone" | "whatsapp";

// Calls, talk time and missed (missed or rejected) calls for one channel.
export type ChannelTotals = {
  total_calls: number;
  total_minutes: number;
  missed_calls: number;
  unanswered_calls?: number; // outgoing with 0 s; absent from older backends
};

export type ByChannel = Record<Channel, ChannelTotals>;

export type Stat = {
  user_id: string;
  total_calls: number;
  total_minutes: number;
  unanswered_calls?: number; // outgoing with 0 s; absent from older backends
  by_channel?: ByChannel; // absent from backends older than the WhatsApp release
};

// --- token storage (kept in the browser) ---
export function saveToken(token: string) {
  localStorage.setItem("token", token);
}
export function getToken(): string | null {
  return typeof window !== "undefined" ? localStorage.getItem("token") : null;
}
export function clearToken() {
  localStorage.removeItem("token");
}

// adds the token to every request
function authHeaders(): HeadersInit {
  const t = getToken();
  return t ? { Authorization: `Bearer ${t}` } : {};
}

// --- session handling: every authenticated call goes through apiFetch below ---
const UNAUTHORIZED = "unauthorized";
const EXPIRED_FLAG = "session_expired";

// Thrown once the session is gone; the redirect to /login is already under way,
// so callers should just stop (not show an error).
export function isUnauthorized(e: unknown): boolean {
  return e instanceof Error && e.message === UNAUTHORIZED;
}

// Reads only the JWT's `exp` (no signature check — the backend does that).
// An undecodable token counts as not expired and is left for the server to reject.
function tokenExpired(token: string): boolean {
  try {
    const b64 = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const { exp } = JSON.parse(atob(b64));
    return typeof exp === "number" && exp * 1000 <= Date.now();
  } catch {
    return false;
  }
}

let redirecting = false; // several calls can fail at once; redirect only once

// Drop the token and go to the login page. `expired` makes it show a notice there.
function endSession(expired: boolean) {
  clearToken();
  if (typeof window === "undefined" || redirecting) return;
  redirecting = true;
  if (expired) {
    try {
      sessionStorage.setItem(EXPIRED_FLAG, "1");
    } catch {}
  }
  window.location.replace("/login");
}

// Call before loading a protected page: false (and redirecting) when there's no
// token or it has already expired, so no doomed requests get sent.
export function ensureSession(): boolean {
  const t = getToken();
  if (!t) {
    endSession(false);
    return false;
  }
  if (tokenExpired(t)) {
    endSession(true);
    return false;
  }
  return true;
}

// True if the login page was reached because the session expired (cleared on login).
export function wasSessionExpired(): boolean {
  try {
    return sessionStorage.getItem(EXPIRED_FLAG) === "1";
  } catch {
    return false;
  }
}

// fetch with the auth header; an expired token or a 401 ends the session.
async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  if (!ensureSession()) throw new Error(UNAUTHORIZED);
  const res = await fetch(`${BASE}${path}`, {
    ...init,
    headers: { ...authHeaders(), ...init.headers },
  });
  if (res.status === 401) {
    endSession(true);
    throw new Error(UNAUTHORIZED);
  }
  return res;
}

// Login was throttled (429); the error's message is the server's text to show.
const TOO_MANY_ATTEMPTS = "TooManyAttempts";
export function isTooManyAttempts(e: unknown): e is Error {
  return e instanceof Error && e.name === TOO_MANY_ATTEMPTS;
}

export async function login(email: string, password: string) {
  // the login endpoint expects form fields, not JSON
  const body = new URLSearchParams();
  body.set("username", email);
  body.set("password", password);
  const res = await fetch(`${BASE}/auth/login`, { method: "POST", body });
  if (res.status === 429) {
    const data = await res.json().catch(() => ({}));
    const err = new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Too many failed attempts. Please try again in a few minutes."
    );
    err.name = TOO_MANY_ATTEMPTS;
    throw err;
  }
  if (!res.ok) throw new Error("Incorrect email or password");
  const data = await res.json();
  saveToken(data.access_token);
  try {
    sessionStorage.removeItem(EXPIRED_FLAG); // a later manual sign-out shouldn't say "expired"
  } catch {}
  return data.user;
}

// One page of calls plus the total matching the same filters (for page numbers).
export type CallPage = {
  items: Call[];
  total: number;
};

export async function getCalls(params: {
  direction?: string;
  user_id?: string;
  search?: string;
  start_date?: string; // ISO datetime with offset, inclusive
  end_date?: string; // ISO datetime with offset, inclusive
  channel?: Channel;
  outcome?: Outcome;
  limit?: number;
  offset?: number;
  sort_by?: "started_at" | "duration_sec";
  sort_dir?: "asc" | "desc";
}): Promise<CallPage> {
  const q = new URLSearchParams();
  if (params.direction) q.set("direction", params.direction);
  if (params.user_id) q.set("user_id", params.user_id);
  if (params.search) q.set("search", params.search);
  if (params.start_date) q.set("start_date", params.start_date);
  if (params.end_date) q.set("end_date", params.end_date);
  if (params.channel) q.set("channel", params.channel);
  if (params.outcome) q.set("outcome", params.outcome);
  if (params.limit) q.set("limit", String(params.limit));
  if (params.offset) q.set("offset", String(params.offset));
  if (params.sort_by) q.set("sort_by", params.sort_by);
  if (params.sort_dir) q.set("sort_dir", params.sort_dir);
  const res = await apiFetch(`/admin/calls?${q.toString()}`);
  if (!res.ok) throw new Error("Failed to load calls");
  return res.json();
}

// Every call matching the filters as a CSV blob, or null when nothing matches (204).
export async function exportCalls(params: {
  direction?: string;
  user_id?: string;
  search?: string;
  start_date?: string;
  end_date?: string;
  channel?: Channel;
  outcome?: Outcome;
}): Promise<Blob | null> {
  const q = new URLSearchParams();
  if (params.direction) q.set("direction", params.direction);
  if (params.user_id) q.set("user_id", params.user_id);
  if (params.search) q.set("search", params.search);
  if (params.start_date) q.set("start_date", params.start_date);
  if (params.end_date) q.set("end_date", params.end_date);
  if (params.channel) q.set("channel", params.channel);
  if (params.outcome) q.set("outcome", params.outcome);
  const res = await apiFetch(`/admin/calls/export?${q.toString()}`);
  if (!res.ok) throw new Error("Export failed");
  if (res.status === 204) return null;
  return res.blob();
}

export async function getStats(): Promise<Stat[]> {
  const res = await apiFetch(`/admin/stats`);
  if (!res.ok) throw new Error("Failed to load stats");
  return res.json();
}

export type StatsSummary = {
  total_calls: number;
  top_caller: { user_id: string; name: string; call_count: number } | null;
  avg_duration_seconds: number;
  missed_calls: number;
  missed_call_rate: number; // fraction 0..1
  unanswered_calls?: number; // outgoing with 0 s (not part of missed_calls); absent from older backends
  by_channel?: ByChannel; // the totals above split by channel
  daily_counts: { date: string; count: number }[]; // last 14 days, oldest first
};

export async function getStatsSummary(): Promise<StatsSummary> {
  const res = await apiFetch(`/admin/stats/summary`);
  if (!res.ok) throw new Error("Failed to load stats summary");
  return res.json();
}

// A call's recording (.m4a) as a blob. The caller owns any object URL made from it
// and must revoke it when done.
export async function getRecordingBlob(callId: string): Promise<Blob> {
  const res = await apiFetch(`/admin/calls/${callId}/recording`);
  if (!res.ok) throw new Error("Recording not available");
  return res.blob();
}

export type Agent = {
  id: string;
  name: string;
  email: string;
  role: string;
  is_active: boolean;
  call_count: number;
  connect_code: string | null;
  employee_code: string | null;
};

// Readable text for a failed request's JSON body. FastAPI sends {detail: "message"}
// for our own 4xx errors and {detail: [{msg, loc, ...}, ...]} for a 422 validation
// error; anything else gets the fallback. Never returns "[object Object]".
export function apiErrorMessage(data: unknown, fallback: string): string {
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item as { msg?: unknown } | null)?.msg)
      .filter((msg): msg is string => typeof msg === "string" && msg.trim() !== "")
      .map((msg) => msg.replace(/^Value error, /, ""));
    if (messages.length) return [...new Set(messages)].join("; ");
  }
  return fallback;
}

export async function getAgents(): Promise<Agent[]> {
  const res = await apiFetch(`/admin/agents`);
  if (!res.ok) throw new Error("Failed to load agents");
  return res.json();
}

// password is optional — agents normally pair their phone with their connect code.
export async function createAgent(
  name: string,
  email: string,
  password?: string,
  employeeCode?: string
): Promise<Agent> {
  const body = {
    name,
    email,
    ...(password ? { password } : {}),
    ...(employeeCode ? { employee_code: employeeCode } : {}),
  };

  const res = await apiFetch(`/admin/agents`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(apiErrorMessage(data, "Failed to create agent"));
  }

  return res.json();
}

// password blank/omitted = keep current; is_active omitted = keep current
export async function updateAgent(
  id: string,
  data: {
    name: string;
    email: string;
    password?: string;
    is_active?: boolean;
    employee_code?: string | null;
  }
): Promise<Agent> {
  const res = await apiFetch(`/admin/agents/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(apiErrorMessage(body, "Failed to update agent"));
  }
  return res.json();
}

// Changes the logged-in admin's own password; throws with the server's message on failure.
export async function changePassword(currentPassword: string, newPassword: string): Promise<void> {
  const res = await apiFetch(`/admin/change-password`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Failed to change password");
  }
}

// Issues a fresh connect code; the old one stops working for new phone
// connections. Already-connected phones keep their token.
export async function regenerateConnectCode(id: string): Promise<Agent> {
  const res = await apiFetch(`/admin/agents/${id}/regenerate-code`, { method: "POST" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(apiErrorMessage(body, "Failed to regenerate connect code"));
  }
  return res.json();
}

export async function deleteAgent(id: string): Promise<void> {
  const res = await apiFetch(`/admin/agents/${id}`, { method: "DELETE" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(apiErrorMessage(body, "Failed to delete agent"));
  }
}

export type RecordingBadge = "good" | "low" | "none" | "no_calls";
// Live, computed by the backend: online / offline only inside office hours.
export type AgentStatus = "online" | "offline" | "off_hours" | "never_synced";
export type Severity = "high" | "medium" | "low";

// One specific problem with an agent's phone or data, with how to fix it.
export type HealthIssue = {
  code: string; // offline / frequent_offline / never_synced / recording_gaps / ...
  severity: Severity;
  title: string;
  detail: string;
  fix: string;
};

// One 30-minute office-hours status check.
export type CheckPoint = { slot_at: string; status: "online" | "offline" | "never_synced" };

export type AgentHealth = {
  user_id: string;
  name: string;
  answered_calls: number; // calls in the window that should have a recording
  recordings: number; // of those, uploaded
  missing: number;
  uploading: number; // fresh pending calls, not counted as missing yet
  coverage: number | null; // fraction 0..1; null when no answered calls
  recording_badge: RecordingBadge;
  last_synced_at: string | null; // last seen (heartbeat, call batch or upload), ISO +05:30
  last_call_at: string | null;
  status: AgentStatus;
  offline_since: string | null; // offline only: last seen
  app_active: boolean; // seen within offline_after_minutes (shown off hours)
  offline_count_today: number;
  offline_minutes_today: number; // office minutes only
  offline_count_7d: number;
  online_rate_7d: number | null; // 0..1 of office-hour checks; null before any check
  calls_after_hours_7d: number; // answered phone calls outside office hours
  checks_today: CheckPoint[];
  issues: HealthIssue[]; // worst first
  app_version: string | null;
  // The coverage fields above cover phone calls; these are the same for WhatsApp calls.
  whatsapp_answered_calls?: number;
  whatsapp_recordings?: number;
  whatsapp_missing?: number;
  whatsapp_uploading?: number;
  whatsapp_coverage?: number | null;
  whatsapp_recording_badge?: RecordingBadge;
  recording_sources?: RecordingSources | null; // the active phone's last report; null if never
  // Contacts access on the active phone (app v1.3.3+); null/absent = unknown (older app).
  contacts_permission?: boolean | null;
  // The active phone's device_status (app v1.3.3+); null/absent = never reported.
  // android_version / model / manufacturer may also come from pairing.
  app_build?: number | null; // versionCode
  android_version?: string | null; // "14"
  sdk_int?: number | null; // 34
  manufacturer?: string | null; // "samsung"
  model?: string | null; // "SM-A156E"
  permissions?: PermissionStatus[] | null; // known keys first, then A-Z; null/absent = not reported (old app)
  missing_permissions?: string[]; // the keys in permissions that are false
  device_status_at?: string | null; // when device_status was last reported
};

// One permission the phone reported. label is the backend's friendly name
// (the key itself for keys it doesn't know); keys are defined by the app.
export type PermissionStatus = { key: string; granted: boolean; label?: string | null };

// What the agent's active phone tracks and records, as its app last reported.
// Each field is absent when the app didn't report it.
export type RecordingSources = {
  phone_calls?: "dialer" | "cube"; // who records phone calls
  whatsapp_tracking?: boolean; // WhatsApp calls are synced
  whatsapp_recording?: boolean; // WhatsApp calls are recorded (Cube ACR)
  notification_access?: boolean; // the app may read notifications
  whatsapp_notifications_suspect?: boolean | null; // WhatsApp's own call notifications may be off
};

export type HealthReport = {
  days: number;
  generated_at: string;
  office_hours_now: boolean;
  offline_after_minutes: number;
  today_slots: string[]; // today's check slots (17 weekdays, 12 Saturday, none Sunday)
  // Today's office hours (IST), null on a day off; absent from older backends.
  office_hours_today?: { start: string; end: string } | null;
  agents: AgentHealth[]; // active agents only
};

export async function getHealth(days = 7): Promise<HealthReport> {
  const res = await apiFetch(`/admin/health?days=${days}`);
  if (!res.ok) throw new Error("Failed to load health report");
  return res.json();
}

// --- alerts (in-dashboard; created by the backend's 30-minute status check) ---
export type AlertType = "agent_offline" | "agent_offline_long" | "frequent_offline" | "never_synced";

export type Alert = {
  id: string;
  agent_id: string;
  agent_name: string;
  type: AlertType;
  severity: Severity;
  title: string;
  detail: string | null;
  created_at: string;
  resolved_at: string | null;
  read_at: string | null;
};

export type AlertPage = { items: Alert[]; total: number; unread: number };

export async function getAlerts(params: {
  status?: "open" | "resolved" | "all";
  agent_id?: string;
  from?: string;
  to?: string;
  limit?: number;
  offset?: number;
}): Promise<AlertPage> {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") q.set(k, String(v));
  const res = await apiFetch(`/admin/alerts?${q.toString()}`);
  if (!res.ok) throw new Error("Failed to load alerts");
  return res.json();
}

export async function getUnreadAlertCount(): Promise<number> {
  const res = await apiFetch("/admin/alerts/unread-count");
  if (!res.ok) throw new Error("Failed to load alerts");
  return (await res.json()).unread;
}

// Both return the new unread count.
export async function markAlertRead(id: string): Promise<number> {
  const res = await apiFetch(`/admin/alerts/${id}/read`, { method: "POST" });
  if (!res.ok) throw new Error("Failed to mark the alert read");
  return (await res.json()).unread;
}

export async function markAllAlertsRead(): Promise<number> {
  const res = await apiFetch("/admin/alerts/read-all", { method: "POST" });
  if (!res.ok) throw new Error("Failed to mark alerts read");
  return (await res.json()).unread;
}

// Missed-call callback report. Speed buckets count called-back cases only.
export type MissedCallbackSummary = {
  missed_cases: number; // repeat misses from one customer before a reply count once
  called_back: number;
  called_back_pct: number; // 0..100
  connected_callbacks: number;
  customer_called_again: number;
  not_called_back: number; // nothing within 24h
  waiting: number; // under 24h old, unresolved
  median_callback_seconds: number | null;
};

export type MissedCallbackBuckets = {
  under_5m: number;
  "5_30m": number;
  "30m_2h": number;
  "2h_24h": number;
};

export type MissedCallbackAgent = {
  agent_id: string;
  agent_name: string | null;
  missed_cases: number;
  called_back: number;
  called_back_pct: number; // 0..100
  customer_called_again: number;
  connected_callbacks: number; // callbacks the customer answered
  median_callback_seconds: number | null;
  waiting: number;
};

// One call in a case's timeline: each miss, then the call that resolved it.
export type CaseEvent = {
  call_id: string;
  at: string; // ISO with +05:30 offset
  type: string; // missed / rejected / outgoing / incoming
  duration_sec: number;
};

export type CaseStatus = "called_back" | "customer_called_again" | "not_called_back" | "waiting";

export type MissedCase = {
  id: string; // the first missed call's id
  agent_id: string;
  agent_name: string | null;
  customer_number: string | null; // null: a WhatsApp call without a number, matched by contact name
  contact_name: string | null;
  channel?: Channel; // the first missed call's
  status: CaseStatus;
  first_missed_at: string;
  attempts: number;
  callback_seconds: number | null;
  connected: boolean | null; // set when called back: did the customer answer?
  resolved_seconds: number | null; // first miss -> resolving call, either kind
  events: CaseEvent[];
};

export type WaitingCallback = {
  id: string; // same as the case id
  agent_id: string;
  agent_name: string | null;
  customer_number: string | null; // null: a WhatsApp call without a number, matched by contact name
  contact_name: string | null;
  channel?: Channel; // the first missed call's
  first_missed_at: string; // ISO with +05:30 offset
  attempts: number;
  waiting_seconds: number;
  events: CaseEvent[];
};

export type MissedCallbackReport = {
  summary: MissedCallbackSummary;
  buckets: MissedCallbackBuckets;
  per_agent: MissedCallbackAgent[];
  waiting: WaitingCallback[]; // oldest first, last 24h whatever the range
  cases: MissedCase[]; // newest first, capped (see cases_total)
  cases_total: number;
};

export async function getMissedCallbacks(params: {
  from?: string; // ISO datetime with offset
  to?: string;
  agent_id?: string;
  channel?: Channel; // cases whose first missed call was on this channel
}): Promise<MissedCallbackReport> {
  const q = new URLSearchParams();
  if (params.from) q.set("from", params.from);
  if (params.to) q.set("to", params.to);
  if (params.agent_id) q.set("agent_id", params.agent_id);
  if (params.channel) q.set("channel", params.channel);
  const res = await apiFetch(`/admin/stats/missed-callbacks?${q.toString()}`);
  if (!res.ok) throw new Error("Failed to load missed calls");
  return res.json();
}
