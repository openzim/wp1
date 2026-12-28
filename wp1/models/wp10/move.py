from datetime import datetime

import attr

from wp1.constants import TS_FORMAT


@attr.s
class Move:
    table_name = "moves"

    m_timestamp: bytes = attr.ib()
    m_old_namespace: int = attr.ib()
    m_old_article: bytes = attr.ib()
    m_new_namespace: int | None = attr.ib(default=None)
    m_new_article: bytes | None = attr.ib(default=None)

    # The timestamp parsed into a datetime.datetime object.
    @property
    def timestamp_dt(self) -> datetime:
        return datetime.strptime(self.m_timestamp.decode("utf-8"), TS_FORMAT)
