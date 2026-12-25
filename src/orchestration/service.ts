import { checkNoPendingEcho, inspectPaidLedger, reconcilePaidCheck, writePaidCheck } from './profile-check.js';
import { createMemoryService } from './memory-service.js';
import { MEMORY_READS, MEMORY_WRITES } from './operations.js';
import { validateRole, modelBilling, authorizeModelChange, type ModelBinding, type ModelScope } from './profiles.js';
import { buildRetrospective } from './retrospective.js';
import { profileMetadataEndpoint, checkProfileConnection, runOpenCode, openCodeProcessDigest, type WorkerReceipt } from './worker.js';
import { randomUUID } from 'node:crypto';
import { join } from 'node:path';
import { valueDigest } from '../lifecycle/base.js';
import { atPath, containsInlineSecret } from '../lifecycle/compiler.js';
import type { DefinitionBindingProvider } from '../lifecycle/bindings.js';
import { canonical, exact, record, reject, slug, string, ServiceError } from '../server/errors.js';
import { authorize, currentPrincipal, ensurePrivateRoot, type Principal, type Permission } from '../server/security.js';
import type { RuntimeStore, MutationResult, StoredObject } from '../server/store.js';
import { pinPublishedAssets } from './assets.js';
import { budgetStatus, retryGrantDigest, grantBudgetRetries, type RetryDecision, readBudgetLedger, budgetUsage, budgetObjects, createBudgetLedger, reserveBudget, settleBudget } from './budget.js';
import { ModelKeyBroker } from './credentials.js';
import { openCodeAvailable, prepareOpenCode, type OpenCodeTask, type OpenCodeIntent } from './executor.js';
import { claimDelegation, observeDelegation, offerDelegation, readDelegation, requireDigest,
  type Delegation, type HostObservation } from './host-delegation.js';
import { cancelUnclaimed, readOperation, prepareOperation, operationObject, claimOperation, observeOperation, recoveryAction,
  type ExternalFact, type Operation } from './journal.js';
import { bounded, hostContext, lifecycle, loadRun, permit, privateRecord,
  ORCHESTRATION_WRITES, type Run, type Permit } from './operations.js';
import { agentIdentity, assertReusable, initialControl, intervene, outstanding, type ChangeReadback, type HostUse, type Intervention } from './recovery.js';
import { freshProgress, schedulingDecision, taskInput, verifySubmission, overlaps, unresolved, type ScheduledTask } from './scheduler.js';
import { cleanupTaskWorkspace, initialCandidateDigest, verifyIntegratedCandidate, inspectRepository, createTaskWorkspace, inspectTaskWorkspace, prepareWorkspaceMerge, type TaskWorkspace, type WorkspaceManifest } from './workspace.js';
import { activateWorkflow, pinWorkflow, readWorkflowRevision, resolveWorkflowBase, saveWorkflowDraft, validateWorkflow,
  workflowObjects, type WorkflowDraft, type WorkflowRevision } from './workflow.js';

const wf='orchestration-workflow',runs='orchestration-run',hosts='orchestration-host',trees='orchestration-tree';
const obj=(kind:string,id:string,value:unknown):StoredObject=>({kind,id,value});
const runObject=(r:Run)=>obj(runs,r.instanceId,r);
const mutation=(type:string,data:Record<string,unknown>,objects:StoredObject[]):MutationResult=>
  ({objects,value:{...data,releaseAuthorized:false},event:{type,data}});
const permission=(op:string):Permission=>
  ['orchestration.adjustment.decide','orchestration.adjustment.evaluate','orchestration.adjustment.invalidate'].includes(op)?'decision.record':
  op==='orchestration.budget.extend'||op==='orchestration.profile.reconcile'?'decision.record':op==='orchestration.workflow.save'?'draft.write':
  op==='orchestration.workflow.activate'?'definition.activate':'execution.request';
