"""The monthly selection list run, as an RQ job.

cron_config.py enqueues run_monthly() every day on the 'selection-tools'
queue, served by the single worker of the selection-tools service (see
docker/selection-tools/README.md). Each job continues the month's run: the
languages built this month are recorded in Redis and skipped, so a run cut
short by a deploy, a crash or the job timeout carries on with the next job,
and a language that failed is tried again then. Until the previous month's
pageview dump is published, the job does nothing.
"""

import logging
from typing import cast

from redis import Redis

from wp1 import app_logging
from wp1.exceptions import Wp1Error, Wp1PageviewsNotPublishedError
from wp1.redis_db import connect as redis_connect
from wp1.selection_tools.entrypoint import build_all_selections, default_data_dir
from wp1.time import get_current_datetime

logger = logging.getLogger(__name__)

QUEUE = "selection-tools"
# A whole run took 4.2 days with the Perl. The job need not cover it: one cut
# short resumes with the next day's job.
JOB_TIMEOUT = 60 * 60 * 24 * 2
# Kept past the end of the month, for inspecting what a run did.
PROGRESS_TTL = 60 * 60 * 24 * 62


class RedisRunProgress:
    """The languages built, and attempts made, in one month's run."""

    def __init__(self, redis: Redis, month: str):
        self.redis = redis
        self.built_key = f"selection-tools:{month}:built"
        self.attempts_key = f"selection-tools:{month}:attempts"

    def is_built(self, lang_code: str) -> bool:
        return bool(self.redis.sismember(self.built_key, lang_code))

    def attempts(self, lang_code: str) -> int:
        attempts = cast(bytes | None, self.redis.hget(self.attempts_key, lang_code))
        return int(attempts or 0)

    def record_attempt(self, lang_code: str) -> None:
        with self.redis.pipeline() as pipe:
            pipe.hincrby(self.attempts_key, lang_code, 1)
            pipe.expire(self.attempts_key, PROGRESS_TTL)
            pipe.execute()

    def mark_built(self, lang_code: str) -> None:
        with self.redis.pipeline() as pipe:
            pipe.sadd(self.built_key, lang_code)
            pipe.expire(self.built_key, PROGRESS_TTL)
            pipe.execute()


def run_monthly() -> None:
    """Build this month's selections that are not built yet."""
    app_logging.configure_logging()
    # The same month as the output directories (<wiki>_<YYYY-MM>).
    month = get_current_datetime().strftime("%Y-%m")
    progress = RedisRunProgress(redis_connect(), month)
    try:
        failed = build_all_selections(default_data_dir(), progress=progress)
    except Wp1PageviewsNotPublishedError as e:
        logger.info("Not building the %s selections yet: %s", month, e)
        return

    if failed:
        # Fails the job, so the failure shows in the failed job registry.
        raise Wp1Error(f"Selections not built for {month}: {', '.join(failed)}")
