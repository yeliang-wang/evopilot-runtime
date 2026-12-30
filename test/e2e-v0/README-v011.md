# Runtime v0.11.0 Preview 验收

本版本沿用[单一 v0 套件](README.md)的入口与 Python 运行记录。按[版本契约](versions/0.11.0-contract.json)核对[验收定义](../../governance/acceptance-v011.json)、[场景](cases/product/lifecycle-v011.json)、[阶段](profiles/acceptance-v011.json)与 v0.10 历史输入摘要。v0.10 的三项延期保持原记录。开发回归、源码 CI、工程自检和真实私有 R12 单列，均不计入版本 E2E。

**LIMITED-PREVIEW-01** 仅适用于 v0.11.0 的 GitHub 有限预览（prerelease）。发布前须完成 102 个主项和 7 组 R3 配对。完整验收仍要求 113 个主项和 8 组配对。两条路径都须对确切候选单独作出发布决定，并在发布后完成 DEL-04。

[AUTOMATED-CARD-01](../../docs/architecture/runtime-v011-automated-card.md) 仅适用于有限预览。UI-01、UI-02、UI-09、UI-11 须使用本次 CI 原包，在隔离 Chromium 中通过真实 HTTP MCP 自动验收。Codex Desktop 原生显示、点击回调、断连行为和人工交互仍未验证。UI-10 继续延期。完整验收的五项均须提供原生 Desktop 证据。

有限预览须逐项记录原包操作、真实 HTTP MCP 请求、服务审计、独立 SQLite 回执与清理结果。核对包摘要、实例、项目、主体、工具定义、授权和事件顺序。不得混用原生证据、手填宿主事件、模拟响应、复用旧截图或仅凭 DOM 判定。

| 主项 | 有限预览自动验收 |
| --- | --- |
| UI-01 | 从两个项目中选择第二项，保留真实截图。核实项目身份、r0、同一服务实例返回的空列表和零写入。 |
| UI-02 | 确认编辑器已加载原文字节再点校验。首次保存后核实缺项启用遭拒，再次保存。逐字节回读 r1 至 r3，确认仅默认分支变化、结构问题消除、绑定仍缺失且无活动修订。另测空编辑器提前校验，保留原失败与错误提示，禁止自动补点。 |
| UI-09 | 固定项目、主体和草稿。切换权限后，分别核实卡片与纯文本通道的允许和拒绝，对照实际工具定义、审计和回执。 |
| UI-11 | 服务保存后实际断开 TCP 响应，再连同一服务，以原请求号读回原始回执，确认没有二次写入。等待真实过期，分别核实过期卡和切换项目后的旧卡均被拒，修订保持不变。 |

使用新一轮源码 CI 的六份原始文件、匹配的真实私有 R12 证据、当前 SELF-01 和新账本，逐项重新核验。保留原失败和结果未明的记录，禁止重放或转记成绩。

仅延期 AUTH-01、AUTH-02、AUTH-03、AUTH-06、EXEC-05、LLM-01、LLM-03、LLM-07、LLM-08、ORCH-01 和 UI-10。随附的 R3-ORCH-01 同步延期，ORCH-02 仍须验收。下表及后续逐项要求描述完整验收。

| 模式 | 计数 | 进入条件 |
| --- | ---: | --- |
| candidate | 113 | SELF-01 正式登记及真实准备作业、其余场景的专用项目与隔离环境、同一提交的原始 CI 制品、发布前回执、8 个 R3 子场景回执及 PIPE-01 内部 18 项证据 |
| published | 1 | 同一运行的 113 项通过，公开发布对象和匿名下载件已独立核验，再运行 DEL-04 |

## 执行边界

这是私有证据复核入口。按场景的 setup 和 steps 在获准的真实环境采集原始回执，执行 cleanup 后再运行 Python 核验。发布前核验器只读私有材料。DEL-04 还会以匿名 GET 请求实时访问固定 GitHub 仓库及受限下载地址。两种模式均不会启动 OpenCode、登录、调用模型、发布、安装、采集屏幕或切换日常配置。缺失实际执行材料时不能通过验收。只有标注 fault 的场景可按所列方式注入故障。static 仅核验静态材料。live 要求真实操作，包含实际断连、当前 Mac 上的 Desktop 交互、独立后台服务及两个不同模型的真实 API Key 调用。侧栏或纯文本不能代替内嵌卡片。录入前脱敏，禁止密钥、登录材料及受限项目内容进入验收包。

R3 按角色选择执行路径。每个任务在派发前只绑定一条路径。宿主委托走 host-subagent，由已授权宿主实际创建子任务，经认证的 MCP 客户端领取并回报。Runtime 不接收宿主的模型密钥或会话。宿主缺失或能力不足时等待，未知结果先核对原任务，不自动重派或换路径。宿主自报不足以通过验收。Codex Desktop 的 Expert 交互、卡片、断连与重连仍须真机验证。

opencode 由受限 Worker 启动，只允许显式授权的 API Key 引用。禁用订阅、OAuth、会话、匿名模型、凭据自动发现、借用宿主登录、旧授权迁移以及认证和费用回退。引用缺失、过期或撤销时暂停依赖它的任务。HOST-08 的 MISSING_OPENCODE 和 aiDispatches 只统计指定 OpenCode 的任务。宿主委托、独立确定性检查和人工决定可在原有授权内继续。DEL-04 的匿名 GitHub 读取仅适用于固定发布页、标签文档和制品核验。

