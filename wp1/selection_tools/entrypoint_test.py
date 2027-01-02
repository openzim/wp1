import datetime
import pathlib
import tempfile
import unittest
import subprocess
from unittest.mock import call, patch

from wp1.base_db_test import BaseWpOneDbTest
from wp1.config import override_settings
from wp1.exceptions import Wp1Error, Wp1ScoreProcessingError
from wp1.selection_tools import entrypoint
from wp1.selection_tools.models import ArticleRating, WikiLang
from wp1.selection_tools.scores import generate_scores_from_rows

RATINGS = [
    ("Germany", "C-Class", "Mid-Class"),
    ("Military_science,_technology,_and_theory", "B-Class", "Top-Class"),
]
EXPECTED_RATINGS = [
    "Germany=C-Class:Mid-Class",
    "Military_science,_technology,_and_theory=B-Class:Top-Class",
]


class EntrypointTest(BaseWpOneDbTest):
    def _insert_ratings(self, article):
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings"
                " (r_project, r_namespace, r_article, r_quality, r_importance)"
                " VALUES (%s, 0, %s, %s, %s)",
                [
                    (project, article, quality, importance)
                    for project, quality, importance in RATINGS
                ],
            )

    def test_fetch_ratings(self):
        ratings = [
            ("Tank", "Germany", "C-Class", "Mid-Class"),
            ("Tank", "Military_history", "B-Class", "Top-Class"),
            ("Berlin", "Germany", "GA-Class", "Top-Class"),
            ("Berlin", "Cities", "B-Class", None),
        ]
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings"
                " (r_article, r_project, r_namespace, r_quality, r_importance)"
                " VALUES (%s, %s, 0, %s, %s)",
                ratings,
            )

        actual = list(entrypoint.fetch_ratings_from_db(self.wp10db))

        self.assertCountEqual([ArticleRating(*rating) for rating in ratings], actual)

    def test_fetch_page_metrics_project_name_with_comma(self):
        self._insert_ratings("Tank")
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_page_id, tp_article, tp_size)"
                ' VALUES ("en", 1, "Tank", 1000)'
            )

        actual = list(
            entrypoint.fetch_page_metrics_from_db(self.wp10db, "en", with_ratings=True)
        )

        self.assertEqual(1, len(actual))
        self.assertEqual(EXPECTED_RATINGS, sorted(actual[0].ratings))

    def test_fetch_page_metrics_by_page_id(self):
        # Staged views are matched to pages by id: another page id staged
        # under the same title (a page renamed between reads) is not counted.
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_page_id, tp_article, tp_size)"
                ' VALUES ("en", 10, "Apple", 1000)'
            )
            cursor.execute(
                "INSERT INTO temp_pageviews (tp_lang, tp_page_id, tp_article, tp_views)"
                ' VALUES ("en", 10, "Apple", 900000), ("en", 555, "Apple", 3)'
            )

        actual = list(
            entrypoint.fetch_page_metrics_from_db(self.wp10db, "en", with_ratings=False)
        )

        self.assertEqual(
            [("Apple", 10, 900000)], [(r.title, r.page_id, r.views) for r in actual]
        )

    def test_fetch_page_scores_and_ratings_project_name_with_comma(self):
        self._insert_ratings("Tank")
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_page_id, ps_article, ps_score)"
                ' VALUES ("en", 1, "Tank", 500)'
            )

        actual = list(
            entrypoint.fetch_page_scores_and_ratings_from_db(
                self.wp10db, "en", with_ratings=True
            )
        )

        self.assertEqual(1, len(actual))
        self.assertEqual(EXPECTED_RATINGS, sorted(actual[0].ratings))

    def test_fetch_page_scores_and_ratings_without_ratings(self):
        # The ratings are enwiki's; a frwiki page with the same title has none.
        self._insert_ratings("Paris")
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_page_id, ps_article,"
                " ps_size, ps_links, ps_lang_links, ps_views, ps_score)"
                ' VALUES ("fr", 7, "Paris", 2, 3, 4, 1, 500)'
            )

        actual = list(
            entrypoint.fetch_page_scores_and_ratings_from_db(
                self.wp10db, "fr", with_ratings=False
            )
        )

        self.assertEqual([("Paris", 7, 2, 3, 4, 1)], [r.as_tsv_row() for r in actual])

    def test_ratings_with_null_quality_or_importance(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO ratings"
                " (r_project, r_namespace, r_article, r_quality, r_importance)"
                ' VALUES ("Alpha", 0, "Foo", "FA-Class", NULL),'
                ' ("Beta", 0, "Foo", NULL, "Low-Class")'
            )
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_page_id, tp_article, tp_size)"
                ' VALUES ("en", 1, "Foo", 1000)'
            )
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_page_id, ps_article, ps_score)"
                ' VALUES ("en", 1, "Foo", 500)'
            )
        expected = ("Alpha=FA-Class:NULL", "Beta=NULL:Low-Class")

        metrics = list(
            entrypoint.fetch_page_metrics_from_db(self.wp10db, "en", with_ratings=True)
        )
        scores = list(
            entrypoint.fetch_page_scores_and_ratings_from_db(
                self.wp10db, "en", with_ratings=True
            )
        )

        self.assertEqual(expected, tuple(sorted(metrics[0].ratings)))
        self.assertEqual(expected, scores[0].ratings)

    def test_fetch_page_scores_and_ratings_orders_ratings(self):
        ratings = [
            ("Zoology", 0, "B-Class", "Mid-Class"),
            ("Germany", 14, "Category-Class", "NA-Class"),
            ("Military_history", 0, "B-Class", "Top-Class"),
            ("Germany", 0, "C-Class", "Mid-Class"),
            ("Armour", 0, "Start-Class", "Low-Class"),
        ]
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings"
                " (r_article, r_project, r_namespace, r_quality, r_importance)"
                ' VALUES ("Tank", %s, %s, %s, %s)',
                ratings,
            )
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_page_id, ps_article, ps_score)"
                ' VALUES ("en", 1, "Tank", 500)'
            )

        actual = list(
            entrypoint.fetch_page_scores_and_ratings_from_db(
                self.wp10db, "en", with_ratings=True
            )
        )

        # By project. Germany's Category:Tank rating is not the article's.
        self.assertEqual(
            (
                "Armour=Start-Class:Low-Class",
                "Germany=C-Class:Mid-Class",
                "Military_history=B-Class:Top-Class",
                "Zoology=B-Class:Mid-Class",
            ),
            actual[0].ratings,
        )

    def test_ratings_of_other_namespaces(self):
        # Physics is rated as an article and, under the same title, as a
        # category; only the first is the article's.
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO ratings"
                " (r_project, r_namespace, r_article, r_quality, r_importance)"
                ' VALUES ("Physics", 0, "Physics", "GA-Class", "Top-Class"),'
                ' ("Physics", 14, "Physics", "Category-Class", "NA-Class"),'
                ' ("Science", 14, "Physics", "Category-Class", "NA-Class")'
            )
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_page_id, tp_article, tp_size)"
                ' VALUES ("en", 1, "Physics", 1000)'
            )
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_page_id, ps_article, ps_score)"
                ' VALUES ("en", 1, "Physics", 500)'
            )
        expected = ("Physics=GA-Class:Top-Class",)

        metrics = list(
            entrypoint.fetch_page_metrics_from_db(self.wp10db, "en", with_ratings=True)
        )
        scores = list(
            entrypoint.fetch_page_scores_and_ratings_from_db(
                self.wp10db, "en", with_ratings=True
            )
        )

        self.assertEqual(expected, metrics[0].ratings)
        self.assertEqual(expected, scores[0].ratings)
        # GA (400) and Top (400), not averaged with the category's 0 and 0.
        self.assertEqual([("Physics", 800)], list(generate_scores_from_rows(metrics)))

    def test_fetch_page_scores_and_ratings_page_id_order(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_page_id, ps_article, ps_score)"
                ' VALUES ("en", 3, "Gamma", 900), ("en", 1, "Alpha", 100),'
                ' ("en", 2, "Beta", 500)'
            )

        actual = entrypoint.fetch_page_scores_and_ratings_from_db(
            self.wp10db, "en", with_ratings=True
        )

        self.assertEqual([1, 2, 3], [row.page_id for row in actual])

    def test_fetch_page_scores_ties_by_title_descending(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_page_id, ps_article, ps_score)"
                ' VALUES ("en", 1, "Aaa", 100), ("en", 2, "Zzz", 100),'
                ' ("en", 3, "Mmm", 100), ("en", 4, "Bbb", 200)'
            )

        actual = entrypoint.fetch_page_scores_from_db(self.wp10db, "en")

        self.assertEqual(["Bbb", "Zzz", "Mmm", "Aaa"], [row.article for row in actual])


