// Run with `npm test` (Node's built-in runner; Node strips the types).
import { test } from "node:test";
import assert from "node:assert/strict";
import type { AgentHealth, HealthIssue } from "@/lib/api";
import {
  avatarIndex,
  compareVersions,
  defaultTab,
  deviceLine,
  fixMessage,
  formatMinutes,
  inTab,
  initials,
  matchesSearch,
  missingPermissions,
  needsAppUpdate,
  newestAppVersion,
  officeHoursLabel,
  offlineTodayText,
  parseTab,
  parseVersion,
  permissionItems,
  phoneName,
  rightNow,
  setupChecklist,
  slotsSummary,
  sortAgents,
  tabCounts,
  tabsFor,
  timelineLabels,
  todaySlots,
} from "./logic.ts";

const issue = (code: string, severity: HealthIssue["severity"], fix = `fix ${code}`): HealthIssue => ({
  code,
  severity,
  title: code,
  detail: `${code} detail`,
  fix,
});

function agent(over: Partial<AgentHealth> & { name: string }): AgentHealth {
  return {
    user_id: over.name.toLowerCase(),
    answered_calls: 10,
    recordings: 9,
    missing: 1,
    uploading: 0,
    coverage: 0.9,
    recording_badge: "good",
    last_synced_at: "2026-11-17T11:00:00+05:30",
    last_call_at: null,
    status: "online",
    offline_since: null,
    app_active: true,
    offline_count_today: 0,
    offline_minutes_today: 0,
    offline_count_7d: 0,
    online_rate_7d: 1,
    calls_after_hours_7d: 0,
    checks_today: [],
    issues: [],
    app_version: "1.3.0",
    recording_sources: { whatsapp_tracking: true, notification_access: true },
    contacts_permission: true,
    ...over,
  };
}

const zara = agent({ name: "Zara" }); // online, healthy
const anil = agent({ name: "anil" }); // online, healthy (lower-case: sort ignores case)
const lowOnly = agent({ name: "Lekha", issues: [issue("setup_not_reported", "low")] });
const medium = agent({ name: "Manu", issues: [issue("recording_gaps", "medium")] });
const mediumTwo = agent({
  name: "Nisha",
  issues: [issue("recording_gaps", "medium"), issue("app_outdated", "medium")],
});
const highOnline = agent({ name: "Hari", issues: [issue("notification_access_off", "high")] });
const offline = agent({
  name: "Rincy Thomas",
  status: "offline",
  app_active: false,
  offline_since: "2026-11-17T11:05:00+05:30",
  issues: [issue("offline", "high", "Open Dialync and check it's connected"), issue("recording_gaps", "medium", "Turn on call recording"), issue("setup_not_reported", "low")],
});
const never = agent({
  name: "Bala",
  status: "never_synced",
  app_active: false,
  last_synced_at: null,
  issues: [issue("never_synced", "high")],
  recording_sources: null,
  app_version: null,
  contacts_permission: null,
});
const all = [zara, lowOnly, medium, anil, offline, mediumTwo, never, highOnline];

test("sorting: down first, then severity, then issue count, then name", () => {
  assert.deepEqual(
    sortAgents(all).map((a) => a.name),
    ["Rincy Thomas", "Bala", "Hari", "Nisha", "Manu", "Lekha", "anil", "Zara"]
  );
});

test("tab counts and filtering in office hours", () => {
  assert.deepEqual(tabsFor(true), ["attention", "all", "online", "offline"]);
  assert.deepEqual(tabCounts(all, true), { attention: 5, all: 8, online: 6, offline: 1 });
  assert.deepEqual(
    all.filter((a) => inTab(a, "attention")).map((a) => a.name).sort(),
    ["Bala", "Hari", "Manu", "Nisha", "Rincy Thomas"]
  );
  // Low-only issues don't need attention.
  assert.equal(inTab(lowOnly, "attention"), false);
});

test("tabs off hours: Off hours replaces Online/Offline", () => {
  const off = all.map((a) => (a.status === "never_synced" ? a : { ...a, status: "off_hours" as const }));
  assert.deepEqual(tabsFor(false), ["attention", "all", "off_hours"]);
  assert.deepEqual(tabCounts(off, false), { attention: 5, all: 8, off_hours: 7 });
  assert.equal(parseTab("online", false), null);
  assert.equal(parseTab("off_hours", false), "off_hours");
  assert.equal(parseTab("bogus", true), null);
});

test("default tab: Needs attention when anyone qualifies, else All", () => {
  assert.equal(defaultTab(all), "attention");
  assert.equal(defaultTab([zara, anil, lowOnly]), "all");
});

