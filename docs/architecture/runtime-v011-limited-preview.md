# ADR — v0.11.0 Limited Preview qualification

The owner approved LIMITED-PREVIEW-01 for v0.11.0 only. It supersedes the
publication threshold in the [host independence ADR](runtime-v011-host-independence.md)
only for a GitHub prerelease marked as a limited Preview. The full 113-case
catalog, eight pair definitions, two independent API identities, and all
individual case requirements remain mandatory for full qualification.

[AUTOMATED-CARD-01](runtime-v011-automated-card.md) applies only to Limited Preview. UI-01, UI-02, UI-09 and UI-11 require the original CI package in isolated Chromium over real HTTP MCP. Native Codex Desktop rendering, click callbacks, disconnect behavior and human interaction remain unverified. UI-10 stays deferred. Full qualification requires native Desktop evidence for all five cases.

## Fixed scope

The Preview requires 102 pre-publication cases and seven pairs. It defers
AUTH-01, AUTH-02, AUTH-03, AUTH-06, EXEC-05, LLM-01, LLM-03, LLM-07,
LLM-08, ORCH-01 and UI-10, including the R3-ORCH-01 attachment. ORCH-02
remains mandatory. Do not claim verification of API identity and rotation,
two-model execution and metering, controlled model switching, mixed
orchestration, Desktop process exit and recovery, or three-way editing.
The scope gives no additional runtime permissions. It does not certify
two-model access or change key handling, authorization, or retry policies.

## Migration and rollback

A new candidate needs a new source CI run, its six unmodified files,
a matching private R12 rehearsal, current SELF-01, a new execution ledger,
and fresh verification of every included observation. No case can be imported
from the previous candidate. Keep unsuccessful runs and unknown provider
outcomes in their original ledgers. No retries or budget transfers follow
from this decision. No database migration or consumer API change is needed.

Reject additional exclusions, substituted pairs, a missing disclosure, stale
evidence, and a full release using the limited profile. Require an independent
decision for the precise candidate. After publication require DEL-04 against
the same attempt, original public files and fresh installation. A failed
readback leaves delivery incomplete. To revert before publication, select the
full contract with a separate run. After publication preserve the public tag
and files and require a new version for any replacement.
