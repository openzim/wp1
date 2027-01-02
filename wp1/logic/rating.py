from __future__ import annotations

import logging
import pickle
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any, TypedDict, cast

import attr
from pymysql.connections import Connection
from redis import Redis

from wp1.config import get_settings
from wp1.conf import get_conf
from wp1.constants import GLOBAL_TIMESTAMP, AssessmentKind
from wp1.logic import log as logic_log
from wp1.models.wp10.log import Log
from wp1.models.wp10.project import Project
from wp1.models.wp10.rating import Rating

config = get_conf()
NOT_A_CLASS = config["NOT_A_CLASS"]
UNASSESSED_CLASS = config["UNASSESSED_CLASS"]
ALL_ASSESSMENTS_CACHE_KEY = "all_assessment_numbers"
BATCH_SIZE = 1000

logger = logging.getLogger(__name__)


AssessmentNumbers = list[tuple[str, int, int]]


class ProjectArticle(TypedDict):
    title: str
    created: datetime
    quality: bytes | None
    importance: bytes | None


def get_cached_assessment_numbers(redis: Redis | None) -> AssessmentNumbers | None:
    if redis is None:
        return

    pkl = cast(bytes | None, redis.get(ALL_ASSESSMENTS_CACHE_KEY))
    if pkl is None:
        return None
    return pickle.loads(pkl)  # nosec


def cache_assessment_numbers(redis: Redis | None, data: AssessmentNumbers) -> None:
    if redis is None:
        return

    pkl = pickle.dumps(data)
    # The warming job (registered in cron_config.py) refreshes
    # this once a day at noon UTC. The TTL is a bit over 24h so the entry never
    # expires before the next day's run overwrites it (which would otherwise open
    # a daily window where a web request hits the slow query directly).
    redis.setex(ALL_ASSESSMENTS_CACHE_KEY, timedelta(hours=25), value=pkl)


def get_all_assessment_numbers(
    wp10db: Connection, redis: Redis | None = None
) -> AssessmentNumbers:
    """
    Get the number of assessed/unassessed articles for every project.
    Returns a list of (project, unassessed, assessed) tuples, ordered by the
    number of unassessed articles descending (as returned by the database).
    """
    if redis is not None:
        cached = get_cached_assessment_numbers(redis)
        if cached is not None:
            return cached

    with wp10db.cursor() as cursor:
        cursor.execute("""
              SELECT r_project,
                CAST(SUM(r_quality = 'NotA-Class' OR r_quality = 'Unassessed-Class') AS UNSIGNED) as unassessed,
                CAST(SUM(r_quality != 'NotA-Class' AND r_quality != 'Unassessed-Class') AS UNSIGNED) as assessed
              FROM ratings
              GROUP BY r_project
              ORDER BY unassessed DESC;
            """)
        rows = cursor.fetchall()

    results = [
        (row["r_project"].decode("utf-8"), row["unassessed"], row["assessed"])
        for row in rows
    ]
    if redis is not None:
        cache_assessment_numbers(redis, results)

    return results


def update_assessment_cache() -> AssessmentNumbers:
    """Recompute the assessment numbers and refresh the cache.

    This is the entry point for the recurring cache-warming job (registered in
    cron_config.py). It runs in its own RQ worker,
    so it opens its own database and Redis connections. The underlying query is
    slow (minutes in production), which is exactly why it runs here on a
    schedule rather than in a web request.

    It passes no Redis handle to get_all_assessment_numbers so that the
    read-through cache is bypassed and the numbers are always recomputed, then
    writes the fresh result to the cache.
    """
    from wp1.redis_db import connect as redis_connect
    from wp1.wp10_db import connect as wp10_connect

    wp10db = wp10_connect()
    try:
        redis = redis_connect()

        logger.info("Refreshing cached assessment numbers")
        data = get_all_assessment_numbers(wp10db)
        cache_assessment_numbers(redis, data)
        logger.info("Refreshed cached assessment numbers for %d projects", len(data))
        return data
    finally:
        wp10db.close()


def get_project_ratings(wp10db: Connection, project_name: bytes) -> list[Rating]:
    with wp10db.cursor() as cursor:
        cursor.execute(
            "SELECT * FROM " + Rating.table_name + """
      WHERE r_project = %(r_project)s
    """,
            {"r_project": project_name},
        )
        return [Rating(**db_rating) for db_rating in cursor.fetchall()]


