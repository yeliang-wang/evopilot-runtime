# ADR • Runtime v0.11.0 Preview host independence

R3 replacement ADR for the R2 decision with the API key amendment. This record defines requirements. It grants no installation, provider spending, project execution or publication authority and records no acceptance results.

## Scope of replacement

R3 supersedes only the R2 requirements that all AI tasks use OpenCode and that the current host act solely as Expert. Runtime retains the durable queue and launches only OpenCode. An authorized host can now delegate a specific task to its own subagent. This adds no Codex CLI launcher, background host dependency for OpenCode or authority to transfer credentials.

For new v0.11 lifecycle work this decision replaces the external-host-only execution constraint and writable Dashboard described by the [earlier independence contract](runtime-v090-independence.md) and v0.10 implementation. It replaces the planned native Codex CLI launch test with real OpenCode execution. Desktop interaction and disconnect tests remain mandatory. A client session cannot own a durable queue because closing it would interrupt authorized work. A generic HTTP MCP client must be able to recover the same request without a Codex account.

Preserve the [feedback loop](runtime-v010-feedback-loop.md), [CI recovery](runtime-v010-lifecycle-recovery.md), asset ownership and historical package restrictions. Existing Cursor Cloud feedback bindings confer no general executor permission. Preserve the semantics and digests of `runtime-codex-handoff-v1` and `runtime-agent-handoff/v1` in `src/lifecycle/agent.ts`, including `runtimeStartsAgent:false`. Keep historical claims and reports readable. Never translate an outstanding handoff into a launch. The [migration guide](../runtime-v011-migration.md) governs editor retirement and rollback.

## Service and human authority

An OS-managed local macOS service must own installation identity, workspace, lifecycle, SQLite, protected evidence and audit independently of the plugin. Ready OpenCode and deterministic work may advance while Desktop is closed if the machine and service remain available. Sleep and shutdown suspend progress. Missing OpenCode or credentials must block affected AI tasks while leaving independent authorized checks, recovery, reads and human decisions available.

Use one HTTP MCP contract at `/mcp` for discovery, onboarding, validation, control, original receipts and audit. Authenticate the principal at the service and enforce tenant, workspace, project and operation scope on every path. Reject caller assertions of identity. Bind retries across clients to the same authorized operation and input digest. Reject conflicting reuse. A client without protected human confirmation can only open a pending decision. Require an authenticated decision bound to its subject, project, action, relevant revisions, exact candidate and expiry. Reject stale cards and replay without renewed effects.

Codex Expert guides project selection, initialization, provider and team configuration, launch, status, intervention and release review. MCP Apps cards and text share service gates. Preserve unknown YAML fields through graph and natural language edits or reject the edit. Require two read-only Dashboard views after migration, project overview and instance monitoring. Isolate monitoring credentials from administration and deny business writes at the service. Show each role’s actual route, observed model when known, waits, disconnect reasons, recovery status, retries, decisions, redacted evidence, usage and stale connections. Resume from a cursor or replace a gapped projection from a trusted snapshot.

## One route per task

Select a route per role. Pin exactly one route before dispatch. Permit a project to use either route exclusively or combine them.

- **All host.** The Expert guides the current host. An authenticated client claims and reports the task through MCP. Only the capable, authorized host starts its own subagent. No OpenCode installation or Runtime model key is required. Wait for the intended host when absent or incapable. Keep unverifiable model identity and cost unknown.
- **All OpenCode.** Design, implementation and testing can share one GLM profile without host delegation. Keep separate role scopes, workspaces, attempts and usage records. Enforce aggregate project and credential limits across roles. Settle each reservation once.
- **Mixed.** After verified host design, a ready OpenCode implementation may proceed offline from Desktop. A subsequent host test waits for reconnection. Keep delivery dependent on verified tests against the same integrated candidate.

