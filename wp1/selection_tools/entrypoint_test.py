from wp1.base_db_test import BaseWpOneDbTest
from wp1.selection_tools import entrypoint
from wp1.selection_tools.models import ArticleRating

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
            entrypoint.fetch_page_scores_and_ratings_from_db(self.wp10db, "en")
        )

        self.assertEqual(1, len(actual))
        self.assertEqual(EXPECTED_RATINGS, sorted(actual[0].ratings))
