"use client";
import { useRouter } from "next/navigation";

import { useEffect, useState } from "react";
import { getCalls, exportCalls, getStats, getStatsSummary, getAgents, ensureSession, isUnauthorized, type Call, type Stat, type Agent, type StatsSummary } from "@/lib/api";
import RecordingCell from "@/app/_components/RecordingCell";
import BarChart from "@/app/_components/BarChart";
import Button from "@/app/_components/Button";
import Card from "@/app/_components/Card";
import DirectionBadge from "@/app/_components/DirectionBadge";
import Field, { fieldControlClass } from "@/app/_components/Field";
import Icon from "@/app/_components/Icon";
import SegmentedControl, { type Segment } from "@/app/_components/SegmentedControl";
import StatCard from "@/app/_components/StatCard";
import { SortableTh, Stacked, TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { EmptyState, ErrorState, LoadingRows } from "@/app/_components/TableState";
import { formatCount, formatDuration, formatTime } from "@/app/_components/format";
const DIRECTIONS = ["all", "incoming", "outgoing", "missed", "rejected"] as const;
const DIRECTION_OPTIONS: Segment<string>[] = DIRECTIONS.map((d) => ({
  value: d,
  label: d === "all" ? "All" : d[0].toUpperCase() + d.slice(1),
}));
type Preset = "today" | "week" | "month" | "all";
const PRESET_OPTIONS: Segment<Preset>[] = [
  { value: "today", label: "Today" },
  { value: "week", label: "Week" },
  { value: "month", label: "Month" },
  { value: "all", label: "All" },
];
const TABLE_COLUMNS = 6;
const PAGE_SIZE = 50;
type QuickRange = "today" | "week" | "month" | null;
type SortBy = "started_at" | "duration_sec";
type SortDir = "asc" | "desc";

export default function Dashboard() {
  const [calls, setCalls] = useState<Call[]>([]);
  const [total, setTotal] = useState(0);
  const [stats, setStats] = useState<Stat[]>([]);
  const [summary, setSummary] = useState<StatsSummary | null>(null);
  const [direction, setDirection] = useState("all");
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentId, setAgentId] = useState("all");
  const [searchInput, setSearchInput] = useState(""); // what's typed
  const [search, setSearch] = useState(""); // debounced value actually queried
  const [fromDate, setFromDate] = useState(""); // YYYY-MM-DD, India time
  const [toDate, setToDate] = useState("");
  const [quickRange, setQuickRange] = useState<QuickRange>(null); // which quick button set the range
  const [page, setPage] = useState(1);
  const [sortBy, setSortBy] = useState<SortBy>("started_at"); // default: newest first
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportMsg, setExportMsg] = useState<string | null>(null);

    const router = useRouter();

  // The same filter values the table query below sends, for the CSV export.
  const filterParams = {
    direction: direction === "all" ? undefined : direction,
    user_id: agentId === "all" ? undefined : agentId,
    search: search || undefined,
    start_date: fromDate ? `${fromDate}T00:00:00+05:30` : undefined,
    end_date: toDate ? `${toDate}T23:59:59.999+05:30` : undefined,
  };

  // Fetch with the auth header (a plain link can't send it), then save the blob.
  const handleExport = async () => {
    setExporting(true);
    setExportMsg(null);
    try {
      const blob = await exportCalls(filterParams);
      if (!blob) {
        setExportMsg("No calls match the current filters — nothing to export.");
        return;
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `calls_${istToday()}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      if (!isUnauthorized(e)) setExportMsg("Export failed. Please try again."); // 401 → already redirecting
    } finally {
      setExporting(false);
    }
  };

  // Every filter change goes back to page 1 (batched with the filter update → one fetch).
  const changeFilter = (apply: () => void) => {
    apply();
    setPage(1);
    setExportMsg(null);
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
    const from = which === "today" ? today : which === "week" ? istWeekStart(today) : istMonthStart(today);
    setRange(from, today, which);
  };

  // Clicking the active column flips the direction; a new column starts descending.
  const toggleSort = (column: SortBy) => {
    if (column === sortBy) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(column);
      setSortDir("desc");
    }
    setPage(1);
  };

  // Load the agent list once for the filter dropdown.
  useEffect(() => {
    if (!ensureSession()) return;
    getAgents()
      .then(setAgents)
      .catch(() => {}); // the calls effect below already handles auth errors
  }, []);

  // Dashboard-wide summary + 14-day trend; independent of the table filters, so load once.
  useEffect(() => {
    if (!ensureSession()) return;
    getStatsSummary()
      .then(setSummary)
      .catch(() => {}); // tiles fall back to "—"; the calls effect handles auth errors
  }, []);

  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    let cancelled = false; // ignore responses for filters the user has already moved past
    setLoading(true);
    setError(null);
    Promise.all([
      getCalls({
        direction: direction === "all" ? undefined : direction,
        user_id: agentId === "all" ? undefined : agentId,
        search: search || undefined,
        start_date: fromDate ? `${fromDate}T00:00:00+05:30` : undefined,
        end_date: toDate ? `${toDate}T23:59:59.999+05:30` : undefined,
        limit: PAGE_SIZE,
        offset: (page - 1) * PAGE_SIZE,
        sort_by: sortBy,
        sort_dir: sortDir,
      }),
      getStats(),
    ])
      .then(([c, s]) => {
        if (cancelled) return;
        setCalls(c.items);
        setTotal(c.total);
        setStats(s);
      })
      .catch((e) => {
        if (cancelled) return;
        if (!isUnauthorized(e)) setError(e.message); // 401 → already redirecting
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [direction, agentId, search, fromDate, toDate, page, sortBy, sortDir, router]);

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  const totalCalls = stats.reduce((sum, s) => sum + s.total_calls, 0);
  const totalMinutes = stats.reduce((sum, s) => sum + s.total_minutes, 0);


  // Back to an unfiltered view, from the empty state.
  const clearFilters = () =>
    changeFilter(() => {
      setDirection("all");
      setAgentId("all");
      setSearchInput(""); // cleared together, so the debounce effect has nothing to re-query
      setSearch("");
      setFromDate("");
      setToDate("");
      setQuickRange(null);
    });

  const filtersActive =
    direction !== "all" || agentId !== "all" || !!search || !!fromDate || !!toDate;

  // Which preset tab reads as selected: the one that set the range, "all" when
  // there is no range at all, and nothing for a hand-picked range.
  const preset: Preset | null = quickRange ?? (!fromDate && !toDate ? "all" : null);

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {/* Counters */}
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-2 lg:grid-cols-3">
        <StatCard
          label="Total calls"
          value={formatCount(summary?.total_calls ?? totalCalls)}
          trend={summary?.daily_counts.map((d) => d.count)}
        />
        <StatCard
          label="Top caller"
          value={summary?.top_caller?.name ?? "—"}
          sub={summary?.top_caller ? `${formatCount(summary.top_caller.call_count)} calls` : undefined}
        />
        <StatCard
          label="Avg duration"
          value={
            summary && summary.avg_duration_seconds > 0
              ? formatDuration(Math.round(summary.avg_duration_seconds))
              : "—"
          }
          sub="answered"
        />
        <StatCard label="Total talk time" value={`${totalMinutes.toFixed(0)} min`} />
        <StatCard label="Active agents" value={formatCount(stats.length)} />
        <StatCard
          label="Missed-call rate"
          value={summary && summary.total_calls > 0 ? `${(summary.missed_call_rate * 100).toFixed(1)}%` : "—"}
          sub={
            summary && summary.total_calls > 0
              ? `${formatCount(summary.missed_calls)} of ${formatCount(summary.total_calls)}`
              : undefined
          }
        />
      </div>

      <BarChart title="Calls per day" subtitle="Last 14 days" days={summary?.daily_counts ?? []} />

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

        {/* Toolbar: search, agent, date range, presets, export */}
        <div className="flex flex-wrap items-end gap-x-[20px] gap-y-[16px] px-gutter py-[20px]">
          <Field icon="search" className="w-full sm:w-[220px]">
            <input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Name or number…"
              aria-label="Search calls"
              className={fieldControlClass}
            />
          </Field>

          <Field label="Agent" className="w-[160px]" trailing={<Icon name="chevronDown" size="sm" />}>
            <select
              value={agentId}
              onChange={(e) => {
                const v = e.target.value;
                changeFilter(() => setAgentId(v));
              }}
              className={`${fieldControlClass} cursor-pointer appearance-none`}
            >
              <option value="all">All agents</option>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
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

          <Button onClick={handleExport} disabled={exporting}>
            <Icon name="download" size="sm" />
            {exporting ? "Exporting…" : "Export CSV"}
          </Button>
        </div>

        {exportMsg && <p className="px-gutter pb-[16px] text-body text-muted">{exportMsg}</p>}

        {/* Table */}
        {error ? (
          // The fetch lives in an effect keyed on the filters, so a reload is
          // the honest retry here.
          <ErrorState message={error} onRetry={() => window.location.reload()} />
        ) : !loading && calls.length === 0 ? (
          <EmptyState filtered={filtersActive} onClear={filtersActive ? clearFilters : undefined} />
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <THead>
                <Th>Contact</Th>
                <Th>Agent</Th>
                <Th>Direction</Th>
                <SortableTh
                  label="Time"
                  active={sortBy === "started_at"}
                  direction={sortBy === "started_at" ? sortDir : "desc"}
                  onSort={() => toggleSort("started_at")}
                />
                <SortableTh
                  label="Duration"
                  active={sortBy === "duration_sec"}
                  direction={sortBy === "duration_sec" ? sortDir : "desc"}
                  onSort={() => toggleSort("duration_sec")}
                />
                <Th>Recording</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {calls.map((c) => (
                    <Tr key={c.id}>
                      <Td>
                        <Stacked primary={c.contact_name || "Unknown"} secondary={c.phone_number || "—"} />
                      </Td>
                      <Td className="text-muted">{c.agent_name || "—"}</Td>
                      <Td>
                        <DirectionBadge direction={c.direction} />
                      </Td>
                      <Td className="whitespace-nowrap text-muted">{formatTime(c.started_at)}</Td>
                      <Td className="text-muted">{formatDuration(c.duration_sec)}</Td>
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
          <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter py-[20px]">
            <p className="text-body text-muted">
              {formatCount((page - 1) * PAGE_SIZE + 1)}–{formatCount(Math.min(page * PAGE_SIZE, total))} of{" "}
              {formatCount(total)} calls
            </p>
            <div className="flex items-center gap-[12px]">
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => p - 1)}
                disabled={loading || page <= 1}
              >
                Previous
              </Button>
              <span className="text-body text-muted">
                Page {page} of {totalPages}
              </span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setPage((p) => p + 1)}
                disabled={loading || page >= totalPages}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </Card>
    </div>
  );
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

// 1st of the month containing `day` (YYYY-MM-DD).
function istMonthStart(day: string): string {
  return `${day.slice(0, 8)}01`;
}