LLM-01、LLM-03 和 LLM-07 分别核对真实连接、同一实例中的研发与测试协作、分角色用量和预算。两次调用须有不同的真实模型 ID、服务绑定、Profile、API 身份、凭据引用、预算和请求。角色名称或调用别名不能证明模型不同。AUTH-02 还会回读 AUTH-01，核对第二个身份及预算独立性，并验证未授权派发次数为零。AUTH-03 验证重启和过期后阻断，AUTH-06 验证轮换、吊销及项目与用户隔离。

Runtime 可在当前 Mac 上独立作为后台服务运行。通过 CLI 或通用 Streamable HTTP MCP 客户端调用时，无需 Codex 会话或凭据。可以保留已安装的 Codex。无需盘点主机或准备虚拟机。旧证据按原绑定归档。须用当前候选包重跑受影响用例，旧结果不能抵扣新判据。

- HOST-01 独立启动、停止和重启后台服务，通过 CLI 核对重启前后的服务身份一致。
- HOST-02 通过通用 HTTP MCP 客户端在同一服务上初始化项目、验证并激活工作流。仅使用限定范围的 Runtime 授权，不使用 Codex 凭据或私有字段。两项的 service 均取持久 serviceId，完成两项后才清理安装。将草稿 digest、验证返回的 validationDigest、激活返回的 workflowDigest 分别与 inspect.active 的 draftDigest、validationDigest、digest 核对。摘要去掉 sha256 前缀，保留 64 位小写十六进制。另核对 projectId、activatedBy 和本次负责人决定回执。
- HOST-03 通过 OpenCode 实调 GLM，仅使用显式授权且限定范围的 API Key 引用，不使用宿主委托。HOST-03 覆盖代码修改、本地测试和专用发布沙箱准备。R3-HOST-03 验证两个角色共享同一 OpenCode 配置时，任务、权限、工作区、请求和计量均可区分。双模型用例仍须验证两个真实模型身份和独立凭据。
- EXEC-05 仍须在当前 Mac 上实际退出 Codex Desktop，确认服务持续运行，再重新连接。

## LLM-08 模型切换

两条分支必须在同一候选下分别取证。始终禁止自动降级、借用宿主身份和重发未结请求。禁止导出密钥或可复用授权。

1. 用独立任务验证永久禁用。原尝试结算失败后，为不同绑定提供精确的独立决定，仍须收到 `MODEL_CHANGE`。记录原响应、决定、主体摘要、前后相同的项目修订号以及零新增派发。缺少决定返回的 `BINDING_REQUIRED` 不能证明此项。
2. 受控任务的原绑定必须是 `approval-required`。第一笔真实调用须有服务方回执、计量和已结算的 `FAILED`。先观察无决定的拒绝，再由独立负责人批准同一项目、实例、任务、角色和 Profile 下的新绑定与新尝试。仅派发一次替代调用。用受保护注册和审批记录核对，保存 Profile 不等于更改已冻结的策略。
3. 在用例目录保留 native.json、audit.json、first.json、first-grant.json、next.json、next-grant.json 和 change.json。first 与 next 是两次尝试，role 都填原角色。公共 operationId 标识验收操作，runtimeOperationId 分别对应两次服务操作。两份 responseSha256 来自提供方回执，firstProof 来自原任务独立对账。时间为 UTC，摘要字段填去掉前缀的十六进制值。
4. change.json 为受保护决定和切换对象的脱敏关联导出，核对原始主体、两次尝试、实际审批人与生效时序。changeWrite 取 task-prepared 事件中该新尝试的 orchestration-model-change 对象值摘要，计算对象摘要时保留 subjectDigest 的 sha256 前缀。拒绝事务可回滚，另存错误响应与版本快照，不能虚构提交事件。

## SELF-01 首个生产项目

在本轮私有证据目录的 `acceptance-v011/pre/SELF-01/` 仅保存 `native.json` 与 `audit.json`。独立宿主还须从正式域读回原始账本和项目运行。

1. 写入前由独立宿主核对生产授权、回退清单、仓库、提交、工作流、运行及尝试、源码 CI 未公开原包和摘要。禁止从源码、替换包或旧候选启动。
2. 从当前 Mac 持久正式注册域核对服务身份、所有者、跨项目完整历史及待决意图。首条成功序号必须为 1，项目必须为 evopilot-runtime。撤销不抹去历史。
3. 以 COMPATIBLE 方式经 project-pipeline/v1 验证原入口、适配器、输入与版本计划。实际执行候选准备，独立核验结果、读回和清理。登记、扫描、计划、模拟或自报均不足以通过。
4. 核对启动、状态、重启后同一请求、对账、证据导出和只读监控。控制器回执、项目原生输出与独立观测须对应同一作业和实际效果。保留正式登记。
5. 仅在隔离域验证跨进程竞争、断电、重复请求、根目录替换、撤权、过期、摘要漂移、接口旁路、跨项目回执、泄密与清理残留。未知效果只对账。
6. S3 和首次公开写入前各自独立复核首位、授权、候选及作业证据。缺项、跳过、失效均阻断。发布另行决定。DEL-04 比对公开下载件和原登记连续性，不重新登记或补记发布前成绩。

