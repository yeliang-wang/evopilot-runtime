import test from 'node:test';
import assert from 'node:assert/strict';
import {valueDigest as hash} from '../../dist/lifecycle/base.js';
import {buildRetrospective,resolveFailureEvidence} from '../../dist/orchestration/retrospective.js';

function attempt(id,changes={}){
  return {taskId:'implement',roleId:'developer',attemptId:'attempt-'+id,operationId:'operation-'+id,
    queuedMs:100,startMs:130,endMs:178,tokens:11,costMicros:30,outcome:'SUCCEEDED',failureDigest:null,...changes};
}
const input=attempts=>({workspaceId:'workspace',projectId:'project',instanceId:'instance',
  baseDigest:hash('publisher'),policyDigest:hash('policy'),attempts});
test('RET-01 service timeline separates waits from work without guessing unobserved times',()=>{
  const report=buildRetrospective(input([attempt('a'),attempt('b',{taskId:'test',queuedMs:null}),
    attempt('c',{taskId:'cancelled',startMs:null,outcome:'CANCELLED'})]));
  assert.deepEqual(report.attempts.map(a=>[a.waitMs,a.workMs]),[[30,48],[null,48],[null,null]]);
  for(const bad of [{queuedMs:141},{endMs:129},{startMs:null,endMs:99},{endMs:NaN},{startMs:1.5},{endMs:-1}])
    assert.throws(()=>buildRetrospective(input([attempt('a',bad)])));
});
test('RET-02 aggregate settlements once by role and propagate independent unknown meters',()=>{
  const rows=[attempt('a'),attempt('b',{tokens:15,costMicros:null}),
    attempt('c',{taskId:'test',roleId:'reviewer',tokens:null,costMicros:0})];
  const report=buildRetrospective(input(rows));
  assert.deepEqual(report.roles,[
    {roleId:'developer',attempts:2,tokens:26,costMicros:null,unmeteredTokens:0,unmeteredCost:1},
    {roleId:'reviewer',attempts:1,tokens:null,costMicros:0,unmeteredTokens:1,unmeteredCost:0}
  ]);
  assert.deepEqual(report.rework,[{taskId:'implement',attemptIds:['attempt-a','attempt-b']}]);
  for(const repeated of [{attemptId:'attempt-a'},{operationId:'operation-a'}])
    assert.throws(()=>buildRetrospective(input([...rows,attempt('d',repeated)])),{code:'DUPLICATE_ATTEMPT'});
  for(const invalid of [{tokens:Number.MAX_SAFE_INTEGER},{tokens:-1},{costMicros:1.5}])
    assert.throws(()=>buildRetrospective(input([rows[0],attempt('b',invalid)])),{code:'INVALID_MEASUREMENT'});
});
test('RET-03 original operation evidence is digest checked and kept out of the projection',()=>{
  const original={operationId:'operation-a',reason:'private diagnosis'};
  const failed=attempt('a',{outcome:'FAILED',failureDigest:hash('same-cause'),evidenceDigest:hash(original)});
  const report=buildRetrospective(input([failed,attempt('b')]));
  assert.equal(report.failures[0].failureDigest,failed.failureDigest);
  const link=resolveFailureEvidence(report,'attempt-a',id=>id===original.operationId?original:null);
  assert.deepEqual(link,{operationId:'operation-a',attemptId:'attempt-a',evidenceDigest:hash(original)});
  assert.ok(!JSON.stringify({report,link}).includes(original.reason));
  for(const reader of [()=>null,()=>({...original,reason:'changed'}),()=>{throw new Error(original.reason);}]){
    assert.throws(()=>resolveFailureEvidence(report,'attempt-a',reader),err=>
      err.code==='FAILURE_EVIDENCE_CHANGED'&&!err.message.includes(original.reason));
  }
  assert.throws(()=>resolveFailureEvidence(report,'attempt-b',()=>original),{status:404});
  report.failures[0].operationId='redirected';
  assert.throws(()=>resolveFailureEvidence(report,'attempt-a',()=>original),{code:'CORRUPT_RETROSPECTIVE'});
  assert.throws(()=>buildRetrospective(input([attempt('c',{outcome:'FAILED'})])));
});
test('RET-04 proposals are pending, deterministic and pinned to unchanged effective revisions',()=>{
  const data=input([attempt('a',{tokens:null}),attempt('b')]);
  const before=structuredClone(data);
  const report=buildRetrospective(data);
  assert.equal(report.writes,0);
  assert.ok(report.recommendations.length);
  for(const proposal of report.recommendations){
    assert.equal(proposal.status,'PENDING_REVIEW');
    assert.equal(proposal.policyDigest,data.policyDigest);
    assert.equal(proposal.baseDigest,data.baseDigest);
  }
  assert.deepEqual(data,before);
  assert.deepEqual(buildRetrospective(data),report);
  const changed=buildRetrospective({...data,policyDigest:hash('changed')});
  assert.notEqual(changed.recommendations[0].id,report.recommendations[0].id);
  assert.throws(()=>buildRetrospective({...data,autoApply:true}),{code:'INVALID_FIELDS'});
});
