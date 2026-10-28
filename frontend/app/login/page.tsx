"use client";

import { useState, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { isTooManyAttempts, login, wasSessionExpired } from "@/lib/api";
import Button from "@/app/_components/Button";
import Card from "@/app/_components/Card";
import Field, { fieldControlClass } from "@/app/_components/Field";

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
    <div className="flex min-h-screen items-center justify-center px-4 py-gutter">
      <Card className="w-full max-w-[400px] p-gutter">
        <form onSubmit={handleSubmit}>
          {/* Same mark as the sidebar rail, scaled up. */}
          <span
            aria-hidden="true"
            className="flex size-[52px] items-center justify-center rounded-chip bg-primary text-h3 text-white"
          >
            D
          </span>
          <h1 className="mt-[20px] text-h3 text-ink">Dialync</h1>
          <p className="text-body text-muted">Admin dashboard — sign in to continue</p>

          {expired && (
            <p
              role="status"
              className="mt-[16px] rounded-control bg-warning-tint px-[16px] py-[10px] text-body text-warning-ink"
            >
              Your session expired, please log in again.
            </p>
          )}

          <div className="mt-[24px] flex flex-col gap-[20px]">
            <Field label="Email">
              <input
                type="email"
                autoComplete="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                className={fieldControlClass}
              />
            </Field>

            <Field label="Password">
              <input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                className={fieldControlClass}
              />
            </Field>
          </div>

          {error && (
            <p className="mt-[16px] rounded-control bg-danger-tint px-[16px] py-[10px] text-body text-danger-ink">
              {error}
            </p>
          )}

          <Button type="submit" disabled={loading} className="mt-[24px] w-full">
            {loading ? "Signing in…" : "Sign in"}
          </Button>
        </form>
      </Card>
    </div>
  );
}
