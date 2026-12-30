# Runtime roadmap

Current evolution: Runtime v0.9 independent lifecycle service, including the
[token usage addendum](../governance/token-usage-v090.json). Implementation and
acceptance are separate; exact publication records remain on the Release page.

Runtime owns project execution, decisions, durable claims, receipts and audit.
In v0.9 it also owns its Expert, HTTP MCP integration and token usage reporting.
Ontology and Harness retain their asset responsibilities; neither participates
in statistics. The parent becomes introduction, index and navigation. Historical
sections below retain the earlier composition and release boundaries.

The user-requested statistics addition is part of this v0.9 delivery. It binds
usage to actual Base stages and instances, retains a source ledger across chats,
retries and versions, and supplies stage, publication-time and closure reports
through Runtime's own Expert, Markdown and JSON. Collection gaps remain explicit;
report generation neither changes stage outcomes nor gates a project's release.
No cost estimation, budget control, scoring or additional Dashboard is included.

The original 64 groups / 22 scenarios / 664 instances remain required. The
addendum contributes UT01–UT24: 23 pre-release and one current-installation check,
for 688 original-plus-usage instances (678 pre-release, 10 post-release). These additional
engineering checks do not turn statistics into a consuming-project quality gate.

This document distinguishes existing behavior, historical repair, proposed work and deferred targets. A roadmap entry is not an implementation, acceptance result or release decision. Exact verification and project-specific evidence remain private and candidate-bound.

## Existing behavior

Runtime provides scoped projects, immutable goals, exact Ontology/Harness pins, reviewed plans, human decisions, SQLite WAL/FULL persistence, revision CAS, idempotent receipts and atomic audit. Dispatch commits one durable claim before invoking trusted code. Uncertain execution is inspected and reconciled without redispatch. See the [service API](service.md).

