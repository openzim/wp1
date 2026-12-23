import argparse
import logging
import pathlib
import shutil
import subprocess
import sys
import time
from collections.abc import Generator
from concurrent.futures import as_completed
from concurrent.futures.process import ProcessPoolExecutor
from typing import Any, NamedTuple, Protocol

from pymysql.connections import Connection

from wp1 import app_logging, wikilang_db
from wp1.config import get_settings
from wp1.exceptions import Wp1Error
from wp1.selection_tools import write_tsv_rows_to_file
from wp1.selection_tools.custom import build_custom_selections
from wp1.selection_tools.models import (
    ArticleRating,
    LangLink,
    Page,
    PageLangLinkCount,
    PageLink,
    PageLinkCount,
    PageMetrics,
    PageScore,
    PageScoreWithRatings,
    PageSize,
    PageTitleCount,
    PageWithRedirect,
    Redirect,
    ScoredPage,
    decode_row,
)
from wp1.selection_tools.projects_list import build_langlinks, build_translated_list
from wp1.selection_tools.scores import (
    finalize_page_scores,
    fold_redirect_metrics,
    generate_scores_from_rows,
    get_wiki_languages_exceeding_count,
    insert_temp_pagelanglinks,
    insert_temp_pagelinks,
    insert_temp_pagescores,
    insert_temp_pagesize,
    insert_temp_redirects,
    load_temp_pageviews,
    prepare_pageviews,
    truncate_temp_pagelanglinks,
    truncate_temp_pagelinks,
    truncate_temp_pagescores,
    truncate_temp_pagesize,
    truncate_temp_pageviews,
    truncate_temp_redirects,
)
from wp1.selection_tools.wiki.en import (
    build_projects_list as build_enwiki_projects_list,
)
from wp1.selection_tools.wiki.en import get_vital_articles
from wp1.time import get_current_datetime
from wp1.wp10_db import connect as wp10_connect

logger = logging.getLogger(__name__)


def fetch_max_page_id(wikidb: Connection) -> int:
    """The highest page id of the wiki, of any namespace."""
    with wikidb.cursor() as cursor:
        cursor.execute("SELECT MAX(page_id) AS max_page_id FROM page")
        (row,) = cursor.fetchall()
    return row["max_page_id"] or 0


def fetch_paginated_rows_from_db(
    conn: Connection, statement: str, batch_size: int, row_type: type, max_id: int
) -> Generator[Any, None, None]:
    """Fetch rows from a range query, a window of batch_size ids at a time.

    Page ids have gaps (other namespaces, deleted pages) that can be wider than
    a window, so the windows run up to max_id rather than to the first empty one.
    """
    with conn.cursor() as cursor:
        for lower in range(0, max_id + 1, batch_size):
            cursor.execute(statement, (lower, lower + batch_size))
            for row in cursor.fetchall():
                yield row_type(*decode_row(row))


def fetch_ratings_from_db(
    wp10db: Connection,
) -> Generator[ArticleRating, None, None]:
    """Fetch every rating from the ratings table."""
    with wp10db.cursor() as cursor:
        cursor.execute(
            "SELECT r_article, r_project, r_quality, r_importance FROM ratings"
        )
        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            for row in rows:
                yield ArticleRating(*decode_row(row))


def fetch_pageviews_from_db(
    wp10db: Connection, lang_code: str
) -> Generator[PageTitleCount, None, None]:
    """Fetch pages and view data from the temp_pageviews table"""
    stmt = """
    SELECT tp_article, tp_views
    FROM temp_pageviews
    WHERE tp_lang = %s AND tp_views > 0
    ORDER BY tp_article
    """
    with wp10db.cursor() as cursor:
        cursor.execute(stmt, (lang_code,))
        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            for row in rows:
                yield PageTitleCount(*decode_row(row))


def fetch_page_scores_from_db(
    wp10db: Connection, lang_code: str
) -> Generator[PageScore, None, None]:
    """Fetch scores data from the page_scores table.

    Equal scores are ordered by title, descending, as the Perl's
    "sort -k2 -n -r" ordered them, so the tops cut the same pages every run.
    idx_page_scores_lang_score covers this order.
    """
    stmt = """
    SELECT ps_page_id, ps_article, ps_links, ps_lang_links, ps_views, ps_score
    FROM page_scores
    WHERE ps_lang = %s
    ORDER BY ps_score DESC, ps_article DESC
    """
    with wp10db.cursor() as cursor:
        cursor.execute(stmt, (lang_code,))
        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            for row in rows:
                yield PageScore(*decode_row(row))


