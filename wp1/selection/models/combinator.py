import logging
from typing import Any

import wp1.logic.builder as logic_builder
from wp1.logic import util as logic_util
from wp1.exceptions import (
    ObjectNotFoundError,
    Wp1FatalMetaSelectionError,
    Wp1FatalSelectionError,
    Wp1MetaBuilderProcessError,
    Wp1RetryableSelectionError,
    Wp1SelectionError,
)
from wp1.selection.meta_builder import MetaBuilder

logger = logging.getLogger(__name__)


def _validate_group_shape(
    name: str, group: Any, required: bool
) -> tuple[list[str], list[str]]:
    errors: list[str] = []

    if group is None:
        if required:
            errors.append(f"Please add at least one selection to the {name} group")
        return [], errors

    if not isinstance(group, dict):
        return [], [f"The {name} group is not valid"]

    builder_values = group.get("builders", [])
    if builder_values is None:
        builder_values = []
    if not isinstance(builder_values, list):
        return [], [f"The {name} group's list of selections is not valid"]

    if required and not builder_values:
        errors.append(f"Please add at least one selection to the {name} group")

    builders: list[str] = []
    has_invalid_builder_id = False
    for builder_id in builder_values:
        if not isinstance(builder_id, str) or not builder_id:
            has_invalid_builder_id = True
            continue
        builders.append(builder_id)
    if has_invalid_builder_id:
        errors.append(f"The {name} group contains a selection that is not valid")

    operation = group.get("operation")
    if builder_values and operation not in ("union", "intersection"):
        errors.append(
            f"Please choose how to combine the {name} group: AND (only shared "
            "articles) or OR (any article)"
        )

    return builders, errors


def _normalize(line: bytes) -> str | None:
    s = line.decode("utf-8", errors="replace").strip()
    if not s or s.startswith("#"):
        return None
    return s.replace(" ", "_")


def _parse_tsv_to_set(data: bytes) -> set[str]:
    titles: set[str] = set()
    for line in data.split(b"\n"):
        normalized = _normalize(line)
        if normalized is not None:
            titles.add(normalized)
    return titles


def _apply_operation(operation: str, sets: list[set[str]]) -> set[str]:
    if not sets:
        return set()

    if operation == "union":
        return set.union(*sets)

    if operation == "intersection":
        return set.intersection(*sets)

    raise ValueError(f"Unsupported operation: {operation}")


