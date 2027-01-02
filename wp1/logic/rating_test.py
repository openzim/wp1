from datetime import datetime
from unittest.mock import MagicMock, patch

from wp1.base_db_test import BaseWpOneDbTest
from wp1.config import override_settings
from wp1.constants import AssessmentKind
from wp1.logic import log as logic_log
from wp1.logic import rating as logic_rating
from wp1.models.wp10.rating import Rating


class LogicRatingTest(BaseWpOneDbTest):

    def test_add_log_for_quality_rating(self):
        rating = Rating(
            r_project=b"Test Project",
            r_namespace=0,
            r_article=b"Testing Stuff",
            r_quality=b"GA-Class",
            r_quality_timestamp=b"2018-04-01T12:30:00Z",
        )
        logic_rating.add_log_for_rating(
            self.redis, rating, AssessmentKind.QUALITY, b"NotA-Class"
        )

        logs = logic_log.get_logs(self.redis, article=b"Testing Stuff")
        self.assertEqual(len(logs), 1)
        log = logs[0]
        self.assertEqual(b"Test Project", log.l_project)
        self.assertEqual(0, log.l_namespace)
        self.assertEqual(b"Testing Stuff", log.l_article)
        self.assertEqual(b"GA-Class", log.l_new)
        self.assertEqual(b"NotA-Class", log.l_old)
        self.assertEqual(b"quality", log.l_action)

    def test_add_log_for_importance_rating(self):
        rating = Rating(
            r_project=b"Test Project",
            r_namespace=0,
            r_article=b"Testing Stuff",
            r_importance=b"Mid-Class",
            r_importance_timestamp=b"2018-04-01T12:30:00Z",
        )
        logic_rating.add_log_for_rating(
            self.redis, rating, AssessmentKind.IMPORTANCE, b"NotA-Class"
        )

        logs = logic_log.get_logs(self.redis, article=b"Testing Stuff")
        self.assertEqual(len(logs), 1)
        log = logs[0]
        self.assertEqual(b"Test Project", log.l_project)
        self.assertEqual(0, log.l_namespace)
        self.assertEqual(b"Testing Stuff", log.l_article)
        self.assertEqual(b"Mid-Class", log.l_new)
        self.assertEqual(b"NotA-Class", log.l_old)
        self.assertEqual(b"importance", log.l_action)

    def test_add_log_suppressed_by_settings(self):
        rating = Rating(
            r_project=b"Test Project",
            r_namespace=0,
            r_article=b"Testing Stuff",
            r_quality=b"GA-Class",
            r_quality_timestamp=b"2018-04-01T12:30:00Z",
        )
        with override_settings(SUPPRESS_RATING_LOGS=1):
            logic_rating.add_log_for_rating(
                self.redis, rating, AssessmentKind.QUALITY, b"NotA-Class"
            )

        self.assertEqual(
            0, len(logic_log.get_logs(self.redis, article=b"Testing Stuff"))
        )


