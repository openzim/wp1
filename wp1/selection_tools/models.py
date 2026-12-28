from collections.abc import Mapping
from typing import Any, NamedTuple


def decode_row(row: tuple | Mapping, errors: str = "strict") -> tuple:
    """Decode bytes columns in a database row into strings.

    errors is what to do with invalid UTF-8, as in bytes.decode().
    """
    values = row.values() if isinstance(row, Mapping) else row
    return tuple(_decode(value, errors) for value in values)


def _decode(value: Any, errors: str) -> Any:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors)
    return value


class Pageview(NamedTuple):
    lang: str
    name: str
    page_id: str | int
    views: int


class WikiLang(NamedTuple):
    name: str
    code: str  # ISO639-1 code for language
    total: int  # total number of articles


class Page(NamedTuple):
    """A page and the length of its latest revision"""

    page_id: int
    title: str
    size: int


class PageWithRedirect(NamedTuple):
    """A page with its latest size and whether it is a redirect."""

    page_id: int
    title: str
    size: int
    is_redirect: int


class PageLink(NamedTuple):
    """A link from a page to another page's title"""

    source_id: int
    target: str


class PageTitleCount(NamedTuple):
    """A page title and its view count"""

    article: str
    views: int


class LangLink(NamedTuple):
    """A page and its counterpart in another language"""

    source_title: str
    lang: str
    target_title: str


class Redirect(NamedTuple):
    """A redirecting page's id and the id of the page it points to"""

    source_id: int
    target_id: int | None


class ArticleRating(NamedTuple):
    """A project's rating of an article"""

    article: str
    project: str
    quality: str | None
    importance: str | None


class VitalArticle(NamedTuple):
    """A vital article and its level"""

    level: int
    title: str


class PageScore(NamedTuple):
    """A scored article."""

    page_id: int
    article: str
    links: int
    langlinks: int
    views: int
    score: int


class ScoredTitle(NamedTuple):
    """An article title and its score."""

    title: str
    score: int


class PageSize(NamedTuple):
    """A page and its size, as staged in temp_pagesize."""

    page_id: int
    article: str
    size: int


class PageLinkCount(NamedTuple):
    """A page and how many links point to it, as staged in temp_pagelinks."""

    page_id: int
    article: str
    links: int


class PageLangLinkCount(NamedTuple):
    """A page and how many language links it has, staged in temp_pagelanglinks."""

    page_id: int
    article: str
    langlinks: int


class ScoredPage(NamedTuple):
    """A page and its score, as staged in temp_pagescores."""

    page_id: int
    article: str
    score: int


class PageMetrics(NamedTuple):
    """A page with all of its gathered metrics."""

    title: str
    page_id: int
    size: int
    links: int
    langlinks: int
    views: int
    ratings: tuple[str, ...]


class PageScoreWithRatings(NamedTuple):
    """A scored article with its project ratings."""

    article: str
    page_id: int
    size: int
    links: int
    langlinks: int
    views: int
    ratings: tuple[str, ...]

    def as_tsv_row(self) -> tuple:
        return (*self[:6], *self.ratings)


def parse_page_score_with_ratings(line: str) -> PageScoreWithRatings:
    """Parse a tsv line into PageScoreWithRatings."""
    fields = line.rstrip("\n").split("\t")
    article, page_id, size, links, langlinks, views, *ratings = fields
    return PageScoreWithRatings(
        article,
        int(page_id),
        int(size),
        int(links),
        int(langlinks),
        int(views),
        tuple(ratings),
    )
