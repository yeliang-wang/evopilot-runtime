import { valueDigest } from '../lifecycle/base.js';
import { reject, slug } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';
import { requireDigest } from './host-delegation.js';
import type { Run } from './operations.js';
import { overlaps, unresolved, type ScheduledTask } from './scheduler.js';

// The service resolves all facts from project-scoped records. These types are
// internal inputs, never the request accepted by a CLI or MCP operation.
export interface AdjustmentReport {
  id:string; instanceId:string; fingerprint:string; policyDigest:string; conditionDigest:string;
  evidenceDigest:string; at:number; blocked:string[]; unknown:string[];
  completed:number; failures:number; attempts:number; waitMs:number|null; workMs:number|null; tokens:number|null;
  completedIds?:string[]; duplicates?:number; interventions?:number; costMicros?:number|null; externalEffects?:number;
  observations?:{taskId:string; phase:string; operationId:string|null; reason:string|null}[];
}
export interface AdjustmentPolicy {
  automatic:boolean; maxReplans:number; cooldownMs:number; expiresAt:number;
}
export interface AdjustmentContext {
  workspaceId:string; run:Run; report:AdjustmentReport; goalDigest:string; now:number; policy?:AdjustmentPolicy;
}
const actions = ['PRIORITIZE_INDEPENDENT','CHANGE_ACCEPTANCE','INCREASE_COST','CHANGE_ROLE','CHANGE_BASE','RELEASE'] as const;
export type AdjustmentAction = typeof actions[number];
type Phase = 'PENDING_DECISION'|'ACCEPTED'|'REJECTED'|'PENDING_EVALUATION'|'COMPLETED'|'ROLLED_BACK'|'RECONCILE';
type Assessment = {
  outcome:'IMPROVED'|'INEFFECTIVE'|'REGRESSION'|'FAILED'|'UNKNOWN'|'REVOKED';
  reviewerId:string; reviewerRevision:number; at:number;
  baselineDigest:string; evidenceDigest:string; counterexample:string|null;
  sourceDigest:string; externalEffects:number|null; unresolved:{taskId:string;operationId:string|null}[];
};
interface Preview {
  workspaceId:string; projectId:string; instanceId:string; reportId:string; reportDigest:string;
  goalDigest:string; runDigest:string; policyDigest:string; rulesDigest:string; conditionDigest:string; fingerprint:string;
  action:AdjustmentAction; before:string[]; after:string[]; prioritized:string[];
  applicable:boolean; automatic:boolean; expiresAt:number; requiresDecision:boolean;
  impact:'SCHEDULING_ONLY'|'ADVISORY_ONLY'; rollback:'RESTORE_ORDER'|'NO_EFFECT';
  basisDigest:string; risks:readonly string[]; estimate:'HYPOTHESIS'; estimatedSavingsMs:null;
  additionalCostMicros:0; additionalGrants:0; dispatches:0; releaseAuthorized:false;
  subjectDigest:string;
}
export interface Adjustment extends Preview {
  schema:'runtime-adjustment/v1'; id:string; state:Phase; previous:string|null;
  proposerId:string; proposerRevision:number; proposedAt:number;
  decision:{actorId:string; revision:number; choice:'ACCEPT'|'REJECT'; at:number}|null;
  reservation:string|null; appliedAt:number|null; assessment:Assessment|null; digest:string;
}
export interface AdjustmentQuota {
  workspaceId:string; projectId:string; goalDigest:string; used:number; lastAt:number;
  lastReservation:string; digest:string;
}

