from functools import partial

from wp1.db import connect as db_connect


def connect(lang):
    # Database names use underscores where language codes have hyphens, and
    # be-tarask is still named for the code it replaced.
    prefix = lang.replace("-", "_")
    if prefix == "be_tarask":
        prefix = "be_x_old"
    wiki = f"{prefix}wiki"
    db = f"{wiki}_p"
    host = f"{wiki}.analytics.db.svc.eqiad.wmflabs"
    return db_connect("WIKIDB", host=host, db=db)
