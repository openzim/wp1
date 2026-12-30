import html
import json
import logging
import math
import urllib.parse
from typing import Any

import attr
from pymysql.connections import Connection

from wp1.constants import CONTENT_TYPE_TO_EXT, TS_FORMAT_WP10, ZIM_FILE_TTL
from wp1.config import get_settings
from wp1.logic import util
from wp1.models.wp10.selection import Selection
from wp1.storage import connect_storage
from wp1.timestamp import utcnow

S3_PUBLIC_URL = get_settings().CLIENT_S3_URL or "http://credentials.not.found.fake"

DEFAULT_SELECTION_NAME = "selection"

logger = logging.getLogger(__name__)


def insert_selection(wp10db: Connection, selection: Selection) -> None:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """INSERT INTO selections
             (s_id, s_builder_id, s_version, s_content_type, s_updated_at,
              s_object_key, s_status, s_error_messages, s_article_count)
             VALUES
             (%(s_id)s, %(s_builder_id)s, %(s_version)s, %(s_content_type)s,
              %(s_updated_at)s, %(s_object_key)s, %(s_status)s, %(s_error_messages)s,
              %(s_article_count)s)
    """,
            attr.asdict(selection),
        )
        cursor.execute(
            "INSERT INTO zim_tasks (z_selection_id, z_status)"
            ' VALUES (%s, "NOT_REQUESTED")',
            (selection.s_id,),
        )
    wp10db.commit()


def get_next_version(wp10db: Connection, builder_id: bytes, content_type: str) -> int:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """SELECT MAX(s_version) as version FROM selections
      WHERE s_builder_id = %s AND s_content_type = %s
      """,
            (builder_id, content_type),
        )
        data = cursor.fetchall()
    version = data[0]["version"]
    if version is None:
        return 1
    else:
        return version + 1


def url_for_selection(selection: Selection) -> str:
    if not selection:
        raise ValueError("Cannot get url for empty selection")
    if selection.s_object_key is None:
        raise ValueError("Cannot get url for selection with no object_key")
    return url_for(selection.s_object_key)


def url_for(object_key: str | bytes, s3_public_url: str | None = None) -> str:
    if s3_public_url is None:
        s3_public_url = S3_PUBLIC_URL
    if not object_key:
        raise ValueError("Cannot get url for empty object_key")
    path = urllib.parse.quote(
        object_key if isinstance(object_key, str) else object_key.decode("utf-8")
    )
    s3_public_url = s3_public_url.rstrip("/")  # strip any trailing slashes
    return f"{s3_public_url}/{path}"


def zim_file_requested_at_for(wp10db: Connection, task_id: str | bytes) -> int | None:
    with wp10db.cursor() as cursor:
        cursor.execute(
            "SELECT z_requested_at " "FROM zim_tasks WHERE z_task_id = %s", task_id
        )
        data = cursor.fetchone()
        if data is None or data["z_requested_at"] is None:
            return None

    return util.wp10_timestamp_to_unix(data["z_requested_at"])


def object_key_for(
    selection_id: str,
    content_type: str,
    model: str,
    name: str | None = None,
    dbname: str | None = None,
    use_legacy_schema: bool = False,
) -> str:
    if not selection_id:
        raise ValueError("Cannot get object key for empty selection_id")
    if not model:
        raise ValueError("Expected WP1 model name, got: %r" % model)
    if name is None:
        name = DEFAULT_SELECTION_NAME
    ext = CONTENT_TYPE_TO_EXT.get(content_type, "???")
    if use_legacy_schema:
        return "selections/%(model)s/%(id)s.%(ext)s" % {
            "model": model,
            "id": selection_id,
            "ext": ext,
        }

    # Include the dbname of the wiki (eg 'enwiki') in the filename, so that
    # downloaded selections identify the wiki their articles belong to.
    if dbname is not None:
        ext = "%s.%s" % (dbname, ext)

    return "selections/%(model)s/%(id)s/%(name)s.%(ext)s" % {
        "model": model,
        "id": selection_id,
        "ext": ext,
        "name": util.safe_name(name),
    }


