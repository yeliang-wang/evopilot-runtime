import test from 'node:test';
import assert from 'node:assert/strict';
import {compileTasks,schedulingDecision,taskInput,verifySubmission,invalidate} from '../../dist/orchestration/scheduler.js';
import {valueDigest as hash} from '../../dist/lifecycle/base.js';
const host={id:'architect',route:'host-subagent',profileId:'current',tools:['read'],paths:['src']};
const dev={id:'developer',route:'opencode',profileId:'glm',tools:['read','edit'],paths:['src']};
const roles=[host,dev,{...dev,id:'tester',paths:['test']}];
const specs=[
  {id:'design',roleId:'architect',purpose:'design',dependsOn:[],writePaths:[]},
  {id:'dev',roleId:'developer',purpose:'develop',dependsOn:['design'],writePaths:['src/api']},
  {id:'tests',roleId:'tester',purpose:'test-design',dependsOn:['design'],writePaths:['test/api']},
  {id:'review',roleId:'architect',purpose:'review',dependsOn:['dev','tests'],writePaths:[]},
];
const flags={hostConnected:true,hostDelegation:true,openCodeAvailable:true,usableProfiles:['glm']};
const verified=(t)=>{Object.assign(t.progress,{phase:'VERIFIED',evidenceDigest:hash('proof'),resultDigest:hash(t.pin.id)})};
test('mixed routes wait only for their own prerequisites and preserve parallel branches',()=>{
 const tasks=compileTasks(specs,roles),[a,b,c,d]=tasks;
 const check=(t,changes={})=>schedulingDecision(t,tasks,{...flags,...changes});
 assert.equal(check(a,{openCodeAvailable:false}),'READY');
 assert.equal(check(a,{hostConnected:false}),'WAITING_HOST');
 assert.equal(check(b),'WAITING_DEPENDENCY');verified(a);
 assert.equal(check(b,{hostConnected:false}),'READY');
 assert.equal(check(c,{openCodeAvailable:false}),'MISSING_OPENCODE');
 assert.equal(check(c,{usableProfiles:[]}),'WAITING_MODEL');
 b.progress.phase='RUNNING';
 assert.equal(check(c),'READY');assert.equal(check(d),'WAITING_DEPENDENCY');
 b.progress.phase='SUBMITTED';
 assert.equal(check({...c,pin:{...c.pin,writePaths:['src/api']}}),'WRITE_CONFLICT');
 assert.throws(()=>invalidate(tasks,['design']),{code:'RECONCILE_REQUIRED'});
 b.progress.phase='UNKNOWN';
 assert.equal(check({...c,pin:{...c.pin,writePaths:['SRC/api/a.ts']}}),'WRITE_CONFLICT');
 assert.throws(()=>invalidate(tasks,['design']),{code:'RECONCILE_REQUIRED'});
});
test('workflow graph and write permissions are checked before dispatch',()=>{
 for(const bad of [{dependsOn:['absent']},{dependsOn:['review']},{writePaths:['src/../other']},
  {writePaths:['src2']},{purpose:'review'},{id:'design'},{route:'host-subagent'}]){
  const list=structuredClone(specs);Object.assign(list[1],bad);
  assert.throws(()=>compileTasks(list,roles));
 }
});
test('review binds input, candidate and independent verifier; rework drops only dependent evidence',()=>{
 const list=compileTasks(specs,roles),[a,b,c,d]=list;
 verified(a);verified(b);verified(c);
 const proof={verifierId:'independent',decision:'ACCEPT',attemptId:'r1',inputDigest:taskInput(d,list,hash('pins')),
   resultDigest:hash('reviewed'),evidenceDigest:hash('proof')};
 Object.assign(d.progress,{phase:'SUBMITTED',attemptId:'r1',identity:'worker',resultDigest:proof.resultDigest,inputDigest:proof.inputDigest});
 for(const bad of [{verifierId:'worker'},{verifierId:'author'},{attemptId:'r2'},{resultDigest:hash('changed')}]){
  assert.throws(()=>verifySubmission(d,{...proof,...bad},['author']));
 }
 list[3]=verifySubmission(d,{...proof,decision:'REJECT'},['author']);
 assert.equal(list[3].progress.phase,'REJECTED');
 const next=invalidate(list,['dev']);
 assert.deepEqual(next.map(t=>t.progress.phase),['VERIFIED','PENDING','VERIFIED','PENDING']);
 assert.throws(()=>taskInput(next[3],next,hash('pins')));
});
