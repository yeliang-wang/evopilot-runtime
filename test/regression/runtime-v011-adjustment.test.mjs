import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { valueDigest as hash } from '../../dist/lifecycle/base.js';
import { RuntimeStore } from '../../dist/server/store.js';
import { initializeCredentials, tokenDigest } from '../../dist/server/security.js';
import { compileLifecycle } from '../../dist/lifecycle/compiler.js';
import { pinInstance, requiredChecksDigest } from '../../dist/lifecycle/instance.js';
import { createMemoryService } from '../../dist/orchestration/memory-service.js';
import { buildRetrospective } from '../../dist/orchestration/retrospective.js';
import { lifecycle, yaml } from '../fixtures/lifecycle-v090.mjs';
import { freshProgress } from '../../dist/orchestration/scheduler.js';
import { previewAdjustment, proposeAdjustment, decideAdjustment, applyAdjustment, adjustedOrder,
  evaluateAdjustment, invalidateAdjustment, lessonMatch } from '../../dist/orchestration/improvement.js';

const owner={id:'owner',revision:2,projects:['demo'],permissions:['read','decision.record','execution.request'],
  expiresAt:'2099-01-01T00:00:00Z'};
const reviewer={...owner,id:'independent',permissions:['decision.record','read']};
const task=(id,writePaths=[],dependsOn=[],profileId=id)=>({
  pin:{id,writePaths,dependsOn,profileId,roleId:'dev',purpose:'develop',route:'host-subagent',scopeDigest:hash(id)},
  progress:freshProgress()
});
const ids=tasks=>tasks.map(t=>t.pin.id);
function context(){
  const tasks=[task('waiting',['src/private']),task('downstream',[],['waiting']),task('writer',['Src/PRIVATE/data']),
    task('same-agent',[],[],'waiting'),task('independent',['docs'])];
  tasks[0].progress={...freshProgress(1),phase:'UNKNOWN',attemptId:'external-write',inputDigest:hash('inputs')};
  const run={schema:'runtime-orchestration/v1',instanceId:'instance-a',projectId:'demo',pinsDigest:hash('pins'),
    workflowDigest:hash('workflow'),assetDigest:hash('assets'),authorityDigest:hash('authority'),
    principalId:owner.id,principalRevision:owner.revision,startedAt:10,automatic:true,tasks,
    control:{state:'ACTIVE',owner:null,codeDigest:hash('code'),sequence:0,previous:null,actorId:null,reasonDigest:null}};
  const report={id:'source',instanceId:run.instanceId,at:60,fingerprint:hash('issue'),conditionDigest:hash('conditions'),
    policyDigest:hash('policy'),evidenceDigest:hash('ledger'),blocked:['waiting'],unknown:['waiting'],
    completed:0,attempts:1,failures:0,waitMs:null,workMs:null,tokens:null};
  return {workspaceId:'workspace',run,report,goalDigest:hash('goal'),now:100};
}
function accepted(ctx){
  return decideAdjustment(ctx,proposeAdjustment(ctx,owner),reviewer,'ACCEPT');
}
function measured(ctx,changes={}){
  const completedIds=ids(ctx.run.tasks);
  return {...ctx.report,at:120,id:'after',attempts:6,completedIds,completed:completedIds.length,blocked:[],unknown:[],
    evidenceDigest:hash('new-evidence'),waitMs:40,workMs:35,duplicates:1,interventions:1,tokens:10,costMicros:0,
    externalEffects:0,...changes};
}
function comparison(){
  const ctx=context(), {adjustment}=applyAdjustment(ctx,accepted(ctx),owner,null,reviewer);
  ctx.now=125;
  const after=measured(ctx);
  const baseline=measured(ctx,{instanceId:'baseline',id:'before',at:20,waitMs:50,duplicates:2,evidenceDigest:hash('prior-obs')});
  return {ctx,adjustment,baseline,after};
}
const denies=(code,fn)=>assert.throws(fn,{code});

