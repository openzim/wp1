"""wp1.logic.builder with str values from the database.

Once text decoding is enabled in wp1.db (#1200), text columns come back as
str instead of bytes. These tests feed str rows and models through the code
paths that read them. BINARY(n) timestamps and b_params stay bytes.
"""

import json
import unittest
from unittest.mock import MagicMock, patch

import wp1.logic.builder as logic_builder
from wp1.exceptions import UserNotAuthorizedError
from wp1.models.wp10.builder import Builder
from wp1.models.wp10.zim_schedule import ZimSchedule

TS = b"20260101000000"


def _mock_db(rows):
    wp10db = MagicMock()
    cursor = wp10db.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = rows
    return wp10db, cursor


def _builder(**overrides):
    fields = {
        "b_id": "builder-1",
        "b_name": "Économie",
        "b_user_id": "1234",
        "b_project": "fr.wikipedia.org",
        "b_model": "wp1.selection.models.simple",
        "b_params": b"{}",
    }
    fields.update(overrides)
    return Builder(**fields)


def _builder_row(**overrides):
    row = {
        "b_id": "builder-1",
        "b_name": "Économie",
        "b_project": "fr.wikipedia.org",
        "b_model": "wp1.selection.models.simple",
        "b_params": b"{}",
        "b_created_at": TS,
        "b_updated_at": TS,
        "s_id": "selection-1",
        "s_content_type": "text/tab-separated-values",
        "s_updated_at": TS,
        "s_status": "OK",
        "z_id": 1,
        "z_status": "FILE_READY",
        "z_updated_at": TS,
    }
    row.update(overrides)
    return row


