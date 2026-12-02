import bz2
from datetime import datetime
import os.path
from unittest.mock import patch, MagicMock, mock_open

import pymysql.err
import requests

from wp1.base_db_test import BaseCombinedDbTest
from wp1.exceptions import Wp1ScoreProcessingError
from wp1.selection_tools import scores
from wp1.selection_tools.models import (
    Pageview,
)

pageview_text = b"""af.wikipedia 1701 1402 desktop 4 F1
af.wikipedia 1701 1402 mobile-web 3 O2T1
af.wikipedia 1702 1404 mobile-web 3 L1O2
af.wikipedia 1702 1404 desktop 1 P1
af.wikipedia 1703 1405 mobile-web 3 C1O2
af.wikipedia 1703 1405 desktop 1 ^1
af.wikipedia 1704 1406 mobile-web 4 A1O2T1
af.wikipedia 1704 1406 desktop 2 F1
af.wikipedia 1705 1407 mobile-web 3 O3
af.wikipedia 1705 1407 desktop 1 F1
af.wikipedia 1706 1408 desktop 8 H8
af.wikipedia 1706 1408 mobile-web 4 C1O2Y1
af.wikipedia 1707 1409 mobile-web 2 O2
af.wikipedia 1707 1409 desktop 3 H1J1
af.wikipedia 1708 1410 desktop 4 V1]1
af.wikipedia 1708 1410 mobile-web 1 O1
af.wikipedia 1709 1411 desktop 2 F1
af.wikipedia 1709 1411 mobile-web 2 O2
af.wikipedia \xc3\xa9\xc3\xa1\xc3\xb8 3774 mobile-web 1 A1
af.wikipedia \xc3\xa9\xc3\xa1\xc3\xb8 3774 mobile-web 2 F2
af.wikipedia 1711 752 mobile-web 4 C1O2U1
af.wikipedia 1711 752 desktop 1 K1
af.wikipedia 1712 753 mobile-web 2 O2
af.wikipedia 1712 753 desktop 20 E12J7U1"""

pageview_error_text = b"""af.wikipedia 1701 1402 desktop 4 F1
af.wikipedia 1701 1402 mobile-web 3 O2T1
af.wikipedia 1702 1404 mobile-web 3 L1O2
af.wikipedia 1702 1404 desktop 1 P1
af.wikipedia - 1405 mobile-web 3 C1O2
af.wikipedia - 1405 desktop 1 ^1
af.wikipedia 1704 1406 mobile-web 4 A1O2T1
af.wikipedia 1704 1406 desktop 2 F1
af.wikipedia 1705 1407 mobile-web 3 O3
af.wikipedia 1705 1407 desktop 1 F1
af.wikipedia 1706 desktop 8 H8
af.wikipedia 1706 mobile-web 4 C1O2Y1
af.wikipedia 1707 1409 mobile-web 2 O2
af.wikipedia 1707 1409 desktop 3 H1J1
af.wikipedia 1708 1410 desktop X V1]1
af.wikipedia 1708 1410 mobile-web Z O1
af.wikipedia 1709 1411 desktop 2 F1
af.wikipedia 1709 1411 mobile-web 2 O2
af.wikipedia \xc3\xa9\xc3\xa1\xc3\xb8 3774 mobile-web 1 A1
af.wikipedia \xc3\xa9\xc3\xa1\xc3\xb8 3774 mobile-web 2 F2
af.wikipedia 1711 752 mobile-web 4 C1O2U1
af.wikipedia 1711 752 desktop 1 K1
af.wikipedia 1712 753 mobile-web 2 O2
af.wikipedia 1712 753 desktop 20 E12J7U1"""

pageview_sister_projects_text = b"""af.wikibooks Tuisblad 1 desktop 7 A7
af.wikipedia Appel 1402 desktop 2 B2
af.wikipedia Tuisblad 1 desktop 4 F1
af.wikipedia Tuisblad 1 mobile-web 3 O2T1
af.wikiquote Tuisblad 1 desktop 9 A9
af.wiktionary appel 1402 mobile-web 5 C5
commons.wikimedia Main_Page 1 desktop 8 A8"""

pageview_bz2 = bz2.compress(pageview_text)
pageview_error_bz2 = bz2.compress(pageview_error_text)
pageview_sister_projects_bz2 = bz2.compress(pageview_sister_projects_text)


