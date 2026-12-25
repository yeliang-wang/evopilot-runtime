# Project lifecycle configuration

For a first-use installation with Workspace setup tools, inspect the protected
selection using `evopilot_v01_workspace_inspect`. Initialization uses
`evopilot_v01_workspace_initialize` with a stable `requestId`; omitted roots use
the explicit installation selection. To attach existing data, use
`evopilot_v01_workspace_attach` with `projectRoot`, `stateRoot`, `workspaceId` and
`requestId`. The roots must match that selection; a different location requires
an actual operator configuration, not a guessed path or edited connection file.

The local operator stops the selected service, preserves the original backup,
prepares and binds the Workspace, then applies the installation's selected
running/stopped state. It never activates this session or starts business work.
After a running result, discover the refreshed tools and call
`evopilot_v01_activate` before original owner calls. The same Host session can
continue without reopening Dashboard or installing a second plugin. A stopped
result requires explicit operator startup before activation. Keep the original
request after interruption; do not replace its ID or reset its journal. A
completed replay is historical and does not prove fresh environment validity.

Continue below for Project Lifecycle configuration; Workspace binding does not
supply missing lifecycle fields, asset decisions or execution authority.

Read `lifecycle.base.inspect` and `lifecycle.definition.inspect` for the selected
project. The returned publisher pin, field policies, stages, slots and registered
action digests are authoritative. Read an existing exact revision with
`lifecycle.definition.read` and its complete paged YAML with
`lifecycle.definition.source.read`. Preserve custom values and presentation.

Before formal execution, establish the user's project, goal, loop and target:
purpose, intended version, scope, exclusions, source baseline and acceptance.
Reuse clear retained choices. Source code, PDF/design documents and published
assets can inform a proposal, but do not invent a human purpose or an approval.

Guide the user through unresolved settings in stage order. Explain what each
missing item controls. The server's current Base fields and validation issues
determine the complete list; this summary is not a substitute for that list:

| Stage | Information to resolve |
| --- | --- |
| scope | Project/scope and source bindings, published Ontology/Harness assets and mappings |
| plan | Preparation documents, requirements, review policy and bounded execution budget |
| implementation | GitHub or GitLab repository, branch, CI workflow/pipeline, runner, credential reference, exact Codex/Host/workspace binding and required checks |
| candidate | Build workflow and immutable candidate/artifact contract |
| verification | Candidate verification workflow, required checks, complete evidence mappings and native evaluations |
| release-decision | Exact reviewer/evidence policy and required release/technical/migration documents |
| publication | Controlled publication workflow, release channel and credential reference |
| closure | Delivery mode, original artifact readback, acceptance/smoke policy, feedback and retained archive |

Only GitHub and GitLab are supported. Required fields are mandatory for an active
definition. Missing, placeholder, unsupported, expired or inaccessible bindings
leave it a draft. Ask for connection/configuration names or credential references,
never raw secrets in chat or YAML. Protected operator registration supplies real
provider/owner/Agent capabilities; inventing a reference string does not create
one. A host-only workflow needs no Runtime model credentials. OpenCode
requires a protected and verified API key reference.

Project customizations stay within Base policies: allowed values, stricter
budgets/checks and registered actions in the four slots. Dependencies inside a
slot form an acyclic graph and all required branches join. Project-to-project
inheritance, multiple Bases, arbitrary commands/providers, skipped core gates and
cross-slot reordering are unavailable. Graph layout belongs to presentation;
moving a node visually cannot change a protected dependency.

Use `lifecycle.definition.validate` with `{yaml}`. Present the proposed effective
configuration and unresolved field/node issues. To retain an incomplete edit,
use `lifecycle.draft.save`. Once the user's actual configuration intent is clear
and the current validation returns `ready: true`, call
`lifecycle.definition.save-and-activate` with the exact `{yaml, validationDigest}`
and a fresh mutation envelope. Alternatively activate a saved exact revision
using its supported revision/digest fields. On a genuine conflict, read current
state and preserve the draft; do not overwrite another client's changes.

