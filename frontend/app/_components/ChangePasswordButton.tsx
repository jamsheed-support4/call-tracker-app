"use client";

import { useEffect, useState } from "react";
import { changePassword, isUnauthorized } from "@/lib/api";
import Button from "./Button";
import Field, { fieldControlClass } from "./Field";
import Icon from "./Icon";

const MIN_LENGTH = 8;

// Header button that opens a modal for the logged-in admin to change their own password.
export default function ChangePasswordButton() {
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  function reset() {
    setCurrent("");
    setNext("");
    setConfirm("");
    setError(null);
  }

  function close() {
    if (saving) return;
    reset();
    setSuccess(null);
    setOpen(false);
  }

  // Esc closes the modal.
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  // Inline checks, shown once the user has typed into the relevant field.
  const tooShort = next.length > 0 && next.length < MIN_LENGTH;
  const mismatch = confirm.length > 0 && next !== confirm;
  const canSubmit = current.length > 0 && next.length >= MIN_LENGTH && next === confirm && !saving;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!canSubmit) return;
    setSaving(true);
    setError(null);
    setSuccess(null);
    try {
      await changePassword(current, next);
      reset();
      setSuccess("Password changed. Use the new password next time you sign in.");
    } catch (err) {
      if (isUnauthorized(err)) return; // already redirecting to /login
      setError(err instanceof Error ? err.message : "Failed to change password");
    } finally {
      setSaving(false);
    }
  }

  return (
    <>
      <button
        onClick={() => setOpen(true)}
        title="Change password"
        aria-label="Change password"
        className="flex size-[36px] items-center justify-center rounded-chip bg-subtle text-muted transition-colors hover:text-ink"
      >
        <Icon name="key" size="sm" />
      </button>

      {open && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-inverse/40 px-4"
          onClick={close}
        >
          <form
            onSubmit={handleSubmit}
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-labelledby="change-password-title"
            className="w-full max-w-[400px] rounded-card border border-line bg-elevated p-gutter"
          >
            <h2 id="change-password-title" className="text-h5 text-ink">
              Change password
            </h2>
            <div className="mt-[20px] flex flex-col gap-[16px]">
              <Field label="Current password">
                <input
                  type="password"
                  autoComplete="current-password"
                  value={current}
                  onChange={(e) => setCurrent(e.target.value)}
                  autoFocus
                  className={fieldControlClass}
                />
              </Field>
              <div>
                <Field label={`New password (min ${MIN_LENGTH} characters)`}>
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={next}
                    onChange={(e) => setNext(e.target.value)}
                    className={fieldControlClass}
                  />
                </Field>
                {tooShort && (
                  <p className="mt-[6px] text-small text-danger-ink">
                    Must be at least {MIN_LENGTH} characters.
                  </p>
                )}
              </div>
              <div>
                <Field label="Confirm new password">
                  <input
                    type="password"
                    autoComplete="new-password"
                    value={confirm}
                    onChange={(e) => setConfirm(e.target.value)}
                    className={fieldControlClass}
                  />
                </Field>
                {mismatch && (
                  <p className="mt-[6px] text-small text-danger-ink">Passwords don&apos;t match.</p>
                )}
              </div>
            </div>

            {error && (
              <p className="mt-[16px] rounded-control bg-danger-tint px-[16px] py-[10px] text-body text-danger-ink">
                {error}
              </p>
            )}
            {success && (
              <p
                role="status"
                className="mt-[16px] rounded-control bg-success-tint px-[16px] py-[10px] text-body text-success-ink"
              >
                {success}
              </p>
            )}

            <div className="mt-[20px] flex flex-wrap justify-end gap-[12px]">
              <Button type="button" variant="outline" size="sm" onClick={close} disabled={saving}>
                {success ? "Close" : "Cancel"}
              </Button>
              <Button type="submit" size="sm" disabled={!canSubmit}>
                {saving ? "Saving…" : "Change password"}
              </Button>
            </div>
          </form>
        </div>
      )}
    </>
  );
}
