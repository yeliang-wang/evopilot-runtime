# Runtime v0.10 Project Lifecycle CI recovery

This amendment extends the v0.10 Feedback Loop Target to registered Project Lifecycle CI. It supersedes the synchronous-only continuation handoff within this scope. Runtime owns lifecycle state and execution receipts. The existing execution policy governs mutations. Codex Expert and the read-only Dashboard monitor use Runtime projections. The CI provider executes pipelines and reports their results.

## Persistence and recovery

- Preserve the original stage request, approved plan, source, workflow, inputs, bindings, authority, cumulative attempt budget, deadline and provider correlation. Save an approved continuation and its request receipt and audit event in one SQLite transaction. An admitted CI stage request uses the same durable handoff before its first dispatch.
- Claim a queued action once under its original current authority. Once a durable claim allows a possible external effect, recovery can only inspect that effect. Reattach exactly one qualified original pipeline. An absent, incomplete or ambiguous lookup cannot release the claim for redispatch.
- Recheck the original principal, policy, source and other bindings, repair proof, deadline and budget before dispatch. Retry a confirmed failure through the existing admission policy and retain the original and new attempt independently. Reconciliation may observe original effects after an authorization expires.
- Apply the existing candidate verification and E2E admission gates. A verified candidate binds source, CI request and attempt, job and artifact digest. Record the handoff as pending E2E. E2E and publication continue to use their own gates.
- Keep the monitor read-only and project-scoped. Restart retains one SQLite writer. CI may run while Runtime is down. Runtime resumes observation after restart.

## Alternatives and compatibility

Synchronous-only handoff leaves a crash window after admission and before worker startup. A separate workflow engine would duplicate lifecycle state and introduce a second deployment and authority boundary. The existing SQLite object ledger can record the command and enforce one-writer claims.

Add command objects with queued and claimed states. Historical receipts cannot create new commands. Older unconfirmed requests remain available for read-only inspection. Verify a stopped backup before an isolated upgrade. Older writers must reject state containing the new command objects. Roll back with the matching pre-upgrade backup and retain post-upgrade writes separately.

## Acceptance

The fixed six-case inventory uses the actual Runtime service, HTTP MCP, temporary SQLite, local CI, controlled crash injection and synthetic artifacts. Live CI and business databases are outside this acceptance scope. Keep the existing Expert, release and post-download evidence requirements. Historical archive operations, cross-machine recovery and CI task checkpointing are future work.
