"""
Add z_is_scheduled column to zim_tasks table
"""

from yoyo import step

__depends__ = {"20260922_01_add_page_score_staging_tables"}

steps = [
    step(
        "ALTER TABLE zim_tasks ADD COLUMN z_is_scheduled TINYINT(1) NOT NULL DEFAULT 0",
        "ALTER TABLE zim_tasks DROP COLUMN z_is_scheduled",
    )
]