class BuilderStrValuesTest(unittest.TestCase):

    def test_get_builder_data(self):
        data = logic_builder._get_builder_data(_builder_row())
        self.assertEqual("builder-1", data["id"])
        self.assertEqual("Économie", data["name"])
        self.assertEqual("fr.wikipedia.org", data["project"])
        self.assertEqual("wp1.selection.models.simple", data["model"])

    @patch("wp1.logic.builder.latest_url_for", return_value="https://url")
    def test_get_selection_data_ok_status(self, mock_url):
        data = logic_builder._get_selection_data(_builder_row())
        self.assertEqual("selection-1", data["s_id"])
        self.assertEqual("text/tab-separated-values", data["s_content_type"])
        self.assertEqual("tsv", data["s_extension"])
        self.assertEqual("OK", data["s_status"])
        self.assertEqual("https://url", data["s_url"])
        mock_url.assert_called_once_with("builder-1", "text/tab-separated-values")

    @patch("wp1.logic.builder.latest_url_for", return_value="https://url")
    def test_get_selection_data_failed_status(self, mock_url):
        data = logic_builder._get_selection_data(_builder_row(s_status="FAILED"))
        self.assertEqual("FAILED", data["s_status"])
        self.assertIsNone(data["s_url"])
        mock_url.assert_not_called()

    @patch("wp1.logic.builder.local_url_for_latest_zim", return_value="https://zim")
    def test_get_zimfile_data_ready(self, mock_url):
        data = logic_builder._get_zimfile_data(_builder_row())
        self.assertEqual("FILE_READY", data["z_status"])
        self.assertEqual("https://zim", data["z_url"])
        mock_url.assert_called_once_with("builder-1")

    @patch("wp1.logic.builder.local_url_for_latest_zim", return_value="https://zim")
    def test_get_zimfile_data_not_ready(self, mock_url):
        data = logic_builder._get_zimfile_data(_builder_row(z_status="REQUESTED"))
        self.assertEqual("REQUESTED", data["z_status"])
        self.assertIsNone(data["z_url"])
        mock_url.assert_not_called()

    def test_annotate_failed_references(self):
        combinator_params = json.dumps(
            {"include": {"builders": ["builder-1"]}, "exclude": {"builders": []}}
        ).encode("utf-8")
        db_rows = [
            _builder_row(s_status="FAILED"),
            _builder_row(
                b_id="combinator-1",
                b_model="wp1.selection.models.combinator",
                b_params=combinator_params,
            ),
        ]
        rows = [
            {"id": "builder-1", "s_status": "FAILED"},
            {"id": "combinator-1", "s_status": "OK"},
        ]

        logic_builder._annotate_failed_references(db_rows, rows)

        self.assertTrue(rows[1]["has_failed_references"])

    def test_format_active_schedule_data(self):
        schedule = ZimSchedule(
            s_id="schedule-1",
            s_builder_id="builder-1",
            s_last_updated_at=TS,
            s_interval=3,
            s_remaining_generations=2,
            s_email="",
        )
        data = logic_builder._format_active_schedule_data(schedule)
        self.assertEqual("schedule-1", data["schedule_id"])
        self.assertEqual("20260101000000", data["last_updated_at"])
        self.assertIsNone(data["email"])

    def test_latest_selections_with_errors(self):
        wp10db, _ = _mock_db(
            [
                {
                    "s_status": "FAILED",
                    "s_content_type": "text/tab-separated-values",
                    "s_error_messages": json.dumps({"error_messages": ["Oops"]}),
                }
            ]
        )
        self.assertEqual(
            [{"status": "FAILED", "ext": "tsv", "error_messages": ["Oops"]}],
            logic_builder.latest_selections_with_errors(wp10db, "builder-1"),
        )

    def test_pending_zim_tasks_for(self):
        wp10db, _ = _mock_db([{"z_task_id": "task-1"}, {"z_task_id": "task-2"}])
        self.assertEqual(
            ["task-1", "task-2"],
            logic_builder.pending_zim_tasks_for(wp10db, b"builder-1"),
        )

    @patch("wp1.logic.builder.zimfarm.zim_file_url_for_task_id")
    @patch("wp1.logic.builder.latest_zim_file_for")
    def test_latest_zim_file_url_for_ready(self, mock_latest, mock_url):
        mock_latest.return_value = MagicMock(z_status="FILE_READY", z_task_id="t-1")
        mock_url.return_value = "https://zim"
        self.assertEqual(
            "https://zim", logic_builder.latest_zim_file_url_for(MagicMock(), "b-1")
        )

    @patch("wp1.logic.builder.zimfarm.zim_file_url_for_task_id")
    @patch("wp1.logic.builder.latest_zim_file_for")
    def test_latest_zim_file_url_for_not_ready(self, mock_latest, mock_url):
        mock_latest.return_value = MagicMock(z_status="REQUESTED", z_task_id="t-1")
        self.assertIsNone(logic_builder.latest_zim_file_url_for(MagicMock(), "b-1"))
        mock_url.assert_not_called()

    @patch("wp1.logic.builder.latest_zim_file_for")
    def test_maybe_update_selection_zim_version_keeps_ready_zim(self, mock_latest):
        mock_latest.return_value = MagicMock(z_status="FILE_READY")
        wp10db = MagicMock()
        builder = _builder()

        self.assertFalse(
            logic_builder.maybe_update_selection_zim_version(wp10db, builder, 2)
        )
        wp10db.cursor.assert_not_called()

    @patch("wp1.logic.builder.logic_sites.dbname_for_project", return_value="frwiki")
    def test_refresh_builder_dbname_unchanged(self, mock_dbname):
        wp10db = MagicMock()
        builder = _builder()
        builder.b_dbname = "frwiki"

        logic_builder._refresh_builder_dbname(MagicMock(), wp10db, builder)

        mock_dbname.assert_called_once_with(unittest.mock.ANY, "fr.wikipedia.org")
        wp10db.cursor.assert_not_called()

    @patch("wp1.logic.builder.logic_sites.dbname_for_project", return_value="frwiki")
    def test_refresh_builder_dbname_changed(self, mock_dbname):
        wp10db = MagicMock()
        cursor = wp10db.cursor.return_value.__enter__.return_value
        builder = _builder()
        builder.b_dbname = "enwiki"

        logic_builder._refresh_builder_dbname(MagicMock(), wp10db, builder)

        self.assertEqual(b"frwiki", builder.b_dbname)
        cursor.execute.assert_called_once()

    @patch("wp1.logic.builder.zimfarm.create_or_update_zimfarm_schedule")
    @patch("wp1.logic.builder.get_builder")
    def test_handle_zim_generation_other_user(self, mock_get_builder, mock_create):
        mock_get_builder.return_value = _builder()

        with self.assertRaises(UserNotAuthorizedError):
            logic_builder.handle_zim_generation(
                MagicMock(), MagicMock(), "builder-1", "T", "D", None, user_id=5678
            )
        mock_create.assert_not_called()

    @patch("wp1.logic.builder.request_zim_file_task_for_builder")
    @patch("wp1.logic.builder.zimfarm.create_or_update_zimfarm_schedule")
    @patch("wp1.logic.builder.get_builder")
    def test_handle_zim_generation_owner(
        self, mock_get_builder, mock_create, mock_request
    ):
        mock_get_builder.return_value = _builder()
        mock_request.return_value = MagicMock(z_task_id="task-1")

        self.assertEqual(
            "task-1",
            logic_builder.handle_zim_generation(
                MagicMock(), MagicMock(), "builder-1", "T", "D", None, user_id=1234
            ),
        )
        mock_create.assert_called_once()

    @patch("wp1.logic.builder.zimfarm.get_zimfarm_url", return_value="https://farm")
    @patch("wp1.logic.builder.logic_zim_schedules.get_zim_schedule_by_zim_file_id")
    @patch("wp1.logic.builder.zim_file_for_latest_selection")
    def test_zim_file_status_for_schedule(self, mock_zim, mock_schedule, mock_url):
        # z_status is still decoded with .decode() until #1369 merges.
        mock_zim.return_value = MagicMock(
            z_id=1, z_status=b"FILE_READY", z_task_id=None, z_updated_at=None
        )
        mock_schedule.return_value = ZimSchedule(
            s_id="schedule-1",
            s_builder_id="builder-1",
            s_last_updated_at=TS,
            s_title="Économie",
            s_description="Desc",
            s_long_description="Long desc",
            s_flavour="nopic",
        )

        data = logic_builder.zim_file_status_for(MagicMock(), "builder-1")

        self.assertEqual("Économie", data["title"])
        self.assertEqual("Desc", data["description"])
        self.assertEqual("Long desc", data["long_description"])
        self.assertEqual("nopic", data["flavour"])

    @patch("wp1.logic.builder.zimfarm.get_zimfarm_url", return_value="https://farm")
    @patch(
        "wp1.logic.builder.logic_zim_schedules.get_zim_schedule_by_zim_file_id",
        return_value=None,
    )
    @patch("wp1.logic.builder.zim_file_for_latest_selection")
    def test_zim_file_status_for_no_schedule(self, mock_zim, mock_schedule, mock_url):
        mock_zim.return_value = MagicMock(
            z_id=1, z_status=b"FILE_READY", z_task_id=None, z_updated_at=None
        )

        data = logic_builder.zim_file_status_for(MagicMock(), "builder-1")

        self.assertEqual("FILE_READY", data["status"])
        for key in ("title", "description", "long_description", "flavour"):
            self.assertIn(key, data)
            self.assertIsNone(data[key])
