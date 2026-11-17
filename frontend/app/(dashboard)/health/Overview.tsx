"use client";

import type { AgentHealth } from "@/lib/api";
import Card from "@/app/_components/Card";
import Icon from "@/app/_components/Icon";
import { formatCount } from "@/app/_components/format";
import { actionableIssues, rightNow, topIssue, type Tab } from "./logic";
import { Avatar, Dot, SEVERITY_DOT, Skeleton, StatusLine } from "./parts";

// ---------- "Right now" ----------

function CountButton({
  n,
  label,
  marker,
  onClick,
  active,
}: {
  n: number;
  label: string;
  marker: string; // classes for the dot/square
  onClick: () => void;
  active: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`inline-flex items-center gap-[6px] whitespace-nowrap rounded-control px-[8px] py-[4px] text-body text-ink transition-colors hover:bg-canvas focus-visible:outline-2 focus-visible:outline-primary ${
        active ? "bg-canvas" : ""
      }`}
    >
      <span aria-hidden="true" className={`inline-block size-[8px] shrink-0 ${marker}`} />
      <span className="font-bold">{formatCount(n)}</span> {label}
    </button>
  );
}

function Segment({ n, total, className, label }: { n: number; total: number; className: string; label: string }) {
  if (n === 0) return null;
  return <span title={`${n} ${label}`} className={className} style={{ width: `${(n / total) * 100}%` }} />;
}

export function RightNowBar({
  agents,
  officeNow,
  tab,
  onTab,
}: {
  agents: AgentHealth[];
  officeNow: boolean;
  tab: Tab;
  onTab: (t: Tab) => void;
}) {
  const c = rightNow(agents);
  const total = Math.max(1, c.total);
  const never = (
    <CountButton
      n={c.never}
      label="never synced"
      marker="rounded-full bg-muted"
      onClick={() => onTab("attention")}
      active={false}
    />
  );
  const attention = (
    <CountButton
      n={c.attention}
      label={c.attention === 1 ? "needs attention" : "need attention"}
      marker="rounded-[2px] bg-warning"
      onClick={() => onTab("attention")}
      active={tab === "attention"}
    />
  );

  return (
    <Card padded className="py-[20px]!">
      <h2 className="sr-only">Right now</h2>
      <div className="flex flex-wrap items-center gap-x-[4px] gap-y-[6px]">
        {officeNow ? (
          <>
            <button
              type="button"
              onClick={() => onTab("all")}
              aria-pressed={tab === "all"}
              className={`mr-[8px] rounded-control px-[8px] py-[4px] text-h5 text-ink hover:bg-canvas focus-visible:outline-2 focus-visible:outline-primary ${
                tab === "all" ? "bg-canvas" : ""
              }`}
            >
              {formatCount(c.total)} agent{c.total === 1 ? "" : "s"}
            </button>
            <CountButton n={c.online} label="online" marker="rounded-full bg-success" onClick={() => onTab("online")} active={tab === "online"} />
            <CountButton n={c.offline} label="offline" marker="rounded-full bg-danger" onClick={() => onTab("offline")} active={tab === "offline"} />
            {never}
            {attention}
          </>
        ) : (
          <>
            <button
              type="button"
              onClick={() => onTab("off_hours")}
              aria-pressed={tab === "off_hours"}
              className={`mr-[8px] rounded-control px-[8px] py-[4px] text-h5 text-ink hover:bg-canvas focus-visible:outline-2 focus-visible:outline-primary ${
                tab === "off_hours" ? "bg-canvas" : ""
              }`}
            >
              Off hours · {formatCount(c.appsActive)} app{c.appsActive === 1 ? "" : "s"} active
            </button>
            {never}
            {attention}
          </>
        )}
      </div>
      <div aria-hidden="true" className="mt-[14px] flex h-[8px] gap-[2px] overflow-hidden rounded-full bg-line-soft">
        {officeNow ? (
          <>
            <Segment n={c.online} total={total} label="online" className="bg-success" />
            <Segment n={c.offline} total={total} label="offline" className="bg-danger" />
            <Segment n={c.never} total={total} label="never synced" className="bg-muted" />
          </>
        ) : (
          <>
            <Segment n={c.appsActive} total={total} label="apps active" className="bg-success" />
            <Segment n={c.total - c.appsActive} total={total} label="apps not active" className="bg-line" />
          </>
        )}
      </div>
    </Card>
  );
}

