import logging
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import regex
import requests
from requests.auth import HTTPBasicAuth

import wp1.logic.builder as logic_builder
import wp1.logic.selection as logic_selection
import wp1.logic.zim_schedules as logic_zim_schedules
from wp1 import constants
from wp1.constants import WP1_USER_AGENT
from wp1.config import get_settings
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
from wp1.logic import util
from wp1.models.wp10.builder import Builder
from wp1.models.wp10.selection import Selection
from wp1.models.wp10.zim_schedule import ZimSchedule
from wp1.timestamp import naive_utcnow

REDIS_AUTH_KEY = "zimfarm.auth"

# Timeout in seconds for requests to the Zimfarm API.
REQUESTS_TIMEOUT = 30

# Renew the Zimfarm access token when it is within this many seconds of
# expiring.
TOKEN_RENEWAL_WINDOW = 300

# ZIM metadata limits as per https://wiki.openzim.org/wiki/Metadata
ZIM_TITLE_MAX_LENGTH = 30
ZIM_DESCRIPTION_MAX_LENGTH = 80
ZIM_LONG_DESCRIPTION_MAX_LENGTH = 4000

logger = logging.getLogger(__name__)

# The maximum number of articles that a Selection can contain if the user
# wishes to create a ZIM file for it. For Selections with more than this
# number, we perform validation in the frontend, as well as the API layer.
MAX_ZIMFARM_ARTICLE_COUNT = 50_000

ALLOWED_FLAVOURS = {
    "mini": "nodet,nopic:mini",
    "nopic": "nopic:nopic",
    "maxi": "novid:maxi",
}


def validate_flavour(flavour):
    if not flavour:
        return  # none or empty string means default (full content)
    if flavour not in ALLOWED_FLAVOURS:
        allowed = ", ".join(sorted(ALLOWED_FLAVOURS.keys()))
        raise InvalidZimFlavourError(
            f"Invalid ZIM flavour: '{flavour}'. Allowed values: {allowed}"
        )


def store_zimfarm_token(redis, data):
    redis.hset(REDIS_AUTH_KEY, mapping=data)


