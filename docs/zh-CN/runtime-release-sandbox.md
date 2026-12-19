# RS1 · Runtime 发布沙箱

[English](../architecture/runtime-release-sandbox.md) | 简体中文

## v0.11.0 Preview 候选验收

按 [R3 沙箱方案](../../governance/release/roadmap-v011.json)和 [v0.11 操作说明](../../test/e2e-v0/README-v011.md)执行。保留原始 CI ZIP、对应制品及干净的候选提交。发布前验证 88 项，保留原有 8 个 R3 子场景，另要求 [PIPE-01](runtime-v011-project-pipeline.md) 内部 18 项检查全部通过。加上发布后的 DEL-04 共 89 个主项。缺真实候选、公共接口、可运行适配器或独立核实的证据时阻断 S3。项目回读不能抵扣 DEL-04。历史回执独立保留，按当前工具摘要重新核验 R12 资格。真实私有 R12 单独留证。发布须对审阅过的准确候选另行决定。

对已运行的隔离安装，使用 `node test/acceptance/v011/real-journey.mjs EVIDENCE INSTALL_ROOT [ORIGINAL_RESPONSE]` 核对身份，可附原始响应。发布后使用 `node test/acceptance/v011/release-readback.mjs EVIDENCE NEW_PRIVATE_OUTPUT` 匿名读回。参数使用私有目录下的绝对路径。两个工具只采集证据。DEL-04 仍需全新安装、真实 Expert 交互与双语文档核对。

## 已发布的 v0.10.0 基线

[已发布的 v0.10.0 Preview](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.10.0) 在模拟 Expert 范围内通过发布前 18 项检查，以及发布后的匿名公开读回和全新隔离安装后的模拟 Expert 验收 2 项检查。登录态 Desktop、真实模型回合与真实 Slack 验收暂缓。[版本契约](../../governance/release/versions/0.10.0.json)固定源码提交 `d5882b8`、原始 CI 运行和六个制品。标签和制品保持不可变。沙箱仅在 `main` 源码中提供，标签、安装包和发布归档均不含该工具。

## 每个版本的规划与验收

每次制定方案或推进演进，都按[工程路线图](../../governance/release/roadmap.json)的顺序执行。先更新沙箱及其获批范围，再在同一套 [v0 验收套件](../../test/e2e-v0/README.md)中补齐版本契约和用例变更。沙箱自检通过后才能开始产品实现。依次完成本地验证、源码 CI 和针对同一候选包的 S3 验收。正式发布前须取得独立发布决定，并通过与当前工具摘要匹配的真实私有 R12 演练。发布后匿名读回公开制品，执行全新隔离安装并核对双语文档。

`python3 -B tools/release/controller/index.py e2e` 和 `test/test-common/e2e/bin/e2e` 共用同一个 Python 执行器。`test/regression` 保留开发测试，`test/ci` 保留工程检查。复核旧候选包时，在隔离检出目录中使用其绑定提交的目录结构。详见[测试根目录迁移决策](../architecture/runtime-test-root.md)。v0.9 仅作历史记录。v0.10.0 各模式的必检项逐级累加。

| 模式 | 必检项数 | 范围 |
| --- | ---: | --- |
| `offline` | 16 | 14 项回归与 2 项 Dashboard 检查 |
| `candidate` | 18 | S3 要求前 16 项、模拟 Expert 和文档与 CI 检查全部通过 |
| `published` | 20 | 对已发布版本进行只读复核，另含匿名公开读回和全新隔离安装 |

三项暂缓验收均不计入上述总数。复核既有发布不会授予新的发布、主干更新或日常安装权限。

## 从完整克隆执行本地检查

在支持 POSIX 文件锁的环境准备 Git、Python 3.9+ 标准库和 Node 24.14.0，Node 用于校验证据。在仓库外的可写目录中开始，保留完整历史供门禁检查祖先关系。每步成功后再执行下一步。示例在克隆目录旁新建权限为 0700 的私有父目录。每次检查都要指定尚不存在的子目录，使用规范化的绝对路径。以下命令无需线上写入。

```sh
git clone --branch main https://github.com/yeliang-wang/evopilot-runtime.git
cd evopilot-runtime
umask 077
PRIVATE_PARENT=$(mktemp -d "$(pwd -P)/../runtime-rs1.XXXXXXXX")
PRIVATE_PARENT=$(cd "$PRIVATE_PARENT" && pwd -P)
NEW_ABSOLUTE_DIR="$PRIVATE_PARENT/checks"
python3 -B tools/release/controller/index.py gate
python3 -B tools/release/controller/index.py parity
python3 -B tools/release/controller/index.py checks --state-dir "$NEW_ABSOLUTE_DIR"
python3 -B tools/release/controller/index.py readiness --state-dir "$NEW_ABSOLUTE_DIR"
```

实现前用 `readiness` 复查同一目录中的工具摘要和自检日志。发布运行在 S2 后独立绑定 S3 尝试，不能复用单独执行的报告。只有只读回归或文档命令已确认退出失败时，才能用原状态目录和原运行 ID 执行 `retry-site`。该操作只登记下一次尝试，后续用 `resume` 继续。结果不明或清理未证实时必须停止核对。

