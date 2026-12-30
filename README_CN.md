# EvoPilot Runtime · v0.11.0 Preview

[English](README.md) | 简体中文

**当前为 v0.11.0 开发源码。** 请从[发行列表](https://github.com/yeliang-wang/evopilot-runtime/releases)查看可下载的版本。安装 v0.10.0 前请阅读[发行记录](CHANGELOG.md#0100-preview)和[安装说明](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.10.0/README_CN.md#安装发行包)。

**LIMITED-PREVIEW-01** 仅适用于 v0.11.0 的 GitHub 有限预览（prerelease）。发布前须完成 102 个主项和 7 组 R3 配对。完整验收仍要求 113 个主项和 8 组配对。两条路径都须对确切候选单独作出发布决定，并在发布后完成 DEL-04。

[AUTOMATED-CARD-01](docs/architecture/runtime-v011-automated-card.md) 仅适用于有限预览。UI-01、UI-02、UI-09、UI-11 须使用本次 CI 原包，在隔离 Chromium 中通过真实 HTTP MCP 自动验收。Codex Desktop 原生显示、点击回调、断连行为和人工交互仍未验证。UI-10 继续延期。完整验收的五项均须提供原生 Desktop 证据。

[v0.11.0 发布后目标](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.11.0)仅用于核对标签。发布前该页可能返回 404。

Runtime 可在当前 Mac 上独立作为后台服务运行。通过 CLI 或通用 Streamable HTTP MCP 客户端调用时，无需 Codex 会话或凭据。可以保留已安装的 Codex。

Runtime 管理项目定义、目标、Target、实例、执行门禁、回执和审计。Codex 中的 Runtime Expert 通过 Streamable HTTP MCP 配置项目并读回状态。反馈闭环由 Cursor Cloud 执行编码。

[任务编排指南](docs/zh-CN/runtime-v011-preview.md) · [迁移与回退](docs/zh-CN/runtime-v011-migration.md) · [中文文档](docs/zh-CN/README.md) · [固定验收清单](governance/acceptance-v011.json)

按角色选择 `host-subagent` 或 `opencode`。前者由获授权的 Host 启动子代理，后者由 Runtime 在本机执行。通过 `/mcp` 管理工作流，在只读的 `/overview` 和 `/monitor` 查看进度。真实模型和登录态 Desktop 仍需单独验收。

[项目记忆与复盘](docs/zh-CN/runtime-v011-preview.md#项目记忆与复盘)可跨会话查看未结算任务、原始操作和调整效果。只有明确的项目策略才能自动调整独立任务的优先级。历史决定不授予新任务权限。

[项目卡片](docs/zh-CN/runtime-v011-preview.md#项目卡片回读)在回填前校验已保存的 YAML，读取失败时保留当前编辑内容。

[模型连接卡片](docs/zh-CN/runtime-v011-preview.md#profile-check-01)默认使用免费查询。也可单独选择发送一条可能计费的短消息。免费查询失败时不会自动发消息。仅智谱 Coding 接口的 GLM-4.7 连接测试短消息关闭思考。正常任务的设置保持不变。

负责人驳回发布后，[UI-08](docs/zh-CN/runtime-v011-preview.md#ui-08) 核对此次请求已结束，发布仍被阻断。

[UI-10](docs/zh-CN/runtime-v011-preview.md#ui-10-draft) 在 Desktop 上核验两组草稿。合法定义经不同方式编辑后须符合预期语义。含未知字段的草稿须保留该字段，服务须拒绝启用。

OpenCode Worker 支持千问的工具流分片。只有同一索引已绑定有效工具 ID 后，才接受后续空 ID。详见[工具流校验](docs/zh-CN/runtime-v011-preview.md#stream-01-工具流校验)。

本地验收按请求核对 [OpenCode 回执](docs/zh-CN/runtime-v011-preview.md#model-receipts)。工具任务只有在明确获准时才能用第二轮回传结果。LLM-08 单独验证降级。

[Python 沙箱接入指南](docs/zh-CN/runtime-v011-project-pipeline.md#无需模型的项目接入)介绍新建和兼容两种模式。隔离控制器无需模型，项目自行提供验收项、选测策略和适配器。

发布前，SELF-01 要求 evopilot-runtime 成为当前 Mac 的 Runtime v0.11 持久正式注册域中的首个生产项目，并用 CI 原包实际完成发布准备。须独立核验并另行授权。PIPE-01 的四个合成项目保持隔离。

**v0.10.0 Preview 已发布。** 模拟 Expert 范围内，发布前 18 项、发布后 2 项均已通过。后两项为匿名公开读回和全新隔离安装后的模拟 Expert 验收。[发布沙箱指南](docs/zh-CN/runtime-release-sandbox.md)介绍仅在 `main` 源码中提供的维护工具。v0.10.0 标签与下载制品保持不变，均不包含该工具。

**维护者入口。** 每次制定方案，先更新发布沙箱及其范围，再更新 [v0 版本验收套件](test/e2e-v0/README.md)中的版本契约和用例。沙箱自检通过后才能开始产品实现。套件区分离线检查、S3 候选包验收和已发布版本的只读复核。

Project Lifecycle 的 CI 中断后，Expert 和只读监控页可以找回原流水线。已获准且尚未派发的操作可以续做，派发结果不确定时先向原平台核对。见 [CI 续做与候选交接](docs/zh-CN/runtime-v010-preview.md#继续项目生命周期)。

## v0.10.0 发布版从反馈到 PR 合并

1. 通过 Runtime Expert 配置隔离项目。仅在 v0.10.0 安装中使用 `/lifecycle` 编辑流程图和 YAML、校验配置并保存草稿。由指定项目负责人另行审阅和启用准确候选。
2. Runtime 将授权反馈转成 Linear 工单。需要补充信息时，回复继续原工单和实例。Cursor Cloud 复现问题，并创建或修订同一个 GitHub PR。独立验证针对准确的 PR head 和 base 执行。
3. 审阅通知确认送达后，开启 60 分钟窗口。有效否决会阻止该 PR head 合并。到期后，Runtime 重新核验候选、证据、项目预授权和审阅渠道覆盖情况，再发起受 GitHub 分支保护约束的 rebase 合并。结案前须读回 GitHub 的合并结果。打开 `/monitor` 可查看当前节点、已走路径、实际回退边和审阅截止时间。

Slack Socket Mode 是首个平台适配器。本地契约检查覆盖已认证回调通道、Linear、Cursor Cloud 和 GitHub App 接口。真实 Slack 验收已延期。

![外部工作流示例，涵盖 Slack 反馈、Grok Bot 接单、Linear 工单、Cursor Cloud 修复和合并前人工审阅](docs/images/runtime-v010-workflow-reference.png)

*用户提供的外部工作流截图，展示 Grok Bot、Slack、Linear 与 Cursor。截图保留 QingYue807 的视频叠层，原视频帖子的链接尚待确认。Runtime 通过 Codex 配置并读回状态，由自身服务承担接单、编排与恢复。本图仅用于说明外部示例，Runtime Dashboard 使用单独的浏览器截图验收。* [原始图表](https://github.com/ythx-101/live-panel-skill/blob/main/examples/loop-poteto/preview-light.webp) · [上游声明](https://github.com/ythx-101/live-panel-skill/blob/main/NOTICE) · [Lauren Tan 的工作流原帖](https://x.com/poteto/status/2107510472601985336)

## 快速开始

### 安装发行包

安装 v0.10.0 请使用[已发布版本的安装说明](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.10.0/README_CN.md#安装发行包)。下列文件名仅适用于未来的 v0.11.0 发行包。

发布后，使用 **macOS arm64 和 Node 24.14.0**，从本组件 Release 获取全部六份制品：`evopilot-runtime-0.11.0-darwin-arm64.tar.gz`、`evopilot-next-runtime-0.11.0.tgz`、`distribution-manifest.json`、`runtime-dependency-lock.json`、`source-revision.txt` 和 `SHA256SUMS`。在新的私有下载目录执行：

```sh
shasum -a 256 -c SHA256SUMS
cat source-revision.txt
mkdir -m 700 unpacked
tar -xzpf evopilot-runtime-0.11.0-darwin-arm64.tar.gz -C unpacked
chmod 600 distribution-manifest.json
```

独立归档包含运行依赖。解包时保留归档内的文件权限，供安装器按发行清单核对。制品通过 GitHub Releases 发行。准备受保护的隔离安装计划前，核对发布清单和获批的发行范围。反馈闭环的前置条件及制品、服务与 Host 证据的说明，见[使用指南](docs/zh-CN/runtime-v010-preview.md)。

### 从源码开发

使用锁定的 TypeScript 5.9.3 工具链：

```sh
npm ci --ignore-scripts
npm run build
npm run check
npm test
```

源码测试、准确制品的 Expert 安装验收、发布和下载制品读回各有对应门禁和证据。准备候选制品时使用已提交且无修改的源码。

## 内容等级与信任

保留的 `readiness.*` API 使用 `standardVersion: "v2"`：L1 为领域理解，L2 为实现规格，L3 为重建规格内容完备。`assetAssessment` 和 `reconstructionVerification` 独立，`L3 / NOT_REQUESTED` 有效，不证明生成软件功能等价，也不授予发布权限。参阅 [v2 API（英文）](docs/readiness-v2.md)。

秘密保存在受保护引用中，不进入 YAML 或普通日志。服务管理的操作校验范围、权限和精确证据；Runtime 不控制用户在纳管路径之外执行的无关操作。本机信任边界假定 OS 用户非恶意。Preview 不代表 GA 或生产部署支持。历史记录和 [v0.8.3 英文原版文档](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.8.3/README.md)保持原义。

## 文档与贡献

- [EvoPilot](https://github.com/yeliang-wang/evopilot/blob/main/README_CN.md) 提供组件导航，[Harness](https://github.com/yeliang-wang/evopilot-harness/blob/main/README_CN.md) 管理验证资产与证据评定，[Ontology](https://github.com/yeliang-wang/evopilot-ontology/blob/main/README_CN.md) 管理语义资产。
- [v0.9 限定 Preview 安装指南](docs/zh-CN/runtime-v090-preview.md)与 [HTTP、MCP 和 CLI 参考](docs/zh-CN/runtime-v090-preview-api.md)。
- [v0.9 使用指南](docs/zh-CN/runtime-v090.md)与[生命周期 API（英文）](docs/lifecycle-api.md)。
- [中文文档入口](docs/zh-CN/README.md)、[CLI（英文）](docs/cli.md)、[规划（英文）](docs/planning-api.md)和[可读 API（英文）](docs/readable-api.md)。
- [已记录 Token 消耗](docs/zh-CN/token-usage-v090.md)：明确的 Codex 来源、Base 阶段快照和版本报告；统计不作为执行门禁。
- [兼容与迁移（英文）](docs/legacy-host.md)、[反馈（英文）](docs/feedback.md)和[经审阅响应（英文）](docs/response.md)。
- [更新记录](CHANGELOG.md)、[Roadmap](docs/roadmap.md)、[贡献指南](CONTRIBUTING.md)和[双语维护](docs/zh-CN/documentation-languages.md)。
- [安全](SECURITY.md)、[Apache-2.0 许可证](LICENSE)、[声明](NOTICE)和[来源](provenance/)。