def fetch_langlinks_from_db(
    wikidb: Connection,
) -> Generator[LangLink, None, None]:
    stmt = """
    SELECT page_title, ll_lang, ll_title
    FROM langlinks, page
    WHERE langlinks.ll_from = page.page_id AND page.page_namespace = 0
    """
    with wikidb.cursor() as cursor:
        cursor.execute(stmt)
        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            for row in rows:
                # Replace spaces with underscores
                columns = (col.replace(" ", "_") for col in decode_row(row))
                yield LangLink(*columns)


def fetch_redirects_from_db(
    wikidb: Connection,
) -> Generator[Redirect, None, None]:
    stmt = """
    SELECT redirect.rd_from, target.page_id
    FROM redirect
    JOIN page AS source ON source.page_id = redirect.rd_from
    LEFT JOIN page AS target
        ON target.page_title = redirect.rd_title
       AND target.page_namespace = 0
    WHERE redirect.rd_namespace = 0 AND source.page_namespace = 0
    """
    with wikidb.cursor() as cursor:
        cursor.execute(stmt)
        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            for row in rows:
                yield Redirect(*decode_row(row))


def fetch_pagesize_from_db(
    wp10db: Connection, lang_code: str
) -> Generator[Page, None, None]:
    """Fetch page size data from temp_pagesize table"""
    stmt = """
    SELECT tp_page_id, tp_article, tp_size
    FROM temp_pagesize
    WHERE tp_lang = %s
    ORDER BY tp_page_id
    """
    with wp10db.cursor() as cursor:
        cursor.execute(stmt, (lang_code,))
        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            for row in rows:
                yield Page(*decode_row(row))


# A page's ratings, as Project=Quality:Importance joined with tabs: project
# names can contain commas. A NULL quality or importance is spelled NULL, as in
# the Perl: CONCAT of a NULL is NULL, and GROUP_CONCAT would drop the rating.
# Read by a subquery per page, so the rows need no grouping or sort.

_PAGE_METRICS_SQL = """
    SELECT p.tp_page_id, p.tp_article, p.tp_size,
           COALESCE(pl.tp_links, 0) AS links,
           COALESCE(ll.tp_lang_links, 0) AS langlinks,
           COALESCE(tpv.tp_views, 0) AS views,
           NULL AS ratings
    FROM temp_pagesize p
    LEFT JOIN temp_pagelinks pl
        ON pl.tp_lang = p.tp_lang AND pl.tp_page_id = p.tp_page_id
    LEFT JOIN temp_pagelanglinks ll
        ON ll.tp_lang = p.tp_lang AND ll.tp_page_id = p.tp_page_id
    LEFT JOIN temp_pageviews tpv
        ON tpv.tp_lang = p.tp_lang AND tpv.tp_page_id = p.tp_page_id
    WHERE p.tp_lang = %s
"""

_PAGE_METRICS_WITH_RATINGS_SQL = """
    SELECT p.tp_page_id, p.tp_article, p.tp_size,
           COALESCE(pl.tp_links, 0) AS links,
           COALESCE(ll.tp_lang_links, 0) AS langlinks,
           COALESCE(tpv.tp_views, 0) AS views,
           (SELECT GROUP_CONCAT(
                CONCAT(r_project, '=', COALESCE(r_quality, 'NULL'), ':',
                       COALESCE(r_importance, 'NULL'))
                ORDER BY r_project, r_namespace SEPARATOR '\t')
            FROM ratings WHERE r_article = p.tp_article) AS ratings
    FROM temp_pagesize p
    LEFT JOIN temp_pagelinks pl
        ON pl.tp_lang = p.tp_lang AND pl.tp_page_id = p.tp_page_id
    LEFT JOIN temp_pagelanglinks ll
        ON ll.tp_lang = p.tp_lang AND ll.tp_page_id = p.tp_page_id
    LEFT JOIN temp_pageviews tpv
        ON tpv.tp_lang = p.tp_lang AND tpv.tp_page_id = p.tp_page_id
    WHERE p.tp_lang = %s
"""