class ZimfarmClientTokenProvider:
    """Client to generate access tokens to authenticate with Zimfarm API"""

    def __init__(self):
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._expires_at: datetime = datetime.fromtimestamp(0, UTC).replace(tzinfo=None)

    @property
    def _settings(self):
        return get_settings()

    def _validate_creds(self):
        settings = self._settings
        if settings.ZIMFARM_AUTH_MODE == "local":
            if not (settings.ZIMFARM_USER and settings.ZIMFARM_PASSWORD):
                raise ZimFarmError(
                    "ZIMFARM_USER and ZIMFARM_PASSWORD must be set "
                    "when ZIMFARM_AUTH_MODE is 'local'"
                )
        elif settings.ZIMFARM_AUTH_MODE == "oauth":
            if not (
                settings.ZIMFARM_OAUTH_ISSUER
                and settings.ZIMFARM_OAUTH_CLIENT_ID
                and settings.ZIMFARM_OAUTH_CLIENT_SECRET
                and settings.ZIMFARM_OAUTH_AUDIENCE_ID
            ):
                raise ZimFarmError(
                    "ZIMFARM_OAUTH_CLIENT_SECRET, ZIMFARM_OAUTH_CLIENT_ID and "
                    "ZIMFARM_OAUTH_AUDIENCE_ID must be set "
                    "when ZIMFARM_AUTH_MODE is 'oauth'"
                )
        else:
            raise ZimFarmError(
                f"Unknown auth mode {settings.ZIMFARM_AUTH_MODE}. "
                "Allowed values are 'local' and 'oauth'."
            )

    def _generate_oauth_access_token(self) -> None:
        """Generate oauth access token and update expires_at."""

        settings = self._settings
        logger.debug(
            "Requesting auth token from %s with oauth credentials",
            settings.ZIMFARM_OAUTH_ISSUER,
        )
        response = requests.post(
            f"{settings.ZIMFARM_OAUTH_ISSUER}/oauth2/token",
            data={
                "grant_type": "client_credentials",
                "audience": settings.ZIMFARM_OAUTH_AUDIENCE_ID,
            },
            auth=HTTPBasicAuth(
                settings.ZIMFARM_OAUTH_CLIENT_ID,
                settings.ZIMFARM_OAUTH_CLIENT_SECRET,
            ),
            timeout=REQUESTS_TIMEOUT,
            headers={"User-Agent": WP1_USER_AGENT},
        )

        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            logger.exception(response.text)
            raise ZimFarmError("Error getting authentication token for Zimfarm") from e

        payload = response.json()
        self._access_token = cast(str, payload["access_token"])
        self._expires_at = naive_utcnow() + timedelta(seconds=payload["expires_in"])

    def _generate_local_access_token(self) -> None:
        if self._refresh_token:
            logger.debug(
                "Requesting access_token from %s using refresh_token", get_zimfarm_url()
            )
            response = requests.post(
                f"{get_zimfarm_url()}/auth/refresh",
                json={
                    "refresh_token": self._refresh_token,
                },
                timeout=REQUESTS_TIMEOUT,
                headers={"User-Agent": WP1_USER_AGENT},
            )
            if response.status_code == 401:
                logger.warning(
                    "Zimfarm rejected the refresh token, re-authorizing with credentials"
                )
                self._refresh_token = None

        if not self._refresh_token:
            logger.debug(
                "Requesting auth token from %s with username/password",
                get_zimfarm_url(),
            )
            response = requests.post(
                f"{get_zimfarm_url()}/auth/authorize",
                json={
                    "username": self._settings.ZIMFARM_USER,
                    "password": self._settings.ZIMFARM_PASSWORD,
                },
                timeout=REQUESTS_TIMEOUT,
                headers={"User-Agent": WP1_USER_AGENT},
            )

        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            logger.exception(response.text)
            raise ZimFarmError("Error getting authentication token for Zimfarm") from e

        payload = response.json()
        self._access_token = cast(str, payload["access_token"])
        self._refresh_token = cast(str, payload["refresh_token"])
        self._expires_at = datetime.fromisoformat(payload["expires_time"]).replace(
            tzinfo=None
        )

    def get_access_token(self, redis) -> str:
        """Retrieve or generate access token depending on if token has expired."""
        self._validate_creds()

        data = redis.hgetall(REDIS_AUTH_KEY)
        if data:
            # The shared Redis client is not configured with decode_responses,
            # so keys/values come back as bytes; decode here so the cached
            # token is actually readable (see issue #1305).
            data = {
                (k.decode() if isinstance(k, bytes) else k): (
                    v.decode() if isinstance(v, bytes) else v
                )
                for k, v in data.items()
            }
            self._access_token = data.get("access_token")
            self._refresh_token = data.get("refresh_token")
            if data.get("expires_at"):
                self._expires_at = datetime.fromisoformat(data["expires_at"]).replace(
                    tzinfo=None
                )

        now = naive_utcnow()
        if self._access_token is None or now >= (
            self._expires_at - timedelta(seconds=TOKEN_RENEWAL_WINDOW)
        ):
            logger.debug("Refreshing Zimfarm acess token")
            if self._settings.ZIMFARM_AUTH_MODE == "oauth":
                self._generate_oauth_access_token()
            elif self._settings.ZIMFARM_AUTH_MODE == "local":
                had_refresh_token = bool(self._refresh_token)
                try:
                    self._generate_local_access_token()
                except ZimFarmError:
                    if had_refresh_token and not self._refresh_token:
                        self.invalidate(redis)
                    raise

            if self._access_token:
                store_zimfarm_token(
                    redis,
                    {
                        "access_token": self._access_token,
                        "refresh_token": self._refresh_token or "",
                        "expires_at": self._expires_at.isoformat(),
                    },
                )

        if self._access_token is None:
            raise ZimFarmError("Failed to generate access token.")
        return self._access_token

    def invalidate(self, redis) -> None:
        """Drop the cached token so the next call mints a fresh one."""
        redis.delete(REDIS_AUTH_KEY)
        self._access_token = None
        self._refresh_token = None
        self._expires_at = datetime.fromtimestamp(0, UTC).replace(tzinfo=None)


token_provider = ZimfarmClientTokenProvider()


def get_zimfarm_url():
    url = get_settings().ZIMFARM_URL
    if url is None:
        raise ZimFarmError("Configuration error, ZIMFARM_URL is not set")
    return url


def task_page_url(task_id):
    """Returns a URL where a user can inspect the given Zimfarm task.

    Points to the task's page in the Zimfarm web UI when ZIMFARM_UI_URL is
    configured, otherwise falls back to the task's API endpoint.
    """
    ui_url = get_settings().ZIMFARM_UI_URL
    if ui_url:
        return "%s/pipeline/%s" % (ui_url.rstrip("/"), task_id)
    return "%s/tasks/%s" % (get_zimfarm_url(), task_id)


