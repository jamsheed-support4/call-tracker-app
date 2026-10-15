"use client";
import { useRouter } from "next/navigation";

import { useEffect, useState } from "react";
import { getCalls, getStats, getAgents, clearToken, getToken, fetchRecording, type Call, type Stat, type Agent } from "@/lib/api";const DIRECTIONS = ["all", "incoming", "outgoing", "missed", "rejected"];

export default function Dashboard() {
  const [calls, setCalls] = useState<Call[]>([]);
  const [stats, setStats] = useState<Stat[]>([]);
  const [direction, setDirection] = useState("all");
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentId, setAgentId] = useState("all");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

    const router = useRouter();

  // Load the agent list once for the filter dropdown.
  useEffect(() => {
    if (!getToken()) return;
    getAgents()
      .then(setAgents)
      .catch(() => {}); // the calls effect below already handles auth errors
  }, []);

  useEffect(() => {
    if (!getToken()) {
      router.push("/login");
      return;
    }
    setLoading(true);
    setError(null);
    Promise.all([
      getCalls({
        direction: direction === "all" ? undefined : direction,
        user_id: agentId === "all" ? undefined : agentId,
        limit: 200,
      }),
      getStats(),
    ])
      .then(([c, s]) => {
        setCalls(c);
        setStats(s);
      })
      .catch((e) => {
        if (e.message === "unauthorized") {
          clearToken();
          router.push("/login");
        } else {
          setError(e.message);
        }
      })
      .finally(() => setLoading(false));
  }, [direction, agentId, router]);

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

<button
  onClick={() => router.push("/agents")}
  className="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
>
  Agents
</button>
        </header>
        

        {/* Summary cards */}
        <div className="mb-8 grid grid-cols-1 gap-4 sm:grid-cols-3">
          <StatCard label="Total calls" value={totalCalls.toString()} />
          <StatCard label="Total talk time" value={`${totalMinutes.toFixed(0)} min`} />
          <StatCard label="Active agents" value={stats.length.toString()} />
        </div>

        {/* Filter */}
        <div className="mb-4 flex items-center gap-2">
          {DIRECTIONS.map((d) => (
            <button
              key={d}
              onClick={() => setDirection(d)}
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
            onChange={(e) => setAgentId(e.target.value)}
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
      </div>
    </div>
  );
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