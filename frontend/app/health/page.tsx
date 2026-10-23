"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  getHealth,
  ensureSession,
  isUnauthorized,
  type AgentHealth,
  type HealthReport,
  type RecordingBadge,
  type SyncBadge,
} from "@/lib/api";

const RECORDING_BADGES: Record<RecordingBadge, { label: string; className: string; severity: number }> = {
  none: { label: "None", className: "bg-red-50 text-red-700", severity: 3 },
  low: { label: "Low", className: "bg-amber-50 text-amber-700", severity: 2 },
  good: { label: "Good", className: "bg-emerald-50 text-emerald-700", severity: 0 },
  no_calls: { label: "No calls", className: "bg-slate-100 text-slate-500", severity: 0 },
};

const SYNC_BADGES: Record<SyncBadge, { label: string; className: string; severity: number }> = {
  critical: { label: "Critical", className: "bg-red-50 text-red-700", severity: 3 },
  stale: { label: "Stale", className: "bg-amber-50 text-amber-700", severity: 2 },
  no_data: { label: "Never synced", className: "bg-slate-100 text-slate-500", severity: 1 },
  active: { label: "Active", className: "bg-emerald-50 text-emerald-700", severity: 0 },
};

// Worst problem first, then most total trouble, then name.
function byWorstFirst(a: AgentHealth, b: AgentHealth): number {
  const ra = RECORDING_BADGES[a.recording_badge].severity;
  const sa = SYNC_BADGES[a.sync_badge].severity;
  const rb = RECORDING_BADGES[b.recording_badge].severity;
  const sb = SYNC_BADGES[b.sync_badge].severity;
  return Math.max(rb, sb) - Math.max(ra, sa) || rb + sb - (ra + sa) || a.name.localeCompare(b.name);
}

export default function HealthPage() {
  const router = useRouter();
  const [report, setReport] = useState<HealthReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    getHealth()
      .then(setReport)
      .catch((e) => {
        if (!isUnauthorized(e)) setError(e.message); // 401 → already redirecting
      })
      .finally(() => setLoading(false));
  }, []);

  const agents = report ? [...report.agents].sort(byWorstFirst) : [];
  const days = report?.days ?? 7;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <div className="mx-auto max-w-5xl px-6 py-10">
        <header className="mb-8 flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Health</h1>
            <p className="mt-1 text-sm text-slate-500">Recording gaps and phone sync status, active agents</p>
          </div>
          <button
            onClick={() => router.push("/")}
            className="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
          >
            ← Back to calls
          </button>
        </header>

        {report && agents.length > 0 && <Summary agents={agents} />}

        <div className="overflow-hidden rounded-xl bg-white ring-1 ring-slate-200">
          {loading ? (
            <div className="p-10 text-center text-sm text-slate-400">Loading…</div>
          ) : error ? (
            <div className="p-10 text-center text-sm text-red-500">{error}</div>
          ) : agents.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-400">
              No active agents. <Link href="/agents" className="underline">Add or enable one</Link>.
            </div>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-100 text-left text-xs uppercase tracking-wide text-slate-400">
                  <th className="px-5 py-3 font-medium">Agent</th>
                  <th className="px-5 py-3 font-medium">Calls ({days}d)</th>
                  <th className="px-5 py-3 font-medium">Recordings</th>
                  <th className="px-5 py-3 font-medium">Recording</th>
                  <th className="px-5 py-3 font-medium">Last seen</th>
                  <th className="px-5 py-3 font-medium">Sync</th>
                </tr>
              </thead>
              <tbody>
                {agents.map((a) => (
                  <tr
                    key={a.user_id}
                    onClick={() => router.push(`/agents/${a.user_id}`)}
                    className="cursor-pointer border-b border-slate-50 last:border-0 hover:bg-slate-50"
                  >
                    <td className="px-5 py-3 font-medium">
                      <Link href={`/agents/${a.user_id}`} onClick={(e) => e.stopPropagation()}>
                        {a.name}
                      </Link>
                    </td>
                    <td className="px-5 py-3 text-slate-600">{a.answered_calls}</td>
                    <td className="px-5 py-3 text-slate-600">
                      {a.answered_calls === 0 ? (
                        "—"
                      ) : (
                        <>
                          {a.recordings}
                          <span className="text-slate-400"> · {Math.round((a.coverage ?? 0) * 100)}%</span>
                        </>
                      )}
                      {a.uploading > 0 && (
                        <span className="block text-xs text-slate-400">{a.uploading} uploading</span>
                      )}
                    </td>
                    <td className="px-5 py-3">
                      <Badge {...RECORDING_BADGES[a.recording_badge]} />
                    </td>
                    <td className="px-5 py-3 text-slate-600">
                      {a.last_synced_at ? (
                        <span title={formatIst(a.last_synced_at)}>{timeAgo(a.last_synced_at, report!.generated_at)}</span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-5 py-3">
                      <Badge {...SYNC_BADGES[a.sync_badge]} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {report && agents.length > 0 && (
          <p className="mt-3 text-xs text-slate-400">
            Calls = answered calls in the last {days} days (missed/zero-length calls excluded). Recording: Good ≥ 80%
            coverage. Calls received in the last hour that are still uploading aren&apos;t counted as missing. Last
            seen = when the phone last contacted the server (a call or an automatic heartbeat); Stale after 24h,
            Critical after 72h.
          </p>
        )}
      </div>
    </div>
  );
}

function Summary({ agents }: { agents: AgentHealth[] }) {
  const gaps = agents.filter((a) => a.recording_badge === "none" || a.recording_badge === "low").length;
  const notSynced = agents.filter((a) => a.sync_badge === "stale" || a.sync_badge === "critical").length;
  const critical = agents.filter((a) => a.sync_badge === "critical").length;
  const never = agents.filter((a) => a.sync_badge === "no_data").length;

  const parts: string[] = [];
  if (gaps) parts.push(`${gaps} ${gaps === 1 ? "agent" : "agents"} with recording gaps`);
  if (notSynced) {
    parts.push(
      `${notSynced} ${notSynced === 1 ? "phone" : "phones"} not synced in 24h+` +
        (critical ? ` (${critical} over 72h)` : "")
    );
  }
  if (never) parts.push(`${never} never synced`);

  return (
    <p
      className={`mb-4 rounded-xl px-5 py-3 text-sm ring-1 ${
        parts.length ? "bg-amber-50 text-amber-800 ring-amber-200" : "bg-emerald-50 text-emerald-800 ring-emerald-200"
      }`}
    >
      {parts.length ? parts.join(" · ") : "All agents look healthy."}
    </p>
  );
}

function Badge({ label, className }: { label: string; className: string }) {
  return <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${className}`}>{label}</span>;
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
