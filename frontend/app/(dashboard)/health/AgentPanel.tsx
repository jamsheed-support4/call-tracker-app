"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { getAlerts, isUnauthorized, type Alert, type AgentHealth, type HealthReport } from "@/lib/api";
import Badge from "@/app/_components/Badge";
import Button from "@/app/_components/Button";
import Icon from "@/app/_components/Icon";
import { useToast } from "@/app/_components/ToastProvider";
import { formatCount } from "@/app/_components/format";
import { ago, istFull } from "@/app/_components/live";
import {
  deviceLine,
  fixMessage,
  needsAppUpdate,
  offlineTodayText,
  pct,
  permissionItems,
  setupChecklist,
  timelineLabels,
  type CheckState,
  type PermissionState,
  type Slot,
} from "./logic";
import { Avatar, SEVERITY_LABEL, StatusPill, statusDetail, TimelineStrip } from "./parts";

const RECENT_ALERTS = 5;

const CHECK_STYLES: Record<CheckState, { mark: string; label: string; className: string }> = {
  ok: { mark: "✓", label: "OK", className: "bg-success-tint text-success-ink" },
  fix: { mark: "!", label: "Fix", className: "bg-danger-tint text-danger-ink" },
  unknown: { mark: "?", label: "Unknown", className: "bg-muted-tint text-muted-ink" },
};

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-line-soft px-[24px] py-[20px]">
      <h3 className="mb-[12px] text-h5 text-ink">{title}</h3>
      {children}
    </section>
  );
}

function StatTile({ value, label, detail }: { value: string; label: string; detail?: string }) {
  return (
    <div className="rounded-tile bg-canvas px-[14px] py-[12px]">
      <p className="text-h4 text-ink">{value}</p>
      <p className="text-small text-muted">{label}</p>
      {detail && <p className="text-small text-muted">{detail}</p>}
    </div>
  );
}

const PERMISSION_STYLES: Record<PermissionState, { row: string; label: string; mark: string; text: string }> = {
  granted: { row: "bg-canvas", label: "text-ink", mark: "text-success-ink", text: "✓ Granted" },
  missing: { row: "bg-danger-tint", label: "font-bold text-danger-ink", mark: "text-danger-ink", text: "! Missing" },
  // Not granted, but not needed now (e.g. Notification access with WhatsApp tracking off).
  off: { row: "bg-canvas", label: "text-muted", mark: "text-muted", text: "Off · not needed" },
};

