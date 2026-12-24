import unittest
from datetime import datetime

import mwparserfromhell

from wp1 import logs
from wp1.models.wp10.log import Log
from wp1.templates import env, importance_label


class ImportanceLabelTest(unittest.TestCase):
    def test_replaces_class_suffix(self):
        self.assertEqual("High-Importance", importance_label(b"High-Class"))
        self.assertEqual("Unknown-Importance", importance_label(b"Unknown-Class"))

    def test_accepts_str(self):
        self.assertEqual("Mid-Importance", importance_label("Mid-Class"))

    def test_no_class_suffix_unchanged(self):
        self.assertEqual("NotAClass", importance_label(b"NotAClass"))


class LogTransclusionTest(unittest.TestCase):
    def test_headings_only_appear_on_standalone_log(self):
        rendered = env.get_template("log_section.jinja2").render(
            log_date="December 25, 2018",
            renamed=["Renamed article"],
            reassessed=["Reassessed article"],
            assessed=["Assessed article"],
            removed=["Removed article"],
            name={
                name: name
                for name in (
                    "Renamed article",
                    "Reassessed article",
                    "Assessed article",
                    "Removed article",
                )
            },
            talk={
                name: "Talk:" + name
                for name in (
                    "Reassessed article",
                    "Assessed article",
                    "Removed article",
                )
            },
            moved_name={"Renamed article": "New name"},
            l={
                "Reassessed article": {"quality": None, "importance": None},
                "Assessed article": {"quality": None, "importance": None},
                "Removed article": {"quality": None, "importance": None},
            },
        )
        standalone = mwparserfromhell.parse(rendered)
        transcluded = mwparserfromhell.parse(rendered)
        for tag in standalone.filter_tags():
            if tag.tag == "noinclude":
                standalone.replace(tag, tag.contents)
        for tag in transcluded.filter_tags():
            if tag.tag == "noinclude":
                transcluded.remove(tag)
        self.assertEqual(
            ["December 25, 2018", "Renamed", "Reassessed", "Assessed", "Removed"],
            [str(h.title).strip() for h in standalone.filter_headings()],
        )
        self.assertEqual([], transcluded.filter_headings())
        self.assertEqual(standalone.filter_wikilinks(), transcluded.filter_wikilinks())
        self.assertEqual(
            [datetime(2018, 12, 25).date()],
            logs.live_page_dates_missing_from_logs(
                rendered, set(), datetime(2018, 12, 24)
            ),
        )


class RemovedLogTest(unittest.TestCase):
    def render(self, sublogs):
        art = b"Removed article"
        return env.get_template("log_section.jinja2").render(
            log_date="December 25, 2018",
            renamed=[],
            reassessed=[],
            assessed=[],
            removed=[art],
            name={art: "Removed article"},
            talk={art: "Talk:Removed article"},
            moved_name={},
            l={art: sublogs},
            revid={art: {"quality": 100, "importance": 101}},
            talk_revid={art: {"quality": 200, "importance": 201}},
        )

    def log(self, action, old):
        return Log(
            l_project=b"Testing",
            l_namespace=0,
            l_article=b"Removed article",
            l_action=action,
            l_timestamp=b"20181225000000",
            l_old=old,
            l_new=b"NotA-Class",
            l_revision_timestamp=b"2018-12-25T00:00:00Z",
        )

    def test_removed_shows_old_ratings(self):
        rendered = self.render(
            {
                "quality": self.log(b"quality", b"B-Class"),
                "importance": self.log(b"importance", b"Mid-Class"),
            }
        )

        self.assertIn(
            "removed.  Quality rating was '''B-Class'''. <span",
            rendered,
        )
        self.assertIn("title=Removed%20article&oldid=100 rev]", rendered)
        self.assertIn("title=Talk%3ARemoved%20article&oldid=200 t]", rendered)
        self.assertIn(
            "</span> Importance rating was '''Mid-Importance'''. <span",
            rendered,
        )
        self.assertIn("title=Removed%20article&oldid=101 rev]", rendered)
        self.assertIn("title=Talk%3ARemoved%20article&oldid=201 t]", rendered)
        self.assertNotIn("importacne", rendered)
        self.assertNotIn("oldid= ", rendered)

    def test_removed_skips_not_a_class_old_rating(self):
        rendered = self.render(
            {
                "quality": self.log(b"quality", b"B-Class"),
                "importance": self.log(b"importance", b"NotA-Class"),
            }
        )

        self.assertIn("Quality rating was '''B-Class'''.", rendered)
        self.assertNotIn("Importance rating was", rendered)
        self.assertNotIn("NotA-Importance", rendered)

    def test_removed_without_old_rating(self):
        rendered = self.render({"importance": self.log(b"importance", None)})

        self.assertIn(
            "* '''[[Removed article]]''' ([[Talk:Removed article|talk]]) "
            "removed. \n",
            rendered,
        )
