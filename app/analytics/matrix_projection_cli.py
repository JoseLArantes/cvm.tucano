"""Seed the matrix projection queue from existing canonical materializations."""

import argparse

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.analise_matriz_projection import seed_backfill_batch, signal_projection_dispatch


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--after-code", type=int, default=0, help="Resume after this CVM code.")
    args = parser.parse_args()
    if not get_settings().analise_matriz_projection_write_enabled:
        parser.error("Enable ANALISE_MATRIZ_PROJECTION_WRITE_ENABLED before seeding.")
    cursor = args.after_code
    total = 0
    while True:
        with SessionLocal.begin() as db:
            last, queued = seed_backfill_batch(db, cursor)
        if last is None:
            break
        cursor, total = last, total + queued
        if queued:
            signal_projection_dispatch()
        print(f"last_code={cursor} jobs_added={queued} total={total}", flush=True)


if __name__ == "__main__":
    main()