def fetch_page_metrics_from_db(
    wp10db: Connection, lang_code: str, with_ratings: bool
) -> Generator[PageMetrics, None, None]:
    """Read each page's staged metrics back for scoring.

    Joins the per-metric temp tables, all keyed by page id, into one row per
    page, with the project ratings for enwiki.
    """
    stmt = _PAGE_METRICS_WITH_RATINGS_SQL if with_ratings else _PAGE_METRICS_SQL
    with wp10db.cursor() as cursor:
        cursor.execute(stmt, (lang_code,))
        while True:
            rows = cursor.fetchmany(10_000)
            if not rows:
                break
            for row in rows:
                page_id, article, size, links, langlinks, views, ratings = decode_row(
                    row
                )
                rating_list = tuple(ratings.split("\t")) if ratings else ()
                yield PageMetrics(
                    article, page_id, size, links, langlinks, views, rating_list
                )


_PAGE_SCORES_SQL = """
    SELECT ps_article, ps_page_id, ps_size, ps_links, ps_lang_links, ps_views,
           NULL AS ratings_str
    FROM page_scores
    WHERE ps_lang = %s
    ORDER BY ps_page_id
"""

# The ratings as in _PAGE_METRICS_WITH_RATINGS_SQL.
_PAGE_SCORES_WITH_RATINGS_SQL = """
    SELECT ps_article, ps_page_id, ps_size, ps_links, ps_lang_links, ps_views,
           (SELECT GROUP_CONCAT(
                CONCAT(r_project, '=', COALESCE(r_quality, 'NULL'), ':',
                       COALESCE(r_importance, 'NULL'))
                ORDER BY r_project, r_namespace SEPARATOR '\t')
            FROM ratings WHERE r_article = ps_article) AS ratings_str
    FROM page_scores
    WHERE ps_lang = %s
    ORDER BY ps_page_id
"""


def fetch_page_scores_and_ratings_from_db(
    wp10db: Connection, lang_code: str, with_ratings: bool
) -> Generator[PageScoreWithRatings, None, None]:
    """Fetch page scores, and for enwiki the project ratings, from database.

    The ratings table holds English Wikipedia's assessments only, so for any
    other wiki a title match would attach another article's ratings. Rows come
    in page id order, as the Perl's merge_lists.pl wrote them.
    """
    stmt = _PAGE_SCORES_WITH_RATINGS_SQL if with_ratings else _PAGE_SCORES_SQL
    with wp10db.cursor() as cursor:
        cursor.execute(stmt, (lang_code,))
        while True:
            rows_batch = cursor.fetchmany(10_000)
            if not rows_batch:
                break
            for row in rows_batch:
                fields = decode_row(row)
                article, page_id, size, links, langlinks, views, ratings = fields
                rating_list = tuple(ratings.split("\t")) if ratings else ()
                yield PageScoreWithRatings(
                    article, page_id, size, links, langlinks, views, rating_list
                )


def build_top_selections(scores_fp: pathlib.Path, tops_dir: pathlib.Path) -> None:
    tops_dir.mkdir(exist_ok=True)

    tops = [10, 50, 100, 500, 1000, 5000, 10_000, 50_000, 100_000, 500_000, 1_000_000]
    max_top = max(tops)
    titles: list[str] = []
    total = 0
    with scores_fp.open(encoding="utf-8") as f:
        for line in f:
            if total < max_top:
                titles.append(line.split("\t", 1)[0])
            total += 1

    # As the Perl did: a tier is written when the wiki has more pages than it,
    # and unless the wiki outgrows every tier, the largest one written is
    # dropped again, so a list is never the whole wiki or close to it.
    written = [top for top in tops if total > top]
    if len(written) < len(tops):
        written = written[:-1]
    for top in written:
        (tops_dir / f"{top}.tsv").write_text(
            "\n".join(titles[:top]) + "\n", encoding="utf-8"
        )


def _zip_file(fp: pathlib.Path) -> None:
    """Compress fp with 7-Zip and remove the original."""
    subprocess.run(["7za", "a", "-tzip", f"{fp}.zip", str(fp)], check=True)

    if fp.is_dir():
        shutil.rmtree(fp)
    else:
        fp.unlink()


