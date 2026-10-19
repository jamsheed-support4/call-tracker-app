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

export async function getCalls(params: { direction?: string; user_id?: string; limit?: number }): Promise<Call[]> {
  const q = new URLSearchParams();
  if (params.direction) q.set("direction", params.direction);
  if (params.user_id) q.set("user_id", params.user_id);
  if (params.limit) q.set("limit", String(params.limit));
  const res = await fetch(`${BASE}/admin/calls?${q.toString()}`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Failed to load calls");
  return res.json();
}

export async function getStats(): Promise<Stat[]> {
  const res = await fetch(`${BASE}/admin/stats`, { headers: authHeaders() });
  if (res.status === 401) throw new Error("unauthorized");
  if (!res.ok) throw new Error("Failed to load stats");
  return res.json();
}

export async function fetchRecording(callId: string): Promise<string> {
  const res = await fetch(`${BASE}/admin/calls/${callId}/recording`, {
    headers: authHeaders(),
  });
  if (!res.ok) throw new Error("Recording not available");
  const blob = await res.blob();
  return URL.createObjectURL(blob); // temporary in-browser URL for the audio player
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