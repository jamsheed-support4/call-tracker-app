const BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";

export type Call = {
  id: string;
  phone_number: string | null;
  contact_name: string | null;
  direction: string;
  started_at: string | null;
  duration_sec: number;
  recording_status: string;
  agent_name: string | null;
};

export type Stat = {
  user_id: string;
  total_calls: number;
  total_minutes: number;
};

// --- token storage (kept in the browser) ---
export function saveToken(token: string) {
  localStorage.setItem("token", token);
}
export function getToken(): string | null {
  return typeof window !== "undefined" ? localStorage.getItem("token") : null;
}
export function clearToken() {
  localStorage.removeItem("token");
}

// adds the token to every request
function authHeaders(): HeadersInit {
  const t = getToken();
  return t ? { Authorization: `Bearer ${t}` } : {};
}

export async function login(email: string, password: string) {
  // the login endpoint expects form fields, not JSON
  const body = new URLSearchParams();
  body.set("username", email);
  body.set("password", password);
  const res = await fetch(`${BASE}/auth/login`, { method: "POST", body });
  if (!res.ok) throw new Error("Incorrect email or password");
  const data = await res.json();
  saveToken(data.access_token);
  return data.user;
}

// One page of calls plus the total matching the same filters (for page numbers).
export type CallPage = {
  items: Call[];
  total: number;
};

export async function getCalls(params: {
  direction?: string;
  user_id?: string;
  search?: string;
  start_date?: string; // ISO datetime with offset, inclusive
  end_date?: string; // ISO datetime with offset, inclusive
  limit?: number;
  offset?: number;
  sort_by?: "started_at" | "duration_sec";
  sort_dir?: "asc" | "desc";
}): Promise<CallPage> {
  const q = new URLSearchParams();
  if (params.direction) q.set("direction", params.direction);
  if (params.user_id) q.set("user_id", params.user_id);
  if (params.search) q.set("search", params.search);
  if (params.start_date) q.set("start_date", params.start_date);
  if (params.end_date) q.set("end_date", params.end_date);
  if (params.limit) q.set("limit", String(params.limit));
  if (params.offset) q.set("offset", String(params.offset));
  if (params.sort_by) q.set("sort_by", params.sort_by);
  if (params.sort_dir) q.set("sort_dir", params.sort_dir);
  const res = await fetch(`${BASE}/admin/calls?${q.toString()}`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Failed to load calls");
  return res.json();
}

// Every call matching the filters as a CSV blob, or null when nothing matches (204).
export async function exportCalls(params: {
  direction?: string;
  user_id?: string;
  search?: string;
  start_date?: string;
  end_date?: string;
}): Promise<Blob | null> {
  const q = new URLSearchParams();
  if (params.direction) q.set("direction", params.direction);
  if (params.user_id) q.set("user_id", params.user_id);
  if (params.search) q.set("search", params.search);
  if (params.start_date) q.set("start_date", params.start_date);
  if (params.end_date) q.set("end_date", params.end_date);
  const res = await fetch(`${BASE}/admin/calls/export?${q.toString()}`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Export failed");
  if (res.status === 204) return null;
  return res.blob();
}

export async function getStats(): Promise<Stat[]> {
  const res = await fetch(`${BASE}/admin/stats`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Failed to load stats");
  return res.json();
}

export type StatsSummary = {
  total_calls: number;
  top_caller: { user_id: string; name: string; call_count: number } | null;
  avg_duration_seconds: number;
  missed_calls: number;
  missed_call_rate: number; // fraction 0..1
  daily_counts: { date: string; count: number }[]; // last 14 days, oldest first
};

export async function getStatsSummary(): Promise<StatsSummary> {
  const res = await fetch(`${BASE}/admin/stats/summary`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Failed to load stats summary");
  return res.json();
}

// A call's recording (.m4a) as a blob. The caller owns any object URL made from it
// and must revoke it when done.
export async function getRecordingBlob(callId: string): Promise<Blob> {
  const res = await fetch(`${BASE}/admin/calls/${callId}/recording`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Recording not available");
  return res.blob();
}

export type Agent = {
  id: string;
  name: string;
  email: string;
  role: string;
  is_active: boolean;
  call_count: number;
};

export async function getAgents(): Promise<Agent[]> {
  const res = await fetch(`${BASE}/admin/agents`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Failed to load agents");
  return res.json();
}

export async function createAgent(name: string, email: string, password: string): Promise<Agent> {
  const res = await fetch(`${BASE}/admin/agents`, {
    method: "POST",
    headers: { ...authHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify({ name, email, password }),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || "Failed to create agent");
  }
  return res.json();
}

// password blank/omitted = keep current; is_active omitted = keep current
export async function updateAgent(
  id: string,
  data: { name: string; email: string; password?: string; is_active?: boolean }
): Promise<Agent> {
  const res = await fetch(`${BASE}/admin/agents/${id}`, {
    method: "PUT",
    headers: { ...authHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || "Failed to update agent");
  }
  return res.json();
}

export async function deleteAgent(id: string): Promise<void> {
  const res = await fetch(`${BASE}/admin/agents/${id}`, {
    method: "DELETE",
    headers: authHeaders(),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || "Failed to delete agent");
  }
}