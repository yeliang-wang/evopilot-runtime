# EvoPilot Runtime · v0.11.0 Preview

English | [简体中文](README_CN.md)

**Development source for v0.11.0.** Check the [release list](https://github.com/yeliang-wang/evopilot-runtime/releases) for available downloads. For v0.10.0 see the [release record](CHANGELOG.md#0100-preview) and the [installation instructions](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.10.0/README.md#install-a-release-tarball).

**LIMITED-PREVIEW-01** applies only to a v0.11.0 GitHub prerelease. It requires 102 cases before publication and 7 R3 pairs. Full qualification still requires 113 cases and 8 pairs. Both paths require a separate decision for the exact candidate and DEL-04 after publication.

[AUTOMATED-CARD-01](docs/architecture/runtime-v011-automated-card.md) applies only to Limited Preview. UI-01, UI-02, UI-09 and UI-11 require the original CI package in isolated Chromium over real HTTP MCP. Native Codex Desktop rendering, click callbacks, disconnect behavior and human interaction remain unverified. UI-10 stays deferred. Full qualification requires native Desktop evidence for all five cases.

The [v0.11.0 target after publication](https://github.com/yeliang-wang/evopilot-runtime/releases/tag/v0.11.0) is for tag verification. Until publication the page may return 404.

Runtime can run as a background service on the current Mac. Use the CLI or a generic Streamable HTTP MCP client without a Codex session or Codex credentials. Codex may remain installed.

Runtime owns project definitions, goals, targets, instances, execution gates, receipts and audit. The Runtime Expert in Codex uses Streamable HTTP MCP for project configuration and readback. The feedback loop delegates coding to Cursor Cloud.

[Orchestration guide](docs/runtime-v011-preview.md) · [Migration and rollback](docs/runtime-v011-migration.md) · [Documentation](docs/README.md) · [Fixed acceptance](governance/acceptance-v011.json)

Choose `host-subagent` or `opencode` per role. The authorized host starts its own subagent. Runtime launches OpenCode locally. Manage workflows through `/mcp` and follow progress on the read-only `/overview` and `/monitor` pages. Real models and signed-in Desktop still require separate acceptance.

[Project memory and retrospectives](docs/runtime-v011-preview.md#project-memory) keep a record of pending tasks, observed outcomes and reviewed changes across sessions. The service can prioritize independent tasks under an explicit policy. A previous approval cannot authorize a new run.

The [project card](docs/runtime-v011-preview.md#project-card-readback) verifies the saved YAML before filling the editor. A failed read leaves your edits in place.

The [model connection card](docs/runtime-v011-preview.md#profile-check-01) defaults to a free lookup. A separate, explicitly selected test sends one short message that may incur charges. It never runs automatically after a lookup fails. Only the GLM-4.7 message check on Zhipu’s Coding endpoint disables thinking. Regular tasks keep their settings.

When a reviewer rejects a release, [UI-08](docs/runtime-v011-preview.md#ui-08) checks that the exact request closes and publication stays blocked.

[UI-10](docs/runtime-v011-preview.md#ui-10-draft) checks both drafts on Desktop. A valid definition must keep the intended meaning across edits. A draft with an unknown field must retain it and fail activation.

OpenCode workers accept Qwen-style empty continuation IDs only after a valid call ID at the same index. See [tool stream checks](docs/runtime-v011-preview.md#stream-01-tool-stream-checks).

Local acceptance checks [OpenCode receipts](docs/runtime-v011-preview.md#model-receipts) per request. A tool task may return its result in a second exchange only with explicit authorization. LLM-08 covers fallback separately.

The [Python onboarding guide](docs/architecture/runtime-v011-project-pipeline.md#deterministic-onboarding) covers new and existing project sandboxes. The isolated controller works without a model. Each project supplies its tests, selection policy and adapter.

Before publication, SELF-01 requires evopilot-runtime to be the first production project in the current Mac’s persistent Runtime v0.11 registry and to complete real release preparation with the original CI package. Independent verification and separate authorization are required. The four generated PIPE-01 projects remain isolated.

**Published v0.10.0 Preview.** The simulated Expert scope passed 18 pre-publication checks and two post-publication checks (anonymous public readback and a fresh isolated installation with simulated Expert acceptance). The [release sandbox guide](docs/architecture/runtime-release-sandbox.md) covers maintainer tooling available only in the `main` source tree. The immutable v0.10.0 tag and downloads exclude this tooling.

**For maintainers.** Start each plan by updating the sandbox and its scope. Then update the version contract and cases in the [v0 acceptance suite](test/e2e-v0/README.md). Pass sandbox self-tests before product work. The suite separates offline checks, S3 candidate acceptance and read-only verification of a published release.

For Project Lifecycle CI, the Expert and read-only monitor can pick up the original pipeline after reconnect. Runtime resumes an authorized action that never reached dispatch and checks the original provider when dispatch is uncertain. See [CI recovery and candidate handoff](docs/runtime-v010-preview.md#resume-a-project-lifecycle).

## From feedback to PR merge in the published v0.10.0

1. Configure an isolated project through the Runtime Expert. On the v0.10.0 installation, use `/lifecycle` to edit the flow graph and YAML, validate the configuration and save a draft. The named owner reviews and activates the exact candidate separately.
2. Runtime routes authorized feedback into a Linear issue. When more information is needed, a reply resumes the original issue and instance. Cursor Cloud reproduces the defect and prepares or revises the same GitHub PR. Independent verification evaluates the exact PR head and base.
3. An acknowledged review notification starts a 60-minute window. A valid veto blocks that head. After the deadline, Runtime rechecks the candidate, evidence, project preauthorization and channel coverage before requesting a protected GitHub rebase merge. Confirmed GitHub readback is required before closure. Use `/monitor` to inspect the current node, visited path, actual return edges and review deadline.

Slack Socket Mode is the first platform adapter. Local contract checks cover the authenticated callback channel, Linear, Cursor Cloud and GitHub App interfaces. Live Slack testing is deferred.

![External workflow example with Slack feedback, Grok Bot intake, Linear issues, Cursor Cloud fixes and human review before merge](docs/images/runtime-v010-workflow-reference.png)

*User-supplied external workflow screenshot showing Grok Bot, Slack, Linear and Cursor. The capture shows the QingYue807 video overlay. The original video post is unidentified. Runtime uses Codex for configuration and readback, then handles intake, orchestration and recovery through its own service. The image illustrates the external example. Runtime Dashboard acceptance uses separate browser captures.* [Source diagram](https://github.com/ythx-101/live-panel-skill/blob/main/examples/loop-poteto/preview-light.webp) · [Upstream notices](https://github.com/ythx-101/live-panel-skill/blob/main/NOTICE) · [Lauren Tan’s original workflow post](https://x.com/poteto/status/2107510472601985336)

## Quickstart

### Install a release tarball

For v0.10.0, use the [published installation instructions](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.10.0/README.md#install-a-release-tarball). The following filenames apply only to a future v0.11.0 distribution.

After publication, use **Node 24.14.0 on macOS arm64** and obtain all six assets from the owning Release: `evopilot-runtime-0.11.0-darwin-arm64.tar.gz`, `evopilot-next-runtime-0.11.0.tgz`, `distribution-manifest.json`, `runtime-dependency-lock.json`, `source-revision.txt` and `SHA256SUMS`. In a new private download directory:

```sh
shasum -a 256 -c SHA256SUMS
cat source-revision.txt
mkdir -m 700 unpacked
tar -xzpf evopilot-runtime-0.11.0-darwin-arm64.tar.gz -C unpacked
chmod 600 distribution-manifest.json
```

The standalone archive contains its runtime dependencies. Preserve the archived file modes so the installer can verify them against the distribution manifest. GitHub Releases is the distribution channel. Check the published manifest and approved profile before preparing an isolated protected installation plan. For the feedback-loop prerequisites and the distinction between package, service and Host evidence, see the [operator guide](docs/runtime-v010-preview.md).

### Develop from source

Use the locked TypeScript 5.9.3 toolchain:

```sh
npm ci --ignore-scripts
npm run build
npm run check
npm test
```

Keep source test, exact installed Expert acceptance, publication and downloaded-package readback evidence for their respective gates. Prepare candidate distributions from clean committed source.

## Content levels and trust

Retained `readiness.*` APIs use `standardVersion: "v2"`: L1 is domain understanding, L2 implementation specification and L3 reconstruction specification completeness. `assetAssessment` and `reconstructionVerification` are independent; `L3 / NOT_REQUESTED` is valid. It does not prove generated functional equivalence or grant release authority. See the [v2 API](docs/readiness-v2.md).

Secrets stay in protected references, outside YAML and ordinary logs. Service-managed operations enforce scope, authority and exact evidence; Runtime does not control unrelated work performed outside its managed paths. The local trust boundary assumes a non-malicious OS user. Preview does not establish GA or production deployment support. Historical records and the [v0.8.3 documentation](https://github.com/yeliang-wang/evopilot-runtime/blob/v0.8.3/README.md) retain their original meaning.

## Documentation and contribution

- [EvoPilot](https://github.com/yeliang-wang/evopilot/blob/main/README.md) for stack navigation, [Harness](https://github.com/yeliang-wang/evopilot-harness/blob/main/README.md) for validation assets and evidence evaluation, and [Ontology](https://github.com/yeliang-wang/evopilot-ontology/blob/main/README.md) for semantic assets.
- [v0.9 limited Preview installation](docs/runtime-v090-preview.md) and [HTTP, MCP and CLI reference](docs/runtime-v090-preview-api.md).
- [v0.9 operator guide](docs/runtime-v090.md) and [Lifecycle API](docs/lifecycle-api.md).
- [Documentation index](docs/README.md), [CLI](docs/cli.md), [planning](docs/planning-api.md) and [readable API](docs/readable-api.md).
- [Recorded token usage](docs/token-usage-v090.md): explicit Codex sources, Base-stage snapshots and version reports; statistics do not gate execution.
- [Compatibility and migration](docs/legacy-host.md), [feedback](docs/feedback.md) and [reviewed response](docs/response.md).
- [Changelog](CHANGELOG.md), [Roadmap](docs/roadmap.md), [contributing](CONTRIBUTING.md) and [bilingual maintenance](docs/documentation-languages.md).
- [Security](SECURITY.md), [Apache-2.0 license](LICENSE), [notices](NOTICE) and [provenance](provenance/).
