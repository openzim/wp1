import hmac
import logging
import requests

import flask

import wp1.logic.builder as logic_builder
import wp1.logic.selection as logic_selection
import wp1.logic.zim_files as logic_zim_tasks
import wp1.logic.zim_schedules as logic_zim_schedules
from wp1 import queues
from wp1.constants import EXT_TO_CONTENT_TYPE
from wp1.config import get_settings
from wp1.exceptions import (
    BuilderDeleteConfirmationError,
    InvalidZimDescriptionError,
    InvalidZimFlavourError,
    InvalidZimLongDescriptionError,
    InvalidZimTitleError,
    ObjectNotFoundError,
    UserNotAuthorizedError,
    ZimFarmError,
    ZimFarmSelectionNotReadyError,
    ZimFarmTooManyArticlesError,
)
from wp1.web import authenticate, emails
from wp1.web.db import get_db
from wp1.web.redis import get_redis
from wp1.web.storage import get_storage
from wp1.zimfarm import MAX_ZIMFARM_ARTICLE_COUNT

builders = flask.Blueprint("builders", __name__)

logger = logging.getLogger(__name__)

# Keyword arguments passed explicitly to Builder.validate(). They must not also
# appear in the user-supplied params, which are splatted into the same call.
_RESERVED_VALIDATE_PARAMS = frozenset(("project", "wp10db", "user_id", "builder_id"))


def _create_or_update_builder(wp10db, data, builder_id=None):
    if not isinstance(data, dict):
        return "Missing list_name or project or model or params", 400

    list_name = data.get("name")
    project = data.get("project")
    model = data.get("model")
    params = data.get("params")

    if (
        not list_name
        or not isinstance(list_name, str)
        or not project
        or not isinstance(project, str)
        or not model
        or not isinstance(model, str)
        or not isinstance(params, dict)
        or not params
    ):
        return "Missing list_name or project or model or params", 400

    reserved = sorted(_RESERVED_VALIDATE_PARAMS.intersection(params))
    if reserved:
        return "Reserved keys not allowed in params: %s" % ", ".join(reserved), 400

    try:
        builder_cls = logic_builder.get_builder_module_class(model)
    except ImportError as e:
        logger.warning(str(e))
        flask.abort(400, "Unrecognized builder model: %s" % model)

    user_id = flask.session["user"]["identity"]["sub"]
    builder_obj = builder_cls()
    valid_values, invalid_values, errors = builder_obj.validate(
        project=project,
        wp10db=wp10db,
        user_id=user_id,
        builder_id=builder_id,
        **params,
    )
    if invalid_values or errors:
        return flask.jsonify(
            {
                "success": False,
                "items": {
                    "valid": valid_values,
                    "invalid": invalid_values,
                    "errors": errors,
                },
            }
        )

    wp10db = get_db("wp10db")
    redis = get_redis()

    try:
        builder_id = logic_builder.create_or_update_builder(
            wp10db, list_name, user_id, project, params, model, builder_id=builder_id
        )
    except ObjectNotFoundError:
        # No builder with that id exists.
        flask.abort(404, "No builder found with id = %s" % builder_id)
    except UserNotAuthorizedError:
        # The builder exists, but belongs to another user.
        flask.abort(403, "Builder with id = %s does not belong to you" % builder_id)

    builder = logic_builder.get_builder(wp10db, builder_id)

    # The builder has been updated. Enqueue a task to materialize selections and
    # update the current version.
    queues.enqueue_materialize(redis, builder_cls, builder, "text/tab-separated-values")

    # ensure builder_id is a string not bytes
    if isinstance(builder_id, bytes):
        builder_id = builder_id.decode("utf-8")

    return flask.jsonify({"success": True, "id": builder_id, "items": {}})


@builders.route("/", methods=["POST"])
@authenticate
def create_builder():
    wp10db = get_db("wp10db")
    data = flask.request.get_json(silent=True)
    return _create_or_update_builder(wp10db, data)


@builders.route("/<builder_id>", methods=["POST"])
@authenticate
def update_builder(builder_id):
    wp10db = get_db("wp10db")
    data = flask.request.get_json(silent=True)
    return _create_or_update_builder(wp10db, data, builder_id)


