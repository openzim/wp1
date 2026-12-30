from __future__ import annotations

import importlib
import json
import logging
import time
from typing import TYPE_CHECKING, Any

import attr
from dateutil.relativedelta import relativedelta
from kiwixstorage import KiwixStorage
from pymysql.connections import Connection
from redis import Redis
from redis.exceptions import RedisError
from rq import Retry, get_current_job
import wp1.logic.selection as logic_selection
import wp1.logic.sites as logic_sites
import wp1.logic.util as logic_util
import wp1.logic.zim_files as logic_zim_tasks
import wp1.logic.zim_schedules as logic_zim_schedules
from wp1 import app_logging, queues, zimfarm
from wp1.constants import (
    CONTENT_TYPE_TO_EXT,
    EXT_TO_CONTENT_TYPE,
    SCHEDULED_SELECTION_MAX_RETRIES,
    SCHEDULED_SELECTION_RETRY_INTERVAL,
    TS_FORMAT_WP10,
)
from wp1.config import get_settings
from wp1.environment import Environment
from wp1.exceptions import (
    BuilderDeleteConfirmationError,
    ObjectNotFoundError,
    UserNotAuthorizedError,
    Wp1SelectionError,
    ZimFarmError,
)
from wp1.models.wp10.builder import Builder
from wp1.models.wp10.selection import Selection
from wp1.models.wp10.zim_file import ZimTask
from wp1.models.wp10.zim_schedule import ZimSchedule
from wp1.redis_db import connect as redis_connect
from wp1.storage import connect_storage
from wp1.timestamp import utcnow
from wp1.wp10_db import connect as wp10_connect

# to not face any circular import errors
if TYPE_CHECKING:
    from wp1.selection.abstract_builder import AbstractBuilder

logger = logging.getLogger(__name__)

META_BUILDER_MODELS = {"wp1.selection.models.combinator"}

# How a referenced builder's broken TSV selection is described to users, both
# when a Combinator build hits it (wp1.selection.meta_builder) and when the
# failure is derived at read time for display.
REFERENCE_FAILURE_INFO = {
    "FAILED": {
        "code": "REFERENCED_SELECTION_FAILED",
        "reason": "latest selection failed",
        "action": "Open this list, fix the failed selection, then update this Combinator.",
    },
    "CAN_RETRY": {
        "code": "REFERENCED_SELECTION_RETRYABLE_FAILURE",
        "reason": "latest selection failed but can be retried",
        "action": "Open this list and retry it, then retry this Combinator.",
    },
}


def builder_label_by_id(wp10db: Connection, builder_id: str | bytes) -> str:
    try:
        builder = get_builder(wp10db, builder_id)
    except ObjectNotFoundError:
        return logic_util.as_text(builder_id)
    return builder.label


def is_meta_builder(builder: Builder) -> bool:
    return builder.model in META_BUILDER_MODELS


def _assert_builder_owner(builder: Builder, user_id: str | bytes | int) -> None:
    user_id_str = logic_util.as_text(user_id)
    if builder.user_id == user_id_str:
        return

    msg = "User %s is not authorized to access builder %s" % (
        user_id_str,
        builder.id,
    )
    logger.warning(msg)
    raise UserNotAuthorizedError(msg)


def _group_builder_ids(params: dict[str, Any], group_name: str) -> list[str]:
    group = params.get(group_name)
    if not isinstance(group, dict):
        return []

    builders = group.get("builders", [])
    if not isinstance(builders, list):
        return []

    return [builder_id for builder_id in builders if isinstance(builder_id, str)]


def _parse_builder_params(raw_params: bytes | None) -> dict[str, Any] | None:
    try:
        params = json.loads(raw_params or b"{}")
    except json.decoder.JSONDecodeError:
        return None
    if not isinstance(params, dict):
        return None
    return params


def _referenced_builder_ids(params: dict[str, Any]) -> list[str]:
    """All builder ids referenced by meta-builder params, include and exclude."""
    ids = _group_builder_ids(params, "include") + _group_builder_ids(params, "exclude")
    return list(dict.fromkeys(ids))


def _remove_builder_reference_from_params(
    params: dict[str, Any], target_builder_id: str
) -> tuple[dict[str, Any], bool]:
    changed = False
    for group_name in ("include", "exclude"):
        group = params.get(group_name)
        if not isinstance(group, dict):
            continue

        builders = group.get("builders", [])
        if not isinstance(builders, list):
            continue

        filtered_builders = [
            builder_id for builder_id in builders if builder_id != target_builder_id
        ]
        if filtered_builders != builders:
            group["builders"] = filtered_builders
            changed = True

    return params, changed


def _combinator_reference_record(
    combinator: Builder, target_builder_id: str
) -> dict[str, Any] | None:
    params = _parse_builder_params(combinator.b_params)
    if params is None:
        logger.warning("Could not parse params for builder id=%s", combinator.id)
        return None

    include_builders = _group_builder_ids(params, "include")
    exclude_builders = _group_builder_ids(params, "exclude")

    referenced_in = []
    if target_builder_id in include_builders:
        referenced_in.append("include")
    if target_builder_id in exclude_builders:
        referenced_in.append("exclude")

    if not referenced_in:
        return None

    remaining_include_builders = [
        builder_id for builder_id in include_builders if builder_id != target_builder_id
    ]
    return {
        "builder": combinator,
        "params": params,
        "id": combinator.id,
        "name": combinator.name,
        "project": combinator.project,
        "referenced_in": referenced_in,
        "remaining_include_builder_count": len(remaining_include_builders),
        "will_be_auto_deleted": len(remaining_include_builders) == 0,
    }


