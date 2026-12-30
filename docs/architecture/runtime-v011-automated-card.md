# Replacement ADR · AUTOMATED-CARD-01

## Decision and limits

For the v0.11.0 GitHub Limited Preview only, test UI-01, UI-02, UI-09 and UI-11
with the original CI package in isolated Chromium over real HTTP MCP. This
replaces the native evidence requirement for those four cases in the
[host contract](runtime-v011-host-independence.md) as applied to
[LIMITED-PREVIEW-01](runtime-v011-limited-preview.md). An isolated browser
can exercise the shipped editor, service and durable receipts independently
of operator clicks. It cannot establish native Codex Desktop rendering,
click callbacks, disconnect behavior or human interaction. All four remain
unverified on that host under this procedure.

Keep 102 pre-publication cases and seven pairs. The same 11 cases including
UI-10 and the R3-ORCH-01 attachment remain deferred. Full qualification
requires 113 cases, eight pairs and original native Desktop evidence for all
five card cases via an authorized host channel. Both paths require a separate
release decision and DEL-04 after publication. No Runtime behavior, API,
permissions, storage format or provider budget changes.

## Evidence rules

Bind the exact candidate, package digest, service instance, project, principal,
tool definitions and request sequence. Compare observed UI actions and HTTP MCP
traffic with service audit and independent SQLite receipts. Keep screenshots
and failure records private. Never accept a simulated response, DOM-only
assertion, hand-entered event, copied screenshot or human attestation as proof.
Reject mixed evidence types, stale grants, duplicate writes, digest mismatch,
missing cleanup or sensitive exports. Keep uncertain outcomes blocked and
inspect the original request without dispatching it again.

| Case | Required observations |
| --- | --- |
| UI-01 | Select the second of two projects. Capture the selection and verify its identity, r0, an empty list from the same service and zero writes. |
| UI-02 | Verify the loaded editor bytes before validation. Save, observe activation refusal for missing inputs, then save again. Read r1 through r3 byte for byte. Only the default branch changes. Structural issues clear, bindings remain missing and no revision becomes active. Record premature validation of an empty editor separately with the original error and no corrective click. |
| UI-09 | Hold project, principal and draft fixed. Compare allowed and denied operations through both card and text as permissions change. Check the actual tools, audit and independent receipts. |
| UI-11 | Break the TCP response after commit. Reconnect to the same service and retrieve the original receipt by request ID with no second write. Wait for actual expiry. Reject both an expired card and a stale card after switching projects without changing revisions. |

## Migration and rollback

Check the release controller and negative tests before using the revised
suite. Start a fresh ledger for a new source CI package. Requalify every
included case and pair, SELF-01 and the matching private R12 rehearsal.
Retain previous failures and decisions under their original contracts.
Do not transfer credit or relabel engineering checks. To withdraw the change,
stop the limited run, preserve its evidence and start a separate full run.
No data conversion is necessary. Preserve published tags and assets.
Local implementation approval grants no authority to push, trigger CI,
run private qualification, rebind production, spend model funds or publish.

## 中文决策与迁移

仅在 v0.11.0 GitHub 有限预览中，UI-01、UI-02、UI-09、UI-11 改用本次 CI 原包、隔离 Chromium 和真实 HTTP MCP 自动验收。此规则仅替代上述四项在有限预览中的原生宿主取证要求。自动化可独立检查卡片、服务与持久化回执，未验证 Codex Desktop 原生显示、点击回调、断连行为或人工交互。

有限预览保留发布前 102 项和 7 组配对，含 UI-10 在内的 11 项及附属 R3-ORCH-01 继续延期。完整验收要求 113 项、8 组配对，五项卡片均须通过获准的原生 Desktop 通道独立取证。两种范围均须单独决定发布并在发布后完成 DEL-04。Runtime 行为、API、权限、存储格式和供应商预算不变。

按[逐项说明](../../test/e2e-v0/README-v011.md)核对候选、包摘要、实例、项目、主体、工具定义和请求顺序。用服务审计与独立 SQLite 回执复核卡片操作和网络交互。截图与失败记录须私有保存。拒绝模拟返回、仅凭 DOM 判定、手填事件、旧截图、人工背书、混用证据、过期授权、重复写入、摘要不符、清理缺失和敏感信息外泄。结果不明时阻断并核对原请求，禁止重发。

先验证发布控制器和拒绝用例。新候选使用新源码 CI 原包和新账本，重新核验全部纳入项、配对、SELF-01 和对应的私有 R12 演练。历史失败与决定按原契约封存，工程检查不能转记成绩。回退时停止有限预览，保留证据，另开完整验收，无需转换数据。保留已发布标签和制品。本地实施决定不授权推送、触发 CI、执行私有验收、生产换绑、模型支出或发布。