class GetProjectRatingByTypeTest(BaseWpOneDbTest):

    def _add_ratings(self, use_unassessed=False):
        qualities = ("FA-Class", "A-Class", "B-Class")
        if use_unassessed:
            qualities = qualities + ("Unassessed-Class",)
        ratings = []
        for i in range(25):
            for quality in ("FA-Class", "A-Class", "B-Class"):
                for importance in ("High-Class", "Low-Class"):
                    ratings.append(
                        {
                            "r_project": "Project 0",
                            "r_namespace": 0,
                            "r_article": "%s_%s_%s" % (quality, importance, i),
                            "r_score": 0,
                            "r_quality": quality,
                            "r_quality_timestamp": "20191225T00:00:00",
                            "r_importance": importance,
                            "r_importance_timestamp": "20191226T00:00:00",
                        }
                    )
                    ratings.append(
                        {
                            "r_project": "Project 1",
                            "r_namespace": 0,
                            "r_article": "%s_%s_%s" % (quality, importance, i),
                            "r_score": 0,
                            "r_quality": quality,
                            "r_quality_timestamp": "20191225T00:00:00",
                            "r_importance": importance,
                            "r_importance_timestamp": "20191226T00:00:00",
                        }
                    )

        for i in range(2, 10):
            ratings.append(
                {
                    "r_project": "Project %s" % i,
                    "r_namespace": 0,
                    "r_article": "Fake_Article",
                    "r_score": 0,
                    "r_quality": "FA-Class",
                    "r_quality_timestamp": "20191225T00:00:00",
                    "r_importance": "High-Class",
                    "r_importance_timestamp": "20191226T00:00:00",
                }
            )

        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES "
                "(%(r_project)s, %(r_namespace)s, %(r_article)s, %(r_score)s, "
                " %(r_quality)s, %(r_quality_timestamp)s, %(r_importance)s, "
                " %(r_importance_timestamp)s)",
                ratings,
            )
        self.wp10db.commit()

    def test_no_quality_or_importance(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(self.wp10db, b"Project 0")

        # Currently limited to 100 results
        self.assertEqual(100, len(ratings))
        for rating in ratings:
            self.assertEqual(b"Project 0", rating.r_project)

    def test_quality(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", quality=b"FA-Class"
        )

        self.assertEqual(50, len(ratings))
        for rating in ratings:
            self.assertEqual(b"FA-Class", rating.r_quality)

    def test_importance(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", importance=b"High-Class"
        )

        self.assertEqual(75, len(ratings))
        for rating in ratings:
            self.assertEqual(b"High-Class", rating.r_importance)

    def test_no_results(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", importance=b"Foo-Class"
        )
        self.assertEqual(0, len(ratings))

        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", quality=b"Bar-Class"
        )
        self.assertEqual(0, len(ratings))

        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", quality=b"Foo-Class", importance=b"Bar-Class"
        )
        self.assertEqual(0, len(ratings))

    def test_sorted_by_quality(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", importance=b"High-Class"
        )

        self.assertEqual(75, len(ratings))
        for rating in ratings[:25]:
            self.assertEqual(b"FA-Class", rating.r_quality)
        for rating in ratings[25:50]:
            self.assertEqual(b"A-Class", rating.r_quality)
        for rating in ratings[50:]:
            self.assertEqual(b"B-Class", rating.r_quality)

    def test_sorted_by_importance(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", quality=b"FA-Class"
        )

        self.assertEqual(50, len(ratings))
        for rating in ratings[:25]:
            self.assertEqual(b"High-Class", rating.r_importance)
        for rating in ratings[25:50]:
            self.assertEqual(b"Low-Class", rating.r_importance)

    def test_overall_sort_and_paging(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(self.wp10db, b"Project 0")

        self.assertEqual(100, len(ratings))
        for rating in ratings[:25]:
            self.assertEqual(b"FA-Class", rating.r_quality)
            self.assertEqual(b"High-Class", rating.r_importance)
        for rating in ratings[25:50]:
            self.assertEqual(b"FA-Class", rating.r_quality)
            self.assertEqual(b"Low-Class", rating.r_importance)
        for rating in ratings[50:75]:
            self.assertEqual(b"A-Class", rating.r_quality)
            self.assertEqual(b"High-Class", rating.r_importance)
        for rating in ratings[75:]:
            self.assertEqual(b"A-Class", rating.r_quality)
            self.assertEqual(b"Low-Class", rating.r_importance)

        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", page=2
        )

        self.assertEqual(50, len(ratings))
        for rating in ratings[:25]:
            self.assertEqual(b"B-Class", rating.r_quality)
            self.assertEqual(b"High-Class", rating.r_importance)
        for rating in ratings[25:50]:
            self.assertEqual(b"B-Class", rating.r_quality)
            self.assertEqual(b"Low-Class", rating.r_importance)

    def test_assessed_class(self):
        self._add_ratings(use_unassessed=True)
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", quality=b"Assessed-Class"
        )

        self.assertEqual(100, len(ratings))
        for rating in ratings:
            self.assertNotEqual(b"Unassessed-Class", rating.r_quality)

        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", quality=b"Assessed-Class", page=2
        )

        self.assertEqual(50, len(ratings))
        for rating in ratings:
            self.assertNotEqual(b"Unassessed-Class", rating.r_quality)

    def test_article_pattern(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", pattern="Class", limit=500
        )

        self.assertEqual(150, len(ratings))

    def _add_titled_ratings(self, titles):
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES ('Project T', 0, %s, 0, 'B-Class', "
                " '20191225T00:00:00', 'Low-Class', '20191226T00:00:00')",
                [(title,) for title in titles],
            )
        self.wp10db.commit()

    def _pattern_titles(self, pattern):
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project T", pattern=pattern, limit=500
        )
        return sorted(r.r_article for r in ratings)

    def test_article_pattern_with_spaces(self):
        # Titles are stored with underscores but shown, and typed, with spaces.
        self._add_titled_ratings(["World_War_II", "World_War_I", "Cold_War"])

        self.assertEqual(
            [b"World_War_I", b"World_War_II"], self._pattern_titles("World War")
        )
        self.assertEqual(
            [b"World_War_I", b"World_War_II"], self._pattern_titles("World_War")
        )

    def test_article_pattern_like_characters_are_literal(self):
        self._add_titled_ratings(["100%_Pure", "1000_Pure", "World-War_Z", "A_B"])

        self.assertEqual([b"100%_Pure"], self._pattern_titles("100%"))
        self.assertEqual([b"A_B"], self._pattern_titles("A_B"))
        self.assertEqual([b"A_B"], self._pattern_titles("A B"))
        self.assertEqual([], self._pattern_titles("World War"))

    def test_iterate_article_pattern_with_spaces(self):
        self._add_titled_ratings(["World_War_II", "Cold_War"])
        ratings = list(
            logic_rating.iterate_project_rating_by_type(
                self.wp10db, b"Project T", pattern="World War"
            )
        )

        self.assertEqual([b"World_War_II"], [r.r_article for r in ratings])

    def test_article_pattern_no_results(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", pattern="xyz", limit=500
        )

        self.assertEqual(0, len(ratings))

    def test_with_project_b_no_quality_importance(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db, b"Project 0", project_b_name=b"Project 1", limit=10
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_left_quality_only(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            quality="A-Class",
            project_b_name=b"Project 1",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"A-Class", r[0].r_quality)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_right_quality_only(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            project_b_name=b"Project 1",
            quality_b="A-Class",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"A-Class", r[1].r_quality)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_right_quality_assessed_class(self):
        self._add_ratings()
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES (%s, 0, 'Only_B_Unassessed', 0, %s, "
                " '20191225T00:00:00', 'Low-Class', '20191226T00:00:00')",
                [
                    ("Project 0", "FA-Class"),
                    ("Project 1", "Unassessed-Class"),
                ],
            )
        self.wp10db.commit()

        for quality_b in (b"Assessed-Class", "Assessed-Class"):
            with self.subTest(quality_b=quality_b):
                ratings = logic_rating.get_project_rating_by_type(
                    self.wp10db,
                    b"Project 0",
                    project_b_name=b"Project 1",
                    quality_b=quality_b,
                    limit=500,
                )
                self.assertEqual(150, len(ratings))
                for r in ratings:
                    self.assertNotEqual(b"Only_B_Unassessed", r[0].r_article)
                    self.assertNotEqual(b"Unassessed-Class", r[1].r_quality)

    def test_with_project_b_quality(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            quality="A-Class",
            project_b_name=b"Project 1",
            quality_b="A-Class",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"A-Class", r[1].r_quality)
            self.assertEqual(b"A-Class", r[0].r_quality)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_left_importance_only(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            importance="High-Class",
            project_b_name=b"Project 1",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"High-Class", r[0].r_importance)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_right_importance_only(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            project_b_name=b"Project 1",
            importance_b="High-Class",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"High-Class", r[1].r_importance)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_importance(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            importance="High-Class",
            project_b_name=b"Project 1",
            importance_b="High-Class",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"High-Class", r[1].r_importance)
            self.assertEqual(b"High-Class", r[0].r_importance)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_left_both(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            quality="A-Class",
            importance="High-Class",
            project_b_name=b"Project 1",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"A-Class", r[0].r_quality)
            self.assertEqual(b"High-Class", r[0].r_importance)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_right_both(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            project_b_name=b"Project 1",
            quality_b="A-Class",
            importance_b="High-Class",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"High-Class", r[1].r_importance)
            self.assertEqual(b"A-Class", r[1].r_quality)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_with_project_b_both(self):
        self._add_ratings()
        ratings = logic_rating.get_project_rating_by_type(
            self.wp10db,
            b"Project 0",
            quality="A-Class",
            importance="High-Class",
            project_b_name=b"Project 1",
            quality_b="A-Class",
            importance_b="High-Class",
            limit=10,
        )
        self.assertEqual(10, len(ratings))
        for r in ratings:
            self.assertEqual(r[0].r_article, r[1].r_article)
            self.assertEqual(b"High-Class", r[1].r_importance)
            self.assertEqual(b"High-Class", r[0].r_importance)
            self.assertEqual(b"A-Class", r[1].r_quality)
            self.assertEqual(b"A-Class", r[0].r_quality)
            self.assertEqual(b"Project 0", r[0].r_project)
            self.assertEqual(b"Project 1", r[1].r_project)

    def test_iterate_returns_all_rows(self):
        self._add_ratings()
        ratings = list(
            logic_rating.iterate_project_rating_by_type(self.wp10db, b"Project 0")
        )

        # All 150 ratings are returned, not just the first page of 100.
        self.assertEqual(150, len(ratings))
        for rating in ratings:
            self.assertEqual(b"Project 0", rating.r_project)

    def test_iterate_batches_smaller_than_total(self):
        self._add_ratings()
        ratings = list(
            logic_rating.iterate_project_rating_by_type(
                self.wp10db, b"Project 0", batch_size=7
            )
        )

        self.assertEqual(150, len(ratings))

    def test_iterate_quality(self):
        self._add_ratings()
        ratings = list(
            logic_rating.iterate_project_rating_by_type(
                self.wp10db, b"Project 0", quality=b"FA-Class"
            )
        )

        self.assertEqual(50, len(ratings))
        for rating in ratings:
            self.assertEqual(b"FA-Class", rating.r_quality)

    def test_iterate_pattern(self):
        self._add_ratings()
        ratings = list(
            logic_rating.iterate_project_rating_by_type(
                self.wp10db, b"Project 0", pattern="xyz"
            )
        )

        self.assertEqual(0, len(ratings))

    def test_iterate_namespace(self):
        self._add_ratings()
        ratings = list(
            logic_rating.iterate_project_rating_by_type(
                self.wp10db, b"Project 0", namespace=0
            )
        )

        self.assertEqual(150, len(ratings))

    def test_iterate_other_namespace(self):
        self._add_ratings()
        ratings = list(
            logic_rating.iterate_project_rating_by_type(
                self.wp10db, b"Project 0", namespace=14
            )
        )

        self.assertEqual(0, len(ratings))

    def test_iterate_limit(self):
        self._add_ratings()
        ratings = list(
            logic_rating.iterate_project_rating_by_type(
                self.wp10db, b"Project 0", limit=1
            )
        )

        self.assertEqual(1, len(ratings))


class GetRandomArticleTest(BaseWpOneDbTest):

    def _add_ratings(self):
        ratings = []
        for i in range(25):
            for quality in ("FA-Class", "A-Class", "B-Class"):
                for importance in ("High-Class", "Low-Class"):
                    ratings.append(
                        {
                            "r_project": "Project 0",
                            "r_namespace": 0,
                            "r_article": "%s_%s_%s" % (quality, importance, i),
                            "r_score": 0,
                            "r_quality": quality,
                            "r_quality_timestamp": "20191225T00:00:00",
                            "r_importance": importance,
                            "r_importance_timestamp": "20191226T00:00:00",
                        }
                    )
                    ratings.append(
                        {
                            "r_project": "Project 1",
                            "r_namespace": 0,
                            "r_article": "%s_%s_%s" % (quality, importance, i),
                            "r_score": 0,
                            "r_quality": quality,
                            "r_quality_timestamp": "20191225T00:00:00",
                            "r_importance": importance,
                            "r_importance_timestamp": "20191226T00:00:00",
                        }
                    )

        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES "
                "(%(r_project)s, %(r_namespace)s, %(r_article)s, %(r_score)s, "
                " %(r_quality)s, %(r_quality_timestamp)s, %(r_importance)s, "
                " %(r_importance_timestamp)s)",
                ratings,
            )
        self.wp10db.commit()

    def test_no_quality_or_importance(self):
        self._add_ratings()
        first_article = logic_rating.get_random_article(self.wp10db, b"Project 0")

        self.assertIsNotNone(first_article)
        self.assertIsInstance(first_article, Rating)
        self.assertEqual(b"Project 0", first_article.r_project)

    def test_quality(self):
        self._add_ratings()
        first_article = logic_rating.get_random_article(
            self.wp10db, b"Project 0", quality=b"FA-Class"
        )

        self.assertIsNotNone(first_article)
        self.assertIsInstance(first_article, Rating)
        self.assertEqual(b"Project 0", first_article.r_project)
        self.assertEqual(b"FA-Class", first_article.r_quality)

    def test_importance(self):
        self._add_ratings()
        first_article = logic_rating.get_random_article(
            self.wp10db, b"Project 0", importance=b"High-Class"
        )

        self.assertIsNotNone(first_article)
        self.assertIsInstance(first_article, Rating)
        self.assertEqual(b"Project 0", first_article.r_project)
        self.assertEqual(b"High-Class", first_article.r_importance)

    def test_quality_and_importance(self):
        self._add_ratings()
        first_article = logic_rating.get_random_article(
            self.wp10db, b"Project 0", quality=b"B-Class", importance=b"Low-Class"
        )

        self.assertIsNotNone(first_article)
        self.assertIsInstance(first_article, Rating)
        self.assertEqual(b"Project 0", first_article.r_project)
        self.assertEqual(b"B-Class", first_article.r_quality)
        self.assertEqual(b"Low-Class", first_article.r_importance)

    def test_assessed_quality(self):
        self._add_ratings()
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES ('Project 0', 0, 'Unassessed_Article', 0, "
                " 'Unassessed-Class', '20191225T00:00:00', 'Low-Class', "
                " '20191226T00:00:00')"
            )
        self.wp10db.commit()

        for _ in range(20):
            article = logic_rating.get_random_article(
                self.wp10db, b"Project 0", quality=b"Assessed-Class"
            )
            self.assertIsNotNone(article)
            self.assertEqual(b"Project 0", article.r_project)
            self.assertNotEqual(b"Unassessed-Class", article.r_quality)

    def test_assessed_quality_only_unassessed(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES ('Project 0', 0, 'Unassessed_Article', 0, "
                " 'Unassessed-Class', '20191225T00:00:00', 'Low-Class', "
                " '20191226T00:00:00')"
            )
        self.wp10db.commit()

        article = logic_rating.get_random_article(
            self.wp10db, b"Project 0", quality=b"Assessed-Class"
        )
        self.assertIsNone(article)

    def test_no_results(self):
        self._add_ratings()
        article = logic_rating.get_random_article(
            self.wp10db, b"Project 0", importance=b"Foo-Class"
        )
        self.assertIsNone(article)

        article = logic_rating.get_random_article(
            self.wp10db, b"Project 0", quality=b"Bar-Class"
        )
        self.assertIsNone(article)

        article = logic_rating.get_random_article(
            self.wp10db, b"Project 0", quality=b"Foo-Class", importance=b"Bar-Class"
        )
        self.assertIsNone(article)

    def test_nonexistent_project(self):
        self._add_ratings()
        article = logic_rating.get_random_article(self.wp10db, b"Nonexistent Project")
        self.assertIsNone(article)


class GetAllAssessmentNumbersTest(BaseWpOneDbTest):

    # A rating is "unassessed" iff its quality is one of these; everything else
    # counts as "assessed".
    UNASSESSED = ("NotA-Class", "Unassessed-Class")

    def _add_ratings(self, project, qualities):
        ratings = []
        for i, quality in enumerate(qualities):
            ratings.append(
                {
                    "r_project": project,
                    "r_namespace": 0,
                    "r_article": "Article_%s" % i,
                    "r_score": 0,
                    "r_quality": quality,
                    "r_quality_timestamp": "20191225T00:00:00",
                    "r_importance": "Low-Class",
                    "r_importance_timestamp": "20191226T00:00:00",
                }
            )
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES "
                "(%(r_project)s, %(r_namespace)s, %(r_article)s, %(r_score)s, "
                " %(r_quality)s, %(r_quality_timestamp)s, %(r_importance)s, "
                " %(r_importance_timestamp)s)",
                ratings,
            )
        self.wp10db.commit()

    def test_counts_assessed_and_unassessed(self):
        self._add_ratings(
            "Alpha",
            ("FA-Class", "A-Class", "B-Class", "NotA-Class", "Unassessed-Class"),
        )
        self._add_ratings("Beta", ("GA-Class", "Unassessed-Class"))

        result = logic_rating.get_all_assessment_numbers(self.wp10db)

        # Tuples of (project, unassessed, assessed), ordered by unassessed desc.
        self.assertEqual(
            [
                ("Alpha", 2, 3),
                ("Beta", 1, 1),
            ],
            result,
        )

    def test_orders_by_unassessed_descending(self):
        self._add_ratings("Few", ("FA-Class", "Unassessed-Class"))
        self._add_ratings(
            "Many", ("Unassessed-Class", "NotA-Class", "Unassessed-Class")
        )

        result = logic_rating.get_all_assessment_numbers(self.wp10db)

        self.assertEqual([p for p, _, _ in result], ["Many", "Few"])

    def test_returns_plain_ints_not_decimal(self):
        # Regression test: the query casts SUM() to UNSIGNED so values come back
        # as ints. Without the cast, the DECIMAL result is handed to pymysql as
        # raw bytes on a use_unicode=False connection and Decimal(bytes) raises
        # "conversion from bytes to Decimal is not supported" on Python 3.14.
        self._add_ratings("Alpha", ("FA-Class", "Unassessed-Class"))

        result = logic_rating.get_all_assessment_numbers(self.wp10db)

        _, unassessed, assessed = result[0]
        self.assertIsInstance(unassessed, int)
        self.assertIsInstance(assessed, int)

    def test_decodes_project_name_to_str(self):
        self._add_ratings("Alpha", ("FA-Class",))

        result = logic_rating.get_all_assessment_numbers(self.wp10db)

        self.assertEqual([("Alpha", 0, 1)], result)

    def test_no_ratings_returns_empty_list(self):
        result = logic_rating.get_all_assessment_numbers(self.wp10db)
        self.assertEqual([], result)

    def test_caches_result_in_redis(self):
        self._add_ratings("Alpha", ("FA-Class", "Unassessed-Class"))

        result = logic_rating.get_all_assessment_numbers(self.wp10db, self.redis)

        self.assertEqual(result, logic_rating.get_cached_assessment_numbers(self.redis))

    def test_returns_cached_value_without_querying_db(self):
        sentinel = [("Cached Project", 9, 99)]
        logic_rating.cache_assessment_numbers(self.redis, sentinel)
        # The DB has different (in fact, no) ratings, so a cache miss would
        # return [] instead of the sentinel.
        self._add_ratings("Alpha", ("FA-Class",))

        result = logic_rating.get_all_assessment_numbers(self.wp10db, self.redis)

        self.assertEqual(sentinel, result)

    def test_no_redis_skips_cache(self):
        self._add_ratings("Alpha", ("FA-Class",))

        result = logic_rating.get_all_assessment_numbers(self.wp10db, None)

        self.assertEqual([("Alpha", 0, 1)], result)

    def test_get_cached_returns_none_when_empty(self):
        self.assertIsNone(logic_rating.get_cached_assessment_numbers(self.redis))

    def test_get_cached_returns_none_for_none_redis(self):
        self.assertIsNone(logic_rating.get_cached_assessment_numbers(None))

    def test_cache_roundtrips_through_redis(self):
        data = [("Alpha", 2, 3)]
        logic_rating.cache_assessment_numbers(self.redis, data)
        self.assertEqual(data, logic_rating.get_cached_assessment_numbers(self.redis))

    def test_cache_none_redis_is_noop(self):
        # Should not raise.
        logic_rating.cache_assessment_numbers(None, [("Alpha", 0, 0)])

    def test_cache_sets_expiry(self):
        logic_rating.cache_assessment_numbers(self.redis, [("Alpha", 0, 1)])
        ttl = self.redis.ttl(logic_rating.ALL_ASSESSMENTS_CACHE_KEY)
        # A bit over 24h, so the daily refresh overwrites before expiry.
        self.assertGreater(ttl, 24 * 60 * 60)
        self.assertLessEqual(ttl, 25 * 60 * 60)

    def test_update_assessment_cache_populates_cache(self):
        # update_assessment_cache() opens its own connections (it's the recurring
        # job entry point), which in the test env are the same test DB/Redis.
        self._add_ratings("Alpha", ("FA-Class", "Unassessed-Class"))
        self.assertIsNone(logic_rating.get_cached_assessment_numbers(self.redis))

        result = logic_rating.update_assessment_cache()

        self.assertEqual([("Alpha", 1, 1)], result)
        self.assertEqual(
            [("Alpha", 1, 1)],
            logic_rating.get_cached_assessment_numbers(self.redis),
        )

    def test_update_assessment_cache_overwrites_stale_cache(self):
        # A read-through call would return this stale value; the warming job must
        # bypass it and recompute from the database.
        logic_rating.cache_assessment_numbers(self.redis, [("Stale", 5, 6)])
        self._add_ratings("Alpha", ("FA-Class",))

        logic_rating.update_assessment_cache()

        self.assertEqual(
            [("Alpha", 0, 1)],
            logic_rating.get_cached_assessment_numbers(self.redis),
        )

    @patch("wp1.logic.rating.get_all_assessment_numbers")
    @patch("wp1.wp10_db.connect")
    def test_update_assessment_cache_closes_wp10db_on_error(
        self, mock_wp10_connect, mock_get_numbers
    ):
        mock_wp10 = MagicMock()
        mock_wp10_connect.return_value = mock_wp10
        mock_get_numbers.side_effect = RuntimeError("query failure")

        with self.assertRaises(RuntimeError):
            logic_rating.update_assessment_cache()

        mock_wp10.close.assert_called_once_with()