def _find_referencing_combinators(
    wp10db: Connection, user_id: str | bytes | int, builder_id: str | bytes
) -> list[dict[str, Any]]:
    target_builder_id = logic_util.as_text(builder_id)
    user_id_str = logic_util.as_text(user_id)

    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT * FROM builders
           WHERE b_user_id = %s AND b_model = %s
        """,
            (user_id_str, "wp1.selection.models.combinator"),
        )
        combinators = [Builder(**row) for row in cursor.fetchall()]

    records = []
    for combinator in combinators:
        if combinator.id == target_builder_id:
            continue
        record = _combinator_reference_record(combinator, target_builder_id)
        if record is not None:
            records.append(record)
    return records


def get_builder_delete_impact(
    wp10db: Connection, user_id: str | bytes | int, builder_id: str | bytes
) -> dict[str, Any]:
    builder = get_builder(wp10db, builder_id)
    _assert_builder_owner(builder, user_id)

    return {
        "builder": {
            "id": builder.id,
            "name": builder.name,
            "project": builder.project,
            "model": builder.model,
        },
        "affected_combinators": [
            {
                "id": record["id"],
                "name": record["name"],
                "project": record["project"],
                "referenced_in": record["referenced_in"],
                "remaining_include_builder_count": record[
                    "remaining_include_builder_count"
                ],
                "will_be_auto_deleted": record["will_be_auto_deleted"],
            }
            for record in _find_referencing_combinators(wp10db, user_id, builder.id)
        ],
    }


def get_builder_module_class(model: str) -> type[AbstractBuilder]:
    """Dynamically imports the builder module and returns the Builder class."""
    builder_module = importlib.import_module(model)
    builder_cls = getattr(builder_module, "Builder")
    if builder_cls is None:
        logger.warning("Could not find model: %s", model)
        raise ImportError(f"Builder class not found in module {model}")
    return builder_cls


def create_or_update_builder(
    wp10db: Connection,
    name: bytes,
    user_id: bytes,
    project: bytes,
    params: dict[str, Any],
    model: bytes,
    builder_id: str | bytes | None = None,
) -> str | bytes:
    params_encoded = json.dumps(params).encode("utf-8")
    builder = Builder(
        b_name=name,
        b_user_id=user_id,
        b_model=model,
        b_project=project,
        b_params=params_encoded,
    )
    builder.set_updated_at_now()
    if builder_id is None:
        builder.set_created_at_now()
        return insert_builder(wp10db, builder)

    if isinstance(builder_id, bytes):
        builder.b_id = builder_id
    elif isinstance(builder_id, str):
        builder.b_id = builder_id.encode("utf-8")
    else:
        builder.b_id = str(builder_id).encode("utf-8")

    # Raises ObjectNotFoundError if the builder doesn't exist and
    # UserNotAuthorizedError if it belongs to another user, so callers can
    # distinguish a 404 from a 403. See issue #502.
    existing = get_builder(wp10db, builder.b_id)
    _assert_builder_owner(existing, user_id)

    update_builder(wp10db, builder)
    return builder_id


def insert_builder(wp10db: Connection, builder: Builder) -> bytes:
    builder.set_id()
    assert builder.b_id is not None
    with wp10db.cursor() as cursor:
        cursor.execute(
            """INSERT INTO builders
             (b_id, b_name, b_user_id, b_project, b_dbname, b_params, b_model,
              b_created_at, b_updated_at)
           VALUES
             (%(b_id)s, %(b_name)s, %(b_user_id)s, %(b_project)s, %(b_dbname)s,
              %(b_params)s, %(b_model)s, %(b_created_at)s,
              %(b_updated_at)s)
        """,
            attr.asdict(builder),
        )
    wp10db.commit()
    return builder.b_id


def update_current_version(wp10db: Connection, builder: Builder, version: int) -> bool:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """UPDATE builders
           SET b_current_version=%(version)s
           WHERE b_id = %(b_id)s AND b_user_id = %(b_user_id)s
        """,
            {"version": version, "b_id": builder.b_id, "b_user_id": builder.b_user_id},
        )
        rowcount = cursor.rowcount
    wp10db.commit()
    return rowcount > 0


def update_builder(wp10db: Connection, builder: Builder) -> bool:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """UPDATE builders
          SET b_name = %(b_name)s, b_project = %(b_project)s, b_params = %(b_params)s,
              b_model = %(b_model)s, b_updated_at = %(b_updated_at)s
          WHERE b_id = %(b_id)s AND b_user_id = %(b_user_id)s
        """,
            attr.asdict(builder),
        )
        rowcount = cursor.rowcount
    wp10db.commit()
    return rowcount > 0


def _update_builder_params(
    wp10db: Connection, builder: Builder, params: dict[str, Any]
) -> bool:
    builder.b_params = json.dumps(params).encode("utf-8")
    builder.set_updated_at_now()
    with wp10db.cursor() as cursor:
        cursor.execute(
            """UPDATE builders
           SET b_params = %s, b_updated_at = %s
           WHERE b_id = %s AND b_user_id = %s
        """,
            (builder.b_params, builder.b_updated_at, builder.b_id, builder.b_user_id),
        )
        rowcount = cursor.rowcount
    wp10db.commit()
    return rowcount > 0


def _enqueue_combinator_rebuilds(redis: Redis, combinators: list[Builder]) -> list[str]:
    combinator_cls = None
    enqueued_combinator_ids = []
    for combinator in combinators:
        if combinator_cls is None:
            combinator_cls = get_builder_module_class(combinator.model)
        queues.enqueue_materialize(
            redis, combinator_cls, combinator, "text/tab-separated-values"
        )
        enqueued_combinator_ids.append(combinator.id)

    return enqueued_combinator_ids


def _rebuild_referencing_combinators(
    redis: Redis, wp10db: Connection, builder: Builder
) -> list[str]:
    referencing_records = _find_referencing_combinators(
        wp10db, builder.user_id, builder.id
    )

    enqueued_combinator_ids = []
    with wp10db.cursor() as cursor:
        for record in referencing_records:
            combinator = record["builder"]
            try:
                enqueued_combinator_ids.extend(
                    _enqueue_combinator_rebuilds(redis, [combinator])
                )
            except RedisError:
                logger.exception(
                    "Could not enqueue dependent Combinator rebuild for builder id=%s",
                    combinator.b_id,
                )
                continue

            # The list UI treats builders newer than their latest selection as pending.
            cursor.execute(
                """UPDATE builders
               SET b_updated_at = %s
               WHERE b_id = %s AND b_user_id = %s
            """,
                (
                    time.strftime(TS_FORMAT_WP10, time.gmtime()).encode("utf-8"),
                    combinator.b_id,
                    combinator.b_user_id,
                ),
            )
    wp10db.commit()

    return enqueued_combinator_ids


def _combine_delete_status(aggregate: dict[str, Any], current: dict[str, bool]) -> None:
    for key in (
        "db_delete_success",
        "s3_delete_success",
        "zimfarm_delete_success",
        "rq_cancel_success",
    ):
        aggregate[key] = aggregate[key] and current[key]


def _delete_builder_and_assets(
    wp10db: Connection,
    redis: Redis,
    user_id: str | bytes | int,
    builder_id: str | bytes,
) -> dict[str, bool]:
    if not isinstance(builder_id, bytes):
        builder_id = str(builder_id).encode("utf-8")

    # Fail fast if the Builder doesn't even exist
    builder = get_builder(wp10db, builder_id)
    _assert_builder_owner(builder, user_id)
    user_id_str = logic_util.as_text(user_id)

    # Try to delete the zimfarm schedule first (before deleting from DB)
    zimfarm_delete_success = True
    try:
        zimfarm.delete_zimfarm_schedule_by_builder_id(redis, builder_id)
    except Exception as e:
        logger.warning(
            "Failed to delete zimfarm schedule for builder_id=%s: %s",
            builder_id.decode("utf-8"),
            str(e),
        )
        zimfarm_delete_success = False

    rq_cancel_success = True
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT s_rq_job_id FROM zim_schedules
         WHERE s_builder_id = %s AND s_rq_job_id IS NOT NULL""",
            (builder_id,),
        )
        rows = cursor.fetchall()

        # Cancel all scheduled RQ jobs for this builder if any exist
        for row in rows:
            job_id = row["s_rq_job_id"]
            try:
                success = queues.cancel_scheduled_job(redis, job_id.decode("utf-8"))
                if not success:
                    rq_cancel_success = False
            except Exception as e:
                logger.warning(
                    "Failed to cancel RQ job %s: %s", job_id.decode("utf-8"), str(e)
                )
                rq_cancel_success = False

        cursor.execute(
            """SELECT s.s_object_key as object_key FROM selections AS s
           JOIN builders AS b ON b.b_id = s.s_builder_id
           WHERE b.b_user_id = %s AND b.b_id = %s
             AND s.s_object_key IS NOT NULL
        """,
            (user_id_str, builder_id),
        )
        keys_to_delete = [d["object_key"] for d in cursor.fetchall()]
        cursor.execute(
            """DELETE b, s, z, zs FROM builders AS b
           LEFT JOIN selections AS s ON s.s_builder_id = b.b_id
           LEFT JOIN zim_tasks AS z ON z.z_selection_id = s.s_id
           LEFT JOIN zim_schedules AS zs ON zs.s_builder_id = b.b_id
           WHERE b.b_user_id = %s AND b.b_id = %s
        """,
            (user_id_str, builder_id),
        )
        rowcount = cursor.rowcount

    # Delete the object keys from the s3-like backend
    s3_success = logic_selection.delete_keys_from_storage(keys_to_delete)

    wp10db.commit()
    return {
        "db_delete_success": rowcount > 0,
        "s3_delete_success": s3_success,
        "zimfarm_delete_success": zimfarm_delete_success,
        "rq_cancel_success": rq_cancel_success,
    }