生产根目录固定在系统所有者主目录下的 `.evopilot-runtime-production-v011`。独立宿主核对 `anchor.json` 和 `registry`，在 `decisions/`、`rollback/` 及 `approvals/` 下按同一请求 ID 保存受保护的 JSON 原件。决定和回退清单至少绑定 requestId、projectId、sourceCommit、candidateDigest 和 serviceId。首次登记的服务 ID 必须匹配锚点。显式换绑保留原序号、前序请求和原件。安装目录为 `candidates/<artifactSha256>`。每笔决定独立核验，禁止将模板作为真实批准。

离线验收器重读文件和账本。发布宿主另用 `real-journey.mjs EVIDENCE INSTALL_ROOT --production-monitor` 通过本机回环连接读取当前服务的 `lifecycle.instance.list`。S3 及晋级时再次核对，匿名预检期间身份变化、服务停止、权限失效或监控与账本不符均阻断。

## PIPE-01 接入项目的发布闭环等价性与增量验收

全版本共 114 个主项。按[替代 ADR 与逐项判据](../../docs/zh-CN/runtime-v011-project-pipeline.md)在隔离环境核验 EQ-01 至 EQ-18，18 项全过才计一个发布前主项。下表所列 R3 子场景继续独立核验。旧版 87 项发布前记录保留原身份，不能转记新清单。项目内的发布回读与 Runtime 的 DEL-04 分开验收。

PIPE-01 只验适配。用[生成器](../acceptance/v011/neutral-projects.py)从零生成四个独立测试仓库。已有沙箱的 `relay` 和 `parcel` 验证兼容接入与回退，`catalog` 与 `rules` 验证无沙箱时创建、缺合同拒绝和补齐后运行。每个项目自行声明计划和判据。不得读取或复制真实接入项目，即使只做离线验证。外部项目真实接入及项目自己的业务或生产验收要等 Runtime 发布后，由项目另行准备环境、确定范围并授权。发布不自动触发接入。

用候选原包的公共 Python 接口在本地隔离环境运行项目适配器。每项分别核对候选摘要、计划、执行身份、请求、原生回执、独立审计和清理。记录同等条件下完整与增量作业数、耗时及单位、外部调用和人工介入。故障回放必须能追溯到本套件先前独立运行的失败与修复。原型、自检、提交差异及模拟结果不能代替实测。缺项、重复、跳过、错配、越权、篡改、未核实或清理残留均阻断。此项不授权修改项目、连接真实数据库、付费调用或生产操作。

### 证据布局与回放

`matrix/` 必须恰好包含四个按项目标识命名的 JSON 文件及 `isolation.json`。核对生成清单、提交、输入树、合同、适配器、制品及计划，逐一确认采集来源。旧格式回执仅保留作审计，不得改名、补签或重复计分。四项目并发和隔离须独立通过。真实业务结果不计入本项。

每份 `runtime-v011-matrix/v2` 项目回执的 `registration.fixture` 必须与生成器的 `manifest(project_id)` 一致。`registration.onboarding` 按顺序记录每一步的 `action` 和原始 `response`。兼容项目执行 `scan → migrate → rollback → migrate → register`，新项目执行 `scan → init → register（拒绝）→ bind → register`。读取与写入相邻项目的拒绝必须与同一轮作业、独立账本及审计记录对应。每个 EQ 的五类 v2 回执须携带 `relay` 生成清单的 `fixtureSha256`。验收器只核对已采集材料，不将提交的路径或脚本用于执行。

在本轮私有证据目录的 `acceptance-v011/pre/PIPE-01/` 中保存主项的 `native.json` 和 `audit.json`。每个 `EQ-01` 至 `EQ-18` 目录必须各有 `plan.json`、`request.json`、`native.json`、`ledger.json` 及 `audit.json`。EQ-17 另存自建仓库单独封存的失败与修复回执 `history.json`，与注入故障分开验证。EQ-18 另存五个状态的真实截图，文件名为 `waiting.png`、`running.png`、`failed.png`、`recovering.png` 和 `completed.png`。所有目录权限为 0700，文件为 0600。禁止明文密钥、链接、重复回执或无关文件。

[验证器](../acceptance/v011/project-pipeline.py)核对原始候选包中的控制器入口和摘要、适配器标识、逐项计划及原生记录、隔离账本、独立审计和清理。计划冻结时绑定全部文件。恢复、报告和发布前复查时重读。报告中的 `pipelineScenarios` 列出要求，`pipelineReceipts` 保存逐项证据摘要。缺少真实接口或适配器时保持未通过。自检夹具不属于交付证据。

## R3 必验子场景

下列 8 项分别附于一个发布前主用例。报告通过 requiredSubscenarios 和 subscenarioReceipts 单列主用例 ID 与回执摘要。主用例和子场景都通过才计 1 项，发布前分母为 113。共用配置的证明只适用于对应场景，不能抵扣原来的双模型要求。两个模型是完整验收的能力要求，单个项目可以只用宿主或共享一个 OpenCode 配置。

