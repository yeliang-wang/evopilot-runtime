// Real HTTP/MCP Runtime, native GitLab/owner stages and temporary SQLite.
// All provider effects and artifacts belong to this loopback-only project.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { copyFileSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { crc32 } from 'node:zlib';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { ciBuildDigest, ciSourceDigest } from '../../dist/adapters/artifacts.js';
import { byteDigest } from '../../dist/lifecycle/base.js';
import {
  authorityControlFile, commit, inputControlFile, instanceId, ownerControlFile, projectId, repositoryId, seed, sourceControlFile,
} from '../fixtures/runtime-v010-lifecycle-worker.mjs';

const workerPath = fileURLToPath(new URL('../fixtures/runtime-v010-lifecycle-worker.mjs', import.meta.url));
const artifactBytes = Buffer.from('sample-service release candidate\n');
const stageInput = { instanceId, stageId: 'candidate' };
const prefix = '/api/v4/projects/' + repositoryId;
const workflow = [
  'workflow:', '  rules:',
  '    - if: \'$CI_COMMIT_TAG =~ /^evopilot-runtime\\// && $CI_PIPELINE_SOURCE != "api"\'',
  '      when: never',
  '    - if: \'$CI_PIPELINE_SOURCE == "api"\'', '      when: always',
  'candidate:', '  script: echo synthetic', '',
].join('\n');

function zip(entries) {
  const local = [], central = [];
  let offset = 0;
  for (const [path, value] of entries) {
    const name = Buffer.from(path), data = Buffer.from(value), crc = crc32(data);
    const header = Buffer.alloc(30), directory = Buffer.alloc(46);
    header.writeUInt32LE(0x04034b50);
    header.writeUInt16LE(20, 4);
    header.writeUInt32LE(crc, 14);
    header.writeUInt32LE(data.length, 18);
    header.writeUInt32LE(data.length, 22);
    header.writeUInt16LE(name.length, 26);
    directory.writeUInt32LE(0x02014b50);
    directory.writeUInt16LE(20, 4);
    directory.writeUInt16LE(20, 6);
    directory.writeUInt32LE(crc, 16);
    directory.writeUInt32LE(data.length, 20);
    directory.writeUInt32LE(data.length, 24);
    directory.writeUInt16LE(name.length, 28);
    directory.writeUInt32LE(offset, 42);
    local.push(header, name, data);
    central.push(directory, name);
    offset += header.length + name.length + data.length;
  }
  const listing = Buffer.concat(central), end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(listing.length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...local, listing, end]);
}

function packaging(run, checks, artifactMode) {
  const ci = Object.fromEntries(run.variables.map(variable => [variable.key, variable.value]));
  const evidencePath = 'evidence/owner-values.json';
  const evidence = Buffer.from(JSON.stringify({ schema: 'runtime-ci-owner-values/v1', values: { synthetic: true } }));
  const source = { commit: run.sha, requestId: ci.runtime_request_id, inputDigest: ci.runtime_input_digest,
    workflowDigest: ci.runtime_workflow_digest, bindingDigest: ci.runtime_binding_digest, stageId: ci.runtime_stage,
    candidateDigest: null };
  const artifact = artifactMode === 'corrupt' ? Buffer.from(artifactBytes).fill(0, 0, 1) : artifactBytes;
  const result = {
    schema: 'runtime-ci/v1', requestId: source.requestId, inputDigest: source.inputDigest, provider: 'gitlab',
    repositoryId, runId: artifactMode === 'foreign' ? '9999' : String(run.id), sourceCommit: source.commit,
    workflowDigest: source.workflowDigest, stageId: source.stageId, candidateDigest: null,
    checks: checks.map(id => ({ id, status: 'PASS', evidence: [
      { path: evidencePath, digest: byteDigest(evidence), bytes: evidence.length },
    ] })),
    candidate: { schema: 'runtime-candidate/v1', profile: 'candidate-verification', version: '1.0.0-rc.1',
      sourceDigest: ciSourceDigest(source, 'gitlab', repositoryId), buildDigest: ciBuildDigest(source, String(run.id)),
      artifacts: [{ name: 'sample-service.tgz', digest: byteDigest(artifactBytes), bytes: artifactBytes.length }] },
  };
  return zip([['runtime-result.json', JSON.stringify(result)], [evidencePath, evidence], ['artifacts/sample-service.tgz', artifact]]);
}