Read back `lifecycle.definition.inspect`, the active revision and its compiled
definition. Activation changes only the project definition. It does not create
an instance, start coding/CI, approve assets or authorize a software release.
Use the existing graph/YAML editor only on installations where it is still
available. Keep the original draft and any unsaved changes before migration.
The monitor remains read-only. A simulated card does not establish that the
Desktop editor is ready for cutover. Feedback activation is separate.

An imported legacy project/goal/asset-validation Run is historical domain data;
it does not supply missing lifecycle settings or become an active definition.
If the service reports a legacy binding, its original records can inform the
wizard. Keep their scopes, IDs and receipt meanings intact. The separate
`runtime.legacy.*` transport uses its original family revision; new lifecycle
mutations continue using the current project revision from this service.

## Role workflows and delegated tasks

Read `orchestration.workflow.inspect` and `orchestration.budget.inspect` with
empty input. Retain the exact active lifecycle definition ID and the current
draft revision. Use the project revision for the outer mutation envelope.
Do not substitute a draft, a historical instance or the latest version label.

1. Save `orchestration.workflow.save` with `{draftRevision, workflow}`. The
   first draft revision is zero. The workflow contains `definitionRevisionId`,
   `roles`, `tasks`, `subprocesses` and `budget`. Missing fields can be saved.
   Use unique role IDs, scoped tools and repository paths, and one profile
   per role. Set each route to `host-subagent` or `opencode`. Multiple roles
   may use the same profile. Keep role permissions and metering separate.
   Give each task its own ID, roleId, purpose, dependsOn and writePaths.
   A subprocess groups approved extension IDs in one Base slot under an
   exact ID and version. Select a new version when its contents change.
2. Run `orchestration.workflow.validate` with empty input. Compare the effective
   graph, roles, profile bindings, subprocess versions and limits. Preserve
   unknown YAML fields and presentation data through every graph or language
   edit. Reject an edit if its round trip cannot preserve them. Do not change
   mandatory dependencies or approval requirements. Save the corrected
   draft first, then validate it again.
3. With current owner authority call `orchestration.workflow.activate` with
   the exact `validationDigest`. Read back the active digest and revision.
   Existing instances retain their original workflow. An activation cannot
   increase an execution grant, start work or approve publication.
4. Use [governed execution](execution.md) for plan, permit and lifecycle
   instance admission. Start `orchestration.run.start` with `instanceId`,
   `workflowDigest`, `permitDigest` and the authorized `automatic` setting.
   Only the service can resolve the protected permit. Read
   `orchestration.run.inspect` for that instance. For manual dispatch use
   `orchestration.task.prepare` with `instanceId` and `taskId` once.
5. Read `orchestration.operation.inspect` for the original `operationId`.
   For host delegation obtain the `offerDigest` from task preparation and
   use that as `intentDigest` for `orchestration.host.claim`. The operation’s
   journal digest is a separate binding. Preserve the exact claim request
   and the first response. Read `orchestration.host.offer` to check the
   original host, scope, claim digest, attempt, generation, worktree,
   permissions and lease. This readback has `launch: false` and never
   grants a second launch.

   Use the operator's authenticated connector. The connector supplies
   session proof in the transport header `x-runtime-delegation` for the
   original claim, task detail read and every report. Never paste the
   proof into the conversation or tool inputs. Without the session proof
   leave the task waiting. A bearer token alone does not identify a child.

   Only the client that performed the first successful claim may invoke the
   host’s delegated-task command. Require the host’s local atomic register
   to reserve exactly one launch for that operation and attempt before
   invoking the command. Record the original child ID against the same
   reservation. If registration, isolation, current permission or the original
   outcome cannot be established, stop and reconcile. Never use a replayed
   claim receipt, expired lease or missing child ID to create another task.

   Use `orchestration.host.report` with the operation ID and a sequenced
   event. Bind the real child ID, generation, previous digest and sequence.
   Report `RUNNING` before the terminal observation. Include the result
   digest only for `SUBMITTED`. A report awaits independent verification.
   Never impersonate the child, reviewer or owner. Reuse an agent only
   serially with isolated context and narrowed permissions. A role alias
   does not establish independence.
