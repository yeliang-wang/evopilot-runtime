// Synthetic stakeholders and external facts, real loopback HTTP, MCP SDK,
// temporary Git repo, lifecycle admission, journal and service restarts.
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync,realpathSync,rmSync,writeFileSync,mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { randomBytes } from 'node:crypto';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { RuntimeStore } from '../../dist/server/store.js';
import { initializeCredentials,tokenDigest } from '../../dist/server/security.js';
import { startRuntimeServer } from '../../dist/server/http.js';
import { createDefinitionService } from '../../dist/lifecycle/service.js';
import { valueDigest as hash } from '../../dist/lifecycle/base.js';
import { compileLifecycle } from '../../dist/lifecycle/compiler.js';
import { pinInstance,requiredChecksDigest,requestStage,recordStageOutcome } from '../../dist/lifecycle/instance.js';
import { inspectTaskWorkspace } from '../../dist/orchestration/workspace.js';
import { lifecycle,yaml,syntheticBindings } from '../fixtures/lifecycle-v090.mjs';

const projectId='alpha',workspaceId='fixture',instanceId='example',expiresAt='2099-01-01T00:00:00Z';
const actor={id:'operator',projects:[projectId],revision:1,expiresAt,
  permissions:['read','execution.request','draft.write','definition.activate']};
async function setup(t){
  const dir=realpathSync(mkdtempSync(join(tmpdir(),'runtime-host-'))),root=join(dir,'state');
  let server,seq=0;
  t.after(async()=>{await server?.close();rmSync(dir,{recursive:true,force:true});});
  const sessionProof=randomBytes(32).toString('hex');
  const tokens={operator:randomBytes(32).toString('hex'),reviewer:randomBytes(32).toString('hex')};
  initializeCredentials(root,workspaceId,[{...actor,tokenDigest:tokenDigest(tokens.operator)},
    {...actor,id:'reviewer',tokenDigest:tokenDigest(tokens.reviewer),permissions:['read','decision.record']}]);
  const data=lifecycle();data.config.plan.budget.timeoutSeconds=120;data.config.verification.budget.timeoutSeconds=120;
  data.config.plan.budget.maxAttempts=2;data.config.verification.budget.maxAttempts=2;
  const source=yaml(data),definition=compileLifecycle(source,projectId).effective;
  const db=new RuntimeStore(root,workspaceId),bindings=syntheticBindings();
  const definitions=createDefinitionService(db,bindings.provider);
  const check=await definitions.read(actor,projectId,'lifecycle.definition.validate',{yaml:source});
  const saved=await definitions.write(actor,projectId,'lifecycle.definition.save-and-activate',
    {yaml:source,validationDigest:check.validationDigest},'definition',0,()=>actor);
  const definitionRevisionId=saved.result.activeRevisionId;
  const authority={projectId,instanceId,definitionRevisionId,semanticDigest:definition.semanticDigest,
    requirementsDigest:requiredChecksDigest(definition),goalRef:'test-goal',targetRef:'test-target',loopRef:'test-loop',
    budget:data.config.plan.budget,evidenceRef:'test-grant',revision:'one',expiresAt};
  let instance=pinInstance(instanceId,definitionRevisionId,definition,authority);
  for(const stage of ['scope','plan']){
    const id='fixture-'+stage;
    instance=requestStage(instance,stage,id,{authority,bindingsCurrent:true});
    instance=recordStageOutcome(instance,stage,{requestId:id,inputDigest:instance.stages[stage].inputDigest,
      receiptRef:'fixture',status:'COMPLETE',expiresAt,checks:definition.nodes.find(n=>n.id===stage).checks
        .map(id=>({id,status:'PASS',evidenceRef:hash(id)}))});
  }
  db.mutate(actor,{operation:'synthetic',requestId:'seed',projectId,expectedRevision:1,permission:'read',input:{}},
    ()=>({objects:[{kind:'lifecycle-instance',id:instanceId,value:instance},
      {kind:'instance-authority',id:instanceId,value:{evidenceRef:authority.evidenceRef}}],
      value:{synthetic:true},event:{type:'synthetic',data:{}}}));db.close();
  const repository=join(dir,'source');
  const git=(...args)=>execFileSync('/usr/bin/git',args,{cwd:dir,encoding:'utf8',stdio:'pipe',
    env:{PATH:'/usr/bin:/bin',GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_GLOBAL:'/dev/null'}}).trim();
  git('init','--template=',repository);mkdirSync(join(repository,'src'));writeFileSync(join(repository,'src','file'),'test');
  git('-C',repository,'add','.');git('-C',repository,'-c','user.name=Local','-c','user.email=test@example.invalid','commit','-m','fixture');
  const baseCommit=git('-C',repository,'rev-parse','HEAD');
  const start=async()=>{server=await startRuntimeServer({stateRoot:root,workspaceId},bindings.provider,async()=>authority);};
  await start();
  const headers=who=>({authorization:'Bearer '+tokens[who],'content-type':'application/json'});
  const post=async(body,who='operator',status=200,proof=sessionProof)=>{
    const response=await fetch(server.url+'/api/v1/request',{method:'POST',headers:{...headers(who),'x-runtime-delegation':proof},body:JSON.stringify({projectId,...body})});
    const data=await response.json();assert.equal(response.status,status,JSON.stringify(data));return data.result??data.error;
  };
  const read=(operation,input={})=>post({operation,input});
  const envelope=async(operation,input)=>({operation,input,requestId:'req-'+(++seq),expectedRevision:(await read('runtime.status')).revision});
  const write=async(operation,input)=>(await post(await envelope(operation,input))).result;
  const protect=(category,key,data)=>writeFileSync(join(root,category+'-'+hash([workspaceId,projectId,key]).slice(7)+'.json'),
    JSON.stringify(data),{mode:0o600});
  const limit={concurrency:1,tokens:null,costMicros:null,wallMs:120000};
  const workflow={definitionRevisionId,subprocesses:[],roles:[{id:'design',route:'host-subagent',profileId:'local',
    tools:['read'],paths:['src']}],tasks:[{id:'task',roleId:'design',purpose:'design',dependsOn:[],writePaths:[]}],
    budget:{project:limit,instance:limit,role:limit,profile:limit,credential:limit,maxRetries:0,failureThreshold:2}};
  async function activate(){
    await write('orchestration.workflow.save',{workflow,draftRevision:0});
    const {validationDigest}=await read('orchestration.workflow.validate');
    const {workflowDigest}=await write('orchestration.workflow.activate',{validationDigest});
    const grant={schema:'runtime-orchestration-permit/v1',workspaceId,projectId,instanceId,
      principalId:actor.id,principalRevision:1,pinsDigest:instance.pinsDigest,workflowDigest,repository,baseCommit,
      expiresAt:Date.now()+120000,tasks:[{taskId:'task',tokens:null,costMicros:null,wallMs:110000,
        prompt:'Read the fixture file',dataClasses:['source'],maxCalls:1}]};
    protect('run-permit',instanceId,grant);
    return write('orchestration.run.start',{instanceId,workflowDigest,permitDigest:hash(grant),automatic:false});
  }
  const restart=async fn=>{await server.close();server=null;const s=new RuntimeStore(root,workspaceId);
    try{fn?.(s);}finally{s.close();}await start();};
  return {post,read,write,envelope,sessionProof,protect,activate,restart,bindings,workflow,
    origin:server.url,headers:headers('operator'),
    async client(){
      const c=new Client({name:'test-neutral-client',version:'1'},{capabilities:{}});
      await c.connect(new StreamableHTTPClientTransport(new URL(server.url+'/mcp'),{requestInit:{headers:headers('operator')}}));
      return c;
    }};
}

