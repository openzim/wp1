import io
import logging
import urllib.parse
from typing import Any

import requests
import validators

from wp1.constants import WP1_USER_AGENT
from wp1.exceptions import Wp1FatalSelectionError, Wp1RetryableSelectionError
from wp1.selection.abstract_builder import AbstractBuilder

logger = logging.getLogger(__name__)

PETSCAN_HOST = "petscan.wmcloud.org"
MAX_REDIRECTS = 5


class Builder(AbstractBuilder):

    def _is_allowed_petscan_url(self, parsed_url: urllib.parse.ParseResult) -> bool:
        """Return True only for HTTP(S) URLs targeting petscan.wmcloud.org without userinfo."""
        try:
            port = parsed_url.port
        except ValueError:
            return False
        return (
            parsed_url.scheme in ("http", "https")
            and parsed_url.hostname == PETSCAN_HOST
            and parsed_url.username is None
            and parsed_url.password is None
            and (
                port is None
                or (parsed_url.scheme == "http" and port == 80)
                or (parsed_url.scheme == "https" and port == 443)
            )
        )

    def _get_petscan_response(self, url: str) -> requests.Response:
        """Fetch a PetScan URL, validating every redirect target."""
        current_url = url
        for _ in range(MAX_REDIRECTS + 1):
            try:
                resp = requests.get(
                    current_url,
                    headers={"User-Agent": WP1_USER_AGENT},
                    allow_redirects=False,
                    stream=True,
                )
            except requests.exceptions.RequestException as e:
                logger.exception("Could not connect to Petscan server")
                raise Wp1RetryableSelectionError("Could not connect to Petscan") from e

            if 300 <= resp.status_code < 400:
                resp.close()
                location = resp.headers.get("Location")
                if not location:
                    raise Wp1FatalSelectionError(
                        "Petscan server returned a redirect without a location"
                    )
                redirect_url = urllib.parse.urljoin(current_url, location)
                parsed_redirect = urllib.parse.urlparse(redirect_url)
                is_downgrade = (
                    urllib.parse.urlparse(current_url).scheme == "https"
                    and parsed_redirect.scheme != "https"
                )
                if (
                    not validators.url(redirect_url)
                    or not self._is_allowed_petscan_url(parsed_redirect)
                    or is_downgrade
                ):
                    raise Wp1FatalSelectionError(
                        "Petscan server redirected to a disallowed URL"
                    )
                current_url = redirect_url
                continue

            return resp

        raise Wp1FatalSelectionError("Too many redirects from Petscan server")

    def build(self, content_type: str, **params: Any) -> bytes:
        if content_type != "text/tab-separated-values":
            raise Wp1FatalSelectionError("Unrecognized content type")
        if "url" not in params:
            raise Wp1FatalSelectionError("Missing required param: url")
        if not isinstance(params["url"], str):
            raise Wp1FatalSelectionError("Param `url` was not str")

        _, invalid, errors = self.validate(url=params["url"])
        if invalid or errors:
            raise Wp1FatalSelectionError(errors[0])

        url = params["url"].strip()
        parsed_url = urllib.parse.urlparse(url)

        # Set the result data format to plain
        parsed_query = urllib.parse.parse_qs(parsed_url.query)
        parsed_query["format"] = ["plain"]
        final_url = parsed_url._replace(
            query=urllib.parse.urlencode(parsed_query, doseq=True)
        ).geturl()

        resp = self._get_petscan_response(final_url)
        try:
            resp.raise_for_status()
            articles = io.BytesIO()
            for line in resp.iter_lines(chunk_size=65536):
                title = line.strip()
                if not title:
                    continue
                if articles.tell():
                    articles.write(b"\n")
                articles.write(title.replace(b" ", b"_"))
            return articles.getvalue()
        except requests.exceptions.HTTPError as e:
            logger.exception("Error status received from Petscan server")
            raise Wp1FatalSelectionError("Error status from Petscan server") from e
        except requests.exceptions.RequestException as e:
            raise Wp1RetryableSelectionError("Could not read Petscan response") from e
        finally:
            resp.close()

    def validate(
        self, **params: Any
    ) -> tuple[list[str] | str, list[str] | str, list[str]]:
        if "url" not in params:
            return ("", "", ["Missing URL parameter"])
        if not isinstance(params["url"], str):
            return ("", "", ["URL parameter must be a string"])

        url = params["url"].strip()

        if not validators.url(url):
            return ("", url, ["That doesn't look like a valid URL."])

        parsed_url = urllib.parse.urlparse(url)
        if not self._is_allowed_petscan_url(parsed_url):
            return (
                "",
                url,
                ["Only URLs that lead to petscan.wmcloud.org are allowed."],
            )

        return ("", "", [])
