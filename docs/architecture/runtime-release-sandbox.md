# RS1 · Runtime release sandbox

English | [简体中文](../zh-CN/runtime-release-sandbox.md)

## v0.11.0 Preview candidate

**LIMITED-PREVIEW-01** applies only to a v0.11.0 GitHub prerelease. It requires 102 cases before publication and 7 R3 pairs. Full qualification still requires 113 cases and 8 pairs. Both paths require a separate decision for the exact candidate and DEL-04 after publication.

[AUTOMATED-CARD-01](runtime-v011-automated-card.md) applies only to Limited Preview. UI-01, UI-02, UI-09 and UI-11 require the original CI package in isolated Chromium over real HTTP MCP. Native Codex Desktop rendering, click callbacks, disconnect behavior and human interaction remain unverified. UI-10 stays deferred. Full qualification requires native Desktop evidence for all five cases. At S3, match each request to the service audit and independent SQLite receipts. Block mixed evidence, mock responses and unverified cleanup.

Use a fresh source CI run and its six unchanged files, matching live private R12 evidence, current SELF-01 and a new ledger. Recheck every included case. Preserve previous failures and unknown outcomes without replay or credit.

Use the [R3 sandbox plan](../../governance/release/roadmap-v011.json) and the [v0.11 instructions](../../test/e2e-v0/README-v011.md). Keep the original CI ZIP and its distribution together with the clean candidate revision. Both paths require SELF-01 and all 18 checks within [PIPE-01](runtime-v011-project-pipeline.md). Block S3 without the actual candidate, public interface, runnable adapter and independently verified evidence. Project readback cannot satisfy DEL-04. Keep historical receipts separate and recheck R12 against the current tool digest. Record live private R12 separately. Only the reviewed candidate can proceed with an independent release decision.

Run sandbox self-tests before implementation. Reproduce each failure with sanitized observations and digests in project tests. Load resource groups, selection and pairings from the project contract. For SELF-01 keep CI, independent review and promotion outside the candidate job. Require independent readback of the actual preparation run, its effects, cleanup and the first production registration at S3 and before any public write. Never wait inside the job for its own acceptance or publication. Preserve the CI bytes and verify registration continuity at DEL-04.

The release host runs `node test/acceptance/v011/real-journey.mjs EVIDENCE INSTALL_ROOT --production-monitor` against the registered service. It verifies launchd, the packaged files and the local service identity, then compares the read-only MCP project monitor with the journal. It repeats this check after the anonymous probe and before authorizing a write. Missing access, a stopped service or a different registration blocks promotion. Retain the initial registry identity and sequence when a reviewed successor binds a new service ID.

For a running isolated installation, inspect its identity and optionally the original response with `node test/acceptance/v011/real-journey.mjs EVIDENCE INSTALL_ROOT [ORIGINAL_RESPONSE]`. After publication, use `node test/acceptance/v011/release-readback.mjs EVIDENCE NEW_PRIVATE_OUTPUT` for anonymous readback. Use absolute private paths. Both helpers collect evidence only. DEL-04 still requires fresh installation, a real Expert interaction and bilingual documentation checks.

Before public writes, test stable anonymous connectivity separately. This probe earns no DEL-04 credit. Compare the five Expert guides including `correction.md` with the reviewed package in both the isolated installation and the loaded Codex copy.

For DEL-04 only, retain the ledger and resume the same operation after an anonymous GET timeout, disconnect, 502, 503, 504 or proven GET-only interruption. Allow three rounds total across processes. Recheck eligibility, original S3, CI, tools, execution version, decision, installation, frozen evidence, public release and six assets from scratch each round. Preserve each attempt. Stop on drift, missing cleanup, ambiguity or exhaustion. Never replay writes, installation, Expert or model requests. Keep main blocked until DEL-04 passes and separate authority is verified.

## Retrospective and recovery for each version

One source run took about 18 minutes through verification. The operator host later slept for about seven hours with brief background wakes. Account for these intervals separately. Of 60 individually observed cases, two lacked required child observations, leaving a coverage ceiling of 58/88.

