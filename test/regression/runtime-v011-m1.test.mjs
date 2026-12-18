import assert from 'node:assert/strict';
import test from 'node:test';
import { chmodSync, mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { randomBytes } from 'node:crypto';
import { byteDigest, valueDigest } from '../../dist/lifecycle/base.js';
import { initializeCredentials, tokenDigest } from '../../dist/server/security.js';
import { ModelKeyBroker } from '../../dist/orchestration/credentials.js';
import {
  validateRole, modelContext, checkModelDestination, modelEndpoint, modelBilling, assertIndependentModels,
  classifyModelFailure, authorizeModelChange,
} from '../../dist/orchestration/profiles.js';

const workspaceId='workspace', projectId='project';
const actor={id:'owner',revision:1,projects:[projectId,'other'],permissions:['execution.request','decision.record'],expiresAt:'2090-01-01T00:00:00Z'};
const role={id:'developer',route:'opencode',profileId:'first',paths:['src'],tools:['read','edit']};
const host={...role,route:'host-subagent',profileId:'codex'};
const scope={dataClasses:['source'],reservedCostMicros:100};
const secret=()=>randomBytes(24).toString('hex');
const write=(path,payload)=>writeFileSync(path,JSON.stringify(payload),{mode:0o600});
const verification=(credential,profile)=>{
  const challenge=secret(),requestId=secret();
  return {
    bindingDigest:valueDigest({workspaceId,credential,profile}),identityId:credential.identityId,
    requestedModel:profile.model,observedModel:profile.expectedModel,protocol:profile.protocol,
    requestId,challenge,verifiedAt:Date.now()-1000,expiresAt:Date.now()+60000,
    events:[
      {type:'start'},{type:'tool-call',callId:'tool-1',tool:'echo',input:challenge},
      {type:'tool-result',callId:'tool-1',outputDigest:valueDigest(challenge)},{type:'complete'},
    ].map((e,sequence)=>({...e,sequence,requestId})),
  };
};

function setup(t) {
  const root=realpathSync(mkdtempSync(join(tmpdir(),'runtime-model-')));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  mkdirSync(join(root,'model-keys'),{mode:0o700});
  initializeCredentials(root,workspaceId,[{...actor,tokenDigest:tokenDigest(secret())}]);
  const catalog={schema:'runtime-model-profiles/v1',workspaceId,credentials:[],profiles:[]};
  const save=()=>write(join(root,'model-profiles.json'),catalog);
  const enroll=(id,model,profileId=id)=>{
    const apiKey=secret(),endpoint='https://model.example.test/v1',provider='synthetic';
    const credential={id,projectId,provider,endpoint,identityId:'key-'+id,models:['alias-'+id,model],
      principalId:actor.id,principalRevision:1,state:'ACTIVE',revision:1,authentication:'apiKey',
      expiresAt:Date.now()+60000,keyDigest:byteDigest(apiKey)};
    const base={id:profileId,projectId,provider,endpoint,roleIds:['developer','tester'],revision:1,
      bindingId:'binding-'+id,protocol:'openai-chat',model:'alias-'+id,expectedModel:model,keyRef:id,
      reasoning:['medium','high'],dataClasses:['source'],maxCostMicros:200,fallback:'approval-required'};
    const profile={...base,verification:verification(credential,base)};
    const file=join(root,'model-keys',id+'.json');
    write(file,{schema:'runtime-model-api-key/v1',grantDigest:valueDigest({workspaceId,credential}),apiKey});
    catalog.credentials.push(credential);catalog.profiles.push(profile);save();
    return {apiKey,file,credential,profile};
  };
  const first=enroll('first','alpha-1.1');
  const broker=new ModelKeyBroker(root,workspaceId);
  const resolve=(r=role,s=scope,a=actor,project=projectId)=>broker.resolve(a,project,r,s);
  return {...first,catalog,enroll,root,broker,resolve,save};
}

test('One route per role, no command, model, path traversal or host credential overrides',()=>{
  for (const r of [role,host,{...role,paths:['docs/回归 说明.md']}]) assert.deepEqual(validateRole(r),r);
  for (const ext of [{route:'codex-cli'},{route:['opencode']},{model:'x'},{apiKey:'value'},{tokenRef:'key'},
    {profileId:'sk-'+secret()},{paths:['.git/config']},{paths:['src/../private']},{paths:['/tmp']},
    {paths:['source/*']},{tools:['read','read']},{tools:['shell']},{tools:['task']},{tools:['mcp']},
    {endpoint:'https://elsewhere.example'}]) assert.throws(()=>validateRole({...role,...ext}));
  assert.throws(()=>validateRole({...host,reasoning:'medium'}));
  const item={path:'src/index.ts',text:'const n=1',dataClass:'source'};
  assert.deepEqual(modelContext(role,scope,[item]),[{path:item.path,text:item.text}]);
  for (const mod of [{path:'src2/other'},{dataClass:'restricted'},{text:'password=sample'},
    {path:'src/.env'},{text:'sk-'+secret()},{hidden:'extra'}])
    assert.throws(()=>modelContext(role,scope,[{...item,...mod}]));
});

test('Shared profiles preserve role scope and aggregate key reference without importing host authority',t=>{
  const f=setup(t),binding=f.resolve(),second=f.resolve({...role,id:'tester',paths:['test']});
  assert.notEqual(binding.roleDigest,second.roleDigest);
  assert.equal(binding.keyRefDigest,second.keyRefDigest);
  assert.equal(binding.model,'alias-first');
  assert.equal(binding.observedModel,'alpha-1.1');
  assert.equal(f.resolve({...role,reasoning:'high'}).reasoning,'high');
  assert.deepEqual(new ModelKeyBroker(f.root,workspaceId).resolve(actor,projectId,role,scope),binding);
  for (const args of [[host],[{...role,id:'other'}],[{...role,reasoning:'max'}],
    [role,{...scope,reservedCostMicros:null}],[role,{...scope,reservedCostMicros:201}],
    [role,{...scope,dataClasses:['restricted']}],[role,{...scope,dataClasses:['internal']}],
    [role,scope,{...actor,id:'impostor'}],[role,scope,{...actor,revision:2}],
    [role,scope,{...actor,permissions:['read']}],[role,scope,actor,'other']])
    assert.throws(()=>f.resolve(...args));
  assert.throws(()=>new ModelKeyBroker(f.root,'different').resolve(actor,projectId,role,scope));
});

test('Activation requires bound actual identity, current protocol, ordered stream and matched tool result',t=>{
  const f=setup(t), original=f.profile.verification;
  for (const [ext,code] of [[{protocol:'broken'},'MODEL_PROTOCOL'],[{observedModel:'unknown'},'MODEL_IDENTITY'],
    [{identityId:'other'},'MODEL_IDENTITY'],[{bindingDigest:valueDigest(1)},'MODEL_IDENTITY'],
    [{events:original.events.slice(0,-1)},'MODEL_STREAM'],[{expiresAt:1},'MODEL_STALE']]) {
    f.profile.verification={...original,...ext}; f.save();
    assert.throws(()=>f.resolve(),{code});
  }
  for (const [index,ext,code] of [[1,{sequence:3},'MODEL_STREAM'],[1,{tool:'exec'},'MODEL_TOOL'],
    [2,{callId:'foreign'},'MODEL_TOOL'],[2,{outputDigest:valueDigest('bad')},'MODEL_TOOL']]) {
    const probe=structuredClone(original); Object.assign(probe.events[index],ext);
    f.profile.verification=probe;f.save();assert.throws(()=>f.resolve(),{code});
  }
});

test('Reject altered destinations, redirects and conflicting or non-API registrations before dispatch',t=>{
  const f=setup(t), endpoint=f.credential.endpoint;
  assert.equal(modelEndpoint(endpoint),endpoint);
  for (const url of ['http://m.example','https://127.0.0.1','https://user@m.example','https://m.example/%2e%2e/x',
    'https://m.example/?key=abc','https://m.localhost','https://m.internal','https://m.example/#'])
    assert.throws(()=>modelEndpoint(url));
  assert.throws(()=>checkModelDestination(endpoint,endpoint,true));
  assert.throws(()=>checkModelDestination(endpoint,endpoint+'/v2'));
  f.profile.endpoint='https://other.example';f.save();
  assert.throws(()=>f.resolve(),{code:'MODEL_DESTINATION'});
  f.profile.endpoint=endpoint;
  for (const authentication of ['oauth','host','subscription','bearer','none','env']) {
    f.credential.authentication=authentication;f.save();assert.throws(()=>f.resolve());
  }
  f.credential.authentication='apiKey';
  f.catalog.credentials.push({...f.credential,id:'other'}); f.save();
  assert.throws(()=>f.resolve(),{code:'MODEL_CONFLICT'});
});

test('Dispatch rereads authority, protected files, expiry and rotation without exposing raw key data',async t=>{
  const f=setup(t), binding=f.resolve();
  let calls=0;
  const use=(b=binding)=>f.broker.withKey(actor,projectId,role,scope,b,async()=>{calls++;});
  await assert.rejects(f.broker.withKey(actor,projectId,role,scope,binding,async key=>{throw Error(key);}),
    error=>error.code==='MODEL_WORKER_FAILED' && !String(error).includes(f.apiKey));
  chmodSync(f.file,0o644);await assert.rejects(use());chmodSync(f.file,0o600);
  const validUntil=f.credential.expiresAt;
  f.credential.expiresAt=1; f.save(); await assert.rejects(use(),{code:'MODEL_CREDENTIAL'});
  f.credential.expiresAt=validUntil;
  f.credential.state='REVOKED';f.save();await assert.rejects(use(),{code:'MODEL_CREDENTIAL'});
  f.catalog.profiles.length=0;
  const rotated=f.enroll('second','beta','first'),current=f.resolve();
  assert.notEqual(current.keyRefDigest,binding.keyRefDigest);
  await assert.rejects(use(),{code:'MODEL_CHANGED'});assert.equal(calls,0);
  await use(current);assert.equal(calls,1);
  assert.equal(JSON.stringify({binding,current,broker:f.broker}).includes(rotated.apiKey),false);
  rmSync(rotated.file);symlinkSync(f.file,rotated.file);await assert.rejects(use(current));
  assert.equal(calls,1);
});

test('Concurrent tasks keep identities, budget and actual usage separate, unknown price remains unknown',async t=>{
  const f=setup(t), other=f.enroll('other','beta'), testRole={...role,id:'tester',profileId:'other'};
  const a=f.resolve(),b=f.resolve(testRole);
  await Promise.all([[role,a,f.apiKey],[testRole,b,other.apiKey]].map(async ([r,binding,expected])=>{
    let same=false;
    const result=await f.broker.withKey(actor,projectId,r,scope,binding,async key=>{
      await new Promise(done=>setImmediate(done));same=key===expected;return key;
    });
    assert.equal(same,true);assert.equal(result,undefined);
  }));
  const bill=(binding,costMicros,overrides={})=>{
    const {roleId,profileId,keyRefDigest,identityId,observedModel}=binding;
    return modelBilling(binding,{workspaceId,projectId,roleId,profileId,keyRefDigest,instanceId:'run',
      taskId:roleId,attemptId:'attempt-'+roleId,operationId:'reservation-'+roleId,costMicros:100,requestId:roleId},
      {origin:'model-service',requestId:roleId,identityId,model:observedModel,tokens:27,costMicros,...overrides});
  };
  const first=bill(a,123),second=bill(b,null);
  assert.equal(first.estimateMicros,100);assert.equal(first.overrun,true);
  assert.equal(second.costMicros,null);assert.equal(second.overrun,null);
  assertIndependentModels(first,second);
  assert.throws(()=>assertIndependentModels(first,{...second,observedModel:first.observedModel.toUpperCase()}));
  for (const overrides of [{identityId:b.identityId},{requestId:'other'},{origin:'model'},{model:'unknown'},
    {tokens:-1},{raw:secret()}]) assert.throws(()=>bill(a,1,overrides));
  const unverified=modelBilling(null,{workspaceId,projectId,instanceId:'run',roleId:'developer',profileId:'host',
    taskId:'task',attemptId:'attempt',operationId:'op',keyRefDigest:null,costMicros:null,requestId:'subtask'},null);
  assert.equal(unverified.observedModel,null);assert.equal(unverified.tokens,null);assert.equal(unverified.costMicros,null);
});

test('Model faults pause for reconciliation and never imply a resubmission',()=>{
  for (const [status,code,reason] of [[401,null,'AUTH_EXPIRED'],[429,'insufficient_quota','QUOTA_EXHAUSTED'],
    [429,null,'RATE_LIMITED'],[null,null,'TRANSPORT_FAILURE'],[307,null,'MODEL_DESTINATION']])
    assert.deepEqual(classifyModelFailure(status,code),{reason,state:'PAUSED',quotaRemaining:null,resetAt:null,nextAction:'RECONCILE'});
});
test('A fallback needs a new attempt, a reconciled old effect and an exact current decision',t=>{
  const f=setup(t);f.enroll('other','beta');
  const change={previous:f.resolve(),next:f.resolve({...role,profileId:'other'}),instanceId:'run',taskId:'task',
    previousAttemptId:'first',attemptId:'new',reconciledOutcome:'FAILED',evidenceDigest:valueDigest('readback')};
  const decision={decisionId:'approval',decision:'APPROVED',subjectDigest:valueDigest(change),
    principalId:actor.id,principalRevision:1,expiresAt:Date.now()+10000};
  assert.equal(authorizeModelChange(actor,change,decision).attemptId,'new');
  for (const ext of [{reconciledOutcome:'UNKNOWN'},{reconciledOutcome:'SUCCEEDED'},{attemptId:'first'},
    {previous:{...change.previous,fallback:'disabled'}}]) {
    const input={...change,...ext};
    assert.throws(()=>authorizeModelChange(actor,input,{...decision,subjectDigest:valueDigest(input)}));
  }
  for (const ext of [{decision:'REJECTED'},{subjectDigest:valueDigest(1)},{expiresAt:1},{principalRevision:2}])
    assert.throws(()=>authorizeModelChange(actor,change,{...decision,...ext}));
});