function seal<T extends object>(body:T) {
  return {...body,digest:valueDigest(body)};
}
function verify(value:{digest:string}) {
  const {digest, ...body}=value;
  if (digest!==valueDigest(body)) reject('ADJUSTMENT_CORRUPT','Stored adjustment evidence changed',409);
}
function count(value:number) {
  if (!Number.isSafeInteger(value)||value<0) reject('INVALID_MEASUREMENT','Expected a nonnegative integer');
  return value;
}
function checkReport(report:AdjustmentReport, now:number) {
  slug(report.id); slug(report.instanceId);
  for (const key of ['fingerprint','policyDigest','conditionDigest','evidenceDigest'] as const)
    requireDigest(report[key]);
  if (count(report.at)>count(now)) reject('FUTURE_REPORT','Report is newer than this observation',409);
  for (const n of [report.completed,report.failures,report.attempts]) count(n);
  for (const n of [report.waitMs,report.workMs,report.tokens,report.duplicates,report.interventions,
                    report.costMicros,report.externalEffects]) if (n!=null) count(n);
  if (report.completedIds && (report.completedIds.length!==report.completed ||
      new Set(report.completedIds.map(slug)).size!==report.completed))
    reject('INVALID_MEASUREMENT','Completed obligations must have distinct original identities');
}
function policy(ctx:AdjustmentContext):AdjustmentPolicy {
  const rules=ctx.policy??{automatic:false,maxReplans:1,cooldownMs:60_000,expiresAt:ctx.report.at+86_400_000};
  count(rules.cooldownMs);
  if (typeof rules.automatic!=='boolean'||!count(rules.maxReplans)||!count(rules.expiresAt))
    reject('ADJUSTMENT_POLICY','Invalid replan limits');
  return rules;
}
function checkContext(ctx:AdjustmentContext) {
  slug(ctx.workspaceId); slug(ctx.run.projectId); requireDigest(ctx.goalDigest);
  checkReport(ctx.report,ctx.now);
  if (ctx.run.instanceId!==ctx.report.instanceId) reject('ADJUSTMENT_SCOPE','Report belongs to another run',403);
}
function actorScope(ctx:AdjustmentContext, actor:Principal, decision=false) {
  authorize(actor,ctx.run.projectId,decision?'decision.record':'execution.request',ctx.now);
  slug(actor.id);
  if (!Number.isFinite(Date.parse(actor.expiresAt)) || !count(actor.revision))
    reject('AUTHORITY_CHANGED','Current project principal required',403);
}
function checkRevision(ctx:AdjustmentContext, a:Adjustment) {
  checkContext(ctx); verify(a);
  if (a.schema!=='runtime-adjustment/v1'||a.workspaceId!==ctx.workspaceId||a.projectId!==ctx.run.projectId||
      a.instanceId!==ctx.run.instanceId||a.goalDigest!==ctx.goalDigest||a.reportDigest!==valueDigest(ctx.report))
    reject('ADJUSTMENT_SCOPE','Reload the original project, goal and report',403);
}
function next(a:Adjustment, changes:Partial<Pick<Adjustment,'state'|'decision'|'reservation'|'appliedAt'|'assessment'>>) {
  const {digest,...body}=a;
  return seal({...body,...changes,previous:digest});
}

// A changed priority cannot clear any fence. Existing admission, all-project
// writer checks and the original resource reservations still run at dispatch.
function independent(run:Run, report:AdjustmentReport) {
  const tasks=run.tasks;
  const blocked=new Set([...report.blocked,...report.unknown]);
  const byId=new Map(tasks.map(t=>[t.pin.id,t]));
  if (run.control.state!=='ACTIVE'||byId.size!==tasks.length||
      [...blocked].some(id=>!byId.has(id))) return [];
  const waiting=tasks.filter(({pin,progress})=>blocked.has(pin.id)||
    unresolved(progress.phase)||progress.phase==='FAILED'||progress.phase==='REJECTED'||
    pin.dependsOn.some(id=>byId.get(id)?.progress.phase!=='VERIFIED'));
  if (!waiting.length) return [];
  return tasks.filter(task=>{
    if (task.progress.phase!=='PENDING'||task.progress.attemptId!==null||
        task.progress.generation!==0||waiting.includes(task)) return false;
    return !waiting.some(other=>overlaps(other.pin.writePaths,task.pin.writePaths)||
      ((unresolved(other.progress.phase)||blocked.has(other.pin.id))&&other.pin.profileId===task.pin.profileId));
  }).map(t=>t.pin.id);
}

