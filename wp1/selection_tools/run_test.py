import datetime
import pathlib
import unittest
from typing import cast
from unittest.mock import patch

import fakeredis
import requests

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


WEBHOOK = "https://hooks.slack.com/services/T0/B0/secret"


@patch("wp1.selection_tools.run.requests.post")
@patch("wp1.selection_tools.run.build_all_selections", return_value=[])
class SlackAlertsTest(unittest.TestCase):
    def setUp(self):
        self.redis = fakeredis.FakeStrictRedis()
        self.enterContext(
            patch("wp1.selection_tools.run.redis_connect", return_value=self.redis)
        )
        self.enterContext(override_settings(SELECTION_TOOLS_SLACK_WEBHOOK_URL=WEBHOOK))
        self.progress = run.RedisRunProgress(self.redis, "2026-12")
        self.on_day(2)

    def on_day(self, day):
        self.enterContext(
            patch(
                "wp1.selection_tools.run.get_current_datetime",
                return_value=datetime.datetime(2026, 12, day, 14, 0),
            )
        )

    def posted(self, mock_post):
        return [call.kwargs["json"]["text"] for call in mock_post.call_args_list]

    def test_built_posted_once(self, mock_build_all, mock_post):
        self.progress.mark_built("en")
        self.progress.mark_built("fr")

        run.run_monthly()
        run.run_monthly()

        [text] = self.posted(mock_post)
        self.assertIn("2026-12", text)
        self.assertIn("built: 2 wikis", text)
        self.assertEqual(WEBHOOK, mock_post.call_args.args[0])

    def test_given_up_posted_once(self, mock_build_all, mock_post):
        mock_build_all.return_value = ["fr", "de"]
        for _ in range(run.MAX_ATTEMPTS_PER_MONTH):
            self.progress.record_attempt("fr")
        # German has attempts left, so the next day's job retries it.
        self.progress.record_attempt("de")

        for _ in range(2):
            with self.assertRaises(Wp1Error):
                run.run_monthly()

        [text] = self.posted(mock_post)
        self.assertIn("times for fr, and will not be retried", text)

    def test_enwiki_given_up(self, mock_build_all, mock_post):
        mock_build_all.return_value = ["en"]
        for _ in range(run.MAX_ATTEMPTS_PER_MONTH):
            self.progress.record_attempt("en")

        with self.assertRaises(Wp1Error):
            run.run_monthly()

        [text] = self.posted(mock_post)
        self.assertIn("No other wiki can be built without enwiki", text)

    def test_late_posted_once_even_without_dump(self, mock_build_all, mock_post):
        mock_build_all.side_effect = Wp1PageviewsNotPublishedError("404")
        self.progress.mark_built("en")
        self.on_day(run.DEADLINE_DAY)

        run.run_monthly()
        run.run_monthly()

        [text] = self.posted(mock_post)
        self.assertIn("not built yet on 15 December: 1 wikis so far", text)

    def test_not_late_before_deadline(self, mock_build_all, mock_post):
        mock_build_all.side_effect = Wp1PageviewsNotPublishedError("404")
        self.on_day(run.DEADLINE_DAY - 1)

        run.run_monthly()

        mock_post.assert_not_called()

    def test_not_late_once_finished(self, mock_build_all, mock_post):
        run.run_monthly()
        mock_post.reset_mock()
        self.on_day(run.DEADLINE_DAY)

        run.run_monthly()

        mock_post.assert_not_called()

    @override_settings(SELECTION_TOOLS_SLACK_WEBHOOK_URL=None)
    def test_no_webhook(self, mock_build_all, mock_post):
        run.run_monthly()

        mock_post.assert_not_called()

    def test_post_failure_does_not_fail_or_leak(self, mock_build_all, mock_post):
        response = requests.Response()
        response.status_code = 404
        mock_post.return_value.raise_for_status.side_effect = requests.HTTPError(
            f"404 Client Error for url: {WEBHOOK}", response=response
        )

        with self.assertLogs(run.logger, level="ERROR") as logs:
            run.run_monthly()

        self.assertIn("HTTPError, status 404", logs.output[0])
        self.assertNotIn("secret", "".join(logs.output))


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
