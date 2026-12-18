import { valueDigest } from '../lifecycle/base.js';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { exact, record, reject, slug, string } from '../server/errors.js';
import type { RuntimeStore, StoredObject } from '../server/store.js';
import { requireDigest } from './host-delegation.js';
import type { Route } from './scheduler.js';

export interface OperationIntent {
  workspaceId:string; projectId:string; instanceId:string; taskId:string; roleId:string;
  attemptId:string; operationId:string; generation:number; route:Route|'ci'|'publication';
  inputDigest:string; authorityDigest:string; scopeDigest:string; deadlineMs:number;
}
export interface Operation {
  schema:'runtime-operation/v1'; intent:OperationIntent; intentDigest:string;
  state:'INTENT'|'CLAIMED'|'RUNNING'|'UNKNOWN'|'SUBMITTED'|'FAILED'|'CANCELLED';
  holder:string|null; leaseUntil:number|null; externalId:string|null;
  resultDigest:string|null; lastObservation:string|null; digest:string;
}
export interface ExternalFact {
  operationId:string; attemptId:string; generation:number; inputDigest:string;
  externalId:string|null; state:'RUNNING'|'UNKNOWN'|'SUBMITTED'|'FAILED'|'CANCELLED';
  resultDigest:string|null; sourceDigest:string;
}
const kind='orchestration-operation';
const attempt='orchestration-attempt';
function seal(data:Omit<Operation,'digest'>):Operation {return {...data,digest:valueDigest(data)};}
function validNumber(n:number){if(!Number.isSafeInteger(n)||n<1)reject('INVALID_NUMBER','Expected a positive integer');}
export function prepareOperation(store:RuntimeStore,intent:OperationIntent) {
  const ids=['workspaceId','projectId','instanceId','taskId','roleId','attemptId','operationId'] as const;
  exact(record(intent),[...ids,'generation','route','inputDigest','authorityDigest','scopeDigest','deadlineMs']);
  for(const id of ids)slug(intent[id]);
  for(const d of [intent.inputDigest,intent.authorityDigest,intent.scopeDigest])requireDigest(d);
  validNumber(intent.generation); validNumber(intent.deadlineMs);
  if(intent.workspaceId!==store.workspaceId||!['host-subagent','opencode','ci','publication'].includes(intent.route))
    reject('WRONG_SCOPE','Operation is not bound to this workspace or execution route',403);
  if(store.object(intent.projectId,kind,intent.operationId)||store.object(intent.projectId,attempt,intent.attemptId))
    reject('OPERATION_EXISTS','Reconcile the original operation and attempt',409);
  const operation=seal({schema:'runtime-operation/v1',intent:{...intent},intentDigest:valueDigest(intent),state:'INTENT',
    holder:null,leaseUntil:null,externalId:null,resultDigest:null,lastObservation:null});
  return {operation,objects:[operationObject(operation),{kind:attempt,id:intent.attemptId,
    value:{operationId:intent.operationId,intentDigest:operation.intentDigest}}]};
}
export function operationObject(op:Operation):StoredObject {
  return {kind,id:op.intent.operationId,value:op};
}
export function readOperation(store:RuntimeStore,projectId:string,operationId:string):Operation {
  const op=store.object(projectId,kind,slug(operationId)) as Operation|null;
  if(!op)return reject('NOT_FOUND','Unknown operation',404);
  const {digest,...body}=op;
  const i=op.intent;
  const link=store.object(projectId,attempt,i.attemptId);
  if(op.schema!=='runtime-operation/v1'||i.workspaceId!==store.workspaceId||i.projectId!==projectId||
     i.operationId!==operationId||digest!==valueDigest(body)||op.intentDigest!==valueDigest(i)||
     valueDigest(link)!==valueDigest({operationId,intentDigest:op.intentDigest}))
    reject('CORRUPT_STATE','Attempt binding changed',503);
  return op;
}

