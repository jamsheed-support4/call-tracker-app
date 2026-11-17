"use client";

import { Fragment, useCallback, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import {
  getHealth,
  ensureSession,
  isUnauthorized,
  type AgentHealth,
  type AgentStatus,
  type HealthIssue,
  type HealthReport,
  type RecordingBadge,
  type RecordingSources,
  type Severity,
} from "@/lib/api";
import Badge, { type Tone } from "@/app/_components/Badge";
import Card from "@/app/_components/Card";
import StatCard from "@/app/_components/StatCard";
import Tooltip from "@/app/_components/Tooltip";
import { TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { ErrorState, LoadingRows, StatePanel } from "@/app/_components/TableState";
import { formatCount } from "@/app/_components/format";
import { ago, istClock, istFull, istSince, useLiveRefresh, useNow } from "@/app/_components/live";

const TABLE_COLUMNS = 8;

const RECORDING_BADGES: Record<RecordingBadge, { label: string; tone: Tone }> = {
  none: { label: "None", tone: "danger" },
  low: { label: "Low", tone: "warning" },
  good: { label: "Good", tone: "success" },
  no_calls: { label: "No calls", tone: "muted" },
};

const STATUS_BADGES: Record<AgentStatus, { label: string; tone: Tone; className?: string }> = {
  online: { label: "Online", tone: "success" },
  offline: { label: "Offline", tone: "danger" },
  off_hours: { label: "Off hours", tone: "muted" },
  // Red outline: a setup problem, not a live outage.
  never_synced: { label: "Never synced", tone: "danger", className: "bg-transparent! ring-1 ring-danger" },
};

const SEVERITY_TONE: Record<Severity, Tone> = { high: "danger", medium: "warning", low: "muted" };
const SEVERITY_DOT: Record<Severity, string> = { high: "bg-danger", medium: "bg-warning", low: "bg-muted" };
const SEVERITY_RANK: Record<Severity, number> = { high: 0, medium: 1, low: 2 };

// Issues about the phone's WhatsApp setup (the "WhatsApp setup issues" card and
// the warning lines under the Phone setup badge).
const WHATSAPP_CODES = new Set([
  "notification_access_off",
  "whatsapp_notifications_off",
  "no_whatsapp_calls",
  "no_whatsapp_recordings",
]);
const SETUP_FLAG_CODES = new Set(["whatsapp_notifications_off", "no_whatsapp_calls", "no_whatsapp_recordings"]);

// What a summary card filters the table to.
type Filter = "online" | "offline" | "episodes" | "gaps" | "never" | "whatsapp";

const FILTER_LABELS: Record<Filter, string> = {
  online: "Online now",
  offline: "Offline now",
  episodes: "Went offline today",
  gaps: "Recording gaps",
  never: "Never synced",
  whatsapp: "WhatsApp setup issues",
};

function hasGap(a: AgentHealth) {
  return a.recording_badge === "none" || a.recording_badge === "low";
}

function hasWhatsAppIssue(a: AgentHealth) {
  return a.issues.some((i) => WHATSAPP_CODES.has(i.code));
}

function matches(a: AgentHealth, filter: Filter | null, officeNow: boolean): boolean {
  switch (filter) {
    case null:
      return true;
    // Off hours there's no online/offline: the card counts running apps instead.
    case "online":
      return officeNow ? a.status === "online" : a.app_active;
    case "offline":
      return a.status === "offline";
    case "episodes":
      return a.offline_count_today > 0;
    case "gaps":
      return hasGap(a);
    case "never":
      return a.status === "never_synced";
    case "whatsapp":
      return hasWhatsAppIssue(a);
  }
}

// Offline and Never synced first, then most high-severity issues, then name.
function byUrgency(a: AgentHealth, b: AgentHealth): number {
  const down = (h: AgentHealth) => (h.status === "offline" || h.status === "never_synced" ? 0 : 1);
  const high = (h: AgentHealth) => h.issues.filter((i) => i.severity === "high").length;
  return down(a) - down(b) || high(b) - high(a) || a.name.localeCompare(b.name);
}

function worst(issues: HealthIssue[]): Severity | null {
  return issues.reduce<Severity | null>(
    (w, i) => (w === null || SEVERITY_RANK[i.severity] < SEVERITY_RANK[w] ? i.severity : w),
    null
  );
}

function pct(x: number | null | undefined): string {
  return `${Math.round((x ?? 0) * 100)}%`;
}

function plural(n: number, word: string): string {
  return `${formatCount(n)} ${word}${n === 1 ? "" : "s"}`;
}

export default function HealthPage() {
  const [report, setReport] = useState<HealthReport | null>(null);
  const [fetchedAt, setFetchedAt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const now = useNow();

  // Status is computed by the server on every request; refetch every 60 s and on focus.
  const load = useCallback(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    getHealth()
      .then((r) => {
        setReport(r);
        setFetchedAt(Date.now());
        setError(null);
      })
      .catch((e) => {
        if (!isUnauthorized(e)) setError(e.message); // 401 → already redirecting
      })
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);
  useLiveRefresh(load);

  // /health#agent-<id> (from an alert): open that agent's row and scroll to it.
  useEffect(() => {
    if (!report) return;
    const openFromHash = () => {
      const m = window.location.hash.match(/^#agent-(.+)$/);
      if (!m) return;
      const id = decodeURIComponent(m[1]);
      setFilter(null);
      setExpanded((s) => new Set(s).add(id));
      requestAnimationFrame(() =>
        document.getElementById(`agent-${id}`)?.scrollIntoView({ behavior: "smooth", block: "center" })
      );
    };
    openFromHash();
    window.addEventListener("hashchange", openFromHash);
    return () => window.removeEventListener("hashchange", openFromHash);
    // Only once the first report is in; later refetches keep the user's own choices.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [report === null]);

  // The server's "now", moved on by the time since the fetch, so "seen 5m ago"
  // keeps counting between refetches and agrees with the server's status.
  const serverNow = report ? Date.parse(report.generated_at) + Math.max(0, now - fetchedAt) : now;
  const officeNow = report?.office_hours_now ?? true;
  const all = report ? [...report.agents].sort(byUrgency) : [];
  const agents = all.filter((a) => matches(a, filter, officeNow));
  const days = report?.days ?? 7;

  const toggle = (id: string) =>
    setExpanded((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {report && all.length > 0 && (
        <Summary
          agents={all}
          officeNow={officeNow}
          filter={filter}
          onFilter={(f) => setFilter((cur) => (cur === f ? null : f))}
        />
      )}

      <Card>
        <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
          <div className="flex flex-wrap items-baseline gap-x-[12px] gap-y-[4px]">
            <h2 className="text-h4 text-ink">Agent health</h2>
            {filter && (
              <button
                type="button"
                onClick={() => setFilter(null)}
                className="text-small font-bold text-primary-ink hover:underline"
              >
                {FILTER_LABELS[filter]} · {formatCount(agents.length)} — show all
              </button>
            )}
          </div>
          <span className="text-body text-muted">
            Last {days} days
            {report && (
              <span title={istFull(report.generated_at)}>
                {" "}
                · Updated {ago(now - fetchedAt, true)}
              </span>
            )}
          </span>
        </div>

        <div className="mt-[20px] overflow-x-auto">
          {error && !report ? (
            <ErrorState title="Couldn't load health" message={error} onRetry={load} />
          ) : !loading && all.length === 0 ? (
            <StatePanel icon="health" title="No active agents">
              <p>
                <Link href="/agents" className="font-bold text-primary-ink underline">
                  Add or enable one
                </Link>{" "}
                to start monitoring phone status and recording coverage.
              </p>
            </StatePanel>
          ) : !loading && agents.length === 0 ? (
            <StatePanel icon="health" title={`No agents match “${filter ? FILTER_LABELS[filter] : ""}”`}>
              <p>
                <button type="button" onClick={() => setFilter(null)} className="font-bold text-primary-ink underline">
                  Show all agents
                </button>
              </p>
            </StatePanel>
          ) : (
            <Table>
              <THead>
                <Th>Agent</Th>
                <Th>Status</Th>
                <Th>Offline today</Th>
                <Th>Phone calls ({days}d)</Th>
                <Th>Recordings</Th>
                <Th>Phone setup</Th>
                <Th>Last seen</Th>
                <Th>Issues</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {agents.map((a) => {
                    const open = expanded.has(a.user_id);
                    const detailsId = `agent-${a.user_id}-details`;
                    return (
                      <Fragment key={a.user_id}>
                        <Tr id={`agent-${a.user_id}`} onClick={() => toggle(a.user_id)} className={open ? "bg-canvas/60" : ""}>
                          <Td>
                            <Link
                              href={`/agents/${a.user_id}`}
                              onClick={(e) => e.stopPropagation()}
                              className="font-bold text-ink hover:text-primary-ink"
                            >
                              {a.name}
                            </Link>
                          </Td>
                          <Td>
                            <StatusCell agent={a} now={serverNow} />
                          </Td>
                          <Td>
                            <OfflineToday agent={a} />
                          </Td>
                          <Td>
                            <div className="text-muted">{formatCount(a.answered_calls)}</div>
                            {a.calls_after_hours_7d > 0 && (
                              <div className="whitespace-nowrap text-small text-muted">
                                +{formatCount(a.calls_after_hours_7d)} after hours
                              </div>
                            )}
                          </Td>
                          <Td>
                            <RecordingsCell agent={a} days={days} />
                          </Td>
                          <Td>
                            <PhoneSetup agent={a} />
                          </Td>
                          <Td className="whitespace-nowrap text-muted">
                            {a.last_synced_at ? (
                              <span title={istFull(a.last_synced_at)}>
                                {ago(serverNow - Date.parse(a.last_synced_at))}
                              </span>
                            ) : (
                              "—"
                            )}
                          </Td>
                          <Td>
                            <IssuesButton
                              issues={a.issues}
                              open={open}
                              controls={detailsId}
                              onToggle={() => toggle(a.user_id)}
                            />
                          </Td>
                        </Tr>
                        {open && (
                          <tr id={detailsId} className="border-b border-line-soft bg-canvas/60">
                            <td colSpan={TABLE_COLUMNS} className="px-gutter pb-[20px] pt-[4px]">
                              <AgentDetails agent={a} report={report!} now={serverNow} />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </TBody>
              )}
            </Table>
          )}
        </div>
        {error && report && (
          <p className="px-gutter pb-[16px] text-small text-danger-ink">
            Couldn&apos;t refresh ({error}); showing data from {ago(now - fetchedAt)}.
          </p>
        )}
      </Card>

      {report && all.length > 0 && (
        <p className="text-small text-muted">
          Status is live. In office hours an agent is Online when their phone contacted the server (heartbeat, call
          sync or recording upload) in the last {report.offline_after_minutes} minutes, otherwise Offline; outside
          office hours everyone is &quot;Off hours&quot;, which is never a problem, and the dot shows whether the app
          is still running. Offline today counts office-hour minutes only, from the 30-minute status checks. Phone
          calls = answered phone calls in the last {days} days (&quot;after hours&quot;: outside office hours, last 7
          days); Recordings are for those calls (Good ≥ 80%; calls received in the last hour that are still uploading
          aren&apos;t counted as missing). Phone setup = what the agent&apos;s active phone last reported. Click a row
          for its issues, how to fix them, and today&apos;s check timeline.
        </p>
      )}
    </div>
  );
}

// ---------- summary cards ----------

function Summary({
  agents,
  officeNow,
  filter,
  onFilter,
}: {
  agents: AgentHealth[];
  officeNow: boolean;
  filter: Filter | null;
  onFilter: (f: Filter) => void;
}) {
  const online = agents.filter((a) => a.status === "online").length;
  const offline = agents.filter((a) => a.status === "offline").length;
  const appsActive = agents.filter((a) => a.app_active).length;
  const episodes = agents.reduce((n, a) => n + a.offline_count_today, 0);
  const episodeAgents = agents.filter((a) => a.offline_count_today > 0).length;
  const gaps = agents.filter(hasGap).length;
  const never = agents.filter((a) => a.status === "never_synced").length;
  const whatsapp = agents.filter(hasWhatsAppIssue).length;
  const healthy = agents.every((a) => a.issues.length === 0);
  const active = `${formatCount(appsActive)} app${appsActive === 1 ? "" : "s"} active`;

  const card = (f: Filter | null, node: ReactNode) =>
    f === null ? (
      <div className="grid">{node}</div>
    ) : (
      <button
        type="button"
        aria-pressed={filter === f}
        onClick={() => onFilter(f)}
        className={`grid rounded-tile text-left transition-shadow hover:ring-1 hover:ring-line focus-visible:outline-2 focus-visible:outline-primary ${
          filter === f ? "ring-2! ring-primary!" : ""
        }`}
      >
        {node}
      </button>
    );

  return (
    <div className="flex flex-col gap-gutter">
      {/* Two rows of three: six across truncates the longer labels. */}
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-3">
        {officeNow ? (
          <>
            {card("online", <StatCard label="Online now" value={formatCount(online)} />)}
            {card("offline", <StatCard label="Offline now" value={formatCount(offline)} alert={offline > 0} />)}
          </>
        ) : (
          <>
            {card("online", <StatCard label="Online now" value="Off hours" detail={active} />)}
            {card(null, <StatCard label="Offline now" value="Off hours" detail={active} />)}
          </>
        )}
        {card(
          "episodes",
          <StatCard
            label="Offline episodes today"
            value={formatCount(episodes)}
            detail={episodes ? `${plural(episodeAgents, "agent")}` : undefined}
          />
        )}
        {card("gaps", <StatCard label="Recording gaps" value={formatCount(gaps)} />)}
        {card("never", <StatCard label="Never synced" value={formatCount(never)} />)}
        {card("whatsapp", <StatCard label="WhatsApp setup issues" value={formatCount(whatsapp)} />)}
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

// ---------- cells ----------

function Dot({ className }: { className: string }) {
  return <span aria-hidden="true" className={`inline-block size-[8px] shrink-0 rounded-full ${className}`} />;
}

function StatusCell({ agent: a, now }: { agent: AgentHealth; now: number }) {
  const badge = STATUS_BADGES[a.status];
  return (
    <div className="flex flex-col items-start gap-[4px]">
      <Badge tone={badge.tone} className={`whitespace-nowrap normal-case! ${badge.className ?? ""}`}>
        {badge.label}
      </Badge>
      {a.status === "offline" && a.offline_since && (
        <span className="whitespace-nowrap text-small text-danger-ink" title={istFull(a.offline_since)}>
          since {istSince(a.offline_since, now)}
        </span>
      )}
      {a.status === "off_hours" && a.last_synced_at && (
        <span className="flex items-center gap-[6px] whitespace-nowrap text-small text-muted">
          <Dot className={a.app_active ? "bg-success" : "bg-muted"} />
          {a.app_active
            ? `App active · seen ${ago(now - Date.parse(a.last_synced_at))}`
            : `Last seen ${ago(now - Date.parse(a.last_synced_at))}`}
        </span>
      )}
    </div>
  );
}

function SevenDays({ agent: a }: { agent: AgentHealth }) {
  return (
    <>
      Last 7 days: {plural(a.offline_count_7d, "offline episode")}
      {a.online_rate_7d === null ? " · no office-hour checks yet" : ` · online in ${pct(a.online_rate_7d)} of checks`}
    </>
  );
}

function OfflineToday({ agent: a }: { agent: AgentHealth }) {
  const text =
    a.offline_count_today > 0 ? (
      <span className="whitespace-nowrap font-bold text-ink">
        {formatCount(a.offline_count_today)}× · {formatCount(a.offline_minutes_today)} min
      </span>
    ) : (
      <span className="text-muted">—</span>
    );
  return (
    <Tooltip
      label={`Offline today: ${a.offline_count_today} times, ${a.offline_minutes_today} minutes`}
      content={
        <p>
          <SevenDays agent={a} />. Office-hour minutes only.
        </p>
      }
    >
      {text}
    </Tooltip>
  );
}

function RecordingsCell({ agent: a, days }: { agent: AgentHealth; days: number }) {
  const badge = RECORDING_BADGES[a.recording_badge];
  const waAnswered = a.whatsapp_answered_calls ?? 0;
  const reason =
    a.answered_calls === 0
      ? `No answered phone calls in the last ${days} days, so nothing to record.`
      : `${formatCount(a.recordings)} of ${plural(a.answered_calls, "answered phone call")} ${
          a.answered_calls === 1 ? "has" : "have"
        } a recording (${pct(a.coverage)}). Good is 80% or more.`;
  return (
    <div className="flex flex-col items-start gap-[4px]">
      <Tooltip
        content={
          <div className="flex flex-col gap-[4px]">
            <p>{reason}</p>
            {a.uploading > 0 && <p className="text-muted">{plural(a.uploading, "call")} still uploading (not counted).</p>}
            {waAnswered > 0 && (
              <p className="text-muted">
                WhatsApp: {formatCount(a.whatsapp_recordings ?? 0)} of {formatCount(waAnswered)} recorded (
                {pct(a.whatsapp_coverage)}).
              </p>
            )}
          </div>
        }
      >
        <Badge tone={badge.tone} className="whitespace-nowrap">
          {badge.label}
        </Badge>
      </Tooltip>
      {a.answered_calls > 0 && (
        <span className="whitespace-nowrap text-small text-muted">
          {formatCount(a.recordings)} · {pct(a.coverage)}
          {a.uploading > 0 && ` · ${formatCount(a.uploading)} uploading`}
        </span>
      )}
    </div>
  );
}

// One word on the phone's WhatsApp setup. Notification access only matters
// while tracking is on: it's how the app sees WhatsApp calls.
function setupStatus(src?: RecordingSources | null): { label: string; tone: Tone; reason: string } {
  const outdated =
    "This phone hasn't reported its setup. Dialync 1.3.0 and later report it with every heartbeat, so the app may be outdated (or hasn't synced since updating).";
  if (!src || src.whatsapp_tracking === undefined) return { label: "Not reported", tone: "muted", reason: outdated };
  if (!src.whatsapp_tracking)
    return { label: "WhatsApp off", tone: "muted", reason: "WhatsApp call tracking is turned off in Dialync on this phone." };
  if (src.notification_access === false)
    return {
      label: "No notification access",
      tone: "danger",
      reason: "Dialync can't read notifications, so WhatsApp calls aren't tracked.",
    };
  if (src.notification_access)
    return { label: "WhatsApp OK", tone: "success", reason: "WhatsApp calls are tracked from their notifications." };
  return { label: "Not reported", tone: "muted", reason: "The app didn't report whether it has notification access." };
}

function PhoneSetup({ agent: a }: { agent: AgentHealth }) {
  const sources = a.recording_sources;
  const status = setupStatus(sources);
  const flags = a.issues.filter((i) => SETUP_FLAG_CODES.has(i.code));
  const onOff = (v?: boolean) => (v === undefined ? "—" : v ? "On" : "Off");
  // [label, value, tone of the value when it's a problem]
  const rows: [string, string, ("danger" | "warning")?][] = sources
    ? [
        ["Phone calls", sources.phone_calls === "cube" ? "Cube ACR" : sources.phone_calls === "dialer" ? "Dialer" : "—"],
        ["WhatsApp tracking", onOff(sources.whatsapp_tracking)],
        [
          "Notification access",
          sources.notification_access === undefined ? "—" : sources.notification_access ? "Granted" : "Missing",
          sources.notification_access === false ? "danger" : undefined,
        ],
        [
          "WhatsApp notifications",
          sources.whatsapp_notifications_suspect == null ? "—" : sources.whatsapp_notifications_suspect ? "May be off" : "OK",
          sources.whatsapp_notifications_suspect ? "warning" : undefined,
        ],
        ["WhatsApp recording", onOff(sources.whatsapp_recording)],
      ]
    : [];
  rows.push(["App version", a.app_version ?? "Not reported"]);

  return (
    <div className="flex flex-col items-start gap-[4px]">
      <Tooltip
        content={
          <div className="flex flex-col gap-[8px]">
            <p>{status.reason}</p>
            <dl className="grid grid-cols-[auto_1fr] items-center gap-x-[12px] gap-y-[4px]">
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
        }
      >
        <Badge tone={status.tone} className="whitespace-nowrap normal-case!">
          {status.label}
        </Badge>
      </Tooltip>
      {flags.map((f) => (
        <span key={f.code} className="whitespace-nowrap text-small text-warning-ink">
          {f.title}
        </span>
      ))}
    </div>
  );
}

function IssuesButton({
  issues,
  open,
  controls,
  onToggle,
}: {
  issues: HealthIssue[];
  open: boolean;
  controls: string;
  onToggle: () => void;
}) {
  const w = worst(issues);
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={open ? controls : undefined}
      onClick={(e) => {
        e.stopPropagation();
        onToggle();
      }}
      className="inline-flex items-center gap-[6px] rounded-control focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
    >
      <Badge tone={w ? SEVERITY_TONE[w] : "success"} className="whitespace-nowrap normal-case!">
        {issues.length ? plural(issues.length, "issue") : "No issues"}
      </Badge>
      <span aria-hidden="true" className={`text-small text-muted transition-transform ${open ? "rotate-180" : ""}`}>
        ▼
      </span>
    </button>
  );
}

// ---------- expanded row ----------

const SLOT_STYLES = {
  online: { className: "bg-success", label: "Online" },
  offline: { className: "bg-danger", label: "Offline" },
  never_synced: { className: "bg-muted", label: "Never synced" },
  none: { className: "bg-line", label: "No data" },
  upcoming: { className: "bg-line-soft", label: "Later today" },
} as const;

function AgentDetails({ agent: a, report, now }: { agent: AgentHealth; report: HealthReport; now: number }) {
  const bySlot = new Map(a.checks_today.map((c) => [Date.parse(c.slot_at), c.status]));
  const slots = report.today_slots.map((s) => {
    const t = Date.parse(s);
    const status = bySlot.get(t) ?? (t > now ? "upcoming" : "none");
    return { at: s, ...SLOT_STYLES[status] };
  });

  return (
    <div className="grid gap-[20px] rounded-card border border-line-soft bg-surface p-[16px] md:grid-cols-[3fr_2fr]">
      <section aria-label={`${a.name}'s issues`}>
        <h3 className="text-h5 text-ink">Issues</h3>
        {a.issues.length === 0 ? (
          <p className="mt-[6px] text-body text-success-ink">No issues. This phone looks healthy.</p>
        ) : (
          <ul className="mt-[8px] flex flex-col gap-[12px]">
            {a.issues.map((i) => (
              <li key={i.code} className="flex gap-[10px]">
                <Dot className={`mt-[7px] ${SEVERITY_DOT[i.severity]}`} />
                <div className="min-w-0">
                  <p className="text-body font-bold text-ink">{i.title}</p>
                  <p className="text-small text-muted">{i.detail}</p>
                  <p className="mt-[2px] text-small text-ink">
                    <span className="font-bold">How to fix: </span>
                    {i.fix}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-label="Today's status checks">
        <h3 className="text-h5 text-ink">Today</h3>
        {slots.length === 0 ? (
          <p className="mt-[6px] text-body text-muted">No office hours today.</p>
        ) : (
          <>
            <div className="mt-[8px] flex gap-[2px]" role="list">
              {slots.map((s) => (
                <span
                  key={s.at}
                  role="listitem"
                  title={`${istClock(s.at)} · ${s.label}`}
                  aria-label={`${istClock(s.at)}: ${s.label}`}
                  className={`h-[20px] min-w-[6px] flex-1 rounded-[3px] ${s.className}`}
                />
              ))}
            </div>
            <div className="mt-[4px] flex justify-between text-small text-muted">
              <span>{istClock(slots[0].at)}</span>
              <span>{istClock(slots[slots.length - 1].at)}</span>
            </div>
            <div className="mt-[8px] flex flex-wrap gap-x-[12px] gap-y-[4px] text-small text-muted">
              {(["online", "offline", "none"] as const).map((k) => (
                <span key={k} className="flex items-center gap-[6px]">
                  <span aria-hidden="true" className={`inline-block size-[8px] rounded-[2px] ${SLOT_STYLES[k].className}`} />
                  {SLOT_STYLES[k].label}
                </span>
              ))}
            </div>
          </>
        )}
        <p className="mt-[12px] text-small text-muted">
          <SevenDays agent={a} />.
        </p>
      </section>
    </div>
  );
}