def get_webhook_url():
    settings = get_settings()
    token = settings.ZIMFARM_HOOK_TOKEN
    if not token:
        # The webhook endpoint rejects every request when no token is
        # configured, so don't register a webhook that can never succeed.
        return None

    base_url = settings.CLIENT_BACKEND_URL
    if not base_url:
        return None

    return "%s/v1/builders/zim/status?token=%s" % (base_url, urllib.parse.quote(token))


def nb_grapheme_for(value: str) -> int:
    """Number of graphemes (visually perceived characters) in a given string"""
    return len(regex.findall(r"\X", value))


def _validate_zim_metadata(title, description, long_description):
    """Validate ZIM metadata fields against length limits."""
    if title is None or title.strip() == "":
        raise InvalidZimTitleError("Title is required.")

    if description is None or description.strip() == "":
        raise InvalidZimDescriptionError("Description is required.")

    if title and nb_grapheme_for(title) > ZIM_TITLE_MAX_LENGTH:
        raise InvalidZimTitleError(
            f"Title exceeds maximum length: {ZIM_TITLE_MAX_LENGTH} graphemes."
        )

    if description and nb_grapheme_for(description) > ZIM_DESCRIPTION_MAX_LENGTH:
        raise InvalidZimDescriptionError(
            f"Description exceeds maximum length: {ZIM_DESCRIPTION_MAX_LENGTH} graphemes."
        )

    if (
        long_description
        and nb_grapheme_for(long_description) > ZIM_LONG_DESCRIPTION_MAX_LENGTH
    ):
        raise InvalidZimLongDescriptionError(
            f"Long description exceeds maximum length: {ZIM_LONG_DESCRIPTION_MAX_LENGTH} graphemes."
        )

    if long_description and nb_grapheme_for(long_description) < nb_grapheme_for(
        description
    ):
        raise InvalidZimLongDescriptionError(
            "Long description must be longer than the description."
        )

    if long_description and long_description == description:
        raise InvalidZimLongDescriptionError(
            "Long description must be different from the description."
        )


def get_zimfarm_schedule_name(builder_id: str) -> str:
    """Generate a unique schedule name for the ZIM file based on builder"""
    if not builder_id:
        raise ValueError("Builder ID cannot be None")
    parts = builder_id.split("-")
    # Use last two parts of the UUIDv4 for more uniqueness
    short_id = "".join(parts[-2:])
    return f"wp1_selection_{short_id}"


def get_zim_filename_prefix(builder: Builder, selection: Selection) -> str:
    """Generate a filename prefix for the ZIM file based on builder and selection."""
    if builder is None or selection is None:
        raise ValueError("Given builder or selection was None")

    selection_id_frag = selection.s_id.decode("utf-8").split("-")[-1]
    builder_name = builder.b_name.decode("utf-8")
    return f"{util.safe_name(builder_name)}-{selection_id_frag}"


def _get_image_name_and_tag() -> tuple[str, str]:
    image = get_settings().ZIMFARM_IMAGE or None
    if image is None:
        image = "ghcr.io/openzim/mwoffliner:latest"
        logger.warning("ZIMFARM_IMAGE is not configured, using latest (%s)", image)
    return image.split(":")


def _get_offliner_flags(
    builder: Builder,
    selection: Selection,
    title: str,
    description: str,
    long_description: str,
    flavour: str | None = None,
):
    project = builder.b_project.decode("utf-8")
    flags = {
        "mwUrl": "https://%s/" % project,
        "adminEmail": "contact+wp1@kiwix.org",
        "pageList": logic_builder.latest_zimfarm_url_for(
            builder.b_id.decode("utf-8"), selection.s_content_type.decode("utf-8")
        ),
        "customZimTitle": title,
        "customZimDescription": description,
        "customZimLongDescription": (
            long_description
            if long_description
            else f"ZIM file created from a WP1 Selection. {description}"
        ),
        "customZimName": get_zim_filename_prefix(builder, selection),
        "speed": 10,
    }

    # Add the format flag for mwoffliner if a flavour is specified.
    if flavour:
        flags["format"] = [ALLOWED_FLAVOURS[flavour]]

    cache_url = get_settings().ZIMFARM_CACHE_URL
    if cache_url is not None:
        flags["optimisationCacheUrl"] = cache_url
    else:
        logger.warning(
            "ZIMFARM_CACHE_URL is not configured, skipping "
            "optimisationCacheUrl URL for zimfarm request"
        )
    return flags


