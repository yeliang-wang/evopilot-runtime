# ADR · One Runtime test root

Accepted for RS1-test-root engineering maintenance. This replaces the earlier
Runtime test directory convention and amends the RS1 workflow exclusion only
for four LC20 paths. See the [engineering roadmap](../../governance/release/roadmap.json),
[Target](../../governance/release/target.json) and [migration inventory](../../governance/release/test-root.json).

## Decision and compatibility

A second tree or alias could let local checks and CI run different copies of a
case. Keep one physical root, `test/`, with no legacy symlink. Update local
commands, imports and source lookups together. In `.github/workflows/ci.yml`,
change only the path to `test/acceptance/v090/correction.test.mjs` for resolve,
IMPLEMENTATION, EXECUTE and INVENTORY. Keep conditions, arguments, permissions
and publication policy unchanged.

| Directory under `test/` | Purpose |
| --- | --- |
| `ci` | Engineering checks and layout guard |
| `regression` | Development regressions run by `npm test` |
| `e2e-v0` | Version contracts and cases for the v0 suite |
| `test-common/e2e` | Shared runner |
| `acceptance` | Version-specific collectors |
| `browser` | Browser checks and configuration |
| `fixtures` | Test inputs and historical compatibility modules |
| `types` | Type checks |

Use the source commit bound to each candidate to resolve paths in an isolated
checkout. Preserve historical path keys, Targets, receipts and digests exactly.
Reject mixed layouts and evidence from another digest. Leave sibling projects,
product APIs, published tags, archives and daily installations unchanged.

## Regression directory follow-up

At `f98a19f`, the 89 development tests were under `test/e2e/`. Move them
unchanged to `test/regression/` without an alias. Keep the version contracts
in `test/e2e-v0/`. The v0.10 feedback case selects five regression files from
their new location. Preserve all case IDs and the shared runner. The original
root migration below remains the baseline for the combined inventory.

## Migration and recovery

1. Account for all 162 tracked files at `4cb001f`. Preserve relative paths for
   161 files. Drop only the unused generated `historical-runtime-v020.d.mts`
   and stop emitting that fixture declaration. Keep the strict TypeScript
   source and its imported JavaScript output. Add the layout guard in `test/ci`.
2. Check the inventory and recovery failures first. Run the existing 56 sandbox
   checks and verify the 16/18/20 profiles under their respective prerequisites.
   Recheck the 1,797 regression baseline, documentation and build in a clean
   checkout. Record results separately from historical acceptance.
3. After successful validation, verify source CI for the synchronized commit
   and compare all six published assets with the original version contract.
   On failure, stop and preserve the evidence. If a shared change needs to be
   undone, revert the migration as a unit in a new commit and repeat validation.
   Never force-push or replace a published artifact.
