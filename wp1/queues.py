from datetime import timedelta
import logging

from redis import Redis
from rq import Queue
from rq.command import send_stop_job_command
import rq.exceptions
from rq.job import Callback, Job, JobStatus
from rq.repeat import Repeat

from wp1 import constants
from wp1 import custom_tables
from wp1.environment import Environment
import wp1.logic.builder as logic_builder
import wp1.logic.project as logic_project
import wp1.logic.rating as logic_rating
from wp1.models.wp10.zim_schedule import ZimSchedule
from wp1.wiki_db import connect as wiki_connect
from wp1 import logs
from wp1 import npp
from wp1 import tables
from wp1.timestamp import utcnow
from wp1.config import get_settings

logger = logging.getLogger(__name__)


def _get_queues(redis, manual=False):
    prefix = "manual-" if manual else ""

    update_q = Queue("%supdate" % prefix, connection=redis)
    upload_q = Queue("%supload" % prefix, connection=redis)

    return update_q, upload_q


def _get_materializer_queue(redis):
    return Queue("materializer", connection=redis)


def _get_zimfile_scheduling_queue(redis):
    return Queue("zimfile-scheduling", connection=redis)


def _get_assessment_cache_queue(redis):
    return Queue("assessment-cache", connection=redis)


def enqueue_assessment_cache_warming(redis: Redis):
    """Enqueue a one-off assessment-cache warming job to run immediately.

    Called on container boot (see scripts/wp1/warm-assessment-cache.py) so that a fresh
    deploy or a Redis restart seeds the cache right away instead of leaving the
    slow query to run inline on the first web request until the next scheduled
    (noon UTC, see cron_config.py) run.
    """
    queue = _get_assessment_cache_queue(redis)
    return queue.enqueue(
        logic_rating.update_assessment_cache,
        # Matches the scheduled job: the query takes minutes, so override RQ's
        # 180s default timeout with the repo-wide job timeout.
        job_timeout=constants.JOB_TIMEOUT,
    )


def enqueue_all_projects(redis, wp10db):
    update_q, upload_q = _get_queues(redis)

    if update_q.count > 0 or upload_q.count > 0:
        logger.error("Queues are not empty. Refusing to add more work.")
        return

    # Enqueue all regular WikiProjects as queried from the Wiki DB
    wikidb = wiki_connect()
    try:
        for project_name in logic_project.project_names_to_update(wikidb):
            enqueue_project(project_name, update_q, upload_q)
    finally:
        wikidb.close()

    # Enqueue all active custom tables, as found in the WP10 DB
    for custom_name in custom_tables.all_custom_table_names(wp10db):
        enqueue_custom_table(redis, custom_name)


def enqueue_multiple_projects(redis, project_names):
    update_q, upload_q = _get_queues(redis)

    for project_name in project_names:
        enqueue_project(project_name, update_q, upload_q)


def enqueue_single_project(redis, project_name, manual=False):
    update_q, upload_q = _get_queues(redis, manual=manual)

    if manual:
        logic_project.clear_project_progress(redis, project_name)

    enqueue_project(
        project_name, update_q, upload_q, redis=redis, track_progress=manual
    )


def enqueue_custom_table(redis, custom_name):
    _, upload_q = _get_queues(redis)

    upload_q.enqueue(
        custom_tables.upload_custom_table_by_name,
        custom_name,
        job_timeout=constants.JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )


def _manual_key(project_name):
    return b"manual_update_time:%s" % project_name


def _update_job_status_key(project_name):
    return b"update_job_status:%s" % project_name


def next_update_time(redis, project_name):
    key = _manual_key(project_name)
    ts = redis.get(key)
    if ts is not None:
        ts = ts.decode("utf-8")
    return ts