@builders.route("/<builder_id>")
@authenticate
def get_builder(builder_id):
    wp10db = get_db("wp10db")
    try:
        builder = logic_builder.get_builder(wp10db, builder_id)
    except ObjectNotFoundError:
        flask.abort(404, "No builder found with id = %s" % builder_id)

    # Don't return the builder unless it belongs to this user.
    user = flask.session.get("user")
    builder_user_id = builder.b_user_id.decode("utf-8")
    logged_in_user_id = str(user["identity"]["sub"])
    if builder_user_id != logged_in_user_id:
        logger.warning(
            "User id mismatch, user %r tried to access builder %r which is owned by user %r",
            logged_in_user_id,
            builder_id,
            builder_user_id,
        )
        flask.abort(403, "Builder with id = %s does not belong to you" % builder_id)

    selection_errors = logic_builder.latest_selections_with_errors(wp10db, builder_id)
    if not selection_errors:
        # A Combinator whose own selection is stale-OK while a referenced
        # selection has failed still needs to report as errored.
        derived_error = logic_builder.derived_selection_error(wp10db, builder)
        if derived_error is not None:
            selection_errors = [derived_error]
    res = builder.to_web_dict()
    res.update(selection_errors=selection_errors)
    return flask.jsonify(res)


@builders.route("/<builder_id>/delete-impact")
@authenticate
def get_builder_delete_impact(builder_id):
    wp10db = get_db("wp10db")
    user_id = flask.session["user"]["identity"]["sub"]

    try:
        impact = logic_builder.get_builder_delete_impact(wp10db, user_id, builder_id)
    except UserNotAuthorizedError:
        flask.abort(403, "Builder with id = %s does not belong to you" % builder_id)
    except ObjectNotFoundError:
        flask.abort(404, "No builder found with id = %s" % builder_id)

    return flask.jsonify(impact)


@builders.route("/<builder_id>/delete", methods=["POST"])
@authenticate
def delete_builder(builder_id):
    wp10db = get_db("wp10db")
    user_id = flask.session["user"]["identity"]["sub"]
    data = flask.request.get_json(silent=True) or {}
    delete_combinator_ids = data.get("delete_combinator_ids", [])
    confirm_builder_name = data.get("confirm_builder_name")

    if not isinstance(delete_combinator_ids, list) or not all(
        isinstance(item, str) for item in delete_combinator_ids
    ):
        return flask.jsonify({"error_messages": ["Invalid delete_combinator_ids"]}), 400

    try:
        status = logic_builder.delete_builder(
            wp10db,
            user_id,
            builder_id,
            delete_combinator_ids=delete_combinator_ids,
            confirm_builder_name=confirm_builder_name,
        )
    except UserNotAuthorizedError as e:
        flask.abort(403, "Builder with id = %s does not belong to you" % builder_id)
    except ObjectNotFoundError:
        flask.abort(404, "No builder found with id = %s" % builder_id)
    except BuilderDeleteConfirmationError as e:
        return flask.jsonify({"error_messages": [str(e)]}), 400

    if not status["db_delete_success"]:
        return (
            flask.jsonify(
                {"error_messages": ["Failed to delete builder from database"]}
            ),
            500,
        )

    return {"status": "204"}


@builders.route("/<builder_id>/selection/latest.<ext>")
def latest_selection_for_builder(builder_id, ext):
    wp10db = get_db("wp10db")

    url = logic_builder.latest_selection_url(wp10db, builder_id, ext)
    if not url:
        flask.abort(
            404,
            "No %s selection found for builder with id = %s" % (ext, builder_id),
        )

    return flask.redirect(url, code=302)


@builders.route("/<builder_id>/selection/zimfarm/latest.<ext>")
def latest_zimfarm_selection_for_builder(builder_id, ext):
    wp10db = get_db("wp10db")

    url = logic_builder.latest_selection_url(wp10db, builder_id, ext, zimfarm_s3=True)
    if not url:
        flask.abort(
            404,
            "No %s selection found for builder with id = %s" % (ext, builder_id),
        )

    return flask.redirect(url, code=302)


@builders.route("/<builder_id>/selection/latest/article_count")
@authenticate
def latest_selection_article_count_for_builder(builder_id):
    wp10db = get_db("wp10db")

    user_id = flask.session["user"]["identity"]["sub"]
    try:
        builder = logic_builder.get_builder(wp10db, builder_id)
    except ObjectNotFoundError:
        flask.abort(404, "No builder found with id = %s" % builder_id)
    if builder.b_user_id.decode("utf-8") != user_id:
        return (
            flask.jsonify(
                {
                    "error_messages": [
                        "Cannot get article count for a selection that does not belong to you"
                    ]
                }
            ),
            403,
        )

    selection = logic_builder.latest_selection_for(
        wp10db, builder_id, EXT_TO_CONTENT_TYPE["tsv"]
    )
    if not selection:
        flask.abort(404, "No TSV selection found for builder with id = %s" % builder_id)

    return flask.jsonify(
        {
            "selection": {
                "id": selection.s_id.decode("utf-8"),
                "article_count": selection.s_article_count,
                "max_article_count": MAX_ZIMFARM_ARTICLE_COUNT,
            }
        }
    )


MAX_REPETITION_PERIOD_MONTHS = 12
MAX_NUMBER_OF_REPETITIONS = 52


