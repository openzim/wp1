"""wp1.logic.project with str values from the databases.

Once text decoding is enabled in wp1.db (#1200), text columns of both the
wiki replica and enwp10 come back as str instead of bytes. These tests feed
str rows and models through the code paths that read them. Timestamps stay
bytes.
"""

import datetime
import unittest
from unittest.mock import MagicMock, patch

import wp1.logic.project as logic_project
from wp1.constants import AssessmentKind
from wp1.models.wiki.page import Page
from wp1.models.wp10.project import Project
from wp1.models.wp10.rating import Rating

CL_TIMESTAMP = datetime.datetime(2026, 1, 1, 12, 0, 0)


def _project():
    return Project(p_project="Catholicism", p_timestamp=b"20260101000000")


def _rating(title, quality, importance, namespace=0):
    return Rating(
        r_project="Catholicism",
        r_namespace=namespace,
        r_article=title,
        r_quality=quality,
        r_quality_timestamp=b"2026-01-01T12:00:00Z",
        r_importance=importance,
        r_importance_timestamp=b"2026-01-01T12:00:00Z",
    )


def _talk_page(title):
    # Ratings are read from the categories of talk pages (namespace 1).
    return Page(
        page_id=1, page_namespace=1, page_title=title, cl_timestamp=CL_TIMESTAMP
    )


