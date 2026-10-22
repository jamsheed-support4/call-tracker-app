"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { getAgents, createAgent, updateAgent, deleteAgent, ensureSession, isUnauthorized, type Agent } from "@/lib/api";

export default function AgentsPage() {
  const router = useRouter();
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
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <div className="mx-auto max-w-4xl px-6 py-10">
        <header className="mb-8 flex items-center justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Agents</h1>
            <p className="mt-1 text-sm text-slate-500">Manage sales team accounts</p>
          </div>
          <button
            onClick={() => router.push("/")}
            className="rounded-lg px-3 py-1.5 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
          >
            ← Back to calls
          </button>
        </header>

        {/* Add agent form */}
        <form onSubmit={handleAdd} className="mb-8 rounded-xl bg-white p-6 ring-1 ring-slate-200">
          <h2 className="mb-4 text-sm font-semibold text-slate-700">Add new agent</h2>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <input
              placeholder="Name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
              className="rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400"
            />
            <input
              type="email"
              placeholder="Email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
              className="rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400"
            />
            <input
              placeholder="Password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              className="rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400"
            />
          </div>
          {error && <p className="mt-3 text-sm text-red-500">{error}</p>}
          {success && <p className="mt-3 text-sm text-emerald-600">{success}</p>}
          <button
            type="submit"
            disabled={saving}
            className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {saving ? "Creating…" : "Add agent"}
          </button>
        </form>

        {/* Edit agent form */}
        {editing && (
          <form onSubmit={handleEdit} className="mb-8 rounded-xl bg-white p-6 ring-1 ring-slate-200">
            <h2 className="mb-4 text-sm font-semibold text-slate-700">Edit agent</h2>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <input
                placeholder="Name"
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                required
                className="rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400"
              />
              <input
                type="email"
                placeholder="Email"
                value={editEmail}
                onChange={(e) => setEditEmail(e.target.value)}
                required
                className="rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400"
              />
              <input
                placeholder="New password (blank = keep current)"
                value={editPassword}
                onChange={(e) => setEditPassword(e.target.value)}
                className="rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400"
              />
            </div>
            {editError && <p className="mt-3 text-sm text-red-500">{editError}</p>}
            <div className="mt-4 flex gap-2">
              <button
                type="submit"
                disabled={editSaving}
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
              >
                {editSaving ? "Saving…" : "Save changes"}
              </button>
              <button
                type="button"
                onClick={() => setEditing(null)}
                className="rounded-lg px-4 py-2 text-sm font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
              >
                Cancel
              </button>
            </div>
          </form>
        )}

        {listError && <p className="mb-3 text-sm text-red-500">{listError}</p>}
        {listSuccess && <p className="mb-3 text-sm text-emerald-600">{listSuccess}</p>}

        {/* Agents list */}
        <div className="overflow-hidden rounded-xl bg-white ring-1 ring-slate-200">
          {loading ? (
            <div className="p-10 text-center text-sm text-slate-400">Loading…</div>
          ) : agents.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-400">No agents yet. Add one above.</div>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-100 text-left text-xs uppercase tracking-wide text-slate-400">
                  <th className="px-5 py-3 font-medium">Name</th>
                  <th className="px-5 py-3 font-medium">Email</th>
                  <th className="px-5 py-3 font-medium">Status</th>
                  <th className="px-5 py-3 font-medium">Call count</th>
                  <th className="px-5 py-3 font-medium text-right">Actions</th>
                </tr>
              </thead>
              <tbody>
                {agents.map((a) => (
                  <tr key={a.id} className="border-b border-slate-50 last:border-0">
                    <td className="px-5 py-3 font-medium">{a.name}</td>
                    <td className="px-5 py-3 text-slate-600">{a.email}</td>
                    <td className="px-5 py-3">
                      <span
                        className={
                          a.is_active
                            ? "rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700"
                            : "rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-500"
                        }
                      >
                        {a.is_active ? "Active" : "Disabled"}
                      </span>
                    </td>
                    <td className="px-5 py-3 text-slate-600">{a.call_count}</td>
                    <td className="px-5 py-3">
                      <div className="flex justify-end gap-2">
                        <Link
                          href={`/agents/${a.id}`}
                          className="rounded-lg px-2.5 py-1 text-xs font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100"
                        >
                          View
                        </Link>
                        <button
                          onClick={() => startEdit(a)}
                          disabled={busyId === a.id}
                          className="rounded-lg px-2.5 py-1 text-xs font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100 disabled:opacity-50"
                        >
                          Edit
                        </button>
                        <button
                          onClick={() => handleToggle(a)}
                          disabled={busyId === a.id}
                          className="rounded-lg px-2.5 py-1 text-xs font-medium text-slate-600 ring-1 ring-slate-200 hover:bg-slate-100 disabled:opacity-50"
                        >
                          {a.is_active ? "Disable" : "Enable"}
                        </button>
                        {a.call_count === 0 ? (
                          <button
                            onClick={() => handleDelete(a)}
                            disabled={busyId === a.id}
                            className="rounded-lg px-2.5 py-1 text-xs font-medium text-red-600 ring-1 ring-red-200 hover:bg-red-50 disabled:opacity-50"
                          >
                            Delete
                          </button>
                        ) : (
                          <span
                            title="Disable instead — this agent has calls"
                            className="px-2.5 py-1 text-xs text-slate-400"
                          >
                            Has calls
                          </span>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  );
}