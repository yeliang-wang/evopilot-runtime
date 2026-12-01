// The historical entry name is retained. This runner simulates the Expert's
// actions against the exact packaged Runtime, with no model or Desktop turn.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import {
  accessSync, closeSync, constants, fstatSync, lstatSync, mkdirSync, openSync, readFileSync,
  realpathSync, rmSync, writeFileSync,
} from 'node:fs';
import { createRequire } from 'node:module';
import { createServer } from 'node:net';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { assetNames, verifyV010Files, verifyV010SimulatedExpertProof, version } from '../../../scripts/release-gate-v010.mjs';
import { readBackV010Release } from './release-readback.mjs';

const archiveName = 'evopilot-runtime-' + version + '-darwin-arm64.tar.gz';
const manifestName = 'distribution-manifest.json';
const skillName = 'evopilot-runtime-expert';
const workspaceId = 'simulated-expert';
const projectId = 'feedback-lab';
const principalId = 'simulated-owner';
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const shaFile = path => digest(readFileSync(path));
const json = path => JSON.parse(readFileSync(path, 'utf8'));
const pin = path => pathToFileURL(path).href + '#sha256=' + shaFile(path);
const save = (path, value) => writeFileSync(path,
  Buffer.isBuffer(value) || typeof value === 'string' ? value : JSON.stringify(value, null, 2) + '\n',
  { mode: 0o600, flag: 'wx' });

function checkedFile(path, maxBytes, requirePrivate = false) {
  assert(isAbsolute(path) && realpathSync(path) === path, 'Canonical input path required');
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW);
  try {
    const before = fstatSync(fd);
    assert(before.isFile() && before.nlink === 1 && before.size > 0 && before.size <= maxBytes, 'Bounded regular input file required');
    if (requirePrivate) assert(before.uid === process.getuid() && (before.mode & 0o077) === 0, 'Owner-only input required');
    const bytes = readFileSync(fd), after = fstatSync(fd);
    assert(before.size === bytes.length && before.mtimeMs === after.mtimeMs && before.ctimeMs === after.ctimeMs,
      'Selected input changed during read');
    return bytes;
  } finally { closeSync(fd); }
}

function localDistribution(path) {
  assert(isAbsolute(path) && realpathSync(path) === path && lstatSync(path).isDirectory(), 'Canonical candidate directory required');
  const files = new Map(assetNames.map(name => [name, checkedFile(join(path, name), 256 * 1024 * 1024)]));
  verifyV010Files(files, files.get('source-revision.txt').toString().trim());
  return files;
}

async function freePort() {
  const probe = createServer();
  probe.listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const { port } = probe.address();
  await new Promise((resolve, reject) => probe.close(error => error ? reject(error) : resolve()));
  return port;
}

function appServer(codex, settings) {
  const processHost = spawn(codex, ['-c', 'web_search="disabled"', 'app-server', '--stdio'],
    { ...settings, stdio: ['pipe', 'pipe', 'pipe'] });
  const requests = new Map();
  const lines = createInterface({ input: processHost.stdout });
  let nextId = 0, exited = false;
  processHost.stderr.resume();
  function abort(error) {
    for (const pending of requests.values()) {
      clearTimeout(pending.timer);
      pending.reject(error);
    }
    requests.clear();
  }
  const exit = new Promise(resolve => {
    processHost.once('exit', () => { exited = true; abort(new Error('Isolated Codex Host exited')); resolve(); });
    processHost.once('error', error => { exited = true; abort(error); resolve(); });
  });
  processHost.stdin.on('error', abort);
  const send = value => processHost.stdin.write(JSON.stringify(value) + '\n');
  lines.on('line', line => {
    let message;
    try { message = JSON.parse(line); } catch { return; }
    if (message.method && message.id !== undefined) {
      send({ id: message.id, error: { code: -32000, message: 'No approval authorized for this synthetic Host' } });
      return;
    }
    const pending = requests.get(message.id);
    if (!pending) return;
    requests.delete(message.id);
    clearTimeout(pending.timer);
    if (message.error) pending.reject(new Error(pending.method + ': ' + message.error.message));
    else pending.resolve(message.result);
  });
  return {
    notify: (method, params) => send({ method, params }),
    request(method, params) {
      assert(!exited, 'Isolated Codex Host is closed');
      const id = ++nextId;
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => {
          requests.delete(id);
          reject(new Error('Isolated Codex Host timed out on ' + method));
        }, 25_000);
        requests.set(id, { timer, reject, resolve, method });
        send({ id, method, params });
      });
    },
    async close() {
      if (exited) return;
      processHost.stdin.end();
      const terminate = setTimeout(() => processHost.kill('SIGTERM'), 1500);
      const kill = setTimeout(() => processHost.kill('SIGKILL'), 3500);
      try { await exit; } finally { clearTimeout(terminate); clearTimeout(kill); lines.close(); }
    },
  };
}