function PhoneSection({ agent: a, newestVersion, now }: { agent: AgentHealth; newestVersion: string | null; now: number }) {
  const device = deviceLine(a);
  const items = permissionItems(a);
  const update = needsAppUpdate(a, newestVersion);
  return (
    <>
      <p className="text-body text-ink">{device ?? "Not reported"}</p>
      {a.device_status_at && (
        <p className="text-small text-muted" title={istFull(a.device_status_at)}>
          Reported {ago(now - Date.parse(a.device_status_at))}
          {a.app_build != null && ` · build ${a.app_build}`}
          {a.sdk_int != null && ` · SDK ${a.sdk_int}`}
        </p>
      )}
      {update && (
        <p className="mt-[8px] rounded-control bg-warning-tint px-[12px] py-[8px] text-small text-warning-ink">
          <span className="font-bold">Update app: </span>
          another phone already runs Dialync {newestVersion}. Install the latest APK, then open it once.
        </p>
      )}
      <h4 className="mb-[8px] mt-[14px] text-small font-bold text-muted">Permissions</h4>
      {items === null ? (
        <p className="flex items-center gap-[10px]">
          <span className={`inline-flex shrink-0 rounded-control px-[8px] py-[2px] text-small font-bold ${CHECK_STYLES.unknown.className}`}>
            Unknown (old app)
          </span>
          <span className="text-small text-muted">
            {a.status === "never_synced" ? "The phone hasn't synced yet." : "Dialync 1.3.3 and later report them."}
          </span>
        </p>
      ) : items.length === 0 ? (
        <p className="text-small text-muted">None reported.</p>
      ) : (
        <ul className="grid grid-cols-1 gap-[6px] sm:grid-cols-2">
          {items.map((p) => {
            const s = PERMISSION_STYLES[p.state];
            return (
              <li key={p.key} className={`flex items-center justify-between gap-[8px] rounded-control px-[10px] py-[6px] ${s.row}`}>
                <span className={`min-w-0 truncate text-small ${s.label}`} title={p.key}>
                  {p.label}
                </span>
                <span className={`shrink-0 text-small font-bold ${s.mark}`}>{s.text}</span>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}

function RecentAlerts({ agentId, now }: { agentId: string; now: number }) {
  const [alerts, setAlerts] = useState<Alert[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let live = true;
    getAlerts({ status: "all", agent_id: agentId, limit: RECENT_ALERTS })
      .then((p) => live && setAlerts(p.items))
      .catch((e) => live && !isUnauthorized(e) && setError(true));
    return () => {
      live = false;
    };
  }, [agentId]);

  return (
    <>
      {error ? (
        <p className="text-body text-muted">Couldn&apos;t load alerts.</p>
      ) : alerts === null ? (
        <p className="text-body text-muted">Loading…</p>
      ) : alerts.length === 0 ? (
        <p className="text-body text-muted">No alerts for this agent.</p>
      ) : (
        <ul className="flex flex-col divide-y divide-line-soft">
          {alerts.map((a) => (
            <li key={a.id} className="flex items-start justify-between gap-[12px] py-[8px] first:pt-0">
              <div className="min-w-0">
                <p className="text-body text-ink">{a.title}</p>
                <p className="text-small text-muted" title={istFull(a.created_at)}>
                  {ago(now - Date.parse(a.created_at))}
                </p>
              </div>
              <Badge tone={a.resolved_at ? "muted" : "danger"} className="shrink-0 normal-case!">
                {a.resolved_at ? "Resolved" : "Open"}
              </Badge>
            </li>
          ))}
        </ul>
      )}
      <Link href={`/alerts?agent=${encodeURIComponent(agentId)}`} className="mt-[10px] inline-block text-small font-bold text-primary-ink hover:underline">
        View all alerts
      </Link>
    </>
  );
}

export default function AgentPanel({
  agent: a,
  report,
  slots,
  now,
  newestVersion,
  onClose,
}: {
  agent: AgentHealth;
  report: HealthReport;
  slots: Slot[];
  now: number;
  newestVersion: string | null; // newest app version any phone reports

  onClose: () => void;
}) {
  const toast = useToast();
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const d = statusDetail(a, now);
  const off = offlineTodayText(a);
  const labels = timelineLabels(report.office_hours_today, report.today_slots);
  const message = fixMessage(a);
  const seen = a.last_synced_at ? `last seen ${ago(now - Date.parse(a.last_synced_at))}` : "never seen";

  // Focus into the panel on open (and when switching agents); Esc closes; Tab stays inside.
  useEffect(() => {
    closeRef.current?.focus();
  }, [a.user_id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key !== "Tab" || !panelRef.current) return;
      const focusable = panelRef.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input, [tabindex]:not([tabindex="-1"])'
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
    };
  }, [onClose]);

  const copy = async () => {
    if (!message) return;
    try {
      await navigator.clipboard.writeText(message);
      toast.success(`Copied — paste it into WhatsApp for ${a.name}.`);
    } catch {
      toast.error("Couldn't copy to the clipboard. Select the steps and copy them by hand.");
    }
  };

  const titleId = `panel-title-${a.user_id}`;
  return (
    <div className="fixed inset-0 z-40">
      <div aria-hidden="true" onClick={onClose} className="absolute inset-0 bg-black/40 motion-safe:animate-fade-in" />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="absolute inset-y-0 right-0 flex w-full flex-col overflow-y-auto bg-elevated shadow-popover motion-safe:animate-slide-in-right min-[900px]:w-[460px]"
      >
        <header className="flex items-start gap-[14px] px-[24px] py-[20px]">
          <Avatar agent={a} size="lg" />
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="truncate text-h4 text-ink" title={a.name}>
              {a.name}
            </h2>
            <div className="mt-[4px] flex flex-wrap items-center gap-x-[8px] gap-y-[4px]">
              <StatusPill status={a.status} />
              <span className="text-small text-muted" title={d.title}>
                {a.status === "online" ? seen : `${d.text} · ${seen}`}
              </span>
            </div>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label="Close agent details"
            className="flex size-[36px] shrink-0 items-center justify-center rounded-chip bg-subtle text-muted transition-colors hover:text-ink focus-visible:outline-2 focus-visible:outline-primary"
          >
            <Icon name="close" size="sm" />
          </button>
        </header>

        <Section title="What to fix">
          {a.issues.length === 0 ? (
            <p className="flex items-center gap-[10px] rounded-card bg-success-tint px-[14px] py-[12px] text-body text-success-ink">
              <Icon name="check" />
              Everything looks good
            </p>
          ) : (
            <ul className="flex flex-col gap-[10px]">
              {a.issues.map((i) => (
                <li key={i.code} className="rounded-card border border-line p-[14px]">
                  <p className="flex flex-wrap items-center gap-[8px]">
                    <Badge tone={SEVERITY_LABEL[i.severity].tone} className="normal-case!">
                      {SEVERITY_LABEL[i.severity].label}
                    </Badge>
                    <span className="text-body font-bold text-ink">{i.title}</span>
                  </p>
                  <p className="mt-[6px] text-small text-muted">{i.detail}</p>
                  <p className="mt-[8px] rounded-control bg-canvas px-[12px] py-[8px] text-small text-ink">
                    <span className="font-bold">How to fix: </span>
                    {i.fix}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </Section>

        <Section title="Today">
          <TimelineStrip slots={slots} size="lg" />
          {labels && (
            <div className="mt-[4px] flex justify-between text-small text-muted">
              {labels.map((l, n) => (
                <span key={n}>{l}</span>
              ))}
            </div>
          )}
          {slots.length > 0 && (
            <p className={`mt-[8px] text-small ${off ? "text-danger-ink" : "text-muted"}`}>{off ?? "No offline time today"}</p>
          )}
        </Section>

        <Section title="Phone">
          <PhoneSection agent={a} newestVersion={newestVersion} now={now} />
        </Section>

        <Section title="Phone setup">
          <ul className="flex flex-col gap-[10px]">
            {setupChecklist(a).map((c) => {
              const s = CHECK_STYLES[c.state];
              return (
                <li key={c.label} className="flex items-start gap-[10px]">
                  <span
                    className={`inline-flex shrink-0 items-center gap-[4px] rounded-control px-[8px] py-[2px] text-small font-bold ${s.className}`}
                  >
                    <span aria-hidden="true">{s.mark}</span>
                    {s.label}
                  </span>
                  <div className="min-w-0">
                    <p className="text-body text-ink">{c.label}</p>
                    <p className="text-small text-muted">{c.note}</p>
                  </div>
                </li>
              );
            })}
          </ul>
        </Section>

        <Section title={`Last ${report.days} days`}>
          <div className="grid grid-cols-2 gap-[10px]">
            <StatTile
              value={formatCount(a.answered_calls)}
              label="Phone calls"
              detail={a.calls_after_hours_7d > 0 ? `+${formatCount(a.calls_after_hours_7d)} after hours` : undefined}
            />
            <StatTile value={a.answered_calls ? pct(a.coverage) : "—"} label="Calls with recording" detail={a.answered_calls ? undefined : "No calls"} />
            <StatTile
              value={a.online_rate_7d === null ? "—" : pct(a.online_rate_7d)}
              label="Online during office hours"
              detail={a.online_rate_7d === null ? "No checks yet" : undefined}
            />
            <StatTile value={formatCount(a.offline_count_7d)} label={a.offline_count_7d === 1 ? "Time went offline" : "Times went offline"} />
          </div>
        </Section>

        <Section title="Recent alerts">
          <RecentAlerts agentId={a.user_id} now={now} />
        </Section>

        {message && (
          <div className="sticky bottom-0 mt-auto border-t border-line-soft bg-elevated px-[24px] py-[16px]">
            <Button className="w-full" onClick={copy}>
              <Icon name="whatsapp" />
              Copy fix steps to send on WhatsApp
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
