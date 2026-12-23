"""build_selections end to end, on a small synthetic wiki.

The enwiki fixture is the one the review of #1329 fed to both this port and the
Perl tools (openzim/wp1_selection_tools). Where the expected output below
differs from what the Perl wrote for it, a comment says so; everything else
was the same.
"""

import gzip
import pathlib
import shutil
import tempfile
from unittest.mock import patch

from wp1 import db
from wp1.base_db_test import BaseCombinedDbTest
from wp1.config import override_settings
from wp1.selection_tools import entrypoint
from wp1.selection_tools.models import LangLink

# page_id, namespace, title, is_redirect, size
PAGES = [
    (1, 0, "Alpha", 0, 5000),
    (2, 0, "Beta", 0, 3000),
    (3, 0, "Gamma", 0, 2000),
    (4, 0, "Delta", 0, 100),
    (5, 0, "Alpha_redirect", 1, 30),
    (6, 0, "Double_redirect", 1, 30),
    (7, 0, "Epsilon", 0, 900),
    (8, 0, "Zeta", 0, 4000),
    (9, 1, "Alpha", 0, 10),
    (10, 0, "Aaa_tie", 0, 50),
    (11, 0, "Zzz_tie", 0, 50),
]
LINK_TARGETS = {
    "Alpha": 101,
    "Alpha_redirect": 102,
    "Double_redirect": 103,
    "Beta": 104,
    "Gamma": 105,
    "Zeta": 106,
}
# Target title: the pages linking to it.
LINKS = {
    "Alpha": [2, 3, 7],
    "Alpha_redirect": [8, 4],
    "Double_redirect": [2],
    "Beta": [1],
    "Gamma": [1, 2],
    "Zeta": [1, 2, 3, 7],
}
LANGLINKS = [
    (1, "fr", "Alpha fr"),
    (1, "de", "Alpha de"),
    (1, "es", "Alpha es"),
    (2, "fr", "Bêta"),
    (3, "fr", "Gamma"),
    (3, "de", "Gamma"),
]
REDIRECTS = [(5, "Alpha"), (6, "Alpha_redirect")]
RATINGS = [
    ("ProjA", 0, "Alpha", "FA-Class", "Top-Class"),
    ("ProjB", 0, "Alpha", "B-Class", None),
    ("ProjA", 0, "Beta", "Start-Class", "Mid-Class"),
    ("ProjA", 0, "Gamma", "Stub-Class", "Low-Class"),
    ("ProjA", 14, "Gamma", "Category-Class", "NA-Class"),
    ("ProjA", 0, "Zeta", "C-Class", "Top-Class"),
]
PAGEVIEWS = {
    "en": [
        "en.wikipedia Alpha 1 desktop 1000 A1",
        "en.wikipedia Alpha_redirect 5 desktop 50 A1",
        "en.wikipedia Beta 2 desktop 100 A1",
        "en.wikipedia Epsilon 7 desktop 5 A1",
        "en.wikipedia Gamma 3 desktop 10 A1",
        "en.wikipedia Zeta 8 desktop 999 A1",
    ],
    "fr": [
        "fr.wikipedia Gamma 3 desktop 40 A1",
        "fr.wikipedia Beta 2 desktop 7 A1",
    ],
}

# What the MediaWiki API answers for the categories the custom selections and
# the vital articles crawl; every other category is empty.
CATEGORY_MEMBERS = {
    "Wikipedia_level-1_vital_articles": ["Talk:Alpha"],
    "Europe": ["Paris"],
    "WikiProject_Women's_health_articles": ["Talk:Gamma", "Talk:Zeta"],
    "WikiProject_Hospitals_articles": ["Talk:Zeta"],
    "WikiProject_Physics_articles": ["Talk:Alpha", "Talk:Beta"],
    "WikiProject_Biography_articles": ["Talk:Beta"],
    "Évaluation_des_articles_du_projet_Tunisie": ["Discussion:Tunis"],
    "Évaluation_des_articles_du_projet_Médecine": ["Discussion:Médecine"],
}


def category_entries(lang_code, categories, namespace, max_depth, host=None):
    for category in categories:
        yield from CATEGORY_MEMBERS.get(category, [])


def langlinks(lang_code, titles, languages):
    if "Gamma" in titles:
        yield LangLink("Gamma", "fr", "Gamma")


def read(dir_: pathlib.Path) -> dict[str, list[str]]:
    """Each file under dir_, by path, as its lines."""
    return {
        str(p.relative_to(dir_)): p.read_text(encoding="utf-8").splitlines()
        for p in sorted(dir_.rglob("*"))
        if p.is_file()
    }


