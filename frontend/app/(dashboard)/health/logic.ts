// Pure helpers for the Agent health page: sorting, tabs, search, today's
// check strip, the copy-to-WhatsApp message, avatars and the phone checklist.
// No React and no runtime imports, so `npm test` can run it with plain Node.
import type { AgentHealth, CheckPoint, HealthIssue, HealthReport, Severity } from "@/lib/api";

export const SEVERITY_RANK: Record<Severity, number> = { high: 0, medium: 1, low: 2 };

const IST = "Asia/Kolkata";

// ---------- issues & sorting ----------

// The issue to show first: the most severe (the server already sends them
// worst first; sorting again keeps that true whatever the order).
export function topIssue(issues: HealthIssue[]): HealthIssue | null {
  let top: HealthIssue | null = null;
  for (const i of issues) if (!top || SEVERITY_RANK[i.severity] < SEVERITY_RANK[top.severity]) top = i;
  return top;
}

export function worstRank(issues: HealthIssue[]): number {
  const t = topIssue(issues);
  return t ? SEVERITY_RANK[t.severity] : 3;
}

// High and medium issues: the ones a manager acts on (and the ones in the WhatsApp message).
export function actionableIssues(issues: HealthIssue[]): HealthIssue[] {
  return issues.filter((i) => i.severity !== "low");
}

export function needsAttention(a: AgentHealth): boolean {
  return actionableIssues(a.issues).length > 0;
}

function isDown(a: AgentHealth): boolean {
  return a.status === "offline" || a.status === "never_synced";
}

// Offline / never synced first, then the most severe issue, then the most
// issues, then name. Agents with no issues all tie on the first three, so
// they end up alphabetical after everyone with something to check.
export function compareAgents(a: AgentHealth, b: AgentHealth): number {
  return (
    Number(isDown(b)) - Number(isDown(a)) ||
    worstRank(a.issues) - worstRank(b.issues) ||
    b.issues.length - a.issues.length ||
    a.name.localeCompare(b.name, "en", { sensitivity: "base" })
  );
}

export function sortAgents(agents: AgentHealth[]): AgentHealth[] {
  return [...agents].sort(compareAgents);
}

// ---------- tabs & search ----------

export type Tab = "attention" | "all" | "online" | "offline" | "off_hours";

export const TAB_LABELS: Record<Tab, string> = {
  attention: "Needs attention",
  all: "All",
  online: "Online",
  offline: "Offline",
  off_hours: "Off hours",
};

// Outside office hours nobody is online or offline, so those two tabs become one.
export function tabsFor(officeNow: boolean): Tab[] {
  return officeNow ? ["attention", "all", "online", "offline"] : ["attention", "all", "off_hours"];
}

export function inTab(a: AgentHealth, tab: Tab): boolean {
  switch (tab) {
    case "attention":
      return needsAttention(a);
    case "all":
      return true;
    case "online":
      return a.status === "online";
    case "offline":
      return a.status === "offline";
    case "off_hours":
      return a.status === "off_hours";
  }
}

export function tabCounts(agents: AgentHealth[], officeNow: boolean): Partial<Record<Tab, number>> {
  const counts: Partial<Record<Tab, number>> = {};
  for (const t of tabsFor(officeNow)) counts[t] = agents.filter((a) => inTab(a, t)).length;
  return counts;
}

// ?tab= from the URL, if it's a tab that exists right now (an "online" link
// opened off hours falls back to the default).
export function parseTab(param: string | null, officeNow: boolean): Tab | null {
  return tabsFor(officeNow).find((t) => t === param) ?? null;
}

export function defaultTab(agents: AgentHealth[]): Tab {
  return agents.some(needsAttention) ? "attention" : "all";
}

export function matchesSearch(a: AgentHealth, query: string): boolean {
  const q = query.trim().toLowerCase();
  return !q || a.name.toLowerCase().includes(q);
}

// ---------- the "Right now" bar ----------

