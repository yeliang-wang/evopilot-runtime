# Runtime 中文文档入口

[English](../README.md) | 简体中文

开发中的 v0.11.0 Preview 尚未发布。请查阅[任务编排指南](runtime-v011-preview.md)、[迁移与回退](runtime-v011-migration.md)和[验收清单](../../governance/acceptance-v011.json)。

已发布的 v0.10.0 Preview 见[反馈闭环使用指南](runtime-v010-preview.md)及[固定清单](../../governance/acceptance-v010.json)。

维护者可查阅[发布沙箱架构与操作指南](runtime-release-sandbox.md)，了解本地检查和恢复边界。沙箱仅在 `main` 源码中提供，已发布的 v0.10.0 标签和制品均不含该工具。

## v0.9.0 Preview 参考

已发布的 v0.9.0 限定 Preview 请参阅[安装指南](runtime-v090-preview.md)与 [HTTP、MCP 和 CLI 参考](runtime-v090-preview-api.md)。

独立 Runtime 0.9.0 Preview 请使用[中文使用指南](runtime-v090.md)、[生命周期 API（英文）](../lifecycle-api.md)、
[兼容与迁移参考（英文）](../legacy-host.md)和[固定验收](../acceptance-v090.md)。
文档描述版本能力与要求，不能替代验收或发布回执。发布状态和下载文件以[对应版本的 Release 页面](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.9.0)为准。

[已记录 Token 消耗](token-usage-v090.md)说明 v0.9 候选的明确 Codex 来源、阶段／版本快照和独立统计恢复。

适用 Runtime 0.9.0 Preview；使用前另行核对准确制品与验收证据。先阅读[中文首页](../../README_CN.md)，了解该组件职责、安装方式与边界。

| 任务 | 入口 |
|---|---|
| 安装独立 Runtime 与 Codex 插件 | [v0.9 使用指南](runtime-v090.md) |
| 首次建模与选择等级 | [首次使用](https://github.com/yeliang-wang/evopilot/blob/main/docs/zh-CN/first-journey.md)、[内容等级 v2](https://github.com/yeliang-wang/evopilot/blob/main/docs/zh-CN/asset-readiness.md) |
| 升级已有工作区 | [本组件兼容与迁移参考（英文）](../legacy-host.md) |
| 维护翻译 | [双语维护规则](documentation-languages.md) |

以下精确技术参考目前为英文：

- [服务与可信 provider（英文）](../service.md)。
- [CLI（英文）](../cli.md)。
- [规划 API（英文）](../planning-api.md)。
- [反馈与响应（英文）](../response.md)。
- [内容就绪度 v2 API（英文）](../readiness-v2.md)、[可读 API（英文）](../readable-api.md)、[完整英文目录](../README.md)。

`standardVersion: "v2"` 下，L3 表示重建规格内容完备；`assetAssessment` 和 `reconstructionVerification` 独立，`L3 / NOT_REQUESTED` 有效。不要求原数据库环境或实际重建，不证明生成软件功能等价。历史 v1 保持原义。

组件中文入口：[EvoPilot](https://github.com/yeliang-wang/evopilot/blob/main/README_CN.md) · [Runtime](https://github.com/yeliang-wang/evopilot-runtime/blob/main/README_CN.md) · [Harness](https://github.com/yeliang-wang/evopilot-harness/blob/main/README_CN.md) · [Ontology](https://github.com/yeliang-wang/evopilot-ontology/blob/main/README_CN.md)。
