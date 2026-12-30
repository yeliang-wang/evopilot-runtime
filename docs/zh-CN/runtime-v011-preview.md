# Runtime v0.11.0 Preview 任务编排

[English](../runtime-v011-preview.md) | 简体中文 | [迁移与回退](runtime-v011-migration.md)

请从[发行列表](https://github.com/yeliang-wang/evopilot-runtime/releases)查看已发布的下载项。旧版请参阅 [v0.10.0 安装说明](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.10.0/README_CN.md#安装发行包)和[操作指南](runtime-v010-preview.md)。演练使用隔离项目、受保护的服务目录和专用仓库。保留日常安装和未完成的历史交接。

**LIMITED-PREVIEW-01** 仅适用于 v0.11.0 的 GitHub 有限预览（prerelease）。发布前须完成 102 个主项和 7 组 R3 配对。完整验收仍要求 113 个主项和 8 组配对。两条路径都须对确切候选单独作出发布决定，并在发布后完成 DEL-04。

[AUTOMATED-CARD-01](../architecture/runtime-v011-automated-card.md) 仅适用于有限预览。UI-01、UI-02、UI-09、UI-11 须使用本次 CI 原包，在隔离 Chromium 中通过真实 HTTP MCP 自动验收。Codex Desktop 原生显示、点击回调、断连行为和人工交互仍未验证。UI-10 继续延期。完整验收的五项均须提供原生 Desktop 证据。四项依次检查项目选择、草稿回读、卡片与文本权限一致性和响应丢失后的恢复。

延期的 11 项为 AUTH-01、AUTH-02、AUTH-03、AUTH-06、EXEC-05、LLM-01、LLM-03、LLM-07、LLM-08、ORCH-01 和 UI-10。随附的 R3-ORCH-01 同步延期，ORCH-02 仍须验收。有限预览未验证 API 身份与密钥轮换、双模型执行与计量、受控模型切换、混合编排、Desktop 进程退出与恢复、三方编辑。此范围不增加执行权限，也不改变 MCP 访问配置。

发布前只核对 [v0.11.0 发布后目标](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.11.0)的仓库和标签，不将该页面用作下载入口。其余链接逐条验证，包括图片归属，超时会阻断验收。发布后核验精确发布页、六个制品的匿名下载与摘要，以及该标签下的中英文文档。

## 连接与检查

通过 Runtime Expert 或已认证的 Streamable HTTP MCP 客户端连接指定服务的 `/mcp`。先发现工具，核对 `runtime.status` 和 `runtime.projects.list`，再选择工作区和项目。`limited-preview` 不开放编排操作。卡片预览与文本回退受相同的服务权限约束，均不授予批准权。

具有项目 `read` 权限时，替换示例项目 ID，将以下参数传给 `runtime_read`，分别核对草稿、启用版本和项目修订号。

```json
{"operation":"orchestration.workflow.inspect","projectId":"demo","input":{}}
```

调用 `runtime_write` 时另传当前项目的 `expectedRevision` 和唯一的 `requestId`。保存原始参数与回执。修订冲突时重新读取并审阅变更，再提交新操作。请求与日志中禁止包含密钥、Host 登录材料或供应商原始响应。

## 配置与启动

1. 每个角色只选一条路径。使用 `host-subagent` 委托获授权的 Host，使用 `opencode` 由服务在本机执行，也可按角色混用。例如由 Host 设计、OpenCode 实现，再由 Host 测试。Host 断开后，依赖它的任务等待重连。就绪的 OpenCode 任务需要机器和服务持续运行。

2. 使用 `role` 和 `scope` 调用 `orchestration.profile.inspect`。该操作仅读取绑定，不调用真实模型。纯 Host 任务无需 Runtime 模型密钥。OpenCode 需要核验过的可执行文件、隔离执行环境以及限定供应商与模型的 API 密钥引用。禁止转交 Host 会话或默认切换路径。模型或费用未知时保留未知状态。

3. 具备 `draft.write` 权限后，用 `orchestration.workflow.save` 提交 `workflow` 和 `draftRevision`（新草稿填零）。补齐缺失字段，以空对象调用 `orchestration.workflow.validate`，对照已发布的 Base 与当前工作流审阅生效定义和差异。获授权的负责人凭 `definition.activate` 权限，将准确的 `validationDigest` 提交至 `orchestration.workflow.activate`。

4. 启动需要 `execution.request` 权限、已通过准入的生命周期实例、已核验的发布资产及受保护的 `run-permit`。许可绑定主体、实例、工作流、仓库提交、有效期和各任务额度。向 `orchestration.run.start` 提交 `instanceId`、`workflowDigest`、`permitDigest` 和 `automatic`。缺少绑定时停止执行，客户端不能自行授权。

5. **准备任务可能触发付费执行。** 设置 `automatic: true` 时服务自动准备就绪任务。设置 `automatic: false` 时，获授权的运行负责人用 `instanceId` 与 `taskId` 调用 `orchestration.task.prepare`。两种方式都会预留预算并创建任务工作树，后台均可启动已准备的 OpenCode 任务。

OpenCode 使用固定提交的独立工作目录。Runtime 将 Git 索引和 HEAD 存放在任务目录之外，并在核对工作区时检查这些文件。Worker 无权调用 Git。Host 任务沿用原有的分离工作树。

首次准备任务时，如果缺少 OpenCode 注册文件或已登记的可执行文件，手动准备会返回 `MISSING_OPENCODE`。自动模式下可在 `orchestration.run.inspect` 中查看任务的 `issue`。此时任务处于 `PENDING` 且 `operationId` 为空，尚未预留预算或创建工作树。恢复获准的可执行文件与注册信息后，暂停并恢复运行，触发自动准入复查。独立的 Host 任务和已授权的人工操作仍可进行。

如果任务已进入 `OFFERED`，启动时才出现 `MISSING_OPENCODE`，原操作、已预留的预算和工作树都会保留。恢复前请按原 `operationId` 核对状态。暂停后恢复不会清除此启动错误，请勿重复派发。注册信息无效或文件摘要发生变化时，需要单独核查。

## 跟踪单次操作

Host 任务需保留准备回执。具备当前有效的受保护 `host-session` 后，用 `operationId` 和委托的 `intentDigest`（Host 准备回执的 `offerDigest`）调用 `orchestration.host.claim`。按操作编号读取 `orchestration.host.offer`，返回值为 `launch: false`。只有获授权的 Host 能启动自己的子代理。将原子任务编号和代次写入 `event`，连同 `operationId` 提交给 `orchestration.host.report`。

在只读的 `/overview` 和 `/monitor` 查看进度。按实例编号读取 `orchestration.run.inspect` 和 `orchestration.retrospective.inspect`，以空对象读取 `orchestration.budget.inspect`。干预时向 `orchestration.run.control` 提交 `instanceId`、`reasonDigest` 和 `action`（`PAUSE`、`TAKE_OVER`、`RETURN`、`RESUME` 或 `CANCEL`）。取消后仍要检查未完成的外部操作。

复盘按服务记录的 `task-prepared`、首次有效的 `RUNNING` 观测和 `task-reconciled` 计算时间。等待时长从任务就绪算到首次运行观测，处理时长从该观测算到核对完成，包含独立验证和对账。仅领取任务时，开始时间、等待时长和处理时长均保留为空。缺少对应入队或结束事件时，沿用已记录的预算预留或结算时间。仅供审计的观测不改变这些时长。

超时或重连后，先用原 `requestId` 调用 `runtime.receipt.read`，再用 `operationId` 调用 `orchestration.operation.inspect`。冻结冲突写入。租约到期或结果未知时禁止重发。独立读回终态，并取得具备 `decision.record` 权限的独立核验人提供的受保护 `task-proof` 后，才可用同一操作编号调用 `orchestration.task.reconcile`。仅凭 Host 报告或进程退出无法结案。

## PROFILE-CHECK-01

仅智谱 Coding 接口的 GLM-4.7 连接测试短消息关闭思考。正常任务的设置保持不变。 回显被截断时仍拒绝保存，不自动重试。

先核实已验证的 OpenCode 登记、角色及项目范围。卡片默认免费查询。只有确认指定单模型接口免费时才使用该模式。查询失败不会自动发消息。

使用聊天接口时，主动选择可能计费的短消息检查。预览中核对供应商、请求模型、实际模型、角色及费用提示，确认后才会发送一条随机回显消息。消息不含项目数据，不使用工具。上限为 **64 个输出 token、45 秒**，输入也可能计费，无法保证人民币硬上限。没有价格信息时费用保持未知。

操作员须在下文所述的检查路径单独配置私有 `runtime-profile-check/v2`。沿用 v1 的身份、修订、检查编号、绑定摘要和有效期字段，并设置以下限制。

```json
{
  "method": "PAID_ECHO",
  "maxRequests": 1,
  "maxOutputTokens": 64,
  "timeoutMs": 45000,
  "maxCostMicros": null
}
```

检查用量与工作任务分开记录。费用未知时无法满足金额硬上限。签名预览、单次授权和实际绑定必须一致。测试和保存都带上相同的 `method`。回读原始请求和用量记录，确认同一绑定的结果仍为 `VERIFIED` 后再单独保存。请勿复用检查编号、输入明文 Key 或因响应丢失重新发送。

付费请求状态不明时先核对原供应商结果。超过截止时间后，由独立审阅人使用 v2 凭证走原对账入口，记录原始意图、账本摘要及实际用量。对账结束不能作为连接成功的证明。详见[迁移和回退](runtime-v011-migration.md#迁移至可选短消息检查)。

付费对账的私有凭证 `runtime-profile-check-proof/v2` 必须包含原工作区、项目、检查编号、绑定和许可摘要、原请求编号、审阅人身份和修订、观测时间和证据摘要。另需 `method: PAID_ECHO`、`requestDigest`、`ledgerDigest`、`providerRequestDigest`、`inputTokens`、`outputTokens`、`tokens`、`costMicros` 和 `outcome`。只有独立确认未发生外部操作时才用 `NO_EFFECT`，供应商请求摘要、用量及费用均为空。已计费用 `BILLED`，须提供供应商请求摘要和用量明细。确认被拒才用 `REJECTED`。超时不能证明任何一种结果。绑定仍有效时，通过 `orchestration.profile.inspect` 核对同一份 `profileLedger`。

## 受保护的连接与重试

先核对已验证 OpenCode 登记中的角色与范围。操作员可针对这一份 `bindingDigest` 授权一次元数据请求。在服务数据根目录放置私有 `profile-check` 记录，文件名为 `profile-check-<digest>.json`，摘要取规范化 JSON 数组 `[workspaceId,projectId,checkId]` 的 SHA-256 十六进制值。使用 `runtime-profile-check/v1` 格式，填写 `checkId`、`workspaceId`、`projectId`、`principalId`、`principalRevision`、`bindingDigest` 和毫秒时间戳 `expiresAt`。将 `method` 设为 `GET_MODEL`、`maxRequests` 设为 1、`maxCostMicros` 设为 0。只授权已确认免费的端点。

通过卡片或 `orchestration.profile.test` 提交 `role`、`scope`、`checkId` 和 `bindingDigest`。受限 Worker 会在固定的 OpenAI 兼容地址下发送一次带认证的 `GET /models/{id}`。首次回执记录请求意图。用 `orchestration.profile.inspect` 重新核对同一检查的状态，确认 `VERIFIED` 后用相同输入和新的请求 ID 提交 `orchestration.profile.save`。保存的内容仅为限定范围的引用与证明摘要，不授予执行权限，也不能代替流式响应、工具调用或模型验收。遇到 `UNRESOLVED` 时保留回执并核对原请求，禁止重发或自动切换凭据。

明确拒绝的状态为 `REJECTED`，新检查需要新授权。响应丢失时，具有 `decision.record` 的独立审阅人可以在原检查超时后使用 `checkId` 和 `bindingDigest` 调用 `orchestration.profile.reconcile`。操作员按相同命名规则保存私有 `profile-check-proof` 文件。其 `runtime-profile-check-proof/v1` 记录绑定 `workspaceId`、`projectId`、`checkId`、`bindingDigest`、`permitDigest`、`requestId`、`reviewerId`、`reviewerRevision`、`evidenceDigest`、毫秒时间戳 `observedAt` 和独立核验的 `outcome`。结果只接受 `NO_EFFECT` 或 `REJECTED`。对账不能认定测试成功或恢复已用授权。

默认使用 `browser-code --connection-ref <file>` 获取只读监控会话。即使原用户有管理权限，监控会话也不能保存草稿。旧版迁移临时使用 `--mode legacy`。未指定模式的旧版 HTTP 客户端保留原有权限边界。不得把登录令牌填入浏览器地址。

宿主连接器在受保护的 `host-session` 内登记 `sessionProofDigest`，通过传输层的 `x-runtime-delegation` 提供对应的一次委托凭据。由连接器生成独立的 32 字节随机值，编码为小写十六进制，登记该字符串的 SHA-256 十六进制摘要。领取、读取任务内容和上报必须持有原会话凭据。禁止把凭据写入模型输入、工具参数、项目文件或回执。未配置连接器时保持等待，普通的 MCP 连接不自动取得派发权。

任务失败或驳回后，先检查原操作、独立终态凭证及预算。经授权的负责人使用 `orchestration.task.retry`，提供 `instanceId`、`taskId`、`previousAttemptId`、新的 `attemptId`。模型绑定改变时另需受保护的 `model-decision`。未知结果不能重试。每个下游任务都必须使用所有已核验上游变更的组合，交付前再次比对干净集成仓库与已验证候选的内容摘要。

当且仅当重试次数耗尽，独立决策人使用 `orchestration.budget.preview` 审阅 `instanceId`、`taskId`、`authorizationId` 和 `delta`。在受保护的 `retry-decision` 登记有效决定后，用相同输入调用 `orchestration.budget.extend`。追加次数不能覆盖基准流程上限、重复失败保护或外部调用授权。

### 干预后恢复

自动任务在派发前未通过检查时，修复原绑定，暂停实例后请求 `RESUME`。重新核验通过后，还没有尝试记录的待办任务可再次准备。已发出的任务保留原操作 ID。已领取或结果未知的任务须先对账再决定是否重试。

执行 `TAKE_OVER` 后，先提交人工改动，再用 `RETURN` 归还。Runtime 将干净的 Git 工作树与原授权提交对比，在回执中列出直接受影响的任务和影响摘要，同时使下游依赖的证据失效。恢复前先检查暂停中的实例。原许可只覆盖原提交。保留新提交需要在新实例中审阅。如需恢复原实例，先恢复原审阅版本。失败尝试保留原有重试限制。对受影响的成功任务，Runtime 再次核对原结算记录、独立审阅、输入摘要与工作区清单。全部通过后才可复用，否则实例保持暂停。

### 排查受保护记录

绑定缺失时，由服务管理员检查私有状态目录（0700）。记录名为 `<category>-<hash>.json`，须为服务用户独占的普通文件（0600、单一链接、最大 128 KiB）。将规范 JSON 数组 `[workspaceId,projectId,key]` 按 UTF-8 编码，取 SHA-256 的小写十六进制值作为 hash。按类别选择 key。用实例 ID 查 `run-permit`，操作 ID 查 `host-session` 和 `task-proof`，新尝试 ID 查 `model-decision`，授权 ID 查 `retry-decision`。依据原授权或独立证据核对记录。禁止根据任务自报补造缺失的批准或证明。

## 恢复隔离项目注册

保留原项目根目录及其私有状态目录。首次注册将账本标识固定在 `.evopilot/ledger.json` 中。更换 `--home`、复制账本或撤销授权都不能把同一根目录转给新控制器。升级前先用原控制器处理在途操作，再使用新的隔离根目录重新注册。不得删除绑定文件来跳过未决操作。

`register` 中断后，使用原状态目录、项目、提交和输入重复运行同一命令。已有授权文件须与待完成的注册记录匹配。显式指定的 `--input` 须与已冻结的输入集合一致。结果为 `UNKNOWN` 时先用 `reconcile` 对账。对于已确认的 `FAIL` 或 `BLOCKED`，项目可在结果中将 `cleanupRequired` 设为真。随后经授权的 `resume` 只执行原计划末尾的 `cleanup` 作业一次。通过 `cleanupState` 单独查看清理结果。账本保留原失败结论。

## 验收边界

Runtime 可在当前 Mac 上独立作为后台服务运行。通过 CLI 或通用 Streamable HTTP MCP 客户端调用时，无需 Codex 会话或凭据。可以保留已安装的 Codex。

- HOST-01 独立启动、停止和重启后台服务，通过 CLI 核对重启前后的服务身份一致。
- HOST-02 通过通用 HTTP MCP 客户端在同一服务上初始化项目、验证并激活工作流。仅使用限定范围的 Runtime 授权，不使用 Codex 凭据或私有字段。
- HOST-03 通过 OpenCode 实调 GLM，仅使用显式授权且限定范围的 API Key 引用，不使用宿主委托。HOST-03 覆盖代码修改、本地测试和专用发布沙箱准备。R3-HOST-03 验证两个角色共享同一 OpenCode 配置时，任务、权限、工作区、请求和计量均可区分。双模型用例仍须验证两个真实模型身份和独立凭据。
- 完整验收中的 EXEC-05 仍须在当前 Mac 上实际退出 Codex Desktop，确认服务持续运行，再重新连接。

本地模拟不能证明真实模型调用、登录态 Desktop 交互或真实 Slack 行为。[R3 要求](../architecture/runtime-v011-host-independence.md)保留真实 Desktop 卡片及断线恢复。完整验收发布前共 113 项，8 个 R3 子场景分别随对应主项验收。SELF-01 验证首次生产登记和发布准备。[PIPE-01](runtime-v011-project-pipeline.md) 包含 18 项必验的项目流水线检查、四个独立项目运行及跨项目隔离证明。两种接入模式由 Python 沙箱控制器执行。发布另需决策。`DEL-04` 仅用于发布后的匿名读回、下载校验、全新隔离安装、插件与服务身份核验、实际 Expert 使用和双语文档检查。

### UI-08

驳回指定候选后，先读取原始回执，再检查发布决定阶段。驳回回执证明决定已保存。服务复核当前决定及材料后，另行记录 FAILED 和原因 RELEASE_REJECTED。发布仍在等待，尝试次数为零。若阶段仍为 UNKNOWN，只对原请求进行对账，确认结果前继续阻断。刷新或重放旧卡不会重新开启审阅。

### LLM-08 降级检查

原任务的策略一经确定就不能更改。禁止自动切换或重发超时请求。`disabled` 永久禁止切换，即使审批精确匹配也必须拒绝。`approval-required` 要求先核对同一项目、实例和任务的原尝试，确认已结算为 `FAILED`。原尝试成功或结果未明时禁止切换。独立负责人须明确批准本次新尝试及与原绑定不同的获准绑定。每次拒绝均须留存错误响应及操作前后的版本记录，替代调用派发数必须为零。

验收须通过 OpenCode 使用显式授权且限定范围的 API Key 引用，保留两次真实服务调用的证据。将原失败尝试、获批的新尝试与任务和决定关联，逐次记录供应商、请求模型与实际模型、请求 ID、token 总数与已知费用。未知值明确标注，估算值单列。本项不授权付费降级。

### STREAM-01 工具流校验

千问等服务分片返回工具参数时，每个索引的首个分片都必须提供有效调用 ID。
同一索引的后续分片可以使用空 ID。已有 ID 和工具名时，末尾的空值参数不追加内容。
Runtime 保留原始回执摘要，并在转发前检查完整参数、工具权限、路径、模型及结束标记。
如果回执不完整，先用原请求 ID 对账，不能靠重发请求补回执。

### MODEL-RECEIPTS

本地核验同一 OpenCode 工具任务的一次尝试时，须匹配
`runtime-v011-api-key-grant/v2` 与 `runtime-v011-provider/v3`。
逐轮核对请求发出前的授权和剩余额度。默认只核验获准的一轮，明确获准时最多两轮。
首轮调用工具，第二轮只能回传该工具的真实结果。LLM-08 仍分别核验失败尝试与独立批准的新尝试。

按顺序逐轮核对操作号、尝试、角色、凭据身份、供应商、请求模型与实际模型、请求 ID、
响应摘要、工具结果和用量。拒绝版本混用、缺轮、重放和跨角色挪账。
每个请求只计一次，再核对角色汇总和总账。禁止将汇总值填入单次响应。
未知值须保留。即使费用已知，缺少必需用量仍阻断验收。仅费用未知时保留未知。
本项不授权调用、重试、切换模型或新增费用。

### 项目卡片回读

选择项目，展开「项目配置与流程图」，回读配置。卡片优先展示已保存的草稿，没有草稿时读取已启用的版本。
卡片逐页校验并核对整份 YAML 的 SHA-256 后才回填。若读取失败，请保留编辑内容，核对修订后重新读取。
回读不会保存或启用配置。详见[回读规则](../architecture/runtime-v011-host-independence.md#ui-02-source-replacement-adr)。

### UI-10-DRAFT

在 Mac 的 Codex Desktop 上，从同一初始值出发，分别通过图形编辑和真实自然语言请求
修改实施阶段的默认分支，导出 YAML 并重新解析。合法定义的各项编译结果须符合已审阅的目标。
再给初始草稿添加未知字段，重复上述操作，核对完整嵌套值仍在原位置。Runtime 应报告
`UNKNOWN_FIELD` 并拒绝启用该草稿。回读确认活动修订未变。
两组都须在[同一次会话](../architecture/runtime-v011-host-independence.md#ui-10-draft-replacement-adr)中完成。

## 项目记忆与复盘

实例停滞时，可通过 Expert 查询，或用 CLI 的 request 命令提交以下受保护的请求文件。MCP 的 `runtime_read` 和 `runtime_write` 调用同一服务。

```json
{"projectId":"demo","operation":"orchestration.memory.search","input":{"instanceId":"demo-run","limit":20}}
```

1. 下一页用返回的 `next` 作为 `after`。可按实例、目标摘要、请求、操作、版本或故障指纹检索。将记录的 `id` 交给 `orchestration.memory.read`。无过滤条件时还会按当前读者权限查询 Python 项目监控登记。投影过期、原件缺失或仅有摘要时，不据此认定结果。
2. 用 `orchestration.retrospective.inspect` 查看已结算用量。向 `orchestration.retrospective.create` 传入 instanceId，保存包含未结算任务的报告。使用 `orchestration.retrospective.read` 传入实例编号，可选填 reportId。每次写入都要绑定 requestId 和 expectedRevision。响应丢失时先查原回执。
3. 用 `orchestration.adjustment.preview` 查看影响。向 `orchestration.adjustment.propose` 提交 instanceId、reportId 和 action。只有 `PRIORITIZE_INDEPENDENT` 能改变顺序。调整验收、费用、角色、Base 或发布只能提出建议。人工决定由独立复核者通过 `orchestration.adjustment.decide` 提交 decision，取 APPROVE 或 REJECT。运行负责人通过 `orchestration.adjustment.apply` 应用。每次状态转换均带 instanceId、proposalId 和当前 expectedDigest，转换后重新读回。
4. 记录新报告后，独立复核者调用 `orchestration.adjustment.evaluate`，可用 baselineReportId 指定同条件且已完整执行的对照。缺失数据保留未知。发生回归时恢复原顺序，涉及外部效果则转对账。通过 `orchestration.adjustment.invalidate` 提交 counterexampleReportId 可撤销经验。使用下一实例的 instanceId 调用 `orchestration.lesson.search` 复核适用条件。经验不授予权限。
5. 可在服务数据根下配置受保护的 `improvement-<projectId>.json`。必填 schema 为 `runtime-improvement/v1`，其余必填字段为 workspaceId、projectId、automatic、maxReplans、cooldownMs 和毫秒时间戳 expiresAt。可选 repeat、stallMs、windowMs 默认分别为 3、300000、86400000。tokenThreshold 仅统计实测用量。限制值取正整数。无配置时默认人工决定，同一目标最多调整一次、冷却一分钟，提案有效期为 24 小时。自动调整还要求实例已开启自动运行且许可有效。心跳不会重置停滞计时。切换前先核对权限和[迁移步骤](runtime-v011-migration.md)。

在只读总览和实时监控页查看报告、原顺序、提议顺序、未知操作与评估结果。宿主未领取任务时显示等待，不能据此推断宿主已断线。外部结果未知时先核对原操作。
