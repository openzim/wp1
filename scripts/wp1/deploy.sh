#!/bin/bash
# Deploy WP1 to production, or roll it back.
#
# Usage:
#   ./scripts/wp1/deploy.sh                  deploy the current origin/main
#   ./scripts/wp1/deploy.sh --rollback <tag> roll back to a previous image tag
#                                            (e.g. release-141 or sha-73ed612)
#
# A deploy pushes origin/main to the release branch, which triggers the
# publish workflow (.github/workflows/publish.yml) to build the three
# docker images, and waits for that workflow run to succeed. If the
# commit's image build already failed on an earlier attempt, the push is
# a no-op that starts no new run, so the failed jobs are re-run instead.
# It then runs scripts/wp1/deploy-remote.sh on the production box, which
# waits for the images tagged with the pushed commit's sha to appear on
# ghcr.io, pulls them, restarts the containers and applies database
# migrations.
#
# Requirements: push access to the GitHub repo, an authenticated GitHub
# CLI (gh), and ssh access (with sudo) to the production box on Wikimedia
# Cloud VPS (override the host with WP1_DEPLOY_HOST). See "Updating
# production" in the README for the one-time Wikimedia developer account
# / bastion SSH setup.
set -euo pipefail

REMOTE_HOST=${WP1_DEPLOY_HOST:-mwcurator-b.mwoffliner.eqiad1.wikimedia.cloud}
REMOTE_DIR=/data/code/wp1
REPO=openzim/wp1
PUBLISH_WORKFLOW=publish.yml

usage() {
  sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
  exit 64
}

if [[ "${1:-}" == "--rollback" ]]; then
  tag=${2:-}
  [[ -n "$tag" ]] || usage
  exec ssh -t "$REMOTE_HOST" \
    "cd $REMOTE_DIR && sudo ./scripts/wp1/deploy-remote.sh --rollback '$tag'"
fi

[[ $# -eq 0 ]] || usage

# Wait for the publish workflow run that builds the images for $1 and
# fail if it does not succeed, so deploy-remote.sh never waits for images
# that will not appear. Re-runs the failed jobs of a run that already
# failed: re-deploying the same commit pushes nothing, so no new run
# would start.
wait_for_image_build() {
  local sha=$1 run_id="" state _
  echo "==> Waiting for the publish workflow run for $sha"
  for _ in $(seq 1 24); do
    run_id=$(gh run list -R "$REPO" --workflow "$PUBLISH_WORKFLOW" \
      --commit "$sha" -L 1 --json databaseId --jq '.[0].databaseId // empty')
    [[ -n "$run_id" ]] && break
    sleep 5
  done
  if [[ -z "$run_id" ]]; then
    echo "error: no publish workflow run started for $sha" >&2
    echo "check https://github.com/$REPO/actions/workflows/$PUBLISH_WORKFLOW" >&2
    exit 1
  fi
  local url="https://github.com/$REPO/actions/runs/$run_id"

  state=$(gh run view "$run_id" -R "$REPO" --json status,conclusion \
    --jq '"\(.status) \(.conclusion)"')
  if [[ "$state" == completed* && "$state" != "completed success" ]]; then
    echo "==> Earlier image build for $sha ended '${state#completed }'; re-running its failed jobs"
    echo "    $url"
    gh run rerun "$run_id" -R "$REPO" --failed
    # The rerun takes a moment to register; until it does, `gh run watch`
    # would report the old failure.
    for _ in $(seq 1 24); do
      state=$(gh run view "$run_id" -R "$REPO" --json status --jq .status)
      [[ "$state" != completed ]] && break
      sleep 5
    done
  fi

  if ! gh run watch "$run_id" -R "$REPO" --exit-status --compact -i 30; then
    echo "error: image build failed for $sha, not deploying" >&2
    echo "$url" >&2
    exit 1
  fi
}

command -v gh >/dev/null || { echo "error: the GitHub CLI (gh) is required" >&2; exit 1; }

git fetch origin
sha=$(git rev-parse origin/main)

# Plain, non-forced push: if release has somehow diverged from main this
# is rejected, and a human should sort it out locally. Never force this.
echo "==> Pushing origin/main ($sha) to release"
git push origin "$sha:refs/heads/release"

wait_for_image_build "$sha"

# Pull on the box first, so the deploy-remote.sh that runs is the one
# from the commit being deployed, not a stale copy.
echo "==> Running remote deploy on $REMOTE_HOST"
exec ssh -t "$REMOTE_HOST" \
  "cd $REMOTE_DIR && sudo git pull --ff-only origin main && sudo ./scripts/wp1/deploy-remote.sh '$sha'"
