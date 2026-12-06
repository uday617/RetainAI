import logging
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError

from app.db import SessionLocal
from app.services.analytics_snapshots import capture_daily_analytics_snapshots

logger = logging.getLogger("retainai.analytics_snapshots")


def seconds_until_next_snapshot(now: datetime) -> float:
    next_run = now.astimezone(UTC).replace(hour=0, minute=5, second=0, microsecond=0)
    if next_run <= now.astimezone(UTC):
        next_run += timedelta(days=1)
    return (next_run - now.astimezone(UTC)).total_seconds()


def run() -> None:
    while True:
        try:
            with SessionLocal() as db:
                organization_count = capture_daily_analytics_snapshots(db)
            logger.info("Saved daily analytics snapshots for %s organizations", organization_count)
        except SQLAlchemyError:
            logger.exception("Daily analytics snapshot run failed")
            time.sleep(60)
            continue

        time.sleep(seconds_until_next_snapshot(datetime.now(UTC)))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