1. **Plan resources.** Update the sandbox and `preparationGroups` against each version contract before product changes. Run `checks` and inspect `preparation.byResource` in `readiness`. Arrange Desktop access, model identity and budget, independent host bindings and human decisions early. The initial inventory lists all cases. The groups highlight primary dependencies and `other` remains required. Continue independent work. The inventory performs no login, credential discovery or model call.
2. **Catch delivery defects early.** Check the archive, isolated install, loaded copy, links and anonymous read path before consuming live resources. An installer once copied only four of five packaged guides. Repeat the required checks before public writes and after publication.
3. **Preserve the checkpoint.** Record last progress, remote status and power events separately. Use a continuously available controlled host for long runs. Local work stops during sleep while remote CI may continue. After reconnect, read the original repository, commit, run and attempt, then verify artifact identity and expiry. Keep unexplained gaps unknown. Reconcile uncertain writes and usage without replay.
4. **Resume only eligible work.** For the same candidate the operator can use `review_checkpoint` with an audited index and its independently pinned digest. Recompute gaps and parent bindings from the contract without trusting totals. Recheck authority and evidence. Start a separate index after candidate changes and requalify R12 after tool changes. Retain failures and prior ledgers. Diagnostics confer no acceptance, publication or retry authority.
5. **Keep the regressions.** Reuse the diagnostics with each version's groups and pairings. Reproduce interruptions, drift, missing children, expiry, uncertain writes and false positives offline. Keep private observations and old pass counts out of new releases.

Run these offline checks from the source root. Use the original commit for historical runs.

```sh
python3 -B test/ci/release-sandbox-v011.test.py
python3 -B test/ci/release-acceptance-v011.test.py
```

## Published v0.10.0 baseline

The [published v0.10.0 Preview](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.10.0)
passed 18 pre-publication checks under the simulated Expert scope and two
post-publication checks, anonymous public readback and a fresh isolated
installation with simulated Expert acceptance. Signed-in Desktop, real model
turns and live Slack remain deferred. The [version contract](../../governance/release/versions/0.10.0.json)
pins source `d5882b8`, the original CI run and six assets. Keep the tag and
assets immutable. This engineering tool lives only in the `main` source tree.
The tag, installed package and release archives do not include it.

## Plan and verify each version

Follow the [engineering sequence](../../governance/release/roadmap.json) for every
plan and evolution. First update the sandbox and its approved scope. Then add
the version contract and case changes to the single [v0 suite](../../test/e2e-v0/README.md).
Pass sandbox self-tests before implementing product changes. Run local validation,
source CI and S3 acceptance against the exact candidate. Promotion requires an
independent release decision and a live private R12 rehearsal for the current
tool digest. After promotion, verify public downloads anonymously, perform a
fresh isolated installation and check both language editions of the docs.

`python3 -B tools/release/controller/index.py e2e` and
`test/test-common/e2e/bin/e2e` use the same Python runner.
Keep development tests in `test/regression` and engineering checks in `test/ci`.
For older candidates, use the layout from the pinned commit in an isolated
checkout. See the [test root migration ADR](runtime-test-root.md).
The v0.9 record is historical only. For v0.10.0 the profiles are cumulative.

| Profile | Required checks | Scope |
| --- | ---: | --- |
| `offline` | 16 | 14 regressions and two Dashboard cases |
| `candidate` | 18 | S3 requires all 16 plus simulated Expert and documentation/CI checks |
| `published` | 20 | Read-only recheck including public readback and fresh isolated installation |

The three deferred journeys stay outside these totals. Rechecking an existing
release grants no new authority to publish, update main or change a daily installation.

## Local checks from a full clone

Use a POSIX host, Git, Python 3.9+ with the standard library, and Node 24.14.0 for the native proof checks. Start in a writable directory
outside any checkout. Keep full history so the gate can verify ancestry.
Run each step only after the previous step succeeds. The example creates a
private parent (0700) beside the clone. Supply a new, nonexistent, canonical
absolute child path for each check run. These checks require no live writes.

