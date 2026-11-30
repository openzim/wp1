import unittest

from wp1.text import to_bytes, to_str


class TextTest(unittest.TestCase):

    def test_to_str_decodes_bytes(self):
        self.assertEqual("Économie", to_str("Économie".encode("utf-8")))

    def test_to_str_keeps_str(self):
        self.assertEqual("Économie", to_str("Économie"))

    def test_to_str_none(self):
        self.assertIsNone(to_str(None))

    def test_to_str_empty(self):
        self.assertEqual("", to_str(b""))

    def test_to_str_invalid_utf8_raises(self):
        with self.assertRaises(UnicodeDecodeError):
            to_str(b"\xe9t\xe9")

    def test_to_bytes_encodes_str(self):
        self.assertEqual("Città".encode("utf-8"), to_bytes("Città"))

    def test_to_bytes_keeps_bytes(self):
        self.assertEqual(b"\x00\xff", to_bytes(b"\x00\xff"))

    def test_to_bytes_none(self):
        self.assertIsNone(to_bytes(None))
