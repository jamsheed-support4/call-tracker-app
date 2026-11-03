"""The live OpenAPI spec must match tests/openapi_snapshot.json.

This catches accidental API changes (a renamed field, a changed route, a
response model swapped) during refactors. When a change IS intended, refresh
the snapshot and commit it together with the code change:

    UPDATE_OPENAPI_SNAPSHOT=1 TEST_DATABASE_URL=... pytest tests/test_openapi_snapshot.py

then review `git diff tests/openapi_snapshot.json` before committing.
"""
import difflib
import json
import os
from pathlib import Path

from app.main import app

SNAPSHOT = Path(__file__).with_name("openapi_snapshot.json")
MAX_DIFF_LINES = 80


def render(spec: dict) -> str:
    return json.dumps(spec, indent=2, sort_keys=True) + "\n"


def test_openapi_matches_snapshot():
    live = app.openapi()

    if os.getenv("UPDATE_OPENAPI_SNAPSHOT") == "1":
        SNAPSHOT.write_text(render(live), encoding="utf-8", newline="\n")
        return

    assert SNAPSHOT.exists(), (
        f"{SNAPSHOT.name} is missing. Create it with:\n"
        "    UPDATE_OPENAPI_SNAPSHOT=1 pytest tests/test_openapi_snapshot.py"
    )
    saved = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    if live == saved:
        return

    diff = list(difflib.unified_diff(
        render(saved).splitlines(), render(live).splitlines(),
        fromfile="tests/openapi_snapshot.json (saved)", tofile="live app.openapi()",
        lineterm="",
    ))
    shown = "\n".join(diff[:MAX_DIFF_LINES])
    if len(diff) > MAX_DIFF_LINES:
        shown += f"\n... ({len(diff) - MAX_DIFF_LINES} more diff lines)"
    raise AssertionError(
        "The OpenAPI spec changed, so the API seen by the dashboard and the\n"
        "Android app changed too.\n\n"
        "- If this was NOT intended: fix the code; the snapshot is the contract.\n"
        "- If it WAS intended: refresh the snapshot and commit it with the change:\n"
        "      UPDATE_OPENAPI_SNAPSHOT=1 pytest tests/test_openapi_snapshot.py\n"
        "  then review `git diff tests/openapi_snapshot.json`.\n\n"
        f"{shown}"
    )