Default to separate tasks even when profiles are shared. A single actual agent may design, implement and write tests serially only where the adapter supports reuse, enforces fresh least privilege without accumulation and isolates context between roles. Otherwise require a fresh instance. Never allow parallel conflicting writes in one session. Role aliases provide no independent identity. Reject self-review as independent evidence, self-approval and impersonation. Require a separately verified reviewer or the independent verification mechanism mandated by the gate. Protected human decisions remain separate.

## Host delegation and recovery

Persist a separately versioned delegation intent before claim. Bind project, lifecycle instance, role, step, input digest, operations, workspace, budget, route, attempt and lease generation. Bind the actual executor and original external subtask ID to the same record as they become known. Check MCP principal, subtask identity and approval authority separately. Reject project redirection and excessive scope. Fence stale claims and competing clients. A host report is a lead for independent readback and verification.

On disconnection, restart or replay, inspect the original claim, subtask and effects. Freeze conflicting writes while the outcome is uncertain. Late receipts append audit only. Never automatically reassign, switch routes or launch again. Before an authorized route change establish the old terminal outcome, inspect code changes and recheck permission and budget. Link a fresh attempt to its predecessor. Preserve unresolved Flash timeouts as unknown.

## OpenCode API key amendment

Keep the R2 API key amendment for Runtime-managed model access. Release qualification requires two distinct real OpenCode model identities and separate usage ledgers without a named GPT requirement. Two role names or two aliases of the same model cannot prove multi-model execution. Codex may guide and delegate using its own local session. Never transfer host login material or keys to Runtime or OpenCode. Runtime never relies on that account for model execution. The HTTP MCP service authenticates its callers independently of model credentials.

At OpenCode dispatch, retry and restart, verify the provider, current credential reference, access scope and remaining budget. Reject missing, revoked, expired or conflicting bindings before an AI process is started. Preserve the blocked attempt for reconciliation. Allow no fallback to a different authentication method. An explicitly authorized provider change still requires an approved API key, a fresh attempt and reconciliation of the previous effect.

## Execution and data boundaries

| Binding | Required controls |
| --- | --- |
| OpenCode provider | Trusted destination, API key only, scoped credential reference, allowed projects and models, capability checks and last verification |
| LLM profile | Provider, model, reasoning settings, permitted data, cost limits and explicit fallback policy |
| Role | Route (`host-subagent` or `opencode`), allowed profiles, tools, paths and least privilege. Separate reviewer identity and authority even with the same model |
| Project Lifecycle | Publisher Base, roles, dependency graph, reusable subprocesses, budgets, published assets and approvers |

Only a restricted local worker may invoke `opencode run` through the executor interface for new AI tasks. Pin executable origin, digest and version. Requalify upgrades. Use a shell-free argument array and explicit provider/model. Isolate configuration, session, auth directory, network egress and commands per task. Use dedicated processes with proven isolation from daily shared services. Deny uncontrolled child tasks, MCP tools, permission bypasses and project overrides. Require an isolated Git worktree per writer, enforce path containment, block conflicts and clean only verified task-owned files. Fail closed when enforcement cannot be established.

For OpenCode, validate destinations before connection tests. Recheck changes, revocation, rotation and redirects. Never forward an existing secret to another origin. Keep API keys in protected storage. Resolve a scoped reference only after validating the authorized principal, project, provider, endpoint and model. Reject OAuth, subscription login, host sessions, implicit environment credentials and unauthenticated requests. An API key carried in an HTTP authorization header must come from the approved reference. The header format alone cannot establish its origin. Store only references and status in SQLite. Exclude secrets and replayable material from arguments, model context, cards, logs, worktrees and evidence packages. Minimize outbound context. Treat all model and tool responses as untrusted.

For OpenCode, track each verified model and its API key binding separately. Verify protocol, streaming, tool round trips and actual identity before enabling a route. Record requested and observed identities separately. Unknown identity blocks reliance on that binding. Distinguish throttling, quota exhaustion, invalid authentication and transport failure. Pause affected tasks. Require specific authority for paid fallback, provider, model or data expansion and record a separate attempt. Unknown usage, price, quota and reset time remain unknown. Separate estimates from actuals and disclose possible in-flight overruns.