def get_project_articles(
    wp10db: Connection, project_name: bytes, backlog: dict[bytes, bytes]
) -> list[ProjectArticle]:
    titles = list(backlog)
    articles: list[ProjectArticle] = []
    wp10db.ping()
    with wp10db.cursor() as cursor:
        for i in range(0, len(titles), BATCH_SIZE):
            batch = titles[i : i + BATCH_SIZE]
            cursor.execute(
                """
              SELECT r_article, r_quality, r_importance FROM ratings
              WHERE r_project = %s AND r_namespace = 0 AND r_article IN %s
            """,
                (project_name, batch),
            )
            for row in cursor.fetchall():
                articles.append(
                    {
                        "title": row["r_article"].decode("utf-8").replace("_", " "),
                        "created": datetime.strptime(
                            backlog[row["r_article"]].decode("utf-8"), "%Y%m%d%H%M%S"
                        ),
                        "quality": row["r_quality"],
                        "importance": row["r_importance"],
                    }
                )
    return sorted(articles, key=lambda a: (a["created"], a["title"]))


def _project_rating_query(
    project_name: bytes,
    quality: str | bytes | None = None,
    importance: str | bytes | None = None,
    project_b_name: bytes | None = None,
    quality_b: str | bytes | None = None,
    importance_b: str | bytes | None = None,
    pattern: str | None = None,
    namespace: int | None = None,
    page: int | str | None = None,
    count: bool = False,
    limit: int | None = 100,
) -> str:
    if count:
        query = "SELECT COUNT(*) as count FROM " + Rating.table_name + " as rating_a"
    else:
        if project_b_name is None:
            query = (
                "SELECT r_project, r_namespace, r_article,"
                " r_score, r_quality, r_quality_timestamp,"
                " r_importance, r_importance_timestamp"
                " FROM " + Rating.table_name + " as rating_a"
            )
        else:
            query = (
                "SELECT rating_a.r_project, rating_a.r_namespace, rating_a.r_article,"
                " rating_a.r_score, rating_a.r_quality, rating_a.r_quality_timestamp,"
                " rating_a.r_importance, rating_a.r_importance_timestamp, "
                " rating_b.r_project, rating_b.r_article, rating_b.r_namespace,"
                " rating_b.r_quality, rating_b.r_importance"
                " FROM " + Rating.table_name + " as rating_a"
            )

    if project_b_name is not None:
        query += (
            " JOIN " + Rating.table_name + " as rating_b"
            " ON rating_a.r_article = rating_b.r_article"
            " AND rating_a.r_namespace = rating_b.r_namespace"
        )

    if project_b_name is None:
        if importance is None:
            query += (
                " LEFT JOIN global_rankings gri ON gri.gr_rating = r_importance"
                '   AND gri.gr_type = "importance"'
            )
        if quality is None:
            query += (
                " LEFT JOIN global_rankings grq ON grq.gr_rating = rating_a.r_quality"
                '   AND grq.gr_type = "quality" '
            )

    query += " WHERE rating_a.r_project = %(r_project)s"
    if project_b_name is not None:
        query += " AND rating_b.r_project = %(r_project_b)s"

    if namespace is not None:
        query += " AND rating_a.r_namespace = %(r_namespace)s"

    if pattern is not None:
        query += " AND rating_a.r_article LIKE %(article_pattern_compiled)s"

    if quality is not None:
        if quality in (b"Assessed-Class", "Assessed-Class"):
            query += ' AND rating_a.r_quality != "Unassessed-Class"'
        else:
            query += " AND rating_a.r_quality = %(r_quality)s"
    if importance is not None:
        query += " AND rating_a.r_importance = %(r_importance)s"

    if project_b_name is not None:
        if quality_b is not None:
            if quality_b in (b"Assessed-Class", "Assessed-Class"):
                query += ' AND rating_b.r_quality != "Unassessed-Class"'
            else:
                query += " AND rating_b.r_quality = %(r_quality_b)s"
        if importance_b is not None:
            query += " AND rating_b.r_importance = %(r_importance_b)s"

    if project_b_name is None:
        if quality is None and importance is None:
            query += (
                " ORDER BY grq.gr_ranking DESC, gri.gr_ranking DESC, rating_a.r_article"
            )
        elif quality is None:
            query += " ORDER BY grq.gr_ranking DESC, rating_a.r_article"
        elif importance is None:
            query += " ORDER BY gri.gr_ranking DESC, rating_a.r_article"

    if page is not None:
        page = int(page) - 1
        query += " LIMIT %s,%s" % (page * cast(int, limit), limit)
    elif limit is not None:
        query += " LIMIT %s" % limit

    logger.debug(query)
    return query


