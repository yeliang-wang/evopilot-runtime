import type { PlatformRunObservation, GitLabInfrastructureFailure } from '../adapters/platforms.js';
import type { StageRequest, StageProgress } from '../lifecycle/execution.js';
import type { LifecycleInstance } from '../lifecycle/instance.js';
import {createHash} from 'node:crypto';
import {DatabaseSync} from 'node:sqlite';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { valueDigest } from '../lifecycle/base.js';
import { canonical, exact, record, reject, slug } from '../server/errors.js';
import { authorize, projectMonitorRegistration, type Principal } from '../server/security.js';
import type { RuntimeStore } from '../server/store.js';
import { readBudgetLedger, type BudgetLedger, type BudgetReservation } from './budget.js';
import { readDelegation, type Delegation } from './host-delegation.js';
import { readOperation, recoveryAction, type Operation } from './journal.js';
import type { Run } from './operations.js';
import type { ScheduledTask } from './scheduler.js';
import type { WorkerReceipt } from './worker.js';

const corrupt=():never=>reject('MONITOR_INTEGRITY','Cannot establish the original task binding',409);
const digest=(v:unknown)=>typeof v==='string'&&/^sha256:[0-9a-f]{64}$/.test(v)?v:null;
function identifier(v:string) {
  if(containsInlineSecret(v))corrupt();
  return slug(v);
}
function publicModel(v:unknown):string|null {
  return typeof v==='string'&&v.length<=128&&/^[A-Za-z0-9][A-Za-z0-9_.-]*(?:\/[A-Za-z0-9][A-Za-z0-9_.-]*)?$/.test(v)&&
    !containsInlineSecret(v)&&!/^(unknown|unverified|none|null)$/i.test(v)?v:null;
}
function publicId(v:unknown):string|null {
  return typeof v==='string'&&/^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$/.test(v)&&!containsInlineSecret(v)?v:null;
}

type Registration=NonNullable<ReturnType<typeof projectMonitorRegistration>>;
function journalObject(bytes:unknown,pin?:unknown){
  if(!(bytes instanceof Uint8Array)||!bytes.length||
     (pin!==undefined&&createHash('sha256').update(bytes).digest('hex')!==pin))return corrupt();
  return record(JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes)));
}
function projectJobs(registration:Registration){
  const {projectId,ledgerPath,ledgerId,bindingDigest}=registration;
  const db=new DatabaseSync(ledgerPath,{readOnly:true,allowExtension:false,timeout:50});
  try{
    db.exec('PRAGMA query_only=ON; PRAGMA trusted_schema=OFF; PRAGMA temp_store=MEMORY; BEGIN');
    const tables=db.prepare(`SELECT name FROM pragma_table_list WHERE schema='main' AND type='table'
      AND name IN ('registration','runs','monitor','events')`).all();
    if(tables.length!==4)return corrupt();
    const row=db.prepare(`SELECT binding FROM registration WHERE id=1 AND revoked=0
      AND typeof(binding)='blob' AND length(binding) BETWEEN 1 AND 1048576`).get();
    const binding=journalObject(row?.binding,bindingDigest);
    const unexpired=()=>Number.isSafeInteger(binding.validUntil)&&Number(binding.validUntil)>Date.now()/1000;
    if(!unexpired()||binding.ledgerId!==ledgerId||record(binding.config).projectId!==projectId)return corrupt();
    // Check both ID sets in this snapshot, including rows outside the page.
    // Both joins use covering primary-key indexes and stop at the first orphan.
    const orphan=db.prepare(`SELECT 1 FROM runs r LEFT JOIN monitor m ON m.id=r.id WHERE m.id IS NULL
      UNION ALL SELECT 1 FROM monitor m LEFT JOIN runs r ON r.id=m.id WHERE r.id IS NULL LIMIT 1`).get();
    if(orphan)return corrupt();
    const jobs=db.prepare(`SELECT CASE WHEN length(m.id)<=64 THEN m.id END AS id,
      CASE WHEN length(m.data)<=4096 THEN m.data END AS projection,
      CASE WHEN length(r.data)<=262144 THEN r.data END AS original,
      (SELECT max(seq) FROM events WHERE run=m.id) AS latest
      FROM monitor AS m LEFT JOIN runs AS r ON r.id=m.id ORDER BY m.rowid DESC LIMIT 20`);
    const runs=[];
    let observedUntil=Infinity;
    for(const item of jobs.iterate()){
      const view=journalObject(item.projection);
      exact(view,['schema','projectId','runId','ledgerId','bindingDigest','runDigest','state','executed','reused','sequence']);
      const {runId,state,executed,reused,sequence}=view;
      if(view.schema!=='runtime-project-monitor/v1'||view.projectId!==projectId||view.ledgerId!==ledgerId||
         view.bindingDigest!==bindingDigest||typeof runId!=='string'||runId!==item.id||
         !/^[a-z][a-z0-9-]{0,63}$/.test(runId)||containsInlineSecret(runId)||
         typeof state!=='string'||!['waiting','running','failed','recovering','completed'].includes(state)||
         ![executed,reused,sequence].every(value=>Number.isSafeInteger(value)&&Number(value)>=0)||
         Number(sequence)<1||sequence!==item.latest)return corrupt();
      const original=journalObject(item.original,view.runDigest);
      const progress={state,executed:Number(executed),reused:Number(reused),sequence:Number(sequence)};
      if(original.projectId!==projectId||original.runId!==runId||original.bindingDigest!==bindingDigest||
         canonical(original.monitor)!==canonical(progress))return corrupt();
      if(state==='running'||state==='recovering'){
        const until=original.observedUntil;
        if(typeof until!=='number'||!Number.isSafeInteger(until)||until>Date.now()/1000+190)return corrupt();
        observedUntil=Math.min(observedUntil,until);
      }else if(Object.hasOwn(original,'observedUntil'))return corrupt();
      runs.push({runId,...progress});
    }
    if(!unexpired()||observedUntil<=Date.now()/1000)return corrupt();
    db.exec('COMMIT');
    return runs;
  }finally{db.close();}
}

