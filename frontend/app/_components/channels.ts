import type { Channel } from "@/lib/api";

// The Channel filter shared by the Calls and Missed calls pages. Kept out of
// FilterMenu ("use client"), whose non-component exports can't be called while
// a page renders on the server.
export type ChannelFilter = "all" | Channel;

export const CHANNEL_OPTIONS: { value: ChannelFilter; label: string }[] = [
  { value: "all", label: "All channels" },
  { value: "phone", label: "Phone" },
  { value: "whatsapp", label: "WhatsApp" },
];

// A WhatsApp group call gets a "Group" tag. Only a reported true counts:
// null/absent (older apps and backends) and phone calls get none.
export function isGroupCall(call: { channel?: Channel | null; is_group?: boolean | null }): boolean {
  return call.channel === "whatsapp" && call.is_group === true;
}

// ?channel=phone|whatsapp; anything else (or none) is all channels.
export function channelFromParam(v: string | null): ChannelFilter {
  return v === "phone" || v === "whatsapp" ? v : "all";
}