function taskById(run:Run,id:string){
  return run.tasks.find(t=>t.pin.id===id)??reject('NOT_FOUND','Task not found in this instance',404);
}
function locate(run:Run,op:Operation){
  const task=taskById(run,op.intent.taskId);
  if(task.progress.attemptId!==op.intent.attemptId||op.intent.inputDigest!==task.progress.inputDigest||
     task.progress.generation!==op.intent.generation)reject('STALE_ATTEMPT','Read original attempt',409);
  return task;
}
function checkOwner(r:Run,a:Principal) {
  if(a.id!==r.principalId||a.revision!==r.principalRevision)reject('AUTHORITY_CHANGED','Original execution identity required',403);
}
function active(r:Run){
  if(r.control.state!=='ACTIVE')reject('DISPATCH_FROZEN','Instance not accepting work',409);
}
export interface OrchestrationDependencies {
  bindings?:DefinitionBindingProvider;
  admit:(actor:Principal,projectId:string,instanceId:string)=>Promise<unknown>;
}
export function createOrchestrationService(store:RuntimeStore,deps:OrchestrationDependencies){
  const ws=store.workspaceId;
  const broker=new ModelKeyBroker(store.root,ws);
  const get=(projectId:string)=>(kind:string,id:string)=>store.object(projectId,kind,id);
  const ledger=(p:string)=>readBudgetLedger(ws,p,get(p));
  const base=(p:string)=>resolveWorkflowBase(p,get(p));
  const workflow=(p:string,id='active')=>readWorkflowRevision(ws,p,store.object(p,wf,id));
  const previous=(p:string)=>store.object(p,wf,'active')?workflow(p):null;
  const draft=(p:string)=>store.object(p,wf,'draft') as WorkflowDraft|null;
  const mustDraft=(p:string)=>draft(p)??reject('DRAFT_REQUIRED','Save the workflow first',409);
  const tree=(p:string,id:string)=>(store.object(p,trees,id) as TaskWorkspace|null)??reject('TREE_MISSING','Original worktree required',409);
  const delegation=(p:string,id:string)=>readDelegation((store.object(p,hosts,id) as Delegation|null)??
    reject('NOT_FOUND','Host delegation not found',404));
  function all<T>(p:string,kind:string){
    let after='';const rows:T[]=[];
    for(;;){
      const page=store.objectsPage(p,kind,after);
      rows.push(...page.map(r=>r.value as T));
      if(page.length<100)return rows;
      after=page.at(-1)!.id;
    }
  }
  async function qualify(actor:Principal,p:string,id:string,w:WorkflowRevision,r?:Run){
    const instance=lifecycle(store,p,id);
    if(!deps.bindings)return reject('BINDINGS_REQUIRED','Published asset verification required',409);
    const admission=record(await deps.admit(actor,p,id));
    if(admission.allowed!==true)reject('STAGE_NOT_ADMITTED','Original plan and implementation admission required',409);
    const assets=await pinPublishedAssets(ws,instance.definition,actor,deps.bindings,r?.assetDigest);
    const grant=permit(store,actor,instance,w,Date.now());
    if(r&&(r.authorityDigest!==valueDigest(grant)||r.pinsDigest!==instance.pinsDigest))
      reject('AUTHORITY_CHANGED','Run bindings changed',403);
    const recovery=admission.recovery?record(admission.recovery):null;
    const deadline=recovery?.deadlineAt===undefined?Number.MAX_SAFE_INTEGER:Date.parse(string(recovery.deadlineAt));
    if(!Number.isFinite(deadline)||deadline<=Date.now())reject('DEADLINE','Run admission expired',409);
    return {grant,assets,instance,deadline};
  }
  function extension(p:string,input:Record<string,unknown>){
    exact(input,['instanceId','taskId','authorizationId','delta']);
    const request={instanceId:slug(input.instanceId),taskId:slug(input.taskId),authorizationId:slug(input.authorizationId),delta:bounded(input.delta)};
    const prior=ledger(p)??reject('NO_BUDGET','Task requires an existing ledger',409);
    const r=loadRun(store,p,request.instanceId),instance=lifecycle(store,p,r.instanceId);
    taskById(r,request.taskId);
    const limit=Math.min(instance.pins.budget.maxAttempts,...['plan','verification'].map(stage=>
      bounded(atPath(instance.definition.semantic,'config.'+stage+'.budget.maxAttempts'))));
    const status=budgetStatus(prior,r.instanceId,request.taskId,Date.now());
    if(status.maxRetries+1+request.delta>limit)reject('BUDGET_AUTHORITY','Increase exceeds original attempts',403);
    return {prior,r,request,subjectDigest:retryGrantDigest(prior,request)};
  }
  function read(actor:Principal,p:string,op:string,input:Record<string,unknown>,sessionProof?:string|string[]):unknown{
    authorize(actor,p,'read');
    if(MEMORY_READS.some(x=>x===op))return memory.read(actor,p,op,input);
    if(op==='orchestration.profile.inspect'){
      exact(input,['role','scope']);
      const role=validateRole(input.role);
      if(role.route==='host-subagent')return {profileId:role.profileId,route:role.route,observedModel:null,verifiedAt:null};
      const binding=broker.resolve(actor,p,role,record(input.scope) as unknown as ModelScope);
      const {profileId,model,observedModel,verifiedAt,provider}=binding,bindingDigest=valueDigest(binding);
      const connection=store.object(p,'orchestration-profile-check',bindingDigest);
      return {profileId,model,observedModel,verifiedAt,provider,route:role.route,liveRequest:false,bindingDigest,
        connection,...inspectPaidLedger(store,p,connection),
        saved:store.object(p,'orchestration-profile-saved',bindingDigest)};
    }
    if(op==='orchestration.retrospective.inspect'){
      exact(input,['instanceId']);const r=loadRun(store,p,slug(input.instanceId)),w=workflow(p,r.workflowDigest);
      const timings=store.taskTimings(actor,p,r.instanceId);
      const attempts=(ledger(p)?.reservations??[]).flatMap(row=>{
        const {taskId,roleId,instanceId,attemptId,operationId}=row.request;
        if(instanceId!==r.instanceId||!row.settlement)return [];
        const {outcome,tokens,costMicros,failureDigest}=row.settlement;
        const timing=timings.get(operationId);
        if(timing&&timing.attemptId!==attemptId)reject('CORRUPT_STATE','Attempt timing does not match the budget ledger',503);
        return [{taskId,roleId,attemptId,operationId,outcome,tokens,costMicros,failureDigest,
          evidenceDigest:valueDigest(store.object(p,'orchestration-proof',operationId)),
          queuedMs:timing?.queuedMs??row.startedAt,startMs:timing?.startMs??null,endMs:timing?.endMs??row.settledAt}];
      });
      return buildRetrospective({workspaceId:ws,projectId:p,instanceId:r.instanceId,baseDigest:w.effective.base.digest,
        policyDigest:valueDigest(w.effective.budget),attempts});
    }
    if(op==='orchestration.workflow.inspect'){exact(input,[]);return {draft:draft(p),active:previous(p),revision:store.revision(p)};}
    if(op==='orchestration.workflow.validate'){exact(input,[]);return validateWorkflow(mustDraft(p),base(p),previous(p));}
    if(op==='orchestration.budget.preview'){
      authorize(actor,p,'decision.record');
      return {subjectDigest:extension(p,input).subjectDigest,authorizationGranted:false};
    }
    if(op==='orchestration.budget.inspect'){
      exact(input,[]);const l=ledger(p);return l?budgetUsage(l,{kind:'project'},Date.now()):null;
    }
    if(op==='orchestration.run.inspect'){
      exact(input,['instanceId']);const run=loadRun(store,p,slug(input.instanceId));
      const l=ledger(p),now=Date.now();
      const status=run.tasks.map(({pin,progress})=>{
        const budget=l?budgetStatus(l,run.instanceId,pin.id,now):null;
        const operationId=progress.attemptId?slug(record(store.object(p,'orchestration-link',progress.attemptId)).operationId):null;
        const issue=issues.get(operationId??valueDigest([p,run.instanceId,pin.id,progress.generation]))??issues.get(valueDigest([p,run.instanceId]))??null;
        return {taskId:pin.id,operationId,budget,issue};
      });
      return {run,status,outstanding:outstanding(run.tasks),releaseAuthorized:false,revision:store.revision(p)};
    }
    exact(input,['operationId']);
    const id=slug(input.operationId),operation=readOperation(store,p,id);
    if(op==='orchestration.operation.inspect'){
      const identity=store.object(p,'orchestration-process',id) as {pid:number;processDigest:string}|null;
      const execution=store.object(p,'orchestration-worker',id) as OpenCodeIntent|null;
      const processMatches=identity&&execution?openCodeProcessDigest(identity.pid,execution)===identity.processDigest:null;
      const recovery=processMatches===false&&operation.state==='RUNNING'?'RECONCILE':recoveryAction(operation,Date.now());
      return {operation,recovery,processMatches,issue:issues.get(id)??null,
        usage:store.object(p,'orchestration-billing',id)};
    }
    if(op!=='orchestration.host.offer')return reject('UNKNOWN_OPERATION','Unknown orchestration read',404);
    authorize(actor,p,'execution.request');
    const d=delegation(p,id),r=loadRun(store,p,d.intent.instanceId);checkOwner(r,actor);locate(r,operation);
    const allowed=(d.state==='CLAIMED'||d.state==='RUNNING')&&operation.state===d.state&&
      locate(r,operation).progress.phase===d.state&&!store.object(p,'orchestration-proof',id);
    if(!allowed||r.control.state!=='ACTIVE'||Date.now()>=(d.leaseUntil??0))return {delegation:d,launch:false};
    const ctx=hostContext(store,actor,p,id,Date.now(),sessionProof);
    if(valueDigest(ctx.binding)!==valueDigest(d.binding))reject('FOREIGN_DELEGATION','Original host required',403);
    const w=workflow(p,r.workflowDigest),grant=permit(store,actor,lifecycle(store,p,r.instanceId),w,Date.now());
    if(r.authorityDigest!==valueDigest(grant))reject('AUTHORITY_CHANGED','Reconcile original permit',403);
    return {delegation:d,directory:tree(p,id).directory,role:w.effective.roles.find(role=>role.id===d.intent.roleId),
      writePaths:taskById(r,d.intent.taskId).pin.writePaths,prompt:grant.tasks.find(t=>t.taskId===d.intent.taskId)!.prompt,
      launch:false,reconcileOriginal:true};
  }
  function dependencies(r:Run,task:ScheduledTask){
    const seen=new Set<string>();
    function visit(id:string){
      if(seen.has(id))return;
      seen.add(id);
      taskById(r,id).pin.dependsOn.forEach(visit);
    }
    task.pin.dependsOn.forEach(visit);
    return r.tasks.filter(t=>seen.has(t.pin.id)).map(t=>{
      if(t.progress.phase!=='VERIFIED'||!t.progress.attemptId)reject('WAITING_DEPENDENCY','Verified dependencies required',409);
      const id=slug(record(store.object(r.projectId,'orchestration-link',t.progress.attemptId)).operationId);
      const manifest=store.object(r.projectId,'orchestration-manifest',t.progress.attemptId) as WorkspaceManifest|null;
      if(!manifest)reject('MANIFEST_MISSING','Original approved manifest required',409);
      return {workspace:tree(r.projectId,id),manifest};
    });
  }
  // A handback never creates a new attempt. Reuse an invalidated success
  // only on the original checkout, after rechecking its complete input chain.
  function restoreVerified(actor:Principal,r:Run,w:WorkflowRevision,task:ScheduledTask,now:number){
    const p=r.projectId;
    const history=ledger(p)??reject('NO_BUDGET','Original task ledger required',409);
    const last=budgetStatus(history,r.instanceId,task.pin.id,now);
    if(last.state!=='SUCCEEDED'||!last.lastAttemptId)
      reject('RECONCILE_REQUIRED','Review original task settlement before resuming',409);
    const attempt=slug(last.lastAttemptId);
    const previous=store.object(p,'orchestration-handback',attempt) as ScheduledTask|null;
    if(!previous||previous.progress.phase!=='VERIFIED'||previous.progress.attemptId!==attempt||
       previous.progress.generation!==task.progress.generation||valueDigest(previous.pin)!==valueDigest(task.pin))
      return reject('RECONCILE_REQUIRED','Original verified attempt required',409);
    const id=slug(record(store.object(p,'orchestration-link',attempt)).operationId);
    const op=readOperation(store,p,id),proof=record(store.object(p,'orchestration-proof',id));
    const reviewer=currentPrincipal(store.root,ws,slug(proof.verifierId));
    if(!reviewer||reviewer.revision!==proof.verifierRevision||reviewer.id===actor.id||
       proof.decision!=='ACCEPT'||bounded(proof.expiresAt)<=now||proof.intentDigest!==op.intentDigest||
       proof.evidenceDigest!==previous.progress.evidenceDigest||op.state!=='SUBMITTED'||
       op.intent.instanceId!==r.instanceId||op.intent.taskId!==task.pin.id||op.intent.attemptId!==attempt||
       op.resultDigest!==previous.progress.resultDigest)
      return reject('REVIEW_REQUIRED','Independent task review is no longer current',409);
    authorize(reviewer,p,'decision.record',now);
    const workspace=tree(p,id),manifest=inspectTaskWorkspace(workspace);
    const parents=dependencies(r,task);
    if(parents.length!==manifest.parentManifestDigests.length||parents.some(parent=>
        !manifest.parentManifestDigests.includes(parent.manifest.manifestDigest)||
        valueDigest(inspectTaskWorkspace(parent.workspace))!==valueDigest(parent.manifest)))
      reject('CANDIDATE_DRIFT','Revalidate changed upstream task output',409);
    if(manifest.manifestDigest!==proof.manifestDigest||
       valueDigest(manifest)!==valueDigest(store.object(p,'orchestration-manifest',attempt)))
      reject('CANDIDATE_DRIFT','Revalidate changed task output',409);
    const role=w.effective.roles.find(role=>role.id===task.pin.roleId)!;
    const grant=permit(store,actor,lifecycle(store,p,r.instanceId),w,now);
    const a=grant.tasks.find(a=>a.taskId===task.pin.id)!;
    const binding=role.route==='host-subagent'?null:
      broker.resolve(actor,p,role,{dataClasses:a.dataClasses,reservedCostMicros:a.costMicros},now);
    const input=taskInput(task,r.tasks,valueDigest({pins:r.pinsDigest,workflow:r.workflowDigest,
      authority:r.authorityDigest,code:r.control.codeDigest,candidate:manifest.inputCandidateDigest,assets:r.assetDigest,binding}));
    if(valueDigest(grant)!==r.authorityDigest||valueDigest(grant.baseCommit)!==r.control.codeDigest||
       input!==op.intent.inputDigest||input!==previous.progress.inputDigest)
      reject('REVIEW_REQUIRED','Original task inputs changed',409);
    task.progress=previous.progress;
  }
  function checkDelivery(actor:Principal,p:string,instanceId:string){
    if(!store.object(p,runs,instanceId))return;
    const r=loadRun(store,p,instanceId);
    checkOwner(r,actor);active(r);
    if(!r.tasks.every(t=>t.progress.phase==='VERIFIED'))reject('TASKS_NOT_VERIFIED','All tasks require independent verification',409);
    const grant=permit(store,actor,lifecycle(store,p,instanceId),workflow(p,r.workflowDigest),Date.now());
    if(valueDigest(grant)!==r.authorityDigest)reject('AUTHORITY_CHANGED','Original run permit required',403);
    const outputs=r.tasks.map(t=>{
      const attempt=t.progress.attemptId!;
      const id=slug(record(store.object(p,'orchestration-link',attempt)).operationId);
      const expected=store.object(p,'orchestration-manifest',attempt) as WorkspaceManifest;
      const actual=inspectTaskWorkspace(tree(p,id));
      if(valueDigest(actual)!==valueDigest(expected))reject('CANDIDATE_DRIFT','Revalidate changed task output',409);
      return actual;
    });
    const changes=outputs.filter(m=>m.changes.length);
    const final=outputs.find(m=>changes.every(change=>m===change||m.parentManifestDigests.includes(change.manifestDigest)));
    if(!final)reject('INTEGRATED_REVIEW_REQUIRED','No verified task covers the complete candidate',409);
    return verifyIntegratedCandidate(grant.repository,final.candidateDigest);
  }
  function readiness(task:ScheduledTask,tasks:ScheduledTask[]){
    // Only inspect the service registration for an otherwise eligible OpenCode task.
    return schedulingDecision(task,tasks,{hostConnected:true,hostDelegation:true,
      get openCodeAvailable(){return openCodeAvailable(store.root,ws);},usableProfiles:[task.pin.profileId]});
  }
  function prepare(actor:Principal,r:Run,w:WorkflowRevision,grant:Permit,task:ScheduledTask,now:number,recoveryDeadline:number,retryId?:string){
    const p=r.projectId;
    active(r);
    const role=w.effective.roles.find(x=>x.id===task.pin.roleId)!;
    const allocation=grant.tasks.find(a=>a.taskId===task.pin.id)!;
    const host=role.route==='host-subagent';
    // Preparation persists an offer only. It never assumes that a host is online.
    const originalAttempt=task.progress.attemptId;
    if(!retryId&&task.progress.phase==='PENDING'&&task.progress.generation!==0)
      reject('RECONCILE_REQUIRED','Revalidate the previous attempt before preparing work',409);
    if(retryId)task.progress=freshProgress(task.progress.generation);
    const decision=readiness(task,r.tasks);
    if(decision==='MISSING_OPENCODE')reject(decision,'Register the approved OpenCode executable before dispatch',409);
    if(decision!=='READY')reject('TASK_NOT_READY','Resolve dependencies or reconcile the previous attempt',409);
    if(all<Run>(p,runs).some(run=>run.tasks.some(t=>unresolved(t.progress.phase)&&overlaps(t.pin.writePaths,task.pin.writePaths))))
      reject('WRITE_CONFLICT','Reconcile existing writers in this project',409);
    const instance=lifecycle(store,p,r.instanceId);
    const expiry=Math.min(grant.expiresAt,Date.parse(instance.pins.authorityExpiresAt),Date.parse(actor.expiresAt),
      Date.parse(instance.createdAt)+instance.pins.budget.timeoutSeconds*1000,recoveryDeadline,
      ...instance.definition.nodes.find(n=>n.id==='implementation')!.dependsOn.map(id=>Date.parse(instance.stages[id].expiresAt!)));
    const wallMs=Math.min(expiry-now,allocation.wallMs);
    if(wallMs<=0)reject('DEADLINE','Run deadline passed',409);
    const scope={dataClasses:allocation.dataClasses,reservedCostMicros:allocation.costMicros};
    const binding=host?null:broker.resolve(actor,p,role,scope,now);
    const old=ledger(p);
    if(old&&valueDigest(old.policy)!==valueDigest(w.effective.budget))reject('BUDGET_DRIFT','Reconcile the project ledger before changing policy',409);
    const attemptId=retryId??randomUUID(),operationId=randomUUID(),generation=task.progress.generation+1;
    const links:StoredObject[]=[];
    if(retryId){
      const previous=old?.reservations.find(row=>row.request.attemptId===originalAttempt);
      if(!previous||previous.settlement?.outcome!=='FAILED'||previous.request.instanceId!==r.instanceId||
        previous.request.taskId!==task.pin.id)reject('RECONCILE_REQUIRED','A settled original failure is required',409);
      const previousId=previous.request.operationId;
      const proof=record(store.object(p,'orchestration-proof',previousId));
      if(binding){
        const before=store.object(p,'orchestration-binding',previousId) as ModelBinding|null;
        if(!before)reject('MODEL_CHANGE','Prior binding unavailable',409);
        if(valueDigest(before)!==valueDigest(binding)){
          const decision=privateRecord(store,'model-decision',p,retryId);
          const approver=currentPrincipal(store.root,ws,slug(decision.principalId));
          if(!approver||approver.id===actor.id)reject('SELF_APPROVAL','Independent model decision required',403);
          const change=authorizeModelChange(approver,{instanceId:r.instanceId,taskId:task.pin.id,
            previousAttemptId:originalAttempt!,attemptId,previous:before,next:binding,reconciledOutcome:'FAILED',
            evidenceDigest:requireDigest(proof.evidenceDigest)},decision,now);
          links.push(obj('orchestration-model-change',attemptId,change));
        }
      }
      links.push(obj('orchestration-retry',attemptId,{previousAttemptId:originalAttempt,previousId,proofDigest:valueDigest(proof)}));
    }
    const ids={workspaceId:ws,projectId:p,instanceId:r.instanceId,taskId:task.pin.id,attemptId,operationId};
    // The approved profile budget is shared. Operation and attempt IDs remain
    // independent so retries and role usage can be reconciled separately.
    const budgetId=binding?valueDigest({workspaceId:ws,projectId:p,policy:w.effective.budget,
      profileId:binding.profileId,bindingId:binding.bindingId,keyRefDigest:binding.keyRefDigest}).slice(7):null;
    const next=reserveBudget(old??createBudgetLedger(ws,p,w.effective.budget),{...ids,roleId:role.id,profileId:role.profileId,
      ...(budgetId?{budgetId}:{}),
      keyRefDigest:binding?.keyRefDigest??null,tokens:allocation.tokens,costMicros:allocation.costMicros,wallMs},now);
    const root=join(store.root,'task-trees');ensurePrivateRoot(root);
    const workspace=createTaskWorkspace({repository:grant.repository,root,baseCommit:grant.baseCommit,projectId:p,
      instanceId:r.instanceId,taskId:task.pin.id,attemptId,writePaths:task.pin.writePaths},dependencies(r,task),binding?'opencode':'host');
    try{
      const inputDigest=taskInput(task,r.tasks,valueDigest({pins:r.pinsDigest,workflow:r.workflowDigest,
        authority:r.authorityDigest,code:r.control.codeDigest,candidate:initialCandidateDigest(workspace),assets:r.assetDigest,binding}));
      const intent={...ids,roleId:role.id,generation,inputDigest,scopeDigest:task.pin.scopeDigest,
        authorityDigest:r.authorityDigest,deadlineMs:next.reservation.deadlineMs};
      const prepared=prepareOperation(store,{...intent,route:role.route});
      const objects=[...prepared.objects,...budgetObjects(next.ledger,old),...links,obj(trees,operationId,workspace)];
      let offerDigest:string;
      if(!binding){
        const d=offerDelegation({...intent,principalId:actor.id,principalRevision:actor.revision,hostId:role.profileId});
        offerDigest=d.intentDigest;objects.push(obj(hosts,operationId,d));
      }else{
        const job:OpenCodeTask={...ids,generation,deadlineMs:intent.deadlineMs,role,scope,binding,directory:workspace.directory,
          writePaths:task.pin.writePaths,prompt:allocation.prompt,maxCalls:allocation.maxCalls,maxTokens:allocation.tokens!};
        const plan=prepareOpenCode(store.root,job);
        offerDigest=plan.digest;
        objects.push(obj('orchestration-worker',operationId,plan),obj('orchestration-binding',operationId,binding));
      }
      task.progress={...task.progress,phase:'OFFERED',attemptId,generation,inputDigest};
      objects.push(runObject(r),obj('orchestration-link',attemptId,{operationId}));
      return mutation('task-prepared',{...ids,inputDigest,offerDigest,route:role.route,deadlineMs:intent.deadlineMs},objects);
    }catch(error){
      // No offer has escaped this transaction. SQLite rollback cannot remove
      // the detached tree. Refuse cleanup if its ownership or contents changed.
      cleanupTaskWorkspace(workspace);
      throw error;
    }
  }
  function hostWrite(actor:Principal,p:string,r:Run,op:Operation,input:Record<string,unknown>,claim:boolean,sessionProof?:string|string[]){
    checkOwner(r,actor);
    const id=op.intent.operationId,task=locate(r,op),now=Date.now(),d=delegation(p,id);
    if(claim&&op.state!=='INTENT')reject('HOST_ALREADY_CLAIMED','Reconcile the original claim',409);
    const {binding,capabilities,expiresAt}=hostContext(store,actor,p,id,now,sessionProof);
    const holder=valueDigest(binding),useKey=agentIdentity(binding);
    const history=(store.object(p,'orchestration-agent',useKey) as HostUse[]|null)??[];
    if(claim){
      active(r);
      const role=workflow(p,r.workflowDigest).effective.roles.find(a=>a.id===task.pin.roleId)!;
      const use:HostUse={binding,purpose:task.pin.purpose,attemptId:op.intent.attemptId,tools:role.tools,paths:role.paths,settled:false};
      const leased=claimDelegation(d,actor,binding,requireDigest(input.intentDigest),now,expiresAt-now);
      assertReusable(history,use,capabilities);
      const owned=claimOperation(op,holder,now,expiresAt-now);
      task.progress.phase='CLAIMED';task.progress.identity=useKey;
      return mutation('host-claimed',{operationId:id,instanceId:r.instanceId,leaseUntil:leased.leaseUntil,
        claimDigest:leased.digest,attemptId:op.intent.attemptId},[runObject(r),operationObject(owned),obj(hosts,id,leased),
        obj('orchestration-agent',useKey,[...history,use])]);
    }
    const event=record(input.event) as unknown as HostObservation;
    const observed=observeDelegation(d,actor,binding,event,now);
    const audit={operationId:id,instanceId:r.instanceId,eventDigest:observed.eventDigest};
    const original=obj('orchestration-host-audit',valueDigest(audit),{...audit,holder,event});
    if(r.control.state==='CANCELLED'||store.object(p,'orchestration-proof',id)||observed.disposition!=='RECORDED')
      return mutation('host-audit',{...audit,disposition:observed.disposition==='REPLAY'?'REPLAY':'AUDIT_ONLY'},[original]);
    const fact:ExternalFact={operationId:id,attemptId:op.intent.attemptId,generation:event.generation,inputDigest:op.intent.inputDigest,
      externalId:event.childId,state:event.state,resultDigest:event.resultDigest,sourceDigest:observed.eventDigest};
    const seen=observeOperation(op,fact,{worker:holder},now);
    if(seen.disposition!=='RECORDED')return mutation('host-audit',{...audit,disposition:seen.disposition},[original]);
    // A failed host report is not independently established. Keep the write
    // fence and reservation until a separate adapter reads back the child.
    task.progress.phase=event.state==='FAILED'?'UNKNOWN':event.state;
    task.progress.resultDigest=event.resultDigest;
    return mutation('host-observed',{...audit,state:event.state,digest:observed.delegation.digest,independentlyVerified:false},
      [runObject(r),operationObject(seen.operation),obj(hosts,id,observed.delegation),
        obj('orchestration-observation',observed.eventDigest,fact)]);
  }
  function reconcile(p:string,r:Run,op:Operation,actor:Principal){
    const id=op.intent.operationId,task=locate(r,op),now=Date.now();
    const proof=privateRecord(store,'task-proof',p,id);
    exact(proof,['schema','workspaceId','projectId','instanceId','intentDigest','verifierId','verifierRevision',
      'identityDigest','expiresAt','fact','manifestDigest','decision','tokens','costMicros','evidenceDigest']);
    const verifier=currentPrincipal(store.root,ws,slug(proof.verifierId));
    if(!verifier||verifier.id===r.principalId||verifier.revision!==proof.verifierRevision||
       proof.schema!=='runtime-task-proof/v1'||proof.workspaceId!==ws||proof.projectId!==p||
       proof.instanceId!==r.instanceId||proof.intentDigest!==op.intentDigest||bounded(proof.expiresAt)<=now)
      reject('INVALID_VERIFIER','Independent current verifier and exact original subject required',403);
    authorize(verifier,p,'decision.record',now);
    const verifierId=requireDigest(proof.identityDigest);
    const authors=r.tasks.flatMap(t=>t.progress.identity?[t.progress.identity]:[]);
    if(authors.includes(verifierId))reject('SELF_APPROVAL','Another execution identity must review the result',403);
    const fact=record(proof.fact) as unknown as ExternalFact;
    const checked=observeOperation(op,fact,{readback:true},now);
    const observed=checked.operation;
    if(observed.state!==fact.state||fact.generation!==op.intent.generation||observed.resultDigest!==fact.resultDigest||
       !['SUBMITTED','FAILED','CANCELLED'].includes(fact.state)||observed.externalId!==fact.externalId)
      reject('RECONCILE_REQUIRED','Exact terminal external fact required',409);
    const old=ledger(p)??reject('NO_BUDGET','Original budget missing',409);
    const evidenceDigest=requireDigest(proof.evidenceDigest);
    const objects=[operationObject(observed),obj('orchestration-proof',id,proof)];
    const cancelled=r.control.state==='CANCELLED'||op.intent.deadlineMs<=now;
    const reservation=old.reservations.find(row=>row.request.attemptId===fact.attemptId);
    if(!reservation)reject('RESERVATION_MISSING','Original reservation required',409);
    const request=reservation.request;
    if(op.intent.route==='opencode'){
      const binding=store.object(p,'orchestration-binding',id) as ModelBinding;
      const receipt=store.object(p,'orchestration-worker-receipt',id) as WorkerReceipt|null;
      if(!receipt||receipt.attemptId!==fact.attemptId||receipt.generation!==fact.generation||
         receipt.operationId!==id||receipt.processDigest!==fact.externalId||receipt.resultDigest!==fact.resultDigest||
         receipt.tokens!==proof.tokens||receipt.costMicros!==proof.costMicros||
         (fact.state==='SUBMITTED'&&(receipt.state!=='SUBMITTED'||!receipt.calls.length)))
        reject('MODEL_RECONCILE','Reconcile the original provider and process receipts',409);
      const bills=receipt.calls.map((call,index)=>{
        if(valueDigest(store.object(p,'orchestration-exchange-result',id+'-'+(index+1)))!==valueDigest(call))
          reject('MODEL_RECONCILE','Incomplete original exchange',409);
        return modelBilling(binding,{...request,requestId:call.requestId},
          {origin:'model-service',requestId:call.requestId,identityId:call.identityId,model:call.model,
            tokens:call.tokens,costMicros:call.costMicros});
      });
      objects.push(obj('orchestration-billing',id,bills));
    }else{
      const bill=modelBilling(null,{...request,requestId:id},{origin:'host-readback',requestId:id,model:null,
        tokens:proof.tokens,costMicros:proof.costMicros});
      objects.push(obj('orchestration-billing',id,[bill]));
    }
    if(store.object(p,'orchestration-proof',id))reject('RESULT_FROZEN','Original proof is final',409);
    let accepted=false;
    if(!cancelled&&fact.state==='SUBMITTED'){
      if(proof.decision!=='ACCEPT'&&proof.decision!=='REJECT')reject('INVALID_DECISION','Review outcome required');
      const manifest=prepareWorkspaceMerge(tree(p,id),requireDigest(proof.manifestDigest),
        r.tasks.filter(t=>t.progress.phase==='VERIFIED').map(t=>store.object(p,'orchestration-manifest',t.progress.attemptId!) as WorkspaceManifest));
      const reviewed=verifySubmission({...task,progress:{...task.progress,phase:'SUBMITTED',resultDigest:fact.resultDigest}},
        {inputDigest:fact.inputDigest,resultDigest:requireDigest(fact.resultDigest),attemptId:fact.attemptId,
          evidenceDigest,verifierId,decision:proof.decision},authors);
      task.progress=reviewed.progress;accepted=reviewed.progress.phase==='VERIFIED';
      objects.push(obj('orchestration-manifest',fact.attemptId,manifest));
    }else{
      if(!cancelled&&proof.decision!=='REJECT')reject('INVALID_DECISION','Failed work cannot be approved');
      task.progress.phase=cancelled||fact.state==='CANCELLED'?'CANCELLED':'FAILED';
    }
    if(op.intent.route==='host-subagent'&&task.progress.identity){
      const history=store.object(p,'orchestration-agent',task.progress.identity) as HostUse[];
      objects.push(obj('orchestration-agent',task.progress.identity,history.map(h=>h.attemptId===op.intent.attemptId?{...h,settled:true}:h)));
    }
    const outcome=accepted?'SUCCEEDED':task.progress.phase==='CANCELLED'?'CANCELLED':'FAILED';
    const settled=settleBudget(old,{attemptId:fact.attemptId,tokens:proof.tokens===null?null:bounded(proof.tokens,0),
      costMicros:proof.costMicros===null?null:bounded(proof.costMicros,0),outcome,
      failureDigest:outcome==='FAILED'?fact.sourceDigest:null},now);
    objects.push(...budgetObjects(settled.ledger,old),runObject(r));
    return mutation('task-reconciled',{instanceId:r.instanceId,operationId:id,state:task.progress.phase,
      evidenceDigest,accepted,verifierId:verifier.id,requestedBy:actor.id},objects);
  }
  async function write(actor:Principal,p:string,op:string,input:Record<string,unknown>,requestId:string,expectedRevision:number,
                       reauthorize:()=>Principal,sessionProof?:string|string[],reviewed=false){
    if(!ORCHESTRATION_WRITES.some(x=>x===op))return reject('UNKNOWN_OPERATION','Unsupported orchestration request',404);
    const request={operation:op,projectId:p,requestId,expectedRevision,input,permission:permission(op)};
    authorize(actor,p,request.permission);
    const save=(fn:()=>MutationResult)=>store.mutate(actor,request,fn,reauthorize);
    if(store.findReceipt(actor,p,requestId))return save(()=>reject('REPLAY','Lost original request',409));
    // Compare before asynchronous admission as well as in the write transaction.
    // A caller must never reserve a revision that has not happened yet.
    if(expectedRevision!==store.revision(p))reject('REVISION_CONFLICT','Read current project revision',409);
    if(containsInlineSecret(canonical(input)))reject('INLINE_SECRET','Use protected bindings');
    if(MEMORY_WRITES.some(x=>x===op))return save(()=>memory.write(actor,p,op,input));
    if(op==='orchestration.profile.reconcile'){
      exact(input,['checkId','bindingDigest']);
      const checkId=slug(input.checkId),key=requireDigest(input.bindingDigest),kind='orchestration-profile-check';
      return save(()=>{
        const last=record(store.object(p,kind,key));
        if(last.checkId!==checkId||last.bindingDigest!==key||last.status!=='UNRESOLVED'||
           last.principalId===actor.id||bounded(last.deadline)>Date.now())
          reject('PROFILE_PENDING','An expired unresolved check requires independent readback',409);
        if(last.method==='PAID_ECHO')return reconcilePaidCheck(store,actor,p,last);
        const proof=privateRecord(store,'profile-check-proof',p,checkId);
        exact(proof,['schema','workspaceId','projectId','checkId','bindingDigest','permitDigest',
          'requestId','reviewerId','reviewerRevision','evidenceDigest','outcome','observedAt']);
        if(proof.schema!=='runtime-profile-check-proof/v1'||proof.workspaceId!==ws||proof.projectId!==p||
           proof.checkId!==checkId||proof.bindingDigest!==key||proof.permitDigest!==last.permitDigest||
           proof.requestId!==last.requestId||proof.reviewerId!==actor.id||proof.reviewerRevision!==actor.revision||
           bounded(proof.observedAt)<bounded(last.deadline)||bounded(proof.observedAt)>Date.now()||
           !['NO_EFFECT','REJECTED'].includes(String(proof.outcome))||typeof proof.outcome!=='string')
          reject('PROFILE_PROOF','Independent terminal evidence for the original check required',409);
        const result={...last,status:'RECONCILED',outcome:proof.outcome,
          evidenceDigest:requireDigest(proof.evidenceDigest),proofDigest:valueDigest(proof)};
        return mutation('profile-check-reconciled',result,[obj(kind,key,result)]);
      });
    }
    if(op==='orchestration.profile.test'||op==='orchestration.profile.save'){
      exact(input,['role','scope','checkId','bindingDigest'],['method']);
      if(input.method==='PAID_ECHO'){
        if(!reviewed)reject('CARD_REQUIRED','Review and confirm the exact paid check first',403);
        return writePaidCheck(store,actor,request,reauthorize);
      }
      if(input.method!==undefined&&input.method!=='GET_MODEL')reject('PROFILE_METHOD','Unknown connection check method');
      const role=validateRole(input.role),scope=record(input.scope) as unknown as ModelScope,checkId=slug(input.checkId);
      const binding=broker.resolve(actor,p,role,scope),bindingDigest=valueDigest(binding);
      if(bindingDigest!==input.bindingDigest)reject('MODEL_CHANGED','Inspect the current binding',409);
      const kind='orchestration-profile-check',used='orchestration-check-grant';
      const state=()=>store.object(p,kind,bindingDigest) as {checkId:string;status:string;expiresAt:number}|null;
      const grant=()=>{
        const g=privateRecord(store,'profile-check',p,checkId);
        if(g.schema!=='runtime-profile-check/v1')reject('PROFILE_GRANT','A metadata grant is required',403);
        exact(g,['schema','checkId','workspaceId','projectId','principalId','principalRevision','bindingDigest',
          'expiresAt','method','maxRequests','maxCostMicros']);
        if(g.checkId!==checkId||g.workspaceId!==ws||g.projectId!==p||
          g.principalId!==actor.id||g.principalRevision!==actor.revision||g.bindingDigest!==bindingDigest||
          g.method!=='GET_MODEL'||g.maxRequests!==1||g.maxCostMicros!==0||bounded(g.expiresAt)<=Date.now())
          reject('PROFILE_GRANT','A current one-shot metadata grant is required',403);
        return g;
      };
      const approved=grant(),expiresAt=bounded(approved.expiresAt),permitDigest=valueDigest(approved);
      const ref={checkId,bindingDigest,profileId:binding.profileId,roleId:role.id,expiresAt,permitDigest};
      if(op==='orchestration.profile.save')return save(()=>{
        authorize(actor,p,'draft.write');
        const last=state();
        if(!last||last.status!=='VERIFIED'||last.checkId!==checkId||last.expiresAt<=Date.now()||
           record(last).permitDigest!==permitDigest)reject('PROFILE_CHECK','A matching verified connection is required',409);
        const data={...ref,checkDigest:valueDigest(last)};
        return mutation('profile-saved',data,[obj('orchestration-profile-saved',bindingDigest,data)]);
      });
      // Persist the original operation before I/O. A crash, timeout or lost
      // response leaves the slot blocked. Receipt replay never calls the worker.
      profileMetadataEndpoint(binding);
      const deadline=Math.min(expiresAt,Date.now()+10000);
      let claimed=false;
      const receipt=save(()=>{
        checkNoPendingEcho(store,p,actor.id,role.id);
        if(store.object(p,used,checkId)||state()?.status==='UNRESOLVED')
          reject('RECONCILE_REQUIRED','Inspect the original profile check',409);
        const data={...ref,status:'UNRESOLVED',requestId,principalId:actor.id,deadline};
        claimed=true;
        return mutation('profile-check-requested',data,[obj(used,checkId,ref),obj(kind,bindingDigest,data)]);
      });
      if(!claimed)return receipt;
      const observation=await checkProfileConnection(store.root,actor,{projectId:p,role,scope,binding},()=>{
        const last=state();
        if(last?.status!=='UNRESOLVED'||last.checkId!==checkId||valueDigest(grant())!==permitDigest)
          reject('PROFILE_GRANT','Check permission changed before dispatch',403);
        return deadline;
      });
      const result={...ref,requestId,...observation,checkedAt:Date.now()};
      store.mutate(actor,{operation:'profile-check-result',projectId:p,requestId:randomUUID(),
        permission:'execution.request',expectedRevision:store.revision(p),input:result},()=>{
        const last=state();
        if(!last||last.checkId!==checkId||last.status!=='UNRESOLVED'||valueDigest(grant())!==permitDigest||
           valueDigest(broker.resolve(actor,p,role,scope))!==bindingDigest)
          reject('PROFILE_CHECK','Reconcile the original binding',409);
        return mutation('profile-check-observed',result,[obj(kind,bindingDigest,result)]);
      },reauthorize);
      return receipt;
    }
    if(op==='orchestration.budget.extend'){
      return save(()=>{
        const {prior,r,request}=extension(p,input);
        if(actor.id===r.principalId)reject('SELF_APPROVAL','Independent budget decision required',403);
        const updated=grantBudgetRetries(prior,request,actor,Date.now(),id=>
          privateRecord(store,'retry-decision',p,id) as unknown as RetryDecision);
        return mutation('retry-budget-granted',{...request,subjectDigest:updated.grant.subjectDigest},budgetObjects(updated.ledger,prior));
      });
    }
    if(op==='orchestration.task.retry'){
      exact(input,['instanceId','taskId','previousAttemptId','attemptId']);
      const r=loadRun(store,p,slug(input.instanceId)),task=taskById(r,slug(input.taskId));
      checkOwner(r,actor);active(r);
      if(!['REJECTED','FAILED'].includes(task.progress.phase)||task.progress.attemptId!==slug(input.previousAttemptId))
        reject('RECONCILE_REQUIRED','A rejected or failed original task is required',409);
      const w=workflow(p,r.workflowDigest),{grant,deadline}=await qualify(actor,p,r.instanceId,w,r);
      return save(()=>prepare(actor,r,w,grant,task,Date.now(),deadline,slug(input.attemptId)));
    }
    if(op==='orchestration.workflow.save'){
      exact(input,['draftRevision','workflow']);
      return save(()=>{
        const d=saveWorkflowDraft(ws,p,draft(p),bounded(input.draftRevision,0),input.workflow);
        return mutation('workflow-saved',{draftRevision:d.revision,digest:d.digest,missing:d.missing},[obj(wf,'draft',d)]);
      });
    }
    if(op==='orchestration.workflow.activate'){
      exact(input,['validationDigest']);
      return save(()=>{
        const w=activateWorkflow(mustDraft(p),base(p),previous(p),requireDigest(input.validationDigest),actor,Date.now());
        return mutation('workflow-activated',{workflowDigest:w.digest,revision:w.revision},workflowObjects(w));
      });
    }
    if(op==='orchestration.run.start'){
      exact(input,['instanceId','workflowDigest','permitDigest','automatic']);
      const id=slug(input.instanceId),w=pinWorkflow(workflow(p),base(p));
      if(w.digest!==input.workflowDigest||typeof input.automatic!=='boolean')reject('WORKFLOW_DRIFT','Current workflow required',409);
      const {instance,grant,assets}=await qualify(actor,p,id,w);
      if(input.permitDigest!==valueDigest(grant))reject('AUTHORITY_CHANGED','Inspect the reviewed authorization',403);
      return save(()=>{
        if(store.object(p,runs,id))reject('INSTANCE_EXISTS','Read original orchestration instance',409);
        const r:Run={schema:'runtime-orchestration/v1',projectId:p,instanceId:id,pinsDigest:instance.pinsDigest,
          workflowDigest:w.digest,assetDigest:assets.digest,authorityDigest:valueDigest(grant),
          principalId:actor.id,principalRevision:actor.revision,tasks:structuredClone(w.effective.tasks),
          control:initialControl(valueDigest(grant.baseCommit)),startedAt:Date.now(),automatic:input.automatic===true};
        return mutation('orchestration-started',{instanceId:id,workflowDigest:w.digest,assetDigest:assets.digest,automatic:r.automatic},
          [runObject(r),obj('orchestration-assets',id,assets)]);
      });
    }
    if(op==='orchestration.run.control'||op==='orchestration.task.prepare'){
      const r=loadRun(store,p,slug(input.instanceId));
      const w=workflow(p,r.workflowDigest);
      if(op==='orchestration.task.prepare'){
        exact(input,['instanceId','taskId']);checkOwner(r,actor);active(r);
        const {grant,deadline}=await qualify(actor,p,r.instanceId,w,r);
        return save(()=>prepare(actor,r,w,grant,taskById(r,slug(input.taskId)),Date.now(),deadline));
      }
      exact(input,['instanceId','action','reasonDigest']);
      const action=string(input.action) as Intervention;
      let readback:ChangeReadback={codeDigest:r.control.codeDigest,affectedTaskIds:[]};
      if(action==='RETURN'||action==='RESUME'||action==='TAKE_OVER'){
        checkOwner(r,actor);
        const {grant}=await qualify(actor,p,r.instanceId,w,r);
        readback=inspectRepository(grant.repository,grant.baseCommit,r.tasks.map(({pin})=>({
          pin,paths:w.effective.roles.find(role=>role.id===pin.roleId)!.paths
        })));
        // Handback records impact; it cannot silently authorize a different base.
        if(action==='RESUME'&&readback.codeDigest!==valueDigest(grant.baseCommit))
          reject('CODE_CHANGED','Restore the pinned commit or review a new instance for the changed base',409);
      }
      let transitioned=false;
      const result=save(()=>{
        const change=intervene(p,r.control,r.tasks,actor,action,requireDigest(input.reasonDigest),readback,Date.now());
        const objects:StoredObject[]=[];
        const before=r.tasks;
        r.tasks=change.tasks;r.control=change.control;
        for(const [index,task] of r.tasks.entries()){
          const prior=before[index];
          if(task.progress.phase!=='PENDING'||task.progress.generation===0)continue;
          if(prior.progress.phase==='VERIFIED')
            objects.push(obj('orchestration-handback',prior.progress.attemptId!,prior));
          else if(prior.progress.phase!=='PENDING')
            task.progress=prior.progress; // Preserve failed/rejected retry and cancellation fences.
          if(action==='RESUME'&&task.progress.phase==='PENDING')restoreVerified(actor,r,w,task,Date.now());
        }
        transitioned=true;
        if(action==='CANCEL'){
          const old=ledger(p);let next=old;
          for(const task of r.tasks){
            if(task.progress.phase!=='OFFERED')continue;
            const attemptId=task.progress.attemptId!;
            const operationId=slug(record(store.object(p,'orchestration-link',attemptId)).operationId);
            const cancelled=cancelUnclaimed(readOperation(store,p,operationId),requireDigest(input.reasonDigest));
            if(!next)reject('RESERVATION_MISSING','Missing unclaimed reservation',409);
            next=settleBudget(next,{attemptId,tokens:0,costMicros:0,outcome:'CANCELLED',failureDigest:null},Date.now()).ledger;
            task.progress.phase='CANCELLED';objects.push(operationObject(cancelled));
          }
          if(next&&next!==old)objects.push(...budgetObjects(next,old));
        }
        return mutation('orchestration-controlled',{instanceId:r.instanceId,action,control:r.control,outstanding:outstanding(r.tasks),
          ...(readback.impactDigest?{impactDigest:readback.impactDigest,affectedTaskIds:readback.affectedTaskIds}:{})},
          [...objects,runObject(r),obj('orchestration-control',valueDigest(r.control),r.control)]);
      });
      // Only a committed, requalified resume may clear a failed preparation.
      // Retain worker issues, original request IDs, offers and all claimed work.
      if(transitioned&&action==='RESUME'){
        for(const t of r.tasks){
          if(t.progress.phase==='PENDING'&&!t.progress.attemptId)
            issues.delete(valueDigest([p,r.instanceId,t.pin.id,t.progress.generation]));
        }
      }
      return result;
    }
    const id=slug(input.operationId),operation=readOperation(store,p,id),r=loadRun(store,p,operation.intent.instanceId);
    if(op==='orchestration.task.reconcile'){
      exact(input,['operationId']);
      if(r.control.state!=='CANCELLED'&&Date.now()<operation.intent.deadlineMs){
        checkOwner(r,actor);await qualify(actor,p,r.instanceId,workflow(p,r.workflowDigest),r);
      }
      return save(()=>reconcile(p,r,operation,actor));
    }
    const claim=op==='orchestration.host.claim';
    exact(input,['operationId',claim?'intentDigest':'event']);
    if(claim){
      checkOwner(r,actor);active(r);
      await qualify(actor,p,r.instanceId,workflow(p,r.workflowDigest),r);
    }
    return save(()=>hostWrite(actor,p,r,operation,input,claim,sessionProof));
  }
  const inflight=new Map<string,Promise<void>>();
  let closed=false;
  const issues=new Map<string,string>();
  const memory=createMemoryService(store,read);
  function current(p:string,run:Run){
    const who=currentPrincipal(store.root,ws,run.principalId)??reject('AUTHORITY_CHANGED','Principal unavailable',403);
    checkOwner(run,who);authorize(who,p,'execution.request');return who;
  }
  async function launch(p:string,id:string){
    const admissionRevision=store.revision(p);
    const op=readOperation(store,p,id),i=op.intent,r=loadRun(store,p,i.instanceId),task=locate(r,op);
    active(r);
    const actor=current(p,r),w=workflow(p,r.workflowDigest);
    const {grant}=await qualify(actor,p,r.instanceId,w,r);
    const role=w.effective.roles.find(x=>x.id===i.roleId)!,a=grant.tasks.find(x=>x.taskId===i.taskId)!;
    const scope={dataClasses:a.dataClasses,reservedCostMicros:a.costMicros};
    const binding=broker.resolve(actor,p,role,scope);
    const plan=store.object(p,'orchestration-worker',id) as OpenCodeIntent;
    const workspace=tree(p,id);
    if(inspectTaskWorkspace(workspace).changes.length)reject('TREE_CHANGED','Expected clean worktree',409);
    const job:OpenCodeTask={workspaceId:ws,projectId:p,instanceId:r.instanceId,taskId:i.taskId,
      attemptId:i.attemptId,operationId:id,generation:i.generation,deadlineMs:i.deadlineMs,role,scope,
      binding,directory:workspace.directory,writePaths:task.pin.writePaths,prompt:a.prompt,maxCalls:a.maxCalls,maxTokens:a.tokens!};
    const holder=valueDigest({id,session:randomUUID()});
    function persist(name:string,fn:(run:Run,o:Operation,t:ScheduledTask)=>MutationResult){
      const effect=name==='claim'||name==='sending';
      const observer:Principal={id:'runtime:observer',projects:[p],permissions:['read'],revision:1,
        expiresAt:new Date(Date.now()+60000).toISOString()};
      store.mutate(effect?actor:observer,{operation:'orchestration.worker.'+name,projectId:p,requestId:randomUUID(),
        expectedRevision:store.revision(p),input:{id,holder},permission:effect?'execution.request':'read'},()=>{
        const run=loadRun(store,p,r.instanceId),o=readOperation(store,p,id);
        return fn(run,o,locate(run,o));
      },effect?()=>current(p,r):undefined);
    }
    function observed(fact:ExternalFact,objects:StoredObject[]){
      persist('observed',(run,o,t)=>{
        const updated=observeOperation(o,fact,{worker:holder},Date.now());
        const live=currentPrincipal(store.root,ws,run.principalId);
        const audit=!live||live.revision!==run.principalRevision||!live.permissions.includes('execution.request')||
          !live.projects.includes(p)||Date.parse(live.expiresAt)<=Date.now()||run.control.state==='CANCELLED'||updated.disposition!=='RECORDED';
        if(!audit){
          t.progress.phase=fact.state==='FAILED'?'UNKNOWN':fact.state;
          t.progress.resultDigest=fact.resultDigest;
          objects.push(runObject(run),operationObject(updated.operation));
        }
        return mutation('worker-observed',{operationId:id,instanceId:r.instanceId,observation:updated.observation,
          state:fact.state,auditOnly:audit},[...objects,obj('orchestration-observation',updated.observation,fact)]);
      });
    }
    const fact={operationId:id,attemptId:i.attemptId,generation:i.generation,inputDigest:i.inputDigest};
    const receipt=await runOpenCode(store.root,actor,job,plan,{
      authorize(intent,phase){
        const now=Date.now(),run=loadRun(store,p,r.instanceId),o=readOperation(store,p,id);
        active(run);current(p,run);locate(run,o);
        const original=permit(store,actor,lifecycle(store,p,r.instanceId),w,now);
        const reserved=ledger(p)?.reservations.find(row=>row.request.attemptId===i.attemptId);
        if(closed||intent.digest!==plan.digest||valueDigest(original)!==run.authorityDigest||now>=i.deadlineMs||
          !reserved||reserved.settlement||reserved.request.operationId!==id||reserved.deadlineMs!==i.deadlineMs)
          reject('EXECUTION_FROZEN','Reconcile authority and budget before continuing',409);
        if(phase==='launch'){
          if(store.revision(p)!==admissionRevision)reject('REVISION_CONFLICT','Repeat admission before any launch',409);
          persist('claim',(live,stored,t)=>{
            active(live);
            const claimed=claimOperation(stored,holder,now,i.deadlineMs-now);
            t.progress.phase='CLAIMED';t.progress.identity=valueDigest({identityId:binding.identityId});
            return mutation('worker-claimed',{operationId:id,attemptId:i.attemptId,instanceId:r.instanceId},
              [runObject(live),operationObject(claimed)]);
          });
        }else if(o.holder!==holder||o.state!=='RUNNING')reject('LEASE_LOST','Original worker must reconcile',409);
      },
      sending(intent,sequence,requestDigest){
        const key=id+'-'+bounded(sequence,0);
        persist('sending',(live,o)=>{
          active(live);
          if(o.state!=='RUNNING'||o.holder!==holder||Date.now()>=i.deadlineMs||
            store.object(p,'orchestration-exchange',key))reject('RECONCILE_REQUIRED','Original exchange must be reconciled',409);
          const sent={operationId:id,sequence,requestDigest:requireDigest(requestDigest),intentDigest:intent.digest};
          return mutation('provider-sending',sent,[obj('orchestration-exchange',key,sent)]);
        });
      },
      received(intent,sequence,call){
        const key=id+'-'+bounded(sequence,0);
        persist('received',()=>{
          const sent=record(store.object(p,'orchestration-exchange',key));
          if(sent.intentDigest!==intent.digest||sent.requestDigest!==call.requestDigest||
            store.object(p,'orchestration-exchange-result',key))reject('RECONCILE_REQUIRED','Provider exchange mismatch',409);
          return mutation('provider-received',{operationId:id,sequence,receiptDigest:valueDigest(call)},
            [obj('orchestration-exchange-result',key,call)]);
        });
      },
      session(intent,sessionId){
        persist('session',()=>{
          const prior=store.object(p,'orchestration-session',id);
          if(prior&&record(prior).sessionId!==sessionId)reject('SESSION_CHANGED','Reconcile original worker',409);
          return mutation('worker-session',{operationId:id,intentDigest:intent.digest},
            [obj('orchestration-session',id,{sessionId:string(sessionId,128)})]);
        });
      },
      started(intent,pid,processDigest){
        observed({...fact,state:'RUNNING',externalId:processDigest,resultDigest:null,sourceDigest:valueDigest({pid,processDigest})},
          [obj('orchestration-process',id,{pid,processDigest,intentDigest:intent.digest})]);
      }
    });
    observed({...fact,state:receipt.state,externalId:receipt.processDigest,resultDigest:receipt.resultDigest,
      sourceDigest:receipt.sourceDigest},[obj('orchestration-worker-receipt',id,receipt)]);
  }
  async function pump(p:string,instanceId:string){
    const r=loadRun(store,p,instanceId);
    if(closed||r.control.state!=='ACTIVE')return;
    const actor=current(p,r);
    const trigger=memory.trigger(actor,r);
    if(trigger)await write(actor,p,'orchestration.retrospective.create',{instanceId},trigger,store.revision(p),()=>current(p,r));
    // A reviewed policy may propose and reserve a scheduling-only change.
    // Each transition uses its own durable request and rechecks the live facts.
    for(let i=0;i<2&&!closed;i++){
      const plan=memory.automatic(actor,r);
      if(!plan)break;
      await write(actor,p,plan.operation,plan.input,plan.requestId,store.revision(p),()=>current(p,r));
    }
    for(const t of memory.order(r)){
      if(closed)return;
      if(t.progress.phase==='OFFERED'&&t.pin.route==='opencode'){
        const id=slug(record(store.object(p,'orchestration-link',t.progress.attemptId!)).operationId);
        if(inflight.has(id)||issues.has(id))continue;
        const work=launch(p,id).catch(e=>{
          if(e instanceof ServiceError&&e.code==='REVISION_CONFLICT'&&readOperation(store,p,id).state==='INTENT')return;
          issues.set(id,e instanceof ServiceError?e.code:'WORKER_UNKNOWN');
        }).finally(()=>inflight.delete(id));
        inflight.set(id,work);
      }
      if(!r.automatic||t.progress.phase!=='PENDING')continue;
      const key=valueDigest([p,instanceId,t.pin.id,t.progress.generation]);
      if(issues.has(key))continue;
      try{
        const decision=readiness(t,r.tasks);
        if(decision==='MISSING_OPENCODE'){issues.set(key,decision);continue;}
        if(decision!=='READY')continue;
        await write(actor,p,'orchestration.task.prepare',{instanceId,taskId:t.pin.id},'schedule-'+key.slice(7),
          store.revision(p),()=>current(p,r));
      }catch(e){
        // A delayed admission error must not block a later validated resume.
        if(!(e instanceof ServiceError&&['REVISION_CONFLICT','WRITE_CONFLICT','CONCURRENCY_LIMIT'].includes(e.code))&&
           loadRun(store,p,instanceId).control.sequence===r.control.sequence)
          issues.set(key,e instanceof ServiceError?e.code:'PREPARATION_UNKNOWN');
      }
    }
  }
  let scan:Promise<void>|null=null;
  let cursor:{projectId:string;id:string}|undefined;
  const timer=setInterval(()=>{
    if(closed||scan)return;
    scan=(async()=>{
      const rows=store.orchestrationPage(cursor);
      cursor=rows.length===50?rows.at(-1):undefined;
      for(const {projectId,id} of rows){
        if(closed)return;
        try{await pump(projectId,id);}
        catch(e){issues.set(valueDigest([projectId,id]),e instanceof ServiceError?e.code:'RECOVERY_UNKNOWN');}
      }
    })().catch(()=>{issues.set('scanner','RECOVERY_UNKNOWN');}).finally(()=>{scan=null;});
  },1500);
  timer.unref();
  return {read,write,checkDelivery,async close(){closed=true;clearInterval(timer);await scan;await Promise.allSettled(inflight.values());memory.close();}};
}
