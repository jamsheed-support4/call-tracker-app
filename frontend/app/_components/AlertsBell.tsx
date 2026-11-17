"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  getAlerts,
  getUnreadAlertCount,
  isUnauthorized,
  markAlertRead,
  markAllAlertsRead,
  type Alert,
} from "@/lib/api";
import Icon from "./Icon";
import Popover, { usePopoverClose } from "./Popover";
import { ago, useLiveRefresh, useNow } from "./live";

// Fired after alerts are marked read anywhere, so the bell's count follows.
export const ALERTS_CHANGED = "dialync:alerts-changed";

export function alertsChanged() {
  window.dispatchEvent(new Event(ALERTS_CHANGED));
}

const PANEL_LIMIT = 20;

// The top-bar bell: unread open alerts as a count, polled every 60 s (and on
// focus), opening a panel of the newest open alerts.
export default function AlertsBell() {
  const [unread, setUnread] = useState(0);

  const refresh = () => {
    getUnreadAlertCount()
      .then(setUnread)
      .catch(() => {}); // a failed poll keeps the last count; a 401 is already redirecting
  };
  useEffect(refresh, []);
  useLiveRefresh(refresh);
  useEffect(() => {
    window.addEventListener(ALERTS_CHANGED, refresh);
    return () => window.removeEventListener(ALERTS_CHANGED, refresh);
  }, []);

  const label = unread ? `Alerts, ${unread} unread` : "Alerts";
  return (
    <Popover
      ariaLabel="Open alerts"
      align="end"
      width="w-[360px]"
      trigger={(props, open) => (
        <button
          {...props}
          type="button"
          title={label}
          aria-label={label}
          className={`relative flex size-[36px] items-center justify-center rounded-chip bg-subtle transition-colors hover:text-ink ${
            open ? "text-ink" : "text-muted"
          }`}
        >
          <Icon name="bell" size="sm" />
          {unread > 0 && (
            <span className="absolute -right-[6px] -top-[6px] flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-danger-solid px-[4px] text-[11px] font-bold leading-none text-white">
              {unread > 99 ? "99+" : unread}
            </span>
          )}
        </button>
      )}
    >
      <AlertsPanel onUnread={setUnread} />
    </Popover>
  );
}

// Mounted fresh on each open, so it always shows the current open alerts.
function AlertsPanel({ onUnread }: { onUnread: (n: number) => void }) {
  const close = usePopoverClose();
  const now = useNow();
  const [alerts, setAlerts] = useState<Alert[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    getAlerts({ status: "open", limit: PANEL_LIMIT })
      .then((page) => {
        setAlerts(page.items);
        onUnread(page.unread);
      })
      .catch((e) => !isUnauthorized(e) && setError(true));
  }, [onUnread]);

  const readAll = () => {
    markAllAlertsRead()
      .then((n) => {
        onUnread(n);
        setAlerts((list) => list?.map((a) => ({ ...a, read_at: a.read_at ?? new Date().toISOString() })) ?? null);
        alertsChanged();
      })
      .catch(() => {});
  };

  const open = (a: Alert) => {
    if (!a.read_at) markAlertRead(a.id).then(onUnread).catch(() => {});
    close();
  };

  return (
    <div className="flex flex-col gap-[8px]">
      <div className="flex items-center justify-between">
        <h2 className="text-h5 text-ink">Open alerts</h2>
        <button
          type="button"
          onClick={readAll}
          disabled={!alerts?.some((a) => !a.read_at)}
          className="text-small font-bold text-primary-ink hover:underline disabled:cursor-default disabled:text-muted disabled:no-underline"
        >
          Mark all read
        </button>
      </div>

      {error ? (
        <p className="py-[12px] text-body text-muted">Couldn&apos;t load alerts.</p>
      ) : alerts === null ? (
        <p className="py-[12px] text-body text-muted">Loading…</p>
      ) : alerts.length === 0 ? (
        <p className="py-[12px] text-body text-muted">No open alerts. Everyone is online or it&apos;s off hours.</p>
      ) : (
        <ul className="-mx-[4px] max-h-[360px] overflow-y-auto">
          {alerts.map((a) => (
            <li key={a.id}>
              <Link
                href={`/health#agent-${a.agent_id}`}
                onClick={() => open(a)}
                className="flex gap-[10px] rounded-control px-[4px] py-[8px] hover:bg-canvas"
              >
                <span
                  aria-hidden="true"
                  className={`mt-[7px] size-[8px] shrink-0 rounded-full ${
                    a.severity === "high" ? "bg-danger" : a.severity === "medium" ? "bg-warning" : "bg-muted"
                  }`}
                />
                <span className="min-w-0 flex-1">
                  <span className="flex items-baseline justify-between gap-[8px]">
                    <span className={`truncate text-body ${a.read_at ? "text-ink" : "font-bold text-ink"}`}>
                      {a.agent_name}
                    </span>
                    <span className="shrink-0 text-small text-muted">{ago(now - Date.parse(a.created_at))}</span>
                  </span>
                  <span className="block truncate text-small text-muted">{a.title}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}

      <Link
        href="/alerts"
        onClick={close}
        className="border-t border-line-soft pt-[8px] text-center text-small font-bold text-primary-ink hover:underline"
      >
        View all alerts
      </Link>
    </div>
  );
}
