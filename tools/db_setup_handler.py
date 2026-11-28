"""Deploy-time Lambda (CloudFormation Trigger): apply migrations, load the catalogue, embed missing products.

Runs on every deploy whose code changed. Idempotent: migrations apply once, seeding keeps live stock, embedding only
fills products without a vector."""
from __future__ import annotations

from common.db import db
from common.embed_job import embed_missing
from common.migrate import migrate
from common.seed import seed_catalog


def handler(event, context):
    d = db()
    applied = migrate(d)
    n = seed_catalog(d)
    # leave 90 s of the Lambda's time for the final writes
    budget = max(30, context.get_remaining_time_in_millis() / 1000 - 90) if context else None
    ok, attempted = embed_missing(d, budget_seconds=budget)
    if ok < attempted:  # surfaced to CloudFormation as a failed deploy rather than a silently half-embedded catalogue
        raise RuntimeError(f"embedded {ok}/{attempted} products; re-run the deploy")
    return {"migrations": applied, "products": n, "embedded": ok}
