import type { Channel } from "@/lib/api";
import Icon from "./Icon";

// Marks a WhatsApp call: green, with the icon *and* the word, so it doesn't rely
// on colour alone. Phone calls are the default and get no tag.
export default function ChannelBadge({ channel }: { channel?: Channel | null }) {
  if (channel !== "whatsapp") return null;
  return (
    <span className="inline-flex shrink-0 items-center gap-[4px] rounded-control bg-success-tint px-[6px] py-[1px] text-small font-bold text-success-ink">
      <Icon name="whatsapp" size="sm" />
      WhatsApp
    </span>
  );
}
