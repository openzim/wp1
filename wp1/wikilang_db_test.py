import unittest
from unittest.mock import patch

import wp1.wikilang_db


class WikiLangDbTest(unittest.TestCase):

    @patch("wp1.wikilang_db.db_connect")
    def test_connect(self, mock_connect):
        wp1.wikilang_db.connect("fr")

        mock_connect.assert_called_once_with(
            "WIKIDB", host="frwiki.analytics.db.svc.eqiad.wmflabs", db="frwiki_p"
        )

    @patch("wp1.wikilang_db.db_connect")
    def test_connect_hyphenated(self, mock_connect):
        wp1.wikilang_db.connect("zh-min-nan")

        mock_connect.assert_called_once_with(
            "WIKIDB",
            host="zh_min_nanwiki.analytics.db.svc.eqiad.wmflabs",
            db="zh_min_nanwiki_p",
        )

    @patch("wp1.wikilang_db.db_connect")
    def test_connect_be_tarask(self, mock_connect):
        wp1.wikilang_db.connect("be-tarask")

        mock_connect.assert_called_once_with(
            "WIKIDB",
            host="be_x_oldwiki.analytics.db.svc.eqiad.wmflabs",
            db="be_x_oldwiki_p",
        )
