import { valueDigest } from '../lifecycle/base.js';
import { exact, record, reject, slug, string } from '../server/errors.js';
import { requireDigest } from './host-delegation.js';

export type Route='host-subagent'|'opencode';
export type Purpose='design'|'develop'|'test-design'|'verify'|'review';
export interface TaskSpec {
  id:string; roleId:string; purpose:Purpose; dependsOn:string[]; writePaths:string[];
}
export interface TaskPin extends TaskSpec {
  route:Route; profileId:string; scopeDigest:string;
}
export interface RoleScope {
  id:string; route:Route; profileId:string; tools:string[]; paths:string[];
}
export type TaskPhase='PENDING'|'OFFERED'|'CLAIMED'|'RUNNING'|'UNKNOWN'|'SUBMITTED'|'FAILED'|'VERIFIED'|'REJECTED'|'CANCELLED';
export interface TaskProgress {
  phase:TaskPhase; attemptId:string|null; generation:number; inputDigest:string|null;
  resultDigest:string|null; evidenceDigest:string|null; identity:string|null;
}
export interface ScheduledTask { pin:TaskPin; progress:TaskProgress }
export interface AvailableRoutes {hostConnected:boolean; hostDelegation:boolean; openCodeAvailable:boolean; usableProfiles:readonly string[]}
export function freshProgress(generation=0):TaskProgress {
  return {phase:'PENDING',attemptId:null,generation,inputDigest:null,resultDigest:null,evidenceDigest:null,identity:null};
}
export function unresolved(p:TaskPhase) { return p==='OFFERED'||p==='CLAIMED'||p==='RUNNING'||p==='UNKNOWN'||p==='SUBMITTED'; }
function checkedPath(input:unknown):string {
  const path=string(input,512);
  if(path.includes('\\') || path.includes(':') || path.split('/').some(x=>!x||x==='.'||x==='..'||x.toLowerCase()==='.git'))
    reject('INVALID_WRITE_SCOPE','Expected a repository-relative path');
  return path;
}
function inside(path:string,scope:string) {
  return scope==='.'||path===scope||path.startsWith(scope+'/');
}
export function overlaps(a:readonly string[],b:readonly string[]):boolean {
  // Be conservative on case-insensitive and Unicode-normalizing workspaces.
  const key=(s:string)=>s.normalize('NFD').toLowerCase();
  return a.some(x=>b.some(y=>inside(key(x),key(y))||inside(key(y),key(x))));
}

export function compileTasks(input:unknown, roles:readonly RoleScope[]):ScheduledTask[] {
  if(!Array.isArray(input)||!input.length||input.length>128) reject('INVALID_TASKS','Expected 1 to 128 tasks');
  const byRole=new Map(roles.map(role=>[role.id,role]));
  if(byRole.size!==roles.length) reject('DUPLICATE_ROLE','Use one binding per role');
  const tasks=input.map((value):ScheduledTask=>{
    const data=record(value); exact(data,['id','roleId','purpose','dependsOn','writePaths']);
    const id=slug(data.id),roleId=slug(data.roleId),purpose=string(data.purpose) as Purpose;
    const role=byRole.get(roleId);
    if(!role||!['host-subagent','opencode'].includes(role.route)) return reject('ROLE_NOT_BOUND','Unknown execution route');
    if(!['design','develop','test-design','verify','review'].includes(purpose)||
       !Array.isArray(data.dependsOn)||!Array.isArray(data.writePaths))
      return reject('INVALID_TASK','Expected dependencies, purpose and paths');
    const dependsOn=data.dependsOn.map(slug),writePaths=data.writePaths.map(checkedPath);
    if(new Set(dependsOn).size!==dependsOn.length||new Set(writePaths).size!==writePaths.length||
       dependsOn.includes(id)) reject('INVALID_DEPENDENCY','Duplicate entry or self reference');
    if(writePaths.length && (purpose==='verify'||purpose==='review'||
       !role.tools.some(t=>t==='edit'||t==='write')||
       !writePaths.every(path=>role.paths.some(scope=>inside(path,scope)))))
      reject('PATH_AUTHORITY','Write scope exceeds role permissions',403);
    const scopeDigest=valueDigest({role,writePaths,purpose});
    return {pin:{id,roleId,purpose,dependsOn,writePaths,scopeDigest,profileId:role.profileId,route:role.route},progress:freshProgress()};
  });
  const pending=new Map(tasks.map(t=>[t.pin.id,t]));
  if(pending.size!==tasks.length) reject('DUPLICATE_TASK','Task IDs must be unique');
  const ordered:ScheduledTask[]=[],seen=new Set<string>();
  while(pending.size){
    const before=pending.size;
    for(const [id,task] of pending){
      if(task.pin.dependsOn.every(k=>seen.has(k))){
        ordered.push(task); pending.delete(id); seen.add(id);
      }
    }
    if(pending.size===before)reject('INVALID_DEPENDENCY','Missing dependency or cycle');
  }
  return ordered;
}

