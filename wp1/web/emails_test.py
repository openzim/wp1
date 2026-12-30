import uuid
from unittest.mock import ANY, MagicMock, Mock, patch
from urllib.parse import urlsplit

from wp1.base_db_test import BaseWpOneDbTest
from wp1.config import override_settings
from wp1.logic import zim_schedules
from wp1.web.app import create_app
from wp1.constants import TS_FORMAT_WP10
from wp1.models.wp10.zim_file import ZimTask
from wp1.models.wp10.zim_schedule import ZimSchedule
from wp1.timestamp import utcnow
from wp1.web.emails import (
    notify_user_for_failed_scheduled_zim,
    respond_to_scheduled_zim_job_failed,
    respond_to_zim_task_completed,
    send_zim_failed_email,
    send_zim_ready_email,
)


class EmailsTest(BaseWpOneDbTest):

    def setUp(self):
        super().setUp()
        self.zim_task = ZimTask(
            z_id=1234578,
            z_selection_id=b"test-selection-id",
            z_zim_schedule_id=b"schedule_123",
            z_status=b"COMPLETED",
            z_task_id=b"test-task-id",
            z_is_scheduled=1,
        )

        self.zim_schedule = ZimSchedule(
            s_id=str(uuid.uuid4()).encode("utf-8"),
            s_builder_id=b"test-builder-id",
            s_email=b"test@example.com",
            s_rq_job_id=b"test-job-id",
            s_last_updated_at=utcnow().strftime(TS_FORMAT_WP10).encode("utf-8"),
            s_interval=3,
            s_remaining_generations=2,
            s_title=b"Test ZIM File",
            s_description=b"Test description",
            s_long_description=b"Test long description",
            s_email_confirmation_token=None,  # Confirmed email
        )

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO zim_tasks (z_id, z_selection_id, z_zim_schedule_id, z_status, z_task_id)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    self.zim_task.z_id,
                    self.zim_task.z_selection_id,
                    self.zim_task.z_zim_schedule_id,
                    self.zim_task.z_status,
                    self.zim_task.z_task_id,
                ),
            )
            cursor.execute(
                """
                INSERT INTO zim_schedules (
                    s_id, s_builder_id, s_email, s_rq_job_id, s_last_updated_at,
                    s_interval, s_remaining_generations, s_title, s_description, s_long_description
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    self.zim_schedule.s_id,
                    self.zim_schedule.s_builder_id,
                    self.zim_schedule.s_email,
                    self.zim_schedule.s_rq_job_id,
                    self.zim_schedule.s_last_updated_at,
                    self.zim_schedule.s_interval,
                    self.zim_schedule.s_remaining_generations,
                    self.zim_schedule.s_title,
                    self.zim_schedule.s_description,
                    self.zim_schedule.s_long_description,
                ),
            )
        self.wp10db.commit()

    @patch("wp1.web.emails.requests.post")
    @override_settings(
        MAILGUN_API_KEY="test-api-key",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    @patch("wp1.web.emails.jinja_env")
    def test_send_zim_ready_email(self, mock_jinja_env, mock_post):
        """Test successful email sending."""

        mock_template = Mock()
        mock_template.render.return_value = "<html>Test email content</html>"
        mock_jinja_env.get_template.return_value = mock_template

        mock_response = Mock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        result = send_zim_ready_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            download_url="https://download.example.com/test.zim",
            manage_schedule_url="https://manage.example.com",
            unsubscribe_url="https://unsubscribe.example.com",
            next_generation_months=3,
        )

        self.assertTrue(result)
        mock_jinja_env.get_template.assert_called_once_with(
            "generated-scheduled-zim-email.html.jinja2"
        )
        mock_template.render.assert_called_once_with(
            user="testuser",
            title="Test ZIM",
            download_url="https://download.example.com/test.zim",
            manage_schedule_url="https://manage.example.com",
            unsubscribe_url="https://unsubscribe.example.com",
            block_email="https://unsubscribe.example.com",
            next_generation_months=3,
        )

        mock_post.assert_called_once()
        call_args = mock_post.call_args
        self.assertEqual(
            call_args[0][0], "https://api.mailgun.net/v3/test.com/messages"
        )
        self.assertEqual(call_args[1]["auth"], ("api", "test-api-key"))

        email_data = call_args[1]["data"]
        self.assertEqual(
            email_data["from"],
            "Wikipedia WP 1.0 Project <notifications@mg.wp1.openzim.org>",
        )
        self.assertEqual(email_data["to"], "testuser <test@example.com>")
        self.assertEqual(
            email_data["subject"], "Your ZIM File is Ready for Download - Test ZIM"
        )
        self.assertIn("Test ZIM", email_data["text"])
        self.assertEqual(email_data["html"], "<html>Test email content</html>")

    @patch("wp1.web.emails.requests.post")
    @override_settings(
        MAILGUN_API_KEY="test-api-key",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    @patch("wp1.web.emails.jinja_env")
    def test_send_zim_ready_email_with_defaults(self, mock_jinja_env, mock_post):
        """Test email sending with default URLs."""

        mock_template = Mock()
        mock_template.render.return_value = "<html>Test email content</html>"
        mock_jinja_env.get_template.return_value = mock_template

        mock_response = Mock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        result = send_zim_ready_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            download_url="https://download.example.com/test.zim",
        )

        self.assertTrue(result)
        mock_template.render.assert_called_once_with(
            user="testuser",
            title="Test ZIM",
            download_url="https://download.example.com/test.zim",
            manage_schedule_url="#",
            unsubscribe_url="#",
            block_email="#",
            next_generation_months=None,
        )

    @override_settings(MAILGUN_API_KEY="")
    def test_send_zim_ready_email_no_mailgun_config(self):
        """Test email sending when Mailgun is not configured."""

        result = send_zim_ready_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            download_url="https://download.example.com/test.zim",
        )

        self.assertFalse(result)

    @override_settings(
        MAILGUN_API_KEY="",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    def test_send_zim_ready_email_no_api_key(self):
        """Test email sending when API key is missing."""

        result = send_zim_ready_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            download_url="https://download.example.com/test.zim",
        )

        self.assertFalse(result)

    @patch("wp1.web.emails.requests.post")
    @override_settings(
        MAILGUN_API_KEY="test-api-key",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    @patch("wp1.web.emails.jinja_env")
    def test_send_zim_ready_email_api_error(self, mock_jinja_env, mock_post):
        """Test email sending when API returns an error."""

        mock_template = Mock()
        mock_template.render.return_value = "<html>Test email content</html>"
        mock_jinja_env.get_template.return_value = mock_template

        mock_response = Mock()
        mock_response.status_code = 400
        mock_response.text = "Bad Request"
        mock_post.return_value = mock_response

        result = send_zim_ready_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            download_url="https://download.example.com/test.zim",
        )

        self.assertFalse(result)

    @patch("wp1.web.emails.requests.post")
    @override_settings(
        MAILGUN_API_KEY="test-api-key",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    @patch("wp1.web.emails.jinja_env")
    def test_send_zim_ready_email_request_exception(self, mock_jinja_env, mock_post):
        """Test email sending when request raises an exception."""

        mock_template = Mock()
        mock_template.render.return_value = "<html>Test email content</html>"
        mock_jinja_env.get_template.return_value = mock_template

        mock_post.side_effect = Exception("Connection error")

        result = send_zim_ready_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            download_url="https://download.example.com/test.zim",
        )

        self.assertFalse(result)

    @override_settings(CLIENT_HOMEPAGE="https://wp1.example.org/#/")
    @patch("wp1.web.emails.send_zim_ready_email")
    @patch("wp1.web.emails.zim_schedules.get_username_by_zim_schedule_id")
    @patch("wp1.zimfarm.requests.get")
    def test_respond_to_zim_task_completed(
        self, patched_get, mock_get_username, mock_send_email
    ):
        """Test successful user notification for scheduled ZIM."""
        resp = MagicMock()
        resp.json.return_value = {
            "config": {"warehouse_path": "/wikipedia"},
            "files": {"foo.zim": {"name": "foo.zim"}},
        }
        patched_get.return_value = resp
        mock_get_username.return_value = "testuser"
        mock_send_email.return_value = True

        respond_to_zim_task_completed(self.wp10db, self.zim_task, self.zim_schedule)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT s_remaining_generations FROM zim_schedules WHERE s_id = %s",
                (self.zim_schedule.s_id,),
            )
            row = cursor.fetchone()
            self.assertEqual(1, row["s_remaining_generations"])

        mock_get_username.assert_called_once_with(self.wp10db, self.zim_schedule.s_id)
        mock_send_email.assert_called_once_with(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM File",
            download_url="https://fake.wasabisys.com/org-kiwix-zimit/wikipedia/foo.zim",
            manage_schedule_url="https://wp1.example.org/#/selections/test-builder-id/zim",
            unsubscribe_url=ANY,
            next_generation_months=3,
        )

    @patch("wp1.web.emails.send_zim_ready_email")
    @patch("wp1.web.emails.zim_schedules.get_username_by_zim_schedule_id")
    @patch("wp1.web.emails.zimfarm.zim_file_url_for_task_id")
    @patch("wp1.web.emails.zim_schedules.decrement_remaining_generations")
    def test_respond_to_zim_task_completed_no_remaining_generations(
        self, mock_decrement, mock_zimfile_url, mock_get_username, mock_send_email
    ):
        """Test user notification when no remaining generations."""
        schedule_no_generations = ZimSchedule(
            s_id=str(uuid.uuid4()).encode("utf-8"),
            s_builder_id=b"test-builder-id",
            s_email=b"test@example.com",
            s_rq_job_id=b"test-job-id",
            s_last_updated_at=utcnow().strftime(TS_FORMAT_WP10).encode("utf-8"),
            s_interval=3,
            s_remaining_generations=0,  # No remaining generations
            s_title=b"Test ZIM File",
            s_description=b"Test description",
            s_long_description=b"Test long description",
        )

        mock_zimfile_url.return_value = "https://download.example.com/test.zim"
        mock_get_username.return_value = "testuser"
        mock_send_email.return_value = True

        respond_to_zim_task_completed(
            self.wp10db, self.zim_task, schedule_no_generations
        )

        mock_send_email.assert_called_once_with(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM File",
            download_url="https://download.example.com/test.zim",
            manage_schedule_url=None,  # CLIENT_HOMEPAGE is not set in tests
            unsubscribe_url=ANY,
            next_generation_months=None,  # Should be None when no remaining generations
        )

    @override_settings(
        CLIENT_HOMEPAGE="https://wp1.example.org/#/",
        MAILGUN_API_KEY="test-api-key",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    @patch("wp1.web.emails.requests.post")
    @patch("wp1.web.emails.zim_schedules.get_username_by_zim_schedule_id")
    @patch("wp1.zimfarm.requests.get")
    def test_respond_to_zim_task_completed_full_schedule_lifecycle(
        self, patched_get, mock_get_username, mock_post
    ):
        """Initial ZIM leaves s_remaining_generations unchanged; scheduled runs decrement
        it down to 0, and only the final scheduled run omits the next-generation notice.
        """
        schedule = ZimSchedule(
            s_id=str(uuid.uuid4()).encode("utf-8"),
            s_builder_id=b"test-builder-id",
            s_email=b"test@example.com",
            s_rq_job_id=b"test-job-id-lifecycle",
            s_last_updated_at=utcnow().strftime(TS_FORMAT_WP10).encode("utf-8"),
            s_interval=3,
            s_remaining_generations=2,
            s_title=b"Test ZIM File",
            s_description=b"Test description",
            s_long_description=b"Test long description",
            s_email_confirmation_token=None,
        )
        zim_schedules.insert_zim_schedule(self.wp10db, schedule)

        resp = MagicMock()
        resp.json.return_value = {
            "config": {"warehouse_path": "/wikipedia"},
            "files": {"foo.zim": {"name": "foo.zim"}},
        }
        patched_get.return_value = resp
        mock_get_username.return_value = "testuser"
        mock_post_resp = Mock()
        mock_post_resp.status_code = 200
        mock_post.return_value = mock_post_resp

        initial_task = ZimTask(
            z_id=100,
            z_selection_id=b"sel-0",
            z_zim_schedule_id=schedule.s_id,
            z_status=b"FILE_READY",
            z_task_id=b"initial-task",
            z_is_scheduled=0,
        )
        scheduled_tasks = [
            ZimTask(
                z_id=101,
                z_selection_id=b"sel-1",
                z_zim_schedule_id=schedule.s_id,
                z_status=b"FILE_READY",
                z_task_id=b"scheduled-task-1",
                z_is_scheduled=1,
            ),
            ZimTask(
                z_id=102,
                z_selection_id=b"sel-2",
                z_zim_schedule_id=schedule.s_id,
                z_status=b"FILE_READY",
                z_task_id=b"scheduled-task-2",
                z_is_scheduled=1,
            ),
        ]

        expected_remaining = [2, 1, 0]
        for task, expected in zip([initial_task, *scheduled_tasks], expected_remaining):
            respond_to_zim_task_completed(self.wp10db, task, schedule)
            fetched = zim_schedules.get_zim_schedule(self.wp10db, schedule.s_id)
            self.assertEqual(expected, fetched.s_remaining_generations)
            self.assertEqual(expected, schedule.s_remaining_generations)

        self.assertEqual(3, mock_post.call_count)
        htmls = [call.kwargs["data"]["html"] for call in mock_post.call_args_list]
        for html in htmls[:2]:
            self.assertIn("Next Scheduled Generation", html)
            self.assertIn("in <strong>3 months</strong>", html)
        self.assertNotIn("Next Scheduled Generation", htmls[2])
        self.assertNotIn("Your next ZIM file will be automatically generated", htmls[2])

    @patch("wp1.web.emails.send_zim_ready_email")
    @patch("wp1.web.emails.zim_schedules.get_username_by_zim_schedule_id")
    @patch("wp1.zimfarm.requests.get")
    def test_respond_to_zim_task_completed_includes_unsubscribe_url(
        self, patched_get, mock_get_username, mock_send_email
    ):
        """Test that notification emails include unsubscribe URL."""
        resp = MagicMock()
        resp.json.return_value = {
            "config": {"warehouse_path": "/wikipedia"},
            "files": {"foo.zim": {"name": "foo.zim"}},
        }
        patched_get.return_value = resp
        mock_get_username.return_value = "testuser"
        mock_send_email.return_value = True

        respond_to_zim_task_completed(self.wp10db, self.zim_task, self.zim_schedule)

        unsubscribe_url = mock_send_email.call_args.kwargs["unsubscribe_url"]
        link = urlsplit(unsubscribe_url)
        with create_app().test_client() as client:
            response = client.get(f"{link.path}?{link.query}")
        self.assertEqual(200, response.status_code)
        fetched = zim_schedules.get_zim_schedule(self.wp10db, self.zim_schedule.s_id)
        self.assertIsNone(fetched.s_email)

    @patch("wp1.web.emails.requests.post")
    @override_settings(
        MAILGUN_API_KEY="test-api-key",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    @patch("wp1.web.emails.jinja_env")
    def test_send_zim_failed_email(self, mock_jinja_env, mock_post):
        mock_template = Mock()
        mock_template.render.return_value = "<html>Test email content</html>"
        mock_jinja_env.get_template.return_value = mock_template

        mock_response = Mock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        result = send_zim_failed_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            schedule_ended=True,
            manage_schedule_url="https://manage.example.com",
            unsubscribe_url="https://unsubscribe.example.com",
        )

        self.assertTrue(result)
        mock_jinja_env.get_template.assert_called_once_with(
            "failed-scheduled-zim-email.html.jinja2"
        )
        mock_template.render.assert_called_once_with(
            user="testuser",
            title="Test ZIM",
            schedule_ended=True,
            manage_schedule_url="https://manage.example.com",
            unsubscribe_url="https://unsubscribe.example.com",
        )

        email_data = mock_post.call_args[1]["data"]
        self.assertEqual(email_data["to"], "testuser <test@example.com>")
        self.assertEqual(
            email_data["subject"], "Your ZIM File Could Not Be Generated - Test ZIM"
        )
        self.assertIn("Your schedule has stopped", email_data["text"])
        self.assertEqual(email_data["html"], "<html>Test email content</html>")

    @patch("wp1.web.emails.requests.post")
    @override_settings(
        MAILGUN_API_KEY="test-api-key",
        MAILGUN_URL="https://api.mailgun.net/v3/test.com/messages",
    )
    def test_send_zim_failed_email_schedule_not_ended(self, mock_post):
        mock_response = Mock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        result = send_zim_failed_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            schedule_ended=False,
        )

        self.assertTrue(result)
        email_data = mock_post.call_args[1]["data"]
        self.assertNotIn("Your schedule has stopped", email_data["text"])
        self.assertNotIn("Your Schedule Has Stopped", email_data["html"])
        self.assertIn("Test ZIM", email_data["html"])

    @override_settings(MAILGUN_API_KEY="")
    def test_send_zim_failed_email_no_api_key(self):
        result = send_zim_failed_email(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM",
            schedule_ended=True,
        )

        self.assertFalse(result)

    @override_settings(CLIENT_HOMEPAGE="https://wp1.example.org/#/")
    @patch("wp1.web.emails.send_zim_failed_email")
    @patch("wp1.web.emails.zim_schedules.get_username_by_zim_schedule_id")
    def test_notify_user_for_failed_scheduled_zim(
        self, mock_get_username, mock_send_email
    ):
        mock_get_username.return_value = "testuser"

        notify_user_for_failed_scheduled_zim(
            self.wp10db, self.zim_schedule, schedule_ended=False
        )

        mock_send_email.assert_called_once_with(
            recipient_username="testuser",
            recipient_email="test@example.com",
            zim_title="Test ZIM File",
            schedule_ended=False,
            manage_schedule_url="https://wp1.example.org/#/selections/test-builder-id/zim",
            unsubscribe_url=ANY,
        )

    @patch("wp1.web.emails.send_zim_failed_email")
    def test_notify_user_for_failed_scheduled_zim_unconfirmed_email(
        self, mock_send_email
    ):
        self.zim_schedule.s_email_confirmation_token = b"not-confirmed"

        notify_user_for_failed_scheduled_zim(
            self.wp10db, self.zim_schedule, schedule_ended=False
        )

        mock_send_email.assert_not_called()

    @patch("wp1.web.emails.send_zim_failed_email")
    def test_notify_user_for_failed_scheduled_zim_no_email(self, mock_send_email):
        self.zim_schedule.s_email = None

        notify_user_for_failed_scheduled_zim(
            self.wp10db, self.zim_schedule, schedule_ended=False
        )

        mock_send_email.assert_not_called()

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    @patch("wp1.web.emails.wp10_connect")
    def test_respond_to_scheduled_zim_job_failed(self, mock_connect, mock_notify):
        mock_connect.return_value = self.wp10db
        job = Mock(id="test-job-id")
        job.args = [Mock(), self.zim_schedule.s_id]

        with patch.object(self.wp10db, "close") as mock_close:
            respond_to_scheduled_zim_job_failed(job, None, None, None, None)
            mock_close.assert_called_once()

        mock_notify.assert_called_once()
        self.assertEqual(self.zim_schedule.s_id, mock_notify.call_args[0][1].s_id)
        self.assertTrue(mock_notify.call_args.kwargs["schedule_ended"])
        schedule = zim_schedules.get_zim_schedule(self.wp10db, self.zim_schedule.s_id)
        if schedule is None:
            self.fail("The failed schedule was deleted")
        self.assertEqual(0, schedule.s_remaining_generations)
        self.assertIsNone(
            zim_schedules.find_active_recurring_schedule_for_builder(
                self.wp10db, self.zim_schedule.s_builder_id
            )
        )

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    @patch("wp1.web.emails.wp10_connect")
    def test_failed_job_does_not_end_replacement_schedule(
        self, mock_connect, mock_notify
    ):
        mock_connect.return_value = self.wp10db
        job = Mock(id="old-job-id")
        job.args = [Mock(), self.zim_schedule.s_id]

        with patch.object(self.wp10db, "close"):
            respond_to_scheduled_zim_job_failed(job, None, None, None, None)

        schedule = zim_schedules.get_zim_schedule(self.wp10db, self.zim_schedule.s_id)
        self.assertEqual(self.zim_schedule, schedule)
        mock_notify.assert_not_called()

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    @patch("wp1.web.emails.wp10_connect")
    def test_respond_to_scheduled_zim_job_failed_deleted_schedule(
        self, mock_connect, mock_notify
    ):
        mock_connect.return_value = self.wp10db
        job = Mock(id="test-job-id")
        job.args = [Mock(), b"deleted-schedule"]

        with patch.object(self.wp10db, "close"):
            respond_to_scheduled_zim_job_failed(job, None, None, None, None)

        mock_notify.assert_not_called()