export function RightNowSkeleton() {
  return (
    <Card padded className="py-[20px]!">
      <div className="flex h-[32px] items-center gap-[16px]">
        <Skeleton className="h-[14px] w-[90px]" />
        <Skeleton className="h-[12px] w-[70px]" />
        <Skeleton className="h-[12px] w-[70px]" />
        <Skeleton className="h-[12px] w-[100px]" />
      </div>
      <Skeleton className="mt-[14px] h-[8px] w-full rounded-full!" />
    </Card>
  );
}

// ---------- "Needs attention" ----------

// minmax(0, …) and min-w-0 so a long name truncates instead of widening its column.
const GRID = "grid grid-cols-[minmax(0,1fr)] gap-[16px] min-[900px]:grid-cols-[repeat(auto-fill,minmax(250px,1fr))]";

function SectionTitle() {
  return (
    <div className="flex flex-wrap items-baseline gap-x-[12px] gap-y-[2px]">
      <h2 id="attention-title" className="text-h4 text-ink">
        Needs attention
      </h2>
      <p className="text-small text-muted">Fix these first · most urgent on the left</p>
    </div>
  );
}

function AttentionCard({ agent: a, now, onOpen }: { agent: AgentHealth; now: number; onOpen: () => void }) {
  const top = topIssue(a.issues)!;
  const more = a.issues.length - 1;
  return (
    <Card variant="tile" className="flex min-w-0 flex-col gap-[12px] p-[16px]">
      <div className="flex min-w-0 items-center gap-[10px]">
        <Avatar agent={a} />
        <div className="min-w-0">
          <p className="truncate text-body font-bold text-ink" title={a.name}>
            {a.name}
          </p>
          <StatusLine agent={a} now={now} />
        </div>
      </div>
      <div className="min-w-0 flex-1">
        <p className="flex items-start gap-[8px] text-body font-bold text-ink">
          <Dot className={`mt-[7px] ${SEVERITY_DOT[top.severity]}`} />
          <span className="min-w-0">{top.title}</span>
        </p>
        <p className="mt-[2px] pl-[16px] text-small text-muted">
          {more > 0 ? `+${more} more issue${more === 1 ? "" : "s"}` : top.detail}
        </p>
      </div>
      <button
        type="button"
        onClick={onOpen}
        aria-label={`How to fix ${a.name}'s issues`}
        className="inline-flex h-[36px] items-center justify-center gap-[6px] rounded-control border border-line bg-surface text-body font-bold text-primary-ink transition-colors hover:bg-primary-tint focus-visible:outline-2 focus-visible:outline-primary"
      >
        How to fix <span aria-hidden="true">→</span>
      </button>
    </Card>
  );
}

export function AttentionSection({
  agents,
  now,
  onOpen,
}: {
  agents: AgentHealth[]; // already sorted
  now: number;
  onOpen: (id: string) => void;
}) {
  const list = agents.filter((a) => actionableIssues(a.issues).length > 0);
  return (
    <section aria-labelledby="attention-title" className="flex flex-col gap-[12px]">
      <SectionTitle />
      {list.length === 0 ? (
        <p className="flex items-center gap-[10px] rounded-card bg-success-tint px-[16px] py-[14px] text-body text-success-ink">
          <Icon name="check" />
          All agents are healthy. Nothing needs your attention.
        </p>
      ) : (
        <ul className={GRID}>
          {list.map((a) => (
            <li key={a.user_id} className="grid min-w-0">
              <AttentionCard agent={a} now={now} onOpen={() => onOpen(a.user_id)} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function AttentionSkeleton() {
  return (
    <section className="flex flex-col gap-[12px]" aria-busy="true">
      <SectionTitle />
      <div className={GRID}>
        {[0, 1, 2].map((i) => (
          <Card key={i} variant="tile" className="flex h-[170px] flex-col gap-[12px] p-[16px]">
            <div className="flex items-center gap-[10px]">
              <Skeleton className="size-[36px] rounded-full!" />
              <div className="flex flex-col gap-[6px]">
                <Skeleton className="h-[12px] w-[110px]" />
                <Skeleton className="h-[10px] w-[80px]" />
              </div>
            </div>
            <Skeleton className="h-[12px] w-[80%]" />
            <Skeleton className="mt-auto h-[36px] w-full" />
          </Card>
        ))}
      </div>
    </section>
  );
}