/** No lifecycle instance is required. Never relay private paths, raw receipts,
 * SQLite errors or a partial set of results during rotation or disconnection. */
export function projectPipelineMonitor(store:RuntimeStore,actor:Principal,projectId:string){
  authorize(actor,projectId,'read');
  const registration=()=>projectMonitorRegistration(store.root,store.workspaceId,actor,projectId);
  try{
    const source=registration();
    if(!source)return;
    const runs=projectJobs(source);
    const verified=registration();
    if(!verified||canonical(source)!==canonical(verified))return corrupt();
    return {stale:false,runs};
  }catch{return {stale:true,runs:[]};}
}

function observedCall(receipt:WorkerReceipt|null,operation:Operation) {
  const {intent}=operation;
  if(!receipt)return {callCount:0,observedModel:null,requestId:null};
  if(intent.route!=='opencode'||receipt.operationId!==intent.operationId||receipt.attemptId!==intent.attemptId||
    receipt.generation!==intent.generation||!digest(receipt.sourceDigest)||!Array.isArray(receipt.calls))corrupt();
  const call=receipt.calls.at(-1);
  // Deliberately ignore requested model, profile, session, prompt and raw worker output.
  const verified=call&&digest(call.requestDigest)&&digest(call.responseDigest);
  return {callCount:receipt.calls.length,observedModel:verified?publicModel(call.model):null,
    requestId:verified?publicId(call.requestId):null};
}