export function previewAdjustment(ctx:AdjustmentContext, action:AdjustmentAction='PRIORITIZE_INDEPENDENT'):Preview {
  checkContext(ctx);
  if (!actions.includes(action)) reject('ADJUSTMENT_ACTION','Unknown change');
  const {workspaceId,run,report,goalDigest}=ctx;
  const rules=policy(ctx);
  const before=run.tasks.map(t=>t.pin.id);
  const prioritized=action==='PRIORITIZE_INDEPENDENT'?independent(run,report):[];
  const after=[...prioritized,...before.filter(id=>!prioritized.includes(id))];
  const applicable=prioritized.length>0&&after.some((id,i)=>before[i]!==id);
  const automatic=applicable&&rules.automatic&&run.automatic;
  const body={
    workspaceId,projectId:run.projectId,instanceId:run.instanceId,reportId:report.id,
    reportDigest:valueDigest(report),goalDigest,runDigest:valueDigest(run),
    policyDigest:report.policyDigest,rulesDigest:valueDigest(rules),conditionDigest:report.conditionDigest,
    fingerprint:report.fingerprint,action,before,after,prioritized,applicable,automatic,
    expiresAt:rules.expiresAt,requiresDecision:!automatic,
    impact:applicable?'SCHEDULING_ONLY':'ADVISORY_ONLY',rollback:applicable?'RESTORE_ORDER':'NO_EFFECT',
    basisDigest:report.evidenceDigest,risks:[...new Set([...report.blocked,...report.unknown])],
    estimate:'HYPOTHESIS',estimatedSavingsMs:null,
    additionalCostMicros:0,additionalGrants:0,dispatches:0,releaseAuthorized:false
  } as const;
  return {...body,subjectDigest:valueDigest(body)};
}

export function proposeAdjustment(ctx:AdjustmentContext, actor:Principal, action?:AdjustmentAction):Adjustment {
  actorScope(ctx,actor);
  const preview=previewAdjustment(ctx,action);
  if (preview.expiresAt<=ctx.now) reject('ADJUSTMENT_EXPIRED','Refresh the report or policy',409);
  const id='adjust-'+valueDigest([preview.subjectDigest,actor.id,actor.revision]).slice(7,47);
  return seal({...preview,id,schema:'runtime-adjustment/v1' as const,
    state:preview.automatic?'ACCEPTED' as const:'PENDING_DECISION' as const,previous:null,
    proposerId:actor.id,proposerRevision:actor.revision,proposedAt:ctx.now,
    decision:null,reservation:null,appliedAt:null,assessment:null});
}

function checkCurrent(ctx:AdjustmentContext, a:Adjustment) {
  checkRevision(ctx,a);
  const preview=previewAdjustment(ctx,a.action);
  const recorded=Object.fromEntries(Object.keys(preview).map(k=>[k,a[k as keyof Preview]]));
  if (ctx.now<a.proposedAt||ctx.now>=a.expiresAt||valueDigest(preview)!==valueDigest(recorded))
    reject('ADJUSTMENT_STALE','The report, execution facts or policy changed',409);
}
function independentReviewer(ctx:AdjustmentContext, a:Adjustment, actor:Principal) {
  actorScope(ctx,actor,true);
  if (actor.id===a.proposerId||actor.id===ctx.run.principalId)
    reject('SELF_APPROVAL','Use an independent reviewer',403);
}
export function decideAdjustment(ctx:AdjustmentContext, a:Adjustment, actor:Principal, decision:'ACCEPT'|'REJECT'):Adjustment {
  checkCurrent(ctx,a); independentReviewer(ctx,a,actor);
  if (a.state!=='PENDING_DECISION'||(decision!=='ACCEPT'&&decision!=='REJECT'))
    reject('ADJUSTMENT_DECISION','No such pending decision',409);
  if (decision==='ACCEPT'&&!a.applicable)
    reject('ADJUSTMENT_SCOPE','Use the owning change process for this proposal',403);
  return next(a,{state:decision==='ACCEPT'?'ACCEPTED':'REJECTED',
    decision:{actorId:actor.id,revision:actor.revision,choice:decision,at:ctx.now}});
}

