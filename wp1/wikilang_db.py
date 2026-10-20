from pymysql import Connection
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pymysql.cursors import Cursor
from wp1.db import connect as db_connect


def db_lang_prefix(lang: str) -> str:
    prefix = lang.replace("-", "_")
    if prefix == "be_tarask":
        return "be_x_old"
    return prefix


def connect(lang, **overrides: object) -> "Connection[Cursor]":
    prefix = db_lang_prefix(lang)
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
