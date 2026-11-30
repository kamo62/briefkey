# Briefkey v0.1.1 development preview

Briefkey gives a developer or agent a short-lived broker key. This local demo
covers three brokered sandbox calls and one explicit dummy credential reveal. SQLite is the default. Enterprise mode uses PostgreSQL for the same project, credential and audit data. Alembic manages both schemas. Use synthetic credentials only.

## Run locally

With Python 3.11+ and uv, run `uv sync --locked` from the repo. Set distinct owner and developer demo tokens in the broker terminal:

```sh
export BRIEFKEY_ADMIN_TOKEN=demo-admin-only
export BRIEFKEY_DEVELOPER_TOKEN=demo-developer-only
```

In PowerShell, set the values with `$env:BRIEFKEY_ADMIN_TOKEN` and
`$env:BRIEFKEY_DEVELOPER_TOKEN`.

Start the simulated upstream in one terminal:

```sh
uv run python demo_upstream.py
```

In the other, migrate and run the broker:

```sh
uv run alembic upgrade head
uv run uvicorn app:app --host 127.0.0.1 --port 8765
```

Open http://127.0.0.1:8765 and sign in as the owner. Add the developer to
Checkout → Development. Open a separate browser context and sign in with
the developer token. Issue a catalogue grant and paste it into the demo
application. The separate reveal action requires the owner token:

```sh
uv run python demo_client.py catalog
uv run python demo_client.py reveal
```

Issue a separate grant for each command. The demo client prompts for it. The
available actions are `status` (payments), `catalog`, `notifications`, and
`reveal` (pulls a dummy local development key and consumes it in process).

## PostgreSQL enterprise mode

Set these in the broker and migration terminal. Use an existing, dedicated
PostgreSQL database. The URL below is a placeholder for a local test database.

```sh
uv sync --locked --offline --extra enterprise
export BRIEFKEY_MODE=enterprise
export BRIEFKEY_DATABASE_URL='postgresql://briefkey@127.0.0.1:5432/briefkey'
uv run --locked --offline --extra enterprise alembic upgrade head
uv run --locked --offline --extra enterprise uvicorn app:app --host 127.0.0.1 --port 8765
```

A missing URL, unavailable database or stale schema blocks startup. The broker
keeps the selected backend until restart. Set `BRIEFKEY_MODE=local` and
`BRIEFKEY_DB` to use SQLite. Enterprise mode selects the database backend
and still uses the preview's local demo authentication and loopback HTTP.

### Move an existing SQLite workspace

1. Stop the SQLite broker and any workers. Back up the source and keep
   `BRIEFKEY_VAULT_KEY` from the source in the operator's environment.
2. Migrate the source and an empty PostgreSQL destination to the same
   Alembic head with their respective settings.
3. Set enterprise mode and the destination URL, then run the transfer check
   and apply it. Use the full path to the stopped SQLite database.

```sh
uv run --locked --offline --extra enterprise python database_transfer.py --source /path/to/briefkey.db
uv run --locked --offline --extra enterprise python database_transfer.py --source /path/to/briefkey.db --apply
uv run --locked --offline --extra enterprise python database_doctor.py
```

The transfer copies projects, membership, ciphertext, version provenance and
audit IDs in one PostgreSQL transaction. It refuses a populated destination.
Previously issued grants, app sessions, pending invitations and pending or
approved agent requests must be issued again. Existing enabled developer
identities continue to work. Keep the original database stopped during
cutover. A rollback to that file needs an operator review of access and any
writes made to PostgreSQL.

### Backup, restore and rotate

The small-install backup tool works with either configured database. Store
the file and its vault key separately. Protect the access inventory because
it identifies developers and their permissions.

```sh
python database_backup.py create snapshot.bk
python database_backup.py inspect snapshot.bk
python recovery_access.py --output current-access.json
python database_backup.py restore snapshot.bk --access-inventory current-access.json
python database_doctor.py
```

Run these commands with the project virtual environment active. For restore,
switch to an empty target at the backup's schema revision. Use an inventory
from the latest trusted access state or reconstruct it from the authorised
directory. Restore intersects saved grants to environment and application
access with the inventory. It can remove authority and cannot add membership
missing from the snapshot. Omitting the inventory restores saved membership.
Keep the target closed to developers until access is reconciled. All restored
short-lived grants, pending invites and approvals are invalidated.

For key rotation, stop the broker, take an encrypted backup, set
`BRIEFKEY_NEW_VAULT_KEY` through the operator's secret store and run
`python database_rekey.py --apply`. The database updates all versions in
one transaction. Restart with the new key as `BRIEFKEY_VAULT_KEY`. Keep the
original key securely for backups made before the rotation.

For bounded cleanup, preview with `python database_retention.py --days 30`
and repeat with `--apply` after reviewing the counts. It preserves audit
events, credential versions, active grants and calls still executing.