def _compress_all(base_dir: pathlib.Path) -> None:
    entries = [
        path
        for path in base_dir.iterdir()
        if path.name != "README" and not path.name.endswith(".zip")
    ]

    with ProcessPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(_zip_file, path) for path in entries]
        for future in futures:
            future.result()


class RemoteConfig(NamedTuple):
    host: str
    port: str
    path: str


def _parse_remote_config(text: str) -> RemoteConfig:
    text = text.strip()
    if "::" in text:
        host, _, path = text.split(":", 2)
        return RemoteConfig(host=host, port="22", path=path)
    host, port, path = text.split(":", 2)
    return RemoteConfig(host=host, port=port, path=path)


# Attempts at the upload alone, waiting 1, 2, then 3 minutes between them.
UPLOAD_ATTEMPTS = 4


def _ssh_options() -> list[str]:
    """Options shared by the sftp check and the scp upload.

    The host key must already be known. BatchMode: fail instead of prompting
    for a password in a job. The rest stop a connection that cannot be made,
    or that stalls, from hanging the run.
    """
    settings = get_settings()
    options: list[str] = []
    if settings.SELECTION_TOOLS_SSH_KEY:
        options += ["-i", settings.SELECTION_TOOLS_SSH_KEY, "-o", "IdentitiesOnly=yes"]
    if settings.SELECTION_TOOLS_KNOWN_HOSTS:
        options += ["-o", f"UserKnownHostsFile={settings.SELECTION_TOOLS_KNOWN_HOSTS}"]
    for option in (
        "StrictHostKeyChecking=yes",
        "BatchMode=yes",
        "ConnectTimeout=30",
        "ServerAliveInterval=30",
        "ServerAliveCountMax=4",
    ):
        options += ["-o", option]
    return options