test("search filters by name, case-insensitive, trimmed", () => {
  assert.deepEqual(all.filter((a) => matchesSearch(a, "  rin ")).map((a) => a.name), ["Rincy Thomas"]);
  assert.equal(all.filter((a) => matchesSearch(a, "")).length, all.length);
  assert.equal(all.filter((a) => matchesSearch(a, "nobody")).length, 0);
});

test("right now counts", () => {
  assert.deepEqual(rightNow(all), { total: 8, online: 6, offline: 1, never: 1, appsActive: 6, attention: 5 });
});

test("attention empty state: nobody qualifies with only low issues", () => {
  assert.equal(rightNow([zara, lowOnly]).attention, 0);
});

test("copy message: high/medium fixes only, numbered, first name", () => {
  assert.equal(
    fixMessage(offline),
    "Hi Rincy, a quick Dialync check on your phone:\n1. Open Dialync and check it's connected\n2. Turn on call recording\nThanks!"
  );
  assert.equal(fixMessage(lowOnly), null);
  assert.equal(fixMessage(zara), null);
});

test("today's slots: checks, later today and missing data", () => {
  const slots = ["2026-11-17T09:45:00+05:30", "2026-11-17T10:15:00+05:30", "2026-11-17T10:45:00+05:30", "2026-11-17T11:15:00+05:30"];
  const now = Date.parse("2026-11-17T10:50:00+05:30");
  const s = todaySlots(slots, [
    { slot_at: "2026-11-17T04:15:00Z", status: "online" }, // 09:45 IST in UTC
    { slot_at: "2026-11-17T10:15:00+05:30", status: "offline" },
  ], now);
  assert.deepEqual(s.map((x) => x.state), ["online", "offline", "none", "upcoming"]);
  assert.equal(slotsSummary(s), "Today's checks: 1 online, 1 offline, 1 no data, 1 later today");
  assert.equal(slotsSummary([]), "No office hours today");
});

test("offline-today line and minutes format", () => {
  assert.equal(formatMinutes(65), "1h 05m");
  assert.equal(formatMinutes(45), "45m");
  assert.equal(offlineTodayText({ ...offline, offline_count_today: 2, offline_minutes_today: 65 }), "Offline 2× · 1h 05m");
  assert.equal(offlineTodayText(zara), null);
});

test("office hours labels: weekday, Saturday, Sunday, older backend", () => {
  const wk = { start: "2026-11-17T09:45:00+05:30", end: "2026-11-17T18:00:00+05:30" };
  assert.equal(officeHoursLabel(wk, ["x"]), "Office hours 9:45 AM – 6:00 PM");
  const sat = { start: "2026-11-21T09:45:00+05:30", end: "2026-11-21T15:30:00+05:30" };
  assert.equal(officeHoursLabel(sat, ["x"]), "Office hours 9:45 AM – 3:30 PM");
  assert.equal(officeHoursLabel(null, []), "No office hours today");
  assert.equal(officeHoursLabel(undefined, ["2026-11-17T09:45:00+05:30"]), "Office hours from 9:45 AM");
  const slots = Array.from({ length: 17 }, (_, i) => new Date(Date.parse(wk.start) + i * 30 * 60_000).toISOString());
  assert.deepEqual(timelineLabels(wk, slots), ["9:45 AM", "1:45 PM", "6:00 PM"]);
  assert.equal(timelineLabels(null, []), null);
});

test("avatar colour is stable and in range; initials", () => {
  assert.equal(avatarIndex("abc-123"), avatarIndex("abc-123"));
  const seen = new Set(Array.from({ length: 50 }, (_, i) => avatarIndex(`agent-${i}`)));
  assert.ok([...seen].every((i) => i >= 0 && i < 6));
  assert.ok(seen.size > 3);
  assert.equal(initials("Rincy Thomas"), "RT");
  assert.equal(initials("bala"), "BA");
  assert.equal(initials("  "), "?");
});

test("phone setup checklist", () => {
  assert.deepEqual(setupChecklist(zara).map((c) => c.state), ["ok", "ok", "ok", "ok"]);
  assert.deepEqual(setupChecklist(never).map((c) => c.state), ["unknown", "ok", "unknown", "unknown"]);
  const broken = agent({
    name: "X",
    recording_badge: "low",
    recording_sources: { whatsapp_tracking: true, notification_access: false },
    contacts_permission: false,
  });
  assert.deepEqual(setupChecklist(broken).map((c) => c.state), ["fix", "fix", "ok", "fix"]);
  const old = agent({ name: "Y", recording_sources: null, recording_badge: "no_calls", contacts_permission: null });
  assert.deepEqual(setupChecklist(old).map((c) => c.state), ["unknown", "unknown", "fix", "unknown"]);
});

