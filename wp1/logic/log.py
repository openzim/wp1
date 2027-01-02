import datetime
from typing import Any, cast

import attr
from redis import Redis

from wp1.models.wp10.log import Log
from wp1.redis_db import gen_redis_log_key

# Redis does not allow None types. However if a log to be stored has a None
# we convert it to this value while storing on Redis and back to None
# when converting from Redis to python object
REDIS_NULL = b"__redis__none__"
REDIS_GLOB_CHARS = set(r"\*?[]")


def _is_wildcard(value: int | str | bytes) -> bool:
    return value in ("*", b"*")


def _escape_redis_glob(value: int | str | bytes) -> str:
    if isinstance(value, bytes):
        text = value.decode("utf-8")
    else:
        text = str(value)
    return "".join(f"\\{ch}" if ch in REDIS_GLOB_CHARS else ch for ch in text)


def _to_bytes(value: str | bytes) -> bytes:
    return value if isinstance(value, bytes) else value.encode("utf-8")


def _key_filter(value: int | str | bytes) -> str:
    return "*" if _is_wildcard(value) else _escape_redis_glob(value)


def insert_or_update(redis: Redis, log: Log) -> None:
    # The date component keeps each day's log for an article in its own key.
    log_key = gen_redis_log_key(
        project=log.l_project,
        namespace=str(log.l_namespace),
        action=log.l_action,
        article=log.l_article,
        date=log.l_timestamp[:8],
    )
    with redis.pipeline() as pipe:
        mapping = {
            k: REDIS_NULL if v is None else v for k, v in attr.asdict(log).items()
        }
        pipe.hset(log_key, mapping=mapping)
        pipe.expire(log_key, datetime.timedelta(days=7))
        pipe.execute()


def get_logs(
    redis: Redis,
    *,
    project: str | bytes = "*",
    namespace: int | str | bytes = "*",
    action: str | bytes = "*",
    article: str | bytes = "*",
    start_dt: datetime.datetime | None = None,
) -> list[Log]:
    """Retrieve logs from Redis matching the given filters."""
    # Keys written since the date suffix was added end in :YYYYMMDD; keys
    # written before it do not. A wildcard article already matches both
    # forms with no suffix; an exact article needs the ':*' to match dated
    # keys (legacy keys expire within 7 days of the transition).
    exact_article = not _is_wildcard(article)
    key = gen_redis_log_key(
        project=_key_filter(project),
        namespace=_key_filter(namespace),
        action=_key_filter(action),
        article=_key_filter(article),
        date="*" if exact_article else None,
    )
    expected_project = None if _is_wildcard(project) else _to_bytes(project)
    expected_namespace = None if _is_wildcard(namespace) else int(namespace)
    expected_action = None if _is_wildcard(action) else _to_bytes(action)
    expected_article = None if _is_wildcard(article) else _to_bytes(article)

    logs: list[Log] = []
    for log_key in redis.scan_iter(match=key, _type="HASH"):
        data = cast(dict[bytes, bytes], redis.hgetall(log_key))
        # Skip keys that expired between scan_iter and hgetall.
        if not data:
            continue

        # convert the data according to the field types of the Log object
        log_dict: dict[str, Any] = {
            k.decode("utf-8"): v if v != REDIS_NULL else None for k, v in data.items()
        }
        if log_dict["l_namespace"] is not None:
            log_dict["l_namespace"] = int(log_dict["l_namespace"])

        log = Log(**log_dict)
        # Exact checks prevent ':' in titles or fields from matching prefixes.
        if expected_project is not None and log.l_project != expected_project:
            continue
        if expected_namespace is not None and log.l_namespace != expected_namespace:
            continue
        if expected_action is not None and log.l_action != expected_action:
            continue
        if expected_article is not None and log.l_article != expected_article:
            continue

        # skip logs that are not newer than start_dt
        if start_dt is not None and log.timestamp_dt < start_dt:
            continue
        logs.append(log)

    return logs
