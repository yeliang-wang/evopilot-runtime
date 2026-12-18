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

function installedPackage(root, c, plan) {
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
  return { stagedPluginVersion: version, manifestSha256: sha(raw) };
}

function installedConnection(root, c) {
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
  const pins = installedPackage(root, c, plan);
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

async function inspect({ connection, token }, original) {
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

async function journey(evidence, root, path) {
  const c = candidate(evidence);
  assert(root !== evidence && !root.startsWith(evidence + sep) && !evidence.startsWith(root + sep));
  const selected = installedConnection(root, c);
  const original = path ? originalReceipt(path, selected.connection) : null;
  const observed = await inspect(selected, original);
  if (path) assert.deepEqual(originalReceipt(path, selected.connection), original);
  assert.deepEqual(candidate(evidence), c);
  const current = installedConnection(root, c);
  assert.deepEqual(current.connection, selected.connection);
  assert.deepEqual(current.pins, selected.pins);
  return {
    schema: 'runtime-v011-client-observation/v1', capturedAt: new Date().toISOString(),
    sourceCommit: c.sourceCommit, artifactSha256: c.artifactSha256, ...selected.pins, ...observed,
    productAcceptance: 'NOT_EVALUATED', releaseAuthorized: false,
  };
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const args = process.argv.slice(2);
  if (args.length === 1 && args[0] === '--help') {
    console.log(`node test/acceptance/v011/real-journey.mjs EVIDENCE INSTALL_ROOT [ORIGINAL_RESPONSE]
Use a clean candidate checkout, original CI ZIP and distribution, and an already
running dedicated macOS installation. Supply separate absolute private paths.
Optional ORIGINAL_RESPONSE is the unchanged private HTTP write response body or
MCP text envelope for this principal. No writes, launches or acceptance credit.`);
  } else {
    try {
      assert(args.length === 2 || args.length === 3);
      console.log(JSON.stringify(await journey(...args)));
    } catch {
      console.error('Blocked observation. Check candidate, selected installation, service and retained receipt. See --help.');
      process.exitCode = 1;
    }
  }
}
