import type { Call } from "@/lib/api";
import ChannelBadge from "./ChannelBadge";
import Icon from "./Icon";
import { contactSubline } from "./channels";

// The Contact cell of a calls table: name (with a WhatsApp tag for WhatsApp
// calls) over the number. A WhatsApp group call without a number says
// "Group call"; other WhatsApp calls often have a name but no number (private
// or unsaved numbers), so they say so instead of a bare dash.
export default function CallContact({ call }: { call: Call }) {
  const subline = contactSubline(call);
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-center gap-[8px]">
        <span className="truncate font-bold text-ink">{call.contact_name || "Unknown"}</span>
        <ChannelBadge channel={call.channel} />
      </div>
      <div className="truncate text-small text-muted">
        {subline === "number" && call.phone_number}
        {subline === "group" && (
          <span className="inline-flex items-center gap-[4px]">
            <Icon name="group" size="xs" className="shrink-0" />
            Group call
          </span>
        )}
        {subline === "no_number" && <span className="italic">No number</span>}
        {subline === "dash" && "—"}
      </div>
    </div>
  );
}