| 主用例 | 关联检查 | 另行采集的实际证据 |
| --- | --- | --- |
| HOST-08 | EXEC-01 | 无 OpenCode、无模型密钥时真实宿主的领取、启动、读回和独立验证 |
| HOST-03 | LLM-02 | 不使用宿主委托时共享配置的不同任务、权限、工作区、请求和用量 |
| ORCH-01 | ORCH-02 | 两条路径的依赖、并行隔离、断连后等待和同一候选摘要 |
| ORCH-04 | HUM-05 | 同一执行者串行复用、权限收缩与上下文隔离，拒绝冲突写入、自审、自批和冒名 |
| REC-01 | REC-05 | 双客户端争领、重启、重放、原任务对账和迟到回执隔离 |
| AUTH-07 | AUTH-08 | 宿主凭据不外传，拒绝项目重定向和未授权委托 |
| BUD-01 | BUD-02 | 共享预算、独立核销、缺失费用保持未知 |
| DASH-02 | DASH-04 | 只读展示实际路径、等待、恢复与证据，直调写 API 被拒绝 |

记录摘要与事实核验可检测内容漂移、上下文错配和未满足的预期。离线读取本身无法证明材料来源或确认截图语义。独立核查原始来源、安装隔离和实际交互仍由获准操作者负责。单独运行的报告始终没有发布绑定。控制器使用独立的尝试标识和随机值，在 S3 调用同一套验证，并在发布前重新读取。通过报告不授权发布。

## 私有目录与命令

使用仓库外的规范绝对路径。STATE 和 EVIDENCE 分离，私有目录权限 0700，回执文件权限 0600，禁止链接。CANDIDATE.json 是控制器验证的候选身份，含仓库、版本、标签、提交、CI 工作流及运行和制品身份、六个文件的长度及 SHA-256、本次范围对应的 pre、post 和 deferred 列表。完整验收的 deferred 为空。有限预览须逐项匹配版本契约中的 limitedPreview，包含 11 项延期。发布后从原始发布回执补入正整数 releaseId 和 assetIds，另存为 PUBLISHED.json。assetIds 以六个文件名为键，以各自唯一的正整数制品 ID 为值。原候选不变。

```text
EVIDENCE/
  CANDIDATE.json
  source-ci-<runId>/
    run.json, artifact.json            GitHub 原始运行和制品回执
    source-artifact.zip                原始 CI 压缩包
    distribution/                     原 CI 六件套
  automated-card-v011/                仅有限预览，由采集器新建
  acceptance-v011/
    pre/<caseId>/                     每个主用例一个目录
    pre/<caseId>/r3/                  完整验收 8 组，有限预览 7 组
    post/distribution/                 匿名下载的六件套
    post/DEL-04/                       真实安装、Expert 与文档读回材料
  PUBLISHED.json
```

仅有限预览在 plan 前运行以下采集器。使用新的私有证据目录，先放入带 branch 的绑定文件、运行和制品回执、原始 ZIP 及本次 CI 六件套。证据目录和原件权限分别设为 0700 和 0600。PACKAGE_ROOT 指向本轮独立解包的原始 tar.gz 内的 package 目录。预留至少 300 秒等待卡片自然过期。

```sh
python3 -B test/e2e-v0/automated-card-v011.py \
  --candidate "$EVIDENCE/CANDIDATE.json" --evidence "$EVIDENCE" \
  --package-root "$PACKAGE_ROOT" --playwright "$PWD/node_modules/playwright/index.mjs"
```

原件保存在 `$EVIDENCE/automated-card-v011/`。四项各在 `$EVIDENCE/acceptance-v011/pre/<caseId>/` 保存 `native.json` 和 `audit.json`。文件名不证明原生宿主来源。失败或失效时保留原件，另建证据根目录。两种范围均须备齐各自的材料后再运行下列命令。

```sh
e2e=test/test-common/e2e/bin/e2e
"$e2e" version-status --version 0.11.0
"$e2e" --run-root "$STATE" plan attempt1 --version 0.11.0 --mode candidate \
  --binding "$EVIDENCE/CANDIDATE.json" --evidence-dir "$EVIDENCE"
"$e2e" --run-root "$STATE" preflight attempt1 --version 0.11.0
"$e2e" --run-root "$STATE" run attempt1 --version 0.11.0 --step
"$e2e" --run-root "$STATE" status attempt1 --version 0.11.0
"$e2e" --run-root "$STATE" resume attempt1 --version 0.11.0
"$e2e" --run-root "$STATE" report attempt1 --version 0.11.0
```

公开发布并完成独立读回后，保留原运行 ID 和全部发布前证据。每条发布后命令均传入 published 模式。首次核验 DEL-04 及每次复核通过回执时，执行器匿名核对公开仓库、标签、提交、非草稿 Preview、发布及制品 ID、下载链接，下载全部六个制品并比对长度及 SHA-256，再检查公开对象是否发生替换。仅有本地副本或网络不可用时无法完成核验。plan 本身只登记本地材料。若 DEL-04 未完成，状态为已发布、验收未完成。

```sh
"$e2e" --run-root "$STATE" plan attempt1 --version 0.11.0 --mode published \
  --binding "$EVIDENCE/PUBLISHED.json" --evidence-dir "$EVIDENCE"
"$e2e" --run-root "$STATE" run attempt1 --version 0.11.0 --mode published
"$e2e" --run-root "$STATE" report attempt1 --version 0.11.0 --mode published
```

plan 固定私有路径、全部输入摘要、工具和契约。preflight 检查材料清单与摘要。run 或 resume 逐项复核事实和回执。status 与 report 重读已通过的材料。控制器的 site 重入保留原尝试标识和随机值。若写入回执后、更新进度前中断，重新执行 site 时先复核原回执，再继续剩余用例。发布前 preflight 只读已有结果。无回执的意图或未完成的写入停在 BLOCKED，不重复外部操作。发布前保留失败记录，修复后使用新的运行 ID。DEL-04 禁止换号恢复。

