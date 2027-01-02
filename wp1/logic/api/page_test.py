from datetime import datetime
import time
import unittest
from unittest.mock import MagicMock, patch

import wp1.logic.api.page as api_page


class TestApiPage(unittest.TestCase):

    @patch("wp1.api.site")
    def test_get_redirect(self, patched_site):
        patched_site.api.return_value = {
            "query": {
                "redirects": [
                    {
                        "to": "Foo Bar Baz",
                    }
                ],
                "pages": {
                    "Foo Bar": {
                        "ns": 0,
                        "title": "Foo Bar Baz",
                        "revisions": [
                            {
                                "timestamp": "2018-12-25T01:02:03Z",
                            }
                        ],
                    }
                },
            }
        }

        actual = api_page.get_redirect("0:Foo_Bar")
        self.assertEqual(0, actual["ns"])
        self.assertEqual("Foo_Bar_Baz", actual["title"])
        self.assertEqual(datetime(2018, 12, 25, 1, 2, 3), actual["timestamp_dt"])

    def _redirect_response(self, ns, title):
        return {
            "query": {
                "redirects": [{"to": title}],
                "pages": {
                    "123": {
                        "ns": ns,
                        "title": title,
                        "revisions": [{"timestamp": "2018-12-25T01:02:03Z"}],
                    }
                },
            }
        }

    @patch("wp1.api.site")
    def test_get_redirect_replace_namespace(self, patched_site):
        patched_site.api.return_value = self._redirect_response(
            118, "Draft:Foo Bar Baz"
        )

        actual = api_page.get_redirect("Foo_Bar")
        self.assertEqual(118, actual["ns"])
        self.assertEqual("Foo_Bar_Baz", actual["title"])

    @patch("wp1.api.site")
    def test_get_redirect_main_namespace_keeps_colon(self, patched_site):
        patched_site.api.return_value = self._redirect_response(
            0, "Star Wars: Episode I"
        )

        actual = api_page.get_redirect("Episode_I")
        self.assertEqual(0, actual["ns"])
        self.assertEqual("Star_Wars:_Episode_I", actual["title"])

    @patch("wp1.api.site")
    def test_get_redirect_interwiki(self, patched_site):
        patched_site.api.return_value = {
            "query": {
                "redirects": [
                    {
                        "from": "Foo Bar",
                        "to": "wikt:Foo Bar Baz",
                        "tointerwiki": "wikt",
                    }
                ],
                "interwiki": [{"title": "wikt:Foo Bar Baz", "iw": "wikt"}],
            }
        }

        actual = api_page.get_redirect("Foo_Bar")
        self.assertIsNone(actual)

    @patch("wp1.api.site")
    def test_get_moves(self, patched_site):
        patched_site.logevents.return_value = [
            {
                "params": {
                    "target_ns": 0,
                    "target_title": "Foo Bar Baz",
                },
                "timestamp": time.gmtime(1545699723),
            }
        ]

        actual = api_page.get_moves("0:Foo_Bar")
        self.assertIsNotNone(actual)
        self.assertEqual(1, len(actual))
        self.assertEqual(0, actual[0]["ns"])
        self.assertEqual("Foo_Bar_Baz", actual[0]["title"])
        self.assertEqual(datetime(2018, 12, 25, 1, 2, 3), actual[0]["timestamp_dt"])

    @patch("wp1.api.site")
    def test_get_move_replace_namespace(self, patched_site):
        patched_site.logevents.return_value = [
            {
                "params": {
                    "target_ns": 14,
                    "target_title": "Category:Foo Bar Baz",
                },
                "timestamp": time.gmtime(1545699723),
            }
        ]
        actual = api_page.get_moves("14:Foo_Bar")
        self.assertIsNotNone(actual)
        self.assertEqual(1, len(actual))
        self.assertEqual(14, actual[0]["ns"])
        self.assertEqual("Foo_Bar_Baz", actual[0]["title"])
        self.assertEqual(datetime(2018, 12, 25, 1, 2, 3), actual[0]["timestamp_dt"])

    def test_get_redirect_and_moves_see_site_assigned_by_login(self):
        fake_site = MagicMock()
        fake_site.logged_in = True
        fake_site.api.return_value = self._redirect_response(0, "Target Page")
        fake_site.logevents.return_value = [
            {
                "params": {"target_ns": 0, "target_title": "Target Page"},
                "timestamp": time.gmtime(1545699723),
            }
        ]

        import wp1.api as api

        def fake_login():
            api.site = fake_site
            return True

        with patch("wp1.api.site", None), patch(
            "wp1.api.login", side_effect=fake_login
        ):
            redir = api_page.get_redirect("Old_Page")
            self.assertIsNotNone(redir)
            self.assertEqual("Target_Page", redir["title"])

        with patch("wp1.api.site", None), patch(
            "wp1.api.login", side_effect=fake_login
        ):
            moves = api_page.get_moves("Old_Page")
            self.assertIsNotNone(moves)
            self.assertEqual("Target_Page", moves[0]["title"])

    @patch("wp1.api.site")
    def test_get_redirect_missing_target_or_empty_redirects(self, patched_site):
        for payload in (
            {"query": {"redirects": []}},
            {
                "query": {
                    "redirects": [{"to": "Missing Page"}],
                    "pages": {"-1": {"ns": 0, "title": "Missing Page", "missing": ""}},
                }
            },
            {"query": {"redirects": [{"to": "No Pages"}]}},
        ):
            with self.subTest(payload=payload):
                patched_site.api.return_value = payload
                self.assertIsNone(api_page.get_redirect("Old_Page"))