def _is_int_in_range(value, min_value, max_value):
    # bool is a subclass of int, but True/False are not valid counts.
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and min_value <= value <= max_value
    )


def _is_valid_scheduled_repetitions(scheduled_repetitions):
    """Checks scheduled_repetitions before any Zimfarm work is started."""
    if not isinstance(scheduled_repetitions, dict):
        return False
    email = scheduled_repetitions.get("email")
    return (
        _is_int_in_range(
            scheduled_repetitions.get("repetition_period_in_months"),
            1,
            MAX_REPETITION_PERIOD_MONTHS,
        )
        and _is_int_in_range(
            scheduled_repetitions.get("number_of_repetitions"),
            1,
            MAX_NUMBER_OF_REPETITIONS,
        )
        and (email is None or isinstance(email, str))
    )


def _validate_zim_request_data(data):
    if not isinstance(data, dict):
        return ["Request body must be a JSON object"]

    error_messages = []
    title = data.get("title")
    desc = data.get("description")
    long_desc = data.get("long_description")
    flavour = data.get("flavour")

    if not isinstance(title, str) or not title:
        error_messages.append("Title is required for ZIM file")
    if not isinstance(desc, str) or not desc:
        error_messages.append("Description is required for ZIM file")
    if long_desc is not None and not isinstance(long_desc, str):
        error_messages.append("Long description must be a string")
    if flavour is not None and not isinstance(flavour, str):
        error_messages.append("Flavour must be a string")

    return error_messages


@builders.route("/<builder_id>/zim", methods=["POST"])
@authenticate
def create_zim_file_for_builder(builder_id):
    redis = get_redis()
    wp10db = get_db("wp10db")

    user_id = flask.session["user"]["identity"]["sub"]
    data = flask.request.get_json(silent=True)
    error_messages = _validate_zim_request_data(data)
    if error_messages:
        return flask.jsonify({"error_messages": error_messages}), 400

    title = data["title"]
    desc = data["description"]
    long_desc = data.get("long_description")
    flavour = data.get("flavour")
    scheduled_repetitions = data.get("scheduled_repetitions")

    if scheduled_repetitions not in (None, {}) and not _is_valid_scheduled_repetitions(
        scheduled_repetitions
    ):
        return "Invalid or missing fields in scheduled_repetitions", 400

    # Set scheduled_repetitions to None if it's an empty dict
    if scheduled_repetitions == {}:
        scheduled_repetitions = None

    try:
        logic_builder.handle_zim_generation(
            redis,
            wp10db,
            builder_id,
            user_id=user_id,
            title=title,
            description=desc,
            long_description=long_desc,
            flavour=flavour,
            scheduled_repetitions=scheduled_repetitions,
        )
    except ObjectNotFoundError:
        return (
            flask.jsonify(
                {"error_messages": ["No builder found with id = %s" % builder_id]}
            ),
            404,
        )
    except UserNotAuthorizedError:
        return (
            flask.jsonify(
                {
                    "error_messages": [
                        "Not authorized to perform this operation on that builder"
                    ]
                }
            ),
            403,
        )
    except ZimFarmTooManyArticlesError as e:
        return flask.jsonify({"error_messages": [e.user_message()]}), 400
    except (
        ZimFarmSelectionNotReadyError,
        InvalidZimTitleError,
        InvalidZimDescriptionError,
        InvalidZimLongDescriptionError,
        InvalidZimFlavourError,
    ) as e:
        return flask.jsonify({"error_messages": [str(e)]}), 400
    except ZimFarmError as e:
        error_messages = [str(e)]
        if e.__cause__:
            error_messages.append(str(e.__cause__))
        return flask.jsonify({"error_messages": error_messages}), 500

    return "", 204


