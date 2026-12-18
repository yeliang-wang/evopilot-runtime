# Runtime v0.11.0 Preview 验收

本版本沿用[单一 v0 套件](README.md)的入口与 Python 运行记录。按[版本契约](versions/0.11.0-contract.json)核对[验收定义](../../governance/acceptance-v011.json)、[场景](cases/product/lifecycle-v011.json)、[阶段](profiles/acceptance-v011.json)与 v0.10 历史输入摘要。v0.10 的三项延期保持原记录。开发回归、源码 CI、工程自检和真实私有 R12 单列，均不计入版本 E2E。

| 模式 | 计数 | 进入条件 |
| --- | ---: | --- |
| candidate | 87 | 专用项目、隔离环境、同一提交的原始 CI 制品和发布前回执 |
| published | 1 | 同一运行的 87 项通过，公开发布对象和匿名下载件已独立核验，再运行 DEL-04 |

## 执行边界

这是私有证据复核入口。按场景的 setup 和 steps 在获准的真实环境采集原始回执，执行 cleanup 后再运行 Python 核验。发布前核验器只读私有材料。DEL-04 还会以匿名 GET 请求实时访问固定 GitHub 仓库及受限下载地址。两种模式均不会启动 OpenCode、登录、调用模型、发布、安装、采集屏幕或切换日常配置。缺失实际执行材料时不能通过验收。只有标注 fault 的场景可按所列方式注入故障。static 仅核验静态材料。live 要求真实操作，包含实际断连、当前 Mac 上的 Desktop 交互、无 Codex 主机及两个不同模型的真实 API Key 调用。侧栏或纯文本不能代替内嵌卡片。录入前脱敏，禁止密钥、登录材料及受限项目内容进入验收包。

模型访问只允许 OpenCode 使用显式授权的 API Key 引用。禁用订阅、OAuth、会话、匿名模型、凭据自动发现、借用宿主登录、旧授权迁移以及认证和费用回退。引用缺失、过期或撤销时暂停相关任务。Codex Desktop 仍承担 Expert 交互、卡片和重连验证。DEL-04 的匿名 GitHub 读取仅适用于制品核验。

LLM-01、LLM-03 和 LLM-07 分别核对真实连接、同一实例中的研发与测试协作、分角色用量和预算。两次调用须有不同的真实模型 ID、服务绑定、Profile、API 身份、凭据引用、预算和请求。角色名称或调用别名不能证明模型不同。AUTH-02 还会回读 AUTH-01，核对第二个身份及预算独立性，并验证未授权派发次数为零。AUTH-03 验证重启和过期后阻断，AUTH-06 验证轮换、吊销及项目与用户隔离。HOST-03 保留无 Codex 主机通过 OpenCode 和 API Key 调用真实 GLM 的要求。

记录摘要与事实核验可检测内容漂移、上下文错配和未满足的预期。离线读取本身无法证明材料来源或确认截图语义。独立核查原始来源、安装隔离和实际交互仍由获准操作者负责。单独运行的报告始终没有发布绑定。控制器使用独立的尝试标识和随机值，在 S3 调用同一套验证，并在发布前重新读取。通过报告不授权发布。

## 私有目录与命令

使用仓库外的规范绝对路径。STATE 和 EVIDENCE 分离，私有目录权限 0700，回执文件权限 0600，禁止链接。CANDIDATE.json 是控制器验证的候选身份，含仓库、版本、标签、提交、CI 工作流及运行和制品身份、六个文件的长度及 SHA-256、完整 pre 和 post 列表以及空 deferred。发布后从原始发布回执补入正整数 releaseId 和 assetIds，另存为 PUBLISHED.json。assetIds 以六个文件名为键，以各自唯一的正整数制品 ID 为值。原候选不变。