class BuildTopSelectionsTest(unittest.TestCase):
    def _tops(self, n):
        """Build the tops for a scores.tsv of n pages, by file name."""
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (d / "scores.tsv").write_text(
            "".join(f"Page_{i}\t{n - i}\n" for i in range(n)), encoding="utf-8"
        )

        entrypoint.build_top_selections(d / "scores.tsv", d / "tops")

        return {p.name: p.read_text().split() for p in (d / "tops").iterdir()}

    def test_largest_tier_dropped(self):
        # 600 pages fill the 10 to 500 tiers; as in the Perl, 500 is dropped.
        actual = self._tops(600)

        self.assertEqual(["10.tsv", "100.tsv", "50.tsv"], sorted(actual))
        self.assertEqual([f"Page_{i}" for i in range(50)], actual["50.tsv"])

    def test_too_few_pages(self):
        self.assertEqual({}, self._tops(10))
        self.assertEqual({}, self._tops(11))


LANGS = [WikiLang("English", "en", 7000000), WikiLang("French", "fr", 2700000)]
DATA_DIR = pathlib.Path("/unused")


class FakeProgress:
    def __init__(self, built=(), attempts=None):
        self.built = set(built)
        self.attempts_by_lang = dict(attempts or {})

    def is_built(self, lang_code):
        return lang_code in self.built

    def attempts(self, lang_code):
        return self.attempts_by_lang.get(lang_code, 0)

    def record_attempt(self, lang_code):
        self.attempts_by_lang[lang_code] = self.attempts(lang_code) + 1

    def mark_built(self, lang_code):
        self.built.add(lang_code)


