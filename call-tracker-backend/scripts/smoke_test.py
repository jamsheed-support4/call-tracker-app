"""End-to-end smoke test against a deployed backend (e.g. staging on Render).

Walks the real phone + admin flows over HTTP: login, agent creation, pairing,
heartbeat, call sync (with duplicate-proofing), a multipart recording upload to
real storage and playback, a WhatsApp call (sync by client_key, late upload by
client_key, dedupe on resend), and "newest device wins" on re-pairing.

    python scripts/smoke_test.py --base-url https://<backend> --admin-email admin@example.com
    python scripts/smoke_test.py ... --test-too-large   # also checks the 413 path
    python scripts/smoke_test.py ... --test-integration # also the CRM API + recording-url

The admin password (and, with --test-integration, the INTEGRATION_API_KEY) is
asked for with getpass. Tokens and passwords are never
printed. Stops at the first failure (exit code 1). The test agent and its calls
and recordings are left in place: run this against staging, not production.
"""
import argparse
import getpass
import hashlib
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

import httpx

COLD_START_SECONDS = 90         # Render free instances can take this long to wake
TIMEOUT = httpx.Timeout(30.0)
UPLOAD_TIMEOUT = httpx.Timeout(300.0)
UPLOAD_BYTES = 9 * 1024 * 1024  # big enough to need a multipart upload to S3
WA_UPLOAD_BYTES = 256 * 1024    # the WhatsApp pass only needs a small file
TOO_LARGE_BYTES = 50_000_001    # one byte over the default MAX_UPLOAD_BYTES
DEVICE_NOT_ACTIVE = "no longer the active device"


class StepFailed(Exception):
    pass


def reason(resp: httpx.Response) -> str:
    """Status plus the server's error detail. Never the raw body of a success
    (login/connect bodies hold tokens)."""
    if resp.is_success:
        return f"HTTP {resp.status_code}"
    try:
        detail = resp.json().get("detail")
    except Exception:
        detail = resp.text[:200]
    return f"HTTP {resp.status_code}: {detail}"


