import csv
import gzip
import itertools
import logging
import math
import pathlib
import re
import shutil
from bz2 import BZ2Decompressor
from collections import Counter
from collections.abc import Generator, Iterable
from datetime import datetime, timedelta
from typing import NamedTuple

import requests
from pymysql.connections import Connection
from pymysql.cursors import Cursor

from wp1.config import get_settings
from wp1.constants import WP1_USER_AGENT
from wp1.exceptions import Wp1PageviewsNotPublishedError, Wp1ScoreProcessingError
from wp1.selection_tools.models import (
    PageLangLinkCount,
    PageLinkCount,
    PageMetrics,
    PageSize,
    Pageview,
    ScoredPage,
    ScoredTitle,
    WikiLang,
    decode_row,
)
from wp1.time import get_current_datetime
from wp1.wikilang_db import connect as wikilang_connect

logger = logging.getLogger(__name__)


QUALITY_SCORES = {
    "FA-Class": 500,
    "FL-Class": 500,
    "A-Class": 400,
    "GA-Class": 400,
    "Bplus-Class": 350,
    "B-Class": 300,
    "C-Class": 225,
    "Start-Class": 150,
    "Stub-Class": 50,
}
IMPORTANCE_SCORES = {
    "Top-Class": 400,
    "High-Class": 300,
    "Mid-Class": 200,
    "Low-Class": 100,
}

_RATING_RE = re.compile(r"(.+?)=([^:]+):(.+)")


class Rating(NamedTuple):
    project: str
    quality: str
    importance: str


def _log10(value: float) -> float:
    # Computed as the Perl did, log(v) / log(10), which is a hair under the
    # exact value at some powers of ten: int(100 * _log10(1000)) is 299.
    return math.log(value) / math.log(10) if value else 0.0


def _parse_rating(rating: str) -> Rating:
    m = _RATING_RE.fullmatch(rating)
    if m is None:
        raise ValueError(f"Unable to parse rating {rating!r}")
    return Rating(m.group(1), m.group(2), m.group(3))


def _compute_external_importance(links: float, langlinks: float, views: float) -> int:
    # This is the original WP1 0.7 method (conceived for the WPEN
    # selection). This method has proven to be quite weak in case of
    # $pageLinksCount and $langLinksCount are quite high because of
    # artefacts (lots of detailed articles pointing to a global
    # generic one).
    return int(100 * _log10(views) + 100 * _log10(links) + 100 * _log10(langlinks))


def _compute_internal_quality(ratings: list[str]) -> int:
    total, count = 0, 0
    for rating in ratings:
        quality = _parse_rating(rating).quality
        total += QUALITY_SCORES.get(quality, 0)
        count += 1
    return int(total / count) if total else 0


def _compute_internal_importance(ratings: list[str]) -> int:
    total, count = 0, 0
    for rating in ratings:
        importance = _parse_rating(rating).importance
        total += IMPORTANCE_SCORES.get(importance, 0)
        count += 1
    return int(total / count) if total else 0


def generate_scores_from_rows(
    rows: Iterable[PageMetrics],
) -> Generator[ScoredTitle, None, None]:
    """Compute a score for each set of page metrics."""
    top_ratings: dict[str, dict[str, int]] = {}
    articles: dict[str, dict] = {}

    for row in rows:
        title = row.title
        links = row.links
        langlinks = row.langlinks
        views = row.views
        ratings = [str(rating) for rating in row.ratings]

        # Accumulate Top-Class stats per project
        for rating in ratings:
            project, _, importance = _parse_rating(rating)
            if importance == "Top-Class":
                top_rating = top_ratings.setdefault(
                    project, {"count": 0, "links": 0, "langlinks": 0, "views": 0}
                )
                top_rating["count"] += 1
                top_rating["links"] += links
                top_rating["langlinks"] += langlinks
                top_rating["views"] += views

        articles[title] = {
            "projects": [_parse_rating(rating).project for rating in ratings],
            "quality": _compute_internal_quality(ratings),
            "importance": _compute_internal_importance(ratings),
            "external": _compute_external_importance(links, langlinks, views),
        }

    # Project scores
    for top_rating in top_ratings.values():
        count = top_rating["count"]
        top_rating["score"] = int(
            (
                _compute_external_importance(
                    top_rating["links"] / count,
                    top_rating["langlinks"] / count,
                    top_rating["views"] / count,
                )
                - 1000
            )
            / 2
        )

    results: list[ScoredTitle] = []
    for title, article in articles.items():
        project_score = 0
        for project in article["projects"]:
            score = top_ratings.get(project, {}).get("score", 0)
            if score > project_score:
                project_score = score

        score = (
            article["quality"]
            + article["importance"]
            + project_score
            + article["external"]
        )
        results.append(ScoredTitle(title, score))

    results.sort(key=lambda item: item.score, reverse=True)
    yield from results


