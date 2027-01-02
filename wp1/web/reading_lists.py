import logging

import flask
import mwclient.errors
import requests

import wp1.logic.reading_lists as logic_reading_lists
from wp1.exceptions import ObjectNotFoundError, UserNotAuthorizedError
from wp1.web import authenticate
from wp1.web.oauth import has_oauth_credentials

reading_lists = flask.Blueprint("reading_lists", __name__)

logger = logging.getLogger(__name__)


def _access_token():
    # Without credentials, the session belongs to the fake development user.
    if not has_oauth_credentials():
        raise UserNotAuthorizedError("No OAuth credentials")
    # An AccessToken namedtuple, which the session stores as a plain list.
    key, secret = flask.session["user"]["access_token"]
    return key, secret


@reading_lists.errorhandler(UserNotAuthorizedError)
def handle_not_authorized(e):
    return flask.jsonify({"error": "WP1 can't read your Reading Lists"}), 403


@reading_lists.errorhandler(ObjectNotFoundError)
def handle_not_found(e):
    return flask.jsonify({"error": "No such Reading List"}), 404


@reading_lists.errorhandler(mwclient.errors.MwClientError)
@reading_lists.errorhandler(requests.exceptions.RequestException)
def handle_wikipedia_error(e):
    logger.error("Could not read Reading Lists", exc_info=e)
    return flask.jsonify({"error": "Could not reach Wikipedia"}), 502


@reading_lists.route("/")
@authenticate
def get_lists():
    return {"lists": logic_reading_lists.get_lists(_access_token())}


@reading_lists.route("/<int:list_id>/articles")
@authenticate
def get_articles(list_id):
    project = flask.request.args.get("project")
    if not project:
        flask.abort(400, "Missing required project parameter")
    articles, skipped = logic_reading_lists.get_articles(
        _access_token(), list_id, project
    )
    return {"articles": articles, "skipped": skipped}
