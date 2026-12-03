import logging
import time
from collections.abc import Generator
from collections import deque
from typing import Any

import requests

from wp1.constants import WP1_USER_AGENT
from wp1.exceptions import Wp1Error
from wp1.selection_tools.models import LangLink

logger = logging.getLogger(__name__)

# Attempts per API request, waiting 1, 2, 3, then 4 seconds between them, as
# the Perl's Mediawiki.pm did.
API_ATTEMPTS = 5
# (connect, read) seconds; a stalled request would otherwise hang the build.
API_TIMEOUT = (10, 60)
# API error codes that mean "try again later" rather than a bad request.
RETRYABLE_API_ERRORS = {"maxlag", "ratelimited", "readonly"}


class Wp1ApiError(Wp1Error):
    pass


class _RetryableApiError(Exception):
    pass


def api_get(
    session: requests.Session, url: str, params: dict[str, str]
) -> dict[str, Any]:
    """GET a MediaWiki API query and return its JSON, retrying transient errors.

    The API reports errors with HTTP 200 and an "error" member, so a body is
    only returned once it has none: an error must not read as an empty result.
    """
    for attempt in range(1, API_ATTEMPTS + 1):
        try:
            resp = session.get(
                url,
                params=params,
                headers={"User-Agent": WP1_USER_AGENT},
                timeout=API_TIMEOUT,
            )
            if resp.status_code == 429 or resp.status_code >= 500:
                raise _RetryableApiError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            data = resp.json()
            error = data.get("error")
            if error is not None:
                if error.get("code") in RETRYABLE_API_ERRORS:
                    raise _RetryableApiError(f"API error {error.get('code')}")
                raise Wp1ApiError(f"API error from {url} for {params}: {error}")
            return data
        except (
            _RetryableApiError,
            requests.ConnectionError,
            requests.Timeout,
            requests.exceptions.JSONDecodeError,
        ) as e:
            if attempt == API_ATTEMPTS:
                raise Wp1ApiError(
                    f"API request to {url} for {params} failed {attempt} times"
                ) from e
            logger.warning("API request to %s failed (%s), retrying", url, e)
            time.sleep(attempt)
    raise AssertionError("unreachable")


def fetch_category_members(
    session: requests.Session,
    host: str,
    category_title: str,
    namespace: int,
) -> Generator[dict[str, str], None, None]:
    """Yield dicts with 'title' and 'ns' for every member of a category."""
    url = f"https://{host}/w/api.php"
    params = {
        "action": "query",
        "list": "categorymembers",
        "cmtitle": category_title,
        "cmnamespace": f"14|{namespace}",  # subcategories + target namespace
        "cmlimit": "400",
        "format": "json",
    }
    while True:
        data = api_get(session, url, params)
        yield from data.get("query", {}).get("categorymembers", [])

        if "continue" not in data:
            return
        params = {**params, **data["continue"]}


def generate_category_entries(
    lang_code: str,
    categories: list[str],
    namespace: int,
    max_depth: int,
    host: str = "wikipedia.org",
) -> Generator[str, None, None]:
    """BFS over a category and its subcategories, returning target-namespace titles."""
    host = f"{lang_code}.{host}"
    seen_categories = set()
    seen_titles: set[str] = set()
    queue = deque([(f"Category:{category}", 0) for category in categories])

    with requests.Session() as session:
        while queue:
            category, depth = queue.popleft()
            if depth >= max_depth or category in seen_categories:
                continue
            seen_categories.add(category)

            for member in fetch_category_members(session, host, category, namespace):
                title, ns = member["title"], member["ns"]
                if ns == 14:  # subcategory -> explore it
                    queue.append((title, depth + 1))
                elif ns == namespace:  # target namespace -> keep it
                    article = title.replace(" ", "_")
                    if article in seen_titles:
                        continue
                    seen_titles.add(article)
                    yield article


def generate_langlinks(
    lang_code: str, titles: list[str], languages: list[str]
) -> Generator[LangLink, None, None]:
    """Yield a LangLink for each language an article exists in."""
    url = f"https://{lang_code}.wikipedia.org/w/api.php"
    with requests.Session() as s:
        # Batch up to 50 titles
        for i in range(0, len(titles), 50):
            batch = titles[i : i + 50]
            params = {
                "action": "query",
                "prop": "langlinks",
                "titles": "|".join(batch),
                "lllimit": "500",
                "format": "json",
            }
            # lllimit counts the language links of the whole batch, so a batch
            # takes several requests; each continues where the last stopped.
            original: dict[str, str] = {}
            per_title: dict[str, dict[str, str]] = {}
            while True:
                data = api_get(s, url, params)
                for n in data.get("query", {}).get("normalized", []):
                    original[n["to"]] = n["from"]
                for page in data.get("query", {}).get("pages", {}).values():
                    api_title = page.get("title", "")
                    sent_title = original.get(api_title, api_title)
                    per_title.setdefault(sent_title, {}).update(
                        (ll["lang"], ll["*"]) for ll in page.get("langlinks", [])
                    )
                if "continue" not in data:
                    break
                params = {**params, **data["continue"]}

            for title in batch:
                langlinks = per_title.get(title, {})
                for language in languages:
                    if language in langlinks:
                        target = langlinks[language].replace(" ", "_")
                        yield LangLink(title, language, target)
