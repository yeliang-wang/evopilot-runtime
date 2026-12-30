# Runtime v0.11.0 Preview migration and rollback

English | [简体中文](zh-CN/runtime-v011-migration.md) | [Documentation](README.md)

This is the rehearsal and cutover procedure required by the [host independence ADR](architecture/runtime-v011-host-independence.md). It records no completed migration or release. Start with an isolated v0.10.0 test project. Keep the working installation available until all gates pass. A live move and a daily plugin switch each require separate authority.

**LIMITED-PREVIEW-01** applies only to a v0.11.0 GitHub prerelease. It requires 102 cases before publication and 7 R3 pairs. Full qualification still requires 113 cases and 8 pairs. Both paths require a separate decision for the exact candidate and DEL-04 after publication.

[AUTOMATED-CARD-01](architecture/runtime-v011-automated-card.md) applies only to Limited Preview. UI-01, UI-02, UI-09 and UI-11 require the original CI package in isolated Chromium over real HTTP MCP. Native Codex Desktop rendering, click callbacks, disconnect behavior and human interaction remain unverified. UI-10 stays deferred. Full qualification requires native Desktop evidence for all five cases. Preserve the limited ledger separately on rollback.

No database migration or client API change is required. Start a separate run to return to full qualification before publication. After publication, preserve the original tag and files and use a new version for replacements.

## Capture the original state

1. Record package and plugin digests, service, workspace, project, principal, active revisions and protected configuration references. Keep the matching old binaries. Inventory drafts, active definitions, feedback bindings, instances, approvals, receipts, attempts, provider IDs, budget balances and event cursors. Retain original acceptance evidence by commit.
2. Before closing any `/lifecycle` tab, preserve unsaved YAML in a private file and compare it with the saved source. Browser `sessionStorage` may hold a pending request reference. Read back the original `requestId` via `runtime.receipt.read`. Never infer that an editor buffer was saved. Hold uncertain saves or activations for reconciliation. Keep unsaved changes separate from the active revision.
3. Stop intake and dispatch. Record outstanding workers, CI, feedback and publication effects. Stop the selected service and exclude concurrent installers and writers. Check `installer-lock.sqlite` and `data/writer-lock.sqlite` through the supported controls. Never remove locks to force access.
4. Preserve a consistent private backup of the entire stopped installation, workspace, configuration and protected evidence. The installed service uses `data/service.sqlite`. A standalone store uses `service.sqlite` under its selected data root. The native owner database `state/runtime/runtime.db` is distinct. If SQLite sidecars remain, stop and resolve quiescence before proceeding. Never copy a live database alone. Preserve permissions and key bindings without exporting login material. Verify file digests and rehearse restoration with the matching reader in isolation. A copied root grants no new location identity.

## Rehearse and decide

- Disable real outbound effects in the isolated environment. Use supported identity bindings. Stop on unsupported schema, missing keys or mismatched digests. Compare the inventory before and after conversion and restart, including interrupted requests, evidence hashes and audit order. Verify an interrupted migration cannot open a partial store for dispatch. Keep old handoffs inspectable and pending. Never switch their executor automatically.
- Through authorized HTTP MCP at `/mcp`, recover the original project and request. Test draft save, source readback, graph and YAML round trip, validation, conflict rejection, effective differences and separate owner activation. Import unsaved work only as a reviewed draft. Confirm historical instances retain their pins. Recheck provider scope and published assets before enabling any new work.
- Keep the old editor available on its matching installation until real Codex editing, text fallback and protected decisions pass. Verify legacy `/lifecycle` links explain the move and offer safe navigation. Confirm project overview and `/monitor` are read-only. With monitoring credentials, attempt `lifecycle.draft.save` and `lifecycle.definition.save-and-activate` through `/api/v1/dashboard/request` and direct management access. Require denial and unchanged business state. Check reconnect and gap recovery on `/api/v1/dashboard/events`.
- Retain private evidence for REC-07, UI-12 and DASH-04. If any check fails, keep the original version and investigate. After approval repeat the stopped backup against current state, verify the selected service and reconcile original operations before reopening dispatch. Never run two writers.

## Roll back safely

1. Freeze intake and dispatch again. Capture new writes and all in-flight correlations. Stop the new service and preserve its complete state separately. Inspect the original process, pipeline, job, release and receipt identities. A lost response or expired lease cannot justify retry.
2. Verify the pre-upgrade backup and restore it with the matching version and original authorized identity in isolation first. Never point an old writer at the new database. Compare revisions, requests, approvals, evidence, usage and external effects since the snapshot. Retain a reconciliation record for every difference. Never replay a successful write or copy newer tables into the old store.
3. Keep unresolved scopes paused. If later data cannot be represented safely, preserve both snapshots and require a reviewed recovery plan. Resume only after confirming the chosen store, single writer, current permissions and original outcomes. Record recovery separately from release acceptance.