def delete_builder(
    wp10db: Connection,
    user_id: str | bytes | int,
    builder_id: str | bytes,
    delete_combinator_ids: list[str] | None = None,
    confirm_builder_name: str | None = None,
) -> dict[str, Any]:
    if not isinstance(builder_id, bytes):
        builder_id = str(builder_id).encode("utf-8")
    builder = get_builder(wp10db, builder_id)
    _assert_builder_owner(builder, user_id)

    if confirm_builder_name is not None and confirm_builder_name != builder.name:
        raise BuilderDeleteConfirmationError("Builder name confirmation did not match")

    redis = redis_connect()

    selected_combinator_ids = {
        logic_util.as_text(combinator_id)
        for combinator_id in (delete_combinator_ids or [])
    }
    referencing_records = _find_referencing_combinators(wp10db, user_id, builder.id)

    selected_delete_records = []
    auto_delete_records = []
    kept_records = []
    for record in referencing_records:
        if record["id"] in selected_combinator_ids:
            selected_delete_records.append(record)
        elif record["will_be_auto_deleted"]:
            auto_delete_records.append(record)
        else:
            kept_records.append(record)

    status: dict[str, Any] = {
        "db_delete_success": True,
        "s3_delete_success": True,
        "zimfarm_delete_success": True,
        "rq_cancel_success": True,
    }
    for record in selected_delete_records + auto_delete_records:
        _combine_delete_status(
            status, _delete_builder_and_assets(wp10db, redis, user_id, record["id"])
        )

    _combine_delete_status(
        status, _delete_builder_and_assets(wp10db, redis, user_id, builder_id)
    )

    updated_combinators = []
    for record in kept_records:
        params, changed = _remove_builder_reference_from_params(
            record["params"], builder.id
        )
        if changed and _update_builder_params(wp10db, record["builder"], params):
            updated_combinators.append(record["builder"])

    updated_combinator_ids = _enqueue_combinator_rebuilds(redis, updated_combinators)

    status.update(
        {
            "deleted_combinator_ids": [
                record["id"] for record in selected_delete_records
            ],
            "auto_deleted_combinator_ids": [
                record["id"] for record in auto_delete_records
            ],
            "updated_combinator_ids": updated_combinator_ids,
        }
    )
    return status


def get_builder(wp10db: Connection, id_: str | bytes) -> Builder:
    with wp10db.cursor() as cursor:
        cursor.execute("SELECT * FROM builders WHERE b_id = %s", id_)
        db_builder = cursor.fetchone()
        if db_builder is None:
            raise ObjectNotFoundError(
                "No builder with id=%s"
                % (id_.decode("utf-8") if isinstance(id_, bytes) else id_)
            )
        return Builder(**db_builder)