def wiki_languages() -> Generator[WikiLang, None, None]:
    r = requests.get(
        "https://wikistats.wmcloud.org/api.php?action=dump&table=wikipedias&format=csv",
        headers={"User-Agent": WP1_USER_AGENT},
        timeout=60,
    )
    try:
        r.raise_for_status()
    except requests.exceptions.HTTPError as e:
        raise Wp1ScoreProcessingError("Could not retrieve wiki list") from e

    reader = csv.reader(r.text.splitlines())
    # Skip the header row
    next(reader, None)
    for row in reader:
        yield WikiLang(name=row[1], code=row[2], total=int(row[3]))


def get_wiki_languages_exceeding_count(count: int) -> list[WikiLang]:
    """Get only wikipedia languages whose total exceeds count.

    Entries are sorted by article count in descending order, so English is
    processed first and populates en.needed before the other languages run.
    """
    return sorted(
        (wiki_lang for wiki_lang in wiki_languages() if wiki_lang.total > count),
        key=lambda w: w.total,
        reverse=True,
    )


def get_pageview_url() -> str:
    now = get_current_datetime()
    dt = datetime(now.year, now.month, 1) - timedelta(weeks=4)
    return dt.strftime(
        "https://dumps.wikimedia.org/other/pageview_complete/monthly/"
        "%Y/%Y-%m/pageviews-%Y%m-user.bz2"
    )


def get_pageview_file_path(filename: str) -> pathlib.Path:
    path = pathlib.Path(get_settings().FILE_PATH_PAGEVIEWS)
    path.mkdir(parents=True, exist_ok=True)
    return path / filename


def get_cur_file_path() -> pathlib.Path:
    cur_filename = get_pageview_url().split("/")[-1]
    return get_pageview_file_path(cur_filename)


def get_split_dir_path() -> pathlib.Path:
    """Directory holding the current dump as one file per Wikipedia."""
    return get_cur_file_path().with_suffix("")


def download_pageviews() -> None:
    cur_filepath = get_cur_file_path()
    if cur_filepath.exists():
        # File already downloaded
        logger.info("Pageviews file already downloaded.")
        return

    logger.info(f"Downloading pageviews file to {cur_filepath}")

    # The file only gets its name once it is complete, so what a killed
    # download leaves behind is never taken for the dump.
    part_filepath = cur_filepath.with_name(cur_filepath.name + ".part")
    with requests.get(
        get_pageview_url(),
        headers={"User-Agent": WP1_USER_AGENT},
        stream=True,
        timeout=60,
    ) as r:
        if r.status_code == 404:
            raise Wp1PageviewsNotPublishedError(f"{r.url} is not published yet")
        r.raise_for_status()
        try:
            with open(part_filepath, "wb") as f:
                # Read data in 8 MB chunks
                for chunk in r.iter_content(chunk_size=8 * 1024 * 1024):
                    f.write(chunk)
        except Exception as e:
            logger.exception("Error downloading pageviews")
            part_filepath.unlink()
            raise Wp1ScoreProcessingError("Error downloading pageviews") from e

    part_filepath.rename(cur_filepath)
    logger.info(f"Downloaded pageviews file to {cur_filepath}")


