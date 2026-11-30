import unittest
from unittest.mock import MagicMock, patch

import pymysql.cursors
import pymysql.err
import socks

from wp1.config import override_settings
from wp1.environment import Environment


class DbTest(unittest.TestCase):

    def test_connect_works(self):
        from wp1.db import connect

        self.assertIsNotNone(connect("WP10DB"))
        self.assertIsNotNone(connect("WIKIDB"))

    def test_exception_thrown_with_unknown_db_name(self):
        from wp1.db import connect

        with self.assertRaises(ValueError):
            connect("NOT_A_DB")

    @patch("wp1.db.pymysql.connect")
    @patch("wp1.db.time.sleep")
    def test_retries_four_times_failure(self, patched_sleep, patched_pymysql):
        from wp1.db import connect

        patched_pymysql.side_effect = pymysql.err.InternalError()
        with self.assertRaises(pymysql.err.InternalError):
            connect("WP10DB")
        self.assertEqual(5, patched_pymysql.call_count)

    @patch("wp1.db.pymysql.connect")
    @patch("wp1.db.socks.socksocket")
    @override_settings(ENV=Environment.DEVELOPMENT)
    def test_socks_proxy(self, mock_socket, mock_connect):
        from wp1.db import connect

        socket = MagicMock()
        mock_socket.return_value = socket
        conn = MagicMock()
        mock_connect.return_value = conn

        connect("WIKIDB", host="foo.wikimedia.cloud", port=6000)

        socket.set_proxy.assert_called_once_with(socks.SOCKS5, "localhost")
        socket.connect.assert_called_once_with(("foo.wikimedia.cloud", 6000))
        defer = mock_connect.call_args.kwargs.get("defer_connect")
        self.assertTrue(defer)
        conn.connect.assert_called_once_with(sock=socket)

    @patch("wp1.db.pymysql.connect")
    @patch("wp1.db.socks.socksocket")
    @override_settings(ENV=Environment.DEVELOPMENT)
    def test_socks_proxy_not_used(self, mock_socket, mock_connect):
        from wp1.db import connect

        connect("WP10DB")
        mock_socket.assert_not_called()
        mock_connect.assert_called_once()

    @patch("wp1.db.pymysql.connect")
    def test_bytes_by_default(self, mock_connect):
        from wp1.db import connect

        connect("WP10DB")
        kwargs = mock_connect.call_args.kwargs
        self.assertIsNone(kwargs["charset"])
        self.assertFalse(kwargs["use_unicode"])
        self.assertIs(pymysql.cursors.SSDictCursor, kwargs["cursorclass"])

    @patch("wp1.db.pymysql.connect")
    def test_decode_text(self, mock_connect):
        from wp1.db import DecodingSSDictCursor, connect

        connect("WP10DB", decode_text=True)
        kwargs = mock_connect.call_args.kwargs
        self.assertEqual("utf8mb4", kwargs["charset"])
        self.assertTrue(kwargs["use_unicode"])
        self.assertIs(DecodingSSDictCursor, kwargs["cursorclass"])
        self.assertNotIn("decode_text", kwargs)

    @patch("wp1.db.pymysql.connect")
    def test_decode_text_overrides_win(self, mock_connect):
        from wp1.db import connect

        connect("WP10DB", decode_text=True, cursorclass=pymysql.cursors.DictCursor)
        kwargs = mock_connect.call_args.kwargs
        self.assertIs(pymysql.cursors.DictCursor, kwargs["cursorclass"])