test("contacts access: Granted / Missing / Unknown (old app)", () => {
  const contacts = (a: AgentHealth) => setupChecklist(a)[3];
  assert.deepEqual(
    [true, false, null, undefined].map((v) => {
      const c = contacts(agent({ name: "C", contacts_permission: v }));
      return [c.label, c.state];
    }),
    [
      ["Contacts access: Granted", "ok"],
      ["Contacts access: Missing", "fix"],
      ["Contacts access: Unknown (old app)", "unknown"],
      ["Contacts access: Unknown (old app)", "unknown"], // an older backend leaves the field out
    ],
  );
  // It never changes the status the agent shows.
  const missing = agent({ name: "M", contacts_permission: false });
  assert.equal(missing.status, "online");
});

// ---------- phone: versions, model, permissions ----------

const reported = agent({
  name: "R",
  app_version: "1.3.3",
  app_build: 7,
  android_version: "14",
  sdk_int: 34,
  manufacturer: "samsung",
  model: "SM-A156E",
  permissions: [
    { key: "call_log", granted: true, label: "Call log" },
    { key: "all_files_access", granted: true, label: "Files: All files access" },
    { key: "battery_unrestricted", granted: false, label: "Battery: Unrestricted" },
    { key: "notification_listener", granted: false, label: "Notification access" }, // WhatsApp tracking off: not counted
    { key: "cube_installed", granted: true, label: "Cube ACR installed" },
    { key: "exact_alarms", granted: false, label: "exact_alarms" }, // the backend labels unknown keys with the key
  ],
  missing_permissions: ["battery_unrestricted", "exact_alarms"],
});

test("device line: App · Android · manufacturer + model, parts left out when unknown", () => {
  assert.equal(deviceLine(reported), "App 1.3.3 · Android 14 · Samsung SM-A156E");
  assert.equal(deviceLine(agent({ name: "O", app_version: "1.2.0" })), "App 1.2.0"); // old app, old backend
  assert.equal(deviceLine(agent({ name: "N", app_version: null })), null);
  assert.equal(phoneName({ manufacturer: "Google", model: "Google Pixel 8" }), "Google Pixel 8");
  assert.equal(phoneName({ manufacturer: "Xiaomi", model: null }), "Xiaomi");
  assert.equal(phoneName({ manufacturer: "  ", model: "CPH2491" }), "CPH2491");
});

test("permissions: the backend's labels (else the key), Missing first", () => {  assert.deepEqual(
    permissionItems(reported)!.map((p) => [p.label, p.state]),
    [
      ["Battery: Unrestricted", "missing"],
      ["exact_alarms", "missing"],
      ["Notification access", "off"], // not granted, but the backend doesn't count it
      ["Call log", "granted"],
      ["Files: All files access", "granted"],
      ["Cube ACR installed", "granted"],
    ],
  );
  assert.equal(permissionItems(agent({ name: "Old" })), null); // Unknown (old app)
  // No label (or a blank one) from the backend: the key is shown.
  const unlabelled = agent({ name: "U", permissions: [{ key: "call_log", granted: false }, { key: "x_new", granted: true, label: " " }] });
  assert.deepEqual(permissionItems(unlabelled)!.map((p) => p.label), ["call_log", "x_new"]);
  assert.deepEqual(missingPermissions(reported), ["battery_unrestricted", "exact_alarms"]);
  // An older backend without missing_permissions: derived from permissions.
  assert.deepEqual(missingPermissions({ ...reported, missing_permissions: undefined }), [
    "battery_unrestricted",
    "notification_listener",
    "exact_alarms",
  ]);
  // ...and then every key not granted shows as Missing.
  assert.deepEqual(
    permissionItems({ ...reported, missing_permissions: undefined })!.filter((p) => p.state === "missing").map((p) => p.key),
    ["battery_unrestricted", "notification_listener", "exact_alarms"],
  );
  assert.deepEqual(missingPermissions(agent({ name: "Old" })), []);
});

test("Update app: older than the newest version any phone reports", () => {
  assert.deepEqual(parseVersion("1.3.10"), [1, 3, 10]);
  assert.equal(parseVersion("1.3-beta"), null);
  assert.equal(parseVersion(null), null);
  assert.ok(compareVersions([1, 3, 10], [1, 3, 9]) > 0);
  assert.equal(compareVersions([1, 3], [1, 3, 0]), 0);
  const agents = [
    agent({ name: "A", app_version: "1.3.9" }),
    agent({ name: "B", app_version: "1.3.10" }),
    agent({ name: "C", app_version: "dev" }),
    agent({ name: "D", app_version: null }),
  ];
  const newest = newestAppVersion(agents);
  assert.equal(newest, "1.3.10");
  assert.deepEqual(agents.map((a) => needsAppUpdate(a, newest)), [true, false, false, false]);
  assert.equal(newestAppVersion([agent({ name: "X", app_version: null })]), null);
  assert.equal(needsAppUpdate(agents[0], null), false);
  // It never changes the status the agent shows.
  assert.equal(agents[0].status, "online");
});
