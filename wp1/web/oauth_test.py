import unittest
from unittest.mock import Mock, patch

from mwoauth import RequestToken

from wp1.config import override_settings
from wp1.environment import Environment
from wp1.web.app import create_app
from wp1.web.base_web_testcase import BaseWebTestcase
from wp1.web.db import get_db

USER = {
    "access_token": "access_token",
    "identity": {"username": "WP1_user", "email": "wp1user@email.ch", "sub": "1234"},
}
REQUEST_TOKEN = {"key": "request_token", "secret": "request_token_secret"}
REDIRECT = (
    "https://en.wikipedia.org/w/index.php?oauth_token=token&oauth_consumer_key=key"
)
handshaker = Mock(
    **{
        "initiate.return_value": (REDIRECT, REQUEST_TOKEN),
        "complete.return_value": {"key": "access_token", "secret": "access_secret"},
        "identify.return_value": USER["identity"],
    }
)

# Settings overrides matching what the old TEST_OAUTH_CREDS dict provided:
# configured OAuth consumer credentials and a client homepage URL.
TEST_OAUTH_SETTINGS = {
    "MWOAUTH_CONSUMER_KEY": "consumer_key",
    "MWOAUTH_CONSUMER_SECRET": "consumer_secret",
    "CLIENT_HOMEPAGE": "http://localhost:5173/#/",
}

# Development environment without OAuth credentials configured.
DEV_NO_CREDS_SETTINGS = {
    "ENV": Environment.DEVELOPMENT,
    "MWOAUTH_CONSUMER_KEY": "",
    "MWOAUTH_CONSUMER_SECRET": "",
    "CLIENT_HOMEPAGE": "http://localhost:5173/#/",
}

# Development environment with OAuth credentials configured.
DEV_WITH_CREDS_SETTINGS = {
    "ENV": Environment.DEVELOPMENT,
    "MWOAUTH_CONSUMER_KEY": "dev_consumer_key",
    "MWOAUTH_CONSUMER_SECRET": "dev_consumer_secret",
    "CLIENT_HOMEPAGE": "http://localhost:5173/#/",
}


