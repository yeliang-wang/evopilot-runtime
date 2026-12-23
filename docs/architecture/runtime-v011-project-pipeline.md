# Replacement ADR · v0.11.0 Preview project release acceptance

English | [简体中文](../zh-CN/runtime-v011-project-pipeline.md)

## Decision and limits

The approved M12 revision supersedes the project onboarding schedule and fixed inventory of the [R3 decision](runtime-v011-host-independence.md) at `0e63962134486be3a86dd1aa38d740b841166d9e`. The original 87 pre-release cases retain their obligations, including eight separately evidenced R3 subscenarios. The [catalog](../../governance/acceptance-v011.json) adds PIPE-01 as one pre-release case with 18 mandatory checks. SELF-01 adds a separate production case. The total is 114 main cases, 113 before publication and DEL-04 alone afterwards. No deferrals. This decision defines acceptance criteria. Product acceptance remains unevaluated and release requires separate approval.

The project owns planning, impact analysis, selection, reuse, jobs and business verdicts. Runtime must validate, dispatch, reconcile and record through the common Python interface. Exercise two valid project policies on identical input to detect controller overrides. Keep project counts and estimated savings out of shared policy.

PIPE-01 covers adapter behavior only. The four-project decision below replaces the previous project inputs. HOST-02/03 remain separate obligations.

## Evidence required before PIPE-01 credit

Run the original Runtime candidate package through the public control interface with real Python processes and executable adapters. Use controlled test repositories and isolated external substitutes with independent ledgers. Block if any prerequisite is missing. Prototypes, simulated controllers, source CI, historical diffs and inventory snapshots cannot establish a pass. For EQ-03 through EQ-06 compare full, impact-based and conservative policies on identical inputs. An incomplete plan permits zero dispatches. Missing results block completion.

For each check bind the candidate digest, project plan, execution identity, request, native receipts, independent audit and cleanup. Preserve both successful and adverse paths. Reject missing, skipped, duplicated, tampered, unauthorized, mismatched or unverifiable evidence and unresolved cleanup. Compare full and incremental runs on identical input, tools and environment. Record job counts, elapsed time with units, external calls and human interventions. Require measured reductions for documentation and single-component examples, zero missed known failures, intact approvals and identical required artifacts. Claim speedup only when measured.

## Mandatory checks within PIPE-01

| ID | Exercise and acceptance criterion | Evidence |
| --- | --- | --- |
| EQ-01 | Run local checks, branch CI, candidate creation, acceptance, merge, promotion, readback and cleanup on a protected test branch. Match baseline order, approval subjects and deliverables. Omit approval and verify no unauthorized effect. | Plan, stage trace, three approval classes and manifest |
| EQ-02 | Run the same business validator directly and through Runtime on good and degraded samples. Match every verdict. Fallback cannot satisfy the required routing capability. | Contract digest, both raw outputs and diff |
| EQ-03 | For an unpackaged README edit with or without a regenerated manifest, run only documentation checks and repository readback. Verify zero product E2E, builds and database operations. Request a release separately for the same edit and require its own project plan. | Intent, checks and external counts |
| EQ-04 | Compare full and selective runs for a single endpoint patch, then vary project policy. Dispatch exactly each plan. Selection must reduce actual jobs and retain every known failure. | Impact map, plans, dispatches and outcomes |
| EQ-05 | Change shared dispatch and separately remove dependency data. Follow the relay policy. Run both endpoints for shared changes and block when dependencies are missing. | Dependencies, project decisions and dispatch diff |
| EQ-06 | Add a capability and run its new cases. Reject both plans and results missing a frozen obligation. Project review identifies undeclared requirements. | Contract versions, inventory diff and rejection |
| EQ-07 | Reference sealed branch evidence with project permission and proof of candidate equivalence. Separate references from jobs run. Require zero external database calls after finalization and no extra build. | Source digests, comparison, references and counts |
| EQ-08 | Reject wrong project, wrong package, expiry, unknown cleanup, tampering and missing original receipt individually. No implicit rerun or prohibited database access. | Source references and rejection reasons |
| EQ-09 | Disconnect the Host and resume from a new client. Authorized Python jobs continue, dependent work waits and the same run resumes without extra model or job dispatch. | Disconnect log, process records and run readback |
| EQ-10 | Restart isolated Runtime during an external pipeline. Reconcile the same pipeline ID from the last event position without repeating finished jobs. | Boot identities, checkpoint and pipeline/job counts |
| EQ-11 | Simulate a busy local target (LOCAL_TARGET_BUSY). Retry only the permitted original job once on the same pipeline. Retain first failure and reject expired or repeated choices. | Failure, option digest, authority, retry and readback |
| EQ-12 | Lose a response after a write. Reconnect two clients. Block resend while unknown, then recover from the verified original receipt. Count exactly one write. | Independent ledger, operation ID and reconciliation |
| EQ-13 | Attempt same-name substitution. Promote only approved, tested bytes without rebuilding. Mismatch produces no publication. | Build identity, digests, approval and promotion records |
| EQ-14 | Verify main, tag, release, downloads, docs and companion deliverables. Inject document or artifact mismatch and exercise project rollback and cleanup. Only full agreement closes the project. DEL-04 remains separate. | Independent downloads, document digests and recovery report |
| EQ-15 | Submit concurrently from two clients and replay after restart. Recover one original receipt and one external effect. Reject changed parameters under the same request ID. | Requests, native receipt and effect counts |
| EQ-16 | Try direct jobs, template edits, stale authority and forged success through isolated CI and project entry points. Protected targets stay unchanged. Protection drift blocks onboarding. | Permissions, denials and before/after state |
| EQ-17 | In a separate batch run and seal actual failures and fixes in the generated repositories. Replay independently in a new batch. Compare full and selective replay, then remove a key mapping. Require zero missed failures and reject false zero matches. Separate historical and injected samples. | Sealed test receipts, expected set, selection diff and negative result |
| EQ-18 | Compare browser, native jobs and Runtime during waiting, running, failure, recovery and completion. Match state, pipeline ID and executed/reused counts. Recover after stream loss, hide unauthorized projects and reject writes. | Screenshots, events, native state and denials |

