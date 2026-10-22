"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { getCalls, getStats, getAgents, clearToken, getToken, fetchRecording, type Call, type Stat, type Agent } from "@/lib/api";

const DIRECTIONS = ["all", "incoming", "outgoing", "missed", "rejected"];
const PAGE_SIZE = 50;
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

  const handleError = (e: Error, show: (msg: string) => void) => {
    if (e.message === "unauthorized") {
      clearToken();
      router.push("/login");
    } else {
      show(e.message);
    }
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
    if (!getToken()) {
      router.push("/login");
      return;
    }
    setAgentLoading(true);
    Promise.all([getAgents(), getStats()])
      .then(([agents, stats]) => {
        setAgent(agents.find((a) => a.id === agentId) ?? null);
        setStat(stats.find((s) => s.user_id === agentId) ?? null);
      })
      .catch((e) => handleError(e, setError))
      .finally(() => setAgentLoading(false));
  }, [agentId, router]);

  // This agent's calls, with the same filters/pagination as the main dashboard.
  useEffect(() => {
    if (!getToken()) return; // the effect above redirects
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
  }, [agentId, direction, search, fromDate, toDate, page, router]);

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const filtersActive = direction !== "all" || !!search || !!fromDate || !!toDate;

  if (!agentLoading && !agent && !error) {
    return (
      <div className="min-h-screen bg-slate-50 text-slate-900">
        <div className="mx-auto max-w-6xl px-6 py-10">
          <BackLink onClick={() => router.push("/agents")} />
          <div className="mt-8 rounded-xl bg-white p-10 text-center text-sm text-slate-400 ring-1 ring-slate-200">
            Agent not found.
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <div className="mx-auto max-w-6xl px-6 py-10">
        {/* Header */}
        <header className="mb-8 flex items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-3">
              <h1 className="text-2xl font-semibold tracking-tight">{agent?.name ?? (agentLoading ? "Loading…" : "—")}</h1>
              {agent && (
                <span
                  className={
                    agent.is_active
                      ? "rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700"
                      : "rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-500"
                  }
                >
                  {agent.is_active ? "Active" : "Disabled"}
                </span>
              )}
            </div>
            <p className="mt-1 text-sm text-slate-500">{agent?.email ?? " "}</p>
          </div>
          <BackLink onClick={() => router.push("/agents")} />
        </header>

        {/* Summary cards */}
        <div className="mb-8 grid grid-cols-1 gap-4 sm:grid-cols-3">
          <StatCard label="Total calls" value={(stat?.total_calls ?? 0).toString()} />
          <StatCard label="Total talk time" value={`${(stat?.total_minutes ?? 0).toFixed(0)} min`} />
          <StatCard label={filtersActive ? "Matching filters" : "Calls listed"} value={loading ? "…" : total.toString()} />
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
          </div>
        </div>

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
                  <th className="px-5 py-3 font-medium">Direction</th>
                  <th className="px-5 py-3 font-medium">Time</th>
                  <th className="px-5 py-3 font-medium">Duration</th>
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

function BackLink({ onClick }: { onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className="shrink-0 rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
    >
      ← Back to agents
    </button>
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

function StatCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-xl bg-white p-5 ring-1 ring-slate-200">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-400">{label}</div>
      <div className="mt-2 text-2xl font-semibold">{value}</div>
    </div>
  );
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

function RecordingCell({ call }: { call: Call }) {
  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  if (call.recording_status === "not_needed")
    return <span className="text-xs text-slate-400">—</span>;
  if (call.recording_status === "not_found")
    return <span className="text-xs text-red-500">Not found</span>;
  if (call.recording_status !== "uploaded")
    return <span className="text-xs text-amber-600">Pending</span>;

  if (audioUrl) {
    return <audio controls src={audioUrl} className="h-8 w-48" />;
  }

  return (
    <button
      onClick={async () => {
        setLoading(true);
        try {
          const url = await fetchRecording(call.id);
          setAudioUrl(url);
        } catch {
          // ignore for now
        } finally {
          setLoading(false);
        }
      }}
      className="rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
      disabled={loading}
    >
      {loading ? "Loading…" : "▶ Play"}
    </button>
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
