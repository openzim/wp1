import datetime
from unittest.mock import MagicMock, patch

import attr
import requests

from wp1 import zimfarm
from wp1.base_db_test import BaseWpOneDbTest
from wp1.config import override_settings
from wp1.exceptions import (
    InvalidZimDescriptionError,
    InvalidZimFlavourError,
    InvalidZimLongDescriptionError,
    InvalidZimTitleError,
    ObjectNotFoundError,
    ZimFarmError,
    ZimFarmSelectionNotReadyError,
    ZimFarmTooManyArticlesError,
)
from wp1.models.wp10.builder import Builder
from wp1.models.wp10.selection import Selection
from wp1.zimfarm import (
    ZIM_DESCRIPTION_MAX_LENGTH,
    ZIM_LONG_DESCRIPTION_MAX_LENGTH,
    ZIM_TITLE_MAX_LENGTH,
    ZimfarmClientTokenProvider,
)


class ZimFarmTest(BaseWpOneDbTest):
    expected_params = {
        "name": "wp1_selection_3c4d",
        "language": "eng",
        "context": "wikimedia",
        "periodicity": "manually",
        "tags": ["wikipedia"],
        "enabled": True,
        "notification": {
            "ended": {
                "webhook": [
                    "http://test.server.fake/v1/builders/zim/status?token=hook-token-abc"
                ],
            },
        },
        "config": {
            "warehouse_path": "/wikipedia",
            "image": {"name": "ghcr.io/openzim/mwoffliner", "tag": "latest"},
            "resources": {
                "cpu": 3,
                "memory": 2242586827,
                "disk": 21474836480,
            },
            "platform": "wikimedia",
            "monitor": False,
            "offliner": {
                "offliner_id": "mwoffliner",
                "customZimDescription": "This is the short description",
                "customZimLongDescription": "This is the long description",
                "mwUrl": "https://en.wikipedia.fake/",
                "adminEmail": "contact+wp1@kiwix.org",
                "pageList": "http://test.server.fake/v1/builders/1a-2b-3c-4d/selection/zimfarm/latest.tsv",
                "customZimTitle": "My Builder",
                "customZimName": "MyBuilder-def",
                "optimisationCacheUrl": "https://wasabi.fake/bucket",
                "speed": 10,
            },
        },
        "version": "latest",
        "teams": ["Kiwix"],
    }

    def _insert_builder(self):
        value_dict = attr.asdict(self.builder)
        value_dict["b_current_version"] = 1
        value_dict["b_id"] = b"1a-2b-3c-4d"
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO builders
               (b_id, b_name, b_user_id, b_project, b_params, b_model, b_created_at,
                b_updated_at, b_current_version)
             VALUES
               (%(b_id)s, %(b_name)s, %(b_user_id)s, %(b_project)s, %(b_params)s,
                %(b_model)s, %(b_created_at)s, %(b_updated_at)s, %(b_current_version)s)
          """,
                value_dict,
            )
        self.wp10db.commit()
        return value_dict["b_id"]

    def _insert_selection(self, id_):
        builder_id = self.builder.b_id
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO selections
                (s_id, s_builder_id, s_updated_at, s_content_type,
                 s_version, s_object_key, s_article_count)
              VALUES
                (%s, %s, '20191225044444', 'text/tab-separated-values',
                 1, 'selections/foo/1234/name.tsv', 1000)""",
                (id_, builder_id),
            )
        self.wp10db.commit()

        with self.wp10db.cursor() as cursor:
            cursor.execute("SELECT * FROM selections")
            db_selection = cursor.fetchone()
            self.selection = Selection(**db_selection)

    def _insert_zim_schedule(
        self,
        schedule_id=b"schedule_123",
        builder_id=None,
        rq_job_id=b"rq_job_id_123",
        last_updated_at=b"20191225044444",
        title=None,
        description=None,
        long_description=None,
        remaining_generations=3,
        flavour=None,
    ):
        if builder_id is None:
            builder_id = b"1a-2b-3c-4d"
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO zim_schedules (s_id, s_builder_id, s_rq_job_id, s_remaining_generations, s_last_updated_at, s_title, s_description, s_long_description, s_flavour)
             VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    flavour,
                ),
            )
        self.wp10db.commit()
        return schedule_id

    def setUp(self):
        super().setUp()
        self.builder = Builder(
            b_id=b"1a-2b-3c-4d",
            b_name=b"My Builder",
            b_user_id=1234,
            b_project=b"en.wikipedia.fake",
            b_model=b"wp1.selection.models.simple",
            b_params=b'{"list": ["a", "b", "c"]}',
            b_created_at=b"20191225044444",
            b_updated_at=b"20191225044444",
            b_current_version=1,
        )

        self.builder_2 = Builder(
            b_id=b"1a-2b-3c-4d",
            b_name=b"My Builder",
            b_user_id=1234,
            b_project=b"en.wikipedia.fake",
            b_model=b"wp1.selection.models.simple",
            b_params=b'{"list": ["a", "b", "c"]}',
        )

        self._insert_builder()
        self._insert_selection(b"abc-12345-def")

    def test_get_zimfarm_schedule_name_valid(self):
        builder_id = "123e4567-e89b-12d3-a456-abc123456789"
        result = zimfarm.get_zimfarm_schedule_name(builder_id)
        # Should join last two parts: 'a456-abc123456789' -> 'wp1_selection_a456abc123456789'
        self.assertEqual(result, "wp1_selection_a456abc123456789")

    def test_get_zimfarm_schedule_name_none(self):
        with self.assertRaises(ValueError):
            zimfarm.get_zimfarm_schedule_name(None)

    def test_get_zimfarm_schedule_name_empty(self):
        with self.assertRaises(ValueError):
            zimfarm.get_zimfarm_schedule_name("")

    def test_get_zim_filename_prefix_valid(self):
        # builder_name: 'My Builder' -> safe_name: 'MyBuilder', selection_id_frag: 'def'
        result = zimfarm.get_zim_filename_prefix(self.builder, self.selection)
        self.assertEqual(result, "MyBuilder-def")

    def test_get_zim_filename_prefix_none(self):
        with self.assertRaises(ValueError):
            zimfarm.get_zim_filename_prefix(None, None)

    def test_get_schdedule_create_params(self):
        s3 = MagicMock()
        s3.client.head_object.return_value = {"ContentLength": 20000000}

        with override_settings(
            ZIMFARM_CACHE_URL="https://wasabi.fake/bucket",
            ZIMFARM_TEAMS=["Kiwix"],
        ):
            actual = zimfarm._get_schedule_create_params(
                self.builder,
                self.selection,
                title="My Builder",
                description="This is the short description",
                long_description="This is the long description",
            )

        self.maxDiff = None
        self.assertEqual(self.expected_params, actual)

    def test_get_schedule_create_params_image_in_env(self):
        s3 = MagicMock()
        s3.client.head_object.return_value = {"ContentLength": 20000000}

        expected = self.expected_params.copy()
        expected["config"]["image"] = {
            "name": "ghcr.io/openzim/mwoffliner-advanced",
            "tag": "1.23.45",
        }
        expected["version"] = "1.23.45"

        with override_settings(
            ZIMFARM_CACHE_URL="https://wasabi.fake/bucket",
            ZIMFARM_IMAGE="ghcr.io/openzim/mwoffliner-advanced:1.23.45",
            ZIMFARM_TEAMS=["Kiwix"],
        ):
            actual = zimfarm._get_schedule_create_params(
                self.builder,
                self.selection,
                title="My Builder",
                description="This is the short description",
                long_description="This is the long description",
            )

        self.maxDiff = None
        self.assertEqual(expected, actual)

    def test_get_schedule_create_params_missing_builder(self):
        with self.assertRaises(ValueError):
            zimfarm._get_schedule_create_params(
                None, self.selection, "Tile", "Desc", "Long Desc"
            )

    def test_get_webhook_url(self):
        self.assertEqual(
            "http://test.server.fake/v1/builders/zim/status?token=hook-token-abc",
            zimfarm.get_webhook_url(),
        )

    def test_get_webhook_url_without_hook_token(self):
        for token in (None, ""):
            with self.subTest(token=token), override_settings(ZIMFARM_HOOK_TOKEN=token):
                self.assertIsNone(zimfarm.get_webhook_url())

    def test_task_page_url_without_ui_url(self):
        self.assertEqual(
            "https://fake.farm/v2/tasks/task-id-1234",
            zimfarm.task_page_url("task-id-1234"),
        )

    @override_settings(ZIMFARM_UI_URL="https://farm.example.org")
    def test_task_page_url_with_ui_url(self):
        self.assertEqual(
            "https://farm.example.org/pipeline/task-id-1234",
            zimfarm.task_page_url("task-id-1234"),
        )

    @override_settings(ZIMFARM_UI_URL="https://farm.example.org/")
    def test_task_page_url_with_ui_url_trailing_slash(self):
        self.assertEqual(
            "https://farm.example.org/pipeline/task-id-1234",
            zimfarm.task_page_url("task-id-1234"),
        )

    @override_settings(ZIMFARM_UI_URL="")
    def test_task_page_url_with_empty_ui_url(self):
        self.assertEqual(
            "https://fake.farm/v2/tasks/task-id-1234",
            zimfarm.task_page_url("task-id-1234"),
        )

    @override_settings(
        ZIMFARM_AUTH_MODE="oauth",
        ZIMFARM_OAUTH_CLIENT_ID="test_client_id",
        ZIMFARM_OAUTH_CLIENT_SECRET="test_client_secret",
        ZIMFARM_OAUTH_AUDIENCE_ID="test_audience",
        ZIMFARM_OAUTH_ISSUER="https://oauth.example.com",
    )
    def test_token_provider_init_oauth_valid(self):
        provider = ZimfarmClientTokenProvider()
        provider._validate_creds()

        self.assertIsNone(provider._access_token)
        self.assertIsNone(provider._refresh_token)

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    def test_token_provider_init_local_valid(self):
        provider = ZimfarmClientTokenProvider()
        provider._validate_creds()

        self.assertIsNone(provider._access_token)
        self.assertIsNone(provider._refresh_token)

    @override_settings(
        ZIMFARM_AUTH_MODE="oauth",
        ZIMFARM_OAUTH_CLIENT_ID="test_client_id",
        ZIMFARM_OAUTH_CLIENT_SECRET=None,
        ZIMFARM_OAUTH_AUDIENCE_ID=None,
    )
    def test_token_provider_init_oauth_missing_credentials(self):
        with self.assertRaises(ZimFarmError):
            ZimfarmClientTokenProvider()._validate_creds()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="",
    )
    def test_token_provider_init_local_missing_credentials(self):
        with self.assertRaises(ZimFarmError):
            ZimfarmClientTokenProvider()._validate_creds()

    @override_settings(ZIMFARM_AUTH_MODE="unknown")
    def test_token_provider_init_unknown_auth_mode(self):
        with self.assertRaises(ZimFarmError):
            ZimfarmClientTokenProvider()._validate_creds()

    @override_settings(
        ZIMFARM_AUTH_MODE="oauth",
        ZIMFARM_OAUTH_CLIENT_ID="test_client_id",
        ZIMFARM_OAUTH_CLIENT_SECRET="test_client_secret",
        ZIMFARM_OAUTH_AUDIENCE_ID="test_audience",
        ZIMFARM_OAUTH_ISSUER="https://oauth.example.com",
    )
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.naive_utcnow")
    def test_token_provider_generate_oauth_access_token_success(
        self, mock_naive_utcnow, mock_requests
    ):
        """Test _generate_oauth_access_token successfully generates token"""

        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 0, 0, 0, tzinfo=None
        )
        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "oauth_token_123",
            "expires_in": 3600,
        }
        mock_requests.post.return_value = mock_response

        provider = ZimfarmClientTokenProvider()
        provider._generate_oauth_access_token()

        self.assertEqual(provider._access_token, "oauth_token_123")
        self.assertEqual(provider._expires_at, datetime.datetime(2023, 1, 1, 1, 0, 0))

    @override_settings(
        ZIMFARM_AUTH_MODE="oauth",
        ZIMFARM_OAUTH_CLIENT_ID="test_client_id",
        ZIMFARM_OAUTH_CLIENT_SECRET="test_client_secret",
        ZIMFARM_OAUTH_AUDIENCE_ID="test_audience",
        ZIMFARM_OAUTH_ISSUER="https://oauth.example.com",
    )
    @patch("wp1.zimfarm.requests")
    def test_token_provider_generate_oauth_access_token_http_error(self, mock_requests):
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.post.return_value = mock_response
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()

        with self.assertRaises(ZimFarmError):
            provider._generate_oauth_access_token()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_generate_local_access_token_no_refresh(
        self, mock_get_url, mock_requests
    ):
        mock_get_url.return_value = "https://fake.farm/v2"

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "local_token_123",
            "refresh_token": "refresh_token_123",
            "expires_time": "2023-01-01T12:00:00Z",
        }
        mock_requests.post.return_value = mock_response

        provider = ZimfarmClientTokenProvider()
        provider._generate_local_access_token()

        self.assertEqual(provider._access_token, "local_token_123")
        self.assertEqual(provider._refresh_token, "refresh_token_123")
        self.assertEqual(provider._expires_at, datetime.datetime(2023, 1, 1, 12, 0, 0))

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_generate_local_access_token_with_refresh(
        self, mock_get_url, mock_requests
    ):
        mock_get_url.return_value = "https://fake.farm/v2"

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "new_token_456",
            "refresh_token": "new_refresh_456",
            "expires_time": "2023-01-01T13:00:00Z",
        }
        mock_requests.post.return_value = mock_response

        provider = ZimfarmClientTokenProvider()
        provider._refresh_token = "old_refresh_token"
        provider._generate_local_access_token()

        self.assertEqual(provider._access_token, "new_token_456")
        self.assertEqual(provider._refresh_token, "new_refresh_456")
        mock_requests.post.assert_called_once_with(
            "https://fake.farm/v2/auth/refresh",
            json={"refresh_token": "old_refresh_token"},
            timeout=30,
            headers={"User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>"},
        )

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_generate_local_access_token_http_error(
        self, mock_get_url, mock_requests
    ):
        mock_get_url.return_value = "https://fake.farm/v2"

        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.post.return_value = mock_response
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()

        with self.assertRaises(ZimFarmError):
            provider._generate_local_access_token()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_generate_local_access_token_refresh_401_falls_back(
        self, mock_get_url, mock_requests
    ):
        mock_get_url.return_value = "https://fake.farm/v2"

        refresh_response = MagicMock()
        refresh_response.status_code = 401
        refresh_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        auth_response = MagicMock()
        auth_response.status_code = 200
        auth_response.json.return_value = {
            "access_token": "fresh_token_789",
            "refresh_token": "fresh_refresh_789",
            "expires_time": "2023-01-01T14:00:00Z",
        }
        mock_requests.post.side_effect = [refresh_response, auth_response]
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()
        provider._refresh_token = "expired_refresh_token"
        provider._generate_local_access_token()

        self.assertEqual(provider._access_token, "fresh_token_789")
        self.assertEqual(provider._refresh_token, "fresh_refresh_789")
        self.assertEqual(mock_requests.post.call_count, 2)
        self.assertEqual(
            mock_requests.post.call_args_list[0].args[0],
            "https://fake.farm/v2/auth/refresh",
        )
        self.assertEqual(
            mock_requests.post.call_args_list[1].args[0],
            "https://fake.farm/v2/auth/authorize",
        )

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_generate_local_access_token_refresh_401_authorize_fails(
        self, mock_get_url, mock_requests
    ):
        mock_get_url.return_value = "https://fake.farm/v2"

        refresh_response = MagicMock()
        refresh_response.status_code = 401
        refresh_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        auth_response = MagicMock()
        auth_response.status_code = 401
        auth_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.post.side_effect = [refresh_response, auth_response]
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()
        provider._refresh_token = "expired_refresh_token"

        with self.assertRaises(ZimFarmError):
            provider._generate_local_access_token()

        self.assertIsNone(provider._refresh_token)
        self.assertEqual(mock_requests.post.call_count, 2)

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_generate_local_access_token_refresh_500_no_fallback(
        self, mock_get_url, mock_requests
    ):
        mock_get_url.return_value = "https://fake.farm/v2"

        refresh_response = MagicMock()
        refresh_response.status_code = 500
        refresh_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.post.return_value = refresh_response
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()
        provider._refresh_token = "valid_refresh_token"

        with self.assertRaises(ZimFarmError):
            provider._generate_local_access_token()

        self.assertEqual(provider._refresh_token, "valid_refresh_token")
        mock_requests.post.assert_called_once()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_get_access_token_keeps_redis_on_refresh_401_auth_failure(
        self, mock_get_url, mock_requests, mock_naive_utcnow
    ):
        mock_get_url.return_value = "https://fake.farm/v2"
        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {
            "access_token": "old_token",
            "refresh_token": "expired_refresh",
            "expires_at": "2023-01-01T11:50:00Z",
        }

        refresh_response = MagicMock()
        refresh_response.status_code = 401
        refresh_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        auth_response = MagicMock()
        auth_response.status_code = 500
        auth_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        auth_ok_response = MagicMock()
        auth_ok_response.status_code = 200
        auth_ok_response.json.return_value = {
            "access_token": "new_token",
            "refresh_token": "new_refresh",
            "expires_time": "2023-01-01T13:00:00Z",
        }
        mock_requests.post.side_effect = [
            refresh_response,
            auth_response,
            refresh_response,
            auth_ok_response,
        ]
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()

        with self.assertRaises(ZimFarmError):
            provider.get_access_token(redis)

        # Another worker may have stored a fresh token in the shared hash, so a
        # failed re-authorize must not delete it.
        redis.delete.assert_not_called()
        redis.hset.assert_not_called()

        # The next call re-reads Redis and retries refresh -> authorize.
        self.assertEqual("new_token", provider.get_access_token(redis))
        redis.delete.assert_not_called()
        self.assertEqual(4, mock_requests.post.call_count)
        self.assertEqual(
            "https://fake.farm/v2/auth/authorize",
            mock_requests.post.call_args.args[0],
        )

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_get_access_token_keeps_redis_on_refresh_500(
        self, mock_get_url, mock_requests, mock_naive_utcnow
    ):
        mock_get_url.return_value = "https://fake.farm/v2"
        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {
            "access_token": "old_token",
            "refresh_token": "existing_refresh",
            "expires_at": "2023-01-01T11:50:00Z",
        }

        refresh_response = MagicMock()
        refresh_response.status_code = 500
        refresh_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.post.return_value = refresh_response
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()

        with self.assertRaises(ZimFarmError):
            provider.get_access_token(redis)

        redis.delete.assert_not_called()
        redis.hset.assert_not_called()
        self.assertEqual(provider._refresh_token, "existing_refresh")

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_get_access_token_stores_new_token_after_refresh_401(
        self, mock_get_url, mock_requests, mock_naive_utcnow
    ):
        mock_get_url.return_value = "https://fake.farm/v2"
        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {
            "access_token": "old_token",
            "refresh_token": "consumed_refresh",
            "expires_at": "2023-01-01T11:50:00Z",
        }

        refresh_response = MagicMock()
        refresh_response.status_code = 401
        refresh_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        auth_response = MagicMock()
        auth_response.status_code = 200
        auth_response.json.return_value = {
            "access_token": "fresh_token_789",
            "refresh_token": "fresh_refresh_789",
            "expires_time": "2023-01-01T14:00:00Z",
        }
        mock_requests.post.side_effect = [refresh_response, auth_response]
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        provider = ZimfarmClientTokenProvider()
        token = provider.get_access_token(redis)

        self.assertEqual(token, "fresh_token_789")
        redis.delete.assert_not_called()
        redis.hset.assert_called_once_with(
            "zimfarm.auth",
            mapping={
                "access_token": "fresh_token_789",
                "refresh_token": "fresh_refresh_789",
                "expires_at": "2023-01-01T14:00:00",
            },
        )

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    def test_token_provider_get_access_token_not_expired(self, mock_naive_utcnow):
        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 11, 50, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {
            "access_token": "existing_token",
            "refresh_token": "existing_refresh",
            "expires_at": "2023-01-01T12:00:00Z",
        }

        provider = ZimfarmClientTokenProvider()
        token = provider.get_access_token(redis)

        self.assertEqual(token, "existing_token")
        redis.hset.assert_not_called()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    def test_token_provider_get_access_token_bytes_from_redis(self, mock_naive_utcnow):
        """A real Redis client without decode_responses returns bytes keys/values."""

        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 11, 50, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {
            b"access_token": b"existing_token",
            b"refresh_token": b"existing_refresh",
            b"expires_at": b"2023-01-01T12:00:00Z",
        }

        provider = ZimfarmClientTokenProvider()
        token = provider.get_access_token(redis)

        self.assertEqual(token, "existing_token")
        redis.hset.assert_not_called()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    def test_token_provider_get_access_token_empty_hash_keeps_memory_token(
        self, mock_naive_utcnow
    ):
        """hgetall returns {} for a missing key; the in-memory token survives."""

        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 11, 50, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {}

        provider = ZimfarmClientTokenProvider()
        provider._access_token = "memory_token"
        provider._expires_at = datetime.datetime(2023, 1, 1, 12, 0, 0, tzinfo=None)
        token = provider.get_access_token(redis)

        self.assertEqual(token, "memory_token")
        redis.hset.assert_not_called()

    @override_settings(
        ZIMFARM_AUTH_MODE="oauth",
        ZIMFARM_OAUTH_CLIENT_ID="test_client_id",
        ZIMFARM_OAUTH_CLIENT_SECRET="test_client_secret",
        ZIMFARM_OAUTH_AUDIENCE_ID="test_audience",
        ZIMFARM_OAUTH_ISSUER="https://oauth.example.com",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    @patch("wp1.zimfarm.requests")
    def test_token_provider_get_access_token_expired_oauth(
        self, mock_requests, mock_naive_utcnow
    ):
        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {
            "access_token": "old_token",
            "refresh_token": "",
            "expires_at": "2023-01-01T11:50:00Z",  # Expired
        }

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "new_oauth_token",
            "expires_in": 3600,
        }
        mock_requests.post.return_value = mock_response

        provider = ZimfarmClientTokenProvider()
        token = provider.get_access_token(redis)

        self.assertEqual(token, "new_oauth_token")
        redis.hset.assert_called_once()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_get_access_token_expired_local(
        self, mock_get_url, mock_requests, mock_naive_utcnow
    ):
        """Test get_access_token refreshes token when expired (local mode)"""
        mock_get_url.return_value = "https://fake.farm/v2"

        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = {
            "access_token": "old_token",
            "refresh_token": "old_refresh",
            "expires_at": "2023-01-01T11:50:00Z",  # Expired
        }

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "new_local_token",
            "refresh_token": "new_refresh",
            "expires_time": "2023-01-01T13:00:00Z",
        }
        mock_requests.post.return_value = mock_response

        provider = ZimfarmClientTokenProvider()
        token = provider.get_access_token(redis)

        self.assertEqual(token, "new_local_token")
        redis.hset.assert_called_once()

    @override_settings(
        ZIMFARM_AUTH_MODE="oauth",
        ZIMFARM_OAUTH_CLIENT_ID="test_client_id",
        ZIMFARM_OAUTH_CLIENT_SECRET="test_client_secret",
        ZIMFARM_OAUTH_AUDIENCE_ID="test_audience",
        ZIMFARM_OAUTH_ISSUER="https://oauth.example.com",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    @patch("wp1.zimfarm.requests")
    def test_token_provider_get_access_token_no_redis_data_oauth(
        self, mock_requests, mock_naive_utcnow
    ):
        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = None

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "fresh_oauth_token",
            "expires_in": 3600,
        }
        mock_requests.post.return_value = mock_response

        provider = ZimfarmClientTokenProvider()
        token = provider.get_access_token(redis)

        self.assertEqual(token, "fresh_oauth_token")
        redis.hset.assert_called_once()

    @override_settings(
        ZIMFARM_AUTH_MODE="local",
        ZIMFARM_USER="test_user",
        ZIMFARM_PASSWORD="test_pass",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.get_zimfarm_url")
    def test_token_provider_get_access_token_no_redis_data_local(
        self, mock_get_url, mock_requests, mock_naive_utcnow
    ):
        mock_get_url.return_value = "https://fake.farm/v2"

        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = None

        mock_response = MagicMock()
        mock_response.json.return_value = {
            "access_token": "fresh_local_token",
            "refresh_token": "fresh_refresh",
            "expires_time": "2023-01-01T13:00:00Z",
        }
        mock_requests.post.return_value = mock_response

        provider = ZimfarmClientTokenProvider()
        token = provider.get_access_token(redis)

        self.assertEqual(token, "fresh_local_token")
        redis.hset.assert_called_once()

    @override_settings(
        ZIMFARM_AUTH_MODE="oauth",
        ZIMFARM_OAUTH_CLIENT_ID="test_client_id",
        ZIMFARM_OAUTH_CLIENT_SECRET="test_client_secret",
        ZIMFARM_OAUTH_AUDIENCE_ID="test_audience",
        ZIMFARM_OAUTH_ISSUER="https://oauth.example.com",
    )
    @patch("wp1.zimfarm.naive_utcnow")
    def test_token_provider_get_access_token_stores_in_redis(self, mock_naive_utcnow):
        mock_naive_utcnow.return_value = datetime.datetime(
            2023, 1, 1, 12, 0, 0, tzinfo=None
        )

        redis = MagicMock()
        redis.hgetall.return_value = None

        with patch("wp1.zimfarm.requests") as mock_requests:
            mock_response = MagicMock()
            mock_response.json.return_value = {
                "access_token": "token_to_store",
                "expires_in": 3600,
            }
            mock_requests.post.return_value = mock_response

            provider = ZimfarmClientTokenProvider()
            provider.get_access_token(redis)

            redis.hset.assert_called_once()
            call_args = redis.hset.call_args
            self.assertEqual(call_args[0][0], "zimfarm.auth")
            self.assertIn("access_token", call_args[1]["mapping"])
            self.assertEqual(call_args[1]["mapping"]["access_token"], "token_to_store")

    def test_token_provider_invalidate(self):
        redis = MagicMock()
        provider = ZimfarmClientTokenProvider()
        provider._access_token = "old_token"
        provider._refresh_token = "old_refresh"
        provider._expires_at = datetime.datetime(2099, 1, 1)

        provider.invalidate(redis)

        redis.delete.assert_called_once_with("zimfarm.auth")
        self.assertIsNone(provider._access_token)
        self.assertIsNone(provider._refresh_token)
        self.assertEqual(datetime.datetime(1970, 1, 1), provider._expires_at)

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests")
    def test_zimfarm_request_retries_once_on_401(
        self, mock_requests, mock_token_provider
    ):
        mock_token_provider.get_access_token.side_effect = ["old-token", "new-token"]
        response_401 = MagicMock()
        response_401.status_code = 401
        response_200 = MagicMock()
        response_200.status_code = 200
        mock_requests.post.side_effect = [response_401, response_200]
        redis = MagicMock()

        r = zimfarm._zimfarm_request(
            redis, "post", "https://fake.farm/v2/recipes", json={"a": 1}
        )

        self.assertIs(response_200, r)
        mock_token_provider.invalidate.assert_called_once_with(redis)
        self.assertEqual(2, mock_requests.post.call_count)
        self.assertEqual(
            "Bearer new-token",
            mock_requests.post.call_args.kwargs["headers"]["Authorization"],
        )
        self.assertEqual({"a": 1}, mock_requests.post.call_args.kwargs["json"])

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests")
    def test_zimfarm_request_no_retry_when_not_401(
        self, mock_requests, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "token"
        response_403 = MagicMock()
        response_403.status_code = 403
        mock_requests.get.return_value = response_403

        r = zimfarm._zimfarm_request(MagicMock(), "get", "https://fake.farm/v2/x")

        self.assertIs(response_403, r)
        mock_token_provider.invalidate.assert_not_called()
        mock_requests.get.assert_called_once()

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests")
    def test_zimfarm_request_retries_only_once(
        self, mock_requests, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "token"
        response_401 = MagicMock()
        response_401.status_code = 401
        mock_requests.delete.return_value = response_401

        r = zimfarm._zimfarm_request(MagicMock(), "delete", "https://fake.farm/v2/x")

        self.assertIs(response_401, r)
        mock_token_provider.invalidate.assert_called_once()
        self.assertEqual(2, mock_requests.delete.call_count)

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_missing_token(self, mock_token_provider):
        redis = MagicMock()
        mock_token_provider.get_access_token.side_effect = ZimFarmError(
            "Failed to generate access token."
        )

        with self.assertRaises(ZimFarmError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "a",
                "b",
                None,
                None,
            )

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_missing_builder(
        self, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        with self.assertRaises(ObjectNotFoundError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                None,
                "a",
                "b",
                None,
                None,
            )

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    def test_create_or_update_zimfarm_schedule_creates(
        self, get_params_mock, mock_token_provider, mock_requests
    ):
        """Test creating a new schedule when no existing schedule is found"""
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"
        mock_response = MagicMock()
        mock_response.json.return_value = {"requested": ["9876"]}
        mock_requests.post.side_effect = (MagicMock(), mock_response)

        long_desc = "This is a long description for the ZIM file."
        zimfarm.create_or_update_zimfarm_schedule(
            redis,
            self.wp10db,
            self.builder,
            "Test Title",
            "Test Description",
            long_desc,
            None,
        )

        mock_requests.post.assert_called_once_with(
            "https://fake.farm/v2/recipes",
            headers={
                "Authorization": "Bearer abcdef",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
            json={"name": "bar"},
        )
        # Actually check that the schedule was created in the DB
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM zim_schedules WHERE s_title = %s", (b"Test Title",)
            )
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(b"Test Title", result["s_title"])
            self.assertEqual(b"Test Description", result["s_description"])
            self.assertEqual(long_desc.encode("utf-8"), result["s_long_description"])

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_update_params")
    @patch("wp1.zimfarm.zimfarm_schedule_exists", return_value=True)
    def test_create_or_update_zimfarm_schedule_updates(
        self,
        zimfarm_schedule_exists,
        get_params_mock,
        mock_token_provider,
        mock_requests,
    ):
        """Test that an existing schedule is updated and persisted in the DB."""
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"
        # Insert an existing schedule
        schedule_id = self._insert_zim_schedule(
            schedule_id=b"existing-123",
            builder_id=self.builder.b_id,
            title=b"Old Title",
            description=b"Old Description",
            long_description=b"Old Long Description",
            remaining_generations=None,
        )

        mock_response = MagicMock()
        mock_response.json.return_value = {"requested": ["9876"]}
        mock_requests.patch.side_effect = (MagicMock(),)
        mock_requests.post.side_effect = (mock_response,)

        # Call the function
        zimfarm.create_or_update_zimfarm_schedule(
            redis,
            self.wp10db,
            self.builder,
            "New Title",
            "New Description",
            "New Long Description",
            None,
        )
        get_params_mock.assert_called_once()

        # Actually check that the schedule was updated in the DB
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM zim_schedules WHERE s_id = %s", (schedule_id,)
            )
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(b"New Title", result["s_title"])
            self.assertEqual(b"New Description", result["s_description"])
            self.assertEqual(b"New Long Description", result["s_long_description"])
            self.assertIsNone(result["s_remaining_generations"])

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    @patch("wp1.zimfarm._get_schedule_update_params")
    def test_create_or_update_zimfarm_schedule_adopts_orphaned_recipe(
        self,
        get_update_params_mock,
        get_create_params_mock,
        mock_token_provider,
        mock_requests,
    ):
        """A 409 on recipe creation adopts the existing recipe via PATCH."""
        redis = MagicMock()
        get_create_params_mock.return_value = {"name": "foo"}
        get_update_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"
        post_response = MagicMock()
        post_response.status_code = 409
        mock_requests.post.return_value = post_response
        mock_requests.patch.return_value = MagicMock()

        zimfarm.create_or_update_zimfarm_schedule(
            redis,
            self.wp10db,
            self.builder,
            "Test Title",
            "Test Description",
            None,
            None,
        )

        expected_headers = {
            "Authorization": "Bearer abcdef",
            "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
        }
        mock_requests.post.assert_called_once_with(
            "https://fake.farm/v2/recipes",
            headers=expected_headers,
            json={"name": "foo"},
        )
        mock_requests.patch.assert_called_once_with(
            "https://fake.farm/v2/recipes/wp1_selection_3c4d",
            headers=expected_headers,
            json={"name": "bar"},
        )
        # The adopted recipe gets a local schedule row.
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM zim_schedules WHERE s_title = %s", (b"Test Title",)
            )
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(self.builder.b_id, result["s_builder_id"])

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    def test_create_or_update_zimfarm_schedule_adopt_patch_fails(
        self, get_params_mock, mock_token_provider, mock_requests
    ):
        """If the adopting PATCH fails, the error propagates and no row is inserted."""
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError
        post_response = MagicMock()
        post_response.status_code = 409
        mock_requests.post.return_value = post_response
        patch_response = MagicMock()
        patch_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.patch.return_value = patch_response

        with self.assertRaises(ZimFarmError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Test Description",
                None,
                None,
            )

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM zim_schedules WHERE s_title = %s", (b"Test Title",)
            )
            self.assertIsNone(cursor.fetchone())

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    def test_create_or_update_zimfarm_schedule_http_error(
        self, get_params_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"
        create_schedule_response = MagicMock()
        create_schedule_response.raise_for_status.side_effect = (
            requests.exceptions.HTTPError
        )
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError
        mock_requests.post.return_value = create_schedule_response

        with self.assertRaises(ZimFarmError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Test Description",
                None,
                None,
            )

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_too_long_title(
        self, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        wrong_title = "a" * (ZIM_TITLE_MAX_LENGTH + 1)
        with self.assertRaises(InvalidZimTitleError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                wrong_title,
                "Test Description",
                None,
                None,
            )

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_too_long_description(
        self, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        too_long_description = "z" * (ZIM_DESCRIPTION_MAX_LENGTH + 1)
        with self.assertRaises(InvalidZimDescriptionError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                too_long_description,
                None,
                None,
            )

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_too_long_long_description(
        self, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        too_long_long_description = "z" * (ZIM_LONG_DESCRIPTION_MAX_LENGTH + 1)
        with self.assertRaises(InvalidZimLongDescriptionError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Test Description",
                too_long_long_description,
                None,
            )

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_too_short_long_description(
        self, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        with self.assertRaises(InvalidZimLongDescriptionError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Test Description",
                "z",
                None,
            )

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    def test_create_or_update_zimfarm_schedule_create_empty_long_desc_ok(
        self, get_params_mock, mock_token_provider, mock_requests
    ):
        """Test creating a new schedule when no existing schedule is found"""
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"

        zimfarm.create_or_update_zimfarm_schedule(
            redis,
            self.wp10db,
            self.builder,
            "Test Title",
            "Test Description",
            "",
            None,
        )

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM zim_schedules WHERE s_title = %s", (b"Test Title",)
            )
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(b"Test Title", result["s_title"])
            self.assertEqual(b"Test Description", result["s_description"])
            self.assertEqual(None, result["s_long_description"])

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    def test_create_or_update_zimfarm_schedule_create_missing_long_desc_ok(
        self, get_params_mock, mock_token_provider, mock_requests
    ):
        """Test creating a new schedule when no existing schedule is found"""
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"

        zimfarm.create_or_update_zimfarm_schedule(
            redis,
            self.wp10db,
            self.builder,
            "Test Title",
            "Test Description",
            None,
            None,
        )

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM zim_schedules WHERE s_title = %s", (b"Test Title",)
            )
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(b"Test Title", result["s_title"])
            self.assertEqual(b"Test Description", result["s_description"])
            self.assertEqual(None, result["s_long_description"])

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_equal_descriptions(
        self, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        with self.assertRaises(InvalidZimLongDescriptionError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Same description",
                "Same description",
                None,
            )

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.logic.builder.latest_selection_for")
    def test_create_or_update_zimfarm_schedule_too_many_articles(
        self, mock_latest_selection, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        mock_selection = MagicMock(s_status=b"OK", s_object_key=b"selection.tsv")
        mock_selection.s_article_count = 60000  # Above MAX_ZIMFARM_ARTICLE_COUNT
        mock_latest_selection.return_value = mock_selection

        with self.assertRaises(ZimFarmTooManyArticlesError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Test Description",
                None,
                None,
            )

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.logic.builder.latest_selection_for")
    def test_create_or_update_zimfarm_schedule_none_article_count(
        self, mock_latest_selection, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        mock_selection = MagicMock(s_status=b"OK", s_object_key=b"selection.tsv")
        mock_selection.s_article_count = None
        mock_latest_selection.return_value = mock_selection

        with self.assertRaises(ZimFarmTooManyArticlesError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Test Description",
                None,
                None,
            )

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    def test_create_or_update_zimfarm_schedule_valid_graphemes(
        self, get_params_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"
        mock_response = MagicMock()
        mock_response.json.return_value = {"requested": ["9876"]}
        mock_requests.post.side_effect = (MagicMock(), mock_response, MagicMock())

        valid_title = "में" * (ZIM_TITLE_MAX_LENGTH)
        zimfarm.create_or_update_zimfarm_schedule(
            redis,
            self.wp10db,
            self.builder,
            valid_title,
            "Test Description",
            None,
            None,
        )
        mock_requests.post.assert_called_once()

    @patch("wp1.logic.builder.latest_selection_for", return_value=None)
    @patch("wp1.zimfarm._zimfarm_request")
    def test_request_zimfarm_task_before_selection_is_ready(
        self, mock_request, mock_selection
    ):
        with self.assertRaises(ZimFarmSelectionNotReadyError):
            zimfarm.request_zimfarm_task(MagicMock(), self.wp10db, self.builder)
        mock_request.assert_not_called()

    @patch("wp1.zimfarm.token_provider")
    def test_request_zimfarm_task_missing_token(self, mock_token_provider):
        redis = MagicMock()
        mock_token_provider.get_access_token.side_effect = ZimFarmError(
            "Failed to generate access token."
        )

        with self.assertRaises(ZimFarmError):
            zimfarm.request_zimfarm_task(redis, self.wp10db, self.builder)

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.get_zimfarm_schedule_name")
    def test_request_zimfarm_task(
        self, get_zimfarm_schedule_name_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_zimfarm_schedule_name_mock.return_value = "bar"
        mock_token_provider.get_access_token.return_value = "abcdef"
        mock_response = MagicMock()
        mock_response.json.return_value = {"requested": ["9876"]}
        mock_requests.post.return_value = mock_response

        actual = zimfarm.request_zimfarm_task(redis, self.wp10db, self.builder)

        self.assertEqual("9876", actual)

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    def test_request_zimfarm_task_missing_builder(
        self, mock_token_provider, mock_requests
    ):
        redis = MagicMock()

        with self.assertRaises(ObjectNotFoundError):
            zimfarm.request_zimfarm_task(redis, self.wp10db, None)

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.get_zimfarm_schedule_name")
    def test_request_zimfarm_task_post_requests(
        self, get_zimfarm_schedule_name_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_zimfarm_schedule_name_mock.return_value = "bar"
        mock_token_provider.get_access_token.return_value = "abcdef"
        mock_response = MagicMock()
        mock_response.json.return_value = {"requested": ["9876"]}
        mock_requests.post.side_effect = (MagicMock(), mock_response)

        zimfarm.request_zimfarm_task(redis, self.wp10db, self.builder)

        mock_requests.post.assert_called_once_with(
            "https://fake.farm/v2/requested-tasks",
            headers={
                "Authorization": "Bearer abcdef",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
            json={"recipe_names": ["bar"]},
        )

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.get_zimfarm_schedule_name")
    def test_request_zimfarm_task_missing_task_id(
        self, get_zimfarm_schedule_name_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_zimfarm_schedule_name_mock.return_value = "bar"
        mock_response = MagicMock()
        mock_response.json.return_value = {"requested": []}
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError
        mock_requests.post.return_value = mock_response

        with self.assertRaises(ZimFarmError):
            zimfarm.request_zimfarm_task(redis, self.wp10db, self.builder)

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.get_zimfarm_schedule_name")
    def test_request_zimfarm_task_missing_article_count(
        self, get_zimfarm_schedule_name_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_zimfarm_schedule_name_mock.return_value = "bar"

        with self.wp10db.cursor() as cursor:
            cursor.execute("UPDATE selections SET s_article_count = NULL")
        self.wp10db.commit()

        with self.assertRaises(ZimFarmTooManyArticlesError):
            zimfarm.request_zimfarm_task(redis, self.wp10db, self.builder)

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.get_zimfarm_schedule_name")
    def test_request_zimfarm_task_too_many_articles(
        self, get_zimfarm_schedule_name_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_zimfarm_schedule_name_mock.return_value = "bar"

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "UPDATE selections SET s_article_count = %s",
                zimfarm.MAX_ZIMFARM_ARTICLE_COUNT + 100,
            )
        self.wp10db.commit()

        with self.assertRaises(ZimFarmTooManyArticlesError):
            zimfarm.request_zimfarm_task(redis, self.wp10db, self.builder)

    @patch("wp1.zimfarm.requests.get")
    def test_zim_file_url_for_task_id(self, patched_get):
        resp = MagicMock()
        resp.json.return_value = {
            "config": {"warehouse_path": "/wikipedia"},
            "files": {"foo.zim": {"name": "foo.zim"}},
        }
        patched_get.return_value = resp
        actual = zimfarm.zim_file_url_for_task_id("foo-bar")
        self.assertEqual(
            "https://fake.wasabisys.com/org-kiwix-zimit/wikipedia/foo.zim", actual
        )

    @patch("wp1.zimfarm.requests.get")
    def test_zim_file_url_for_task_id_non_200(self, patched_get):
        resp = MagicMock()
        resp.raise_for_status.side_effect = requests.exceptions.HTTPError
        patched_get.return_value = resp
        actual = zimfarm.zim_file_url_for_task_id("foo-bar")
        self.assertIsNone(actual)

    @patch("wp1.zimfarm.requests.get")
    def test_zim_file_url_for_task_id_missing_name(self, patched_get):
        resp = MagicMock()
        resp.json.return_value = {
            "config": {"warehouse_path": "/wikipedia"},
            "files": {"foo.zim": {}},
        }
        patched_get.return_value = resp
        with self.assertRaises(ZimFarmError):
            zimfarm.zim_file_url_for_task_id("foo-bar")

    @patch("wp1.zimfarm.requests.get")
    def test_zim_file_url_for_task_id_missing_warehouse_path(self, patched_get):
        resp = MagicMock()
        resp.json.return_value = {
            "config": {},
            "files": {"foo.zim": {"name": "foo.zim"}},
        }
        patched_get.return_value = resp
        with self.assertRaises(ZimFarmError):
            zimfarm.zim_file_url_for_task_id("foo-bar")

    @patch("wp1.zimfarm.requests.get")
    @override_settings(ZIMFARM_S3_URL=None)
    def test_zim_file_url_for_task_id_missing_s3_url(self, patched_get):
        resp = MagicMock()
        resp.json.return_value = {
            "config": {"warehouse_path": "/wikipedia"},
            "files": {"foo.zim": {"name": "foo.zim"}},
        }
        patched_get.return_value = resp
        with self.assertRaises(ZimFarmError):
            zimfarm.zim_file_url_for_task_id("foo-bar")

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests.delete")
    def test_cancel_zim_by_task_id(self, patched_delete, mock_token_provider):
        mock_token_provider.get_access_token.return_value = "foo-token"
        redis = MagicMock()

        zimfarm.cancel_zim_by_task_id(redis, "task-abc-123")
        patched_delete.assert_called_once_with(
            "https://fake.farm/v2/requested-tasks/task-abc-123",
            headers={
                "Authorization": "Bearer foo-token",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
        )

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests.delete")
    @patch("wp1.zimfarm.requests.post")
    def test_cancel_zim_by_task_id_first_delete_404(
        self, patched_post, patched_delete, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "foo-token"
        redis = MagicMock()
        response_404 = MagicMock()
        response_404.status_code = 404
        response_404.raise_for_status.side_effect = requests.exceptions.HTTPError
        patched_delete.return_value = response_404

        zimfarm.cancel_zim_by_task_id(redis, "task-abc-123")
        patched_delete.assert_any_call(
            "https://fake.farm/v2/requested-tasks/task-abc-123",
            headers={
                "Authorization": "Bearer foo-token",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
        )
        patched_post.assert_any_call(
            "https://fake.farm/v2/tasks/task-abc-123/cancel",
            headers={
                "Authorization": "Bearer foo-token",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
        )

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests.delete")
    @patch("wp1.zimfarm.requests.post")
    def test_cancel_zim_by_task_id_first_delete_other_error(
        self, patched_post, patched_delete, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "foo-token"
        redis = MagicMock()
        response_500 = MagicMock()
        response_500.status_code = 500
        response_500.raise_for_status.side_effect = requests.exceptions.HTTPError
        patched_delete.return_value = response_500

        with self.assertRaises(ZimFarmError):
            zimfarm.cancel_zim_by_task_id(redis, "task-abc-123")

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests.delete")
    @patch("wp1.zimfarm.requests.post")
    def test_cancel_zim_by_task_id_second_delete_error(
        self, patched_post, patched_delete, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "foo-token"
        redis = MagicMock()
        response_404 = MagicMock()
        response_404.status_code = 404
        response_404.raise_for_status.side_effect = requests.exceptions.HTTPError
        patched_delete.return_value = response_404
        second_response = MagicMock()
        second_response.status_code = 404
        second_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        patched_post.return_value = second_response

        with self.assertRaises(ZimFarmError):
            zimfarm.cancel_zim_by_task_id(redis, "task-abc-123")
        patched_post.return_value = second_response

        with self.assertRaises(ZimFarmError):
            zimfarm.cancel_zim_by_task_id(redis, "task-abc-123")

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests")
    def test_zimfarm_schedule_exists_true(self, mock_requests, mock_token_provider):
        """Test zimfarm_schedule_exists returns True when schedule exists (200 status)"""
        mock_token_provider.get_access_token.return_value = "test-token"
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_requests.get.return_value = mock_response

        redis = MagicMock()
        builder_id = "1a-2b-3c-4d"

        result = zimfarm.zimfarm_schedule_exists(redis, builder_id)

        self.assertTrue(result)
        mock_requests.get.assert_called_once_with(
            "https://fake.farm/v2/recipes/wp1_selection_3c4d",
            headers={
                "Authorization": "Bearer test-token",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
        )

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests")
    def test_zimfarm_schedule_exists_false(self, mock_requests, mock_token_provider):
        """Test zimfarm_schedule_exists returns False when schedule doesn't exist (404 status)"""
        mock_token_provider.get_access_token.return_value = "test-token"
        mock_response = MagicMock()
        mock_response.status_code = 404
        mock_requests.get.return_value = mock_response

        redis = MagicMock()
        builder_id = "1a-2b-3c-4d"

        result = zimfarm.zimfarm_schedule_exists(redis, builder_id)

        self.assertFalse(result)

    @patch("wp1.zimfarm.token_provider")
    def test_zimfarm_schedule_exists_no_token(self, mock_token_provider):
        """Test zimfarm_schedule_exists raises error when token is None"""
        mock_token_provider.get_access_token.side_effect = ZimFarmError(
            "Failed to generate access token."
        )

        redis = MagicMock()
        builder_id = "1a-2b-3c-4d"

        with self.assertRaises(ZimFarmError):
            zimfarm.zimfarm_schedule_exists(redis, builder_id)

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests")
    def test_zimfarm_schedule_exists_http_error(
        self, mock_requests, mock_token_provider
    ):
        """Test zimfarm_schedule_exists raises error when HTTP request fails"""
        mock_token_provider.get_access_token.return_value = "test-token"
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError
        mock_requests.get.return_value = mock_response
        mock_requests.exceptions.HTTPError = requests.exceptions.HTTPError

        redis = MagicMock()
        builder_id = "1a-2b-3c-4d"

        with self.assertRaises(ZimFarmError):
            zimfarm.zimfarm_schedule_exists(redis, builder_id)

    def test_find_existing_schedule_in_db_with_scheduled_repetitions(self):
        """Test finding existing manual schedule when scheduled_repetitions is set."""

        manual_schedule_id = self._insert_zim_schedule(
            schedule_id=b"manual_schedule_123",
            builder_id=self.builder.b_id,
            remaining_generations=None,
        )
        self._insert_zim_schedule(
            schedule_id=b"auto_schedule_456",
            builder_id=self.builder.b_id,
            remaining_generations=5,
        )

        result = zimfarm.find_existing_schedule_in_db(self.wp10db, self.builder.b_id)

        self.assertIsNotNone(result)
        self.assertEqual(manual_schedule_id, result.s_id)
        self.assertEqual(None, result.s_remaining_generations)

    def test_find_existing_schedule_in_db_without_scheduled_repetitions(self):
        """Test finding existing schedule with 0 remaining generations when scheduled_repetitions is None."""

        zero_schedule_id = self._insert_zim_schedule(
            schedule_id=b"zero_schedule_123",
            builder_id=self.builder.b_id,
            remaining_generations=0,
        )
        self._insert_zim_schedule(
            schedule_id=b"active_schedule_456",
            builder_id=self.builder.b_id,
            remaining_generations=5,
        )

        result = zimfarm.find_existing_schedule_in_db(self.wp10db, self.builder.b_id)

        self.assertIsNotNone(result)
        self.assertEqual(zero_schedule_id, result.s_id)
        self.assertEqual(0, result.s_remaining_generations)

    def test_find_existing_schedule_in_db_no_matching_schedule(self):
        """Test when no matching schedule exists."""

        self._insert_zim_schedule(
            schedule_id=b"active_schedule_456",
            builder_id=self.builder.b_id,
            remaining_generations=5,
        )

        result = zimfarm.find_existing_schedule_in_db(self.wp10db, self.builder.b_id)
        self.assertIsNone(result)

    def test_find_existing_schedule_in_db_no_schedules(self):
        """Test when no schedules exist for the builder."""

        result = zimfarm.find_existing_schedule_in_db(self.wp10db, self.builder.b_id)
        self.assertIsNone(result)

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests.delete")
    def test_delete_zimfarm_schedule_by_builder_id_success(
        self, patched_delete, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "foo-token"
        redis = MagicMock()
        response = MagicMock()
        response.status_code = 204
        response.raise_for_status.return_value = None
        patched_delete.return_value = response

        # Should not raise any exception
        zimfarm.delete_zimfarm_schedule_by_builder_id(redis, "1a-2b-3c-4d")

        patched_delete.assert_called_once_with(
            "https://fake.farm/v2/recipes/wp1_selection_3c4d",
            headers={
                "Authorization": "Bearer foo-token",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
        )

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests.delete")
    def test_delete_zimfarm_schedule_by_builder_id_not_found(
        self, patched_delete, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "foo-token"
        redis = MagicMock()
        response = MagicMock()
        response.status_code = 404
        response.raise_for_status.side_effect = requests.exceptions.HTTPError
        patched_delete.return_value = response

        # Should not raise any exception for 404 (already deleted)
        zimfarm.delete_zimfarm_schedule_by_builder_id(redis, "1a-2b-3c-4d")

        patched_delete.assert_called_once_with(
            "https://fake.farm/v2/recipes/wp1_selection_3c4d",
            headers={
                "Authorization": "Bearer foo-token",
                "User-Agent": "WP 1.0 bot 1.0.0/Audiodude <audiodude@gmail.com>",
            },
        )

    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm.requests.delete")
    def test_delete_zimfarm_schedule_by_builder_id_error(
        self, patched_delete, mock_token_provider
    ):
        mock_token_provider.get_access_token.return_value = "foo-token"
        redis = MagicMock()
        response = MagicMock()
        response.status_code = 500
        response.raise_for_status.side_effect = requests.exceptions.HTTPError
        patched_delete.return_value = response

        with self.assertRaises(ZimFarmError):
            zimfarm.delete_zimfarm_schedule_by_builder_id(redis, "1a-2b-3c-4d")

    @patch("wp1.zimfarm.token_provider")
    def test_delete_zimfarm_schedule_by_builder_id_no_token(self, mock_token_provider):
        mock_token_provider.get_access_token.side_effect = ZimFarmError(
            "Failed to generate access token."
        )
        redis = MagicMock()

        with self.assertRaises(ZimFarmError):
            zimfarm.delete_zimfarm_schedule_by_builder_id(redis, "1a-2b-3c-4d")

    def test_validate_flavour_none(self):
        zimfarm.validate_flavour(None)

    def test_validate_flavour_empty_string(self):
        zimfarm.validate_flavour("")

    def test_validate_flavour_valid_nopic(self):
        zimfarm.validate_flavour("nopic")

    def test_validate_flavour_valid_mini(self):
        zimfarm.validate_flavour("mini")

    def test_validate_flavour_valid_maxi(self):
        zimfarm.validate_flavour("maxi")

    def test_validate_flavour_invalid(self):
        with self.assertRaises(InvalidZimFlavourError):
            zimfarm.validate_flavour("innvalid_flavour")

    @override_settings(ZIMFARM_CACHE_URL="https://wasabi.fake/bucket")
    def test_get_params_with_flavour_nopic(self):
        actual = zimfarm._get_schedule_create_params(
            self.builder,
            self.selection,
            title="My Builder",
            description="short description",
            long_description="longgggggggg description",
            flavour="nopic",
        )

        self.assertEqual(["nopic:nopic"], actual["config"]["offliner"]["format"])

    @override_settings(ZIMFARM_CACHE_URL="https://wasabi.fake/bucket")
    def test_get_params_with_flavour_mini(self):
        actual = zimfarm._get_schedule_create_params(
            self.builder,
            self.selection,
            title="My Builder",
            description="short description",
            long_description="longgggggggg description",
            flavour="mini",
        )

        self.assertEqual(["nodet,nopic:mini"], actual["config"]["offliner"]["format"])

    @override_settings(ZIMFARM_CACHE_URL="https://wasabi.fake/bucket")
    def test_get_params_with_flavour_maxi(self):
        actual = zimfarm._get_schedule_create_params(
            self.builder,
            self.selection,
            title="My Builder",
            description="short description",
            long_description="longgggggggg description",
            flavour="maxi",
        )

        self.assertEqual(["novid:maxi"], actual["config"]["offliner"]["format"])

    @override_settings(ZIMFARM_CACHE_URL="https://wasabi.fake/bucket")
    def test_get_params_without_flavour_no_format(self):
        actual = zimfarm._get_schedule_create_params(
            self.builder,
            self.selection,
            title="My Builder",
            description="short description",
            long_description="longgggggggg description",
        )

        self.assertNotIn("format", actual["config"]["offliner"])

    @patch("wp1.zimfarm.requests")
    @patch("wp1.zimfarm.token_provider")
    @patch("wp1.zimfarm._get_schedule_create_params")
    def test_create_or_update_zimfarm_schedule_with_flavour(
        self, get_params_mock, mock_token_provider, mock_requests
    ):
        redis = MagicMock()
        get_params_mock.return_value = {"name": "bar"}
        mock_token_provider.get_access_token.return_value = "abcdef"
        mock_response = MagicMock()
        mock_response.json.return_value = {"requested": ["9876"]}
        mock_requests.post.side_effect = (MagicMock(), mock_response)

        zimfarm.create_or_update_zimfarm_schedule(
            redis,
            self.wp10db,
            self.builder,
            "Test Title",
            "Test Description",
            None,
            "nopic",
        )

        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM zim_schedules WHERE s_title = %s", (b"Test Title",)
            )
            result = cursor.fetchone()
            self.assertIsNotNone(result)
            self.assertEqual(b"nopic", result["s_flavour"])

    @patch("wp1.zimfarm.token_provider")
    def test_create_or_update_zimfarm_schedule_invalid_flavour(
        self, mock_token_provider
    ):
        redis = MagicMock()
        mock_token_provider.get_access_token.return_value = "test-token"

        with self.assertRaises(InvalidZimFlavourError):
            zimfarm.create_or_update_zimfarm_schedule(
                redis,
                self.wp10db,
                self.builder,
                "Test Title",
                "Test Description",
                None,
                "invalid_flavour",
            )
