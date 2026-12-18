import { requireCurrentBase, valueDigest, type BasePin } from '../lifecycle/base.js';
import { atPath, compileLifecycle, containsInlineSecret, type EffectiveDefinition, type EffectiveNode } from '../lifecycle/compiler.js';
import { canonical, exact, record, reject, slug, string } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';
import type { StoredObject } from '../server/store.js';
import { createBudgetLedger, type BudgetPolicy } from './budget.js';
import { requireDigest } from './host-delegation.js';
import { validateRole, type RoleProfile } from './profiles.js';
import { compileTasks, type ScheduledTask } from './scheduler.js';

const fields = ['definitionRevisionId','roles','tasks','subprocesses','budget'] as const;
const workflowKind = 'orchestration-workflow';
const subprocessKind = 'orchestration-subprocess';
export interface WorkflowDraft {
  schema:'runtime-workflow-draft/v1';
  workspaceId:string;
  projectId:string;
  revision:number;
  input:Record<string,unknown>;
  missing:string[];
  digest:string;
}
export interface WorkflowBase {
  definitionRevisionId:string;
  definition:EffectiveDefinition;
  activationDigest:string;
  readSubprocess:(id:string, version:string)=>unknown;
}
export interface SubprocessPin {
  id:string;
  version:string;
  slot:string;
  extensionIds:string[];
  digest:string;
}
export interface WorkflowEffective {
  base:BasePin;
  definitionRevisionId:string;
  activationDigest:string;
  semanticDigest:string;
  nodes:EffectiveNode[];
  roles:RoleProfile[];
  tasks:ScheduledTask[];
  subprocesses:SubprocessPin[];
  budget:BudgetPolicy;
}
export interface WorkflowRevision {
  schema:'runtime-workflow-revision/v1';
  workspaceId:string;
  projectId:string;
  revision:number;
  draftDigest:string;
  previousDigest:string|null;
  validationDigest:string;
  effective:WorkflowEffective;
  effectiveDigest:string;
  activatedBy:string;
  principalRevision:number;
  activatedAt:number;
  executionAuthorized:false;
  releaseAuthorized:false;
  digest:string;
}

function versionNumber(n:unknown) {
  if (typeof n !== 'number' || !Number.isSafeInteger(n) || n < 1)
    reject('INVALID_REVISION','Expected a positive revision');
  return n;
}
function checkDraft(draft:WorkflowDraft) {
  const {digest,...body} = draft;
  if (body.schema !== 'runtime-workflow-draft/v1' || digest !== valueDigest(body))
    reject('CORRUPT_WORKFLOW','Draft integrity check failed',503);
  versionNumber(body.revision);
}
export function saveWorkflowDraft(workspaceId:string,projectId:string,previous:WorkflowDraft|null,
                                  expectedRevision:number,input:unknown):WorkflowDraft {
  slug(workspaceId);
  slug(projectId);
  if (previous) {
    checkDraft(previous);
    if (previous.workspaceId !== workspaceId || previous.projectId !== projectId)
      reject('WORKFLOW_SCOPE','Draft scope mismatch',403);
  }
  if ((previous?.revision ?? 0) !== expectedRevision)
    reject('REVISION_CONFLICT','Reload the current draft before editing',409);
  const data = record(input);
  exact(data,[],fields);
  if (containsInlineSecret(canonical(data))) reject('INLINE_SECRET','Use protected references');
  const missing = fields.filter(key => !Object.hasOwn(data,key) || data[key] === null ||
    ((key === 'roles' || key === 'tasks') && Array.isArray(data[key]) && !data[key].length));
  const body = {schema:'runtime-workflow-draft/v1' as const, workspaceId,projectId,
    revision:versionNumber(expectedRevision+1),input:structuredClone(data),missing};
  return {...body,digest:valueDigest(body)};
}

// The existing lifecycle service alone activates a Base-backed definition
// after checking its bindings. A draft, caller-supplied graph, or historical
// handoff cannot substitute for that pointer and its exact compiler output.
export function resolveWorkflowBase(projectId:string,read:(kind:string,id:string)=>unknown):WorkflowBase {
  slug(projectId);
  const raw = read('definition-pointer','active');
  if (!raw) reject('DEFINITION_NOT_ACTIVE','Activate the project lifecycle first',409);
  const pointer = record(raw);
  const id = requireDigest(pointer.revisionId);
  requireDigest(pointer.bindingStamp);
  requireDigest(pointer.validationDigest);
  slug(pointer.activatedBy);
  versionNumber(pointer.principalRevision);
  const stored = record(read('definition-revision',id));
  if (stored.schema !== 'runtime-definition-revision/v1' || stored.id !== id || typeof stored.yaml !== 'string' ||
      valueDigest({yaml:stored.yaml,compilation:stored.compilation}) !== id)
    reject('CORRUPT_DEFINITION','Active definition failed integrity checks',503);
  const compilation = compileLifecycle(stored.yaml,projectId);
  if (!compilation.valid || !compilation.effective || valueDigest({yaml:stored.yaml,compilation}) !== id ||
      compilation.effective.semanticDigest !== pointer.semanticDigest)
    reject('DEFINITION_DRIFT','Revalidate the lifecycle against the installed publisher Base',409);
  return {definitionRevisionId:id,definition:compilation.effective,activationDigest:valueDigest(pointer),
    readSubprocess:(name,version) => read(subprocessKind,name+'@'+version)};
}