// Use the selected publisher's actual field schema to build a complete,
// strictly synthetic baseline. No cached project definitions are consulted.
function lifecycleBaseline(base, pinning) {
  const data = {};
  for (const { providers, rules, path, id, type } of base.fields) {
    if (!providers.includes('github')) continue;
    const candidates = {
      string: 'synthetic-fixture', slug: 'synthetic-fixture', version: '1.0.0', digest: 'sha256:' + digest(path),
      bindingRef: 'binding:synthetic/' + id.toLowerCase(), credentialRef: 'credential:synthetic/' + id.toLowerCase(),
      repositoryPath: '.github/workflows/test.yml', httpsOrigin: 'https://github.com',
      enum: rules.values?.[0], integer: rules.minimum, stringList: rules.contains ?? rules.values?.slice(0, 1),
      bindingList: ['binding:synthetic/' + id.toLowerCase()], pathList: ['README.md'],
    };
    const value = rules.fixed ?? candidates[type];
    assert(value !== undefined, 'No fixture value for publisher field ' + path);
    const names = path.split('.');
    let parent = data;
    for (const name of names.slice(0, -1)) parent = parent[name] ??= {};
    parent[names.at(-1)] = value;
  }
  data.extends = { ...pinning };
  data.projectId = projectId;
  data.config.implementation.provider = 'github';
  data.config.publication.channel = 'github-release';
  for (const owner of ['ontology', 'harness']) data.assets[owner].projectId = projectId;
  return data;
}