### 安装完整性与 DEL-04 故障验证

独立核对归档、清单、实际安装和 Codex 加载副本中的 configuration、execution、recovery、correction、usage 五份 Markdown 指南，逐份比对摘要，解析入口及指南的本地链接和锚点。禁止按生成器清单推导预期。负例覆盖漏装 `correction.md`、删除指引、错链、越界、符号链接和摘要变化。

发布前匿名连通性检查不计入发布后验收。沙箱分别验证正常读回、匿名 GET 连接超时、断连、502、503、504、纯 GET 中断及并发恢复。同一操作含首轮跨重启最多三轮，逐轮保留记录，从身份核对重新开始，禁止拼接结果。验证次数耗尽、旧账本、权限失效、CI 过期、对象替换、摘要变化、清理或证据缺失、写入未明均阻断。恢复不得重复安装、Expert 交互、模型请求或任何写入。验证 DEL-04 未通过时不能同步主干。

## Evidence layout

The [product verifier](product_v011.py) interprets each scenario's native and audit fact maps. The [runner](../test-common/e2e/runner/acceptance_v011.py) checks the exact phase inventory and replays those verifiers against the frozen candidate. Use only the files named by the scenario. The common failure rule in the catalog applies to every case.

| File | Required fields beyond the shared envelope |
| --- | --- |
| native.json | schema runtime-v011-observation/v1, scenario origin and exact native facts |
| audit.json | schema runtime-v011-audit/v1, origin runtime-audit, independent audit facts, files and cleanup |
| developer.json or tester.json when listed | schema runtime-v011-provider/v3 for tool tasks, origin model-service, role, authentication, route, model, requestId, identityId and toolResultSha256. Include tokens for LLM-07, AUTH-02 and all R3 provider observations |
| developer-grant.json or tester-grant.json when listed | schema runtime-v011-api-key-grant/v2 for tool tasks, origin credential-store. Bind the authorization to the same role, authentication, route, model, requestId and identityId as the provider response |
| capture.png when listed | Redacted static PNG from the actual interaction, bound by its file digest |

### MODEL-RECEIPTS tool tasks

Apply the following rules to all provider roles except LLM-08. LLM-08 keeps its separate provider/v2 and api-key-grant/v1 records for the original failure and independently approved change. It requires the original response digests and the decision timeline. Never upgrade a historical record by relabeling it.

Each role file and its matching grant include `workspaceId`, `principalId`, `provider`, `requestedModel`, `taskId`, `attemptId`, `runtimeOperationId` and an ordered `exchanges` array. The envelope binds the whole series to the same role, identity and model. The header request ID identifies the first exchange. Use the actual worker operation ID inside the evidence and a distinct case operation ID for the outer envelope. Each task has a separate attempt. Set grant `maxCalls` to the reviewed exchange count, one or two. Both arrays must match this count exactly. The grant also carries the positive integer token cap `maxTokens`. Preserve the requested name independently of the observed model in `model`. The authorization event precedes dispatch. Join its operation, sequence and request digest to the response ID on readback. The service assigns that ID after dispatch. AUTH-01 and AUTH-06 require one authorized task and the actual number of authorized requests.

| Entry | Required fields and checks |
| --- | --- |
| Both arrays | Matching one-based integer `sequence`, unique `grantId` and `requestId`, bare hex `requestSha256`, `purpose`, `toolResultSha256` |
| First exchange | `purpose` is `tool`. The exchange's tool digest is null. The provider header retains the independently verified tool result digest |
| Optional second exchange | `purpose` is `tool-result`. Both records bind the same tool digest as the provider header. Both include the original `toolCallSha256` and the separate `returnedStatusSha256` of the normalized status sent to the model. Raw tool output and outbound status need not match |
| Grant only | `authorizedAt` in UTC, no earlier than the previous response. The first matches the grant's capture time. Each `remainingTokens` equals the cap less prior usage and must cover this exchange |
| Provider only | UTC `receivedAt` after or at authorization, distinct bare hex `responseSha256`, positive integer `tokens` and nonnegative integer or null `costMicros`. The last receipt time matches provider capture and precedes or coincides with observation |

The tool receipt's provider header includes `toolCallSha256` for the original tool call ID, `toolCompletedAt`, `toolExit` and `workerExit` equal to integer zero, and `state` equal to `SUBMITTED`. Check the successful tool operation after the first response and before any continuation authorization. Independently check the tool output against the worktree or execution proof. A submitted result alone does not establish acceptance.

Read the original authorization events, wire digests, tool output and settled budget independently. The role's `ExecutionDigest` is the bare canonical SHA-256 of the joined grant envelope under `grant`, the first service response digest under `firstResponse`, the second request digest or null under `continuation`, and the exact `toolCallSha256`, `toolCompletedAt`, `toolResultSha256`, `toolExit`, `workerExit` and `state` values from the execution evidence. Derive it from the original allocation and checked tool events before comparing the exported files.