def _get_schedule_update_params(
    builder: Builder,
    selection: Selection,
    title: str,
    description: str,
    long_description: str,
    flavour: str = None,
) -> dict[str, Any]:
    if builder is None:
        raise ValueError("Given builder was None: %r" % builder)

    image_name, image_tag = _get_image_name_and_tag()
    flags = _get_offliner_flags(
        builder, selection, title, description, long_description, flavour
    )
    version = get_settings().ZIMFARM_DEFINITION_VERSION or image_tag

    webhook_url = get_webhook_url()

    return {
        "name": get_zimfarm_schedule_name(builder.b_id.decode("utf-8")),
        "language": "eng",
        "periodicity": "manually",
        "tags": ["wikipedia"],
        "enabled": True,
        "offliner": "mwoffliner",
        "warehouse_path": "/wikipedia",
        "image": {
            "name": image_name,
            "tag": image_tag,
        },
        "platform": None,
        "resources": logic_selection.get_resource_profile(selection),
        "monitor": False,
        "flags": flags,
        "context": "wikimedia",
        "version": version,
        "notification": {
            "ended": {
                "webhook": [webhook_url] if webhook_url else None,
            },
        },
    }


def _get_schedule_create_params(
    builder: Builder,
    selection: Selection,
    title: str,
    description: str,
    long_description: str,
    flavour: str = None,
) -> dict:
    if builder is None:
        raise ValueError("Given builder was None: %r" % builder)

    image_name, image_tag = _get_image_name_and_tag()
    flags = _get_offliner_flags(
        builder, selection, title, description, long_description, flavour
    )

    flags["offliner_id"] = "mwoffliner"
    config = {
        "warehouse_path": "/wikipedia",
        "image": {
            "name": image_name,
            "tag": image_tag,
        },
        "resources": logic_selection.get_resource_profile(selection),
        "platform": "wikimedia",
        "monitor": False,
        "offliner": flags,
    }
    version = get_settings().ZIMFARM_DEFINITION_VERSION or image_tag
    webhook_url = get_webhook_url()

    return {
        "name": get_zimfarm_schedule_name(builder.b_id.decode("utf-8")),
        "language": "eng",
        "periodicity": "manually",
        "tags": ["wikipedia"],
        "enabled": True,
        "version": version,
        "config": config,
        "notification": {
            "ended": {
                "webhook": [webhook_url] if webhook_url else None,
            },
        },
        "context": "wikimedia",
        "teams": get_settings().ZIMFARM_TEAMS,
    }


def _get_zimfarm_headers(token):
    return {"Authorization": "Bearer %s" % token, "User-Agent": WP1_USER_AGENT}


def _zimfarm_request(redis, method, url, **kwargs):
    """Sends an authenticated request to the Zimfarm.

    If the Zimfarm rejects the token with a 401, the cached token is dropped
    and the request is retried once with a fresh one.
    """
    send = getattr(requests, method)
    token = token_provider.get_access_token(redis)
    r = send(url, headers=_get_zimfarm_headers(token), **kwargs)
    if r.status_code == 401:
        logger.warning("Zimfarm rejected the access token, retrying with a new one")
        token_provider.invalidate(redis)
        token = token_provider.get_access_token(redis)
        r = send(url, headers=_get_zimfarm_headers(token), **kwargs)
    return r


def zimfarm_schedule_exists(redis, builder_id: str) -> bool:
    """Checks if a ZimSchedule exists in the zimfarm"""
    base_url = get_zimfarm_url()

    r = _zimfarm_request(
        redis,
        "get",
        "%s/recipes/%s" % (base_url, get_zimfarm_schedule_name(builder_id)),
    )
    # 404 means the schedule doesn't exist, which is not an error
    if r.status_code == 404:
        return False

    try:
        r.raise_for_status()
    except requests.exceptions.HTTPError as e:
        logger.exception(r.text)
        raise ZimFarmError("Error checking schedule existence") from e

    return r.status_code == 200


def find_existing_schedule_in_db(wp10db, builder_b_id):
    """
    Returns an existing schedule.
    """
    schedules = logic_zim_schedules.list_zim_schedules_for_builder(wp10db, builder_b_id)
    for schedule in schedules:
        if (
            schedule.s_remaining_generations == 0
            or schedule.s_remaining_generations is None
        ):  # Look for a schedule with no remaining generations
            return schedule


