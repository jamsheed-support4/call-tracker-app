"""Dev-only: fill the local Docker backend with WhatsApp sample data.

Unlike seed_dev_calls.py this goes through the real API, the way phones do:
agent creation, pairing with the connect code (device recording_sources), a
heartbeat, /calls/batch and recording uploads by client_key. It creates four
agents, one per case the dashboard has to show:

- Wasim Tracked:   everything on; WhatsApp calls of every kind (incoming,
                   outgoing, missed, Cube-only "unknown", no-number calls, one
                   fresh call still pending), two of them recorded, plus a phone call.
- Nisha Nonotif:   WhatsApp tracking + recording on, notification access missing,
                   no WhatsApp calls (both 7-day health flags).
- Rahul Norec:     WhatsApp calls but no recording ever arrives (the "Cube ACR
                   not installed" note and the recording flag).
- Priya Phoneonly: WhatsApp tracking and recording off.

Refuses to run unless --base-url is the local API (localhost / 127.0.0.1 / ::1),
which docker-compose wires to the local Postgres. Needs an admin on that
backend (scripts/create_admin.py); the password is asked for with getpass.

    # from call-tracker-backend/, with `docker compose up` running
    python scripts/seed_dev_whatsapp.py --admin-email admin@local.test

Safe to rerun: agents use fixed @dev-seed.invalid emails, and an agent that
already exists is skipped (re-pairing it would deactivate its device).
"""
import argparse
import getpass
import io
import sys
import wave
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
IST = timezone(timedelta(hours=5, minutes=30))
TIMEOUT = httpx.Timeout(30.0)

ALL_ON = {"phone_calls": "cube", "whatsapp_tracking": True, "whatsapp_recording": True,
          "notification_access": True}


def check_local(base_url: str) -> None:
    host = urlparse(base_url).hostname
    if host not in LOCAL_HOSTS:
        sys.exit(f"Refusing to seed {base_url}: this script only runs against the local "
                 "Docker backend (e.g. --base-url http://localhost:8000).")


def ago(hours: float) -> str:
    return (datetime.now(IST) - timedelta(hours=hours)).isoformat()


def wa(key: str, direction: str, hours_ago: float, duration: int, name=None, number=None,
       source="notification") -> dict:
    return {"channel": "whatsapp", "client_key": f"seed-wa-{key}", "source": source,
            "direction": direction, "contact_name": name, "phone_number": number,
            "started_at": ago(hours_ago), "duration_sec": duration}


def phone(cid: str, direction: str, hours_ago: float, duration: int, name, number) -> dict:
    return {"client_call_id": f"seed-wa-{cid}", "direction": direction, "contact_name": name,
            "phone_number": number, "started_at": ago(hours_ago), "duration_sec": duration}


# name, email local part, recording_sources, calls, client_keys to upload a recording for
AGENTS = [
    ("Wasim Tracked", "wasim", ALL_ON, [
        wa("w1", "incoming", 3, 185, "Ravi Kumar", "+919876500001"),
        wa("w2", "outgoing", 5, 62, "Meera (Unsaved)"),              # no number, never recorded
        wa("w3", "missed", 8, 0, "Anil"),
        wa("w4", "unknown", 26, 240, "Sunita", source="cube"),        # found only via Cube
        wa("w5", "incoming", 0.2, 30, None, "+919876500005"),          # fresh: still "Pending"
        phone("p1", "outgoing", 2, 90, "Phone Customer", "+919876511111"),
    ], ["w1", "w4"]),
    ("Nisha Nonotif", "nisha",
     {"phone_calls": "dialer", "whatsapp_tracking": True, "whatsapp_recording": True,
      "notification_access": False},
     [phone("n1", "incoming", 4, 45, "Lead A", "+919876522222")], []),
    ("Rahul Norec", "rahul",
     {"phone_calls": "dialer", "whatsapp_tracking": True, "whatsapp_recording": True,
      "notification_access": True},
     [wa("r1", "outgoing", 6, 300, "Big Client", "+919876533333")], []),
    ("Priya Phoneonly", "priya",
     {"phone_calls": "dialer", "whatsapp_tracking": False, "whatsapp_recording": False,
      "notification_access": True},
     [], []),
]


def silent_wav(seconds: int = 2) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000 * seconds)
    return buf.getvalue()


def ok(resp: httpx.Response, what: str) -> dict:
    if not resp.is_success:
        sys.exit(f"{what} failed: HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json() if resp.content else {}


def seed_agent(client: httpx.Client, admin: dict, existing: set, name, local, sources, calls, uploads):
    email = f"wa-{local}@dev-seed.invalid"
    if email in existing:
        print(f"  {name}: already seeded, skipped")
        return
    agent = ok(client.post("/admin/agents", headers=admin, json={"name": name, "email": email}),
               f"create {name}")
    pairing = ok(client.post("/devices/connect", json={
        "connect_code": agent["connect_code"],
        "device": {"model": "Dev Seed Phone", "android_version": "15", "recording_sources": sources},
    }), f"pair {name}")
    phone_auth = {"Authorization": f"Bearer {pairing['access_token']}"}
    device_id = pairing["device_id"]
    ok(client.post("/sync/heartbeat", headers=phone_auth, json={"recording_sources": sources}),
       f"heartbeat {name}")
    if calls:
        # user_id is required by the schema but ignored: calls go to the token's user.
        r = ok(client.post("/calls/batch", headers=phone_auth,
                           json={"device_id": device_id, "user_id": "ignored", "calls": calls}),
               f"batch {name}")
        print(f"  {name}: {r['received']} calls", end="")
    else:
        print(f"  {name}: no calls", end="")
    for key in uploads:
        ok(client.post("/recordings/upload", headers=phone_auth,
                       data={"device_id": device_id, "client_key": f"seed-wa-{key}"},
                       files={"file": ("seed.wav", silent_wav(), "audio/wav")}),
           f"upload {name} {key}")
    print(f", {len(uploads)} recordings")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed the local Docker backend with WhatsApp sample data.")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--admin-email", required=True)
    args = parser.parse_args()
    check_local(args.base_url)
    password = getpass.getpass(f"Admin password for {args.admin_email}: ")

    with httpx.Client(base_url=args.base_url.rstrip("/"), timeout=TIMEOUT) as client:
        login = ok(client.post("/auth/login", data={"username": args.admin_email, "password": password}),
                   "admin login")
        admin = {"Authorization": f"Bearer {login['access_token']}"}
        existing = {a["email"] for a in ok(client.get("/admin/agents", headers=admin), "list agents")}
        for name, local, sources, calls, uploads in AGENTS:
            seed_agent(client, admin, existing, name, local, sources, calls, uploads)
    print("Done.")


if __name__ == "__main__":
    main()