Derive the audit fact named by the role plus `LedgerDigest` from the independently reconciled ledger, using the bare SHA-256 of canonical JSON with keys `workspaceId`, `projectId`, `instanceId`, `principalId`, `provider`, `requestedModel`, `bindingId`, `profileId`, `keyRefDigest`, `role`, `model`, `identityId`, `budgetId`, `taskId`, `attemptId`, `runtimeOperationId` and `exchanges` in provider format. A digest comparison checks consistency. It cannot establish the provenance of a self-reported ledger. Retain the original records for independent review.

For example, a tool request using 306 tokens and its result submission using 331 contribute 637 to the role. Keep both amounts under their own request IDs. Where a role token total is required, the provider header, native observation and audit must all match the sum. Missing token evidence blocks qualification. Keep unknown cost as null. LLM-07 and R3-BUD-01 require an observed missing cost. Reconcile uncertain outcomes before any further action. No automatic retry or increase in allowed calls follows from this format.

### Evidence identity and pairing

Each required R3 directory uses its own complete set of files. Use caseId R3- followed by the parent ID, such as R3-HOST-08. Each submission has its own operation and receipt IDs, observed host and instance, the same candidate pins, an independent audit and cleanup proof. The original audit covers only the parent files. Compute parentDigest as the bare SHA-256 of the canonical JSON map of original file names to sha256-prefixed digests, including audit.json and excluding the r3 directory. Use sorted keys, compact separators and UTF-8. Include it in child native facts and as parentProof in child audit facts. Freeze and recheck both inventories independently. Reusing a receipt, changing a binding or omitting an attachment prevents credit.

For R3-HOST-03 and R3-BUD-01 the API roles share a model, service binding, profile, identity, reference and budget. Each role retains a separate provider request, grant event and token count. R3-ORCH-01 requires a metered OpenCode developer request alongside actual host tasks. Host-only observations carry no model grant. The original LLM cases still require independent model identities.

The capture verifier checks chunk ordering, CRCs, the complete compressed image stream, row lengths and filter bytes, including Adam7 pass boundaries. Each file is limited to 32 MiB, 65,536 chunks, 16,384 pixels per dimension and 128 MiB of decompressed scanlines. Capture integrity alone cannot establish what was displayed or clicked.

Each JSON envelope includes schema, origin, receiptId, UTC capturedAt ending in Z, caseId, version, sourceCommit, artifactSha256, kind, hostId, instanceId and operationId. Use distinct receipt identities and one distinct operation per case. The observation, grant, provider and audit envelopes must agree on the case, candidate, kind, host, instance and operation. The audit must follow collection. Its files map binds every other file by name to a sha256-prefixed digest. Its cleanup object carries integer counts for pendingOperations, openResources and unownedDeletions. All three must be zero. Preserve intentionally retained failure evidence independently.

Provider and grant envelopes omit facts. Both require route api and authentication apiKey. Export the credential authorization event with executor opencode, credentialSource scopedReference, state ACTIVE, zero legacyImports and zero ambientCredentialUses. Include projectId, bindingId, profileId, keyRefDigest, budgetId and, for AUTH-01 and AUTH-03, owner. The keyRefDigest covers only the opaque reference ID. Never export a key, its hash or reusable authorization material. The grant must precede the corresponding service observation, which must precede or coincide with the audit. A previous provider schema is ineligible even if its route label is changed.

Supply exact observed values under facts. Literal expectations are type-sensitive, including zero, false and null. A leading @ refers to the named observation, candidate pin or instance ID. In EXEC-01 the version fact describes OpenCode and allowedVersion refers to that executable. The envelope version always identifies Runtime. The markers :id, :version, :positive, :sha, :model and :glm require an identifier, semantic version, positive integer, bare lowercase SHA-256, canonical model ID reported by the service or observed GLM model respectively. Supply the actual model ID without provider prefixes. Model comparisons ignore letter case. The compare list encodes strict relations including ordering, overlap and arithmetic. The providers list names the roles whose grant and response files are required. A provider receipt must identify a real tool result and a separate request. Status strings and model self-reports cannot satisfy these checks.

## R3 集成修订的私有材料

- 四个首项真实重叠时，保留同账本竞争被拒且零派发的观测。首项释放锁后，同一账本的另一作业必须在其余三个作业仍运行时真实失败。保留两次独立 CLI 调用、原始派发与结束、其他项目持续完成、重启和跨项目拒绝记录。第五账本、替换时钟及竞争拒绝不能代替故障。
- EQ-03 记录原始 README 变动和完整 Git 差异。私有场景目录保留原始字节 `base.manifest.json` 和 `generated.manifest.json`，权限 0600，单份上限 512 KiB。通过项目固定生成工具和独立读回校验全部派生变动，原始失败基线单独封存。项目声明的额外作业必须逐项核对，未选择或没有实际执行的项目不计通过。不得把私有文档原文或执行密钥放进发行文件。
- EQ-15 和 EQ-16 使用受保护的相同项目、授权主体和客户端请求编号，保存双客户端交叠窗口、同回执、重启重放、参数冲突、授权及保护变化的拒绝证据。未知请求仅核对原操作。EQ-18 以同一账本核对五个状态、实跑与复用计数、断流及隔离。浏览器不得提交账本路径或写入。
- DEL-02 与 DEL-04 各需 `links.json`。由 `documentation_links` 固定文档摘要、完整有序链接和身份，并记录不晚于原始回执的 UTC `capturedAt`、逐 URL 的 `anonymousGET`。每次匿名 GET 必须记录成功状态、退出码、非空字节数、响应 SHA-256 及片段是否存在。发布前仅将明确标识的本次发布后标签目标留到发布后验证，发行列表、可用版本和外部来源仍需实测。发布后另以匿名 GET 读取固定仓库精确标签页面、相同标签下八份双语文档及六份制品，核对下载内容和链接，拒绝超时或版本漂移。