def _get_selection_for_zim(wp10db, builder):
    selection = logic_builder.latest_selection_for(
        wp10db, builder.b_id, "text/tab-separated-values"
    )
    if (
        selection is None
        or util.as_text(selection.s_status) != "OK"
        or not selection.s_object_key
        or selection.s_article_count == 0
    ):
        raise ZimFarmSelectionNotReadyError("Selection is not ready for ZIM generation")
    article_count = selection.s_article_count
    if article_count is None or article_count > MAX_ZIMFARM_ARTICLE_COUNT:
        raise ZimFarmTooManyArticlesError(
            "Cannot create ZIM file for selection with %s articles, max is %s"
            % (
                article_count if article_count is not None else "UNKNOWN number of",
                MAX_ZIMFARM_ARTICLE_COUNT,
            )
        )
    return selection


def create_or_update_zimfarm_schedule(
    redis, wp10db, builder, title, description, long_description, flavour
):
    """
    Requests a ZIM file schedule from the Zimfarm for the given builder.
    """
    if builder is None:
        raise ObjectNotFoundError("Cannot schedule for None builder")

    _validate_zim_metadata(title, description, long_description)
    validate_flavour(flavour)

    selection = _get_selection_for_zim(wp10db, builder)

    base_url = get_zimfarm_url()

    builder_id = builder.b_id.decode("utf-8")

    logger.info(
        "Creating or Updating zimfarm schedule for ZIM for builder id=%s", builder_id
    )
    try:
        existing_zim_schedule = find_existing_schedule_in_db(wp10db, builder.b_id)
        if existing_zim_schedule and zimfarm_schedule_exists(redis, builder_id):
            params = _get_schedule_update_params(
                builder,
                selection,
                title,
                description,
                long_description,
                flavour=flavour,
            )
            schedule_name = get_zimfarm_schedule_name(builder_id)
            r = _zimfarm_request(
                redis,
                "patch",
                "%s/recipes/%s" % (base_url, schedule_name),
                json=params,
            )
            r.raise_for_status()
            zim_schedule = existing_zim_schedule
            zim_schedule.s_title = title.encode("utf-8")
            zim_schedule.s_description = description.encode("utf-8")
            zim_schedule.s_long_description = (
                long_description.encode("utf-8") if long_description else None
            )
            zim_schedule.s_remaining_generations = None
            zim_schedule.s_flavour = flavour
            logic_zim_schedules.update_zim_schedule(wp10db, zim_schedule)
            zim_schedule_id_to_set = zim_schedule.s_id.decode("utf-8")
        else:
            params = _get_schedule_create_params(
                builder,
                selection,
                title,
                description,
                long_description,
                flavour=flavour,
            )
            r = _zimfarm_request(redis, "post", "%s/recipes" % base_url, json=params)
            if r.status_code == 409:
                # The recipe already exists on the Zimfarm even though there is
                # no matching local schedule row (e.g. it was orphaned by an
                # earlier failure between recipe creation and the local
                # insert). Adopt it: overwrite its config with the current
                # params and record it locally below, making this operation
                # idempotent instead of permanently stuck on 409.
                schedule_name = get_zimfarm_schedule_name(builder_id)
                params = _get_schedule_update_params(
                    builder,
                    selection,
                    title,
                    description,
                    long_description,
                    flavour=flavour,
                )
                logger.info(
                    "Recipe %s already exists on the Zimfarm, adopting it",
                    schedule_name,
                )
                r = _zimfarm_request(
                    redis,
                    "patch",
                    "%s/recipes/%s" % (base_url, schedule_name),
                    json=params,
                )
            r.raise_for_status()
            zim_schedule_id = str(uuid.uuid4())
            zim_schedule = ZimSchedule(
                s_id=zim_schedule_id.encode("utf-8"),
                s_builder_id=builder.b_id,
                s_last_updated_at=datetime.now(UTC)
                .strftime(constants.TS_FORMAT_WP10)
                .encode("utf-8"),
                s_title=title.encode("utf-8"),
                s_description=description.encode("utf-8"),
                s_long_description=(
                    long_description.encode("utf-8") if long_description else None
                ),
                s_flavour=flavour,
            )
            logic_zim_schedules.insert_zim_schedule(wp10db, zim_schedule)
            zim_schedule_id_to_set = zim_schedule_id
    except requests.exceptions.HTTPError as e:
        logger.exception(r.text)
        raise ZimFarmError(
            "Error creating or updating schedule for ZIM file creation"
        ) from e

    logic_zim_schedules.set_zim_schedule_id_to_zim_task_by_selection(
        wp10db, selection.s_id, zim_schedule_id_to_set
    )
    wp10db.commit()

    return zim_schedule