class Builder(MetaBuilder):
    """Combinator builder: combines other builders using set operations."""

    def validate(
        self, **params: Any
    ) -> tuple[list[str] | str, list[str] | str, list[str]]:
        errors: list[str] = []

        include = params.get("include")
        exclude = params.get("exclude")

        include_builders, group_errors = _validate_group_shape("Include", include, True)
        errors.extend(group_errors)
        exclude_builders, group_errors = _validate_group_shape(
            "Exclude", exclude, False
        )
        errors.extend(group_errors)

        if errors:
            return ([], [], errors)

        missing_params = []
        if params.get("wp10db") is None:
            missing_params.append("wp10db")
        if params.get("user_id") is None:
            missing_params.append("user_id")
        if params.get("project") is None:
            missing_params.append("project")
        if missing_params:
            # A server-side bug, not something the user can fix, so keep the
            # parameter names in the log and out of the message.
            logger.error(
                "Combinator validation called without: %s", ", ".join(missing_params)
            )
            return (
                [],
                [],
                ["This combinator could not be checked. Please try again later."],
            )

        wp10db = params["wp10db"]
        user_id = params["user_id"]
        project = params["project"]
        builder_id = params.get("builder_id")

        exclude_builder_ids = set(exclude_builders)
        overlapping_builder_ids = [
            builder_id
            for builder_id in include_builders
            if builder_id in exclude_builder_ids
        ]
        if overlapping_builder_ids:
            overlapping_labels = [
                logic_builder.builder_label_by_id(wp10db, builder_id)
                for builder_id in overlapping_builder_ids
            ]
            errors.append(
                "Selections cannot be both included and excluded: "
                + ", ".join(overlapping_labels)
            )

        if errors:
            return ([], [], errors)

        referenced_ids = set(include_builders + exclude_builders)

        if builder_id is not None and logic_util.as_text(builder_id) in referenced_ids:
            errors.append("A combinator cannot include itself")

        if errors:
            return ([], [], errors)

        missing_count = 0
        project_text = logic_util.as_text(project)
        for reference_id in referenced_ids:
            try:
                builder = logic_builder.get_builder(wp10db, reference_id)
            except ObjectNotFoundError:
                # TODO: #1178 - Think more about broken referenced builders.
                # A deleted selection has no name left to show, and its ID
                # means nothing to the user, so these are counted instead.
                missing_count += 1
                continue

            label = builder.label

            if builder.user_id != logic_util.as_text(user_id):
                errors.append(
                    f"{label} belongs to another user. You can only combine "
                    "your own selections."
                )
            if builder.project != project_text:
                errors.append(
                    f"{label} is for {builder.project}, but this combinator is "
                    f"for {project_text}. All selections in a combinator must "
                    "be for the same project."
                )
            if logic_builder.is_meta_builder(builder):
                errors.append(
                    f"{label} is a combinator. Combinators can only include "
                    "other kinds of selections, such as Simple, SPARQL, "
                    "Petscan or WikiProject."
                )

        if missing_count == 1:
            errors.append(
                "One of the selections in this combinator no longer exists. "
                "Please remove it."
            )
        elif missing_count > 1:
            errors.append(
                f"{missing_count} of the selections in this combinator no longer "
                "exist. Please remove them."
            )

        if errors:
            return ([], [], errors)

        return ([], [], [])

    def _process_group(
        self,
        wp10db,
        s3,
        group: dict[str, Any],
    ) -> tuple[set[str], list[tuple[dict[str, Any], Wp1SelectionError]]]:

        builder_values = group.get("builders", [])

        builder_ids = list(
            dict.fromkeys(
                builder_id
                for builder_id in builder_values
                if isinstance(builder_id, str)
            )
        )

        operation = group.get("operation", "union")

        sets: list[set[str]] = []
        failures = []
        for builder_id in builder_ids:
            try:
                builder = logic_builder.get_builder(wp10db, builder_id)
            except ObjectNotFoundError:
                # There is nothing to fetch, and the ID means nothing to the
                # user. Retrying can't bring the selection back, so this is
                # fatal: the combinator has to be edited.
                reference = {"id": None, "name": None, "model": None}
                failures.append(
                    (
                        reference,
                        Wp1FatalMetaSelectionError(
                            "A selection in this combinator no longer exists",
                            code="REFERENCED_SELECTION_DELETED",
                            reason="no longer exists",
                            action="Edit this combinator and remove it.",
                        ),
                    )
                )
                continue
            else:
                reference = {
                    "id": builder.id,
                    "name": builder.name,
                    "model": builder.model,
                    "label": builder.label,
                }

            try:
                data = self._fetch_selection_data(
                    wp10db, s3, builder_id, reference["label"]
                )
            except (Wp1FatalSelectionError, Wp1RetryableSelectionError) as e:
                failures.append((reference, e))
                continue

            title_set = _parse_tsv_to_set(data)
            sets.append(title_set)

        return _apply_operation(operation, sets), failures

    def _process_groups(
        self, wp10db, s3, include_group: dict[str, Any], exclude_group: dict[str, Any]
    ) -> tuple[set[str], set[str]]:
        include_set, failures = self._process_group(wp10db, s3, include_group)

        exclude_set: set[str] = set()
        exclude_builders = exclude_group.get("builders", [])
        if exclude_builders:
            exclude_set, exclude_failures = self._process_group(
                wp10db, s3, exclude_group
            )
            failures.extend(exclude_failures)

        if failures:
            raise Wp1MetaBuilderProcessError(failures)

        return include_set, exclude_set

    def build(self, content_type: str, **params: Any) -> bytes:
        """Build the combinator selection from referenced builders."""
        if content_type != "text/tab-separated-values":
            raise Wp1FatalSelectionError(f"Unrecognized content type: {content_type!r}")

        wp10db = params.get("wp10db")
        if wp10db is None:
            raise Wp1FatalSelectionError("Combinator build requires 'wp10db' parameter")

        s3 = params.get("s3")
        if s3 is None:
            raise Wp1FatalSelectionError("Combinator build requires 's3' parameter")

        include_group = params.get("include")
        if include_group is None:
            raise Wp1FatalSelectionError("Missing required 'include' group")

        exclude_group = params.get("exclude") or {"builders": []}

        try:
            include_set, exclude_set = self._process_groups(
                wp10db, s3, include_group, exclude_group
            )
        except Wp1MetaBuilderProcessError as e:
            referenced_builder_errors = e.to_user_messages()
            message = (
                "Could not build this combinator because some of its selections "
                "need attention: "
                + "; ".join(error["message"] for error in referenced_builder_errors)
            )
            extra = {"referenced_builder_errors": referenced_builder_errors}
            if e.has_fatal_errors:
                raise Wp1FatalSelectionError(message, extra=extra) from e
            raise Wp1RetryableSelectionError(message, extra=extra) from e

        result = include_set - exclude_set

        if not result:
            raise Wp1FatalSelectionError("Combinator produced no articles")

        return "\n".join(sorted(result)).encode("utf-8")