def _refresh_builder_dbname(redis: Redis, wp10db: Connection, builder: Builder) -> None:
    """Resolves and persists the dbname for the builder's project, if needed.

    The dbname (eg 'enwiki') is looked up in the redis-cached sitematrix. Any
    failure to resolve it is logged and ignored, so that materialization can
    proceed without it.
    """
    try:
        dbname = logic_sites.dbname_for_project(
            redis, builder.b_project.decode("utf-8")
        )
    except logic_sites.FETCH_ERRORS:
        logger.exception("Could not resolve dbname for project=%s", builder.b_project)
        return
    if dbname is None:
        logger.warning("No dbname found for project=%s", builder.b_project)
        return
    encoded = dbname.encode("utf-8")
    if encoded == builder.b_dbname:
        return
    builder.b_dbname = encoded
    with wp10db.cursor() as cursor:
        cursor.execute(
            "UPDATE builders SET b_dbname = %(b_dbname)s WHERE b_id = %(b_id)s",
            {"b_dbname": builder.b_dbname, "b_id": builder.b_id},
        )
    wp10db.commit()


def materialize_builder(
    builder_cls: type[AbstractBuilder],
    builder: Builder,
    content_type: str,
    s3: KiwixStorage | None = None,
    redis: Redis | None = None,
    wp10db: Connection | None = None,
) -> None:
    """
    Materializes a builder selection using the given builder class and content type.
    This is intended to be used by worker processes.
    """
    should_close = False
    if wp10db is None:
        wp10db = wp10_connect()
        should_close = True
    if redis is None:
        redis = redis_connect()
    if s3 is None:
        s3 = connect_storage()
    app_logging.configure_logging()

    if builder.b_id is None:
        raise ValueError("Cannot materialize builder without b_id")

    _refresh_builder_dbname(redis, wp10db, builder)
    try:
        materializer = builder_cls()
        next_version = logic_selection.get_next_version(
            wp10db, builder.b_id, content_type
        )
        logger.info(
            "Materializing builder id=%s, content_type=%s with class=%s",
            builder.b_id,
            content_type,
            materializer.__class__.__name__,
        )
        materializer.materialize(s3, wp10db, builder, content_type, next_version)
        update_current_version(wp10db, builder, next_version)
        updated = maybe_update_selection_zim_version(wp10db, builder, next_version)
        if not updated:
            # The ZIM file was not updated, which means there's an existing ZIM
            # that's ready that needs to be replaced. Schedule the ZIM file to
            # be automatically created. We don't need to do this if the ZIM
            # version was updated, because that indicates that the ZIM file
            # was never requested or errored and should remain in that state.
            auto_handle_zim_generation(redis, wp10db, builder.b_id)
        if content_type == "text/tab-separated-values" and not is_meta_builder(builder):
            _rebuild_referencing_combinators(redis, wp10db, builder)
    finally:
        if should_close:
            wp10db.close()


def maybe_update_selection_zim_version(
    wp10db: Connection, builder: Builder, selection_version: int
) -> bool:
    if builder.b_id is None:
        raise ValueError("Cannot check ZIM version for builder without b_id")
    current_zim = latest_zim_file_for(wp10db, builder.b_id)
    if current_zim is not None and current_zim.z_status == b"FILE_READY":
        # There is an existing ZIM that's ready. Leave it for now and
        # the version will get updated when the new ZIM is uploaded.
        return False

    with wp10db.cursor() as cursor:
        cursor.execute(
            "UPDATE builders b SET b.b_selection_zim_version = %s " "WHERE b.b_id = %s",
            (selection_version, builder.b_id),
        )
    wp10db.commit()
    return True


def auto_handle_zim_generation(
    redis: Redis, wp10db: Connection, builder_id: bytes
) -> None:
    # First, cancel any pending auto-scheduled tasks.
    for task_id in pending_zim_tasks_for(wp10db, builder_id):
        try:
            zimfarm.cancel_zim_by_task_id(redis, task_id)
            logic_selection.update_zimfarm_task(wp10db, task_id, "CANCELLED")
        except ZimFarmError:
            logger.exception("Could not cancel task_id=%s", task_id)

    zim_file = latest_zim_file_for(wp10db, builder_id)
    if zim_file is None:
        logger.warning("No ZIM file found for builder_id=%s", builder_id)
        return

    zim_schedule = logic_zim_schedules.get_zim_schedule_by_zim_file_id(
        wp10db, zim_file.z_id
    )
    if zim_schedule is None:
        logger.warning("No ZIM schedule found for zim_file z_id=%s", zim_file.z_id)
        return

    title = (
        zim_schedule.s_title.decode("utf-8")
        if isinstance(zim_schedule.s_title, bytes)
        else zim_schedule.s_title
    )
    description = (
        zim_schedule.s_description.decode("utf-8")
        if isinstance(zim_schedule.s_description, bytes)
        else zim_schedule.s_description
    )
    long_description = (
        zim_schedule.s_long_description.decode("utf-8")
        if isinstance(zim_schedule.s_long_description, bytes)
        else zim_schedule.s_long_description
    )
    flavour = (
        zim_schedule.s_flavour.decode("utf-8")
        if isinstance(zim_schedule.s_flavour, bytes)
        else zim_schedule.s_flavour
    )
    handle_zim_generation(
        redis,
        wp10db,
        builder_id,
        title=title,
        description=description,
        long_description=long_description,
        flavour=flavour,
    )


