import pymysql
import pymysql.cursors

from wp1.base_db_test import BaseWpOneDbTest, _bootstrap_settings
from wp1.db import DecodingDictCursor, DecodingSSDictCursor

NAME = "Économie du Québec"


class DecodeTextCursorTest(BaseWpOneDbTest):
    cursorclass = DecodingDictCursor

    def setUp(self):
        super().setUp()
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO builders
                     (b_id, b_name, b_user_id, b_project, b_model, b_params,
                      b_created_at, b_updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    b"builder-1",
                    NAME.encode("utf-8"),
                    "1234",
                    b"fr.wikipedia.org",
                    b"wp1.selection.models.simple",
                    b'{"list": ["A"]}',
                    b"20260101000000",
                    b"20260102000000",
                ),
            )
            cursor.execute(
                """INSERT INTO selections
                     (s_id, s_builder_id, s_content_type, s_updated_at,
                      s_version, s_object_key)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (
                    b"selection-1",
                    b"builder-1",
                    b"text/tab-separated-values",
                    b"20260103000000",
                    1,
                    b"selections/simple/selection-1.tsv",
                ),
            )
            cursor.execute(
                """INSERT INTO zim_schedules
                     (s_id, s_builder_id, s_last_updated_at, s_title,
                      s_description)
                   VALUES (%s, %s, %s, %s, %s)""",
                (
                    b"schedule-1",
                    b"builder-1",
                    b"20260104000000",
                    "Città".encode("utf-8"),
                    None,
                ),
            )
            cursor.execute(
                "INSERT INTO users (u_id, u_username) VALUES (%s, %s)",
                (b"1234", "Zoë".encode("utf-8")),
            )
        self.wp10db.commit()
        self.conn = self._connect_decoding()
        self.addCleanup(self.conn.close)

    def _connect_decoding(self):
        settings = _bootstrap_settings
        return pymysql.connect(
            user=settings.WP10DB_USER,
            password=settings.WP10DB_PASSWORD,
            host=settings.WP10DB_HOST,
            port=settings.WP10DB_PORT,
            db=settings.WP10DB_DB,
            charset="utf8mb4",
            use_unicode=True,
            cursorclass=self.cursorclass,
        )

    def _fetchone(self, query, args=None):
        with self.conn.cursor() as cursor:
            cursor.execute(query, args)
            row = cursor.fetchone()
            # Drain the result so unbuffered cursors can be reused.
            cursor.fetchall()
        return row

    def test_decodes_varbinary_text(self):
        row = self._fetchone("SELECT b_id, b_name, b_project FROM builders")
        self.assertEqual("builder-1", row["b_id"])
        self.assertEqual(NAME, row["b_name"])
        self.assertEqual("fr.wikipedia.org", row["b_project"])

    def test_decodes_blob_text(self):
        row = self._fetchone("SELECT s_title, s_description FROM zim_schedules")
        self.assertEqual("Città", row["s_title"])
        self.assertIsNone(row["s_description"])

    def test_decodes_text_charset_column(self):
        row = self._fetchone("SELECT u_id, u_username FROM users")
        self.assertEqual("1234", row["u_id"])
        self.assertEqual("Zoë", row["u_username"])

    def test_keeps_fixed_binary_timestamps_as_bytes(self):
        row = self._fetchone("SELECT b_created_at, b_updated_at FROM builders")
        self.assertEqual(b"20260101000000", row["b_created_at"])
        self.assertEqual(b"20260102000000", row["b_updated_at"])

    def test_keeps_binary_columns_as_bytes(self):
        row = self._fetchone("SELECT b_params FROM builders")
        self.assertEqual(b'{"list": ["A"]}', row["b_params"])
        row = self._fetchone("SELECT s_object_key FROM selections")
        self.assertEqual(b"selections/simple/selection-1.tsv", row["s_object_key"])

    def test_uses_original_column_name_for_aliases(self):
        row = self._fetchone("""SELECT b.b_name AS name, b.b_params AS params,
                      s.s_object_key AS object_key
               FROM builders AS b
               JOIN selections AS s ON s.s_builder_id = b.b_id""")
        self.assertEqual(NAME, row["name"])
        self.assertEqual(b'{"list": ["A"]}', row["params"])
        self.assertEqual(b"selections/simple/selection-1.tsv", row["object_key"])

    def test_accepts_bytes_and_str_params(self):
        row = self._fetchone(
            "SELECT b_id FROM builders WHERE b_name = %s", (NAME.encode("utf-8"),)
        )
        self.assertEqual("builder-1", row["b_id"])
        row = self._fetchone("SELECT b_id FROM builders WHERE b_name = %s", (NAME,))
        self.assertEqual("builder-1", row["b_id"])

    def test_leaves_invalid_utf8_as_bytes(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "UPDATE builders SET b_name = %s WHERE b_id = %s",
                (b"Latin-1 \xe9t\xe9", b"builder-1"),
            )
        self.wp10db.commit()
        with self.assertLogs("wp1.db", level="WARNING"):
            row = self._fetchone("SELECT b_id, b_name FROM builders")
        self.assertEqual("builder-1", row["b_id"])
        self.assertEqual(b"Latin-1 \xe9t\xe9", row["b_name"])

    def test_decodes_every_row(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                """INSERT INTO builders
                     (b_id, b_name, b_user_id, b_project, b_model)
                   VALUES (%s, %s, %s, %s, %s)""",
                (b"builder-2", b"Second", b"1234", b"en.wikipedia.org", b"m"),
            )
        self.wp10db.commit()
        with self.conn.cursor() as cursor:
            cursor.execute("SELECT b_id, b_name FROM builders ORDER BY b_id")
            rows = list(cursor.fetchall())
        self.assertEqual(
            [
                {"b_id": "builder-1", "b_name": NAME},
                {"b_id": "builder-2", "b_name": "Second"},
            ],
            rows,
        )

    def test_recomputes_columns_per_query(self):
        self._fetchone("SELECT b_params, b_name FROM builders")
        row = self._fetchone("SELECT b_name, b_params FROM builders")
        self.assertEqual(NAME, row["b_name"])
        self.assertEqual(b'{"list": ["A"]}', row["b_params"])


class DecodeTextSSCursorTest(DecodeTextCursorTest):
    cursorclass = DecodingSSDictCursor
