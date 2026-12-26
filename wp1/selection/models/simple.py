import urllib.parse
from typing import Any

from wp1.exceptions import Wp1FatalSelectionError
from wp1.selection.abstract_builder import AbstractBuilder


class Builder(AbstractBuilder):
    """
    Model for validating and building (materializing) Simple builders.

    The 'validate' method takes in the parameters to the model in kwargs format
    and returns a tuple of three items: A list with the valid values, a list with
    the invalid values, and a list of error messages. So ([], [], []). If the
    second or third items are truthy, it is considered an error.

    The 'build' method takes in the same parameters and materializes the builder
    into a selection. This means taking those parameters and producing a newline
    separated string which represents an article list, that will be uploaded
    directly to S3-like storage as the selection contents.

    Both of these methods are called by the backend API and the AbstractBuilder
    abstract class.
    """

    MAX_LIST_SIZE = 1024 * 1024 * 10  # 10 MB
    MAX_LIST_DESC = "10 MB"
    _FORBIDDEN_CHARS = ("#", "<", ">", "[", "]", "{", "}", "|")

    def build(self, content_type: str, **params: Any) -> bytes:
        if content_type != "text/tab-separated-values":
            raise Wp1FatalSelectionError("Unrecognized content type")
        if "list" not in params:
            raise Wp1FatalSelectionError("Missing required param: list")

        # Validation errors are handled by AbstractBuilder.materialize before
        # build is called; validate is used here only to normalize the list.
        valid, _, _ = self.validate(**params)

        return "\n".join(valid).encode("utf-8")

    def _check_list_param(self, raw_list: Any) -> str | None:
        if not raw_list:
            return "Empty List"
        if not isinstance(raw_list, list) or not all(
            isinstance(item, str) for item in raw_list
        ):
            return "List parameter must be a list of strings"
        if len(("").join(raw_list)) > self.MAX_LIST_SIZE:
            return "The list was longer than %s" % self.MAX_LIST_DESC
        return None

    def _project_prefixes(self, params: dict[str, Any]) -> tuple[str, str]:
        project_domain = params.get("project")
        if not isinstance(project_domain, str) or not project_domain:
            project_domain = "en.wikipedia.org"
        return (
            f"https://{project_domain}/wiki/",
            f"https://{project_domain}/w/index.php?title=",
        )

    def _validate_item(
        self, decoded_item: str, wiki_prefix: str, index_prefix: str
    ) -> tuple[str, list[str], bool]:
        article_name = decoded_item.removeprefix(wiki_prefix).removeprefix(index_prefix)
        item_forbidden = [ch for ch in self._FORBIDDEN_CHARS if ch in decoded_item]
        is_too_long = len(article_name.encode("utf-8")) > 256
        return (article_name, item_forbidden, is_too_long)

    def validate(
        self, **params: Any
    ) -> tuple[list[str] | str, list[str] | str, list[str]]:
        list_error = self._check_list_param(params.get("list"))
        if list_error:
            return ([], [], [list_error])

        wiki_prefix, index_prefix = self._project_prefixes(params)
        invalid_article_names = []
        valid_article_names = []
        forbidden_chars = []
        errors = []
        for item in params["list"]:
            normalized = item.strip().replace(" ", "_")
            # Ignore lines that are only whitespace or that start with a comment
            if normalized == "" or normalized.startswith("#"):
                continue
            decoded_item = urllib.parse.unquote(normalized)
            article_name, item_forbidden, is_too_long = self._validate_item(
                decoded_item, wiki_prefix, index_prefix
            )
            if item_forbidden or is_too_long:
                forbidden_chars.extend(item_forbidden)
                invalid_article_names.append(decoded_item)
                if is_too_long:
                    errors.append("The list contained an item longer than 256 bytes")
            # MediaWiki treats underscores as spaces, so "_" is blank too.
            elif article_name.replace("_", " ").strip():
                valid_article_names.append(article_name)
        if forbidden_chars:
            errors.append(
                "The list contained the following invalid characters: "
                + ", ".join(forbidden_chars)
            )
        if not valid_article_names and not invalid_article_names:
            errors.append("Empty List")
        return (valid_article_names, invalid_article_names, errors)