def raw_pageviews(fp: pathlib.Path) -> Generator[bytes, None, None]:
    """The lines of a bz2 pageview dump, without their line breaks."""
    decompressor = BZ2Decompressor()
    trailing = b""
    with open(fp, "rb") as f:
        while True:
            # Read data in 1 MB chunks
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            try:
                data = trailing + decompressor.decompress(chunk)
            except (OSError, EOFError) as e:
                raise Wp1ScoreProcessingError(f"Pageviews file {fp} is corrupt") from e

            # The last piece is the start of a line that continues in the
            # next chunk, or empty when the chunk ends on a line break.
            *lines, trailing = data.split(b"\n")
            yield from lines

    if not decompressor.eof:
        raise Wp1ScoreProcessingError(f"Pageviews file {fp} is truncated")
    if trailing:
        yield trailing


# Wiki codes become file names, so only plain ones are accepted.
WIKIPEDIA_CODE_RE = re.compile(rb"([a-z0-9-]+)\.wikipedia")


def split_pageviews(dump: pathlib.Path, split_dir: pathlib.Path) -> None:
    """Write the dump's Wikipedia rows to split_dir, one gzip file per language."""
    logger.info(f"Splitting pageviews file into {split_dir}")

    # The directory only gets its name once the split is complete.
    part_dir = split_dir.with_name(split_dir.name + ".part")
    part_dir.mkdir()
    for code, lines in itertools.groupby(
        raw_pageviews(dump), key=lambda line: line.partition(b" ")[0]
    ):
        match = WIKIPEDIA_CODE_RE.fullmatch(code)
        if match is None:
            continue

        # Appending keeps every row even if the rows of a wiki are not
        # contiguous in the dump.
        lang_path = part_dir / f"{match[1].decode('utf-8')}.gz"
        with gzip.open(lang_path, "ab", compresslevel=1) as f:
            for batch in itertools.batched(lines, 10000):
                f.write(b"\n".join(batch) + b"\n")

    part_dir.rename(split_dir)
    logger.info(f"Split pageviews file into {split_dir}")


def remove_other_months_pageviews() -> None:
    """Remove the dumps, splits and partial files that are not this month's."""
    keep = {get_cur_file_path().name, get_split_dir_path().name}
    for path in get_cur_file_path().parent.glob("pageviews-*-user*"):
        if path.name in keep:
            continue

        logger.info(f"Removing {path}")
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()


def prepare_pageviews() -> pathlib.Path:
    """Download this month's pageview dump and split it by Wikipedia, once.

    Returns the directory holding one gzip file of dump rows per language.
    """
    split_dir = get_split_dir_path()
    if split_dir.exists():
        return split_dir

    download_pageviews()
    # Only now is it known that this month's dump exists.
    remove_other_months_pageviews()

    dump = get_cur_file_path()
    try:
        split_pageviews(dump, split_dir)
    except Wp1ScoreProcessingError:
        # The dump is truncated or corrupt, so the next run downloads it again.
        dump.unlink()
        raise
    return split_dir


def pageview_components(lines: Iterable[bytes]) -> Generator[Pageview, None, None]:
    tally = None
    for line in lines:
        parts = line.split(b" ")
        if len(parts) != 6 or parts[2] == b"null":
            # Skip pages that don't have a pageid
            continue

        if parts[1] == b"" or parts[1] == b"-":
            # Skip pages that don't have a title
            continue

        # The wiki code is <lang>.<project>. Sister projects (wiktionary,
        # wikibooks, etc) share the language code and reuse the same page ids,
        # so only Wikipedia rows are counted.
        wiki, _, project = parts[0].partition(b".")
        if project != b"wikipedia":
            continue

        lang = wiki.decode("utf-8")
        name = parts[1].decode("utf-8")
        page_id = parts[2].decode("utf-8")
        try:
            views = int(parts[4])
        except ValueError:
            logger.warning("Views field wasn't int in pageview dump: %r", line)
            continue

        if (
            tally is not None
            and tally.lang == lang
            and tally.name == name
            and tally.page_id == page_id
        ):
            # This is a view on the same page from a different interface (mobile v
            # desktop etc)
            tally = tally._replace(views=tally.views + views)
        else:
            # Language code, article name, article page id, views
            if tally is not None:
                yield tally
            tally = Pageview(*decode_row((lang, name, page_id, views)))

    if tally is not None:
        yield tally


