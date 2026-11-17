"use client";

import type { AgentHealth, AgentStatus, Severity } from "@/lib/api";
import Badge, { type Tone } from "@/app/_components/Badge";
import { ago, istFull, istSince } from "@/app/_components/live";
import { avatarIndex, initials, slotsSummary, SLOT_LABELS, type Slot, type SlotState } from "./logic";

// Literal class names (Tailwind only generates what it can find in the source).
const AVATAR_CLASSES = [
  "bg-avatar-1 text-avatar-1-ink",
  "bg-avatar-2 text-avatar-2-ink",
  "bg-avatar-3 text-avatar-3-ink",
  "bg-avatar-4 text-avatar-4-ink",
  "bg-avatar-5 text-avatar-5-ink",
  "bg-avatar-6 text-avatar-6-ink",
];

export function Avatar({ agent, size = "md" }: { agent: Pick<AgentHealth, "user_id" | "name">; size?: "md" | "lg" }) {
  return (
    <span
      aria-hidden="true"
      className={`flex shrink-0 items-center justify-center rounded-full font-bold ${
        AVATAR_CLASSES[avatarIndex(agent.user_id)]
      } ${size === "lg" ? "size-[52px] text-h5" : "size-[36px] text-small"}`}
    >
      {initials(agent.name)}
    </span>
  );
}

export function Dot({ className }: { className: string }) {
  return <span aria-hidden="true" className={`inline-block size-[8px] shrink-0 rounded-full ${className}`} />;
}

export const SEVERITY_DOT: Record<Severity, string> = { high: "bg-danger", medium: "bg-warning", low: "bg-muted" };

export const SEVERITY_LABEL: Record<Severity, { label: string; tone: Tone }> = {
  high: { label: "Urgent", tone: "danger" },
  medium: { label: "Check", tone: "warning" },
  low: { label: "Info", tone: "muted" },
};

const STATUS_BADGES: Record<AgentStatus, { label: string; tone: Tone; className?: string }> = {
  online: { label: "Online", tone: "success" },
  offline: { label: "Offline", tone: "danger" },
  off_hours: { label: "Off hours", tone: "muted" },
  // Red outline: a setup problem, not a live outage.
  never_synced: { label: "Never synced", tone: "danger", className: "bg-transparent! ring-1 ring-danger" },
};

export function StatusPill({ status }: { status: AgentStatus }) {
  const b = STATUS_BADGES[status];
  return (
    <Badge tone={b.tone} className={`whitespace-nowrap normal-case! ${b.className ?? ""}`}>
      {b.label}
    </Badge>
  );
}

export const STATUS_TEXT: Record<AgentStatus, string> = {
  online: "text-success-ink",
  offline: "text-danger-ink",
  off_hours: "text-muted",
  never_synced: "text-danger-ink",
};

// The part after the status word: "since 11:05 AM", "seen 2m ago", "App active · seen 5m ago".
export function statusDetail(a: AgentHealth, now: number): { text: string; title?: string } {
  const seen = a.last_synced_at ? ago(now - Date.parse(a.last_synced_at)) : null;
  switch (a.status) {
    case "offline":
      return a.offline_since
        ? { text: `since ${istSince(a.offline_since, now)}`, title: istFull(a.offline_since) }
        : { text: "not seen yet today" };
    case "online":
      return { text: seen ? `seen ${seen}` : "seen just now" };
    case "off_hours":
      if (!seen) return { text: "not seen yet" };
      return { text: a.app_active ? `App active · seen ${seen}` : `Last seen ${seen}`, title: istFull(a.last_synced_at!) };
    case "never_synced":
      return { text: "phone hasn't synced yet" };
  }
}

// "Offline · since 11:05 AM" in the status colour.
export function StatusLine({ agent, now }: { agent: AgentHealth; now: number }) {
  const d = statusDetail(agent, now);
  const word = { online: "Online", offline: "Offline", off_hours: "Off hours", never_synced: "Never synced" }[agent.status];
  return (
    <span className={`block truncate text-small ${STATUS_TEXT[agent.status]}`} title={d.title}>
      {word} · {d.text}
    </span>
  );
}

export const SLOT_CLASSES: Record<SlotState, string> = {
  online: "bg-success",
  offline: "bg-danger",
  never_synced: "bg-danger",
  upcoming: "bg-line",
  none: "bg-line",
};

// Today's 30-minute checks as equal-width blocks.
export function TimelineStrip({ slots, size = "sm" }: { slots: Slot[]; size?: "sm" | "lg" }) {
  if (slots.length === 0) return <span className="text-small text-muted">No office hours today</span>;
  return (
    <div role="img" aria-label={slotsSummary(slots)} className="flex w-full gap-[2px]">
      {slots.map((s) => (
        <span
          key={s.at}
          title={`${new Date(s.at).toLocaleTimeString("en-US", {
            timeZone: "Asia/Kolkata",
            hour: "numeric",
            minute: "2-digit",
          })} · ${SLOT_LABELS[s.state]}`}
          className={`min-w-0 flex-1 rounded-[2px] ${SLOT_CLASSES[s.state]} ${size === "lg" ? "h-[24px]" : "h-[12px]"}`}
        />
      ))}
    </div>
  );
}

export function Skeleton({ className }: { className: string }) {
  return <div aria-hidden="true" className={`animate-pulse rounded-control bg-canvas ${className}`} />;
}
