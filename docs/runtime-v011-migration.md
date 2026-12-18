# Runtime v0.11.0 Preview migration and rollback

English | [简体中文](zh-CN/runtime-v011-migration.md) | [Documentation](README.md)

This is the rehearsal and cutover procedure required by the [host independence ADR](architecture/runtime-v011-host-independence.md). It records no completed migration or release. Start with an isolated v0.10.0 test project. Keep the working installation available until all gates pass. A live move and a daily plugin switch each require separate authority.

## Capture the original state

1. Record package and plugin digests, service, workspace, project, principal, active revisions and protected configuration references. Keep the matching old binaries. Inventory drafts, active definitions, feedback bindings, instances, approvals, receipts, attempts, provider IDs, budget balances and event cursors. Retain original acceptance evidence by commit.
2. Before closing any `/lifecycle` tab, preserve unsaved YAML in a private file and compare it with the saved source. Browser `sessionStorage` may hold a pending request reference. Read back the original `requestId` via `runtime.receipt.read`. Never infer that an editor buffer was saved. Hold uncertain saves or activations for reconciliation. Keep unsaved changes separate from the active revision.
3. Stop intake and dispatch. Record outstanding workers, CI, feedback and publication effects. Stop the selected service and exclude concurrent installers and writers. Check `installer-lock.sqlite` and `data/writer-lock.sqlite` through the supported controls. Never remove locks to force access.
4. Preserve a consistent private backup of the entire stopped installation, workspace, configuration and protected evidence. The installed service uses `data/service.sqlite`. A standalone store uses `service.sqlite` under its selected data root. The native owner database `state/runtime/runtime.db` is distinct. If SQLite sidecars remain, stop and resolve quiescence before proceeding. Never copy a live database alone. Preserve permissions and key bindings without exporting login material. Verify file digests and rehearse restoration with the matching reader in isolation. A copied root grants no new location identity.

## Rehearse and decide

- Disable real outbound effects in the isolated environment. Use supported identity bindings. Stop on unsupported schema, missing keys or mismatched digests. Compare the inventory before and after conversion and restart, including interrupted requests, evidence hashes and audit order. Verify an interrupted migration cannot open a partial store for dispatch. Keep old handoffs inspectable and pending. Never switch their executor automatically.
- Through authorized HTTP MCP at `/mcp`, recover the original project and request. Test draft save, source readback, graph and YAML round trip, validation, conflict rejection, effective differences and separate owner activation. Import unsaved work only as a reviewed draft. Confirm historical instances retain their pins. Recheck provider scope and published assets before enabling any new work.
- Keep the old editor available on its matching installation until real Codex editing, text fallback and protected decisions pass. Verify legacy `/lifecycle` links explain the move and offer safe navigation. Confirm project overview and `/monitor` are read-only. With monitoring credentials, attempt `lifecycle.draft.save` and `lifecycle.definition.save-and-activate` through `/api/v1/dashboard/request` and direct management access. Require denial and unchanged business state. Check reconnect and gap recovery on `/api/v1/dashboard/events`.
- Retain private evidence for REC-07, UI-12 and DASH-04. If any check fails, keep the original version and investigate. After approval repeat the stopped backup against current state, verify the selected service and reconcile original operations before reopening dispatch. Never run two writers.

## Roll back safely

1. Freeze intake and dispatch again. Capture new writes and all in-flight correlations. Stop the new service and preserve its complete state separately. Inspect the original process, pipeline, job, release and receipt identities. A lost response or expired lease cannot justify retry.
2. Verify the pre-upgrade backup and restore it with the matching version and original authorized identity in isolation first. Never point an old writer at the new database. Compare revisions, requests, approvals, evidence, usage and external effects since the snapshot. Retain a reconciliation record for every difference. Never replay a successful write or copy newer tables into the old store.
3. Keep unresolved scopes paused. If later data cannot be represented safely, preserve both snapshots and require a reviewed recovery plan. Resume only after confirming the chosen store, single writer, current permissions and original outcomes. Record recovery separately from release acceptance.

See the [v0.10.0 guide](runtime-v010-preview.md) and [release sandbox](architecture/runtime-release-sandbox.md).

## Model access after the API key amendment

Keep historical receipts and old login records in their existing stores. Do not import login state or infer an API key from a prior subscription. Quarantine unverified bindings. Register a protected API key reference for each replacement route and verify scope, endpoint, actual model and budget. Reconcile in-flight work against original requests before resuming. Missing keys block only the dependent AI tasks. Verify Expert access, deterministic operations and read-only monitoring independently.
