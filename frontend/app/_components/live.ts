"use client";

import { useEffect, useRef, useState } from "react";

// How often live dashboard data (health, the alerts bell) is refetched.
export const REFRESH_MS = 60_000;

// Calls `refresh` every `intervalMs` and whenever the window regains focus or
// the tab becomes visible again. The latest `refresh` is always used, so the
// caller doesn't need to memoise it.
export function useLiveRefresh(refresh: () => void, intervalMs = REFRESH_MS, enabled = true) {
  const latest = useRef(refresh);
  useEffect(() => {
    latest.current = refresh;
  });

  useEffect(() => {
    if (!enabled) return;
    const run = () => latest.current();
    const timer = window.setInterval(run, intervalMs);
    const onVisible = () => document.visibilityState === "visible" && run();
    window.addEventListener("focus", run);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", run);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [intervalMs, enabled]);
}

// The current time, re-rendering every `tickMs`, for "Updated 20s ago" and
// "seen 5m ago" labels that keep counting between refetches.
// 0 until mounted: the clock is never read during render (Next.js prerenders
// this page, and a render-time Date.now() would be frozen into it).
export function useNow(tickMs = 10_000): number {
  const [now, setNow] = useState(0);
  useEffect(() => {
    const tick = () => setNow(Date.now());
    const first = window.setTimeout(tick, 0);
    const timer = window.setInterval(tick, tickMs);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, [tickMs]);
  return now;
}

// "just now", "20s ago", "5m ago", "2h ago", "3d ago".
export function ago(ms: number, withSeconds = false): string {
  const secs = Math.max(0, Math.floor(ms / 1000));
  if (secs < (withSeconds ? 5 : 60)) return "just now";
  if (secs < 60) return `${secs}s ago`;
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

const IST = "Asia/Kolkata";

function istDay(iso: string | number): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: IST }).format(new Date(iso));
}

// "11:20 AM"
export function istClock(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-US", { timeZone: IST, hour: "numeric", minute: "2-digit" });
}

// "11:20 AM" when `iso` is today (India time), else "Thu 13 Nov".
export function istSince(iso: string, nowMs: number): string {
  if (istDay(iso) === istDay(nowMs)) return istClock(iso);
  const d = new Date(iso);
  const weekday = d.toLocaleDateString("en-US", { timeZone: IST, weekday: "short" });
  const dayMonth = d.toLocaleDateString("en-GB", { timeZone: IST, day: "numeric", month: "short" });
  return `${weekday} ${dayMonth}`;
}

// "13 Nov, 02:10 pm IST" — full timestamp for title attributes.
export function istFull(iso: string): string {
  return (
    new Date(iso).toLocaleString("en-IN", {
      timeZone: IST,
      day: "numeric",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    }) + " IST"
  );
}
