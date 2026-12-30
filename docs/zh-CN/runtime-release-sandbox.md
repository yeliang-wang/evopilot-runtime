# RS1 · Runtime 发布沙箱

[English](../architecture/runtime-release-sandbox.md) | 简体中文

## v0.11.0 Preview 候选验收

**LIMITED-PREVIEW-01** 仅适用于 v0.11.0 的 GitHub 有限预览（prerelease）。发布前须完成 102 个主项和 7 组 R3 配对。完整验收仍要求 113 个主项和 8 组配对。两条路径都须对确切候选单独作出发布决定，并在发布后完成 DEL-04。

[AUTOMATED-CARD-01](../architecture/runtime-v011-automated-card.md) 仅适用于有限预览。UI-01、UI-02、UI-09、UI-11 须使用本次 CI 原包，在隔离 Chromium 中通过真实 HTTP MCP 自动验收。Codex Desktop 原生显示、点击回调、断连行为和人工交互仍未验证。UI-10 继续延期。完整验收的五项均须提供原生 Desktop 证据。S3 逐请求核对服务审计与独立 SQLite 回执。混用证据、模拟响应或未核实清理结果时阻断。

使用新一轮源码 CI 的六份原始文件、匹配的真实私有 R12 证据、当前 SELF-01 和新账本，逐项重新核验。保留原失败和结果未明的记录，禁止重放或转记成绩。

按 [R3 沙箱方案](../../governance/release/roadmap-v011.json)和 [v0.11 操作说明](../../test/e2e-v0/README-v011.md)执行。保留原始 CI ZIP、对应制品及干净的候选提交。两条路径都要求 SELF-01 和 [PIPE-01](runtime-v011-project-pipeline.md) 内部 18 项检查全部通过。缺真实候选、公共接口、可运行适配器或独立核实的证据时阻断 S3。项目回读不能抵扣 DEL-04。历史回执独立保留，按当前工具摘要重新核验 R12 资格。真实私有 R12 单独留证。发布须对审阅过的准确候选另行决定。

实施前先通过沙箱自检。逐项保留脱敏观测及摘要，在项目侧复现并补负例。资源分组、选测和配对从项目契约载入。SELF-01 的 CI、独立审阅与晋级均在候选作业之外。S3 和首次公开写入前须独立读回真实准备作业、实际效果、清理及首条生产登记。作业内不得等待自身验收或发布。保留 CI 原包，在 DEL-04 复核登记连续性。

发布宿主用 `node test/acceptance/v011/real-journey.mjs EVIDENCE INSTALL_ROOT --production-monitor` 检查正式登记的服务。先核对 launchd、安装文件及服务身份，再将只读 MCP 项目监控与账本比对。匿名探测结束后、允许写入前再次核验。服务停止、权限失效或登记改变时阻止晋级。更换候选须显式批准新的服务 ID，并保留注册域的原身份和首条序号。

对已运行的隔离安装，使用 `node test/acceptance/v011/real-journey.mjs EVIDENCE INSTALL_ROOT [ORIGINAL_RESPONSE]` 核对身份，可附原始响应。发布后使用 `node test/acceptance/v011/release-readback.mjs EVIDENCE NEW_PRIVATE_OUTPUT` 匿名读回。参数使用私有目录下的绝对路径。两个工具只采集证据。DEL-04 仍需全新安装、真实 Expert 交互与双语文档核对。

公开写入前单独检查匿名访问稳定性，失败即停，不计入 DEL-04。分别核对隔离安装及 Codex 加载副本中含 `correction.md` 在内的五份 Expert 指南与受审包一致。

仅 DEL-04 匿名 GET 连接超时、断连、502、503、504 或可证实纯 GET 阶段中断时，保留账本并按原操作编号恢复。跨进程合计最多三轮。每轮从头复核资格、原 S3、CI、工具、执行版本、决定、安装、冻结证据、公开发布及六个附件，逐次留证。身份或内容漂移、缺清理、结果不明或次数耗尽即停。禁止重做写入、安装、Expert 交互或模型请求。DEL-04 通过且另行核实授权后才能同步主干。

## 每版复盘与断点处理

