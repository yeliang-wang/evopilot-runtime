// Synthetic-only Runtime child, with real GitLab protocol and native CI stages.
import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { compileLifecycle } from '../../dist/lifecycle/compiler.js';
import { valueDigest } from '../../dist/lifecycle/base.js';
import { pinInstance, requestStage, recordStageOutcome, requiredChecksDigest } from '../../dist/lifecycle/instance.js';
import { createCiStageAdapter } from '../../dist/adapters/stages.js';
import { gitlabClient } from '../../dist/adapters/gitlab.js';
import { initializeCredentials, tokenDigest } from '../../dist/server/security.js';
import { ServiceError } from '../../dist/server/errors.js';
import { startRuntimeServer } from '../../dist/server/http.js';
import { RuntimeStore } from '../../dist/server/store.js';
import { nativeSha256, NATIVE_CONTRACT_DIGEST } from '../../vendor/compatibility/v1/native.mjs';
import { lifecycle, syntheticBindings, syntheticSourceTree, yaml } from './lifecycle-v090.mjs';

export const projectId = 'sample-service';
export const workspaceId = 'synthetic';
export const instanceId = 'sample-release';
export const repositoryId = '42';
export const commit = 'a'.repeat(40);
export const sourceControlFile = 'current-source.json';
export const authorityControlFile = 'current-authority.json';
export const inputControlFile = 'current-input.json';
export const ownerControlFile = 'current-owner.json';
const bindingRef = 'binding:synthetic/ci';
const expiresAt = '2090-01-01T00:00:00Z';
const toolchainLockDigest = valueDigest('synthetic lock');
const effectiveConfigDigest = valueDigest({ params: {} });

function binding() {
  return { ref: bindingRef, workspaceId, projectId, provider: 'gitlab', host: 'https://gitlab.example.test',
    repository: 'synthetic/sample-service', repositoryId, defaultBranch: 'main',
    credentialRef: 'credential:synthetic/ci', pipelinePath: '.gitlab-ci.yml', runner: '56', revision: 1, expiresAt };
}
function references() {
  return Object.fromEntries(['ontology', 'harness'].map(owner => [owner, {
    product: owner, id: 'synthetic-' + owner, version: '1.0.0', specVersion: 'v1', visibility: 'private',
    digest: nativeSha256(owner), standardDigest: nativeSha256(owner + 'standard'),
    standardLockDigest: nativeSha256(owner + 'lock'), producer: { product: owner, version: '0.3.0' },
    contractDigest: NATIVE_CONTRACT_DIGEST,
  }]));
}
const json = (path, data) => writeFileSync(path, JSON.stringify(data), { mode: 0o600 });
const read = path => JSON.parse(readFileSync(path, 'utf8'));