## Migration and rollback

Follow the [migration guide](../runtime-v011-migration.md) and [RS1 sandbox](runtime-release-sandbox.md). Bind the revised Roadmap, Target and path guards before updating the sandbox and its self-tests. Use the [single v0 suite](../../test/e2e-v0/README-v011.md) with the revised inventory and new evidence. Keep old approvals and receipts bound to their historical scope. Recheck live private R12 eligibility for the changed tool digest. Rollback never restores external project access. Stop dispatch, preserve both histories and pending operations, reconcile uncertain effects without redispatch and block release under the old inventory.

## Four-project replacement decision

The approved adapter-only revision supersedes the requirement to run external projects. For PIPE-01 the Runtime suite generates four private repositories from scratch. Each declares its own jobs and verdicts and has separate source, credentials, directories, journal and local target. Use the unchanged public Python protocol. Pin the active controller before testing its successor. A candidate cannot replace that controller or approve itself.

| Project | Required path |
| --- | --- |
| `relay` | Existing sandbox, routing and evidence reuse |
| `parcel` | Existing sandbox, pinned controller and recovery |
| `catalog` | New sandbox, schema checks |
| `rules` | New sandbox, rule checks |

Test rollback for both existing sandboxes. For each new project start without a sandbox, reject a missing business contract and run after supplying it. Each project must demonstrate planning, execution, failure and recovery or delivery verification. Require independent evidence for each EQ, each project and cross-project isolation. Reject cross-project writes.

Admit only independently registered, pinned inputs generated by the suite. Guards must deny external repositories, imported samples or artifacts (including redacted or renamed copies), real credentials, path escapes and proxy forwarding. Test adapter confinement, wrong identity, stale bindings, revocation, replay and recovery. No real databases, paid calls, daily installation changes or production operations.

Only after publication may an external project separately authorize formal onboarding. It supplies its version, sandbox, business contract, impact graph, selection policy and executor. Require that project's own E2E evidence before claiming onboarding. Release starts no project work.

## Deterministic onboarding

The Python 3.9+ command `evopilot-pipeline` needs no Expert, Agent, model key or hosted service. For isolated qualification on macOS, prepare two separate, non-overlapping private directories (0700, absolute canonical paths). Use an empty `STATE` and a dedicated `ROOT` containing a reviewed read-only snapshot of the generated test repository under `source/`. Set `SHA` to its verified 40-character Git commit. Never put credentials in the project tree or adapter output. Use trusted project code only. The process tree runs under macOS sandbox-exec with network denied and project writes confined to `work/`. Registration fails closed without that isolation.

