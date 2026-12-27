"""Inspect active leases through a read-only connection, without starting workers."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def report(runtime):
    uri = (runtime / "instances.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""
            SELECT generation, platform, challenge, state, action, stopping, held,
                   attempt, last_error, updated_at, startup_deadline, expires_at
            FROM instances WHERE released_at IS NULL ORDER BY requested_at
        """)
        active = [dict(row) for row in rows]
    return {"reserved": len(active), "held": sum(row["held"] for row in active), "active": active}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(report(args.runtime), indent=2))
    except sqlite3.Error:
        parser.error("cannot read the runtime database, check the directory, permissions and schema")
