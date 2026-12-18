// One authenticated host owns child creation. No credentials or launch arguments
// are returned to the client. An intent must be stored before it is offered.
import { valueDigest } from '../lifecycle/base.js';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { exact, record, reject, slug, string } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';

export interface HostIntent {
  workspaceId: string; projectId: string; instanceId: string; taskId: string;
  roleId: string; attemptId: string; operationId: string;
  principalId: string; principalRevision: number; hostId: string;
  inputDigest: string; scopeDigest: string; authorityDigest: string;
  generation: number; deadlineMs: number;
}

export interface HostBinding {
  hostId: string; sessionId: string; agentId: string; contextId: string;
  scopeDigest: string; supportsDelegation: boolean;
}

export type DelegationState = 'OFFERED'|'CLAIMED'|'RUNNING'|'SUBMITTED'|'FAILED'|'UNKNOWN';
export interface Delegation {
  schema: 'runtime-host-delegation/v1'; route:'host-subagent';
  intent: HostIntent; intentDigest: string; state: DelegationState;
  binding: HostBinding|null; childId: string|null; leaseUntil: number|null;
  sequence: number; lastEvent: string|null; resultDigest: string|null;
  runtimeStartsAgent: false; independentlyVerified: false; releaseAuthorized: false;
  digest: string;
}

export function requireDigest(v:unknown):string {
  if (typeof v !== 'string' || !/^sha256:[0-9a-f]{64}$/.test(v)) {
    return reject('INVALID_DIGEST','Expected a SHA-256 reference');
  }
  return v;
}

function positive(v:number) {
  if (!Number.isSafeInteger(v) || v<=0) reject('INVALID_INPUT','Expected a positive integer');
}
function opaque(v:unknown):string {
  const id=string(v,128);
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(id) || containsInlineSecret(id))
    reject('INVALID_HOST_REFERENCE','Expected a non-secret host reference');
  return id;
}

function seal(body:Omit<Delegation,'digest'>):Delegation {
  return {...body,digest:valueDigest(body)};
}

export function readDelegation(d:Delegation):Delegation {
  const {digest,...body}=d;
  if (d.schema!=='runtime-host-delegation/v1'||d.route!=='host-subagent'||
      d.runtimeStartsAgent!==false || d.releaseAuthorized!==false || d.independentlyVerified!==false ||
      digest!==valueDigest(body)||d.intentDigest!==valueDigest(d.intent))
    reject('CORRUPT_DELEGATION','Delegation binding changed',503);
  return d;
}

function guard(d:Delegation, actor:Principal, now:number) {
  readDelegation(d);
  authorize(actor,d.intent.projectId,'execution.request',now);
  if (actor.id!==d.intent.principalId || actor.revision!==d.intent.principalRevision)
    reject('DELEGATION_AUTHORITY_CHANGED','Original principal and revision required',403);
}

export function offerDelegation(intent:HostIntent):Delegation {
  const ids=['workspaceId','projectId','instanceId','taskId','roleId','attemptId','operationId','principalId','hostId'] as const;
  exact(record(intent),[...ids,'principalRevision','inputDigest','scopeDigest','authorityDigest','generation','deadlineMs']);
  for (const k of ids) slug(intent[k]);
  for (const v of [intent.generation,intent.principalRevision,intent.deadlineMs]) positive(v);
  for (const v of [intent.inputDigest,intent.scopeDigest,intent.authorityDigest]) requireDigest(v);
  return seal({schema:'runtime-host-delegation/v1',route:'host-subagent',intent:{...intent},
    intentDigest:valueDigest(intent),state:'OFFERED',binding:null,childId:null,leaseUntil:null,sequence:0,
    lastEvent:null,resultDigest:null,runtimeStartsAgent:false,independentlyVerified:false,releaseAuthorized:false});
}

// The service adapter supplies the authenticated binding, never a field copied
// out of a model's tool arguments. Claims allocate no execution authority twice.
export function claimDelegation(d:Delegation, actor:Principal, binding:HostBinding,
                               intentDigest:string, now:number, leaseMs:number):Delegation {
  guard(d,actor,now);
  positive(leaseMs);
  exact(record(binding),['hostId','sessionId','agentId','contextId','scopeDigest','supportsDelegation']);
  for (const id of [binding.sessionId,binding.agentId,binding.contextId]) opaque(id);
  if (binding.supportsDelegation!==true || binding.hostId!==d.intent.hostId ||
      binding.scopeDigest!==d.intent.scopeDigest || d.intentDigest!==intentDigest)
    reject('HOST_SCOPE_MISMATCH','Host capability, intent or scope mismatch',403);
  if (d.state!=='OFFERED') reject('HOST_ALREADY_CLAIMED','Read the existing claim before resuming',409);
  if (now>=d.intent.deadlineMs) reject('DEADLINE','Expired delegation',409);
  const {digest,...body}=d;
  return seal({...body,binding:{...binding},state:'CLAIMED',leaseUntil:Math.min(d.intent.deadlineMs,now+leaseMs)});
}

export interface HostObservation {
  generation:number; sequence:number; previousDigest:string;
  childId:string; state:'RUNNING'|'SUBMITTED'|'FAILED'|'UNKNOWN';
  resultDigest:string|null;
}

export function observeDelegation(d:Delegation, actor:Principal, host:HostBinding,
                                  event:HostObservation, now:number) {
  guard(d,actor,now);
  if (!d.binding || valueDigest(host)!==valueDigest(d.binding))
    reject('FOREIGN_DELEGATION','Claim belongs to another host session',403);
  exact(record(event),['generation','sequence','previousDigest','childId','state','resultDigest']);
  opaque(event.childId); positive(event.generation); positive(event.sequence); requireDigest(event.previousDigest);
  if (!['RUNNING','SUBMITTED','FAILED','UNKNOWN'].includes(event.state))
    reject('INVALID_HOST_STATE','A host cannot approve or pass a task');
  if (event.state==='SUBMITTED') requireDigest(event.resultDigest);
  else if (event.resultDigest!==null) reject('INVALID_HOST_RESULT','Unexpected result reference');
  if (d.childId!==null && d.childId!==event.childId) reject('CHILD_MISMATCH','Original child required',409);
  const eventDigest=valueDigest(event);
  if (d.lastEvent===eventDigest) return {delegation:d,disposition:'REPLAY' as const,eventDigest};
  if (event.generation!==d.intent.generation || now>=(d.leaseUntil??0) ||
      !['CLAIMED','RUNNING'].includes(d.state))
    return {delegation:d,disposition:'AUDIT_ONLY' as const,eventDigest};
  if (event.previousDigest!==d.digest || event.sequence!==d.sequence+1)
    reject('HOST_SEQUENCE_CONFLICT','Read the current receipt and reconcile',409);
  if (d.state==='CLAIMED' && event.state!=='RUNNING' && event.state!=='UNKNOWN')
    reject('MISSING_CHILD_START','Report the actual child before its result',409);
  const {digest,...body}=d;
  const delegation=seal({...body,childId:event.childId,state:event.state,resultDigest:event.resultDigest,
    sequence:event.sequence,lastEvent:eventDigest});
  return {delegation,disposition:'RECORDED' as const,eventDigest};
}
