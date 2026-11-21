"use client";

import { useRef, type KeyboardEvent } from "react";
import type { AgentHealth } from "@/lib/api";
import Badge from "@/app/_components/Badge";
import Card from "@/app/_components/Card";
import Icon from "@/app/_components/Icon";
import Tooltip from "@/app/_components/Tooltip";
import { TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { LoadingRows, StatePanel } from "@/app/_components/TableState";
import { formatCount } from "@/app/_components/format";
import { ago, istFull } from "@/app/_components/live";
import { deviceLine, missingPermissions, needsAppUpdate, offlineTodayText, pct, TAB_LABELS, topIssue, type Slot, type Tab } from "./logic";
import { Avatar, Dot, SEVERITY_DOT, StatusPill, STATUS_TEXT, statusDetail, TimelineStrip } from "./parts";

export function rowButtonId(id: string) {
  return `agent-row-${id}`;
}

function Tabs({
  tabs,
  counts,
  tab,
  onTab,
}: {
  tabs: Tab[];
  counts: Partial<Record<Tab, number>>;
  tab: Tab;
  onTab: (t: Tab) => void;
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  // Arrow keys move between tabs (the usual tablist pattern).
  const onKeyDown = (e: KeyboardEvent, i: number) => {
    const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = (i + d + tabs.length) % tabs.length;
    onTab(tabs[next]);
    refs.current[next]?.focus();
  };
  return (
    <div role="tablist" aria-label="Filter agents" className="flex flex-wrap gap-[4px] rounded-control bg-canvas p-[4px]">
      {tabs.map((t, i) => (
        <button
          key={t}
          ref={(el) => {
            refs.current[i] = el;
          }}
          type="button"
          role="tab"
          aria-selected={tab === t}
          aria-controls="agents-table"
          tabIndex={tab === t ? 0 : -1}
          onClick={() => onTab(t)}
          onKeyDown={(e) => onKeyDown(e, i)}
          className={`whitespace-nowrap rounded-chip px-[12px] py-[6px] text-body transition-colors focus-visible:outline-2 focus-visible:outline-primary ${
            tab === t ? "bg-surface font-bold text-ink shadow-sm" : "text-muted hover:text-ink"
          }`}
        >
          {TAB_LABELS[t]} ({formatCount(counts[t] ?? 0)})
        </button>
      ))}
    </div>
  );
}

function HeaderTip({ label, tip }: { label: string; tip: string }) {
  return (
    <span className="inline-flex items-center gap-[4px]">
      {label}
      <Tooltip label={`About ${label}`} content={<p>{tip}</p>}>
        <span aria-hidden="true" className="inline-flex size-[16px] items-center justify-center rounded-full bg-line text-[10px] font-bold text-muted">
          ?
        </span>
      </Tooltip>
    </span>
  );
}

function AgentCell({
  agent: a,
  now,
  newestVersion,
  selected,
  onOpen,
}: {
  agent: AgentHealth;
  now: number;
  newestVersion: string | null;
  selected: boolean;
  onOpen: () => void;
}) {
  const device = deviceLine(a);
  const update = needsAppUpdate(a, newestVersion);
  const missing = missingPermissions(a).length;
  return (
    <div className="flex min-w-0 items-center gap-[10px]">
      <Avatar agent={a} />
      <div className="min-w-0">
        {/* The button's ::after covers the whole row, so the row is one click target. */}
        <button
          id={rowButtonId(a.user_id)}
          type="button"
          onClick={onOpen}
          aria-haspopup="dialog"
          aria-expanded={selected}
          title={a.name}
          className="block max-w-full truncate text-left font-bold text-ink after:absolute after:inset-0 after:rounded-control after:content-[''] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-primary"
        >
          {a.name}
        </button>
        <span className="block truncate text-small text-muted" title={a.last_synced_at ? istFull(a.last_synced_at) : undefined}>
          {a.last_synced_at ? `Last seen ${ago(now - Date.parse(a.last_synced_at))}` : "Never seen"}
        </span>
        {device && (
          <span className="block truncate text-small text-muted" title={device}>
            {device}
          </span>
        )}
        {(update || missing > 0) && (
          <span className="mt-[2px] flex flex-wrap gap-[4px]">
            {update && (
              <Badge tone="warning" className="px-[6px]! py-0! normal-case!">
                <span title={`Newest app reported: ${newestVersion}`}>Update app</span>
              </Badge>
            )}
            {missing > 0 && (
              <Badge tone="danger" className="px-[6px]! py-0! normal-case!">
                {missing === 1 ? "1 permission missing" : `${missing} permissions missing`}
              </Badge>
            )}
          </span>
        )}
      </div>
    </div>
  );
}

function CallsCell({ agent: a }: { agent: AgentHealth }) {
  if (a.answered_calls === 0 && a.calls_after_hours_7d === 0) return <span className="text-muted">No calls</span>;
  const good = a.recording_badge === "good";
  return (
    <div className="min-w-0">
      <p className="whitespace-nowrap">
        <span className="font-bold text-ink">{formatCount(a.answered_calls)}</span>
        {a.calls_after_hours_7d > 0 && (
          <span className="text-small text-muted"> +{formatCount(a.calls_after_hours_7d)} after hours</span>
        )}
      </p>
      {a.answered_calls > 0 && (
        <div className="mt-[4px] flex items-center gap-[8px]">
          <span aria-hidden="true" className="h-[6px] w-full max-w-[90px] overflow-hidden rounded-full bg-line">
            <span
              className={`block h-full rounded-full ${good ? "bg-success" : "bg-warning"}`}
              style={{ width: pct(a.coverage) }}
            />
          </span>
          <span className={`whitespace-nowrap text-small ${good ? "text-success-ink" : "text-warning-ink"}`}>
            {pct(a.coverage)} recorded
          </span>
        </div>
      )}
    </div>
  );
}

function CheckCell({ agent: a }: { agent: AgentHealth }) {
  const top = topIssue(a.issues);
  if (!top) {
    return (
      <span className="flex items-center gap-[8px] text-success-ink">
        <Dot className="bg-success" />
        All good
      </span>
    );
  }
  const more = a.issues.length - 1;
  const strong = top.severity !== "low";
  return (
    <span className="flex min-w-0 items-center gap-[8px]">
      <Dot className={SEVERITY_DOT[top.severity]} />
      <span className={`truncate ${strong ? "font-bold text-ink" : "text-muted"}`} title={top.title}>
        {top.title}
      </span>
      {more > 0 && <span className="shrink-0 whitespace-nowrap text-small text-muted">+{more} more</span>}
    </span>
  );
}

export function AgentsList({
  agents,
  slotsFor,
  now,
  newestVersion,
  tabs,
  counts,
  tab,
  onTab,
  search,
  onSearch,
  selectedId,
  onOpen,
  loading,
  total,
}: {
  agents: AgentHealth[]; // filtered + sorted
  slotsFor: (a: AgentHealth) => Slot[];
  now: number;
  newestVersion: string | null; // newest app version any phone reports ("Update app" below it)
  tabs: Tab[];
  counts: Partial<Record<Tab, number>>;
  tab: Tab;
  onTab: (t: Tab) => void;
  search: string;
  onSearch: (s: string) => void;
  selectedId: string | null;
  onOpen: (id: string) => void;
  loading: boolean;
  total: number;
}) {
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-[12px] px-gutter pt-gutter">
        <h2 className="mr-[4px] text-h4 text-ink">All agents</h2>
        <Tabs tabs={tabs} counts={counts} tab={tab} onTab={onTab} />
        <label className="relative ml-auto w-full sm:w-[220px]">
          <span className="sr-only">Search agents by name</span>
          <Icon name="search" size="sm" className="pointer-events-none absolute left-[12px] top-1/2 -translate-y-1/2 text-muted" />
          <input
            type="search"
            value={search}
            onChange={(e) => onSearch(e.target.value)}
            placeholder="Search agents"
            className="h-[40px] w-full rounded-control border border-line bg-input pl-[36px] pr-[12px] text-body text-ink placeholder:text-muted focus-visible:outline-2 focus-visible:outline-primary"
          />
        </label>
      </div>

      <div id="agents-table" role="tabpanel" aria-label={`${TAB_LABELS[tab]} agents`} className="mt-[20px] overflow-x-auto">
        {!loading && agents.length === 0 ? (
          <StatePanel icon="health" title={search.trim() ? `No agents match “${search.trim()}”` : `No agents in “${TAB_LABELS[tab]}”`}>
            <p>
              {total > 0 && (
                <button
                  type="button"
                  onClick={() => {
                    onSearch("");
                    onTab("all");
                  }}
                  className="font-bold text-primary-ink underline"
                >
                  Show all agents
                </button>
              )}
            </p>
          </StatePanel>
        ) : (
          <div className="min-w-[960px] min-[900px]:min-w-0">
            <Table className="table-fixed">
              <colgroup>
                <col className="w-[22%]" />
                <col className="w-[15%]" />
                <col className="w-[21%]" />
                <col className="w-[16%]" />
                <col className="w-[26%]" />
              </colgroup>
              <THead>
                <Th>Agent</Th>
                <Th>Status</Th>
                <Th>
                  <HeaderTip
                    label="Today (every 30 min)"
                    tip="One block per office-hours status check. Online = the phone contacted the server (heartbeat, call sync or upload) in the 30 minutes before the check. Offline time counts office-hour minutes only."
                  />
                </Th>
                <Th>
                  <HeaderTip
                    label="Calls · 7 days"
                    tip="Answered phone calls in the last 7 days; “after hours” are outside office hours. The bar is the share with a recording (Good is 80% or more). Calls still uploading in the last hour aren't counted as missing."
                  />
                </Th>
                <Th>What to check</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={5} />
              ) : (
                <TBody>
                  {agents.map((a) => {
                    const selected = a.user_id === selectedId;
                    const d = statusDetail(a, now);
                    const off = offlineTodayText(a);
                    return (
                      <Tr key={a.user_id} className={`relative hover:bg-canvas! ${selected ? "bg-primary-tint/60" : ""}`}>
                        <Td>
                          <AgentCell agent={a} now={now} newestVersion={newestVersion} selected={selected} onOpen={() => onOpen(a.user_id)} />
                        </Td>
                        <Td>
                          <div className="flex min-w-0 flex-col items-start gap-[4px]">
                            <StatusPill status={a.status} />
                            <span className={`text-small ${a.status === "online" ? "text-muted" : STATUS_TEXT[a.status]}`} title={d.title}>
                              {d.text}
                            </span>
                          </div>
                        </Td>
                        <Td>
                          <TimelineStrip slots={slotsFor(a)} />
                          <p className={`mt-[4px] text-small ${off ? "text-danger-ink" : "text-muted"}`}>{off ?? "No offline time"}</p>
                        </Td>
                        <Td>
                          <CallsCell agent={a} />
                        </Td>
                        <Td>
                          <CheckCell agent={a} />
                        </Td>
                      </Tr>
                    );
                  })}
                </TBody>
              )}
            </Table>
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-[16px] gap-y-[6px] border-t border-line-soft px-gutter py-[14px] text-small text-muted">
        <span className="flex items-center gap-[6px]">
          <span aria-hidden="true" className="inline-block size-[10px] rounded-[2px] bg-success" />
          Online at check
        </span>
        <span className="flex items-center gap-[6px]">
          <span aria-hidden="true" className="inline-block size-[10px] rounded-[2px] bg-danger" />
          Offline at check
        </span>
        <span className="flex items-center gap-[6px]">
          <span aria-hidden="true" className="inline-block size-[10px] rounded-[2px] bg-line" />
          Later today
        </span>
        <span className="sm:ml-auto">Click any agent for details and how to fix.</span>
      </div>
    </Card>
  );
}