export type RightNow = {
  total: number;
  online: number;
  offline: number;
  never: number;
  appsActive: number;
  attention: number;
};

export function rightNow(agents: AgentHealth[]): RightNow {
  const count = (f: (a: AgentHealth) => boolean) => agents.filter(f).length;
  return {
    total: agents.length,
    online: count((a) => a.status === "online"),
    offline: count((a) => a.status === "offline"),
    never: count((a) => a.status === "never_synced"),
    appsActive: count((a) => a.app_active),
    attention: count(needsAttention),
  };
}

// ---------- today's check strip ----------

export type SlotState = "online" | "offline" | "never_synced" | "upcoming" | "none";

export const SLOT_LABELS: Record<SlotState, string> = {
  online: "Online at check",
  offline: "Offline at check",
  never_synced: "Never synced",
  upcoming: "Later today",
  none: "No data",
};

export type Slot = { at: string; state: SlotState };

export function todaySlots(todaySlotTimes: string[], checks: CheckPoint[], nowMs: number): Slot[] {
  const bySlot = new Map(checks.map((c) => [Date.parse(c.slot_at), c.status]));
  return todaySlotTimes.map((at) => {
    const t = Date.parse(at);
    return { at, state: bySlot.get(t) ?? (t > nowMs ? "upcoming" : "none") };
  });
}

// "Today's checks: 6 online, 2 offline, 9 later today" for screen readers.
export function slotsSummary(slots: Slot[]): string {
  if (slots.length === 0) return "No office hours today";
  const order: SlotState[] = ["online", "offline", "never_synced", "none", "upcoming"];
  const words: Record<SlotState, string> = {
    online: "online",
    offline: "offline",
    never_synced: "never synced",
    none: "no data",
    upcoming: "later today",
  };
  const parts = order
    .map((s) => [slots.filter((x) => x.state === s).length, words[s]] as const)
    .filter(([n]) => n > 0)
    .map(([n, w]) => `${n} ${w}`);
  return `Today's checks: ${parts.join(", ")}`;
}

// 65 -> "1h 05m", 45 -> "45m", 120 -> "2h 00m".
export function formatMinutes(min: number): string {
  if (min < 60) return `${min}m`;
  return `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, "0")}m`;
}

// "Offline 2× · 1h 05m", or null when the agent wasn't offline today.
export function offlineTodayText(a: AgentHealth): string | null {
  if (a.offline_count_today === 0) return null;
  return `Offline ${a.offline_count_today}× · ${formatMinutes(a.offline_minutes_today)}`;
}

// ---------- time labels (India time) ----------

export function istClock(iso: string | number): string {
  return new Date(iso).toLocaleTimeString("en-US", { timeZone: IST, hour: "numeric", minute: "2-digit" });
}

// "Tue 17 Nov"
export function istDayLabel(iso: string | number): string {
  const d = new Date(iso);
  const weekday = d.toLocaleDateString("en-US", { timeZone: IST, weekday: "short" });
  const dayMonth = d.toLocaleDateString("en-GB", { timeZone: IST, day: "numeric", month: "short" });
  return `${weekday} ${dayMonth}`;
}

type OfficeWindow = { start: string; end: string } | null | undefined;

// "Office hours 9:45 AM – 6:00 PM" or "No office hours today". Older backends
// don't send the window, so fall back to the slots (start only).
export function officeHoursLabel(window: OfficeWindow, slots: string[]): string {
  if (window) return `Office hours ${istClock(window.start)} – ${istClock(window.end)}`;
  if (slots.length) return `Office hours from ${istClock(slots[0])}`;
  return "No office hours today";
}

// Start, middle and end labels under the big timeline.
export function timelineLabels(window: OfficeWindow, slots: string[]): [string, string, string] | null {
  if (slots.length === 0) return null;
  const start = window ? window.start : slots[0];
  const end = window ? window.end : slots[slots.length - 1];
  const mid = slots[Math.floor(slots.length / 2)];
  return [istClock(start), istClock(mid), istClock(end)];
}

