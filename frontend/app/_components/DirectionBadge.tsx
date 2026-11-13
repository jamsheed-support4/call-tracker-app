import type { Channel } from "@/lib/api";
import Badge, { type Tone } from "./Badge";

// Outgoing reads as the "good" default, missed as the thing to act on.
// WhatsApp calls use the same tones as phone calls.
const TONES: Record<string, Tone> = {
  incoming: "primary",
  outgoing: "success",
  missed: "danger",
  rejected: "warning",
};

export default function DirectionBadge({ direction, channel }: { direction: string; channel?: Channel | null }) {
  // A WhatsApp call found only through its Cube recording: we know it happened,
  // not which way it went.
  if (channel === "whatsapp" && direction.trim().toLowerCase() === "unknown") {
    return <Badge tone="muted" className="whitespace-nowrap normal-case!">WhatsApp call</Badge>;
  }
  return <Badge tone={TONES[direction] ?? "muted"}>{direction}</Badge>;
}
