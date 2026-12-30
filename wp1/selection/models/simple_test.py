import unittest
from unittest.mock import MagicMock

from wp1.base_db_test import BaseWpOneDbTest, get_first_selection
from wp1.exceptions import Wp1FatalSelectionError
from wp1.models.wp10.builder import Builder
from wp1.selection.models.simple import Builder as SimpleBuilder


class SimpleBuilderTest(BaseWpOneDbTest):
    valid_items = [
        "Eiffel_Tower     ",
        "Statue of Liberty",
        "https://en.wikipedia.org/wiki/Liberty_(personification)",
        "https://en.wikipedia.org/w/index.php?title=Libertas",
        "https://en.wikipedia.org/w/index.php?title=%E2%88%9E",
        "George-%C3%89tienne_Cartier_Monument",
    ]

    invalid_items = [
        "This is supposedly an article \
name but its way too long to actually be \
one because it contains more than 256 characters \
which is not allowed in article titles and \
it just runs on forever, it doesnt even have \
underscores and looks more like a long paragraph \
of text than an actual article name.",
        "Not_an_<article_name>",
        "https://en.wikipedia.org/wiki/Liberty#Philosophy",
    ]

    params = {
        "list": [
            *valid_items,
            *invalid_items,
        ]
    }

    def setUp(self):
        super().setUp()
        self.s3 = MagicMock()
        self.builder = Builder(
            b_id=b"1a-2b-3c-4d",
            b_name=b"Simple Builder",
            b_user_id=1234,
            b_project=b"en.wikipedia.fake",
            b_model=b"wp1.selection.models.simple",
            b_params='{"list":["a","b","c"]}',
        )

    def test_materialize(self):
        simple_test_builder = SimpleBuilder()
        simple_test_builder.materialize(
            self.s3, self.wp10db, self.builder, "text/tab-separated-values", 1
        )
        actual = get_first_selection(self.wp10db)
        self.assertEqual(actual.s_content_type, b"text/tab-separated-values")
        self.assertEqual(actual.s_builder_id, b"1a-2b-3c-4d")

    def test_build(self):
        simple_test_builder = SimpleBuilder()
        params = {"list": ["Eiffel_Tower", "Statue of Liberty", "Libertas"]}
        actual = simple_test_builder.build("text/tab-separated-values", **params)
        self.assertEqual(b"Eiffel_Tower\nStatue_of_Liberty\nLibertas", actual)

    def test_build_ignores_blank_url_titles(self):
        params = {
            "list": ["Mars", "https://en.wikipedia.org/wiki/%20", "Venus"],
        }
        actual = SimpleBuilder().build("text/tab-separated-values", **params)
        self.assertEqual(b"Mars\nVenus", actual)

    def test_build_unrecognized_content_type(self):
        simple_test_builder = SimpleBuilder()
        with self.assertRaises(Wp1FatalSelectionError):
            simple_test_builder.build("invalid_content_type", **self.params)

    def test_build_incorrect_params(self):
        simple_test_builder = SimpleBuilder()
        params = {"items": ["Eiffel_Tower", "Statue of Liberty", "Libertas"]}
        with self.assertRaises(Wp1FatalSelectionError):
            simple_test_builder.build("text/tab-separated-values", **params)

    def test_build_ignores_unwanted_params(self):
        simple_test_builder = SimpleBuilder()
        params = {
            "list": ["Eiffel_Tower", "Statue of Liberty", "Libertas"],
            "project": "project_name",
        }
        actual = simple_test_builder.build("text/tab-separated-values", **params)
        self.assertEqual(b"Eiffel_Tower\nStatue_of_Liberty\nLibertas", actual)

    def test_build_ignores_comments(self):
        simple_test_builder = SimpleBuilder()
        expected = b"Eiffel_Tower\nStatue_of_Liberty\nLiberty_(personification)"
        params = {
            "list": [
                "# Starting with a comment",
                "\n",
                "Eiffel_Tower",
                "# Comment here",
                "# Consecutive comments",
                "Statue_of_Liberty",
                "###Comment with lots of #",
                "Liberty_(personification)",
                "#Ending with a comment#",
            ]
        }
        actual = simple_test_builder.build("text/tab-separated-values", **params)
        self.assertEqual(expected, actual)

    def test_build_ignores_whitespace(self):
        simple_test_builder = SimpleBuilder()
        expected = b"Eiffel_Tower\nStatue_of_Liberty\nLiberty_(personification)"
        params = {
            "list": [
                "\n",
                "  Eiffel_Tower",
                "\n\t  \n  \t",
                "Statue_of_Liberty  ",
                "   ",
                "Liberty_(personification)",
                "\n\n\n",
            ],
        }
        actual = simple_test_builder.build("text/tab-separated-values", **params)
        self.assertEqual(expected, actual)

    def test_build_decodes_utf8_and_url_encoding(self):
        simple_test_builder = SimpleBuilder()
        expected = "\n".join(
            [
                "Eiffel_Tower",
                "Statue_of_Liberty",
                "Liberty_(personification)",
                "Libertas",
                "∞",
                "George-Étienne_Cartier_Monument",
            ]
        ).encode("utf-8")
        actual = simple_test_builder.build(
            "text/tab-separated-values", list=self.valid_items
        )
        self.assertEqual(expected, actual)

    def test_materialize_disallows_invalid(self):
        simple_test_builder = SimpleBuilder()
        self.builder.b_params = '{"list":["Foo#Bar"]}'
        simple_test_builder.materialize(
            self.s3, self.wp10db, self.builder, "text/tab-separated-values", 1
        )
        actual = get_first_selection(self.wp10db)
        self.assertEqual(b"CAN_RETRY", actual.s_status)

    def test_validate_items(self):
        simple_builder_test = SimpleBuilder()
        expected = (
            [
                "Eiffel_Tower",
                "Statue_of_Liberty",
                "Liberty_(personification)",
                "Libertas",
                "∞",
                "George-Étienne_Cartier_Monument",
            ],
            [
                "This_is_supposedly_an_article_name_but_"
                "its_way_too_long_to_actually_be_one_"
                "because_it_contains_more_than_256_characters"
                "_which_is_not_allowed_in_article_titles_and_"
                "it_just_runs_on_forever,_it_doesnt_even_have_"
                "underscores_and_looks_more_like_a_long_paragraph"
                "_of_text_than_an_actual_article_name.",
                "Not_an_<article_name>",
                "https://en.wikipedia.org/wiki/Liberty#Philosophy",
            ],
            [
                "The list contained an item longer than 256 bytes",
                "The list contained the following invalid characters: <, >, #",
            ],
        )
        actual = simple_builder_test.validate(**self.params)
        self.assertEqual(expected, actual)

    def test_validate_empty_items(self):
        simple_test_builder = SimpleBuilder()
        for items in (
            [],
            ["   "],
            ["# Heading"],
            ["# Heading", "   "],
            ["https://en.wikipedia.org/wiki/"],
            ["https://en.wikipedia.org/w/index.php?title="],
            ["https://en.wikipedia.org/wiki/_"],
            ["https://en.wikipedia.org/wiki/%20%5F"],
        ):
            with self.subTest(items=items):
                actual = simple_test_builder.validate(list=items)
                self.assertEqual(([], [], ["Empty List"]), actual)

    def test_materialize_disallows_comment_only_list(self):
        self.builder.b_params = '{"list":["# Heading","   "]}'
        SimpleBuilder().materialize(
            self.s3, self.wp10db, self.builder, "text/tab-separated-values", 1
        )
        actual = get_first_selection(self.wp10db)
        self.assertEqual(b"CAN_RETRY", actual.s_status)
        self.s3.upload_fileobj.assert_not_called()

    def test_validate_whitespace_lines_ignored(self):
        simple_builder_test = SimpleBuilder()
        expected = (
            ["Eiffel_Tower", "Statue_of_Liberty", "Liberty_(personification)"],
            [],
            [],
        )
        params = {
            "list": [
                "\n",
                "  Eiffel_Tower",
                "\n\t  \n  \t",
                "Statue_of_Liberty  ",
                "   ",
                "Liberty_(personification)",
                "\n\n\n",
            ],
            "project": "project_name",
        }
        actual = simple_builder_test.validate(**params)
        self.assertEqual(expected, actual)

    def test_validate_comments_ignored(self):
        simple_builder_test = SimpleBuilder()
        expected = (
            ["Eiffel_Tower", "Statue_of_Liberty", "Liberty_(personification)"],
            [],
            [],
        )
        params = {
            "list": [
                "# Starting with a comment",
                "\n",
                "Eiffel_Tower",
                "# Comment here",
                "# Consecutive comments",
                "Statue_of_Liberty",
                "###Comment with lots of #",
                "Liberty_(personification)",
                "#Ending with a comment#",
            ],
            "project": "project_name",
        }
        actual = simple_builder_test.validate(**params)
        self.assertEqual(expected, actual)

    def test_validate_list_size_counts_utf8_bytes_and_newlines(self):
        builder = SimpleBuilder()
        builder.MAX_LIST_SIZE = 10

        self.assertEqual(
            (["Nice", "Léon"], [], []),
            builder.validate(list=["Nice", "Léon"]),
        )
        self.assertEqual(
            ([], [], ["The list was longer than %s" % builder.MAX_LIST_DESC]),
            builder.validate(list=["Paris", "Léon"]),
        )

    def test_validate_max_size(self):
        simple_builder_test = SimpleBuilder()
        expected = (
            [],
            [],
            ["The list was longer than %s" % SimpleBuilder.MAX_LIST_DESC],
        )
        junk_list = []
        for _ in range(SimpleBuilder.MAX_LIST_SIZE // 10 + 1):
            junk_list.append("abcdefghij0123456789")
        params = {
            "list": junk_list,
            "project": "project_name",
        }
        actual = simple_builder_test.validate(**params)
        self.assertEqual(expected, actual)

    def test_validate_article_urls_with_query_parameters(self):
        params = {
            "list": [
                "https://de.wikipedia.org/wiki/AC/DC?oldid=123",
                "https://de.wikipedia.org/w/index.php?title=Marie_Curie&oldid=456",
                "https://de.wikipedia.org/wiki/What%3F?oldid=789",
                "Who?",
            ],
            "project": "de.wikipedia.org",
        }
        actual = SimpleBuilder().validate(**params)
        self.assertEqual((["AC/DC", "Marie_Curie", "What?", "Who?"], [], []), actual)

    def test_validate_index_php_title_plus_becomes_underscore(self):
        actual = SimpleBuilder().validate(
            list=[
                "https://en.wikipedia.org/w/index.php?title=Marie+Curie&oldid=1",
                "https://en.wikipedia.org/w/index.php?title=C%2B%2B&oldid=2",
            ]
        )
        self.assertEqual((["Marie_Curie", "C++"], [], []), actual)

    def test_validate_checks_title_length_without_url_prefix(self):
        title = "a" * 240
        actual = SimpleBuilder().validate(
            list=[f"https://en.wikipedia.org/wiki/{title}"]
        )
        self.assertEqual(([title], [], []), actual)

    def test_non_en_url_stripping(self):
        simple_builder_test = SimpleBuilder()
        expected = (["Portugal", "Europa", "Marie_Curie"], [], [])
        params = {
            "list": [
                "https://de.wikipedia.org/wiki/Portugal",
                "https://de.wikipedia.org/wiki/Europa",
                "https://de.wikipedia.org/w/index.php?title=Marie_Curie",
            ],
            "project": "de.wikipedia.org",
        }
        actual = simple_builder_test.validate(**params)
        self.assertEqual(expected, actual)

    def test_validate_missing_or_invalid_list(self):
        simple_builder_test = SimpleBuilder()
        self.assertEqual(([], [], ["Empty List"]), simple_builder_test.validate())
        self.assertEqual(
            ([], [], ["Empty List"]), simple_builder_test.validate(list=None)
        )
        for bad_list in ("Eiffel_Tower", 123, {"a": 1}, ["Valid", 123]):
            with self.subTest(bad_list=bad_list):
                self.assertEqual(
                    ([], [], ["List parameter must be a list of strings"]),
                    simple_builder_test.validate(list=bad_list),
                )

    def test_validate_long_article_url_strips_prefix_before_length_check(self):
        simple_builder_test = SimpleBuilder()
        valid_title = "A" * 245
        too_long_title = "B" * 257
        wiki_url = f"https://en.wikipedia.org/wiki/{valid_title}"
        index_url = f"https://en.wikipedia.org/w/index.php?title={valid_title}"
        too_long_url = f"https://en.wikipedia.org/wiki/{too_long_title}"

        actual = simple_builder_test.validate(
            list=[wiki_url, index_url, too_long_url], project="en.wikipedia.org"
        )
        self.assertEqual(
            (
                [valid_title, valid_title],
                [too_long_url],
                ["The list contained an item longer than 256 bytes"],
            ),
            actual,
        )
