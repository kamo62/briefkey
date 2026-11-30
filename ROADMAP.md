# Briefkey roadmap

| Phase | Scope | Exit check |
| --- | --- | --- |
| v0.1 local demo | SQLite, Alembic, browser UI, one project, owner and developer access, durable activity, dummy upstream and standalone demo client. | Issue a scoped grant, perform a sandbox call or explicitly reveal a dummy value. Wrong scope, replay and expiry fail. |
| v0.1.1 local workspace | Versioned encrypted credentials, one-time invitations, a browser workspace, two compatible sample apps, a stdio MCP adapter and optional PostgreSQL. | The same local API, database, Chromium, application and MCP checks run in both modes. |
| Developer pilot | Entra, project and environment policy, encrypted versions, audit and launcher. | Fresh installs on macOS and Windows run the compatible app. The same app build works in production-shaped staging with Briefkey unreachable. Backup and restore pass. |
| Agent pilot | One authenticated agent, typed operations and WebAuthn approval. Connect one supported MCP client. | Real-device approvals work. Changed inputs, concurrent replay and cross-project use fail. A local agent cannot reuse the developer's session to reveal protected values. |
| Cloud references | Azure Key Vault and AWS Secrets Manager with scoped workload identities. | Rotation works through the same alias, external values stay out of local persistence and denied references fail clearly. |
| Self-hosted release | Installation, signed distribution where needed, upgrades and recovery. | An operator can install, upgrade and restore from the published docs. |

See [Architecture](ARCHITECTURE.md) for the target design. The local demo uses synthetic credentials, configured demo identities and one-time developer invitations. Shared-server identity, recovery and passkey controls are upcoming work.

## Pilot workflow checks

| Workflow | Early gap to close | Evidence |
| --- | --- | --- |
| New joiner and returning developer | Discover access from a repo, explain missing project membership, handle expiry and sign-in again. | A fresh user starts one real development app on macOS and Windows, then repeats after session expiry. |
| Existing app and cloud SDK | Confirm the actual startup and HTTP contract. Select a scoped native dev profile for direct AWS calls. | The same build exercises one local request and runs in production-shaped staging with the broker unavailable. Confirm the real AWS principal and effective client settings. |
| Local IDE agent | A separate agent identity alone does not isolate it from the developer's local credential store or CLI. | Test the chosen client under the same OS user. Protected reveals require fresh human verification or a narrower execution boundary. App route grants cannot perform approval-only operations. |
| Agent requests and retries | Define pending, denied, expired, cancelled, redeemed and upstream outcome-unknown states. | One bounded operation can be approved outside the agent via WebAuthn. Changed inputs and replay fail. An ambiguous upstream result is surfaced without automatic execution retry. |
| Remote agent and CI | These runtimes need separate identities. A remote agent can request human approval out of band. Unattended CI needs pre-authorised workload policy. | Before adding either runner, bind its project and environment, prove scoped bootstrap and show revocation independently of a person's CLI login. |
| Rotation and offboarding | Define when policy changes take effect for outstanding grants and how provider failures appear. | Rotate a value, remove a member, revoke a grant and restore a backup. Verify outcomes without exposing credentials. |

The first pilot covers one real application and one interactive agent client
against a sandbox environment. Connect one MCP client. Remote runners,
unattended CI and longer leases can follow a demonstrated workflow requirement.

## Shared-server onboarding and credential access

1. A project owner registers the credentials the team needs for development
   and assigns project membership through an Entra group or invitation.
2. The new developer signs into Briefkey, opens the project and sees the
   credentials they can request or use. Each entry identifies the application
   or service, environment, owner and supported delivery method.
3. Briefkey issues short-lived access where supported. A compatible client can
   receive a broker grant, a cloud tool can use a provider-issued credential,
   and an authorised developer can retrieve a value for legacy workflows.
4. An agent uses the same project policy through its own session. Start with
   one brokered operation through the chosen MCP client. Require
   approval for the operations the project marks as sensitive.
5. The organisation can query who requested, approved, used or explicitly
   retrieved a credential, which version was involved, and when. Audit
   records contain no credential values. Set retention and export
   requirements with the pilot organisation and verify that they survive
   rotation, offboarding and backup restore.

