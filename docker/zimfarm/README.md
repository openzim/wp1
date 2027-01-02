# Local Zimfarm for development

WP1 creates ZIM files by scheduling recipes/tasks on the
[Zimfarm](https://github.com/openzim/zimfarm). This directory contains the
config and helper scripts for running a complete local Zimfarm inside the dev
docker graph, so that ZIM creation can be developed and tested end to end
without touching the production Zimfarm.

The containers are activated through docker compose profiles in
`docker-compose-dev.yml`:

- The `zimfarm` profile starts the Zimfarm database (postgres), API, and UI.
- The `zimfarm-worker` profile starts a Zimfarm worker manager and a task
  receiver that stores the results/files of completed tasks.

None of this is required for ordinary WP1 development; you only need it when
working on ZIM file creation.

## First-time setup: registering offliners and a worker

On the first run, the Zimfarm database is empty: it has no offliner
definitions and no registered workers. Start the stack _without_ the worker
profile, register both, then restart with the worker.

You may need to install the `jq` tool with
[these instructions](https://github.com/jqlang/jq/wiki/Installation).

- Start the dev stack without a Zimfarm worker for now

  ```sh
  docker compose -f docker-compose-dev.yml --profile zimfarm up --pull always --build
  ```

  This starts the API, creates an admin user with username: `admin` and
  password `admin`

- Register offliners in the database

  ```sh
  cd docker/zimfarm
  ./create_offliners.sh
  ```

  This pulls the various versions of the mwoffliner definition schema from the
  Zimfarm API and registers the definition within your docker Zimfarm API.
  These definitions are necessary as they contain the latest parameters needed
  to run the `mwoffliner` scraper.

  In your `.env`, set the definition version to any of the versions pulled
  from the API. For example, if `1.17.2` was one of the downloaded definitions
  of the mwoffliner scraper:

  ```sh
  ZIMFARM_DEFINITION_VERSION=1.17.2
  ZIMFARM_IMAGE=ghcr.io/openzim/mwoffliner:1.17.2
  ```

  (These are also the schema defaults in `wp1/config.py`, so you only need to
  set them if you registered a different version.)

- Register a test Zimfarm worker

  ```sh
  cd docker/zimfarm
  ./create_worker.sh
  ```

  This generates an SSH key pair, registers a worker named `test-worker` with
  the Zimfarm API using the public key, and grants it the `wikimedia` context.

  The context grant matters: WP1 creates all of its recipes with the
  `wikimedia` context, and the Zimfarm scheduler only offers those tasks to
  workers holding that context. If your ZIM tasks sit forever in "requested"
  with an online worker, a missing context grant is the usual cause.

  The worker's resources (3 CPU, 20GB RAM, 20GB disk) and supported offliners
  are reported by the worker-manager container itself when it checks in — see
  the `ZIMFARM_*` environment variables in `docker-compose-dev.yml`. There is
  no worker user account: the current Zimfarm API authenticates workers purely
  by their SSH key.

- Restart the dev stack with a Zimfarm worker now
  ```sh
  docker compose -f docker-compose-dev.yml --profile zimfarm --profile zimfarm-worker \
  up -d
  ```

## Live ZIM integration test

Run the **Zimfarm integration** workflow manually on a trusted branch. It
starts a fresh development stack and a worker with access to the Docker
socket. The test uses public offliner definitions and English Wikipedia
content. It submits work to the local Zimfarm.

To run locally, use the default ports and the development login (leave
MediaWiki OAuth credentials unset). Before starting the stack, set
`ZIMFARM_HOOK_TOKEN` to a random value in the root `.env` so WP1 receives
completion events. Set `ZIMFARM_S3_URL=http://minio:9000/org-kiwix-dev-zims`
so WP1 can check the file inside Docker. Follow the setup above and
[migrate the dev database](../dev-db/README.md#migrating-the-dev-database).

Install Node, pnpm and zim-tools, then run the following commands from
the repository root.

```sh
cd wp1-frontend
pnpm install --frozen-lockfile
pnpm exec cypress install
pnpm exec cypress run --config-file cypress.zimfarm.config.js
cd cypress/downloads
zimcheck -C landmarks.zim
zimdump list landmarks.zim | grep -Fx Eiffel_Tower
zimdump list landmarks.zim | grep -Fx Statue_of_Liberty
```

The test creates a Simple Selection, requests a ZIM without pictures and
waits up to 40 page polls (about 20 minutes) for the download link. It
uses the host port for the final MinIO download. The normal Cypress suite
does not run this spec.

## Caveat: parallel dev stacks

The Zimfarm UI config (`zimfarm_ui_dev/config.json`) hardcodes the API URL
`http://localhost:8004`, so a second dev stack's Zimfarm UI (see
[parallel dev stacks](../../scripts/util/README.md)) won't reach its remapped
API without editing that file in the worktree.