### STREAM-01 within LLM-01

Check the original stream at the Worker boundary. A first tool delta must
identify its call. Empty continuation IDs and a null argument terminator
must leave that call unchanged. Reject conflicting or unidentified fragments
before tool execution. The regression fixture qualifies the parser only.
LLM-01 still requires two actual role receipts from the same candidate.

### UI-02-SOURCE local regression

Exercise the embedded card with the service response that omits the request
offset. Confirm that the incomplete draft reaches validation, the missing
branch is reported and the corrected source reads back. Include a UTF-8
character across pages and verify that a bad offset, truncated source or
digest mismatch leaves the editor intact. Keep these local results separate
from UI-02 and UI-10 Desktop evidence. Preserve the original candidate and
collect fresh evidence for the repaired package.

### UI-08-REJECT 拒绝发布

使用同一安装候选、独立的单项目单实例演练服务和原始 Playwright 卡片。合成前置条件只用于演练。
记录确认前的项目修订号，明确驳回一次，读回原回执，刷新并原样重放旧卡。
等待服务自行观察原请求。仅允许增加一次决定写入和一次终态观察，旧卡必须返回 `CARD_STALE`。
不派发、不自动重试、不改候选。结果未明时保留原账本，按原请求核对，不能删除或拼接证据。

按[场景清单](cases/product/lifecycle-v011.json)保留四份文件。用服务 ID 作为 `hostId`。
`native.json` 的 `requestId` 取确认写入 ID，`stageRequestId` 取原材料里的阶段请求 ID。
`audit.json` 的 `afterRevision` 取重放和终态后的项目修订号，`observationRef` 取独立读回的不可变
阶段观察摘要，`ledgerDigest` 取以下账本投影的规范 JSON 摘要。事实表使用无前缀摘要。
保留原始私有记录供复查，禁止导出签名卡片、凭据、服务数据库及游标密钥。

`rejection.json` 使用 `runtime-ui08-rejection/v1`，`subject` 与 `card.json` 一致。
从独立读回与关停后的完整账本提取下列字段。保留原生摘要前缀和类型。

| 字段 | 取证要求 |
| --- | --- |
| rpc | confirm、read、replay 分别取确认、读回和旧卡响应正文里的 requestId。核验器复算三次 MCP 响应摘要，并比对两次提交的请求摘要 |
| receipt、observedReceipt | 完整保留 lifecycle.authority.record 和 lifecycle.stage.observed 原始回执。前者必须是 REJECTED 且未派发 |
| decision | 取当前发布决定的 workspaceId、projectId、ref、kind、choice、principalId、reviewDigest。subject 仅保留 instanceId、candidateDigest、releaseMaterialDigest、expiresAt |
| instanceRelease、revocation | 取 instance-release 的 authorityRef 对象及决定检查返回的 revocation。必须指向原决定且无撤销 |
| material | 取原材料的 workspaceId、projectId、instanceId、stageRequestId、candidateDigest、digest、releaseAuthorized |
| progress | 原请求的完整 stage-progress。终态为 FAILED，原因是 RELEASE_REJECTED，回执引用绑定决定和材料。核对原始 stage-observation 与独立观察回执 |
| instance | 取 id、candidateDigest、requestIds 及 stages。release-decision 保留除 requestedAt 外的阶段字段。publication 保留 attempts、status、requestId，核对尚未发起 |
| ledger | 取下述全部六项，空集合也要来自完整查询。缺行、不同项目或未结清均阻断 |

在 `ledger` 中记录所有发布决定引用数组 `releaseDecisions`。以原阶段请求 ID 为键，
分别从 `stage-request`、`stage-progress`、`stage-execution-intent` 提取 stageId、
包含 phase 和 terminal 的对象、state，保留这三个原始种类名。逐项比对实例请求清单，
统计非终态进度及 QUEUED、CLAIMED 意图。分别从 `audit` 和 `receipts` 按原修订号从 1
起连续导出每行的三元数组 `[principalId, requestId, receiptDigest]`，后者独立复算完整回执的
规范 JSON SHA-256，均不带前缀。核对每行和最终修订号。清理三项仍须全部为整数零，
任何汇总都不能替代原始观测。关闭浏览器和服务，撤销临时访问，保留失败证据。

### UI-10-DRAFT 桌面取证

