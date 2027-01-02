import datetime
import json
from unittest.mock import ANY, MagicMock, patch

import attr

from wp1.config import override_settings
from wp1.exceptions import ZimFarmError
from wp1.models.wp10.builder import Builder
from wp1.models.wp10.zim_schedule import ZimSchedule
from wp1.web.app import create_app
from wp1.web.base_web_testcase import BaseWebTestcase
from wp1.zimfarm import (
    MAX_ZIMFARM_ARTICLE_COUNT,
    ZIM_DESCRIPTION_MAX_LENGTH,
    ZIM_LONG_DESCRIPTION_MAX_LENGTH,
    ZIM_TITLE_MAX_LENGTH,
)


class BuildersTest(BaseWebTestcase):
    USER = {
        "access_token": "access_token",
        "identity": {
            "username": "WP1_user",
            "sub": "1234",
        },
    }
    UNAUTHORIZED_USER = {
        "access_token": "access_token",
        "identity": {
            "username": "WP1_user_2",
            "sub": "5678",
        },
    }
    invalid_article_name = ["Eiffel_Tower", "Statue of#Liberty"]
    unsuccessful_response = {
        "success": False,
        "items": {
            "valid": ["Eiffel_Tower"],
            "invalid": ["Statue_of#Liberty"],
            "errors": ["The list contained the following invalid characters: #"],
        },
    }
    empty_response = {
        "success": False,
        "items": {
            "valid": [],
            "invalid": [],
            "errors": ["Empty List"],
        },
    }
    valid_article_name = ["Eiffel_Tower", "Statue of Liberty"]
    successful_response = {"success": True, "items": {}}

    builder = Builder(
        b_id=b"1a-2b-3c-4d",
        b_name=b"My Builder",
        b_user_id="1234",
        b_project=b"en.wikipedia.fake",
        b_model=b"wp1.selection.models.simple",
        b_params=b'{"list": ["a", "b", "c"]}',
        b_created_at=b"20191225044444",
        b_updated_at=b"20191225044444",
        b_current_version=2,
        b_selection_zim_version=2,
    )

    def _insert_builder(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO builders
               (b_id, b_name, b_user_id, b_project, b_params, b_model,
                b_created_at, b_updated_at, b_current_version,
                b_selection_zim_version)
             VALUES
               (%(b_id)s, %(b_name)s, %(b_user_id)s, %(b_project)s,
                %(b_params)s, %(b_model)s, %(b_created_at)s,
                %(b_updated_at)s, %(b_current_version)s, %(b_selection_zim_version)s)
        """,
                attr.asdict(self.builder),
            )
        self.wp10db.commit()
        return self.builder.b_id.decode("utf-8")

    def _insert_builder_record(
        self,
        id_,
        name,
        user_id="1234",
        project="en.wikipedia.fake",
        model="wp1.selection.models.simple",
        params=None,
    ):
        if params is None:
            params = {"list": ["a", "b", "c"]}
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO builders
               (b_id, b_name, b_user_id, b_project, b_params, b_model,
                b_created_at, b_updated_at, b_current_version,
                b_selection_zim_version)
             VALUES
               (%s, %s, %s, %s, %s, %s,
                '20191225044444', '20191225044444', 0, 0)
        """,
                (
                    id_.encode("utf-8"),
                    name.encode("utf-8"),
                    str(user_id).encode("utf-8"),
                    project.encode("utf-8"),
                    json.dumps(params).encode("utf-8"),
                    model.encode("utf-8"),
                ),
            )
        self.wp10db.commit()
        return id_

    def _builder_exists(self, builder_id):
        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT 1 FROM builders WHERE b_id = %s", (builder_id,))
            return cursor.fetchone() is not None

    def _insert_selections(self, builder_id, zim_status="FILE_READY", is_scheduled=0):
        selections = [
            (
                1,
                builder_id,
                "text/tab-separated-values",
                "20201225105544",
                1,
                "object_key1",
            ),
            (
                2,
                builder_id,
                "application/vnd.ms-excel",
                "20201225105544",
                1,
                "object_key2",
            ),
            (
                3,
                builder_id,
                "text/tab-separated-values",
                "20201225105544",
                2,
                "latest_object_key_tsv",
                "task-id-1234",
                zim_status,
                b"schedule_123",
            ),
            (
                4,
                builder_id,
                "application/vnd.ms-excel",
                "20201225105544",
                2,
                "latest_object_key_xls",
            ),
        ]
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO selections
               (s_id, s_builder_id, s_content_type, s_updated_at,
                s_version, s_object_key, s_article_count)
             VALUES (%s, %s, %s, %s, %s, %s, 1000)
      """,
                [s[:6] for s in selections],
            )
            cursor.execute(
                """INSERT INTO zim_tasks
               (z_id, z_selection_id, z_task_id, z_status, z_zim_schedule_id,
                z_is_scheduled)
             VALUES
               (1, %s, %s, %s, %s, %s)""",
                (
                    selections[2][0],
                    selections[2][6],
                    selections[2][7],
                    selections[2][8],
                    is_scheduled,
                ),
            )
        self.wp10db.commit()

    def _insert_zim_schedule(
        self,
        schedule_id=b"schedule_123",
        builder_id=b"1a-2b-3c-4d",
        rq_job_id=b"rq_job_id_123",
        last_updated_at="20191225044444",
        email=None,
        title=None,
        description=None,
        long_description=None,
        remaining_generations=3,
        flavour=None,
        interval=None,
    ):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO zim_schedules (s_id, s_builder_id, s_rq_job_id, s_remaining_generations,
                                        s_last_updated_at, s_title, s_description, s_long_description, s_email, s_flavour,
                                        s_interval)
             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
          """,
                (
                    schedule_id,
                    builder_id,
                    rq_job_id,
                    remaining_generations,
                    last_updated_at,
                    title,
                    description,
                    long_description,
                    email,
                    flavour,
                    interval,
                ),
            )
        self.wp10db.commit()
        return schedule_id

    def test_get_builder(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            builder_id = self._insert_builder()
            rv = client.get(f"/v1/builders/{builder_id}")

            self.assertEqual("200 OK", rv.status)

    def test_get_builder_not_found(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            self._insert_builder()
            rv = client.get("/v1/builders/1234")

            self.assertEqual("404 NOT FOUND", rv.status)
            self.assertEqual(
                {"error": "No builder found with id = 1234"}, rv.get_json()
            )

    def test_get_builder_not_owner(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.UNAUTHORIZED_USER
            builder_id = self._insert_builder()
            rv = client.get(f"/v1/builders/{builder_id}")

            self.assertEqual("403 FORBIDDEN", rv.status)

    def test_get_builder_derives_failed_reference_errors(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            self._insert_builder_record("ref-ok", "Ref OK")
            self._insert_builder_record("ref-bad", "Ref Bad")
            self._insert_builder_record(
                "combo",
                "My Combinator",
                model="wp1.selection.models.combinator",
                params={
                    "include": {"builders": ["ref-ok"], "operation": "union"},
                    "exclude": {"builders": ["ref-bad"], "operation": "union"},
                },
            )
            with self.wp10db.cursor() as cursor:
                cursor.execute("""UPDATE builders SET b_current_version = 1
               WHERE b_id IN ('ref-ok', 'ref-bad', 'combo')""")
                cursor.executemany(
                    """INSERT INTO selections
                 (s_id, s_builder_id, s_content_type, s_updated_at, s_version,
                  s_status)
               VALUES (%s, %s, 'text/tab-separated-values', '20201225105544',
                       1, %s)""",
                    [
                        ("s-ok", "ref-ok", "OK"),
                        ("s-bad", "ref-bad", "FAILED"),
                        ("s-combo", "combo", "OK"),
                    ],
                )
            self.wp10db.commit()

            rv = client.get("/v1/builders/combo")

            self.assertEqual("200 OK", rv.status)
            selection_errors = rv.get_json()["selection_errors"]
            self.assertEqual(1, len(selection_errors))
            self.assertEqual("FAILED", selection_errors[0]["status"])
            self.assertEqual("tsv", selection_errors[0]["ext"])
            referenced = selection_errors[0]["referenced_builder_errors"]
            self.assertEqual(["ref-bad"], [e["builder_id"] for e in referenced])
            self.assertEqual("REFERENCED_SELECTION_FAILED", referenced[0]["code"])

    def test_create_unsuccessful(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/",
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.invalid_article_name},
                    "name": "my_list",
                    "project": "my_project",
                },
            )
            self.assertEqual(self.unsuccessful_response, rv.get_json())

    def test_create_successful(self):
        self.app = create_app()
        with self.app.test_client() as client, self.override_db(self.app):
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/",
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "my_list",
                    "project": "my_project",
                },
            )

            with self.wp10db.cursor() as cursor:
                cursor.execute("SELECT b_id FROM builders WHERE b_name = 'my_list'")
                result = cursor.fetchone()

            db_id = result["b_id"].decode("utf-8")

            expected = {"success": True, "id": db_id, "items": {}}

            self.assertEqual(expected, rv.get_json())

    def test_create_throws(self):
        self.app = create_app()
        with self.app.test_client() as client, self.override_db(self.app):
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/",
                json={
                    "model": "fake_model",
                    "params": {"list": self.valid_article_name},
                    "name": "my_list",
                    "project": "my_project",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_update_unsuccessful(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s" % builder_id,
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.invalid_article_name},
                    "name": "updated_list",
                    "project": "my_project",
                },
            )
            self.assertEqual(self.unsuccessful_response, rv.get_json())

    def test_update_successful(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s" % builder_id,
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "updated_list",
                    "project": "my_project",
                },
            )

            with self.wp10db.cursor() as cursor:
                cursor.execute(
                    "SELECT b_name FROM builders WHERE b_id = %s",
                    (builder_id.encode("utf-8"),),
                )
                result = cursor.fetchone()

            self.assertEqual(b"updated_list", result["b_name"])

            expected = {"success": True, "id": builder_id, "items": {}}

            self.assertEqual(expected, rv.get_json())

    def test_update_not_owner(self):
        builder_id = self._insert_builder()
        different_user = {
            "access_token": "access_token",
            "identity": {
                "username": "Another_User",
                "sub": 5555,
            },
        }
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = different_user
            rv = client.post(
                "/v1/builders/%s" % builder_id,
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "updated_list",
                    "project": "my_project",
                },
            )
            self.assertEqual("403 FORBIDDEN", rv.status)

    def test_update_not_found(self):
        self._insert_builder()
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/inexistent-id",
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "updated_list",
                    "project": "my_project",
                },
            )
            self.assertEqual("404 NOT FOUND", rv.status)

    def test_empty_articles_create(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/",
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": []},
                    "name": "my_list",
                    "project": "my_project",
                },
            )
            self.assertEqual(self.empty_response, rv.get_json())

    def test_empty_name_create(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/",
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "",
                    "project": "my_project",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_empty_project_create(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/",
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "my_list",
                    "project": "",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_create_invalid_body_and_keys(self):
        self.app = create_app()
        invalid_payloads = [
            [],
            "not-a-dict",
            None,
            {"name": "my_list", "project": "p", "model": "wp1.selection.models.simple"},
            {
                "name": "my_list",
                "project": "p",
                "params": {"list": self.valid_article_name},
            },
            {
                "project": "p",
                "model": "wp1.selection.models.simple",
                "params": {"list": self.valid_article_name},
            },
            {
                "name": "my_list",
                "model": "wp1.selection.models.simple",
                "params": {"list": self.valid_article_name},
            },
            {
                "name": "my_list",
                "project": "p",
                "model": 123,
                "params": {"list": self.valid_article_name},
            },
            {
                "name": "my_list",
                "project": "p",
                "model": "wp1.selection.models.simple",
                "params": ["not-a-dict"],
            },
            {
                "name": 123,
                "project": "p",
                "model": "wp1.selection.models.simple",
                "params": {"list": self.valid_article_name},
            },
        ]
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            for payload in invalid_payloads:
                with self.subTest(payload=payload):
                    rv = client.post("/v1/builders/", json=payload)
                    self.assertEqual("400 BAD REQUEST", rv.status)
            rv = client.post(
                "/v1/builders/", data="{bad json", content_type="application/json"
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_update_invalid_body_and_keys(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            for payload in (
                [],
                {"name": "my_list", "project": "p"},
                {
                    "name": "my_list",
                    "project": "p",
                    "model": "wp1.selection.models.simple",
                    "params": "not-a-dict",
                },
            ):
                with self.subTest(payload=payload):
                    rv = client.post("/v1/builders/%s" % builder_id, json=payload)
                    self.assertEqual("400 BAD REQUEST", rv.status)

    def test_create_reserved_params_keys(self):
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            for key in ("project", "wp10db", "user_id", "builder_id"):
                with self.subTest(key=key):
                    rv = client.post(
                        "/v1/builders/",
                        json={
                            "name": "my_list",
                            "project": "en.wikipedia.fake",
                            "model": "wp1.selection.models.simple",
                            "params": {"list": self.valid_article_name, key: "x"},
                        },
                    )
                    self.assertEqual("400 BAD REQUEST", rv.status)
                    self.assertIn(key, rv.get_data(as_text=True))

    def test_selection_unauthorized_user_create(self):
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/",
                json={
                    "model": "wp1.selection.models.simple",
                    "articles": {"list": self.valid_article_name},
                    "name": "my_list",
                    "project": "my_project",
                },
            )
        self.assertEqual("401 UNAUTHORIZED", rv.status)

    def test_empty_articles_update(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s" % builder_id,
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": []},
                    "name": "my_list",
                    "project": "my_project",
                },
            )
            self.assertEqual(self.empty_response, rv.get_json())

    def test_empty_list_update(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s" % builder_id,
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "",
                    "project": "my_project",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_empty_project_update(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s" % builder_id,
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "my_list",
                    "project": "",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_selection_unauthorized_user_update(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/%s" % builder_id,
                json={
                    "model": "wp1.selection.models.simple",
                    "params": {"list": self.valid_article_name},
                    "name": "my_list",
                    "project": "my_project",
                },
            )
        self.assertEqual("401 UNAUTHORIZED", rv.status)

    def test_latest_selection(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/selection/latest.tsv" % builder_id)
        self.assertEqual("302 FOUND", rv.status)
        self.assertEqual(
            "http://credentials.not.found.fake/latest_object_key_tsv",
            rv.headers["Location"],
        )

    def test_latest_selection_bad_content_type(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/selection/latest.foo" % builder_id)
        self.assertEqual("404 NOT FOUND", rv.status)

    def test_latest_selection_bad_builder_id(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/-1/selection/latest.tsv")
        self.assertEqual("404 NOT FOUND", rv.status)

    def test_latest_selection_no_selections(self):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/selection/latest.tsv" % builder_id)
        self.assertEqual("404 NOT FOUND", rv.status)

    def test_delete_impact_successful(self):
        self._insert_builder_record("target-builder", "Target Builder")
        self._insert_builder_record("other-builder", "Other Builder")
        self._insert_builder_record(
            "combo-keep",
            "Keep Combo",
            model="wp1.selection.models.combinator",
            params={
                "include": {
                    "builders": ["target-builder", "other-builder"],
                    "operation": "union",
                },
                "exclude": {"builders": [], "operation": "union"},
            },
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.get("/v1/builders/target-builder/delete-impact")

        self.assertEqual("200 OK", rv.status)
        self.assertEqual(
            {
                "builder": {
                    "id": "target-builder",
                    "name": "Target Builder",
                    "project": "en.wikipedia.fake",
                    "model": "wp1.selection.models.simple",
                },
                "affected_combinators": [
                    {
                        "id": "combo-keep",
                        "name": "Keep Combo",
                        "project": "en.wikipedia.fake",
                        "referenced_in": ["include"],
                        "remaining_include_builder_count": 1,
                        "will_be_auto_deleted": False,
                    }
                ],
            },
            rv.get_json(),
        )

    def test_delete_impact_not_owner(self):
        self._insert_builder_record("target-builder", "Target Builder")

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.UNAUTHORIZED_USER
            rv = client.get("/v1/builders/target-builder/delete-impact")

        self.assertEqual("403 FORBIDDEN", rv.status)

    def test_delete_impact_no_builder(self):
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.get("/v1/builders/missing-builder/delete-impact")

        self.assertEqual("404 NOT FOUND", rv.status)

    @patch("wp1.logic.builder.redis_connect")
    @patch("wp1.logic.selection.connect_storage")
    def test_delete_with_selected_combinator(
        self, patched_connect_storage, patched_redis_connect
    ):
        patched_redis_connect.return_value = MagicMock()
        self._insert_builder_record("target-builder", "Target Builder")
        self._insert_builder_record("other-builder", "Other Builder")
        self._insert_builder_record(
            "combo-delete",
            "Delete Combo",
            model="wp1.selection.models.combinator",
            params={
                "include": {
                    "builders": ["target-builder", "other-builder"],
                    "operation": "union",
                },
                "exclude": {"builders": [], "operation": "union"},
            },
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/target-builder/delete",
                json={
                    "delete_combinator_ids": ["combo-delete"],
                    "confirm_builder_name": "Target Builder",
                },
            )

        self.assertEqual("200 OK", rv.status)
        self.assertEqual({"status": "204"}, rv.get_json())
        self.assertFalse(self._builder_exists("target-builder"))
        self.assertFalse(self._builder_exists("combo-delete"))

    @patch("wp1.logic.builder.redis_connect")
    @patch("wp1.logic.selection.connect_storage")
    def test_delete_confirmation_mismatch(
        self, patched_connect_storage, patched_redis_connect
    ):
        patched_redis_connect.return_value = MagicMock()
        self._insert_builder_record("target-builder", "Target Builder")

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/target-builder/delete",
                json={"confirm_builder_name": "Wrong Name"},
            )

        self.assertEqual("400 BAD REQUEST", rv.status)
        self.assertEqual(
            {"error_messages": ["Builder name confirmation did not match"]},
            rv.get_json(),
        )

    def test_untrusted_simple_post_cannot_delete_builder(self):
        builder_id = self._insert_builder()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            response = client.post(
                f"/v1/builders/{builder_id}/delete",
                headers={"Origin": "http://localhost:9999"},
                data={},
            )
            self.assertEqual(403, response.status_code)
        self.assertTrue(self._builder_exists(builder_id))

    @patch("wp1.logic.builder.redis_connect")
    @patch("wp1.logic.selection.connect_storage")
    def test_delete_successful(self, patched_connect_storage, patched_redis_connect):
        patched_redis_connect.return_value = MagicMock()
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post("/v1/builders/%s/delete" % builder_id)
            self.assertEqual("200 OK", rv.status)
            self.assertEqual({"status": "204"}, rv.get_json())

    @patch("wp1.logic.builder.redis_connect")
    @patch("wp1.logic.selection.connect_storage")
    def test_delete_no_selections(self, patched_connect_storage, patched_redis_connect):
        patched_redis_connect.return_value = MagicMock()
        builder_id = self._insert_builder()

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post("/v1/builders/%s/delete" % builder_id)
            self.assertEqual("200 OK", rv.status)
            self.assertEqual({"status": "204"}, rv.get_json())

    @patch("wp1.logic.builder.redis_connect")
    @patch("wp1.logic.selection.connect_storage")
    def test_delete_not_owner(self, patched_connect_storage, patched_redis_connect):
        patched_redis_connect.return_value = MagicMock()
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        different_user = {
            "access_token": "access_token",
            "identity": {
                "username": "Another_User",
                "sub": 5555,
            },
        }
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = different_user
            rv = client.post("/v1/builders/%s/delete" % builder_id)
            self.assertEqual("403 FORBIDDEN", rv.status)

    @patch("wp1.logic.selection.connect_storage")
    @patch("wp1.logic.builder.redis_connect")
    def test_delete_no_builder(self, patched_redis_connect, patched_connect_storage):
        patched_redis_connect.return_value = MagicMock()
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post("/v1/builders/-1/delete")
            self.assertEqual("404 NOT FOUND", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        patched_request_zimfarm_task.return_value = "1234-a"
        patched_create_zimfarm_schedule.return_value = ZimSchedule(
            s_id=b"schedule_123",
            s_builder_id=b"1a-2b-3c-4d",
            s_rq_job_id=b"rq_job_id_123",
            s_last_updated_at=b"20240101000000",
            s_email_confirmation_token=None,
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={"title": "Test title", "description": "Test description"},
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        patched_request_zimfarm_task.assert_called_once()
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT z_task_id, z_status FROM zim_tasks WHERE z_selection_id = 3"
            )
            data = cursor.fetchone()

        self.assertEqual(b"1234-a", data["z_task_id"])
        self.assertEqual(b"REQUESTED", data["z_status"])

    @patch("wp1.zimfarm._zimfarm_request")
    def test_create_zim_file_before_selection_is_ready(self, mock_request):
        builder_id = self._insert_builder()
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            response = client.post(
                f"/v1/builders/{builder_id}/zim",
                json={"title": "Test title", "description": "Test description"},
            )

        self.assertEqual(400, response.status_code)
        self.assertEqual(
            {"error_messages": ["Selection is not ready for ZIM generation"]},
            response.get_json(),
        )
        mock_request.assert_not_called()

    @patch("wp1.zimfarm._zimfarm_request")
    def test_create_zim_file_for_unavailable_selection(self, mock_request):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        for status, object_key, count in (
            ("FAILED", None, None),
            ("CAN_RETRY", None, None),
            ("OK", None, 1),
            ("OK", "empty.tsv", 0),
        ):
            with self.subTest(status=status, object_key=object_key, count=count):
                with self.wp10db.cursor() as cursor:
                    cursor.execute(
                        "UPDATE selections SET s_status = %s, s_object_key = %s, s_article_count = %s WHERE s_id = 3",
                        (status, object_key, count),
                    )
                self.wp10db.commit()
                with self.override_db(self.app), self.app.test_client() as client:
                    with client.session_transaction() as sess:
                        sess["user"] = self.USER
                    response = client.post(
                        f"/v1/builders/{builder_id}/zim",
                        json={"title": "Test title", "description": "Test description"},
                    )
                self.assertEqual(400, response.status_code)
                self.assertEqual(
                    {"error_messages": ["Selection is not ready for ZIM generation"]},
                    response.get_json(),
                )
        mock_request.assert_not_called()

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_with_flavour(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        patched_request_zimfarm_task.return_value = "1234-a"
        patched_create_zimfarm_schedule.return_value = ZimSchedule(
            s_id=b"schedule_123",
            s_builder_id=b"1a-2b-3c-4d",
            s_rq_job_id=b"rq_job_id_123",
            s_last_updated_at=b"20240101000000",
            s_email_confirmation_token=None,
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "flavour": "nopic",
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        patched_create_zimfarm_schedule.assert_called_once()
        args, kwargs = patched_create_zimfarm_schedule.call_args
        self.assertEqual("nopic", args[6])

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    def test_create_zim_file_for_builder_invalid_flavour(
        self, mock_token_provider, mock_requests, mock_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        mock_token_provider.get_access_token.return_value = "test-token"

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "flavour": "invalid_flavour",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)
            data = rv.get_json()
            self.assertIn("error_messages", data)

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_not_found(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/1234-not-found/zim",
                json={"title": "Test title", "description": "Test description"},
            )
            self.assertEqual("404 NOT FOUND", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_unauthorized(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.UNAUTHORIZED_USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={"title": "Test title", "description": "Test description"},
            )
            self.assertEqual("403 FORBIDDEN", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_500(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        patched_request_zimfarm_task.side_effect = ZimFarmError

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={"title": "Test title", "description": "Test description"},
            )
            self.assertEqual("500 INTERNAL SERVER ERROR", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    def test_create_zim_file_for_builder_400(self, patched_request_zimfarm_task):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post("/v1/builders/%s/zim" % builder_id, json={})
            self.assertEqual("400 BAD REQUEST", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    # Mock requests to avoid actual HTTP calls
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider.get_access_token")
    def test_create_zim_file_for_builder_no_title(
        self, mock_get_token, mock_requests, mock_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={"description": "Test description"},
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    # Mock requests to avoid actual HTTP calls
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider.get_access_token")
    def test_create_zim_file_for_builder_too_long_title(
        self, mock_get_token, mock_requests, mock_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        wrong_title = "a" * (ZIM_TITLE_MAX_LENGTH + 1)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={"title": wrong_title, "description": "Test description"},
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    # Mock requests to avoid actual HTTP calls
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider.get_access_token")
    def test_create_zim_file_for_builder_too_long_description(
        self, mock_get_token, mock_requests, mock_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        too_long_description = "z" * (ZIM_DESCRIPTION_MAX_LENGTH + 1)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={"title": "Test Title", "description": too_long_description},
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    # Mock requests to avoid actual HTTP calls
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider.get_access_token")
    def test_create_zim_file_for_builder_too_long_long_description(
        self, mock_get_token, mock_requests, mock_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        too_long_long_description = "z" * (ZIM_LONG_DESCRIPTION_MAX_LENGTH + 1)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test Title",
                    "description": "Test Description",
                    "long_description": too_long_long_description,
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    # Mock requests to avoid actual HTTP calls
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider.get_access_token")
    def test_create_zim_file_for_builder_too_short_long_description(
        self, mock_get_token, mock_requests, mock_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test Title",
                    "description": "Test Description",
                    "long_description": "z",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    # Mock requests to avoid actual HTTP calls
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider.get_access_token")
    def test_create_zim_file_for_builder_too_many_articles(
        self, token_mock, requests_mock
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "UPDATE selections SET s_article_count = %s",
                MAX_ZIMFARM_ARTICLE_COUNT + 100,
            )
        self.wp10db.commit()

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={"description": "Test description"},
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_scheduled_repetitions(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self._insert_zim_schedule(
            builder_id=b"1a-2b-3c-4d",
        )

        patched_request_zimfarm_task.return_value = "1234-a"
        patched_create_zimfarm_schedule.return_value = ZimSchedule(
            s_id=b"schedule_123",
            s_builder_id=b"1a-2b-3c-4d",
            s_rq_job_id=b"rq_job_id_123",
            s_last_updated_at=b"20240101000000",
            s_remaining_generations=3,
            s_email_confirmation_token=None,
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "scheduled_repetitions": {
                        "repetition_period_in_months": 6,
                        "number_of_repetitions": 3,
                        "email": "test@example.com",
                    },
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

    @patch("wp1.logic.zim_schedules.send_zim_email_confirmation")
    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_scheduled_repetitions_extra_fields(
        self,
        patched_create_zimfarm_schedule,
        patched_request_zimfarm_task,
        patched_send_confirmation,
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        # Seed without remaining generations so the assertion below proves the
        # value from the request was persisted.
        self._insert_zim_schedule(
            builder_id=b"1a-2b-3c-4d",
            remaining_generations=None,
        )

        patched_request_zimfarm_task.return_value = "1234-a"
        patched_create_zimfarm_schedule.return_value = ZimSchedule(
            s_id=b"schedule_123",
            s_builder_id=b"1a-2b-3c-4d",
            s_rq_job_id=b"rq_job_id_123",
            s_last_updated_at=b"20240101000000",
            s_remaining_generations=3,
            s_email_confirmation_token=None,
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "scheduled_repetitions": {
                        "repetition_period_in_months": 6,
                        "number_of_repetitions": 3,
                        "email": "test@example.com",
                        "extra_field": "should be ignored",
                    },
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT s_interval, s_remaining_generations, s_email "
                "FROM zim_schedules WHERE s_id = %s",
                (b"schedule_123",),
            )
            row = cursor.fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(6, row["s_interval"])
        self.assertEqual(3, row["s_remaining_generations"])
        self.assertEqual(b"test@example.com", row["s_email"])
        patched_send_confirmation.assert_called_once()

    @patch("wp1.zimfarm.request_zimfarm_task")
    def test_create_zim_file_for_builder_scheduled_repetitions_missing_fields(
        self, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "scheduled_repetitions": {
                        "repetition_period_in_months": 6,
                        # Missing 'number_of_repetitions' field
                        "email": "user@example.com",
                    },
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)
            self.assertIn(
                "Invalid or missing fields in scheduled_repetitions",
                rv.data.decode("utf-8"),
            )

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_scheduled_repetitions_invalid_values(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        invalid = [
            {"repetition_period_in_months": 0, "number_of_repetitions": 3},
            {"repetition_period_in_months": -1, "number_of_repetitions": 3},
            {"repetition_period_in_months": "6", "number_of_repetitions": 3},
            {"repetition_period_in_months": 1.5, "number_of_repetitions": 3},
            {"repetition_period_in_months": True, "number_of_repetitions": 3},
            {"repetition_period_in_months": None, "number_of_repetitions": 3},
            {"repetition_period_in_months": 13, "number_of_repetitions": 3},
            {"repetition_period_in_months": 1000000, "number_of_repetitions": 3},
            {"repetition_period_in_months": 6, "number_of_repetitions": 0},
            {"repetition_period_in_months": 6, "number_of_repetitions": -2},
            {"repetition_period_in_months": 6, "number_of_repetitions": False},
            {"repetition_period_in_months": 6, "number_of_repetitions": "3"},
            {"repetition_period_in_months": 6, "number_of_repetitions": 53},
            {"repetition_period_in_months": 6, "number_of_repetitions": 10000000000},
            {
                "repetition_period_in_months": 6,
                "number_of_repetitions": 3,
                "email": 12345,
            },
        ]

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            for scheduled_repetitions in invalid:
                with self.subTest(scheduled_repetitions=scheduled_repetitions):
                    rv = client.post(
                        "/v1/builders/%s/zim" % builder_id,
                        json={
                            "title": "Test title",
                            "description": "Test description",
                            "scheduled_repetitions": scheduled_repetitions,
                        },
                    )
                    self.assertEqual("400 BAD REQUEST", rv.status)
                    self.assertIn(
                        "Invalid or missing fields in scheduled_repetitions",
                        rv.data.decode("utf-8"),
                    )

        # Nothing was sent to the Zimfarm for any of the rejected requests.
        patched_create_zimfarm_schedule.assert_not_called()
        patched_request_zimfarm_task.assert_not_called()

    @patch("wp1.web.builders.logic_builder.handle_zim_generation")
    def test_create_zim_file_for_builder_scheduled_repetitions_valid_values(
        self, patched_handle_zim_generation
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        valid = [
            {"repetition_period_in_months": 1, "number_of_repetitions": 1},
            {"repetition_period_in_months": 6, "number_of_repetitions": 3},
            {
                "repetition_period_in_months": 12,
                "number_of_repetitions": 10,
                "email": "test@example.com",
            },
            {
                "repetition_period_in_months": 3,
                "number_of_repetitions": 2,
                "email": None,
            },
        ]

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            for scheduled_repetitions in valid:
                with self.subTest(scheduled_repetitions=scheduled_repetitions):
                    patched_handle_zim_generation.reset_mock()
                    rv = client.post(
                        "/v1/builders/%s/zim" % builder_id,
                        json={
                            "title": "Test title",
                            "description": "Test description",
                            "scheduled_repetitions": scheduled_repetitions,
                        },
                    )
                    self.assertEqual("204 NO CONTENT", rv.status)
                    # The values are passed on as they were sent.
                    patched_handle_zim_generation.assert_called_once()
                    self.assertEqual(
                        scheduled_repetitions,
                        patched_handle_zim_generation.call_args.kwargs[
                            "scheduled_repetitions"
                        ],
                    )

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_scheduled_repetitions_not_dict(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "scheduled_repetitions": "not a dict",
                },
            )
            self.assertEqual("400 BAD REQUEST", rv.status)
            self.assertIn(
                "Invalid or missing fields in scheduled_repetitions",
                rv.data.decode("utf-8"),
            )

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_scheduled_repetitions_empty_dict(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        patched_create_zimfarm_schedule.return_value = ZimSchedule(
            s_id=b"schedule_123",
            s_builder_id=b"1a-2b-3c-4d",
            s_rq_job_id=b"rq_job_id_123",
            s_last_updated_at=b"20240101000000",
            s_email_confirmation_token=None,
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "scheduled_repetitions": {},
                },
            )
            # Expecting a 204 NO CONTENT response since the empty dict is treated as None
            self.assertEqual("204 NO CONTENT", rv.status)

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_invalid_json_or_field_types(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER

            for kwargs in (
                {"data": "not json", "content_type": "application/json"},
                {"json": ["not", "a", "dict"]},
                {"json": {"title": 123, "description": "Valid"}},
                {"json": {"title": "Valid", "description": ["bad"]}},
                {
                    "json": {
                        "title": "Valid",
                        "description": "Valid",
                        "long_description": 42,
                    }
                },
                {
                    "json": {
                        "title": "Valid",
                        "description": "Valid",
                        "flavour": ["mini"],
                    }
                },
            ):
                with self.subTest(kwargs=kwargs):
                    rv = client.post("/v1/builders/%s/zim" % builder_id, **kwargs)
                    self.assertEqual("400 BAD REQUEST", rv.status)

        patched_create_zimfarm_schedule.assert_not_called()
        patched_request_zimfarm_task.assert_not_called()

    @patch("wp1.zimfarm.request_zimfarm_task")
    @patch("wp1.zimfarm.create_or_update_zimfarm_schedule")
    def test_create_zim_file_for_builder_scheduled_repetitions_max_values(
        self, patched_create_zimfarm_schedule, patched_request_zimfarm_task
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self._insert_zim_schedule(
            builder_id=b"1a-2b-3c-4d",
            remaining_generations=None,
        )

        patched_request_zimfarm_task.return_value = "1234-a"
        patched_create_zimfarm_schedule.return_value = ZimSchedule(
            s_id=b"schedule_123",
            s_builder_id=b"1a-2b-3c-4d",
            s_rq_job_id=b"rq_job_id_123",
            s_last_updated_at=b"20240101000000",
            s_remaining_generations=3,
            s_email_confirmation_token=None,
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/%s/zim" % builder_id,
                json={
                    "title": "Test title",
                    "description": "Test description",
                    "scheduled_repetitions": {
                        "repetition_period_in_months": 12,
                        "number_of_repetitions": 52,
                    },
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT s_interval, s_remaining_generations "
                "FROM zim_schedules WHERE s_id = %s",
                (b"schedule_123",),
            )
            row = cursor.fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(12, row["s_interval"])
        self.assertEqual(52, row["s_remaining_generations"])

    @patch(
        "wp1.logic.selection.utcnow",
        return_value=datetime.datetime(2022, 12, 25, 0, 1, 2),
    )
    @patch("wp1.web.emails.notify_user_for_scheduled_zim")
    def test_update_zimfarm_status_file_scheduled(
        self, patched_notify_user, patched_utcnow
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-1234",
            last_updated_at="20221225000102",
            remaining_generations=2,
            email="test@example.com",
        )
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-1234",
                    "foo": "bar",
                    "status": "succeeded",
                    "files": {"zimfile.1234.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT z_status, z_updated_at "
                'FROM zim_tasks WHERE z_task_id = "task-id-1234"'
            )
            status = cursor.fetchone()

        self.assertIsNotNone(status)
        self.assertEqual(b"FILE_READY", status["z_status"])
        self.assertEqual(b"20221225000102", status["z_updated_at"])
        patched_notify_user.assert_called_once()

    @patch(
        "wp1.logic.selection.utcnow",
        return_value=datetime.datetime(2022, 12, 25, 0, 1, 2),
    )
    @patch("wp1.web.emails.notify_user_for_scheduled_zim")
    def test_update_zimfarm_status_file_scheduled_no_email(
        self, patched_notify_user, patched_utcnow
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-1234",
            last_updated_at="20221225000102",
            remaining_generations=2,
        )
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-1234",
                    "foo": "bar",
                    "status": "succeeded",
                    "files": {"zimfile.1234.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT z_status, z_updated_at "
                'FROM zim_tasks WHERE z_task_id = "task-id-1234"'
            )
            status = cursor.fetchone()

        self.assertIsNotNone(status)
        self.assertEqual(b"FILE_READY", status["z_status"])
        self.assertEqual(b"20221225000102", status["z_updated_at"])
        patched_notify_user.assert_not_called()

    @patch("wp1.web.emails.send_zim_ready_email")
    @patch("wp1.web.emails.zimfarm.zim_file_url_for_task_id")
    @patch("wp1.logic.builder.zimfarm.request_zimfarm_task")
    @patch("wp1.logic.builder.zimfarm.create_or_update_zimfarm_schedule")
    def test_update_zimfarm_status_full_schedule_lifecycle(
        self,
        patched_create_schedule,
        patched_request_task,
        patched_zim_file_url,
        patched_send_email,
    ):
        """Walks initial ZIM + N scheduled ZIMs end-to-end through the webhook."""
        from wp1.logic import builder as logic_builder
        from wp1.logic import zim_schedules as logic_zim_schedules

        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO users (u_id, u_username) VALUES (%s, %s)",
                (b"1234", b"WP1_user"),
            )
        self.wp10db.commit()

        schedule = ZimSchedule(
            s_id=b"schedule_lifecycle",
            s_builder_id=builder_id.encode("utf-8"),
            s_last_updated_at=b"20240101000000",
            s_title=b"Lifecycle ZIM",
            s_description=b"Test description",
        )
        logic_zim_schedules.insert_zim_schedule(self.wp10db, schedule)
        patched_create_schedule.return_value = schedule
        patched_zim_file_url.return_value = "https://download.example.com/x.zim"

        # Seed confirmation so schedule_future_zimfile_generations skips sending a confirmation email.
        prior_confirmed = ZimSchedule(
            s_id=b"confirmed_email_ref",
            s_builder_id=b"other_builder",
            s_last_updated_at=b"20240101000000",
            s_email=b"test@example.com",
            s_email_confirmation_token=None,
        )
        logic_zim_schedules.insert_zim_schedule(self.wp10db, prior_confirmed)

        # N=1 proves initial completion leaves active_schedule intact while the 1 RQ run is pending.
        patched_request_task.side_effect = ["initial-task", "scheduled-task-1"]
        logic_builder.handle_zim_generation(
            self.redis,
            self.wp10db,
            builder_id,
            "Lifecycle ZIM",
            "Test description",
            None,
            user_id="1234",
            scheduled_repetitions={
                "repetition_period_in_months": 6,
                "number_of_repetitions": 1,
                "email": "test@example.com",
            },
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER

            # 1) Initial unscheduled ZIM completes: count stays 1, schedule stays active, email announces next.
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "initial-task",
                    "status": "succeeded",
                    "files": {"zimfile.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

            status_resp = client.get(f"/v1/builders/{builder_id}/zim/status")
            self.assertIsNotNone(status_resp.get_json()["active_schedule"])
            self.assertEqual(
                1, status_resp.get_json()["active_schedule"]["remaining_generations"]
            )

            # 2) Later, the scheduled RQ job materializes a new selection (with its zim_tasks row)
            # and requests the scheduled ZIM.
            with self.wp10db.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO selections
                       (s_id, s_builder_id, s_content_type, s_updated_at, s_version, s_object_key, s_article_count)
                     VALUES ('sel-scheduled-1', %s, 'text/tab-separated-values', '20240201000000', 3, 'k3', 10)""",
                    (builder_id,),
                )
                cursor.execute(
                    "INSERT INTO zim_tasks (z_selection_id, z_status) VALUES ('sel-scheduled-1', 'NOT_REQUESTED')"
                )
                cursor.execute(
                    "UPDATE builders SET b_current_version = 3 WHERE b_id = %s",
                    (builder_id,),
                )
            self.wp10db.commit()
            logic_builder.request_zim_file_task_for_builder(
                self.redis,
                self.wp10db,
                logic_builder.get_builder(self.wp10db, builder_id),
                zim_schedule_id=b"schedule_lifecycle",
                is_scheduled=True,
            )

            # 3) Final scheduled ZIM completes: count becomes 0, schedule becomes inactive, email omits next.
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "scheduled-task-1",
                    "status": "succeeded",
                    "files": {"zimfile.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

            status_resp = client.get(f"/v1/builders/{builder_id}/zim/status")
            self.assertIsNone(status_resp.get_json()["active_schedule"])

        self.assertEqual(
            [6, None],
            [
                call.kwargs["next_generation_months"]
                for call in patched_send_email.call_args_list
            ],
        )

    @patch("wp1.web.emails.respond_to_zim_task_completed")
    def test_update_zimfarm_status_one_off_zim_no_email(self, patched_respond):
        """A one-off ZIM (s_remaining_generations=None) never sends a scheduled email."""
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            remaining_generations=None,
            email=b"test@example.com",
        )
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-1234",
                    "status": "succeeded",
                    "files": {"zimfile.1234.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        patched_respond.assert_not_called()

    @patch(
        "wp1.logic.selection.utcnow",
        return_value=datetime.datetime(2022, 12, 25, 0, 1, 2),
    )
    @patch("wp1.web.emails.respond_to_zim_task_completed")
    def test_update_zimfarm_status_file_missing_schedule(
        self, patched_utcnow, patched_notify_user
    ):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-1234",
                    "foo": "bar",
                    "status": "succeeded",
                    "files": {"zimfile.1234.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual("500 INTERNAL SERVER ERROR", rv.status)

    @patch(
        "wp1.logic.selection.utcnow",
        return_value=datetime.datetime(2022, 12, 25, 0, 1, 2),
    )
    def test_update_zimfarm_status_file_ready(self, patched_utcnow):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-1234",
            last_updated_at="20221225000102",
            remaining_generations=None,
        )
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-1234",
                    "foo": "bar",
                    "status": "succeeded",
                    "files": {"zimfile.1234.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT z_status, z_updated_at "
                'FROM zim_tasks WHERE z_task_id = "task-id-1234"'
            )
            status = cursor.fetchone()

        self.assertIsNotNone(status)
        self.assertEqual(b"FILE_READY", status["z_status"])
        self.assertEqual(b"20221225000102", status["z_updated_at"])

    @patch("wp1.web.emails.notify_user_for_scheduled_zim")
    def test_repeated_zim_upload_counts_once(self, notify_user):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED", is_scheduled=1)
        self._insert_zim_schedule(remaining_generations=3, email="test@example.com")
        payload = {
            "id": "task-id-1234",
            "status": "succeeded",
            "files": {"articles.zim": {"status": "uploaded"}},
        }
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            for day in (25, 26):
                with patch(
                    "wp1.logic.selection.utcnow",
                    return_value=datetime.datetime(2022, 12, day),
                ):
                    response = client.post(
                        "/v1/builders/zim/status?token=hook-token-abc", json=payload
                    )
                self.assertEqual(204, response.status_code)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """SELECT z_updated_at, s_remaining_generations
                   FROM zim_tasks JOIN zim_schedules ON z_zim_schedule_id = s_id
                   WHERE z_task_id = %s""",
                ("task-id-1234",),
            )
            row = cursor.fetchone()
        self.assertEqual(2, row["s_remaining_generations"])
        self.assertEqual(b"20221225000000", row["z_updated_at"])
        notify_user.assert_called_once()

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    def test_repeated_zim_failure_counts_and_notifies_once(self, notify_user):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED", is_scheduled=1)
        self._insert_zim_schedule(email="test@example.com")
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            for _ in range(2):
                response = client.post(
                    "/v1/builders/zim/status?token=hook-token-abc",
                    json={"id": "task-id-1234", "status": "failed"},
                )
                self.assertEqual(204, response.status_code)
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            status = client.get(f"/v1/builders/{builder_id}/zim/status").get_json()
        self.assertEqual(2, status["active_schedule"]["remaining_generations"])
        notify_user.assert_called_once()
        self.assertFalse(notify_user.call_args.kwargs["schedule_ended"])

    def test_last_scheduled_zim_failure_without_email_exhausts_schedule(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED", is_scheduled=1)
        self._insert_zim_schedule(remaining_generations=1)
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            response = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={"id": "task-id-1234", "status": "failed"},
            )
            self.assertEqual(204, response.status_code)
            status = client.get(f"/v1/builders/{builder_id}/zim/status").get_json()
        self.assertEqual("FAILED", status["status"])
        self.assertIsNone(status["active_schedule"])

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    def test_update_zimfarm_status_failed_scheduled(self, patched_notify_user):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            email="test@example.com",
        )
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={"id": "task-id-1234", "status": "failed"},
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """SELECT z_status, s_remaining_generations
                   FROM zim_tasks JOIN zim_schedules ON z_zim_schedule_id = s_id
                   WHERE z_task_id = %s""",
                ("task-id-1234",),
            )
            status = cursor.fetchone()

        self.assertEqual(b"FAILED", status["z_status"])
        self.assertEqual(3, status["s_remaining_generations"])
        patched_notify_user.assert_called_once()
        self.assertEqual(b"schedule_123", patched_notify_user.call_args[0][1].s_id)
        self.assertFalse(patched_notify_user.call_args.kwargs["schedule_ended"])

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    def test_update_zimfarm_status_cancelled_scheduled(self, patched_notify_user):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            email="test@example.com",
        )
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={"id": "task-id-1234", "status": "cancelled"},
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        patched_notify_user.assert_not_called()

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    def test_last_scheduled_zim_cancelled_exhausts_schedule(self, notify_user):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED", is_scheduled=1)
        self._insert_zim_schedule(email="test@example.com", remaining_generations=1)
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            response = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={"id": "task-id-1234", "status": "cancelled"},
            )
            self.assertEqual(204, response.status_code)
            status = client.get(f"/v1/builders/{builder_id}/zim/status").get_json()
        self.assertEqual("FAILED", status["status"])
        self.assertIsNone(status["active_schedule"])
        notify_user.assert_not_called()

    @patch("wp1.web.emails.notify_user_for_failed_scheduled_zim")
    def test_update_zimfarm_status_failed_missing_schedule(self, patched_notify_user):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id, zim_status="REQUESTED")
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={"id": "task-id-1234", "status": "failed"},
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        patched_notify_user.assert_not_called()

    def test_update_zimfarm_status_bad_token(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-1234",
            last_updated_at="20221225000102",
        )

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=foo-bad-token",
                json={"id": "task-id-1234", "foo": "bar"},
            )
            self.assertEqual("403 FORBIDDEN", rv.status)

    def test_update_zimfarm_status_missing_and_non_ascii_token(self):
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            for url in (
                "/v1/builders/zim/status",
                "/v1/builders/zim/status?token=",
                "/v1/builders/zim/status?token=%C3%A9",
            ):
                with self.subTest(url=url):
                    rv = client.post(url, json={"id": "task-id-1234", "foo": "bar"})
                    self.assertEqual("403 FORBIDDEN", rv.status)

    def test_update_zimfarm_status_rejects_when_hook_token_unconfigured(self):
        for configured_token in (None, ""):
            with override_settings(ZIMFARM_HOOK_TOKEN=configured_token):
                self.app = create_app()
                with self.override_db(self.app), self.app.test_client() as client:
                    for url in (
                        "/v1/builders/zim/status",
                        "/v1/builders/zim/status?token=",
                        "/v1/builders/zim/status?token=anything",
                    ):
                        with self.subTest(configured_token=configured_token, url=url):
                            rv = client.post(
                                url, json={"id": "task-id-1234", "foo": "bar"}
                            )
                            self.assertEqual("403 FORBIDDEN", rv.status)

    def test_update_zimfarm_status_invalid_payload(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={"baz": "task-id-1234", "foo": "bar"},
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_update_zimfarm_status_non_object_payload(self):
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            for kwargs in (
                {"json": ["task-id-1234"]},
                {"json": "task-id-1234"},
                {"data": "not json", "content_type": "application/json"},
                {"data": "id=task-id-1234", "content_type": "text/plain"},
            ):
                with self.subTest(kwargs=kwargs):
                    rv = client.post(
                        "/v1/builders/zim/status?token=hook-token-abc", **kwargs
                    )
                    self.assertEqual("400 BAD REQUEST", rv.status)

    def test_update_zimfarm_status_not_found_task_id(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={"id": "task-id-not-found", "foo": "bar"},
            )
            self.assertEqual("204 NO CONTENT", rv.status)

    def test_update_zimfarm_status_unknown_task_id_uploaded_zim(self):
        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-not-found",
                    "status": "succeeded",
                    "files": {"zimfile.1234.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual(500, rv.status_code)
            self.assertIn(b"ZIM not found for task_id task-id-not-found", rv.data)

    def test_update_zimfarm_status_task_without_schedule_id_uploaded_zim(self):
        builder_id = self._insert_builder()
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO selections
                   (s_id, s_builder_id, s_content_type, s_updated_at, s_version, s_object_key)
                 VALUES (1, %s, 'text/tab-separated-values', '20201225105544', 1, 'object_key')""",
                (builder_id,),
            )
            cursor.execute("""INSERT INTO zim_tasks
                   (z_id, z_selection_id, z_task_id, z_status, z_zim_schedule_id)
                 VALUES (1, 1, 'task-id-no-schedule', 'REQUESTED', NULL)""")
        self.wp10db.commit()

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-no-schedule",
                    "status": "succeeded",
                    "files": {"zimfile.1234.zim": {"status": "uploaded"}},
                },
            )
            self.assertEqual(500, rv.status_code)
            self.assertIn(b"ZIM not found for task_id task-id-no-schedule", rv.data)

    @patch(
        "wp1.logic.selection.utcnow",
        return_value=datetime.datetime(2022, 12, 25, 0, 1, 2),
    )
    def test_update_zimfarm_status_non_zim_file_uploaded(self, patched_utcnow):
        """Test that non-.zim files don't trigger FILE_READY status"""
        builder_id = self._insert_builder()

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO selections
                   (s_id, s_builder_id, s_content_type, s_updated_at, s_version, s_object_key)
                 VALUES (1, %s, 'text/tab-separated-values', '20201225105544', 1, 'object_key')""",
                (builder_id,),
            )
            cursor.execute("""INSERT INTO zim_tasks
                   (z_id, z_selection_id, z_task_id, z_status, z_zim_schedule_id)
                 VALUES (1, 1, 'task-id-non-zim', 'REQUESTED', 'schedule_456')""")

        self._insert_zim_schedule(
            schedule_id=b"schedule_456",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-non-zim",
            last_updated_at="20221225000102",
            remaining_generations=None,
        )
        self.wp10db.commit()

        self.app = create_app()
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post(
                "/v1/builders/zim/status?token=hook-token-abc",
                json={
                    "id": "task-id-non-zim",
                    "status": "succeeded",
                    "files": {"zimcheck-report.txt": {"status": "uploaded"}},
                },
            )
            self.assertEqual("204 NO CONTENT", rv.status)

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT z_status FROM zim_tasks WHERE z_task_id = 'task-id-non-zim'"
            )
            status = cursor.fetchone()

        self.assertIsNotNone(status)
        self.assertEqual(b"REQUESTED", status["z_status"])

    def test_zimfarm_status(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-1234",
            last_updated_at="20240101000000",
        )
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/zim/status" % builder_id)
        self.assertEqual("200 OK", rv.status)
        self.assertEqual(
            {
                "error_url": "https://fake.farm/v2/tasks/task-id-1234",
                "status": "FILE_READY",
                "title": None,
                "description": None,
                "long_description": None,
                "flavour": None,
                "is_deleted": None,
                "active_schedule": ANY,
            },
            rv.get_json(),
        )

    @override_settings(ZIMFARM_UI_URL="https://farm.example.org")
    def test_zimfarm_status_links_to_zimfarm_ui(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-1234",
            last_updated_at="20240101000000",
        )
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/zim/status" % builder_id)
        self.assertEqual("200 OK", rv.status)
        self.assertEqual(
            "https://farm.example.org/pipeline/task-id-1234",
            rv.get_json()["error_url"],
        )

    def test_zimfarm_status_with_flavour(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self._insert_zim_schedule(
            schedule_id=b"schedule_123",
            builder_id=builder_id.encode("utf-8"),
            rq_job_id=b"task-id-1234",
            last_updated_at="20240101000000",
            flavour=b"nopic",
        )
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/zim/status" % builder_id)
        self.assertEqual("200 OK", rv.status)
        self.assertEqual(
            {
                "error_url": "https://fake.farm/v2/tasks/task-id-1234",
                "status": "FILE_READY",
                "title": None,
                "description": None,
                "long_description": None,
                "flavour": "nopic",
                "is_deleted": None,
                "active_schedule": ANY,
            },
            rv.get_json(),
        )

    @patch(
        "wp1.logic.builder.zimfarm.zim_file_url_for_task_id",
        return_value="http://fake-file-host.fake/1234/file.zim",
    )
    @patch("wp1.web.builders.requests.head")
    def test_latest_zim_file_for_builder(self, mock_head, mock_zimfarm):
        mock_head.return_value.status_code = 200
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/zim/latest" % builder_id)
        self.assertEqual("302 FOUND", rv.status)
        self.assertEqual(
            "http://fake-file-host.fake/1234/file.zim", rv.headers["Location"]
        )

    def test_latest_zim_file_for_builder_404(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/abcd-1234/zim/latest")
        self.assertEqual("404 NOT FOUND", rv.status)

    @patch(
        "wp1.logic.builder.zimfarm.zim_file_url_for_task_id",
        return_value="http://fake-file-host.fake/1234/file.zim",
    )
    @patch("wp1.web.builders.requests.head")
    def test_latest_zim_file_for_builder_410(self, mock_head, mock_zimfarm):
        mock_head.return_value.status_code = 404
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get("/v1/builders/%s/zim/latest" % builder_id)
        self.assertEqual("410 GONE", rv.status)

    def test_latest_selection_article_count_for_builder(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.get(
                "/v1/builders/%s/selection/latest/article_count" % builder_id
            )
        self.assertEqual("200 OK", rv.status)
        self.assertEqual(
            {
                "selection": {
                    "id": "3",
                    "article_count": 1000,
                    "max_article_count": MAX_ZIMFARM_ARTICLE_COUNT,
                }
            },
            rv.get_json(),
        )

    def test_latest_selection_article_count_for_builder_wrong_user(self):
        builder_id = self._insert_builder()
        self._insert_selections(builder_id)
        self.app = create_app()
        with self.app.test_client() as client:
            rv = client.get(
                "/v1/builders/%s/selection/latest/article_count" % builder_id
            )
        self.assertEqual("401 UNAUTHORIZED", rv.status)

    def test_latest_selection_article_count_for_builder_not_found(self):
        self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.get("/v1/builders/inexistent-id/selection/latest/article_count")
        self.assertEqual("404 NOT FOUND", rv.status)

    def test_delete_schedule_for_builder_not_found(self):
        self._insert_builder()
        self.app = create_app()
        with self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.delete("/v1/builders/inexistent-id/schedule")
        self.assertEqual("404 NOT FOUND", rv.status)