test('RET-08/09/16 only independent work receives priority, without changing original pins or dispatching',()=>{
  const ctx=context(),copy=structuredClone(ctx);
  const preview=previewAdjustment(ctx);
  assert.deepEqual(preview,previewAdjustment(ctx));
  assert.deepEqual(preview.prioritized,['independent']);
  assert.deepEqual(preview.before,ids(ctx.run.tasks));
  assert.equal(preview.after[0],'independent');
  assert.equal(preview.requiresDecision,true);
  assert.equal(preview.additionalCostMicros+preview.additionalGrants+preview.dispatches,0);
  const proposal=proposeAdjustment(ctx,owner);
  assert.equal(proposal.state,'PENDING_DECISION');
  assert.equal(proposal.subjectDigest,preview.subjectDigest);
  denies('ADJUSTMENT_NOT_AUTHORIZED',()=>applyAdjustment(ctx,proposal,owner,null));
  denies('SELF_APPROVAL',()=>decideAdjustment(ctx,proposal,owner,'ACCEPT'));
  const decision=decideAdjustment(ctx,proposal,reviewer,'ACCEPT');
  const {adjustment}=applyAdjustment(ctx,decision,owner,null,reviewer);
  assert.equal(adjustment.previous,decision.digest);
  assert.deepEqual(ids(adjustedOrder(ctx.run,adjustment,ctx.now)),preview.after);
  assert.deepEqual(ctx,copy);
  ctx.run.tasks.at(-1).progress.generation=1;
  assert.deepEqual(ids(adjustedOrder(ctx.run,adjustment,ctx.now)),preview.before);
  assert.equal(previewAdjustment(ctx).applicable,false);
  ctx.report.unknown=['unmapped'];
  assert.deepEqual(previewAdjustment(ctx).prioritized,[]);
});

test('RET-10 decisions bind the exact before and after plans, reviewer, policy, report, project and deadline',()=>{
  const ctx=context(),revision=accepted(ctx);
  for(const changed of [
    c=>c.run.tasks[1].pin.dependsOn=[],c=>c.run.tasks[1].pin.writePaths=['docs'],
    c=>c.run.authorityDigest=hash('changed'),c=>c.run.control.state='PAUSED',
    c=>c.policy={automatic:true,maxReplans:1,cooldownMs:1,expiresAt:500},c=>c.now=revision.expiresAt,
    c=>c.report.evidenceDigest=hash('changed'),c=>c.workspaceId='another',c=>c.goalDigest=hash('new')]){
    const candidate=structuredClone(ctx);
    changed(candidate);
    assert.throws(()=>applyAdjustment(candidate,revision,owner,null,reviewer));
  }
  for(const actor of [undefined,owner,{...reviewer,revision:3},{...reviewer,permissions:[]},
      {...reviewer,expiresAt:new Date(1).toISOString()}])
    assert.throws(()=>applyAdjustment(ctx,revision,owner,null,actor));
  denies('ADJUSTMENT_CORRUPT',()=>applyAdjustment(ctx,{...revision,after:[]},owner,null,reviewer));
  const {digest,...forged}=revision;
  forged.automatic=true;
  denies('ADJUSTMENT_STALE',()=>applyAdjustment(ctx,{...forged,digest:hash(forged)},owner,null));
});