def reset_missing_articles_pageviews(wp10db: Connection, lang: str):
    """Zero the views of pages with none staged. Commit is left to the caller."""
    with wp10db.cursor() as cursor:
        cursor.execute(
            """
            UPDATE page_scores ps
            LEFT JOIN temp_pageviews tp
                ON tp.tp_lang = ps.ps_lang
               AND tp.tp_page_id = ps.ps_page_id
            SET ps.ps_views = 0
            WHERE ps.ps_lang = %s
              AND tp.tp_page_id IS NULL
            """,
            (lang,),
        )


def delete_non_current_page_scores(wp10db: Connection, lang: str):
    """Remove rows that are not part of this run's page set.

    Commit is left to the caller.
    """
    with wp10db.cursor() as cursor:
        cursor.execute(
            """
            DELETE ps
            FROM page_scores ps
            LEFT JOIN temp_pagesize t
                ON t.tp_lang = ps.ps_lang
               AND t.tp_page_id = ps.ps_page_id
            WHERE ps.ps_lang = %s
              AND t.tp_page_id IS NULL
            """,
            (lang,),
        )


def page_titles(wikidb: Connection, page_ids: list[int]) -> dict[int, str]:
    """Titles of the pages in page_ids that are in namespace 0, by page id."""
    titles: dict[int, str] = {}
    with wikidb.cursor() as cursor:
        cursor.execute(
            """SELECT page_id, page_title FROM page
               WHERE page_namespace = 0 AND page_id IN %(page_ids)s""",
            {"page_ids": page_ids},
        )
        for row in cursor.fetchall():
            page_id, title = decode_row(row)
            titles[page_id] = title
    return titles


def insert_temp_pageviews(
    wp10db: Connection,
    lang: str,
    rows: Iterable[tuple[int, str, int]],
):
    # The rows of a page can be spread over several batches, so the views of a
    # row that already exists are added to, not replaced.
    with wp10db.cursor() as cursor:
        cursor.executemany(
            """INSERT INTO temp_pageviews (tp_lang, tp_page_id, tp_article, tp_views)
              VALUES (%s, %s, %s, %s)
              ON DUPLICATE KEY UPDATE tp_views = tp_views + VALUES(tp_views)""",
            [(lang, page_id, article, views) for page_id, article, views in rows],
        )


def stage_pageviews(
    wp10db: Connection,
    wikidb: Connection,
    lang: str,
    batch: Iterable[Pageview],
):
    # The dump has one row per title a page was requested under (redirects,
    # case variants, old names), all with the page's id. The page's title, and
    # whether it is in namespace 0, comes from the wiki itself.
    views: Counter[int] = Counter()
    for pageview in batch:
        views[int(pageview.page_id)] += pageview.views
    titles = page_titles(wikidb, list(views))
    insert_temp_pageviews(
        wp10db,
        lang,
        [(page_id, title, views[page_id]) for page_id, title in titles.items()],
    )


# Rows per executemany() call when staging a wiki's pages.
STAGING_BATCH_SIZE = 10_000


def _insert_in_batches(cursor: "Cursor", statement: str, rows: Iterable[tuple]) -> None:
    """executemany() the rows a batch at a time.

    PyMySQL's executemany() raises StopIteration when given an empty iterator,
    which is what a wiki with no rows of a kind (no redirects, say) produces.
    """
    for batch in itertools.batched(rows, STAGING_BATCH_SIZE):
        cursor.executemany(statement, batch)


def insert_temp_redirects(
    wp10db: Connection,
    lang: str,
    rows: Iterable[tuple[int, int | None]],
):
    """Stage the redirects as source page id -> target page id pairs."""
    with wp10db.cursor() as cursor:
        _insert_in_batches(
            cursor,
            """INSERT INTO temp_redirects (tr_lang, tr_source_id, tr_target_id)
              VALUES (%s, %s, %s)
              ON DUPLICATE KEY UPDATE tr_target_id = VALUES(tr_target_id)""",
            ((lang, source_id, target_id) for source_id, target_id in rows),
        )
    wp10db.commit()


