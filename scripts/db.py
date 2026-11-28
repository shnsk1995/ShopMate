"""Database admin commands.   uv run python scripts/db.py migrate | seed [--reset-stock] | status

Uses DATABASE_URL (local Docker, see docker-compose.yml) or DB_CLUSTER_ARN/DB_SECRET_ARN (Aurora Data API)."""
from __future__ import annotations

import sys

from common.db import db
from common.migrate import migrate
from common.seed import seed_catalog


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    d = db()
    if cmd == "migrate":
        print("applied:", migrate(d) or "nothing new")
    elif cmd == "seed":
        print("products loaded:", seed_catalog(d, reset_stock="--reset-stock" in sys.argv))
    elif cmd == "status":
        print("migrations:", [r["version"] for r in d.execute("SELECT version FROM schema_migrations ORDER BY 1").rows])
        print("products:", d.execute("SELECT count(*) AS n FROM products").rows[0]["n"])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
