"""Recurring job definitions for RQ's built-in cron scheduler.

Run by the [program:scheduler] supervisord entry as:

    rq cron cron_config.py -u redis://redis

This replaces both system cron in the workers container and rq-scheduler.
Cron strings are evaluated in UTC (RQ uses rq.utils.now(), which is UTC).
"""

from rq import cron

from wp1 import constants, maintenance, npp
from wp1.config import get_settings
from wp1.environment import Environment
from wp1.logic import rating as logic_rating
from wp1.selection_tools import run as selection_tools_run

# Keeps the (slow) all-projects assessment-numbers query warm in the cache.
# The underlying ratings data is rebuilt once per day by the update that
# starts at midnight UTC and takes ~8 hours, so there's no point recomputing
# more than daily. We run at noon UTC, comfortably after that update finishes.
# The cache TTL (see logic.rating.cache_assessment_numbers) is a bit over 24h
# so each day's run refreshes the entry before it can expire.
cron.register(
    logic_rating.update_assessment_cache,
    "assessment-cache",
    cron="0 12 * * *",
    # Without this, the job gets RQ's 180s default timeout, but the query
    # takes minutes in production. Use the repo-wide job timeout.
    job_timeout=constants.JOB_TIMEOUT,
    failure_ttl=constants.JOB_FAILURE_TTL,
)

if get_settings().ENV == Environment.PRODUCTION:
    cron.register(
        npp.publish_selection,
        "materializer",
        cron="0 * * * *",
        ttl=3600,
        job_timeout=constants.JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )

    # The daily maintenance jobs share a single worker so they cannot overlap.
    cron.register(
        maintenance.enqueue_all,
        "maintenance",
        cron="0 0 * * *",
        job_timeout=constants.JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )
    cron.register(
        maintenance.update_global_articles,
        "maintenance",
        cron="0 4 * * *",
        job_timeout=maintenance.UPDATE_GLOBAL_JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )
    cron.register(
        maintenance.enqueue_global,
        "maintenance",
        cron="0 5 * * *",
        job_timeout=constants.JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )

# The monthly selection lists, run by the selection-tools service. Daily, since
# each job carries on the month's run until every language is built (see
# wp1/selection_tools/run.py). Only scheduled once there is somewhere to upload
# the lists to.
if (
    get_settings().ENV == Environment.PRODUCTION
    and get_settings().SELECTION_TOOLS_UPLOAD_TARGET
):
    cron.register(
        selection_tools_run.run_monthly,
        selection_tools_run.QUEUE,
        cron="0 14 * * *",
        job_timeout=selection_tools_run.JOB_TIMEOUT,
        # A job still queued when the next is enqueued is dropped, so a run
        # that takes days leaves one job waiting, not one per day.
        ttl=60 * 60 * 23,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )
