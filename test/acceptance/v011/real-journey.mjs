// A second, read-only client for an already installed, isolated service. Never
// import or run the selected package, a header helper, Codex or an agent.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import {
  closeSync, constants, fstatSync, lstatSync, openSync, readFileSync, readdirSync, readlinkSync, realpathSync,
} from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';
import { bytes, candidate, privateDirectory, sha } from './release-readback.mjs';

const protocol = '2025-11-25';
const uuid = /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
const operations = ['runtime.status', 'runtime.projects.list', 'runtime.receipt.read', 'orchestration.workflow.inspect'];
const parse = raw => JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw));

function read(path, limit = 1 << 20, mode = 0o600) {
  assert(realpathSync(path) === path);
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const info = fstatSync(fd);
    assert(info.isFile() && info.uid === process.getuid() && info.nlink === 1 &&
      (info.mode & 0o7777) === mode && info.size <= limit);
    const raw = readFileSync(fd);
    assert(raw.length === info.size && fstatSync(fd).ctimeMs === info.ctimeMs);
    return raw;
  } finally { closeSync(fd); }
}

const expert = 'skills/evopilot-runtime-expert';
const guides = ['configuration', 'execution', 'recovery', 'correction', 'usage'].map(n => 'references/' + n + '.md');

// The reviewed v0.11 documents use inline links and ASCII ATX headings.
// Check their complete local link graph without using the generator's list,
// opening paths supplied by Markdown or fetching the external MCP reference.
function verifyLinks(docs) {
  const links = [];
  for (const [from, text] of docs) {
    for (const [, href] of text.matchAll(/\]\(([^)\n]*)\)/g)) {
      if (href === 'https://modelcontextprotocol.io/extensions/apps/overview') continue;
      const [path, anchor] = href.split('#');
      assert(/^(?:references\/)?[a-z]+\.md(?:#[a-z0-9-]+)?$/.test(href));
      const target = docs.get(join(dirname(from), path));
      assert(target);
      if (anchor) {
        const headings = [...target.matchAll(/^#{1,6} ([a-zA-Z0-9 -]+)$/gm)];
        assert.equal(headings.filter(([, title]) => title.toLowerCase().replaceAll(' ', '-') === anchor).length, 1);
      }
      links.push([from, href]);
    }
  }
  assert.deepEqual(links, [
    ['SKILL.md', 'references/configuration.md'],
    ['SKILL.md', 'references/configuration.md'],
    ['SKILL.md', 'references/configuration.md#feedback-driven-lifecycle-configuration'],
    ['SKILL.md', 'references/configuration.md#role-workflows-and-delegated-tasks'],
    ...guides.slice(1).map(path => ['SKILL.md', path]),
    ['references/configuration.md', 'execution.md'],
  ]);
}

function expertCopy(plugin, manifest) {
  const docs = new Map(), pins = {};
  for (const name of ['SKILL.md', 'agents/openai.yaml', ...guides]) {
    const pin = manifest.files['plugins/codex/' + expert + '/' + name];
    assert(pin?.type === 'file' && pin.bytes > 0 && pin.bytes <= 65536);
    const raw = read(join(plugin, expert, name), 65536);
    pins[name] = sha(raw);
    assert(raw.length === pin.bytes && pins[name] === pin.sha256);
    if (name.endsWith('.md')) docs.set(name, new TextDecoder('utf-8', { fatal: true }).decode(raw));
  }
  verifyLinks(docs);
  return pins;
}

// The observer never starts Codex. The separate isolated Host probe supplies
// the enabled skill object from skills/list or plugin/read while it is loaded.
export function verifyInstalledExpert(root, manifest, skill) {
  const staged = join(root, 'plugin');
  const stagedExpert = expertCopy(staged, manifest);
  if (skill === undefined) return { stagedExpert, codexExpert: 'NOT_EVALUATED' };
  const market = 'evopilot-runtime-' + sha(root).slice(0, 16);
  const pluginId = 'evopilot-runtime@' + market;
  assert(skill.enabled === true && skill.name.split(':').at(-1) === 'evopilot-runtime-expert' &&
    (skill.pluginId === pluginId || skill.pluginId === null));
  const cache = join(dirname(root), 'home/.codex/plugins/cache', market, 'evopilot-runtime', manifest.version);
  const loaded = [staged, cache].find(path => skill.path === join(path, expert, 'SKILL.md'));
  assert(loaded);
  const plugin = read(join(loaded, '.codex-plugin/plugin.json'), 65536);
  assert(sha(plugin) === manifest.files['plugins/codex/.codex-plugin/plugin.json'].sha256);
  const pins = expertCopy(loaded, manifest);
  assert.deepEqual(pins, stagedExpert);
  return { stagedExpert, codexExpert: { pluginId, source: loaded === staged ? 'installation' : 'cache', expert: pins } };
}

function installedPackage(root, c, plan, skill) {
  const raw = read(join(root, 'distribution-manifest.json'), 8 << 20);
  const manifest = parse(raw);
  const standalone = c.files['evopilot-runtime-0.11.0-darwin-arm64.tar.gz'];
  assert(sha(raw) === c.files['distribution-manifest.json'].sha256 &&
    plan.distribution.manifestDigest === sha(raw) && plan.distribution.archiveDigest === standalone.sha256 &&
    manifest.schema === 'runtime-standalone-distribution/v1' && manifest.version === c.version &&
    manifest.archiveDigest === standalone.sha256);
  const pkg = join(root, 'package');
  const expected = new Map(Object.entries(manifest.files));
  const dirs = new Set();
  for (const name of expected.keys()) {
    for (let dir = dirname(name); dir !== '.'; dir = dirname(dir)) dirs.add(dir);
  }
  function visit(dir) {
    const info = lstatSync(dir);
    assert(info.isDirectory() && info.uid === process.getuid() && !(info.mode & 0o022));
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      const key = relative(pkg, path);
      if (dirs.has(key)) {
        visit(path);
        continue;
      }
      const pin = expected.get(key);
      assert(expected.delete(key));
      if (pin.type === 'symlink') {
        assert(readlinkSync(path) === pin.target && realpathSync(path).startsWith(pkg + sep));
      } else {
        const data = read(path, pin.bytes, pin.mode);
        assert(data.length === pin.bytes && sha(data) === pin.sha256);
      }
    }
  }
  visit(pkg);
  assert(expected.size === 0);
  // Staged plugin bytes are complementary evidence only. They don't establish
  // a registration, a Desktop interaction or a successful Expert turn.
  const plugin = read(join(root, 'plugin/.codex-plugin/plugin.json'));
  assert(sha(plugin) === manifest.files['plugins/codex/.codex-plugin/plugin.json'].sha256);
  const { name, version } = parse(plugin);
  assert(name === 'evopilot-runtime' && version === c.version);
  return { stagedPluginVersion: version, manifestSha256: sha(raw), ...verifyInstalledExpert(root, manifest, skill) };
}

function installedConnection(root, c, skillPath) {
  privateDirectory(root);
  const config = name => parse(read(join(root, name + '.json')));
  const plan = config('installation-plan');
  const spec = config('service-specification');
  const connection = config('connection');
  assert(plan.schema === 'runtime-install-plan/v1' && plan.root === root && spec.root === root &&
    spec.schema === 'runtime-user-service/v1' && spec.packageRoot === join(root, 'package') &&
    Number.isSafeInteger(plan.port) && plan.port >= 1024 && plan.port <= 65535 && spec.port === plan.port &&
    connection.schema === 'runtime-host-connection/v1' && connection.origin === 'http://127.0.0.1:' + spec.port &&
    connection.version === c.version && spec.version === c.version && uuid.test(connection.serviceId) &&
    connection.tokenRef === join(root, 'client.json') && spec.tokenRef === connection.tokenRef);
  if (skillPath) privateDirectory(dirname(skillPath));
  const pins = installedPackage(root, c, plan, skillPath ? parse(read(skillPath, 65536)) : undefined);
  // Check the owned service and startup receipt before sending a bearer to
  // any loopback port. Never take an endpoint or token from CLI arguments.
  const label = 'io.evopilot.runtime.' + spec.workspaceId + '.' + sha(root).slice(0, 16);
  assert(/^[a-z0-9][a-z0-9-]{0,63}$/.test(spec.workspaceId));
  const job = execFileSync('/bin/launchctl', ['print', 'gui/' + process.getuid() + '/' + label],
    { encoding: 'utf8', timeout: 10000, stdio: ['ignore', 'pipe', 'pipe'] }).split('\n').map(x => x.trim());
  assert(job.includes('state = running') && job.includes('path = ' + join(root, 'service.plist')) &&
    job.includes('program = ' + spec.nodeExecutable) && job.includes(join(spec.packageRoot, 'dist/server/cli.js')));
  const ready = read(join(root, 'service.stdout.log')).toString('utf8').split('\n').filter(Boolean)
    .map(line => JSON.parse(line)).filter(row => row.ready === true).at(-1);
  assert(ready.serviceId === connection.serviceId && ready.version === c.version &&
    ready.url === connection.origin && ready.workspaceId === connection.workspaceId);
  const credential = config('client');
  for (const field of ['workspaceId', 'projectId', 'principalId']) {
    assert(/^[a-z0-9][a-z0-9-]{0,63}$/.test(connection[field]) &&
      [credential, plan, spec].every(item => item[field] === connection[field]));
  }
  assert(typeof credential.token === 'string' && credential.schema === 'runtime-client-credential/v1' && /^[A-Za-z0-9_-]{32,256}$/.test(credential.token));
  return { connection, pins, token: credential.token };
}

// Both HTTP writes and the text content of successful MCP writes return the
// canonical {requestId,result} envelope. Keep the original file untouched.
function originalReceipt(path, connection) {
  privateDirectory(dirname(path));
  const raw = read(path, 262144);
  const message = parse(raw);
  assert(uuid.test(message.requestId) && Object.keys(message).length === 2);
  const r = message.result;
  assert(r.projectId === connection.projectId && r.principalId === connection.principalId &&
    typeof r.requestId === 'string' && /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$/.test(r.requestId) &&
    Number.isSafeInteger(r.revision) && r.revision > 0 && /^[a-f0-9]{64}$/.test(r.requestDigest));
  // Runtime canonicalizes before transmission. Reject duplicate JSON keys or
  // re-serialized / hand-edited inputs, allowing a single trailing newline.
  assert([JSON.stringify(message), JSON.stringify(message) + '\n'].includes(raw.toString()));
  return { receipt: r, originalSha256: sha(raw) };
}

async function inspect({ connection, token }, original, production) {
  assert(process.env.NODE_USE_ENV_PROXY !== '1' && !process.execArgv.includes('--use-env-proxy') &&
    !process.env.NODE_OPTIONS?.includes('--use-env-proxy'));
  const { projectId, serviceId, workspaceId, version, origin } = connection;
  const requestIds = [];
  let id = 0;
  const signal = AbortSignal.timeout(30000);
  async function dispatch(method, params) {
    const notification = method === 'notifications/initialized';
    const headers = { authorization: 'Bearer ' + token, accept: 'application/json, text/event-stream' };
    const options = { headers, redirect: 'error', signal };
    if (method) {
      headers['content-type'] = 'application/json';
      if (method !== 'initialize') headers['mcp-protocol-version'] = protocol;
      options.method = 'POST';
      options.body = JSON.stringify({ jsonrpc: '2.0', method, params, ...(!notification && { id: ++id }) });
    }
    const response = await fetch(origin + (method ? '/mcp' : '/api/v1/status?projectId=' + projectId), options);
    const requestId = response.headers.get('x-request-id');
    assert(uuid.test(requestId) && !requestIds.includes(requestId));
    requestIds.push(requestId);
    if (notification) {
      await response.body?.cancel();
      assert(response.status === 202);
      return;
    }
    assert(response.headers.get('content-type')?.startsWith('application/json'));
    let reply = parse(await bytes(response, 2 << 20));
    if (method) {
      assert(reply.jsonrpc === '2.0' && reply.id === id && !reply.error && reply.result);
      if (method !== 'tools/call') return reply.result;
      assert(!reply.result.isError && reply.result.content.length === 1 && reply.result.content[0].type === 'text');
      reply = JSON.parse(reply.result.content[0].text);
    }
    assert(reply.requestId === requestId && !reply.error);
    return reply.result;
  }
  const check = status => {
    assert(status.product === 'evopilot-runtime' && status.contract === 'runtime-service/v1' &&
      status.transport === 'streamable-http' && status.protocols.includes(protocol) &&
      status.projectId === projectId && status.serviceId === serviceId && status.workspaceId === workspaceId &&
      status.version === version && !status.distributionProfile && operations.every(op => status.operations.includes(op)) &&
      Number.isSafeInteger(status.revision) && status.revision >= 0);
    return status.revision;
  };
  const before = check(await dispatch());
  const hello = await dispatch('initialize', {
    protocolVersion: protocol, capabilities: {}, clientInfo: { name: 'runtime-observer', version },
  });
  assert(hello.protocolVersion === protocol && hello.serverInfo.name === 'evopilot-runtime' &&
    hello.serverInfo.version === version && hello.capabilities.tools);
  await dispatch('notifications/initialized', {});
  const { tools } = await dispatch('tools/list', {});
  const readers = tools.filter(t => t.name === 'runtime_read');
  assert(readers.length === 1 && readers[0].annotations.readOnlyHint === true &&
    operations.every(op => readers[0].inputSchema.properties.operation.enum.includes(op)));
  const readTool = (operation, input = {}) => dispatch('tools/call', {
    name: 'runtime_read', arguments: { projectId, operation, input },
  });
  const revision = check(await readTool('runtime.status'));
  assert(revision >= before);
  if (production) {
    assert(projectId === 'evopilot-runtime' &&
      readers[0].inputSchema.properties.operation.enum.includes('lifecycle.instance.list'));
    const snapshot = await readTool('lifecycle.instance.list');
    assert(snapshot.projectId === projectId && snapshot.projectPipeline?.stale === false &&
      snapshot.revision === revision && check(await dispatch()) === revision);
    return { serviceId, projectPipeline: snapshot.projectPipeline };
  }
  const list = await readTool('runtime.projects.list');
  const project = list.projects.find(p => p.projectId === projectId);
  assert(project && project.revision >= revision);
  const workflow = await readTool('orchestration.workflow.inspect');
  assert(Number.isSafeInteger(workflow.revision) && workflow.revision >= project.revision &&
    Object.hasOwn(workflow, 'draft') && Object.hasOwn(workflow, 'active'));
  let readback = null;
  if (original) {
    const { requestId } = original.receipt;
    const received = await readTool('runtime.receipt.read', { requestId });
    assert.equal(JSON.stringify(received), JSON.stringify(original.receipt));
    readback = { originalSha256: original.originalSha256, receiptSha256: sha(JSON.stringify(received)) };
  }
  const after = check(await dispatch());
  assert(after >= workflow.revision && (!original || after >= original.receipt.revision));
  return { serviceId, version, protocol, requestIds, before, after, workflowRevision: workflow.revision, readback };
}

async function journey(evidence, root, path, skillPath, production = false) {
  const c = candidate(evidence);
  assert(root !== evidence && !root.startsWith(evidence + sep) && !evidence.startsWith(root + sep));
  const selected = installedConnection(root, c, skillPath);
  const original = path ? originalReceipt(path, selected.connection) : null;
  const observed = await inspect(selected, original, production);
  if (path) assert.deepEqual(originalReceipt(path, selected.connection), original);
  assert.deepEqual(candidate(evidence), c);
  const current = installedConnection(root, c, skillPath);
  assert.deepEqual(current.connection, selected.connection);
  assert.deepEqual(current.pins, selected.pins);
  assert(current.token === selected.token);
  if (production) return observed;
  return {
    schema: 'runtime-v011-client-observation/v1', capturedAt: new Date().toISOString(),
    sourceCommit: c.sourceCommit, artifactSha256: c.artifactSha256, ...selected.pins, ...observed,
    productAcceptance: 'NOT_EVALUATED', releaseAuthorized: false,
  };
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const args = process.argv.slice(2);
  if (args.length === 1 && args[0] === '--help') {
    console.log(`node test/acceptance/v011/real-journey.mjs EVIDENCE INSTALL_ROOT [ORIGINAL_RESPONSE] [--codex-skill SKILL_METADATA_JSON]
Use a clean candidate checkout, original CI ZIP and distribution, and an already
running dedicated macOS installation. Supply separate absolute private paths.
For SELF-01 supply EVIDENCE INSTALL_ROOT --production-monitor as the only arguments.
Optional ORIGINAL_RESPONSE is the unchanged private HTTP write response body or
MCP text envelope for this principal. For Host copy checks, supply the enabled
skill object from the isolated Host in a private 0600 JSON file before teardown.
Use INSTALL_ROOT/../home/.codex for its isolated Codex home. Without this input
Host copy evidence remains NOT_EVALUATED. No writes, launches or acceptance credit.`);
  } else {
    try {
      const production = args.length === 3 && args.at(-1) === '--production-monitor';
      if (production) args.pop();
      const hasSkill = args.at(-2) === '--codex-skill';
      const skillPath = hasSkill ? args.pop() : undefined;
      if (hasSkill) args.pop();
      assert((args.length === 2 || args.length === 3) && !args.includes('--codex-skill'));
      assert(!hasSkill || skillPath);
      console.log(JSON.stringify(await journey(args[0], args[1], args[2], skillPath, production)));
    } catch {
      console.error('Blocked observation. Check candidate, selected installation, service and retained receipt. See --help.');
      process.exitCode = 1;
    }
  }
}
