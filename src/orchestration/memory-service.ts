import { lstatSync } from 'node:fs';
import { join } from 'node:path';
import { valueDigest } from '../lifecycle/base.js';
import { exact, record, reject, slug } from '../server/errors.js';
import { authorize, currentPrincipal, readPrivateJson, type Principal } from '../server/security.js';
import type { MutationResult, RuntimeStore, StoredObject } from '../server/store.js';
import { lifecycle, loadRun, privateRecord, type Run } from './operations.js';
import { projectPipelineMonitor, ciMemory } from './monitor.js';
import { readOperation } from './journal.js';
import { ProjectMemory, type MemoryLesson } from './memory.js';
import type { Retrospective } from './retrospective.js';
import { adjustedOrder, applyAdjustment, decideAdjustment, evaluateAdjustment, invalidateAdjustment,
  previewAdjustment, proposeAdjustment, type Adjustment, type AdjustmentAction, type AdjustmentContext,
  type AdjustmentPolicy, type AdjustmentQuota, type AdjustmentReport } from './improvement.js';

type Input=Record<string,unknown>;
type Inspect=(a:Principal,p:string,op:string,input:Input)=>unknown;
interface TaskStatus {
  taskId:string;operationId:string|null;issue:string|null;
  budget:{reason:string|null;consecutiveFailures:number;failureDigest:string|null}|null;
}
interface Policy extends AdjustmentPolicy {
  repeat:number;stallMs:number;windowMs:number;tokenThreshold:number|null;
}
interface Report extends AdjustmentReport {
  goalDigest:string;targetDigest:string;diagnosis:string;lastProgressAt:number;
  observations:{taskId:string;phase:string;operationId:string|null;reason:string|null}[];
  trigger:string|null;sourceRevision:number;policy:Policy|null;
  ci:ReturnType<typeof ciMemory>;unsettled:string[];
}
const prefix='orchestration-memory-';
const get=<T>(store:RuntimeStore,p:string,kind:string,id:string)=>store.object(p,prefix+kind,id) as T|null;
const put=(kind:string,id:string,value:unknown):StoredObject=>({kind:prefix+kind,id,value});
const key=(name:string,value:unknown)=>name+'-'+valueDigest(value).slice(7,55);
const latest=(s:RuntimeStore,p:string,id:string)=>get<Report>(s,p,'latest',id);
const active=(s:RuntimeStore,p:string,id:string)=>get<Adjustment>(s,p,'active',id);
const conflict=()=>reject('STALE_ADJUSTMENT','Read the current report, proposal and project revision',409);
const pending=(item:Adjustment)=>['PENDING_DECISION','ACCEPTED','PENDING_EVALUATION','RECONCILE'].includes(item.state);
const actions=['PRIORITIZE_INDEPENDENT','CHANGE_ACCEPTANCE','INCREASE_COST','CHANGE_ROLE','CHANGE_BASE','RELEASE'];
function requested(raw:unknown){
  if(raw===undefined)return 'PRIORITIZE_INDEPENDENT';
  if(typeof raw!=='string'||!actions.includes(raw))return reject('INVALID_ACTION','Unsupported adjustment');
  return raw as AdjustmentAction;
}
function policy(store:RuntimeStore,p:string):Policy|null{
  const file=join(store.root,'improvement-'+slug(p)+'.json');
  if(!lstatSync(file,{throwIfNoEntry:false}))return null;
  const raw=record(readPrivateJson(file));
  exact(raw,['schema','workspaceId','projectId','automatic','maxReplans','cooldownMs','expiresAt'],
    ['repeat','stallMs','windowMs','tokenThreshold']);
  if(raw.schema!=='runtime-improvement/v1'||raw.workspaceId!==store.workspaceId||raw.projectId!==p||
     typeof raw.automatic!=='boolean')return reject('INVALID_POLICY','Invalid project improvement binding',409);
  const number=(v:unknown,min=1)=>{
    if(!Number.isSafeInteger(v)||Number(v)<min)reject('INVALID_POLICY','Invalid policy limit',409);
    return Number(v);
  };
  return {automatic:raw.automatic,maxReplans:number(raw.maxReplans),cooldownMs:number(raw.cooldownMs,1),
    expiresAt:number(raw.expiresAt),repeat:number(raw.repeat??3),stallMs:number(raw.stallMs??300000),
    windowMs:number(raw.windowMs??86400000),tokenThreshold:raw.tokenThreshold===undefined?null:number(raw.tokenThreshold)};
}

