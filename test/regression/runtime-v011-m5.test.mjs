import assert from 'node:assert/strict';
import { mkdtempSync, realpathSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { RuntimeStore } from '../../dist/server/store.js';
import { createDefinitionService } from '../../dist/lifecycle/service.js';
import { loadPublisherBase, valueDigest } from '../../dist/lifecycle/base.js';
import { extension, lifecycle, syntheticBindings, yaml } from '../fixtures/lifecycle-v090.mjs';
import {
  saveWorkflowDraft, resolveWorkflowBase, validateWorkflow, activateWorkflow, workflowObjects,
  readWorkflowRevision, pinWorkflow,
} from '../../dist/orchestration/workflow.js';

const workspaceId = 'fixture', projectId = 'alpha';
const actor = {id:'owner',revision:1,expiresAt:'2099-01-01T00:00:00Z',projects:[projectId],
  permissions:['read','draft.write','definition.activate']};
const kind = 'orchestration-workflow';
function source() {
  const data = lifecycle();
  data.extensions = [extension('check'),extension('review','after-plan',['project.check'],'review'),
    extension('candidate','candidate-checks')];
  return data;
}
function input(definitionRevisionId) {
  const limit = {concurrency:1,tokens:1000,costMicros:null,wallMs:1000};
  return {definitionRevisionId,
    roles:[{id:'architect',route:'host-subagent',profileId:'local',tools:['read'],paths:['src']},
      {id:'developer',route:'opencode',profileId:'shared',tools:['read','edit'],paths:['src']}],
    tasks:[{id:'build',roleId:'developer',purpose:'develop',dependsOn:['design'],writePaths:['src/lib']},
      {id:'design',roleId:'architect',purpose:'design',dependsOn:[],writePaths:[]}],
    subprocesses:[{id:'intake',version:'1.0.0',extensionIds:['project.review','project.check']}],
    budget:{project:limit,instance:limit,role:limit,profile:limit,credential:limit,maxRetries:0,failureThreshold:3}};
}

// Use the installed publisher Base and original v0.10 activation service.
// Only the external binding checks are substituted by the synthetic fixture.
function fixture(t) {
  const root = mkdtempSync(join(realpathSync(tmpdir()),'runtime-workflow-'));
  let sequence = 0, store = new RuntimeStore(root,workspaceId);
  t.after(() => {store.close(); rmSync(root,{recursive:true,force:true});});
  const read = (type,id) => store.object(projectId,type,id);
  const base = () => resolveWorkflowBase(projectId,read);
  const draft = () => read(kind,'draft');
  const active = () => read(kind,'active') ? readWorkflowRevision(workspaceId,projectId,read(kind,'active')) : null;
  const id = () => 'request-'+(++sequence);
  const write = (permission,operation,input,callback) =>
    store.mutate(actor,{projectId,operation,input,requestId:id(),permission,expectedRevision:store.revision(projectId)},
      callback,() => actor);
  return {read,base,draft,active,
    async define(data=source()) {
      const service = createDefinitionService(store,syntheticBindings().provider);
      const input = {yaml:yaml(data)};
      const preview = await service.read(actor,projectId,'lifecycle.definition.validate',input);
      const receipt = await service.write(actor,projectId,'lifecycle.definition.save-and-activate',
        {...input,validationDigest:preview.validationDigest},id(),store.revision(projectId),() => actor);
      return receipt.result;
    },
    save(data,expectedRevision=draft()?.revision ?? 0) {
      write('draft.write','workflow.save',data,() => {
        const value = saveWorkflowDraft(workspaceId,projectId,draft(),expectedRevision,data);
        return {objects:[{kind,id:'draft',value}],value:{digest:value.digest},event:{type:'draft-saved',data:{digest:value.digest}}};
      });
      return draft();
    },
    activate(validationDigest) {
      write('definition.activate','workflow.activate',{validationDigest},() => {
        const revision = activateWorkflow(draft(),base(),active(),validationDigest,actor,Date.now());
        const result = {digest:revision.digest};
        return {objects:workflowObjects(revision),value:result,event:{type:'workflow-activated',data:result}};
      });
      return active();
    },
    restart() { store.close(); store = new RuntimeStore(root,workspaceId); },
  };
}

test('CFG-01 incomplete drafts round trip, while neither an absent nor incomplete Base can activate', async t => {
  const f = fixture(t);
  assert.throws(f.base,{code:'DEFINITION_NOT_ACTIVE'});
  const incomplete = source();
  delete incomplete.config.implementation.defaultBranch;
  assert.equal((await f.define(incomplete)).status,'BLOCKED');
  assert.throws(f.base,{code:'DEFINITION_NOT_ACTIVE'});
  const definition = await f.define();
  assert.equal(definition.status,'ACTIVE');
  const data = input(definition.activeRevisionId);
  delete data.roles;
  const draft = f.save(data);
  assert.deepEqual(draft.missing,['roles']);
  assert.throws(() => f.activate(valueDigest('unreviewed')),{code:'MISSING_FIELD'});
  f.restart();
  assert.deepEqual(f.draft(),draft);
  assert.equal(f.active(),null);
  assert.throws(() => f.save({...data,unknownYamlField:true}),{code:'INVALID_FIELDS'});
  assert.throws(() => f.save({...data,roles:[{apiKey:'secret'}]}),{code:'INLINE_SECRET'});
  assert.deepEqual(f.draft(),draft);
});

test('CFG-02 activated subprocess inherits every Base gate, check, dependency and exact action', async t => {
  const f = fixture(t);
  const definition = await f.define();
  const draft = f.save(input(definition.activeRevisionId));
  const base = f.base();
  const preview = validateWorkflow(draft,base,null);
  assert.equal(preview.effective.base.digest,loadPublisherBase().pin.digest);
  assert.deepEqual(preview.diff.subprocesses.added,['intake']);
  assert.deepEqual(preview.effective.tasks.map(t => t.pin.route),['host-subagent','opencode']);
  const activated = f.activate(preview.validationDigest);
  assert.equal(activated.effectiveDigest,preview.effectiveDigest);
  assert.notEqual(activated.effectiveDigest,activated.effective.base.digest);
  assert.deepEqual(activated.effective.nodes,base.definition.nodes);
  const {nodes,subprocesses} = activated.effective;
  const check = nodes.find(n => n.id === 'project.check');
  assert.equal(check.required,true);
  assert.equal(check.action.actionDigest,extension('check').actionDigest);
  assert.deepEqual(check.dependsOn,['plan']);
  assert.ok(nodes.find(n => n.id === 'implementation').dependsOn.includes('project.review'));
  assert.deepEqual(subprocesses[0].extensionIds,['project.check','project.review']);
  assert.equal(subprocesses[0].slot,'after-plan');
  assert.deepEqual(f.read('orchestration-subprocess','intake@1.0.0'),subprocesses[0]);
  assert.equal(activated.executionAuthorized,false);
  assert.equal(activated.releaseAuthorized,false);
  assert.equal(f.read('definition-pointer','active').revisionId,definition.activeRevisionId);
});

test('CFG-03 cyclic tasks, disabled gates, unknown roles, bad slots and expanded execution scopes are rejected', async t => {
  const f = fixture(t);
  const definition = await f.define();
  for (const [code,edit] of [
    ['INVALID_DEPENDENCY',d => d.tasks[1].dependsOn.push('build')],
    ['ROLE_NOT_BOUND',d => {d.tasks[0].roleId='missing';}],
    ['PATH_AUTHORITY',d => d.tasks[0].writePaths.push('other')],
    ['INVALID_FIELDS',d => {d.subprocesses[0].required=false;}],
    ['INVALID_SUBPROCESS',d => {d.subprocesses[0].version='latest';}],
    ['INVALID_SUBPROCESS',d => {d.subprocesses[0].extensionIds=['release-decision'];}],
    ['INVALID_SUBPROCESS',d => d.subprocesses[0].extensionIds.push('project.review')],
    ['CROSS_SLOT_DEPENDENCY',d => d.subprocesses[0].extensionIds.push('project.candidate')],
    ['BUDGET_AUTHORITY',d => {d.budget.maxRetries=1;}],
    ['BUDGET_AUTHORITY',d => {d.budget.instance={...d.budget.instance,wallMs:1001};}],
    ['BUDGET_AUTHORITY',d => {d.budget.overrides=[{kind:'instance',id:'other',limit:{...d.budget.instance,concurrency:2}}];}],
    ['DEFINITION_DRIFT',d => {d.definitionRevisionId=valueDigest('other');}],
  ]) {
    const data = input(definition.activeRevisionId);
    edit(data);
    const saved = f.save(data);
    assert.throws(() => f.activate(valueDigest('unreviewed')),{code});
    assert.deepEqual(f.draft(),saved);
    assert.equal(f.active(),null);
  }
  const badBase = source();
  badBase.extensions[0].dependsOn = ['project.review'];
  const blocked = await f.define(badBase);
  assert.equal(blocked.status,'BLOCKED');
  assert.ok(blocked.issues.some(i => i.code === 'GRAPH_CYCLE'));
  assert.equal(f.base().definitionRevisionId,definition.activeRevisionId);
});

test('CFG-04 stale draft writers, stale previews and expired or read-only owners do not change activation', async t => {
  const f = fixture(t);
  const data = input((await f.define()).activeRevisionId);
  const first = f.save(data);
  const stale = validateWorkflow(first,f.base(),null);
  data.roles[1].profileId = 'new';
  const winner = f.save(data,first.revision);
  assert.throws(() => f.save(first.input,first.revision),{code:'REVISION_CONFLICT'});
  assert.deepEqual(f.draft(),winner);
  assert.throws(() => f.activate(stale.validationDigest),{code:'VALIDATION_STALE'});
  const preview = validateWorkflow(winner,f.base(),null);
  for (const denied of [{permissions:['read']},{projects:['other']},{expiresAt:'2020-01-01T00:00:00Z'}])
    assert.throws(() => activateWorkflow(winner,f.base(),null,preview.validationDigest,{...actor,...denied},Date.now()),{code:'FORBIDDEN'});
  assert.equal(f.active(),null);
  f.activate(preview.validationDigest);
  assert.throws(() => f.activate(preview.validationDigest),{code:'REVISION_CONFLICT'});
});

test('CFG-05 later active versions cannot replace an earlier instance snapshot or redefine a subprocess version', async t => {
  const f = fixture(t);
  const original = input((await f.define()).activeRevisionId);
  const first = f.activate(validateWorkflow(f.save(original),f.base(),null).validationDigest);
  const pinned = pinWorkflow(first,f.base());
  const next = structuredClone(original);
  next.roles[1].profileId = 'other';
  next.subprocesses = [];
  const preview = validateWorkflow(f.save(next),f.base(),f.active());
  assert.deepEqual(preview.diff.roles.changed,['developer']);
  assert.deepEqual(preview.diff.tasks.changed,['build']);
  assert.deepEqual(preview.diff.subprocesses.removed,['intake']);
  const second = f.activate(preview.validationDigest);
  f.restart();
  const later = pinWorkflow(f.active(),f.base());
  assert.notEqual(pinned.digest,later.digest);
  assert.equal(second.previousDigest,pinned.digest);
  assert.deepEqual(readWorkflowRevision(workspaceId,projectId,f.read(kind,pinned.digest)),pinned);
  assert.equal(pinned.effective.roles[1].profileId,'shared');
  assert.equal(later.effective.roles[1].profileId,'other');
  const changed = source();
  changed.extensions[0].evidenceMappingRef = 'binding:changed';
  original.definitionRevisionId = (await f.define(changed)).activeRevisionId;
  assert.throws(() => pinWorkflow(f.active(),f.base()),{code:'DEFINITION_DRIFT'});
  const invalid = f.save(original);
  assert.throws(() => validateWorkflow(invalid,f.base(),second),{code:'SUBPROCESS_VERSION_CONFLICT'});
  original.subprocesses[0].version = '1.0.1';
  const third = f.activate(validateWorkflow(f.save(original),f.base(),second).validationDigest);
  assert.notEqual(third.effective.subprocesses[0].digest,pinned.effective.subprocesses[0].digest);
  assert.deepEqual(readWorkflowRevision(workspaceId,projectId,f.read(kind,pinned.digest)),pinned);
});

test('Stored scope and integrity checks catch altered source, removed subprocess, changed roles and foreign snapshots', async t => {
  const f = fixture(t);
  const draft = f.save(input((await f.define()).activeRevisionId));
  const active = f.activate(validateWorkflow(draft,f.base(),null).validationDigest);
  const missing = resolveWorkflowBase(projectId,(kind,id) => kind === 'orchestration-subprocess' ? null : f.read(kind,id));
  assert.throws(() => pinWorkflow(active,missing),{code:'SUBPROCESS_DRIFT'});
  assert.throws(() => resolveWorkflowBase(projectId,(kind,id) => {
    const stored = f.read(kind,id);
    if (kind === 'definition-revision') stored.yaml += '\n';
    return stored;
  }),{code:'CORRUPT_DEFINITION'});
  assert.throws(() => readWorkflowRevision('other',projectId,active),{code:'WORKFLOW_SCOPE'});
  assert.throws(() => readWorkflowRevision(workspaceId,'beta',active),{code:'WORKFLOW_SCOPE'});
  draft.input.tasks[0].roleId = 'other';
  assert.throws(() => saveWorkflowDraft(workspaceId,projectId,draft,1,{}),{code:'CORRUPT_WORKFLOW'});
  const copy = pinWorkflow(active,f.base());
  copy.effective.tasks[0].pin.roleId = 'other';
  assert.throws(() => readWorkflowRevision(workspaceId,projectId,copy),{code:'CORRUPT_WORKFLOW'});
  assert.deepEqual(active,f.active());
});
