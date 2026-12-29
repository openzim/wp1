from typing import Any

from pymysql.connections import Connection

from wp1.exceptions import Wp1FatalSelectionError
from wp1.selection.abstract_builder import AbstractBuilder


def _project_name(project: str) -> bytes:
    return project.strip().replace(" ", "_").encode("utf-8")


def _get_articles(wp10db: Connection, include: list[str], exclude: list[str]) -> bytes:
    query = """SELECT DISTINCT r.r_article
               FROM ratings r
               WHERE r.r_namespace = 0 AND r.r_project IN %s"""
    params = [[_project_name(project) for project in include]]
    if exclude:
        query += """
               AND NOT EXISTS (
                   SELECT 1 FROM ratings e
                   WHERE e.r_namespace = 0 AND e.r_article = r.r_article
                     AND e.r_project IN %s
               )"""
        params.append([_project_name(project) for project in exclude])

    with wp10db.cursor() as cursor:
        cursor.execute(query, params)
        return b"\n".join(row["r_article"] for row in cursor)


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

        return _get_articles(
            params["wp10db"], params["include"], params.get("exclude", [])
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

        projects = params["include"] + params.get("exclude", [])
        names = [_project_name(project) for project in projects]
        with params["wp10db"].cursor() as cursor:
            cursor.execute(
                "SELECT p_project FROM projects WHERE p_project IN %s", (names,)
            )
            existing = {row["p_project"] for row in cursor}

        valid: list[str] = []
        invalid: list[str] = []
        for project, name in zip(projects, names):
            if name in existing:
                valid.append(project)
            else:
                invalid.append(project)

        errors: list[str] = []
        if invalid:
            errors = ["Not all given projects exist"]

        return (valid, invalid, errors)