### First shared-server pilot

Use 1Password Environments and `op run` as the experience benchmark.
Pick one credential currently handed over in Teams or Slack. Prove that an
invited developer can obtain the access needed to complete a real development
task and that an authorised reviewer can reconstruct the handoff later. Trace
the existing client's startup and first request to select the delivery method.
Verify that removing the developer blocks future access without reviving grants
on restore. A value already revealed requires rotation at its source to revoke.

Briefkey sign-in establishes who can obtain or use project credentials.
Downstream applications retain their own authentication, and existing
production workloads keep their native secret resolution.

## v0.1 handoff evidence

- Complete on local macOS Chromium: the owner adds the developer, the
  developer uses a scoped grant through the demo client, activity survives
  restart, and removal invalidates an outstanding grant.
- API checks cover direct access by a non-member, owner-only administration
  and reveal, scope, expiry, concurrent redemption and removal followed by
  re-invitation.
- The demo uses one fixed project and two configured bearer identities.
  Before real credentials, add real identities, project-scoped authorisation
  and a restore procedure that invalidates outstanding grants. Agree on
  activity retention and export with the pilot organisation.

### Council follow-up

- Sol (8/10 for the local demo) independently reran the API and Chromium
  tests. Activity labels now distinguish the account that obtained the
  grant from an authenticated executor. Add a non-secret grant identifier
  to correlate issuance, execution and outcome, and record executor identity
  when agent authentication is added.
- Add positive reveal and upstream failure checks. Distinguish rejected
  operations from interrupted calls with unknown outcomes. Verify that
  migrations and backup restores cannot revive old grants.
- Gemini (7.5/10 for the local demo) independently passed both tests.
  The UI now shows the bound action, actual expiry and matching demo command.
  Raw reveal has its own output field so its value stays out of the live
  status announcement.
- Stage the developer pilot in two increments. First, prove project and
  credential lifecycle, grant correlation and individual revocation using a
  real application's access contract. Then add Entra, native CLI credential
  storage and a macOS/Windows recovery drill before expanding access.
- Choose a revocable development session lease or native provider credential
  from the real app's request pattern before building the launcher. Define
  fresh verification for protected reveals and bind broker grants to an alias,
  resolving and logging the current credential version at execution.
- Before pilot volume, bound and filter activity results, define safe denial
  events, and test the backup restoration boundary for active grants.

- Claude (7/10 for the local demo) confirmed the grant and audit lifecycle
  priorities. Fixed ports collided during concurrent reviews. Isolate each
  test run and verify readiness against the processes it started.
- Keep v0.1 on loopback with synthetic credentials. The dummy upstream checks
  its bearer key, but the default keys are visible in source. Before using
  real values, explicitly gate the demo, protect the browser and database
  boundaries, and validate the schema at startup.
- Preserve individual revocation events and define redemption as the cut-off
  for new calls. A call already in flight can still reach the upstream.
  Restore must reconcile membership as well as invalidate outstanding grants
  and approvals before normal service resumes.

## Working baseline and production handoff

Target 5,500 lines of handwritten application, browser UI, migration and
automated test code before the production handoff. Count non-blank lines
containing code, including lines with inline comments. Exclude comment-only
lines, Python docstrings, documentation, lockfiles and generated or vendored
files. Report application and test counts separately. The handoff also
requires working developer and agent flows with synthetic credentials.

v0.1.1 contains **5,503 qualifying lines**, including 3,861 application,
browser and migration lines and 1,642 test lines. The baseline meets the
5,500-line target.

