import bz2
from datetime import datetime
import gzip
import os.path
import pathlib
import tempfile
import time
from unittest.mock import patch, MagicMock, mock_open

import pymysql.err
import requests

from wp1.base_db_test import BaseCombinedDbTest
from wp1.config import override_settings
from wp1.constants import WP1_USER_AGENT
from wp1.exceptions import Wp1PageviewsNotPublishedError, Wp1ScoreProcessingError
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


def respond_with(mock_get, *chunks):
    """Make the mocked requests.get stream the chunks as the response body."""
    mock_get.return_value.__enter__.return_value.iter_content.return_value = chunks


class ScoresTest(BaseCombinedDbTest):
    def _pageviews_dir(self):
        """A pageviews directory of the test's own, with the date in May 2024."""
        pageviews_dir = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(override_settings(FILE_PATH_PAGEVIEWS=pageviews_dir))
        self.enterContext(
            patch(
                "wp1.selection_tools.scores.get_current_datetime",
                return_value=datetime(2024, 5, 25),
            )
        )
        return pathlib.Path(pageviews_dir)

    def _write_split(self, **lines):
        """The split of the April 2024 dump, from dump lines by language code."""
        split_dir = self._pageviews_dir() / "pageviews-202404-user"
        split_dir.mkdir()
        for lang, lang_lines in lines.items():
            with gzip.open(split_dir / f"{lang}.gz", "wb") as f:
                f.writelines(line + b"\n" for line in lang_lines)
        return split_dir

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

    @patch("wp1.selection_tools.scores.requests.get")
    def test_download_pageviews_replaces_partial_download(self, mock_get_response):
        pageviews_dir = self._pageviews_dir()
        respond_with(mock_get_response, pageview_bz2)
        part_path = pageviews_dir / "pageviews-202404-user.bz2.part"
        part_path.write_bytes(b"left behind by a killed download")

        scores.download_pageviews()

        file_path = pageviews_dir / "pageviews-202404-user.bz2"
        self.assertEqual(pageview_bz2, file_path.read_bytes())
        self.assertFalse(part_path.exists())

    @patch("wp1.selection_tools.scores.requests.get")
    def test_download_pageviews_not_published(self, mock_get_response):
        pageviews_dir = self._pageviews_dir()
        mock_get_response.return_value.__enter__.return_value.status_code = 404

        with self.assertRaises(Wp1PageviewsNotPublishedError):
            scores.download_pageviews()

        self.assertEqual([], list(pageviews_dir.iterdir()))

    @patch("wp1.selection_tools.scores.requests.get")
    def test_download_pageviews_sends_user_agent(self, mock_get_response):
        self._pageviews_dir()
        respond_with(mock_get_response, pageview_bz2)

        scores.download_pageviews()

        self.assertEqual(
            {"User-Agent": WP1_USER_AGENT},
            mock_get_response.call_args.kwargs["headers"],
        )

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
        self.assertFalse(os.path.exists(f"{file_path}.part"))

    @patch(
        "wp1.selection_tools.scores.get_current_datetime",
        return_value=datetime(2024, 5, 25),
    )
    @patch("builtins.open", new_callable=mock_open, read_data=pageview_bz2)
    def test_raw_pageviews(self, mock_file_open, mock_datetime):
        actual = b"\n".join(scores.raw_pageviews(mock_file_open))

        self.assertEqual(pageview_text, actual)

    @patch("builtins.open", new_callable=mock_open, read_data=pageview_bz2[:-10])
    def test_raw_pageviews_truncated(self, mock_file_open):
        with self.assertRaises(Wp1ScoreProcessingError):
            list(scores.raw_pageviews(mock_file_open))

    @patch(
        "builtins.open",
        new_callable=mock_open,
        read_data=pageview_bz2[:100] + bytes(20) + pageview_bz2[120:],
    )
    def test_raw_pageviews_corrupt(self, mock_file_open):
        with self.assertRaises(Wp1ScoreProcessingError):
            list(scores.raw_pageviews(mock_file_open))

    @patch("wp1.selection_tools.scores.BZ2Decompressor")
    def test_raw_pageviews_chunk_ends_on_line_break(self, mock_decompressor):
        # The file is read 1 MB at a time, so with 64-byte lines every chunk
        # ends exactly on a line break.
        mock_decompressor.return_value.decompress.side_effect = lambda chunk: chunk
        lines = [b"%063d" % i for i in range(20000)]
        fp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "dump"
        fp.write_bytes(b"\n".join(lines) + b"\n")

        actual = list(scores.raw_pageviews(fp))

        self.assertEqual(lines, actual)

    def raw_pageviews_from_chunks(self, chunks):
        # Each read of the file is decompressed to the next chunk.
        file = MagicMock()
        file.__enter__.return_value.read.side_effect = [*chunks, b""]
        with (
            patch("builtins.open", return_value=file),
            patch("wp1.selection_tools.scores.BZ2Decompressor") as decompressor,
        ):
            decompressor.return_value.decompress.side_effect = lambda chunk: chunk
            return list(scores.raw_pageviews(pathlib.Path("dump")))

    def test_raw_pageviews_line_split_between_chunks(self):
        actual = self.raw_pageviews_from_chunks(
            [b"af.wikipedia A 1 desktop 4 F1\naf.wiki", b"pedia B 2 desktop 3 F1\n"]
        )

        self.assertEqual(
            [b"af.wikipedia A 1 desktop 4 F1", b"af.wikipedia B 2 desktop 3 F1"],
            actual,
        )

    def test_raw_pageviews_chunk_starts_with_line_break(self):
        actual = self.raw_pageviews_from_chunks(
            [b"af.wikipedia A 1 desktop 4 F1", b"\naf.wikipedia B 2 desktop 3 F1\n"]
        )

        self.assertEqual(
            [b"af.wikipedia A 1 desktop 4 F1", b"af.wikipedia B 2 desktop 3 F1"],
            actual,
        )

    @patch("wp1.selection_tools.scores.requests.get")
    def test_prepare_pageviews(self, mock_get_response):
        pageviews_dir = self._pageviews_dir()
        dump = (
            pageview_sister_projects_text
            + b"\nzh-min-nan.wikipedia Thau-iah 1 desktop 5 A5\n"
        )
        respond_with(mock_get_response, bz2.compress(dump))

        actual = scores.prepare_pageviews()

        self.assertEqual(pageviews_dir / "pageviews-202404-user", actual)
        self.assertEqual(
            {
                "af.gz": b"af.wikipedia Appel 1402 desktop 2 B2\n"
                b"af.wikipedia Tuisblad 1 desktop 4 F1\n"
                b"af.wikipedia Tuisblad 1 mobile-web 3 O2T1\n",
                "zh-min-nan.gz": b"zh-min-nan.wikipedia Thau-iah 1 desktop 5 A5\n",
            },
            {p.name: gzip.decompress(p.read_bytes()) for p in actual.iterdir()},
        )
        self.assertEqual(
            ["pageviews-202404-user", "pageviews-202404-user.bz2"],
            sorted(p.name for p in pageviews_dir.iterdir()),
        )

    @patch("wp1.selection_tools.scores.requests.get")
    def test_prepare_pageviews_split_exists(self, mock_get_response):
        split_dir = self._write_split(af=[b"af.wikipedia Appel 1402 desktop 2 B2"])

        actual = scores.prepare_pageviews()

        self.assertEqual(split_dir, actual)
        mock_get_response.assert_not_called()

    @patch("wp1.selection_tools.scores.requests.get")
    def test_prepare_pageviews_removes_other_months(self, mock_get_response):
        pageviews_dir = self._pageviews_dir()
        respond_with(mock_get_response, pageview_bz2)
        (pageviews_dir / "pageviews-202403-user.bz2").touch()
        (pageviews_dir / "pageviews-202403-user").mkdir()
        (pageviews_dir / "pageviews-202403-user" / "af.gz").touch()
        (pageviews_dir / "pageviews-202402-user.bz2.part").touch()
        (pageviews_dir / "pageviews-202404-user.part").mkdir()
        (pageviews_dir / "notes.txt").touch()

        scores.prepare_pageviews()

        self.assertEqual(
            ["notes.txt", "pageviews-202404-user", "pageviews-202404-user.bz2"],
            sorted(p.name for p in pageviews_dir.iterdir()),
        )

    @patch("wp1.selection_tools.scores.requests.get")
    def test_prepare_pageviews_dump_not_published(self, mock_get_response):
        pageviews_dir = self._pageviews_dir()
        response = mock_get_response.return_value.__enter__.return_value
        response.raise_for_status.side_effect = requests.exceptions.HTTPError
        (pageviews_dir / "pageviews-202403-user.bz2").touch()

        with self.assertRaises(requests.exceptions.HTTPError):
            scores.prepare_pageviews()

        self.assertEqual(
            ["pageviews-202403-user.bz2"], [p.name for p in pageviews_dir.iterdir()]
        )

    def test_prepare_pageviews_truncated_dump(self):
        pageviews_dir = self._pageviews_dir()
        dump_path = pageviews_dir / "pageviews-202404-user.bz2"
        dump_path.write_bytes(pageview_bz2[:-10])

        with self.assertRaises(Wp1ScoreProcessingError):
            scores.prepare_pageviews()

        self.assertFalse(dump_path.exists())
        self.assertFalse((pageviews_dir / "pageviews-202404-user").exists())

    def test_pageview_components(self):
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

        # Lines keep their line break, as they do when read from a split file.
        lines = pageview_text.splitlines(keepends=True)

        actual = list(scores.pageview_components(lines))

        self.assertEqual(expected, actual)

    def test_pageview_components_errors(self):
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

        actual = list(scores.pageview_components(pageview_error_text.split(b"\n")))

        self.assertEqual(expected, actual)

    def test_pageview_components_only_wikipedia(self):
        expected = [
            Pageview("af", "Appel", "1402", 2),
            Pageview("af", "Tuisblad", "1", 7),
        ]

        lines = pageview_sister_projects_text.split(b"\n")

        actual = list(scores.pageview_components(lines))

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
    def test_load_temp_pageviews(self, mock_wiki_connect):
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        self._insert_pages(
            (100, 0, b"Statue_of_Liberty"),
            (150, 1, b"Statue_of_Liberty"),
            (200, 0, b"Eiffel_Tower"),
            (300, 0, b"George-\xc3\x89tienne_Cartier_Monument"),
        )
        self._write_split(
            en=[
                b"en.wikipedia Statue_of_Liberty 100 desktop 60 A60",
                b"en.wikipedia Statue_of_Liberty 100 mobile-web 40 A40",
                b"en.wikipedia Talk:Statue_of_Liberty 150 desktop 7 A7",
                b"en.wikipedia The_Statue_of_Liberty 100 desktop 5 A5",
                b"en.wikipedia Tour_Eiffel 200 desktop 200 A200",
                b"en.wikipedia George-\xc3\x89tienne_Cartier 300 desktop 300 A300",
            ],
            fr=[b"fr.wikipedia Tour_Eiffel 400 desktop 400 A400"],
        )

        scores.load_temp_pageviews(self.wp10db, "en", commit_after=2)

        mock_wiki_connect.assert_called_once_with("en")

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
                (b"en", 300, b"George-\xc3\x89tienne_Cartier_Monument", 300),
            ],
            actual,
        )

    @patch("wp1.selection_tools.scores.wikilang_connect")
    def test_load_temp_pageviews_after_idle_timeout(self, mock_wiki_connect):
        # Preparing the dump can outlast the server's wait_timeout.
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        self._insert_pages((100, 0, b"Statue_of_Liberty"))
        split_dir = self._write_split(
            en=[b"en.wikipedia Statue_of_Liberty 100 desktop 60 A60"]
        )
        with self.wp10db.cursor() as cursor:
            cursor.execute("SET SESSION wait_timeout = 1")

        def slow_prepare():
            time.sleep(2)
            return split_dir

        with patch("wp1.selection_tools.scores.prepare_pageviews", slow_prepare):
            scores.load_temp_pageviews(self.wp10db, "en")

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT tp_page_id, tp_views FROM temp_pageviews")
            actual = [tuple(row.values()) for row in cursor.fetchall()]
        self.assertEqual([(100, 60)], actual)

    @patch("wp1.selection_tools.scores.wikilang_connect")
    @patch(
        "wp1.selection_tools.scores.insert_temp_pageviews",
        side_effect=Exception("DB error"),
    )
    def test_load_temp_pageviews_staging_error(self, mock_insert, mock_wiki_connect):
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        self._write_split(en=[b"en.wikipedia Statue_of_Liberty 100 desktop 100 A100"])

        with self.assertRaises(Wp1ScoreProcessingError) as cm:
            scores.load_temp_pageviews(self.wp10db, "en")

        self.assertIs(mock_insert.side_effect, cm.exception.__cause__)

    @patch(
        "wp1.selection_tools.scores.wikilang_connect",
        side_effect=pymysql.err.OperationalError(1045, "Access denied"),
    )
    def test_load_temp_pageviews_replica_error(self, mock_wiki_connect):
        self._write_split(en=[b"en.wikipedia Statue_of_Liberty 100 desktop 100 A100"])

        with self.assertRaises(Wp1ScoreProcessingError) as cm:
            scores.load_temp_pageviews(self.wp10db, "en")

        self.assertIs(mock_wiki_connect.side_effect, cm.exception.__cause__)

    @patch("wp1.selection_tools.scores.wikilang_connect")
    def test_load_temp_pageviews_language_not_in_dump(self, mock_wiki_connect):
        mock_wiki_connect.side_effect = lambda lang: self.connect_wiki_db()
        self._write_split(en=[b"en.wikipedia Statue_of_Liberty 100 desktop 100 A100"])

        with self.assertRaises(Wp1ScoreProcessingError) as cm:
            scores.load_temp_pageviews(self.wp10db, "fr")

        self.assertIsInstance(cm.exception.__cause__, FileNotFoundError)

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

    def test_finalize_page_scores_rolls_back_on_error(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page_scores"
                " (ps_lang, ps_article, ps_page_id, ps_views, ps_size, ps_score)"
                ' VALUES ("en", "Old_Article", 999, 900, 10, 50),'
                ' ("en", "Current_Article", 1234, 1, 1, 1)'
            )
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                'VALUES ("en", "Current_Article", 1234, 4096)'
            )
            cursor.execute(
                "INSERT INTO temp_pagescores (tp_lang, tp_article, tp_page_id, tp_score)"
                'VALUES ("en", "Current_Article", 1234, 555)'
            )
        self.wp10db.commit()

        # The last step of the swap fails, after every upsert and the delete.
        with patch(
            "wp1.selection_tools.scores.reset_missing_articles_pageviews",
            side_effect=pymysql.err.OperationalError(2013, "Lost connection"),
        ):
            with self.assertRaises(pymysql.err.OperationalError):
                scores.finalize_page_scores(self.wp10db, "en")

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT ps_page_id, ps_views, ps_size, ps_score FROM page_scores"
            )
            actual = {r["ps_page_id"]: r for r in cursor.fetchall()}
            cursor.execute("SELECT COUNT(*) AS cnt FROM temp_pagesize")
            staged = cursor.fetchone()["cnt"]
        # page_scores is as it was, and the staged rows are kept for a retry.
        self.assertEqual(
            {
                999: {
                    "ps_page_id": 999,
                    "ps_views": 900,
                    "ps_size": 10,
                    "ps_score": 50,
                },
                1234: {"ps_page_id": 1234, "ps_views": 1, "ps_size": 1, "ps_score": 1},
            },
            actual,
        )
        self.assertEqual(1, staged)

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

    def test_insert_temp_tables_with_no_rows(self):
        # A wiki can have no rows of a kind: muswiki has no redirects.
        inserts = (
            (scores.insert_temp_redirects, "temp_redirects"),
            (scores.insert_temp_pagesize, "temp_pagesize"),
            (scores.insert_temp_pagelinks, "temp_pagelinks"),
            (scores.insert_temp_pagelanglinks, "temp_pagelanglinks"),
            (scores.insert_temp_pagescores, "temp_pagescores"),
        )
        for insert, table in inserts:
            with self.subTest(table=table):
                insert(self.wp10db, "mus", (row for row in ()))

                with self.wp10db.cursor() as cursor:
                    cursor.execute(f"SELECT COUNT(*) AS cnt FROM {table}")
                    self.assertEqual(0, cursor.fetchone()["cnt"])

    def test_fold_redirect_metrics(self):
        # Page 100 is the only page that is not a redirect. 1 points at it, 2 at
        # redirect 1, and 3 -> 4 -> 5 -> 3 is a loop.
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO temp_pagesize (tp_lang, tp_article, tp_page_id, tp_size)"
                'VALUES ("en", "Target", 100, 4096)'
            )
        views = {100: 1000, 1: 200, 2: 30, 3: 4, 4: 5, 5: 6}
        scores.insert_temp_pageviews(
            self.wp10db, "en", [(i, f"Page_{i}", v) for i, v in views.items()]
        )
        scores.insert_temp_redirects(
            self.wp10db, "en", [(1, 100), (2, 1), (3, 4), (4, 5), (5, 3)]
        )

        scores.fold_redirect_metrics(self.wp10db)

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT tp_page_id, tp_views FROM temp_pageviews")
            actual = {r["tp_page_id"]: r["tp_views"] for r in cursor.fetchall()}
        # Only the direct redirect's views reach the page.
        self.assertEqual({100: 1200}, actual)

    def test_external_importance_at_powers_of_ten(self):
        # The Perl's log(v) / log(10) scored 1000, 1,000,000 and 1,000,000,000
        # as 299, 599 and 899.
        cases = {
            1000: 300,
            100_000: 500,
            1_000_000: 600,
            1_000_000_000: 900,
        }
        for views, expected in cases.items():
            with self.subTest(views=views):
                self.assertEqual(
                    expected, scores._compute_external_importance(1, 1, views)
                )