def pending_zim_tasks_for(wp10db: Connection, builder_id: bytes) -> list[str]:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT z.z_task_id FROM zim_tasks z
           JOIN selections s
             ON s.s_id = z.z_selection_id
           JOIN builders b
             ON b.b_id = s.s_builder_id
           WHERE b.b_id = %s AND z.z_status = 'REQUESTED'
    """,
            (builder_id,),
        )
        data = cursor.fetchall()
        if data is None:
            return []
        else:
            return [d["z_task_id"].decode("utf-8") for d in data]


def update_version_for_finished_zim(wp10db: Connection, task_id: str | bytes) -> None:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """UPDATE builders b
           LEFT JOIN selections s
             ON s.s_builder_id = b.b_id
           LEFT JOIN zim_tasks z
             ON z.z_selection_id = s.s_id
           SET b.b_selection_zim_version = s.s_version
           WHERE z.z_task_id = %s""",
            (task_id,),
        )
    wp10db.commit()


def latest_url_for(builder_id: str, content_type: str) -> str | None:
    """Returns the redirect URL for the latest selection for a builder.

    This is the URL on this API server that redirects to S3-storage.
    This is used for URLs that are returned to the client.
    """
    ext = CONTENT_TYPE_TO_EXT.get(content_type)
    if ext is None:
        logger.warning(
            "Attempt to get latest selection URL with unrecognized content type: %r",
            content_type,
        )
        return None
    server_url = get_settings().CLIENT_API_URL
    if server_url is None:
        logger.warning("Could not determine server API URL. Check configuration.")
        return None
    return "%s/v1/builders/%s/selection/latest.%s" % (server_url, builder_id, ext)


def latest_zimfarm_url_for(builder_id: str, content_type: str) -> str | None:
    """The redirect URL for the latest selection for a builder.

    This differs from latest_url_for in that it provides URLs that can be
    used by Zimfarm, primarily in Development, where the Zimfarm is running in
    a docker compose graph.
    """
    ext = CONTENT_TYPE_TO_EXT.get(content_type)
    if ext is None:
        logger.warning(
            "Attempt to get latest selection URL with unrecognized content type: %r",
            content_type,
        )
        return None
    server_url = get_settings().CLIENT_BACKEND_URL
    if server_url is None:
        logger.warning(
            "Could not determine server backend URL for Zimfarm. Check configuration."
        )
        return None
    return "%s/v1/builders/%s/selection/zimfarm/latest.%s" % (
        server_url,
        builder_id,
        ext,
    )


def local_url_for_latest_zim(builder_id: str) -> str | None:
    """Returns the redirect URL for the latest ZIM file for a builder."""
    server_url = get_settings().CLIENT_API_URL
    if server_url is None:
        logger.warning("Could not determine server API URL. Check configuration.")
        return None
    return "%s/v1/builders/%s/zim/latest" % (server_url, builder_id)


def latest_selection_for(
    wp10db: Connection, builder_id: str | bytes, content_type: str
) -> Selection | None:
    """Returns the latest Selection with the given content type for a builder."""
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT s.*
           FROM selections AS s JOIN builders as b
             ON s.s_builder_id = b.b_id
             AND s.s_version = b.b_current_version
           WHERE s.s_content_type = %s AND b.b_id = %s
        """,
            (content_type, builder_id),
        )
        db_selection = cursor.fetchone()
    if db_selection is None:
        logger.warning(
            "Could not find latest selection for builder id=%s, content_type=%s",
            builder_id,
            content_type,
        )
        return None

    return Selection(**db_selection)


def latest_selection_url(
    wp10db: Connection,
    builder_id: str | bytes,
    ext: str,
    zimfarm_s3: bool = False,
) -> str | None:
    """Returns the raw S3-like storage URL for the latest selection for the given builder.

    This is in contrast with latest_url_for, which returns the redirect URL on this API
    server for a selection. This function is used when resolving the redirect, to return
    the actual URL.
    """
    content_type = EXT_TO_CONTENT_TYPE.get(ext)
    if content_type is None:
        logger.warning(
            "Attempt to get latest selection with unrecognized extension: %r", ext
        )
        return None

    selection = latest_selection_for(wp10db, builder_id, content_type)
    if selection is None:
        return None

    if selection.s_object_key is None:
        logger.warning("Object key for selection was None, builder id=%s", builder_id)
        return None

    # If the request is coming from the Zimfarm, use a different S3 URL.
    # This is only necessary in development, where the Zimfarm and the
    # S3 server (Minio) are both running in a docker compose graph.
    # In production, the keys 's3' and 'backend_s3' should be the same.
    s3_public_url = None
    if zimfarm_s3:
        s3_public_url = get_settings().CLIENT_BACKEND_S3_URL
    return logic_selection.url_for(selection.s_object_key, s3_public_url=s3_public_url)


def latest_zim_file_for(wp10db: Connection, builder_id: str | bytes) -> ZimTask | None:
    """Returns the ZIM file that matches the ZIM version of the Builder."""
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT z.* FROM zim_tasks z
           INNER JOIN selections s
             ON s.s_id = z.z_selection_id
           INNER JOIN builders b
             ON b.b_selection_zim_version = s.s_version
             AND b.b_id = s.s_builder_id
           WHERE b.b_id = %s
        """,
            (builder_id,),
        )
        db_zim = cursor.fetchone()
        if db_zim is None:
            return None
        return ZimTask(**db_zim)


def zim_file_for_latest_selection(
    wp10db: Connection, builder_id: str | bytes
) -> ZimTask | None:
    """Returns the ZIM file of the latest Selection for a Builder."""
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT z.* FROM zim_tasks z
           INNER JOIN selections s
             ON s.s_id = z.z_selection_id
           INNER JOIN builders b
             ON b.b_current_version = s.s_version
             AND b.b_id = s.s_builder_id
           WHERE b.b_id = %s
        """,
            (builder_id,),
        )
        db_zim = cursor.fetchone()
        if db_zim is None:
            return None
        return ZimTask(**db_zim)


def latest_zim_file_url_for(wp10db: Connection, builder_id: str | bytes) -> str | None:
    zim = latest_zim_file_for(wp10db, builder_id)

    if zim is None or zim.z_status != b"FILE_READY":
        logger.warning(
            "Attempt to get ZIM URL before file ready, builder id=%s", builder_id
        )
        return None

    return zimfarm.zim_file_url_for_task_id(zim.z_task_id)


