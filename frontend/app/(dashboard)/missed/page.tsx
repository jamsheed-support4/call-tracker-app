"use client";

import { Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  getAgents,
  getMissedCallbacks,
  ensureSession,
  isUnauthorized,
  type Agent,
  type CaseEvent,
  type CaseStatus,
  type Channel,
  type MissedCallbackAgent,
  type MissedCallbackReport,
} from "@/lib/api";
import Badge, { type Tone } from "@/app/_components/Badge";
import Card from "@/app/_components/Card";
import ChannelBadge from "@/app/_components/ChannelBadge";
import { CHANNEL_OPTIONS, channelFromParam, type ChannelFilter } from "@/app/_components/channels";
import DateFilter, { type Preset } from "@/app/_components/DateFilter";
import Select from "@/app/_components/Select";
import Icon from "@/app/_components/Icon";
import StatCard from "@/app/_components/StatCard";
import { SortableTh, Stacked, TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { ErrorState, LoadingRows, StatePanel } from "@/app/_components/TableState";
import { istMonthStart, istToday, istWeekStart } from "@/app/_components/dates";
import { formatCount, formatSpan, formatTalk, formatTime } from "@/app/_components/format";

// Reload the report this often, quietly, while the tab is visible.
const REFRESH_MS = 60_000;
// Waiting longer than this turns a row red.
const OVERDUE_SECONDS = 3600;
// "All time" and open-ended custom ranges start here (the backend would
// otherwise default to the last 30 days).
const EARLIEST_DAY = "2000-01-01";

type SortKey = "agent" | "missed" | "handled" | "again" | "median" | "waiting";
type SortDir = "asc" | "desc";

// useSearchParams needs a Suspense boundary for the static build.
export default function MissedCallsPage() {
  return (
    <Suspense fallback={null}>
      <MissedCalls />
    </Suspense>
  );
}

function MissedCalls() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  // In the URL (?channel=whatsapp) like on the Calls page. Filters cases by
  // their first missed call; a callback on the other channel still counts.
  const channel = channelFromParam(searchParams.get("channel"));
  const setChannel = (next: ChannelFilter) => {
    const q = new URLSearchParams(searchParams.toString());
    if (next === "all") q.delete("channel");
    else q.set("channel", next);
    const qs = q.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };
  const [report, setReport] = useState<MissedCallbackReport | null>(null);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentId, setAgentId] = useState("all");
  const [preset, setPreset] = useState<Preset | null>("today");
  const [fromDate, setFromDate] = useState(""); // custom range only, YYYY-MM-DD India time
  const [toDate, setToDate] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0); // bumped by "Try again" to re-run the fetch below
  const [refresh, setRefresh] = useState(0); // bumped by the timer below
  const silent = useRef(false); // true while the fetch is a background refresh

  // Auto-refresh: re-run the report fetch every minute without a loading state.
  useEffect(() => {
    const id = setInterval(() => {
      if (document.hidden) return;
      silent.current = true;
      setRefresh((n) => n + 1);
    }, REFRESH_MS);
    return () => clearInterval(id);
  }, []);

  // Load the agent list once for the filter dropdown.
  useEffect(() => {
    if (!ensureSession()) return;
    getAgents()
      .then(setAgents)
      .catch(() => {}); // the report effect below already handles auth errors
  }, []);

  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    let cancelled = false; // ignore responses for filters the user has already moved past
    // A background refresh keeps what's on screen: no skeletons, and a failed
    // refresh leaves the last good data up (the next tick tries again).
    const background = silent.current && report !== null && error === null;
    silent.current = false;
    if (!background) {
      setLoading(true);
      setError(null);
    }
    // Presets are resolved here, not in render, so "today" is read at fetch time.
    const [from, to] = resolveRange(preset, fromDate, toDate);
    getMissedCallbacks({
      from: `${from}T00:00:00+05:30`,
      to: to ? `${to}T23:59:59.999+05:30` : undefined,
      agent_id: agentId === "all" ? undefined : agentId,
      channel: channel === "all" ? undefined : channel,
    })
      .then((r) => {
        if (!cancelled) setReport(r);
      })
      .catch((e) => {
        if (cancelled) return;
        if (!isUnauthorized(e) && !background) setError(e.message); // 401 → already redirecting
      })
      .finally(() => {
        if (!cancelled && !background) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
    // report/error are read only to tell a refresh apart; they must not re-trigger the fetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preset, fromDate, toDate, agentId, channel, retry, refresh]);

  // Nothing missed in the range and nobody waiting (the waiting list ignores the range).
  const empty =
    !loading && report !== null && report.summary.missed_cases === 0 && report.waiting.length === 0;

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {/* Filters */}
      <div className="flex flex-wrap items-center justify-end gap-[12px]">
        <Select
          variant="boxed"
          icon="agents"
          ariaLabel="Filter by agent"
          className="min-w-[200px]"
          value={agentId}
          onChange={setAgentId}
          options={[
            { value: "all", label: "All agents" },
            ...agents.map((a) => ({ value: String(a.id), label: a.name })),
          ]}
        />
        <Select
          variant="boxed"
          ariaLabel="Filter by channel"
          className="min-w-[170px]"
          value={channel}
          onChange={(v) => setChannel(v as ChannelFilter)}
          options={CHANNEL_OPTIONS}
        />
        <DateFilter
          preset={preset}
          fromDate={fromDate}
          toDate={toDate}
          onSelectPreset={setPreset}
          onApplyCustom={(from, to) => {
            setFromDate(from);
            setToDate(to);
            setPreset(null);
          }}
        />
      </div>

      {error ? (
        <Card>
          <ErrorState
            title="Couldn't load missed calls"
            message={error}
            onRetry={() => setRetry((n) => n + 1)}
          />
        </Card>
      ) : empty ? (
        <Card>
          <StatePanel icon="missed" title="No missed calls">
            <p>
              No missed or rejected {channel === "whatsapp" ? "WhatsApp " : channel === "phone" ? "phone " : ""}
              calls in this date range. Try a wider range, another agent or another channel.
            </p>
          </StatePanel>
        </Card>
      ) : (
        <>
          <Tiles report={loading ? null : report} />
          <SpeedBreakdown report={loading ? null : report} />
          <AgentTable rows={loading ? null : (report?.per_agent ?? [])} />
          <CasesSection report={loading ? null : report} />
          <WaitingList report={loading ? null : report} />
          <p className="text-small text-muted">
            Repeat misses from one customer count once. Handled = the agent called back, or the customer called
            again and got through, within 24 hours.
          </p>
        </>
      )}
    </div>
  );
}