按[替代 ADR](../../docs/architecture/runtime-v011-host-independence.md#ui-10-draft-replacement-adr)
与[场景清单](cases/product/lifecycle-v011.json)在一次真实 Mac Codex Desktop 会话中完成两组操作。
固定候选、项目、原始活动修订和起始 YAML，事前独立审阅与初值不同的目标分支。
分别保留两组原始操作、独立回执和各通道输入输出字节。核对宿主调用、内嵌卡片和脱敏
`capture.png`，从原始材料独立重算，不能仅比较填报值。

| 组别 | 原始输入与操作 | 复核要求 |
| --- | --- | --- |
| 合法定义 | 从起始定义分别进行图形编辑与真实自然语言编辑，导出 YAML 并重解析 | 用候选原生编译器分别核对三份结果。原始观测的 `graph`、`natural`、`yaml` 和审计的 `effective` 均须等于独立目标的有效语义摘要 |
| 未知字段 | 在起始定义上只增加未知键和非空嵌套值，重复全部通道 | 每份完整解析对象只允许 `config.implementation.defaultBranch` 变为目标值。重算完整草稿及原位置未知子树的摘要，核对 `unknownBefore`、`unknownAfter` 和审计的 `preserved` |

未知字段组每份结果都须由服务返回 `UNKNOWN_FIELD`、`effective = null` 和 `ready = false`。
在另行授权的拒绝验证中核对原服务启用阻断回执和未变的活动修订。仅凭按钮不可用或权限不足不能证明此项。
漏通道、原文未改、未知键丢失或移位、值变化、额外改动、跨组混用、空值散列、错误拒因、
活动修订漂移、跨候选拼接或证据重放均阻断。旧记录按原契约封存。两组都通过才计 UI-10 一项。

#### 复核材料与来源

使用锁定的 Node、依赖和本轮源码的干净构建。Python 校验器把原文经标准输入交给本地编译器，重新解析并核对完整对象、未知子树、目标语义和拒绝回执。文件按 [UI-10](cases/product/lifecycle-v011.json) 清单提交。两组分别用 `valid` 和 `unknown` 作文件名前缀，每组提供 `initial`、`graph`、`natural` 和 `yaml` 四份 UTF-8 原文。导出通道以图形编辑后的内容为输入。单份 YAML 最多 262144 字节，保留原始换行符。

- `roundtrip.json` 采用 `runtime-ui10-roundtrip/v1`。共享的 `subject` 绑定原生观测的候选、宿主、实例和操作。按 [复核器](product_v011.py) 记录项目、目标分支、未知键、启用前后的活动修订及六条通道记录。审核方从事前确认的项目、分支、键、活动修订和两份初始原文摘要独立重算 `reviewedPlan`。
- 每条通道记录保留真实宿主事件 ID、输入与输出的字节摘要、草稿摘要、编译结果及对应验证回执。核对宿主日志中的原始动作和时间。自然语言通道必须能追溯原始用户指令、Expert 的编辑及实际回读。展示截图或合成输入不能代替宿主证据。
- 未知字段组每个输出均须附上 `lifecycle.definition.save-and-activate` 的原始阻断回执，输入的 `validationDigest` 为 null。审核方从独立服务审计中读取 `receipt_digest`，分别登记 `graphReceipt`、`naturalReceipt` 和 `yamlReceipt`。各事件和回执 ID 全局去重，三次写入修订必须互异。真实操作需要另行获得针对该隔离环境的授权。


## PROJECT-MEMORY-01

保留原 89 个发布前主项。MEM-01 至 MEM-10 和 RET-05 至 RET-18 全部首次实跑，具体步骤及原始证据见[机器清单](cases/product/lifecycle-v011.json)。MEM-03、RET-11 实测，其余新增项为隔离集成和故障验证。L0 工程检查单列。保持 8 个独立配对和发布后 DEL-04。
完整验收在真实 Desktop 执行 UI-01、02、09、10、11。01、02、10 保留截图，09、11 保存 host.json 的原生宿主事件。UI-03 至 08 和 12 用原包卡片及真实 HTTP MCP 自动联测，保存 card.json、服务回执和独立审计。保留 UI-03 连接及脱敏校验和 UI-12 迁移及恢复。模拟 DOM 不产生资格。AUTH-05 受控中断必须证明原请求成功、仅一次结算及零重发。LLM-08 原任务须有确定的失败结算，结果不明停止切换。

## PROFILE-CHECK-01

UI-03 以安装后的原包卡片完成。默认免费查询必须使用已知免费的单模型接口，失败后不得自动发消息。另选 `PAID_ECHO`，核对模型、供应商、一次性授权和可能计费提示，先预览再确认。用真实供应商的一次回显核验请求、响应摘要、模型和用量，再单独确认保存。用 `profile-check.json`、`echo.json`、`card.json`、服务与独立审计记录相互核对。严禁导出密钥、消息原文或未脱敏报文。缺失费用记为未知。未决或超时只查原请求，不重复发送。免费查询、合成回放及旧原包回执均不能替代本项实测。

AUTH-06 在同一隔离项目中核对同一用户与研发角色。先验证旧引用 A 有效，停派并核实无在途任务。仅撤销项目授权 A，保留原模型，直接核实原绑定被拒和零发送，再登记不同凭据 B。独立验证新绑定后由真实 OpenCode 执行一个新的合成任务。保存 `rotation.json` 及原开发任务与许可回执，分别验证跨项目、跨用户、同值别名、旧请求重放和重启后的阻断。不得修改日常配置、撤销供应商后台密钥或用切换模型替代撤销证据。

## PROFILE-ECHO-02

仅智谱 Coding 接口的 GLM-4.7 连接测试短消息关闭思考。正常任务的设置保持不变。 UI-03 实测由独立观察方现场核对原包请求的完整终点、模型身份和实际字节。对[指定路由](../../docs/architecture/runtime-v011-profile-check.md)核对 `thinking.type=disabled`，其他路由保持原请求。只留脱敏结果和摘要，并与持久化摘要比对。摘要本身无法证明具体字段值。不得由测试驱动注入参数。截断或错答仍应拒绝，禁止自动重发。独立对照不计入正式验收。
