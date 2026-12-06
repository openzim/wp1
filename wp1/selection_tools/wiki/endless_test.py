import pathlib
import tempfile
import unittest
from unittest.mock import patch

from wp1.selection_tools.wiki import endless


class BuildCustomSelectionTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bundled_dir = self.dir / "bundled"
        self.enterContext(patch.object(endless, "BUNDLED_DATA_DIR", self.bundled_dir))
        # The build's layout: customs/ next to the tops/ it picks a base from.
        self.lang_dir = self.dir / "enwiki_2026-12"
        self.custom_dir = self.lang_dir / "customs"
        self.custom_dir.mkdir(parents=True)

    def _write(self, path: pathlib.Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def _write_bundled(self, name: str, text: str) -> None:
        self._write(self.bundled_dir / "endless" / "en" / name, text)

    def _endless(self) -> list[str]:
        return (
            (self.custom_dir / "endless.tsv")
            .read_text(encoding="utf-8")
            .split("\n")[:-1]
        )

    def test_base_plus_whitelist_minus_blacklist(self):
        self._write_bundled("base_selection", "tops/50000.tsv\n")
        self._write_bundled("whitelist.tsv", "Delta\nAlpha\n")
        self._write_bundled("blacklist.tsv", "Gamma\n")
        self._write(self.lang_dir / "tops" / "50000.tsv", "Beta\nAlpha\nGamma\n")

        endless.build_custom_selection("en", self.custom_dir)

        # The base's order, then new whitelisted titles, each title once.
        self.assertEqual(["Beta", "Alpha", "Delta"], self._endless())

    def test_base_alone(self):
        self._write_bundled("base_selection", "tops/50000.tsv\n")
        self._write(self.lang_dir / "tops" / "50000.tsv", "Beta\nAlpha\nBeta\n")

        endless.build_custom_selection("en", self.custom_dir)

        self.assertEqual(["Beta", "Alpha"], self._endless())

    def test_base_list_not_built(self):
        # A wiki with too few pages for the top 50,000 gets no endless list.
        self._write_bundled("base_selection", "tops/50000.tsv\n")
        self._write_bundled("whitelist.tsv", "Delta\n")

        endless.build_custom_selection("en", self.custom_dir)

        self.assertFalse((self.custom_dir / "endless.tsv").exists())

    def test_language_without_endless_list(self):
        endless.build_custom_selection("de", self.custom_dir)

        self.assertFalse((self.custom_dir / "endless.tsv").exists())


if __name__ == "__main__":
    unittest.main()
