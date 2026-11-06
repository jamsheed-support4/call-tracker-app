"""Connect codes: the short string an agent types on their phone to pair it.

The code replaces email+password for agents (email+password login still works).
It is the only secret in the pairing flow, so it has to be unguessable while
still being readable off a slip of paper and typeable on a phone keyboard:

- ALPHABET excludes 0/O, 1/I/L — the characters people mistype most.
- GROUPS x GROUP_LEN random characters => 31^12 ~= 7.9e17 combinations (~59 bits),
  so brute force is impractical even without the per-IP rate limit on
  POST /devices/connect.
- Codes are generated with `secrets`, never a seeded/predictable RNG.
"""
import secrets
from typing import Optional

from sqlalchemy.orm import Session

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no 0/O, no 1/I/L
PREFIX = "DIAL"
GROUPS = 3
GROUP_LEN = 4
SEPARATOR = "-"

# How many fresh codes to try before giving up (a collision is astronomically
# unlikely; this only guards against an infinite loop).
MAX_ATTEMPTS = 10


def generate() -> str:
    """A new random code, e.g. 'DIAL-4K9P-7T2M-XQ3R'. Not checked for uniqueness."""
    groups = [
        "".join(secrets.choice(ALPHABET) for _ in range(GROUP_LEN))
        for _ in range(GROUPS)
    ]
    return SEPARATOR.join([PREFIX] + groups)


def normalize(raw: Optional[str]) -> str:
    """Canonical form of a code the user typed.

    Case and the dashes/spaces between groups are forgiving; the characters
    themselves are not translated, so a genuine typo fails the lookup rather
    than silently matching a different agent.
    """
    if not raw:
        return ""
    return "".join(ch for ch in raw.upper() if ch.isalnum())


def canonical(code: Optional[str]) -> str:
    """normalize(), but re-inserting the separators so stored and typed codes match."""
    flat = normalize(code)
    if not flat.startswith(PREFIX):
        return flat
    body = flat[len(PREFIX):]
    groups = [body[i:i + GROUP_LEN] for i in range(0, len(body), GROUP_LEN)]
    return SEPARATOR.join([PREFIX] + groups) if groups else PREFIX


def unique_code(db: Session) -> str:
    """A code that no user row holds yet. Uniqueness is also enforced by the DB."""
    from app import models  # local import: models imports the db session, which must settle first

    for _ in range(MAX_ATTEMPTS):
        code = generate()
        taken = (
            db.query(models.User.id)
            .filter(models.User.connect_code == code)
            .first()
        )
        if not taken:
            return code
    raise RuntimeError("Could not generate a unique connect code")