## Durable orchestration

1. Allow incomplete drafts. Validate required project bindings, reject cycles and stale edits, derive and diff the effective definition, then record owner activation separately. Extensions may tighten the Base. Preserve mandatory stages, approval strength, denominator and evidence checks. Pin source, goal, revision, team, policy and published Ontology and Harness version, origin and digest per instance. Pause on drift. New edits apply to new instances.
2. Reserve project, run and role concurrency, time, token and cost budgets before dispatch. Persist intent, operation ID, dependencies, attempt, lease and original request first. Record argument digest, process identity, external session, exit status and digest-bound evidence. Settle reservations once. Bound retries and repeated failures across restarts.
3. Permit parallel development and test design. Run acceptance against the exact integrated candidate. Require independent review and verification. Invalidate changed inputs and dependent evidence on rework. Agent reports and successful process exits cannot pass a gate alone.
4. Pause new dispatch and enumerate in-flight effects. Freeze conflicting writers on takeover. Check human changes and authority on return. Preserve cancelled work and late results for audit. Fence stale workers from committing. After interruption inspect process identity, leases and original external IDs. Lease expiry cannot prove termination. Reattach the original operation or hold ambiguity for reconciliation. Never redispatch an uncertain effect. Resume only with current pins, authority, budget and applicable evidence.
5. Use registered project CI and deterministic delivery commands. Bind release approval to repository, version, commit, candidate digest, evidence, exceptions and validity. Stop at preparation or await a decision when approval is absent. Retain timing, usage, rework and causes for review. Recommendations cannot change policy.

## Evidence and exclusions

