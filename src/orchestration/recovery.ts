import { valueDigest } from '../lifecycle/base.js';
import { reject, slug } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';
import { requireDigest, type HostBinding } from './host-delegation.js';
import { invalidate, unresolved, type ScheduledTask } from './scheduler.js';

export type ControlState='ACTIVE'|'PAUSED'|'TAKEN_OVER'|'CANCELLED';
export interface Control {
  state:ControlState; owner:string|null; codeDigest:string; sequence:number;
  previous:string|null; actorId:string|null; reasonDigest:string|null;
}
export function initialControl(codeDigest:string):Control {
  return {state:'ACTIVE',owner:null,codeDigest:requireDigest(codeDigest),sequence:0,previous:null,actorId:null,reasonDigest:null};
}
export function outstanding(tasks:readonly ScheduledTask[]){
  return tasks.filter(t=>unresolved(t.progress.phase)).map(t=>({
    taskId:t.pin.id,attemptId:t.progress.attemptId,phase:t.progress.phase,writePaths:t.pin.writePaths
  }));
}
export type Intervention='PAUSE'|'RESUME'|'TAKE_OVER'|'RETURN'|'CANCEL';
export interface ChangeReadback {
  // Server-observed, not supplied by an agent, owner or dashboard.
  codeDigest:string; affectedTaskIds:string[]; impactDigest?:string;
}
export function intervene(projectId:string,control:Control,tasks:ScheduledTask[],actor:Principal,
                          action:Intervention,reasonDigest:string,readback:ChangeReadback,now:number){
  authorize(actor,projectId,'execution.request',now);
  if(!Number.isSafeInteger(now)||now<=0||!Number.isFinite(Date.parse(actor.expiresAt)))
    reject('INVALID_AUTHORITY','Current authorization required',403);
  requireDigest(reasonDigest);requireDigest(readback.codeDigest);
  const old=control.state;
  if(old==='CANCELLED')reject('TERMINAL','Cancelled work cannot be resumed',409);
  const pending=outstanding(tasks);
  const next:Control={...control,sequence:control.sequence+1,actorId:actor.id,previous:valueDigest(control),reasonDigest};
  let updated=tasks;
  if(action==='PAUSE'&&old==='ACTIVE')next.state='PAUSED';
  else if(action==='CANCEL'){
    next.state='CANCELLED'; next.owner=null;
    // In-flight attempts stay outstanding. Cancellation is not a terminal
    // external receipt and cannot release a reservation or a write fence.
    updated=tasks.map(t=>t.progress.phase==='PENDING'?{...t,progress:{...t.progress,phase:'CANCELLED'}}:t);
  } else if(action==='TAKE_OVER'&&old==='PAUSED'){
    if(pending.some(t=>t.writePaths.length))reject('RECONCILE_REQUIRED','Writers must be fenced before takeover',409);
    if(control.codeDigest!==readback.codeDigest)reject('CODE_CHANGED','Reconcile code before takeover',409);
    next.state='TAKEN_OVER';next.owner=actor.id;
  } else if((action==='RETURN'&&old==='TAKEN_OVER')||(action==='RESUME'&&old==='PAUSED')){
    if(old==='TAKEN_OVER'&&control.owner!==actor.id)
      reject('WRONG_OWNER','Only the authenticated takeover owner may return control',403);
    if(control.codeDigest!==readback.codeDigest){
      if(readback.affectedTaskIds.length)updated=invalidate(tasks,readback.affectedTaskIds);
      else if(readback.impactDigest===undefined)reject('IMPACT_UNKNOWN','A changed tree requires impact analysis',409);
      else requireDigest(readback.impactDigest);
      next.codeDigest=readback.codeDigest;
    }
    next.state=action==='RETURN'?'PAUSED':'ACTIVE'; next.owner=null;
  } else reject('CONTROL_CONFLICT','Invalid control transition',409);
  return {control:next,tasks:updated,outstanding:pending};
}

export interface HostUse {
  binding:HostBinding; purpose:ScheduledTask['pin']['purpose']; attemptId:string;
  tools:string[]; paths:string[]; settled:boolean;
}
export interface HostCapabilities {isolatedContext:boolean; attenuatedPermissions:boolean}
export function agentIdentity(b:HostBinding){return valueDigest({hostId:b.hostId,agentId:b.agentId});}
export function assertReusable(history:readonly HostUse[],use:HostUse,capabilities:HostCapabilities){
  slug(use.attemptId);
  const prior=history.filter(h=>agentIdentity(h.binding)===agentIdentity(use.binding));
  if(!prior.length)return;
  if(prior.some(h=>!h.settled))reject('AGENT_BUSY','An agent may only work on one task at a time',409);
  if([use,...prior].some(h=>['verify','review'].includes(h.purpose)))
    reject('SELF_APPROVAL','Independent work requires a different identity',403);
  if(!capabilities.isolatedContext||!capabilities.attenuatedPermissions||
     prior.some(h=>h.binding.contextId===use.binding.contextId||h.attemptId===use.attemptId))
    reject('NEW_AGENT_REQUIRED','Require a fresh agent or verified isolated context and permission reset',409);
  // Refuse additive authority. Reuse can retain or narrow the most recent scope.
  const last=prior.at(-1)!;
  if(use.tools.some(t=>!last.tools.includes(t))||use.paths.some(p=>!last.paths.some(q=>q===p||p.startsWith(q+'/'))))
    reject('NEW_AGENT_REQUIRED','Agent scope would expand',403);
}