def _like_pattern(pattern: str) -> str:
    """Turns a title search, as typed by a user, into a literal LIKE fragment.

    Article titles are stored with underscores instead of spaces, and % and _
    in what the user typed are title characters, not wildcards.
    """
    pattern = pattern.replace(" ", "_")
    return pattern.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _project_rating_params(
    project_name: bytes,
    quality: str | bytes | None = None,
    importance: str | bytes | None = None,
    project_b_name: bytes | None = None,
    quality_b: str | bytes | None = None,
    importance_b: str | bytes | None = None,
    pattern: str | None = None,
    namespace: int | None = None,
) -> dict[str, str | bytes | int | None]:
    params = {
        "r_project": project_name,
        "r_quality": quality,
        "r_importance": importance,
        "r_namespace": namespace,
    }

    if pattern is not None:
        params["article_pattern_compiled"] = "%" + _like_pattern(pattern) + "%"
    if project_b_name is not None:
        params["r_project_b"] = project_b_name
    if quality_b is not None:
        params["r_quality_b"] = quality_b
    if importance_b is not None:
        params["r_importance_b"] = importance_b

    return params


def _rating_pair_from_row(res: dict[str, Any]) -> tuple[Rating, Rating]:
    rating_b = Rating(
        r_project=res.pop("rating_b.r_project"),
        r_article=res.pop("rating_b.r_article"),
        r_namespace=res.pop("rating_b.r_namespace"),
        r_quality=res.pop("rating_b.r_quality"),
        r_importance=res.pop("rating_b.r_importance"),
    )
    return (Rating(**res), rating_b)


def get_project_rating_count_by_type(
    wp10db: Connection,
    project_name: bytes,
    quality: str | bytes | None = None,
    importance: str | bytes | None = None,
    project_b_name: bytes | None = None,
    quality_b: str | bytes | None = None,
    importance_b: str | bytes | None = None,
    pattern: str | None = None,
) -> int:
    query = _project_rating_query(
        project_name,
        quality=quality,
        importance=importance,
        project_b_name=project_b_name,
        quality_b=quality_b,
        importance_b=importance_b,
        pattern=pattern,
        count=True,
    )

    params = _project_rating_params(
        project_name,
        quality=quality,
        importance=importance,
        project_b_name=project_b_name,
        quality_b=quality_b,
        importance_b=importance_b,
        pattern=pattern,
    )
    with wp10db.cursor() as cursor:
        cursor.execute(query, params)
        res = cursor.fetchone()
        return res["count"]


def get_project_rating_by_type(
    wp10db: Connection,
    project_name: bytes,
    quality: str | bytes | None = None,
    importance: str | bytes | None = None,
    project_b_name: bytes | None = None,
    quality_b: str | bytes | None = None,
    importance_b: str | bytes | None = None,
    pattern: str | None = None,
    page: int | str | None = None,
    limit: int | str = 100,
) -> list[Rating] | list[tuple[Rating, Rating]]:
    try:
        limit = int(limit)
    except ValueError:
        limit = 100
    if limit < 0:
        limit = 100
    if limit > 500:
        limit = 500

    query = _project_rating_query(
        project_name,
        quality=quality,
        importance=importance,
        project_b_name=project_b_name,
        quality_b=quality_b,
        importance_b=importance_b,
        pattern=pattern,
        page=page,
        limit=limit,
    )
    params = _project_rating_params(
        project_name,
        quality=quality,
        importance=importance,
        project_b_name=project_b_name,
        quality_b=quality_b,
        importance_b=importance_b,
        pattern=pattern,
    )

    with wp10db.cursor() as cursor:
        cursor.execute(query, params)
        if project_b_name is None:
            return [Rating(**db_rating) for db_rating in cursor.fetchall()]

        return [_rating_pair_from_row(res) for res in cursor.fetchall()]