class ProjectStrValuesTest(unittest.TestCase):

    def test_article_ref_is_the_same_for_str_and_bytes_titles(self):
        self.assertEqual(b"0:Pope", logic_project._article_ref(0, "Pope"))
        self.assertEqual(
            logic_project._article_ref(4, b"Caf\xc3\xa9"),
            logic_project._article_ref(4, "Café"),
        )

    def test_project_progress_key(self):
        self.assertEqual(
            b"progress:Catholicism",
            logic_project._project_progress_key("Catholicism"),
        )
        self.assertEqual(
            logic_project._project_progress_key(b"Catholicism"),
            logic_project._project_progress_key("Catholicism"),
        )

    @patch("wp1.logic.project.logic_page.get_pages_by_category")
    def test_project_names_to_update(self, mock_get_pages):
        mock_get_pages.return_value = [
            Page(page_id=1, page_namespace=14, page_title=title)
            for title in (
                "Catholicism_articles_by_quality",
                "Articles_by_quality",
                "Catholicism_articles_by_importance",
            )
        ]

        actual = list(logic_project.project_names_to_update(MagicMock()))

        self.assertEqual([b"Catholicism"], actual)

    @patch("wp1.logic.project.logic_category.insert_or_update")
    def test_update_category(self, mock_insert):
        rating_to_category = {}

        logic_project.update_category(
            MagicMock(),
            _project(),
            Page(page_id=1, page_namespace=14, page_title="FA-Class_Catholicism"),
            {},
            AssessmentKind.QUALITY,
            rating_to_category,
        )

        self.assertEqual(
            {"FA-Class": ("FA-Class_Catholicism", 500)}, rating_to_category
        )
        mock_insert.assert_called_once()
        self.assertEqual(b"FA-Class", mock_insert.call_args[0][1].c_rating)

    @patch("wp1.logic.project.logic_category.insert_or_update")
    def test_update_category_extra(self, mock_insert):
        rating_to_category = {}
        extra = {"extra": {"Portal_Catholicism": {"title": "Portal", "ranking": 1}}}

        logic_project.update_category(
            MagicMock(),
            _project(),
            Page(page_id=1, page_namespace=14, page_title="Portal_Catholicism"),
            extra,
            AssessmentKind.QUALITY,
            rating_to_category,
        )

        self.assertEqual({"Portal": ("Portal_Catholicism", 1)}, rating_to_category)

    @patch("wp1.logic.project.logic_rating.add_log_for_rating")
    @patch("wp1.logic.project.logic_rating.insert_or_update")
    @patch("wp1.logic.project.logic_page.get_pages_by_category")
    @patch("wp1.logic.project.update_project_categories_by_kind")
    @patch("wp1.logic.project.logic_rating.get_project_ratings")
    def test_update_project_assessments_unchanged_rating(
        self,
        mock_get_ratings,
        mock_categories,
        mock_get_pages,
        mock_insert,
        mock_add_log,
    ):
        """An article whose ratings didn't change is neither written nor logged."""
        mock_get_ratings.return_value = [_rating("Pope", "FA-Class", "Top-Class")]
        mock_categories.side_effect = lambda _wikidb, _wp10db, _project, _extra, kind: (
            {"FA-Class": ("FA-Class_Catholicism_articles", 500)}
            if kind == AssessmentKind.QUALITY
            else {"Top-Class": ("Top-importance_Catholicism_articles", 400)}
        )
        mock_get_pages.return_value = [_talk_page("Pope")]

        logic_project.update_project_assessments(
            MagicMock(), MagicMock(), MagicMock(), _project(), {}
        )

        mock_insert.assert_not_called()
        mock_add_log.assert_not_called()

    @patch("wp1.logic.project.logic_rating.insert_or_update")
    @patch("wp1.logic.project.logic_page.get_move_data")
    def test_process_unseen_articles_skips_unrated(self, mock_move, mock_insert):
        """An unseen article that was NotA-Class for both kinds is skipped."""
        old_ratings = {
            b"0:Pope": _rating("Pope", "FA-Class", "Top-Class"),
            b"0:Gone": _rating("Gone", "NotA-Class", "NotA-Class"),
        }

        logic_project.process_unseen_articles(
            MagicMock(),
            MagicMock(),
            MagicMock(),
            _project(),
            old_ratings,
            {b"0:Pope"},
            {b"0:Pope"},
        )

        mock_move.assert_not_called()
        mock_insert.assert_not_called()

    @patch("wp1.logic.project.logic_rating.add_log_for_rating")
    @patch("wp1.logic.project.logic_rating.insert_or_update")
    @patch("wp1.logic.project.logic_page.update_page_moved")
    @patch("wp1.logic.project.logic_page.get_move_data")
    def test_process_unseen_articles_moved(
        self, mock_move, mock_update_moved, mock_insert, mock_add_log
    ):
        old_ratings = {
            b"0:Pope": _rating("Pope", "FA-Class", "Top-Class"),
            b"0:Old_name": _rating("Old_name", "B-Class", "Mid-Class"),
        }
        mock_move.return_value = {
            "dest_ns": 0,
            "dest_title": "New_name",
            "timestamp_dt": CL_TIMESTAMP,
        }

        moved = logic_project.process_unseen_articles(
            MagicMock(),
            MagicMock(),
            MagicMock(),
            _project(),
            old_ratings,
            {b"0:Pope"},
            {b"0:Pope"},
        )

        self.assertEqual({b"0:New_name"}, moved)
        mock_update_moved.assert_called_once()

    @patch("wp1.logic.project.logic_rating.add_log_for_rating")
    @patch("wp1.logic.project.logic_rating.insert_or_update")
    @patch("wp1.logic.project.logic_page.get_move_data")
    def test_process_unseen_articles_not_rated_for_one_kind(
        self, mock_move, mock_insert, mock_add_log
    ):
        """An article missing from the quality categories whose quality is
        NotA-Class already has nothing to reset."""
        old_ratings = {
            b"0:Pope": _rating("Pope", "FA-Class", "Top-Class"),
            b"0:Saint": _rating("Saint", "NotA-Class", "Mid-Class"),
        }

        logic_project.process_unseen_articles(
            MagicMock(),
            MagicMock(),
            MagicMock(),
            _project(),
            old_ratings,
            {b"0:Pope"},
            {b"0:Pope", b"0:Saint"},
        )

        mock_insert.assert_not_called()


if __name__ == "__main__":
    unittest.main()
