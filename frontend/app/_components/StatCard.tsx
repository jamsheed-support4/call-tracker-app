import Card from "./Card";
import Sparkline from "./Sparkline";

// "Counters / Graph / Web": a 98px tile with the number on top, a muted label
// under it, and an optional trend line on the right.
export default function StatCard({
  label,
  value,
  sub,
  trend,
}: {
  label: string;
  value: string;
  sub?: string;
  trend?: number[];
}) {
  return (
    <Card variant="tile" className="flex min-h-[98px] items-center gap-[12px] px-gutter py-[20px]">
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-[8px]">
          <span className="truncate text-h3 text-ink" title={value}>
            {value}
          </span>
          {sub && <span className="shrink-0 truncate text-small text-muted">{sub}</span>}
        </div>
        <div className="truncate text-body text-muted">{label}</div>
      </div>
      {trend && trend.length > 1 && <Sparkline values={trend} />}
    </Card>
  );
}
