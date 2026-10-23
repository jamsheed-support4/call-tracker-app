"use client";
import { useRouter } from "next/navigation";

import { useEffect, useState } from "react";
import { getCalls, exportCalls, getStats, getStatsSummary, getAgents, clearToken, ensureSession, isUnauthorized, type Call, type Stat, type Agent, type StatsSummary } from "@/lib/api";
import RecordingCell from "@/app/_components/RecordingCell";
import ChangePasswordButton from "@/app/_components/ChangePasswordButton";
const DIRECTIONS = ["all", "incoming", "outgoing", "missed", "rejected"];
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

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <div className="mx-auto max-w-6xl px-6 py-10">
        {/* Header */}
        <header className="mb-8">
          <h1 className="text-2xl font-semibold tracking-tight">Call Tracker</h1>
          <p className="mt-1 text-sm text-slate-500">
            Sales team call activity
          </p>
          <button
  onClick={() => { clearToken(); router.push("/login"); }}
  className="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
>
  Sign out
</button>

<ChangePasswordButton />

<button
  onClick={() => router.push("/agents")}
  className="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
>
  Agents
</button>

<button
  onClick={() => router.push("/health")}
  className="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
>
  Health
</button>
        </header>
        

        {/* Summary cards */}
        <div className="mb-4 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <StatCard label="Total calls" value={(summary?.total_calls ?? totalCalls).toString()} />
          <StatCard
            label="Top caller"
            value={summary?.top_caller?.name ?? "—"}
            sub={summary?.top_caller ? `${summary.top_caller.call_count} calls` : undefined}
          />
          <StatCard
            label="Avg duration"
            value={summary && summary.avg_duration_seconds > 0 ? formatDuration(Math.round(summary.avg_duration_seconds)) : "—"}
            sub="answered calls"
          />
          <StatCard
            label="Missed-call rate"
            value={summary && summary.total_calls > 0 ? `${(summary.missed_call_rate * 100).toFixed(1)}%` : "—"}
            sub={summary && summary.total_calls > 0 ? `${summary.missed_calls} of ${summary.total_calls}` : undefined}
          />
        </div>
        <div className="mb-8 grid grid-cols-1 gap-4 lg:grid-cols-4">
          <div className="grid grid-cols-2 gap-4 lg:col-span-1 lg:grid-cols-1">
            <StatCard label="Total talk time" value={`${totalMinutes.toFixed(0)} min`} />
            <StatCard label="Active agents" value={stats.length.toString()} />
          </div>
          <div className="lg:col-span-3">
            <DailyChart days={summary?.daily_counts ?? []} />
          </div>
        </div>

        {/* Filter */}
        <div className="mb-4 flex items-center gap-2">
          {DIRECTIONS.map((d) => (
            <button
              key={d}
              onClick={() => changeFilter(() => setDirection(d))}
              className={`rounded-full px-4 py-1.5 text-sm font-medium capitalize transition ${
                direction === d
                  ? "bg-slate-900 text-white"
                  : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
              }`}
            >
              {d}
            </button>
          ))}

          <select
            value={agentId}
            onChange={(e) => {
              const v = e.target.value;
              changeFilter(() => setAgentId(v));
            }}
            className="ml-auto rounded-full bg-white px-4 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100 focus:outline-none focus:ring-slate-400"
          >
            <option value="all">All agents</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
          </select>
        </div>

        {/* Search + date range */}
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <input
            type="search"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search name or number…"
            className="w-full rounded-full bg-white px-4 py-1.5 text-sm text-slate-700 ring-1 ring-slate-200 placeholder:text-slate-400 focus:outline-none focus:ring-slate-400 sm:w-64"
          />

          <div className="flex items-center gap-2 sm:ml-auto">
            <RangeButton label="Today" active={quickRange === "today"} onClick={() => toggleQuickRange("today")} />
            <RangeButton label="This week" active={quickRange === "week"} onClick={() => toggleQuickRange("week")} />
            <RangeButton label="This month" active={quickRange === "month"} onClick={() => toggleQuickRange("month")} />
            <RangeButton label="All" active={!fromDate && !toDate} onClick={() => setRange("", "")} />
            <label className="flex items-center gap-1.5 text-sm text-slate-500">
              From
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
                className="rounded-full bg-white px-3 py-1 text-sm text-slate-700 ring-1 ring-slate-200 focus:outline-none focus:ring-slate-400"
              />
            </label>
            <label className="flex items-center gap-1.5 text-sm text-slate-500">
              To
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
                className="rounded-full bg-white px-3 py-1 text-sm text-slate-700 ring-1 ring-slate-200 focus:outline-none focus:ring-slate-400"
              />
            </label>
            {(fromDate || toDate) && (
              <button
                onClick={() => setRange("", "")}
                className="rounded-full px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
              >
                ✕ Clear dates
              </button>
            )}
            <button
              onClick={handleExport}
              disabled={exporting}
              className="rounded-full bg-slate-900 px-4 py-1.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {exporting ? "Exporting…" : "Export CSV"}
            </button>
          </div>
        </div>
        {exportMsg && (
          <div className="mb-4 text-right text-sm text-slate-500">{exportMsg}</div>
        )}

        {/* Table */}
        <div className="overflow-hidden rounded-xl bg-white ring-1 ring-slate-200">
          {loading ? (
            <div className="p-10 text-center text-sm text-slate-400">Loading…</div>
          ) : error ? (
            <div className="p-10 text-center text-sm text-red-500">{error}</div>
          ) : calls.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-400">No calls found.</div>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-100 text-left text-xs uppercase tracking-wide text-slate-400">
                  <th className="px-5 py-3 font-medium">Contact</th>
                  <th className="px-5 py-3 font-medium">Agent</th>
                  <th className="px-5 py-3 font-medium">Direction</th>
                  <SortHeader label="Time" column="started_at" sortBy={sortBy} sortDir={sortDir} onSort={toggleSort} />
                  <SortHeader label="Duration" column="duration_sec" sortBy={sortBy} sortDir={sortDir} onSort={toggleSort} />
                  <th className="px-5 py-3 font-medium">Recording</th>
                </tr>
              </thead>
              <tbody>
                {calls.map((c) => (
                  <tr key={c.id} className="border-b border-slate-50 last:border-0 hover:bg-slate-50/60">
                    <td className="px-5 py-3">
                      <div className="font-medium">{c.contact_name || "Unknown"}</div>
                      <div className="text-xs text-slate-400">{c.phone_number || "—"}</div>
                    </td>
                    <td className="px-5 py-3 text-slate-600">{c.agent_name || "—"}</td>
                    <td className="px-5 py-3">
                      <DirectionBadge direction={c.direction} />
                    </td>
                    <td className="px-5 py-3 text-slate-600">{formatTime(c.started_at)}</td>
                    <td className="px-5 py-3 text-slate-600">{formatDuration(c.duration_sec)}</td>
                    <td className="px-5 py-3">
                      <RecordingCell call={c} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* Pagination */}
        {!error && total > 0 && (
          <div className="mt-4 flex items-center justify-between text-sm text-slate-500">
            <span>
              {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} of {total}
            </span>
            <div className="flex items-center gap-2">
              <button
                onClick={() => setPage((p) => p - 1)}
                disabled={loading || page <= 1}
                className="rounded-lg px-3 py-1.5 font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100 disabled:opacity-40 disabled:hover:bg-transparent"
              >
                Previous
              </button>
              <span>
                Page {page} of {totalPages}
              </span>
              <button
                onClick={() => setPage((p) => p + 1)}
                disabled={loading || page >= totalPages}
                className="rounded-lg px-3 py-1.5 font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100 disabled:opacity-40 disabled:hover:bg-transparent"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function RangeButton({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className={`rounded-full px-4 py-1.5 text-sm font-medium transition ${
        active ? "bg-slate-900 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
      }`}
    >
      {label}
    </button>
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

function SortHeader({ label, column, sortBy, sortDir, onSort }: {
  label: string;
  column: SortBy;
  sortBy: SortBy;
  sortDir: SortDir;
  onSort: (column: SortBy) => void;
}) {
  const active = sortBy === column;
  return (
    <th
      className="px-5 py-3 font-medium"
      aria-sort={active ? (sortDir === "asc" ? "ascending" : "descending") : "none"}
    >
      <button
        onClick={() => onSort(column)}
        className={`inline-flex items-center gap-1 uppercase tracking-wide hover:text-slate-600 ${active ? "text-slate-600" : ""}`}
      >
        {label}
        {active && <span aria-hidden="true">{sortDir === "asc" ? "▲" : "▼"}</span>}
      </button>
    </th>
  );
}

function StatCard({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-xl bg-white p-5 ring-1 ring-slate-200">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-400">{label}</div>
      <div className="mt-2 truncate text-2xl font-semibold" title={value}>{value}</div>
      {sub && <div className="mt-0.5 text-xs text-slate-400">{sub}</div>}
    </div>
  );
}

// Calls per day (India time) as a lightweight CSS bar chart; hover a bar for its count.
function DailyChart({ days }: { days: { date: string; count: number }[] }) {
  const max = Math.max(0, ...days.map((d) => d.count));
  const total = days.reduce((sum, d) => sum + d.count, 0);
  return (
    <div className="flex h-full flex-col rounded-xl bg-white p-5 ring-1 ring-slate-200">
      <div className="flex items-baseline justify-between">
        <div className="text-xs font-medium uppercase tracking-wide text-slate-400">Calls per day · last 14 days</div>
        <div className="text-xs text-slate-400">{total} total</div>
      </div>
      {days.length === 0 ? (
        <div className="flex flex-1 items-center justify-center py-10 text-sm text-slate-400">No data yet.</div>
      ) : (
        <>
          <div className="mt-4 flex h-32 flex-1 items-end gap-0.5 border-b border-slate-200" role="img"
               aria-label={`Calls per day: ${days.map((d) => `${shortDay(d.date)} ${d.count}`).join(", ")}`}>
            {days.map((d) => (
              // Full-height column = generous hover target; the bar inside is the mark.
              <div key={d.date} className="group relative flex h-full flex-1 items-end">
                <div
                  className="w-full rounded-t bg-slate-700 transition-colors group-hover:bg-slate-900"
                  style={{ height: max > 0 ? `${(d.count / max) * 100}%` : "0%", minHeight: d.count > 0 ? 2 : 0 }}
                />
                <div className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-1 -translate-x-1/2 whitespace-nowrap rounded-md bg-slate-900 px-2 py-1 text-xs text-white opacity-0 shadow group-hover:opacity-100">
                  {shortDay(d.date)} · {d.count} {d.count === 1 ? "call" : "calls"}
                </div>
              </div>
            ))}
          </div>
          <div className="mt-1.5 flex justify-between text-[11px] text-slate-400">
            <span>{shortDay(days[0].date)}</span>
            <span>{max > 0 ? `peak ${max}/day` : "no calls in this period"}</span>
            <span>{shortDay(days[days.length - 1].date)}</span>
          </div>
        </>
      )}
    </div>
  );
}

// "2026-10-22" -> "22 Oct" (a plain calendar date, so format it in UTC to avoid shifting).
function shortDay(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" });
}

function DirectionBadge({ direction }: { direction: string }) {
  const styles: Record<string, string> = {
    incoming: "bg-blue-50 text-blue-700",
    outgoing: "bg-emerald-50 text-emerald-700",
    missed: "bg-red-50 text-red-700",
    rejected: "bg-amber-50 text-amber-700",
  };
  return (
    <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-medium capitalize ${styles[direction] || "bg-slate-100 text-slate-600"}`}>
      {direction}
    </span>
  );
}

function formatTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatDuration(sec: number): string {
  if (sec <= 0) return "—";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}