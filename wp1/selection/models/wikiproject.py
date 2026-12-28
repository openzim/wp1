from typing import Any

from pymysql.connections import Connection

from wp1.exceptions import Wp1FatalSelectionError
from wp1.selection.abstract_builder import AbstractBuilder


def _get_articles_for_project(wp10db: Connection, project: str) -> list[str]:
    with wp10db.cursor() as cursor:
        cursor.execute(
            "SELECT r_article FROM ratings WHERE r_namespace = 0 AND r_project = %s",
            (project.strip().replace(" ", "_"),),
        )
        return [row["r_article"].decode("utf-8") for row in cursor.fetchall()]


def _project_exists(wp10db: Connection, project: str) -> bool:
    with wp10db.cursor() as cursor:
        cursor.execute(
            "SELECT 1 FROM projects WHERE p_project = %s",
            (project.replace(" ", "_").encode("utf-8"),),
        )
        return cursor.fetchone() is not None


class Builder(AbstractBuilder):

    def build(self, content_type: str, **params: Any) -> bytes:
        if content_type != "text/tab-separated-values":
            raise Wp1FatalSelectionError("Unrecognized content type")
        if "wp10db" not in params:
            raise Wp1FatalSelectionError("Missing param `wp10db`")
        if "include" not in params:
            raise Wp1FatalSelectionError("Missing param `include`")
        if not params["include"]:
            raise Wp1FatalSelectionError(
                "Cannot create selection with empty `include` list"
            )

        included_articles: set[str] = set()
        for project in params["include"]:
            included_articles.update(
                _get_articles_for_project(params["wp10db"], project)
            )

        excluded_articles: set[str] = set()
        for project in params.get("exclude", []):
            excluded_articles.update(
                _get_articles_for_project(params["wp10db"], project)
            )

        return "\n".join(included_articles.difference(excluded_articles)).encode(
            "utf-8"
        )

    def validate(
        self, **params: Any
    ) -> tuple[list[str] | str, list[str] | str, list[str]]:
        if "wp10db" not in params:
            raise Wp1FatalSelectionError("Cannot validate without param `wp10db`")
        if "include" not in params or not params["include"]:
            return ([], [], ["Missing articles to include"])
        for kind in ("include", "exclude"):
            value = params.get(kind, [])
            if not isinstance(value, list) or not all(
                isinstance(item, str) for item in value
            ):
                return ([], [], ["The %s parameter must be a list of strings" % kind])

        valid: list[str] = []
        invalid: list[str] = []
        for project in params["include"] + params.get("exclude", []):
            if _project_exists(params["wp10db"], project):
                valid.append(project)
            else:
                invalid.append(project)

        errors: list[str] = []
        if invalid:
            errors = ["Not all given projects exist"]

        return (valid, invalid, errors)