Follow [RS1](runtime-release-sandbox.md) with the Python sandbox first, then the single v0 suite and recovery negatives before product implementation. Require real GLM work through independent OpenCode execution, two distinct models with independent API key bindings, rejection of all other authentication modes, disconnect and restart reconciliation, and actual Mac card interaction. Only preliminary Desktop validation may use simulation. Keep text fallback evidence separate. During development unresolved Flash access blocks only the distinct-model path. Require all [eight R3 subscenarios](../roadmap.md#r3-required-subscenarios) with separate evidence before publication. Keep v0.10 deferred results unchanged.

Report the 113 pre-publication cases separately from regression, source CI, sandbox checks and current-digest private R12 qualification. Require separate exact-candidate authorization before Python promotion. Reserve DEL-04 for anonymous public readback, download digests, fresh isolated installation, plugin and service identity, real Expert use and bilingual documentation checks. A failed post-release check leaves acceptance open. Daily installation is separate.

No execution route beyond host delegation and OpenCode, general model gateway, distributed worker, scheduled dispatch, new chat surface, other named client certification, coordinated owner release or external production project access is included.

## M12 replacement ADR for service independence

This decision supersedes the M12 requirement for a machine without Codex. Installed software cannot establish whether Runtime depends on an active host. Runtime can run as a background service on the current Mac. Use the CLI or a generic Streamable HTTP MCP client without a Codex session or Codex credentials. Codex may remain installed. No machine inventory, uninstall or virtual machine is required.

- HOST-01 independently starts, stops and restarts the background service. Use the CLI to check the same service identity across the restart.
- HOST-02 uses a generic HTTP MCP client to initialize a project, validate a workflow and activate it on that service under scoped Runtime authority without Codex credentials or private Codex fields.
- HOST-03 runs real GLM through OpenCode with explicitly authorized, scoped API key references and no host delegation. HOST-03 covers code changes, local tests and dedicated release sandbox preparation. R3-HOST-03 requires independent tasks, permissions, workspaces, requests and usage for roles sharing one OpenCode profile. The distinct-model cases still require two real model identities with independent credentials.
- EXEC-05 still requires actual Codex Desktop exit, continued service operation and reconnection on the current Mac.

### Migration and compatibility

Keep service identity, protected state, route bindings and authorization boundaries unchanged. Archive prior evidence under its original binding. Repeat the affected cases on the current candidate. Previous results cannot satisfy the revised checks. Preserve 113 pre-publication cases including eight paired R3 checks and EQ-01 through EQ-18 within PIPE-01. DEL-04 remains the sole post-publication case.

## M12 replacement decision for version checks

This decision supersedes the M12 file list only for the CLI and package
version assertions in `test/regression/cli.test.mjs` and
`test/regression/reference.test.mjs`. Each file changes two expected
values from `0.10.0` to `0.11.0`. Pin both files before and after the
change. Keep the independent literal comparisons, original test names and
baseline inventory. Require a new implementation binding for the revised
Target. Runtime behavior, execution authority, the 87 pre-release cases,
eight subscenarios, private R12 and post-release DEL-04 remain unchanged.

## M12 replacement decision for pipeline acceptance

The [PIPE-01 decision](runtime-v011-project-pipeline.md) supersedes the earlier
fixed inventory count. Keep all original cases and require 18 distinct observations
under one new pre-publication case. The [adapter-only revision](runtime-v011-project-pipeline.md#four-project-replacement-decision) confines PIPE-01 to four Runtime-generated projects with independent local targets and journals. It preserves the public Python interface, project selection authority and host requirements. External onboarding requires separate authorization and project E2E after publication. Rollback never restores external access. This change grants no execution or publication rights.

The SELF-01 replacement ADR adds one distinct pre-publication case for evopilot-runtime as the first production registration on the current Mac. Use the original candidate for real project preparation. The independent host verifies the registration, original run and cleanup at S3 and before public writes. Runtime cannot approve itself. DEL-04 closes the 90-case inventory only with continuing registration and matching public bytes.

## R3 replacement decision for executor registration and monitoring

Retain mandatory executor resolution. A registered Codex handoff remains valid for its original scope. An administrator can instead register an explicit Runtime orchestration binding. Validate the current installation identity, workspace, project, allowed route, validity and configuration digest before admitting work. Never reuse a handoff or its credentials for orchestration. This adds no automatic fallback or new model authority.

The monitor consumes a read-only projection from a locally registered, private project journal. Bind the authenticated reader to the exact project and reject expired, inconsistent or unavailable sources. The browser cannot submit paths, proof material or journal contents. Project and CI entry points must verify the same authorization and protection digest. See the [pipeline decision](runtime-v011-project-pipeline.md#r3-integration-amendment) and [migration procedure](../runtime-v011-migration.md).

## Superseding ADR for v0.11.0 Expert installation and DEL-04 recovery

These two decisions replace only the incomplete plugin inventory and the terminal treatment of transient anonymous reads in the v0.11 Python observer. Shared sandbox behavior and uncertain external effects retain their existing rules.

1. The installer omitted a guide required by the Expert. Add only the unchanged `references/correction.md` to the fixed allowlist. Preserve size limits, canonical paths, symlink rejection and service version checks. Never discover files by directory scan. Independently require configuration, execution, recovery, correction and usage Markdown files. Resolve local links and anchors from the entry and guides. Reject removed guidance, missing files, path escape or digest drift across reviewed archive, manifest, installation and Codex-loaded copy. Service, protocol, roles, credentials and MCP permissions stay unchanged.
2. A transient read can leave a public Preview unverified. Allow recovery only after an anonymous GET connection timeout, disconnect, HTTP 502, 503 or 504, or an interruption provably confined to GET. Preserve fixed HTTPS destinations, TLS verification and redirect restrictions without importing credentials. Serialize concurrent observers and persist immutable attempts under the original operation ID. Count at most three complete rounds including the initial attempt across restarts. Charge an interrupted round. Each round revalidates eligibility, S3, CI, tool and execution versions, decision, frozen inputs, installation, public release and six asset identities. Require all checks in one round.

Block on uncertain classification, authentication failure, expired authority or CI, replacement, digest mismatch, missing evidence or cleanup, unknown writes or exhaustion. Preserve legacy failures and unknowns. Recovery cannot recreate tags, drafts, uploads or publication, repeat installation, Expert interaction or model calls, or advance main. Require stable anonymous connectivity before public writes and successful DEL-04 before separately authorized main synchronization.

## M1 replacement ADR for LLM-08

This decision supersedes only the LLM-08 sequence that expected approval to override a disabled policy. Require both frozen policies in separate fixtures within one case. Test exact approval under `disabled` and an unauthorized switch before approval under `approval-required`.

The original task freezes its policy. Never switch automatically or replay a timed-out request. With `disabled`, refuse every switch permanently, even with exact approval. With `approval-required`, first reconcile the original attempt to `FAILED` in the same project, instance and task. A successful or unresolved attempt blocks the switch. An independent owner must approve the exact new attempt and a different permitted binding. Preserve the error response and unchanged revision for each refusal and dispatch zero replacement calls.

Require two real service calls through OpenCode with explicitly authorized, scoped API key references. Link the original failure and the approved new attempt to the task and decision. Record the provider, requested and observed model, request ID, total tokens and reported cost for each call. Keep unknowns explicit and estimates separate. No paid fallback is authorized.

### Migration and compatibility for LLM-08

Split the acceptance fixture and assertions. Preserve historical results and require fresh evidence for both branches. No Runtime policy, API or stored task changes are needed. Saving a profile cannot change an existing task’s binding or convert a disabled task into an eligible one.

## STREAM-01 replacement decision for streamed tool identity

The first fragment for an index must supply a valid nonempty call ID.
On that same call a later empty string carries no new identity. An explicit
null argument fragment can contribute zero bytes only to an already
identified call. This replaces comparison of every non-null ID as a new
identity and unconditional string validation of argument terminators.
Conflicting identities, invalid fragments, malformed arguments, unauthorized
tools, model drift and incomplete streams still fail closed.

Keep the original wire data and receipt digest. This affects parsing only.
No database, credential or installation migration is needed. Rollback
restores stricter rejection of these providers' continuations. Reconcile
previously uncertain requests individually without replay or regrading.

## MODEL-RECEIPTS replacement ADR

A tool task can produce two service request IDs. Assigning the role total to
either response misstates usage. For local acceptance of OpenCode tool tasks
outside LLM-08, replace the single-request assumption with one task and one
attempt per role execution. Require matching `runtime-v011-api-key-grant/v2`
and `runtime-v011-provider/v3` originals. Verify each outbound exchange against
its ordered authorization and remaining budget. Allow one exchange, or two
only when explicitly granted. The first invokes the tool. A second may only
return that tool's actual result. A one-call limit still blocks continuation.
No retry, grant extension or model switch is implicit. LLM-08 retains its
separate failed attempt and independently approved new attempt.

For each exchange match operation, attempt, role, principal, credential
reference, provider, exact requested and observed model, request ID, response
digest, tool evidence and usage. Reject missing, reordered, repeated or
cross-role requests. Reconcile unique request amounts with role and ledger
totals. Preserve unknown usage and cost separately. Missing required usage
blocks acceptance. Unknown cost alone stays unknown. Keep authentication
negatives, role isolation, terminal state and cleanup checks.

### Migration and compatibility for MODEL-RECEIPTS

Preserve historical originals. Reject legacy or mixed formats on this path.
Revalidate against the exact source, verifier and candidate without copying
passes, transferring grants or budgets, rewriting receipts or replaying calls.
Rollback restores the earlier verifier with its matching contract for
historical checks only. No production Runtime, OpenCode, API, storage or
billing change is required. This decision permits local verification only.

## UI-02-SOURCE replacement ADR

The project card previously required the server to echo a request offset.
The source API returns the next offset and the immutable revision identity.
Requiring the echo prevented even a single valid page from reaching the editor.

Use the inspected draft, falling back to the active revision when no draft
exists. Bind each page to its ID and SHA-256. Request the exact number of
bytes already received. If an offset is returned, it must match. Require
canonical Base64, a stable total of at most 262144 bytes, pages of at most
32768 bytes, strict progress and a null cursor at the exact end. Verify the
assembled bytes against the inspected digest before decoding UTF-8 once.
Reject malformed data without replacing the editor contents. The card has
no new activation or write privileges.

### Migration and compatibility for UI-02-SOURCE

No server, schema or stored draft migration is needed. Reopen the card from
the updated package in a secure context with Web Crypto available. The old
card can still reject a valid reply after rollback. Preserve unsaved edits
and use the read-only source operation to inspect the original revision.
No save or activation should be replayed to repair a read failure. Recheck
the updated card on Desktop before crediting the new candidate.

## UI-10-DRAFT replacement ADR

This decision supersedes only the UI-10 requirement to obtain an effective
digest from a draft containing an unknown field. The compiler rejects that
field and produces no effective definition. The [editing rule](#service-and-human-authority)
and UI-02-SOURCE readback checks remain in force.

Require both groups in one real Mac Codex Desktop session. Pin the candidate,
project, original active revision and starting YAML. Independently review a
new value for `config.implementation.defaultBranch` before editing. Use the
same branch change in both groups. Record distinct operations and receipts
for each group. Verify the original host calls and redacted screenshot.
Recompute the comparisons from the original bytes.

- **Valid definition.** Compile the graph edit, the actual natural language
  edit and the reparsed YAML export independently with the candidate compiler.
  All three semantic digests must match the reviewed target.
- **Unknown field.** Extend the original input with an unknown key and a
  nonempty nested value. Repeat all three paths. Compare each entire parsed
  draft with the expected edit and verify the original subtree at its original
  path. For each result require `UNKNOWN_FIELD`, `effective = null` and
  `ready = false`. Verify the service blocked activation and read back the
  unchanged active revision. Never substitute a hash of null or a digest
  from the valid group.

### Migration and compatibility for UI-10-DRAFT

Only the local acceptance contract, checks and documentation change.
Runtime source, cards, APIs, Base, storage and authority remain unchanged.
Keep old candidates and all outcomes under their original contracts.
Recollect both groups together for the exact new candidate. Roll back the
verifier and its matching contract together for historical review only.

Follow [RS1](runtime-release-sandbox.md). Check the Python sandbox and scope
first, then the single v0 suite, negative tests and local regression.
Require source CI and S3 on its original artifact. UI-10 counts once among
113 pre-publication cases. Retain all eight R3 pairs, the 18 PIPE-01 checks
and independent SELF-01 verification. Require live
private R12 qualification for the current tool digest and a separate release
decision before promotion. After publication, complete DEL-04 with anonymous
readback, a fresh isolated installation, real Expert use and bilingual
checks. This brings the total to 90. Keep main synchronization subject to
its own approval.
This amendment grants no Desktop access, activation attempt, spending, CI
run or release.


## PROJECT-MEMORY-01

This decision supersedes the earlier fixed inventory, uniform Desktop collection and per-candidate evidence policy. Require all 113 obligations plus eight paired observations, followed by DEL-04. Keep actual Desktop for UI-01/02/09/10/11, screenshots for 01/02/10 and host traces for 09/11. The other seven use the packaged widget with browser automation, live MCP and independent readback. Preserve full original evidence for identity, model, delivery, production and paired checks. Only the enumerated 15 low-risk cases may use independently anchored original evidence after revalidation. Missing trust or unknown impact requires fresh work.

Service and controller journals retain authority. A protected workspace memory store indexes redacted facts by project and source. Rebuild projections from original observations, keep human decisions as independent records and treat missing originals as unknown. Old clients retain existing reads. Before migration quiesce writers and back up all stores and retained evidence. Restore matching snapshots in isolation, reconcile external effects before resuming, and never grant access via recovered credentials or inherited scores. Project-approved reversible scheduling may proceed within existing limits. Changes to goals, dependencies, budgets, authorities and acceptance need separate decisions. No model, project onboarding, production or release authority follows from this revision.