def object_key_for_selection(
    selection: Selection,
    model: str,
    name: str | None = None,
    dbname: str | None = None,
    use_legacy_schema: bool = False,
) -> str:
    if not selection:
        raise ValueError("Cannot get object key for empty selection")
    if selection.s_id is None:
        raise ValueError("Cannot get object key for selection with no s_id")
    return object_key_for(
        selection.s_id.decode("utf-8"),
        selection.s_content_type.decode("utf-8"),
        model,
        name=name,
        dbname=dbname,
        use_legacy_schema=use_legacy_schema,
    )


def delete_keys_from_storage(keys: bytes | list[bytes]) -> bool:
    if isinstance(keys, (bytes)):
        keys = [keys]

    for key in keys:
        if isinstance(key, str):
            raise ValueError("Expected keys to all be bytes, not str")

    if not keys:
        return True

    try:
        s3 = connect_storage()
        resp = s3.bucket.delete_objects(
            Delete={
                "Objects": [{"Key": html.escape(k.decode("utf-8"))} for k in keys],
                "Quiet": True,
            }
        )
    except Exception:
        logger.warning("Failed to delete keys from storage", exc_info=True)
        return False

    fully_successful = True

    # TODO: Check for errors in the response. For now, just pretend
    # it's always successful.
    # for e in (resp if resp is not None else {}).get('Errors', []):
    #   fully_successful = False
    #   logger.warning('Error deleting %r: [code=%r, msg=%r]',
    #                  (e['Key'], e['Code'], e['Message']))

    if isinstance(resp, dict):
        errors = resp.get("Errors", [])
        if errors:
            fully_successful = False
            for e in errors:
                logger.warning(
                    "Error deleting %r: [code=%r, msg=%r]",
                    e["Key"],
                    e["Code"],
                    e["Message"],
                )

    return fully_successful


def set_error_messages(selection: Selection, e: Exception) -> None:
    messages = [str(e)]
    # Use __cause__ because we can use '... from e' expressions to either set or suppress the cause.
    if e.__cause__:
        messages.append(str(e.__cause__))
    error_data = {"error_messages": messages}
    extra = getattr(e, "extra", None)
    if isinstance(extra, dict):
        error_data.update(extra)
    selection.s_error_messages = json.dumps(error_data)


def update_zimfarm_task(
    wp10db: Connection,
    task_id: str | bytes,
    status: str,
    set_updated_now: bool = False,
) -> bool:
    """Set the status of the ZIM task with the given Zimfarm task id.

    Returns True only if a row's status actually changed. Returns False both
    when no task matches and when the task already has the given status, so
    callers can use it to run side effects once per status transition.
    """
    with wp10db.cursor() as cursor:
        if set_updated_now:
            updated_at = utcnow().strftime(TS_FORMAT_WP10).encode("utf-8")
            cursor.execute(
                """UPDATE zim_tasks SET z_status = %s, z_updated_at = %s
               WHERE z_task_id = %s AND NOT (z_status <=> %s)""",
                (status, updated_at, task_id, status),
            )
        else:
            cursor.execute(
                """UPDATE zim_tasks SET z_status = %s
               WHERE z_task_id = %s AND NOT (z_status <=> %s)""",
                (status, task_id, status),
            )
        changed = bool(cursor.rowcount)
    wp10db.commit()
    return changed


def is_zim_file_deleted(update_at_timestamp: int | float) -> bool:
    return utcnow().timestamp() - update_at_timestamp > ZIM_FILE_TTL


TASK_CPU: int = 3
TASK_DISK: int = 1024 * 1024 * 1024 * 20  # Base disk space is 20 GB


def get_resource_profile(selection: Selection) -> dict[str, int | float]:
    if not selection:
        raise ValueError("Cannot get resource profile for empty selection")

    if not selection.s_article_count:
        memory_gb: float = 2
    else:
        memory_gb = max(2, -10 + 1.75 * math.log(selection.s_article_count))

    return {
        "cpu": TASK_CPU,
        # 3 GB of memory for each 1M articles
        "memory": int(memory_gb * 1024 * 1024 * 1024),
        # 20 GB of disk for each 1M articles
        "disk": TASK_DISK,
    }