def latest_selections_with_errors(
    wp10db: Connection, builder_id: str | bytes
) -> list[dict[str, Any]]:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT s.s_status, s.s_error_messages, s.s_content_type
           FROM selections AS s JOIN builders as b
             ON s.s_builder_id = b.b_id
             AND s.s_version = b.b_current_version
           WHERE b.b_id = %s AND s.s_status IS NOT NULL AND s.s_status != 'OK'
        """,
            (builder_id,),
        )
        data = cursor.fetchall()

    res = []
    for db_selection in data:
        status = {
            "status": db_selection["s_status"].decode("utf-8"),
            "ext": CONTENT_TYPE_TO_EXT.get(
                db_selection["s_content_type"].decode("utf-8"), "???"
            ),
        }
        if "s_error_messages" in db_selection and db_selection["s_error_messages"]:
            try:
                error_messages = json.loads(
                    db_selection["s_error_messages"].decode("utf-8")
                )
            except json.decoder.JSONDecodeError:
                error_messages = {"error_messages": []}
            status.update(**error_messages)
        res.append(status)

    return res


def failed_reference_errors(
    wp10db: Connection, builder: Builder
) -> list[dict[str, Any]]:
    """Read-time failure info for selections referenced by a meta builder.

    Returns one entry per referenced builder whose latest TSV selection is
    FAILED or CAN_RETRY, in the same shape as
    Wp1MetaBuilderProcessError.to_user_messages().
    """
    if not is_meta_builder(builder):
        return []
    params = _parse_builder_params(builder.b_params)
    if params is None:
        return []
    reference_ids = _referenced_builder_ids(params)
    if not reference_ids:
        return []

    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT b.b_id, b.b_name, b.b_model, s.s_status
           FROM builders b
           LEFT JOIN selections s
             ON s.s_builder_id = b.b_id
             AND s.s_version = b.b_current_version
             AND s.s_content_type = 'text/tab-separated-values'
           WHERE b.b_id IN ({placeholders})
        """.format(placeholders=", ".join(["%s"] * len(reference_ids))),
            tuple(reference_ids),
        )
        rows = cursor.fetchall()

    rows_by_id = {logic_util.as_text(row["b_id"]): row for row in rows}
    errors = []
    for reference_id in reference_ids:
        row = rows_by_id.get(reference_id)
        if row is None:
            continue
        status = (
            logic_util.as_text(row["s_status"]) if row["s_status"] is not None else None
        )
        info = REFERENCE_FAILURE_INFO.get(status)
        if info is None:
            continue
        label = (
            logic_util.as_text(row["b_name"])
            if row["b_name"] is not None
            else reference_id
        )
        errors.append(
            {
                "builder_id": reference_id,
                "builder_name": label,
                "builder_model": logic_util.as_text(row["b_model"]),
                "message": f"Referenced builder {label} {info['reason']}",
                "status": status,
                **info,
            }
        )
    return errors


def derived_selection_error(
    wp10db: Connection, builder: Builder
) -> dict[str, Any] | None:
    """A synthesized selection error for a meta builder with failed references.

    A Combinator is normally marked errored by its own rebuild after a
    referenced selection fails. If that rebuild never ran (missed enqueue,
    manually restored data), the Combinator's stored selection stays OK while
    its references are broken. This derives the error at read time so the
    Combinator still reports as errored.
    """
    reference_errors = failed_reference_errors(wp10db, builder)
    if not reference_errors:
        return None

    has_fatal = any(error["status"] == "FAILED" for error in reference_errors)
    return {
        "status": "FAILED" if has_fatal else "CAN_RETRY",
        "ext": "tsv",
        "error_messages": [error["message"] for error in reference_errors],
        "referenced_builder_errors": reference_errors,
    }


def request_zim_file_task_for_builder(
    redis: Redis,
    wp10db: Connection,
    builder: Builder,
    zim_schedule_id: bytes,
    *,
    is_scheduled: bool = False,
) -> ZimTask | None:
    """
    Requests a ZIM file from the Zimfarm for the given builder.
    Returns the entire ZimTask object instead of just the z_id.
    """
    if builder.b_id is None:
        raise ValueError("Cannot request ZIM file for builder without b_id")
    task_id = zimfarm.request_zimfarm_task(redis, wp10db, builder)
    selection = latest_selection_for(wp10db, builder.b_id, "text/tab-separated-values")
    if selection is None:
        raise ObjectNotFoundError(
            "No selection found for builder id=%s" % builder.b_id.decode("utf-8")
        )

    is_scheduled_int = int(is_scheduled)
    with wp10db.cursor() as cursor:
        # First, try to update the zim_task for the current selection
        cursor.execute(
            """UPDATE zim_tasks SET
      z_status = 'REQUESTED', z_task_id = %s, z_zim_schedule_id = %s,
      z_is_scheduled = %s, z_requested_at = %s
      WHERE z_selection_id = %s
      """,
            (
                task_id,
                zim_schedule_id,
                is_scheduled_int,
                utcnow().strftime(TS_FORMAT_WP10),
                selection.s_id,
            ),
        )
        rows_updated = cursor.rowcount

        # If no rows were updated this means the selection version might have changed
        # try to update by zim_schedule_id instead (for regenerating failed ZIMs)
        if rows_updated == 0 and zim_schedule_id:
            cursor.execute(
                """UPDATE zim_tasks SET
          z_status = 'REQUESTED', z_task_id = %s, z_selection_id = %s,
          z_is_scheduled = %s, z_requested_at = %s
          WHERE z_zim_schedule_id = %s
          """,
                (
                    task_id,
                    selection.s_id,
                    is_scheduled_int,
                    utcnow().strftime(TS_FORMAT_WP10),
                    zim_schedule_id,
                ),
            )
            rows_updated = cursor.rowcount

        # If still no rows were updated then we need to insert a new zim_task
        if rows_updated == 0:
            cursor.execute(
                """INSERT INTO zim_tasks
          (z_selection_id, z_zim_schedule_id, z_is_scheduled, z_status, z_task_id, z_requested_at)
          VALUES (%s, %s, %s, 'REQUESTED', %s, %s)
          """,
                (
                    selection.s_id,
                    zim_schedule_id,
                    is_scheduled_int,
                    task_id,
                    utcnow().strftime(TS_FORMAT_WP10),
                ),
            )

        # Update b_selection_zim_version to point to the current selection version
        # ensures the download URL lookup finds the correct zim_task with the new task_id
        cursor.execute(
            """UPDATE builders SET b_selection_zim_version = %s WHERE b_id = %s""",
            (selection.s_version, builder.b_id),
        )

        cursor.execute(
            """SELECT * FROM zim_tasks WHERE z_selection_id = %s""", (selection.s_id,)
        )
        row = cursor.fetchone()
        zim_file = ZimTask(**row) if row else None
    wp10db.commit()
    return zim_file


