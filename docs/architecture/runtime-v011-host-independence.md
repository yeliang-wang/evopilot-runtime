# ADR • Runtime v0.11.0 Preview host independence

R2 decision with the API key amendment. This record defines requirements. It grants no installation, provider spending, project execution or publication authority and records no acceptance results.

## Scope of replacement

For new v0.11 lifecycle work this decision replaces the external-host-only execution constraint and writable Dashboard described by the [earlier independence contract](runtime-v090-independence.md) and v0.10 implementation. It replaces the planned native Codex CLI launch test with real OpenCode execution. Desktop interaction and disconnect tests remain mandatory. A client session cannot own a durable queue because closing it would interrupt authorized work. A generic HTTP MCP client must be able to recover the same request without a Codex account.

Preserve the [feedback loop](runtime-v010-feedback-loop.md), [CI recovery](runtime-v010-lifecycle-recovery.md), asset ownership and historical package restrictions. Existing Cursor Cloud feedback bindings confer no general executor permission. Preserve the semantics and digests of `runtime-codex-handoff-v1` and `runtime-agent-handoff/v1` in `src/lifecycle/agent.ts`, including `runtimeStartsAgent:false`. Keep historical claims and reports readable. Never translate an outstanding handoff into a launch. The [migration guide](../runtime-v011-migration.md) governs editor retirement and rollback.

## Service and human authority

An OS-managed local macOS service must own installation identity, workspace, lifecycle, SQLite, protected evidence and audit independently of the plugin. Authorized work may advance while Desktop is closed. Sleep and shutdown suspend progress. Missing OpenCode or credentials must block affected AI tasks while leaving independent authorized checks, recovery, reads and human decisions available.

Use one HTTP MCP contract at `/mcp` for discovery, onboarding, validation, control, original receipts and audit. Authenticate the principal at the service and enforce tenant, workspace, project and operation scope on every path. Reject caller assertions of identity. Bind retries across clients to the same authorized operation and input digest. Reject conflicting reuse. A client without protected human confirmation can only open a pending decision. Require an authenticated decision bound to its subject, project, action, relevant revisions, exact candidate and expiry. Reject stale cards and replay without renewed effects.

Codex Expert guides project selection, initialization, provider and team configuration, launch, status, intervention and release review. MCP Apps cards and text share service gates. Preserve unknown YAML fields through graph and natural language edits or reject the edit. Require two read-only Dashboard views after migration, project overview and instance monitoring. Isolate monitoring credentials from administration and deny business writes at the service. Show actual paths, waits, retries, decisions, redacted evidence, usage and stale connections. Resume from a cursor or replace a gapped projection from a trusted snapshot.

## API key amendment

This decision supersedes the earlier R2 model authentication rules. Remove the named GPT requirement. Keep two real model identities and separate usage ledgers. Two role names or two aliases of the same model cannot prove multi-model execution. Codex is a client for the Expert workflow. Its own account may authenticate the user to that client. Runtime never relies on that account for model execution. The HTTP MCP service authenticates its callers independently of model credentials.

At dispatch, retry and restart, verify the provider, current credential reference, access scope and remaining budget. Reject missing, revoked, expired or conflicting bindings before an AI process is started. Preserve the blocked attempt for reconciliation. Allow no fallback to a different authentication method. An explicitly authorized provider change still requires an approved API key, a fresh attempt and reconciliation of the previous effect.

## Execution and data boundaries

| Binding | Required controls |
| --- | --- |
| Provider | Trusted destination, API key only, scoped credential reference, allowed projects and models, capability checks and last verification |
| LLM profile | Provider, model, reasoning settings, permitted data, cost limits and explicit fallback policy |
| Role | Executor, allowed profiles, tools, paths and least privilege. Separate reviewer identity and authority even with the same model |
| Project Lifecycle | Publisher Base, roles, dependency graph, reusable subprocesses, budgets, published assets and approvers |

