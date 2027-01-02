#!/bin/bash

# Run ty type checking against the subset of files that are fully annotated.
#
# Add a file to TYPED_FILES once it has type hints throughout. CI invokes
# this script directly, so updates here are the single source of truth.
#
# Usage:
#   ./scripts/util/check_types.sh              # check all files in TYPED_FILES
#   ./scripts/util/check_types.sh wp1/foo.py   # check a specific file (overrides the list)

set -e

cd "$(dirname "$0")/../.."

TYPED_FILES=(
  wp1/models/wp10/builder.py
  wp1/models/wp10/category.py
  wp1/models/wp10/log.py
  wp1/models/wp10/move.py
  wp1/models/wp10/namespace.py
  wp1/models/wp10/project.py
  wp1/models/wp10/rating.py
  wp1/models/wp10/release.py
  wp1/models/wp10/selection.py
  wp1/models/wp10/user.py
  wp1/models/wp10/zim_file.py
  wp1/models/wp10/zim_schedule.py
  wp1/logic/api/page.py
  wp1/logic/builder.py
  wp1/logic/category.py
  wp1/logic/log.py
  wp1/logic/move.py
  wp1/logic/page.py
  wp1/logic/rating.py
  wp1/logic/selection.py
  wp1/logic/sites.py
  wp1/logic/users.py
  wp1/logic/util.py
  wp1/logic/zim_files.py
  wp1/logic/zim_schedules.py
  wp1/selection/abstract_builder.py
  wp1/selection/meta_builder.py
  wp1/selection/meta_builder_test.py
  wp1/selection/models/simple.py
  wp1/selection/models/petscan.py
  wp1/selection/models/sparql.py
  wp1/selection/models/wikiproject.py
  wp1/selection/models/combinator.py
  wp1/selection/models/combinator_test.py
  wp1/wikilang_db.py
  wp1/selection_tools/__init__.py
  wp1/selection_tools/build_test.py
  wp1/selection_tools/constants.py
  wp1/selection_tools/custom.py
  wp1/selection_tools/entrypoint.py
  wp1/selection_tools/entrypoint_test.py
  wp1/selection_tools/models.py
  wp1/selection_tools/models_test.py
  wp1/selection_tools/projects_list.py
  wp1/selection_tools/run.py
  wp1/selection_tools/run_test.py
  wp1/selection_tools/scores.py
  wp1/selection_tools/scores_test.py
  wp1/selection_tools/selection_tools_test.py
  wp1/selection_tools/wiki/__init__.py
  wp1/selection_tools/wiki/en.py
  wp1/selection_tools/wiki/en_test.py
  wp1/selection_tools/wiki/endless.py
  wp1/selection_tools/wiki/fr.py
  wp1/selection_tools/wiki/wiki_test.py
)

if [ "$#" -gt 0 ]; then
  pipenv run ty check "$@"
else
  pipenv run ty check "${TYPED_FILES[@]}"
fi
