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

export default function DirectionBadge({
  direction,
  channel,
  unanswered = false,
}: {
  direction: string;
  channel?: Channel | null;
  unanswered?: boolean; // isUnanswered(call): shown instead of "Outgoing"
}) {
  // An outgoing call with 0 s: nobody picked up. Grey, not the green of a
  // connected outgoing call, and spelled out so it never relies on colour alone.
  if (unanswered) {
    return <Badge tone="muted">Unanswered</Badge>;
  }
  // A WhatsApp call found only through its Cube recording: we know it happened,
  // not which way it went.
  if (channel === "whatsapp" && direction.trim().toLowerCase() === "unknown") {
    return <Badge tone="muted" className="whitespace-nowrap normal-case!">WhatsApp call</Badge>;
  }
  return <Badge tone={TONES[direction] ?? "muted"}>{direction}</Badge>;
}
