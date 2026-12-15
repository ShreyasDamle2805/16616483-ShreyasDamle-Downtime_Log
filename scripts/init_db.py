"""Create (and optionally reset or seed) the local SQLite database.

Usage:
    python scripts/init_db.py            # create schema and seed an empty database
    python scripts/init_db.py --reset    # delete the database and seed again
    python scripts/init_db.py --no-seed  # create schema only
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import db_path  # noqa: E402
from app.db import connect, init_schema, reset_database  # noqa: E402
from app.seed import seed_database  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reset", action="store_true", help="delete and recreate the database")
    parser.add_argument("--no-seed", action="store_true", help="do not add sample data")
    args = parser.parse_args()

    target = db_path()
    if args.reset:
        reset_database(target, seed=not args.no_seed)
        print(f"Reset database at {target}")
    else:
        conn = connect(target)
        try:
            init_schema(conn)
            if not args.no_seed:
                seed_database(conn)
        finally:
            conn.close()
        print(f"Initialised database at {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
