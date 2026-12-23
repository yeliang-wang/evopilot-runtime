import { timingSafeEqual } from 'node:crypto';
import { join } from 'node:path';
import { canonical, exact, record, reject, slug, string } from '../server/errors.js';
import { authorize, readPrivateJson, tokenDigest, type Principal } from '../server/security.js';
import type { RuntimeStore } from '../server/store.js';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { valueDigest } from '../lifecycle/base.js';
import { inspectInstance } from '../lifecycle/instance.js';
import type { LifecycleInstance } from '../lifecycle/instance.js';
import { requireDigest, type HostBinding } from './host-delegation.js';
import type { Control, HostCapabilities } from './recovery.js';
import type { ScheduledTask } from './scheduler.js';
import type { WorkflowRevision } from './workflow.js';

export const MEMORY_READS=[
  'orchestration.memory.search','orchestration.memory.read','orchestration.retrospective.read',
  'orchestration.adjustment.preview','orchestration.lesson.search'
] as const;
export const MEMORY_WRITES=[
  'orchestration.retrospective.create','orchestration.adjustment.propose','orchestration.adjustment.decide',
  'orchestration.adjustment.apply','orchestration.adjustment.evaluate','orchestration.adjustment.invalidate'
] as const;
export const ORCHESTRATION_READS=[
  ...MEMORY_READS,
  'orchestration.profile.inspect','orchestration.retrospective.inspect','orchestration.workflow.inspect','orchestration.workflow.validate','orchestration.run.inspect',
  'orchestration.operation.inspect','orchestration.budget.preview','orchestration.budget.inspect','orchestration.host.offer'
] as const;
export const ORCHESTRATION_WRITES=[
  ...MEMORY_WRITES,
  'orchestration.profile.test','orchestration.profile.save','orchestration.profile.reconcile',
  'orchestration.workflow.save','orchestration.workflow.activate','orchestration.run.start',
  'orchestration.run.control','orchestration.task.prepare','orchestration.host.claim',
  'orchestration.host.report','orchestration.task.reconcile','orchestration.budget.extend','orchestration.task.retry'
] as const;

