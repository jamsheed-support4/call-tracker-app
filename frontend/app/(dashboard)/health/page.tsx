"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { ensureSession, getHealth, isUnauthorized, type AgentHealth, type HealthReport } from "@/lib/api";
import Card from "@/app/_components/Card";
import { usePageHeading } from "@/app/_components/PageHeading";
import { StatePanel } from "@/app/_components/TableState";
import { ago, istFull, useLiveRefresh, useNow } from "@/app/_components/live";
import AgentPanel from "./AgentPanel";
import { AgentsList, rowButtonId } from "./AgentsList";
import {
  defaultTab,
  inTab,
  istDayLabel,
  matchesSearch,
  newestAppVersion,
  officeHoursLabel,
  parseTab,
  serverNow as toServerNow,
  sortAgents,
  tabCounts,
  tabsFor,
  todaySlots,
  type Tab,
} from "./logic";
import { AttentionSection, AttentionSkeleton, RightNowBar, RightNowSkeleton } from "./Overview";

// useSearchParams needs a Suspense boundary for the static build.
export default function HealthPage() {
  return (
    <Suspense fallback={null}>
      <Health />
    </Suspense>
  );
}

function LiveIndicator({ fetchedAt, now, failing }: { fetchedAt: number; now: number; failing: boolean }) {
  if (!fetchedAt || !now) return null;
  const updated = `updated ${ago(now - fetchedAt, true)}`;
  const text = failing ? `Not updating · ${updated}` : `Live · ${updated}`;
  return (
    <span className="mr-[8px] flex items-center gap-[8px] whitespace-nowrap text-small text-muted" title={text}>
      <span aria-hidden="true" className={`inline-block size-[8px] rounded-full ${failing ? "bg-warning" : "bg-success"}`} />
      <span className="sr-only sm:not-sr-only">{text}</span>
    </span>
  );
}

function Health() {
  const [report, setReport] = useState<HealthReport | null>(null);
  const [fetchedAt, setFetchedAt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const now = useNow();

  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // Status is computed by the server on every request; refetch every 60 s and on focus.
  // The tab and open agent live in the URL, so a refetch never resets them.
  const load = useCallback(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    getHealth()
      .then((r) => {
        setReport(r);
        setFetchedAt(Date.now());
        setError(null);
      })
      .catch((e) => {
        if (!isUnauthorized(e)) setError(e.message); // 401 → already redirecting
      })
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);
  useLiveRefresh(load);

  const setParams = useCallback(
    (changes: Record<string, string | null>) => {
      const q = new URLSearchParams(window.location.search);
      for (const [k, v] of Object.entries(changes)) {
        if (v === null) q.delete(k);
        else q.set(k, v);
      }
      const qs = q.toString();
      router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [router, pathname]
  );

  // Old links (the alerts bell and the alerts page) use /health#agent-<id>.
  useEffect(() => {
    const m = window.location.hash.match(/^#agent-(.+)$/);
    if (m) {
      const q = new URLSearchParams(window.location.search);
      q.set("agent", decodeURIComponent(m[1]));
      router.replace(`${pathname}?${q.toString()}`, { scroll: false });
    }
    const onHash = () => {
      const h = window.location.hash.match(/^#agent-(.+)$/);
      if (h) setParams({ agent: decodeURIComponent(h[1]) });
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [router, pathname, setParams]);

  const sNow = toServerNow(report, now, fetchedAt);
  const officeNow = report?.office_hours_now ?? true;
  const sorted = report ? sortAgents(report.agents) : [];
  const newestVersion = newestAppVersion(sorted);
  const tab: Tab = parseTab(searchParams.get("tab"), officeNow) ?? defaultTab(sorted);
  const counts = tabCounts(sorted, officeNow);
  const visible = sorted.filter((a) => inTab(a, tab) && matchesSearch(a, search));
  const openId = searchParams.get("agent");
  const openAgent = openId ? sorted.find((a) => a.user_id === openId) ?? null : null;
  const slotsFor = (a: AgentHealth) => (report ? todaySlots(report.today_slots, a.checks_today, sNow) : []);

  const onTab = (t: Tab) => setParams({ tab: t });
  const onOpen = (id: string) => setParams({ agent: id });
  const onClose = useCallback(() => {
    const id = new URLSearchParams(window.location.search).get("agent");
    setParams({ agent: null });
    // Focus back on the row that opened the panel.
    if (id) requestAnimationFrame(() => document.getElementById(rowButtonId(id))?.focus());
  }, [setParams]);

  usePageHeading({
    title: "Agent health",
    subtitle: report ? (
      <span title={istFull(report.generated_at)}>
        {istDayLabel(report.generated_at)} · {officeHoursLabel(report.office_hours_today, report.today_slots)}
      </span>
    ) : (
      "Who needs attention right now, and how to fix it"
    ),
    actions: <LiveIndicator fetchedAt={fetchedAt} now={now} failing={!!error} />,
  });

  if (error && !report) {
    return (
      <div className="mx-auto max-w-[1153px]">
        <p role="alert" className="flex flex-wrap items-center gap-[12px] rounded-card bg-danger-tint px-[16px] py-[12px] text-body text-danger-ink">
          Couldn&apos;t load agent health ({error}).
          <button type="button" onClick={load} className="font-bold underline">
            Retry
          </button>
        </p>
      </div>
    );
  }

  if (report && sorted.length === 0) {
    return (
      <Card className="mx-auto max-w-[1153px]">
        <StatePanel icon="health" title="No active agents">
          <p>
            <Link href="/agents" className="font-bold text-primary-ink underline">
              Add or enable one
            </Link>{" "}
            to start monitoring phone status and recording coverage.
          </p>
        </StatePanel>
      </Card>
    );
  }

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {error && report && (
        <p role="status" className="flex flex-wrap items-center gap-[8px] text-small text-danger-ink">
          Couldn&apos;t refresh ({error}); showing data from {ago(now - fetchedAt)}.
          <button type="button" onClick={load} className="font-bold underline">
            Retry
          </button>
        </p>
      )}

      {report ? <RightNowBar agents={sorted} officeNow={officeNow} tab={tab} onTab={onTab} /> : <RightNowSkeleton />}

      {report ? <AttentionSection agents={sorted} now={sNow} onOpen={onOpen} /> : <AttentionSkeleton />}

      <AgentsList
        agents={visible}
        slotsFor={slotsFor}
        now={sNow}
        tabs={tabsFor(officeNow)}
        counts={counts}
        tab={tab}
        onTab={onTab}
        search={search}
        onSearch={setSearch}
        selectedId={openAgent?.user_id ?? null}
        onOpen={onOpen}
        loading={loading && !report}
        total={sorted.length}
        newestVersion={newestVersion}
      />

      {report && openAgent && (
        <AgentPanel agent={openAgent} report={report} slots={slotsFor(openAgent)} now={sNow} newestVersion={newestVersion} onClose={onClose} />
      )}
    </div>
  );
}