// Create one read-only projection per authorized snapshot. No private owner,
// worker, session, worktree or raw proof object crosses the dashboard boundary.
export function projectRunMonitor(store:RuntimeStore,actor:Principal,projectId:string,now=Date.now()) {
  authorize(actor,projectId,'read',now);
  const read=(kind:string,id:string)=>store.object(projectId,kind,id);
  let ledger:BudgetLedger|null|undefined;
  function attempt(run:Run,task:ScheduledTask,reservation:BudgetReservation){
    const request=reservation.request,id=identifier(request.operationId),attemptId=identifier(request.attemptId);
    const op=readOperation(store,projectId,id),intent=op.intent;
    if(intent.instanceId!==run.instanceId||intent.attemptId!==attemptId||intent.route!==task.pin.route||
       intent.taskId!==task.pin.id||intent.roleId!==task.pin.roleId||request.roleId!==intent.roleId||
       request.projectId!==projectId||request.workspaceId!==store.workspaceId||
       intent.scopeDigest!==task.pin.scopeDigest||intent.authorityDigest!==run.authorityDigest)corrupt();
    if(task.progress.attemptId===attemptId&&(intent.generation!==task.progress.generation||
       intent.inputDigest!==task.progress.inputDigest))corrupt();
    let hostState:string|null=null;
    if(intent.route==='host-subagent'){
      const raw=read('orchestration-host',id);
      if(!raw)return corrupt();
      const host=readDelegation(raw as Delegation);
      for(const key of ['workspaceId','projectId','instanceId','taskId','roleId','attemptId','operationId',
        'generation','inputDigest','scopeDigest','authorityDigest'] as const){
        if(host.intent[key]!==intent[key])corrupt();
      }
      if(!['OFFERED','CLAIMED','RUNNING','UNKNOWN','SUBMITTED','FAILED'].includes(host.state))corrupt();
      hostState=host.state;
    }
    const proof=read('orchestration-proof',id);
    let decision:'ACCEPT'|'REJECT'|null=null,evidenceDigest=digest(op.lastObservation);
    if(proof){
      const original=record(proof);
      if(original.schema!=='runtime-task-proof/v1'||original.workspaceId!==store.workspaceId||
        original.projectId!==projectId||original.instanceId!==run.instanceId||
        original.intentDigest!==op.intentDigest||!digest(original.evidenceDigest))corrupt();
      // A failed process has no review return edge, even if its proof rejects it.
      if(op.state==='SUBMITTED'&&reservation.settlement?.outcome!=='CANCELLED'&&
        (original.decision==='ACCEPT'||original.decision==='REJECT'))decision=original.decision;
      evidenceDigest=digest(original.evidenceDigest);
    }
    const receipt=read('orchestration-worker-receipt',id) as WorkerReceipt|null;
    const call=observedCall(receipt,op);
    const expired=op.leaseUntil!==null&&op.leaseUntil<=now;
    const waiting=reservation.settlement?null:
      op.state==='INTENT'?(intent.deadlineMs<=now?'EXPIRED':hostState?'WAITING_HOST':'WAITING_WORKER'):
      hostState&&expired&&['CLAIMED','RUNNING','UNKNOWN'].includes(op.state)?'HOST_DISCONNECTED':
      op.state==='UNKNOWN'||expired&&['CLAIMED','RUNNING'].includes(op.state)?'RECONCILE':
      ['SUBMITTED','FAILED'].includes(op.state)?'WAITING_VERIFICATION':null;
    return {attemptId,operationId:id,decision,evidenceDigest,hostState,waiting,
      recovery:reservation.settlement?'READ_RECEIPT':recoveryAction(op,now),
      actualRoute:op.externalId||receipt?.pid?intent.route:null,...call,
      tokens:reservation.settlement?.tokens??null,costMicros:reservation.settlement?.costMicros??null};
  }
  return (instanceId:string,pinsDigest:string)=>{
    const run=read('orchestration-run',instanceId) as Run|null;
    if(!run)return null;
    if(run.schema!=='runtime-orchestration/v1'||run.projectId!==projectId||run.instanceId!==instanceId||
       run.pinsDigest!==pinsDigest||!['ACTIVE','PAUSED','CANCELLED','TAKEN_OVER'].includes(run.control.state)||
       !Array.isArray(run.tasks)||run.tasks.length>128)corrupt();
    if(ledger===undefined)ledger=readBudgetLedger(store.workspaceId,projectId,read);
    const rows=ledger?.reservations.filter(r=>r.request.instanceId===instanceId)??[];
    const ids=new Set<string>();
    const tasks=run.tasks.map(task=>{
      const {pin,progress}=task;
      const id=identifier(pin.id),roleId=identifier(pin.roleId);
      if(ids.has(id)||!['opencode','host-subagent'].includes(pin.route)||
        !['PENDING','OFFERED','CLAIMED','RUNNING','UNKNOWN','SUBMITTED','FAILED','VERIFIED','REJECTED','CANCELLED'].includes(progress.phase)||
        !Array.isArray(pin.dependsOn)||pin.dependsOn.some(parent=>!ids.has(parent)))corrupt();
      ids.add(id);
      const attempts=rows.filter(r=>r.request.taskId===id).map(r=>attempt(run,task,r));
      const current=progress.attemptId===null?null:attempts.find(a=>a.attemptId===progress.attemptId);
      if(current===undefined)return corrupt();
      const waiting=run.control.state!=='ACTIVE'?run.control.state:
        progress.phase==='PENDING'&&pin.dependsOn.some(parent=>
          run.tasks.find(t=>t.pin.id===parent)?.progress.phase!=='VERIFIED')?'WAITING_DEPENDENCY':current?.waiting??null;
      return {id,roleId,route:pin.route,phase:progress.phase,dependsOn:[...pin.dependsOn],waiting,
        attemptId:current?.attemptId??null,attempts};
    });
    if(rows.some(row=>!ids.has(row.request.taskId)))corrupt();
    return {control:run.control.state,tasks,historyDigest:valueDigest(tasks)};
  };
}

