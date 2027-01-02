import json
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import requests

from wp1.config import override_settings
from wp1.web.base_web_testcase import BaseWebTestcase

USER = {
    # How the session stores mwoauth's AccessToken namedtuple.
    "access_token": ["access_key", "access_secret"],
    "identity": {"username": "WP1_user", "sub": "1234"},
}


def api_response(body):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(body).encode("utf-8")
    return response


def api_error(code):
    return api_response({"error": {"code": code, "info": "info", "*": ""}})


def entry(title, project="https://en.wikipedia.org"):
    return {"id": 1, "listId": 7, "project": project, "title": title}


@override_settings(MWOAUTH_CONSUMER_KEY="key", MWOAUTH_CONSUMER_SECRET="secret")
class ReadingListsTest(BaseWebTestcase):

    def setUp(self):
        super().setUp()
        send_patch = patch("requests.Session.send")
        self.send = send_patch.start()
        self.addCleanup(send_patch.stop)

    def get(self, path, user=USER):
        with self.override_db(self.app), self.app.test_client() as client:
            if user:
                with client.session_transaction() as sess:
                    sess["user"] = user
            return client.get(path)

    def sent_params(self, index):
        request = self.send.call_args_list[index].args[0]
        return parse_qs(urlparse(request.url).query)

    def test_lists(self):
        self.send.return_value = api_response(
            {
                "query": {
                    "readinglists": [
                        {"id": 7, "name": "default", "default": "", "size": 2},
                        {"id": 8, "name": "Birds", "size": 5},
                    ]
                }
            }
        )
        rv = self.get("/v1/reading-lists/")
        self.assertEqual(200, rv.status_code)
        self.assertEqual(
            {
                "lists": [
                    {"id": 7, "name": "default", "is_default": True, "size": 2},
                    {"id": 8, "name": "Birds", "is_default": False, "size": 5},
                ]
            },
            rv.get_json(),
        )
        authorization = self.send.call_args.args[0].headers["Authorization"]
        if isinstance(authorization, bytes):
            authorization = authorization.decode("utf-8")
        self.assertIn('oauth_consumer_key="key"', authorization)
        self.assertIn('oauth_token="access_key"', authorization)

    def test_user_without_lists(self):
        self.send.return_value = api_error("readinglists-db-error-not-set-up")
        rv = self.get("/v1/reading-lists/")
        self.assertEqual({"lists": []}, rv.get_json())

    def test_articles_follow_continuation_and_skip_other_wikis(self):
        self.send.side_effect = [
            api_response(
                {
                    "continue": {"rlecontinue": "B|2", "continue": "-||"},
                    "query": {
                        "readinglistentries": [
                            entry("Bald eagle"),
                            entry("Adler", "https://de.wikipedia.org"),
                        ]
                    },
                }
            ),
            api_response({"query": {"readinglistentries": [entry("Café")]}}),
        ]
        rv = self.get("/v1/reading-lists/7/articles?project=en.wikipedia.org")
        self.assertEqual(200, rv.status_code)
        self.assertEqual(
            {"articles": ["Bald_eagle", "Café"], "skipped": 1}, rv.get_json()
        )
        self.assertEqual(["7"], self.sent_params(0)["rlelists"])
        self.assertEqual(["B|2"], self.sent_params(1)["rlecontinue"])

    def test_articles_requires_project(self):
        rv = self.get("/v1/reading-lists/7/articles")
        self.assertEqual(400, rv.status_code)
        self.send.assert_not_called()

    def test_api_errors(self):
        for code, status in (
            ("permissiondenied", 403),
            ("mwoauth-invalid-authorization", 403),
            ("readinglists-db-error-no-such-list", 404),
            ("readinglists-db-error-not-own-list", 404),
            ("internal_api_error", 502),
        ):
            with self.subTest(code=code):
                self.send.return_value = api_error(code)
                rv = self.get("/v1/reading-lists/7/articles?project=en.wikipedia.org")
                self.assertEqual(status, rv.status_code)

    def test_wikipedia_unreachable(self):
        self.send.side_effect = requests.exceptions.ConnectTimeout()
        with patch("mwclient.sleep.time.sleep"):
            rv = self.get("/v1/reading-lists/")
        self.assertEqual(502, rv.status_code)

    def test_fake_development_user(self):
        user = dict(USER, access_token={"key": "k", "secret": "s"})
        with override_settings(MWOAUTH_CONSUMER_KEY="", MWOAUTH_CONSUMER_SECRET=""):
            rv = self.get("/v1/reading-lists/", user=user)
        self.assertEqual(403, rv.status_code)
        self.send.assert_not_called()

    def test_not_logged_in(self):
        rv = self.get("/v1/reading-lists/", user=None)
        self.assertEqual(401, rv.status_code)
        self.send.assert_not_called()
