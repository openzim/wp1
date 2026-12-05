import io
import logging

from botocore.exceptions import ClientError

import wp1.logic.builder as logic_builder
from wp1.logic import util as logic_util
from wp1.exceptions import (
    Wp1FatalMetaSelectionError,
    Wp1RetryableMetaSelectionError,
)
from wp1.selection.abstract_builder import AbstractBuilder

logger = logging.getLogger(__name__)


class MetaBuilder(AbstractBuilder):
    """Base class for builders that reference other builders."""

    def _fetch_selection_data(
        self, wp10db, s3, builder_id: str, reference_label: str | None = None
    ) -> bytes:
        """Fetch the latest materialized TSV snapshot for a referenced builder."""
        label = reference_label or builder_id
        selection = logic_builder.latest_selection_for(
            wp10db, builder_id, "text/tab-separated-values"
        )

        if selection is None:
            raise Wp1RetryableMetaSelectionError(
                f"{label} hasn't been built yet",
                code="REFERENCED_SELECTION_MISSING",
                reason="hasn't been built yet",
                action="Open this selection and retry it, then retry this combinator.",
            )

        status = logic_util.as_text(selection.s_status)
        if status == "FAILED":
            failure_info = logic_builder.REFERENCE_FAILURE_INFO["FAILED"]
            raise Wp1FatalMetaSelectionError(
                f"{label} {failure_info['reason']}",
                **failure_info,
            )

        if status != "OK":
            failure_info = logic_builder.REFERENCE_FAILURE_INFO.get(
                status,
                {
                    "code": "REFERENCED_SELECTION_NOT_READY",
                    "reason": "is still being built",
                    "action": "Wait for this selection to finish building, then retry this combinator.",
                },
            )

            raise Wp1RetryableMetaSelectionError(
                f"{label} {failure_info['reason']}",
                **failure_info,
            )

        # OK selections can have no stored data when materialization produced empty
        # data, since AbstractBuilder only uploads filled selection.data.
        if selection.s_object_key is None:
            raise Wp1RetryableMetaSelectionError(
                f"{label} has no saved articles",
                code="REFERENCED_SELECTION_NO_DATA",
                reason="has no saved articles",
                action="Open this selection and retry it, then retry this combinator.",
            )

        object_key = selection.s_object_key
        if isinstance(object_key, bytes):
            object_key = object_key.decode("utf-8")

        buffer = io.BytesIO()
        try:
            s3.download_fileobj(object_key, buffer)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "Unknown")
            logger.warning(
                "Could not download selection %s for builder %s: %s",
                object_key,
                builder_id,
                code,
            )
            raise Wp1RetryableMetaSelectionError(
                f"{label} could not be loaded",
                code="REFERENCED_SELECTION_DOWNLOAD_FAILED",
                reason="could not be loaded",
                action="Retry this combinator. If it fails again, edit and save this selection to rebuild it.",
                object_key=object_key,
                storage_error_code=code,
            ) from e

        return buffer.getvalue()
