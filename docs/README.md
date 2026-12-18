# Runtime documentation

Start with the [v0.11.0 Preview orchestration guide](runtime-v011-preview.md), [migration and rollback](runtime-v011-migration.md) and [acceptance inventory](../governance/acceptance-v011.json). This version is in development.

For the published v0.10.0 Preview see the [feedback-loop operator guide](runtime-v010-preview.md), [accepted plan](runtime-v010-preview-plan.md) and [fixed inventory](../governance/acceptance-v010.json).

English | [简体中文](zh-CN/README.md)

Maintainers can use the [release sandbox architecture and operator guide](architecture/runtime-release-sandbox.md) for local checks and recovery boundaries. The sandbox is source-only on `main` and excluded from the published v0.10.0 tag and downloads.

For the published v0.9.0 limited Preview, use the [installation guide](runtime-v090-preview.md) and [HTTP, MCP and CLI reference](runtime-v090-preview-api.md).

For independent Runtime 0.9.0 Preview, use the
[operator and lifecycle guide](runtime-v090.md), [HTTP lifecycle API](lifecycle-api.md),
[legacy Host/migration reference](legacy-host.md) and [fixed acceptance](acceptance-v090.md).
These guides describe versioned capabilities and requirements, not an acceptance or publication receipt.
The historical version sections below retain their original scope.

[Recorded token usage](token-usage-v090.md) covers explicit Codex sources, immutable
stage/version reports and nonblocking collection recovery on the independent development branch.

- [Conversation-driven planning](planning-api.md): scoped revisions, exact human decisions and immutable execution bindings.
- [Service API](service.md): embed the durable service, configure trusted providers and recover uncertain execution.
- [Reviewed response execution](response.md): exact runbook and source pins, one actual action, independent verification and reviewed closure.
- [Registered execution feedback](feedback.md): durable evidence delivery and exact reviewed owner dispositions.
- [Native decision evidence](native-decisions.md): review-bound human decisions and historical readback.
- [CLI guide](cli.md): discovery, explicit workspaces and project/goal requests.
- [Roadmap](roadmap.md) and [changelog](../CHANGELOG.md): released capabilities, version contents and future targets.
- [Contributing](../CONTRIBUTING.md) and [security](../SECURITY.md): source checks, repository workflow and local trust assumptions.

## Installation paths

For the v0.9 installation model, use the [v0.9 operator guide](runtime-v090.md). The standalone archive includes compiled
JavaScript, declarations, static UI, one Runtime plugin and locked production
dependencies. Installation uses a protected exact plan; service and current Host
verification are separate results. No parent source or parent daemon is required.

The preserved native/embedded CLI and SDK are documented in [the CLI reference](cli.md)
and [service reference](service.md). They do not substitute for the independent
HTTP service or the installer. Historical parent composition instructions belong
to their immutable older releases.

## v0.5 online integration

[Repair candidate API](online-repair.md) retains trusted Harness findings and review boundaries.

## v0.6 response linkage

Read [reviewed response execution](response.md) for the supported pinned Node collection profile, independent verification, durable recovery and exact owner feedback. Response state uses database marker 5; retain a matching stopped-state backup for rollback. Native v1 specifications remain unchanged. Exact release assets are recorded on the [v0.6.0 Release page](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.6.0).

## v0.7.0 Preview

Read [owner-readable API](readable-api.md) for exact snapshots, table-first reports and bounded comparisons. Native v1 formats and validators remain unchanged. The [v0.7.0 Preview release](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.7.0) records publication. Installing it and accepting a business project remain separate operations.

## Documentation maintenance

This default branch includes post-release documentation corrections for v0.7.0. Original tagged archives are immutable. See the [documentation correction policy](https://github.com/yeliang-wang/evopilot/blob/main/docs/github-release.md#documentation-corrections-after-publication).


## v0.8.3 Preview

Current content grading explicitly selects `standardVersion: "v2"`: L1 covers domain understanding, L2 implementation specifications, and L3 reconstruction specification completeness. L3 does not require software reconstruction or access to the original runtime environment. `assetAssessment` and `reconstructionVerification` remain independent; `L3 / NOT_REQUESTED` is valid and makes no generated-equivalence claim. Read the [current v2 API](readiness-v2.md). Publication and project acceptance retain separate evidence.

### Historical usability v1

Historical v0.8.0 usability v1 added independent asset consumption, explicit L1/L2/L3 usability assessment, mandatory purpose/scope/level admission before reverse modeling, and controlled reconstruction with an independent fixed oracle. Verified L3 is limited to the reviewed functional slice and requires two clean complete reconstructions; it does not mean byte-identical source, whole-project coverage, production readiness or automatic release. Read [the retained v1 workflow/API](reconstruction.md). Publication and project acceptance retain separate evidence.

- [Asset readiness v2 API](readiness-v2.md)