class ScoresTest(BaseCombinedDbTest):
    def setUp(self):
        super().setUp()
        patcher = patch(
            "wp1.selection_tools.scores.wikipedia_langs", return_value={"en", "fr"}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch("wp1.selection_tools.scores.requests")
    def test_wiki_languages(self, mock_requests):
        mock_response = MagicMock()
        mock_response.text = (
            "id,lang,prefix,total,good,views,edits,users,admins,ts,loclang,images,"
            "loclanglink,activeusers,version,si_mainpage,si_base,si_sitename,si_generator,"
            "si_phpversion,si_phpsapi,si_dbtype,si_dbversion,si_rev,si_case,si_rights,"
            "si_lang,si_fallback8bitEncoding,si_writeapi,si_timezone,si_timeoffset,"
            "si_articlepath,si_scriptpath,si_script,si_variantarticlepath,si_server,"
            "si_wikiid,si_time,method,http,status,ratio\n"
            '2,English,en,60556624,6818615,63208806,1216695232,47328206,861,"2024-04-30 00:06:16",'
            'English,916605,English_language,122676,1.28.0-wmf.13,,,,"MediaWiki 1.43.0-wmf.2",,,,,'
            ",,,,,,,,,,,,,,,8,200,a,0.1126\n"
            '153,Cebuano,ceb,11228672,6118766,0,35037562,115188,5,"2024-04-30 00:01:34"'
            ',"Sinugboanong Binisaya",1,Sinugboanon,149,1.28.0-wmf.13,,,,"MediaWiki 1.43.0-wmf.2",,'
            ",,,,,,,,,,,,,,,,,,8,200,a,0.5449\n"
            '10,German,de,8007675,2905495,8543798,242922549,4359000,174,"2024-04-30 00:08:06",'
            'Deutsch,129233,Deutsch,17684,1.28.0-wmf.13,,,,"MediaWiki 1.43.0-wmf.2",,,,,,,,,,,,,,,,,'
            ",,,8,200,a,0.3628\n"
            '1,French,fr,13037937,2608568,2234272,214217598,4914029,146,"2024-04-30 00:08:24",'
            'Fran&#231;ais,71651,Fran&#231;ais,16929,1.28.0-wmf.13,,,,"MediaWiki 1.43.0-wmf.2",,,,,,,'
            ",,,,,,,,,,,,,8,200,a,0.2001\n"
        )
        mock_requests.get.return_value = mock_response

        actual = [lang.code for lang in scores.wiki_languages()]
        self.assertEqual(["en", "ceb", "de", "fr"], actual)

    @patch("wp1.selection_tools.scores.requests")
    def test_wiki_languages_raises_on_http_error(self, mock_requests):
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError
        mock_requests.get.return_value = mock_response

        with self.assertRaises(Wp1ScoreProcessingError):
            list(scores.wiki_languages())

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    def test_get_pageview_url(self, mock_datetime):
        actual = scores.get_pageview_url()
        self.assertEqual(
            "https://dumps.wikimedia.org/other/pageview_complete/monthly/"
            "2024/2024-04/pageviews-202404-user.bz2",
            actual,
        )

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    def test_get_pageview_url_prev(self, mock_datetime):
        actual = scores.get_pageview_url(prev=True)
        self.assertEqual(
            "https://dumps.wikimedia.org/other/pageview_complete/monthly/"
            "2024/2024-03/pageviews-202403-user.bz2",
            actual,
        )

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    def test_get_prev_file_path(self, mock_datetime):
        actual = scores.get_prev_file_path()
        self.assertEqual("/tmp/pageviews/pageviews-202403-user.bz2", str(actual))

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    def test_get_cur_file_path(self, mock_datetime):
        actual = scores.get_cur_file_path()
        self.assertEqual("/tmp/pageviews/pageviews-202404-user.bz2", str(actual))

    def test_get_pageview_file_path(self):
        actual = scores.get_pageview_file_path("pageviews-202404-user.bz2")
        self.assertEqual("/tmp/pageviews/pageviews-202404-user.bz2", str(actual))

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    @patch("wp1.selection_tools.scores.requests.get")
    def test_download_pageviews(self, mock_get_response, mock_datetime):
        context = MagicMock()
        resp = MagicMock()
        resp.iter_content.return_value = (pageview_bz2,)
        context.__enter__.return_value = resp
        mock_get_response.return_value = context

        file_path = scores.get_cur_file_path()
        if os.path.exists(file_path):
            os.remove(file_path)

        scores.download_pageviews()

        mock_get_response.assert_called_once()
        self.assertTrue(os.path.exists(file_path))

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    @patch("wp1.selection_tools.scores.requests.get")
    def test_download_pageviews_remove_prev(self, mock_get_response, mock_datetime):
        context = MagicMock()
        resp = MagicMock()
        resp.iter_content.return_value = (pageview_bz2,)
        context.__enter__.return_value = resp
        mock_get_response.return_value = context

        file_path = scores.get_prev_file_path()
        # Create empty file
        open(file_path, "a").close()

        scores.download_pageviews()

        self.assertFalse(os.path.exists(file_path))

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    @patch("wp1.selection_tools.scores.requests.get")
    def test_download_pageviews_skip_existing(self, mock_get_response, mock_datetime):
        context = MagicMock()
        resp = MagicMock()
        resp.iter_content.return_value = (pageview_bz2,)
        context.__enter__.return_value = resp
        mock_get_response.return_value = context

        file_path = scores.get_cur_file_path()
        # Create empty file
        open(file_path, "a").close()

        scores.download_pageviews()

        mock_get_response.assert_not_called()
        self.assertTrue(os.path.exists(file_path))

    @patch("wp1.selection_tools.scores.requests.get")
    def test_download_pageviews_handle_error(self, mock_get_response):
        context = MagicMock()
        resp = MagicMock()
        # Return partial data and then raise an exception
        resp.iter_content.side_effect = (
            pageview_bz2[:100],
            requests.exceptions.HTTPError,
        )
        context.__enter__.return_value = resp
        mock_get_response.return_value = context

        with self.assertRaises(Wp1ScoreProcessingError):
            scores.download_pageviews()

        file_path = scores.get_cur_file_path()
        self.assertFalse(os.path.exists(file_path))

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    @patch("builtins.open", new_callable=mock_open, read_data=pageview_bz2)
    def test_raw_pageviews(self, mock_file_open, mock_datetime):
        actual = b"\n".join(scores.raw_pageviews(mock_file_open))

        self.assertEqual(pageview_text, actual)

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    @patch("builtins.open", new_callable=mock_open, read_data=pageview_bz2)
    def test_raw_pageviews_decode(self, mock_file_open, mock_datetime):
        actual = "\n".join(scores.raw_pageviews(mock_file_open, decode=True))

        self.assertEqual(pageview_text.decode("utf-8"), actual)

    @patch("builtins.open", new_callable=mock_open, read_data=pageview_bz2)
    def test_pageview_components(self, mock_file_open):
        expected = [
            Pageview("af", "1701", "1402", 7),
            Pageview("af", "1702", "1404", 4),
            Pageview("af", "1703", "1405", 4),
            Pageview("af", "1704", "1406", 6),
            Pageview("af", "1705", "1407", 4),
            Pageview("af", "1706", "1408", 12),
            Pageview("af", "1707", "1409", 5),
            Pageview("af", "1708", "1410", 5),
            Pageview("af", "1709", "1411", 4),
            Pageview("af", b"\xc3\xa9\xc3\xa1\xc3\xb8".decode("utf-8"), "3774", 3),
            Pageview("af", "1711", "752", 5),
            Pageview("af", "1712", "753", 22),
        ]

        actual = list(scores.pageview_components(mock_file_open))

        self.assertEqual(expected, actual)

    @patch("builtins.open", new_callable=mock_open, read_data=pageview_error_bz2)
    def test_pageview_components_errors(self, mock_file_open):
        expected = [
            Pageview("af", "1701", "1402", 7),
            Pageview("af", "1702", "1404", 4),
            Pageview("af", "1704", "1406", 6),
            Pageview("af", "1705", "1407", 4),
            Pageview("af", "1707", "1409", 5),
            Pageview("af", "1709", "1411", 4),
            Pageview("af", b"\xc3\xa9\xc3\xa1\xc3\xb8".decode("utf-8"), "3774", 3),
            Pageview("af", "1711", "752", 5),
            Pageview("af", "1712", "753", 22),
        ]

        actual = list(scores.pageview_components(mock_file_open))

        self.assertEqual(expected, actual)

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data=pageview_sister_projects_bz2,
    )
    def test_pageview_components_only_wikipedia(self, mock_file_open):
        expected = [
            Pageview("af", "Appel", "1402", 2),
            Pageview("af", "Tuisblad", "1", 7),
        ]

        actual = list(scores.pageview_components(mock_file_open))

        self.assertEqual(expected, actual)

    def test_reset_missing_articles_pageviews(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_article, ps_page_id, ps_views)"
                """VALUES
        ("en", "Statue_of_Liberty", 1234, 100),
        ("en", "Eiffel_Tower", 2222, 50),
        ("fr", "Tour_Eiffel", 5678, 200)"""
            )
            cursor.execute(
                "INSERT INTO temp_pageviews (tp_lang, tp_article, tp_page_id, tp_views)"
                'VALUES ("en", "Eiffel_Tower", 2222, 50)'
            )

        scores.reset_missing_articles_pageviews(self.wp10db, "en")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 1234")
            self.assertEqual(cursor.fetchone()["ps_views"], 0)
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 2222")
            self.assertEqual(cursor.fetchone()["ps_views"], 50)
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 5678")
            self.assertEqual(cursor.fetchone()["ps_views"], 200)

    def test_delete_non_current_page_scores(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_article, ps_page_id, ps_views)"
                """VALUES
        ("en", "Current_Article", 1234, 100),
        ("en", "Old_Redirect", 999, 900),
        ("fr", "Tour_Eiffel", 5678, 200)"""
            )
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                'VALUES ("en", "Current_Article", 1234, 4096)'
            )

        scores.delete_non_current_page_scores(self.wp10db, "en")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 999")
            self.assertIsNone(cursor.fetchone())
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 1234")
            self.assertIsNotNone(cursor.fetchone())
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 5678")
            self.assertIsNotNone(cursor.fetchone())

    def test_insert_temp_pageviews(self):
        scores.insert_temp_pageviews(
            self.wp10db, "en", [(1234, "Statue_of_Liberty", 100)]
        )

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM temp_pageviews WHERE tp_page_id = 1234")
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(result["tp_lang"], b"en")
            self.assertEqual(result["tp_article"], b"Statue_of_Liberty")
            self.assertEqual(result["tp_page_id"], 1234)
            self.assertEqual(result["tp_views"], 100)

    def test_insert_temp_pageviews_existing(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pageviews (tp_lang, tp_article, tp_page_id, tp_views)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 100)'
            )

        scores.insert_temp_pageviews(
            self.wp10db, "en", [(1234, "Statue_of_Liberty", 200)]
        )

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM temp_pageviews WHERE tp_page_id = 1234")
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(result["tp_lang"], b"en")
            self.assertEqual(result["tp_article"], b"Statue_of_Liberty")
            self.assertEqual(result["tp_page_id"], 1234)
            self.assertEqual(result["tp_views"], 300)

    def test_swap_temp_pageviews_to_scores(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pageviews (tp_lang, tp_article, tp_page_id, tp_views)"
                """VALUES
        ("en", "Statue_of_Liberty", 1234, 100),
        ("fr", "Tour_Eiffel", 5678, 200),
        ("es", "Sagrada_Familia", 9101, 150)"""
            )

        scores.swap_temp_pageviews_to_scores(self.wp10db)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM page_scores")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(3, n)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 1234")
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(result["ps_lang"], b"en")
            self.assertEqual(result["ps_article"], b"Statue_of_Liberty")
            self.assertEqual(result["ps_page_id"], 1234)
            self.assertEqual(result["ps_views"], 100)

    def test_truncate_temp_pageviews(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pageviews (tp_lang, tp_article, tp_page_id, tp_views)"
                """VALUES
        ("en", "Statue_of_Liberty", 1234, 100),
        ("fr", "Tour_Eiffel", 5678, 200),
        ("es", "Sagrada_Familia", 9101, 150)"""
            )

        scores.truncate_temp_pageviews(self.wp10db)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM temp_pageviews")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(0, n)

    def _insert_pages(self, *pages):
        with self.wikidb.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO page (page_id, page_namespace, page_title)"
                " VALUES (%s, %s, %s)",
                pages,
            )
        self.wikidb.commit()

    @patch("wp1.selection_tools.scores.wikilang_connect")
    @patch("wp1.selection_tools.scores.download_pageviews")
    @patch("wp1.selection_tools.scores.pageview_components")
    def test_update_pageviews(self, mock_components, mock_download, mock_wiki_connect):
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        self._insert_pages(
            (100, 0, b"Statue_of_Liberty"),
            (150, 1, b"Statue_of_Liberty"),
            (200, 0, b"Eiffel_Tower"),
            (300, 0, b"George-\xc3\x89tienne_Cartier_Monument"),
        )
        mock_components.return_value = (
            Pageview("en", "Statue_of_Liberty", "100", 100),
            Pageview("en", "Talk:Statue_of_Liberty", "150", 7),
            Pageview("en", "The_Statue_of_Liberty", "100", 5),
            Pageview("en", "Tour_Eiffel", "200", 200),
            Pageview("fr", "George-Étienne_Cartier_Monument", "300", 300),
        )

        scores.load_temp_pageviews(self.wp10db, commit_after=2)

        mock_download.assert_called_once()

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT tp_lang, tp_page_id, tp_article, tp_views FROM temp_pageviews"
                " ORDER BY tp_page_id"
            )
            actual = [tuple(row.values()) for row in cursor.fetchall()]
        self.assertEqual(
            [
                (b"en", 100, b"Statue_of_Liberty", 105),
                (b"en", 200, b"Eiffel_Tower", 200),
                (b"fr", 300, b"George-\xc3\x89tienne_Cartier_Monument", 300),
            ],
            actual,
        )

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                """VALUES
        ("en", "Statue_of_Liberty", 100, 0),
        ("en", "Eiffel_Tower", 200, 0),
        ("fr", "George-Étienne_Cartier_Monument", 300, 0)"""
            )

        scores.finalize_page_scores(self.wp10db, "en")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM page_scores")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(3, n)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM temp_pageviews")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(0, n)

    @patch("wp1.selection_tools.scores.wikilang_connect")
    @patch(
        "wp1.selection_tools.scores.insert_temp_pageviews",
        side_effect=Exception("DB error"),
    )
    @patch("wp1.selection_tools.scores.download_pageviews")
    @patch("wp1.selection_tools.scores.pageview_components")
    def test_update_pageviews_rollback_on_error(
        self, mock_components, mock_download, mock_insert, mock_wiki_connect
    ):
        mock_db = MagicMock(wraps=self.wp10db)
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        mock_components.return_value = (
            Pageview("en", "Statue_of_Liberty", "100", 100),
            Pageview("en", "Eiffel_Tower", "200", 200),
            Pageview("fr", "George-Étienne_Cartier_Monument", "300", 300),
        )

        scores.load_temp_pageviews(mock_db, commit_after=2)

        mock_download.assert_called_once()
        mock_insert.assert_called_once()
        mock_db.rollback.assert_called_once()

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM page_scores")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(0, n)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM temp_pageviews")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(0, n)

    @patch("wp1.selection_tools.scores.wikilang_connect")
    @patch("wp1.selection_tools.scores.download_pageviews")
    @patch("wp1.selection_tools.scores.pageview_components")
    def test_update_pageviews_filter(
        self, mock_components, mock_download, mock_wiki_connect
    ):
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        self._insert_pages((300, 0, b"George-\xc3\x89tienne_Cartier_Monument"))
        mock_components.return_value = (
            Pageview("en", "Statue_of_Liberty", "100", 100),
            Pageview("en", "Eiffel_Tower", "200", 200),
            Pageview("fr", "George-Étienne_Cartier_Monument", "300", 300),
        )

        scores.load_temp_pageviews(self.wp10db, filter_lang="fr")

        mock_download.assert_called_once()
        mock_wiki_connect.assert_called_once_with("fr")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM temp_pageviews")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(1, n)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                'VALUES ("fr", "George-Étienne_Cartier_Monument", 300, 0)'
            )

        scores.finalize_page_scores(self.wp10db, "fr")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM page_scores")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(1, n)

    @patch("wp1.selection_tools.scores.wikilang_connect")
    @patch("wp1.selection_tools.scores.download_pageviews")
    @patch("wp1.selection_tools.scores.pageview_components")
    def test_update_pageviews_wiki_without_replica(
        self, mock_components, mock_download, mock_wiki_connect
    ):
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        self._insert_pages((300, 0, b"Tour_Eiffel"))
        mock_components.return_value = (
            Pageview("fr", "Tour_Eiffel", "300", 300),
            Pageview("mo", "Pagina_principală", "100", 100),
        )

        scores.load_temp_pageviews(self.wp10db)

        mock_wiki_connect.assert_called_once_with("fr")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT tp_lang, tp_page_id FROM temp_pageviews")
            actual = [tuple(row.values()) for row in cursor.fetchall()]
        self.assertEqual([(b"fr", 300)], actual)

    @patch("wp1.selection_tools.scores.wikilang_connect")
    @patch("wp1.selection_tools.scores.download_pageviews")
    @patch("wp1.selection_tools.scores.pageview_components")
    def test_update_pageviews_replica_error_aborts(
        self, mock_components, mock_download, mock_wiki_connect
    ):
        def connect(lang):
            if lang == "fr":
                raise pymysql.err.OperationalError(1045, "Access denied")
            return self.connect_wiki_db()

        mock_wiki_connect.side_effect = connect
        self._insert_pages((200, 0, b"Eiffel_Tower"))
        mock_components.return_value = (
            Pageview("en", "Eiffel_Tower", "200", 200),
            Pageview("fr", "Tour_Eiffel", "300", 300),
        )

        scores.load_temp_pageviews(self.wp10db)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM temp_pageviews")
            n = cursor.fetchone()["cnt"]
            self.assertEqual(0, n)

    def test_swap_temp_page_metrics_to_scores(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 4096)'
            )
            cursor.execute(
                "INSERT INTO temp_pagelinks (tp_lang, tp_article, tp_page_id, tp_links)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 7)'
            )
            cursor.execute(
                "INSERT INTO temp_pagelanglinks "
                "(tp_lang, tp_article, tp_page_id, tp_lang_links)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 3)'
            )
            cursor.execute(
                "INSERT INTO temp_pagescores (tp_lang, tp_article, tp_page_id, tp_score)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 555)'
            )

        scores.swap_temp_pagesize_to_scores(self.wp10db)
        scores.swap_temp_pagelinks_to_scores(self.wp10db)
        scores.swap_temp_pagelanglinks_to_scores(self.wp10db)
        scores.swap_temp_pagescores_to_scores(self.wp10db)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 1234")
            result = cursor.fetchone()
            self.assertEqual(result["ps_size"], 4096)
            self.assertEqual(result["ps_links"], 7)
            self.assertEqual(result["ps_lang_links"], 3)
            self.assertEqual(result["ps_score"], 555)

    def test_finalize_page_scores_removes_stale_pages(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores (ps_lang, ps_article, ps_page_id, ps_views)"
                """VALUES
        ("en", "Old_Redirect", 999, 900),
        ("fr", "Tour_Eiffel", 5678, 200)"""
            )
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                'VALUES ("en", "Current_Article", 1234, 4096)'
            )
            cursor.execute(
                "INSERT INTO temp_pageviews (tp_lang, tp_article, tp_page_id, tp_views)"
                'VALUES ("en", "Current_Article", 1234, 100)'
            )
            cursor.execute(
                "INSERT INTO temp_pagescores (tp_lang, tp_article, tp_page_id, tp_score)"
                'VALUES ("en", "Current_Article", 1234, 555)'
            )

        scores.finalize_page_scores(self.wp10db, "en")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 999")
            self.assertIsNone(cursor.fetchone())
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 1234")
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(result["ps_views"], 100)
            self.assertEqual(result["ps_size"], 4096)
            self.assertEqual(result["ps_score"], 555)
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 5678")
            self.assertIsNotNone(cursor.fetchone())

    def test_finalize_page_scores(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pageviews (tp_lang, tp_article, tp_page_id, tp_views)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 100)'
            )
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 4096)'
            )
            cursor.execute(
                "INSERT INTO temp_pagelinks (tp_lang, tp_article, tp_page_id, tp_links)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 7)'
            )
            cursor.execute(
                "INSERT INTO temp_pagelanglinks "
                "(tp_lang, tp_article, tp_page_id, tp_lang_links)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 3)'
            )
            cursor.execute(
                "INSERT INTO temp_pagescores (tp_lang, tp_article, tp_page_id, tp_score)"
                'VALUES ("en", "Statue_of_Liberty", 1234, 555)'
            )

        scores.finalize_page_scores(self.wp10db, "en")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM page_scores WHERE ps_page_id = 1234")
            result = cursor.fetchone()
            self.assertEqual(result["ps_views"], 100)
            self.assertEqual(result["ps_size"], 4096)
            self.assertEqual(result["ps_links"], 7)
            self.assertEqual(result["ps_lang_links"], 3)
            self.assertEqual(result["ps_score"], 555)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) as cnt FROM temp_pageviews")
            self.assertEqual(0, cursor.fetchone()["cnt"])
