"use client";

import { useEffect, useState } from "react";
import { getStats, getStatsSummary, ensureSession, type Stat, type StatsSummary } from "@/lib/api";
import BarChart from "@/app/_components/BarChart";
import StatCard from "@/app/_components/StatCard";
import { formatCount, formatDuration } from "@/app/_components/format";

export default function Dashboard() {
  const [stats, setStats] = useState<Stat[]>([]);
  const [summary, setSummary] = useState<StatsSummary | null>(null);

  // Dashboard-wide summary + 14-day trend; independent of the table filters, so load once.
  useEffect(() => {
    if (!ensureSession()) return;
    getStatsSummary()
      .then(setSummary)
      .catch(() => {}); // tiles fall back to "—"; the calls effect handles auth errors
  }, []);

  // Per-agent totals, for the talk-time and active-agent tiles. Used to live in
  // the call log's fetch; it has its own effect now that the pages are split.
  useEffect(() => {
    if (!ensureSession()) return;
    getStats()
      .then(setStats)
      .catch(() => {}); // tiles fall back to "—"; a 401 redirects inside the API layer
  }, []);

  const totalCalls = stats.reduce((sum, s) => sum + s.total_calls, 0);
  const totalMinutes = stats.reduce((sum, s) => sum + s.total_minutes, 0);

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
    </div>
  );
}
