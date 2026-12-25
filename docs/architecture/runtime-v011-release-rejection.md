# UI-08-REJECT · Closing an explicitly rejected release review

Accepted for local v0.11 M12 implementation. This replaces the treatment of an explicit rejection as an unresolved approval lookup for the release-decision stage. It preserves the authority policy, stage API, durable records, and all publication prerequisites.

## Decision

A current, explicit REJECT for the exact review closes only that release-decision request with the existing FAILED outcome. Keep the reason and link to the immutable decision and material. Check the project, workspace, instance, original stage request, configuration, evidence, candidate, reviewer and policy revisions, expiry and current decision again when recording the observation. A rejection cannot serve as a grant, a provider failure or authority to retry, repair or publish.

With no decision, continue waiting. A revoked, expired, superseded or ambiguous record, an error code alone or a changed binding cannot establish an explicit rejection. Keep the existing stop and reconciliation rules. An approval still needs all independent checks. A later decision cannot rewrite a terminal result.

## Verification

The Python sandbox checks the original decision receipt against the stage outcome and current project evidence. Require a single recorded rejection for the reviewed material, no new decision from stale replay, no pending request or intent, and no publication. Include recovery, conflicting decisions and changed material in regression coverage. Keep 113 pre-publication cases, eight paired scenarios and post-publication DEL-04. A prior candidate's result is never copied as a new result.

## Compatibility and rollback

No schema migration or bulk rewrite. Preserve all decisions, receipts, attempts and unresolved operations. Reconcile an older request only through its original identity and compatible adapter. If these checks fail, keep it blocked. Rollback retains the audit trail and requires explicit review before any new dispatch. See [migration](../runtime-v011-migration.md) and [the roadmap](../roadmap.md).