def iterate_project_rating_by_type(
    wp10db: Connection,
    project_name: bytes,
    quality: str | bytes | None = None,
    importance: str | bytes | None = None,
    pattern: str | None = None,
    namespace: int | None = None,
    limit: int | None = None,
    batch_size: int = 500,
) -> Iterator[Rating]:
    """Yields every Rating matching the filters, without pagination.

    Rows are fetched from the server-side cursor in batches of batch_size,
    so arbitrarily large result sets can be streamed without buffering them
    in memory.
    """
    query = _project_rating_query(
        project_name,
        quality=quality,
        importance=importance,
        pattern=pattern,
        namespace=namespace,
        limit=limit,
    )
    params = _project_rating_params(
        project_name,
        quality=quality,
        importance=importance,
        pattern=pattern,
        namespace=namespace,
    )

    with wp10db.cursor() as cursor:
        cursor.execute(query, params)
        while True:
            rows = cursor.fetchmany(batch_size)
            if not rows:
                return
            for res in rows:
                yield Rating(**res)


def get_random_article(
    wp10db: Connection,
    project_name: bytes,
    quality: str | bytes | None = None,
    importance: str | bytes | None = None,
) -> Rating | None:
    """
    Get a random article matching the given criteria.
    Uses COUNT + OFFSET to avoid ORDER BY RAND().

    The existing PRIMARY KEY (r_project, r_namespace, r_article) ensures
    efficient index usage without requiring additional indices.
    """
    import random

    # Build WHERE clause
    conditions = ["r_project = %s"]
    params: list[str | bytes | int] = [project_name]

    if quality in (b"Assessed-Class", "Assessed-Class"):
        # Same meaning as in _project_rating_query: any quality but Unassessed.
        conditions.append('r_quality != "Unassessed-Class"')
    elif quality:
        conditions.append("r_quality = %s")
        params.append(quality)
    if importance:
        conditions.append("r_importance = %s")
        params.append(importance)

    where_clause = " AND ".join(conditions)

    with wp10db.cursor() as cursor:
        # 1. Count total matching rows
        count_query = f"SELECT COUNT(*) as cnt FROM ratings WHERE {where_clause}"
        cursor.execute(count_query, params)
        res = cursor.fetchone()

        if not res or res["cnt"] == 0:
            return None

        count = res["cnt"]

        # 2. Generate random offset
        offset = random.randint(0, count - 1)

        # 3. Fetch the random article
        select_query = f"""
            SELECT *
            FROM ratings
            WHERE {where_clause}
            LIMIT 1 OFFSET %s
        """

        cursor.execute(select_query, params + [offset])
        row = cursor.fetchone()

        if row:
            return Rating(**row)

        return None


def get_all_ratings_count_for_project(wp10db: Connection, project_name: bytes) -> int:
    with wp10db.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) as count FROM ratings WHERE r_project = %s",
            (project_name,),
        )

        res = cursor.fetchone()
        return res["count"]


def insert_or_update(wp10db: Connection, rating: Rating, kind: AssessmentKind) -> None:
    duplicate_clause = ""
    if kind == AssessmentKind.QUALITY:
        duplicate_clause = """
      ON DUPLICATE KEY UPDATE r_quality=%(r_quality)s,
                              r_quality_timestamp=%(r_quality_timestamp)s
    """
    elif kind == AssessmentKind.IMPORTANCE:
        duplicate_clause = """
      ON DUPLICATE KEY UPDATE r_importance=%(r_importance)s,
                              r_importance_timestamp=%(r_importance_timestamp)s
    """
    elif kind == AssessmentKind.BOTH:
        duplicate_clause = """
      ON DUPLICATE KEY UPDATE r_quality=%(r_quality)s,
                              r_quality_timestamp=%(r_quality_timestamp)s,
                              r_importance=%(r_importance)s,
                              r_importance_timestamp=%(r_importance_timestamp)s
    """
    else:
        raise ValueError("AssessmentKind was not QUALITY or IMPORTANCE: %s", kind)

    with wp10db.cursor() as cursor:
        cursor.execute(
            """
        INSERT INTO ratings
          (r_project, r_namespace, r_article, r_score, r_quality,
           r_quality_timestamp, r_importance, r_importance_timestamp)
        VALUES
          (%(r_project)s, %(r_namespace)s, %(r_article)s, %(r_score)s,
           %(r_quality)s, %(r_quality_timestamp)s, %(r_importance)s,
           %(r_importance_timestamp)s)
    """ + duplicate_clause,
            attr.asdict(rating),
        )


