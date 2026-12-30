from unittest.mock import patch

from wp1.base_db_test import BaseWpOneDbTest
from wp1.logic import log as logic_log
from wp1.models.wp10.log import Log


def _make_log(
    project=b"Sci",
    namespace=0,
    action=b"quality",
    article=b"Example",
    timestamp=b"20261226100000",
):
    return Log(
        l_project=project,
        l_namespace=namespace,
        l_article=article,
        l_action=action,
        l_timestamp=timestamp,
        l_old=b"Stub-Class",
        l_new=b"C-Class",
        l_revision_timestamp=b"2026-12-26T10:00:00Z",
    )


class LogicLogTest(BaseWpOneDbTest):

    def test_get_logs_escapes_glob_brackets_in_article(self):
        target = _make_log(article=b"Foo[bar]")
        distractor = _make_log(article=b"Foob")
        logic_log.insert_or_update(self.redis, target)
        logic_log.insert_or_update(self.redis, distractor)

        actual = logic_log.get_logs(self.redis, article=b"Foo[bar]")
        self.assertEqual([target], actual)

    def test_get_logs_escapes_glob_question_star_and_backslash(self):
        question = _make_log(article=b"Who?")
        bang = _make_log(article=b"Who!")
        star = _make_log(article=b"Foo*")
        star_other = _make_log(article=b"FooBar")
        slash = _make_log(article=b"Foo\\bar")
        for entry in (question, bang, star, star_other, slash):
            logic_log.insert_or_update(self.redis, entry)

        self.assertEqual([question], logic_log.get_logs(self.redis, article=b"Who?"))
        self.assertEqual([star], logic_log.get_logs(self.redis, article=b"Foo*"))
        self.assertEqual([slash], logic_log.get_logs(self.redis, article=b"Foo\\bar"))

    def test_get_logs_escapes_glob_in_project_and_action(self):
        target = _make_log(project=b"Sci[1]", action=b"qual*")
        distractor = _make_log(project=b"Sci1", action=b"quality")
        logic_log.insert_or_update(self.redis, target)
        logic_log.insert_or_update(self.redis, distractor)

        actual = logic_log.get_logs(self.redis, project=b"Sci[1]", action=b"qual*")
        self.assertEqual([target], actual)

    def test_get_logs_exact_article_excludes_colon_suffix(self):
        base = _make_log(article=b"Foo")
        suffixed = _make_log(article=b"Foo:Bar")
        logic_log.insert_or_update(self.redis, base)
        logic_log.insert_or_update(self.redis, suffixed)

        actual = logic_log.get_logs(self.redis, article=b"Foo")
        self.assertEqual([base], actual)

    def test_get_logs_exact_filters_accept_str_and_int(self):
        ns0 = _make_log(namespace=0, article=b"Foo[bar]")
        ns1 = _make_log(namespace=1, article=b"Foo[bar]")
        logic_log.insert_or_update(self.redis, ns0)
        logic_log.insert_or_update(self.redis, ns1)

        self.assertEqual(
            [ns0], logic_log.get_logs(self.redis, namespace=0, article="Foo[bar]")
        )
        self.assertEqual(
            [ns0], logic_log.get_logs(self.redis, namespace=b"0", article=b"Foo[bar]")
        )
        self.assertEqual(
            [ns1], logic_log.get_logs(self.redis, namespace="1", article=b"Foo[bar]")
        )

    def test_get_logs_exact_project_excludes_colon_suffix(self):
        base = _make_log(project=b"Sci", article=b"One")
        suffixed = _make_log(project=b"Sci:Extra", article=b"Two")
        logic_log.insert_or_update(self.redis, base)
        logic_log.insert_or_update(self.redis, suffixed)

        self.assertEqual([base], logic_log.get_logs(self.redis, project=b"Sci"))

    def test_get_logs_exact_namespace_and_action_exclude_colon_bleed(self):
        target = _make_log(project=b"Sci", namespace=0, action=b"quality", article=b"X")
        ns_bleed = _make_log(
            project=b"A:0", namespace=1, action=b"importance", article=b"Y"
        )
        action_bleed = _make_log(
            project=b"B", namespace=0, action=b"other:quality", article=b"Z"
        )
        for entry in (target, ns_bleed, action_bleed):
            logic_log.insert_or_update(self.redis, entry)

        self.assertEqual(
            sorted([target, action_bleed]),
            sorted(logic_log.get_logs(self.redis, namespace=0)),
        )
        self.assertEqual(
            [target],
            logic_log.get_logs(self.redis, action=b"quality"),
        )

    def test_get_logs_skips_expired_key_between_scan_and_hgetall(self):
        expired = _make_log(article=b"Gone")
        kept = _make_log(article=b"StillHere")
        logic_log.insert_or_update(self.redis, expired)
        logic_log.insert_or_update(self.redis, kept)

        orig_hgetall = self.redis.hgetall

        def expire_first(key):
            if b"Gone" in key:
                self.redis.delete(key)
            return orig_hgetall(key)

        with patch.object(self.redis, "hgetall", side_effect=expire_first):
            actual = logic_log.get_logs(self.redis, project=b"Sci")

        self.assertEqual([kept], actual)

    def test_get_logs_wildcard_returns_all_entries_with_special_chars(self):
        entries = [
            _make_log(article=b"Foo[bar]"),
            _make_log(article=b"Who?"),
            _make_log(article=b"Foo:Bar"),
            _make_log(article=b"Foo\\bar"),
        ]
        for entry in entries:
            logic_log.insert_or_update(self.redis, entry)

        actual = logic_log.get_logs(self.redis)
        self.assertEqual(sorted(entries), sorted(actual))