test('RET-11 attempts to change obligations, cost, roles, Base or release remain advisory even with automation',()=>{
  const ctx=context();
  ctx.policy={automatic:true,cooldownMs:30,maxReplans:2,expiresAt:500};
  for(const action of ['CHANGE_ACCEPTANCE','INCREASE_COST','CHANGE_ROLE','CHANGE_BASE','RELEASE']){
    const request=proposeAdjustment(ctx,owner,action);
    assert.equal(request.applicable,false);
    assert.equal(request.automatic,false);
    assert.deepEqual(request.before,request.after);
    denies('ADJUSTMENT_SCOPE',()=>decideAdjustment(ctx,request,reviewer,'ACCEPT'));
    const rejected=decideAdjustment(ctx,request,reviewer,'REJECT');
    assert.equal(rejected.state,'REJECTED');
    assert.equal(rejected.releaseAuthorized,false);
    denies('ADJUSTMENT_NOT_AUTHORIZED',()=>applyAdjustment(ctx,rejected,owner,null,reviewer));
    denies('ADJUSTMENT_DECISION',()=>decideAdjustment(ctx,rejected,reviewer,'ACCEPT'));
  }
  denies('ADJUSTMENT_ACTION',()=>previewAdjustment(ctx,'AUTO_APPROVE'));
});

test('RET-12/13 compare complete independent obligations before efficiency, never roll back an external operation',()=>{
  const {ctx,adjustment,after,baseline}=comparison();
  const result=changes=>evaluateAdjustment(ctx,adjustment,reviewer,{...after,...changes},baseline);
  const improved=result({});
  assert.equal(improved.state,'COMPLETED');
  assert.equal(improved.assessment.outcome,'IMPROVED');
  assert.equal(result({completed:4,completedIds:after.completedIds.slice(1)}).assessment.outcome,'FAILED');
  assert.equal(result({completedIds:[...after.completedIds.slice(1),'wrong']}).assessment.outcome,'FAILED');
  assert.throws(()=>result({completedIds:after.completedIds.map(()=>'same')}));
  for(const change of [{conditionDigest:hash('drift')},{policyDigest:hash('drift')},{workMs:null},
      {costMicros:null},{evidenceDigest:baseline.evidenceDigest}]){
    assert.equal(result(change).assessment.outcome,'UNKNOWN');
  }
  const rollback=result({tokens:100});
  assert.equal(rollback.assessment.outcome,'REGRESSION');
  assert.equal(rollback.state,'ROLLED_BACK');
  assert.deepEqual(ids(adjustedOrder(ctx.run,rollback,ctx.now)),adjustment.before);
  assert.equal(result({waitMs:50,duplicates:2}).assessment.outcome,'INEFFECTIVE');
  for(const uncertain of [{unknown:['waiting']},{workMs:100,externalEffects:1}]){
    const stopped=result(uncertain);
    assert.equal(stopped.state,'RECONCILE');
    assert.equal(stopped.reservation,adjustment.reservation);
    denies('ADJUSTMENT_NOT_AUTHORIZED',()=>applyAdjustment(ctx,stopped,owner,null,reviewer));
  }
  denies('SELF_APPROVAL',()=>evaluateAdjustment(ctx,adjustment,owner,after,baseline));
});

test('RET-14/15 verified lesson matches only the current authorized conditions and stops on counterevidence',()=>{
  const {ctx,adjustment,after,baseline}=comparison();
  const complete=evaluateAdjustment(ctx,adjustment,reviewer,after,baseline);
  const later=context();
  later.now=150;
  later.run.instanceId=later.report.instanceId='instance-b';
  later.run.pinsDigest=hash('new-candidate');
  later.report.unknown=[];
  later.run.tasks[0].progress=freshProgress();
  assert.equal(lessonMatch(later,complete),true);
  assert.equal(lessonMatch(later,adjustment),false);
  assert.equal(proposeAdjustment(later,owner).state,'PENDING_DECISION');
  for(const mutate of [c=>c.workspaceId='other',c=>c.run.projectId='other',c=>c.now=complete.expiresAt,
      c=>c.report.unknown=['waiting'],c=>c.report.policyDigest=hash('new-policy'),
      c=>c.report.conditionDigest=hash('new-env'),c=>c.report.fingerprint=hash('new-failure')]){
    const changed=structuredClone(later);
    mutate(changed);
    assert.equal(lessonMatch(changed,complete),false);
  }
  const revoked=invalidateAdjustment(ctx,complete,reviewer,hash('counterexample'));
  assert.equal(revoked.state,'ROLLED_BACK');
  assert.equal(revoked.previous,complete.digest);
  assert.equal(revoked.assessment.outcome,'REVOKED');
  assert.equal(lessonMatch(later,revoked),false);
});

