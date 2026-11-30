# Briefkey architecture

## Purpose

Briefkey replaces manual secret handoffs in Teams and Slack. Developers and
agents get the project credentials or scoped grants they need to do their
work. Briefkey authentication establishes the caller's identity for credential
access. Downstream applications retain their own authentication.

Keep an organisation-queryable, durable record of credential requests,
approvals, grants, uses, reveals, rotation and revocation. Store actor,
project, environment, credential alias and version, time and outcome without
storing secret values in the audit trail. Define retention and export with
the pilot organisation.

## 1Password workflows as a product reference

- **Shared Environments and references.** A project owner publishes the
  credential names a team needs per environment. A repo can reference those
  names. The shared server resolves the references after checking membership.
- **Run with credentials.** Aim for a launcher as simple as
  `briefkey run --project checkout --environment dev -- npm run dev`.
  Use process-scoped delivery with no plaintext file. A compatible client
  receives a broker grant. A client that requires a raw value receives it
  only under explicit policy, and the launched process can read it.
- **Approved agent use.** Borrow the experience of connecting an agent and
  reviewing a specific request. Briefkey initially performs a typed API
  operation server-side and returns the result. Browser autofill would need
  its own integration and is outside the first pilot.
- **Audit and self-hosting.** Make the organisation's credential handoff
  traceable by project, actor and version. The target is an open-source
  self-hosted server and client. The server and client use Apache-2.0.

