import test from 'node:test';
import assert from 'node:assert/strict';
import {valueDigest as hash} from '../../dist/lifecycle/base.js';
import {projectRunMonitor} from '../../dist/orchestration/monitor.js';
import {dashboardEnvelope,monitorEvents} from '../../dist/server/dashboard.js';
import {budgetObjects,createBudgetLedger,reserveBudget,settleBudget} from '../../dist/orchestration/budget.js';
import {claimOperation,observeOperation,operationObject,prepareOperation} from '../../dist/orchestration/journal.js';
import {claimDelegation,offerDelegation,observeDelegation} from '../../dist/orchestration/host-delegation.js';
import {summarizeInstance,taskLayout,lastHostReport} from '../../dashboard/src/model.ts';

const workspaceId='fixture',projectId='alpha',instanceId='run',pinsDigest=hash('pins'),authorityDigest=hash('permission');
const actor={id:'operator',projects:[projectId],revision:1,permissions:['read','execution.request'],expiresAt:'2099-01-01T00:00:00Z'};
const reader={...actor,id:'monitor',permissions:['read']};
function fixture(){
 const records=new Map();
 const write=({kind,id,value})=>records.set(kind+'/'+id,value);
 const store={workspaceId,object:(p,k,id)=>{assert.equal(p,projectId);return records.get(k+'/'+id)??null;}};
 const common={concurrency:5,tokens:null,costMicros:null,wallMs:10000};
 let ledger=createBudgetLedger(workspaceId,projectId,{project:common,instance:common,role:common,
   profile:common,credential:common,maxRetries:2,failureThreshold:3});
 const run={schema:'runtime-orchestration/v1',projectId,instanceId,pinsDigest,authorityDigest,
   control:{state:'ACTIVE'},tasks:[],principalId:'private-operator'};
 const scopeDigest=hash('scope'),inputDigest=hash('input');
 for(const [taskId,roleId,route,dependsOn] of [['design','architect','host-subagent',[]],
    ['develop','developer','opencode',['design']],['test','tester','host-subagent',['design']]]){
   const attemptId=taskId+'-attempt',operationId=taskId+'-operation',host=route==='host-subagent';
   const ids={workspaceId,projectId,instanceId,taskId,roleId,attemptId,operationId};
   ledger=reserveBudget(ledger,{...ids,profileId:'shared',keyRefDigest:host?null:hash('secret-key'),
     tokens:null,wallMs:500,costMicros:null},100).ledger;
   const intent={...ids,inputDigest,scopeDigest,authorityDigest,generation:1,deadlineMs:600};
   const prepared=prepareOperation(store,{...intent,route});
   prepared.objects.forEach(write);
   const binding={hostId:'host',sessionId:'private-session',agentId:'private-agent',contextId:'private-context',
     scopeDigest,supportsDelegation:true};
   const holder=hash(binding);
   let op=claimOperation(prepared.operation,holder,110,200);
   const state=taskId==='test'?'RUNNING':'SUBMITTED';
   const externalId='private-child',resultDigest=state==='RUNNING'?null:hash('candidate');
   if(host){
     let d=offerDelegation({...intent,principalId:actor.id,principalRevision:1,hostId:'host'});
     d=claimDelegation(d,actor,binding,d.intentDigest,110,200);
     for(const phase of state==='RUNNING'?['RUNNING']:['RUNNING','SUBMITTED']){
       d=observeDelegation(d,actor,binding,{generation:1,sequence:d.sequence+1,previousDigest:d.digest,childId:externalId,
         state:phase,resultDigest:phase==='RUNNING'?null:resultDigest},120).delegation;
     }
     write({kind:'orchestration-host',id:operationId,value:d});
   }else{
     write({kind:'orchestration-worker-receipt',id:operationId,value:{operationId,attemptId,generation:1,
       sourceDigest:hash('worker'),sessionId:'private-session',calls:[{model:'provider/observed-model',requestId:'request-123',
         identityId:'private-key',requestDigest:hash('request'),responseDigest:hash('response')}] }});
   }
   op=observeOperation(op,{operationId,attemptId,inputDigest,state,externalId,resultDigest,generation:1,
     sourceDigest:hash('observation')},{worker:holder},130).operation;
   write(operationObject(op));
   run.tasks.push({pin:{id:taskId,roleId,route,scopeDigest,dependsOn,writePaths:['private-path']},
     progress:{generation:1,attemptId,inputDigest,phase:taskId==='test'?'RUNNING':host?'VERIFIED':'REJECTED'}});
 }
 for(const [taskId,decision] of [['design','ACCEPT'],['develop','REJECT']]){
   const attemptId=taskId+'-attempt',operationId=taskId+'-operation';
   const {intentDigest}=store.object(projectId,'orchestration-operation',operationId);
   write({kind:'orchestration-proof',id:operationId,value:{schema:'runtime-task-proof/v1',workspaceId,projectId,instanceId,
     intentDigest,evidenceDigest:hash(taskId),decision,verifierId:'private-verifier'}});
   ledger=settleBudget(ledger,{attemptId,outcome:decision==='ACCEPT'?'SUCCEEDED':'FAILED',
     tokens:taskId==='develop'?45:null,costMicros:null,failureDigest:decision==='REJECT'?hash('rejected'):null},160).ledger;
 }
 budgetObjects(ledger).forEach(write);
 write({kind:'orchestration-run',id:instanceId,value:run});
 return {run,store,records,snapshot:(now=400)=>projectRunMonitor(store,reader,projectId,now)(instanceId,pinsDigest)};
}
test('DASH-01 / DASH-04 snapshot is project scoped and excludes private records and write operations',()=>{
 const {snapshot,store,run}=fixture();
 const projected=snapshot();
 assert.ok(!JSON.stringify(projected).includes('private-'));
 assert.throws(()=>projectRunMonitor(store,reader,'other'),{status:403});
 assert.equal(projectRunMonitor(store,reader,projectId)('legacy',pinsDigest),null);
 for(const operation of ['orchestration.run.start','orchestration.host.claim','orchestration.run.control'])
   assert.throws(()=>dashboardEnvelope({operation,projectId,input:{}},projectId),{status:403});
 assert.equal(summarizeInstance({id:instanceId,stages:{},orchestration:projected}).state,'需核对');
 run.projectId='other';
 assert.throws(()=>snapshot(),{code:'MONITOR_INTEGRITY'});
});
test('DASH-02 / LLM-09 mixed task graph retains dependencies, exact observation, evidence and review',()=>{
 const {snapshot}=fixture();
 const run=snapshot(),[design,dev,tests]=run.tasks;
 const {positions}=taskLayout(run.tasks);
 assert.equal(positions.get(dev.id).x,positions.get(tests.id).x);
 assert.notEqual(positions.get(dev.id).y,positions.get(tests.id).y);
 assert.deepEqual(dev.dependsOn,[design.id]);
 assert.equal(dev.roleId,'developer');
 const [call]=dev.attempts;
 assert.equal(call.actualRoute,'opencode');
 assert.equal(call.observedModel,'provider/observed-model');
 assert.equal(call.requestId,'request-123');
 assert.equal(call.decision,'REJECT');
 assert.equal(call.evidenceDigest,hash('develop'));
 assert.equal(call.tokens,45);
 assert.equal(tests.attempts[0].actualRoute,'host-subagent');
 assert.equal(tests.attempts[0].observedModel,null);
 assert.equal(tests.attempts[0].costMicros,null);
 assert.equal(tests.waiting,'HOST_DISCONNECTED');
 assert.equal(tests.attempts[0].recovery,'RECONCILE');
 // A trusted readback can settle a task without any later host event.
 // The last report must stay historical even after an ACCEPT or REJECT.
 const latest={...tests.attempts[0],hostState:'RUNNING',recovery:'READ_RECEIPT',waiting:null};
 for(const decision of ['ACCEPT','REJECT',null]){
   assert.equal(lastHostReport({...latest,decision}),'当时仍在执行');
 }
 assert.equal(lastHostReport({...latest,hostState:'UNKNOWN'}),'结果待核对');
 assert.equal(lastHostReport({...latest,hostState:'private-unsupported'}),'未知');
 for(const hostState of [null,'OFFERED','CLAIMED']){
   assert.equal(lastHostReport({...latest,hostState}),null);
 }
 assert.equal(lastHostReport({...call,hostState:'RUNNING'}),null);
});
test('DASH-03 replace a gapped snapshot from original attempts without replaying event bodies',()=>{
 const {snapshot,records}=fixture();
 assert.equal(snapshot(180).tasks[2].waiting,null);
 const after=snapshot();
 assert.deepEqual(snapshot(),after);
 assert.equal(new Set(after.tasks.flatMap(t=>t.attempts.map(a=>a.attemptId))).size,3);
 const event=monitorEvents({projectId,cursor:'opaque',watermark:{sequence:3000,revision:3000},
   gap:{code:'CURSOR_EXPIRED'},events:[{seq:3000,revision:3000,type:'fixture',at:100,data:'private'}]});
 assert.equal(event.gap.code,'CURSOR_EXPIRED');
 assert.ok(!JSON.stringify(event).includes('private'));
 records.get('orchestration-worker-receipt/develop-operation').attemptId='other';
 assert.throws(()=>snapshot(),{code:'MONITOR_INTEGRITY'});
});