```sh
git clone --branch main https://github.com/yeliang-wang/evopilot-runtime.git
cd evopilot-runtime
umask 077
PRIVATE_PARENT=$(mktemp -d "$(pwd -P)/../runtime-rs1.XXXXXXXX")
PRIVATE_PARENT=$(cd "$PRIVATE_PARENT" && pwd -P)
NEW_ABSOLUTE_DIR="$PRIVATE_PARENT/checks"
python3 -B tools/release/controller/index.py gate
python3 -B tools/release/controller/index.py parity
python3 -B tools/release/controller/index.py checks --state-dir "$NEW_ABSOLUTE_DIR"
python3 -B tools/release/controller/index.py readiness --state-dir "$NEW_ABSOLUTE_DIR"
```

Use `readiness` with the same checks directory before implementation. It checks the current tool digest and log evidence. A release run binds its own S3 attempt after S2. Standalone reports cannot replace that receipt. Only a confirmed read-only regression or documentation command failure allows `retry-site` with the original state directory and run ID. That operation records a new attempt without running it. Use `resume` to continue. Stop on uncertain outcomes or unverified cleanup.

`gate` checks the [Target](../../governance/release/target.json), file scope
and digests. `parity` verifies local pins. Add `--upstream "$DATARIG_SOURCE"`
only for an independent comparison against the pinned Git objects.
`checks` writes local logs and `result.json` in the new directory. Keep failed
attempts. Passing these checks grants no live qualification or release authority.

## Reuse boundary

`tools/release/common/sources.json` records Apache-2.0 DataRig
commit ca7f8e3be2ae81e24180228a697601cbc52456da. Store, source tree,
heartbeat and recovery rules are complete copies. The orchestration and CI
files retain exact source ranges. Their provider imports, product checks and
configuration are deliberately outside the copied ranges. The host supplies
the stage table, test inventory and identity. The unused GitLab exception
branch matches no GitHub exceptions. Keep upstream names in copied code.
Change host behavior under controller, never edit shared logic in place.
To extract a package, move common as a unit and keep the same host bindings.
No runtime dependency on a DataRig checkout or access to its workspaces.

## Inspect an existing run

Use the original private state directory and run ID in `STATE` and `RUN_ID`.
A fresh clone lacks the private records. The checks directory cannot replace them.

```sh
controller=tools/release/controller/index.py
python3 -B "$controller" status --state-dir "$STATE" --run-id "$RUN_ID"
python3 -B "$controller" verify --state-dir "$STATE" --run-id "$RUN_ID"
```

`status` reads a journal snapshot. A closed delivery describes the recorded
outcome. It does not replay the installation or check current GitHub state.
`verify` requires the original tool digest, candidate checkout, private evidence,
Node 24.14.0 product verifiers and authenticated GitHub CLI reads. It rechecks
the original CI and protection facts. If the CI artifact expires, verification
can block even for a closed release. Preserve the receipts. Never rerun
`release.yml`, rebuild or substitute an artifact under that identity.
Exit 2 signals a block and 3 a wait for external prerequisites.

## Recovery and authority

For a separately authorized run, `plan` binds the independent clean candidate
and reviewed evidence via `--candidate` and `--evidence`. `start` also requires
`--state-dir` and `--run-id`. Use canonical absolute paths outside the tool
checkout and keep state separate from both inputs. Preserve the frozen plan,
SQLite journal, initialization marker, lock and logs together. Use `resume`
with the original state and ID only after reconciling uncertain effects.
Recover an interrupted JSON mirror from the journal. Never overwrite the
journal with an older copy or migrate daily data. Tool changes require review.

The [engineering inventory](../../governance/release/acceptance.json) is separate
from product acceptance. R11 enforces internal controller checks only.
External writers can bypass them. No branch, tag or environment rules change.
Live R12 requires independent authorization and an owner-only
`rehearsal-binding.json` (0600) in `--state-dir` (0700), containing exactly
`repository`, `repositoryId` and `source`. The canonical JSON SHA-256 must
match R12 `bindingDigest`. Keep all private values out of source.

`rehearse` writes a unique synthetic release to the pinned private fixture.
In a separate process under the same account, `reconcile` reads it back with
authentication, verifies the download and removes only the matching release
and tag. Confirm asset absence and unchanged main. After download failure,
`cleanup-rehearsal` can remove verified owned objects without qualification.
Stop on identity drift. Never delete unknown objects. Simulations cannot
qualify R12. A rehearsal receipt applies only to its tool digest.