export function schedulingDecision(task:ScheduledTask, tasks:readonly ScheduledTask[], available:AvailableRoutes) {
  if(task.progress.phase!=='PENDING') return task.progress.phase;
  if(task.pin.dependsOn.some(id=>tasks.find(t=>t.pin.id===id)?.progress.phase!=='VERIFIED'))return 'WAITING_DEPENDENCY';
  if(tasks.some(t=>unresolved(t.progress.phase)&&overlaps(t.pin.writePaths,task.pin.writePaths)))return 'WRITE_CONFLICT';
  if(task.pin.route==='host-subagent'){
    if(!available.hostConnected)return 'WAITING_HOST';
    if(!available.hostDelegation)return 'MISSING_HOST_CAPABILITY';
  } else {
    if(!available.openCodeAvailable)return 'MISSING_OPENCODE';
    if(!available.usableProfiles.includes(task.pin.profileId))return 'WAITING_MODEL';
  }
  return 'READY';
}

export function taskInput(task:ScheduledTask,tasks:readonly ScheduledTask[],baseDigest:string) {
  const dependencies=task.pin.dependsOn.map(id=>{
    const upstream=tasks.find(t=>t.pin.id===id)?.progress;
    if(upstream?.phase!=='VERIFIED')return reject('WAITING_DEPENDENCY','Independent verification required',409);
    return {id,result:requireDigest(upstream.resultDigest),evidence:requireDigest(upstream.evidenceDigest)};
  });
  return valueDigest({pin:task.pin,baseDigest:requireDigest(baseDigest),dependencies});
}

export interface Verification {
  attemptId:string; inputDigest:string; resultDigest:string; evidenceDigest:string;
  verifierId:string; decision:'ACCEPT'|'REJECT';
}

// Only a trusted verifier adapter may supply this result. Never accept a
// pass/fail assertion directly from the worker or the originating MCP client.
export function verifySubmission(task:ScheduledTask,evidence:Verification,authors:readonly string[]):ScheduledTask {
  const prev=task.progress;
  if(prev.phase!=='SUBMITTED'||prev.attemptId!==slug(evidence.attemptId)||
     prev.inputDigest!==requireDigest(evidence.inputDigest)||prev.resultDigest!==requireDigest(evidence.resultDigest))
    reject('STALE_VERIFICATION','The original submitted attempt and digests are required',409);
  const verifier=string(evidence.verifierId);
  if(!prev.identity||prev.identity===verifier||authors.includes(verifier))
    reject('SELF_APPROVAL','An independent verifier is required',403);
  if(evidence.decision!=='ACCEPT'&&evidence.decision!=='REJECT')reject('INVALID_DECISION','Unknown review outcome');
  return {...task,progress:{...prev,phase:evidence.decision==='ACCEPT'?'VERIFIED':'REJECTED',
    evidenceDigest:requireDigest(evidence.evidenceDigest)}};
}

// Recompute the dependency closure. Never erase a possibly active attempt.
export function invalidate(tasks:readonly ScheduledTask[],changed:readonly string[]) {
  const reset=new Set(changed);
  if(!reset.size||changed.some(id=>!tasks.some(t=>t.pin.id===id)))reject('UNKNOWN_TASK','Select existing changes');
  let count=0;
  while(count!==reset.size){
    count=reset.size;
    for(const task of tasks)if(task.pin.dependsOn.some(id=>reset.has(id)))reset.add(task.pin.id);
  }
  return tasks.map(task=>{
    if(!reset.has(task.pin.id))return task;
    if(unresolved(task.progress.phase))reject('RECONCILE_REQUIRED','Resolve active attempts before replacing inputs',409);
    return {...task,progress:freshProgress(task.progress.generation)};
  });
}