async function localCI(t, checks) {
  const state = { runs: [], writes: [], errors: [], tags: new Map(), nextStatus: 'running', dropResponse: false,
    matching: 'normal', workflow, artifactMode: 'valid', nextFailureReason: 'runner_system_failure' };
  const pipeline = run => ({ id: run.id, project_id: Number(repositoryId), sha: run.sha, ref: run.ref, source: 'api', status: run.status });
  const archive = run => packaging(run, checks, state.artifactMode);
  const job = run => ({
    id: run.jobId, name: 'candidate', stage: 'build', status: run.status, pipeline: { id: run.id },
    commit: { id: run.sha }, runner: { id: 56 }, failure_reason: run.failureReason,
    ...(run.status === 'success' ? {
      artifacts_file: { filename: 'runtime-ci.zip', size: archive(run).length },
      artifacts_expire_at: '2090-01-01T00:00:00Z',
    } : {}),
  });

  const server = createServer(async (request, response) => {
    const send = (value, status = 200) => {
      response.writeHead(status, { 'content-type': 'application/json' });
      response.end(JSON.stringify(value));
    };
    try {
      const url = new URL(request.url, 'http://127.0.0.1');
      assert.ok(url.pathname.startsWith(prefix));
      const path = decodeURIComponent(url.pathname.slice(prefix.length));
      if (request.method === 'POST') {
        const chunks = [];
        for await (const chunk of request) chunks.push(chunk);
        const input = JSON.parse(Buffer.concat(chunks).toString());
        state.writes.push({ path, input });
        if (path === '/repository/tags') {
          assert.equal(state.tags.has(input.tag_name), false, 'only one source-ref creation per request');
          state.tags.set(input.tag_name, input.ref);
          return send({});
        }
        assert.equal(path, '/pipeline');
        const sha = state.tags.get(input.ref);
        assert.ok(sha);
        assert.equal(state.runs.some(run => run.ref === input.ref), false, 'only one CI mutation per originating request');
        const run = { id: state.runs.length + 101, jobId: state.runs.length + 201, sha, ref: input.ref,
          variables: input.variables, status: state.nextStatus, failureReason: state.nextFailureReason };
        state.runs.push(run);
        if (state.dropResponse) {
          state.dropResponse = false;
          request.socket.destroy();
          return;
        }
        return send({ id: run.id });
      }
      assert.equal(request.method, 'GET');
      if (!path) return send({ id: Number(repositoryId), path_with_namespace: 'synthetic/sample-service', default_branch: 'main',
        archived: false, jobs_enabled: true, ci_config_path: null });
      if (path === '/repository/branches/main') return send({ name: 'main', commit: { id: commit } });
      if (path.startsWith('/repository/commits/')) return send({ id: path.split('/').at(-1) });
      if (path === '/repository/files/.gitlab-ci.yml') {
        const bytes = Buffer.from(state.workflow);
        return send({ file_path: '.gitlab-ci.yml', encoding: 'base64', size: bytes.length, content: bytes.toString('base64'),
          commit_id: url.searchParams.get('ref'), content_sha256: byteDigest(bytes).slice(7) });
      }
      if (path === '/runners') return send([{ id: 56, active: true, paused: false, online: true, status: 'online' }]);
      if (path.startsWith('/repository/tags/')) {
        const name = path.slice('/repository/tags/'.length), target = state.tags.get(name);
        return target ? send({ name, target, commit: { id: target } }) : send({}, 404);
      }
      if (path === '/pipelines') {
        if (state.matching === 'missing') return send([]);
        const found = state.runs.filter(run => run.ref === url.searchParams.get('ref') && run.sha === url.searchParams.get('sha'));
        return send(state.matching === 'duplicate' ? found.flatMap(run => [pipeline(run), { ...pipeline(run), id: run.id + 900 }]) : found.map(pipeline));
      }
      const runPath = /^\/pipelines\/(\d+)(?:\/(variables|jobs|bridges))?$/.exec(path);
      if (runPath) {
        const id = Number(runPath[1]);
        const run = state.runs.find(value => value.id === id || value.id + 900 === id);
        assert.ok(run);
        if (runPath[2] === 'variables') return send(run.variables);
        if (runPath[2] === 'jobs') return send([job(run)]);
        if (runPath[2] === 'bridges') return send([]);
        return send(pipeline(run));
      }
      const jobPath = /^\/jobs\/(\d+)(\/artifacts)?$/.exec(path);
      if (jobPath) {
        const run = state.runs.find(value => value.jobId === Number(jobPath[1]));
        assert.ok(run);
        if (jobPath[2]) {
          response.writeHead(200, { 'content-type': 'application/zip' });
          return response.end(archive(run));
        }
        return send(job(run));
      }
      assert.fail('Unexpected synthetic GitLab route: ' + path);
    } catch (error) {
      state.errors.push(error);
      send({}, 500);
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(async () => {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    assert.deepEqual(state.errors, []);
  });
  return { state, archive, origin: 'http://127.0.0.1:' + server.address().port };
}

async function eventually(read, predicate, timeout = 9000) {
  const deadline = Date.now() + timeout;
  let last;
  do {
    last = await read();
    if (predicate(last)) return last;
    await new Promise(resolve => setTimeout(resolve, 30));
  } while (Date.now() < deadline);
  assert.fail('Expected condition. Last observation: ' + JSON.stringify(last).slice(0, 2400));
}

async function fixture(t, options) {
  const parent = mkdtempSync(join(realpathSync(tmpdir()), 'runtime-v010-ci-'));
  const root = join(parent, 'state'), token = randomBytes(32).toString('hex');
  let processState;
  function configure(name, value) {
    writeFileSync(join(root, name), JSON.stringify(value), { mode: 0o600 });
  }
  async function stop(signal = 'SIGTERM') {
    if (!processState) return;
    if (processState.child.exitCode === null && processState.child.signalCode === null) processState.child.kill(signal);
    const result = await processState.exit;
    processState = undefined;
    return result;
  }
  t.after(async () => {
    await stop('SIGKILL');
    rmSync(parent, { recursive: true, force: true });
  });
  const { definition } = seed(root, token, options);
  const { state, origin, archive } = await localCI(t, definition.nodes.find(node => node.id === 'candidate').checks);
  async function start(killRequest = '-', clockOffset = 0) {
    assert.equal(processState, undefined);
    const child = spawn(process.execPath, [workerPath, root, origin, killRequest, String(clockOffset)],
      { stdio: ['ignore', 'pipe', 'pipe'] });
    const exit = once(child, 'exit');
    processState = { child, exit };
    let stdout = '', stderr = '';
    child.stderr.on('data', chunk => { stderr += chunk; });
    const started = new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Synthetic Runtime did not start: ' + stderr)), 5000);
      child.stdout.on('data', chunk => {
        stdout += chunk;
        if (!stdout.includes('\n')) return;
        clearTimeout(timer);
        try { resolve(JSON.parse(stdout.split('\n')[0]).url); }
        catch (error) { reject(error); }
      });
      void exit.then(() => { clearTimeout(timer); reject(new Error('Synthetic Runtime exited before startup: ' + stderr)); });
    });
    processState.url = await started;
    return processState.url;
  }
  const headers = { authorization: 'Bearer ' + token, 'content-type': 'application/json' };
  async function http(operation, input = {}, mutation = {}) {
    const response = await fetch(processState.url + '/api/v1/request', { method: 'POST', headers,
      body: JSON.stringify({ operation, projectId, input, ...mutation }), signal: AbortSignal.timeout(7000) });
    return { status: response.status, ...await response.json() };
  }
  async function mcp(operation, input = {}) {
    const client = new Client({ name: 'synthetic-session', version: '1.0.0' });
    try {
      await client.connect(new StreamableHTTPClientTransport(new URL('/mcp', processState.url), { requestInit: { headers } }));
      const result = await client.callTool({ name: 'runtime_read', arguments: { operation, projectId, input } });
      assert.notEqual(result.isError, true);
      return JSON.parse(result.content[0].text).result;
    } finally { await client.close(); }
  }
  async function monitor() {
    const currentOrigin = processState.url;
    const issue = await fetch(currentOrigin + '/api/v1/dashboard-code', {
      method: 'POST', headers, body: JSON.stringify({ projectId }),
    });
    assert.equal(issue.status, 200);
    const { code } = (await issue.json()).result;
    const exchange = await fetch(currentOrigin + '/api/v1/dashboard/session', {
      method: 'POST', headers: { origin: currentOrigin, 'content-type': 'application/json' }, body: JSON.stringify({ code }),
    });
    assert.equal(exchange.status, 200);
    const cookie = exchange.headers.get('set-cookie').split(';')[0];
    const result = await fetch(currentOrigin + '/api/v1/dashboard/monitor', { headers: { cookie } });
    assert.equal(result.status, 200);
    return (await result.json()).result;
  }
  async function write(operation, input, requestId, expectedRevision) {
    const revision = expectedRevision ?? (await http('lifecycle.instance.inspect', { instanceId })).result.projectRevision;
    return http(operation, input, { requestId, expectedRevision: revision });
  }
  async function stage(id) {
    const response = await http('lifecycle.stage.request.inspect', { stageRequestId: id });
    assert.equal(response.status, 200, JSON.stringify(response));
    return response.result;
  }
  async function submit(id) {
    const response = await write('lifecycle.stage.request', stageInput, id);
    assert.equal(response.status, 200, JSON.stringify(response));
    return response.result.result.stageRequestId;
  }
  return { parent, root, state, archive, configure, start, stop, http, mcp, monitor, write, stage, submit,
    pipelineCount: () => state.writes.filter(write => write.path === '/pipeline').length,
    pendingExit: () => processState.exit };
}

test('LIFECYCLE-RECONNECT preserves the original pipeline after fresh MCP connection and Runtime death', { timeout: 25_000 }, async t => {
  const f = await fixture(t);
  await f.start();
  const requestId = await f.submit('start-build');
  const original = await eventually(() => f.stage(requestId), value => value.progress.phase === 'CI_RUNNING');
  const before = await f.mcp('lifecycle.instance.inspect', { instanceId });
  assert.equal(f.pipelineCount(), 1);
  assert.deepEqual(await f.stop('SIGKILL'), [null, 'SIGKILL']);
  await f.start();
  const retained = await eventually(() => f.stage(requestId), value => value.progress.phase === 'CI_RUNNING');
  assert.deepEqual(retained.request, original.request);
  assert.deepEqual(retained.progress.handle, original.progress.handle);
  assert.deepEqual((await f.mcp('lifecycle.instance.inspect', { instanceId })).instance, before.instance);
  const [instance] = (await f.mcp('lifecycle.instance.list')).instances;
  assert.equal(instance.recovery.candidate.attempts[0].pipelineId, String(f.state.runs[0].id));
  assert.equal(f.pipelineCount(), 1);
});

test('LIFECYCLE-UNKNOWN-OUTCOME requires exactly one original CI match after response loss', { timeout: 40_000 }, async t => {
  for (const outcome of ['normal', 'missing', 'duplicate']) await t.test(outcome, async nested => {
    const f = await fixture(nested);
    f.state.dropResponse = true;
    f.state.matching = 'missing';
    await f.start();
    const id = await f.submit('original');
    await eventually(() => f.stage(id), value => value.progress.phase === 'UNKNOWN');
    assert.equal(f.pipelineCount(), 1);
    await f.stop('SIGKILL');
    f.state.matching = outcome;
    await f.start();
    const progress = await eventually(() => f.stage(id), value => outcome === 'normal'
      ? value.progress.phase === 'CI_RUNNING' : value.progress.reason === (outcome === 'duplicate' ? 'CI_DUPLICATE_RUNS' : null));
    assert.equal(progress.progress.phase, outcome === 'normal' ? 'CI_RUNNING' : 'UNKNOWN');
    assert.equal(f.pipelineCount(), 1);
    assert.equal(f.state.tags.size, 1);
  });
  await t.test('claim committed before any provider effect', async nested => {
    const f = await fixture(nested);
    await f.start('@claim');
    const exit = f.pendingExit();
    // The receipt can reach the HTTP client before the background claims it.
    // Either result is safe because the actual mutation is read back below.
    await f.write('lifecycle.stage.request', stageInput, 'claim-boundary').catch(() => {});
    assert.deepEqual(await exit, [null, 'SIGKILL']);
    await f.stop();
    await f.start();
    const receipt = await f.http('runtime.receipt.read', { requestId: 'claim-boundary' });
    assert.equal(receipt.status, 200);
    const id = receipt.result.result.stageRequestId;
    await eventually(() => f.stage(id), value => value.progress.phase === 'UNKNOWN' && value.progress.reason === null);
    assert.equal(f.pipelineCount(), 0);
    assert.equal(f.state.tags.size, 0);
  });
});

test('LIFECYCLE-APPROVED-RETRY recovers a committed retry once and retains both original attempts', { timeout: 25_000 }, async t => {
  const f = await fixture(t);
  f.state.nextStatus = 'failed';
  await f.start('approved-retry');
  const first = await f.submit('initial');
  const failed = await eventually(() => f.stage(first), value => value.progress.phase === 'FAILED');
  assert.equal(f.pipelineCount(), 1);
  const exit = f.pendingExit();
  await assert.rejects(f.write('lifecycle.stage.request', stageInput, 'approved-retry'));
  assert.deepEqual(await exit, [null, 'SIGKILL']);
  assert.equal(f.pipelineCount(), 1, 'death after SQLite commit happened before the second provider action');
  await f.stop();
  f.state.nextStatus = 'running';
  await f.start();
  const retry = await f.http('runtime.receipt.read', { requestId: 'approved-retry' });
  assert.equal(retry.status, 200, JSON.stringify(retry));
  const second = retry.result.result.stageRequestId;
  assert.notEqual(second, first);
  const resumed = await eventually(() => f.stage(second), value => value.progress.phase === 'CI_RUNNING');
  assert.equal(resumed.request.inputDigest, failed.request.inputDigest);
  assert.equal(resumed.request.authorityRef, failed.request.authorityRef);
  assert.equal(resumed.request.deadlineAt, failed.request.deadlineAt);
  assert.deepEqual((await f.stage(first)).progress, failed.progress);
  const [instance] = (await f.mcp('lifecycle.instance.list')).instances;
  assert.deepEqual(instance.recovery.candidate.attempts.map(attempt => [attempt.requestId, attempt.previousRequestId, attempt.pipelineId]),
    [[first, null, '101'], [second, first, '102']]);
  assert.equal(instance.recovery.candidate.historyComplete, true);
  assert.equal(instance.recovery.candidate.attempts[0].blocker, 'RUNNER_SYSTEM_FAILURE');
  const replay = await Promise.all(Array.from({ length: 4 }, () => f.write('lifecycle.stage.request', stageInput, 'approved-retry', 0)));
  for (const result of replay) assert.deepEqual(result.result, retry.result);
  const competing = await Promise.all(['competing-a', 'competing-b'].map(id =>
    f.write('lifecycle.stage.request', stageInput, id)));
  for (const result of competing) assert.notEqual(result.status, 200);
  assert.equal(f.pipelineCount(), 2);
  assert.equal(f.state.tags.size, 2);
  assert.notEqual(f.state.runs[0].ref, f.state.runs[1].ref);
});

test('LIFECYCLE-RECOVERY-GUARDS block revoked, expired or changed queued requests', { timeout: 55_000 }, async t => {
  for (const variant of ['revocation', 'expiry', 'source', 'workflow', 'input', 'budget', 'ordinary-script-failure']) await t.test(variant, async nested => {
    const f = await fixture(nested, { maxAttempts: variant === 'budget' ? 1 : 2 });
    f.state.nextStatus = 'running';
    await f.start('not-yet-dispatched');
    if (['budget', 'ordinary-script-failure'].includes(variant)) {
      f.state.nextStatus = 'failed';
      if (variant === 'ordinary-script-failure') f.state.nextFailureReason = 'script_failure';
      const first = await f.submit('first');
      await eventually(() => f.stage(first), value => value.progress.phase === 'FAILED');
      const denied = await f.write('lifecycle.stage.request', stageInput, 'retry-denied');
      assert.notEqual(denied.status, 200, JSON.stringify(denied));
      assert.equal(f.pipelineCount(), 1);
      return;
    }
    const exit = f.pendingExit();
    await assert.rejects(f.write('lifecycle.stage.request', stageInput, 'not-yet-dispatched'));
    assert.deepEqual(await exit, [null, 'SIGKILL']);
    await f.stop();
    if (variant === 'revocation') f.configure(authorityControlFile, null);
    if (variant === 'source') f.configure(sourceControlFile, { commit: 'b'.repeat(40), evidenceRef: 'synthetic:changed-source' });
    if (variant === 'workflow') f.state.workflow += '# edited\n';
    if (variant === 'input') f.configure(inputControlFile, { revision: 'synthetic-changed' });
    await f.start('-', variant === 'expiry' ? 250_000 : 0);
    const retained = await f.http('runtime.receipt.read', { requestId: 'not-yet-dispatched' });
    assert.equal(retained.status, 200, JSON.stringify(retained));
    const id = retained.result.result.stageRequestId;
    await eventually(() => f.stage(id), value => value.progress.phase === 'UNKNOWN' &&
      value.progress.reason !== 'SERVICE_RESTART_RECONCILE');
    assert.equal(f.pipelineCount(), 0);
    assert.equal(f.state.tags.size, 0);
  });
});

test('LIFECYCLE-CANDIDATE-HANDOFF verifies exact artifact and stays at the verification gate', { timeout: 45_000 }, async t => {
  for (const artifactMode of ['corrupt', 'foreign', 'valid']) await t.test(artifactMode, async nested => {
    const f = await fixture(nested);
    f.state.nextStatus = 'success';
    f.state.artifactMode = artifactMode;
    await f.start(artifactMode === 'valid' ? 'resume-approved-advance' : '-');
    const id = await f.submit('build');
    const first = await eventually(() => f.stage(id), value =>
      value.progress.phase === (artifactMode === 'valid' ? 'RUNNING' : 'UNKNOWN'));
    if (artifactMode !== 'valid') {
      assert.equal(first.progress.reason, artifactMode === 'corrupt' ? 'CI_ARTIFACT_INTEGRITY' : 'CI_RESULT_MISMATCH');
      const [view] = (await f.mcp('lifecycle.instance.list')).instances;
      assert.equal(view.candidateHandoff, null);
      assert.equal(f.pipelineCount(), 1);
      return;
    }
    const exit = f.pendingExit();
    await assert.rejects(f.write('lifecycle.stage.advance', { stageRequestId: id }, 'resume-approved-advance'));
    assert.deepEqual(await exit, [null, 'SIGKILL']);
    await f.stop();
    await f.start();
    const complete = await eventually(() => f.stage(id), value => value.progress.phase === 'COMPLETE');
    const [view] = (await f.mcp('lifecycle.instance.list')).instances;
    assert.equal(view.candidateHandoff.status, 'WAITING_E2E');
    assert.equal(view.candidateHandoff.nextStageId, 'verification');
    assert.equal(view.recovery.candidate.attempts[0].pipelineId, '101');
    const [run] = f.state.runs;
    assert.deepEqual(view.candidateHandoff.origin, {
      provider: 'gitlab', sourceCommit: commit, pipelineId: String(run.id), jobId: String(run.jobId),
      archiveDigest: byteDigest(f.archive(run)),
    });
    assert.equal(complete.progress.observation.outcome.candidate.artifacts[0].digest, byteDigest(artifactBytes));
    const { instance } = await f.mcp('lifecycle.instance.inspect', { instanceId });
    assert.equal(view.candidateHandoff.candidateDigest, instance.candidateDigest);
    assert.equal(instance.stages.verification.status, 'PENDING');
    assert.equal(instance.stages.verification.attempts, 0);
    const [dashboard] = (await f.monitor()).instances;
    assert.deepEqual(dashboard.candidateHandoff, view.candidateHandoff);
    assert.deepEqual(dashboard.recovery, view.recovery);
    assert.equal(f.pipelineCount(), 1);
  });
  await t.test('lost native owner response requires readback before continuing', async nested => {
    const f = await fixture(nested);
    f.state.nextStatus = 'success';
    f.configure(ownerControlFile, { loseResponse: 'ontology', hideReceipt: 'ontology' });
    await f.start();
    const id = await f.submit('build');
    await eventually(() => f.stage(id), value => value.progress.phase === 'RUNNING');
    const start = await f.write('lifecycle.stage.advance', { stageRequestId: id }, 'owner-validation');
    assert.equal(start.status, 200);
    await eventually(() => f.stage(id), value => value.progress.reason === 'SYNTHETIC_OWNER_RESPONSE_LOST');
    const ownerWrites = () => readdirSync(f.root).filter(name => name.startsWith('synthetic-owner-')).length;
    assert.equal(ownerWrites(), 1);
    const rejected = await eventually(() => f.write('lifecycle.stage.advance', { stageRequestId: id }, 'new-advance'),
      value => value.error?.code !== 'EXECUTOR_BUSY');
    assert.equal(rejected.error?.code, 'RECONCILE_ORIGINAL_REQUEST');
    assert.equal((await f.stage(id)).continuation.state, 'CLAIMED');
    assert.equal(ownerWrites(), 1, 'no second owner can be called while the first receipt is unavailable');
    f.configure(ownerControlFile, {});
    await eventually(() => f.stage(id), value => value.progress.phase === 'RUNNING' && value.continuation.state === 'COMPLETED');
    assert.equal(ownerWrites(), 1, 'reconciliation only reads the original owner');
    const remaining = await eventually(() => f.write('lifecycle.stage.advance', { stageRequestId: id }, 'finish-owner-validation'),
      value => value.error?.code !== 'EXECUTOR_BUSY');
    assert.equal(remaining.status, 200, JSON.stringify(remaining));
    await eventually(() => f.stage(id), value => value.progress.phase === 'COMPLETE');
    assert.equal(ownerWrites(), 2, 'only the distinct remaining owner is executed');
    assert.equal(f.pipelineCount(), 1);
  });
});

test('LIFECYCLE-SQLITE-UPGRADE reads old inquiries and restores the stopped snapshot without dispatch', { timeout: 30_000 }, async t => {
  const f = await fixture(t);
  // Start a registered v1 CI plan so the fixture is generated without writing
  // an intent or changing history. Use the immediately preceding SQLite marker.
  await f.start('@legacy');
  const id = await f.submit('historical-start');
  const before = await eventually(() => f.stage(id), value => value.progress.phase === 'CI_RUNNING');
  const originalReceipt = await f.http('runtime.receipt.read', { requestId: 'historical-start' });
  assert.equal(originalReceipt.status, 200);
  assert.deepEqual(await f.stop(), [0, null]);
  const path = join(f.root, 'service.sqlite');
  const db = new DatabaseSync(path);
  try {
    assert.equal(before.request.plan.adapterId, 'runtime-ci-owner-stage-v1');
    const intents = db.prepare("SELECT count(*) AS count FROM objects WHERE kind='stage-execution-intent'").get().count;
    assert.equal(intents, 0);
    assert.ok(db.prepare('PRAGMA user_version').get().user_version < 5);
    db.exec('PRAGMA user_version=4; PRAGMA wal_checkpoint(TRUNCATE);');
  } finally { db.close(); }
  const backup = join(f.parent, 'before-upgrade.sqlite');
  copyFileSync(path, backup);
  const digest = byteDigest(readFileSync(backup));
  await f.start();
  const historical = await eventually(() => f.stage(id), value => value.progress.phase === 'CI_RUNNING');
  assert.deepEqual(historical.request, before.request);
  assert.deepEqual(historical.progress.handle, before.progress.handle);
  assert.equal(historical.continuation, null);
  assert.deepEqual((await f.http('runtime.receipt.read', { requestId: 'historical-start' })).result, originalReceipt.result);
  assert.equal(f.pipelineCount(), 1);
  assert.deepEqual(await f.stop(), [0, null]);
  const observedDatabase = new DatabaseSync(path, { readOnly: true });
  try {
    assert.equal(observedDatabase.prepare('PRAGMA user_version').get().user_version, 4);
    const unexpected = observedDatabase.prepare("SELECT count(*) AS count FROM objects WHERE kind='stage-execution-intent'").get();
    assert.equal(unexpected.count, 0);
  } finally { observedDatabase.close(); }
  copyFileSync(backup, path);
  assert.equal(byteDigest(readFileSync(path)), digest);
  await f.start();
  const restored = await eventually(() => f.stage(id), value => value.progress.phase === 'CI_RUNNING');
  assert.deepEqual(restored.request, before.request);
  assert.deepEqual(restored.progress.handle, before.progress.handle);
  assert.equal(restored.continuation, null);
  assert.equal(f.pipelineCount(), 1);
});