class IdentifyTest(BaseWebTestcase):

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_initiate_authorized_user(self):
        self.app = create_app(session_type="filesystem")
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
            rv = client.get("/v1/oauth/initiate")
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual("http://localhost:5173/#/", rv.location)

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_initiate_unauthorized_user(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["request_token"] = REQUEST_TOKEN
            rv = client.get("/v1/oauth/initiate")
            self.assertEqual(REDIRECT, rv.location)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_initiate_authorized_user_with_next_path(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
            rv = client.get("/v1/oauth/initiate?next=update")
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual(f"http://localhost:5173/#/update", rv.location)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_initiate_authorized_user_with_next_query(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
            rv = client.get(
                "/v1/oauth/initiate?next=selections%2Fnew%3Fsource%3Dwikiproject_query"
                "%26wikiproject%3DAlien"
            )
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual(
                "http://localhost:5173/#/selections/new"
                "?source=wikiproject_query&wikiproject=Alien",
                rv.location,
            )

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_initiate_authorized_user_with_leading_slash_and_query(self):
        self.app = create_app()
        with self.app.test_client() as client:
            for next_arg, expected in [
                ("/update", "http://localhost:5173/#/update"),
                (
                    "selections/new?source=petscan",
                    "http://localhost:5173/#/selections/new?source=petscan",
                ),
                ("/", "http://localhost:5173/#/"),
            ]:
                with self.subTest(next_arg=next_arg):
                    with client.session_transaction() as sess:
                        sess["user"] = USER
                    rv = client.get(f"/v1/oauth/initiate?next={next_arg}")
                    self.assertEqual("302 FOUND", rv.status)
                    self.assertEqual(expected, rv.location)

    def test_initiate_rejects_open_redirect_next_paths(self):
        malicious_next_values = [
            "https://evil.com",
            "http://evil.com/login",
            "//evil.com",
            "///evil.com",
            r"/\evil.com",
            r"\\evil.com",
            ".evil.com",
            "@evil.com",
            ":8080@evil.com",
            "javascript:alert(1)",
            "https:evil.com",
            "../other",
            "a/../b",
            "update\r\nLocation: https://evil.com",
        ]
        homepages = [
            "http://localhost:5173/#/",
            "https://wp1.openzim.org/",
            "https://wp1.openzim.org",
        ]
        for homepage in homepages:
            settings = {**TEST_OAUTH_SETTINGS, "CLIENT_HOMEPAGE": homepage}
            with override_settings(**settings):
                app = create_app()
                with app.test_client() as client:
                    for next_arg in malicious_next_values:
                        with self.subTest(homepage=homepage, next_arg=next_arg):
                            with client.session_transaction() as sess:
                                sess["user"] = USER
                            rv = client.get(
                                "/v1/oauth/initiate",
                                query_string={"next": next_arg},
                            )
                            self.assertEqual("302 FOUND", rv.status)
                            self.assertEqual(homepage, rv.location)

    def test_initiate_single_leading_slash_without_fragment_homepage(self):
        for homepage, expected in [
            ("https://wp1.openzim.org/", "https://wp1.openzim.org/evil.com"),
            ("https://wp1.openzim.org", "https://wp1.openzim.org/evil.com"),
        ]:
            settings = {**TEST_OAUTH_SETTINGS, "CLIENT_HOMEPAGE": homepage}
            with override_settings(**settings):
                app = create_app()
                with app.test_client() as client:
                    with client.session_transaction() as sess:
                        sess["user"] = USER
                    rv = client.get("/v1/oauth/initiate?next=/evil.com")
                    self.assertEqual("302 FOUND", rv.status)
                    self.assertEqual(expected, rv.location)

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_complete_ignores_unsafe_session_next_path(self):
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["request_token"] = REQUEST_TOKEN
                sess["next_path"] = "https://evil.com"
            rv = client.get("/v1/oauth/complete?query_string")
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual("http://localhost:5173/#/", rv.location)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_initiate_whitespace_next_path_redirects_to_homepage(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
            rv = client.get("/v1/oauth/initiate?next=   ")
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual("http://localhost:5173/#/", rv.location)

    @override_settings(**{**TEST_OAUTH_SETTINGS, "CLIENT_HOMEPAGE": None})
    def test_initiate_missing_homepage_falls_back_to_root(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
            rv = client.get("/v1/oauth/initiate?next=https://evil.com")
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual("/", rv.location)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_complete_unauthorized_user(self):
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/oauth/complete")
            self.assertEqual("404 NOT FOUND", rv.status)

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_complete_authorized_user_email(self):
        self.app = create_app()
        user_id = USER["identity"]["sub"]
        with self.override_db(self.app), self.app.test_client() as client:
            with self.app.app_context():
                with self.wp10db.cursor() as cursor:
                    cursor.execute(
                        "INSERT INTO users (u_id, u_username, u_email) VALUES (%s, %s, %s)",
                        (user_id, "overwrite", "test@test.it"),
                    )
                    self.wp10db.commit()
            with client.session_transaction() as sess:
                sess["request_token"] = REQUEST_TOKEN
            client.get("/v1/oauth/complete?query_string")

            with self.wp10db.cursor() as cursor:
                cursor.execute("SELECT * FROM users WHERE u_id = %s", (user_id))
                row = cursor.fetchone()
                self.assertIsNotNone(row)
                # should overwrite username and email
                self.assertEqual("WP1_user", row["u_username"].decode("utf-8"))
                self.assertEqual("wp1user@email.ch", row["u_email"].decode("utf-8"))

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_complete_authorized_user(self):
        self.app = create_app()
        user_id = USER["identity"]["sub"]
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["request_token"] = REQUEST_TOKEN
            client.get("/v1/oauth/complete?query_string")

            with self.wp10db.cursor() as cursor:
                cursor.execute("SELECT * FROM users WHERE u_id = %s", (user_id))
                row = cursor.fetchone()
                self.assertIsNotNone(row)
                self.assertEqual("wp1user@email.ch", row["u_email"].decode("utf-8"))

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_complete_coerces_deserialized_request_token(self):
        # flask-session >= 0.6 serializes sessions as JSON (msgspec), so the
        # RequestToken namedtuple stored by /initiate round-trips as a plain
        # list. /complete must rebuild a RequestToken before calling mwoauth,
        # which does request_token.key.
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["request_token"] = ["request_token", "request_token_secret"]
            rv = client.get("/v1/oauth/complete?query_string")
            self.assertEqual("302 FOUND", rv.status)
            token = handshaker.complete.call_args[0][0]
            self.assertIsInstance(token, RequestToken)
            self.assertEqual("request_token", token.key)

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_complete_authorized_user_with_next_path(self):
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["request_token"] = REQUEST_TOKEN
                sess["next_path"] = "update"
            rv = client.get("/v1/oauth/complete?query_string")
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual(f"http://localhost:5173/#/update", rv.location)
            wp10db = get_db("wp10db")
            with wp10db.cursor() as cursor:
                cursor.execute("SELECT * FROM users WHERE u_id = 1234")
                self.assertNotEqual(None, cursor.fetchone())

    @override_settings(**TEST_OAUTH_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_initiate_then_complete_with_next_query(self):
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/oauth/initiate?next=selections%2Fnew%3Fsource%3Dwikiproject_query"
                "%26wikiproject%3DAlien"
            )
            self.assertEqual(REDIRECT, rv.location)
            rv = client.get("/v1/oauth/complete?query_string")
            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual(
                "http://localhost:5173/#/selections/new"
                "?source=wikiproject_query&wikiproject=Alien",
                rv.location,
            )

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_identify_authorized_user(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
            rv = client.get("/v1/oauth/identify")
            self.assertEqual({"username": "WP1_user"}, rv.get_json())

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_identify_unauthorized_user(self):
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/oauth/identify")
            self.assertEqual("401 UNAUTHORIZED", rv.status)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_logout_authorized_user(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
                sess["next_path"] = "/"
            rv = client.post("/v1/oauth/logout")
            self.assertEqual(200, rv.status_code)
            self.assertEqual(401, client.get("/v1/oauth/identify").status_code)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_logout_unauthorized_user(self):
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.post("/v1/oauth/logout")
            self.assertEqual("401 UNAUTHORIZED", rv.status)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_email_unauthorized_user(self):
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/oauth/email")
            self.assertEqual("401 UNAUTHORIZED", rv.status)

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_email_authorized_user_with_email_in_session(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = USER
            rv = client.get("/v1/oauth/email")
            self.assertEqual({"email": USER["identity"]["email"]}, rv.get_json())

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_email_authorized_user_without_session_exists_in_db(self):
        self.app = create_app()
        user_id = USER["identity"]["sub"]
        with self.override_db(self.app), self.app.test_client() as client:
            # seed database with an email
            with self.app.app_context():
                with self.wp10db.cursor() as cursor:
                    cursor.execute(
                        "INSERT INTO users (u_id, u_username, u_email) VALUES (%s, %s, %s)",
                        (user_id, "someuser", "dbemail@domain.com"),
                    )
                    self.wp10db.commit()
            with client.session_transaction() as sess:
                sess["user"] = {
                    "access_token": USER["access_token"],
                    "identity": {
                        "username": USER["identity"]["username"],
                        "sub": user_id,
                    },
                }
            rv = client.get("/v1/oauth/email")
            self.assertEqual({"email": "dbemail@domain.com"}, rv.get_json())

    @override_settings(**TEST_OAUTH_SETTINGS)
    def test_email_authorized_user_without_session_not_in_db(self):
        self.app = create_app()
        user_id = USER["identity"]["sub"]
        with self.override_db(self.app), self.app.test_client() as client:
            # do not insert any user row
            with client.session_transaction() as sess:
                sess["user"] = {
                    "access_token": USER["access_token"],
                    "identity": {
                        "username": USER["identity"]["username"],
                        "sub": user_id,
                    },
                }
            rv = client.get("/v1/oauth/email")
            self.assertEqual({"email": None}, rv.get_json())


class DevelopmentModeTest(BaseWebTestcase):
    """tests for the development mode OAuth bypass functionality."""

    @override_settings(**DEV_NO_CREDS_SETTINGS)
    def test_initiate_dev_mode_no_creds_redirects_to_homepage(self):
        """Test : dev + no Creds redirects to homepage and creates user."""
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/oauth/initiate")

            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual("http://localhost:5173/#/", rv.location)

            with self.wp10db.cursor() as cursor:
                cursor.execute(
                    "SELECT * FROM users WHERE u_id = %s", ("dev_user_12345",)
                )
                row = cursor.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(b"dev_user", row["u_username"])
            self.assertEqual(b"dev_user@example.com", row["u_email"])

    @override_settings(**DEV_NO_CREDS_SETTINGS)
    def test_initiate_dev_mode_no_creds_with_next_path(self):
        """Test : dev + No Creds redirects to next_path."""
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/oauth/initiate?next=update")

            self.assertEqual("302 FOUND", rv.status)
            self.assertEqual("http://localhost:5173/#/update", rv.location)

    @override_settings(**DEV_NO_CREDS_SETTINGS)
    def test_initiate_dev_mode_no_creds_sets_session(self):
        """Test Case A: Verify session is set correctly by calling identify endpoint."""
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            client.get("/v1/oauth/initiate")

            rv = client.get("/v1/oauth/identify")
            self.assertEqual(200, rv.status_code)
            self.assertEqual({"username": "dev_user"}, rv.get_json())

    @override_settings(**DEV_NO_CREDS_SETTINGS)
    def test_initiate_dev_mode_idempotency(self):
        """Test  :  hitting initiate twice doesn't crash or duplicate rows."""
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv1 = client.get("/v1/oauth/initiate")
            self.assertEqual("302 FOUND", rv1.status)

            rv2 = client.get("/v1/oauth/initiate")
            self.assertEqual("302 FOUND", rv2.status)

            with self.wp10db.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) as cnt FROM users WHERE u_id = %s",
                    ("dev_user_12345",),
                )
                count = cursor.fetchone()["cnt"]
            self.assertEqual(1, count)

    @override_settings(**DEV_NO_CREDS_SETTINGS)
    def test_initiate_dev_mode_multiple_sessions_same_user(self):
        """Test : different sessions hitting initiate don't duplicate users."""
        self.app = create_app()
        with self.override_db(self.app):
            with self.app.test_client() as client1:
                rv1 = client1.get("/v1/oauth/initiate")
                self.assertEqual("302 FOUND", rv1.status)

            with self.app.test_client() as client2:
                rv2 = client2.get("/v1/oauth/initiate")
                self.assertEqual("302 FOUND", rv2.status)

            with self.wp10db.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) as cnt FROM users WHERE u_id = %s",
                    ("dev_user_12345",),
                )
                count = cursor.fetchone()["cnt"]
            self.assertEqual(1, count)

    @override_settings(**DEV_WITH_CREDS_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_initiate_dev_mode_with_creds_redirects_to_oauth(self):
        """Test : dev + With Creds redirects to the external OAuth provider."""
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/oauth/initiate")

            self.assertEqual(REDIRECT, rv.location)

    @override_settings(**DEV_WITH_CREDS_SETTINGS)
    @patch("wp1.web.oauth.get_handshaker", lambda: handshaker)
    def test_initiate_dev_mode_with_creds_does_not_create_fake_user(self):
        """Test  : dev + Creds does not create fake dev user in DB."""
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            client.get("/v1/oauth/initiate")

            with self.wp10db.cursor() as cursor:
                cursor.execute(
                    "SELECT * FROM users WHERE u_id = %s", ("dev_user_12345",)
                )
                row = cursor.fetchone()
            self.assertIsNone(row)