async function simulateExpert(files, reportDir, codex, phase) {
  const scratch = join(reportDir, 'isolated');
  mkdirSync(scratch, { mode: 0o700 });
  const folder = name => {
    const path = join(scratch, name);
    mkdirSync(path, { mode: 0o700 });
    return path;
  };
  const codexProfile = folder('codex-profile'), workingProject = folder('fixture-project');
  const extracted = folder('unpacked'), delivery = folder('verified-assets'), decisions = folder('decisions');
  const installed = join(scratch, 'installed');
  const node = realpathSync(process.execPath);
  const sourceCommit = files.get('source-revision.txt').toString().trim();
  verifyV010Files(files, sourceCommit);
  for (const [name, bytes] of files) save(join(delivery, name), bytes);
  const manifest = JSON.parse(files.get(manifestName)), manifestSha256 = digest(files.get(manifestName));
  const archiveSha256 = digest(files.get(archiveName));
  const archiveRef = join(delivery, archiveName), manifestRef = join(delivery, manifestName);
  execFileSync('/usr/bin/tar', ['-xzpf', archiveRef, '-C', extracted], { timeout: 30_000 });
  const packageRoot = join(extracted, 'package');
  assert.equal(shaFile(join(packageRoot, 'dist/installation/installer.js')),
    manifest.files['dist/installation/installer.js'].sha256);
  const { runInstaller, prepareStagedHostMaterial } = await import(
    pathToFileURL(join(packageRoot, 'dist/installation/installer.js')).href);
  const caps = {
    feedbackBindingRef: ['receive-feedback', 'reply'], reviewBindingRef: ['notify', 'review-action'],
    linearTeamRef: [], githubRepositoryRef: [], cursorAgentRef: [], harnessRuleRef: [], mergePolicyRef: [],
  };
  const roles = Object.fromEntries(Object.keys(caps).map(role =>
    [role, 'binding:simulated/' + role.replace(/Ref$/, '').toLowerCase()]));
  const expiresAt = Date.now() + 15 * 60_000;
  const observations = join(scratch, 'observations.json'), integrations = join(scratch, 'integrations.json');
  save(observations, {
    schema: 'runtime-feedback-binding-observations/v1', workspaceId, projectId,
    observations: Object.entries(caps).map(([role, capabilities]) => ({
      workspaceId, projectId, role, capabilities, reference: roles[role], status: 'READY', revision: 1,
      validUntil: expiresAt, evidenceRef: 'evidence:simulated/' + role.toLowerCase(), factsDigest: 'sha256:' + digest(role),
    })),
  });
  save(integrations, {
    schema: 'runtime-integrations/v1', workspaceId, revision: 1, platforms: [], credentials: [], owners: [],
    resources: [{
      ref: 'binding:simulated/activation-policy', role: 'feedback-activation-policy', workspaceId, projectId, revision: 1,
      expiresAt: new Date(expiresAt).toISOString(), definition: {
        ownerId: principalId, ownerRevision: 1, observations: { path: observations, digest: 'sha256:' + shaFile(observations) },
        decisionDirectory: decisions,
      },
    }],
  });
  const plan = {
    schema: 'runtime-install-plan/v1', root: installed, distribution: {
      packageRoot, manifestRef, manifestDigest: manifestSha256, archiveRef, archiveDigest: archiveSha256,
    },
    nodeExecutable: node, nodeSha256: shaFile(node), workspaceId, projectId, principalId, role: 'operator',
    credentialExpiresAt: new Date(expiresAt).toISOString(), port: await freePort(), integrationsRef: integrations, codex: null,
  };
  const stage = await runInstaller(plan, 'stage');
  assert.equal(stage.phase, 'STAGED');
  assert.equal(stage.version, version);
  assert.equal(stage.serviceStarted, false);
  assert.equal(stage.hostRegistered, false);

  const installedPackage = join(installed, 'package');
  const load = name => import(pathToFileURL(join(installedPackage, name)).href);
  const { stringify } = createRequire(join(installedPackage, 'package.json'))('yaml');
  const { startRuntimeServer } = await load('dist/server/http.js');
  const { registeredFeedbackActivation } = await load('dist/adapters/bindings.js');
  const { loadPublisherBase } = await load('dist/lifecycle/base.js');
  const registry = registeredFeedbackActivation(integrations, workspaceId);
  const definitionBindings = async (_definition, _actor, requirements) => requirements.map(requirement => ({
    path: requirement.path, inputDigest: requirement.inputDigest, status: 'VALID', revision: 'synthetic-fixture',
    factsDigest: 'sha256:' + digest(requirement.path), evidenceRef: 'evidence:simulated/' + requirement.path,
    expiresAt: new Date(expiresAt).toISOString(),
  }));
  const launch = () => startRuntimeServer({ stateRoot: join(installed, 'data'), workspaceId, port: plan.port },
    definitionBindings, undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined, registry);

  const shellEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) =>
    ['PATH', 'TMPDIR', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'SHELL', '__CF_USER_TEXT_ENCODING'].includes(key)));
  const codexSettings = { cwd: workingProject, env: { ...shellEnv, CODEX_HOME: codexProfile } };
  const native = args => execFileSync(codex, args, { ...codexSettings, encoding: 'utf8', timeout: 35_000,
    maxBuffer: 4 * 1024 * 1024, stdio: ['ignore', 'pipe', 'pipe'] });
  const report = {
    schema: 'runtime-v010-simulated-expert/v1', caseId: phase === '--pre' ? 'EXPERT-SIMULATED' : 'FRESH-SIMULATED',
    sourceCommit, archiveSha256, manifestSha256, verification: 'CODEX_EXPERT_SIMULATED',
    status: 'PASS', actualDesktop: false, actualModelTurn: false, syntheticOwner: true,
    nativeCodexVersion: native(['--version']).trim(), nativeCodexExecutableSha256: shaFile(codex),
    authorization: { execution: false, release: false },
  };

  let server, client, host;
  const checkedCalls = [];
  const connect = async route => {
    const sdk = 'node_modules/@modelcontextprotocol/sdk/dist/esm/client/';
    const { Client } = await load(sdk + 'index.js');
    const { StreamableHTTPClientTransport } = await load(sdk + 'streamableHttp.js');
    const headerHelper = join(installedPackage, 'dist', 'host', 'header-helper.js');
    const connectionRef = join(installed, 'connection.json');
    // The installed launcher supplies synthesized credentials only to MCP.
    const helperArgs = [headerHelper, '--connection-ref', connectionRef];
    const command = [node, ...helperArgs].map(value => "'" + value.replaceAll("'", "'\\''") + "'").join(' ');
    assert.equal(route.http_headers_helper, command);
    const headers = JSON.parse(execFileSync(node, helperArgs, { encoding: 'utf8', timeout: 5000 }));
    client = new Client({ name: 'simulated-expert', version: '1' });
    // Prevent the fresh MCP client from reusing an HTTP socket closed by the
    // isolated Runtime restart.
    await client.connect(new StreamableHTTPClientTransport(new URL(route.url),
      { requestInit: { headers: { ...headers, connection: 'close' } } }));
    assert.deepEqual((await client.listTools()).tools.map(tool => tool.name).sort(), ['runtime_read', 'runtime_write']);
  };
  async function call(operation, input = {}, meta = {}, rejection) {
    const result = await client.callTool({ name: meta.requestId ? 'runtime_write' : 'runtime_read',
      arguments: { operation, projectId, input, ...meta } });
    const body = JSON.parse(result.content.find(item => item.type === 'text').text);
    if (rejection) {
      assert.equal(result.isError, true);
      assert.equal(body.error.code, rejection);
    } else assert.notEqual(result.isError, true, JSON.stringify(body.error));
    checkedCalls.push({ operation, requestId: meta.requestId ?? body.requestId ?? null,
      ...(rejection ? { rejection } : { resultSha256: digest(JSON.stringify(body.result)) }) });
    return body.result;
  }
  try {
    server = await launch();
    const { url: origin, identity: { serviceId, version: runtimeVersion } } = server;
    assert.equal(runtimeVersion, version);
    prepareStagedHostMaterial(plan, serviceId);
    const catalog = join(installed, '.agents', 'plugins', 'marketplace.json');
    const marketplace = json(catalog).name, pluginId = 'evopilot-runtime@' + marketplace;
    native(['-c', 'mcp_servers={}', 'plugin', 'marketplace', 'add', installed, '--json']);
    native(['-c', 'mcp_servers={}', 'plugin', 'add', pluginId, '--json']);
    const inventory = JSON.parse(native(['-c', 'mcp_servers={}', 'plugin', 'list', '--marketplace', marketplace, '--json']));
    assert(inventory.installed.some(item => item.pluginId === pluginId && item.enabled && item.version === version));
    host = appServer(codex, codexSettings);
    assert(await host.request('initialize', { clientInfo: { name: 'runtime-simulated-expert', title: 'Runtime simulated Expert acceptance', version },
      capabilities: { experimentalApi: true, requestAttestation: false } }));
    host.notify('initialized');
    const { thread } = await host.request('thread/start', { cwd: workingProject, ephemeral: true, approvalPolicy: 'never', sandbox: 'read-only' });
    assert(thread.id);
    const skills = (await host.request('skills/list', { cwds: [workingProject], forceReload: true })).data
      .flatMap(row => row.skills);
    const plugin = (await host.request('plugin/read', { marketplacePath: catalog, pluginName: 'evopilot-runtime' })).plugin;
    const skill = [...skills, ...(plugin.skills ?? [])].find(item => item.enabled && item.name.split(':').at(-1) === skillName &&
      (item.pluginId === pluginId || item.pluginId === null));
    assert(skill, 'Installed native Expert skill did not load');
    const skillSha256 = shaFile(skill.path);
    const packagedSkill = 'plugins/codex/skills/' + skillName + '/';
    assert.equal(skillSha256, manifest.files[packagedSkill + 'SKILL.md'].sha256);
    const configurationSha256 = shaFile(join(dirname(skill.path), 'references', 'configuration.md'));
    assert.equal(configurationSha256, manifest.files[packagedSkill + 'references/configuration.md'].sha256);
    const mcp = await host.request('mcpServerStatus/list', { threadId: thread.id, serverName: 'evopilot_runtime', limit: 10 });
    const discovered = mcp.data.find(item => item.name === 'evopilot_runtime' && item.pluginId === pluginId);
    assert.equal(discovered?.httpOrigin, origin);
    assert.equal(discovered.serverInfo?.version, version);
    await host.close();
    host = null;

    const route = json(join(installed, 'plugin', '.mcp.json')).mcpServers.evopilot_runtime;
    assert.equal(route.type, 'http');
    assert.equal(route.url, origin + '/mcp');
    await connect(route);
    const status = await call('runtime.status');
    assert.equal(status.serviceId, serviceId);
    assert.equal(status.version, version);
    const { base, pin: basePin } = loadPublisherBase();
    const definitionYaml = stringify(lifecycleBaseline(base, basePin), { lineWidth: 0, aliasDuplicateObjects: false });
    const validated = await call('lifecycle.definition.validate', { yaml: definitionYaml });
    const baseline = await call('lifecycle.definition.save-and-activate', { yaml: definitionYaml, validationDigest: validated.validationDigest },
      { requestId: 'simulated-definition', expectedRevision: status.revision });
    assert.equal(baseline.result.status, 'ACTIVE');
    const yaml = '# Original simulated Expert draft\r\n' + stringify({
      workspaceId, projectId, reviewWindowMinutes: 60, ...roles,
    }).replaceAll('\n', '\r\n');
    const invalid = yaml.replace('reviewWindowMinutes: 60', 'reviewWindowMinutes: 59');
    assert.notEqual(invalid, yaml);
    await call('feedback.project.validate', { yaml: invalid }, {}, 'FEEDBACK_REVIEW_WINDOW');
    assert.equal((await call('feedback.project.validate', { yaml })).structure, 'VALID');
    const saveId = 'simulated-feedback-draft';
    const saved = await call('feedback.project.draft.save', { yaml }, { requestId: saveId, expectedRevision: baseline.revision });
    assert.equal(saved.result.yaml, yaml);
    assert.deepEqual(await call('runtime.receipt.read', { requestId: saveId }), saved);
    await client.close();
    client = null;
    await server.close();
    server = null;
    server = await launch();
    assert.equal(server.url, origin);
    assert.equal(server.identity.serviceId, serviceId);
    await connect(route);
    assert.deepEqual(await call('runtime.receipt.read', { requestId: saveId }), saved);
    assert.equal((await call('feedback.project.inspect')).draft.yaml, yaml);

    const preview = await call('feedback.project.activation.preview');
    assert.equal(preview.status, 'READY_FOR_REVIEW');
    assert.equal(preview.subject.yamlDigest, saved.result.yamlDigest);
    assert.equal(preview.subject.definitionRevision, baseline.result.activeRevisionId);
    const source = join(decisions, 'synthetic-owner.txt'), decision = join(decisions, 'synthetic-decision.json');
    save(source, 'Synthetic decision for the isolated Expert acceptance fixture.\n');
    save(decision, {
      schema: 'evopilot-decision-evidence/v1', subject: { owner: 'runtime', operation: 'feedback.project.activate',
        workspaceId, scope: { visibility: 'private', projectId }, reviewDigest: preview.candidateDigest, decision: 'APPROVE' },
      source: { reference: pin(source), description: 'Synthetic owner fixture for the selected Runtime package' },
    });
    await call('feedback.project.activate',
      { candidateDigest: preview.candidateDigest, decision: 'approve', evidenceRef: 'evidence:fixture/unbound' },
      { requestId: 'simulated-unbound-decision', expectedRevision: preview.subject.projectRevision }, 'FEEDBACK_ACTIVATION_DECISION');
    const activateId = 'simulated-feedback-activation';
    const activated = await call('feedback.project.activate',
      { candidateDigest: preview.candidateDigest, decision: 'approve', evidenceRef: pin(decision) },
      { requestId: activateId, expectedRevision: preview.subject.projectRevision });
    assert.deepEqual(activated.result, {
      status: 'ACTIVE', activationId: preview.candidateDigest, executionAuthorized: false, releaseAuthorized: false,
    });
    assert.deepEqual(await call('runtime.receipt.read', { requestId: activateId }), activated);
    assert.deepEqual((await call('feedback.project.inspect')).active,
      { activationId: preview.candidateDigest, draftDigest: saved.result.draftDigest, matchesSavedDraft: true });
    return { ...report, assertions: {
      installedPlugin: true, nativeHttpMcp: true, rejectedInvalidYaml: true, exactSavedYaml: true,
      originalReceiptAfterRestart: true, exactFixtureActivation: true,
    }, plugin: { id: pluginId, version, skillSha256, configurationSha256 }, runtime: { serviceId, workspaceId, projectId },
    savedYamlSha256: digest(yaml), activationId: preview.candidateDigest, checkedCalls };
  } finally {
    try { await client?.close(); } finally {
      try { await host?.close(); } finally { await server?.close(); }
    }
  }
}