See the [v0.10.0 guide](runtime-v010-preview.md) and [release sandbox](architecture/runtime-release-sandbox.md).

## R3 route migration

1. Preserve v0.10 `runtime-codex-handoff-v1` and `runtime-agent-handoff/v1` bytes, digests, receipts and `runtimeStartsAgent:false`. Keep R2 instances on their original bindings. Never convert outstanding handoffs into launches. Use separately versioned delegation records. Apply reviewed role settings only to new instances.
2. Choose `host-subagent` or `opencode` per role. Check all-host, all-OpenCode and mixed dependencies. Pin one route per task. For host delegation verify MCP caller, host capability, subtask identity and human decision authority separately. Keep host credentials on the host. Wait if unavailable. Record unverifiable model and cost as unknown.
3. For OpenCode retain old login records in place. Quarantine unverified profiles. Register protected API key references and check project, provider, endpoint, actual model and budget. Never derive keys from subscriptions. Missing keys block only dependent tasks. Verify Expert access, deterministic work and monitoring independently.
4. Default to separate tasks with shared profiles. Verify role scopes, aggregate project and credential limits and single settlement. Reuse an agent only serially with context isolation and reduced permissions for each role. Otherwise start a new instance. Preserve independent verification and reject self-approval.
5. Before cutover or rollback compare original intent, input digest, attempt, lease generation, executor, external subtask ID, code and receipts. Check competing claims and reconnect without relaunch. Independently verify host reports. Append late results to audit only. Freeze conflicting writes on unknown outcomes including Flash timeouts. Never switch routes automatically. Require verified termination, code review and current authority before a linked new attempt on another route.

