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
import Badge, { type Tone } from "@/app/_components/Badge";
import Card from "@/app/_components/Card";
import StatCard from "@/app/_components/StatCard";
import { Stacked, TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { ErrorState, LoadingRows, StatePanel } from "@/app/_components/TableState";
import { formatCount } from "@/app/_components/format";

const TABLE_COLUMNS = 6;

const RECORDING_BADGES: Record<RecordingBadge, { label: string; tone: Tone; severity: number }> = {
  none: { label: "None", tone: "danger", severity: 3 },
  low: { label: "Low", tone: "warning", severity: 2 },
  good: { label: "Good", tone: "success", severity: 0 },
  no_calls: { label: "No calls", tone: "muted", severity: 0 },
};

const SYNC_BADGES: Record<SyncBadge, { label: string; tone: Tone; severity: number }> = {
  critical: { label: "Critical", tone: "danger", severity: 3 },
  stale: { label: "Stale", tone: "warning", severity: 2 },
  no_data: { label: "Never synced", tone: "muted", severity: 1 },
  active: { label: "Active", tone: "success", severity: 0 },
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
  const [retry, setRetry] = useState(0); // bumped by "Try again" to re-run the fetch below

  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    getHealth()
      .then(setReport)
      .catch((e) => {
        if (!isUnauthorized(e)) setError(e.message); // 401 → already redirecting
      })
      .finally(() => setLoading(false));
  }, [retry]);

  const agents = report ? [...report.agents].sort(byWorstFirst) : [];
  const days = report?.days ?? 7;

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {report && agents.length > 0 && <Summary agents={agents} />}

      <Card>
        <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
          <h2 className="text-h4 text-ink">Agent health</h2>
          <span className="text-body text-muted">Last {days} days</span>
        </div>

        <div className="mt-[20px] overflow-x-auto">
          {error ? (
            <ErrorState
              title="Couldn't load health"
              message={error}
              onRetry={() => setRetry((n) => n + 1)}
            />
          ) : !loading && agents.length === 0 ? (
            <StatePanel icon="health" title="No active agents">
              <p>
                <Link href="/agents" className="font-bold text-primary-ink underline">
                  Add or enable one
                </Link>{" "}
                to start monitoring recording coverage and phone sync.
              </p>
            </StatePanel>
          ) : (
            <Table>
              <THead>
                <Th>Agent</Th>
                <Th>Calls ({days}d)</Th>
                <Th>Recordings</Th>
                <Th>Recording</Th>
                <Th>Last seen</Th>
                <Th>Sync</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {agents.map((a) => (
                    <Tr key={a.user_id} onClick={() => router.push(`/agents/${a.user_id}`)}>
                      <Td>
                        <Link
                          href={`/agents/${a.user_id}`}
                          onClick={(e) => e.stopPropagation()}
                          className="font-bold text-ink hover:text-primary-ink"
                        >
                          {a.name}
                        </Link>
                      </Td>
                      <Td className="text-muted">{formatCount(a.answered_calls)}</Td>
                      <Td>
                        {a.answered_calls === 0 ? (
                          <span className="text-muted">—</span>
                        ) : (
                          <Stacked
                            primary={`${formatCount(a.recordings)} · ${Math.round((a.coverage ?? 0) * 100)}%`}
                            secondary={a.uploading > 0 ? `${formatCount(a.uploading)} uploading` : ""}
                          />
                        )}
                      </Td>
                      <Td>
                        <Badge tone={RECORDING_BADGES[a.recording_badge].tone}>
                          {RECORDING_BADGES[a.recording_badge].label}
                        </Badge>
                      </Td>
                      <Td className="whitespace-nowrap text-muted">
                        {a.last_synced_at ? (
                          <span title={formatIst(a.last_synced_at)}>
                            {timeAgo(a.last_synced_at, report!.generated_at)}
                          </span>
                        ) : (
                          "—"
                        )}
                      </Td>
                      <Td>
                        <Badge tone={SYNC_BADGES[a.sync_badge].tone}>
                          {SYNC_BADGES[a.sync_badge].label}
                        </Badge>
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              )}
            </Table>
          )}
        </div>
      </Card>

      {report && agents.length > 0 && (
        <p className="text-small text-muted">
          Calls = answered calls in the last {days} days (missed/zero-length calls excluded). Recording: Good ≥ 80%
          coverage. Calls received in the last hour that are still uploading aren&apos;t counted as missing. Last
          seen = when the phone last contacted the server (a call or an automatic heartbeat); Stale after 24h,
          Critical after 72h.
        </p>
      )}
    </div>
  );
}

// The banner's counts, now as kit counter tiles. Same expressions as before —
// only where they render has changed.
function Summary({ agents }: { agents: AgentHealth[] }) {
  const gaps = agents.filter((a) => a.recording_badge === "none" || a.recording_badge === "low").length;
  const notSynced = agents.filter((a) => a.sync_badge === "stale" || a.sync_badge === "critical").length;
  const critical = agents.filter((a) => a.sync_badge === "critical").length;
  const never = agents.filter((a) => a.sync_badge === "no_data").length;
  const healthy = gaps + notSynced + never === 0;

  return (
    <div className="flex flex-col gap-gutter">
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Active agents" value={formatCount(agents.length)} />
        <StatCard label="Recording gaps" value={formatCount(gaps)} />
        <StatCard
          label="Not synced 24h+"
          value={formatCount(notSynced)}
          sub={critical ? `${formatCount(critical)} over 72h` : undefined}
        />
        <StatCard label="Never synced" value={formatCount(never)} />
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