def request_scheduled_zim_file_for_builder(
    builder: Builder, zim_schedule_id: bytes
) -> ZimTask | Retry | None:
    """
    Requests a scheduled ZIM file generation from the Zimfarm for the given builder.
    It will reopen connections and rebuild the selection for the builder.
    This is used for scheduled ZIM file generations.
    """

    # Reconnect to the databases and storage (this is needed for scheduled tasks)
    wp10db = wp10_connect()
    try:
        redis = redis_connect()
        s3 = connect_storage()

        if builder.b_id is None:
            raise ValueError("Cannot request scheduled ZIM for builder without b_id")

        # Rebuild the selection for the builder
        builder = get_builder(wp10db, builder.b_id)
        try:
            builder_cls = get_builder_module_class(builder.b_model.decode("utf-8"))
        except ImportError as e:
            logger.error(f"Failed to load builder module class: {e}")
            raise
        materialize_builder(
            builder_cls, builder, "text/tab-separated-values", s3, redis, wp10db
        )

        job = get_current_job()
        selection = latest_selection_for(
            wp10db, builder.id, "text/tab-separated-values"
        )
        if (
            selection is not None
            and logic_util.as_text(selection.s_status) == "CAN_RETRY"
        ):
            if job is not None and (
                job.number_of_retries is None
                or job.number_of_retries < SCHEDULED_SELECTION_MAX_RETRIES
            ):
                logger.warning(
                    "Selection for builder id=%s can be retried, retrying scheduled job",
                    builder.id,
                )
                return Retry(
                    max=SCHEDULED_SELECTION_MAX_RETRIES,
                    interval=SCHEDULED_SELECTION_RETRY_INTERVAL,
                )
            raise Wp1SelectionError(
                "Selection for builder id=%s still failed after %s retries"
                % (builder.id, SCHEDULED_SELECTION_MAX_RETRIES)
            )
        if job is not None:
            # RQ keeps counting retries across repeats, so each scheduled run starts fresh.
            job.number_of_retries = 0

        if zim_schedule_id is None:
            return None

        task_id = request_zim_file_task_for_builder(
            redis,
            wp10db,
            builder,
            zim_schedule_id=zim_schedule_id,
            is_scheduled=True,
        )

        return task_id
    finally:
        wp10db.close()


def handle_zim_generation(
    redis: Redis,
    wp10db: Connection,
    builder_id: str | bytes,
    title: str | None,
    description: str | None,
    flavour: str | None,
    long_description: str | None = None,
    user_id: str | int | None = None,
    scheduled_repetitions: dict[str, Any] | None = None,
) -> bytes | None:
    """
    Handles the ZIM file generation and scheduling for a builder.
    """

    if isinstance(builder_id, str):
        builder_id = builder_id.encode("utf-8")

    builder = get_builder(wp10db, builder_id)
    if builder is None:
        raise ObjectNotFoundError(
            "Couldd not find builder with id = %s" % builder_id.decode("utf-8")
        )

    if user_id is not None:
        user_id = str(user_id)
        builder_user_id = builder.b_user_id.decode("utf-8")
        if user_id != builder_user_id:
            raise UserNotAuthorizedError(
                "Could not use builder id = %s for user id = %s"
                % (builder_id.decode("utf-8"), user_id)
            )

    zim_schedule = zimfarm.create_or_update_zimfarm_schedule(
        redis, wp10db, builder, title, description, long_description, flavour
    )
    zim_file = request_zim_file_task_for_builder(
        redis, wp10db, builder, zim_schedule.s_id
    )

    # If scheduled_repetitions is set, schedule future ZIM file generations
    if scheduled_repetitions is not None:
        logic_zim_schedules.schedule_future_zimfile_generations(
            redis, wp10db, builder, zim_schedule.s_id, scheduled_repetitions
        )

    return zim_file.z_task_id if zim_file is not None else None


def zim_file_status_for(
    wp10db: Connection, builder_id: str | bytes, *, user_id: str | None = None
) -> dict[str, Any]:
    """Return public build status, with schedule details only for its owner."""
    data: dict[str, Any] = {
        "status": None,
        "error_url": None,
        "is_deleted": None,
        "description": None,
        "long_description": None,
        "flavour": None,
        "active_schedule": None,
    }
    zim_file = zim_file_for_latest_selection(wp10db, builder_id)

    if user_id is not None:
        try:
            builder = get_builder(wp10db, builder_id)
        except ObjectNotFoundError:
            builder = None
        if builder is not None and builder.user_id == str(user_id):
            active_schedule = (
                logic_zim_schedules.find_active_recurring_schedule_for_builder(
                    wp10db, builder_id
                )
            )
            if active_schedule:
                data["active_schedule"] = _format_active_schedule_data(active_schedule)

    if not zim_file:
        return data

    data["status"] = zim_file.z_status.decode("utf-8")
    if zim_file.z_task_id:
        data["error_url"] = zimfarm.task_page_url(zim_file.z_task_id.decode("utf-8"))
    if zim_file.z_updated_at:
        data["is_deleted"] = logic_selection.is_zim_file_deleted(
            logic_util.wp10_timestamp_to_unix(zim_file.z_updated_at)
        )
    zim_schedule = logic_zim_schedules.get_zim_schedule_by_zim_file_id(
        wp10db, zim_file.z_id
    )
    data["title"] = (
        zim_schedule.s_title.decode("utf-8")
        if zim_schedule and isinstance(zim_schedule.s_title, bytes)
        else (zim_schedule.s_title if zim_schedule else None)
    )
    data["description"] = (
        zim_schedule.s_description.decode("utf-8")
        if zim_schedule and isinstance(zim_schedule.s_description, bytes)
        else (zim_schedule.s_description if zim_schedule else None)
    )
    data["long_description"] = (
        zim_schedule.s_long_description.decode("utf-8")
        if zim_schedule and isinstance(zim_schedule.s_long_description, bytes)
        else (zim_schedule.s_long_description if zim_schedule else None)
    )
    data["flavour"] = (
        zim_schedule.s_flavour.decode("utf-8")
        if zim_schedule and isinstance(zim_schedule.s_flavour, bytes)
        else (zim_schedule.s_flavour if zim_schedule else None)
    )

    return data


