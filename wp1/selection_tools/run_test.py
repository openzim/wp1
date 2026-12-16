import datetime
import pathlib
import unittest
from typing import cast
from unittest.mock import patch

import fakeredis

from wp1.config import override_settings
from wp1.exceptions import Wp1Error, Wp1PageviewsNotPublishedError
from wp1.selection_tools import run

NOW = datetime.datetime(2026, 12, 2, 14, 0)


@patch("wp1.selection_tools.run.get_current_datetime", return_value=NOW)
@patch("wp1.selection_tools.run.build_all_selections", return_value=[])
class RunMonthlyTest(unittest.TestCase):
    def setUp(self):
        self.redis = fakeredis.FakeStrictRedis()
        self.enterContext(
            patch("wp1.selection_tools.run.redis_connect", return_value=self.redis)
        )

    @override_settings(SELECTION_TOOLS_DATA_DIR="/var/data/selection-tools/work")
    def test_builds_with_the_months_progress(self, mock_build_all, mock_now):
        run.run_monthly()

        args, kwargs = mock_build_all.call_args
        self.assertEqual((pathlib.Path("/var/data/selection-tools/work"),), args)
        progress = kwargs["progress"]
        progress.mark_built("en")
        self.assertEqual({b"en"}, self.redis.smembers("selection-tools:2026-12:built"))

    def test_dump_not_published(self, mock_build_all, mock_now):
        mock_build_all.side_effect = Wp1PageviewsNotPublishedError("404")

        with self.assertLogs(run.logger, level="INFO") as logs:
            run.run_monthly()

        self.assertIn("Not building the 2026-12 selections yet", logs.output[0])

    def test_failed_languages_fail_the_job(self, mock_build_all, mock_now):
        mock_build_all.return_value = ["fr", "de"]

        with self.assertRaisesRegex(Wp1Error, "2026-12: fr, de"):
            run.run_monthly()


class RedisRunProgressTest(unittest.TestCase):
    def setUp(self):
        self.redis = fakeredis.FakeStrictRedis()
        self.progress = run.RedisRunProgress(self.redis, "2026-12")

    def test_attempts(self):
        self.assertEqual(0, self.progress.attempts("fr"))

        self.progress.record_attempt("fr")
        self.progress.record_attempt("fr")

        self.assertEqual(2, self.progress.attempts("fr"))
        self.assertEqual(0, self.progress.attempts("en"))
        self.assertGreater(
            cast(int, self.redis.ttl("selection-tools:2026-12:attempts")), 0
        )

    def test_built(self):
        self.assertFalse(self.progress.is_built("fr"))

        self.progress.mark_built("fr")

        self.assertTrue(self.progress.is_built("fr"))
        self.assertGreater(
            cast(int, self.redis.ttl("selection-tools:2026-12:built")), 0
        )

    def test_months_are_separate(self):
        self.progress.mark_built("fr")
        self.progress.record_attempt("fr")

        next_month = run.RedisRunProgress(self.redis, "2027-01")

        self.assertFalse(next_month.is_built("fr"))
        self.assertEqual(0, next_month.attempts("fr"))