class BuildSelectionsTest(BaseCombinedDbTest):
    def setUp(self):
        super().setUp()
        self.dir = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data_dir = self.dir / "data"
        # Beta naming changes only the uploaded name: enwiki's steps, and the
        # other wikis reading enwiki's output, must work the same.
        self.enterContext(override_settings(SELECTION_TOOLS_USE_BETA_NAMING=True))
        self._insert_wiki()
        self._write_pageviews()

        def upload(lang_dir, target):
            shutil.copytree(lang_dir, self.dir / "uploaded" / lang_dir.name[:-8])

        stubs = [
            patch.object(entrypoint, "check_upload_target"),
            patch.object(entrypoint, "_compress_all"),
            patch.object(entrypoint, "_upload_dir", upload),
            patch.object(
                entrypoint.wikilang_db,
                "connect",
                lambda lang, **kw: db.connect("WIKIDB", **kw),
            ),
            patch(
                "wp1.selection_tools.scores.wikilang_connect",
                lambda lang: db.connect("WIKIDB"),
            ),
            patch(
                "wp1.selection_tools.scores.prepare_pageviews",
                lambda: self.dir / "split",
            ),
            patch(
                "wp1.selection_tools.wiki.en.generate_category_entries",
                category_entries,
            ),
            patch(
                "wp1.selection_tools.wiki.fr.generate_category_entries",
                category_entries,
            ),
            patch("wp1.selection_tools.wiki.en.generate_langlinks", langlinks),
        ]
        for stub in stubs:
            self.enterContext(stub)

    def _insert_wiki(self):
        with self.wikidb.cursor() as cursor:
            for page_id, ns, title, is_redirect, size in PAGES:
                cursor.execute(
                    "INSERT INTO page (page_id, page_namespace, page_title,"
                    " page_is_redirect, page_latest) VALUES (%s, %s, %s, %s, %s)",
                    (page_id, ns, title, is_redirect, page_id),
                )
                cursor.execute(
                    "INSERT INTO revision (rev_id, rev_page, rev_len)"
                    " VALUES (%s, %s, %s)",
                    (page_id, page_id, size),
                )
            for title, lt_id in LINK_TARGETS.items():
                cursor.execute(
                    "INSERT INTO linktarget (lt_id, lt_namespace, lt_title)"
                    " VALUES (%s, 0, %s)",
                    (lt_id, title),
                )
                for source in LINKS[title]:
                    cursor.execute(
                        "INSERT INTO pagelinks (pl_from, pl_from_namespace,"
                        " pl_target_id) VALUES (%s, 0, %s)",
                        (source, lt_id),
                    )
            cursor.executemany(
                "INSERT INTO langlinks (ll_from, ll_lang, ll_title)"
                " VALUES (%s, %s, %s)",
                LANGLINKS,
            )
            cursor.executemany(
                "INSERT INTO redirect (rd_from, rd_namespace, rd_title)"
                " VALUES (%s, 0, %s)",
                REDIRECTS,
            )
        self.wikidb.commit()
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings"
                " (r_project, r_namespace, r_article, r_quality, r_importance)"
                " VALUES (%s, %s, %s, %s, %s)",
                RATINGS,
            )
        self.wp10db.commit()

    def _write_pageviews(self):
        split_dir = self.dir / "split"
        split_dir.mkdir()
        for lang, lines in PAGEVIEWS.items():
            with gzip.open(split_dir / f"{lang}.gz", "wt", encoding="utf-8") as f:
                f.writelines(line + "\n" for line in lines)

    def _build(self, lang):
        entrypoint.build_selections(lang, self.data_dir)
        return read(self.dir / "uploaded" / f"{lang}wikinew")

    def test_enwiki(self):
        actual = self._build("en")

        # Redirects are dropped (the Perl kept them, with a fourth column).
        self.assertEqual(
            [
                "1\tAlpha\t5000",
                "2\tBeta\t3000",
                "3\tGamma\t2000",
                "4\tDelta\t100",
                "7\tEpsilon\t900",
                "8\tZeta\t4000",
                "10\tAaa_tie\t50",
                "11\tZzz_tie\t50",
            ],
            actual["pages.tsv"],
        )
        self.assertEqual(
            [
                "Alpha\t1000",
                "Alpha_redirect\t50",
                "Beta\t100",
                "Epsilon\t5",
                "Gamma\t10",
                "Zeta\t999",
            ],
            actual["pageviews.tsv"],
        )
        # The link and language link counts are N where the Perl's were N-1,
        # and Alpha's include its redirect's; the rest is the Perl's.
        self.assertEqual(
            [
                "Alpha\t1\t5000\t5\t3\t1050\tProjA=FA-Class:Top-Class"
                "\tProjB=B-Class:NULL",
                "Beta\t2\t3000\t1\t1\t100\tProjA=Start-Class:Mid-Class",
                "Gamma\t3\t2000\t2\t2\t10\tProjA=Stub-Class:Low-Class"
                "\tProjA=Category-Class:NA-Class",
                "Delta\t4\t100\t0\t0\t0",
                "Epsilon\t7\t900\t0\t0\t5",
                "Zeta\t8\t4000\t4\t0\t999\tProjA=C-Class:Top-Class",
                "Aaa_tie\t10\t50\t0\t0\t0",
                "Zzz_tie\t11\t50\t0\t0\t0",
            ],
            actual["all.tsv"],
        )
        # The Perl's scores were 979, 972, 550, 175 and 69 (the counts above);
        # the order, ties included, is the same.
        self.assertEqual(
            [
                "Alpha\t1019",
                "Zeta\t985",
                "Beta\t550",
                "Gamma\t235",
                "Epsilon\t69",
                "Zzz_tie\t0",
                "Delta\t0",
                "Aaa_tie\t0",
            ],
            actual["scores.tsv"],
        )
        # Row order is not defined, here or in the Perl.
        self.assertEqual(
            [
                "Alpha\tProjA\tFA-Class\tTop-Class",
                "Alpha\tProjB\tB-Class\tNULL",
                "Beta\tProjA\tStart-Class\tMid-Class",
                "Gamma\tProjA\tCategory-Class\tNA-Class",
                "Gamma\tProjA\tStub-Class\tLow-Class",
                "Zeta\tProjA\tC-Class\tTop-Class",
            ],
            sorted(actual["ratings.tsv"]),
        )
        self.assertEqual(
            ["Alpha\tde\tAlpha_de", "Alpha\tes\tAlpha_es", "Alpha\tfr\tAlpha_fr"]
            + ["Beta\tfr\tBêta", "Gamma\tde\tGamma", "Gamma\tfr\tGamma"],
            sorted(actual["langlinks.tsv"]),
        )
        self.assertEqual(
            ["Alpha", "Zeta", "Beta", "Gamma"], actual["projects/ProjA.tsv"]
        )
        self.assertEqual(["Alpha"], actual["projects/ProjB.tsv"])
        self.assertEqual(["1\tAlpha"], actual["vital.tsv"])
        # Too few pages for the smallest top list.
        self.assertFalse([name for name in actual if name.startswith("tops/")])

        # Custom selections: the API-built ones, and the lists in the package.
        self.assertEqual(["Gamma"], actual["customs/medicine.tsv"][:1])
        self.assertEqual(["Alpha"], actual["customs/physics.tsv"])
        self.assertEqual(["Paris"], actual["customs/wikivoyage/europe.tsv"])
        self.assertIn("customs/computer.tsv", actual)

        # What the other wikis build from: enwiki's lists, as published.
        needed = read(self.data_dir / "en.needed")
        self.assertEqual(["Gamma\tfr\tGamma"], needed.pop("medicine.langlinks.tsv"))
        self.assertEqual(
            {
                name: lines
                for name, lines in actual.items()
                if name in ("pages.tsv", "langlinks.tsv")
                or name.startswith(("projects/", "customs/"))
            },
            needed,
        )

    def test_pages_after_a_gap_in_page_ids(self):
        # Page ids 12 to 250,000 are other namespaces or deleted pages: wider
        # than a window of pages (100,000 ids) and of page links (10,000).
        with self.wikidb.cursor() as cursor:
            cursor.execute(
                "INSERT INTO page (page_id, page_namespace, page_title,"
                " page_is_redirect, page_latest) VALUES (250001, 0, 'Eta', 0, 250001)"
            )
            cursor.execute(
                "INSERT INTO revision (rev_id, rev_page, rev_len)"
                " VALUES (250001, 250001, 700)"
            )
            cursor.execute(
                "INSERT INTO pagelinks (pl_from, pl_from_namespace, pl_target_id)"
                " VALUES (250001, 0, %s)",
                (LINK_TARGETS["Beta"],),
            )
        self.wikidb.commit()

        actual = self._build("en")

        self.assertIn("250001\tEta\t700", actual["pages.tsv"])
        # Beta's links: Alpha's, and now Eta's.
        self.assertIn(
            "Beta\t2\t3000\t2\t1\t100\tProjA=Start-Class:Mid-Class", actual["all.tsv"]
        )

    def test_frwiki(self):
        self._build("en")

        actual = self._build("fr")

        # No ratings: the ratings table is enwiki's.
        self.assertEqual(
            [
                "Alpha\t1\t5000\t5\t3\t0",
                "Beta\t2\t3000\t1\t1\t7",
                "Gamma\t3\t2000\t2\t2\t40",
                "Delta\t4\t100\t0\t0\t0",
                "Epsilon\t7\t900\t0\t0\t0",
                "Zeta\t8\t4000\t4\t0\t0",
                "Aaa_tie\t10\t50\t0\t0\t0",
                "Zzz_tie\t11\t50\t0\t0\t0",
            ],
            actual["all.tsv"],
        )
        self.assertNotIn("ratings.tsv", actual)
        # enwiki's ProjA list (Alpha, Zeta, Beta, Gamma) through its French
        # language links, ordered by frwiki's scores.
        self.assertEqual(["Gamma", "Alpha_fr", "Bêta"], actual["projects/ProjA.tsv"])
        self.assertEqual(["Alpha_fr"], actual["projects/ProjB.tsv"])
        self.assertEqual(
            ["Médecine", "Gamma"], sorted(actual["customs/medicine.tsv"], reverse=True)
        )
        self.assertEqual(
            ["Tunis", "Portail:Tunisie/Index thématique"], actual["customs/tunisie.tsv"]
        )
