"""Reads a user's Wikipedia Reading Lists, with their OAuth access token.

See https://www.mediawiki.org/wiki/Extension:ReadingLists. The lists are
private, and need the OAuth consumer to have the "private information" grant.
"""

from collections.abc import Iterator
from typing import Any, TypedDict

import mwclient
import mwclient.errors

from wp1.api import MW_USER_AGENT
from wp1.config import get_settings
from wp1.exceptions import ObjectNotFoundError, UserNotAuthorizedError

# Lists are stored centrally, so any Wikipedia returns all of them.
API_HOST = "en.wikipedia.org"

_NOT_AUTHORIZED_CODES = {"permissiondenied", "notloggedin"}
_NO_LISTS_CODE = "readinglists-db-error-not-set-up"
_LIST_NOT_FOUND_CODES = {
    "readinglists-db-error-no-such-list",
    "readinglists-db-error-not-own-list",
    "readinglists-db-error-list-deleted",
}


class ReadingList(TypedDict):
    id: int
    name: str
    is_default: bool
    size: int


def _connect(access_token: tuple[str, str]) -> mwclient.Site:
    settings = get_settings()
    key, secret = access_token
    return mwclient.Site(
        API_HOST,
        clients_useragent=MW_USER_AGENT,
        consumer_token=settings.MWOAUTH_CONSUMER_KEY,
        consumer_secret=settings.MWOAUTH_CONSUMER_SECRET,
        access_token=key,
        access_secret=secret,
        do_init=False,
        # This runs during a web request, so don't keep the user waiting.
        max_retries=1,
        retry_timeout=1,
        connection_options={"timeout": 10},
    )


def _query(
    access_token: tuple[str, str], module: str, **params: Any
) -> Iterator[dict[str, Any]]:
    site = _connect(access_token)
    continuation: dict[str, Any] = {}
    while True:
        try:
            result = site.get("query", **params, **continuation)
        except mwclient.errors.APIError as e:
            code = str(e.code)
            if code in _NOT_AUTHORIZED_CODES or code.startswith("mwoauth-"):
                raise UserNotAuthorizedError("No access to Reading Lists") from e
            if code == _NO_LISTS_CODE:
                return
            if code in _LIST_NOT_FOUND_CODES:
                raise ObjectNotFoundError("No such Reading List") from e
            raise
        yield from result["query"].get(module, [])
        if "continue" not in result:
            return
        continuation = result["continue"]


def get_lists(access_token: tuple[str, str]) -> list[ReadingList]:
    return [
        {
            "id": item["id"],
            "name": item["name"],
            # The API omits false values.
            "is_default": "default" in item,
            "size": item["size"],
        }
        for item in _query(
            access_token, "readinglists", meta="readinglists", rllimit="max"
        )
    ]


def get_articles(
    access_token: tuple[str, str], list_id: int, project: str
) -> tuple[list[str], int]:
    """Returns a list's articles for a project (eg 'en.wikipedia.org').

    Lists can hold pages of several wikis. The second value is how many entries
    were left out because they belong to another one.
    """
    articles = []
    skipped = 0
    for entry in _query(
        access_token,
        "readinglistentries",
        list="readinglistentries",
        rlelists=list_id,
        rlelimit="max",
    ):
        if entry["project"] == f"https://{project}":
            articles.append(entry["title"].replace(" ", "_"))
        else:
            skipped += 1
    return articles, skipped
