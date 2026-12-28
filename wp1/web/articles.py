import urllib.parse

import flask
from flask import request

from wp1.api import get_page, get_revision_id_by_timestamp
from wp1.constants import FRONTEND_WIKI_BASE

articles = flask.Blueprint("articles", __name__)


@articles.route("/redirect")
def redirect():
    name = request.args.get("name", None)
    timestamp = request.args.get("timestamp", None)

    if not name or not timestamp:
        return flask.abort(400, "Missing required name or timestamp parameter")

    page = get_page(name)
    if page is None:
        return flask.abort(503, "Wikipedia API unavailable")

    revid = get_revision_id_by_timestamp(page, timestamp)

    if revid:
        encoded_name = urllib.parse.quote(name)
        return flask.redirect(
            "%sindex.php?title=%s&oldid=%s" % (FRONTEND_WIKI_BASE, encoded_name, revid)
        )

    return flask.abort(
        404, "No revision found for the given article name and timestamp"
    )