// Classification is intentionally conservative. A bare cancellation or failure
// has no known cause. Never infer a compiler failure from diagnostic strings.
export function ciDiagnosis(phase:string,reason:unknown,executed:number|null){
  if(phase==='UNKNOWN')return 'RECONCILE';
  if(phase!=='FAILED')return null;
  if(reason==='RUNNER_SYSTEM_FAILURE'||executed===0&&reason==='RUNNER_CAPACITY_CANCELLED')return 'ENVIRONMENT';
  if(reason==='COMPILATION_FAILED'&&executed!==null&&executed>0)return 'PRODUCT';
  return 'UNCLASSIFIED';
}

export function ciMemory(store:RuntimeStore,p:string,instance:LifecycleInstance){
  if(instance.pins.projectId!==p)return corrupt();
  return instance.requestIds.slice(-50).flatMap(id=>{
    const request=store.object(p,'stage-request',id) as StageRequest|null;
    const progress=store.object(p,'stage-progress',id) as StageProgress|null;
    if(!request||!progress||request.id!==id||request.projectId!==p||request.instanceId!==instance.id||
      request.pinsDigest!==instance.pinsDigest||progress.requestId!==id)return [];
    const ci=store.object(p,'ci-stage-observation',id) as PlatformRunObservation|null;
    const original=store.object(p,'ci-stage-run',id) as {requestId:string;runId:string}|null;
    if(!ci||ci.schema!=='runtime-ci-observation/v1'||ci.inputDigest!==request.inputDigest||
       ci.requestId!==original?.requestId||ci.runId!==original.runId||!['github','gitlab'].includes(ci.provider))return [];
    const pipelineId=ci.runId&&/^[1-9][0-9]{0,19}$/.test(ci.runId)?ci.runId:null;
    const failure=store.object(p,'ci-infrastructure-failure',id) as {
      requestDigest:string;failure:GitLabInfrastructureFailure;digest:string;
    }|null;
    let reason=progress.reason;
    if(failure&&ci.provider==='gitlab'&&pipelineId){
      const {digest,...body}=failure;
      if(digest===valueDigest(body)&&body.requestDigest===request.digest&&body.failure?.inputDigest===request.inputDigest&&
         body.failure.runId===pipelineId&&body.failure.reason==='runner_system_failure')reason='RUNNER_SYSTEM_FAILURE';
    }
    const executed=ci.jobs.filter(j=>['RUNNING','PASSED','FAILED'].includes(j.status)).length;
    const diagnosis=ciDiagnosis(ci.status==='UNKNOWN'?'UNKNOWN':progress.phase,reason,executed);
    return [{stage:request.stageId,requestId:id,provider:ci.provider,pipelineId,phase:progress.phase,
      diagnosis,sourceDigest:valueDigest(ci),dispatchAuthorized:false}];
  });
}