test('synthetic host-only service rejects spoofing and replays, requires independent readback after restart',async t=>{
  const f=await setup(t);
  await f.activate();
  const offered=await f.write('orchestration.task.prepare',{instanceId,taskId:'task'});
  const {operationId,offerDigest,attemptId}=offered;
  const {delegation}=await f.read('orchestration.host.offer',{operationId});
  const binding={hostId:'local',sessionId:'s',agentId:'child',contextId:'one',scopeDigest:delegation.intent.scopeDigest,supportsDelegation:true};
  const claim=await f.envelope('orchestration.host.claim',{operationId,intentDigest:offerDigest});
  assert.equal((await f.post(claim,'operator',409)).code,'BINDING_REQUIRED');
  f.protect('host-session',operationId,{schema:'runtime-host-session/v1',workspaceId,projectId,operationId,principalId:actor.id,
    principalRevision:1,sessionProofDigest:tokenDigest(f.sessionProof),expiresAt:Date.now()+90000,binding,capabilities:{isolatedContext:true,attenuatedPermissions:true}});
  await f.post(claim,'operator',403,randomBytes(32).toString('hex'));
  const saved=await f.post(claim);
  await f.post({operation:'orchestration.host.offer',input:{operationId}},'operator',403,randomBytes(32).toString('hex'));
  await f.restart();
  assert.deepEqual(await f.post(claim),saved);
  await f.post(await f.envelope(claim.operation,claim.input),'operator',409);
  const event={generation:1,sequence:1,previousDigest:saved.result.claimDigest,childId:'child',state:'RUNNING',resultDigest:null};
  const running=await f.write('orchestration.host.report',{operationId,event});
  const resultDigest=hash('design');
  const submitted=await f.write('orchestration.host.report',{operationId,event:{...event,state:'SUBMITTED',
    resultDigest,previousDigest:running.digest,sequence:2}});
  assert.equal(submitted.independentlyVerified,false);
  const reconcile=await f.envelope('orchestration.task.reconcile',{operationId});
  await f.post(reconcile,'operator',409);
  let manifestDigest;
  await f.restart(s=>{manifestDigest=inspectTaskWorkspace(s.object(projectId,'orchestration-tree',operationId)).manifestDigest;});
  const {operation}=await f.read('orchestration.operation.inspect',{operationId});
  const proof={schema:'runtime-task-proof/v1',workspaceId,projectId,instanceId,intentDigest:operation.intentDigest,
    verifierId:'operator',verifierRevision:1,identityDigest:hash('independent-adapter'),expiresAt:Date.now()+30000,
    fact:{operationId,attemptId,generation:1,inputDigest:offered.inputDigest,externalId:'child',state:'SUBMITTED',
      resultDigest,sourceDigest:hash('independent-receipt')},manifestDigest,decision:'ACCEPT',tokens:null,costMicros:null,
    evidenceDigest:hash('review')};
  f.protect('task-proof',operationId,proof);
  await f.post(reconcile,'operator',403);
  f.protect('task-proof',operationId,{...proof,verifierId:'reviewer'});
  const verified=await f.post(reconcile);assert.equal(verified.result.state,'VERIFIED');
  assert.equal(verified.result.releaseAuthorized,false);
  const report=await f.read('orchestration.retrospective.inspect',{instanceId});
  assert.equal(report.attempts.length,1);assert.equal(report.roles[0].costMicros,null);
});