test('RET-13/17 reconcile only the original effect, without another reservation or delivery',()=>{
  const {ctx,adjustment,after,baseline}=comparison();
  const original={taskId:'waiting',phase:'UNKNOWN',operationId:'external-write',reason:'UNKNOWN'};
  const pending=evaluateAdjustment(ctx,adjustment,reviewer,{...after,unknown:['waiting'],
    observations:[original],evidenceDigest:hash('lost-response')},baseline);
  assert.equal(pending.state,'RECONCILE');
  ctx.now=150;
  const readback={...original,phase:'VERIFIED',reason:null};
  const evaluate=observations=>evaluateAdjustment(ctx,pending,reviewer,{...after,at:140,observations},baseline);
  for(const rows of [[],[original],[{...readback,taskId:'other'}],[{...readback,operationId:'attempt-b'}]])
    denies('ADJUSTMENT_OBSERVATION',()=>evaluate(rows));
  const result=evaluate([readback]);
  assert.equal(result.state,'COMPLETED');
  assert.equal(result.reservation,adjustment.reservation);
  assert.equal(result.previous,pending.digest);
  assert.equal(result.dispatches,0);
});

test('RET-10/17 the adjustment and its quota survive restart and duplicate or conflicting requests',async t=>{
  const ctx=context();
  const root=mkdtempSync(join(realpathSync(tmpdir()),'runtime-adjustment-'));
  let store=new RuntimeStore(root,ctx.workspaceId);
  t.after(()=>{store.close();rmSync(root,{recursive:true,force:true});});
  const projectId=ctx.run.projectId,kind='orchestration-memory-adjustment',id='active';
  const restart=()=>{store.close();store=new RuntimeStore(root,ctx.workspaceId);};
  const read=()=>store.object(projectId,kind,id);
  const quota=()=>store.object(projectId,'orchestration-memory-quota',ctx.goalDigest);
  const save=(actor,requestId,revision,input,change)=>store.mutate(actor,{
    projectId,operation:'fixture.adjust',requestId,expectedRevision:revision,input,
    permission:actor===owner?'execution.request':'decision.record'
  },()=>{
    const next=change();
    const objects=[{kind,id,value:next.adjustment}];
    if(next.quota)objects.push({kind:'orchestration-memory-quota',id:ctx.goalDigest,value:next.quota});
    const value={digest:next.adjustment.digest,state:next.adjustment.state};
    return {objects,value,event:{type:'adjustment-changed',data:value}};
  });
  save(owner,'propose',0,{},()=>({adjustment:proposeAdjustment(ctx,owner)}));
  restart();
  assert.equal(read().state,'PENDING_DECISION');
  save(reviewer,'decide',1,{digest:read().digest},()=>({adjustment:decideAdjustment(ctx,read(),reviewer,'ACCEPT')}));
  const input={digest:read().digest};
  let effects=0;
  const apply=()=>save(owner,'apply',2,input,()=>{
    effects++;
    return applyAdjustment(ctx,read(),owner,quota(),reviewer);
  });
  const [first,second]=await Promise.all([Promise.resolve().then(apply),Promise.resolve().then(apply)]);
  assert.deepEqual(first,second);
  restart();
  assert.deepEqual(apply(),first);
  assert.equal(effects,1);
  assert.equal(quota().used,1);
  assert.equal(quota().lastReservation,read().reservation);
  assert.equal(read().state,'PENDING_EVALUATION');
  denies('REQUEST_CONFLICT',()=>save(owner,'apply',2,{digest:hash('new')},()=>assert.fail()));
  denies('REVISION_CONFLICT',()=>save(owner,'new-apply',2,input,()=>assert.fail()));
  const {after,baseline}=comparison();
  ctx.now=125;
  save(reviewer,'evaluate',3,{digest:read().digest},()=>({adjustment:evaluateAdjustment(ctx,read(),reviewer,
    {...after,unknown:['waiting'],externalEffects:1},baseline)}));
  restart();
  assert.equal(read().state,'RECONCILE');
  assert.equal(quota().used,1);
  assert.deepEqual(apply(),first);
  assert.equal(effects,1);
});

