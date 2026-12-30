# Runtime 0.x · 版本功能验收

[发布闭环沙箱](../../docs/zh-CN/runtime-release-sandbox.md)调度这个目录。每次方案评审先更新发布沙箱和验收范围，在同一主版本内复用用例和 Python 执行器。按具体版本登记新增、继承、调整和退役的用例，先通过工程自检再开始产品实现。

**LIMITED-PREVIEW-01** 仅适用于 v0.11.0 的 GitHub 有限预览（prerelease）。发布前须完成 102 个主项和 7 组 R3 配对。完整验收仍要求 113 个主项和 8 组配对。两条路径都须对确切候选单独作出发布决定，并在发布后完成 DEL-04。

[AUTOMATED-CARD-01](../../docs/architecture/runtime-v011-automated-card.md) 仅适用于有限预览。UI-01、UI-02、UI-09、UI-11 须使用本次 CI 原包，在隔离 Chromium 中通过真实 HTTP MCP 自动验收。Codex Desktop 原生显示、点击回调、断连行为和人工交互仍未验证。UI-10 继续延期。完整验收的五项均须提供原生 Desktop 证据。

| 版本 | 登记 | 范围 |
| --- | --- | --- |
| 0.9.0 | [历史契约](versions/0.9.0-contract.json) | 限定 Preview 的 LP01–LP08，仅追溯，不能运行或继承通过记录 |
| 0.10.0 | [已发布契约](versions/0.10.0-contract.json) | 与[验收定义](../../governance/acceptance-v010.json)和[制品契约](../../governance/release/versions/0.10.0.json)逐项核对 |
| 0.11.0 | [候选契约](versions/0.11.0-contract.json) | [独立验收说明](README-v011.md)规定完整验收发布前 113 项（含独立服务验收和 SELF-01）、8 个配对子场景及发布后 DEL-04。PIPE-01 仅使用 Runtime 自建的四个项目 |

跨版本映射描述测试目的的沿用与变化。LP05 的限定版禁用矩阵在这里退役，其他版本的权限和安全检查仍按各自契约执行。LP04 的只读监控在 v0.10 增加事件恢复场景，不沿用旧版禁止启动实例的条件。

## v0.11.0 适配验收

用 `python3 -B tools/release/controller/index.py e2e version-status --version 0.11.0` 检查验收范围。四个项目由[生成器](../acceptance/v011/neutral-projects.py)创建，验证兼容接入、新建接入及隔离。工程自检不产生产品验收回执。真实项目的业务、环境及数据库检查留到发布后由接入项目按授权安排。

## v0.10.0 执行

在 Runtime 源码根目录使用 Node 24.14.0、Python 3.9+、锁定依赖与 Playwright Chromium。先运行 `npm ci --ignore-scripts`、`npm run build`。使用仓库外的绝对路径。DESIGN 指向持有两张批准原图 DASH-01-approved.png 和 DASH-02-approved.png 的目录。DIST 指向原候选或已验证下载的六份原件所在目录。完整验收还需要 darwin-arm64、PATH 上的 Codex CLI 及 gh 的 GitHub 读取能力。

```sh
python3 -B tools/release/controller/index.py gate
python3 -B tools/release/controller/index.py checks --state-dir "$PRIVATE/new-checks"
python3 -B tools/release/controller/index.py readiness --state-dir "$PRIVATE/new-checks"
python3 -B tools/release/controller/index.py e2e version-status
e2e=test/test-common/e2e/bin/e2e
"$e2e" --run-root "$PRIVATE/runs" plan preview --version 0.10.0 --mode published --distribution "$DIST" --design-dir "$DESIGN"
"$e2e" --run-root "$PRIVATE/runs" preflight preview
"$e2e" --run-root "$PRIVATE/runs" run preview --step
"$e2e" --run-root "$PRIVATE/runs" status preview
"$e2e" --run-root "$PRIVATE/runs" resume preview
"$e2e" --run-root "$PRIVATE/runs" report preview
```

两个入口共用工程门禁和[执行器](../test-common/e2e/runner/acceptance.py)。去掉 `--step` 可连续运行。状态和报告按冻结计划核对回执、文件摘要和输入。没有持久回执时停止，不能从日志推定通过或自动重发。保留失败记录，修复后换新的运行 ID。涉及原 CI 或正式发布时仍须通过原有独立门禁。

发布运行的 S3 由控制器单独调度，绑定原运行、来源 CI 和本次尝试。独立执行器的报告不能顶替这份回执。只有已确认退出失败的只读回归或文档命令可使用控制器的 `retry-site` 登记下一次尝试。原回执保留，随后使用 `resume`。结果不明或清理未证实的运行必须停止并核对。

| [模式](profiles/acceptance.json) | 必验项 | 证据用途 |
| --- | ---: | --- |
| offline | 16 | 去掉 --distribution。本地 [Node 用例映射](cases/product/feedback.json) 14 项和 [Chromium](fixtures/dashboard.mjs) 2 项，用合成数据核对结构与交互，未做逐像素比较 |
| candidate | 18 | S3 额外验证隔离安装与模拟 Expert、文档与来源 CI。构建输出须匹配制品清单。控制器还独立验证原始证据和 CI 原件 |
| published | 20 | 在相同 18 项之上，匿名读回 GitHub 并用下载件重新隔离安装，比较服务与插件身份。仅供复核 |

三项延期始终单列。EXPERT-REAL 和 FRESH-REPLAY 需要登录态真实模型，CHANNEL-REAL 需要真实 Slack。不得将模拟调用、工程自检或复验用于替代真实外部验收、独立发布决定或日常安装授权。

## Maintainers

Use one directory per major version. Register each version and its contract before development. The release controller calls the same Python runner at S3 and verifies the retained receipt again before promotion. The published profile repeats the approved simulated scope using anonymous GitHub readback and a separate installation. It never publishes. The original S6/S7 host checks remain mandatory for delivery. DataRig shared code and exact source ranges are listed in [sources.json](../../tools/release/common/sources.json). Product-specific checks stay in [product.py](product.py).