def check_upload_target() -> RemoteConfig:
    """Read the upload target and check it can be reached, before any build.

    A build takes hours and its upload comes last, so a missing setting, a
    rejected key, an unknown host key or a missing directory is caught here
    instead. The check uses sftp: the upload account only allows scp and sftp
    (rssh), so it cannot run a shell command.
    """
    target = get_settings().SELECTION_TOOLS_UPLOAD_TARGET
    if not target:
        raise Wp1Error("SELECTION_TOOLS_UPLOAD_TARGET is not set")
    config = _parse_remote_config(target)

    quoted_path = config.path.replace("\\", "\\\\").replace('"', '\\"')
    result = subprocess.run(
        ["sftp", "-b", "-", "-P", config.port, *_ssh_options(), config.host],
        input=f'cd "{quoted_path}"\n',
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        reason = result.stderr.strip() or "the directory does not exist"
        raise Wp1Error(
            f"Cannot upload to {config.host}:{config.path} on port {config.port}:"
            f" {reason}"
        )
    return config


def _upload_dir(base_dir: pathlib.Path, config: RemoteConfig) -> None:
    logger.info(f"Uploading {base_dir} to {config.host} on port {config.port}")

    for name in ("customs.zip", "tops.zip", "projects.zip"):
        zip_path = base_dir / name
        if zip_path.exists():
            subprocess.run(
                ["unzip", "-UU", "-o", "-d", str(base_dir), str(zip_path)],
                check=True,
            )

    # Only the copy is retried: a failure here must not redo the whole build.
    for attempt in range(1, UPLOAD_ATTEMPTS + 1):
        try:
            subprocess.run(
                [
                    "scp",
                    "-P",
                    config.port,
                    *_ssh_options(),
                    "-r",
                    str(base_dir),
                    f"{config.host}:{config.path}",
                ],
                check=True,
            )
            return
        except subprocess.CalledProcessError:
            if attempt == UPLOAD_ATTEMPTS:
                raise
            logger.warning(
                "Upload of %s failed (attempt %d), retrying", base_dir, attempt
            )
            time.sleep(60 * attempt)


def published_name(lang_code: str) -> str:
    """The directory name a wiki's lists are uploaded under for this month.

    With SELECTION_TOOLS_USE_BETA_NAMING, enwiki is published as
    enwikinew_<YYYY-MM>, next to the Perl selection tools' enwiki_<YYYY-MM>.
    """
    suffix = "new" if get_settings().SELECTION_TOOLS_USE_BETA_NAMING else ""
    month = get_current_datetime().strftime("%Y-%m")
    return f"{lang_code}wiki{suffix}_{month}"


def build_selections(lang_code: str, data_dir: pathlib.Path):
    upload_target = check_upload_target()
    wiki = f"{lang_code}wiki"
    en_needed_dir = data_dir / "en.needed"
    # Every other wiki translates enwiki's project lists, so it cannot be built
    # without them.
    if wiki != "enwiki" and not (en_needed_dir / "projects").is_dir():
        raise Wp1Error(f"{en_needed_dir} has no project lists: build en first")

    # The replica connection is opened once the pageviews are staged, and
    # ToolsDB's is checked before each use that follows a long gather: either
    # would otherwise idle past the server's wait_timeout and fail hours in.
    wp10db = wp10_connect()

    # Create directories for storing artifacts
    logger.info(f"Creating directories for storing artifacts at {data_dir}...")
    tmp_dir = data_dir / "tmp"
    # Only the published name has the beta suffix: everything else is keyed on
    # the real wiki.
    lang_dir = tmp_dir / published_name(lang_code)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    lang_dir.mkdir(parents=True, exist_ok=True)
    readme_fp = lang_dir / "README"
    readme_lines: list[str] = []

    truncate_temp_pageviews(wp10db)
    truncate_temp_redirects(wp10db)
    truncate_temp_pagesize(wp10db)
    truncate_temp_pagelinks(wp10db)
    truncate_temp_pagelanglinks(wp10db)
    truncate_temp_pagescores(wp10db)

    ######################################################################
    # GATHER PAGES KEYS VALUES                                           #
    ######################################################################

    ## Page views
    ## Download page views into the temp_pageviews table
    logger.info("Gathering pageviews....")
    load_temp_pageviews(wp10db, lang_code)
    readme_lines.append("pageviews.tsv: page_title view_count\n")
    logger.info("Writing pageviews.tsv")
    pageviews_tsv_fp = lang_dir / "pageviews.tsv"
    with pageviews_tsv_fp.open("w", encoding="utf-8") as f:
        write_tsv_rows_to_file(f, fetch_pageviews_from_db(wp10db, lang_code))

    wikidb = wikilang_db.connect(lang_code)

    ## Gather redirects so their links, language links and views can be folded
    ## onto the pages they point at.
    logger.info("Gathering redirects...")
    insert_temp_redirects(wp10db, lang_code, fetch_redirects_from_db(wikidb))

    ## Pages
    logger.info("Gathering pages...")
    readme_lines.append("pages.tsv: page_id page_title page_size\n")
    pages_tsv_fp = lang_dir / "pages.tsv"
    pages_sql = """
    SELECT page.page_id, page.page_title, revision.rev_len, page.page_is_redirect
    FROM page
    JOIN revision ON revision.rev_id = page.page_latest
    WHERE page.page_namespace = 0
     AND page.page_id >= %s AND page.page_id < %s
    ORDER BY page.page_id
    """
    # Maps an article title to its page id so that links, language links and
    # scores can be attributed to the page they belong to. Redirect pages are
    # included here so their metrics can be folded into their targets
    page_ids: dict[str, int] = {}
    max_page_id = fetch_max_page_id(wikidb)

    def _page_size_rows(page_ids: dict[str, int]) -> Generator[PageSize, None, None]:
        for page in fetch_paginated_rows_from_db(
            wikidb, pages_sql, 100_000, PageWithRedirect, max_page_id
        ):
            page_ids[page.title] = page.page_id
            if not page.is_redirect:
                yield PageSize(page.page_id, page.title, page.size)

    insert_temp_pagesize(wp10db, lang_code, _page_size_rows(page_ids))

    ## Page links
    logger.info("Gathering page links...")
    pagelinks_sql = """
    SELECT pl_from, lt_title AS pl_title
    FROM pagelinks
    LEFT JOIN linktarget ON pl_target_id = lt_id
    WHERE lt_namespace = 0  AND pl_from_namespace = 0
        AND pl_from >= %s AND pl_from < %s
    """
    link_counts: dict[str, int] = {}
    for link in fetch_paginated_rows_from_db(
        wikidb, pagelinks_sql, 10_000, PageLink, max_page_id
    ):
        if link.target in page_ids:
            link_counts[link.target] = link_counts.get(link.target, 0) + 1

    wp10db.ping(reconnect=True)
    insert_temp_pagelinks(
        wp10db,
        lang_code,
        (
            PageLinkCount(page_id, title, link_counts.get(title, 0))
            for title, page_id in page_ids.items()
        ),
    )
    del link_counts

    ## Language links
    logger.info("Gathering language links...")
    readme_lines.append(
        "langlinks.tsv: source_page_title language_code target_page_title\n"
    )
    langlinks_tsv_fp = lang_dir / "langlinks.tsv"
    langlink_counts: dict[str, int] = {}

    with langlinks_tsv_fp.open("w", encoding="utf-8") as f:
        for langlink in fetch_langlinks_from_db(wikidb):
            write_tsv_rows_to_file(f, (langlink,))
            title = langlink.source_title
            if title in page_ids:
                langlink_counts[title] = langlink_counts.get(title, 0) + 1
    wikidb.close()

    wp10db.ping(reconnect=True)
    insert_temp_pagelanglinks(
        wp10db,
        lang_code,
        (
            PageLangLinkCount(page_id, title, langlink_counts.get(title, 0))
            for title, page_id in page_ids.items()
        ),
    )
    del langlink_counts

    ## Fold the metrics of redirect pages into their targets.
    logger.info("Folding redirect metrics...")
    fold_redirect_metrics(wp10db)

    ## Pages
    logger.info("Writing pages.tsv...")
    with pages_tsv_fp.open("w", encoding="utf-8") as f:
        write_tsv_rows_to_file(f, fetch_pagesize_from_db(wp10db, lang_code))

    ######################################################################
    # GATHER WP1 RATINGS FOR WPEN                                        #
    ######################################################################

    ratings_tsv_fp = lang_dir / "ratings.tsv"
    if wiki == "enwiki":
        logger.info("Gathering WP1 ratings...")
        readme_lines.append("ratings.tsv: page_title project quality importance\n")
        with ratings_tsv_fp.open("w", encoding="utf-8") as f:
            # The Perl dumped this file with the mysql client, which writes NULL.
            write_tsv_rows_to_file(f, fetch_ratings_from_db(wp10db), null_value="NULL")

    ######################################################################
    # GATHER VITAL ARTICLES FOR WPEN                                     #
    ######################################################################

    vital_tsv_fp = lang_dir / "vital.tsv"
    if wiki == "enwiki":
        logger.info("Gathering vital articles...")
        readme_lines.append("vital.tsv: level page_title\n")
        with vital_tsv_fp.open("w", encoding="utf-8") as f:
            write_tsv_rows_to_file(f, get_vital_articles())

    ######################################################################
    # SCORE AND RUN THE FINAL UPDATE                                     #
    ######################################################################
    logger.info("Scoring pages...")
    wp10db.ping(reconnect=True)
    scores_by_title = dict(
        generate_scores_from_rows(
            fetch_page_metrics_from_db(wp10db, lang_code, with_ratings=wiki == "enwiki")
        )
    )
    insert_temp_pagescores(
        wp10db,
        lang_code,
        (
            ScoredPage(page_ids[title], title, score)
            for title, score in scores_by_title.items()
        ),
    )

    del page_ids, scores_by_title

    finalize_page_scores(wp10db, lang_code)

    ######################################################################
    # WRITE SCORES AND MERGED LISTS                                      #
    ######################################################################
    logger.info("Writing scores...")
    scores_tsv_fp = lang_dir / "scores.tsv"
    readme_lines.append("scores.tsv: page_title score\n")

    with scores_tsv_fp.open("w", encoding="utf-8") as f:
        write_tsv_rows_to_file(
            f,
            (
                (row.article, row.score)
                for row in fetch_page_scores_from_db(wp10db, lang_code)
            ),
        )

    logger.info("Merging lists...")
    readme_lines.append(
        "all.tsv: page_title page_id page_size pagelinks_count langlinks_count "
        "pageviews_count [rating1] [rating2] ...\n"
    )
    all_tsv_fp = lang_dir / "all.tsv"
    with all_tsv_fp.open("w", encoding="utf-8") as f:
        write_tsv_rows_to_file(
            f,
            (
                row.as_tsv_row()
                for row in fetch_page_scores_and_ratings_from_db(
                    wp10db, lang_code, with_ratings=wiki == "enwiki"
                )
            ),
        )
    wp10db.close()

    ######################################################################
    # COMPUTE TOP SELECTIONS                                             #
    ######################################################################
    logger.info("Creating TOP selections...")
    readme_lines.append("tops/*tsv: page_title (one file per TOP selection)\n")
    build_top_selections(scores_tsv_fp, lang_dir / "tops")

    ######################################################################
    # COMPUTE PROJECT SELECTIONS                                         #
    ######################################################################
    logger.info("Creating wikiproject selections...")
    readme_lines.append("projects/*tsv: page_title (one file per project)\n")
    projects_dir = lang_dir / "projects"
    wiki_langlinks_fp = tmp_dir / f"{lang_code}.langlinks.tsv"
    if wiki == "enwiki":
        build_enwiki_projects_list(projects_dir, scores_tsv_fp, all_tsv_fp)
    else:
        build_langlinks(lang_code, en_needed_dir, wiki_langlinks_fp)
        shutil.rmtree(projects_dir, ignore_errors=True)
        projects_dir.mkdir(parents=True)

        src_files = sorted(
            project
            for project in (en_needed_dir / "projects").iterdir()
            if project.is_file()
        )
        with ProcessPoolExecutor(max_workers=8) as executor:
            futures = [
                executor.submit(
                    build_translated_list,
                    project,
                    lang_code,
                    scores_tsv_fp,
                    wiki_langlinks_fp,
                    projects_dir,
                )
                for project in src_files
            ]
            for future in as_completed(futures):
                future.result()
    ######################################################################
    # CUSTOM selections                                                  #
    ######################################################################
    logger.info("Creating custom selections...")
    readme_lines.append("customs/*tsv: page_title (one file per custom selection)\n")
    custom_dir = lang_dir / "customs"
    build_custom_selections(lang_code, scores_tsv_fp, data_dir, custom_dir, tmp_dir)
    if wiki == "enwiki":
        # The other wikis' input is replaced only once enwiki's lists are all
        # built, so a failed enwiki build leaves the previous set whole.
        part_dir = en_needed_dir.with_name(en_needed_dir.name + ".part")
        shutil.rmtree(part_dir, ignore_errors=True)
        part_dir.mkdir(parents=True)
        shutil.copytree(projects_dir, part_dir / "projects")
        shutil.copy(pages_tsv_fp, part_dir / pages_tsv_fp.name)
        shutil.copy(langlinks_tsv_fp, part_dir / langlinks_tsv_fp.name)
        shutil.copy(tmp_dir / "medicine.langlinks.tsv", part_dir)
        shutil.copytree(custom_dir, part_dir / "customs")
        shutil.rmtree(en_needed_dir, ignore_errors=True)
        part_dir.rename(en_needed_dir)

    readme_fp.write_text("".join(readme_lines), encoding="utf-8")

    ######################################################################
    # COMPRESS all files                                                 #
    ######################################################################
    logger.info("Compressing all files...")
    _compress_all(lang_dir)

    ######################################################################
    # UPLOAD to wp1.kiwix.org                                            #
    ######################################################################
    _upload_dir(lang_dir, upload_target)

    ######################################################################
    # CLEAN DIRECTORY                                                    #
    ######################################################################

    logger.info("Remove temporary data")

    shutil.rmtree(lang_dir, ignore_errors=True)
    wiki_langlinks_fp.unlink(missing_ok=True)

    cutoff = time.time() - 60 * 86400
    for entry in tmp_dir.iterdir():
        try:
            old = entry.stat().st_mtime < cutoff
        except FileNotFoundError:
            continue

        if not old:
            continue

        if entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)

    logger.info(f"Process finished for {wiki}")