The [standalone CLI](cli.md) provides discovery, bounded JSON requests and explicit workspace initialization. Project/goal planning and inspection need no execution provider. Preparing a run requires trusted material resolvers; execution and receipt inspection require their respective callbacks. The standalone bin configures none of these providers. [Parent EvoPilot](https://github.com/yeliang-wang/evopilot) documents composition and the Codex entry separately.

## Historical v0.1.1 repair

The [v0.1.1 Preview](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.1.1) repair covered strict TypeScript, compiled JavaScript/declarations, source and release packaging, public documentation, repository links and factual contributor attribution. Its scope preserved public API behavior, asset v1 contracts, vendor/provenance and historical code; it did not add feature scope or daily-state migration. [v0.1.0 Preview](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.1.0) remains the historical baseline. These historical scope statements do not restrict a separately approved later Target.

## v0.2.0 Workspace identity and recovery

The current source includes owner-scoped Workspace snapshot and same-host relocation APIs, described in [the service reference](service.md#workspace-snapshots-and-relocation). The parent coordinates quiescence, consistent copying and connection changes. Runtime verifies exact identity and snapshot digests and appends location lineage without rewriting historical business records, decisions, claims, receipts or audit.

Unresolved execution is inspected and reconciled without redispatch. Recovery must retain same-host key prerequisites and work written after cutover. Cross-machine recovery is outside this scope. This section records scope and source behavior, not a new claim that an installation, migration or release has passed acceptance.

## v0.3.0 Preview: corrected v1 contracts and project conformance

Published in the v0.3.0 Preview under the approved parent `governance/standards-v03.json` Target. This section retains that bounded standards-correction scope. Publication does not imply daily installation cutover, business-project acceptance or v1.0 readiness.

- Correct the shared contracts consumed with the owners' corrected `specifications/v1`. Do not create an asset `specifications/v2` merely to preserve the earlier incomplete standard. Preserve historical bytes and receipts; distinguish corrected material through explicit contract identity and the actual standard digest, not the `v1` string alone. The parent remains the canonical shared-contract producer.
- Bind prepared work, decisions, claims and results to exact source revisions, project scope, asset delivery references, applicable standard digests, effective configuration, tool identity and acceptance requirements. Drift invalidates reuse; old approval and old reports do not become evidence for a different candidate.
- Add controlled local collection recipes through the public provider boundary. Before execution, bind the executable, arguments, source snapshot, working directory, permitted outputs and applicable authority. After execution, retain exit status, raw output, tool/environment identity and a durable collection receipt. Only then can validation bind those actual observations. A user-editable JSON assertion is not proof that a command ran.
- Coordinate complete project acceptance against the fixed union of product and reviewed project requirements. Owners retain model and rule semantics; Runtime checks the required result identities, provenance and receipts. Missing, skipped, stale, unknown or conflicting results cannot become complete through an aggregate `passed` flag.
- Preserve bounded execution, timeout and cancellation handling, durable identity, idempotency, inspection and recovery. An uncertain or `UNKNOWN` outcome requires reconciliation before any dispatch decision; a retry must not silently repeat external work.
- Verify historical readback, isolated recovery and package/installed-entry identity before real-data cutover. The parent coordinates private project re-extraction and user journeys; public Roadmaps contain neither their content nor their progress.

The fixed acceptance must exercise stale source and configuration, changed standard digests, forged/imported observations, missing requirement IDs, partial output, timeout, cancellation, restart and uncertain results. Exact candidate evidence is required for both successful and correctly rejected cases. These baseline controls belong in v0.3.0 and are not deferred to the future targets below.

## Evolution targets

RUN-F01–F03 remain deferred product directions. `CANDIDATE` records a follow-up direction; `CONDITIONAL_RESEARCH` first requires a concrete need and feasibility review. Their versions and dates are not assigned. RUN-F04 has the bounded v0.6 implementation described below. Future extensions still require a demonstrated use case, bounded Target, compatibility review and concrete acceptance; these entries do not alter the parent's v1.0 readiness criteria.

### RUN-F01: external executor adapters

- **Status:** `CONDITIONAL_RESEARCH`; not scheduled.
- **Trigger:** A supported project needs repeatable execution through an existing CI system or a module executor such as [Dagger](https://docs.dagger.io/reference/modules/), beyond the bounded local collection recipe.
- **Scope and boundary:** Add explicit adapters through Runtime's public provider interface. Bind the authorized operation to the exact source, environment, command, inputs, asset/standard identity and receipt. Reuse the executor's build/test capabilities; do not build a competing CI platform or grant an arbitrary agent unlimited authority. Remote production deployment is not implied.
- **Acceptance:** Compare equivalent local/provider runs with pinned inputs; retain actual external run and artifact identities. Exercise authorization rejection, source/configuration drift, duplicate requests, timeout, cancellation, partial completion, lost responses, restart and reconciliation. Uncertain submission must be inspected, not resubmitted blindly. Secret references must remain references, with no secret bytes in public reports.

### RUN-F02: sustained reliability and scale budgets

- **Status:** `CANDIDATE`; broader reliability/scale work is not scheduled. Bounded Workspace maintenance and explanatory state are included in RUN-F05's accepted v0.7 plan below; implementation is isolated.
- **Trigger:** Multiple real projects or measured workload growth exposes limits beyond the current bounded asset and execution cases.
- **Scope and boundary:** Establish reproducible budgets for large asset packages, long-running execution, concurrency, storage growth and resource use, with candidate-bound benchmarks and recovery records. This is Runtime reliability work, not continuous monitoring of a project's production business service. Existing v0.3.0 timeout, bounded-resource and recovery requirements remain mandatory now.
- **Acceptance:** Define workload sizes and pass/fail thresholds before execution; record tool, hardware and environment identity. Test resource exhaustion, output limits, interrupted persistence, concurrent requests and recovery under load. Verify bounded failure without fabricated PASS results, duplicate execution, lost receipts or changes to immutable history. Publish synthetic reproducible fixtures and measurements without private project data.

### RUN-F03: explicitly selected source-drift checks

- **Status:** `CONDITIONAL_RESEARCH`; evaluate only when explicitly requested.
- **Trigger:** A user needs opt-in notifications or periodic/on-demand checks because project sources change outside an EvoPilot-guided session.
- **Scope and boundary:** Inspect the selected source scope against its bound revision and report changes with affected assets and recommended review or revalidation. Selection must identify scope, cadence if any, delivery destination and stop behavior. Do not promise real-time background synchronization; do not automatically rewrite assets, approve changes or publish software.
- **Acceptance:** With no selection, perform no scheduled checks or notifications. With explicit selection, detect covered source changes, report unresolved impact honestly, avoid repeated unchanged notifications, and support cancellation. Verify that changed files produce suggestions while asset deliveries, approval state and release state remain unchanged until their normal workflows run. Exclude secrets and unrelated private paths from notifications.

### RUN-F04: reviewed repair and runbook execution linkage

- **Status:** implemented for **v0.6.0 Preview** under the [parent response Target](https://github.com/yeliang-wang/evopilot/blob/main/governance/response-v06.json). This is Runtime's part of [EVO-F04](https://github.com/yeliang-wang/evopilot/blob/main/docs/roadmap.md#evo-f04--incident-response-and-asset-learning). Exact published commits and assets are recorded on the [Release page](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.6.0); this entry adds no v1.0 requirement.
- **Trigger:** a real project needs an online repair candidate connected to an approved action and verifiable outcome, beyond the v0.5 review-only ingestion flow.
- **Scope:** resolve the immutable Harness finding and selected guidance through public owner APIs; bind Workspace/project, incident/candidate, private Target/Loop ledger, existing Goal/Run, source revision, runbook revision/digest, environment, parameters, prerequisites, allowed operations and decision evidence. Target/Loop remain governance records unless a separately reviewed contract explicitly changes that model. Preserve the distinction between guidance, an executable plan and authority to dispatch it.
- **Execution:** retain claims and actual executor receipts, including failures, cancellations and partial actions. Read uncertain outcomes before any dispatch decision. Rollback/compensation requires a defined, authorized plan and its own receipts. Reuse the bounded provider boundary; adopt RUN-F01 only if the project demonstrates an additional executor need. No alert, runbook annotation or model recommendation authorizes an automatic patch release or production mutation.
- **Closure and feedback:** reference Harness recovery/regression evidence independently of command exit status. Link postmortem-derived proposals to the original observation and Run; reuse existing feedback delivery and exact owner REUSE/DELIVER decisions. Changed asset pins require re-evaluation; telemetry recovery alone cannot close the repair or establish root-cause removal.
- **Fixed acceptance:** own execution/linkage assertions for EVO-F04-E01–E05 and E08–E10; participate in E06–E07 scope and disposition checks. Test changed source/runbook/environment/parameters, forged or cross-project owner references, missing permission, timeout, cancellation, response loss, duplicate delivery, restart and retained historical readback. Prove no duplicate dispatch after uncertainty and no success inferred from a caller-supplied report. The owning cases live under `test/regression`; parent integration and actual Codex journeys independently verify the complete chain. Actual evidence remains private and exact-candidate-bound.
- **Compatibility:** v0.6 adds the response contract and database marker 5 while preserving native v1 specifications and immutable earlier records. Old readers reject newer state; supported backup/restore preserves response claims and cross-owner references. The supported action remains a pinned Node collector in an isolated copied directory. Java/Maven, remote executors and production remediation remain outside this scope.

## Product limits

Runtime is not a production SRE platform, a general CI replacement, a mechanism for granting arbitrary agents unlimited authority, or an automatic remote production deployment service. Ontology reasoning and Harness policy semantics remain owned by those products. Parent integration and Codex composition remain owned by [parent EvoPilot](https://github.com/yeliang-wang/evopilot).

Build, test, distribution and candidate-bound acceptance evidence is retained separately from this roadmap. Preview does not claim production readiness, GA, old 6.3 feature parity or arbitrary coding-agent support. Capability metadata carries no acceptance or release authority.

Return to the [documentation index](README.md) or [product entry](../README.md).

## Approved v0.4 execution feedback

Published in the v0.4 Preview under the parent [36-variant Target](https://github.com/yeliang-wang/evopilot/blob/main/governance/feedback-v04.json). This owner participates in registered execution feedback through its public APIs while preserving native v0.3 standards and historical records. Candidate-specific Host, recovery and release evidence remain private. v0.5 online Harness has the separate scope below; neither version authorizes v1.0.

## Approved v0.5: online Harness

The fixed [36-variant parent Target](https://github.com/yeliang-wang/evopilot/blob/main/governance/online-harness-v05.json) follows the published v0.4 Preview. This checkout implements that scope; exact candidate acceptance and release receipts remain external.

Harness owns immutable service/environment/deployment/SLO/policy bindings, actual Prometheus measurements, authenticated Alertmanager findings, native Rego evaluation, retained incidents and reviewable regression comparisons. Runtime receives trusted repair candidates; it does not infer a software version or dispatch an autonomous repair. Ontology standards and reviewed semantic evolution remain unchanged. The parent provides the explicitly enabled independent local worker and Expert journeys, with actual installed Codex acceptance.

The delivered scope is a bounded OpenSLO v1 RatioTimeslices profile and macOS arm64/launchd supervision. It does not establish full OpenSLO/Sloth compatibility, production business-SLO acceptance or v1.0 readiness. No second real project, WorkBuddy or original project mutation is included.

### Deferred online follow-ups

| Target candidate | Trigger | Required future evidence / boundary |
|---|---|---|
| Online retention and scale | Real projects reach bounded history/backlog limits | Reviewed retention/export semantics, immutable historical evidence, restart/load tests and explicit no-loss acceptance; no silent pruning |
| Additional supervisors/providers | A concrete project requires another platform or telemetry source | Pinned supported subset, real provider/Host E2E, credentials/network isolation and owned stop/recovery; no blanket compatibility claim |
| Additional SLO semantics | Several projects need calendar/composite/other budgeting methods | Versioned profile compatibility, upstream field/calculation comparisons, negative cases and preserved earlier approvals |

These remaining candidates are not uncompleted v0.5 or v0.6 criteria and have no assigned release date. They require their own reviewed Target. Reviewed response linkage moved into RUN-F04 for v0.6; existing v1.0 readiness conditions remain unchanged.

## v0.6.0 response implementation

RUN-F04 implements the approved parent [v0.6 response Target](https://github.com/yeliang-wang/evopilot/blob/main/governance/response-v06.json), including its execution and recovery portion of the 36 fixed variants. See [response execution](response.md) for the supported profile and API. Technical evidence and published artifacts are distinct; use the [Release page](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.6.0) to identify an actual distribution. Maintained core source uses strict TypeScript; native standards and historical records stay intact.

## RUN-F05: v0.7 explainable workflow state and maintenance

**Status:** `IMPLEMENTED` for v0.7.0 Preview. The parent execution Target fixes 50 acceptance variants. Actual source, installed Host, recovery and release evidence remain private and candidate-bound; this roadmap does not itself grant authority.

**Scope:** own the Runtime contribution to V07-T1–T3. Preserve safe typed prerequisites/errors through parent MCP; expose scoped execution/decision/receipt timelines, incomplete dependencies, already accepted decisions and permitted next steps. Separate asset-stage conformance from product E2E and release readiness. Parent Expert can explain which already authorized tasks remain actionable without treating a local dependency failure as a total project halt. This is not an autonomous Target/coding scheduler or a change to approval policy.

Support parent-coordinated capacity preflight and consistent larger-Workspace maintenance through owned snapshot/recovery APIs. The implementation Target must pin workload, file/byte limits, link/cache handling and time/memory budgets before code changes. Preserve audit, claims, decisions, cross-owner references and uncertain outcomes; interruption, resumed copying or restored state must not redispatch external work. No evidence deletion, live database copying, unbounded limit removal or silent backup exclusions are permitted shortcuts.

**Acceptance mapping:** V07-E01 distinguish owner prerequisites, validation failure, disconnection and uncertainty with safe correlation and retained receipts; E02 surface complete requirements before freeze; E04 show actionable versus blocked work and exact stage/product/release scope without deriving authority from a count; E05 reject stale dependent pins; E06 deterministic scoped queries and explicit cross-owner snapshot freshness; E07 representative-volume backup/isolated restore/interruption/corruption and upgrade recovery with immutable identities; E08 read-only local/Host journeys and current documentation. Cover owned behavior in `test/regression`, with parent `integration/e2e` and actual Codex evidence. Exact-candidate acceptance is recorded independently of this scope document.

The parent owns Codex report composition; Dashboard implementation is excluded. Rebuildable indexes cannot become another execution database; page views cannot dispatch or decide. Future Java/Maven and CI adapters stay in RUN-F01 and require real installed collection/Run/recovery evidence; isolated provider tests alone do not complete that direction. Autonomous scheduling and approval-policy changes need their own Targets and supported external-Agent interfaces. No extra LLM profile, general CI platform, WorkBuddy implementation or production automation is introduced by this plan. Existing v1.0 criteria remain unchanged; a release never silently switches an installation.

### v0.7 project planning addition

The approved parent V07-T0 adds project-scoped conversation provenance, immutable planning revisions and Runtime-owned Roadmap decisions/execution bindings. Ontology and Harness assets retain independent native validation and review. User planning stays private; native specifications/v1 remain unchanged. Installation changes follow the separately authorized stopped-state backup, recovery and Host verification procedure. See the parent [planning decision](https://github.com/yeliang-wang/evopilot/blob/main/docs/adr-planning.md).

## v0.8.2 Preview: transport documentation correction

This synchronized patch supports the parent transport guide and immutable content-specification correction. No owner operations, state markers, native standards or business behavior change. The parent correction Target retains the v0.8.1 acceptance obligations and requires new exact release/install verification. Existing releases and private records remain preserved.

## v0.8.3 Preview documentation closure

This synchronized maintenance release follows the accepted parent v0.8.1 plan and its 72 fixed variants. It corrects current-versus-historical guidance and installation routing, retains all original APIs and state semantics, and requires exact source, package, publication and installed readback evidence. No new product capability or execution authority is introduced.

## Runtime v0.9 approved independent evolution

The current user-approved v0.9 plan and audit additions supersede the historical
Dashboard exclusion and parent-owned integration boundary only for Runtime's
independent lifecycle service and exactly two pages. Follow Runtime's
`governance/roadmap.json`, `governance/target-v090.json`, acceptance catalog and
`docs/architecture/runtime-v090-independence.md`; retain historical records.
M0 formalizes governance and exact acceptance/environment bindings first. Product
implementation requires its scoped work packet and prerequisites; all product
results remain NOT_EVALUATED until actual evidence exists. No owner source or
daily installation mutation is authorized by a scope check. Use the installed
Runtime Expert/public planning workflow; absent retired orchestrator skills are
not restored. Strict TypeScript remains required for new core logic.

## Approved lifecycle correction addendum (2026-11-09)

[The correction ADR](architecture/runtime-v090-correction.md) and `governance/lifecycle-correction-v090.json` add bounded correction, independent branch continuation and versioned evidence applicability. Original 688 acceptance cases remain unchanged; 21 additive cases make 709 (698 PRE, 11 POST). Three separate handoff cases target the exact `EvoPilot-ontology v0.9.0 Preview` chat after installed Runtime delivery. No new owner version or release decision is inferred.

## Runtime v0.9.0 limited Preview

The independently published Runtime Preview uses tag `v0.9.0` with the GitHub prerelease marker. Its macOS arm64 distribution supports local service control, Project Lifecycle YAML validation, draft editing, graph preview and read-only monitoring in a fresh isolated project. The distribution must enforce these limits across CLI, HTTP, MCP and Dashboard entry points. [Limited Preview guide](runtime-v090-preview.md) · [Tagged engineering and acceptance plan](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.9.0/docs/acceptance-v090.md)

The limited gate is additive. The original full v0.9 acceptance catalogue and its evidence remain intact. The limited release does not certify real Desktop, full lifecycle operation, live CI or platform writes, workspace upgrade, or the daily installation. The release receipt must bind the exact candidate and the limited policy. A successful downloaded isolated installation precedes the separate Ontology handoff.

## Runtime v0.10.0 feedback loop Preview

The approved independent plan adds channel feedback intake, bounded external
repair and verification, candidate-bound timed review, confirmed PR merge and
read-only run observability. See the [reviewed plan](runtime-v010-preview-plan.md)
and the [versioned machine roadmap](../governance/roadmap-v010.json).

The approved [Project Lifecycle recovery amendment](architecture/runtime-v010-lifecycle-recovery.md)
adds restart-safe continuity for admitted CI requests and candidate handoff.
Its six acceptance cases use a synthetic project and local simulated CI.

## RS1 · Runtime release sandbox

The [independent Python controller](architecture/runtime-release-sandbox.md)
first served the published v0.10.0 Preview using its original CI candidate.
The sandbox is source-only on `main`. The v0.10.0 tag and assets remain immutable. The [engineering roadmap](../governance/release/roadmap.json)
and [Target](../governance/release/target.json) are independent of the product
Target. Shared orchestration follows the pinned DataRig sources. Product checks,
hosting, migration and authorization bindings stay outside that code. Each new
version needs its own reviewed contract. Local rehearsal cannot establish live
qualification, publication authority, installation authority or completion.

For every plan and evolution, follow the engineering roadmap's `sequence`.
Update the sandbox and scope first. Add the version contract and case changes
to the [single v0 suite](../test/e2e-v0/README.md), then pass sandbox self-tests
before product implementation. Follow local validation with source CI and S3
candidate acceptance. Require an independent decision and live private R12
qualification for the current tool before promotion. Complete anonymous public
readback, fresh isolated installation and bilingual documentation checks.

For v0.10.0, offline checks cover 16 cases. S3 requires 18. The read-only
published recheck covers 20. Signed-in Desktop, real model turns and live
Slack stay deferred. The v0.9 suite record is historical only. This engineering
work grants no new product or publication authority.

Under RS1-source-closure, R11 enforces internal gates only. R12 exercises an
existing private repository with synthetic data, authenticated download,
recovery and cleanup. Product PUBLIC-READBACK remains anonymous and mandatory
after publication. No repository protection or visibility changes are required.

**RS1-test-root.** The [replacement ADR](architecture/runtime-test-root.md)
and [migration inventory](../governance/release/test-root.json) establish
`test/` as the sole Runtime test root. The workflow exception covers only
four LC20 entry paths. Revalidate the migrated checkout independently and
retain the original paths in historical evidence.

## v0.11.0 Preview — Autonomous Lifecycle Orchestration

**LIMITED-PREVIEW-01** applies only to a v0.11.0 GitHub prerelease. It requires 102 cases before publication and 7 R3 pairs. Full qualification still requires 113 cases and 8 pairs. Both paths require a separate decision for the exact candidate and DEL-04 after publication.

[AUTOMATED-CARD-01](architecture/runtime-v011-automated-card.md) applies only to Limited Preview. UI-01, UI-02, UI-09 and UI-11 require the original CI package in isolated Chromium over real HTTP MCP. Native Codex Desktop rendering, click callbacks, disconnect behavior and human interaction remain unverified. UI-10 stays deferred. Full qualification requires native Desktop evidence for all five cases.

The [limited Preview decision](architecture/runtime-v011-limited-preview.md) changes only the publication threshold. The milestone requirements below describe full qualification.

**LIMITED-PREVIEW-01** 仅适用于 v0.11.0 的 GitHub 有限预览（prerelease）。发布前须完成 102 个主项和 7 组 R3 配对。完整验收仍要求 113 个主项和 8 组配对。两条路径都须对确切候选单独作出发布决定，并在发布后完成 DEL-04。

[AUTOMATED-CARD-01](architecture/runtime-v011-automated-card.md) 仅适用于有限预览。UI-01、UI-02、UI-09、UI-11 须使用本次 CI 原包，在隔离 Chromium 中通过真实 HTTP MCP 自动验收。Codex Desktop 原生显示、点击回调、断连行为和人工交互仍未验证。UI-10 继续延期。完整验收的五项均须提供原生 Desktop 证据。

R3 governs implementation. Product acceptance and publication are pending.
The [replacement ADR](architecture/runtime-v011-host-independence.md) supersedes
the R2 OpenCode-only task restriction. Runtime still cannot launch Codex CLI. The [migration plan](runtime-v011-migration.md)
requires equivalent management capability before retiring the existing editor.
Keep v0.10 receipts, assets and gates bound to their original source.

| Milestone | Required outcome |
| --- | --- |
| M1 | Per-role routes, reusable profiles and project-scoped OpenCode API key references |
| M2 | Host subagent delegation and restricted local OpenCode workers |
| M3 | Mixed scheduling and isolated serial agent reuse with independent review and bounded rework |
| M4 | Isolated workspaces, permission limits, conflict checks and safe cleanup |
| M5 | Versioned project workflows and reusable subflows that preserve Base gates |
| M6 | Pause, takeover, handback and selective recovery without duplicate dispatch |
| M7 | Per-role usage, shared budget and concurrency limits, bounded retries and repeated-failure detection |
| M8 | Evidence-linked retrospectives with no automatic policy changes |
| M9 | Read-only project overview and live route and recovery monitor after management parity |
| M10 | Pin published Ontology and Harness assets without modifying them |
| M11 | Codex Expert, host delegation, interactive cards, equivalent text operations and real Desktop tests |
| M12 | [Independent background service](architecture/runtime-v011-host-independence.md#m12-replacement-adr-for-service-independence) with CLI and generic HTTP MCP on the current Mac |

The [M12 scope amendment](architecture/runtime-v011-host-independence.md#m12-replacement-decision-for-version-checks)
adds only four version expectations across the CLI and package API tests.
Keep strict `0.11.0` comparisons and the full historical regression inventory.

Follow the [engineering sequence](../governance/release/roadmap-v011.json) before
product implementation. The [Target](../governance/target-v011.json) binds the
[machine roadmap](../governance/roadmap-v011.json) and [90 conditions](../governance/acceptance-v011.json).
Require real Desktop disconnection, independent OpenCode execution and collaboration
between two distinct models with separately authorized API key bindings. Preserve fault injection labels.
Before a separate candidate decision require 113 cases, applicable regressions,
CI and live private R12 qualification. DEL-04 requires anonymous public readback,
fresh installation and real verification after publication. No deferred cases.

Each role selects `host-subagent` or `opencode`. Pin one route per task.
Only the current authorized host starts a subagent through an MCP delegation.
Only the restricted Runtime worker launches OpenCode. For OpenCode reject
subscription, OAuth, anonymous access and inherited credentials at dispatch,
retry and restart. Missing prerequisites pause dependent work without changing routes.
Runtime owns scheduling, budgets, recovery and evidence. Authorized deterministic
steps and the Python release sandbox remain independent of chat and model access.

### M12 service independence

Runtime can run as a background service on the current Mac. Use the CLI or a generic Streamable HTTP MCP client without a Codex session or Codex credentials. Codex may remain installed.

- HOST-01 independently starts, stops and restarts the background service. Use the CLI to check the same service identity across the restart.
- HOST-02 uses a generic HTTP MCP client to initialize a project, validate a workflow and activate it on that service under scoped Runtime authority without Codex credentials or private Codex fields.
- HOST-03 runs real GLM through OpenCode with explicitly authorized, scoped API key references and no host delegation. HOST-03 covers code changes, local tests and dedicated release sandbox preparation. R3-HOST-03 requires independent tasks, permissions, workspaces, requests and usage for roles sharing one OpenCode profile. The distinct-model cases still require two real model identities with independent credentials.
- EXEC-05 still requires actual Codex Desktop exit, continued service operation and reconnection on the current Mac.

Archive prior evidence under its original binding. Repeat the affected cases on the current candidate. Previous results cannot satisfy the revised checks.

### Project pipeline acceptance

M12 adds two pre-publication cases, SELF-01 and [PIPE-01](architecture/runtime-v011-project-pipeline.md).
Keep the original 87 cases and all eight R3 scenarios. Verify 18 separate
project pipeline observations on the same candidate. The project selects
work and determines business results. Runtime enforces protocol, authority,
evidence and recovery. Missing controller or adapter evidence blocks delivery.
Mock receipts only qualify the verifier. DEL-04 remains the sole public check.

### R3 required subscenarios

Collect separate evidence for all eight within the existing pre-publication conditions.
Desktop simulation is limited to preliminary development checks. During development
Flash availability gates only the two-model path. Retain unknown timeout outcomes
for reconciliation. Release qualification still requires real Desktop and model runs.

| Condition and related check | Required evidence |
| --- | --- |
| HOST-08 / EXEC-01 | Real host claim, dispatch, readback and independent verification without OpenCode or model keys. Missing OpenCode affects only its tasks |
| HOST-03 / LLM-02 | Multiple roles share one OpenCode model without host delegation, with distinct scope and usage |
| ORCH-01 / ORCH-02 | Mixed routes respect dependencies, isolate parallel work and verify the same candidate digest |
| ORCH-04 / HUM-05 | Isolated serial agent reuse, with rejection of self-review, self-approval and false identities |
| REC-01 / REC-05 | Disconnect, restart, replay and competing claims never duplicate launches or reassign uncertain effects |
| AUTH-07 / AUTH-08 | No host credentials reach Runtime or OpenCode. Reject project redirection and unauthorized delegation |
| BUD-01 / BUD-02 | Shared limits hold across roles, settlement occurs once and unverifiable cost remains unknown |
| DASH-02 / DASH-04 | Actual routes, waits, recovery and evidence are visible. Direct writes are denied |

Use a dedicated test project. No external project access, sibling upgrades,
shared personal credentials, implicit paid fallback, third execution route,
new LLM gateway, distributed scheduling or WorkBuddy qualification.

### M12 isolated project controller

Use the [four-project decision](architecture/runtime-v011-project-pipeline.md#four-project-replacement-decision) for the common Python release protocol. PIPE-01 tests adaptation only. Run the candidate with real Python processes on four projects generated from scratch by Runtime. Exercise existing sandboxes in `relay` and `parcel` and new ones in `catalog` and `rules`. Require independent runs and concurrent isolation negatives under PIPE-01. No external project inputs or historical credit. External onboarding requires separate project authorization and E2E after publication.

Runtime still requires its own build, source CI, S3, live private R12 qualification, retrospective, independent release decision and public download verification. Project tests cannot replace these gates. This revision authorizes no additional paid work, private rehearsal or release.

### R3 integration qualification

M9 and M12 require 113 pre-release checks, eight paired R3 scenarios and DEL-04 after publication. Require [serialized fault, request replay, monitoring and project-native maintenance evidence](architecture/runtime-v011-project-pipeline.md#r3-integration-amendment), explicit orchestration registration for independent execution and phase-specific release links. Keep real Desktop, model and private rehearsal requirements.

M9 与 M12 要求发布前 113 项、8 个 R3 子场景和发布后 DEL-04。按[项目流水线修订](zh-CN/runtime-v011-project-pipeline.md#r3-集成修订)核对并发与故障顺序、同请求回执、只读监控、项目原生选测。独立执行时显式登记编排执行器，分阶段核对发布链接。真实桌面、模型与私有演练要求保持不变。PIPE-01 仅用 Runtime 从零生成的两个兼容项目和两个新建项目验证适配、并发和隔离。禁止访问外部项目或沿用旧证据。外部项目正式接入须在发布后由各项目另行授权并完成自身 E2E。

### M11 and M12 delivery amendment

Require all five Expert guides, including `correction.md`, in the archive, manifest, installation and Codex-loaded copy. Permit up to three complete anonymous GET rounds for one DEL-04 operation under the replacement ADR. Pass sandbox fault tests first, then repeat source CI and isolated acceptance on one new candidate. Carry forward none of the 58 earlier results. Keep 113 pre-release cases, eight R3 pairs, 18 PIPE-01 checks across four isolated projects and post-release DEL-04. Live private R12 for changed tools, publication and main synchronization each require separate authorization.

归档、清单、安装目录和 Codex 加载副本都须包含五份 Expert 指南，补齐原版 `correction.md`。按替代 ADR，仅允许同一 DEL-04 操作的匿名 GET 最多完整观察三轮。先通过沙箱故障测试，再对同一新候选重跑源码 CI 与隔离验收，原 58 项结果不转记。保留原验收项及四项目隔离。工具变化后的真实私有 R12、发布与主干同步均须分别授权。

### M12 replacement decision for the first production project

Before publication require SELF-01 on the current Mac. Only evopilot-runtime may qualify as the first production project in the persistent Runtime v0.11 registry. Require independent proof of successful registration number 1 and actual release preparation with the original source CI package through project-pipeline/v1. Preserve the existing 88 cases including PIPE-01. Missing or stale SELF-01 blocks S3 and the first public write. DEL-04 verifies the same registration and package after publication. Production writes and release each require separate authority.

发布前须以 evopilot-runtime 为当前 Mac 上 Runtime v0.11 正式注册域的首个生产项目。SELF-01 独立核实首条成功登记序号 1，以及通过统一协议使用源码 CI 原包实际完成的发布准备。保留含 PIPE-01 在内的原 88 项，加入 SELF-01 和 24 项记忆及复盘验收后共 113 项发布前验收。SELF-01 缺失或失效即阻断 S3 和首次公开写入。发布后 DEL-04 复核同一登记和原包，共 114 项。生产写入与发布分别授权。

### M1 fallback acceptance

Apply the [replacement ADR](architecture/runtime-v011-host-independence.md#m1-replacement-adr-for-llm-08) to one LLM-08 case. Require zero replacement calls under `disabled` even with exact approval and under `approval-required` without approval. Require real evidence of the original failure and the independently approved new attempt with a different binding.

LLM-08 仍为一项，两种策略均须验证。`disabled` 即使精确获批也不得派发替代调用，`approval-required` 未获批时同样不得派发。须核对原调用失败与独立负责人批准更换绑定后新尝试的两次真实调用证据。

### v0.11 M12 STREAM-01

Apply the [stream identity decision](architecture/runtime-v011-host-independence.md#stream-01-replacement-decision-for-streamed-tool-identity)
to Worker parsing and LLM-01 regression coverage. Pin the change to the
reviewed source and file list, preserving earlier amendment boundaries.
A parser check cannot replace live paired evidence. The 113 pre-release
checks and one post-release check remain required.

### v0.11 M12 MODEL-RECEIPTS

Apply the [replacement ADR](architecture/runtime-v011-host-independence.md#model-receipts-replacement-adr)
to local acceptance only. Validate the sandbox guards first. For each OpenCode
tool task outside LLM-08, match grant v2 and provider v3 for one authorized
exchange or an explicitly allowed second exchange returning the tool result.
Reconcile per-request evidence before aggregation. Keep 113 pre-release cases,
eight R3 pairs and post-release DEL-04. This grants no model calls, spending,
push, CI or release.

本次仅修订本地验收，先验证沙箱守卫。除 LLM-08 外，OpenCode 工具任务须逐轮匹配
grant v2 与 provider v3。仅在明确授权时允许第二轮回传工具结果。按请求核对后再汇总。
保留发布前 113 项、8 组 R3 配对及发布后 DEL-04。本次不授权模型调用、新增费用、推送、CI 或发布。

### v0.11 M12 UI-02-SOURCE

Apply the [card readback ADR](architecture/runtime-v011-host-independence.md#ui-02-source-replacement-adr)
after the local sandbox checks. Keep the service API unchanged. Verify that
the M11 editor loads a draft without an offset echo and retains user input
on a page or digest error. Keep all 113 pre-release cases, eight R3 pairs and
post-release DEL-04. Browser regression cannot satisfy the Desktop gate.

先验证本地发布沙箱，再修复项目卡片的草稿回填。服务接口不变。响应可以省略请求偏移，
分页或摘要异常时保留编辑内容。真实桌面验收仍需独立留证。

### v0.11 M12 UI-10-DRAFT

Apply the [replacement ADR](architecture/runtime-v011-host-independence.md#ui-10-draft-replacement-adr)
to local acceptance only. One real Desktop session must demonstrate semantic
agreement for a valid definition and preservation with blocked activation
for its unknown-field variant. Both groups count as one UI-10 case. Keep
113 pre-publication cases, eight R3 pairs and post-publication DEL-04.

本次只修订本地验收。同一次真实 Desktop 验收须证明合法定义的编辑结果语义一致，
并证明附加未知字段的草稿保留原值且启用受阻。两组均通过才计 UI-10 一项。
保留发布前 113 项、8 组 R3 配对和发布后 DEL-04。


### PROJECT-MEMORY-01 · M8 and M12

Keep 89 existing obligations and add MEM-01–10 and RET-05–18 before release. The gate requires 113 main cases, all eight R3 pairs, original PIPE-01 and SELF-01 evidence, and DEL-04 after publication. No carry-over from legacy scores. Qualify the controller before product implementation. Verify the two-version journey on isolated generated projects, preserve unknown outcomes, and prohibit implicit authority. See the [replacement ADR](architecture/runtime-v011-host-independence.md#project-memory-01).

### v0.11 M12 UI-08-REJECT

An explicit, current refusal closes the exact release review with a recorded failure and zero publication. Preserve unknown outcomes for reconciliation. The [replacement ADR](architecture/runtime-v011-release-rejection.md) retains every gate and the original case counts. Verify the sandbox before product changes.

### v0.11 M12 PROFILE-CHECK-01

[Protected connection checks](architecture/runtime-v011-profile-check.md) retain the free metadata default. UI-03 adds an explicit, separately budgeted message check on the original card. AUTH-06 observes project revocation before replacement, with real execution under the new grant. Keep the earlier rejection and recovery requirements, 113 pre-release cases, eight paired observations and DEL-04. Requalify the new tool and candidate before promotion.

### v0.11 M12 PROFILE-ECHO-02

Only the GLM-4.7 message check on Zhipu’s Coding endpoint disables thinking. Regular tasks keep their settings. The [amended decision](architecture/runtime-v011-profile-check.md) keeps one explicit POST, 64 output tokens, 45 seconds and exact verification. Bind the original request bytes and repeat UI-03 on the candidate. Retain the full PROFILE-CHECK-01 acceptance scope.