export interface Run {
  schema:'runtime-orchestration/v1'; projectId:string; instanceId:string; pinsDigest:string;
  workflowDigest:string; assetDigest:string; authorityDigest:string; principalId:string; principalRevision:number;
  tasks:ScheduledTask[]; control:Control; startedAt:number; automatic:boolean;
}
export interface Allocation {
  taskId:string; tokens:number|null; costMicros:number|null; wallMs:number;
  prompt:string; dataClasses:string[]; maxCalls:number;
}
export interface Permit {
  schema:'runtime-orchestration-permit/v1'; workspaceId:string; projectId:string; instanceId:string;
  principalId:string; principalRevision:number; pinsDigest:string; workflowDigest:string;
  repository:string; baseCommit:string; expiresAt:number; tasks:Allocation[];
}
export function bounded(n:unknown,min=1):number {
  if(!Number.isSafeInteger(n)||Number(n)<min)reject('INVALID_LIMIT','Expected a bounded integer');
  return Number(n);
}
export function lifecycle(store:RuntimeStore,projectId:string,instanceId:string) {
  const raw=store.object(projectId,'lifecycle-instance',slug(instanceId)) as LifecycleInstance|null;
  if(!raw)return reject('INSTANCE_REQUIRED','Create an authorized lifecycle instance first',409);
  const instance=inspectInstance(raw);
  if(instance.pins.projectId!==projectId||instance.id!==instanceId)
    reject('WRONG_SCOPE','Instance belongs to a different project',403);
  return instance;
}
export function privateRecord(store:RuntimeStore,category:string,projectId:string,key:string){
  // Fixed filename, no client paths or lookup outside the protected root.
  const name=valueDigest([store.workspaceId,slug(projectId),key]).slice(7);
  try{return record(readPrivateJson(join(store.root,slug(category)+'-'+name+'.json')));}
  catch{return reject('BINDING_REQUIRED','Current protected '+category+' binding required',409);}
}
export function permit(store:RuntimeStore,actor:Principal,instance:LifecycleInstance,workflow:WorkflowRevision,now:number){
  const projectId=instance.pins.projectId;
  authorize(actor,projectId,'execution.request',now);
  const raw=privateRecord(store,'run-permit',projectId,instance.id);
  exact(raw,['schema','workspaceId','projectId','instanceId','principalId','principalRevision','pinsDigest',
    'workflowDigest','repository','baseCommit','expiresAt','tasks']);
  const p=raw as unknown as Permit;
  if(p.schema!=='runtime-orchestration-permit/v1'||p.workspaceId!==store.workspaceId||p.projectId!==projectId||
      p.instanceId!==instance.id||p.principalId!==actor.id||p.principalRevision!==actor.revision||
      p.pinsDigest!==instance.pinsDigest||p.workflowDigest!==workflow.digest||
      instance.pins.definitionRevisionId!==workflow.effective.definitionRevisionId||
      instance.pins.semanticDigest!==workflow.effective.semanticDigest||
      bounded(p.expiresAt)<=now||!(Date.parse(instance.pins.authorityExpiresAt)>now))
    reject('AUTHORITY_CHANGED','Current instance, workflow and execution permission required',403);
  string(p.repository,4096);
  if(!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(string(p.baseCommit))||!Array.isArray(p.tasks)||
     p.tasks.length!==workflow.effective.tasks.length||containsInlineSecret(canonical(p.tasks)))
    reject('INVALID_PERMIT','Bind exact reviewed code and task allocations');
  for(const task of workflow.effective.tasks){
    const a=p.tasks.find(t=>t.taskId===task.pin.id);
    exact(record(a),['taskId','tokens','costMicros','wallMs','prompt','dataClasses','maxCalls']);
    if(!a)return reject('INVALID_PERMIT','Missing task grant');
    if(a.tokens!==null)bounded(a.tokens);
    if(a.costMicros!==null)bounded(a.costMicros,0);
    if(task.pin.route==='opencode'&&a.tokens===null)reject('TOKEN_LIMIT','OpenCode requires a token ceiling');
    if(!Array.isArray(a.dataClasses))reject('INVALID_PERMIT','Expected data classifications');
    a.dataClasses.forEach(slug); bounded(a.maxCalls); bounded(a.wallMs);string(a.prompt,8192);
    if(a.wallMs>instance.pins.budget.timeoutSeconds*1000)
      reject('INVALID_PERMIT','Allocation exceeds original lifecycle budget',403);
  }
  return p;
}
export function hostContext(store:RuntimeStore,actor:Principal,projectId:string,operationId:string,now:number,sessionProof?:string|string[]) {
  const raw=privateRecord(store,'host-session',projectId,slug(operationId));
  exact(raw,['schema','workspaceId','projectId','operationId','principalId','principalRevision','expiresAt',
    'binding','capabilities','sessionProofDigest']);
  if(typeof sessionProof!=='string'||!/^[a-f0-9]{64}$/.test(sessionProof)||
     typeof raw.sessionProofDigest!=='string'||!/^[a-f0-9]{64}$/.test(raw.sessionProofDigest)||
     !timingSafeEqual(Buffer.from(tokenDigest(sessionProof)),Buffer.from(raw.sessionProofDigest)))
    reject('HOST_SESSION_REQUIRED','Authenticated delegation transport required',403);
  if(raw.schema!=='runtime-host-session/v1'||raw.workspaceId!==store.workspaceId||raw.projectId!==projectId||
     raw.operationId!==operationId||raw.principalId!==actor.id||raw.principalRevision!==actor.revision||
     bounded(raw.expiresAt)<=now)reject('HOST_SCOPE_MISMATCH','Current authenticated host required',403);
  const binding=record(raw.binding) as unknown as HostBinding;
  const capabilities=record(raw.capabilities) as unknown as HostCapabilities;
  exact(record(capabilities),['isolatedContext','attenuatedPermissions']);
  if(typeof capabilities.isolatedContext!=='boolean'||typeof capabilities.attenuatedPermissions!=='boolean')
    reject('INVALID_HOST','Missing capability facts');
  requireDigest(binding.scopeDigest);
  return {binding,capabilities,expiresAt:Number(raw.expiresAt)};
}
export function loadRun(store:RuntimeStore,projectId:string,instanceId:string){
  const run=store.object(projectId,'orchestration-run',slug(instanceId)) as Run|null;
  if(!run)return reject('NOT_FOUND','Orchestration instance not found',404);
  if(run.schema!=='runtime-orchestration/v1'||run.projectId!==projectId||run.instanceId!==instanceId)
    reject('CORRUPT_STATE','Instance scope mismatch',503);
  return run;
}
