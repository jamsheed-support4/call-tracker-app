"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  ensureSession,
  getAgents,
  getAlerts,
  isUnauthorized,
  markAlertRead,
  markAllAlertsRead,
  type Agent,
  type AlertPage,
} from "@/lib/api";
import { alertsChanged } from "@/app/_components/AlertsBell";
import Badge from "@/app/_components/Badge";
import Button from "@/app/_components/Button";
import Card from "@/app/_components/Card";
import DateFilter, { type Preset } from "@/app/_components/DateFilter";
import Pagination from "@/app/_components/Pagination";
import SegmentedControl from "@/app/_components/SegmentedControl";
import Select from "@/app/_components/Select";
import { Stacked, TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { ErrorState, LoadingRows, StatePanel } from "@/app/_components/TableState";
import { istMonthStart, istToday, istWeekStart } from "@/app/_components/dates";
import { ago, istFull, useLiveRefresh, useNow } from "@/app/_components/live";

const PAGE_SIZE = 50;
const COLUMNS = 5;

type View = "open" | "resolved";
const VIEWS = [
  { value: "open", label: "Open" },
  { value: "resolved", label: "Resolved" },
] as const;

const SEVERITY = {
  high: { tone: "danger", label: "High" },
  medium: { tone: "warning", label: "Medium" },
  low: { tone: "muted", label: "Low" },
} as const;

export default function AlertsPage() {
  const router = useRouter();
  const now = useNow();
  const [view, setView] = useState<View>("open");
  const [agentId, setAgentId] = useState("all");
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [quick, setQuick] = useState<Exclude<Preset, "all"> | null>(null);
  const [page, setPage] = useState(1);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [data, setData] = useState<AlertPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (!ensureSession()) return;
    getAgents()
      .then(setAgents)
      .catch(() => {}); // the filter just stays empty
  }, []);

  useEffect(() => {
    if (!ensureSession()) return;
    let cancelled = false;
    getAlerts({
      status: view,
      agent_id: agentId === "all" ? undefined : agentId,
      from: fromDate ? `${fromDate}T00:00:00+05:30` : undefined,
      to: toDate ? `${toDate}T23:59:59.999+05:30` : undefined,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
    })
      .then((d) => {
        if (cancelled) return;
        setData(d);
        setError(null);
      })
      .catch((e) => !cancelled && !isUnauthorized(e) && setError(e.message))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [view, agentId, fromDate, toDate, page, reload]);

  useLiveRefresh(() => setReload((n) => n + 1));

  const change = (fn: () => void) => {
    fn();
    setPage(1);
    setLoading(true);
  };

  const setRange = (from: string, to: string, which: Exclude<Preset, "all"> | null = null) =>
    change(() => {
      setFromDate(from);
      setToDate(to);
      setQuick(which);
    });

  const pickPreset = (p: Preset) => {
    if (p === "all") return setRange("", "");
    const today = istToday();
    setRange(p === "today" ? today : p === "week" ? istWeekStart(today) : istMonthStart(today), today, p);
  };

  const readAll = () =>
    markAllAlertsRead()
      .then(() => {
        alertsChanged();
        setReload((n) => n + 1);
      })
      .catch(() => {});

  const openAgent = (alertId: string, read: boolean, agent: string) => {
    if (!read) markAlertRead(alertId).then(alertsChanged).catch(() => {});
    router.push(`/health#agent-${agent}`);
  };

  const preset: Preset | null = quick ?? (!fromDate && !toDate ? "all" : null);
  const items = data?.items ?? [];

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
          <div className="flex flex-wrap items-baseline gap-x-[12px] gap-y-[4px]">
            <h2 className="text-h4 text-ink">Alerts</h2>
            {data && <span className="text-small text-muted">{data.unread} unread open</span>}
          </div>
          <SegmentedControl
            options={VIEWS}
            value={view}
            onChange={(v) => change(() => setView(v))}
            ariaLabel="Open or resolved alerts"
          />
        </div>

        <div className="flex flex-wrap items-center gap-[12px] px-gutter py-[20px]">
          <Select
            variant="boxed"
            ariaLabel="Filter by agent"
            value={agentId}
            onChange={(v) => change(() => setAgentId(v))}
            options={[{ value: "all", label: "All agents" }, ...agents.map((a) => ({ value: a.id, label: a.name }))]}
            className="min-w-[180px]"
          />
          <DateFilter
            preset={preset}
            fromDate={fromDate}
            toDate={toDate}
            onSelectPreset={(p) => p !== preset && pickPreset(p)}
            onApplyCustom={(from, to) => setRange(from, to)}
          />
          <div className="flex-1" />
          <Button variant="outline" size="sm" onClick={readAll} disabled={!data?.unread}>
            Mark all read
          </Button>
        </div>

        <div className="overflow-x-auto">
          {error ? (
            <ErrorState title="Couldn't load alerts" message={error} onRetry={() => setReload((n) => n + 1)} />
          ) : !loading && items.length === 0 ? (
            <StatePanel icon="bell" title={view === "open" ? "No open alerts" : "No resolved alerts"}>
              <p>
                Alerts are raised by the 30-minute office-hours check when an agent goes offline, stays offline,
                drops off often, or never syncs.
              </p>
            </StatePanel>
          ) : (
            <Table>
              <THead>
                <Th>Severity</Th>
                <Th>Agent</Th>
                <Th>Alert</Th>
                <Th>Raised</Th>
                <Th>{view === "open" ? "Read" : "Resolved"}</Th>
              </THead>
              {loading && !data ? (
                <LoadingRows columns={COLUMNS} />
              ) : (
                <TBody>
                  {items.map((a) => (
                    <Tr key={a.id} onClick={() => openAgent(a.id, !!a.read_at, a.agent_id)}>
                      <Td>
                        <Badge tone={SEVERITY[a.severity].tone}>{SEVERITY[a.severity].label}</Badge>
                      </Td>
                      <Td className={a.read_at ? "text-ink" : "font-bold text-ink"}>{a.agent_name}</Td>
                      <Td>
                        <Stacked primary={a.title} secondary={a.detail ?? ""} />
                      </Td>
                      <Td className="whitespace-nowrap text-muted">
                        <span title={istFull(a.created_at)}>{ago(now - Date.parse(a.created_at))}</span>
                      </Td>
                      <Td className="whitespace-nowrap text-muted">
                        {view === "open" ? (
                          a.read_at ? (
                            "Read"
                          ) : (
                            <Badge tone="primary">New</Badge>
                          )
                        ) : a.resolved_at ? (
                          <span title={istFull(a.resolved_at)}>{ago(now - Date.parse(a.resolved_at))}</span>
                        ) : (
                          "—"
                        )}
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              )}
            </Table>
          )}
        </div>
        {data && data.total > PAGE_SIZE && (
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={data.total}
            busy={loading}
            onChange={(p) => {
              setPage(p);
              setLoading(true);
            }}
            noun="alerts"
          />
        )}
      </Card>
    </div>
  );
}
