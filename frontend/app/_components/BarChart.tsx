"use client";

import Card from "./Card";
import { formatCount, shortDay } from "./format";

// The kit's "Conversion history" panel. Its bars come in primary/green pairs
// because it plots two measures per day; this chart has one count per day, so
// it draws the single primary series in the same bar shape.
export default function BarChart({
  title,
  subtitle,
  days,
}: {
  title: string;
  subtitle: string;
  days: { date: string; count: number }[];
}) {
  const max = Math.max(0, ...days.map((d) => d.count));
  const total = days.reduce((sum, d) => sum + d.count, 0);

  return (
    <Card className="flex flex-col p-gutter">
      <div className="flex items-start justify-between gap-[16px]">
        <div className="min-w-0">
          <h2 className="text-h5 text-ink">{title}</h2>
          <p className="text-body text-muted">{subtitle}</p>
        </div>
        <span className="shrink-0 text-body text-muted">{formatCount(total)} total</span>
      </div>

      {days.length === 0 ? (
        <p className="flex flex-1 items-center justify-center py-[56px] text-body text-muted">
          No data yet.
        </p>
      ) : (
        <>
          <div
            className="mt-[22px] flex h-[160px] items-end gap-[6px]"
            role="img"
            aria-label={`${title}: ${days.map((d) => `${shortDay(d.date)} ${d.count}`).join(", ")}`}
          >
            {days.map((d) => (
              // Full-height column = a generous hover target; the bar inside is the mark.
              <div key={d.date} className="group relative flex h-full flex-1 items-end">
                <div
                  className="w-full rounded-[6.5px] bg-primary transition-colors group-hover:bg-primary-ink"
                  style={{
                    height: max > 0 ? `${(d.count / max) * 100}%` : "0%",
                    minHeight: d.count > 0 ? 4 : 0,
                  }}
                />
                <div className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-[6px] -translate-x-1/2 whitespace-nowrap rounded-chip bg-inverse px-[8px] py-[4px] text-small font-bold text-on-inverse opacity-0 transition-opacity group-hover:opacity-100">
                  {shortDay(d.date)} · {d.count} {d.count === 1 ? "call" : "calls"}
                </div>
              </div>
            ))}
          </div>
          <div className="mt-[10px] flex justify-between text-small text-muted">
            <span>{shortDay(days[0].date)}</span>
            <span>{max > 0 ? `peak ${max}/day` : "no calls in this period"}</span>
            <span>{shortDay(days[days.length - 1].date)}</span>
          </div>
        </>
      )}
    </Card>
  );
}