// Start and end days for the query. An empty end means "up to now".
function resolveRange(preset: Preset | null, fromDate: string, toDate: string): [string, string] {
  if (preset === "all") return [EARLIEST_DAY, ""];
  if (preset === null) return [fromDate || EARLIEST_DAY, toDate];
  const today = istToday();
  if (preset === "week") return [istWeekStart(today), today];
  if (preset === "month") return [istMonthStart(today), today];
  return [today, today];
}

function Tiles({ report }: { report: MissedCallbackReport | null }) {
  const s = report?.summary;
  return (
    <div className="grid grid-cols-1 gap-gutter sm:grid-cols-2 lg:grid-cols-4">
      <StatCard label="Missed calls" value={s ? formatCount(s.missed_cases) : "…"} />
      <StatCard
        label="Called back"
        value={s ? formatCount(s.called_back) : "…"}
        sub={s ? `${Math.round(s.called_back_pct)}%` : undefined}
        detail={
          s && s.called_back > 0
            ? `${formatCount(s.connected_callbacks)} answered · ${formatCount(
                s.called_back - s.connected_callbacks
              )} no answer`
            : undefined
        }
      />
      <StatCard
        label="Median callback time"
        value={s ? formatSpan(s.median_callback_seconds) : "…"}
      />
      <StatCard
        label="Waiting now"
        value={report ? formatCount(report.waiting.length) : "…"}
        alert={!!report && report.waiting.length > 0}
      />
    </div>
  );
}

