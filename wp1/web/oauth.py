import urllib.parse

import attr
import flask
from flask import jsonify, session
from mwoauth import ConsumerToken, Handshaker, RequestToken

from wp1 import environment
from wp1.config import get_settings
from wp1.logic import users as logic_users
from wp1.models.wp10.user import User
from wp1.web import authenticate
from wp1.web.db import get_db

oauth = flask.Blueprint("oauth", __name__)


def get_handshaker():
    settings = get_settings()
    consumer_token = ConsumerToken(
        settings.MWOAUTH_CONSUMER_KEY,
        settings.MWOAUTH_CONSUMER_SECRET,
    )
    handshaker = Handshaker("https://en.wikipedia.org/w/index.php", consumer_token)
    return handshaker


def get_homepage_url():
    return get_settings().CLIENT_HOMEPAGE


def has_oauth_credentials():
    settings = get_settings()
    return bool(settings.MWOAUTH_CONSUMER_KEY and settings.MWOAUTH_CONSUMER_SECRET)


def create_fake_dev_user():
    fake_identity = {
        "username": "dev_user",
        "sub": "dev_user_12345",
        "email": "dev_user@example.com",
    }
    fake_access_token = {"key": "dev_access_token", "secret": "dev_access_secret"}
    return fake_identity, fake_access_token


def create_user_session(identity, access_token):
    return {
        "access_token": access_token,
        "identity": {"username": identity["username"], "sub": identity["sub"]},
    }


def _safe_redirect_url(homepage_url, next_path):
    """Build a redirect URL under homepage_url, falling back on unsafe next_path."""
    if not homepage_url or not isinstance(homepage_url, str):
        return "/"
    if not next_path or not isinstance(next_path, str):
        return homepage_url

    next_path = next_path.strip()
    if not next_path:
        return homepage_url
    if any(ord(c) < 32 or ord(c) == 127 for c in next_path):
        return homepage_url
    if "\\" in next_path or next_path.startswith("//"):
        return homepage_url

    parsed_next = urllib.parse.urlparse(next_path)
    if parsed_next.scheme or parsed_next.netloc:
        return homepage_url

    relative_next = next_path[1:] if next_path.startswith("/") else next_path
    if not relative_next or relative_next.startswith((".", "@", ":")):
        return homepage_url

    base = homepage_url if homepage_url.endswith("/") else f"{homepage_url}/"
    candidate = f"{base}{relative_next}"

    parsed_home = urllib.parse.urlparse(homepage_url)
    parsed_target = urllib.parse.urlparse(candidate)

    if (
        parsed_target.scheme != parsed_home.scheme
        or parsed_target.netloc != parsed_home.netloc
        or parsed_target.username != parsed_home.username
        or parsed_target.password != parsed_home.password
    ):
        return homepage_url
    if "//" in parsed_target.path or ".." in parsed_target.path.split("/"):
        return homepage_url
    if not parsed_target.path.startswith(parsed_home.path or "/"):
        return homepage_url
    if parsed_home.fragment and (
        not parsed_target.fragment.startswith(parsed_home.fragment)
        or ".." in parsed_target.fragment.split("/")
    ):
        return homepage_url

    return candidate


def redirect_after_login():
    next_path = session.pop("next_path", None)
    homepage_url = get_homepage_url()
    return flask.redirect(_safe_redirect_url(homepage_url, next_path))


@oauth.route("/initiate")
def initiate():
    session["next_path"] = flask.request.args.get("next")
    if session.get("user"):
        return redirect_after_login()

    # In development mode, use fake user if OAuth credentials are not configured
    if get_settings().ENV == environment.Environment.DEVELOPMENT and not (
        has_oauth_credentials()
    ):
        fake_identity, fake_access_token = create_fake_dev_user()
        wp10db = get_db("wp10db")

        # Only create user if it doesn't already exisst
        if not logic_users.user_exists(wp10db, fake_identity["sub"]):
            logic_users.create_or_update_user(
                wp10db,
                fake_identity["sub"],
                fake_identity["username"],
                fake_identity.get("email", None),
            )

        session["user"] = create_user_session(fake_identity, fake_access_token)
        return redirect_after_login()

    handshaker = get_handshaker()
    redirect, request_token = handshaker.initiate()
    session["request_token"] = request_token
    return flask.redirect(redirect)


@oauth.route("/complete")
def complete():
    if "request_token" not in session:
        flask.abort(404, "User does not exist")

    handshaker = get_handshaker()
    query_string = str(flask.request.query_string.decode("utf-8"))
    # flask-session serializes the session as JSON, so the RequestToken
    # namedtuple stored by /initiate comes back as a plain list. Rebuild it
    # before handing it to mwoauth, which accesses request_token.key.
    request_token = RequestToken(*session["request_token"])
    access_token = handshaker.complete(request_token, query_string)
    session.pop("request_token")
    identity = handshaker.identify(access_token)

    wp10db = get_db("wp10db")

    logic_users.create_or_update_user(
        wp10db, identity["sub"], identity["username"], identity.get("email", None)
    )

    session["user"] = create_user_session(identity, access_token)
    return redirect_after_login()


@oauth.route("/identify")
def identify():
    user = session.get("user")
    if user is None:
        flask.abort(401, "Unauthorized")
    return jsonify({"username": user["identity"]["username"]})


@oauth.route("/email")
def email():
    user = session.get("user")
    if user is None:
        flask.abort(401, "Unauthorized")
    email = user["identity"].get("email")
    if email is None:
        wp10db = get_db("wp10db")
        with wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT u_email FROM users WHERE u_id = %s", (user["identity"]["sub"],)
            )
            result = cursor.fetchone()
            if result:
                raw_email = result["u_email"]
                if raw_email is not None:
                    email = raw_email.decode("utf-8")
            user["identity"]["email"] = email
            session["user"] = user
    return jsonify({"email": email})


@oauth.route("/logout", methods=["POST"])
@authenticate
def logout():
    session.pop("user")
    return {"status": "204"}