def mark_project_manual_update_time(redis, project_name):
    key = _manual_key(project_name)
    ts = (utcnow() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M UTC")
    redis.setex(key, timedelta(hours=1), value=ts)
    return ts


def get_project_queue_status(redis, project_name):
    key = _update_job_status_key(project_name)
    job_id = redis.hmget(key, "job_id")

    if not job_id or not job_id[0]:
        logger.info("No redis data for key: %s", key)
        return None

    job_id = job_id[0].decode("utf-8")
    try:
        job = Job.fetch(job_id, connection=redis)
    except rq.exceptions.NoSuchJobError:
        logger.info("No such job with id: %s", job_id)
        return None

    status = job.get_status()
    if status == "finished":
        return {"status": status, "ended_at": job.ended_at}
    return {"status": status}


def set_project_update_job_id(redis, project_name, job_id):
    if redis is None:
        logger.error("Attempt to track progress without specifying a Redis instance")
        return

    key = _update_job_status_key(project_name)
    redis.hset(key, mapping={"job_id": job_id})


def enqueue_project(project_name, update_q, upload_q, redis=None, track_progress=False):
    logger.info("Enqueuing update %s", project_name)
    update_job = update_q.enqueue(
        logic_project.update_project_by_name,
        project_name,
        track_progress=track_progress,
        job_timeout=constants.JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )
    set_project_update_job_id(redis, project_name, update_job.id)
    if get_settings().ENV == Environment.PRODUCTION:
        logger.info("Enqueuing upload (dependent) %s", project_name)
        upload_q.enqueue(
            tables.upload_project_table,
            project_name,
            depends_on=update_job,
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )
        logger.info("Enqueuing log upload (dependent) %s", project_name)
        upload_q.enqueue(
            logs.update_log_page_for_project,
            project_name,
            depends_on=update_job,
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )
        logger.info("Enqueuing NPP upload (dependent) %s", project_name)
        upload_q.enqueue(
            npp.upload_project_npp_table,
            project_name,
            depends_on=update_job,
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )
    else:
        logger.warning(
            "Skipping enqueuing the upload job because environment is " "not PRODUCTION"
        )


def enqueue_materialize(redis, builder_cls, builder, content_type):
    materialize_q = _get_materializer_queue(redis)
    materialize_q.enqueue(
        logic_builder.materialize_builder,
        builder_cls,
        builder,
        content_type,
        job_timeout=constants.JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )


def schedule_recurring_zimfarm_task(
    redis: Redis, args, scheduled_time, interval_seconds, repeat_count
):
    """
    Schedule a recurring zimfarm task, first running at scheduled_time and then
    repeating repeat_count more times, interval_seconds apart. The same job
    (and job id) is re-scheduled for each repetition, so the returned job's id
    stays valid for cancellation for the lifetime of the schedule.

    Note that unlike rq-scheduler, RQ's Repeat only re-schedules a job after it
    completes *successfully*: a failed run ends the remaining repetitions, and
    the user is emailed about it.
    """
    queue = _get_zimfile_scheduling_queue(redis)

    # Repeat(times=0) is rejected by RQ; a single run is just a plain
    # scheduled job.
    repeat = None
    if repeat_count > 0:
        repeat = Repeat(times=repeat_count, interval=interval_seconds)

    return queue.enqueue_at(
        scheduled_time,
        logic_builder.request_scheduled_zim_file_for_builder,
        args=args,
        repeat=repeat,
        # Imported by name, wp1.web.emails imports this module.
        on_failure=Callback("wp1.web.emails.respond_to_scheduled_zim_job_failed"),
        job_timeout=constants.JOB_TIMEOUT,
        failure_ttl=constants.JOB_FAILURE_TTL,
    )


def cancel_scheduled_job(redis: Redis, job_id: str):
    """
    Cancel a scheduled RQ job by its job ID.

    Returns True when the job is cancelled or is already gone/finished (there
    is nothing left to cancel), False on an unexpected error.
    """
    if isinstance(job_id, bytes):
        job_id = job_id.decode("utf-8")

    try:
        job = Job.fetch(job_id, connection=redis)
    except rq.exceptions.NoSuchJobError:
        logger.info("Scheduled job %s no longer exists, nothing to cancel", job_id)
        return True
    except Exception as e:
        logger.warning("Failed to fetch scheduled job %s: %s", job_id, str(e))
        return False

    try:
        if job.get_status() == JobStatus.STARTED:
            # cancel() on an executing job doesn't stop the run, and the
            # worker would still schedule the next repetition when it
            # completes (Repeat only checks repeats_left). Stop the run
            # instead: stopped jobs take the failure path, which never
            # repeats.
            send_stop_job_command(redis, job_id)
            logger.info("Stopped executing scheduled job: %s", job_id)
        else:
            job.cancel()
            logger.info("Successfully cancelled scheduled job: %s", job_id)
        return True
    except rq.exceptions.InvalidJobOperation:
        # Already cancelled, or it finished between the status check and the
        # stop command; either way there is nothing left to cancel.
        logger.info("Scheduled job %s already finished or cancelled", job_id)
        return True
    except Exception as e:
        logger.warning("Failed to cancel scheduled job %s: %s", job_id, str(e))
        return False
