// Date helpers for the date-range filters. Days are YYYY-MM-DD in India time.

// Today's date (YYYY-MM-DD) in India time, regardless of the browser's timezone.
export function istToday(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
}

// Monday of the week containing `day` (YYYY-MM-DD).
export function istWeekStart(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  const sinceMonday = (d.getUTCDay() + 6) % 7;
  d.setUTCDate(d.getUTCDate() - sinceMonday);
  return d.toISOString().slice(0, 10);
}

// 1st of the month containing `day` (YYYY-MM-DD).
export function istMonthStart(day: string): string {
  return `${day.slice(0, 8)}01`;
}