def delete_empty_for_project(wp10db: Connection, project: Project) -> int:
    not_a_class_db = NOT_A_CLASS.encode("utf-8")
    with wp10db.cursor() as cursor:
        args = {"r_project": project.p_project, "not_a_class": not_a_class_db}
        cursor.execute(
            """
        DELETE FROM ratings
        WHERE r_project=%(r_project)s AND
              (r_quality IS NULL OR r_quality=%(not_a_class)s) AND
              (r_importance IS NULL OR r_importance=%(not_a_class)s)
    """,
            args,
        )
        return cursor.rowcount


def update_null_quality_for_project(wp10db: Connection, project: Project) -> int:
    not_a_class_db = NOT_A_CLASS.encode("utf-8")
    with wp10db.cursor() as cursor:
        args = {"r_project": project.p_project, "not_a_class": not_a_class_db}
        cursor.execute(
            """
        UPDATE ratings
          SET r_quality = %(not_a_class)s,
              r_quality_timestamp=r_importance_timestamp
        WHERE r_project=%(r_project)s AND
              r_quality IS NULL
    """,
            args,
        )
        return cursor.rowcount


def update_null_importance_for_project(wp10db: Connection, project: Project) -> int:
    not_a_class_db = NOT_A_CLASS.encode("utf-8")
    with wp10db.cursor() as cursor:
        args = {"r_project": project.p_project, "not_a_class": not_a_class_db}
        cursor.execute(
            """
        UPDATE ratings
          SET r_importance = %(not_a_class)s,
              r_importance_timestamp=r_quality_timestamp
        WHERE r_project=%(r_project)s AND
              r_importance IS NULL
    """,
            args,
        )
        return cursor.rowcount


def count_for_project(wp10db: Connection, project: Project) -> int:
    with wp10db.cursor() as cursor:
        cursor.execute(
            """
        SELECT COUNT(*) as cnt FROM ratings
        WHERE r_project=%(r_project)s
    """,
            {"r_project": project.p_project},
        )
        return cursor.fetchone()["cnt"]


def count_unassessed_quality_for_project(wp10db: Connection, project: Project) -> int:
    not_a_class_db = NOT_A_CLASS.encode("utf-8")
    unassessed_db = UNASSESSED_CLASS.encode("utf-8")
    with wp10db.cursor() as cursor:
        args = {
            "r_project": project.p_project,
            "not_a_class": not_a_class_db,
            "unassessed": unassessed_db,
        }
        cursor.execute(
            """
        SELECT COUNT(*) as cnt FROM ratings
        WHERE (r_quality = %(not_a_class)s OR r_quality = %(unassessed)s) AND
              r_project = %(r_project)s
    """,
            args,
        )
        return cursor.fetchone()["cnt"]


def count_unassessed_importance_for_project(
    wp10db: Connection, project: Project
) -> int:
    not_a_class_db = NOT_A_CLASS.encode("utf-8")
    unassessed_db = UNASSESSED_CLASS.encode("utf-8")
    with wp10db.cursor() as cursor:
        args = {
            "r_project": project.p_project,
            "not_a_class": not_a_class_db,
            "unassessed": unassessed_db,
        }
        cursor.execute(
            """
        SELECT COUNT(*) as cnt FROM ratings
        WHERE (r_importance = %(not_a_class)s OR
               r_importance = %(unassessed)s) AND
              r_project = %(r_project)s
    """,
            args,
        )
        return cursor.fetchone()["cnt"]


def add_log_for_rating(
    redis: Redis,
    new_rating: Rating,
    kind: AssessmentKind,
    old_rating_value: bytes | None,
) -> None:
    if get_settings().SUPPRESS_RATING_LOGS:
        # Operational escape hatch, see WP1_SUPPRESS_RATING_LOGS in
        # .env.example. Suppressed logs are lost, not deferred.
        return

    if kind == AssessmentKind.QUALITY:
        action = b"quality"
        timestamp = new_rating.r_quality_timestamp
        new = new_rating.r_quality
    elif kind == AssessmentKind.IMPORTANCE:
        action = b"importance"
        timestamp = new_rating.r_importance_timestamp
        new = new_rating.r_importance
    else:
        raise ValueError("Unrecognized value for kind: %s", kind)

    log = Log(
        l_project=new_rating.r_project,
        l_namespace=new_rating.r_namespace,
        l_article=new_rating.r_article,
        l_timestamp=GLOBAL_TIMESTAMP,
        l_action=action,
        l_old=old_rating_value,
        l_new=new,
        l_revision_timestamp=timestamp,
    )
    logic_log.insert_or_update(redis, log)
