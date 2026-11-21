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

// A WhatsApp group call says "Group call" under the contact name. Only a
// reported true counts: null/absent (older apps and backends) and phone calls don't.
export function isGroupCall(call: { channel?: Channel | null; is_group?: boolean | null }): boolean {
  return call.channel === "whatsapp" && call.is_group === true;
}

// What the line under a call's contact name shows: its number if it has one
// (even a group call), else "Group call" for a group call, else "No number"
// for WhatsApp (often private or unsaved numbers), else a dash.
export type ContactSubline = "number" | "group" | "no_number" | "dash";

export function contactSubline(call: {
  channel?: Channel | null;
  is_group?: boolean | null;
  phone_number?: string | null;
}): ContactSubline {
  if (call.phone_number) return "number";
  if (isGroupCall(call)) return "group";
  return call.channel === "whatsapp" ? "no_number" : "dash";
}

// ?channel=phone|whatsapp; anything else (or none) is all channels.
export function channelFromParam(v: string | null): ChannelFilter {
  return v === "phone" || v === "whatsapp" ? v : "all";
}
