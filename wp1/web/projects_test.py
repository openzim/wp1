from datetime import datetime
import json
from unittest.mock import patch

from wp1.logic import project as logic_project
from wp1.web.app import create_app
from wp1.web.base_web_testcase import BaseWebTestcase
from wp1.config import override_settings
from wp1.environment import Environment


class ProjectTest(BaseWebTestcase):
    USER = {
        "access_token": "access_token",
        "identity": {"username": "WP1_user", "sub": "1234"},
    }
    EXPECTED_CATEGORY_LINKS = {
        "A-Class": {
            "href": "https://en.wikipedia.org/wiki/Category:A-Class_Project_0_articles",
            "text": "A",
        },
        "Assessed-Class": "Assessed",
        "B-Class": {
            "href": "https://en.wikipedia.org/wiki/Category:B-Class_Project_0_articles",
            "text": "B",
        },
        "FA-Class": {
            "href": "https://en.wikipedia.org/wiki/Category:FA-Class_Project_0_articles",
            "text": "FA",
        },
        "High-Class": {
            "href": "https://en.wikipedia.org/wiki/Category:High-Class_Project_0_articles",
            "text": "High",
        },
        "Low-Class": {
            "href": "https://en.wikipedia.org/wiki/Category:Low-Class_Project_0_articles",
            "text": "Low",
        },
        "Unassessed-Class": "'''Unassessed'''",
    }
    EXPECTED_CATEGORY_LINKS_SORTED = {
        "quality": {
            "A-Class": {
                "href": "https://en.wikipedia.org/wiki/Category:A-Class_Project_0_articles",
                "text": "A",
            },
            "Assessed-Class": "Assessed",
            "B-Class": {
                "href": "https://en.wikipedia.org/wiki/Category:B-Class_Project_0_articles",
                "text": "B",
            },
            "FA-Class": {
                "href": "https://en.wikipedia.org/wiki/Category:FA-Class_Project_0_articles",
                "text": "FA",
            },
            "Unassessed-Class": "'''Unassessed'''",
        },
        "importance": {
            "High-Class": {
                "href": "https://en.wikipedia.org/wiki/Category:High-Class_Project_0_articles",
                "text": "High",
            },
            "Low-Class": {
                "href": "https://en.wikipedia.org/wiki/Category:Low-Class_Project_0_articles",
                "text": "Low",
            },
            "Unassessed-Class": "No-Importance",
        },
    }

    def setUp(self):
        super().setUp()
        projects = []
        for i in range(101):
            projects.append(
                {
                    "p_project": b"Project %s" % str(i).encode("utf-8"),
                    "p_timestamp": b"20181225000000",
                    "p_count": 150,
                }
            )

        ratings = []
        categories = set()
        for i in range(25):
            for quality in ("FA-Class", "A-Class", "B-Class"):
                categories.add(
                    (
                        "Project 0",
                        "quality",
                        quality,
                        quality,
                        "%s_Project_0_articles" % quality,
                        100,
                    )
                )
                for importance in ("High-Class", "Low-Class"):
                    categories.add(
                        (
                            "Project 0",
                            "importance",
                            importance,
                            importance,
                            "%s_Project_0_articles" % importance,
                            100,
                        )
                    )
                    ratings.append(
                        {
                            "r_project": "Project 0",
                            "r_namespace": 0,
                            "r_article": "%s_%s_%s" % (quality, importance, i),
                            "r_score": 0,
                            "r_quality": quality,
                            "r_quality_timestamp": "20191225T00:00:00",
                            "r_importance": importance,
                            "r_importance_timestamp": "20191226T00:00:00",
                        }
                    )
                    ratings.append(
                        {
                            "r_project": "Project 1",
                            "r_namespace": 0,
                            "r_article": "%s_%s_%s" % (quality, importance, i),
                            "r_score": 0,
                            "r_quality": quality,
                            "r_quality_timestamp": "20191225T00:00:00",
                            "r_importance": importance,
                            "r_importance_timestamp": "20191226T00:00:00",
                        }
                    )

        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO projects (p_project, p_timestamp, p_count) "
                "VALUES (%(p_project)s, %(p_timestamp)s, %(p_count)s)",
                projects,
            )
            cursor.executemany(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES "
                "(%(r_project)s, %(r_namespace)s, %(r_article)s, %(r_score)s, "
                " %(r_quality)s, %(r_quality_timestamp)s, %(r_importance)s, "
                " %(r_importance_timestamp)s)",
                ratings,
            )
            cursor.executemany(
                "INSERT INTO categories VALUES (%s, %s, %s, %s, %s, %s)",
                list(categories),
            )
        self.wp10db.commit()

    def test_list(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/")
            data = json.loads(rv.data)
            self.assertEqual(101, len(data))

    def test_list_excludes_empty_projects(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO projects (p_project, p_timestamp, p_count) "
                "VALUES ('Empty_Redirect_Project', '20100101000000', 0)"
            )
        self.wp10db.commit()

        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/")
            data = json.loads(rv.data)
            self.assertEqual(101, len(data))
            self.assertNotIn(
                "Empty Redirect Project", [project["name"] for project in data]
            )

    def test_individual_project(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertEqual(2, len(data))

    def test_individual_project_404(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Fee Fa Fo Project")
            self.assertEqual("404 NOT FOUND", rv.status)
            self.assertEqual(
                {"error": "Project with name Fee Fa Fo Project not found"},
                rv.get_json(),
            )

    def test_count(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/count")
            data = json.loads(rv.data)
            self.assertEqual(101, data["count"])

    def test_count_excludes_empty_projects(self):
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO projects (p_project, p_timestamp, p_count) "
                "VALUES ('Empty_Redirect_Project', '20100101000000', 0)"
            )
        self.wp10db.commit()

        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/count")
            data = json.loads(rv.data)
            self.assertEqual(101, data["count"])

    def test_assessments(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/assessments")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            # setUp seeds 150 ratings each for Project 0 and Project 1, all with
            # assessed qualities (FA/A/B-Class) and none unassessed. The endpoint
            # returns [project, unassessed, assessed] tuples; the two projects
            # tie at 0 unassessed, so sort before comparing.
            self.assertEqual(
                [["Project 0", 0, 150], ["Project 1", 0, 150]],
                sorted(data),
            )

    def test_assessments_served_from_cache(self):
        with self.override_db(self.app), self.app.test_client() as client:
            first = json.loads(client.get("/v1/projects/assessments").data)

            # Add an unassessed rating *after* the first request populated the
            # cache. A cached response will not reflect it; an uncached one would.
            with self.wp10db.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO ratings "
                    "(r_project, r_namespace, r_article, r_score, r_quality, "
                    " r_quality_timestamp, r_importance, r_importance_timestamp) "
                    "VALUES ('Project 0', 0, 'Brand_New', 0, 'Unassessed-Class', "
                    " '20191225T00:00:00', 'Low-Class', '20191226T00:00:00')"
                )
            self.wp10db.commit()

            second = json.loads(client.get("/v1/projects/assessments").data)

            self.assertEqual(first, second)

    def test_table(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 1/table")
            data = json.loads(rv.data)
            self.assertTrue("data" in data["table_data"])

    def test_table_404(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Foo Fake Project/table")
            self.assertEqual("404 NOT FOUND", rv.status)

    def test_articles_ok(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles")
            self.assertEqual("200 OK", rv.status)

    def test_articles_returned(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles")
            data = json.loads(rv.data)

            # Currently limited to 100 items
            self.assertEqual(100, len(data["articles"]))

    def test_articles_quality_only(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?quality=FA-Class")
            data = json.loads(rv.data)

            # Currently limited to 100 items
            self.assertEqual(50, len(data["articles"]))
            for article in data["articles"]:
                self.assertEqual("FA-Class", article["quality"])

    def test_articles_importance_only(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?importance=High-Class")
            data = json.loads(rv.data)

            self.assertEqual(75, len(data["articles"]))
            for article in data["articles"]:
                self.assertEqual("High-Class", article["importance"])

    def test_articles_quality_importance(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?quality=A-Class&importance=Low-Class"
            )
            data = json.loads(rv.data)

            self.assertEqual(25, len(data["articles"]))
            for article in data["articles"]:
                self.assertEqual("Low-Class", article["importance"])
                self.assertEqual("A-Class", article["quality"])

    def test_articles_no_results(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?quality=Foo-Bar&importance=Low-Class"
            )
            self.assertEqual("200 OK", rv.status)
            data = json.loads(rv.data)
            self.assertEqual(0, len(data["articles"]))

    def test_articles_pagination(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles")
            self.assertEqual("200 OK", rv.status)
            data = json.loads(rv.data)

            self.assertEqual(1, data["pagination"]["page"])
            self.assertEqual(150, data["pagination"]["total"])
            self.assertEqual(2, data["pagination"]["total_pages"])

    def test_articles_page_2(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?page=2")
            self.assertEqual("200 OK", rv.status)
            data = json.loads(rv.data)
            self.assertEqual(50, len(data["articles"]))

    def test_articles_num_rows(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?page=2&numRows=25")
            self.assertEqual("200 OK", rv.status)
            data = json.loads(rv.data)
            self.assertEqual(25, len(data["articles"]))

    def test_articles_404(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Foo Fake Project/articles")
            self.assertEqual("404 NOT FOUND", rv.status)

    def test_project_with_slash_in_name(self):
        # Project names can contain slashes, as in AC/DC or C/C++.
        with self.wp10db.cursor() as cursor:
            cursor.execute(
                "INSERT INTO projects (p_project, p_timestamp, p_count)"
                " VALUES ('AC/DC', '20181225000000', 1)"
            )
            cursor.execute(
                "INSERT INTO ratings (r_project, r_namespace, r_article, r_score,"
                " r_quality, r_quality_timestamp, r_importance,"
                " r_importance_timestamp) VALUES ('AC/DC', 0, 'Back_in_Black', 0,"
                " 'FA-Class', '20191225T00:00:00', 'High-Class',"
                " '20191226T00:00:00')"
            )
        self.wp10db.commit()

        with self.override_db(self.app), self.app.test_client() as client:
            for name in ("AC/DC", "AC%2FDC"):
                with self.subTest(name=name):
                    rv = client.get("/v1/projects/%s" % name)
                    self.assertEqual("200 OK", rv.status)
                    self.assertEqual("AC/DC", json.loads(rv.data)["name"])

                    rv = client.get("/v1/projects/%s/table" % name)
                    self.assertEqual("200 OK", rv.status)

                    rv = client.get("/v1/projects/%s/category_links" % name)
                    self.assertEqual("200 OK", rv.status)

                    rv = client.get("/v1/projects/%s/articles" % name)
                    self.assertEqual("200 OK", rv.status)
                    self.assertEqual(
                        ["Back in Black"],
                        [a["article"] for a in json.loads(rv.data)["articles"]],
                    )

                    # The routes with two-segment suffixes must not be
                    # swallowed by a shorter route's greedy project name.
                    rv = client.get("/v1/projects/%s/articles/random" % name)
                    self.assertEqual("200 OK", rv.status)
                    self.assertIn("title=Back%20in%20Black", json.loads(rv.data))

                    rv = client.get("/v1/projects/%s/category_links/sorted" % name)
                    self.assertEqual("200 OK", rv.status)

                    rv = client.get("/v1/projects/%s/update/time" % name)
                    self.assertEqual("200 OK", rv.status)
                    self.assertIn("next_update_time", json.loads(rv.data))

                    rv = client.get("/v1/projects/%s/update/progress" % name)
                    self.assertEqual("200 OK", rv.status)
                    self.assertIn("queue", json.loads(rv.data))

    def test_articles_400_invalid_page(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?page=foo")
            self.assertEqual("400 BAD REQUEST", rv.status)

        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?page=-5")
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_articles_404_project_b(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?projectB=Foo")
            self.assertEqual("404 NOT FOUND", rv.status)

    def test_articles_project_b(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?projectB=Project 1")
            self.assertEqual("200 OK", rv.status)

    def test_articles_project_b_quality_left(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?quality=A-Class&projectB=Project 1"
            )
            self.assertEqual("200 OK", rv.status)

    def test_articles_project_b_quality_right(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?qualityB=A-Class&projectB=Project 1"
            )
            self.assertEqual("200 OK", rv.status)

    def test_articles_project_b_quality_right_assessed(self):
        with self.wp10db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO ratings "
                "(r_project, r_namespace, r_article, r_score, r_quality, "
                " r_quality_timestamp, r_importance, r_importance_timestamp) "
                "VALUES (%s, 0, 'Only_B_Unassessed', 0, %s, "
                " '20191225T00:00:00', 'Low-Class', '20191226T00:00:00')",
                [
                    ("Project 0", "FA-Class"),
                    ("Project 1", "Unassessed-Class"),
                ],
            )
        self.wp10db.commit()

        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?projectB=Project 1&qualityB=Assessed-Class&numRows=500"
            )
            self.assertEqual("200 OK", rv.status)
            data = json.loads(rv.data)
            self.assertEqual(150, data["pagination"]["total"])
            self.assertEqual(150, len(data["articles"]))
            for _, article_b in data["articles"]:
                self.assertNotEqual("Only B Unassessed", article_b["article"])
                self.assertNotEqual("Unassessed-Class", article_b["quality"])

    def test_articles_project_b_quality_both(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?quality=A-Class&qualityB=A-Class&projectB=Project 1"
            )
            self.assertEqual("200 OK", rv.status)

    def test_articles_project_b_importance_left(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?importance=A-Class&projectB=Project 1"
            )
            self.assertEqual("200 OK", rv.status)

    def test_articles_project_b_importance_right(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?importanceB=A-Class&projectB=Project 1"
            )
            self.assertEqual("200 OK", rv.status)

    def test_articles_project_b_importance_both(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?importance=A-Class&importanceB=A-Class&projectB=Project 1"
            )
            self.assertEqual("200 OK", rv.status)

    def test_articles_tsv(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?format=tsv")
            self.assertEqual("200 OK", rv.status)
            self.assertTrue(rv.content_type.startswith("text/tab-separated-values"))
            self.assertEqual(
                'attachment; filename="Project0_articles.enwiki.tsv"',
                rv.headers["Content-Disposition"],
            )

            lines = rv.data.decode("utf-8").splitlines()
            self.assertEqual(
                "article\tarticle_link\timportance\timportance_updated"
                "\tquality\tquality_updated",
                lines[0],
            )
            # All 150 articles are returned, not just the first page of 100.
            self.assertEqual(151, len(lines))
            for line in lines[1:]:
                self.assertEqual(6, len(line.split("\t")))

    def test_articles_tsv_quality_filter(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?format=tsv&quality=FA-Class"
            )
            self.assertEqual("200 OK", rv.status)

            lines = rv.data.decode("utf-8").splitlines()
            self.assertEqual(51, len(lines))
            for line in lines[1:]:
                self.assertEqual("FA-Class", line.split("\t")[4])

    def test_articles_tsv_400_project_b(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles?format=tsv&projectB=Project 1"
            )
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_articles_tsv_format_json(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?format=json")
            self.assertEqual("200 OK", rv.status)
            data = json.loads(rv.data)
            self.assertEqual(100, len(data["articles"]))

    def test_articles_400_invalid_format(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles?format=csv")
            self.assertEqual("400 BAD REQUEST", rv.status)

    def test_random_article(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles/random")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertIsInstance(data, str)

    def test_random_quality_only(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/articles/random?quality=FA-Class")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertIsInstance(data, str)
            self.assertIn("FA-Class", data)

    def test_random_importance_only(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles/random?importance=High-Class"
            )
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertIsInstance(data, str)
            self.assertIn("High-Class", data)

    def test_random_quality_importance(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles/random?quality=A-Class&importance=Low-Class"
            )
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertIsInstance(data, str)
            self.assertIn("A-Class", data)
            self.assertIn("Low-Class", data)

    def test_random_assessed_quality(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles/random?quality=Assessed-Class"
            )
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertIsInstance(data, str)

    def test_random_no_results(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get(
                "/v1/projects/Project 0/articles/random?quality=Foo-Bar&importance=Low-Class"
            )
            self.assertEqual("204 NO CONTENT", rv.status)
            self.assertEqual(rv.data, b"")

    def test_random_article_404(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Foo Fake Project/articles/random")
            self.assertEqual("404 NOT FOUND", rv.status)

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.queues.utcnow", return_value=datetime(2018, 12, 25, 5, 55, 55))
    def test_update(self, patched_now):
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post("/v1/projects/Project 0/update")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertEqual("2018-12-25 06:55 UTC", data["next_update_time"])

    @override_settings(ENV=Environment.PRODUCTION)
    def test_update_unauthorized_user(self):
        with self.app.test_client() as client:
            rv = client.post("/v1/projects/Project 0/update")
        self.assertEqual("401 UNAUTHORIZED", rv.status)

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.queues.utcnow", return_value=datetime(2018, 12, 25, 5, 55, 55))
    def test_update_404(self, patched_now):
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post("/v1/projects/Foo Bar Baz/update")
            self.assertEqual("404 NOT FOUND", rv.status)

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.queues.utcnow", return_value=datetime(2018, 12, 25, 5, 55, 55))
    def test_update_second_time_fails(self, patched_now):
        with self.override_db(self.app):
            with self.app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["user"] = self.USER
                rv = client.post("/v1/projects/Project 0/update")
                self.assertEqual("200 OK", rv.status)

                data = json.loads(rv.data)
                self.assertEqual("2018-12-25 06:55 UTC", data["next_update_time"])

                rv = client.post("/v1/projects/Project 0/update")
                self.assertEqual("400 BAD REQUEST", rv.status)

                data = json.loads(rv.data)
                self.assertEqual("2018-12-25 06:55 UTC", data["next_update_time"])

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.queues.utcnow", return_value=datetime(2018, 12, 25, 5, 55, 55))
    def test_update_time(self, patched_now):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/update/time")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertEqual(None, data["next_update_time"])

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.queues.utcnow", return_value=datetime(2018, 12, 25, 5, 55, 55))
    def test_update_time_404(self, patched_now):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Foo Bar Baz/update/time")
            self.assertEqual("404 NOT FOUND", rv.status)

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.queues.utcnow", return_value=datetime(2018, 12, 25, 5, 55, 55))
    def test_update_time_active(self, patched_now):
        with self.override_db(self.app):
            with self.app.test_client() as client:
                with client.session_transaction() as sess:
                    sess["user"] = self.USER
                rv = client.post("/v1/projects/Project 0/update")
                self.assertEqual("200 OK", rv.status)

                data = json.loads(rv.data)
                self.assertEqual("2018-12-25 06:55 UTC", data["next_update_time"])

                rv = client.get("/v1/projects/Project 0/update/time")
                self.assertEqual("200 OK", rv.status)

                data = json.loads(rv.data)
                self.assertEqual("2018-12-25 06:55 UTC", data["next_update_time"])

    def test_update_progress_empty(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/update/progress")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertIsNone(data["queue"])
            self.assertIsNone(data["job"])

    @override_settings(ENV=Environment.PRODUCTION)
    def test_update_progress(self):
        with self.override_db(self.app), self.app.test_client() as client:
            with client.session_transaction() as sess:
                sess["user"] = self.USER
            rv = client.post("/v1/projects/Project 0/update")
            self.assertEqual("200 OK", rv.status)

            rv = client.get("/v1/projects/Project 0/update/progress")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertIsNone(data["job"])
            self.assertEqual({"status": "queued"}, data["queue"])

    @override_settings(ENV=Environment.PRODUCTION)
    def test_update_progress_404(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Foo Bar Baz/update/progress")
            self.assertEqual("404 NOT FOUND", rv.status)

    @override_settings(ENV=Environment.PRODUCTION)
    def test_update_progress_return_job_progress(self):
        with self.override_db(self.app), self.app.test_client() as client:
            expected_total = 100
            expected_progress = 25

            key = logic_project._project_progress_key(b"Project 0")
            self.redis.hset(key, "work", expected_total)
            self.redis.hset(key, "progress", expected_progress)

            rv = client.get("/v1/projects/Project 0/update/progress")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertEqual(expected_total, data["job"]["total"])
            self.assertEqual(expected_progress, data["job"]["progress"])

    @override_settings(ENV=Environment.PRODUCTION)
    @patch("wp1.web.projects.logic_project.get_project_progress")
    def test_update_progress_progress_not_ints(self, patched_progress):
        patched_progress.return_value = (b"a", b"b")

        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/update/progress")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertEqual(0, data["job"]["progress"])
            self.assertEqual(0, data["job"]["total"])

    def test_category_links(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/category_links")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertEqual(self.EXPECTED_CATEGORY_LINKS, data)

    def test_category_links_404(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Foo Bar Baz/category_links")
            self.assertEqual("404 NOT FOUND", rv.status)

    def test_category_links_sorted(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Project 0/category_links/sorted")
            self.assertEqual("200 OK", rv.status)

            data = json.loads(rv.data)
            self.assertEqual(self.EXPECTED_CATEGORY_LINKS_SORTED, data)

    def test_category_links_sorted_404(self):
        with self.override_db(self.app), self.app.test_client() as client:
            rv = client.get("/v1/projects/Foo Bar Baz/category_links/sorted")
            self.assertEqual("404 NOT FOUND", rv.status)
