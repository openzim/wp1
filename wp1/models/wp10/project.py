from datetime import datetime
from typing import cast

import attr

from wp1.constants import TS_FORMAT_WP10


@attr.s
class Project:
    table_name = "projects"

    p_project: bytes = attr.ib()
    p_timestamp: bytes | None = attr.ib()
    p_wikipage: bytes | None = attr.ib(default=None)
    p_parent: bytes | None = attr.ib(default=None)
    p_shortname: bytes | None = attr.ib(default=None)
    p_count: int | None = attr.ib(default=None)
    p_qcount: int | None = attr.ib(default=None)
    p_icount: int | None = attr.ib(default=None)
    p_upload_timestamp: bytes | None = attr.ib(default=None)
    p_scope: int = attr.ib(default=0)

    @property
    def timestamp_dt(self) -> datetime:
        """The timestamp parsed into a datetime.datetime object."""
        if self.p_timestamp is None:
            return datetime(1970, 1, 1)
        return datetime.strptime(self.p_timestamp.decode("utf-8"), TS_FORMAT_WP10)

    def to_web_dict(self) -> dict[str, str]:
        return {
            "name": self.p_project.decode("utf-8").replace("_", " "),
            "last_updated": cast(bytes, self.p_timestamp).decode("utf-8"),
        }
