import json
import logging
from datetime import timedelta
from typing import TypedDict, cast

import mwclient
import mwclient.errors
import requests
from redis import Redis
from redis.exceptions import RedisError

from wp1.api import MW_USER_AGENT

logger = logging.getLogger(__name__)


class SiteData(TypedDict):
    projects: list[str]
    dbnames: dict[str, str]


CACHE_KEY = "site_data"
CACHE_TTL = timedelta(days=1)

# The service failures that fetching the site data can raise: redis errors,
# HTTP/connection errors, and MediaWiki API errors.
FETCH_ERRORS = (
    RedisError,
    requests.exceptions.RequestException,
    mwclient.errors.MwClientError,
)


def _fetch_site_data() -> SiteData:
    """Fetches the sitematrix from meta.wikimedia.org.

    Returns a dict with 'projects', the ordered list of language project
    domains (eg 'en.wikipedia.org'), and 'dbnames', a mapping of every site
    domain (including specials) to its database name (eg 'enwiki').
    """
    site = mwclient.Site("meta.wikimedia.org", clients_useragent=MW_USER_AGENT)
    sitematrix = site.api("sitematrix")["sitematrix"]

    projects: list[str] = []
    dbnames: dict[str, str] = {}
    for key, value in sitematrix.items():
        if key == "count":
            continue
        sites = value if key == "specials" else value["site"]
        for s in sites:
            domain = s["url"].replace("https://", "")
            dbnames[domain] = s["dbname"]
            if key != "specials":
                projects.append(domain)

    return {"projects": projects, "dbnames": dbnames}


def get_site_data(redis: Redis) -> SiteData:
    """Returns the sitematrix data, from the redis cache if possible."""
    raw = cast(bytes | str | None, redis.get(CACHE_KEY))
    if raw is not None:
        try:
            return json.loads(raw)
        except ValueError:
            logger.warning("Discarding unparseable cached site data")
    data = _fetch_site_data()
    redis.setex(CACHE_KEY, CACHE_TTL, value=json.dumps(data))
    return data


def get_projects(redis: Redis) -> list[str]:
    """Returns the list of language project domains, eg 'en.wikipedia.org'."""
    return get_site_data(redis)["projects"]


def dbname_for_project(redis: Redis, project: str) -> str | None:
    """Returns the dbname (eg 'enwiki') for a project domain, or None."""
    return get_site_data(redis)["dbnames"].get(project)


def get_project_dbnames(redis: Redis) -> dict[str, str]:
    """Returns the dbname of each language project domain, eg 'enwiki'."""
    data = get_site_data(redis)
    return {project: data["dbnames"][project] for project in data["projects"]}
