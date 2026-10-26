"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { getAgents, createAgent, updateAgent, deleteAgent, ensureSession, isUnauthorized, type Agent } from "@/lib/api";
import Badge from "@/app/_components/Badge";
import Button from "@/app/_components/Button";
import Card from "@/app/_components/Card";
import Field, { fieldControlClass } from "@/app/_components/Field";
import Icon, { type IconName } from "@/app/_components/Icon";
import { Stacked, TBody, THead, Table, Td, Th, Tr } from "@/app/_components/Table";
import { LoadingRows, StatePanel } from "@/app/_components/TableState";
import { formatCount } from "@/app/_components/format";

const TABLE_COLUMNS = 4;

export default function AgentsPage() {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [loading, setLoading] = useState(true);

  // form state
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  // edit form state
  const [editing, setEditing] = useState<Agent | null>(null);
  const [editName, setEditName] = useState("");
  const [editEmail, setEditEmail] = useState("");
  const [editPassword, setEditPassword] = useState("");
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  // row actions (enable/disable/delete)
  const [busyId, setBusyId] = useState<string | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [listSuccess, setListSuccess] = useState<string | null>(null);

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
    setSaving(true);
    setError(null);
    setSuccess(null);
    try {
      await createAgent(name, email, password);
      setSuccess(`Agent "${name}" created`);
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
    setListError(null);
    setListSuccess(null);
    try {
      await updateAgent(editing.id, {
        name: editName,
        email: editEmail,
        password: editPassword || undefined, // blank = keep current password
      });
      setListSuccess(`Agent "${editName}" updated`);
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
    setListError(null);
    setListSuccess(null);
    try {
      await updateAgent(a.id, { name: a.name, email: a.email, is_active: !a.is_active });
      setListSuccess(`Agent "${a.name}" ${a.is_active ? "disabled" : "enabled"}`);
      load();
    } catch (err) {
      if (!isUnauthorized(err)) setListError(err instanceof Error ? err.message : "Failed");
    } finally {
      setBusyId(null);
    }
  }

  async function handleDelete(a: Agent) {
    if (!window.confirm(`Are you sure you want to delete "${a.name}"?`)) return;
    setBusyId(a.id);
    setListError(null);
    setListSuccess(null);
    try {
      await deleteAgent(a.id);
      setListSuccess(`Agent "${a.name}" deleted`);
      if (editing?.id === a.id) setEditing(null);
      load();
    } catch (err) {
      // e.g. "Cannot delete: this agent has N calls. Disable them instead."
      if (!isUnauthorized(err)) setListError(err instanceof Error ? err.message : "Failed");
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
            <Field label="Password">
              <input
                placeholder="Initial password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                className={fieldControlClass}
              />
            </Field>
          </div>
          {error && <Notice tone="danger">{error}</Notice>}
          {success && <Notice tone="success">{success}</Notice>}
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
              <Field label="New password">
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

        {(listError || listSuccess) && (
          <div className="px-gutter pt-[16px]">
            {listError && <Notice tone="danger">{listError}</Notice>}
            {listSuccess && <Notice tone="success">{listSuccess}</Notice>}
          </div>
        )}

        <div className="mt-[20px] overflow-x-auto">
          {!loading && agents.length === 0 ? (
            <StatePanel icon="agents" title="No agents yet">
              <p>Add one with the form above to start collecting calls from their phone.</p>
            </StatePanel>
          ) : (
            <Table>
              <THead>
                <Th>Agent</Th>
                <Th>Status</Th>
                <Th>Call count</Th>
                <Th className="text-right">Actions</Th>
              </THead>
              {loading ? (
                <LoadingRows columns={TABLE_COLUMNS} />
              ) : (
                <TBody>
                  {agents.map((a) => (
                    <Tr key={a.id}>
                      <Td>
                        <Stacked primary={a.name} secondary={a.email} />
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
