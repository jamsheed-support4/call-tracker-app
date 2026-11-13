"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  getCalls,
  getHealth,
  ensureSession,
  isUnauthorized,
  type AgentHealth,
  type HealthReport,
  type RecordingBadge,
  type RecordingSources,
  type SyncBadge,
} from "@/lib/api";
import Badge, { type Tone } from "@/app/_components/Badge";
import Card from "@/app/_components/Card";
import StatCard from "@/app/_components/StatCard";
import { Stacked, TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { ErrorState, LoadingRows, StatePanel } from "@/app/_components/TableState";
import { formatCount } from "@/app/_components/format";

const TABLE_COLUMNS = 7;

// The WhatsApp activity checks always look back this far, whatever the report's window.
const WHATSAPP_CHECK_DAYS = 7;
const DAY_MS = 24 * 60 * 60 * 1000;
// Enough newest calls to find a recording among; a phone with this many
// WhatsApp calls and no recording in them is a real gap anyway.
const WHATSAPP_CHECK_LIMIT = 500;

const RECORDING_BADGES: Record<RecordingBadge, { label: string; tone: Tone; severity: number }> = {
  none: { label: "None", tone: "danger", severity: 3 },
  low: { label: "Low", tone: "warning", severity: 2 },
  good: { label: "Good", tone: "success", severity: 0 },
  no_calls: { label: "No calls", tone: "muted", severity: 0 },
};

const SYNC_BADGES: Record<SyncBadge, { label: string; tone: Tone; severity: number }> = {
  critical: { label: "Critical", tone: "danger", severity: 3 },
  stale: { label: "Stale", tone: "warning", severity: 2 },
  no_data: { label: "Never synced", tone: "muted", severity: 1 },
  active: { label: "Active", tone: "success", severity: 0 },
};

// Per agent: whether their active phone sent any WhatsApp call, and any WhatsApp
// recording, in the last WHATSAPP_CHECK_DAYS. Only checked for phones that
// report WhatsApp tracking or recording as on.
type WhatsAppActivity = Record<string, { calls: boolean; recordings: boolean }>;

// Something about the phone's WhatsApp setup needs looking at.
type SetupIssue =
  | "no_notification_access"
  | "notifications_suspect"
  | "no_whatsapp_calls"
  | "no_whatsapp_recordings";

// Shown in this order under the badge.
const FLAG_LABELS: Record<Exclude<SetupIssue, "no_notification_access">, string> = {
  notifications_suspect: "WhatsApp notifications may be off",
  no_whatsapp_calls: `No WhatsApp call in ${WHATSAPP_CHECK_DAYS} days`,
  no_whatsapp_recordings: `No WhatsApp recording in ${WHATSAPP_CHECK_DAYS} days`,
};

function setupIssues(a: AgentHealth, activity: WhatsAppActivity | null): SetupIssue[] {
  const src = a.recording_sources;
  if (!src) return [];
  const issues: SetupIssue[] = [];
  // Without notification access the app can't see WhatsApp calls, which only
  // matters while tracking is on.
  if (src.whatsapp_tracking && src.notification_access === false) issues.push("no_notification_access");
  // The app sees signs that WhatsApp's own call notifications are turned off.
  if (src.whatsapp_notifications_suspect === true) issues.push("notifications_suspect");
  const seen = activity?.[a.user_id];
  if (seen) {
    if (src.whatsapp_tracking && !seen.calls) issues.push("no_whatsapp_calls");
    if (src.whatsapp_recording && !seen.recordings) issues.push("no_whatsapp_recordings");
  }
  return issues;
}

// Worst problem first, then most total trouble, then name. A WhatsApp setup
// issue weighs like a warning badge.
function byWorstFirst(activity: WhatsAppActivity | null) {
  const severities = (h: AgentHealth) => [
    RECORDING_BADGES[h.recording_badge].severity,
    SYNC_BADGES[h.sync_badge].severity,
    setupIssues(h, activity).length > 0 ? 2 : 0,
  ];
  const sum = (s: number[]) => s.reduce((x, y) => x + y, 0);
  return (a: AgentHealth, b: AgentHealth): number => {
    const sa = severities(a);
    const sb = severities(b);
    return Math.max(...sb) - Math.max(...sa) || sum(sb) - sum(sa) || a.name.localeCompare(b.name);
  };
}

export default function HealthPage() {
  const router = useRouter();
  const [report, setReport] = useState<HealthReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0); // bumped by "Try again" to re-run the fetch below
  const [activity, setActivity] = useState<WhatsAppActivity | null>(null);
  const [activityFailed, setActivityFailed] = useState(false);

  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    getHealth()
      .then(setReport)
      .catch((e) => {
        if (!isUnauthorized(e)) setError(e.message); // 401 → already redirecting
      })
      .finally(() => setLoading(false));
  }, [retry]);

  // The 7-day WhatsApp checks: one calls query per phone with WhatsApp tracking
  // or recording on, up to the report's own timestamp.
  useEffect(() => {
    if (!report) return;
    const watched = report.agents.filter(
      (a) => a.recording_sources?.whatsapp_tracking || a.recording_sources?.whatsapp_recording,
    );
    const until = report.generated_at;
    const since = new Date(Date.parse(until) - WHATSAPP_CHECK_DAYS * DAY_MS).toISOString();
    let cancelled = false;
    Promise.all(
      watched.map((a) =>
        getCalls({
          user_id: a.user_id,
          channel: "whatsapp",
          start_date: since,
          end_date: until,
          limit: WHATSAPP_CHECK_LIMIT,
        }).then(
          (p) =>
            [a.user_id, { calls: p.total > 0, recordings: p.items.some((c) => c.recording_status === "uploaded") }] as const,
        ),
      ),
    )
      .then((entries) => {
        if (cancelled) return;
        setActivity(Object.fromEntries(entries));
        setActivityFailed(false);
      })
      .catch((e) => {
        if (!cancelled && !isUnauthorized(e)) setActivityFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [report]);

  const agents = report ? [...report.agents].sort(byWorstFirst(activity)) : [];
  const days = report?.days ?? 7;

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {report && agents.length > 0 && <Summary agents={agents} activity={activity} />}

      <Card>
        <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
          <h2 className="text-h4 text-ink">Agent health</h2>
          <span className="text-body text-muted">Last {days} days</span>
        </div>

        <div className="mt-[20px] overflow-x-auto">
          {error ? (
            <ErrorState
              title="Couldn't load health"
              message={error}
              onRetry={() => setRetry((n) => n + 1)}
            />
          ) : !loading && agents.length === 0 ? (
            <StatePanel icon="health" title="No active agents">
              <p>
                <Link href="/agents" className="font-bold text-primary-ink underline">
                  Add or enable one
                </Link>{" "}
                to start monitoring recording coverage and phone sync.
              </p>
            </StatePanel>
          ) : (
            <Table>
              <THead>
                <Th>Agent</Th>
                <Th>Phone calls ({days}d)</Th>
                <Th>Recordings</Th>
                <Th>Recording</Th>
                <Th>Phone setup</Th>
                <Th>Last seen</Th>
                <Th>Sync</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {agents.map((a) => (
                    <Tr key={a.user_id} onClick={() => router.push(`/agents/${a.user_id}`)}>
                      <Td>
                        <Link
                          href={`/agents/${a.user_id}`}
                          onClick={(e) => e.stopPropagation()}
                          className="font-bold text-ink hover:text-primary-ink"
                        >
                          {a.name}
                        </Link>
                      </Td>
                      <Td className="text-muted">{formatCount(a.answered_calls)}</Td>
                      <Td>
                        {a.answered_calls === 0 ? (
                          <span className="text-muted">—</span>
                        ) : (
                          <Stacked
                            primary={`${formatCount(a.recordings)} · ${Math.round((a.coverage ?? 0) * 100)}%`}
                            secondary={a.uploading > 0 ? `${formatCount(a.uploading)} uploading` : ""}
                          />
                        )}
                      </Td>
                      <Td>
                        <Badge tone={RECORDING_BADGES[a.recording_badge].tone}>
                          {RECORDING_BADGES[a.recording_badge].label}
                        </Badge>
                      </Td>
                      <Td>
                        <PhoneSetup sources={a.recording_sources} issues={setupIssues(a, activity)} />
                      </Td>
                      <Td className="whitespace-nowrap text-muted">
                        {a.last_synced_at ? (
                          <span title={formatIst(a.last_synced_at)}>
                            {timeAgo(a.last_synced_at, report!.generated_at)}
                          </span>
                        ) : (
                          "—"
                        )}
                      </Td>
                      <Td>
                        <Badge tone={SYNC_BADGES[a.sync_badge].tone}>
                          {SYNC_BADGES[a.sync_badge].label}
                        </Badge>
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              )}
            </Table>
          )}
        </div>
      </Card>

      {report && agents.length > 0 && (
        <p className="text-small text-muted">
          Phone calls = answered phone calls in the last {days} days (missed/zero-length calls excluded); Recordings
          and Recording are for those phone calls. Recording: Good ≥ 80% coverage. Calls received in the last hour
          that are still uploading aren&apos;t counted as missing. Phone setup = what the agent&apos;s active phone
          last reported (&quot;Not reported&quot; for app versions without WhatsApp support); hover or click the badge
          for the details. The WhatsApp flags look
          at the last {WHATSAPP_CHECK_DAYS} days. Last seen = when the phone last contacted the server (a call or an
          automatic heartbeat); Stale after 24h, Critical after 72h.
          {activityFailed && " Couldn't check recent WhatsApp activity, so those flags aren't shown."}
        </p>
      )}
    </div>
  );
}

// The banner's counts, now as kit counter tiles. Same expressions as before —
// only where they render has changed.
function Summary({ agents, activity }: { agents: AgentHealth[]; activity: WhatsAppActivity | null }) {
  const gaps = agents.filter((a) => a.recording_badge === "none" || a.recording_badge === "low").length;
  const notSynced = agents.filter((a) => a.sync_badge === "stale" || a.sync_badge === "critical").length;
  const critical = agents.filter((a) => a.sync_badge === "critical").length;
  const never = agents.filter((a) => a.sync_badge === "no_data").length;
  const whatsappIssues = agents.filter((a) => setupIssues(a, activity).length > 0).length;
  const healthy = gaps + notSynced + never + whatsappIssues === 0;

  return (
    <div className="flex flex-col gap-gutter">
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-2 lg:grid-cols-5">
        <StatCard label="Active agents" value={formatCount(agents.length)} />
        <StatCard label="Recording gaps" value={formatCount(gaps)} />
        <StatCard
          label="Not synced 24h+"
          value={formatCount(notSynced)}
          sub={critical ? `${formatCount(critical)} over 72h` : undefined}
        />
        <StatCard label="Never synced" value={formatCount(never)} />
        <StatCard label="WhatsApp setup issues" value={formatCount(whatsappIssues)} />
      </div>
      {healthy && (
        // Zeros alone would read as missing data, so say it plainly.
        <p className="rounded-control bg-success-tint px-[16px] py-[10px] text-body text-success-ink">
          All agents look healthy.
        </p>
      )}
    </div>
  );
}

// One word on the phone's WhatsApp setup. Notification access only matters
// while tracking is on: it's how the app sees WhatsApp calls.
function setupStatus(src?: RecordingSources | null): { label: string; tone: Tone } {
  if (!src || src.whatsapp_tracking === undefined) return { label: "Not reported", tone: "muted" };
  if (!src.whatsapp_tracking) return { label: "WhatsApp off", tone: "muted" };
  if (src.notification_access === false) return { label: "No notification access", tone: "danger" };
  if (src.notification_access) return { label: "WhatsApp OK", tone: "success" };
  return { label: "Not reported", tone: "muted" };
}

// A compact status badge with any 7-day flags as small warning text under it.
// The full reported setup is in a tooltip on hover, focus or click.
function PhoneSetup({ sources, issues }: { sources?: RecordingSources | null; issues: SetupIssue[] }) {
  const status = setupStatus(sources);
  const flags = issues.filter((i): i is keyof typeof FLAG_LABELS => i !== "no_notification_access");
  const badge = (
    <Badge tone={status.tone} className="whitespace-nowrap normal-case!">
      {status.label}
    </Badge>
  );
  return (
    <div className="flex flex-col items-start gap-[4px]">
      {sources ? <SetupDetails sources={sources}>{badge}</SetupDetails> : badge}
      {flags.map((f) => (
        <span key={f} className="whitespace-nowrap text-small text-warning-ink">
          {FLAG_LABELS[f]}
        </span>
      ))}
    </div>
  );
}

const TOOLTIP_WIDTH = 240;

// The badge as a button showing the phone's four setup values. Hover or focus
// shows it; a click pins it until a click outside or Escape. The panel is fixed
// to the viewport so the table's horizontal scroll box can't clip it.
function SetupDetails({ sources, children }: { sources: RecordingSources; children: ReactNode }) {
  const id = useId();
  const triggerRef = useRef<HTMLButtonElement>(null);
  const [hovered, setHovered] = useState(false);
  const [pinned, setPinned] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; above: boolean } | null>(null);
  const open = hovered || pinned;

  const place = () => {
    const r = triggerRef.current?.getBoundingClientRect();
    if (!r) return;
    const above = r.bottom + 200 > window.innerHeight; // room for the five-row panel
    setPos({
      top: above ? r.top - 6 : r.bottom + 6,
      left: Math.max(8, Math.min(r.left, window.innerWidth - TOOLTIP_WIDTH - 8)),
      above,
    });
  };

  useEffect(() => {
    if (!open) return;
    const hide = () => {
      setHovered(false);
      setPinned(false);
    };
    const onPointerDown = (e: MouseEvent) => {
      if (!triggerRef.current?.contains(e.target as Node)) hide();
    };
    const onKeyDown = (e: KeyboardEvent) => e.key === "Escape" && hide();
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    // A fixed panel would drift away from its badge on scroll; just close it.
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
    };
  }, [open]);

  const onOff = (v?: boolean) => (v === undefined ? "—" : v ? "On" : "Off");
  // [label, value, tone of the value when it's a problem]
  const rows: [string, string, ("danger" | "warning")?][] = [
    ["Phone calls", sources.phone_calls === "cube" ? "Cube ACR" : sources.phone_calls === "dialer" ? "Dialer" : "—"],
    ["WhatsApp tracking", onOff(sources.whatsapp_tracking)],
    [
      "Notification access",
      sources.notification_access === undefined ? "—" : sources.notification_access ? "Granted" : "Missing",
      sources.notification_access === false ? "danger" : undefined,
    ],
    [
      "WhatsApp notifications",
      sources.whatsapp_notifications_suspect == null
        ? "—"
        : sources.whatsapp_notifications_suspect
          ? "May be off"
          : "OK",
      sources.whatsapp_notifications_suspect ? "warning" : undefined,
    ],
    ["WhatsApp recording", onOff(sources.whatsapp_recording)],
  ];

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-describedby={open ? id : undefined}
        aria-expanded={pinned}
        className="cursor-pointer rounded-control focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
        onMouseEnter={() => {
          place();
          setHovered(true);
        }}
        onMouseLeave={() => setHovered(false)}
        onFocus={() => {
          place();
          setHovered(true);
        }}
        onBlur={() => {
          setHovered(false);
          setPinned(false);
        }}
        onClick={() => {
          place();
          setPinned((p) => !p);
        }}
      >
        {children}
      </button>
      {open && pos && (
        <div
          id={id}
          role="tooltip"
          style={{ top: pos.top, left: pos.left, width: TOOLTIP_WIDTH }}
          className={`fixed z-40 rounded-card border border-line bg-elevated p-[12px] shadow-popover ${
            pos.above ? "-translate-y-full" : ""
          }`}
        >
          <dl className="grid grid-cols-[auto_1fr] items-center gap-x-[12px] gap-y-[4px] text-small">
            {rows.map(([label, value, problem]) => (
              <div key={label} className="contents">
                <dt className="whitespace-nowrap text-muted">{label}</dt>
                <dd
                  className={`whitespace-nowrap font-bold ${
                    problem === "danger" ? "text-danger-ink" : problem === "warning" ? "text-warning-ink" : "text-ink"
                  }`}
                >
                  {value}
                </dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </>
  );
}

// Relative to the report's own timestamp, so it agrees with the server-computed badges.
function timeAgo(iso: string, nowIso: string): string {
  const mins = Math.max(0, Math.floor((Date.parse(nowIso) - Date.parse(iso)) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

function formatIst(iso: string): string {
  return new Date(iso).toLocaleString("en-IN", {
    timeZone: "Asia/Kolkata",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }) + " IST";
}