export function applyAdjustment(ctx:AdjustmentContext, a:Adjustment, actor:Principal,
                                quota:AdjustmentQuota|null, reviewer?:Principal|null) {
  checkCurrent(ctx,a); actorScope(ctx,actor);
  if (actor.id!==ctx.run.principalId||actor.revision!==ctx.run.principalRevision||
      !a.applicable||a.action!=='PRIORITIZE_INDEPENDENT'||a.state!=='ACCEPTED'||a.reservation)
    reject('ADJUSTMENT_NOT_AUTHORIZED','An approved scheduling change and the run owner are required',403);
  if (!a.automatic) {
    if (!reviewer||a.decision?.choice!=='ACCEPT'||reviewer.id!==a.decision.actorId||
        reviewer.revision!==a.decision.revision||a.decision.at>ctx.now)
      return reject('AUTHORITY_CHANGED','Revalidate the independent decision',403);
    independentReviewer(ctx,a,reviewer);
  }
  const {workspaceId,projectId,goalDigest}=a;
  const rules=policy(ctx);
  // Shared across all child tasks and failure fingerprints in this goal.
  if (quota) {
    verify(quota);
    if (quota.workspaceId!==workspaceId||quota.projectId!==projectId||quota.goalDigest!==goalDigest)
      reject('ADJUSTMENT_SCOPE','Quota belongs to another goal',403);
    if (count(quota.used)>=rules.maxReplans) reject('REPLAN_LIMIT','Goal replan limit reached',409);
    if (ctx.now-count(quota.lastAt)<rules.cooldownMs) reject('REPLAN_COOLDOWN','Observe the original adjustment',409);
  }
  const reservation=valueDigest({subject:a.subjectDigest,approval:a.digest});
  if (quota?.lastReservation===reservation) reject('ALREADY_RESERVED','Read original request',409);
  const updated=seal({workspaceId,projectId,goalDigest,used:(quota?.used??0)+1,lastAt:ctx.now,lastReservation:reservation});
  return {adjustment:next(a,{state:'PENDING_EVALUATION',reservation,appliedAt:ctx.now}),quota:updated};
}

export function adjustedOrder(run:Run, adjustment:Adjustment|null, now:number):ScheduledTask[] {
  if (!adjustment) return run.tasks;
  verify(adjustment);
  if (adjustment.state!=='PENDING_EVALUATION'||!adjustment.reservation||adjustment.appliedAt===null||
      now<adjustment.appliedAt||now>=adjustment.expiresAt||adjustment.projectId!==run.projectId||
      adjustment.instanceId!==run.instanceId||adjustment.runDigest!==valueDigest(run)) return run.tasks;
  const order=new Map(adjustment.after.map((id,i)=>[id,i]));
  return run.tasks.slice().sort((x,y)=>order.get(x.pin.id)!-order.get(y.pin.id)!);
}

type Outcome = Assessment['outcome'];
function compare(a:Adjustment, baseline:AdjustmentReport, after:AdjustmentReport):Outcome {
  if (baseline.conditionDigest!==a.conditionDigest||after.conditionDigest!==a.conditionDigest||
      baseline.policyDigest!==after.policyDigest||after.unknown.length||
      baseline.unknown.length||baseline.evidenceDigest===after.evidenceDigest) return 'UNKNOWN';
  // A faster partial run cannot establish improvement. Counts alone do not
  // identify the obligations covered in an independent comparison.
  const complete=(ids:string[])=>ids.length===a.before.length&&a.before.every(id=>ids.includes(id));
  if (after.completed<a.before.length||after.completedIds&&!complete(after.completedIds)) return 'FAILED';
  if (!after.completedIds||!baseline.completedIds||!complete(baseline.completedIds)) return 'UNKNOWN';
  let improved=false, missing=false;
  for (const metric of ['waitMs','workMs','attempts','failures','duplicates','interventions',
                        'tokens','costMicros','externalEffects'] as const) {
    const left=baseline[metric],right=after[metric];
    if (left==null||right==null) {missing=true;continue;}
    if (right>left) return 'REGRESSION';
    if (right<left) improved=true;
  }
  return missing?'UNKNOWN':improved?'IMPROVED':'INEFFECTIVE';
}