// ---------- WhatsApp message ----------

export function firstName(name: string): string {
  return name.trim().split(/\s+/)[0] || name;
}

// The fix steps as a plain-text message an admin can paste into WhatsApp.
// Null when there's nothing the agent needs to do (only low issues or none).
export function fixMessage(a: AgentHealth): string | null {
  const fixes = actionableIssues(a.issues);
  if (fixes.length === 0) return null;
  const steps = fixes.map((i, n) => `${n + 1}. ${i.fix}`).join("\n");
  return `Hi ${firstName(a.name)}, a quick Dialync check on your phone:\n${steps}\nThanks!`;
}

// ---------- avatars ----------

export const AVATAR_COUNT = 6;

// Stable for an agent id: FNV-1a over its characters.
export function avatarIndex(id: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < id.length; i++) {
    h ^= id.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return (h >>> 0) % AVATAR_COUNT;
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  const first = parts[0][0];
  const last = parts.length > 1 ? parts[parts.length - 1][0] : parts[0][1] ?? "";
  return (first + last).toUpperCase();
}

// ---------- phone setup checklist ----------

export type CheckState = "ok" | "fix" | "unknown";
export type ChecklistItem = { label: string; state: CheckState; note: string };

export function setupChecklist(a: AgentHealth): ChecklistItem[] {
  const src = a.recording_sources;
  const reported = !!src && src.whatsapp_tracking !== undefined;

  const notification: ChecklistItem =
    src?.notification_access === true
      ? { label: "Notification access (WhatsApp calls)", state: "ok", note: "WhatsApp calls are tracked." }
      : src?.notification_access === false
        ? {
            label: "Notification access (WhatsApp calls)",
            state: src.whatsapp_tracking === false ? "unknown" : "fix",
            note:
              src.whatsapp_tracking === false
                ? "WhatsApp tracking is off in Dialync."
                : "Dialync can't read notifications, so WhatsApp calls are missed.",
          }
        : { label: "Notification access (WhatsApp calls)", state: "unknown", note: "Not reported by the phone." };

  const recordings: ChecklistItem =
    a.recording_badge === "good"
      ? { label: "Call recordings uploading", state: "ok", note: "80% or more of calls have a recording." }
      : a.recording_badge === "no_calls"
        ? { label: "Call recordings uploading", state: "unknown", note: "No answered calls to check yet." }
        : { label: "Call recordings uploading", state: "fix", note: "Fewer than 80% of calls have a recording." };

  const setup: ChecklistItem = reported
    ? { label: "Phone setup reported (app v1.3+)", state: "ok", note: a.app_version ? `App ${a.app_version}` : "Reported." }
    : {
        label: "Phone setup reported (app v1.3+)",
        state: a.status === "never_synced" ? "unknown" : "fix",
        note: a.status === "never_synced" ? "The phone hasn't synced yet." : "Update Dialync to 1.3 or later.",
      };

  // Reported by app v1.3.3+; informational only (never changes Online/Offline).
  const contacts: ChecklistItem =
    a.contacts_permission === true
      ? { label: "Contacts access: Granted", state: "ok", note: "WhatsApp calls with saved contacts get their number." }
      : a.contacts_permission === false
        ? {
            label: "Contacts access: Missing",
            state: "fix",
            note: "WhatsApp calls with saved contacts have no number. Allow Contacts for Dialync in the phone's settings.",
          }
        : {
            label: "Contacts access: Unknown (old app)",
            state: "unknown",
            note: a.status === "never_synced" ? "The phone hasn't synced yet." : "Dialync 1.3.3 and later report it.",
          };

  return [notification, recordings, setup, contacts];
}

// ---------- phone: versions, model, permissions ----------

// granted; missing (off and needed); off (not granted but not needed, e.g.
// Notification access while WhatsApp tracking is off: the backend leaves it
// out of missing_permissions).
export type PermissionState = "granted" | "missing" | "off";
export type PermissionItem = { key: string; label: string; state: PermissionState };

