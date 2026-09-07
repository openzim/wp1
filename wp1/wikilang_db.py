from pymysql import Connection
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pymysql.cursors import Cursor
from wp1.db import connect as db_connect


def connect(lang, **overrides: object) -> "Connection[Cursor]":
    # Database names use underscores where language codes have hyphens, and
    # be-tarask is still named for the code it replaced.
    prefix = lang.replace("-", "_")
    if prefix == "be_tarask":
        prefix = "be_x_old"
    wiki = f"{prefix}wiki"
    db = f"{wiki}_p"
    host = f"{wiki}.analytics.db.svc.eqiad.wmflabs"
    return db_connect("WIKIDB", host=host, db=db, **overrides)


def wikipedia_langs():
    """Language codes of the Wikipedias that have a replica."""
    conn = db_connect("WIKIDB", host="meta.analytics.db.svc.eqiad.wmflabs", db="meta_p")
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT url FROM wiki"
                " WHERE family = 'wikipedia' AND url LIKE 'https://%.wikipedia.org'"
            )
            urls = [row["url"].decode("utf-8") for row in cursor.fetchall()]
    finally:
        conn.close()
    return {url.removeprefix("https://").removesuffix(".wikipedia.org") for url in urls}