test('MCP client and HTTP share activation, cards, authority and drift gates',async t=>{
  const f=await setup(t),c=await f.client();
  try{
    const call=async(operation,input={})=>{
      const result=await c.callTool({name:'runtime_read',arguments:{projectId,operation,input}});
      assert.ok(!result.isError,result.content[0].text);return JSON.parse(result.content[0].text).result;
    };
    assert.equal((await call('runtime.card.select')).projectId,projectId);
    const request=await f.envelope('orchestration.workflow.save',{draftRevision:0,workflow:f.workflow});
    const {card}=await call('runtime.card.preview',request);
    const submit={...request,operation:'runtime.card.submit',input:{card}};
    await f.post(submit,'reviewer',403);
    await f.post(submit);
    assert.equal((await call('orchestration.workflow.inspect')).draft.revision,1);
    await f.post(submit,'operator',409);
    const {resources}=await c.listResources();
    assert.match((await c.readResource({uri:resources[0].uri})).contents[0].text,/html/i);
  }finally{await c.close();}
});
test('paused run cannot prepare work, drifting assets block resume',async t=>{
  const f=await setup(t);await f.activate();
  const control=action=>({instanceId,action,reasonDigest:hash('reason')});
  await f.write('orchestration.run.control',control('PAUSE'));
  await f.post(await f.envelope('orchestration.task.prepare',{instanceId,taskId:'task'}),'operator',409);
  f.bindings.state.revision='changed';
  await f.post(await f.envelope('orchestration.run.control',control('RESUME')),'operator',409);
});

test('a guessed future revision cannot overwrite pause while admission is in progress',async t=>{
  const f=await setup(t);await f.activate();
  const env=await f.envelope('orchestration.task.prepare',{instanceId,taskId:'task'});
  let attempted=0;
  f.bindings.state.during=()=>{attempted++};
  await f.post({...env,expectedRevision:env.expectedRevision+1},'operator',409);
  assert.equal(attempted,0);
  f.bindings.state.during=null;
  let unlock,reached;
  const ready=new Promise(resolve=>{reached=resolve});
  const wait=new Promise(resolve=>{unlock=resolve});
  f.bindings.state.during=async()=>{reached();await wait;};
  const pending=f.post(env,'operator',409);
  await ready;
  try{await f.write('orchestration.run.control',{instanceId,action:'PAUSE',reasonDigest:hash('pause')});}
  finally{unlock();}
  await pending;
  const state=await f.read('orchestration.run.inspect',{instanceId});
  assert.equal(state.run.control.state,'PAUSED');assert.equal(state.outstanding.length,0);
});

