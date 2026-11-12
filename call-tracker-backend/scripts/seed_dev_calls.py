"""Dev-only: fill the local Docker database with sample agents and calls.

Creates three agents (Rincy Jenson, Angel, Neha) if they don't exist, gives
each one an active device, and inserts ~15 calls per agent over the last two
weeks: mixed directions and durations, Indian numbers written in different
formats (09995817432, +91 98765 43210, 9447012345, ...) with phone_normalized
filled. No recordings: answered calls are stored as "not_found", the rest as
"not_needed", so nothing shows up as pending upload.

Refuses to run unless DATABASE_URL points at the docker-compose Postgres
(dialync@localhost:5433/dialync from the host, or db:5432 inside the container).

    # from the host (call-tracker-backend/)
    DATABASE_URL=postgresql+psycopg2://dialync:dialync@localhost:5433/dialync python scripts/seed_dev_calls.py
    # or inside the container
    docker compose exec api python scripts/seed_dev_calls.py

Safe to rerun: agents are matched by email and calls use fixed client_call_ids
("seed-1" ...), so a second run inserts nothing new.
"""
import os
import random
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy.engine import make_url  # noqa: E402

from app.core.config import settings  # noqa: E402

# The docker-compose database, as seen from the host and from the api container.
LOCAL_DOCKER_DBS = {
    ("localhost", 5433), ("127.0.0.1", 5433), ("::1", 5433),
    ("db", 5432), ("db", None),
}
LOCAL_DOCKER_DB_NAME = "dialync"


def check_local_docker_db(database_url: str) -> None:
    url = make_url(database_url)
    if (url.host, url.port) not in LOCAL_DOCKER_DBS or url.database != LOCAL_DOCKER_DB_NAME:
        sys.exit(
            f"Refusing to seed {url.host}:{url.port}/{url.database}: this script only runs "
            "against the local Docker DB. Set DATABASE_URL="
            "postgresql+psycopg2://dialync:dialync@localhost:5433/dialync "
            "(or run it with docker compose exec api)."
        )


# Checked before anything opens a connection.
check_local_docker_db(settings.database_url)

from sqlalchemy.dialects.postgresql import insert  # noqa: E402

from app import models  # noqa: E402
from app.core.phone import normalize_phone  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services import connect_code  # noqa: E402
from app.services.user_email import normalize_email  # noqa: E402

AGENTS = [
    ("Rincy Jenson", "rincy.jenson@dev-seed.invalid"),
    ("Angel", "angel@dev-seed.invalid"),
    ("Neha", "neha@dev-seed.invalid"),
]
CALLS_PER_AGENT = 15
DAYS_BACK = 14

# 10-digit Indian numbers (mostly mobiles, two Kerala landlines with STD code).
# Some appear for more than one agent, like a lead that several people called.
NUMBERS = [
    "9995817432", "9876543210", "9447012345", "9846123456", "8547001122",
    "7012345678", "9061234567", "8089765432", "9497654321", "6282123456",
    "9349876543", "7907123456", "4842345678", "4712345678",
]
CONTACTS = {
    "9995817432": "Arun Kumar", "9876543210": "Priya Nair", "9447012345": "Joseph Mathew",
    "8547001122": "Fathima S", "9497654321": "Suresh Babu", "4842345678": "Kochi Office",
}


def formatted(number: str, rng: random.Random) -> str:
    """The same number in one of the shapes phones actually log."""
    shapes = [
        lambda n: n,                                  # 9447012345
        lambda n: "0" + n,                            # 09995817432
        lambda n: f"+91 {n[:5]} {n[5:]}",             # +91 98765 43210
        lambda n: "+91" + n,                          # +919876543210
        lambda n: f"+91-{n[:5]}-{n[5:]}",             # +91-98765-43210
        lambda n: f"{n[:5]} {n[5:]}",                 # 98765 43210
    ]
    if is_landline(number):
        shapes = [lambda n: "0" + n, lambda n: f"0{n[:3]} {n[3:]}", lambda n: "+91" + n]
    return rng.choice(shapes)(number)


def is_landline(number: str) -> bool:
    return number[0] not in "6789"


def random_call(rng: random.Random, now: datetime) -> dict:
    number = rng.choice(NUMBERS)
    raw = formatted(number, rng)
    normalized = normalize_phone(raw)
    assert normalized == "+91" + number, (raw, normalized)

    # Business hours in IST (UTC+5:30), any of the last DAYS_BACK days.
    day = (now - timedelta(days=rng.randint(0, DAYS_BACK - 1))).date()
    ist = timezone(timedelta(hours=5, minutes=30))
    started = datetime(day.year, day.month, day.day, rng.randint(9, 19), rng.randint(0, 59),
                       rng.randint(0, 59), tzinfo=ist)
    if started > now:
        started -= timedelta(days=1)

    direction = rng.choices(["outgoing", "incoming", "missed", "rejected"], [45, 30, 18, 7])[0]
    if direction in ("missed", "rejected"):
        duration = 0
    elif direction == "outgoing" and rng.random() < 0.2:
        duration = 0                                  # not picked up
    else:
        duration = rng.choice([rng.randint(8, 60), rng.randint(60, 300), rng.randint(300, 1200)])

    return {
        "phone_number": raw,
        "phone_normalized": normalized,
        "contact_name": CONTACTS.get(number) if rng.random() < 0.7 else None,
        "direction": direction,
        "started_at": started.astimezone(timezone.utc),
        "duration_sec": duration,
        "recording_status": "not_found" if duration > 0 else "not_needed",
    }


def get_or_create_agent(db, name: str, email: str) -> models.User:
    email = normalize_email(email)
    agent = db.query(models.User).filter(models.User.email == email).first()
    if agent:
        return agent
    agent = models.User(name=name, email=email, role="agent", is_active=True,
                        connect_code=connect_code.unique_code(db))
    db.add(agent)
    db.flush()
    print(f"  created agent {name} <{email}> (connect code {agent.connect_code})")
    return agent


def get_or_create_device(db, agent: models.User) -> models.Device:
    device = (
        db.query(models.Device)
        .filter(models.Device.user_id == agent.id, models.Device.deactivated_at.is_(None))
        .first()
    )
    if device:
        return device
    device = models.Device(user_id=agent.id, brand="seed", model="Dev Seed Phone",
                           android_version="14", app_version="seed",
                           last_synced_at=datetime.now(timezone.utc))
    db.add(device)
    db.flush()
    agent.current_device_id = device.id
    return device


def main() -> None:
    now = datetime.now(timezone.utc)
    db = SessionLocal()
    try:
        for name, email in AGENTS:
            agent = get_or_create_agent(db, name, email)
            device = get_or_create_device(db, agent)
            rng = random.Random(f"seed-{email}")
            rows = [
                {"device_id": device.id, "user_id": agent.id,
                 "client_call_id": f"seed-{i}", **random_call(rng, now)}
                for i in range(1, CALLS_PER_AGENT + 1)
            ]
            result = db.execute(
                insert(models.Call).values(rows)
                .on_conflict_do_nothing(constraint="uq_device_call")
                .returning(models.Call.id)
            )
            print(f"  {name}: {len(result.all())} new calls ({CALLS_PER_AGENT} seeded)")
        db.commit()
        print("Done.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