## HTTP integration

```sh
curl -X POST 'http://127.0.0.1:8765/grants?scope=catalog' \
  -H 'Authorization: Bearer demo-admin-only'

curl -X POST 'http://127.0.0.1:8765/sandbox/catalog' \
  -H 'Authorization: Bearer <issued token>'
```

An owner or project member can issue brokered grants. Give the caller only that grant. It expires after
five minutes and is consumed before the upstream call. If the call fails,
check the activity before issuing a new grant. Brokered operations in the original demo return only status. The separate
`reveal` action delivers plaintext to the caller and is for a dummy value only.

The web UI and HTTP API run the developer demo. The [MCP adapter](#connect-mcp)
exposes the workspace catalogue operation to a compatible agent.
See [Architecture](ARCHITECTURE.md) and [Roadmap](ROADMAP.md).


## Tests

```sh
uv sync --locked
uv run python -m playwright install chromium --only-shell
uv run python -m pytest -q
```

The tests migrate disposable SQLite databases and start the broker and dummy
upstream on per-run ports. They exercise access policy, version history,
rotation, revocation, the app launcher, browser onboarding and approval in
Chromium, and MCP through a real stdio protocol session. Add
`BRIEFKEY_TEST_POSTGRES_URL` and run
`uv run --locked --offline --extra enterprise python -m pytest -q` to
exercise both databases. Use a disposable PostgreSQL database that permits
the test role to create and drop isolated schemas.

Licensed under [Apache-2.0](LICENSE).

## Project workspace in v0.1.1

The original sandbox is still at `/`. Open
`http://127.0.0.1:8765/workspace-ui` for the project workflow. Configure the
sandbox owner and developer tokens as above. Add demo-only agent and vault
settings in the broker terminal:

```sh
export BRIEFKEY_AGENT_TOKEN=fake-demo-agent-token
export BRIEFKEY_VAULT_KEY="$(uv run python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
```

Keep the generated vault key outside the database and reuse it on restarts.
Changing it without re-encrypting existing data makes those values
unreadable. Use synthetic values for this local development release.

1. Sign in as owner, create project `checkout`, and select `dev`.
2. Add the developer with reveal allowed and add the agent with reveal off.
3. Store credential alias `catalogue` with dummy value `fake-catalog-key`
   and expected version `0`.
4. Sign into the workspace as the developer or launch a demo command:

```sh
uv run python briefkey.py --project checkout --credential catalogue \
  --variable CATALOGUE_KEY -- python -c "import os; assert os.environ['CATALOGUE_KEY']; print('client ready')"
```

The launcher prompts for the developer token. It passes the resolved value
only to the child environment. The child can read it. The handoff is recorded
as an explicit reveal.

### Seed both sample applications

With the dummy upstream and broker running, execute
`uv run --locked --offline python seed_demo.py --manifest briefkey.toml`.
Enter the demo owner token when prompted. This creates a dedicated new
`briefkey-demo` project and a value-free manifest. Launch notifications
with the developer token.

```sh
uv run --locked --offline python briefkey.py --manifest briefkey.toml -- python sample_notifications.py
```

The manifest names a project, environment and application. The server
controls each application's credential alias, destination and access.
Owners can require explicit access for a registered app. Generic credential
reveal remains separately permissioned.

### Run the sample application

Store `payments` with version `0` and use the dummy value `fake-payments-key`. Start the dummy upstream as described above. The sample
reads the URL and temporary grant through its ordinary application settings.

```sh
uv run --locked --offline python briefkey.py --project checkout --payments -- python sample_application.py
```

The sample makes two status calls. The launcher revokes its grant on normal
exit. An abandoned grant expires after 15 minutes. Owners can issue or revoke
an invite in the workspace. Developers accept it in a separate browser
session and use the returned demo token to sign in.

### Connect MCP

Configure a stdio MCP client to launch `uv run --locked --offline python mcp_adapter.py`
from the Briefkey checkout. Provide `BRIEFKEY_PROJECT=checkout`,
`BRIEFKEY_ENVIRONMENT=dev` and the demo `BRIEFKEY_AGENT_TOKEN` to that
process. `BRIEFKEY_URL` defaults to `http://127.0.0.1:8765`. Keep the owner
and developer tokens out of the MCP client configuration.

Call `request_catalogue_check` with an item such as `{ "item": "sku-demo" }`, then approve the pending request in the
owner's workspace after refreshing it. Use `catalogue_check_status` and
`run_catalogue_check` with the returned request ID. The tool returns status and, after success, item availability.
The catalogue key remains in the broker.

See [offline API contracts](ARCHITECTURE.md#v011-api-contracts-for-offline-work)
and the [roadmap](ROADMAP.md#working-baseline-and-production-handoff).
