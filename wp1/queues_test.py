import datetime
from unittest.mock import patch, MagicMock

from rq import Queue
from rq.registry import ScheduledJobRegistry

from wp1 import constants, queues
from wp1.base_db_test import BaseWpOneDbTest
from wp1.config import override_settings
from wp1.environment import Environment
from wp1 import queues
from wp1.selection.models.simple import Builder as SimpleBuilder
import wp1.logic.builder as logic_builder
import wp1.logic.rating as logic_rating
from wp1.web import emails


class QueuesTest(BaseWpOneDbTest):

    def setUp(self):
        super().setUp()

    def tearDown(self):
        super().tearDown()

    @override_settings(ENV=Environment.DEVELOPMENT)
    @patch("wp1.queues.logic_project.update_project_by_name")
    def test_enqueue_project_development(self, mock_project_fn):
        update_q = MagicMock()
        upload_q = MagicMock()

        queues.enqueue_project(b"Water", update_q, upload_q)

        update_q.enqueue.assert_called_once_with(
            mock_project_fn,
            b"Water",
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
            track_progress=False,
        )
        upload_q.enqueue.assert_not_called()

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.queues.logic_project.update_project_by_name")
    @patch("wp1.queues.tables.upload_project_table")
    @patch("wp1.queues.logs.update_log_page_for_project")
    @patch("wp1.queues.npp.upload_project_npp_table")
    def test_enqueue_project_production(
        self, mock_npp_fn, mock_log_fn, mock_tables_fn, mock_project_fn
    ):
        update_q = MagicMock()
        upload_q = MagicMock()
        update_job = MagicMock()
        update_job.id = "1234-567"
        update_q.enqueue.return_value = update_job
        project_name = b"Water"

        queues.enqueue_project(project_name, update_q, upload_q)

        update_q.enqueue.assert_called_once_with(
            mock_project_fn,
            project_name,
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
            track_progress=False,
        )
        upload_q.enqueue.assert_any_call(
            mock_tables_fn,
            project_name,
            depends_on=update_job,
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )
        upload_q.enqueue.assert_any_call(
            mock_log_fn,
            project_name,
            depends_on=update_job,
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )
        upload_q.enqueue.assert_any_call(
            mock_npp_fn,
            project_name,
            depends_on=update_job,
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )

    @override_settings(ENV=Environment.DEVELOPMENT)
    @patch("wp1.queues.Queue")
    @patch("wp1.queues.enqueue_project")
    def test_enqueue_single_project(self, mock_enqueue_project, mock_queue):
        update_q = MagicMock()
        upload_q = MagicMock

        mock_queue.side_effect = lambda name, connection=None: (
            update_q if name == "update" else upload_q
        )

        queues.enqueue_single_project(self.redis, b"Water")

        mock_enqueue_project.assert_called_once_with(
            b"Water", update_q, upload_q, redis=self.redis, track_progress=False
        )

    @override_settings(ENV=Environment.DEVELOPMENT)
    @patch("wp1.queues.custom_tables.upload_custom_table_by_name")
    @patch("wp1.queues.Queue")
    @patch("wp1.queues.enqueue_project")
    def test_enqueue_multipe_projects(
        self, mock_enqueue_project, mock_queue, mock_upload
    ):
        projects = (b"Water", b"Air", b"Fire", b"Earth")
        update_q = MagicMock()
        upload_q = MagicMock()
        mock_queue.side_effect = lambda name, connection=None: (
            update_q if name == "update" else upload_q
        )

        queues.enqueue_custom_table(self.redis, b"Water")

        upload_q.enqueue.assert_any_call(
            mock_upload,
            b"Water",
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )

    @override_settings(ENV=Environment.DEVELOPMENT)
    @patch("wp1.queues.logic_project.project_names_to_update")
    @patch("wp1.queues.custom_tables.all_custom_table_names")
    @patch("wp1.queues.wiki_connect")
    @patch("wp1.queues.Queue")
    @patch("wp1.queues.enqueue_project")
    @patch("wp1.queues.enqueue_custom_table")
    def test_enqueue_all(
        self,
        mock_enqueue_custom,
        mock_enqueue_project,
        mock_queue,
        mock_db_connect,
        mock_custom_names,
        mock_names,
    ):
        projects = (b"Water", b"Air", b"Fire", b"Earth")
        mock_names.return_value = projects
        custom_names = (b"North", b"South", b"East", b"West")
        mock_custom_names.return_value = custom_names

        update_q = MagicMock()
        upload_q = MagicMock()
        update_q.count = 0
        upload_q.count = 0

        mock_queue.side_effect = lambda name, connection=None: (
            update_q if name == "update" else upload_q
        )

        queues.enqueue_all_projects(self.redis, self.wp10db)

        for project_name in projects:
            mock_enqueue_project.assert_any_call(project_name, update_q, upload_q)

        for name in custom_names:
            mock_enqueue_custom.assert_any_call(self.redis, name)

        mock_db_connect.return_value.close.assert_called_once_with()

    @patch("wp1.queues.logic_project.project_names_to_update")
    @patch("wp1.queues.wiki_connect")
    @patch("wp1.queues.Queue")
    def test_enqueue_all_closes_wikidb_on_error(
        self, mock_queue, mock_db_connect, mock_names
    ):
        mock_wikidb = MagicMock()
        mock_db_connect.return_value = mock_wikidb
        mock_names.side_effect = RuntimeError("replica failure")
        update_q = MagicMock(count=0)
        upload_q = MagicMock(count=0)
        mock_queue.side_effect = lambda name, connection=None: (
            update_q if name == "update" else upload_q
        )

        with self.assertRaises(RuntimeError):
            queues.enqueue_all_projects(self.redis, self.wp10db)

        mock_wikidb.close.assert_called_once_with()

    def test_next_update_time_empty(self):
        actual = queues.next_update_time(self.redis, b"Some_Project")
        self.assertIsNone(actual)

    def test_next_update_time_after_update(self):
        expected = queues.mark_project_manual_update_time(self.redis, b"Some_Project")
        actual = queues.next_update_time(self.redis, b"Some_Project")
        self.assertEqual(expected, actual)

    def test_get_project_queue_status_no_job(self):
        key = queues._update_job_status_key(b"Water")
        self.redis.hset(key, "job_id", "1234-56")

        actual = queues.get_project_queue_status(self.redis, b"Water")
        self.assertIsNone(actual)

    @patch("wp1.queues.Job.fetch")
    def test_get_project_queue_status_job_finished(self, mock_fetch):
        job = MagicMock()
        mock_fetch.return_value = job
        expected_end = "2012-12-25"
        job.get_status.return_value = "finished"
        job.ended_at = expected_end

        key = queues._update_job_status_key(b"Water")
        self.redis.hset(key, "job_id", "1234-56")

        actual = queues.get_project_queue_status(self.redis, b"Water")
        self.assertEqual({"status": "finished", "ended_at": expected_end}, actual)

    @patch("wp1.queues.Queue")
    @patch("wp1.queues.logic_builder.materialize_builder")
    def test_enqueue_materialize(self, mock_materialize_builder, mock_queue):
        materialize_q_mock = MagicMock()
        mock_queue.return_value = materialize_q_mock
        builder = MagicMock()
        queues.enqueue_materialize(
            self.redis, SimpleBuilder, builder, "text/tab-separated-values"
        )
        materialize_q_mock.enqueue.assert_called_once_with(
            mock_materialize_builder,
            SimpleBuilder,
            builder,
            "text/tab-separated-values",
            job_timeout=constants.JOB_TIMEOUT,
            failure_ttl=constants.JOB_FAILURE_TTL,
        )

    def _zimfile_scheduling_registry(self):
        return ScheduledJobRegistry(
            queue=Queue("zimfile-scheduling", connection=self.redis)
        )

    def test_schedule_recurring_zimfarm_task(self):
        time = datetime.datetime(2026, 12, 25, 4, 44, 44, tzinfo=datetime.timezone.utc)
        job = queues.schedule_recurring_zimfarm_task(
            self.redis, ["arg1", "arg2"], time, 42000, 3
        )

        registry = self._zimfile_scheduling_registry()
        self.assertIn(job.id, registry)
        self.assertEqual(time, registry.get_scheduled_time(job))
        self.assertEqual(3, job.repeats_left)
        self.assertEqual([42000], job.repeat_intervals)
        self.assertEqual(
            "wp1.logic.builder.request_scheduled_zim_file_for_builder",
            job.func_name,
        )
        self.assertEqual(
            emails.respond_to_scheduled_zim_job_failed, job.failure_callback
        )

    def test_schedule_recurring_zimfarm_task_single_run(self):
        time = datetime.datetime(2026, 12, 25, 4, 44, 44, tzinfo=datetime.timezone.utc)
        job = queues.schedule_recurring_zimfarm_task(
            self.redis, ["arg1", "arg2"], time, 42000, 0
        )

        self.assertIn(job.id, self._zimfile_scheduling_registry())
        self.assertIsNone(job.repeats_left)

    def test_cancel_scheduled_job_success(self):
        time = datetime.datetime(2026, 12, 25, 4, 44, 44, tzinfo=datetime.timezone.utc)
        job = queues.schedule_recurring_zimfarm_task(
            self.redis, ["arg1", "arg2"], time, 42000, 3
        )

        result = queues.cancel_scheduled_job(self.redis, job.id)

        self.assertTrue(result)
        self.assertNotIn(job.id, self._zimfile_scheduling_registry())
        self.assertEqual("canceled", job.get_status())

    def test_cancel_scheduled_job_with_bytes_id(self):
        time = datetime.datetime(2026, 12, 25, 4, 44, 44, tzinfo=datetime.timezone.utc)
        job = queues.schedule_recurring_zimfarm_task(
            self.redis, ["arg1", "arg2"], time, 42000, 3
        )

        result = queues.cancel_scheduled_job(self.redis, job.id.encode("utf-8"))

        self.assertTrue(result)
        self.assertNotIn(job.id, self._zimfile_scheduling_registry())

    @patch("wp1.queues.send_stop_job_command")
    def test_cancel_scheduled_job_executing(self, mock_send_stop):
        time = datetime.datetime(2026, 12, 25, 4, 44, 44, tzinfo=datetime.timezone.utc)
        job = queues.schedule_recurring_zimfarm_task(
            self.redis, ["arg1", "arg2"], time, 42000, 3
        )
        job.set_status("started")

        result = queues.cancel_scheduled_job(self.redis, job.id)

        # An executing job is stopped (which prevents further repetitions),
        # not cancelled.
        self.assertTrue(result)
        mock_send_stop.assert_called_once_with(self.redis, job.id)

    def test_cancel_scheduled_job_missing_job(self):
        # A job that no longer exists means there is nothing left to cancel,
        # which callers (e.g. deleting a schedule after all repetitions have
        # run) treat as success.
        result = queues.cancel_scheduled_job(self.redis, "no-such-job")

        self.assertTrue(result)

    def test_cancel_scheduled_job_already_cancelled(self):
        time = datetime.datetime(2026, 12, 25, 4, 44, 44, tzinfo=datetime.timezone.utc)
        job = queues.schedule_recurring_zimfarm_task(
            self.redis, ["arg1", "arg2"], time, 42000, 3
        )
        queues.cancel_scheduled_job(self.redis, job.id)

        result = queues.cancel_scheduled_job(self.redis, job.id)

        self.assertTrue(result)

    @patch("wp1.queues.Job.fetch")
    def test_cancel_scheduled_job_failure(self, mock_fetch):
        mock_fetch.side_effect = Exception("Redis unavailable")

        result = queues.cancel_scheduled_job(self.redis, "test-job-id")

        self.assertFalse(result)

    @patch("wp1.queues.Queue")
    def test_enqueue_assessment_cache_warming(self, mock_queue):
        queue_mock = MagicMock()
        mock_queue.return_value = queue_mock

        queues.enqueue_assessment_cache_warming(self.redis)

        queue_mock.enqueue.assert_called_once_with(
            logic_rating.update_assessment_cache,
            job_timeout=constants.JOB_TIMEOUT,
        )