// Persist the claim before any external effect. Only an invocation whose
// transaction callback actually ran may launch, never a replayed receipt.
export function claimOperation(op:Operation,holder:string,now:number,leaseMs:number):Operation {
  validNumber(now); validNumber(leaseMs);
  if(op.state!=='INTENT'||now>=op.intent.deadlineMs)
    reject('RECONCILE_REQUIRED','Read the original operation before continuing',409);
  const {digest,...body}=op;
  return seal({...body,holder:requireDigest(holder),state:'CLAIMED',leaseUntil:Math.min(now+leaseMs,op.intent.deadlineMs)});
}
export function openOperation(op:Operation){
  return op.state==='CLAIMED'||op.state==='RUNNING'||op.state==='UNKNOWN';
}
export function recoveryAction(op:Operation,now:number) {
  validNumber(now);
  if(op.state==='INTENT')return now<op.intent.deadlineMs?'RECHECK_AUTHORITY':'EXPIRED';
  if(!openOperation(op))return 'READ_RECEIPT';
  if(op.state==='UNKNOWN'||now>=(op.leaseUntil??0)||!op.externalId)return 'RECONCILE';
  return 'FOLLOW_ORIGINAL';
}

// A trusted readback adapter may reconcile expired leases. A worker holding an
// expired lease, a client assertion or an absent external ID cannot do that.
export function observeOperation(op:Operation,fact:ExternalFact,source:{worker:string}|{readback:true},now:number) {
  exact(record(fact),['operationId','attemptId','generation','inputDigest','externalId','state','resultDigest','sourceDigest']);
  validNumber(now); validNumber(fact.generation); requireDigest(fact.sourceDigest);
  if(fact.operationId!==op.intent.operationId||fact.attemptId!==op.intent.attemptId||fact.inputDigest!==op.intent.inputDigest)
    reject('FACT_SCOPE','Observation belongs to a different operation',409);
  if(!['RUNNING','UNKNOWN','SUBMITTED','FAILED','CANCELLED'].includes(fact.state))
    reject('INVALID_STATE','Unsupported operation report');
  if(fact.state==='SUBMITTED')requireDigest(fact.resultDigest);
  else if(fact.resultDigest!==null)reject('UNEXPECTED_RESULT','Only a submitted candidate carries a result');
  if(fact.externalId!==null&&(!/^[A-Za-z0-9_.:-]+$/.test(string(fact.externalId,128))||containsInlineSecret(fact.externalId)))
    reject('INVALID_EXTERNAL_ID','Expected an opaque external ID');
  if(fact.externalId===null&&fact.state!=='UNKNOWN')reject('EXTERNAL_ID_REQUIRED','Bind the original external ID');
  if(op.externalId&&fact.externalId&&op.externalId!==fact.externalId)reject('FACT_SCOPE','External ID changed',409);
  const observation=valueDigest(fact);
  const unchanged=(disposition:'REPLAY'|'AUDIT_ONLY')=>({operation:op,disposition,observation});
  if('worker' in source&&source.worker!==op.holder)reject('WRONG_HOLDER','Lease holder mismatch',403);
  if(op.lastObservation===observation)return unchanged('REPLAY');
  if(!openOperation(op)||fact.generation!==op.intent.generation||
    (!('readback' in source&&source.readback===true)&&(now>=(op.leaseUntil??0)||op.state==='UNKNOWN')))
    return unchanged('AUDIT_ONLY');
  const {digest,...body}=op;
  return {operation:seal({...body,state:fact.state,externalId:fact.externalId??op.externalId,
    resultDigest:fact.resultDigest,lastObservation:observation}),disposition:'RECORDED' as const,observation};
}

// A never-claimed intent is the only case where the local writer can prove
// that no external worker was ever authorized, without a provider readback.
export function cancelUnclaimed(op:Operation,reasonDigest:string):Operation {
  if(op.state!=='INTENT'||op.holder!==null||op.externalId!==null||op.leaseUntil!==null)
    reject('RECONCILE_REQUIRED','A claimed operation must be reconciled',409);
  const {digest,...body}=op;
  return seal({...body,state:'CANCELLED',lastObservation:valueDigest({intentDigest:op.intentDigest,
    reasonDigest:requireDigest(reasonDigest),noDispatch:true})});
}