def insert_temp_pagesize(
    wp10db: Connection,
    lang: str,
    rows: Iterable[PageSize],
    commit: bool = True,
):
    """Insert each page's size in temp_pagesize."""
    with wp10db.cursor() as cursor:
        _insert_in_batches(
            cursor,
            """INSERT INTO temp_pagesize
                (tp_lang, tp_page_id, tp_article, tp_size)
              VALUES (%s, %s, %s, %s)
              ON DUPLICATE KEY UPDATE
                tp_article = VALUES(tp_article),
                tp_size = VALUES(tp_size)""",
            ((lang, row.page_id, row.article, row.size) for row in rows),
        )
    if commit:
        wp10db.commit()


def insert_temp_pagelinks(
    wp10db: Connection,
    lang: str,
    rows: Iterable[PageLinkCount],
    commit: bool = True,
):
    """Insert each page's links in temp_pagelinks."""
    with wp10db.cursor() as cursor:
        _insert_in_batches(
            cursor,
            """INSERT INTO temp_pagelinks
                (tp_lang, tp_page_id, tp_article, tp_links)
              VALUES (%s, %s, %s, %s)
              ON DUPLICATE KEY UPDATE
                tp_article = VALUES(tp_article),
                tp_links = VALUES(tp_links)""",
            ((lang, row.page_id, row.article, row.links) for row in rows),
        )
    if commit:
        wp10db.commit()


def insert_temp_pagelanglinks(
    wp10db: Connection,
    lang: str,
    rows: Iterable[PageLangLinkCount],
    commit: bool = True,
):
    """Insert each page's language links in temp_pagelanglinks."""
    with wp10db.cursor() as cursor:
        _insert_in_batches(
            cursor,
            """INSERT INTO temp_pagelanglinks
                (tp_lang, tp_page_id, tp_article, tp_lang_links)
              VALUES (%s, %s, %s, %s)
              ON DUPLICATE KEY UPDATE
                tp_article = VALUES(tp_article),
                tp_lang_links = VALUES(tp_lang_links)""",
            ((lang, row.page_id, row.article, row.langlinks) for row in rows),
        )
    if commit:
        wp10db.commit()


def insert_temp_pagescores(
    wp10db: Connection,
    lang: str,
    rows: Iterable[ScoredPage],
    commit: bool = True,
):
    """Insert each page's score in temp_pagescores."""
    with wp10db.cursor() as cursor:
        _insert_in_batches(
            cursor,
            """INSERT INTO temp_pagescores
                (tp_lang, tp_page_id, tp_article, tp_score)
              VALUES (%s, %s, %s, %s)
              ON DUPLICATE KEY UPDATE
                tp_article = VALUES(tp_article),
                tp_score = VALUES(tp_score)""",
            ((lang, row.page_id, row.article, row.score) for row in rows),
        )
    if commit:
        wp10db.commit()


def swap_temp_pageviews_to_scores(wp10db: Connection):
    """Copy the staged pageviews into page_scores. Commit is left to the caller."""
    statement = """INSERT INTO page_scores
            (ps_lang, ps_page_id, ps_article, ps_views)
        SELECT tp_lang, tp_page_id, tp_article, tp_views
        FROM temp_pageviews
        ON DUPLICATE KEY UPDATE
            ps_article = VALUES(ps_article),
            ps_views = VALUES(ps_views);"""
    with wp10db.cursor() as cursor:
        cursor.execute(statement)


