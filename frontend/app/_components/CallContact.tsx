import type { Call } from "@/lib/api";
import ChannelBadge from "./ChannelBadge";
import { isGroupCall } from "./channels";

// The Contact cell of a calls table: name (with a WhatsApp tag for WhatsApp
// calls, plus a Group tag for group calls) over the number. WhatsApp often has a contact name but no number
// (private or unsaved numbers), so that case says so instead of a bare dash.
export default function CallContact({ call }: { call: Call }) {
  const whatsapp = call.channel === "whatsapp";
  return (
    <div className="min-w-0">
      <div className="flex min-w-0 items-center gap-[8px]">
        <span className="truncate font-bold text-ink">{call.contact_name || "Unknown"}</span>
        <ChannelBadge channel={call.channel} />
        {isGroupCall(call) && (
          <span className="inline-flex shrink-0 items-center rounded-control bg-muted-tint px-[6px] py-[1px] text-small font-bold text-muted">
            Group
          </span>
        )}
      </div>
      <div className="truncate text-small text-muted">
        {call.phone_number || (whatsapp ? <span className="italic">No number</span> : "—")}
      </div>
    </div>
  );
}
