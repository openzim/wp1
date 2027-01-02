import io
import logging
import pickle
from datetime import timedelta

from wp1 import api, app_logging, constants
from wp1.logic import rating as logic_rating
from wp1.redis_db import connect as redis_connect
from wp1.storage import connect_storage
from wp1.templates import env as jinja_env
from wp1.wiki_db import connect as wiki_connect
from wp1.wp10_db import connect as wp10_connect

logger = logging.getLogger(__name__)

BACKLOG_KEY = "wp1:npp:backlog"


def npp_page_name(project_name):
    return "User:WP 1.0 bot/Tables/Project/%s/NPP" % project_name.decode("utf-8")


def fetch_backlog(wikidb):
    wikidb.ping()
    with wikidb.cursor() as cursor:
        cursor.execute("""
          SELECT p.page_title, ptrp.ptrp_created
          FROM pagetriage_page ptrp
          JOIN page p ON p.page_id = ptrp.ptrp_page_id
          WHERE ptrp.ptrp_reviewed = 0
            AND p.page_namespace = 0
            AND p.page_is_redirect = 0
        """)
        return {row["page_title"]: row["ptrp_created"] for row in cursor.fetchall()}


def publish_selection() -> None:
    wikidb = wiki_connect()
    try:
        backlog = fetch_backlog(wikidb)
    finally:
        wikidb.close()

    data = io.BytesIO(b"\n".join(sorted(backlog)))
    connect_storage().upload_fileobj(
        data,
        key=f"selections/npp.{constants.WIKI_DBNAME}.tsv",
        ExtraArgs={"ContentType": "text/tab-separated-values; charset=utf-8"},
    )


def get_backlog(redis, wikidb):
    pkl = redis.get(BACKLOG_KEY)
    if pkl is not None:
        return pickle.loads(pkl)  # nosec

    backlog = fetch_backlog(wikidb)
    redis.setex(BACKLOG_KEY, timedelta(hours=1), value=pickle.dumps(backlog))
    return backlog


def create_wikicode(project_name, articles):
    template = jinja_env.get_template("npp.jinja2")
    return template.render(
        project=project_name.decode("utf-8").replace("_", " "), articles=articles
    )


def upload_project_npp_table(project_name):
    app_logging.configure_logging()
    wikidb = wiki_connect()
    wp10db = wp10_connect()
    redis = redis_connect()

    try:
        backlog = get_backlog(redis, wikidb)
        articles = logic_rating.get_project_articles(wp10db, project_name, backlog)

        page = api.get_page(npp_page_name(project_name))
        if page is None:
            return
        if not articles and not page.exists:
            logger.info(
                "No NPP articles for %s, not creating a page",
                project_name.decode("utf-8"),
            )
            return

        logger.info("Uploading NPP table for %s", project_name.decode("utf-8"))
        api.save_page(
            page,
            create_wikicode(project_name, articles),
            "Update New Pages Patrol article list.",
        )
    finally:
        if wikidb:
            wikidb.close()
        if wp10db:
            wp10db.close()