const PERMISSION_ORDER: Record<PermissionState, number> = { missing: 0, off: 1, granted: 2 };

// The reported permissions, Missing first (otherwise in the backend's order),
// labelled by the backend (falling back to the key); null when the phone
// never reported any (older app).
export function permissionItems(a: AgentHealth): PermissionItem[] | null {
  if (!a.permissions) return null;
  const missing = new Set(missingPermissions(a));
  const items = a.permissions.map((p): PermissionItem => ({
    key: p.key,
    label: p.label?.trim() || p.key,
    state: p.granted ? "granted" : missing.has(p.key) ? "missing" : "off",
  }));
  return items
    .map((item, n) => ({ item, n }))
    .sort((x, y) => PERMISSION_ORDER[x.item.state] - PERMISSION_ORDER[y.item.state] || x.n - y.n)
    .map((x) => x.item);
}

// The keys that count as missing (from the backend; an older backend without
// missing_permissions: every key not granted).
export function missingPermissions(a: AgentHealth): string[] {
  return a.missing_permissions ?? (a.permissions ?? []).filter((p) => !p.granted).map((p) => p.key);
}

function capitalize(s: string): string {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

// "Samsung SM-A156E"; the manufacturer is left out when the model already
// starts with it ("Google Pixel 8" isn't "Google Google Pixel 8").
export function phoneName(a: Pick<AgentHealth, "manufacturer" | "model">): string | null {
  const maker = a.manufacturer?.trim() ? capitalize(a.manufacturer.trim()) : null;
  const model = a.model?.trim() || null;
  if (maker && model) return model.toLowerCase().startsWith(maker.toLowerCase()) ? model : `${maker} ${model}`;
  return model ?? maker;
}

// "App 1.3.3 · Android 14 · Samsung SM-A156E" (parts not reported are left out); null if none.
export function deviceLine(a: AgentHealth): string | null {
  const parts = [
    a.app_version ? `App ${a.app_version}` : null,
    a.android_version ? `Android ${a.android_version}` : null,
    phoneName(a),
  ].filter((p): p is string => !!p);
  return parts.length ? parts.join(" · ") : null;
}

// "1.3.10" -> [1, 3, 10]; anything else (null, "1.3-beta") -> null, like the backend's parse_version.
export function parseVersion(v: string | null | undefined): number[] | null {
  const parts = (v ?? "").trim().split(".");
  return parts.every((p) => /^\d+$/.test(p)) ? parts.map(Number) : null;
}

export function compareVersions(a: number[], b: number[]): number {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const d = (a[i] ?? 0) - (b[i] ?? 0);
    if (d) return d;
  }
  return 0;
}

// The newest app version any agent's phone reports; null if none can be compared.
export function newestAppVersion(agents: AgentHealth[]): string | null {
  let best: { v: string; parts: number[] } | null = null;
  for (const a of agents) {
    const parts = parseVersion(a.app_version);
    if (parts && (!best || compareVersions(parts, best.parts) > 0)) best = { v: a.app_version!, parts };
  }
  return best?.v ?? null;
}

// "Update app": the phone runs an older version than the newest one reported.
export function needsAppUpdate(a: AgentHealth, newest: string | null): boolean {
  const mine = parseVersion(a.app_version);
  const latest = parseVersion(newest);
  return !!mine && !!latest && compareVersions(mine, latest) < 0;
}

// ---------- misc ----------

export function pct(x: number | null | undefined): string {
  return `${Math.round((x ?? 0) * 100)}%`;
}

// The server's "now", moved on by the time since the fetch.
export function serverNow(report: Pick<HealthReport, "generated_at"> | null, nowMs: number, fetchedAt: number): number {
  return report ? Date.parse(report.generated_at) + Math.max(0, nowMs - fetchedAt) : nowMs;
}
