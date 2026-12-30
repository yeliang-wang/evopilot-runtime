# Runtime v0.11.0 Preview orchestration

English | [简体中文](zh-CN/runtime-v011-preview.md) | [Migration and rollback](runtime-v011-migration.md)

Use the [release list](https://github.com/yeliang-wang/evopilot-runtime/releases) to find published downloads. For the previous version see the [v0.10.0 installation instructions](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.10.0/README.md#install-a-release-tarball) and [operator guide](runtime-v010-preview.md). Rehearse with an isolated project, a protected service root and a dedicated repository. Keep daily installations and pending legacy handoffs intact.

**LIMITED-PREVIEW-01** applies only to a v0.11.0 GitHub prerelease. It requires 102 cases before publication and 7 R3 pairs. Full qualification still requires 113 cases and 8 pairs. Both paths require a separate decision for the exact candidate and DEL-04 after publication.

[AUTOMATED-CARD-01](architecture/runtime-v011-automated-card.md) applies only to Limited Preview. UI-01, UI-02, UI-09 and UI-11 require the original CI package in isolated Chromium over real HTTP MCP. Native Codex Desktop rendering, click callbacks, disconnect behavior and human interaction remain unverified. UI-10 stays deferred. Full qualification requires native Desktop evidence for all five cases. The four checks cover project selection, draft readback, card and text permissions, and recovery after a lost response.

The 11 deferred cases are AUTH-01, AUTH-02, AUTH-03, AUTH-06, EXEC-05, LLM-01, LLM-03, LLM-07, LLM-08, ORCH-01 and UI-10. The R3-ORCH-01 attachment is also deferred. ORCH-02 remains required. This scope leaves API identity and key rotation, dual-model execution and metering, controlled model switching, mixed orchestration, Desktop process exit and recovery, and three-way editing unverified. It grants no execution rights and leaves the MCP access profile unchanged.

Before publication, verify the repository and tag of the [v0.11.0 target after publication](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.11.0) without using it for downloads. Check every other link, including image attribution. A timeout blocks acceptance. After publication, verify the exact page, all six anonymous downloads and their digests, and both languages of the tagged documentation.

## Connect and inspect

Connect the Runtime Expert or an authenticated Streamable HTTP MCP client to the selected service at `/mcp`. Discover tools and confirm `runtime.status` and `runtime.projects.list` before selecting the workspace and project. The `limited-preview` profile excludes orchestration. A card preview and its text fallback share service permissions. Neither grants approval.

With project `read` permission, pass these arguments to `runtime_read`, replacing the example project ID. Check the draft, active revision and project revision separately.

```json
{"operation":"orchestration.workflow.inspect","projectId":"demo","input":{}}
```

For `runtime_write`, also supply the current project `expectedRevision` and a unique `requestId`. Preserve the original arguments and receipt. On revision conflict, read and review the changes before issuing a new mutation. Keep secrets, host login material and provider responses out of requests and logs.

## Configure and start

1. Choose one route per role. Use `host-subagent` for work delegated to the authorized host, `opencode` for service-managed local execution, or mix them across roles. For example, host design can precede OpenCode implementation and host testing. When the host disconnects, host work waits. Ready OpenCode work needs the machine and service running.

2. Check `orchestration.profile.inspect` with `role` and `scope`. This reads bindings without a live model call. Host-only work needs no Runtime model key. OpenCode requires a verified executable, isolated worker and scoped API key reference for the provider and model. Never transfer a host session, assume a fallback or count an unknown model or cost as verified.

3. With `draft.write`, use `orchestration.workflow.save` with `workflow` and `draftRevision` (zero for a new draft). Resolve missing fields. Read `orchestration.workflow.validate` with empty input and review the effective definition and diff against the published Base and active workflow. The authorized owner uses `definition.activate` permission and `orchestration.workflow.activate` with the exact `validationDigest`.

4. Start only with `execution.request`, an admitted lifecycle instance, verified published assets and a protected `run-permit` binding the principal, instance, workflow, repository commit, expiry and task allocations. Supply `instanceId`, `workflowDigest`, `permitDigest` and `automatic` to `orchestration.run.start`. Missing bindings block execution. A client cannot grant itself access.

5. **Preparation can trigger paid execution.** With `automatic: true` the service prepares ready tasks. With `automatic: false` the authorized run owner calls `orchestration.task.prepare` with `instanceId` and `taskId`. Both paths reserve budget and create a task worktree. The worker can launch prepared OpenCode work in either mode.

OpenCode receives a detached checkout of the pinned commit. Runtime keeps the Git index and HEAD outside the task directory and verifies them with the workspace inventory. The worker cannot invoke Git. Host tasks keep their existing detached worktrees.

If the OpenCode registration or its executable is missing during initial preparation, manual preparation returns `MISSING_OPENCODE`. In automatic mode, check the task’s `issue` in `orchestration.run.inspect`. A `PENDING` task with a null `operationId` has no budget reservation or worktree. Restore the approved executable and registration, then pause and resume the run to recheck automatic admission. Independent host tasks and authorized controls remain available.

If `MISSING_OPENCODE` occurs at launch after the task was `OFFERED`, the existing operation, budget reservation and worktree remain. Inspect the original `operationId` before recovery. Resuming does not clear this launch error. Do not dispatch a duplicate. An invalid registration or a changed binary requires separate inspection.

## Follow one operation

For a host task, retain the preparation receipt. With a current protected `host-session`, call `orchestration.host.claim` with `operationId` and the delegation `intentDigest` (the host preparation receipt's `offerDigest`). Read `orchestration.host.offer` by operation ID. It returns `launch: false`. Only the authorized host can start its subagent. Report the original child ID and generation in the `event` sent with `operationId` to `orchestration.host.report`.

Use the read-only `/overview` and `/monitor` pages. Read `orchestration.run.inspect` and `orchestration.retrospective.inspect` by instance ID and `orchestration.budget.inspect` with empty input. For intervention, `orchestration.run.control` takes `instanceId`, `reasonDigest` and `action` (`PAUSE`, `TAKE_OVER`, `RETURN`, `RESUME` or `CANCEL`). Check outstanding effects even after cancellation.

The retrospective uses the service timestamps on `task-prepared`, the first accepted `RUNNING` observation and `task-reconciled`. Wait time ends at that first observation. Work time extends through independent verification and reconciliation, so it includes more than child process time. A claim alone leaves start, wait and work times unknown. Attempts without corresponding queue or finish events retain their recorded reservation or settlement time. Audit-only observations do not change these intervals.

After a timeout or reconnect, use `runtime.receipt.read` with the original `requestId`, then `orchestration.operation.inspect` with `operationId`. Keep conflicting writes on hold. Never redispatch on lease expiry or an uncertain outcome. Reconcile via `orchestration.task.reconcile` with the same operation ID only after independent terminal readback and a protected `task-proof` from a separate verifier with `decision.record`. A host report or process exit alone cannot settle the task.

## PROFILE-CHECK-01

Only the GLM-4.7 message check on Zhipu’s Coding endpoint disables thinking. Regular tasks keep their settings. A truncated response still fails. No automatic retry is allowed.

Start with a verified OpenCode registration. Inspect the role and project scope. The card defaults to a free single-model lookup. Use that mode only when the operator knows the exact endpoint is free. Failure never sends a paid message.

For a provider that supports chat, explicitly select the paid message option. Check the provider, requested and observed model, selected role and potential charge. Confirm the preview only if they match. Runtime sends one random echo challenge without project data or tools. The limit is 64 **output** tokens and 45 seconds. Input tokens may also be billed. There is no guaranteed currency ceiling. A missing price stays unknown.

An operator must provision a separate private `runtime-profile-check/v2` record at the check path described below. Use the v1 identity, revision, check ID, binding digest and expiry fields with these limits.

```json
{
  "method": "PAID_ECHO",
  "maxRequests": 1,
  "maxOutputTokens": 64,
  "timeoutMs": 45000,
  "maxCostMicros": null
}
```

Keep the check separate from task budgets. A hard cost limit cannot be satisfied by an unknown price. The signed preview, the one-use grant and the binding must agree. The card includes `method` on both test and save. Read back the original request and inspect the matching usage ledger. Save separately only for the same current `VERIFIED` result. Never reuse a check ID, submit a raw key or retry a lost response.

For an unresolved paid request, stop and check the original provider result. An independent reviewer uses the v2 proof and the existing reconciliation operation after the deadline. Record the original intent and ledger digests and any actual usage. Closing an uncertain check does not make it a successful test. See [migration and rollback](runtime-v011-migration.md#moving-to-explicit-message-checks).

For paid reconciliation the protected `runtime-profile-check-proof/v2` includes the original workspace, project, check ID, binding and permit digests, original request ID, reviewer ID and revision, observation time and evidence digest. Include `method: PAID_ECHO`, `requestDigest`, `ledgerDigest`, `providerRequestDigest`, `inputTokens`, `outputTokens`, `tokens`, `costMicros` and `outcome`. Use `NO_EFFECT` only with independent evidence of no effect and null provider reference, usage and cost. `BILLED` requires the provider request digest and token breakdown. Use `REJECTED` for a confirmed refusal. Never infer any of these from a timeout. Read the matching `profileLedger` through `orchestration.profile.inspect` when the binding is current.

## Protected connections and retries

For an existing verified OpenCode registration, inspect the role and scope first. An operator can authorize one metadata request for that exact `bindingDigest`. Place a private `profile-check` record in the service data root, named `profile-check-<digest>.json`. The file name uses the hex SHA-256 of the canonical JSON array `[workspaceId,projectId,checkId]`. Use schema `runtime-profile-check/v1` with `checkId`, `workspaceId`, `projectId`, `principalId`, `principalRevision`, `bindingDigest`, `expiresAt` in epoch milliseconds, `method` set to `GET_MODEL`, `maxRequests` set to 1 and `maxCostMicros` set to 0. Only authorize a known free endpoint.

Use the card or submit `orchestration.profile.test` with `role`, `scope`, `checkId` and `bindingDigest`. The restricted worker issues one authenticated `GET /models/{id}` relative to the pinned OpenAI-compatible base URL. The initial receipt records the intent. Inspect `orchestration.profile.inspect` again and require `VERIFIED` for the same check before submitting `orchestration.profile.save` with the same input and a fresh request ID. Saving retains the scoped reference and proof digest. It grants no execution authority and does not replace streaming, tool or model qualification. For `UNRESOLVED`, reconcile the original check and preserve its receipt. Never resend it or switch credentials automatically.

A definitive metadata refusal is `REJECTED`. Only a new grant can start a new check. If a response was lost, an independent reviewer with `decision.record` may close the expired original via `orchestration.profile.reconcile` with `checkId` and `bindingDigest`. Retain an operator-owned `profile-check-proof` file using the same filename convention. Its `runtime-profile-check-proof/v1` record binds `workspaceId`, `projectId`, `checkId`, `bindingDigest`, `permitDigest`, `requestId`, `reviewerId`, `reviewerRevision`, `evidenceDigest`, `observedAt` in epoch milliseconds and the independently confirmed `outcome` of `NO_EFFECT` or `REJECTED`. Reconciliation cannot establish success or restore spent authority.

Use `browser-code --connection-ref <file>` for a read-only monitoring session. Even a manager cannot save a draft through this session. During migration use `--mode legacy` for the previous editor. Older HTTP clients omitting the mode retain their existing authority limits. Keep login tokens out of URLs.

The host connector registers `sessionProofDigest` in the protected `host-session` and supplies the corresponding delegation credential through the transport header `x-runtime-delegation`. Generate a separate random 32-byte value, encode as lowercase hex and register the SHA-256 hex digest of that string. Claiming, reading task content and reporting require the original session proof. Keep it out of model input, tool parameters, project files and receipts. Without a connector the task waits. A regular MCP connection alone grants no dispatch authority.

After a failure or rejection, inspect the original operation, independent terminal proof and budget. The authorized owner calls `orchestration.task.retry` with `instanceId`, `taskId`, `previousAttemptId` and a fresh `attemptId`. A changed model binding also requires a protected `model-decision`. Never retry an unknown outcome. Each downstream task consumes the combined verified upstream changes. Before handoff compare the clean integrated repository with the verified candidate content digest.

Only after retry exhaustion can an independent decision maker review `instanceId`, `taskId`, `authorizationId` and `delta` with `orchestration.budget.preview`. After a valid decision is registered in a protected `retry-decision`, call `orchestration.budget.extend` with the same input. Additional retries remain subject to Base limits, repeated failure controls and external call authorization.

### Resume after intervention

If automatic preparation failed before dispatch, repair the original binding, pause the run and request `RESUME`. A successful recheck lets pending tasks without an attempt try preparation again. Existing offers retain their operation IDs. Reconcile claimed or uncertain work before attempting a retry.

After `TAKE_OVER`, commit manual edits before `RETURN`. Runtime compares the clean Git tree with the pinned commit. The receipt lists directly affected tasks and an impact digest. The service also invalidates downstream evidence. Inspect the paused run before resuming. The original permit only covers the pinned commit. To keep a different commit, review it in a new instance. To resume the original run, restore the reviewed checkout first. Failed attempts retain their original retry restrictions. Affected successes can be reused only after Runtime checks the original settlement, independent review, input digests and workspace manifest again. If verification fails, the run stays paused.

### Locate a protected record

When a binding is missing, the service operator can check the private state directory (0700). Use an owner-only regular file (0600, one link, at most 128 KiB) named `<category>-<hash>.json`. The hash is lowercase SHA-256 hex over the UTF-8 canonical JSON array `[workspaceId,projectId,key]`. Use the instance ID for `run-permit`, operation ID for `host-session` and `task-proof`, new attempt ID for `model-decision`, and authorization ID for `retry-decision`. Verify the record against the original grant or independent proof. Never manufacture a missing approval or proof from the task report.

## Recover isolated project registration

Keep the original project root and its private state directory together. The first registration pins the ledger in `.evopilot/ledger.json`. Changing `--home`, copying the ledger or revoking its grant cannot transfer the same root to a new controller. Finish pending work with the original controller before an upgrade, then use a new isolated root and a fresh registration. Never erase the marker to clear an unresolved operation.

After an interrupted `register`, repeat the same command with the same home, project, source and inputs. An existing grant must match the pending registration. Explicit `--input` values must match the frozen set. If the outcome is `UNKNOWN`, use `reconcile` before any more work. For a confirmed `FAIL` or `BLOCKED`, a project may set `cleanupRequired` to true in the result. A subsequent authorized `resume` may then execute just the final frozen `cleanup` job once. Inspect `cleanupState` separately. The original failure remains in the ledger.

## Acceptance boundary

Runtime can run as a background service on the current Mac. Use the CLI or a generic Streamable HTTP MCP client without a Codex session or Codex credentials. Codex may remain installed.

- HOST-01 independently starts, stops and restarts the background service. Use the CLI to check the same service identity across the restart.
- HOST-02 uses a generic HTTP MCP client to initialize a project, validate a workflow and activate it on that service under scoped Runtime authority without Codex credentials or private Codex fields.
- HOST-03 runs real GLM through OpenCode with explicitly authorized, scoped API key references and no host delegation. HOST-03 covers code changes, local tests and dedicated release sandbox preparation. R3-HOST-03 requires independent tasks, permissions, workspaces, requests and usage for roles sharing one OpenCode profile. The distinct-model cases still require two real model identities with independent credentials.
- For full qualification, EXEC-05 still requires actual Codex Desktop exit, continued service operation and reconnection on the current Mac.

Local simulations cannot establish real model usage, signed-in Desktop interaction or live Slack behavior. The [R3 requirements](architecture/runtime-v011-host-independence.md) retain real Desktop cards and disconnect recovery. For full qualification, pair eight R3 checks with their parent cases. The 113 pre-publication cases include SELF-01 for first production registration and release preparation, and [PIPE-01](architecture/runtime-v011-project-pipeline.md) with 18 required project pipeline checks, four isolated project runs and cross-project isolation. Use the Python controller for deterministic onboarding. Publication needs its own decision. Reserve `DEL-04` for anonymous release readback, download verification, fresh isolated installation, plugin and service identity, actual Expert use and bilingual documentation checks.

### UI-08

After rejecting the exact candidate, read the original receipt and inspect the release-decision stage. The rejection receipt confirms the choice. The service separately records FAILED with reason RELEASE_REJECTED once it verifies the current decision and its material. Publication stays pending with zero attempts. If the stage remains UNKNOWN, reconcile the original request. Keep it blocked until the outcome is known. Reloading an old card cannot reopen the review.

### LLM-08 fallback checks

The original task freezes its policy. Never switch automatically or replay a timed-out request. With `disabled`, refuse every switch permanently, even with exact approval. With `approval-required`, first reconcile the original attempt to `FAILED` in the same project, instance and task. A successful or unresolved attempt blocks the switch. An independent owner must approve the exact new attempt and a different permitted binding. Preserve the error response and unchanged revision for each refusal and dispatch zero replacement calls.

Require two real service calls through OpenCode with explicitly authorized, scoped API key references. Link the original failure and the approved new attempt to the task and decision. Record the provider, requested and observed model, request ID, total tokens and reported cost for each call. Keep unknowns explicit and estimates separate. No paid fallback is authorized.

### STREAM-01 tool stream checks

When a provider such as Qwen Max streams tool arguments, the first fragment
at each index must establish a call ID. Later fragments may repeat an empty
ID. A null argument terminator adds no bytes to an identified, named call.
Runtime retains the original response digest and validates the complete
arguments, tool, path, model and stream ending before forwarding a call.
Reconcile incomplete responses against their request IDs before any further
action. Do not replay a request to recover a missing receipt.

### MODEL-RECEIPTS

For local verification of one OpenCode tool task in one attempt, match
`runtime-v011-api-key-grant/v2` with `runtime-v011-provider/v3`. Check the
authorization and remaining budget before each request. Allow one exchange,
or two if explicitly approved. Only the first may invoke the tool. The
second may only return its actual result. LLM-08 keeps the failed attempt
and the independently approved replacement separate.

In order, verify each operation, attempt, role, credential identity, provider,
requested and observed model, request ID, response digest, tool result and
usage. Reject mixed versions, missing rounds, replay and cross-role entries.
Count each request once when reconciling role and ledger totals. Never assign
a combined total to one response. Preserve unknowns. Missing required usage
blocks acceptance even when cost is known. Keep unknown cost explicitly
unknown. This check grants no calls, retries, model switches or spending.

### Project card readback

Select the project, expand the configuration section and reload the source.
The card prefers the saved draft over the active revision. It checks each
page and the full SHA-256 before displaying the YAML. On a read error,
preserve your edits, inspect the revision and reload. Reading a draft does
not save or activate it. See the [readback rules](architecture/runtime-v011-host-independence.md#ui-02-source-replacement-adr).

### UI-10-DRAFT

On Mac Codex Desktop, use the graph and a real natural language request to
change the implementation branch from the same starting value. Export and
reparse the YAML. Check that the valid results compile to the reviewed
target. Repeat with an unknown field in the starting draft. Keep the entire
nested value in place. Runtime reports `UNKNOWN_FIELD` and cannot activate
that draft. Verify the active revision remains unchanged. Both groups are
required in the [same session](architecture/runtime-v011-host-independence.md#ui-10-draft-replacement-adr).

## Project memory

For a stalled instance, use the Expert or send the following envelope through the normal authenticated CLI request path. MCP uses the same operations through `runtime_read` and `runtime_write`.

```json
{"projectId":"demo","operation":"orchestration.memory.search","input":{"instanceId":"demo-run","limit":20}}
```

1. Page with `after` set to the previous `next`. Filter by instance, goal digest, request, operation, version or fingerprint. Use `orchestration.memory.read` with the record `id`. An unfiltered search also checks the caller's Python project monitor registration. A stale source, absent original or digest alone cannot establish an outcome.
2. Read `orchestration.retrospective.inspect` for settled measurements. Write `orchestration.retrospective.create` with `instanceId` for a durable report including unsettled work. Read `orchestration.retrospective.read` with the same ID and an optional `reportId`. Each write binds the original requestId and expectedRevision. Read the receipt after a lost reply.
3. Inspect `orchestration.adjustment.preview`. Submit `orchestration.adjustment.propose` with instanceId, reportId and the selected action. Only `PRIORITIZE_INDEPENDENT` can take effect. Changes to acceptance, cost, roles, Base and release stay advisory. For manual decisions an independent reviewer sends `orchestration.adjustment.decide` with APPROVE or REJECT in the decision field. The run owner calls `orchestration.adjustment.apply`. For each transition send instanceId, proposalId and the current expectedDigest. Re-read after each transition.
4. Record a new report. An independent reviewer uses `orchestration.adjustment.evaluate` with an optional baselineReportId for a completed, comparable control run. Missing measurements remain unknown. A regression removes the scheduling change or requires reconciliation if external effects are involved. Use `orchestration.adjustment.invalidate` with a counterexampleReportId to withdraw a lesson. Check `orchestration.lesson.search` with the next instanceId to match current conditions. No lesson grants authority.
5. A project may install a protected `improvement-<projectId>.json` under the service data root. Its required fields are schema `runtime-improvement/v1`, workspaceId, projectId, automatic, maxReplans, cooldownMs and expiresAt in epoch milliseconds. Optional repeat, stallMs and windowMs default to 3, 300000 and 86400000. An optional tokenThreshold tracks measured consumption. Use positive integer limits. The default without a file is manual, with one replan per goal, a one-minute cooldown and a 24-hour proposal lifetime. Automatic scheduling also needs an automatic run and a current permit. A heartbeat cannot reset a stalled operation. Review startup permissions and [migration](runtime-v011-migration.md) first.

Monitor the saved report, previous and proposed order, unknown operations and assessment on the read-only overview and monitor pages. A missing host claim means waiting for a host. It does not establish a disconnect. For unknown external effects reconcile the original operation before any retry.