def _format_active_schedule_data(
    schedule: ZimSchedule,
) -> dict[str, Any]:
    """Format active schedule data for API response."""

    data = {
        "schedule_id": schedule.s_id.decode("utf-8"),
        "interval_months": schedule.s_interval,
        "remaining_generations": schedule.s_remaining_generations,
        "last_updated_at": schedule.s_last_updated_at.decode("utf-8"),
        "email": schedule.s_email.decode("utf-8") if schedule.s_email else None,
    }

    # Calculate next generation date
    if schedule.s_last_updated_at and schedule.s_interval:
        last_updated = schedule.last_updated_at_dt
        next_generation = last_updated + relativedelta(months=schedule.s_interval)
        data["next_generation_date"] = next_generation.strftime("%Y-%m-%d")
    else:
        data["next_generation_date"] = None

    return data


def _get_builder_data(builder: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": builder["b_id"].decode("utf-8"),
        "name": builder["b_name"].decode("utf-8"),
        "project": builder["b_project"].decode("utf-8"),
        "model": builder["b_model"].decode("utf-8"),
        "created_at": logic_util.wp10_timestamp_to_unix(builder["b_created_at"]),
        "updated_at": logic_util.wp10_timestamp_to_unix(builder["b_updated_at"]),
    }


def _get_selection_data(builder: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "s_id": None,
        "s_updated_at": None,
        "s_content_type": None,
        "s_extension": None,
        "s_url": None,
        "s_status": None,
    }

    has_selection = builder["s_id"] is not None
    has_status = builder["s_status"] is not None
    is_ok_status = builder["s_status"] == b"OK"

    if has_selection:
        content_type = builder["s_content_type"].decode("utf-8")
        data["s_id"] = builder["s_id"].decode("utf-8")
        data["s_updated_at"] = logic_util.wp10_timestamp_to_unix(
            builder["s_updated_at"]
        )
        data["s_content_type"] = content_type
        data["s_extension"] = CONTENT_TYPE_TO_EXT.get(content_type, "???")
        if has_status:
            data["s_status"] = builder["s_status"].decode("utf-8")

        if is_ok_status or not has_status:
            data["s_url"] = latest_url_for(
                builder["b_id"].decode("utf-8"), content_type
            )

    return data


def _get_zimfile_data(builder: dict[str, Any]) -> dict[str, Any]:
    data: dict[str, Any] = {
        "z_status": None,
        "z_updated_at": None,
        "z_url": None,
        "z_is_deleted": None,
    }

    has_selection = builder["s_id"] is not None
    has_zim = builder["z_id"] is not None
    is_zim_ready = builder["z_status"] == b"FILE_READY"

    if has_selection:
        if has_zim:
            content_type = builder["s_content_type"].decode("utf-8")
            data["z_status"] = builder["z_status"].decode("utf-8")
            if builder["z_updated_at"] is not None:
                data["z_updated_at"] = logic_util.wp10_timestamp_to_unix(
                    builder["z_updated_at"]
                )
                # Older than 2 weeks are deleted.
                data["z_is_deleted"] = logic_selection.is_zim_file_deleted(
                    data["z_updated_at"]
                )
            if content_type == "text/tab-separated-values" and is_zim_ready:
                data["z_url"] = local_url_for_latest_zim(
                    builder["b_id"].decode("utf-8")
                )
        else:
            data["z_status"] = "NOT_REQUESTED"

    return data


def _get_active_schedule_data(
    builder: dict[str, Any],
) -> dict[str, Any]:
    """Extract active schedule data from builder query result."""
    data: dict[str, Any] = {
        "active_schedule": None,
    }

    if builder.get("zs_s_id") is not None:
        data["active_schedule"] = True

    return data


def _annotate_failed_references(
    db_rows: list[dict[str, Any]], rows: list[dict[str, Any]]
) -> None:
    """Flags meta-builder rows whose referenced TSV selections are failed.

    Referenced builders always belong to the same user (enforced at validate
    time), so their statuses are already present in the user's own rows.
    """
    tsv_status_by_id = {
        row["id"]: row["s_status"]
        for db_row, row in zip(db_rows, rows)
        if db_row["s_content_type"] == b"text/tab-separated-values"
    }
    for db_row, row in zip(db_rows, rows):
        if logic_util.as_text(db_row["b_model"]) not in META_BUILDER_MODELS:
            continue
        params = _parse_builder_params(db_row["b_params"])
        if params is None:
            continue
        row["has_failed_references"] = any(
            tsv_status_by_id.get(reference_id) in REFERENCE_FAILURE_INFO
            for reference_id in _referenced_builder_ids(params)
        )


def get_builders_with_selections(
    wp10db: Connection, user_id: str | bytes
) -> list[dict[str, Any]]:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT b.*, s.*,
                      s1.s_id as s1_s_id,
                      s1.s_version as s1_s_version,
                      s1.s_builder_id as s1_s_builder_id,
                      s1.s_content_type as s1_s_content_type,
                      s1.s_updated_at as s1_s_updated_at,
                      z.*,
                      zs.s_id as zs_s_id
           FROM builders b
           LEFT JOIN selections s
             ON s.s_builder_id = b.b_id
             AND s.s_version = b.b_current_version
           LEFT JOIN selections s1
             ON s1.s_builder_id = b.b_id
             AND s1.s_version = b.b_selection_zim_version
           LEFT JOIN zim_tasks z
             ON z.z_selection_id = s1.s_id
           LEFT JOIN zim_schedules zs
             ON zs.s_builder_id = b.b_id
             AND zs.s_remaining_generations > 0
           WHERE b_user_id = %s
           ORDER BY b.b_updated_at DESC
      """,
            (user_id,),
        )
        data = cursor.fetchall()

    result = []
    for db_builder in data:
        builder = {}
        builder.update(_get_builder_data(db_builder))
        builder.update(_get_selection_data(db_builder))
        builder.update(_get_zimfile_data(db_builder))
        builder.update(_get_active_schedule_data(db_builder))
        builder["has_failed_references"] = False
        result.append(builder)

    _annotate_failed_references(data, result)

    return result