def request_zimfarm_task(redis, wp10db, builder):
    """
    Requests a ZIM file task from the Zimfarm for the given builder.
    """
    if builder is None:
        raise ObjectNotFoundError("Cannot schedule for None builder")

    _get_selection_for_zim(wp10db, builder)

    base_url = get_zimfarm_url()

    schedule_name = get_zimfarm_schedule_name(builder.b_id.decode("utf-8"))
    logger.info("Creating ZIM task for builder id=%s", builder.b_id.decode("utf-8"))
    r = _zimfarm_request(
        redis,
        "post",
        "%s/requested-tasks" % base_url,
        json={"recipe_names": [schedule_name]},
    )
    try:
        r.raise_for_status()
    except requests.exceptions.HTTPError as e:
        logger.exception(r.text)
        raise ZimFarmError("Error requesting task for ZIM file creation") from e

    data = r.json()
    requested = data.get("requested")
    task_id = requested[0] if requested else None
    logger.info(
        "Found task id=%s for builder id=%s", task_id, builder.b_id.decode("utf-8")
    )
    if task_id is None:
        raise ZimFarmError("Did not get scheduled task id")

    return task_id


def _get_task_by_id(task_id):
    if isinstance(task_id, bytes):
        task_id = task_id.decode("utf-8")
    base_url = get_zimfarm_url()

    r = requests.get("%s/tasks/%s" % (base_url, task_id))
    try:
        r.raise_for_status()
    except requests.exceptions.HTTPError:
        logger.exception(r.text)
        return None

    return r.json()


def zim_file_url_for_task_id(task_id):
    data = _get_task_by_id(task_id)

    if data is None:
        return None

    files = data.get("files", {})
    name = None
    for _, value in files.items():
        name = value.get("name")
        break

    if name is None:
        raise ZimFarmError(
            "Could not find filename for ZIM file, task_id = %s" % task_id
        )

    warehouse_path = data.get("config", {}).get("warehouse_path")
    if warehouse_path is None:
        raise ZimFarmError(
            "Could not get warehouse path for ZIM file, task_id = %s" % task_id
        )

    base_url = get_settings().ZIMFARM_S3_URL
    if base_url is None:
        raise ZimFarmError("Configuration error, ZIMFARM_S3_URL is not set")

    return f"{base_url}{warehouse_path}/{name}"


def cancel_zim_by_task_id(redis, task_id):
    if isinstance(task_id, bytes):
        task_id = task_id.decode("utf-8")

    base_url = get_zimfarm_url()

    logger.info("Deleting requested task_id=%s", task_id)
    r = _zimfarm_request(redis, "delete", "%s/requested-tasks/%s" % (base_url, task_id))

    try:
        r.raise_for_status()
        return
    except requests.exceptions.HTTPError as e:
        if r.status_code != 404:
            raise ZimFarmError(
                "Error attempting to delete requested task id=%s" % task_id
            ) from e

    logger.info("Task was no longer requested, cancelling (task_id=%s)", task_id)
    r = _zimfarm_request(redis, "post", "%s/tasks/%s/cancel" % (base_url, task_id))

    try:
        r.raise_for_status()
    except requests.exceptions.HTTPError:
        raise ZimFarmError("Task could not be deleted/canceled (task_id=%s)" % task_id)


def delete_zimfarm_schedule_by_builder_id(redis, builder_id):
    """
    Deletes a ZIM schedule from the Zimfarm for the given builder_id.
    """
    if isinstance(builder_id, bytes):
        builder_id = builder_id.decode("utf-8")

    base_url = get_zimfarm_url()
    schedule_name = get_zimfarm_schedule_name(builder_id)

    logger.info(
        "Deleting zimfarm schedule=%s for builder_id=%s", schedule_name, builder_id
    )
    r = _zimfarm_request(redis, "delete", "%s/recipes/%s" % (base_url, schedule_name))

    try:
        r.raise_for_status()
        logger.info("Successfully deleted zimfarm schedule=%s", schedule_name)
    except requests.exceptions.HTTPError as e:
        if r.status_code == 404:
            # Schedule doesn't exist, which is not an error for deletion
            logger.info(
                "Zimfarm schedule=%s not found (already deleted or never existed)",
                schedule_name,
            )
            return
        else:
            logger.exception(r.text)
            raise ZimFarmError(
                "Error deleting zimfarm schedule=%s" % schedule_name
            ) from e