def expect(resp: httpx.Response, status: int, what: str) -> httpx.Response:
    if resp.status_code != status:
        raise StepFailed(f"{what}: expected {status}, got {reason(resp)}")
    return resp


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class SmokeTest:
    def __init__(self, base_url: str, admin_email: str, admin_password: str, too_large: bool,
                 integration_key: str = ""):
        self.client = httpx.Client(base_url=base_url.rstrip("/"), timeout=TIMEOUT)
        self.admin_email = admin_email
        self.admin_password = admin_password
        self.too_large = too_large
        self.integration_key = integration_key
        self.results: list[tuple[str, bool, str]] = []
        # Filled in as the steps run.
        self.admin_token = ""
        self.agent_id = ""
        self.agent_email = ""
        self.code = ""
        self.token_a = ""
        self.device_a = ""
        self.calls: list[dict] = []
        self.answered_ids: list[str] = []
        self.uploaded_cid = ""
        self.other_cid = ""
        self.wa_payload: dict = {}
        self.wa_key = ""
        self.wa_call_id = ""

    # ---------- runner ----------

    def run(self) -> bool:
        steps = [
            ("GET / responds", self.step_root),
            ("Admin login (wrong password 401, right password 200)", self.step_admin_login),
            ("Create test agent + connect code", self.step_create_agent),
            ("/devices/connect -> token A", self.step_connect_a),
            ("/sync/heartbeat with token A", self.step_heartbeat),
            ("/calls/batch: need_recording + no duplicates on resend", self.step_batch),
            (f"Upload {UPLOAD_BYTES:,}-byte .mp3", self.step_upload),
            ("Admin playback, SHA-256 matches", self.step_playback),
            ("/recordings/pending no longer lists the uploaded call", self.step_pending),
            ("WhatsApp call (no number, incoming) synced by client_key, listed as whatsapp",
             self.step_wa_sync),
            ("WhatsApp recording uploaded by client_key, playback SHA-256 matches", self.step_wa_upload),
        ]
        if self.integration_key:
            steps += [
                ("/integrations: call listed, recording-url plays, SHA-256 matches", self.step_integration),
                ("/integrations/calls?channel=whatsapp returns the WhatsApp call", self.step_wa_integration),
            ]
        steps.append(("WhatsApp resend of the same call is deduped", self.step_wa_resend))
        if self.too_large:
            steps.append((f"Upload {TOO_LARGE_BYTES:,} bytes -> 413, call leaves pending", self.step_too_large))
        steps += [
            ("Re-pair: token A and old device_id get 401", self.step_repair),
            ("Admin /admin/stats/summary and /admin/health", self.step_admin_reports),
        ]

        for name, fn in steps:
            try:
                detail = fn() or "ok"
            except StepFailed as e:
                self._record(name, False, str(e))
                break
            except httpx.HTTPError as e:
                self._record(name, False, f"{type(e).__name__}: {e}")
                break
            self._record(name, True, detail)
        else:
            self._summary(len(steps))
            return True
        self._summary(len(steps))
        return False

    def _record(self, name: str, ok: bool, detail: str):
        self.results.append((name, ok, detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} - {detail}", flush=True)

    def _summary(self, total: int):
        passed = sum(1 for _, ok, _ in self.results if ok)
        failed = [name for name, ok, _ in self.results if not ok]
        print("\n===== Summary =====")
        print(f"Passed: {passed}/{total}")
        if failed:
            print(f"Failed: {failed[0]}")
            print(f"Not run: {total - len(self.results)}")
        if self.agent_email:
            print(f"Test agent: {self.agent_email} (id {self.agent_id}) - left in place")
        print("RESULT:", "PASS" if not failed and passed == total else "FAIL")

    # ---------- helpers ----------

    def admin(self) -> dict:
        return bearer(self.admin_token)

    def admin_calls(self, **params) -> dict:
        resp = self.client.get(
            "/admin/calls", params={"user_id": self.agent_id, "limit": 100, **params}, headers=self.admin(),
        )
        return expect(resp, 200, "GET /admin/calls").json()

    def playback_sha(self, call_id: str) -> tuple[str, int]:
        """SHA-256 and size of a call's recording as the dashboard streams it."""
        digest, size = hashlib.sha256(), 0
        with self.client.stream(
            "GET", f"/admin/calls/{call_id}/recording", headers=self.admin(), timeout=UPLOAD_TIMEOUT,
        ) as resp:
            if resp.status_code != 200:
                resp.read()
                raise StepFailed(f"playback: expected 200, got {reason(resp)}")
            for chunk in resp.iter_bytes():
                digest.update(chunk)
                size += len(chunk)
        return digest.hexdigest(), size

    def pending_ids(self, token: str) -> set:
        resp = self.client.get("/recordings/pending", headers=bearer(token))
        return {r["client_call_id"] for r in expect(resp, 200, "GET /recordings/pending").json()}

    def connect(self) -> tuple[str, str]:
        resp = self.client.post("/devices/connect", json={
            "connect_code": self.code,
            "device": {"brand": "smoke-test", "model": "script", "android_version": "0"},
        })
        body = expect(resp, 200, "POST /devices/connect").json()
        if not body.get("access_token") or not body.get("device_id"):
            raise StepFailed("connect response missing access_token or device_id")
        if str(body.get("user", {}).get("id")) != self.agent_id:
            raise StepFailed("connect returned a different user than the test agent")
        return body["access_token"], str(body["device_id"])

    def upload(self, token: str, cid: str, fileobj, timeout=UPLOAD_TIMEOUT) -> httpx.Response:
        return self.client.post(
            "/recordings/upload",
            headers=bearer(token),
            data={"device_id": self.device_a, "client_call_id": cid},
            files={"file": (f"{cid}.mp3", fileobj, "audio/mpeg")},
            timeout=timeout,
        )

    # ---------- steps ----------

    def step_root(self):
        started = time.monotonic()
        deadline = started + COLD_START_SECONDS
        last = ""
        while True:
            try:
                resp = self.client.get("/")
                if resp.status_code == 200:
                    return f"{resp.json()} after {time.monotonic() - started:.0f}s"
                last = reason(resp)
                if resp.status_code < 500:  # a 4xx won't fix itself by waiting
                    raise StepFailed(last)
            except httpx.TransportError as e:
                last = f"{type(e).__name__}: {e}"
            if time.monotonic() >= deadline:
                raise StepFailed(f"no 200 within {COLD_START_SECONDS}s (last: {last})")
            print(f"       waiting for the server ({last})", flush=True)
            time.sleep(5)

    def step_admin_login(self):
        # Wrong password first: the successful login afterwards resets the
        # per-IP failure count, so repeated runs don't lock us out.
        wrong = self.client.post("/auth/login", data={
            "username": self.admin_email, "password": "definitely-wrong-" + os.urandom(4).hex(),
        })
        expect(wrong, 401, "login with wrong password")

        resp = self.client.post("/auth/login", data={
            "username": self.admin_email, "password": self.admin_password,
        })
        body = expect(resp, 200, "login with correct password").json()
        if body.get("user", {}).get("role") != "admin":
            raise StepFailed(f"logged-in user has role {body.get('user', {}).get('role')!r}, not admin")
        self.admin_token = body["access_token"]
        return "wrong password -> 401, admin login -> 200"

    def step_create_agent(self):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        self.agent_email = f"smoke-{stamp}-{os.urandom(2).hex()}@smoke-test.invalid"
        resp = self.client.post("/admin/agents", headers=self.admin(), json={
            "name": f"Smoke Test {stamp}", "email": self.agent_email,
        })
        body = expect(resp, 200, "POST /admin/agents").json()
        self.agent_id = str(body["id"])
        self.code = body.get("connect_code") or ""
        if not self.code:
            raise StepFailed("new agent has no connect_code")
        return f"agent {self.agent_email}"

    def step_connect_a(self):
        self.token_a, self.device_a = self.connect()
        return f"device_id {self.device_a}"

    def step_heartbeat(self):
        resp = self.client.post("/sync/heartbeat", headers=bearer(self.token_a))
        body = expect(resp, 200, "POST /sync/heartbeat").json()
        if body.get("status") != "ok":
            raise StepFailed(f"heartbeat status {body.get('status')!r}, expected 'ok'")
        return "status ok"

    def step_batch(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        prefix = f"smoke-{now.strftime('%Y%m%d%H%M%S')}"
        self.calls = [
            {"client_call_id": f"{prefix}-out1", "phone_number": "+910000000001",
             "direction": "outgoing", "started_at": (now - timedelta(minutes=30)).isoformat(),
             "duration_sec": 65},
            {"client_call_id": f"{prefix}-out2", "phone_number": "+910000000002",
             "direction": "outgoing", "started_at": (now - timedelta(minutes=20)).isoformat(),
             "duration_sec": 42},
            {"client_call_id": f"{prefix}-miss", "phone_number": "+910000000003",
             "direction": "missed", "started_at": (now - timedelta(minutes=10)).isoformat(),
             "duration_sec": 0},
        ]
        self.answered_ids = [c["client_call_id"] for c in self.calls[:2]]
        payload = {"device_id": self.device_a, "user_id": self.agent_id, "calls": self.calls}

        resp = self.client.post("/calls/batch", headers=bearer(self.token_a), json=payload)
        body = expect(resp, 200, "POST /calls/batch").json()
        need = body.get("need_recording", [])
        if sorted(need) != sorted(self.answered_ids):
            raise StepFailed(f"need_recording {need}, expected exactly {self.answered_ids}")

        resp = self.client.post("/calls/batch", headers=bearer(self.token_a), json=payload)
        expect(resp, 200, "resend of the same batch")

        page = self.admin_calls()
        if page["total"] != 3:
            raise StepFailed(f"admin sees {page['total']} calls for the agent after resend, expected 3")
        return "need_recording = 2 answered calls; resend kept total at 3"

    def step_upload(self):
        self.uploaded_cid, self.other_cid = self.answered_ids
        self.audio = os.urandom(UPLOAD_BYTES)
        self.audio_sha = hashlib.sha256(self.audio).hexdigest()
        started = time.monotonic()
        resp = self.upload(self.token_a, self.uploaded_cid, self.audio)
        body = expect(resp, 200, "POST /recordings/upload").json()
        if body.get("size_bytes") != UPLOAD_BYTES:
            raise StepFailed(f"server stored {body.get('size_bytes')} bytes, sent {UPLOAD_BYTES}")
        return f"stored {UPLOAD_BYTES:,} bytes in {time.monotonic() - started:.1f}s"

    def step_playback(self):
        call = next(
            (c for c in self.admin_calls()["items"] if c["phone_number"] == self.calls[0]["phone_number"]),
            None,
        )
        if call is None:
            raise StepFailed("uploaded call not found in /admin/calls")
        if call["recording_status"] != "uploaded":
            raise StepFailed(f"recording_status {call['recording_status']!r}, expected 'uploaded'")

        sha, size = self.playback_sha(call["id"])
        if sha != self.audio_sha:
            raise StepFailed(f"SHA-256 mismatch ({size:,} bytes back, {UPLOAD_BYTES:,} sent)")
        self.audio = b""  # free the 9 MB
        return f"{size:,} bytes, SHA-256 identical"

    def step_integration(self):
        key = {"X-API-Key": self.integration_key}
        expect(self.client.get("/integrations/calls", headers=self.admin()), 401,
               "/integrations/calls with an admin token")
        body = expect(self.client.get("/integrations/calls", headers=key,
                                      params={"agent_ids": self.agent_id}), 200, "/integrations/calls").json()
        call = next((c for c in body["items"] if c["phone_raw"] == self.calls[0]["phone_number"]), None)
        if call is None:
            raise StepFailed("uploaded call not in /integrations/calls")
        if not call["has_recording"]:
            raise StepFailed("has_recording is false for the uploaded call")
        link = expect(self.client.get(f"/integrations/calls/{call['id']}/recording-url", headers=key),
                      200, "recording-url").json()
        # Fetched like a browser would: no key, no token, not even our base URL.
        digest, size = hashlib.sha256(), 0
        with httpx.stream("GET", link["url"], timeout=UPLOAD_TIMEOUT) as resp:
            if resp.status_code != 200:
                resp.read()
                raise StepFailed(f"recording-url: expected 200, got {reason(resp)}")
            for chunk in resp.iter_bytes():
                digest.update(chunk)
                size += len(chunk)
        if digest.hexdigest() != self.audio_sha:
            raise StepFailed(f"SHA-256 mismatch ({size:,} bytes back, {UPLOAD_BYTES:,} sent)")
        host = httpx.URL(link["url"]).host
        return f"{size:,} bytes from {host}, SHA-256 identical, expires_in {link['expires_in']}s"

    def step_pending(self):
        pending = self.pending_ids(self.token_a)
        if self.uploaded_cid in pending:
            raise StepFailed("uploaded call is still listed as pending")
        if self.other_cid not in pending:
            raise StepFailed("the other answered call (not uploaded) is missing from pending")
        return "uploaded call gone, the other answered call still pending"

    # ---------- WhatsApp ----------

    def step_wa_sync(self):
        now = datetime.now(timezone.utc).replace(microsecond=0)
        self.wa_key = f"smoke-wa-{now.strftime('%Y%m%d%H%M%S')}"
        self.wa_payload = {"device_id": self.device_a, "user_id": self.agent_id, "calls": [{
            "channel": "whatsapp", "client_key": self.wa_key, "source": "notification",
            "direction": "incoming", "started_at": (now - timedelta(minutes=5)).isoformat(),
            "duration_sec": 48,
        }]}
        resp = self.client.post("/calls/batch", headers=bearer(self.token_a), json=self.wa_payload)
        body = expect(resp, 200, "POST /calls/batch (WhatsApp)").json()
        keys, need = body.get("need_recording_keys"), body.get("need_recording")
        if keys != [self.wa_key] or need != []:
            raise StepFailed(f"need_recording_keys {keys!r} / need_recording {need!r}, "
                             f"expected [{self.wa_key!r}] / []")

        page = self.admin_calls(channel="whatsapp")
        if page["total"] != 1:
            raise StepFailed(f"admin sees {page['total']} WhatsApp calls for the agent, expected 1")
        call = page["items"][0]
        got = (call["channel"], call["direction"], call["phone_number"], call["source"])
        if got != ("whatsapp", "incoming", None, "notification"):
            raise StepFailed(f"WhatsApp call listed as {got}")
        self.wa_call_id = call["id"]
        if self.admin_calls(channel="phone")["total"] != 3:
            raise StepFailed("channel=phone no longer shows exactly the 3 phone calls")

        pending = expect(self.client.get("/recordings/pending", headers=bearer(self.token_a)), 200,
                         "GET /recordings/pending").json()
        if not any(p.get("client_key") == self.wa_key and p.get("channel") == "whatsapp" for p in pending):
            raise StepFailed("WhatsApp call not in /recordings/pending with its client_key")
        return f"client_key {self.wa_key}, listed as whatsapp/incoming, no number, pending"

    def step_wa_upload(self):
        audio = os.urandom(WA_UPLOAD_BYTES)
        resp = self.client.post(
            "/recordings/upload", headers=bearer(self.token_a),
            data={"device_id": self.device_a, "client_key": self.wa_key},
            files={"file": (f"{self.wa_key}.m4a", audio, "audio/mp4")}, timeout=UPLOAD_TIMEOUT,
        )
        body = expect(resp, 200, "POST /recordings/upload by client_key").json()
        if body.get("size_bytes") != WA_UPLOAD_BYTES:
            raise StepFailed(f"server stored {body.get('size_bytes')} bytes, sent {WA_UPLOAD_BYTES}")
        [call] = self.admin_calls(channel="whatsapp")["items"]
        if call["recording_status"] != "uploaded":
            raise StepFailed(f"recording_status {call['recording_status']!r}, expected 'uploaded'")
        sha, size = self.playback_sha(self.wa_call_id)
        if sha != hashlib.sha256(audio).hexdigest():
            raise StepFailed(f"SHA-256 mismatch ({size:,} bytes back, {WA_UPLOAD_BYTES:,} sent)")
        return f"{size:,} bytes, SHA-256 identical"

    def step_wa_integration(self):
        key = {"X-API-Key": self.integration_key}
        body = expect(self.client.get("/integrations/calls", headers=key, params={
            "agent_ids": self.agent_id, "channel": "whatsapp"}), 200,
            "/integrations/calls?channel=whatsapp").json()
        ids = [c["id"] for c in body["items"]]
        if ids != [self.wa_call_id]:
            raise StepFailed(f"channel=whatsapp returned {len(ids)} calls, expected only the WhatsApp call")
        call = body["items"][0]
        got = (call["channel"], call["type"], call["phone"], call["has_recording"])
        if got != ("whatsapp", "incoming", None, True):
            raise StepFailed(f"integration item (channel, type, phone, has_recording) = {got}")
        phone = expect(self.client.get("/integrations/calls", headers=key, params={
            "agent_ids": self.agent_id, "channel": "phone"}), 200, "/integrations/calls?channel=phone").json()
        if self.wa_call_id in {c["id"] for c in phone["items"]}:
            raise StepFailed("the WhatsApp call is also returned for channel=phone")
        return "exactly the WhatsApp call, has_recording true; not in channel=phone"

    def step_wa_resend(self):
        resp = self.client.post("/calls/batch", headers=bearer(self.token_a), json=self.wa_payload)
        body = expect(resp, 200, "resend of the WhatsApp call").json()
        if body.get("need_recording_keys") != []:
            raise StepFailed(f"resend still asks for the recording: {body.get('need_recording_keys')!r}")
        page = self.admin_calls(channel="whatsapp")
        if page["total"] != 1:
            raise StepFailed(f"admin sees {page['total']} WhatsApp calls after resend, expected 1")
        return "still 1 WhatsApp call, recording no longer asked for"

    def step_too_large(self):
        if self.other_cid not in self.pending_ids(self.token_a):
            raise StepFailed("target call is not pending before the oversized upload")
        with tempfile.TemporaryFile() as f:
            remaining = TOO_LARGE_BYTES
            while remaining:
                n = min(remaining, 4 * 1024 * 1024)
                f.write(os.urandom(n))
                remaining -= n
            f.seek(0)
            resp = self.upload(self.token_a, self.other_cid, f, timeout=httpx.Timeout(600.0))
        expect(resp, 413, "oversized upload")
        if self.other_cid in self.pending_ids(self.token_a):
            raise StepFailed("call is still pending after the 413")
        return f"413 ({reason(resp).split(': ', 1)[-1]}), call dropped out of pending"

    def step_repair(self):
        token_b, device_b = self.connect()
        if device_b == self.device_a:
            raise StepFailed("re-pairing returned the same device_id")

        resp = self.client.post("/sync/heartbeat", headers=bearer(self.token_a))
        expect(resp, 401, "heartbeat with token A after re-pair")
        detail = resp.json().get("detail", "")
        if DEVICE_NOT_ACTIVE not in detail:
            raise StepFailed(f"401 detail {detail!r} does not say {DEVICE_NOT_ACTIVE!r}")

        resp = self.client.post("/calls/batch", headers=bearer(token_b), json={
            "device_id": self.device_a, "user_id": self.agent_id, "calls": self.calls,
        })
        expect(resp, 401, "batch with token B naming the old device_id")

        resp = self.client.post("/sync/heartbeat", headers=bearer(token_b))
        expect(resp, 200, "heartbeat with token B")
        return "token B works; token A -> 401 'no longer the active device'; old device_id -> 401"

    def step_admin_reports(self):
        expect(self.client.get("/admin/stats/summary", headers=self.admin()), 200, "/admin/stats/summary")
        expect(self.client.get("/admin/health", headers=self.admin()), 200, "/admin/health")
        return "both 200"


def main() -> int:
    parser = argparse.ArgumentParser(description="End-to-end smoke test against a deployed backend.")
    parser.add_argument("--base-url", required=True, help="e.g. https://my-backend.onrender.com")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument(
        "--test-too-large", action="store_true",
        help=f"also upload {TOO_LARGE_BYTES:,} bytes and expect a 413",
    )
    parser.add_argument(
        "--test-integration", action="store_true",
        help="also test /integrations/* (asks for INTEGRATION_API_KEY)",
    )
    args = parser.parse_args()

    password = getpass.getpass(f"Admin password for {args.admin_email}: ")
    if not password:
        print("No password given.", file=sys.stderr)
        return 2

    integration_key = ""
    if args.test_integration:
        integration_key = getpass.getpass("INTEGRATION_API_KEY: ")
        if not integration_key:
            print("No integration key given.", file=sys.stderr)
            return 2

    print(f"Smoke test against {args.base_url}\n")
    ok = SmokeTest(args.base_url, args.admin_email, password, args.test_too_large,
                   integration_key).run()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
