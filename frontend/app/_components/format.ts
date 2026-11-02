// Display formatters shared by the call tables. Pure presentation — the
// filter/query date helpers stay with the pages that build query params.

export function formatTime(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

// Missed/rejected/blocked calls never connect, so they have no talk time and no
// recording — whatever duration the phone reported (some log ring time).
const NO_RECORDING_DIRECTIONS = ["missed", "rejected", "blocked"];

export function isNoRecordingCall(call: { direction: string }): boolean {
  return NO_RECORDING_DIRECTIONS.includes((call.direction || "").trim().toLowerCase());
}

// Duration cell for a call: "—" for unanswered calls and 0-second calls.
export function formatCallDuration(call: { direction: string; duration_sec: number }): string {
  return isNoRecordingCall(call) ? "—" : formatDuration(call.duration_sec);
}

export function formatDuration(sec: number): string {
  if (sec <= 0) return "—";
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${s.toString().padStart(2, "0")}`;
}

// "2026-10-22" -> "22 Oct" (a plain calendar date, so format it in UTC to
// avoid shifting across the browser's timezone).
export function shortDay(day: string): string {
  return new Date(`${day}T00:00:00Z`).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
}

// 2480 -> "2,480"
export function formatCount(n: number): string {
  return n.toLocaleString("en-IN");
}