6. OpenCode uses a protected project-scoped API key reference and verified
   model and endpoint. Keep keys out of YAML, tools, cards, logs and shell
   arguments. Reject ambient credentials, subscription access and automatic
   fallback. A missing host or model pauses its dependent tasks. Report
   unknown usage, cost or identity as unknown. Shared profiles retain
   aggregate project and credential limits. A second role is not evidence
   of a distinct model. Check a registered OpenCode binding with
   `orchestration.profile.inspect`, supplying the selected `role` and
   `scope` with `dataClasses` and `reservedCostMicros`. A response with
   `liveRequest: false` verifies the retained registration. Do not claim
   a fresh provider test without its separate authorized receipt.
   For a protected one-use metadata check, use the returned
   `bindingDigest` and operator-provided `checkId` with the same role and
   scope in `orchestration.profile.test`. Read the original receipt and
   inspect the binding again. Only save a matching VERIFIED result via
   `orchestration.profile.save`. This saves a scoped reference and never
   generates model output. Stop on uncertain outcomes. Never ask for keys.
   For an explicitly requested paid check, use the original signed card
   with a separate one-use `runtime-profile-check/v2` grant. Select
   `PAID_ECHO` for both test and save. Review the provider, model and
   possible charge before confirming. One synthetic message is limited
   to 64 output tokens and 45 seconds. Input may also be billed. Never
   switch to a paid test after a failed lookup, request plaintext keys,
   use project data, retry a lost response or infer a zero price. Inspect
   the same check and ledger before separately confirming a verified save.
   If uncertain, retain the intent and obtain independent reconciliation.
7. For intervention use `orchestration.run.control` with the instance ID,
   `action` and reviewed `reasonDigest`. Pause before `TAKE_OVER`, check
   outstanding writes and read the receipt. After `RETURN`, verify changes
   before `RESUME`. Cancellation leaves uncertain effects under review.
   Inspect the original operation after disconnect, expiry or restart and
   use `orchestration.task.reconcile` only for its original service readback.
   Do not transfer, reset or reissue uncertain work.

Review the exact candidate via `lifecycle.authority.preview` with release
kind, instance, candidate digest and expiry. Show the evidence and decision
scope. Only the authenticated decision source supplies evidence for
`lifecycle.authority.record`. Read back the original decision and receipt.
Keep publication and release acceptance separate.

## Project memory and plan review

Check the connected service's advertised operations, workspace, project and
current revision. Use only that project's authorized service records. Keep raw
prompts, credentials, private logs and other projects out of the review.

1. Read `orchestration.memory.search` with the known `instanceId`, or use
   empty input to locate a prior operation in this project. Compare the
   original goal, candidate, receipts, cutoff and evidence gaps. Before a
   new version, read `orchestration.lesson.search` with empty input. With an
   existing instance, include its ID to retrieve applicable matches. Recheck
   applicability, expiry and counterexamples. A historical improvement
   supplies neither today's acceptance evidence nor execution authority.
2. Read `orchestration.retrospective.read` for the instance. If a new report
   is requested and authorized, submit `orchestration.retrospective.create`
   with `instanceId`. Separate observed failures, waits, unknown outcomes and
   hypotheses. Reconcile uncertain effects before any new dispatch.
3. Use `orchestration.adjustment.preview` with that instance ID. Explain the
   current order, proposed priority, unchanged obligations, risks, blockers,
   costs, rollback conditions and missing comparisons. If authorized, submit
   `orchestration.adjustment.propose` with the exact instance and report IDs.
   The card proposes only `PRIORITIZE_INDEPENDENT`. A change in acceptance,
   cost, role, Base or release scope needs its original decision process.
4. Have the independent reviewer reopen the current proposal in the card.
   Show its ID, digest, change and impact. Rejection keeps the previous plan.
   Acceptance of a priority change records a decision only. Use
   `orchestration.adjustment.decide` with `instanceId`, `proposalId`,
   `expectedDigest` from this preview and the explicit `decision` of
   `APPROVE` or `REJECT`. Only rejection is offered for a scope change.
   Confirm the original receipt and read the proposal again after reconnect.
   Use the same `proposalId` and `instanceId` in `orchestration.adjustment.preview`
   to retrieve an earlier decision, including a rejected proposal.
   If the revision or digest changed, stop and review the new differences.
