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

// A span of time in plain words: 45 -> "under 1 min", 125 -> "2 min",
// 4500 -> "1 h 15 min", 7200 -> "2 h", 97200 -> "1 d 3 h".
export function formatSpan(sec: number | null): string {
  if (sec === null) return "—";
  const mins = Math.floor(sec / 60);
  if (mins < 1) return "under 1 min";
  if (mins < 60) return `${mins} min`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return mins % 60 ? `${hours} h ${mins % 60} min` : `${hours} h`;
  const days = Math.floor(hours / 24);
  return hours % 24 ? `${days} d ${hours % 24} h` : `${days} d`;
}

// Talk time with seconds: 45 -> "45 s", 130 -> "2 min 10 s", 120 -> "2 min".
export function formatTalk(sec: number): string {
  if (sec < 60) return `${sec} s`;
  const m = Math.floor(sec / 60);
  return sec % 60 ? `${m} min ${sec % 60} s` : `${m} min`;
}