// The report contains only scoped IDs, digests, measured quantities and fixed reason codes.
// Its identity ignores polling time, repeated heartbeats and writes to unrelated projects.
function observe(store:RuntimeStore,inspect:Inspect,actor:Principal,r:Run,settings:Policy|null):Report{
  const {instanceId,projectId:p}=r,at=Date.now();
  const instance=lifecycle(store,p,instanceId),{pins}=instance;
  const ci=ciMemory(store,p,instance);
  const unsettled:string[]=[];
  const {status}=inspect(actor,p,'orchestration.run.inspect',{instanceId}) as {status:TaskStatus[]};
  const history=inspect(actor,p,'orchestration.retrospective.inspect',{instanceId}) as Retrospective;
  const times=store.taskTimings(actor,p,instanceId);
  const blocked:string[]=[],unknown:string[]=[],completedIds:string[]=[];
  let lastProgressAt=r.startedAt,repeated=false,externalEffects=0;
  for(const timing of times.values())
    lastProgressAt=Math.max(lastProgressAt,timing.queuedMs??0,timing.startMs??0,timing.endMs??0);
  const observations=r.tasks.map(({pin,progress},i)=>{
    const {operationId,issue,budget}=status[i],taskId=pin.id;
    if(status[i].taskId!==taskId)reject('CORRUPT_STATE','Report task scope mismatch',503);
    const op=operationId?readOperation(store,p,operationId):null;
    if(op&&(op.intent.instanceId!==instanceId||op.intent.taskId!==taskId||op.intent.attemptId!==progress.attemptId))
      reject('CORRUPT_STATE','Report operation scope mismatch',503);
    if(op?.externalId)externalEffects++;
    const leaseLost=op&&op.leaseUntil!==null&&op.leaseUntil<=at&&['CLAIMED','RUNNING','UNKNOWN'].includes(op.state);
    const phase=leaseLost||op?.state==='UNKNOWN'?'UNKNOWN':progress.phase;
    if(phase==='VERIFIED')completedIds.push(taskId);
    if(['OFFERED','CLAIMED','RUNNING','UNKNOWN','SUBMITTED'].includes(phase))unsettled.push(taskId);
    if(phase==='UNKNOWN'||issue?.endsWith('UNKNOWN'))unknown.push(taskId);
    const reason=leaseLost&&pin.route==='host-subagent'?'HOST_DISCONNECTED':issue??budget?.reason??(phase==='PENDING'&&pin.dependsOn.some(id=>
      r.tasks.find(t=>t.pin.id===id)?.progress.phase!=='VERIFIED')?'WAITING_DEPENDENCY':
      phase==='OFFERED'&&pin.route==='host-subagent'?'AWAITING_HOST':
      phase==='SUBMITTED'?'AWAITING_VERIFICATION':['FAILED','REJECTED','CANCELLED','UNKNOWN'].includes(phase)?phase:null);
    if(reason)blocked.push(taskId);
    if(settings&&budget?.failureDigest&&budget.consecutiveFailures>=settings.repeat){
      const last=history.attempts.filter(a=>a.taskId===taskId).slice(-settings.repeat);
      repeated ||= last.length===settings.repeat&&last.every(a=>a.failureDigest===budget.failureDigest&&
        a.endMs!==null&&a.endMs>=at-settings.windowMs);
    }
    return {taskId,operationId,phase,reason};
  });
  const goalDigest=valueDigest([store.workspaceId,p,pins.goalRef]),targetDigest=valueDigest(pins.targetRef);
  const policyDigest=valueDigest([settings,history.policyDigest]);
  const conditionDigest=valueDigest([store.workspaceId,p,history.baseDigest,r.assetDigest,r.tasks.map(t=>t.pin),policyDigest]);
  const fingerprint=valueDigest([observations.map(o=>[o.taskId,o.reason]),status.map(s=>s.budget?.failureDigest??null)]);
  const evidenceDigest=valueDigest([r.pinsDigest,r.workflowDigest,r.control,r.tasks.map(t=>t.progress),observations,history.digest,ci]);
  const total=(field:'tokens'|'costMicros'|'waitMs'|'workMs')=>{
    const rows=history.attempts.map(a=>a[field]);
    return !rows.length||rows.includes(null)?null:rows.reduce<number>((a,b)=>a+b!,0);
  };
  const tokens=total('tokens');
  const trigger=unknown.length||ci.some(v=>v.diagnosis==='RECONCILE')?'RECONCILE':repeated?'REPEATED_FAILURE':
    settings?.tokenThreshold&&tokens!==null&&tokens>=settings.tokenThreshold?'BUDGET_THRESHOLD':
    completedIds.length===r.tasks.length?'COMPLETE':
    settings&&at-lastProgressAt>=settings.stallMs?'NO_PROGRESS':null;
  const diagnosis=trigger??(r.control.state!=='ACTIVE'?r.control.state:
    ci.find(o=>o.diagnosis)?.diagnosis??observations.find(o=>o.reason)?.reason??(observations.some(o=>o.phase==='RUNNING')?'RUNNING':'PENDING'));
  return {id:key('report',[instanceId,evidenceDigest,policyDigest,trigger]),instanceId,at,goalDigest,targetDigest,
    fingerprint,policyDigest,conditionDigest,evidenceDigest,blocked,unknown,completedIds,completed:completedIds.length,
    failures:history.failures.length,attempts:history.attempts.length,waitMs:total('waitMs'),workMs:total('workMs'),
    tokens,costMicros:total('costMicros'),duplicates:history.rework.reduce((a,b)=>a+b.attemptIds.length-1,0),
    interventions:r.control.sequence,externalEffects,diagnosis,lastProgressAt,observations,trigger,
    ci,unsettled,sourceRevision:store.revision(p),policy:settings};
}