export function seed(root, token, { maxAttempts = 2 } = {}) {
  const principal = { id: 'executor', projects: [projectId], permissions: ['read', 'execution.request'], revision: 1, expiresAt };
  initializeCredentials(root, workspaceId, [{ ...principal, tokenDigest: tokenDigest(token) }]);
  const data = lifecycle('gitlab', projectId);
  const platform = binding();
  Object.assign(data.config.implementation, {
    provider: platform.provider, host: platform.host, repository: platform.repository,
    repositoryId: platform.repositoryId, defaultBranch: platform.defaultBranch,
  });
  const budget = { timeoutSeconds: 180, maxAttempts, maxConcurrency: 2, maxLoops: 1 };
  for (const stage of ['plan', 'verification']) data.config[stage].budget = { ...budget };
  const assets = references();
  const owners = [], resources = [];
  function add(ref, role, definition) {
    resources.push({ ref, workspaceId, projectId, role, revision: 1, expiresAt, definition });
  }
  for (const [owner, reference] of Object.entries(assets)) {
    Object.assign(data.assets[owner], { id: reference.id, version: reference.version,
      digest: reference.digest, visibility: reference.visibility });
    owners.push({ ref: data.assets[owner].adapterRef, owner, packageRoot: root, workspaceRoot: root, workspaceId, projects: [projectId] });
    add(data.assets[owner].mappingRef, 'assets.' + owner + '.mappingRef',
      { kind: 'asset-map', owner, reference, assessmentId: owner === 'ontology' ? 'synthetic' : null, evidenceOrigin: 'SYNTHETIC' });
  }
  for (const [stage, field, purpose] of [['candidate', 'buildWorkflowRef', 'build'], ['verification', 'verifyWorkflowRef', 'verify']]) {
    add(data.config[stage][field], 'config.' + stage + '.' + field,
      { kind: 'workflow', platformRef: bindingRef, purpose, outputContract: 'runtime-ci/v1' });
  }
  const credentials = [{ ref: platform.credentialRef, workspaceId, projectId, provider: platform.provider,
    host: platform.host, tokenFile: join(root, 'unused-token'), revision: 1, expiresAt }];
  json(join(root, 'integrations.json'), { schema: 'runtime-integrations/v1', workspaceId, revision: 1, owners, resources, platforms: [platform], credentials });
  const compilation = compileLifecycle(yaml(data), projectId);
  assert.ok(compilation.effective, JSON.stringify(compilation.issues));
  const definition = compilation.effective;
  const authority = {
    projectId, instanceId, definitionRevisionId: valueDigest('synthetic definition'),
    semanticDigest: definition.semanticDigest, requirementsDigest: requiredChecksDigest(definition),
    goalRef: 'synthetic:goal', targetRef: 'synthetic:target', loopRef: 'synthetic:loop',
    budget, evidenceRef: 'synthetic:approved-execution', revision: 'one',
    expiresAt: new Date(Date.now() + 240_000).toISOString(),
  };
  json(join(root, authorityControlFile), authority);
  json(join(root, sourceControlFile), { commit, evidenceRef: 'synthetic:source-review' });
  json(join(root, inputControlFile), { revision: 'synthetic-original' });
  json(join(root, ownerControlFile), {});
  let instance = pinInstance(instanceId, authority.definitionRevisionId, definition, authority);
  const prerequisites = [];
  for (const stageId of ['scope', 'plan', 'implementation']) {
    const id = 'fixture-' + stageId;
    instance = requestStage(instance, stageId, id, { authority, bindingsCurrent: true });
    const outcome = {
      requestId: id, inputDigest: instance.stages[stageId].inputDigest, receiptRef: 'synthetic:prerequisite/' + stageId,
      status: 'COMPLETE', expiresAt: authority.expiresAt,
      checks: definition.nodes.find(node => node.id === stageId).checks.map(checkId =>
        ({ id: checkId, status: 'PASS', evidenceRef: 'synthetic:prerequisite/' + checkId })),
    };
    const plan = { adapterId: 'synthetic-prerequisite', adapterDigest: valueDigest('synthetic-prerequisite'),
      action: 'base.' + stageId, bindingDigest: valueDigest('synthetic binding'), parameters: {} };
    const requestedAt = instance.stages[stageId].requestedAt;
    const request = { schema: 'runtime-stage-request/v1', id, workspaceId, projectId, instanceId, stageId,
      pinsDigest: instance.pinsDigest, inputDigest: outcome.inputDigest, bindingStamp: valueDigest('synthetic bindings'),
      authorityRef: authority.evidenceRef, releaseAuthorityRef: null, initiatedBy: { id: principal.id, revision: principal.revision },
      plan, planDigest: valueDigest(plan), requestedAt, deadlineAt: authority.expiresAt };
    const observation = { requestId: id, inputDigest: outcome.inputDigest, adapterDigest: plan.adapterDigest,
      phase: 'COMPLETE', handle: null, outcome };
    prerequisites.push({ kind: 'stage-request', id, value: { ...request, digest: valueDigest(request) } },
      { kind: 'stage-progress', id, value: { requestId: id, phase: 'COMPLETE', terminal: true, handle: null,
        observation, observationRef: null, reason: null, observedAt: requestedAt } });
    instance = recordStageOutcome(instance, stageId, outcome);
  }
  const store = new RuntimeStore(root, workspaceId);
  try {
    store.mutate(principal, { projectId, operation: 'synthetic.bootstrap', requestId: 'seed', expectedRevision: 0,
      input: { synthetic: true }, permission: 'read' }, () => ({
      value: { synthetic: true },
      objects: [{ kind: 'lifecycle-instance', id: instanceId, value: instance },
        { kind: 'instance-authority', id: instanceId, value: { evidenceRef: authority.evidenceRef } }, ...prerequisites],
      event: { type: 'synthetic-bootstrap', data: {} },
    }));
  } finally { store.close(); }
  return { definition, authority };
}