```text
EVIDENCE/
  CANDIDATE.json
  source-ci-<runId>/distribution/       原 CI 六件套
  acceptance-v011/
    pre/<caseId>/                     每个场景一个目录
    post/distribution/                 匿名下载的六件套
    post/DEL-04/                       真实安装、Expert 与文档读回材料
  PUBLISHED.json
```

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

plan 固定私有路径、全部输入摘要、工具和契约。preflight 检查材料清单与摘要。run 或 resume 逐项复核事实和回执。status 与 report 重读已通过的材料。控制器的 site 重入保留原尝试标识和随机值。若写入回执后、更新进度前中断，重新执行 site 时先复核原回执，再继续剩余用例。发布前 preflight 只读已有结果。无回执的意图或未完成的写入停在 BLOCKED，不重复外部操作。保留失败记录，修复后使用新的运行 ID。

## Evidence layout

The [product verifier](product_v011.py) interprets each scenario's native and audit fact maps. The [runner](../test-common/e2e/runner/acceptance_v011.py) checks the exact phase inventory and replays those verifiers against the frozen candidate. Use only the files named by the scenario. The common failure rule in the catalog applies to every case.

| File | Required fields beyond the shared envelope |
| --- | --- |
| native.json | schema runtime-v011-observation/v1, scenario origin and exact native facts |
| audit.json | schema runtime-v011-audit/v1, origin runtime-audit, independent audit facts, files and cleanup |
| developer.json or tester.json when listed | schema runtime-v011-provider/v2, origin model-service, role, authentication, route, model, requestId, identityId and toolResultSha256. Include tokens for LLM-07 and AUTH-02 |
| developer-grant.json or tester-grant.json when listed | schema runtime-v011-api-key-grant/v1, origin credential-store. Bind the authorization to the same role, authentication, route, model, requestId and identityId as the provider response |
| capture.png when listed | Redacted static PNG from the actual interaction, bound by its file digest |

The capture verifier checks chunk ordering, CRCs, the complete compressed image stream, row lengths and filter bytes, including Adam7 pass boundaries. Each file is limited to 32 MiB, 65,536 chunks, 16,384 pixels per dimension and 128 MiB of decompressed scanlines. Capture integrity alone cannot establish what was displayed or clicked.

Each JSON envelope includes schema, origin, receiptId, UTC capturedAt ending in Z, caseId, version, sourceCommit, artifactSha256, kind, hostId, instanceId and operationId. Use distinct receipt identities and one distinct operation per case. The observation, grant, provider and audit envelopes must agree on the case, candidate, kind, host, instance and operation. The audit must follow collection. Its files map binds every other file by name to a sha256-prefixed digest. Its cleanup object carries integer counts for pendingOperations, openResources and unownedDeletions. All three must be zero. Preserve intentionally retained failure evidence independently.

Provider and grant envelopes omit facts. Both require route api and authentication apiKey. Export the credential authorization event with executor opencode, credentialSource scopedReference, state ACTIVE, zero legacyImports and zero ambientCredentialUses. Include projectId, bindingId, profileId, keyRefDigest, budgetId and, for AUTH-01 and AUTH-03, owner. The keyRefDigest covers only the opaque reference ID. Never export a key, its hash or reusable authorization material. The grant must precede the corresponding service observation, which must precede or coincide with the audit. A previous provider schema is ineligible even if its route label is changed.

Supply exact observed values under facts. Literal expectations are type-sensitive, including zero, false and null. A leading @ refers to the named observation, candidate pin or instance ID. In EXEC-01 the version fact describes OpenCode and allowedVersion refers to that executable. The envelope version always identifies Runtime. The markers :id, :version, :positive, :sha, :model and :glm require an identifier, semantic version, positive integer, bare lowercase SHA-256, canonical model ID reported by the service or observed GLM model respectively. Supply the actual model ID without provider prefixes. Model comparisons ignore letter case. The compare list encodes strict relations including ordering, overlap and arithmetic. The providers list names the roles whose grant and response files are required. A provider receipt must identify a real tool result and a separate request. Status strings and model self-reports cannot satisfy these checks.