def fold_redirect_metrics(wp10db: Connection):
    """Add each redirect page's staged metrics to the page it points at.

    Redirects are followed one hop, as MediaWiki does. A redirect whose target
    is another redirect, itself included, points at no page in temp_pagesize,
    so its metrics are dropped rather than passed along the chain.

    STRAIGHT_JOIN keeps temp_redirects driving, so the other two tables are
    always read by primary key. Planned on the stale statistics of freshly
    loaded tables, MariaDB drove from temp_pagesize instead and scanned every
    redirect of the language once per page, which ran for days on enwiki.
    """
    # Per metric table: fold the redirects' values into their targets, then
    # delete the redirects' rows.
    folds = (
        (
            """INSERT INTO temp_pagelinks (tp_lang, tp_page_id, tp_article, tp_links)
            SELECT STRAIGHT_JOIN p.tp_lang, p.tp_page_id, p.tp_article, SUM(src.tp_links)
            FROM temp_redirects r
            JOIN temp_pagesize p
                ON p.tp_lang = r.tr_lang AND p.tp_page_id = r.tr_target_id
            JOIN temp_pagelinks src
                ON src.tp_lang = r.tr_lang AND src.tp_page_id = r.tr_source_id
            GROUP BY p.tp_lang, p.tp_page_id, p.tp_article
            ON DUPLICATE KEY UPDATE tp_links = tp_links + VALUES(tp_links)""",
            """DELETE src FROM temp_pagelinks src
            JOIN temp_redirects r
                ON r.tr_lang = src.tp_lang AND r.tr_source_id = src.tp_page_id""",
        ),
        (
            """INSERT INTO temp_pagelanglinks
                (tp_lang, tp_page_id, tp_article, tp_lang_links)
            SELECT STRAIGHT_JOIN p.tp_lang, p.tp_page_id, p.tp_article, SUM(src.tp_lang_links)
            FROM temp_redirects r
            JOIN temp_pagesize p
                ON p.tp_lang = r.tr_lang AND p.tp_page_id = r.tr_target_id
            JOIN temp_pagelanglinks src
                ON src.tp_lang = r.tr_lang AND src.tp_page_id = r.tr_source_id
            GROUP BY p.tp_lang, p.tp_page_id, p.tp_article
            ON DUPLICATE KEY UPDATE
                tp_lang_links = tp_lang_links + VALUES(tp_lang_links)""",
            """DELETE src FROM temp_pagelanglinks src
            JOIN temp_redirects r
                ON r.tr_lang = src.tp_lang AND r.tr_source_id = src.tp_page_id""",
        ),
        (
            """INSERT INTO temp_pageviews (tp_lang, tp_page_id, tp_article, tp_views)
            SELECT STRAIGHT_JOIN p.tp_lang, p.tp_page_id, p.tp_article, SUM(src.tp_views)
            FROM temp_redirects r
            JOIN temp_pagesize p
                ON p.tp_lang = r.tr_lang AND p.tp_page_id = r.tr_target_id
            JOIN temp_pageviews src
                ON src.tp_lang = r.tr_lang AND src.tp_page_id = r.tr_source_id
            GROUP BY p.tp_lang, p.tp_page_id, p.tp_article
            ON DUPLICATE KEY UPDATE tp_views = tp_views + VALUES(tp_views)""",
            """DELETE src FROM temp_pageviews src
            JOIN temp_redirects r
                ON r.tr_lang = src.tp_lang AND r.tr_source_id = src.tp_page_id""",
        ),
    )
    with wp10db.cursor() as cursor:
        for fold, delete in folds:
            cursor.execute(fold)
            cursor.execute(delete)
    wp10db.commit()


def swap_temp_pagesize_to_scores(wp10db: Connection):
    """Copy the staged page sizes into page_scores. Commit is left to the caller."""
    statement = """INSERT INTO page_scores
            (ps_lang, ps_page_id, ps_article, ps_size)
        SELECT tp_lang, tp_page_id, tp_article, tp_size
        FROM temp_pagesize
        ON DUPLICATE KEY UPDATE
            ps_article = VALUES(ps_article),
            ps_size = VALUES(ps_size);"""
    with wp10db.cursor() as cursor:
        cursor.execute(statement)


def swap_temp_pagelinks_to_scores(wp10db: Connection):
    """Copy the staged page links into page_scores. Commit is left to the caller."""
    statement = """INSERT INTO page_scores
            (ps_lang, ps_page_id, ps_article, ps_links)
        SELECT tp_lang, tp_page_id, tp_article, tp_links
        FROM temp_pagelinks
        ON DUPLICATE KEY UPDATE
            ps_article = VALUES(ps_article),
            ps_links = VALUES(ps_links);"""
    with wp10db.cursor() as cursor:
        cursor.execute(statement)


def swap_temp_pagelanglinks_to_scores(wp10db: Connection):
    """Copy the staged language links into page_scores.

    Commit is left to the caller.
    """
    statement = """INSERT INTO page_scores
            (ps_lang, ps_page_id, ps_article, ps_lang_links)
        SELECT tp_lang, tp_page_id, tp_article, tp_lang_links
        FROM temp_pagelanglinks
        ON DUPLICATE KEY UPDATE
            ps_article = VALUES(ps_article),
            ps_lang_links = VALUES(ps_lang_links);"""
    with wp10db.cursor() as cursor:
        cursor.execute(statement)