* **New.** `scan` does not execute repository code. Without a recognized sandbox it reports `NEW`. CI files alone do not establish a compatible sandbox. `init` creates the workspace and `.evopilot/pipeline.yaml` (strict JSON subset of YAML). If missing, `adapter.py` is an intentionally incomplete template. The project implements the adapter and declares its own inputs. Run `bind` with the same setup arguments and repeated `--input` paths to complete an empty template.
* **Compatibility.** `COMPATIBLE` signals detection of a known entry such as `tools/gitlab/release_lifecycle.py` or `tools/release/controller/index.py`. It does not certify compatibility. Supply the project wrapper as `ROOT/adapter.py` and include the original entry and contracts as inputs. Runtime preserves existing scripts and CI. A tracked `.evopilot/pipeline.yaml` must match the v1 binding (the tracked commit field may say `snapshot`). Unknown formats or mismatched inputs block. No arbitrary script translation. Before registration, `migrate` upgrades a matching local v0 template to v1. `rollback` restores the original bytes only if the migration output still matches. Use a fresh private workspace for changed registered bindings.

Example with a project-supplied adapter and one contract under `source/test/`.

```sh
evopilot-pipeline scan --project example --home "$STATE" --root "$ROOT" --source "$SHA"
evopilot-pipeline init --project example --home "$STATE" --root "$ROOT" --source "$SHA" --input test/contract.json
evopilot-pipeline register --project example --home "$STATE" --root "$ROOT" --source "$SHA"
evopilot-pipeline start --project example --home "$STATE" --grant "$STATE/example.grant" --run rehearsal --step
evopilot-pipeline resume --project example --home "$STATE" --grant "$STATE/example.grant" --run rehearsal
```

The [protocol](../../governance/release/project-pipeline-v1.json) uses one UTF-8 JSON object each way over stdin/stdout (128 KiB max). Requests carry schema, projectId, sourceCommit, runId, operationId, action, input, job and planDigest. Echo projectId, runId, operationId and action with the response schema, status and result. Report capabilities in `describe`, and valid, sourceCommit and input hashes in `validate` (field `inputs`). For intent `qualification`, return a rationale and ordered jobs with unique id and action. The project owns selection, reuse and business checks. Run execute, verify, readback and cleanup in order. Only explicitly declared local simulations may exercise promotion or publication. Each successful job supplies summary and evidenceSha256. Verification also requires businessPassed and cleanup requires clean.

Registration binds the controller, adapter and inputs. Keep the grant private. Repeating start reads the existing run. Use `status` or `evidence` with the same arguments as resume. An uncertain dispatch blocks new work. Use `reconcile` with that run to look up the original operationId. Only a confirmed COMPLETE with a matching receipt permits progress. Then resume. `revoke --project example --home "$STATE"` disables the grant. Preserve the private SQLite journal and project evidence. These rehearsals never authorize a release.

## R3 integration amendment

Keep the four generated projects and all eighteen EQ scenarios. The same four first jobs must overlap. During that overlap an independent contender on one of those journals must be refused without dispatch. After the original lock is released, a separate real job on that very journal must fail while the other three jobs are still active. Prove continued completion, exact identities, causal order, restart and cross-project isolation. Reject a substituted time, fifth journal or busy response presented as the failure.

Persist the project, authorized principal, client request ID and immutable input digest before dispatch. An identical concurrent request waits for the original receipt without a second dispatch. Conflicting input is rejected. An uncertain effect requires reconciliation. Requests without an ID keep their existing semantics. Never manufacture IDs for previous runs. Only authenticated, unexpired, project-scoped local registrations can supply a sanitized waiting, running, failed, recovering or completed view with separate execution and reuse counts. Mark disconnected views stale.

Keep the README-only case and separately record any required project-generated manifest alongside the full Git diff. Require byte-exact regeneration with a pinned tool and preserve policy, authorization, ownership and protected paths. Reject any extra file, missing check, unresolved selection or unsupported reuse. Compare all project-declared checks and readback against actual execution, including the minimum maintenance obligations. Require a strict reduction from the full baseline and a distinct release-intent path. Retain failing baseline results separately from corrected test copies.

### Protected requests and local monitoring