export function evaluateAdjustment(ctx:AdjustmentContext, a:Adjustment, reviewer:Principal,
                                   after:AdjustmentReport, baseline:AdjustmentReport=ctx.report):Adjustment {
  checkRevision(ctx,a); independentReviewer(ctx,a,reviewer);
  checkReport(after,ctx.now); checkReport(baseline,ctx.now);
  // Only a later independent readback of *each original operation* may
  // resolve an unknown effect. A new attempt or an empty status list cannot.
  const prior=a.assessment;
  const reconciled=a.state==='RECONCILE'&&prior?.outcome==='UNKNOWN'&&prior.unresolved.length>0&&
    prior.baselineDigest===valueDigest(baseline)&&after.at>prior.at&&after.evidenceDigest!==prior.sourceDigest&&
    !after.unknown.length&&prior.unresolved.every(({taskId,operationId})=>operationId&&
      after.observations?.some(row=>row.taskId===taskId&&row.operationId===operationId&&
        ['VERIFIED','FAILED','CANCELLED','REJECTED'].includes(row.phase)));
  if ((a.state!=='PENDING_EVALUATION'&&!reconciled)||a.appliedAt===null||after.instanceId!==a.instanceId||
      after.at<a.appliedAt||baseline.at>a.appliedAt||baseline.id===after.id)
    reject('ADJUSTMENT_OBSERVATION','Require the original change and independent ordered observations',409);
  const outcome=after.policyDigest===ctx.report.policyDigest?compare(a,baseline,after):'UNKNOWN';
  const reconcile=after.unknown.length>0||after.externalEffects===undefined||after.externalEffects>0;
  const state=outcome==='IMPROVED'?'COMPLETED':reconcile?'RECONCILE':'ROLLED_BACK';
  const assessment:Assessment={outcome,reviewerId:reviewer.id,reviewerRevision:reviewer.revision,at:ctx.now,
    baselineDigest:valueDigest(baseline),evidenceDigest:valueDigest(after),
    sourceDigest:after.evidenceDigest,externalEffects:after.externalEffects??null,
    unresolved:after.unknown.map(taskId=>({taskId,operationId:
      after.observations?.find(row=>row.taskId===taskId)?.operationId??null})),
    counterexample:outcome==='IMPROVED'?null:after.evidenceDigest};
  // Rollback removes the local ordering overlay only. Reservations, previous
  // decisions, external operations and their readback identities stay intact.
  return next(a,{state,assessment});
}

export function invalidateAdjustment(ctx:AdjustmentContext, a:Adjustment, actor:Principal,
                                     evidenceDigest:string):Adjustment {
  checkRevision(ctx,a); independentReviewer(ctx,a,actor);
  if (a.state!=='COMPLETED'&&a.state!=='PENDING_EVALUATION')
    reject('ADJUSTMENT_TERMINAL','Read the original rollback or counterexample',409);
  const state=a.assessment?.externalEffects===0?'ROLLED_BACK':'RECONCILE';
  return next(a,{state,assessment:{outcome:'REVOKED',reviewerId:actor.id,
    reviewerRevision:actor.revision,at:ctx.now,baselineDigest:a.assessment?.baselineDigest??a.reportDigest,
    sourceDigest:evidenceDigest,externalEffects:a.assessment?.externalEffects??null,unresolved:[],
    evidenceDigest:requireDigest(evidenceDigest),counterexample:evidenceDigest}});
}

export function lessonMatch(ctx:AdjustmentContext, a:Adjustment):boolean {
  checkContext(ctx); verify(a);
  const {report,run}=ctx;
  return a.workspaceId===ctx.workspaceId&&a.projectId===run.projectId&&a.state==='COMPLETED'&&
    a.policyDigest===report.policyDigest&&policy(ctx).expiresAt>ctx.now&&
    a.assessment?.outcome==='IMPROVED'&&a.assessment.counterexample===null&&
    a.assessment.at<=ctx.now&&ctx.now<a.expiresAt&&a.conditionDigest===report.conditionDigest&&
    a.fingerprint===report.fingerprint&&a.action==='PRIORITIZE_INDEPENDENT'&&
    !report.unknown.length&&!run.tasks.some(t=>t.progress.phase==='UNKNOWN')&&independent(run,report).length>0;
}