// A subprocess groups existing, required project checks at one approved slot.
// It cannot supply its own action, dependencies, gate flags or permissions.
function subprocessPins(value:unknown,base:WorkflowBase) {
  if (!Array.isArray(value) || value.length > 64)
    reject('INVALID_SUBPROCESS','Expected a bounded subprocess list');
  const extensions = new Map(base.definition.nodes.filter(n => n.source === 'project').map(n => [n.id,n]));
  const names = new Set<string>(), used = new Set<string>();
  return value.map((entry):SubprocessPin => {
    const item = record(entry);
    exact(item,['id','version','extensionIds']);
    const id = slug(item.id), version = string(item.version,64);
    if (names.has(id) || !/^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$/.test(version) ||
        !Array.isArray(item.extensionIds) || !item.extensionIds.length || item.extensionIds.length > 64)
      reject('INVALID_SUBPROCESS','Provide a unique name, exact version and extension IDs');
    names.add(id);
    const extensionIds = item.extensionIds.map(key => string(key,72)).sort();
    const nodes = extensionIds.map(key => {
      const node = extensions.get(key);
      if (!node || used.has(key) || node.required !== true)
        reject('INVALID_SUBPROCESS','Select each approved project extension at most once');
      used.add(key);
      return node;
    });
    const slot = nodes[0].stage;
    if (nodes.some(node => node.stage !== slot)) reject('CROSS_SLOT_DEPENDENCY','A subprocess must occupy one slot');
    const digest = valueDigest({id,version,slot,nodes});
    const pin = {id,version,slot,extensionIds,digest};
    const prior = base.readSubprocess(id,version);
    if (prior !== null && valueDigest(prior) !== valueDigest(pin))
      reject('SUBPROCESS_VERSION_CONFLICT','Changed subprocesses require a new version',409);
    return pin;
  });
}