function syntheticOwners(root, config) {
  const assets = references();
  return Object.fromEntries(config.owners.map(owner => {
    const kind = owner.owner;
    return [owner.ref, {
      owner: kind, workspaceId,
      capabilities: () => ({ registrationDigest: valueDigest({ kind, synthetic: true }) }),
      async readPackage() {
        if (kind === 'ontology') return { package: { manifest: { entrypoints: { cases: 'cases.json' } },
          files: { 'cases.json': JSON.stringify({ cases: [{ id: 'positive', requirementIds: ['scope'] }] }) } } };
        const validation = { reference: assets.harness, qualityStatus: 'PASS', effectiveConfigDigest };
        return { validation: { ...validation, reportDigest: nativeSha256(validation) },
          package: { manifest: { entrypoints: { coverage: 'coverage.json' } }, files: {
            'coverage.json': JSON.stringify({ requirements: [{ id: 'requirement', ruleIds: ['requirement'], caseIds: ['positive'] }] }),
          } } };
      },
      async read(_actor, _project, request) {
        if (request.operation === 'workspace.inspect') return { revision: 0 };
        if (read(join(root, ownerControlFile)).hideReceipt === kind) {
          throw new ServiceError('NOT_FOUND', 'Synthetic owner receipt is temporarily unavailable', 404);
        }
        const path = join(root, 'synthetic-owner-' + valueDigest(request.input.requestId).slice(7) + '.json');
        try { return read(path); }
        catch (error) {
          if (error.code === 'ENOENT') throw new ServiceError('NOT_FOUND', 'Synthetic owner receipt missing', 404);
          throw error;
        }
      },
      async mutate(_actor, _project, request) {
        const pairs = kind === 'ontology' ? [['scope', 'positive']] :
          [['requirement', 'positive'], ['requirement', 'actual-observation']];
        const criteria = pairs.map(([criterionId, variantId]) =>
          ({ criterionId, variantId, status: 'PASS', evidenceDigest: valueDigest([criterionId, variantId]) }));
        const body = { context: request.input.context, toolchainLockDigest, criteria, ...(kind === 'ontology'
          ? { status: 'CONFORMS', packageDigest: assets.ontology.digest, standardPins: {
            standardDigest: assets.ontology.standardDigest, standardLockDigest: assets.ontology.standardLockDigest,
          } }
          : { reference: assets.harness, qualityStatus: 'PASS', executionStatus: 'SUCCEEDED',
            observationDigest: nativeSha256(request.input.observation), effectiveConfigDigest }) };
        const { operation, scope, input, requestId } = request;
        const receipt = { requestId, operation, scope, requestDigest: nativeSha256({ operation, scope, input }),
          result: { ...body, reportDigest: nativeSha256(body) } };
        const path = join(root, 'synthetic-owner-' + valueDigest(requestId).slice(7) + '.json');
        // A duplicate provider mutation with the same native identity fails the fixture.
        writeFileSync(path, JSON.stringify(receipt), { mode: 0o600, flag: 'wx' });
        if (read(join(root, ownerControlFile)).loseResponse === kind) {
          throw new ServiceError('SYNTHETIC_OWNER_RESPONSE_LOST', 'Synthetic owner applied its action before response loss', 503);
        }
        return receipt;
      },
    }];
  }));
}

// Exercise a genuine historical request without introducing current intent
// records or rewriting their ledger. The current Runtime retains native v1 reads.
function historicalAdapter(adapter) {
  const id = 'runtime-ci-owner-stage-v1';
  const adapterDigest = valueDigest({
    id, stages: ['implementation', 'candidate', 'verification'], source: 'verified-exact-commit/v1',
    candidate: 'immutable-archive-consumption/v1', workflow: 'runtime-ci/v1', owners: 'native/v1',
    observation: 'runtime-ci-owner-values/v1', continuation: 'explicit-original-request/v1',
  });
  return { ...adapter, async prepare(...args) {
    const plan = await adapter.prepare(...args);
    const { sourceTree, sourceScope, ...parameters } = plan.parameters;
    return { ...plan, adapterId: id, adapterDigest, parameters, bindingDigest: valueDigest(parameters) };
  } };
}

async function main() {
  const [root, ciOrigin, killRequest = '-', clockOffset = '0'] = process.argv.slice(2);
  const configPath = join(root, 'integrations.json');
  const config = read(configPath);
  const platform = binding();
  const localCI = new URL(ciOrigin);
  assert.equal(localCI.protocol, 'http:');
  assert.equal(localCI.hostname, '127.0.0.1');
  assert.ok(localCI.port);
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (target, options) => {
    const url = new URL(target);
    assert.equal(url.origin, platform.host, 'Synthetic worker has no external provider route');
    return originalFetch(localCI.origin + url.pathname + url.search, options);
  };
  const originalNow = Date.now;
  Date.now = () => originalNow() + Number(clockOffset);
  if (!['-', '@legacy'].includes(killRequest)) {
    const mutate = RuntimeStore.prototype.mutate;
    RuntimeStore.prototype.mutate = function (actor, request, ...args) {
      const receipt = mutate.call(this, actor, request, ...args);
      const hitAcceptance = request.requestId === killRequest &&
        ['lifecycle.stage.request', 'lifecycle.stage.advance'].includes(request.operation);
      const hitClaim = killRequest === '@claim' && request.operation === 'lifecycle.stage.intent.record' &&
        request.input.state === 'CLAIMED';
      if (hitAcceptance || hitClaim) process.kill(process.pid, 'SIGKILL');
      return receipt;
    };
  }
  const client = { ...gitlabClient(platform, async () => 'synthetic-only-gitlab-credential'),
    sourceTree: async (_actor, selected) => syntheticSourceTree(platform, selected.commit) };
  const bindings = syntheticBindings();
  const bindingProvider = (...args) => {
    bindings.state.revision = read(join(root, inputControlFile)).revision;
    return bindings.provider(...args);
  };
  const owners = syntheticOwners(root, config);
  const authority = async ref => {
    const current = read(join(root, authorityControlFile));
    if (current?.evidenceRef !== ref) return null;
    return current;
  };
  const server = await startRuntimeServer({ stateRoot: root, workspaceId }, bindingProvider, authority, undefined, store => {
    const adapter = createCiStageAdapter(store, configPath, {
      platform: () => client, owner: ref => owners[ref],
      source: async () => read(join(root, sourceControlFile)), toolchainLockDigest,
    });
    return killRequest === '@legacy' ? historicalAdapter(adapter) : adapter;
  });
  process.stdout.write(JSON.stringify({ url: server.url }) + '\n');
  process.once('SIGTERM', () => { void server.close().then(() => process.exit(0)); });
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) await main();