Only a restricted local worker may invoke `opencode run` through the executor interface for new AI tasks. Pin executable origin, digest and version. Requalify upgrades. Use a shell-free argument array and explicit provider/model. Isolate configuration, session, auth directory, network egress and commands per task. Use dedicated processes with proven isolation from daily shared services. Deny uncontrolled child tasks, MCP tools, permission bypasses and project overrides. Require an isolated Git worktree per writer, enforce path containment, block conflicts and clean only verified task-owned files. Fail closed when enforcement cannot be established.

Validate destinations before connection tests. Recheck changes, revocation, rotation and redirects. Never forward an existing secret to another origin. Keep API keys in protected storage. Resolve a scoped reference only after validating the authorized principal, project, provider, endpoint and model. Reject OAuth, subscription login, host sessions, implicit environment credentials and unauthenticated requests. An API key carried in an HTTP authorization header must come from the approved reference. The header format alone cannot establish its origin. Store only references and status in SQLite. Exclude secrets and replayable material from arguments, model context, cards, logs, worktrees and evidence packages. Minimize outbound context. Treat all model and tool responses as untrusted.

Track each verified model and its API key binding separately. Verify protocol, streaming, tool round trips and actual identity before enabling a route. Record requested and observed identities separately. Unknown identity blocks reliance on that binding. Distinguish throttling, quota exhaustion, invalid authentication and transport failure. Pause affected tasks. Require specific authority for paid fallback, provider, model or data expansion and record a separate attempt. Unknown usage, price, quota and reset time remain unknown. Separate estimates from actuals and disclose possible in-flight overruns.

## Durable orchestration

1. Allow incomplete drafts. Validate required project bindings, reject cycles and stale edits, derive and diff the effective definition, then record owner activation separately. Extensions may tighten the Base. Preserve mandatory stages, approval strength, denominator and evidence checks. Pin source, goal, revision, team, policy and published Ontology and Harness version, origin and digest per instance. Pause on drift. New edits apply to new instances.
2. Reserve project, run and role concurrency, time, token and cost budgets before dispatch. Persist intent, operation ID, dependencies, attempt, lease and original request first. Record argument digest, process identity, external session, exit status and digest-bound evidence. Settle reservations once. Bound retries and repeated failures across restarts.
3. Permit parallel development and test design. Run acceptance against the exact integrated candidate. Require independent review and verification. Invalidate changed inputs and dependent evidence on rework. Agent reports and successful process exits cannot pass a gate alone.
4. Pause new dispatch and enumerate in-flight effects. Freeze conflicting writers on takeover. Check human changes and authority on return. Preserve cancelled work and late results for audit. Fence stale workers from committing. After interruption inspect process identity, leases and original external IDs. Lease expiry cannot prove termination. Reattach the original operation or hold ambiguity for reconciliation. Never redispatch an uncertain effect. Resume only with current pins, authority, budget and applicable evidence.
5. Use registered project CI and deterministic delivery commands. Bind release approval to repository, version, commit, candidate digest, evidence, exceptions and validity. Stop at preparation or await a decision when approval is absent. Retain timing, usage, rework and causes for review. Recommendations cannot change policy.

## Evidence and exclusions

Follow [RS1](runtime-release-sandbox.md) with the Python sandbox first, then the single v0 suite and recovery negatives before product implementation. Require real no-Codex GLM work, two distinct models with independent API key bindings, rejection of all other authentication modes, disconnect and restart reconciliation, and actual Mac card interaction. Text fallback and simulation have separate evidence. Keep v0.10 deferred results unchanged.

Report the 87 pre-publication cases separately from regression, source CI, sandbox checks and current-digest private R12 qualification. Require separate exact-candidate authorization before Python promotion. Reserve DEL-04 for anonymous public readback, download digests, fresh isolated installation, plugin and service identity, real Expert use and bilingual documentation checks. A failed post-release check leaves acceptance open. Daily installation is separate.

No second AI executor, general model gateway, distributed worker, scheduled dispatch, new chat surface, other named client certification, coordinated owner release or production project access is included.
