from datetime import datetime
from typing import cast

import attr

from wp1.constants import TS_FORMAT, TS_FORMAT_WP10


@attr.s
class Log:
    table_name = "logging"

    l_project: bytes = attr.ib()
    l_namespace: int = attr.ib()
    l_article: bytes = attr.ib()
    l_action: bytes = attr.ib()
    l_timestamp: bytes = attr.ib()
    l_old: bytes | None = attr.ib()
    l_new: bytes | None = attr.ib()
    l_revision_timestamp: bytes | None = attr.ib()

    @property
    def timestamp_dt(self) -> datetime:
        """The timestamp parsed into a datetime.datetime object."""
        return datetime.strptime(self.l_timestamp.decode("utf-8"), TS_FORMAT_WP10)

    @property
    def rev_timestamp_dt(self) -> datetime:
        """The revision timestamp parsed into a datetime.datetime object."""
        return datetime.strptime(
            cast(bytes, self.l_revision_timestamp).decode("utf-8"), TS_FORMAT
        )
