import Badge, { type Tone } from "./Badge";

// Outgoing reads as the "good" default, missed as the thing to act on.
const TONES: Record<string, Tone> = {
  incoming: "primary",
  outgoing: "success",
  missed: "danger",
  rejected: "warning",
};

export default function DirectionBadge({ direction }: { direction: string }) {
  return <Badge tone={TONES[direction] ?? "muted"}>{direction}</Badge>;
}
