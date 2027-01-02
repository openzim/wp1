import logging
import os
import time

import pymysql
import pymysql.connections
import pymysql.constants.FIELD_TYPE as FIELD_TYPE
import pymysql.cursors
import pymysql.err
import socks

from wp1.config import get_settings
from wp1.environment import Environment

logger = logging.getLogger(__name__)

RETRY_TIME_SECONDS = 5

# MySQL's charset number for the "binary" pseudo-charset, used by
# VARBINARY/BINARY/BLOB columns.
BINARY_CHARSETNR = 63

# Variable-length binary-charset types that hold text in our schemas. Fixed
# length BINARY(n) columns (FIELD_TYPE.STRING) are deliberately absent: in
# enwp10 they are all MediaWiki-style timestamps, which stay bytes.
_DECODABLE_TYPES = frozenset(
    (
        FIELD_TYPE.VAR_STRING,
        FIELD_TYPE.VARCHAR,
        FIELD_TYPE.TINY_BLOB,
        FIELD_TYPE.BLOB,
        FIELD_TYPE.MEDIUM_BLOB,
        FIELD_TYPE.LONG_BLOB,
    )
)

# Binary-charset columns that are not text, or that callers still need as
# bytes, keyed by their original (un-aliased) column name. These are never
# decoded, even when decode_text is enabled.
BINARY_COLUMNS = frozenset(
    (
        # enwp10: serialized/opaque payloads and storage keys.
        "b_params",
        "c_params",
        "s_object_key",
        # Wiki replicas: a binary collation key, and timestamps stored as
        # VARBINARY(14) in some schemas.
        "cl_sortkey",
        "page_touched",
        "rev_timestamp",
    )
)


def _should_decode(field) -> bool:
    return (
        field.charsetnr == BINARY_CHARSETNR
        and field.type_code in _DECODABLE_TYPES
        and field.org_name not in BINARY_COLUMNS
    )


class DecodeTextMixin:
    """Cursor mixin that decodes binary-charset text columns to str.

    pymysql only decodes columns declared with a text charset. Every string
    column in enwp10 (and the wiki replicas) is VARBINARY/BLOB, so they come
    back as bytes regardless of the connection charset. This mixin decodes
    them as UTF-8, except for fixed-length BINARY(n) columns and the columns
    in BINARY_COLUMNS. Values that are not valid UTF-8 are left as bytes.
    """

    _decode_for_result = None
    _decode_indexes = ()

    def _decode_indexes_for_result(self):
        result = getattr(self, "_result", None)
        if result is not self._decode_for_result:
            fields = getattr(result, "fields", None) or ()
            self._decode_indexes = tuple(
                i for i, field in enumerate(fields) if _should_decode(field)
            )
            self._decode_for_result = result
        return self._decode_indexes

    def _conv_row(self, row):
        if row is not None:
            indexes = self._decode_indexes_for_result()
            if indexes:
                row = list(row)
                for i in indexes:
                    value = row[i]
                    if isinstance(value, bytes):
                        try:
                            row[i] = value.decode("utf-8")
                        except UnicodeDecodeError:
                            logger.warning(
                                "Column %r holds invalid UTF-8, leaving as bytes",
                                self._result.fields[i].org_name,
                            )
                row = tuple(row)
        return super()._conv_row(row)


class DecodingDictCursor(DecodeTextMixin, pymysql.cursors.DictCursor):
    """Buffered dict cursor that returns text columns as str."""


class DecodingSSDictCursor(DecodeTextMixin, pymysql.cursors.SSDictCursor):
    """Unbuffered dict cursor that returns text columns as str."""


def _db_kwargs(db_name: str) -> dict[str, object]:
    """Explicit mapping from the runtime database name to settings values."""
    s = get_settings()
    if db_name == "WIKIDB":
        return {
            "user": s.WIKIDB_USER,
            "password": s.WIKIDB_PASSWORD or "",
            "host": s.WIKIDB_HOST,
            "db": s.WIKIDB_DB,
            "port": s.WIKIDB_PORT or 3306,
        }
    if db_name == "WP10DB":
        return {
            "user": s.WP10DB_USER,
            "password": s.WP10DB_PASSWORD or "",
            "host": s.WP10DB_HOST,
            "db": s.WP10DB_DB,
            "port": s.WP10DB_PORT or 3306,
        }
    raise ValueError("Unknown database name: %r" % db_name)


def connect(
    db_name: str, *, decode_text: bool = False, **overrides: object
) -> pymysql.connections.Connection:
    """Connects to the given database.

    By default every string column is returned as bytes. With
    decode_text=True, the connection uses utf8mb4 and text columns are
    returned as str (see DecodeTextMixin). This is opt-in while the codebase
    migrates from bytes to str (#1200).
    """
    if decode_text:
        text_kwargs: dict[str, object] = {
            "charset": "utf8mb4",
            "use_unicode": True,
            "cursorclass": DecodingSSDictCursor,
        }
    else:
        text_kwargs = {
            "charset": None,
            "use_unicode": False,
            "cursorclass": pymysql.cursors.SSDictCursor,
        }
    kwargs: dict[str, object] = {
        **text_kwargs,
        **_db_kwargs(db_name),
        **overrides,
    }

    tries = 4
    while True:
        try:
            if db_name == "WIKIDB" and get_settings().ENV == Environment.DEVELOPMENT:
                # In development, connect through a SOCKS5 proxy so that hosts on
                # *.eqiad.wmflabs can be reached.
                s = socks.socksocket()
                s.set_proxy(socks.SOCKS5, "localhost")
                s.connect((kwargs["host"], kwargs["port"]))
                conn = pymysql.connect(**kwargs, defer_connect=True)
                conn.connect(sock=s)
            else:
                conn = pymysql.connect(**kwargs)

            return conn
        except pymysql.err.InternalError:
            if tries > 0:
                logger.warning(
                    "Could not connect to database, retrying in %s seconds",
                    RETRY_TIME_SECONDS,
                )
                time.sleep(RETRY_TIME_SECONDS)
                tries -= 1
            else:
                raise