| Baseline work | Delivered |
| --- | --- |
| Database mode | SQLite by default. PostgreSQL is opt-in with the same Alembic schema. Verify or apply an offline SQLite-to-PostgreSQL cutover with no fallback. |
| Grant and access lifecycle | Correlated revocation, local account offboarding, application-specific access, independent approval and terminal outcome reconciliation. |
| Project credential workspace | Scoped membership and invites, encrypted versions, conditional writes, batch storage, metadata history, retirement and explicit promotion. |
| Developer handoff | Process-scoped launcher, value-free TOML manifest and two compatible sandbox application contracts. Samples run on their native paths with the broker stopped. |
| Web UI and audit | Browser workflows for projects, app access, developer onboarding, version history, approvals and filtered owner audit export. |
| MCP | Stdio adapter exercised through the SDK against the running broker. One typed read-only operation and no raw reveal tool. |
| Database operations | Encrypted backup and restore, access reconciliation against a trusted inventory, transactional vault-key rotation, database diagnostics and expired artefact retention. |
| Integration tests | Local verification passed 103 cases across SQLite and PostgreSQL 16, including Chromium, the subprocess launcher and the stdio MCP protocol. The SQLite variant of the PostgreSQL-only cutover was skipped. |

### Remaining baseline verification

Run the chosen coding agent and an existing application in the target
environment. Reproduce the locked install and the relevant test suite in
the disconnected sandbox. Record Windows process and installer behaviour.

### Production work to leave at handoff

Scope the estimate to one single-node deployment, one Entra tenant, one
existing development application and one interactive agent client. The
15–25 hours are a provisional estimate for focused implementation and
verification within that scope. Re-estimate after the real app and agent
are selected and the offline dependencies are available. The release
needs evidence from real identity, hardware approval and recovery.

| Order | Remaining task | Estimate | Done when |
| --- | --- | --- | --- |
| 1 | Replace demo sign-in with Entra OIDC and secure sessions. Validate tenant and issuer, key people by tenant and object ID, and implement sign-out and session expiry. Update the sign-in and expired-session UI. | 2–3 h | An invited user signs in through the target tenant. Invalid tenant, expired session and reused login state are rejected. |
| 2 | Map project membership and connect the existing offboarding path to Entra. Define the membership refresh interval and invalidate the user's active grants and pending requests when access is removed. | 2–3 h | A developer gains access through the configured mapping. Removal blocks new access and outstanding grants within the documented interval. |
| 3 | Add WebAuthn enrolment and request-bound approval. Verify origin, relying party, user verification and one-use challenge. Add enrolment, approval and recovery screens to the baseline UI. | 4–6 h | Approve one real agent operation using a supported authenticator. Decline, expiry, replay and changed inputs never execute the operation. A same-user agent cannot approve through an existing web or CLI session alone. |
| 4 | Package and harden the single-node deployment. Configure HTTPS, stable origin, isolated service identity, database permissions, schema readiness and explicit demo mode. | 2–3 h | Install and upgrade on a clean host. Startup gives actionable errors for missing keys or migration, and production configuration rejects demo credentials and routes. |
| 5 | Rehearse backup, key rotation and restore on the selected deployment. Connect access reconciliation to current Entra membership and verify recovery from the configured backup store. | 2–4 h | Restore a backup taken before offboarding. Current membership is enforced, previously issued grants fail, and an authorised user can still use the restored credential. |
| 6 | Finish audit operations. Set organisation audit retention and export rules, add a reviewer role and connect the existing filtered export and verify outcomes without exposing values. | 1–2 h | A reviewer reconstructs the handoff from request through approval and outcome after rotation and restart. The export contains neither upstream credentials nor bearer tokens. |
| 7 | Run release verification with the real app and agent. Run the API and dual-backend suite, Playwright owner and developer journeys, and the MCP contract suite against the release build. Smoke-test the installed agent and the existing app on macOS and Windows. | 2–4 h | Automated suites pass. The selected MCP client completes an approved operation with deployed identity and loses access on revocation. The existing app completes a development task, and a production-shaped deployment succeeds with Briefkey unavailable. Record test commands, platform evidence and open issues. |
| | **Total** | **15–25 h** | |

Start with a configured Entra test tenant, HTTPS hostname, test host, macOS
and Windows test access, and a supported authenticator. Treat the estimates
as focused coding-agent time. Access provisioning, review queues, additional
cloud adapters, broad MCP compatibility, multi-node operation and formal
security review sit outside the estimate. Re-estimate from the completed
baseline and record any changes before the handoff.