5. For authorized application, re-read the latest digest and use
   `orchestration.adjustment.apply` with `instanceId`, `proposalId` and
   `expectedDigest`. Have an independent reviewer assess the result using
   `orchestration.adjustment.evaluate` with the latest binding. Compare
   required work and side effects before timing. Unavailable or incomparable
   evidence stays unknown. Reconcile irreversible effects separately.

The overview and monitor show read-only summaries. Check observation time,
staleness and missing evidence before relying on them. For every write follow
the card or text procedure below and retain the original request ID.

## Interactive review and text fallback

When the host presents the [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview)
resource, select the visible project with `runtime.card.select` and empty
input. This changes the current card context only. Read the selected project’s
`runtime.status`. Switching the project invalidates the previous cards.
For `runtime.card.preview`, pass the proposed write operation and its input,
stable request ID and expected revision. Show the exact scope, change,
expiry and candidate when relevant. For a confirmed request, submit the
unchanged returned card as `{card}` to `runtime.card.submit` with the same
outer project ID, request ID and revision. Inspect the original receipt.

If the host lacks cards, use the original write operation directly through
`runtime_write` with that same envelope and the same authorization checks.
After a lost response, first read `runtime.receipt.read` using the original
request ID. An expired or invalidated card is not a reason to issue a new
external request. Read current state, reconcile outstanding effects and
review changes before any new action. Distinguish actual host behavior
from simulated UI tests in acceptance reports.

## Feedback-driven lifecycle configuration

On a Runtime build that advertises `feedback.project.validate`, use
`runtime_read` to check the proposed feedback configuration in the selected
workspace and project. The operation takes the workspace and project IDs,
`feedbackBindingRef`, `reviewBindingRef`, `linearTeamRef`,
`githubRepositoryRef`, `cursorAgentRef`, `harnessRuleRef`,
`mergePolicyRef` and `reviewWindowMinutes: 60`. Reuse protected registered
binding references. The feedback and review bindings may identify the same
connection when it supports both roles.

Show the returned draft digest and structural errors. A `VALID` structure
and `providerBindings: NOT_EVALUATED` preserve the draft review boundary.
Provider binding verification and the exact owner activation decision take
place through their separately advertised operations.

Use `feedback.project.inspect` to obtain the current revision and retained
configuration, or `feedback.project.draft.save` with the scoped project IDs
and the fields collected so far. Use the returned `missingFields` to guide
remaining questions. Preserve the original request ID for exact replay.
A saved draft does not take effect or authorize external work.

When the user supplies feedback YAML, pass the original text as `input: {yaml}`
for validation and saving. Keep `workspaceId` and `projectId` inside the YAML,
and use that same project in the outer tool envelope. Save against the revision
from `feedback.project.inspect`. On readback, check `draft.yamlDigest` and the
original `draft.yaml` so comments and formatting survive. After an uncertain
save, read the original `runtime.receipt.read` request before attempting
another mutation.

If the operator defers provider setup, save the available configuration and
read it back. Report the saved draft digest and unresolved bindings.
`FEEDBACK_ACTIVATION_UNAVAILABLE`, `FEEDBACK_BINDINGS_UNVERIFIED` and
`NOT_EVALUATED` leave the draft saved and activation pending. Leave the
same draft available for the next properly configured session.

With an active Project Lifecycle and all seven registered bindings available,
the named owner can call `feedback.project.activation.preview` via `runtime_read`.
Present the exact candidate digest, draft, lifecycle, binding and policy revisions,
and expiry. Record the owner's explicit approval for that candidate through the
registered decision source. Use its evidence reference and the preview's
project revision with `feedback.project.activate` via `runtime_write`. Supply
`candidateDigest`, `decision: approve` and `evidenceRef`. Review again if the
candidate or its preconditions changed. The activation receipt controls the
feedback configuration only. Execution and release require their own authority.
After activation, read `feedback.project.inspect` and confirm
`active.activationId` matches the receipt. `matchesSavedDraft` checks the
configuration digest and the reviewed YAML digest. Changes to comments or
formatting require a new activation review if the owner wants to activate
that YAML.
