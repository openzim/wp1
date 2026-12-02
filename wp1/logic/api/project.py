from collections import defaultdict
import logging
import re

import mwparserfromhell

from wp1 import api
from wp1.conf import get_conf
from wp1.constants import AssessmentKind
from wp1.logic import util as logic_util

logger = logging.getLogger(__name__)

config = get_conf()
CATEGORY_NS_STR = config["CATEGORY_NS"]

RE_EXTRA = re.compile(r"extra(\d)-(.+)")

# The canonical template is "Template:Release version parameters"; on enwiki
# "Template:ReleaseVersionParameters" is a redirect to it. Both must be
# recognized, since editors may transclude either.
RVP_TEMPLATE_NAMES = frozenset(
    ("Release version parameters", "ReleaseVersionParameters")
)
RE_TEMPLATE_PREFIX = re.compile(r"^\s*template\s*:", re.IGNORECASE)


def _normalize_template_name(name):
    """Normalize a template name the way MediaWiki resolves titles.

    Strips an optional "Template:" prefix, treats underscores as spaces,
    collapses runs of whitespace and uppercases the first letter.
    """
    name = RE_TEMPLATE_PREFIX.sub("", str(name))
    name = " ".join(name.replace("_", " ").split())
    return name[:1].upper() + name[1:]


def _is_rvp_template(template):
    return _normalize_template_name(template.name) in RVP_TEMPLATE_NAMES


def get_extra_assessments(project_name):
    ans = {"extra": {}}
    page_name = logic_util.category_for_project_by_kind(
        project_name, AssessmentKind.QUALITY
    ).decode("utf-8")
    logging.debug("Retrieving page %s from API", page_name)
    page = api.get_page(page_name)
    if page is None:
        return ans

    text = page.text(section=0)
    wikicode = mwparserfromhell.parse(text)

    template = None
    for candidate_template in wikicode.filter_templates():
        if _is_rvp_template(candidate_template):
            template = candidate_template
            break

    if template is None:
        return ans

    for key in ("parent", "shortname", "homepage"):
        if template.has(key):
            ans[key] = template.get(key).value.strip()

    extra = defaultdict(dict)
    for param in template.params:
        md = RE_EXTRA.match(param.name.strip())
        if md:
            extra[md.group(1)][md.group(2)] = template.get(param.name).value.strip()

    for num_str, params in extra.items():
        if (
            "title" not in params
            or "type" not in params
            or "category" not in params
            or "ranking" not in params
        ):
            continue

        category = (
            params["category"].replace("%s:" % CATEGORY_NS_STR, "").replace(" ", "_")
        )
        params["category"] = category
        ans["extra"][category] = params

    return ans
