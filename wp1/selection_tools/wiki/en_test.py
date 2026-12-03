import os
import pathlib
import resource
import tempfile
import unittest

from wp1.selection_tools.wiki.en import build_projects_list


class BuildProjectsListTest(unittest.TestCase):
    def setUp(self):
        self.dir = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))

    def _build(self, scores, all_rows):
        """Write scores.tsv and all.tsv, build the lists, and read them back."""
        (self.dir / "scores.tsv").write_text(
            "".join(f"{title}\t{score}\n" for title, score in scores.items()),
            encoding="utf-8",
        )
        (self.dir / "all.tsv").write_text(
            "".join(
                "\t".join([title, "1", "100", "1", "1", "1", *ratings]) + "\n"
                for title, *ratings in all_rows
            ),
            encoding="utf-8",
        )
        projects_dir = self.dir / "projects"

        build_projects_list(projects_dir, self.dir / "scores.tsv", self.dir / "all.tsv")

        return {
            p.name: p.read_text(encoding="utf-8").split("\n")[:-1]
            for p in projects_dir.iterdir()
        }

    def test_build_projects_list(self):
        actual = self._build(
            {"Tank": 500, "Berlin": 900, "Rhine": 500, "Paris": 700},
            [
                (
                    "Rhine",
                    "Germany=B-Class:High-Class",
                    "Germany=Category-Class:NA-Class",
                ),
                (
                    "Tank",
                    "Germany=C-Class:Mid-Class",
                    "Military/History=B-Class:Top-Class",
                ),
                ("Berlin", "Germany=GA-Class:Top-Class"),
                ("Paris", "France=B-Class:Top-Class"),
            ],
        )

        self.assertEqual(
            {
                # By score, equal scores by title descending, each title once.
                "Germany.tsv": ["Berlin", "Tank", "Rhine"],
                "Military_History.tsv": ["Tank"],
                "France.tsv": ["Paris"],
            },
            actual,
        )

    def test_build_projects_list_more_projects_than_open_files(self):
        # enwiki has about 2,100 projects; a container allows 1,024 open files.
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        limit = len(os.listdir("/proc/self/fd")) + 64
        resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        n = limit + 100

        actual = self._build(
            {f"Article_{i}": i for i in range(n)},
            [(f"Article_{i}", f"Project_{i}=B-Class:Low-Class") for i in range(n)],
        )

        self.assertEqual(n, len(actual))
        self.assertEqual([f"Article_{n - 1}"], actual[f"Project_{n - 1}.tsv"])


if __name__ == "__main__":
    unittest.main()