class RunProgress(Protocol):
    """What a month's run has done so far, kept across runs."""

    def is_built(self, lang_code: str) -> bool: ...

    def attempts(self, lang_code: str) -> int: ...

    def record_attempt(self, lang_code: str) -> None: ...

    def mark_built(self, lang_code: str) -> None: ...


# Attempts at one language within one run.
ATTEMPTS_PER_RUN = 4
# Attempts at one language across a month's runs, when progress is kept. An
# attempt cut short by a deploy or the job timeout counts too.
MAX_ATTEMPTS_PER_MONTH = 8


def default_data_dir() -> pathlib.Path:
    return pathlib.Path(get_settings().SELECTION_TOOLS_DATA_DIR)


def build_all_selections(
    data_dir: pathlib.Path,
    min_article_count: int = 0,
    offset: str | None = None,
    progress: RunProgress | None = None,
) -> list[str]:
    """Build selections for every Wikipedia above ``min_article_count``.

    Returns the codes of the languages that could not be built. English is
    built first; if it cannot be built, the run stops there, since every other
    wiki's project lists are translated from its.

    With ``progress``, languages already built this month are skipped, and a
    language is given up on after MAX_ATTEMPTS_PER_MONTH attempts.
    """
    # Every build uploads its lists and needs the pageview dump, so a run
    # without either ends here.
    check_upload_target()
    prepare_pageviews()

    failed: list[str] = []
    for lang in get_wiki_languages_exceeding_count(min_article_count):
        if offset is not None:
            if lang.code == offset:
                offset = None
            else:
                continue

        if progress is not None and progress.is_built(lang.code):
            logger.info("Already built this month: %s", lang)
            continue

        built = False
        for attempt in range(1, ATTEMPTS_PER_RUN + 1):
            if progress is not None:
                if progress.attempts(lang.code) >= MAX_ATTEMPTS_PER_MONTH:
                    logger.error(
                        "Giving up on %s: %d attempts this month",
                        lang,
                        MAX_ATTEMPTS_PER_MONTH,
                    )
                    break
                progress.record_attempt(lang.code)

            logger.info("Run %d for %s", attempt, lang)
            try:
                build_selections(lang.code, data_dir)
            except Exception:
                logger.exception("Build failed for %s (run %d)", lang, attempt)
                time.sleep(1)
            else:
                built = True
                if progress is not None:
                    progress.mark_built(lang.code)
                break

        if not built:
            failed.append(lang.code)
            if lang.code == "en":
                logger.error("Stopping: the other wikis' project lists need enwiki's")
                break

    if failed:
        logger.error("Selections could not be built for: %s", ", ".join(failed))
    else:
        logger.info("All selections have been built successfully")
    return failed


