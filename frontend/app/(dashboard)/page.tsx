"use client";

import { useEffect, useState } from "react";
import { getStats, getStatsSummary, ensureSession, isUnauthorized, type Stat, type StatsSummary } from "@/lib/api";
import BarChart from "@/app/_components/BarChart";
import Card from "@/app/_components/Card";
import ChannelStats from "@/app/_components/ChannelStats";
import StatCard from "@/app/_components/StatCard";
import { ErrorState } from "@/app/_components/TableState";
import { formatCount, formatDuration, unansweredLine } from "@/app/_components/format";

export default function Dashboard() {
  const [stats, setStats] = useState<Stat[]>([]);
  const [summary, setSummary] = useState<StatsSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0); // bumped by "Try again" to re-run the fetch below

  // Dashboard-wide summary + 14-day trend, plus the per-agent totals behind the
  // talk-time and active-agent tiles. Both are independent of any filter, so
  // they load once together.
  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    let cancelled = false; // ignore a response that lands after a remount
    setLoading(true);
    setError(null);
    Promise.all([getStatsSummary(), getStats()])
      .then(([s, st]) => {
        if (cancelled) return;
        setSummary(s);
        setStats(st);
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
  }, [retry]);

  const totalCalls = stats.reduce((sum, s) => sum + s.total_calls, 0);
  const totalMinutes = stats.reduce((sum, s) => sum + s.total_minutes, 0);

  if (error) {
    return (
      <div className="mx-auto max-w-[1153px]">
        <Card>
          <ErrorState
            title="Couldn't load dashboard"
            message={error}
            onRetry={() => setRetry((n) => n + 1)}
          />
        </Card>
      </div>
    );
  }

  if (loading) return <DashboardSkeleton />;

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {/* Counters */}
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-2 lg:grid-cols-3">
        <StatCard
          label="Total calls"
          value={formatCount(summary?.total_calls ?? totalCalls)}
          trend={summary?.daily_counts.map((d) => d.count)}
          detail={unansweredLine(summary?.unanswered_calls)}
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

      <ChannelStats byChannel={summary?.by_channel} />

      <BarChart title="Calls per day" subtitle="Last 14 days" days={summary?.daily_counts ?? []} />
    </div>
  );
}

// Placeholders at the real tile and chart heights, so the page doesn't flash
// empty cards before the first load lands.
function DashboardSkeleton() {
  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter" aria-busy="true">
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-2 lg:grid-cols-3">
        {Array.from({ length: 6 }, (_, i) => (
          <Card
            key={i}
            variant="tile"
            className="flex min-h-[98px] flex-col justify-center gap-[10px] px-gutter py-[20px]"
          >
            <div
              className="h-[18px] w-[45%] animate-pulse rounded-full bg-canvas"
              style={{ animationDelay: `${i * 80}ms` }}
            />
            <div
              className="h-[10px] w-[70%] animate-pulse rounded-full bg-canvas"
              style={{ animationDelay: `${i * 80}ms` }}
            />
          </Card>
        ))}
      </div>
      <Card className="flex h-[280px] flex-col gap-[10px] p-gutter">
        <div className="h-[18px] w-[160px] animate-pulse rounded-full bg-canvas" />
        <div className="h-[10px] w-[110px] animate-pulse rounded-full bg-canvas" />
        <div className="mt-auto h-[160px] animate-pulse rounded-control bg-canvas" />
      </Card>
    </div>
  );
}
