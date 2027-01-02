import logging
import re
import time
from datetime import datetime
from typing import TypedDict

import wp1.logic.util as logic_util
from wp1 import api
from wp1.constants import TS_FORMAT

logger = logging.getLogger(__name__)
RE_NAMESPACE = re.compile(r"^([^:]+:)")


class PageTarget(TypedDict):
    ns: int
    title: str
    timestamp_dt: datetime


def get_redirect(title_with_ns: str) -> PageTarget | None:
    logger.debug("Querying api for redirects for %s", title_with_ns)
    api.login()
    if api.site is None or not api.site.logged_in:
        return None

    res = None
    retries = 3
    while retries:
        try:
            res = api.site.api(
                "query", titles=title_with_ns, redirects=1, prop="revisions", rvlimit=1
            )
            break
        except:
            logger.exception("Error contacting API for redirects, retrying...")
            retries -= 1

    if res is None:
        logger.warning("Error contacting API, returning None")
        return None

    if (
        "query" not in res
        or "redirects" not in res["query"]
        or not res["query"]["redirects"]
        or len(res["query"]["redirects"][0]["to"]) == 0
    ):
        return None

    if "tointerwiki" in res["query"]["redirects"][0]:
        # A redirect to another wiki has no local target, and the response
        # has no "pages" entry for it.
        return None

    pages = res["query"].get("pages")
    if not pages:
        return None

    key = next(iter(pages))
    page = pages[key]
    revisions = page.get("revisions")
    if not revisions:
        # Redirect targets a missing (redlink) page with no revisions.
        return None
    title = page["title"].replace(" ", "_")
    if page["ns"] != 0:
        # Like get_moves, return the title without its namespace prefix.
        title = RE_NAMESPACE.sub("", title)
    return {
        "ns": page["ns"],
        "title": title,
        "timestamp_dt": datetime.strptime(revisions[0]["timestamp"], TS_FORMAT),
    }


def get_moves(title_with_ns: str) -> list[PageTarget] | None:
    logger.debug("Querying api for moves of page %s", title_with_ns)
    api.login()
    if api.site is None or not api.site.logged_in:
        return None

    res = None
    retries = 3
    while retries:
        try:
            res = api.site.logevents(title=title_with_ns, type="move")
            break
        except:
            logger.exception("Error contacting API for moves, retrying...")
            retries -= 1

    if res is None:
        logger.warning("Error contacting API, returning None")
        return None

    ans: list[PageTarget] = []
    retries = 3
    while retries:
        try:
            for event in res:
                if "params" not in event:
                    continue
                datapoint: PageTarget = {
                    "ns": event["params"]["target_ns"],
                    "title": event["params"]["target_title"].replace(" ", "_"),
                    "timestamp_dt": datetime.fromtimestamp(
                        time.mktime(event["timestamp"])
                    ),
                }
                if datapoint["ns"] != 0:
                    datapoint["title"] = RE_NAMESPACE.sub("", datapoint["title"])
                ans.append(datapoint)
            break
        except:
            retries -= 1

    if retries == 0:
        logger.warning("Error contacting continuation API, returning None")

    return ans or None