async function main(args) {
  const [phase, input, output, selectedCodex] = args;
  assert(args.length === 4 && ['--pre', '--post'].includes(phase),
    'Usage: node tests/acceptance/v010/real-journey.mjs --pre CANDIDATE_DIR NEW_PRIVATE_OUTPUT CODEX_BINARY | --post PRIVATE_RELEASE_REVIEW NEW_PRIVATE_OUTPUT CODEX_BINARY');
  assert(isAbsolute(output) && resolve(output) === output && realpathSync(dirname(output)) === dirname(output),
    'Canonical, new private output path required');
  assert(isAbsolute(selectedCodex), 'Explicit native Codex executable path required');
  const codex = realpathSync(selectedCodex);
  accessSync(codex, constants.X_OK);
  assert(lstatSync(codex).isFile());
  let files, publicReadback;
  if (phase === '--pre') files = localDistribution(input);
  else {
    const review = JSON.parse(checkedFile(input, 1024 * 1024, true));
    const selected = await readBackV010Release(review);
    files = selected.files;
    publicReadback = selected.report;
    assert.equal(publicReadback.source, 'GITHUB_PUBLIC');
  }
  mkdirSync(output, { mode: 0o700 });
  if (publicReadback) save(join(output, 'public-readback.json'), publicReadback);
  const scratch = join(output, 'isolated');
  let report;
  try {
    report = await simulateExpert(files, output, codex, phase);
  } finally {
    // This run owns the fresh directory. Retain evidence, never its temporary
    // credential, profile, authorization fixtures or installed service state.
    rmSync(scratch, { recursive: true, force: true });
  }
  verifyV010SimulatedExpertProof(report, {
    caseId: phase === '--pre' ? 'EXPERT-SIMULATED' : 'FRESH-SIMULATED',
    sourceCommit: files.get('source-revision.txt').toString().trim(),
    archiveSha256: digest(files.get(archiveName)),
    manifestSha256: digest(files.get(manifestName)),
  });
  save(join(output, 'simulated-expert.json'), report);
  console.log(JSON.stringify({ caseId: report.caseId, status: report.status, sourceCommit: report.sourceCommit,
    archiveSha256: report.archiveSha256, manifestSha256: report.manifestSha256, verification: report.verification }));
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  try { await main(process.argv.slice(2)); }
  catch (error) { console.error(error.message); process.exitCode = 1; }
}