export interface History {at:number;action:string;effect:string|null}
export function memoryMonitor(store:RuntimeStore,p:string,id:string){
  const report=latest(store,p,id);
  if(!report)return null;
  const a=active(store,p,id),history=get<History[]>(store,p,'history',id)??[];
  const run=loadRun(store,p,id);
  const stale=report.observations.some((v,i)=>v.phase!==run.tasks[i]?.progress.phase)||
    (a!==null&&a.expiresAt<=Date.now())||report.at<Date.now()-300000;
  const {at,blocked,unknown,completed,failures,waitMs,workMs,diagnosis}=report;
  return {at,blocked,unknown,completed,failures,waitMs,workMs,diagnosis,stale,
    adjustment:a?.state??null,effect:a?.assessment?.outcome??null,history,
    lessons:a?.state==='COMPLETED'&&!stale?1:0,...(a?{priority:a.after,previousPriority:a.before}:{})};
}

export function createMemoryService(store:RuntimeStore,inspect:Inspect){
  const memory=new ProjectMemory(store);
  const workspaceId=store.workspaceId;
  const reportById=(p:string,id:string)=>get<Report>(store,p,'report',id)??conflict();
  const reviewer=(a:Adjustment)=>a.decision?currentPrincipal(store.root,workspaceId,a.decision.actorId):null;
  function context(run:Run,report:Report):AdjustmentContext{
    return {workspaceId,run,report,goalDigest:report.goalDigest,now:Date.now(),policy:report.policy??undefined};
  }
  function verifyPermit(run:Run){
    const grant=privateRecord(store,'run-permit',run.projectId,run.instanceId);
    if(valueDigest(grant)!==run.authorityDigest||Number(grant.expiresAt)<=Date.now())conflict();
  }
  function ensureCurrent(actor:Principal,r:Run,original:Report){
    const fresh=observe(store,inspect,actor,r,policy(store,r.projectId));
    if(fresh.evidenceDigest!==original.evidenceDigest||fresh.policyDigest!==original.policyDigest||
      fresh.conditionDigest!==original.conditionDigest)conflict();
  }
  function advisory(actor:Principal,r:Run,report:Report){
    if(report.trigger==='RECONCILE'||report.unknown.length)return [];
    return memory.lessons(actor,r.projectId).filter(l=>l.fingerprint===report.fingerprint&&
      l.conditionDigest===report.conditionDigest&&l.policyDigest===report.policyDigest);
  }
  function read(actor:Principal,p:string,op:string,input:Input){
    authorize(actor,p,'read');
    if(op==='orchestration.memory.search'){
      const page=memory.search(actor,p,input);
      // Recheck the Python reader registration on every request. A different reader
      // must never inherit visibility of a previous reader's CI journal.
      if(Object.keys(input).some(k=>k!=='runId'))return page;
      const pipeline=projectPipelineMonitor(store,actor,p);
      if(!pipeline)return page;
      const runs=pipeline.runs.filter(v=>input.runId===undefined||input.runId===v.runId);
      return {...page,pipeline:{...pipeline,runs}};
    }
    if(op==='orchestration.memory.read'){
      exact(input,['id']);return memory.read(actor,p,slug(input.id));
    }
    if(op==='orchestration.lesson.search'){
      exact(input,[],['instanceId']);
      if(input.instanceId===undefined)return {lessons:memory.lessons(actor,p),authorizationGranted:false};
      const run=loadRun(store,p,slug(input.instanceId));
      return {lessons:advisory(actor,run,observe(store,inspect,actor,run,policy(store,p))),authorizationGranted:false};
    }
    const id=slug(input.instanceId),run=loadRun(store,p,id);
    if(op==='orchestration.retrospective.read'){
      exact(input,['instanceId'],['reportId']);
      const report=input.reportId===undefined?latest(store,p,id):reportById(p,slug(input.reportId));
      if(report&&report.instanceId!==id)conflict();
      return {instanceId:id,report,adjustment:active(store,p,id),readOnly:true,revision:store.revision(p)};
    }
    exact(input,['instanceId'],['action','proposalId']);
    const a=input.proposalId!==undefined?get<Adjustment>(store,p,'proposal',slug(input.proposalId)) : active(store,p,id);
    if(input.proposalId!==undefined&&(!a||a.instanceId!==id))conflict();
    if(input.action!==undefined&&input.proposalId!==undefined)conflict();
    const prior=input.proposalId!==undefined||input.action===undefined&&a&&
      (pending(a)||latest(store,p,id)?.id===a.reportId)?a:null;
    const report=prior?reportById(p,prior.reportId):latest(store,p,id);
    if(!report)return reject('REPORT_REQUIRED','Create a retrospective first',409);
    const action=requested(input.action);
    const view=prior??previewAdjustment(context(run,report),action);
    const history=get<History[]>(store,p,'history',id)??[];
    const quota=get<AdjustmentQuota>(store,p,'quota',report.goalDigest);
    const limit=report.policy?.maxReplans??1;
    const nextAt=quota?quota.lastAt+(report.policy?.cooldownMs??60000):null;
    const blocker=quota&&quota.used>=limit?'REPLAN_LIMIT':nextAt&&nextAt>Date.now()?'REPLAN_COOLDOWN':null;
    return {...view,sourceDigest:report.evidenceDigest,diagnosis:report.diagnosis,
      quota:{limit,used:quota?.used??0,nextAt,blocker},
      counterexamples:history.filter(row=>row.effect&&row.effect!=='IMPROVED'),
      unchanged:report.blocked,scope:'ORIGINAL_OBLIGATIONS',proposalId:prior?.id??null,digest:prior?.digest??view.subjectDigest,priority:view.after,
      previousPriority:view.before,status:prior?.state??'PREVIEW',blocked:report.blocked,unknown:report.unknown,
      effect:prior?.assessment?.outcome??null,releaseAuthorized:false,authorizationGranted:false};
  }
  function write(actor:Principal,p:string,op:string,input:Input):MutationResult{
    authorize(actor,p,'read');
    const instanceId=slug(input.instanceId),run=loadRun(store,p,instanceId);
    const objects:StoredObject[]=[];
    if(op==='orchestration.retrospective.create'){
      exact(input,['instanceId']);
      const fresh=observe(store,inspect,actor,run,policy(store,p));
      const previous=get<Report>(store,p,'report',fresh.id);
      const report=previous??fresh;
      if(!previous)objects.push(put('report',report.id,report));
      objects.push(put('latest',instanceId,report));
      const {goalDigest,fingerprint,evidenceDigest,policyDigest}=report;
      const data={instanceId,reportId:report.id,goalDigest,fingerprint,evidenceDigest,policyDigest,
        state:report.diagnosis,version:'v011'};
      return {objects,value:{...data,report,releaseAuthorized:false},event:{type:'retrospective-created',data}};
    }
    const current=active(store,p,instanceId);
    const last=op.endsWith('.invalidate')?get<Adjustment>(store,p,'proposal',slug(input.proposalId)):current;
    if(last&&last.instanceId!==instanceId)conflict();
    const proposing=op==='orchestration.adjustment.propose';
    const fields=['instanceId','proposalId','expectedDigest'];
    if(proposing)exact(input,['instanceId','reportId'],['action']);
    else {
      if(op.endsWith('.decide'))exact(input,[...fields,'decision']);
      else if(op.endsWith('.evaluate'))exact(input,fields,['baselineReportId']);
      else if(op.endsWith('.invalidate'))exact(input,[...fields,'counterexampleReportId']);
      else exact(input,fields);
      if(!last||last.id!==slug(input.proposalId)||last.digest!==input.expectedDigest)conflict();
    }
    const original=reportById(p,proposing?slug(input.reportId):last!.reportId);
    if(original.instanceId!==instanceId)conflict();
    const ctx=context(run,original);
    let next:Adjustment;
    if(proposing){
      if(latest(store,p,instanceId)?.id!==original.id||last&&pending(last)&&
        (last.reservation!==null||last.expiresAt>Date.now()&&last.runDigest===valueDigest(run)))conflict();
      ensureCurrent(actor,run,original);
      next=proposeAdjustment(ctx,actor,requested(input.action));
      if(get(store,p,'proposal',next.id))conflict();
    }else if(op.endsWith('.decide')){
      if(!['APPROVE','REJECT'].includes(String(input.decision))||typeof input.decision!=='string')
        return reject('INVALID_DECISION','Use APPROVE or REJECT');
      ensureCurrent(actor,run,original);
      next=decideAdjustment(ctx,last!,actor,input.decision==='APPROVE'?'ACCEPT':'REJECT');
    }else if(op.endsWith('.apply')){
      verifyPermit(run);ensureCurrent(actor,run,original);
      const quota=get<AdjustmentQuota>(store,p,'quota',ctx.goalDigest);
      const applied=applyAdjustment(ctx,last!,actor,quota,reviewer(last!));
      objects.push(put('quota',ctx.goalDigest,applied.quota));next=applied.adjustment;
    }else if(op.endsWith('.evaluate')){
      const after=latest(store,p,instanceId)??conflict();
      ensureCurrent(actor,run,after);
      const base=input.baselineReportId===undefined?original:reportById(p,slug(input.baselineReportId));
      if(base.goalDigest!==ctx.goalDigest||base.instanceId===instanceId&&base.id!==original.id)conflict();
      if(base.id!==original.id&&get(store,p,'active',base.instanceId))conflict();
      next=evaluateAdjustment(ctx,last!,actor,after,base);
    }else{
      const counter=reportById(p,slug(input.counterexampleReportId));
      if(counter.conditionDigest!==original.conditionDigest||counter.at<(last!.assessment?.at??last!.proposedAt)||
        counter.evidenceDigest===original.evidenceDigest)conflict();
      next=invalidateAdjustment(ctx,last!,actor,counter.evidenceDigest);
    }
    const history=get<History[]>(store,p,'history',instanceId)??[];
    history.push({at:ctx.now,action:next.state,effect:next.assessment?.outcome??null});
    objects.push(put('revision',next.digest,next),put('proposal',next.id,next),
      put('history',instanceId,history.slice(-20)));
    if(proposing||last?.id===current?.id)objects.push(put('active',instanceId,next));
    let lessonId:string|null=null;
    if(next.assessment){
      lessonId=key('lesson',next.digest);
      const lesson:MemoryLesson={id:lessonId,instanceId,fingerprint:original.fingerprint,policyDigest:original.policyDigest,
        conditionDigest:original.conditionDigest,evidenceDigest:next.assessment.evidenceDigest,at:next.assessment.at,
        action:'PRIORITIZE_INDEPENDENT',expiresAt:next.expiresAt,
        status:next.state==='COMPLETED'?'VERIFIED':next.assessment.outcome==='REVOKED'?'REVOKED':'INCONCLUSIVE'};
      objects.push(put('lesson',lessonId,lesson));
    }
    const data={instanceId,reportId:original.id,adjustmentId:next.id,goalDigest:ctx.goalDigest,state:next.state,
      policyDigest:original.policyDigest,fingerprint:next.fingerprint,evidenceDigest:next.digest,lessonId};
    return {objects,value:{...data,proposalId:next.id,digest:next.digest,adjustment:next,releaseAuthorized:false},
      event:{type:'adjustment-'+op.split('.').at(-1),data}};
  }
  function trigger(actor:Principal,r:Run){
    const settings=policy(store,r.projectId);
    if(!settings||settings.expiresAt<=Date.now())return;
    const report=observe(store,inspect,actor,r,settings),last=latest(store,r.projectId,r.instanceId);
    if(!report.trigger||last?.id===report.id||get(store,r.projectId,'report',report.id)||
      last&&last.fingerprint===report.fingerprint&&
      report.at-last.at<settings.cooldownMs&&report.trigger===last.trigger)return;
    return key('observe',[r.instanceId,report.id]);
  }
  // Produce at most one request per scheduler scan. Re-read all facts on
  // the next scan so a restart cannot turn a stale proposal into a dispatch.
  function automatic(actor:Principal,r:Run){
    const p=r.projectId,instanceId=r.instanceId;
    const settings=policy(store,p);
    if(!settings?.automatic||settings.expiresAt<=Date.now()||!r.automatic)return;
    const report=latest(store,p,instanceId);
    if(!report||!report.trigger||!['NO_PROGRESS','REPEATED_FAILURE'].includes(report.trigger)||
       valueDigest(report.policy)!==valueDigest(settings))return;
    const quota=get<AdjustmentQuota>(store,p,'quota',report.goalDigest);
    if(quota&&(quota.used>=settings.maxReplans||Date.now()-quota.lastAt<settings.cooldownMs))return;
    const a=active(store,p,instanceId);
    if(a&&pending(a)){
      if(!a.automatic||a.state!=='ACCEPTED'||a.reportId!==report.id||a.runDigest!==valueDigest(r)||a.expiresAt<=Date.now())return;
      ensureCurrent(actor,r,report);
      return {operation:'orchestration.adjustment.apply',input:{instanceId,proposalId:a.id,expectedDigest:a.digest},
        requestId:key('auto-apply',a.digest)};
    }
    if(a?.reportId===report.id)return;
    const fresh=observe(store,inspect,actor,r,settings);
    if(fresh.id!==report.id||!previewAdjustment(context(r,report)).automatic)return;
    verifyPermit(r);
    return {operation:'orchestration.adjustment.propose',input:{instanceId,reportId:report.id},
      requestId:key('auto-propose',report.id)};
  }
  function order(r:Run){
    const a=active(store,r.projectId,r.instanceId);
    if(!a||a.state!=='PENDING_EVALUATION')return r.tasks;
    const report=reportById(r.projectId,a.reportId);
    if(valueDigest(report.policy)!==valueDigest(policy(store,r.projectId)))return r.tasks;
    if(!a.automatic){
      const who=reviewer(a);
      if(!who||who.revision!==a.decision?.revision)return r.tasks;
      authorize(who,r.projectId,'decision.record');
    }
    verifyPermit(r);
    return adjustedOrder(r,a,Date.now());
  }
  return {read,write,trigger,automatic,order,close:()=>memory.close()};
}