[1Password runtime injection](https://www.1password.dev/cli/secrets-environment-variables)
· [1Password for Agents security model](https://support.1password.com/1password-for-agents-security/)

## Target deployment

One self-hosted Python service serves the browser UI and HTTP API. SQLite
is the default. Enterprise mode uses PostgreSQL with the same Alembic
revisions and policy. Application, CLI and MCP HTTP contracts are independent
of the selected database.

```mermaid
flowchart LR
    Human[Developer or approver] --> UI[Browser UI]
    UI --> Entra[Entra sign-in]
    UI --> Authenticator[WebAuthn authenticator]
    UI --> Broker[Briefkey API and policy]
    CLI[Developer CLI] --> Broker
    Agent[Agent via HTTP or MCP] --> Broker
    Broker --> DB[(Projects, grants, audit, encrypted versions)]
    Broker --> Store[AWS Secrets Manager or Azure Key Vault]
    Broker --> API[Approved upstream API]
    Prod[Existing production workload] --> Native[Existing cloud secret path]
```

Organisation, space, project and environment define the access boundary. The
repo manifest names required capabilities. The server owns the permissions,
destinations and approval policy. Keep separate permissions for discovery,
brokered use, raw reveal and administration. Identify Entra users by tenant
and object ID. Give agent sessions their own identity and scope.

Each secret alias refers to one authoritative value source. The local vault
uses versioned authenticated encryption with a wrapping key outside the
database. Cloud references resolve through a scoped workload identity. Audit
the caller, approver, action, version and outcome without recording values.
Test restoring both the database and its wrapping key.

A developer launcher sets a compatible app's existing API URL and token
settings for the child process. A grant authorises an allowlisted sandbox
route or a single typed action. The broker adds the upstream credential.
Explicit reveal gives the calling process plaintext. Existing production
deployments keep their native identity and secret retrieval path. A client
that cannot use the broker's HTTP contract needs a native credential or an
explicit adapter.

## Database and operation contracts for offline work

- `BRIEFKEY_MODE=local` selects the SQLite file in `BRIEFKEY_DB`. The
  runtime opens an existing file with `mode=rw` and enables foreign keys.
  Alembic creates and upgrades it. `BRIEFKEY_MODE=enterprise` expects a
  `postgresql://` or `postgresql+psycopg://` URL in
  `BRIEFKEY_DATABASE_URL`. Install the locked `enterprise` extra before
  entering the disconnected environment. Use TLS validation such as
  `sslmode=verify-full` and the approved CA for a remote database.
  [SQLAlchemy PostgreSQL dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html)
  · [PostgreSQL libpq connection options](https://www.postgresql.org/docs/16/libpq-connect.html)
- `storage.database(write=True)` is the transaction boundary. SQLite
  obtains a reserved writer lock with `BEGIN IMMEDIATE`. PostgreSQL uses
  READ COMMITTED and `pg_advisory_xact_lock` per database, with a five-second
  lock wait. This deliberately serialises writes before policy checks,
  maintaining concurrent approval, revocation, invite and version semantics.
  Network calls happen outside the write transaction. `GET /readyz`
  checks connectivity. Broker startup checks `alembic_version`.
  [PostgreSQL advisory locks](https://www.postgresql.org/docs/16/explicit-locking.html#ADVISORY-LOCKS)
  · [Alembic migration environment](https://alembic.sqlalchemy.org/en/latest/tutorial.html#the-migration-environment)
- The transfer verifies source ciphertext binding, copies in dependency order
  and repositions PostgreSQL audit sequences after importing historical IDs.
  A PostgreSQL target must already be migrated and empty. The source is
  opened read-only. For backup, the bounded portable archive is encrypted
  and authenticated with the configured Fernet key. Restoring requires the
  original key and the matching schema revision. The inventory records
  current account IDs, environment memberships, reveal flags and restricted
  application access. It contains no tokens. It is an operator-trusted input.
  [PostgreSQL sequence functions](https://www.postgresql.org/docs/16/functions-sequence.html)
- The portable tools use a 48 MiB decoded payload limit for small installations.
  For a larger deployment, rehearse the native storage backup tools and
  integrate the same restored-access invalidation and membership reconciliation
  before reopening the service.
  [SQLite Online Backup API](https://www.sqlite.org/backup.html)
  · [PostgreSQL pg_dump](https://www.postgresql.org/docs/16/app-pgdump.html)

## Passkey approval

1. Register a Briefkey credential in the system browser after a fresh Entra
   sign-in. Use WebAuthn on a stable HTTPS origin and configure its relying
   party ID before enrolment. Store the credential ID and public key.
2. An agent submits a typed request. The server records its immutable inputs,
   project, environment, agent identity, destination and expiry. The browser
   renders those details for an authorised approver.
3. Generate a fresh random challenge and associate it server-side with that
   exact pending request and approver session. Call WebAuthn with
   `userVerification: "required"`. The browser invokes the platform prompt
   or a compatible roaming authenticator.
4. Use a maintained WebAuthn library to verify the signature, challenge,
   origin, relying party ID, credential ownership and user verification.
   Recheck approval policy, consume the challenge once and issue a short
   grant for the exact request. Recheck scope and policy at execution.
5. Support at least two registered credentials and audited recovery after
   account re-verification. Test lost-device recovery and browser
   compatibility on actual hardware before claiming support.

Touch ID and Windows Hello are browser-mediated platform options. The
authenticator signs on the user's device. Briefkey receives a signed
assertion, never the biometric data. User verification can be a biometric
or PIN, so this is not proof that a fingerprint was used. If policy requires
device-bound hardware, define a separate supported authenticator and
attestation policy and verify it with real devices. Synced passkeys remain
appropriate for a less restrictive policy.

A phone can approve directly in its browser or via supported cross-device
WebAuthn with a passkey registered for Briefkey. A compatible FIDO2 security
key is another option. Microsoft Authenticator passkeys currently target
Microsoft Entra ID, so they can assist with Entra sign-in. They cannot sign
a Briefkey-origin approval challenge. A TOTP code or push prompt is a
different mechanism. [Microsoft passkey FAQ](https://learn.microsoft.com/en-us/entra/identity/authentication/passkey-faq) · [WebAuthn specification](https://www.w3.org/TR/webauthn-3/) · [FIDO cross-device guidance](https://fidoalliance.org/wp-content/uploads/2024/05/Synced-Passkey-Deployment_-Emerging-Practices-for-Consumer-Use-Cases_2024-Final.pdf)

## MCP boundary

The HTTP API is the execution boundary. Add MCP when the selected agent
needs tool discovery and structured invocation. The adapter forwards typed
operations and approval status to that API under the agent's identity. It
has no raw reveal tool, generic proxy tool or ambient developer credentials.
The approval page opens outside the agent runtime. MCP does not change the
application or production access path. [MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

## v0.1.1 API contracts for offline work

Read the generated API schema at `GET /openapi.json` while offline. The
interactive Swagger page at `GET /docs` loads browser assets from a CDN.
The demo uses a bootstrap owner, a configured agent and either configured
or invitation-based developers. Use synthetic credentials only.

| Resource | Contract |
| --- | --- |
| Project | `GET /workspace/projects` lists visible projects. Owner-only `POST` accepts `{slug,name}` and creates its initial `dev` environment. |
| Environment | `GET /workspace/projects/{project}/environments` lists visible environments. Owner-only `PUT` on a specific environment creates it. |
| Membership | Under the environment, owner-only `GET /members` lists access. `PUT /members/{actor}` accepts `{can_reveal}`; `DELETE` revokes access. Removing the agent revokes its pending and approved requests in that scope. |
| Invitation | Owner-only `POST /invites` accepts `{display_name,can_reveal}` and returns the one-time token. `GET /invites` lists metadata. `DELETE /invites/{id}` revokes a pending invite. `POST /workspace/invite-acceptance` accepts `{token}` and returns the new developer bearer token. |
| Local account offboarding | Owner-only `GET /workspace/accounts?after={id}&limit=50` returns metadata. `DELETE /workspace/accounts/{id}` disables the token, removes all memberships and revokes outstanding sessions. |
| Credentials | `GET /credentials` returns alias and current version. Owner-only `PUT /credentials/{alias}` accepts `{value,expected_version,description?}`. Use zero to create and the current version to rotate. Stale writes get HTTP 409. |
| Batch writes | Owner-only `POST /credential-batches/preview` and `POST /credential-batches` accept `{entries:[{alias,value,expected_version,description?}]}`. Preview returns only version changes. Commit writes every entry in one transaction. |
| Promotion | Owner-only `POST /credentials/{alias}/promote` accepts `{source_version,destination:{environment,alias,expected_version}}`. It creates a new version encrypted for the destination and writes correlated events to both environments. |
| Versions | Owner-only `GET /credentials/{alias}/versions?before={version}` lists version metadata. `POST /credentials/{alias}/restore` accepts `{source_version,expected_version}` and writes a new version. `PUT /credentials/{alias}/state` accepts `{retired}` and invalidates matching outstanding access on retirement. |
| Reveal | `POST /credentials/{alias}/reveal` returns `{value,version}` over the authenticated developer or owner path. Developer reveal is a separate permission. Audit is committed before release. |
| Applications | `GET /applications` returns the app registrations available to the caller. Owner-only `POST /applications` accepts `{slug,name,adapter,alias,restricted?}`. Approved adapters are payments and notifications. Owners manage restricted member access with `GET /applications/{app}/access` and `PUT /applications/{app}/access/{member}` with `{enabled}`. They can disable an app with `PUT /applications/{app}/state` and `{disabled}`. |
| Application session | `POST /app-sessions` issues a 15-minute bearer grant. `GET /app-sessions` lists active metadata and `DELETE /app-sessions/{id}` revokes one session. The client presents the grant to `GET /payments/status`. The broker resolves the active payments credential at each call and returns `{status}`. Registered apps use `/applications/{app}/sessions` with the same lifecycle and `/applications/{app}/status` for execution. |
| Agent request | Agent-only `POST /requests` accepts `{item}` and returns `{id,state,expires_at,item}`. The server stores the item so callers cannot substitute it at execution. `GET /requests/{id}` checks status without executing. The owner lists requests with `GET /requests` and sends `{state:"approved"}` or `{state:"denied"}` with `PUT /requests/{id}`. |
| Agent execution | Agent-only `POST /requests/{id}/execute` rechecks membership and expiry, claims the approval once, loads the latest catalogue version and calls the fixed dummy upstream. A received upstream failure records a reason. After 30 seconds an owner can use `POST /requests/{id}/reconcile` to mark a stuck execution as outcome unknown. The request remains consumed. |
| Activity | Owner-only `GET /activity?before={id}&limit=50` returns metadata in descending ID order. Use the last ID for the next page. The default page is 50 and the maximum is 100. Filters include exact actor, action, subject or request ID, and Unix seconds in `from_time` and `until_time`. `GET /activity/export` applies the same filters and returns up to 5,000 JSON lines. |
| Original sandbox | `POST /grants?scope=catalog` returns `{grant_id,token,expires_at,scope}`. Present that token to `POST /sandbox/catalog`. Owner-only `GET /project/grants` and `DELETE /project/grants/{grant_id}` list and revoke outstanding grants. |

Environment routes in the table share the prefix
`/workspace/projects/{project}/environments/{environment}`. JSON clients
send `Authorization: Bearer <account token>` and `Content-Type: application/json`
for request bodies. HTTP 401 signals failed authentication, 403 a permission
failure, 404 a missing or inaccessible resource, 409 a state conflict and
422 invalid input. Never record a response from an explicit reveal in test
artefacts or application logs.

The stdio MCP adapter uses the Python MCP SDK. The client starts the adapter
as a subprocess and performs JSON-RPC `initialize`, sends
`notifications/initialized`, then uses `tools/list` and `tools/call`.
Stdio messages are newline-delimited, and stdout carries protocol traffic
only. The adapter's server-side environment fixes the project and environment.
It checks the broker's agent capabilities before showing
`request_catalogue_check`, `catalogue_check_status` and `run_catalogue_check`.
The first takes `{item}`. The last two take `{request_id}`. Treat an error as a status-check opportunity
before attempting a new request. [MCP transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
· [MCP tools](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)

### Contracts for later phases

These calls require a connected environment for live verification. Exercise the
app-facing contract with local fixtures or virtual authenticators during offline
development.

| Phase | Provider API and implementation notes | Offline fixture |
| --- | --- | --- |
| Entra sign-in | Read OIDC metadata from `https://login.microsoftonline.com/{tenant}/v2.0/.well-known/openid-configuration`. Browser authorisation uses the discovered authorise endpoint with `response_type=code`, registered redirect URI, `openid` scope, `state`, `nonce`, and PKCE S256 challenge. Exchange the code at the discovered token endpoint using the verifier and same redirect URI. Validate signature against JWKS, issuer, audience, nonce, expiry and tenant. Use tenant ID and object ID for stable identity. Prefer a maintained OIDC library. [Microsoft authorisation code flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) · [Microsoft OIDC](https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc) | Serve discovery, JWKS and a token endpoint locally. Sign test tokens with a fixture key. Exercise wrong issuer, audience, tenant, nonce and stale sessions. |
| Project membership | Pilot with tenant-configured app roles or assigned groups. If Graph-based resolution is chosen, use a scoped Microsoft Graph client and paginate `GET /users/{id}/transitiveMemberOf` when nested groups are part of policy. Decide group-overage and failed-refresh behaviour explicitly. [Graph membership API](https://learn.microsoft.com/en-us/graph/api/user-list-transitivememberof) | Model group addition, removal, pagination and unavailable membership data. |
| Passkey approval | Server sends WebAuthn options to browser `navigator.credentials.create({publicKey})` for enrolment and `navigator.credentials.get({publicKey})` for approval. Send back the credential ID and ceremony fields. For approval: `clientDataJSON`, `authenticatorData`, `signature` and optional `userHandle`. Verify the RP ID, exact origin, signature, challenge, holder and user verification. Issue one random challenge for a single pending request. [WebAuthn](https://www.w3.org/TR/webauthn-3/) | Chromium virtual authenticator for ceremony and invalid-response tests. Use real Touch ID or Windows Hello for release evidence. |
| AWS references | Use the native AWS SDK credential chain with scoped workload identity. Call Secrets Manager `GetSecretValue` with `SecretId`, using the default current stage or an explicit `VersionStage` or `VersionId`. Handle `SecretString` and reject binary values until explicitly supported. Record the returned `VersionId`. `sts:GetCallerIdentity` helps verify the role in staging. [GetSecretValue](https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_GetSecretValue.html) · [GetCallerIdentity](https://docs.aws.amazon.com/STS/latest/APIReference/API_GetCallerIdentity.html) | Fake provider response with distinguishable versions and permission, throttling and availability errors. |
| Azure references | Use a scoped managed or federated identity. Key Vault request is `GET https://{vault}.vault.azure.net/secrets/{name}/{version}?api-version=7.4` with a token for the vault audience. Omit the version to resolve the latest. Expect `value` and a versioned `id`. Restrict allowed vaults and names in broker policy. [Key Vault Get Secret](https://learn.microsoft.com/en-us/rest/api/keyvault/secrets/get-secret/get-secret) | Fake latest and pinned secret versions, expired identity and provider denial. |
| Remote agent | Adopt MCP Streamable HTTP only for a client requiring it. Reuse typed broker routes, authenticate each request, validate the origin and limit sessions to their project and environment. [MCP transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) | Start the transport locally and test expired sessions and cross-project denial with a real MCP protocol client. |

### Offline setup

Bring the locked Python package artifacts, a supported Python interpreter
and the Chromium revision matching the pinned Playwright package into the
sandbox through its approved caches or mirrors. With a populated uv cache,
run `uv sync --locked --offline` followed by
`uv run --locked --offline python -m pytest -q`. Where Chromium is provisioned
separately, set `PLAYWRIGHT_BROWSERS_PATH` to its compatible browser cache.
The API, SQLite, Chromium and stdio MCP suites use only local processes.
Set `BRIEFKEY_TEST_POSTGRES_URL` to a disposable local PostgreSQL 16 database
and include `--extra enterprise` to run the same integration suite against both backends.
Provider docs above identify the authoritative sources. The table records
the endpoints and fields needed to continue offline.