test('cancelling a never-claimed offer settles only the proven unused hold',async t=>{
  const f=await setup(t);await f.activate();
  const {operationId}=await f.write('orchestration.task.prepare',{instanceId,taskId:'task'});
  const result=await f.write('orchestration.run.control',{instanceId,action:'CANCEL',reasonDigest:hash('stop')});
  assert.deepEqual(result.outstanding,[]);
  await f.restart();
  const budget=await f.read('orchestration.budget.inspect');
  assert.equal(budget.openHolds,0);assert.equal(budget.settlements,1);
  assert.equal((await f.read('orchestration.operation.inspect',{operationId})).operation.state,'CANCELLED');
});

test('a reconciled failure needs an independent exact retry grant and a new attempt after restart',async t=>{
  const f=await setup(t);await f.activate();
  const offered=await f.write('orchestration.task.prepare',{instanceId,taskId:'task'});
  const {operationId,offerDigest,attemptId}=offered;
  const {delegation}=await f.read('orchestration.host.offer',{operationId});
  const binding={hostId:'local',sessionId:'s',agentId:'child',contextId:'one',scopeDigest:delegation.intent.scopeDigest,supportsDelegation:true};
  f.protect('host-session',operationId,{schema:'runtime-host-session/v1',workspaceId,projectId,operationId,principalId:actor.id,
    principalRevision:1,sessionProofDigest:tokenDigest(f.sessionProof),expiresAt:Date.now()+90000,binding,capabilities:{isolatedContext:true,attenuatedPermissions:true}});
  await f.write('orchestration.host.claim',{operationId,intentDigest:offerDigest});
  const {operation}=await f.read('orchestration.operation.inspect',{operationId});
  f.protect('task-proof',operationId,{schema:'runtime-task-proof/v1',workspaceId,projectId,instanceId,intentDigest:operation.intentDigest,
    verifierId:'reviewer',verifierRevision:1,identityDigest:hash('independent-adapter'),expiresAt:Date.now()+30000,
    fact:{operationId,attemptId,generation:1,inputDigest:offered.inputDigest,externalId:'child',state:'FAILED',
      resultDigest:null,sourceDigest:hash('specific-failure')},manifestDigest:null,decision:'REJECT',tokens:12,costMicros:null,
    evidenceDigest:hash('review')});
  await f.write('orchestration.task.reconcile',{operationId});
  await f.restart();
  const retry={instanceId,taskId:'task',previousAttemptId:attemptId,attemptId:'retry-2'};
  const first=await f.envelope('orchestration.task.retry',retry);
  assert.equal((await f.post(first,'operator',409)).code,'RETRY_LIMIT');
  const request={instanceId,taskId:'task',delta:1,authorizationId:'grant'};
  const {subjectDigest}=await f.post({operation:'orchestration.budget.preview',input:request},'reviewer');
  const grant=await f.envelope('orchestration.budget.extend',request);
  await f.post(grant,'reviewer',409);
  f.protect('retry-decision','grant',{subjectDigest,principalId:'reviewer',principalRevision:1,expiresAt:Date.now()+30000,decision:'APPROVED'});
  await f.post(grant,'reviewer');
  await f.restart();
  const retried=await f.write('orchestration.task.retry',retry);
  assert.equal(retried.attemptId,retry.attemptId);
  assert.notEqual(retried.operationId,operationId);
  const status=await f.read('orchestration.run.inspect',{instanceId});
  assert.equal(status.status[0].budget.retries,1);
  assert.equal((await f.read('orchestration.operation.inspect',{operationId})).operation.state,'FAILED');
});

test('a monitor session remains read only even when issued by the workflow manager',async t=>{
  const f=await setup(t);
  const post=(path,body,headers)=>fetch(f.origin+'/api/v1/'+path,{method:'POST',
    headers:{origin:f.origin,'content-type':'application/json',...headers},body:JSON.stringify(body)});
  const issued=await post('dashboard-code',{projectId,mode:'monitor'},f.headers);
  const exchanged=await post('dashboard/session',{code:(await issued.json()).result.code});
  const cookie=exchanged.headers.get('set-cookie').split(';')[0],csrf=(await exchanged.json()).result.csrf;
  const session=await fetch(f.origin+'/api/v1/dashboard/session',{headers:{cookie}});
  assert.deepEqual((await session.json()).result.permissions,['read']);
  const draft=await f.envelope('lifecycle.draft.save',{yaml:yaml(lifecycle())});
  const denied=await post('dashboard/request',{projectId,...draft},{cookie,'x-runtime-csrf':csrf});
  assert.equal(denied.status,403);
  assert.equal((await f.read('runtime.status')).revision,draft.expectedRevision);
});
