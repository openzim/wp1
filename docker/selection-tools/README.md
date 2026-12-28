# Selection tools service

Builds the monthly selection lists of every Wikipedia (`wp1/selection_tools`)
and uploads them to
[download.openzim.org/wp1](https://download.openzim.org/wp1/). It replaces the
Perl [wp1_selection_tools](https://github.com/openzim/wp1_selection_tools)
container.

This directory has no Dockerfile: the `selection-tools` service in
`docker-compose.yml` (container `wp1bot-selection-tools`) runs the
[workers](../workers/) image with this directory's `supervisord.conf`. That
starts a single RQ worker on the `selection-tools` queue. The image is
published and deployed with the others by `scripts/wp1/deploy.sh`.

## How a month is built

```mermaid
flowchart LR
  cron["rq cron (wp1bot-workers)<br/>daily, 14:00 UTC"] -->|run_monthly| q[selection-tools queue]
  q --> w["worker (wp1bot-selection-tools)"]
  w -->|built / attempts| r[(Redis)]
  w -->|scp| dl[download.openzim.org]
```

- `cron_config.py` enqueues `wp1.selection_tools.run.run_monthly` every day.
  It does so only in production, and only once `SELECTION_TOOLS_UPLOAD_TARGET`
  is set.
- Until the previous month's
  [pageview dump](https://dumps.wikimedia.org/other/pageview_complete/monthly/)
  is published, the job logs that and ends. Once it is published, the job
  downloads and splits it (once a month), then builds enwiki first and every
  other Wikipedia after it.
- Each built language is recorded in Redis, so the next job skips it. A job cut
  short by a deploy, a crash or its 2-day timeout is continued by the next one.
  A language that fails is tried 4 times per job and 8 times per month; an
  interrupted attempt counts too.
- A job still queued when the next day's is enqueued is dropped, so at most
  one waits behind a long run.
- If enwiki fails, nothing else is built: the other wikis' project lists are
  translated from enwiki's.
- A job ends as failed (in RQ's failed job registry) if any language is still
  not built, and names them.

A month's progress, on the box:

```bash
docker exec wp1bot-redis redis-cli SMEMBERS selection-tools:2026-12:built
docker exec wp1bot-redis redis-cli HGETALL selection-tools:2026-12:attempts
```

## Alerts

With `SELECTION_TOOLS_SLACK_WEBHOOK_URL` set in `wp1.env`, the job posts to
`#wp1` (webhook requested in
[kiwix/operations#853](https://github.com/kiwix/operations/issues/853)). Each
alert is posted once per month:

- The month is built, with the number of wikis.
- A wiki failed all 8 attempts this month. For enwiki, that means nothing
  else is built.
- The month is still not built on the 15th. This also catches what a job
  cannot report itself: a pageview dump published late, a job killed at its
  2-day timeout, or a worker down for days. It needs some later job to run, so
  a missing "built" message is the last sign of a scheduler that is down.

A failed post is logged, without the webhook URL, and does not fail the job.

## Host setup

All paths are on the production box. Large data must stay on the `/data` disk;
`/srv` is on the 20 GB root disk.

| Host path                             | In the container             | What                                                                              |
| ------------------------------------- | ---------------------------- | --------------------------------------------------------------------------------- |
| `/data/wp1bot/wp1.env`                | environment                  | `WIKIDB_*` (replicas), `WP10DB_*` (ToolsDB), the upload target, the Slack webhook |
| `/data/wp1bot/selection-tools/data/`  | `/var/data/selection-tools/` | `pageviews/` (about 8 GB a month) and `work/` (builds, `en.needed`)               |
| `/data/wp1bot/selection-tools/ssh/`   | `/etc/selection-tools/ssh/`  | `id_ed25519` and `known_hosts` for the upload, read-only                          |
| `/srv/log/wp1bot/selection-tools.log` | `/var/log/wp1bot/`           | The worker's log, rotated by supervisord                                          |

The container paths are set in `docker-compose.yml`. The upload target goes in
`wp1.env`, because setting it is what schedules the run:

```bash
SELECTION_TOOLS_UPLOAD_TARGET=wp1-selection-tools@wp1.download.openzim.org:30422:/data/wp1/
```

The format is `user@host:port:path`, or `user@host::path` for port 22. The
host key is always checked against `known_hosts`. A run checks the target with
`sftp` (`cd <path>`) before building anything, and fails at once if the
key, the host key or the directory is wrong.

The SSH key and `known_hosts` the Perl container uses are in
`/data/wp1_selection_tools/.ssh/`. Its `known_hosts` already holds the upload
host's key (`ssh-keygen -F '[wp1.download.openzim.org]:30422' -f known_hosts`).

The service uses up to 12 GB of memory (`mem_limit`); the enwiki build is
estimated at 5.6 to 8.3 GB. The box has 31 GB.

## Running by hand

```bash
# One language, now (enwiki must have been built first, this month or before):
docker exec wp1bot-selection-tools python -m wp1.selection_tools.entrypoint build fr

# Continue this month's run now instead of at 14:00:
docker exec wp1bot-selection-tools python -c \
  'from rq import Queue; from wp1.redis_db import connect; from wp1.selection_tools import run; Queue(run.QUEUE, connection=connect()).enqueue(run.run_monthly, job_timeout=run.JOB_TIMEOUT)'
```

`build-all` also works from the command line, but it does not read or record
the month's progress, so it builds every language again.

## Replacing the Perl container

Both containers upload to `/data/wp1/`. While `SELECTION_TOOLS_USE_BETA_NAMING`
is on (the default), the Python run publishes each wiki as
`<lang>wikinew_<YYYY-MM>/` (`enwikinew_2026-12/`), next to the Perl container's
`<lang>wiki_<YYYY-MM>/`, so the two never overwrite each other. Only the
published name changes: the build itself still runs as `<lang>wiki`.

1. Set `SELECTION_TOOLS_UPLOAD_TARGET` to the production `/data/wp1/` and leave
   `SELECTION_TOOLS_USE_BETA_NAMING` unset.
2. For a month, compare each `<lang>wikinew_<month>/` with the Perl
   `<lang>wiki_<month>/` next to it.
3. Stop and remove `wp1_selection_tools`, then set
   `SELECTION_TOOLS_USE_BETA_NAMING=false` in `wp1.env`. The next month is
   published under the real names.
4. Delete the `*wikinew_*` directories from the download host.