一次候选演练中，源码 CI 约 18 分钟就完成了核对。后来主机合盖约七小时，期间只有短暂后台唤醒。两段时间分开统计。另有 60 个主项获得单项记录，其中两项缺配对子场景，因此覆盖上限是 58/88。沙箱按以下顺序处理这类情况。

1. **准备资源。** 每版先用该版契约更新沙箱和 `preparationGroups`，再做产品修改。运行 `checks` 后查看 `readiness` 返回的 `preparation.byResource`。优先确认真机交互、模型身份与预算、独立主机绑定和具体人工决定各自的条件。没有观测时列出全部主项。分组只说明优先协调的依赖，`other` 仍须验收。可并行完成不依赖缺失条件的检查。沙箱不登录、探测密钥或请求模型。
2. **提前查交付缺陷。** 在消耗真实验收资源前，核对发行包、隔离安装和宿主加载副本，检查链接及匿名读取路径。曾有安装器只复制五份指南中的四份，归档正确仍无法保证安装完整。提前探测不代替发布前复查和发布后验收。
3. **记录断点。** 分开记录最后进展、外部运行状态和主机电源事件。长任务用可持续在线的受控主机。休眠期间本机无法持续执行，远端 CI 可能继续。恢复时按原仓库、提交、运行 ID 和尝试编号只读查询，再核对制品身份和时效。没有外部证据时将空档原因标为未知。任何写入结果或模型费用不明时，先对账，禁止重发。
4. **只重做必要工作。** 同一候选由操作方调用沙箱的 `review_checkpoint` 核对已审索引及其独立保存的摘要，按当前契约重算缺项，包括配对关系。汇总值不作为输入。仅在原授权和证据仍有效时继续。候选变化后另建索引，工具变化后重新确认 R12 资格。保留失败和旧账本。诊断不产生验收、发布或重试权限。
5. **回归后再复用。** 后续版本沿用诊断逻辑并按新契约维护分组与配对。用该版本的离线测试重演断连、身份漂移、缺少子项、过期、未知写入和误放行。不得复制旧版本通过数或私有观测。

在完整源码根目录执行以下离线回归。历史候选使用对应提交。

```sh
python3 -B test/ci/release-sandbox-v011.test.py
python3 -B test/ci/release-acceptance-v011.test.py
```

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

## 证据选择与回执

用 `python3 -B tools/release/controller/index.py e2e select --version 0.11.0 --binding "$BINDING" --evidence-dir "$EVIDENCE"` 只读检查原包与选测。15 项低风险历史材料仍需逐项复查，无可信来源时全量执行。报告分列实际执行、经复核继承和总覆盖。新增 24 项首次必须实跑。DEL-04 还要求从已下载包跨会话回查报告。原始分母和独立配对均保留。

本地 `node test/regression/runtime-v011-m11.test.mjs --card-smoke` 用 Chromium 和本机 MCP 检查组件。正式浏览器用例使用 `--card-plan` 和受保护的隔离计划。完整验收保留五个 Desktop 卡片场景、七个原包浏览器场景和三个指定截图。模拟连接或合成迁移不计入真实证据。

### UI-08

将原始驳回回执和独立终态记录逐项关联到阶段、候选、决定及材料。检查完整项目账本，核对未结束请求、已排队或已领取的意图以及未配对回执。存在无法解释的修订或发布尝试时阻断。汇总填零不能证明清理成功。详见[驳回决策记录](../architecture/runtime-v011-release-rejection.md)。

### PROFILE-CHECK-01

UI-03 要把单次真实回显与独立授权、卡片预览、供应商观测、用量账本及保存回执逐一对应。AUTH-06 要先核实旧授权被拒，再验证新登记。保留供应商密钥，重启后旧授权仍应被拒。采集前先核对[当前规则](../architecture/runtime-v011-profile-check.md)。离线回放不计入实测。

### PROFILE-ECHO-02

两个门禁都应核对[智谱精确路由](../architecture/runtime-v011-profile-check.md)及其决定。UI-03 必须通过原包卡片实测供应商，核对实际请求摘要。验收驱动不得改写请求，离线测试与独立对照不计分。
