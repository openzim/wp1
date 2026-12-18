"""The monthly selection list run, as an RQ job.

cron_config.py enqueues run_monthly() every day on the 'selection-tools'
queue, served by the single worker of the selection-tools service (see
docker/selection-tools/README.md). Each job continues the month's run: the
languages built this month are recorded in Redis and skipped, so a run cut
short by a deploy, a crash or the job timeout carries on with the next job,
and a language that failed is tried again then. Until the previous month's
pageview dump is published, the job does nothing.

With SELECTION_TOOLS_SLACK_WEBHOOK_URL set, the job posts to Slack once per
month each: when the month is built, when a language is given up on, and when
the month is still not built on DEADLINE_DAY. The last covers what the job
cannot report itself: a dump published late, a job killed at its timeout, or a
worker that does not run at all (as long as a later job does).
"""

import logging
from typing import cast

import requests
from redis import Redis

from wp1 import app_logging
from wp1.config import get_settings
from wp1.exceptions import Wp1Error, Wp1PageviewsNotPublishedError
from wp1.redis_db import connect as redis_connect
from wp1.selection_tools.entrypoint import (
    MAX_ATTEMPTS_PER_MONTH,
    build_all_selections,
    default_data_dir,
)
from wp1.time import get_current_datetime

logger = logging.getLogger(__name__)

QUEUE = "selection-tools"
# A whole run took 4.2 days with the Perl. The job need not cover it: one cut
# short resumes with the next day's job.
JOB_TIMEOUT = 60 * 60 * 24 * 2
# Kept past the end of the month, for inspecting what a run did.
PROGRESS_TTL = 60 * 60 * 24 * 62
# A month not built by this day of the month is reported. The 2026-11 dump was
# published on 1 December, but some months' came weeks late.
DEADLINE_DAY = 15


class RedisRunProgress:
    """The languages built, and attempts made, in one month's run."""

    def __init__(self, redis: Redis, month: str):
        self.redis = redis
        self.prefix = f"selection-tools:{month}"
        self.built_key = f"{self.prefix}:built"
        self.attempts_key = f"{self.prefix}:attempts"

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

    def built_count(self) -> int:
        return int(cast(int, self.redis.scard(self.built_key)))

    def first_alert(self, alert: str) -> bool:
        """True the first time this month an alert is raised, False after."""
        key = f"{self.prefix}:alerted:{alert}"
        return bool(self.redis.set(key, 1, nx=True, ex=PROGRESS_TTL))

    def is_finished(self) -> bool:
        """Whether a job has built every language this month."""
        return bool(self.redis.exists(f"{self.prefix}:finished"))

    def mark_finished(self) -> bool:
        """Record the month as built. True the first time, False after."""
        key = f"{self.prefix}:finished"
        return bool(self.redis.set(key, 1, nx=True, ex=PROGRESS_TTL))


def post_to_slack(text: str) -> None:
    """Post to the Slack webhook, if one is set. Never fails the job."""
    url = get_settings().SELECTION_TOOLS_SLACK_WEBHOOK_URL
    if not url:
        return
    try:
        response = requests.post(url, json={"text": text}, timeout=30)
        response.raise_for_status()
    except requests.RequestException as e:
        # Not the exception's text: it holds the webhook URL, which is secret.
        status = e.response.status_code if e.response is not None else None
        logger.error(
            "Could not post to Slack (%s, status %s): %s",
            type(e).__name__,
            status,
            text,
        )


def run_monthly() -> None:
    """Build this month's selections that are not built yet."""
    app_logging.configure_logging()
    now = get_current_datetime()
    # The same month as the output directories (<wiki>_<YYYY-MM>).
    month = now.strftime("%Y-%m")
    progress = RedisRunProgress(redis_connect(), month)
    log = "Log: /srv/log/wp1bot/selection-tools.log on mwcurator-b."

    if (
        now.day >= DEADLINE_DAY
        and not progress.is_finished()
        and progress.first_alert("late")
    ):
        post_to_slack(
            f":warning: The {month} WP1 selection lists are not built yet on"
            f" {now:%d %B}: {progress.built_count()} wikis so far. {log}"
        )

    try:
        failed = build_all_selections(default_data_dir(), progress=progress)
    except Wp1PageviewsNotPublishedError as e:
        logger.info("Not building the %s selections yet: %s", month, e)
        return

    given_up = [
        lang
        for lang in failed
        if progress.attempts(lang) >= MAX_ATTEMPTS_PER_MONTH
        and progress.first_alert(f"given-up:{lang}")
    ]
    if given_up:
        consequence = (
            " No other wiki can be built without enwiki." if "en" in given_up else ""
        )
        post_to_slack(
            f":x: The {month} WP1 selection lists failed {MAX_ATTEMPTS_PER_MONTH}"
            f" times for {', '.join(given_up)}, and will not be retried this"
            f" month.{consequence} {log}"
        )

    if failed:
        # Fails the job, so the failure shows in the failed job registry.
        raise Wp1Error(f"Selections not built for {month}: {', '.join(failed)}")

    if progress.mark_finished():
        post_to_slack(
            f":white_check_mark: The {month} WP1 selection lists are built:"
            f" {progress.built_count()} wikis."
        )
