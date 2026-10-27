"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  getAgents,
  createAgent,
  updateAgent,
  deleteAgent,
  regenerateConnectCode,
  ensureSession,
  isUnauthorized,
  type Agent,
} from "@/lib/api";
import Badge from "@/app/_components/Badge";
import Button from "@/app/_components/Button";
import Card from "@/app/_components/Card";
import { useConfirm } from "@/app/_components/ConfirmProvider";
import Field, { fieldControlClass } from "@/app/_components/Field";
import Icon, { type IconName } from "@/app/_components/Icon";
import { Stacked, TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { LoadingRows, StatePanel } from "@/app/_components/TableState";
import { useToast } from "@/app/_components/ToastProvider";
import { formatCount } from "@/app/_components/format";

const TABLE_COLUMNS = 5;

// Mirrors the backend's minimum; a password is optional, but a short one is rejected.
const MIN_PASSWORD_LENGTH = 8;

// How long a freshly created agent's row stays outlined.
const HIGHLIGHT_MS = 10000;

export default function AgentsPage() {
  const toast = useToast();
  const confirm = useConfirm();
  const [agents, setAgents] = useState<Agent[]>([]);
  const [loading, setLoading] = useState(true);

  // form state
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // edit form state
  const [editing, setEditing] = useState<Agent | null>(null);
  const [editName, setEditName] = useState("");
  const [editEmail, setEditEmail] = useState("");
  const [editPassword, setEditPassword] = useState("");
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  // row actions (enable/disable/delete/regenerate)
  const [busyId, setBusyId] = useState<string | null>(null);

  // the just-created agent, outlined so the admin can find its code at a glance
  const [highlightId, setHighlightId] = useState<string | null>(null);

  useEffect(() => {
    if (!highlightId) return;
    const timer = setTimeout(() => setHighlightId(null), HIGHLIGHT_MS);
    return () => clearTimeout(timer);
  }, [highlightId]);

  function load() {
    getAgents()
      .then(setAgents)
      .catch(() => {}) // a 401 is handled (redirect to login) inside the API layer
      .finally(() => setLoading(false));
  }

  useEffect(() => {
    if (!ensureSession()) return; // no token / already expired → redirected to login
    load();
  }, []);

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    if (password && password.length < MIN_PASSWORD_LENGTH) {
      setError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters`);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const created = await createAgent(name, email, password || undefined);
      toast.success(
        created.connect_code
          ? `Agent "${name}" created — code ${created.connect_code}`
          : `Agent "${name}" created`
      );
      setHighlightId(created.id);
      setName("");
      setEmail("");
      setPassword("");
      load();
    } catch (err) {
      if (!isUnauthorized(err)) setError(err instanceof Error ? err.message : "Failed");
    } finally {
      setSaving(false);
    }
  }

  function startEdit(a: Agent) {
    setEditing(a);
    setEditName(a.name);
    setEditEmail(a.email);
    setEditPassword("");
    setEditError(null);
  }

  async function handleEdit(e: React.FormEvent) {
    e.preventDefault();
    if (!editing) return;
    setEditSaving(true);
    setEditError(null);
    try {
      await updateAgent(editing.id, {
        name: editName,
        email: editEmail,
        password: editPassword || undefined, // blank = keep current password
      });
      toast.success(`Agent "${editName}" updated`);
      setEditing(null);
      load();
    } catch (err) {
      if (!isUnauthorized(err)) setEditError(err instanceof Error ? err.message : "Failed");
    } finally {
      setEditSaving(false);
    }
  }

  async function handleToggle(a: Agent) {
    setBusyId(a.id);
    try {
      await updateAgent(a.id, { name: a.name, email: a.email, is_active: !a.is_active });
      toast.success(`Agent "${a.name}" ${a.is_active ? "disabled" : "enabled"}`);
      load();
    } catch (err) {
      if (!isUnauthorized(err)) toast.error(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusyId(null);
    }
  }

  async function handleRegenerate(a: Agent) {
    const ok = await confirm({
      title: "Regenerate connect code?",
      message:
        `"${a.name}" will get a new code. The old one stops working for new phone ` +
        "connections — a phone that is already connected keeps working.",
      confirmLabel: "Regenerate code",
      danger: true,
    });
    if (!ok) return;
    setBusyId(a.id);
    try {
      const updated = await regenerateConnectCode(a.id);
      // Patch just this row: a full reload would lose nothing but costs a request.
      setAgents((list) => list.map((x) => (x.id === updated.id ? updated : x)));
      toast.success("New code generated");
    } catch (err) {
      if (!isUnauthorized(err)) toast.error(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(a: Agent) {
    const ok = await confirm({
      title: "Delete agent?",
      message: `This will permanently delete "${a.name}".`,
      confirmLabel: "Delete agent",
      danger: true,
    });
    if (!ok) return;
    setBusyId(a.id);
    try {
      await deleteAgent(a.id);
      toast.success(`Agent "${a.name}" deleted`);
      if (editing?.id === a.id) setEditing(null);
      load();
    } catch (err) {
      // e.g. "Cannot delete: this agent has N calls. Disable them instead."
      if (!isUnauthorized(err)) toast.error(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="mx-auto flex max-w-[1153px] flex-col gap-gutter">
      {/* Add agent */}
      <Card className="p-gutter">
        <h2 className="text-h5 text-ink">Add new agent</h2>
        <form onSubmit={handleAdd}>
          <div className="mt-[16px] grid grid-cols-1 gap-x-[20px] gap-y-[16px] sm:grid-cols-3">
            <Field label="Name">
              <input
                placeholder="Full name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                required
                className={fieldControlClass}
              />
            </Field>
            <Field label="Email">
              <input
                type="email"
                placeholder="name@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                className={fieldControlClass}
              />
            </Field>
            <Field label="Password (optional — agents connect with a code)">
              <input
                placeholder="Leave blank to use a connect code"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className={fieldControlClass}
              />
            </Field>
          </div>
          {error && <Notice tone="danger">{error}</Notice>}
          <Button type="submit" disabled={saving} className="mt-[20px]">
            <Icon name="agents" size="sm" />
            {saving ? "Creating…" : "Add agent"}
          </Button>
        </form>
      </Card>

      {/* Edit agent */}
      {editing && (
        <Card className="p-gutter">
          <h2 className="text-h5 text-ink">Edit agent</h2>
          <form onSubmit={handleEdit}>
            <div className="mt-[16px] grid grid-cols-1 gap-x-[20px] gap-y-[16px] sm:grid-cols-3">
              <Field label="Name">
                <input
                  placeholder="Full name"
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  required
                  className={fieldControlClass}
                />
              </Field>
              <Field label="Email">
                <input
                  type="email"
                  placeholder="name@company.com"
                  value={editEmail}
                  onChange={(e) => setEditEmail(e.target.value)}
                  required
                  className={fieldControlClass}
                />
              </Field>
              <Field label="New password (optional — blank = unchanged)">
                <input
                  placeholder="Blank = keep current"
                  value={editPassword}
                  onChange={(e) => setEditPassword(e.target.value)}
                  className={fieldControlClass}
                />
              </Field>
            </div>
            {editError && <Notice tone="danger">{editError}</Notice>}
            <div className="mt-[20px] flex flex-wrap gap-[12px]">
              <Button type="submit" disabled={editSaving}>
                {editSaving ? "Saving…" : "Save changes"}
              </Button>
              <Button type="button" variant="outline" onClick={() => setEditing(null)}>
                Cancel
              </Button>
            </div>
          </form>
        </Card>
      )}

      {/* Agents */}
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-[12px] px-gutter pt-gutter">
          <h2 className="text-h4 text-ink">Agents</h2>
          {!loading && agents.length > 0 && (
            <span className="text-body text-muted">
              {formatCount(agents.length)} {agents.length === 1 ? "agent" : "agents"}
            </span>
          )}
        </div>

        <div className="mt-[20px] overflow-x-auto">
          {!loading && agents.length === 0 ? (
            <StatePanel icon="agents" title="No agents yet">
              <p>Add one with the form above to start collecting calls from their phone.</p>
            </StatePanel>
          ) : (
            <Table>
              <THead>
                <Th>Agent</Th>
                <Th>Connect code</Th>
                <Th>Status</Th>
                <Th>Call count</Th>
                <Th className="text-right">Actions</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {agents.map((a) => (
                    <Tr
                      key={a.id}
                      className={
                        highlightId === a.id ? "outline outline-2 -outline-offset-2 outline-primary" : ""
                      }
                    >
                      <Td>
                        <Stacked primary={a.name} secondary={a.email} />
                      </Td>
                      <Td>
                        <ConnectCode code={a.connect_code} onCopied={() => toast.success("Code copied")} />
                      </Td>
                      <Td>
                        <Badge tone={a.is_active ? "success" : "muted"}>
                          {a.is_active ? "Active" : "Disabled"}
                        </Badge>
                      </Td>
                      <Td className="text-muted">{formatCount(a.call_count)}</Td>
                      <Td>
                        <div className="flex justify-end gap-[6px]">
                          <IconLink href={`/agents/${a.id}`} icon="view" label={`View ${a.name}`} />
                          <IconAction
                            icon="edit"
                            label={`Edit ${a.name}`}
                            disabled={busyId === a.id}
                            onClick={() => startEdit(a)}
                          />
                          <IconAction
                            icon="regenerate"
                            label={`Regenerate connect code for ${a.name}`}
                            disabled={busyId === a.id}
                            onClick={() => handleRegenerate(a)}
                          />
                          <IconAction
                            icon={a.is_active ? "toggleOn" : "toggleOff"}
                            label={`${a.is_active ? "Disable" : "Enable"} ${a.name}`}
                            disabled={busyId === a.id}
                            onClick={() => handleToggle(a)}
                          />
                          {a.call_count === 0 ? (
                            <IconAction
                              icon="trash"
                              label={`Delete ${a.name}`}
                              tone="danger"
                              disabled={busyId === a.id}
                              onClick={() => handleDelete(a)}
                            />
                          ) : (
                            <span
                              title="Disable instead — this agent has calls"
                              className="flex h-[36px] items-center px-[8px] text-small text-muted"
                            >
                              Has calls
                            </span>
                          )}
                        </div>
                      </Td>
                    </Tr>
                  ))}
                </TBody>
              )}
            </Table>
          )}
        </div>
      </Card>
    </div>
  );
}

// The agent's pairing code, in monospace with a copy button beside it. The code
// never wraps mid-group, so it stays readable when the table scrolls sideways.
function ConnectCode({ code, onCopied }: { code: string | null; onCopied: () => void }) {
  if (!code) return <span className="text-small text-muted">—</span>;
  return (
    <div className="flex items-center gap-[6px]">
      <code className="whitespace-nowrap font-mono text-small font-bold tracking-[0.04em] text-ink">
        {code}
      </code>
      <CopyButton code={code} onCopied={onCopied} />
    </div>
  );
}

function CopyButton({ code, onCopied }: { code: string; onCopied: () => void }) {
  const toast = useToast();
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      onCopied();
    } catch {
      // No clipboard permission (or an insecure origin) — the code is on screen.
      toast.error("Couldn't copy — select the code and copy it manually");
    }
  }
  return (
    <button
      type="button"
      onClick={copy}
      title={`Copy ${code}`}
      aria-label={`Copy connect code ${code}`}
      className="flex size-[28px] shrink-0 items-center justify-center rounded-control text-muted transition-colors hover:bg-muted-tint hover:text-ink"
    >
      <Icon name="copy" size="sm" />
    </button>
  );
}

// Inline form/row feedback, in the kit's tinted-strip style.
function Notice({ tone, children }: { tone: "danger" | "success"; children: React.ReactNode }) {
  return (
    <p
      role="status"
      className={`mt-[16px] rounded-control px-[16px] py-[10px] text-body ${
        tone === "danger" ? "bg-danger-tint text-danger-ink" : "bg-success-tint text-success-ink"
      }`}
    >
      {children}
    </p>
  );
}

const ICON_BUTTON =
  "flex size-[36px] shrink-0 items-center justify-center rounded-control transition-colors disabled:cursor-not-allowed disabled:opacity-40";

// Row actions lose their text labels, so each carries a title and aria-label.
function IconAction({
  icon,
  label,
  onClick,
  disabled,
  tone = "muted",
}: {
  icon: IconName;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  tone?: "muted" | "danger";
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      title={label}
      aria-label={label}
      className={`${ICON_BUTTON} ${
        tone === "danger"
          ? "text-danger-ink hover:bg-danger-tint"
          : "text-muted hover:bg-muted-tint hover:text-ink"
      }`}
    >
      <Icon name={icon} size="md" />
    </button>
  );
}

function IconLink({ href, icon, label }: { href: string; icon: IconName; label: string }) {
  return (
    <Link
      href={href}
      title={label}
      aria-label={label}
      className={`${ICON_BUTTON} text-muted hover:bg-muted-tint hover:text-ink`}
    >
      <Icon name={icon} size="md" />
    </Link>
  );
}
