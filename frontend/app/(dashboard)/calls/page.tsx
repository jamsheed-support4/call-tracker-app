"use client";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { Suspense, useEffect, useState } from "react";
import { getCalls, exportCalls, getAgents, ensureSession, isUnauthorized, type Call, type Agent, type Outcome } from "@/lib/api";
import CallContact from "@/app/_components/CallContact";
import RecordingCell from "@/app/_components/RecordingCell";
import Card from "@/app/_components/Card";
import DateFilter, { dateLabel, type Preset } from "@/app/_components/DateFilter";
import DirectionBadge from "@/app/_components/DirectionBadge";
import Field, { fieldControlClass } from "@/app/_components/Field";
import FilterMenu, { type SortBy, type SortDir } from "@/app/_components/FilterMenu";
import { channelFromParam, type ChannelFilter } from "@/app/_components/channels";
import Icon from "@/app/_components/Icon";
import Pagination from "@/app/_components/Pagination";
import SegmentedControl, { type Segment } from "@/app/_components/SegmentedControl";
import { TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { EmptyState, ErrorState, LoadingRows } from "@/app/_components/TableState";
import { formatCallDuration, formatCount, formatTime, isUnanswered } from "@/app/_components/format";
import { istMonthStart, istToday, istWeekStart } from "@/app/_components/dates";
// "unanswered" isn't a direction: it's the backend's derived outcome (outgoing
// with 0 s), so that tab filters by outcome instead (see tabFilter).
const DIRECTIONS = ["all", "incoming", "outgoing", "missed", "unanswered", "rejected"] as const;
const DIRECTION_OPTIONS: Segment<string>[] = DIRECTIONS.map((d) => ({
  value: d,
  label: d === "all" ? "All" : d[0].toUpperCase() + d.slice(1),
}));
const TABLE_COLUMNS = 6;

// The query params for the selected tab.
function tabFilter(tab: string): { direction?: string; outcome?: Outcome } {
  if (tab === "all") return {};
  if (tab === "unanswered") return { outcome: "unanswered" };
  return { direction: tab };
}
const PAGE_SIZE = 50;
type QuickRange = "today" | "week" | "month" | null;

const QUICK_RANGE_WORDS: Record<Exclude<QuickRange, null>, string> = {
  today: "today",
  week: "this week",
  month: "this month",
};

const CHANNEL_WORDS: Record<ChannelFilter, string> = { all: "", phone: "phone ", whatsapp: "WhatsApp " };


// The count beside the heading, e.g. "1,284 calls this week", "37 incoming calls today",
// "12 missed WhatsApp calls · 1 Nov – 5 Nov". With a search or agent filter it's just "8 calls".
function callCountLabel(f: {
  total: number;
  direction: string;
  channel: ChannelFilter;
  narrowed: boolean; // search or agent filter active
  quickRange: QuickRange;
  fromDate: string;
  toDate: string;
}): string {
  const noun = f.total === 1 ? "call" : "calls";
  const base = `${formatCount(f.total)} ${f.direction === "all" ? "" : `${f.direction} `}${CHANNEL_WORDS[f.channel]}${noun}`;
  if (f.narrowed || (!f.fromDate && !f.toDate)) return base;
  if (f.quickRange) return `${base} ${QUICK_RANGE_WORDS[f.quickRange]}`;
  return `${base} · ${dateLabel(null, f.fromDate, f.toDate)}`;
}

// useSearchParams needs a Suspense boundary for the static build.
export default function CallLogPage() {
  return (
    <Suspense fallback={null}>
      <CallLog />
    </Suspense>
  );
}

function CallLog() {
  const [calls, setCalls] = useState<Call[]>([]);
  const [total, setTotal] = useState(0);
  // Set only when a fetch succeeds, so while the next one loads the old label stays
  // (faded) instead of flickering to 0. Null before the first load and after an error.
  const [countLabel, setCountLabel] = useState<string | null>(null);
  const [direction, setDirection] = useState("all");
  const [agents, setAgents] = useState<Agent[]>([]);
  const [agentId, setAgentId] = useState("all");
  const [searchInput, setSearchInput] = useState(""); // what's typed
  const [search, setSearch] = useState(""); // debounced value actually queried
  const [fromDate, setFromDate] = useState(""); // YYYY-MM-DD, India time
  const [toDate, setToDate] = useState("");
  const [quickRange, setQuickRange] = useState<QuickRange>(null); // which quick button set the range
  const [page, setPage] = useState(1);
  const [sortBy, setSortBy] = useState<SortBy>("started_at"); // default: newest first
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportMsg, setExportMsg] = useState<string | null>(null);
  const [retry, setRetry] = useState(0); // bumped by "Try again" to re-run the fetch below

  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  // The channel lives in the URL (?channel=whatsapp), so a filtered view can be
  // bookmarked or shared and survives a reload.
  const channel = channelFromParam(searchParams.get("channel"));
  const setChannel = (next: ChannelFilter) => {
    const q = new URLSearchParams(searchParams.toString());
    if (next === "all") q.delete("channel");
    else q.set("channel", next);
    const qs = q.toString();
    router.replace(qs ? `${pathname}?${qs}` : pathname, { scroll: false });
  };

  // The same filter values the table query below sends, for the CSV export.
  const filterParams = {
    ...tabFilter(direction),
    user_id: agentId === "all" ? undefined : agentId,
    search: search || undefined,
    start_date: fromDate ? `${fromDate}T00:00:00+05:30` : undefined,
    end_date: toDate ? `${toDate}T23:59:59.999+05:30` : undefined,
    channel: channel === "all" ? undefined : channel,
  };

  // Fetch with the auth header (a plain link can't send it), then save the blob.
  const handleExport = async () => {
    setExporting(true);
    setExportMsg(null);
    try {
      const blob = await exportCalls(filterParams);
      if (!blob) {
        setExportMsg("No calls match the current filters — nothing to export.");
        return;
      }
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `calls_${istToday()}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      if (!isUnauthorized(e)) setExportMsg("Export failed. Please try again."); // 401 → already redirecting
    } finally {
      setExporting(false);
    }
  };

  // Every filter change goes back to page 1 (batched with the filter update → one fetch).
  const changeFilter = (apply: () => void) => {
    apply();
    setPage(1);
    setExportMsg(null);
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
    const from = which === "today" ? today : which === "week" ? istWeekStart(today) : istMonthStart(today);
    setRange(from, today, which);
  };

  // Sorting is picked explicitly in the Filters panel now, so each control sets
  // its own half. Page resets exactly as the old header toggle did; deliberately
  // not routed through changeFilter, which would also clear exportMsg.
  const changeSortField = (column: SortBy) => {
    setSortBy(column);
    setPage(1);
  };

  const changeSortDir = (dir: SortDir) => {
    setSortDir(dir);
    setPage(1);
  };

  // Load the agent list once for the filter dropdown.
  useEffect(() => {
    if (!ensureSession()) return;
    getAgents()
      .then(setAgents)
      .catch(() => {}); // the calls effect below already handles auth errors
  }, []);

  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    let cancelled = false; // ignore responses for filters the user has already moved past
    setLoading(true);
    setError(null);
    getCalls({
      ...tabFilter(direction),
      user_id: agentId === "all" ? undefined : agentId,
      search: search || undefined,
      start_date: fromDate ? `${fromDate}T00:00:00+05:30` : undefined,
      end_date: toDate ? `${toDate}T23:59:59.999+05:30` : undefined,
      channel: channel === "all" ? undefined : channel,
      limit: PAGE_SIZE,
      offset: (page - 1) * PAGE_SIZE,
      sort_by: sortBy,
      sort_dir: sortDir,
    })
      .then((c) => {
        if (cancelled) return;
        setCalls(c.items);
        setTotal(c.total);
        setCountLabel(
          callCountLabel({
            total: c.total,
            direction,
            channel,
            narrowed: !!search || agentId !== "all",
            quickRange,
            fromDate,
            toDate,
          }),
        );
      })
      .catch((e) => {
        if (cancelled) return;
        setCountLabel(null);
        if (!isUnauthorized(e)) setError(e.message); // 401 → already redirecting
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [direction, channel, agentId, search, fromDate, toDate, quickRange, page, sortBy, sortDir, retry, router]);
  // Back to an unfiltered view, from the empty state.
  const clearFilters = () =>
    changeFilter(() => {
      setDirection("all");
      setAgentId("all");
      setChannel("all");
      setSearchInput(""); // cleared together, so the debounce effect has nothing to re-query
      setSearch("");
      setFromDate("");
      setToDate("");
      setQuickRange(null);
    });

  const filtersActive =
    direction !== "all" || channel !== "all" || agentId !== "all" || !!search || !!fromDate || !!toDate;

  // Which preset tab reads as selected: the one that set the range, "all" when
  // there is no range at all, and nothing for a hand-picked range.
  const preset: Preset | null = quickRange ?? (!fromDate && !toDate ? "all" : null);

  // Secondary filters tucked behind the Filters button.
  const activeFilterCount = (agentId === "all" ? 0 : 1) + (channel === "all" ? 0 : 1);

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {/* Calls table */}
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
          <div className="flex flex-wrap items-baseline gap-x-[12px] gap-y-[4px]">
            <h2 className="text-h4 text-ink">Calls</h2>
            {countLabel && !error && (
              <span
                aria-live="polite"
                aria-busy={loading}
                className={`text-small text-muted transition-opacity ${loading ? "opacity-50" : ""}`}
              >
                {countLabel}
              </span>
            )}
          </div>
          <SegmentedControl
            options={DIRECTION_OPTIONS}
            value={direction}
            onChange={(d) => changeFilter(() => setDirection(d))}
            ariaLabel="Filter by direction"
          />
        </div>

        {/* Toolbar: search, date, filters, export */}
        <div className="flex flex-wrap items-center gap-[12px] px-gutter py-[20px]">
          <Field variant="boxed" icon="search" className="min-w-[180px] flex-1">
            <input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Name or number…"
              aria-label="Search calls"
              className={fieldControlClass}
            />
          </Field>

          <DateFilter
            preset={preset}
            fromDate={fromDate}
            toDate={toDate}
            onSelectPreset={(p) => {
              if (p === preset) return; // re-picking the active preset is a no-op, not a toggle-off
              if (p === "all") setRange("", "");
              else toggleQuickRange(p);
            }}
            onApplyCustom={(from, to) => setRange(from, to)}
          />

          <FilterMenu
            agents={agents}
            agentId={agentId}
            activeCount={activeFilterCount}
            onAgentChange={(v) => changeFilter(() => setAgentId(v))}
            channel={channel}
            onChannelChange={(v) => changeFilter(() => setChannel(v))}
            sortBy={sortBy}
            sortDir={sortDir}
            onSortFieldChange={changeSortField}
            onSortDirChange={changeSortDir}
            filtersActive={filtersActive}
            onClearFilters={clearFilters}
          />

          <button
            type="button"
            onClick={handleExport}
            disabled={exporting}
            title="Export CSV"
            aria-label="Export CSV"
            className="flex size-[40px] shrink-0 items-center justify-center rounded-control text-muted transition-colors hover:bg-canvas hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
          >
            {exporting ? (
              <span className="size-[14px] animate-spin rounded-full border-2 border-muted border-t-transparent" />
            ) : (
              <Icon name="download" size="md" />
            )}
          </button>

          {exportMsg && (
            <p role="status" className="w-full text-small text-muted sm:w-auto sm:max-w-[260px]">
              {exportMsg}
            </p>
          )}
        </div>


        {/* Table */}
        {error ? (
          <ErrorState message={error} onRetry={() => setRetry((n) => n + 1)} />
        ) : !loading && calls.length === 0 ? (
          <EmptyState filtered={filtersActive} onClear={filtersActive ? clearFilters : undefined} />
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <THead>
                <Th>Contact</Th>
                <Th>Agent</Th>
                <Th>Direction</Th>
                <Th>Time</Th>
                <Th>Duration</Th>
                <Th>Recording</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {calls.map((c) => (
                    <Tr key={c.id}>
                      <Td>
                        <CallContact call={c} />
                      </Td>
                      <Td className="text-muted">{c.agent_name || "—"}</Td>
                      <Td>
                        <DirectionBadge direction={c.direction} channel={c.channel} unanswered={isUnanswered(c)} />
                      </Td>
                      <Td className="whitespace-nowrap text-muted">{formatTime(c.started_at)}</Td>
                      <Td className="text-muted">{formatCallDuration(c)}</Td>
                      <Td>
                        <RecordingCell call={c} />
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              )}
            </Table>
          </div>
        )}

        {/* Footer: total + pagination */}
        {!error && total > 0 && (
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={total}
            busy={loading}
            onChange={setPage}
            noun={total === 1 ? "call" : "calls"}
          />
        )}
      </Card>
    </div>
  );
}
