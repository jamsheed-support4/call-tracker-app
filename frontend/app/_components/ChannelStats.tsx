import type { ByChannel, Channel } from "@/lib/api";
import Card from "./Card";
import Icon from "./Icon";
import { formatCount } from "./format";

const CHANNELS: { channel: Channel; label: string; icon: "calls" | "whatsapp"; tint: string }[] = [
  { channel: "phone", label: "Phone", icon: "calls", tint: "bg-primary-tint text-primary-ink" },
  { channel: "whatsapp", label: "WhatsApp", icon: "whatsapp", tint: "bg-success-tint text-success-ink" },
];

// Calls, talk time, missed and unanswered (outgoing, 0 s) calls for phone and
// WhatsApp side by side.
// Renders nothing for a backend that doesn't split by channel yet.
export default function ChannelStats({ byChannel }: { byChannel?: ByChannel }) {
  if (!byChannel) return null;
  return (
    <Card className="flex flex-col gap-[16px] p-gutter">
      <h2 className="text-h5 text-ink">By channel</h2>
      <div className="grid grid-cols-1 gap-gutter sm:grid-cols-2">
        {CHANNELS.map(({ channel, label, icon, tint }) => {
          const t = byChannel[channel];
          return (
            <section key={channel} aria-label={`${label} calls`} className="flex flex-col gap-[12px]">
              <div className="flex items-center gap-[8px]">
                <span className={`flex size-[32px] items-center justify-center rounded-control ${tint}`}>
                  <Icon name={icon} size="md" />
                </span>
                <span className="text-body font-bold text-ink">{label}</span>
              </div>
              <dl className="grid grid-cols-2 gap-[12px] lg:grid-cols-4">
                <Figure label="Calls" value={formatCount(t.total_calls)} />
                <Figure label="Talk time" value={`${formatCount(Math.round(t.total_minutes))} min`} />
                <Figure label="Missed" value={formatCount(t.missed_calls)} />
                {/* Absent from an older backend: a dash, not a misleading 0. */}
                <Figure
                  label="Unanswered"
                  value={t.unanswered_calls === undefined ? "—" : formatCount(t.unanswered_calls)}
                />
              </dl>
            </section>
          );
        })}
      </div>
    </Card>
  );
}

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="truncate text-small text-muted">{label}</dt>
      <dd className="truncate text-h5 text-ink" title={value}>
        {value}
      </dd>
    </div>
  );
}