// Both inherited phase ceilings remain in force. Shared project totals can
// span many instances, but a single instance may never exceed either ceiling.
function checkBudget(policy:BudgetPolicy,definition:EffectiveDefinition) {
  const instances = [policy.instance,...(policy.overrides ?? []).filter(o => o.kind === 'instance').map(o => o.limit)];
  for (const stage of ['plan','verification']) {
    const limit = record(atPath(definition.semantic,'config.'+stage+'.budget'));
    if (policy.maxRetries >= Number(limit.maxAttempts) ||
        instances.some(l => l.concurrency > Number(limit.maxConcurrency) || l.wallMs > Number(limit.timeoutSeconds)*1000))
      reject('BUDGET_AUTHORITY','Instance policy exceeds the inherited lifecycle limits',403);
  }
}
function changes<T>(old:T[], next:T[], key:(v:T)=>string) {
  const before = new Map(old.map(item => [key(item),valueDigest(item)]));
  const after = new Map(next.map(item => [key(item),valueDigest(item)]));
  return {added:[...after.keys()].filter(id => !before.has(id)),
    removed:[...before.keys()].filter(id => !after.has(id)),
    changed:[...after.keys()].filter(id => before.has(id) && before.get(id) !== after.get(id))};
}
export function validateWorkflow(draft:WorkflowDraft,base:WorkflowBase,previous:WorkflowRevision|null) {
  checkDraft(draft);
  const {projectId,workspaceId,input} = draft;
  if (draft.missing.length) reject('MISSING_FIELD','Complete the workflow before activating',409);
  if (previous) {
    readWorkflowRevision(workspaceId,projectId,previous);
    if (previous.revision >= draft.revision) reject('REVISION_CONFLICT','Select a newer workflow draft',409);
  }
  const {definition,definitionRevisionId,activationDigest} = base;
  if (definition.projectId !== projectId || definitionRevisionId !== requireDigest(input.definitionRevisionId))
    reject('DEFINITION_DRIFT','Select the active definition for this project',409);
  requireCurrentBase(definition.base);
  if (!Array.isArray(input.roles) || !input.roles.length || input.roles.length > 64)
    reject('INVALID_ROLES','Expected one to 64 roles');
  const roles = input.roles.map(validateRole);
  const tasks = compileTasks(input.tasks,roles);
  const budget = createBudgetLedger(workspaceId,projectId,input.budget as BudgetPolicy).policy;
  checkBudget(budget,definition);
  const effective:WorkflowEffective = {base:definition.base,definitionRevisionId,activationDigest,
    semanticDigest:definition.semanticDigest,nodes:structuredClone(definition.nodes),roles,tasks,
    subprocesses:subprocessPins(input.subprocesses,base),budget};
  const old = previous?.effective;
  const diff = {previousDigest:previous?.digest ?? null,
    definitionChanged:old?.definitionRevisionId !== definitionRevisionId,
    budgetChanged:!old || valueDigest(old.budget) !== valueDigest(budget),
    roles:changes(old?.roles ?? [],roles,r => r.id),
    tasks:changes(old?.tasks ?? [],tasks,t => t.pin.id),
    subprocesses:changes(old?.subprocesses ?? [],effective.subprocesses,s => s.id)};
  const effectiveDigest = valueDigest(effective);
  const validationDigest = valueDigest({draftDigest:draft.digest,effectiveDigest,diff});
  return {effective,effectiveDigest,diff,validationDigest};
}
export function activateWorkflow(draft:WorkflowDraft,base:WorkflowBase,previous:WorkflowRevision|null,
                                 validationDigest:string,actor:Principal,nowMs:number):WorkflowRevision {
  authorize(actor,draft.projectId,'definition.activate',nowMs);
  if (!Number.isSafeInteger(nowMs) || nowMs < 0 || !Number.isFinite(Date.parse(actor.expiresAt)))
    reject('FORBIDDEN','A current activation principal is required',403);
  const preview = validateWorkflow(draft,base,previous);
  if (preview.validationDigest !== requireDigest(validationDigest))
    reject('VALIDATION_STALE','Review this exact workflow and current bindings again',409);
  const body = {schema:'runtime-workflow-revision/v1' as const, workspaceId:draft.workspaceId,projectId:draft.projectId,
    revision:draft.revision,draftDigest:draft.digest,previousDigest:previous?.digest ?? null,validationDigest,
    effective:preview.effective,effectiveDigest:preview.effectiveDigest,activatedBy:slug(actor.id),
    principalRevision:versionNumber(actor.revision),activatedAt:nowMs,
    executionAuthorized:false as const,releaseAuthorized:false as const};
  return {...body,digest:valueDigest(body)};
}
export function workflowObjects(active:WorkflowRevision):StoredObject[] {
  readWorkflowRevision(active.workspaceId,active.projectId,active);
  return [{kind:workflowKind,id:'active',value:active},{kind:workflowKind,id:active.digest,value:active},
    ...active.effective.subprocesses.map(pin => ({kind:subprocessKind,id:pin.id+'@'+pin.version,value:pin}))];
}

// Historical pins are read against their own bytes. Only creation consults
// the current activation. Instance progress must be separate from this pin.
export function readWorkflowRevision(workspaceId:string,projectId:string,stored:unknown):WorkflowRevision {
  if (!stored) reject('WORKFLOW_NOT_ACTIVE','Activate a project workflow first',409);
  const revision = record(stored) as unknown as WorkflowRevision;
  const {digest,...body} = revision;
  if (body.workspaceId !== slug(workspaceId) || body.projectId !== slug(projectId))
    reject('WORKFLOW_SCOPE','Wrong workflow project or workspace',403);
  if (body.schema !== 'runtime-workflow-revision/v1' || body.executionAuthorized !== false ||
      body.releaseAuthorized !== false || digest !== valueDigest(body) ||
      body.effectiveDigest !== valueDigest(body.effective))
    reject('CORRUPT_WORKFLOW','Workflow revision integrity check failed',503);
  return structuredClone(revision);
}
export function pinWorkflow(active:WorkflowRevision,base:WorkflowBase):WorkflowRevision {
  const copy = readWorkflowRevision(active.workspaceId,base.definition.projectId,active);
  const {effective} = copy;
  if (effective.definitionRevisionId !== base.definitionRevisionId || effective.activationDigest !== base.activationDigest ||
      effective.semanticDigest !== base.definition.semanticDigest || valueDigest(effective.nodes) !== valueDigest(base.definition.nodes))
    reject('DEFINITION_DRIFT','Revalidate and activate a workflow for the current definition',409);
  for (const pin of effective.subprocesses) {
    if (valueDigest(base.readSubprocess(pin.id,pin.version)) !== valueDigest(pin))
      reject('SUBPROCESS_DRIFT','The pinned subprocess no longer matches its stored version',409);
  }
  return copy;
}