@builders.route("/<builder_id>/zim/status")
def zimfarm_status(builder_id):
    wp10db = get_db("wp10db")
    user_id = (flask.session.get("user") or {}).get("identity", {}).get("sub")
    response = flask.jsonify(
        logic_builder.zim_file_status_for(wp10db, builder_id, user_id=user_id)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _is_valid_zimfarm_hook_token(expected_token, provided_token):
    """Return True only when both tokens are non-empty strings that match."""
    if not expected_token or not provided_token:
        return False
    return hmac.compare_digest(
        provided_token.encode("utf-8"), expected_token.encode("utf-8")
    )


def _handle_zimfarm_task_failure(wp10db, task_id, status):
    """Mark a ZIM task FAILED, count it if scheduled, and notify on failure."""
    changed = logic_selection.update_zimfarm_task(wp10db, task_id, "FAILED")
    if not changed:
        return

    zim_task = logic_zim_tasks.get_zim_task_by_task_id(wp10db, task_id)
    if zim_task is None or zim_task.z_zim_schedule_id is None:
        return

    zim_schedule = logic_zim_schedules.get_zim_schedule(
        wp10db, zim_task.z_zim_schedule_id
    )
    if zim_schedule is None:
        return
    if zim_task.z_is_scheduled:
        logic_zim_schedules.decrement_remaining_generations(wp10db, zim_schedule.s_id)
    if status != "failed":
        return
    emails.notify_user_for_failed_scheduled_zim(
        wp10db, zim_schedule, schedule_ended=False
    )


def _handle_zimfarm_uploaded_zim(wp10db, task_id):
    """Mark a ZIM task FILE_READY and trigger completion handling if scheduled."""
    changed = logic_selection.update_zimfarm_task(
        wp10db, task_id, "FILE_READY", set_updated_now=True
    )

    zim_task = logic_zim_tasks.get_zim_task_by_task_id(wp10db, task_id)
    if zim_task is None or zim_task.z_zim_schedule_id is None:
        return "Error: ZIM not found for task_id %s" % task_id, 500

    zim_schedule = logic_zim_schedules.get_zim_schedule(
        wp10db, zim_task.z_zim_schedule_id
    )
    if zim_schedule is None:
        return "Error: ZIM not found for task_id %s" % task_id, 500

    # A one-off ZIM has s_remaining_generations=None. A recurring schedule has
    # a non-None count (number of scheduled runs still to come), so all
    # completions, including the final scheduled run when the count reaches 0,
    # still send a ready email. Repeated callbacks for the same task don't.
    if changed and zim_schedule.s_remaining_generations is not None:
        emails.respond_to_zim_task_completed(wp10db, zim_task, zim_schedule)
    return "", 204


@builders.route("/zim/status", methods=["POST"])
def update_zimfarm_status():
    token = get_settings().ZIMFARM_HOOK_TOKEN
    provided_token = flask.request.args.get("token")
    if not _is_valid_zimfarm_hook_token(token, provided_token):
        flask.abort(403, "Missing or invalid token")

    data = flask.request.get_json(silent=True)
    if not isinstance(data, dict):
        flask.abort(400, "Missing task id ('id') in request data")
    task_id = data.get("id")
    if task_id is None:
        flask.abort(400, "Missing task id ('id') in request data")

    wp10db = get_db("wp10db")

    if data.get("status") in ("failed", "cancelled", None):
        # Only failed tasks send an email. A cancelled scheduled run still
        # counts toward the schedule. WP1 marks the tasks it cancels itself
        # (when a selection is rebuilt) CANCELLED first, so their hook is a
        # no-op.
        _handle_zimfarm_task_failure(wp10db, task_id, data.get("status"))
        return "", 204

    files = data.get("files", {})
    for key, value in files.items():
        file_status = value.get("status")
        if file_status == "uploaded" and key.endswith(".zim"):
            return _handle_zimfarm_uploaded_zim(wp10db, task_id)

    return "", 204


@builders.route("/<builder_id>/zim/latest")
def latest_zim_file_for_builder(builder_id):
    wp10db = get_db("wp10db")

    url = logic_builder.latest_zim_file_url_for(wp10db, builder_id)
    if not url:
        flask.abort(404, "No ZIM file found for builder with id = %s" % builder_id)

    head = requests.head(url)
    if head.status_code == 404:
        flask.abort(410, "ZIM file has expired and is no longer available")

    return flask.redirect(url, code=302)


@builders.route("/<builder_id>/schedule", methods=["DELETE"])
@authenticate
def delete_schedule_for_builder(builder_id):
    """Delete an active recurring schedule for a builder."""
    redis = get_redis()
    wp10db = get_db("wp10db")

    user_id = flask.session["user"]["identity"]["sub"]

    # Get the builder and verify ownership
    try:
        builder = logic_builder.get_builder(wp10db, builder_id.encode("utf-8"))
    except ObjectNotFoundError:
        return flask.jsonify({"error_messages": ["Builder not found"]}), 404

    builder_user_id = builder.b_user_id.decode("utf-8")
    if str(user_id) != builder_user_id:
        return (
            flask.jsonify(
                {"error_messages": ["Not authorized to modify this builder"]}
            ),
            403,
        )

    # Find the active recurring schedule
    active_schedule = logic_zim_schedules.find_active_recurring_schedule_for_builder(
        wp10db, builder_id.encode("utf-8")
    )
    if not active_schedule:
        return (
            flask.jsonify({"error_messages": ["No active recurring schedule found"]}),
            404,
        )

    # Delete the schedule
    deleted = logic_zim_schedules.delete_zim_schedule(
        redis, wp10db, active_schedule.s_id
    )
    if not deleted:
        return flask.jsonify({"error_messages": ["Failed to delete schedule"]}), 500

    return "", 204
