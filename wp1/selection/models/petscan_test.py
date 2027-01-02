import io
from unittest.mock import MagicMock, call, patch

import requests

from wp1.base_db_test import BaseWpOneDbTest, get_first_selection
from wp1.exceptions import Wp1FatalSelectionError, Wp1RetryableSelectionError
from wp1.models.wp10.builder import Builder
from wp1.selection.models.petscan import MAX_REDIRECTS, Builder as PetscanBuilder


class PetscanBuilderTest(BaseWpOneDbTest):

    mock_response = [b"Foo", b"Bar"]

    def setUp(self):
        super().setUp()
        self.s3 = MagicMock()
        self.builder_model = Builder(
            b_id=b"1a-2b-3c-4d",
            b_name=b"Petscan Builder",
            b_user_id=1234,
            b_project=b"en.wikipedia.fake",
            b_model=b"wp1.selection.models.petscan",
            b_params='{"url":"https://petscan.wmcloud.org/?psid=552"}',
        )
        self.builder = PetscanBuilder()

    @patch("wp1.selection.models.petscan.requests.get")
    def test_materialize(self, mock_requests_get):
        mock_requests_get.return_value.status_code = 200
        mock_requests_get.return_value.iter_lines.return_value = self.mock_response

        self.builder.materialize(
            self.s3, self.wp10db, self.builder_model, "text/tab-separated-values", 1
        )
        actual = get_first_selection(self.wp10db)
        self.assertEqual(actual.s_content_type, b"text/tab-separated-values")
        self.assertEqual(actual.s_builder_id, b"1a-2b-3c-4d")

    @patch("wp1.selection.models.petscan.requests.get")
    def test_materialize_plain_text(self, mock_requests_get):
        response = requests.Response()
        response.status_code = 200
        response.encoding = "ISO-8859-1"
        response.raw = io.BytesIO("São Paulo\r\n\r\nNew York\r\n".encode("utf-8"))
        mock_requests_get.return_value = response

        self.builder.materialize(
            self.s3, self.wp10db, self.builder_model, "text/tab-separated-values", 1
        )

        actual = get_first_selection(self.wp10db)
        self.assertEqual(actual.s_article_count, 2)
        self.assertEqual(
            self.s3.upload_fileobj.call_args[0][0].read(),
            "São_Paulo\nNew_York".encode("utf-8"),
        )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_materialize_blank_response(self, mock_requests_get):
        response = requests.Response()
        response.status_code = 200
        response.raw = io.BytesIO(b"\r\n \n")
        mock_requests_get.return_value = response

        self.builder.materialize(
            self.s3, self.wp10db, self.builder_model, "text/tab-separated-values", 1
        )

        self.assertEqual(get_first_selection(self.wp10db).s_status, b"FAILED")
        self.s3.upload_fileobj.assert_not_called()

    @patch("wp1.selection.models.petscan.requests.get")
    def test_materialize_interrupted_response(self, mock_requests_get):
        def stream(*args, **kwargs):
            yield b"Paris\n"
            raise requests.exceptions.ChunkedEncodingError()

        response = requests.Response()
        response.status_code = 200
        response.raw = MagicMock()
        response.raw.stream.side_effect = stream
        mock_requests_get.return_value = response

        self.builder.materialize(
            self.s3, self.wp10db, self.builder_model, "text/tab-separated-values", 1
        )

        self.assertEqual(get_first_selection(self.wp10db).s_status, b"CAN_RETRY")
        self.s3.upload_fileobj.assert_not_called()
        response.raw.close.assert_called_once()

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build(self, mock_requests_get):
        mock_requests_get.return_value.status_code = 200
        mock_requests_get.return_value.iter_lines.return_value = self.mock_response

        actual = self.builder.build(
            "text/tab-separated-values", url="https://petscan.wmcloud.org/?psid=42"
        )
        self.assertEqual(b"Foo\nBar", actual)

    def test_build_wrong_content_type(self):
        with self.assertRaises(Wp1FatalSelectionError):
            self.builder.build(None, url="https://petscan.wmcloud.org/?psid=42")

    def test_build_missing_url(self):
        with self.assertRaises(Wp1FatalSelectionError):
            self.builder.build("text/tab-separated-values")

    def test_build_url_not_str(self):
        with self.assertRaises(Wp1FatalSelectionError):
            self.builder.build(
                "text/tab-separated-values",
                url=["https://petscan.wmcloud.org/?psid=42"],
            )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_disallowed_url(self, mock_requests_get):
        disallowed_urls = [
            "https://petscan.wmcloud.org.attacker.com/?psid=42",
            "https://petscan.wmcloud.org@169.254.169.254/?psid=42",
            "ftp://petscan.wmcloud.org/?psid=42",
            "not a url",
        ]
        for url in disallowed_urls:
            with self.subTest(url=url):
                with self.assertRaises(Wp1FatalSelectionError):
                    self.builder.build("text/tab-separated-values", url=url)
        mock_requests_get.assert_not_called()

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_no_format(self, mock_requests_get):
        mock_requests_get.return_value.status_code = 200
        mock_requests_get.return_value.iter_lines.return_value = self.mock_response

        self.builder.build(
            "text/tab-separated-values", url="https://petscan.wmcloud.org/?psid=42"
        )
        mock_requests_get.assert_called_with(
            "https://petscan.wmcloud.org/?psid=42&format=plain",
            headers={"User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>"},
            allow_redirects=False,
            stream=True,
        )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_other_format(self, mock_requests_get):
        mock_requests_get.return_value.status_code = 200
        mock_requests_get.return_value.iter_lines.return_value = self.mock_response

        self.builder.build(
            "text/tab-separated-values",
            url="https://petscan.wmcloud.org/?psid=42&format=wiki",
        )
        mock_requests_get.assert_called_with(
            "https://petscan.wmcloud.org/?psid=42&format=plain",
            headers={"User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>"},
            allow_redirects=False,
            stream=True,
        )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_non_200(self, mock_requests_get):
        mock_requests_get.return_value.raise_for_status.side_effect = (
            requests.exceptions.HTTPError
        )
        mock_requests_get.return_value.status_code = 500
        mock_requests_get.return_value.iter_lines.return_value = self.mock_response

        with self.assertRaises(Wp1FatalSelectionError):
            self.builder.build(
                "text/tab-separated-values",
                url="https://petscan.wmcloud.org/?psid=42",
            )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_request_exception(self, mock_requests_get):
        mock_requests_get.side_effect = requests.exceptions.RequestException

        with self.assertRaises(Wp1RetryableSelectionError):
            self.builder.build(
                "text/tab-separated-values",
                url="https://petscan.wmcloud.org/?psid=42",
            )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_follows_allowed_redirect(self, mock_requests_get):
        redirect_resp = MagicMock()
        redirect_resp.status_code = 301
        redirect_resp.headers = {
            "Location": "https://petscan.wmcloud.org/?psid=42&format=plain"
        }
        final_resp = MagicMock()
        final_resp.status_code = 200
        final_resp.iter_lines.return_value = self.mock_response
        mock_requests_get.side_effect = [redirect_resp, final_resp]

        actual = self.builder.build(
            "text/tab-separated-values", url="http://petscan.wmcloud.org/?psid=42"
        )
        self.assertEqual(b"Foo\nBar", actual)
        redirect_resp.close.assert_called_once()
        final_resp.close.assert_called_once()
        self.assertEqual(
            mock_requests_get.call_args_list,
            [
                call(
                    "http://petscan.wmcloud.org/?psid=42&format=plain",
                    headers={
                        "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>"
                    },
                    allow_redirects=False,
                    stream=True,
                ),
                call(
                    "https://petscan.wmcloud.org/?psid=42&format=plain",
                    headers={
                        "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>"
                    },
                    allow_redirects=False,
                    stream=True,
                ),
            ],
        )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_rejects_disallowed_redirect(self, mock_requests_get):
        disallowed_targets = [
            "http://169.254.169.254/latest/meta-data/",
            "https://petscan.wmcloud.org.attacker.com/",
            "https://petscan.wmcloud.org@169.254.169.254/",
            "//evil.com/steal",
            "http://petscan.wmcloud.org/?psid=42&format=plain",
        ]
        for target in disallowed_targets:
            with self.subTest(target=target):
                mock_requests_get.reset_mock()
                redirect_resp = MagicMock()
                redirect_resp.status_code = 302
                redirect_resp.headers = {"Location": target}
                mock_requests_get.return_value = redirect_resp

                with self.assertRaises(Wp1FatalSelectionError):
                    self.builder.build(
                        "text/tab-separated-values",
                        url="https://petscan.wmcloud.org/?psid=42",
                    )
                mock_requests_get.assert_called_once()

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_redirect_without_location(self, mock_requests_get):
        redirect_resp = MagicMock()
        redirect_resp.status_code = 302
        redirect_resp.headers = {}
        mock_requests_get.return_value = redirect_resp

        with self.assertRaises(Wp1FatalSelectionError):
            self.builder.build(
                "text/tab-separated-values",
                url="https://petscan.wmcloud.org/?psid=42",
            )

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_too_many_redirects(self, mock_requests_get):
        redirect_resp = MagicMock()
        redirect_resp.status_code = 302
        redirect_resp.headers = {
            "Location": "https://petscan.wmcloud.org/?psid=42&format=plain"
        }
        mock_requests_get.return_value = redirect_resp

        with self.assertRaises(Wp1FatalSelectionError):
            self.builder.build(
                "text/tab-separated-values",
                url="https://petscan.wmcloud.org/?psid=42",
            )
        self.assertEqual(mock_requests_get.call_count, MAX_REDIRECTS + 1)

    def test_validate(self):
        for url in (
            "https://petscan.wmcloud.org/?psid=42&format=wiki",
            "http://petscan.wmcloud.org/?psid=42",
            "HTTPS://PETSCAN.WMCLOUD.ORG/?psid=42",
        ):
            with self.subTest(url=url):
                actual = self.builder.validate(url=url)
                self.assertEqual(("", "", []), actual)

    def test_validate_missing_url(self):
        actual = self.builder.validate()
        self.assertEqual(("", "", ["Missing URL parameter"]), actual)

    def test_validate_url_not_str(self):
        actual = self.builder.validate(url=123)
        self.assertEqual(("", "", ["URL parameter must be a string"]), actual)

    def test_validate_not_a_url(self):
        actual = self.builder.validate(url="http:// foo bar [baz]")
        self.assertEqual(
            ("", "http:// foo bar [baz]", ["That doesn't look like a valid URL."]),
            actual,
        )

    def test_validate_not_a_petscan_url(self):
        invalid_urls = [
            "http://en.wikipedia.org/",
            "https://petscan.wmcloud.org.attacker.com/?psid=42",
            "https://attacker.petscan.wmcloud.org/?psid=42",
            "https://petscan.wmcloud.org@169.254.169.254/?psid=42",
            "https://user:pass@petscan.wmcloud.org/?psid=42",
            "https://@petscan.wmcloud.org/?psid=42",
            "ftp://petscan.wmcloud.org/?psid=42",
            "https://petscan.wmcloud.org:8443/?psid=42",
        ]
        for url in invalid_urls:
            with self.subTest(url=url):
                actual = self.builder.validate(url=url)
                self.assertEqual(
                    (
                        "",
                        url,
                        ["Only URLs that lead to petscan.wmcloud.org are allowed."],
                    ),
                    actual,
                )

    def test_validate_url_with_whitespace(self):
        """Test that URLs with leading/trailing whitespace are trimmed and validated."""
        actual = self.builder.validate(url="  https://petscan.wmcloud.org/?psid=42  ")
        self.assertEqual(("", "", []), actual)

    def test_is_allowed_petscan_url_invalid_port(self):
        import urllib.parse

        parsed = urllib.parse.urlparse("https://petscan.wmcloud.org:99999/")
        self.assertFalse(self.builder._is_allowed_petscan_url(parsed))

    @patch("wp1.selection.models.petscan.requests.get")
    def test_build_url_with_whitespace(self, mock_requests_get):
        """Test that URLs with whitespace are trimmed before building."""
        mock_requests_get.return_value.status_code = 200
        mock_requests_get.return_value.iter_lines.return_value = self.mock_response

        actual = self.builder.build(
            "text/tab-separated-values",
            url="  https://petscan.wmcloud.org/?psid=42  ",
        )
        self.assertEqual(b"Foo\nBar", actual)