`gate` 检查 [Target](../../governance/release/target.json)、文件范围和摘要。`parity` 检查本地固定摘要。如需与上游固定的 Git 对象逐字节对比，再加 `--upstream "$DATARIG_SOURCE"`。`checks` 在新目录写入日志和 `result.json`。保留失败记录。本地通过不能取得线上演练资格或发布授权。

## 架构与复用边界

`tools/release/common/sources.json` 记录采用 Apache-2.0 许可的 DataRig 提交 ca7f8e3be2ae81e24180228a697601cbc52456da。存储、源码树、心跳和恢复规则完整复制，编排与 CI 使用固定源码片段。宿主提供阶段表、检查清单和身份，控制器负责平台适配、产品校验和配置。共享模块保留上游命名，宿主变更放在控制器内。运行无需 DataRig 工作区。

## 查看已有运行

将 `STATE` 和 `RUN_ID` 设为原私有状态目录和运行标识。新克隆不含私有记录，本地检查目录不能替代原状态目录。

```sh
controller=tools/release/controller/index.py
python3 -B "$controller" status --state-dir "$STATE" --run-id "$RUN_ID"
python3 -B "$controller" verify --state-dir "$STATE" --run-id "$RUN_ID"
```

`status` 读取日志快照。已关闭表示当时的交付结果，不会重新安装或查询 GitHub 当前状态。`verify` 需要原工具摘要、原候选源码、私有证据、Node 24.14.0 产品校验程序和已认证的 GitHub CLI，重新检查原 CI 与保护配置。原 CI 制品过期后，即使交付已关闭，复核仍可能受阻。请保留原回执，禁止重跑 `release.yml`、重建或替换同一身份下的制品。退出码 2 表示阻塞，3 表示等待外部条件。

## 恢复与授权

仅在另行授权的运行中，通过 `plan` 的 `--candidate` 和 `--evidence` 绑定独立干净的候选源码与已评审证据。`start` 还需 `--state-dir` 和 `--run-id`。在工具仓库外使用规范化绝对路径，状态目录与两份输入分离。将冻结计划、SQLite 日志、初始化标记、锁和检查日志一起保留。先核对结果不明的操作，再用原状态和标识执行 `resume`。从日志恢复写入中断的 JSON 镜像，禁止旧副本覆盖日志或迁移日常数据。工具变化需重新评审。

[工程检查清单](../../governance/release/acceptance.json)与产品验收分别记录。R11 仅约束控制器内部，其他写入者可绕过，不修改分支、标签或环境规则。真实 R12 需独立授权。在 `--state-dir`（0700）中放置仅属主可读写的 `rehearsal-binding.json`（0600），仅含 `repository`、`repositoryId`、`source` 三个字段。规范化 JSON 的 SHA-256 必须匹配 R12 的 `bindingDigest`。私有值不得进入源码。

`rehearse` 在固定私有测试仓库写入唯一的模拟发布。同一账号在独立进程执行 `reconcile`，认证读回、验证下载并仅删除匹配的发布和标签。确认制品已移除且主分支未变。下载失败时可用 `cleanup-rehearsal` 清理已核实归属的对象，清理不授予资格。身份变化时停止，禁止删除未知对象。模拟结果不能通过真实 R12，演练回执仅适用于对应工具摘要。

v0.10 发布适配器校验六个原始制品，核对标签、草稿和上传结果，再匿名公开读回。宿主在独立安装中运行固定的 `real-journey.mjs --post`，返回原始证据与单独观察到的清理结果。丢失回执时先核对再重试。产品发布与主分支同步分别授权。只有前述检查成功后，才可按授权原子更新主分支并核实双语文档。遇到缺失回执的公开对象，保留标签，退回只读检查，停止日常安装。

## 接入发布宿主

公共宿主实现位于 `tools/release/controller/host.py`。启动程序留在仓库外的私有目录。下面展示已独立审阅运行的接入方式，本地自检不需要这些私有配置。

```python
# 从已审阅的 tools/release/controller 目录导入。
import index as controller
from host import Binding, FreshInstall, ReleaseHost

pins = Binding(run_id, github_actor_id, reviewed_plan_digest, verified_rehearsal_digest)
fresh = FreshInstall(new_private_path, node=node_path, codex=codex_path,
                     observe_cleanup=observe_processes_directories_and_leases)
host = ReleaseHost(pins, transport, native_ticket=verify_original_decision,
                   authorize=permit_exact_operation, fresh=fresh)
result = controller.execute("resume", state_directory, run_id, host=host)
```

路径使用规范化的绝对 `Path`，设置 `umask 077`。绑定经审批计划的 `common.store.canonical_sha` 和真实演练的 `journalDigest`。私有验证程序接收绑定与审阅摘要，每次核对原始授权，返回 `scripts/release-gate-v010.mjs` 中 `verifyV010ReleaseDecision` 签发的有效票据。授权程序检查每次操作的精确范围与参数，主干更新需要单独授权。通过内存提供已认证的 GitHub 连接。标准连接在原子更新主干前要求 GitHub 已有经审阅的文档提交，禁止强推。

清理观察程序应实际核查隔离进程树、目录与租约，分别返回 `processes`、`directories`、`leases` 中的剩余项。结果不明确时停止，恢复时沿用同一尝试目录。身份绑定、凭据、票据和日志保留在私有环境。