For v0.10 the promotion adapter verifies the six original bytes, reconciles
tag, draft and uploads, then requires anonymous public readback. The host runs
the pinned real-journey.mjs --post entry in an independent installation, returns
original fresh proof and separately observed cleanup facts and reconciles a
lost result before any retry. Only then may it authorize the reviewed atomic
main update and verify bilingual docs. Product publication and main authority
remain separate, even when reviewed together. A public object without a
corresponding receipt is unmanaged. Preserve the tag on failure and stop
before daily installation. Roll back the tool to read-only inspection.

## Operator integration

`tools/release/controller/host.py` contains the reusable host adapter. Keep the
launcher in a private location outside the clone. The following is an integration
sketch for an independently reviewed run. Local checks do not need a launcher.

```python
# Import from the reviewed tools/release/controller directory.
import index as controller
from host import Binding, FreshInstall, ReleaseHost

pins = Binding(run_id, github_actor_id, reviewed_plan_digest, verified_rehearsal_digest)
fresh = FreshInstall(new_private_path, node=node_path, codex=codex_path,
                     observe_cleanup=observe_processes_directories_and_leases)
host = ReleaseHost(pins, transport, native_ticket=verify_original_decision,
                   authorize=permit_exact_operation, fresh=fresh)
result = controller.execute("resume", state_directory, run_id, host=host)
```

Use canonical absolute `Path` values and a private umask of 077. Bind the
reviewed plan with `common.store.canonical_sha` and the live rehearsal's
`journalDigest`. The private verifier receives the binding and review digest
and returns a current ticket from `verifyV010ReleaseDecision` in
`scripts/release-gate-v010.mjs`. Revalidate the actual decision each time.
The permit provider checks the exact scope and operation payload, including
separate main authority. Supply an authenticated GitHub transport in memory.
The standard transport expects the reviewed documentation commit to already
exist on GitHub for atomic ref update. Do not force-push.
The observer must inspect the isolated process tree, directories and leases
and return the remaining entries under `processes`, `directories` and `leases`.
Uncertainty blocks completion. Keep the same attempt directory on recovery.
Do not copy identities, credentials, tickets or journals into source control.

## Evidence selection and receipts

Use `python3 -B tools/release/controller/index.py e2e select --version 0.11.0 --binding "$BINDING" --evidence-dir "$EVIDENCE"` to verify the distribution and inspect the plan. Each of the 15 low-risk cases requires independent review of original evidence. With no trusted history execute the full set. Report executed, inherited and covered cases separately. All 24 new cases require first-hand verification. DEL-04 also requires a cross-session report readback on the downloaded package. Keep all independent pairings.

Run `node test/regression/runtime-v011-m11.test.mjs --card-smoke` for a local Chromium and MCP check. Use `--card-plan` with a protected isolated plan for a candidate journey. For full qualification retain five Desktop card cases, seven original-package browser cases and three required screenshots. Simulated connections and migration fixtures carry no live credit.

### UI-08

Compare the original rejection receipt and the independent terminal observation with the exact stage, candidate, decision and material. Inspect the complete project ledger for nonterminal requests, queued or claimed intents and unmatched receipts. Reject any unexplained revision or publication attempt. A zero in a summary does not prove cleanup. See the [rejection ADR](runtime-v011-release-rejection.md).

### PROFILE-CHECK-01

UI-03 binds a live one-message check to its own grant, signed card previews, independent provider observation, usage ledger and saved reference. AUTH-06 requires a refusal under the old registration before a replacement can count. Retain the provider keys. Deny stale references after restart. Verify the [current boundaries](runtime-v011-profile-check.md) before collecting either case. An offline run contributes no live credit.

### PROFILE-ECHO-02

Check the [exact GLM route](runtime-v011-profile-check.md) against the bound decision in both gates. UI-03 requires the installed card and a live provider. Verify the digest of the original request without rewriting it. Offline tests and separate comparisons earn no credit.
