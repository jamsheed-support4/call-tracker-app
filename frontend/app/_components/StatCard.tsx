import Card from "./Card";
import Sparkline from "./Sparkline";

// "Counters / Graph / Web": a 98px tile with the number on top, a muted label
// under it, and an optional trend line on the right.
export default function StatCard({
  label,
  value,
  sub,
  trend,
  alert = false,
  detail,
}: {
  label: string;
  value: string;
  sub?: string;
  trend?: number[];
  alert?: boolean; // tints the tile red, for a number that needs action now
  detail?: string; // optional small line under the label
}) {
  return (
    <Card
      variant="tile"
      className={`flex min-h-[98px] items-center gap-[12px] px-gutter py-[20px] ${
        alert ? "bg-danger-tint! ring-1 ring-danger" : ""
      }`}
    >
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-[8px]">
          <span className={`truncate text-h3 ${alert ? "text-danger-ink" : "text-ink"}`} title={value}>
            {value}
          </span>
          {sub && <span className="shrink-0 truncate text-small text-muted">{sub}</span>}
        </div>
        <div className={`truncate text-body ${alert ? "text-danger-ink" : "text-muted"}`}>{label}</div>
        {detail && <div className="truncate text-small text-muted">{detail}</div>}
      </div>
      {trend && trend.length > 1 && <Sparkline values={trend} />}
    </Card>
  );
}
