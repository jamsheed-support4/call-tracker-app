"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { getCalls, getStats, getAgents, ensureSession, isUnauthorized, type Call, type Stat, type Agent } from "@/lib/api";
import RecordingCell from "@/app/_components/RecordingCell";
import Badge from "@/app/_components/Badge";
import Button from "@/app/_components/Button";
import CallContact from "@/app/_components/CallContact";
import Card from "@/app/_components/Card";
import ChannelStats from "@/app/_components/ChannelStats";
import DirectionBadge from "@/app/_components/DirectionBadge";
import Field, { fieldControlClass } from "@/app/_components/Field";
import Icon from "@/app/_components/Icon";
import Pagination from "@/app/_components/Pagination";
import SegmentedControl, { type Segment } from "@/app/_components/SegmentedControl";
import StatCard from "@/app/_components/StatCard";
import { TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { EmptyState, ErrorState, LoadingRows, StatePanel } from "@/app/_components/TableState";
import { formatCallDuration, formatCount, formatTime, isUnanswered, unansweredLine } from "@/app/_components/format";

const DIRECTIONS = ["all", "incoming", "outgoing", "missed", "rejected"] as const;
const DIRECTION_OPTIONS: Segment<string>[] = DIRECTIONS.map((d) => ({
  value: d,
  label: d === "all" ? "All" : d[0].toUpperCase() + d.slice(1),
}));
// This page's quick ranges are today and week only; "all" clears the range.
type Preset = "today" | "week" | "all";
const PRESET_OPTIONS: Segment<Preset>[] = [
  { value: "today", label: "Today" },
  { value: "week", label: "Week" },
  { value: "all", label: "All" },
];
const PAGE_SIZE = 50;
const TABLE_COLUMNS = 5;
type QuickRange = "today" | "week" | null;

export default function AgentDetail({ agentId }: { agentId: string }) {
  const router = useRouter();

  const [agent, setAgent] = useState<Agent | null>(null);
  const [agentLoading, setAgentLoading] = useState(true);
  const [stat, setStat] = useState<Stat | null>(null);

  const [calls, setCalls] = useState<Call[]>([]);
  const [total, setTotal] = useState(0);
  const [direction, setDirection] = useState("all");
  const [searchInput, setSearchInput] = useState(""); // what's typed
  const [search, setSearch] = useState(""); // debounced value actually queried
  const [fromDate, setFromDate] = useState(""); // YYYY-MM-DD, India time
  const [toDate, setToDate] = useState("");
  const [quickRange, setQuickRange] = useState<QuickRange>(null); // which quick button set the range
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0); // bumped by "Try again" to re-run the fetches below

  const handleError = (e: Error, show: (msg: string) => void) => {
    if (!isUnauthorized(e)) show(e.message); // 401 → the API layer is already redirecting
  };

  // Every filter change goes back to page 1 (batched with the filter update → one fetch).
  const changeFilter = (apply: () => void) => {
    apply();
    setPage(1);
  };

  // Only query ~300ms after the user stops typing.
  useEffect(() => {
    const t = setTimeout(() => {
      const next = searchInput.trim();
      if (next !== search) changeFilter(() => setSearch(next));
    }, 300);
    return () => clearTimeout(t);
  }, [searchInput, search]);

  const setRange = (from: string, to: string, quick: QuickRange = null) =>
    changeFilter(() => {
      setFromDate(from);
      setToDate(to);
      setQuickRange(quick);
    });

  // "Today"/"This week" toggle off when clicked again. The current date is only read
  // here, on click — never during render — so Next.js has no unstable value to flag.
  const toggleQuickRange = (which: Exclude<QuickRange, null>) => {
    if (quickRange === which) return setRange("", "");
    const today = istToday();
    setRange(which === "today" ? today : istWeekStart(today), today, which);
  };

  // Agent header + all-time stats. There's no single-agent endpoint, so pick this
  // agent out of the existing admin lists.
  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    setAgentLoading(true);
    Promise.all([getAgents(), getStats()])
      .then(([agents, stats]) => {
        setAgent(agents.find((a) => a.id === agentId) ?? null);
        setStat(stats.find((s) => s.user_id === agentId) ?? null);
      })
      .catch((e) => handleError(e, setError))
      .finally(() => setAgentLoading(false));
  }, [agentId, retry, router]);

  // This agent's calls, with the same filters/pagination as the main dashboard.
  useEffect(() => {
    if (!ensureSession()) return;
    let cancelled = false; // ignore responses for filters the user has already moved past
    setLoading(true);
    setError(null);
    getCalls({
      user_id: agentId,
      direction: direction === "all" ? undefined : direction,
      search: search || undefined,
      start_date: fromDate ? `${fromDate}T00:00:00+05:30` : undefined,
      end_date: toDate ? `${toDate}T23:59:59.999+05:30` : undefined,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    })
      .then((c) => {
        if (cancelled) return;
        setCalls(c.items);
        setTotal(c.total);
      })
      .catch((e) => {
        if (!cancelled) handleError(e, setError);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [agentId, direction, search, fromDate, toDate, page, retry, router]);

  const filtersActive = direction !== "all" || !!search || !!fromDate || !!toDate;

  // Back to an unfiltered view, from the empty state.
  const clearFilters = () =>
    changeFilter(() => {
      setDirection("all");
      setSearchInput(""); // cleared together, so the debounce effect has nothing to re-query
      setSearch("");
      setFromDate("");
      setToDate("");
      setQuickRange(null);
    });

  // Which preset tab reads as selected: the one that set the range, "all" when
  // there is no range at all, and nothing for a hand-picked range.
  const preset: Preset | null = quickRange ?? (!fromDate && !toDate ? "all" : null);

  const backToAgents = (
    <Button variant="ghost" size="sm" onClick={() => router.push("/agents")}>
      <Icon name="back" size="sm" />
      Back to agents
    </Button>
  );

  if (!agentLoading && !agent && !error) {
    return (
      <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
        <div className="flex justify-start">{backToAgents}</div>
        <Card>
          <StatePanel icon="agents" title="Agent not found">
            <p>This agent may have been deleted. Pick another from the agents list.</p>
          </StatePanel>
        </Card>
      </div>
    );
  }

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {/* Profile */}
      <Card className="flex flex-wrap items-center gap-[16px] p-gutter">
        <span
          aria-hidden="true"
          className="flex size-[52px] shrink-0 items-center justify-center rounded-control bg-primary-tint text-h5 text-primary-ink"
        >
          {initials(agent?.name)}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-[10px]">
            <h2 className="truncate text-h4 text-ink">
              {agent?.name ?? (agentLoading ? "Loading…" : "—")}
            </h2>
            {agent && (
              <Badge tone={agent.is_active ? "success" : "muted"}>
                {agent.is_active ? "Active" : "Disabled"}
              </Badge>
            )}
          </div>
          <p className="truncate text-body text-muted">{agent?.email ?? " "}</p>
        </div>
        {backToAgents}
      </Card>

      {/* Counters */}
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-3">
        <StatCard
          label="Total calls"
          value={formatCount(stat?.total_calls ?? 0)}
          // No stats row = no calls yet, so 0; a row without the field = older backend.
          detail={unansweredLine(stat ? stat.unanswered_calls : 0)}
        />
        <StatCard label="Total talk time" value={`${(stat?.total_minutes ?? 0).toFixed(0)} min`} />
        <StatCard
          label={filtersActive ? "Matching filters" : "Calls listed"}
          value={loading ? "…" : formatCount(total)}
        />
      </div>

      <ChannelStats byChannel={stat?.by_channel} />

      {/* Calls table */}
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
          <h2 className="text-h4 text-ink">Calls</h2>
          <SegmentedControl
            options={DIRECTION_OPTIONS}
            value={direction}
            onChange={(d) => changeFilter(() => setDirection(d))}
            ariaLabel="Filter by direction"
          />
        </div>

        {/* Toolbar: search and date range */}
        <div className="flex flex-wrap items-end gap-x-[20px] gap-y-[16px] px-gutter py-[20px]">
          <Field icon="search" className="w-full sm:w-[220px]">
            <input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Name or number…"
              aria-label="Search this agent's calls"
              className={fieldControlClass}
            />
          </Field>

          <Field label="From" className="w-[150px]">
            <input
              type="date"
              value={fromDate}
              max={toDate || undefined}
              onChange={(e) => {
                const v = e.target.value;
                changeFilter(() => {
                  setFromDate(v);
                  setQuickRange(null); // a hand-picked date is a custom range
                });
              }}
              className={fieldControlClass}
            />
          </Field>

          <Field label="To" className="w-[150px]">
            <input
              type="date"
              value={toDate}
              min={fromDate || undefined}
              onChange={(e) => {
                const v = e.target.value;
                changeFilter(() => {
                  setToDate(v);
                  setQuickRange(null);
                });
              }}
              className={fieldControlClass}
            />
          </Field>

          <SegmentedControl
            options={PRESET_OPTIONS}
            value={preset}
            onChange={(p) => (p === "all" ? setRange("", "") : toggleQuickRange(p))}
            ariaLabel="Date range preset"
            className="sm:ml-auto"
          />
        </div>

        {/* Table */}
        {error ? (
          <ErrorState message={error} onRetry={() => setRetry((n) => n + 1)} />
        ) : !loading && calls.length === 0 ? (
          <EmptyState filtered={filtersActive} onClear={filtersActive ? clearFilters : undefined} />
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <THead>
                <Th>Contact</Th>
                <Th>Direction</Th>
                <Th>Time</Th>
                <Th>Duration</Th>
                <Th>Recording</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {calls.map((c) => (
                    <Tr key={c.id}>
                      <Td>
                        <CallContact call={c} />
                      </Td>
                      <Td>
                        <DirectionBadge direction={c.direction} channel={c.channel} unanswered={isUnanswered(c)} />
                      </Td>
                      <Td className="whitespace-nowrap text-muted">{formatTime(c.started_at)}</Td>
                      <Td className="text-muted">{formatCallDuration(c)}</Td>
                      <Td>
                        <RecordingCell call={c} />
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              )}
            </Table>
          </div>
        )}

        {/* Footer: total + pagination */}
        {!error && total > 0 && (
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={total}
            busy={loading}
            onChange={setPage}
            noun={total === 1 ? "call" : "calls"}
          />
        )}
      </Card>
    </div>
  );
}

// "Priya Raghavan" -> "PR"; falls back to a dash before the agent loads.
function initials(name?: string | null): string {
  const parts = (name ?? "").trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "—";
  return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

// Today's date (YYYY-MM-DD) in India time, regardless of the browser's timezone.
function istToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
}

// Monday of the week containing `day` (YYYY-MM-DD).
function istWeekStart(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  const sinceMonday = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - sinceMonday);
  return d.toISOString().slice(0, 10);
}