Only preliminary Desktop checks may use simulation. Flash blocks only dual-model development checks. For full qualification retain real Desktop, host delegation, OpenCode without host delegation and distinct-model qualification, including [all eight R3 subscenarios](roadmap.md#r3-required-subscenarios).

## M12 service independence migration

Runtime can run as a background service on the current Mac. Use the CLI or a generic Streamable HTTP MCP client without a Codex session or Codex credentials. Codex may remain installed. No uninstall, machine inventory or virtual machine is required. Preserve service identity, protected state and existing scopes. Archive prior evidence under its original binding. Repeat the affected cases on the current candidate. Previous results cannot satisfy the revised checks.

- HOST-01 independently starts, stops and restarts the background service. Use the CLI to check the same service identity across the restart.
- HOST-02 uses a generic HTTP MCP client to initialize a project, validate a workflow and activate it on that service under scoped Runtime authority without Codex credentials or private Codex fields.
- HOST-03 runs real GLM through OpenCode with explicitly authorized, scoped API key references and no host delegation. HOST-03 covers code changes, local tests and dedicated release sandbox preparation. R3-HOST-03 requires independent tasks, permissions, workspaces, requests and usage for roles sharing one OpenCode profile. The distinct-model cases still require two real model identities with independent credentials.
- For full qualification, EXEC-05 still requires actual Codex Desktop exit, continued service operation and reconnection on the current Mac.

## M12 regression compatibility

Update the two CLI and two package API expectations with the source version.
No stored state, public API, credentials or v0.10 assets change. For rollback,
restore the original tests and product version together at the original
revision. The previous Target binding cannot authorize the amended scope.

## Project pipeline evidence

Preserve prior records under their original inventory. The [PIPE-01 amendment](architecture/runtime-v011-project-pipeline.md)
requires a newly bound Target, tool qualification and candidate evidence.
Retain candidate `1080421` and previous records for audit only. Never re-sign, rename or rescore them. Migrate no external project data. Bind the revised Roadmap, Target, guards and acceptance contract, then pass Python sandbox self-tests and negative cases before other implementation. Pin a fresh candidate and repeat regression and acceptance using only suite-generated projects for PIPE-01. A changed tool digest requires fresh live private R12 qualification under separate authority.

On rollback stop dispatch, retain original journals and requests and reconcile unknown effects without resending. Rollback restores no external access. External project onboarding requires separate authorization and project E2E after publication.

## R3 integration cutover and rollback

Stop dispatch, retain the current installation and capture journal and authorization digests. Preserve no-ID clients, legacy Codex registrations and all original receipts. Register the selected orchestration route and local monitor source explicitly. Check expired, wrong-project, changed-digest and unauthorized requests before cutover. A rollback stops new claims, preserves both journals and reconciles original IDs before restoring the previous reader. Never feed a newer ledger to an incompatible writer or resubmit an uncertain request. Qualification must use the new tool digest. Until publication, link to the release list and last available installation and identify the candidate separately. DEL-04 requires the exact public tag, anonymous artifact download, digests and matching documentation in both languages.

For independent execution, an administrator registers a protected integrations resource with `kind=agent`, `adapter=runtime-orchestration`, schema `runtime-orchestration-binding/v1`, `serviceId`, `stateRoot`, `entry`, `routes` and `configurationDigest`. Pin entry path and digest to the installed `dist/orchestration/service.js`. Only explicitly registered `host-subagent` and `opencode` routes are eligible. Compute `valueDigest({workspaceId,projectId,role,revision,expiresAt,definition})` without the digest field in the definition. Set `config.implementation.agentBindingRef` to `binding:runtime-orchestration/` plus the 64 hex digits of that digest. Changes require a new reference and project approval. See [protected local pipeline requests](architecture/runtime-v011-project-pipeline.md#protected-requests-and-local-monitoring).

## Expert files and DEL-04 journal compatibility

Rehearse with the original v0.10 artifacts and a fresh isolated candidate. Compare old data, receipts and grants before and after migration. Verify all five guide digests including `correction.md` in both the installation and the copy Codex loads against the reviewed package. Leave historical installations and daily workspaces untouched. Stop cutover on incompatibility and preserve both records.

Keep legacy ledgers read-only. Only a new DEL-04 operation with durable anonymous GET stage and attempt records can resume under its original ID within three total rounds. Never import old failures or unknown outcomes. Roll back to the matching original binaries, tools and evidence directory together. Retain the new journal separately and reconcile any outstanding effect without replay.

## SELF-01 migration and recovery

Keep isolated v1 registrations and journals under their original semantics. Never relabel them as production. Preserve original binaries, backups, audit, service, daily plugin and other projects. Require a distinct production designation, protected service and owner binding, verified history and current authority. Exercise destructive failures only with synthetic inputs in isolation.

Recheck qualification after candidate or tool changes. If registration already succeeded, preserve the immutable first event and explicitly bind a new request and distinct workspace to the prior admission and rebind the same project to the new candidate under current authority. Repeat acceptance. On rollback pause dispatch, revoke affected grants and reconcile pending effects against original requests. Preserve all records and block while registry state remains uncertain. Never reset the root, reorder history or replay writes.

## UI-10-DRAFT evidence and rollback

The [UI-10 decision](architecture/runtime-v011-host-independence.md#ui-10-draft-replacement-adr)
changes local acceptance only. No Runtime source, card, Base, database or
permission migration is needed. Retain every earlier package, failure and
receipt with its original source, contract and verifier. Never backfill
missing observations or transfer credit to a replacement candidate.

After separate authorization, collect both groups in one new Desktop session.
Keep the valid definition's semantic digests separate from the complete
draft and unknown subtree digests. If either group is incomplete, hold UI-10
open. For rollback, preserve the revised records and use the matching prior
contract and verifier to inspect historical evidence. Do not replay writes.

## Project memory storage

A service without a binding uses a private local `memory.sqlite` index. To preserve an explicit project identity across installations, use an owner-only `memory.json` file in the data root. Bind schema `runtime-memory/v1`, workspaceId, a pre-created absolute private root (0700), and projects containing projectId, registrationId, optional priorRoots (at most eight stopped service roots), retentionDays (1–3650, default 30) and hold. Old sources must have matching protected registrations. A directory name alone grants no access. Only disposable log projections expire. The index retains a cleanup receipt. Protected originals under `evidence/<projectId>/<sha256 hex>` are verified separately up to 8 MiB.

The first report or adjustment write raises the service database marker from 6 to 7 in the same transaction. Queries alone do not upgrade it. Preserve immutable snapshots of the original service, Python registry and journal, evidence, approvals and configuration. Rebuild only the projection from available sources. A missing original decision needs restoration. Roll back using the matching pre-upgrade snapshot and binary, never by lowering the marker. Reconcile effects before unfreezing dispatch.

## UI-08 rejection and rollback

Keep existing receipts and stage identities. Reconcile outstanding reviews through the original request only. An exact, current refusal ends that request as FAILED with publication blocked. A missing or revoked grant alone cannot establish refusal. Never rewrite old evidence or redispatch during rollback. See the [decision record](architecture/runtime-v011-release-rejection.md).

## Moving to explicit message checks

Keep existing `runtime-profile-check/v1` files for free lookups only. No data rewrite is required. Install the matching card before provisioning any separate v2 grants. Stop issuing paid checks before rollback. Wait for terminal receipts or reconcile the original provider and usage records. Preserve the ledger and consumed check IDs. An older client cannot start a paid check. Never reuse a v2 grant as v1 or remove an unresolved intent.

Rotate a project reference only after draining tasks. Verify that the old grant is rejected while its binding is still selected. Install a distinct replacement and verify its exact identity before creating new work. Revocation here leaves the provider account intact.

## PROFILE-ECHO-02

Only the GLM-4.7 message check on Zhipu’s Coding endpoint disables thinking. Regular tasks keep their settings. No schema or key changes are required. Preserve old grants and receipts. Stop new checks and reconcile pending receipts before rollback. Never resend an unresolved request.