function SpeedBreakdown({ report }: { report: MissedCallbackReport | null }) {
  const rows = report
    ? [
        { label: "Under 5 min", count: report.buckets.under_5m, bar: "bg-success" },
        { label: "5–30 min", count: report.buckets["5_30m"], bar: "bg-primary" },
        { label: "30 min–2 h", count: report.buckets["30m_2h"], bar: "bg-primary" },
        { label: "2–24 h", count: report.buckets["2h_24h"], bar: "bg-warning" },
        { label: "Customer called again", count: report.summary.customer_called_again, bar: "bg-accent" },
        { label: "Not called back", count: report.summary.not_called_back, bar: "bg-danger" },
      ]
    : [];
  const max = Math.max(1, ...rows.map((r) => r.count));
  const total = report?.summary.missed_cases ?? 0;

  return (
    <Card className="p-gutter">
      <h2 className="text-h5 text-ink">Callback speed</h2>
      <p className="text-body text-muted">How long customers waited for a call back</p>
      {!report ? (
        <div className="mt-[20px] h-[180px] animate-pulse rounded-control bg-canvas" aria-busy="true" />
      ) : (
        <ul className="mt-[20px] flex flex-col gap-[12px]">
          {rows.map((r) => (
            <li key={r.label} className="grid grid-cols-[170px_1fr_90px] items-center gap-[12px]">
              <span className="text-body text-ink">{r.label}</span>
              <span className="h-[12px] rounded-full bg-canvas">
                <span
                  className={`block h-full rounded-full ${r.bar}`}
                  style={{ width: `${(r.count / max) * 100}%`, minWidth: r.count > 0 ? 6 : 0 }}
                />
              </span>
              <span className="text-right text-body">
                <span className="font-bold text-ink">{formatCount(r.count)}</span>
                <span className="text-muted"> · {total ? Math.round((r.count / total) * 100) : 0}%</span>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

const SORTERS: Record<SortKey, (a: MissedCallbackAgent, b: MissedCallbackAgent) => number> = {
  agent: (a, b) => (a.agent_name ?? "").localeCompare(b.agent_name ?? ""),
  missed: (a, b) => a.missed_cases - b.missed_cases,
  handled: (a, b) => handledPct(a) - handledPct(b),
  again: (a, b) => a.customer_called_again - b.customer_called_again,
  median: (a, b) => (a.median_callback_seconds ?? 0) - (b.median_callback_seconds ?? 0),
  waiting: (a, b) => a.waiting - b.waiting,
};

// Missed cases the agent called back or the customer resolved by calling again, 0..100.
function handledPct(a: MissedCallbackAgent): number {
  return a.missed_cases ? (100 * (a.called_back + a.customer_called_again)) / a.missed_cases : 0;
}

function AgentTable({ rows }: { rows: MissedCallbackAgent[] | null }) {
  const [sortKey, setSortKey] = useState<SortKey>("missed");
  const [sortDir, setSortDir] = useState<SortDir>("desc");

  // Same column flips direction; a new column starts A–Z for names, biggest first otherwise.
  const sortBy = (key: SortKey) => {
    if (key === sortKey) return setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    setSortKey(key);
    setSortDir(key === "agent" ? "asc" : "desc");
  };

  const sorted = [...(rows ?? [])].sort((a, b) => {
    // Agents with no callbacks have no median; keep them at the bottom either way.
    if (sortKey === "median") {
      const an = a.median_callback_seconds === null;
      const bn = b.median_callback_seconds === null;
      if (an !== bn) return an ? 1 : -1;
    }
    const c = SORTERS[sortKey](a, b);
    return (sortDir === "asc" ? c : -c) || (a.agent_name ?? "").localeCompare(b.agent_name ?? "");
  });

  const th = (key: SortKey, label: string) => (
    <SortableTh label={label} active={sortKey === key} direction={sortDir} onSort={() => sortBy(key)} />
  );

  return (
    <Card>
      <h2 className="px-gutter pt-gutter text-h4 text-ink">By agent</h2>
      <div className="mt-[20px] overflow-x-auto">
        <Table>
          <THead>
            {th("agent", "Agent")}
            {th("missed", "Missed")}
            {th("handled", "Handled %")}
            {th("again", "Customer called again")}
            {th("median", "Median time")}
            {th("waiting", "Waiting")}
          </THead>
          {rows === null ? (
            <LoadingRows columns={6} rows={3} />
          ) : (
            <TBody>
              {sorted.map((a) => (
                <Tr key={a.agent_id}>
                  <Td>
                    <Link href={`/agents/${a.agent_id}`} className="font-bold text-ink hover:text-primary-ink">
                      {a.agent_name ?? "Unknown agent"}
                    </Link>
                  </Td>
                  <Td className="text-muted">{formatCount(a.missed_cases)}</Td>
                  <Td>
                    <Stacked
                      primary={`${Math.round(handledPct(a))}%`}
                      secondary={`Called back ${Math.round(a.called_back_pct)}% · Answered ${formatCount(
                        a.connected_callbacks
                      )}`}
                    />
                  </Td>
                  <Td className="text-muted">{formatCount(a.customer_called_again)}</Td>
                  <Td className="text-muted">{formatSpan(a.median_callback_seconds)}</Td>
                  <Td>
                    {a.waiting > 0 ? (
                      <Badge tone="danger">{formatCount(a.waiting)}</Badge>
                    ) : (
                      <span className="text-muted">0</span>
                    )}
                  </Td>
                </Tr>
              ))}
            </TBody>
          )}
        </Table>
      </div>
    </Card>
  );
}

function WaitingList({ report }: { report: MissedCallbackReport | null }) {
  const waiting = report?.waiting ?? [];
  const [open, toggle] = useExpanded();
  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
        <div>
          <h2 className="text-h4 text-ink">Waiting for callback</h2>
          <p className="text-small text-muted">All customers still waiting, from the last 24 hours</p>
        </div>
        <span className="text-body text-muted">Oldest first · red after 1 h</span>
      </div>
      <div className="mt-[20px] overflow-x-auto">
        {report && waiting.length === 0 ? (
          <p className="px-gutter pb-gutter text-body text-success-ink">
            Nobody is waiting — every missed call has been handled.
          </p>
        ) : (
          <Table>
            <THead>
              <Th aria-label="Expand" />
              <Th>Customer</Th>
              <Th>Agent</Th>
              <Th>Missed at</Th>
              <Th>Attempts</Th>
              <Th>Waiting</Th>
            </THead>
            {!report ? (
              <LoadingRows columns={6} rows={3} />
            ) : (
              <TBody>
                {waiting.map((w) => {
                  const overdue = w.waiting_seconds > OVERDUE_SECONDS;
                  return (
                    <ExpandableRow
                      key={w.id}
                      expanded={open.has(w.id)}
                      onToggle={() => toggle(w.id)}
                      columns={5}
                      className={overdue ? "bg-danger-tint" : ""}
                      timeline={<Timeline events={w.events} status="waiting" resolvedSeconds={null} />}
                    >
                      <Td>
                        <CustomerCell name={w.contact_name} number={w.customer_number} channel={w.channel} />
                      </Td>
                      <Td className="text-muted">{w.agent_name ?? "—"}</Td>
                      <Td className="whitespace-nowrap text-muted">{formatTime(w.first_missed_at)}</Td>
                      <Td className="text-muted">{formatCount(w.attempts)}</Td>
                      <Td>
                        <Badge tone={overdue ? "danger" : "warning"} className="normal-case!">
                          {formatSpan(w.waiting_seconds)}
                        </Badge>
                      </Td>
                    </ExpandableRow>
                  );
                })}
              </TBody>
            )}
          </Table>
        )}
      </div>
    </Card>
  );
}

// Which rows are expanded, by case id. Kept across the minute refreshes.
function useExpanded(): [Set<string>, (id: string) => void] {
  const [open, setOpen] = useState<Set<string>>(() => new Set());
  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  return [open, toggle];
}

// A table row that opens a full-width timeline row beneath it. The first cell
// holds a chevron button, so the row also works from the keyboard.
function ExpandableRow({
  expanded,
  onToggle,
  columns,
  className = "",
  timeline,
  children,
}: {
  expanded: boolean;
  onToggle: () => void;
  columns: number; // not counting the chevron column
  className?: string;
  timeline: ReactNode;
  children: ReactNode;
}) {
  return (
    <>
      <Tr onClick={onToggle} className={`${className} ${expanded ? "border-b-0!" : ""}`}>
        <Td className="w-[40px] pr-0!">
          <button
            type="button"
            aria-expanded={expanded}
            aria-label={expanded ? "Hide timeline" : "Show timeline"}
            onClick={(e) => {
              e.stopPropagation();
              onToggle();
            }}
            className="flex size-[28px] items-center justify-center rounded-control text-muted transition-colors hover:bg-canvas hover:text-ink"
          >
            <span className={`flex transition-transform ${expanded ? "" : "-rotate-90"}`}>
              <Icon name="chevronDown" size="sm" />
            </span>
          </button>
        </Td>
        {children}
      </Tr>
      {expanded && (
        <tr className="border-b border-line-soft">
          <td colSpan={columns + 1} className="bg-canvas/60 px-gutter py-[14px]">
            {timeline}
          </td>
        </tr>
      )}
    </>
  );
}

// Name (with the WhatsApp tag) over the number. A WhatsApp case without a
// number is matched by contact name, so it says so instead of a bare dash.
function CustomerCell({ name, number, channel }: { name: string | null; number: string | null; channel?: Channel }) {
  const whatsapp = channel === "whatsapp";
  const numberText = number || (whatsapp ? <span className="italic">No number</span> : "—");
  if (!name && !whatsapp) return <span className="font-bold text-ink">{number ?? "—"}</span>;
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-center gap-[8px]">
        <span className="truncate font-bold text-ink">{name || number || "Unknown"}</span>
        <ChannelBadge channel={channel} />
      </div>
      {(name || !number) && <div className="truncate text-small text-muted">{numberText}</div>}
    </div>
  );
}

function result(status: CaseStatus, connected: boolean | null): { label: string; tone: Tone } {
  switch (status) {
    case "called_back":
      return connected
        ? { label: "Called back (answered)", tone: "success" }
        : { label: "Called back (no answer)", tone: "warning" };
    case "customer_called_again":
      return { label: "Customer called again", tone: "accent" };
    case "not_called_back":
      return { label: "Not called back", tone: "danger" };
    case "waiting":
      return { label: "Waiting", tone: "primary" };
  }
}

function CasesSection({ report }: { report: MissedCallbackReport | null }) {
  const cases = report?.cases ?? [];
  const [open, toggle] = useExpanded();

  // Possible when only the waiting list (which ignores the range) has rows.
  if (report && cases.length === 0) {
    return (
      <Card padded>
        <h2 className="text-h4 text-ink">Cases</h2>
        <p className="mt-[6px] text-body text-muted">No missed calls in this date range.</p>
      </Card>
    );
  }

  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
        <div>
          <h2 className="text-h4 text-ink">Cases</h2>
          <p className="text-small text-muted">Click a case to see its calls</p>
        </div>
        <span className="text-body text-muted">
          Newest first
          {report && report.cases_total > cases.length
            ? ` · showing ${formatCount(cases.length)} of ${formatCount(report.cases_total)}`
            : ""}
        </span>
      </div>
      <div className="mt-[20px] overflow-x-auto">
        <Table>
          <THead>
            <Th aria-label="Expand" />
            <Th>Customer</Th>
            <Th>Agent</Th>
            <Th>First missed</Th>
            <Th>Attempts</Th>
            <Th>Result</Th>
            <Th>Time to resolve</Th>
          </THead>
          {!report ? (
            <LoadingRows columns={7} rows={4} />
          ) : (
            <TBody>
              {cases.map((c) => {
                const r = result(c.status, c.connected);
                return (
                  <ExpandableRow
                    key={c.id}
                    expanded={open.has(c.id)}
                    onToggle={() => toggle(c.id)}
                    columns={6}
                    timeline={
                      <Timeline events={c.events} status={c.status} resolvedSeconds={c.resolved_seconds} />
                    }
                  >
                    <Td>
                      <CustomerCell name={c.contact_name} number={c.customer_number} channel={c.channel} />
                    </Td>
                    <Td className="text-muted">{c.agent_name ?? "—"}</Td>
                    <Td className="whitespace-nowrap text-muted">{formatTime(c.first_missed_at)}</Td>
                    <Td className="text-muted">{formatCount(c.attempts)}</Td>
                    <Td>
                      <Badge tone={r.tone} className="whitespace-nowrap normal-case!">
                        {r.label}
                      </Badge>
                    </Td>
                    <Td className="whitespace-nowrap text-muted">{formatSpan(c.resolved_seconds)}</Td>
                  </ExpandableRow>
                );
              })}
            </TBody>
          )}
        </Table>
      </div>
    </Card>
  );
}

// The calls in one case, oldest first: the misses, then the call that resolved it.
function Timeline({
  events,
  status,
  resolvedSeconds,
}: {
  events: CaseEvent[];
  status: CaseStatus;
  resolvedSeconds: number | null;
}) {
  const resolved = status === "called_back" || status === "customer_called_again";
  const firstDay = events.length ? dayKey(events[0].at) : "";

  return (
    <ol className="flex flex-col gap-[6px] text-body">
      {events.map((e, i) => {
        const last = resolved && i === events.length - 1;
        return (
          <li key={e.call_id} className="grid grid-cols-[120px_1fr] gap-[12px]">
            <span className="whitespace-nowrap text-muted">
              {dayKey(e.at) !== firstDay && `${shortDate(e.at)}, `}
              {clock(e.at)}
            </span>
            <span className="text-ink">
              <span className={last ? "font-bold" : ""}>{eventLabel(e)}</span>
              {last && resolvedSeconds !== null && (
                <span className="text-muted">
                  {" "}
                  → {status === "called_back" ? "called back" : "customer called again"} after{" "}
                  {formatSpan(resolvedSeconds)}
                </span>
              )}
            </span>
          </li>
        );
      })}
      {!resolved && (
        <li className="grid grid-cols-[120px_1fr] gap-[12px]">
          <span />
          <span className={status === "waiting" ? "text-warning-ink" : "text-danger-ink"}>
            {status === "waiting" ? "Still waiting for a callback" : "No callback within 24 h"}
          </span>
        </li>
      )}
    </ol>
  );
}

// "Missed", "Outgoing · 2 min 10 s · answered", "Outgoing · no answer"
function eventLabel(e: CaseEvent): string {
  const type = e.type ? e.type[0].toUpperCase() + e.type.slice(1) : "Call";
  if (e.type !== "outgoing" && e.type !== "incoming") return type;
  return e.duration_sec > 0 ? `${type} · ${formatTalk(e.duration_sec)} · answered` : `${type} · no answer`;
}

// "12:37 am"
function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true });
}

// "3 Nov", for timeline entries on a later day than the first miss.
function shortDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
}

function dayKey(iso: string): string {
  return new Date(iso).toDateString();
}
