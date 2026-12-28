import unittest
from unittest.mock import MagicMock, patch

import requests

from wp1.selection_tools import wiki
from wp1.selection_tools.models import LangLink


def response(status=200, body=None):
    resp = MagicMock(status_code=status)
    resp.json.return_value = body
    if status >= 400:
        resp.raise_for_status.side_effect = requests.HTTPError(str(status))
    return resp


@patch("wp1.selection_tools.wiki.time.sleep")
class ApiGetTest(unittest.TestCase):
    def _get(self, *responses):
        session = MagicMock()
        session.get.side_effect = responses
        return session, wiki.api_get(session, "https://x/w/api.php", {"a": "1"})

    def test_sends_timeout(self, mock_sleep):
        session, _ = self._get(response(body={"query": {}}))

        self.assertEqual(wiki.API_TIMEOUT, session.get.call_args.kwargs["timeout"])

    def test_retries_transient_failures(self, mock_sleep):
        session, actual = self._get(
            response(503),
            requests.ConnectionError("reset"),
            response(body={"error": {"code": "maxlag"}}),
            response(body={"query": {"ok": 1}}),
        )

        self.assertEqual({"query": {"ok": 1}}, actual)
        self.assertEqual(4, session.get.call_count)

    def test_gives_up_after_the_last_attempt(self, mock_sleep):
        with self.assertRaises(wiki.Wp1ApiError):
            self._get(*[response(503)] * wiki.API_ATTEMPTS)

    def test_api_error_is_raised_not_read_as_empty(self, mock_sleep):
        # The API answers a bad request with HTTP 200 and an error member.
        error = {"error": {"code": "invalidcategory", "info": "Bad title"}}

        with self.assertRaises(wiki.Wp1ApiError):
            self._get(response(body=error))
        mock_sleep.assert_not_called()

    def test_client_error_is_not_retried(self, mock_sleep):
        with self.assertRaises(requests.HTTPError):
            self._get(response(404))
        mock_sleep.assert_not_called()


class GenerateLanglinksTest(unittest.TestCase):
    @patch("wp1.selection_tools.wiki.requests.Session")
    def test_follows_continuation(self, mock_session):
        # lllimit counts the whole batch, so Beta's links come in a second
        # response that continues the first.
        get = mock_session.return_value.__enter__.return_value.get
        get.side_effect = [
            response(
                body={
                    "continue": {"llcontinue": "2|de", "continue": "||"},
                    "query": {
                        "normalized": [{"from": "alpha", "to": "Alpha"}],
                        "pages": {
                            "1": {
                                "title": "Alpha",
                                "langlinks": [{"lang": "fr", "*": "Alpha fr"}],
                            },
                            "2": {"title": "Beta"},
                        },
                    },
                }
            ),
            response(
                body={
                    "query": {
                        "pages": {
                            "1": {"title": "Alpha"},
                            "2": {
                                "title": "Beta",
                                "langlinks": [
                                    {"lang": "de", "*": "Beta de"},
                                    {"lang": "fr", "*": "Bêta"},
                                ],
                            },
                        }
                    }
                }
            ),
        ]

        actual = list(wiki.generate_langlinks("en", ["alpha", "Beta"], ["de", "fr"]))

        self.assertEqual(
            [
                LangLink("alpha", "fr", "Alpha_fr"),
                LangLink("Beta", "de", "Beta_de"),
                LangLink("Beta", "fr", "Bêta"),
            ],
            actual,
        )
        self.assertEqual("2|de", get.call_args_list[1].kwargs["params"]["llcontinue"])
