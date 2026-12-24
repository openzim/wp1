"""
Widen projects.p_parent to 255 bytes, like p_wikipage and p_shortname
"""

from yoyo import step

__depends__ = {"20260922_01_add_page_score_staging_tables"}

steps = [
    step(
        "ALTER TABLE projects MODIFY COLUMN p_parent VARBINARY(255) DEFAULT NULL",
        "ALTER TABLE projects MODIFY COLUMN p_parent VARBINARY(63) DEFAULT NULL",
    )
]