def swap_temp_pagescores_to_scores(wp10db: Connection):
    """Copy the staged scores into page_scores. Commit is left to the caller."""
    statement = """INSERT INTO page_scores
            (ps_lang, ps_page_id, ps_article, ps_score)
        SELECT tp_lang, tp_page_id, tp_article, tp_score
        FROM temp_pagescores
        ON DUPLICATE KEY UPDATE
            ps_article = VALUES(ps_article),
            ps_score = VALUES(ps_score);"""
    with wp10db.cursor() as cursor:
        cursor.execute(statement)


def truncate_temp_pageviews(wp10db: Connection):
    with wp10db.cursor() as cursor:
        cursor.execute("TRUNCATE TABLE temp_pageviews;")
    wp10db.commit()


def truncate_temp_redirects(wp10db: Connection):
    with wp10db.cursor() as cursor:
        cursor.execute("TRUNCATE TABLE temp_redirects;")
    wp10db.commit()


def truncate_temp_pagesize(wp10db: Connection):
    with wp10db.cursor() as cursor:
        cursor.execute("TRUNCATE TABLE temp_pagesize;")
    wp10db.commit()


def truncate_temp_pagelinks(wp10db: Connection):
    with wp10db.cursor() as cursor:
        cursor.execute("TRUNCATE TABLE temp_pagelinks;")
    wp10db.commit()


def truncate_temp_pagelanglinks(wp10db: Connection):
    with wp10db.cursor() as cursor:
        cursor.execute("TRUNCATE TABLE temp_pagelanglinks;")
    wp10db.commit()


def truncate_temp_pagescores(wp10db: Connection):
    with wp10db.cursor() as cursor:
        cursor.execute("TRUNCATE TABLE temp_pagescores;")
    wp10db.commit()


def finalize_page_scores(wp10db: Connection, lang: str):
    """Apply the staged metrics and enforce the current-run page set.

    Every change to page_scores is made in one transaction, so readers see the
    language's previous scores or its new ones, never a mix; on any error the
    whole swap is rolled back. The staging tables are emptied only after the
    commit: TRUNCATE commits implicitly.
    """
    logger.debug("Swapping data from the temp tables to the page_scores table")
    try:
        swap_temp_pageviews_to_scores(wp10db)
        swap_temp_pagesize_to_scores(wp10db)
        swap_temp_pagelinks_to_scores(wp10db)
        swap_temp_pagelanglinks_to_scores(wp10db)
        swap_temp_pagescores_to_scores(wp10db)

        delete_non_current_page_scores(wp10db, lang)
        reset_missing_articles_pageviews(wp10db, lang)
        wp10db.commit()
    except BaseException:
        wp10db.rollback()
        raise

    truncate_temp_pageviews(wp10db)
    truncate_temp_redirects(wp10db)
    truncate_temp_pagesize(wp10db)
    truncate_temp_pagelinks(wp10db)
    truncate_temp_pagelanglinks(wp10db)
    truncate_temp_pagescores(wp10db)
    logger.info("Transaction Done")


def load_temp_pageviews(
    wp10db: Connection,
    lang: str,
    commit_after: int = 50000,
):
    """Stage the views of one Wikipedia in temp_pageviews"""
    logger.info("Updating pageviews for %s", lang)

    try:
        split_dir = prepare_pageviews()
        # Preparing the dump can take tens of minutes when this build is the
        # one that downloads and splits it.
        wp10db.ping(reconnect=True)
        truncate_temp_pageviews(wp10db)
        wikidb = wikilang_connect(lang)
        try:
            with gzip.open(split_dir / f"{lang}.gz", "rb") as f:
                for batch in itertools.batched(pageview_components(f), commit_after):
                    stage_pageviews(wp10db, wikidb, lang, batch)
                    logger.debug("Committing in temp db")
                    wp10db.commit()
        finally:
            wikidb.close()
    except Exception as e:
        raise Wp1ScoreProcessingError(f"Could not load pageviews for {lang}") from e
