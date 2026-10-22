"use client";

import { useState, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { isTooManyAttempts, login, wasSessionExpired } from "@/lib/api";

const noSubscribe = () => () => {}; // the flag only changes across page loads

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  // Sent here because the session ran out? (false while prerendering — no sessionStorage).
  // A manual sign-out never sets the flag, so it shows nothing then.
  const sessionExpired = useSyncExternalStore(noSubscribe, wasSessionExpired, () => false);
  const expired = sessionExpired && !dismissed;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError(null);
    setDismissed(true);
    try {
      const user = await login(email, password);
      if (user.role !== "admin") {
        setError("This dashboard is for admins only.");
        return;
      }
      router.push("/");
    } catch (e) {
      setError(isTooManyAttempts(e) ? e.message : "Incorrect email or password");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-sm rounded-2xl bg-white p-8 ring-1 ring-slate-200"
      >
        <h1 className="text-xl font-semibold tracking-tight text-slate-900">
          Call Tracker
        </h1>
        <p className="mt-1 text-sm text-slate-500">Sign in to continue</p>

        {expired && (
          <p
            role="status"
            className="mt-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-800 ring-1 ring-amber-200"
          >
            Your session expired, please log in again.
          </p>
        )}

        <label className="mt-6 block text-sm font-medium text-slate-700">
          Email
        </label>
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          required
          className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400 focus:ring-2 focus:ring-slate-100"
        />

        <label className="mt-4 block text-sm font-medium text-slate-700">
          Password
        </label>
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          required
          className="mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400 focus:ring-2 focus:ring-slate-100"
        />

        {error && <p className="mt-3 text-sm text-red-500">{error}</p>}

        <button
          type="submit"
          disabled={loading}
          className="mt-6 w-full rounded-lg bg-slate-900 py-2.5 text-sm font-medium text-white transition hover:bg-slate-800 disabled:opacity-50"
        >
          {loading ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </div>
  );
}
