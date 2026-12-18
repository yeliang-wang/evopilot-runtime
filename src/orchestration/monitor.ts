import { containsInlineSecret } from '../lifecycle/compiler.js';
import { valueDigest } from '../lifecycle/base.js';
import { record, reject, slug } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';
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