test('RET-18 cooldown and cumulative goal quota cannot be reset by another child or a new failure',()=>{
  const ctx=context();
  ctx.policy={automatic:true,maxReplans:2,cooldownMs:10,expiresAt:500};
  const apply=quota=>applyAdjustment(ctx,proposeAdjustment(ctx,owner),owner,quota);
  const first=apply(null);
  assert.equal(first.adjustment.automatic,true);
  assert.equal(first.adjustment.decision,null);
  ctx.run.instanceId=ctx.report.instanceId='child';
  ctx.report.fingerprint=hash('another');
  ctx.report.id='another-report';
  ctx.now=109;
  denies('REPLAN_COOLDOWN',()=>apply(first.quota));
  ctx.now=110;
  const second=apply(first.quota);
  assert.equal(second.quota.used,2);
  ctx.now=130;
  ctx.run.instanceId=ctx.report.instanceId='another-child';
  denies('REPLAN_LIMIT',()=>apply(structuredClone(second.quota)));
  denies('ADJUSTMENT_CORRUPT',()=>apply({...second.quota,used:0}));
  ctx.goalDigest=hash('other-goal');
  denies('ADJUSTMENT_SCOPE',()=>apply(second.quota));
});

test('RET-10/12/14 project service binds an approved ordering to original observations and a separate baseline',t=>{
  // Synthetic execution facts. Use the real lifecycle pins, service mutation
  // transactions, protected reviewer lookup and evidence projection.
  const {workspaceId,run:sample}=context(),{projectId,instanceId}=sample;
  const root=mkdtempSync(join(realpathSync(tmpdir()),'runtime-adjustment-service-'));
  initializeCredentials(root,workspaceId,[owner,reviewer].map(p=>({...p,tokenDigest:tokenDigest('fixture-'+p.id)})));
  const store=new RuntimeStore(root,workspaceId);
  t.after(()=>{store.close();rmSync(root,{recursive:true,force:true});});
  const input=lifecycle('github',projectId),definition=compileLifecycle(yaml(input),projectId).effective;
  const revisionId=hash('definition'),goalRef='shared-goal';
  const instance=id=>pinInstance(id,revisionId,definition,{projectId,instanceId:id,
    definitionRevisionId:revisionId,semanticDigest:definition.semanticDigest,
    requirementsDigest:requiredChecksDigest(definition),goalRef,targetRef:'version-'+id,loopRef:'test',
    budget:input.config.plan.budget,evidenceRef:'fixture',revision:'one',expiresAt:owner.expiresAt});
  const grant={schema:'runtime-orchestration-permit/v1',projectId,workspaceId,instanceId,
    principalId:owner.id,principalRevision:owner.revision,workflowDigest:sample.workflowDigest,
    pinsDigest:instance(instanceId).pinsDigest,expiresAt:Date.now()+60_000};
  writeFileSync(join(root,'run-permit-'+hash([workspaceId,projectId,instanceId]).slice(7)+'.json'),
    JSON.stringify(grant),{mode:0o600});
  let count=0;
  function transact(actor,operation,input,fn){
    return store.mutate(actor,{operation,projectId,input,requestId:'fixture-'+(++count),
      expectedRevision:store.revision(projectId),permission:actor===owner?'execution.request':'decision.record'},fn).result;
  }
  function observe(id,complete){
    const data=instance(id),run={...structuredClone(sample),instanceId:id,pinsDigest:data.pinsDigest,
      authorityDigest:hash(grant),startedAt:Date.now()};
    for(const task of run.tasks)task.progress=complete?{...freshProgress(1),phase:'VERIFIED',
      attemptId:'attempt-'+task.pin.id,resultDigest:hash(task.pin.id),evidenceDigest:hash([id,task.pin.id])}:freshProgress();
    transact(owner,'fixture.observe',{id,complete},()=>({value:{id},event:{type:'synthetic-progress',data:{instanceId:id}},
      objects:[{kind:'lifecycle-instance',id,value:data},{kind:'orchestration-run',id,value:run}]}));
    return run;
  }
  const service=createMemoryService(store,(actor,p,op,{instanceId:id})=>{
    const run=store.object(p,'orchestration-run',id);
    const complete=run.tasks.every(t=>t.progress.phase==='VERIFIED');
    if(op==='orchestration.run.inspect')return {status:run.tasks.map(({pin})=>({taskId:pin.id,operationId:null,
      budget:null,issue:!complete&&pin.id==='waiting'?'WAITING_HOST':null}))};
    assert.equal(op,'orchestration.retrospective.inspect');
    const startMs=id==='baseline'?12:3;
    return buildRetrospective({workspaceId,projectId,instanceId:id,baseDigest:hash('base'),
      policyDigest:hash('policy'),attempts:complete?run.tasks.map(({pin})=>({taskId:pin.id,roleId:pin.roleId,
        attemptId:'attempt-'+pin.id,operationId:'op-'+pin.id,queuedMs:1,startMs,endMs:startMs+10,tokens:10,
        costMicros:0,outcome:'SUCCEEDED',failureDigest:null})):[]});
  });
  t.after(()=>service.close());
  const write=(actor,action,payload)=>{
    const op='orchestration.'+action;
    return transact(actor,op,payload,()=>service.write(actor,projectId,op,payload));
  };
  const read=(action,payload)=>service.read(owner,projectId,'orchestration.'+action,payload);
  const binding=proposal=>({instanceId,proposalId:proposal.proposalId,expectedDigest:proposal.digest});
  observe('baseline',true);
  const baseline=write(owner,'retrospective.create',{instanceId:'baseline'});
  const run=observe(instanceId,false);
  const report=write(owner,'retrospective.create',{instanceId});
  const preview=read('adjustment.preview',{instanceId});
  const proposal=write(owner,'adjustment.propose',{instanceId,reportId:report.reportId});
  assert.equal(proposal.adjustment.subjectDigest,preview.subjectDigest);
  const approved=write(reviewer,'adjustment.decide',{...binding(proposal),decision:'APPROVE'});
  const applied=write(owner,'adjustment.apply',binding(approved));
  assert.deepEqual(ids(service.order(run)),preview.after);
  assert.equal(applied.adjustment.state,'PENDING_EVALUATION');
  assert.equal(applied.adjustment.reservation,store.object(projectId,'orchestration-memory-quota',
    report.report.goalDigest).lastReservation);
  assert.deepEqual(store.object(projectId,'orchestration-run',instanceId),run);
  observe(instanceId,true);
  write(owner,'retrospective.create',{instanceId});
  const result=write(reviewer,'adjustment.evaluate',{...binding(applied),baselineReportId:baseline.reportId});
  assert.equal(result.adjustment.assessment.outcome,'IMPROVED');
  assert.equal(result.releaseAuthorized,false);
  const lessons=read('lesson.search',{});
  assert.equal(lessons.authorizationGranted,false);
  assert.equal(lessons.lessons.length,1);
  observe('instance-b',false);
  assert.equal(read('lesson.search',{instanceId:'instance-b'}).lessons.length,1);
  assert.equal(read('retrospective.read',{instanceId:'instance-b'}).adjustment,null);
});