Use a fresh isolated project root and private home. Supply an expiry in Unix seconds with `register --valid-until`. Record the returned `protectionDigest`. Both the CI adapter and the local project adapter use the registered grant file and the same three arguments on `start`, `resume` and `reconcile`.

| Argument | Contract |
| --- | --- |
| `--entry` | `ci` or `project` identifies the transport. Neither value grants authority. |
| `--request-id` | Lowercase ID starting with a letter, followed by up to 63 lowercase letters, digits or hyphens. Reuse for a retry of exactly the same operation. |
| `--protection-digest` | The digest returned for that registration. Changes to source inputs, adapter, registration or controller invalidate dispatch. |

The journal binds the local owner and grant, project, request ID, action, run, step mode and protected inputs. A competing reader waits up to 30 seconds for the saved receipt. For `BUSY`, retry the same request. For `UNKNOWN`, inspect `status` and reconcile the pending operation under a new request ID. Never send the job again to resolve uncertainty. A repeated request reads its original response even after later progress. A timed registration cannot drop these options. Existing untimed registrations retain their original interface and cannot be used for live projection. Keep the original controller available to resolve old operations.

The administrator can create a private `project-monitor.json` in the Runtime state directory, mode 0600, with schema `runtime-project-monitor-registry/v1`, `workspaceId` and a `projects` array. Each entry supplies `projectId`, `readers` (each with `principalId` and integer `revision`), UTC `expiresAt`, the absolute local `ledgerPath` ending in `<projectId>/journal.sqlite3`, `ledgerId` from registration, `bindingDigest` (lowercase SHA-256 of the exact registration binding bytes), and decimal strings `dev` and `ino` from the file identity. Keep state, project home and ledger directory mode 0700. Never put the grant or registry in a browser request.

The monitor shows at most 20 runs. Executed counts job dispatches including cleanup. Probes and retries of a saved request do not count. A project may include `result.reuse`, an array of distinct `{runId, jobId, evidenceSha256}` references to successful execute jobs from completed runs under the same binding. The controller checks the original receipts, including reconciled results. A referenced job cannot also be selected in the new plan. These counters do not change project policy or authorize release.

## Replacement ADR for SELF-01

The post-publication onboarding rule changes only for evopilot-runtime. PIPE-01 tests isolation with four generated repositories. It cannot show that the real Runtime repository and its existing release sandbox work with the candidate. SELF-01 requires that proof before publication. DataRig, Ontology and Harness remain outside scope, including their environments and credentials.

1. After local regression and source CI, an independent host checks the repository, commit, workflow, run, attempt, original unpublished package and digests against current authority and rollback conditions. Boot that immutable package separately from the old service and daily plugin. Require explicit production authorization before any registration write.
2. Anchor the current Mac's persistent Runtime v0.11 registry to the service identity and system owner. Inspect existing homes, legacy ledgers and all pending and revoked records across projects. Reject a substituted root, temporary tenant, earlier success for another project or uncertain provenance. Timestamps and per-project records alone cannot establish order.
3. Serialize registration across processes. Persist intent separately from successful sequence allocation. Require an independent reader to verify success number 1, evopilot-runtime, repository identity and current grant. Preserve failures. Repeated requests read the original result. Reconcile interrupted operations by original intent without redispatch.
4. Use COMPATIBLE mode through project-pipeline/v1. The Runtime project supplies the Python adapter, original sandbox entry, inputs, version plan, selection and verdicts. Keep project rules out of the shared controller. Deny network, model access and release credentials to the adapter. Exercise discovery, validation, planning, real candidate checks, independent verification, readback and cleanup of temporary resources only. Retain the registration.
5. The project job ends before SELF-01 evaluation. At S3 and again before the first public write an independent host compares registration, authority, original package, request, jobs, native outputs, observed effects and cleanup. Block on missing, skipped, expired or unverifiable evidence. Keep release approval independent. DEL-04 checks the public bytes, fresh installation and continuing first registration without repackaging or registering again.

## Read-only memory view

`evopilot-pipeline memory --home "$HOME_DIR" --project "$PROJECT" --run "$RUN" --grant "$GRANT"` checks the original registration and run. It returns digests of up to 100 recent events, a truncation flag and the next action from the frozen plan. Unconfirmed results allow only reconciliation. Never infer new actions from an older adapter.
