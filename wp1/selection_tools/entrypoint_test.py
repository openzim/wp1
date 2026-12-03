import unittest
from unittest.mock import patch

from wp1.base_db_test import BaseWpOneDbTest
from wp1.exceptions import Wp1ScoreProcessingError
from wp1.selection_tools import entrypoint
from wp1.selection_tools.models import ArticleRating, WikiLang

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

        # By project, then by namespace.
        self.assertEqual(
            (
                "Armour=Start-Class:Low-Class",
                "Germany=C-Class:Mid-Class",
                "Germany=Category-Class:NA-Class",
                "Military_history=B-Class:Top-Class",
                "Zoology=B-Class:Mid-Class",
            ),
            actual[0].ratings,
        )


LANGS = [WikiLang("English", "en", 7000000), WikiLang("French", "fr", 2700000)]


@patch("wp1.selection_tools.entrypoint.time.sleep")
@patch(
    "wp1.selection_tools.entrypoint.get_wiki_languages_exceeding_count",
    return_value=LANGS,
)
@patch("wp1.selection_tools.entrypoint.build_selections")
@patch("wp1.selection_tools.entrypoint.prepare_pageviews")
class BuildAllSelectionsTest(unittest.TestCase):
    def test_dump_unavailable(self, mock_prepare, mock_build, mock_langs, mock_sleep):
        mock_prepare.side_effect = Wp1ScoreProcessingError("truncated")

        with self.assertRaises(Wp1ScoreProcessingError):
            entrypoint.build_all_selections()

        mock_build.assert_not_called()

    def test_failed_language(self, mock_prepare, mock_build, mock_langs, mock_sleep):
        def build(lang, data_dir):
            if lang == "en":
                raise Exception("boom")

        mock_build.side_effect = build

        with self.assertLogs(entrypoint.logger, level="INFO") as logs:
            failed = entrypoint.build_all_selections()

        self.assertEqual(["en"], failed)
        # English gets its four attempts and French is still built.
        self.assertEqual(
            ["en", "en", "en", "en", "fr"],
            [call.args[0] for call in mock_build.call_args_list],
        )
        self.assertEqual([], [line for line in logs.output if "successfully" in line])

    def test_failed_attempt_then_built(
        self, mock_prepare, mock_build, mock_langs, mock_sleep
    ):
        mock_build.side_effect = [Exception("boom"), None, None]

        failed = entrypoint.build_all_selections()

        self.assertEqual([], failed)
        self.assertEqual(
            ["en", "en", "fr"], [call.args[0] for call in mock_build.call_args_list]
        )


class MainTest(unittest.TestCase):
    @patch("sys.argv", ["entrypoint", "build-all"])
    @patch("wp1.selection_tools.entrypoint.build_all_selections", return_value=["fr"])
    def test_build_all_exit_code_when_a_language_failed(self, mock_build_all):
        with self.assertRaises(SystemExit) as cm:
            entrypoint.main()

        self.assertEqual(1, cm.exception.code)