@patch("wp1.selection_tools.entrypoint.time.sleep")
@patch(
    "wp1.selection_tools.entrypoint.get_wiki_languages_exceeding_count",
    return_value=LANGS,
)
@patch("wp1.selection_tools.entrypoint.build_selections")
@patch("wp1.selection_tools.entrypoint.prepare_pageviews")
class BuildAllSelectionsTest(unittest.TestCase):
    def setUp(self):
        self.mock_check = self.enterContext(
            patch("wp1.selection_tools.entrypoint.check_upload_target")
        )

    def test_upload_target_unusable(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        self.mock_check.side_effect = Wp1Error("Cannot upload")

        with self.assertRaises(Wp1Error):
            entrypoint.build_all_selections(DATA_DIR)

        # Checked before the dump is downloaded, and before any build.
        mock_prepare.assert_not_called()
        mock_build.assert_not_called()

    def test_dump_unavailable(self, mock_prepare, mock_build, mock_langs, mock_sleep):
        mock_prepare.side_effect = Wp1ScoreProcessingError("truncated")

        with self.assertRaises(Wp1ScoreProcessingError):
            entrypoint.build_all_selections(DATA_DIR)

        mock_build.assert_not_called()

    def test_failed_language(self, mock_prepare, mock_build, mock_langs, mock_sleep):
        mock_langs.return_value = [*LANGS, WikiLang("German", "de", 3000000)]

        def build(lang, data_dir):
            if lang == "fr":
                raise Exception("boom")

        mock_build.side_effect = build

        with self.assertLogs(entrypoint.logger, level="INFO") as logs:
            failed = entrypoint.build_all_selections(DATA_DIR)

        self.assertEqual(["fr"], failed)
        # French gets its four attempts and German is still built.
        self.assertEqual(
            ["en", "fr", "fr", "fr", "fr", "de"],
            [call.args[0] for call in mock_build.call_args_list],
        )
        self.assertEqual([], [line for line in logs.output if "successfully" in line])

    def test_failed_english_stops_the_run(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        def build(lang, data_dir):
            if lang == "en":
                raise Exception("boom")

        mock_build.side_effect = build

        failed = entrypoint.build_all_selections(DATA_DIR)

        self.assertEqual(["en"], failed)
        # The other wikis need enwiki's project lists, so none is built.
        self.assertEqual(
            ["en", "en", "en", "en"],
            [call.args[0] for call in mock_build.call_args_list],
        )

    def test_failed_attempt_then_built(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        mock_build.side_effect = [Exception("boom"), None, None]

        failed = entrypoint.build_all_selections(DATA_DIR)

        self.assertEqual([], failed)
        self.assertEqual(
            ["en", "en", "fr"], [call.args[0] for call in mock_build.call_args_list]
        )

    def test_progress_skips_built_languages(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        progress = FakeProgress(built=["en"])

        failed = entrypoint.build_all_selections(DATA_DIR, progress=progress)

        self.assertEqual([], failed)
        self.assertEqual(["fr"], [call.args[0] for call in mock_build.call_args_list])
        self.assertEqual({"en", "fr"}, progress.built)
        self.assertEqual({"fr": 1}, progress.attempts_by_lang)

    def test_progress_records_failed_attempts(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        def build(lang, data_dir):
            if lang == "fr":
                raise Exception("boom")

        mock_build.side_effect = build
        progress = FakeProgress()

        failed = entrypoint.build_all_selections(DATA_DIR, progress=progress)

        self.assertEqual(["fr"], failed)
        self.assertEqual({"en"}, progress.built)
        self.assertEqual({"en": 1, "fr": 4}, progress.attempts_by_lang)

    def test_progress_gives_up_after_monthly_attempts(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        mock_build.side_effect = Exception("boom")
        # French has two attempts left this month.
        progress = FakeProgress(
            built=["en"], attempts={"fr": entrypoint.MAX_ATTEMPTS_PER_MONTH - 2}
        )

        failed = entrypoint.build_all_selections(DATA_DIR, progress=progress)

        self.assertEqual(["fr"], failed)
        self.assertEqual(
            ["fr", "fr"], [call.args[0] for call in mock_build.call_args_list]
        )
        self.assertEqual(
            entrypoint.MAX_ATTEMPTS_PER_MONTH, progress.attempts_by_lang["fr"]
        )

    def test_progress_english_given_up_stops_the_run(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        progress = FakeProgress(attempts={"en": entrypoint.MAX_ATTEMPTS_PER_MONTH})

        failed = entrypoint.build_all_selections(DATA_DIR, progress=progress)

        self.assertEqual(["en"], failed)
        mock_build.assert_not_called()


class BuildSelectionsTest(unittest.TestCase):
    @patch("wp1.selection_tools.entrypoint.wp10_connect")
    @patch("wp1.selection_tools.entrypoint.check_upload_target")
    def test_needs_enwiki_project_lists(self, mock_check, mock_connect):
        data_dir = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))

        with self.assertRaisesRegex(Wp1Error, "build en first"):
            entrypoint.build_selections("fr", data_dir)

        # Refused before any work, instead of publishing no projects/.
        mock_connect.assert_not_called()


@patch(
    "wp1.selection_tools.entrypoint.get_current_datetime",
    return_value=datetime.datetime(2026, 12, 2),
)
class PublishedNameTest(unittest.TestCase):
    @override_settings(SELECTION_TOOLS_USE_BETA_NAMING=True)
    def test_beta_naming(self, mock_now):
        self.assertEqual("enwikinew_2026-12", entrypoint.published_name("en"))
        self.assertEqual("frwikinew_2026-12", entrypoint.published_name("fr"))

    @override_settings(SELECTION_TOOLS_USE_BETA_NAMING=False)
    def test_real_naming(self, mock_now):
        self.assertEqual("enwiki_2026-12", entrypoint.published_name("en"))
        self.assertEqual("frwiki_2026-12", entrypoint.published_name("fr"))


REMOTE = entrypoint.RemoteConfig("upload.example.org", "2222", "/srv/wp1")


@patch("wp1.selection_tools.entrypoint.subprocess.run")
class CheckUploadTargetTest(unittest.TestCase):
    @override_settings(
        SELECTION_TOOLS_UPLOAD_TARGET="upload.example.org:2222:/srv/wp1",
        SELECTION_TOOLS_SSH_KEY=None,
        SELECTION_TOOLS_KNOWN_HOSTS=None,
    )
    def test_reachable(self, mock_run):
        mock_run.return_value = subprocess.CompletedProcess([], 0, "", "")

        actual = entrypoint.check_upload_target()

        self.assertEqual(REMOTE, actual)
        args = mock_run.call_args.args[0]
        self.assertEqual(["sftp", "-b", "-", "-P", "2222"], args[:5])
        self.assertIn("BatchMode=yes", args)
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertNotIn("-i", args)
        self.assertEqual("upload.example.org", args[-1])
        self.assertEqual('cd "/srv/wp1"\n', mock_run.call_args.kwargs["input"])

    @override_settings(
        SELECTION_TOOLS_UPLOAD_TARGET="upload.example.org:2222:/srv/wp1",
        SELECTION_TOOLS_SSH_KEY="/keys/id_ed25519",
        SELECTION_TOOLS_KNOWN_HOSTS="/keys/known_hosts",
    )
    def test_key_and_known_hosts(self, mock_run):
        mock_run.return_value = subprocess.CompletedProcess([], 0, "", "")

        entrypoint.check_upload_target()

        args = mock_run.call_args.args[0]
        self.assertEqual("/keys/id_ed25519", args[args.index("-i") + 1])
        self.assertIn("UserKnownHostsFile=/keys/known_hosts", args)
        self.assertIn("StrictHostKeyChecking=yes", args)

    @override_settings(SELECTION_TOOLS_UPLOAD_TARGET=None)
    def test_no_target(self, mock_run):
        with self.assertRaisesRegex(Wp1Error, "SELECTION_TOOLS_UPLOAD_TARGET"):
            entrypoint.check_upload_target()

        mock_run.assert_not_called()

    @override_settings(SELECTION_TOOLS_UPLOAD_TARGET="upload.example.org::/srv/wp1")
    def test_unreachable(self, mock_run):
        mock_run.return_value = subprocess.CompletedProcess(
            [], 255, "", "Permission denied (publickey)."
        )

        with self.assertRaisesRegex(Wp1Error, "Permission denied"):
            entrypoint.check_upload_target()

    @override_settings(SELECTION_TOOLS_UPLOAD_TARGET="upload.example.org::/srv/nope")
    def test_missing_directory(self, mock_run):
        mock_run.return_value = subprocess.CompletedProcess(
            [], 1, "", "realpath /srv/nope: No such file"
        )

        with self.assertRaisesRegex(Wp1Error, "No such file"):
            entrypoint.check_upload_target()


@patch("wp1.selection_tools.entrypoint.time.sleep")
@patch("wp1.selection_tools.entrypoint.subprocess.run")
class UploadDirTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_retries_the_copy_alone(self, mock_run, mock_sleep):
        failed = subprocess.CalledProcessError(1, "scp")
        mock_run.side_effect = [failed, failed, None]

        entrypoint._upload_dir(self.dir, REMOTE)

        self.assertEqual(3, mock_run.call_count)
        self.assertEqual("scp", mock_run.call_args.args[0][0])
        self.assertEqual([call(60), call(120)], mock_sleep.call_args_list)

    def test_gives_up(self, mock_run, mock_sleep):
        mock_run.side_effect = subprocess.CalledProcessError(1, "scp")

        with self.assertRaises(subprocess.CalledProcessError):
            entrypoint._upload_dir(self.dir, REMOTE)

        self.assertEqual(entrypoint.UPLOAD_ATTEMPTS, mock_run.call_count)


class MainTest(unittest.TestCase):
    @patch("sys.argv", ["entrypoint", "build-all"])
    @patch("wp1.selection_tools.entrypoint.build_all_selections", return_value=["fr"])
    def test_build_all_exit_code_when_a_language_failed(self, mock_build_all):
        with self.assertRaises(SystemExit) as cm:
            entrypoint.main()

        self.assertEqual(1, cm.exception.code)