def main():
    parser = argparse.ArgumentParser(
        description="Build WP1 selection lists for Wikipedia languages."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    build_parser = subparsers.add_parser(
        "build", help="Build selections for a single language."
    )
    build_parser.add_argument("lang", help="Wikipedia language code (e.g. 'en', 'fr').")
    build_parser.add_argument(
        "--data-dir",
        type=pathlib.Path,
        help="Working directory for the build "
        "(default: the SELECTION_TOOLS_DATA_DIR setting).",
    )

    all_parser = subparsers.add_parser(
        "build-all", help="Build selections for every Wikipedia."
    )
    all_parser.add_argument(
        "--min-articles",
        type=int,
        default=0,
        help="Only build Wikipedias with more than this many pages "
        "(default: %(default)s).",
    )
    all_parser.add_argument(
        "--offset",
        help="Language code to resume from (skips every language before it).",
    )
    all_parser.add_argument(
        "--data-dir",
        type=pathlib.Path,
        help="Working directory for the builds "
        "(default: the SELECTION_TOOLS_DATA_DIR setting).",
    )

    list_parser = subparsers.add_parser(
        "list", help="List Wikipedias with more than a given page count."
    )
    list_parser.add_argument(
        "min_articles",
        type=int,
        help="Only list Wikipedias with more than this many pages.",
    )

    args = parser.parse_args()

    if args.command == "build":
        build_selections(args.lang, args.data_dir or default_data_dir())
    elif args.command == "build-all":
        if build_all_selections(
            args.data_dir or default_data_dir(), args.min_articles, args.offset
        ):
            sys.exit(1)
    elif args.command == "list":
        for wiki_lang in get_wiki_languages_exceeding_count(args.min_articles):
            print(f"{wiki_lang.code} {wiki_lang.total}")


if __name__ == "__main__":
    app_logging.configure_logging()
    main()