class GetProjectArticlesTest(BaseWpOneDbTest):
    project = b"Catholicism"

    backlog = {
        b"Saint_Foo": b"20261001120000",
        b"Saint_Bar": b"20260915080000",
        b"Other_Project_Article": b"20261005000000",
    }

    ratings = [
        (b"Catholicism", b"Saint_Foo", b"Stub-Class", b"Low-Class"),
        (b"Catholicism", b"Saint_Bar", b"Start-Class", None),
        (b"Catholicism", b"Reviewed_Church", b"C-Class", b"Mid-Class"),
        (b"Water", b"Other_Project_Article", b"Stub-Class", b"Low-Class"),
    ]

    def setUp(self):
        super().setUp()
        with self.wp10db.cursor() as cursor:
            for project, article, quality, importance in self.ratings:
                cursor.execute(
                    """
                  INSERT INTO ratings
                    (r_project, r_namespace, r_article, r_quality, r_importance)
                  VALUES (%s, 0, %s, %s, %s)
                """,
                    (project, article, quality, importance),
                )
        self.wp10db.commit()

    def test_get_project_articles(self):
        actual = logic_rating.get_project_articles(
            self.wp10db, self.project, self.backlog
        )
        self.assertEqual(
            [
                {
                    "title": "Saint Bar",
                    "created": datetime(2026, 9, 15, 8),
                    "quality": b"Start-Class",
                    "importance": None,
                },
                {
                    "title": "Saint Foo",
                    "created": datetime(2026, 10, 1, 12),
                    "quality": b"Stub-Class",
                    "importance": b"Low-Class",
                },
            ],
            actual,
        )

    @patch("wp1.logic.rating.BATCH_SIZE", 1)
    def test_get_project_articles_batches(self):
        actual = logic_rating.get_project_articles(
            self.wp10db, self.project, self.backlog
        )
        self.assertEqual(["Saint Bar", "Saint Foo"], [a["title"] for a in actual])

    def test_get_project_articles_empty_backlog(self):
        actual = logic_rating.get_project_articles(self.wp10db, self.project, {})
        self.assertEqual([], actual)
