// Synthetic stakeholders and external facts, real loopback HTTP, MCP SDK,
// temporary Git repo, lifecycle admission, journal and service restarts.
import test from 'node:test';
import https from 'node:https';
import { Readable } from 'node:stream';
import { EventEmitter } from 'node:events';
import assert from 'node:assert/strict';
import { execFileSync,spawnSync } from 'node:child_process';
import { readdirSync,existsSync,readFileSync,mkdtempSync,realpathSync,rmSync,writeFileSync,mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { tmpdir } from 'node:os';
import { randomBytes } from 'node:crypto';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { RuntimeStore } from '../../dist/server/store.js';
import { initializeCredentials,tokenDigest } from '../../dist/server/security.js';
import { startRuntimeServer } from '../../dist/server/http.js';
import { createDefinitionService } from '../../dist/lifecycle/service.js';
import { bindingRequirements } from '../../dist/lifecycle/bindings.js';
import { createRegisteredBindings,openRegisteredBindings,validateResourceDefinition } from '../../dist/adapters/bindings.js';
import { inspectExternalAgent } from '../../dist/adapters/external-agent.js';
import { readBudgetLedger } from '../../dist/orchestration/budget.js';
import { modelBilling } from '../../dist/orchestration/profiles.js';
import { byteDigest,valueDigest as hash } from '../../dist/lifecycle/base.js';
import { compileLifecycle } from '../../dist/lifecycle/compiler.js';
import { pinInstance,requiredChecksDigest,requestStage,recordStageOutcome } from '../../dist/lifecycle/instance.js';
import { inspectTaskWorkspace } from '../../dist/orchestration/workspace.js';
import { lifecycle,yaml,syntheticBindings } from '../fixtures/lifecycle-v090.mjs';

const projectId='alpha',workspaceId='fixture',instanceId='example',expiresAt='2099-01-01T00:00:00Z';
const actor={id:'operator',projects:[projectId],revision:1,expiresAt,
  permissions:['read','execution.request','draft.write','definition.activate']};
const agentRole='config.implementation.agentBindingRef';
function registration(store,routes,changes={},scope={}){
  const path=fileURLToPath(new URL('../../dist/orchestration/service.js',import.meta.url));
  const definition={kind:'agent',adapter:'runtime-orchestration',schema:'runtime-orchestration-binding/v1',
    serviceId:store.serviceId,stateRoot:store.root,entry:{path,digest:byteDigest(readFileSync(path))},routes,...changes};
  const fields={workspaceId,projectId,role:agentRole,revision:1,expiresAt,...scope};
  const configurationDigest=hash({...fields,definition});
  return {...fields,ref:'binding:runtime-orchestration/'+configurationDigest.slice(7),definition:{...definition,configurationDigest}};
}
function saveResource(path,resource){
  writeFileSync(path,JSON.stringify({schema:'runtime-integrations/v1',workspaceId,revision:1,platforms:[],
    credentials:[],owners:[],resources:resource?[resource]:[]}),{mode:0o600});
}

test('Runtime orchestration registration binds a live installation, protected settings and a distinct reference',async t=>{
  const dir=realpathSync(mkdtempSync(join(tmpdir(),'runtime-registration-')));
  const store=new RuntimeStore(join(dir,'state'),workspaceId),path=join(dir,'integrations.json');
  t.after(()=>{store.close();rmSync(dir,{recursive:true,force:true});});
  let queries=0;
  const provider=createRegisteredBindings(path,workspaceId,{agent(){queries++;throw Error('Unexpected Codex probe');}},()=>store);
  const routes=['host-subagent','opencode'],valid=registration(store,routes);
  async function inspect(resource,ref=resource?.ref??valid.ref,principal=actor){
    saveResource(path,resource);
    const data=lifecycle();
    data.config.implementation.agentBindingRef=ref;
    const definition=compileLifecycle(yaml(data),projectId).effective;
    const checks=await provider(definition,principal,bindingRequirements(definition),AbortSignal.timeout(2000));
    // No other integration is registered. Isolation of this check must not make the whole definition ready.
    assert.ok(checks.some(c=>c.path!==agentRole&&c.status==='INVALID'));
    return checks.find(c=>c.path===agentRole);
  }
  const first=await inspect(valid);
  assert.equal(first.status,'VALID');
  assert.equal((await inspect(valid)).factsDigest,first.factsDigest);
  assert.ok(!JSON.stringify(first).includes(dir));
  await assert.rejects(inspect(valid,valid.ref,{...actor,projects:['other']}));
  const {entry}=valid.definition;
  for(const invalid of [null,registration(store,[]),registration(store,['codex']),
    registration(store,['opencode','opencode']),registration(store,routes,{serviceId:'other'}),
    registration(store,routes,{stateRoot:dir}),registration(store,routes,{schema:'runtime-agent-handoff/v1'}),
    registration(store,routes,{entry:{...entry,path}}),registration(store,routes,{entry:{...entry,digest:hash('wrong')}}),
    registration(store,routes,{executable:entry}),registration(store,routes,{executionAuthorized:true}),
    registration(store,routes,{}, {projectId:'other'}),registration(store,routes,{}, {expiresAt:'2024-01-01T00:00:00Z'}),
    {...valid,definition:{...valid.definition,configurationDigest:hash('changed')}},
    {...valid,revision:2},{...valid,ref:'binding:legacy/codex'}]){
    assert.equal((await inspect(invalid)).status,'INVALID');
  }
  await assert.rejects(inspect(registration(store,routes,{}, {workspaceId:'other'})),{code:'INTEGRATION_SCOPE'});
  const narrowed=registration(store,['host-subagent']);
  assert.equal((await inspect(narrowed,valid.ref)).status,'INVALID');
  assert.notEqual((await inspect(narrowed)).factsDigest,first.factsDigest);
  assert.throws(()=>validateResourceDefinition(valid),{code:'ORCHESTRATION_SERVICE_REQUIRED'});
  await assert.rejects(inspectExternalAgent(valid.definition,AbortSignal.timeout(1000)));
  const executable=join(dir,'codex');
  writeFileSync(executable,'#!/bin/sh\nprintf "codex-cli test\\n"\n',{mode:0o700});
  const legacy={kind:'agent',adapter:'codex',executable:{path:executable,digest:byteDigest(readFileSync(executable))},
    hostId:'legacy',version:'test',workspaceRoot:dir};
  assert.equal((await inspect({...valid,definition:legacy})).status,'INVALID');
  assert.equal(queries,0);
  assert.doesNotThrow(()=>validateResourceDefinition({...valid,ref:'binding:legacy/codex',definition:legacy}));
  assert.equal((await inspectExternalAgent(legacy,AbortSignal.timeout(2000))).adapter,'codex');
});

async function setup(t,concurrency=1,routes){
  const dir=realpathSync(mkdtempSync(join(tmpdir(),'runtime-host-'))),root=join(dir,'state');
  let server,seq=0;
  t.after(async()=>{await server?.close();rmSync(dir,{recursive:true,force:true});});
  const sessionProof=randomBytes(32).toString('hex');
  const tokens={operator:randomBytes(32).toString('hex'),reviewer:randomBytes(32).toString('hex')};
  initializeCredentials(root,workspaceId,[{...actor,tokenDigest:tokenDigest(tokens.operator)},
    {...actor,id:'reviewer',tokenDigest:tokenDigest(tokens.reviewer),permissions:['read','decision.record']}]);
  const data=lifecycle();data.config.plan.budget.timeoutSeconds=120;data.config.verification.budget.timeoutSeconds=120;
  data.config.plan.budget.maxAttempts=2;data.config.verification.budget.maxAttempts=2;
  if(concurrency>1)for(const stage of [data.config.plan,data.config.verification])stage.budget.maxConcurrency=concurrency;
  const db=new RuntimeStore(root,workspaceId),bindings=syntheticBindings();
  let live=db;
  const config=join(root,'integrations.json');
  const agent=routes?registration(db,routes):null;
  if(agent){
    saveResource(config,agent);
    data.config.implementation.agentBindingRef=agent.ref;
    const synthetic=bindings.provider,registered=createRegisteredBindings(config,workspaceId,{},()=>live);
    // Keep external owner/platform fixtures, but use the same protected agent
    // check for activation, stage admission and repeated dispatch after restart.
    bindings.provider=async(...args)=>{
      const real=await registered(...args);
      return (await synthetic(...args)).map(row=>row.path===agentRole?real.find(v=>v.path===agentRole):row);
    };
  }
  const source=yaml(data),definition=compileLifecycle(source,projectId).effective;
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
  const start=async()=>{
    const integrations=agent?await openRegisteredBindings(config,workspaceId):null;
    if(integrations)t.after(()=>integrations.close());
    const executor=integrations?(store,services)=>{live=store;return integrations.executor(store,services);}:undefined;
    server=await startRuntimeServer({stateRoot:root,workspaceId},bindings.provider,async()=>authority,undefined,executor);
  };
  await start();
  const headers=who=>({authorization:'Bearer '+tokens[who],'content-type':'application/json'});
  const post=async(body,who='operator',status=200,proof=sessionProof)=>{
    const response=await fetch(server.url+'/api/v1/request',{method:'POST',headers:{...headers(who),'x-runtime-delegation':proof},body:JSON.stringify({projectId,...body})});
    const data=await response.json();assert.equal(response.status,status,JSON.stringify(data));return Object.hasOwn(data,'result')?data.result:data.error;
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
  async function activate(automatic=false,expectedStatus=200){
    await write('orchestration.workflow.save',{workflow,draftRevision:0});
    const {validationDigest}=await read('orchestration.workflow.validate');
    const {workflowDigest}=await write('orchestration.workflow.activate',{validationDigest});
    const grant={schema:'runtime-orchestration-permit/v1',workspaceId,projectId,instanceId,
      principalId:actor.id,principalRevision:1,pinsDigest:instance.pinsDigest,workflowDigest,repository,baseCommit,
      expiresAt:Date.now()+120000,tasks:workflow.tasks.map(({id,roleId})=>({taskId:id,
        tokens:workflow.roles.find(r=>r.id===roleId)?.route==='opencode'?100:null,
        costMicros:null,wallMs:Math.floor(110000/concurrency),
        prompt:'Read the fixture file',dataClasses:['source'],maxCalls:1}))};
    protect('run-permit',instanceId,grant);
    const request=await envelope('orchestration.run.start',{instanceId,workflowDigest,permitDigest:hash(grant),automatic});
    const response=await post(request,'operator',expectedStatus);
    return expectedStatus===200?response.result:response;
  }
  const restart=async fn=>{await server.close();server=null;const s=new RuntimeStore(root,workspaceId);
    try{fn?.(s);}finally{s.close();}await start();};
  return {root,post,read,write,envelope,sessionProof,protect,activate,restart,bindings,workflow,git,repository,baseCommit,agent,config,
    get origin(){return server.url;},headers:headers('operator'),
    async client(){
      const c=new Client({name:'test-neutral-client',version:'1'},{capabilities:{}});
      await c.connect(new StreamableHTTPClientTransport(new URL(server.url+'/mcp'),{requestInit:{headers:headers('operator')}}));
      return c;
    }};
}

test('Runtime orchestration registration rejects a workflow outside its allowed routes before a task can start',async t=>{
  const f=await setup(t,1,['opencode']);
  assert.equal((await f.activate(false,409)).code,'STAGE_NOT_ADMITTED');
  assert.equal(await f.read('orchestration.budget.inspect'),null);
  assert.ok(!existsSync(join(f.root,'task-trees')));
});

test('Runtime orchestration registration is checked again after restart and grants no run permit',async t=>{
  const f=await setup(t,1,['host-subagent']);
  await f.activate();
  await f.restart();
  const request=await f.envelope('orchestration.task.prepare',{instanceId,taskId:'task'});
  saveResource(f.config,{...f.agent,revision:2});
  assert.equal((await f.post(request,'operator',409)).code,'STAGE_NOT_ADMITTED');
  saveResource(f.config,f.agent);
  const permit=join(f.root,'run-permit-'+hash([workspaceId,projectId,instanceId]).slice(7)+'.json');
  const original=readFileSync(permit);
  rmSync(permit);
  assert.equal((await f.post(request,'operator',409)).code,'BINDING_REQUIRED');
  assert.equal(await f.read('orchestration.budget.inspect'),null);
  assert.ok(!existsSync(join(f.root,'task-trees')));
  writeFileSync(permit,original,{mode:0o600});
  await f.post(request);
  assert.equal((await f.read('orchestration.run.inspect',{instanceId})).run.tasks[0].progress.phase,'OFFERED');
});

async function handBackAndRestore(f,expected,tamper=false){
  const command=action=>f.write('orchestration.run.control',{instanceId,action,reasonDigest:hash(action)});
  const inspect=async()=>(await f.read('orchestration.run.inspect',{instanceId})).run.tasks[0].progress;
  const old=await inspect();
  assert.equal(old.phase,expected);
  const budget=await f.read('orchestration.budget.inspect');
  await command('PAUSE');await command('TAKE_OVER');
  writeFileSync(join(f.repository,'src','file'),'changed');
  f.git('-C',f.repository,'-c','user.name=Local','-c','user.email=test@example.invalid','commit','-am','changed');
  await command('RETURN');
  assert.equal((await inspect()).phase,expected==='VERIFIED'?'PENDING':expected);
  await f.restart(store=>{
    if(!tamper)return;
    const id=store.object(projectId,'orchestration-link',old.attemptId).operationId;
    const workspace=store.object(projectId,'orchestration-tree',id);
    writeFileSync(join(workspace.directory,'src','file'),'changed after verification');
  });
  f.git('-C',f.repository,'checkout','--detach',f.baseCommit);
  if(tamper){
    const request=await f.envelope('orchestration.run.control',{instanceId,action:'RESUME',reasonDigest:hash('resume')});
    assert.equal((await f.post(request,'operator',403)).code,'WORKSPACE_SCOPE');
    assert.equal((await f.read('orchestration.run.inspect',{instanceId})).run.control.state,'PAUSED');
    assert.equal((await inspect()).phase,'PENDING');
    return;
  }
  await command('RESUME');
  assert.deepEqual(await inspect(),old);
  const current=await f.read('orchestration.budget.inspect');
  assert.equal(current.openHolds,budget.openHolds);
  assert.equal(current.settlements,budget.settlements);
  const request=await f.envelope('orchestration.task.prepare',{instanceId,taskId:'task'});
  assert.equal((await f.post(request,'operator',409)).code,'TASK_NOT_READY');
}

test('synthetic host-only service rejects spoofing and replays, requires independent readback after restart',async t=>{
  const f=await setup(t);
  await f.activate();
  const queued=await f.post(await f.envelope('orchestration.task.prepare',{instanceId,taskId:'task'}));
  const offered=queued.result;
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
  const started=await f.post(await f.envelope('orchestration.host.report',{operationId,event}));
  const running=started.result;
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
  await handBackAndRestore(f,'VERIFIED');
  const report=await f.read('orchestration.retrospective.inspect',{instanceId});
  assert.equal(report.attempts.length,1);assert.equal(report.roles[0].costMicros,null);
  const [attempt]=report.attempts;
  assert.deepEqual([attempt.queuedMs,attempt.startMs,attempt.endMs],[queued,started,verified].map(r=>Date.parse(r.at)));
  assert.equal(attempt.waitMs,Date.parse(started.at)-Date.parse(queued.at));
  assert.equal(attempt.workMs,Date.parse(verified.at)-Date.parse(started.at));
  await handBackAndRestore(f,'VERIFIED',true);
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
  const [cancelled]=(await f.read('orchestration.retrospective.inspect',{instanceId})).attempts;
  assert.deepEqual([cancelled.startMs,cancelled.waitMs,cancelled.workMs],[null,null,null]);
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
  const [unobserved]=(await f.read('orchestration.retrospective.inspect',{instanceId})).attempts;
  assert.deepEqual([unobserved.startMs,unobserved.waitMs,unobserved.workMs],[null,null,null]);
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
  await handBackAndRestore(f,'FAILED');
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

test('automatic admission recovers only after validated resume and never repeats an existing host offer',async t=>{
  const f=await setup(t);
  const inspect=()=>f.read('orchestration.run.inspect',{instanceId});
  const control=action=>f.write('orchestration.run.control',{instanceId,action,reasonDigest:hash(action)});
  async function until(check){
    const deadline=Date.now()+9000;
    let state;
    do{
      state=await inspect();
      if(check(state))return state;
      await new Promise(resolve=>setTimeout(resolve,100));
    }while(Date.now()<deadline);
    assert.fail(JSON.stringify(state.status));
  }
  await f.activate(true);
  f.bindings.state.mode='unknown';
  const denied=await until(s=>s.status[0].issue);
  assert.equal(denied.run.tasks[0].progress.phase,'PENDING');
  assert.equal(denied.status[0].operationId,null);
  assert.equal(await f.read('orchestration.budget.inspect'),null);
  await control('PAUSE');
  f.bindings.state.mode='valid';
  await control('RESUME');
  const offered=await until(s=>s.run.tasks[0].progress.phase==='OFFERED');
  const {operationId,issue}=offered.status[0];
  assert.ok(operationId);assert.equal(issue,null);
  await control('PAUSE');
  await control('RESUME');
  await f.restart();
  const recovered=await inspect();
  assert.equal(recovered.status[0].operationId,operationId);
  assert.equal(recovered.run.tasks[0].progress.generation,1);
  assert.equal((await f.read('orchestration.budget.inspect')).openHolds,1);
  assert.equal((await f.read('orchestration.operation.inspect',{operationId})).operation.state,'INTENT');
});

test('HUM-03 handback records affected inputs but cannot authorize a changed checkout',async t=>{
  const f=await setup(t);await f.activate();
  const op='orchestration.run.control';
  const input=action=>({instanceId,action,reasonDigest:hash(action)});
  await f.write(op,input('PAUSE'));
  await f.write(op,input('TAKE_OVER'));
  writeFileSync(join(f.repository,'src','file'),'human edit');
  const denied=async(action,code)=>assert.equal((await f.post(await f.envelope(op,input(action)),'operator',409)).code,code);
  await denied('RETURN','UNPINNED_EDITS');
  f.git('-C',f.repository,'-c','user.name=Local','-c','user.email=test@example.invalid','commit','-am','human');
  const result=await f.write(op,input('RETURN'));
  assert.equal(result.control.state,'PAUSED');
  assert.deepEqual(result.affectedTaskIds,['task']);
  assert.match(result.impactDigest,/^sha256:[0-9a-f]{64}$/);
  await f.restart();
  await denied('RESUME','CODE_CHANGED');
  assert.equal((await f.read('orchestration.run.inspect',{instanceId})).run.control.state,'PAUSED');
  f.git('-C',f.repository,'checkout','--detach',f.baseCommit);
  assert.equal((await f.write(op,input('RESUME'))).control.state,'ACTIVE');
});

test('a delayed duplicate resume cannot erase a new automatic preparation error',{timeout:20000},async t=>{
  const f=await setup(t);await f.activate(true);
  const op='orchestration.run.control';
  const control=action=>({instanceId,action,reasonDigest:hash(action)});
  await f.write(op,control('PAUSE'));
  const request=await f.envelope(op,control('RESUME'));
  let entered,release;
  const waiting=new Promise(resolve=>{entered=resolve;});
  const hold=new Promise(resolve=>{release=resolve;});
  f.bindings.state.during=async()=>{f.bindings.state.during=null;entered();await hold;};
  const delayed=f.post(request);
  let authorized;
  try{
    await waiting;
    authorized=await f.post(request);
    f.bindings.state.mode='unknown';
    const deadline=Date.now()+8000;
    while(!(await f.read('orchestration.run.inspect',{instanceId})).status[0].issue){
      assert.ok(Date.now()<deadline,'expected admission failure');
      await new Promise(resolve=>setTimeout(resolve,100));
    }
  }finally{
    f.bindings.state.mode='valid';release();
  }
  assert.deepEqual(await delayed,authorized);
  const state=await f.read('orchestration.run.inspect',{instanceId});
  assert.equal(state.status[0].issue,'STAGE_NOT_ADMITTED');
  assert.equal(state.status[0].operationId,null);
});

test('revalidating a child after handback rejects changed bytes in a retained parent worktree',async t=>{
  const f=await setup(t);
  f.workflow.roles.unshift({...f.workflow.roles[0],id:'plan',paths:['notes']});
  f.workflow.tasks[0].dependsOn=['parent'];
  f.workflow.tasks.unshift({...f.workflow.tasks[0],id:'parent',roleId:'plan',dependsOn:[]});
  await f.activate();
  async function verify(taskId){
    const offered=await f.write('orchestration.task.prepare',{instanceId,taskId});
    const {operationId,attemptId,offerDigest}=offered;
    const {delegation}=await f.read('orchestration.host.offer',{operationId});
    const binding={hostId:'local',sessionId:'s',agentId:taskId,contextId:taskId,
      scopeDigest:delegation.intent.scopeDigest,supportsDelegation:true};
    f.protect('host-session',operationId,{schema:'runtime-host-session/v1',workspaceId,projectId,operationId,
      principalId:actor.id,principalRevision:1,sessionProofDigest:tokenDigest(f.sessionProof),expiresAt:Date.now()+60000,
      binding,capabilities:{isolatedContext:true,attenuatedPermissions:true}});
    await f.write('orchestration.host.claim',{operationId,intentDigest:offerDigest});
    const {operation}=await f.read('orchestration.operation.inspect',{operationId});
    let workspace;
    await f.restart(store=>{workspace=store.object(projectId,'orchestration-tree',operationId);});
    f.protect('task-proof',operationId,{schema:'runtime-task-proof/v1',workspaceId,projectId,instanceId,
      intentDigest:operation.intentDigest,verifierId:'reviewer',verifierRevision:1,identityDigest:hash('independent-adapter'),
      expiresAt:Date.now()+30000,decision:'ACCEPT',tokens:null,costMicros:null,evidenceDigest:hash('review-'+taskId),
      manifestDigest:inspectTaskWorkspace(workspace).manifestDigest,
      fact:{operationId,attemptId,generation:1,inputDigest:offered.inputDigest,externalId:taskId,state:'SUBMITTED',
        resultDigest:hash(taskId),sourceDigest:hash('readback-'+taskId)}});
    assert.equal((await f.write('orchestration.task.reconcile',{operationId})).state,'VERIFIED');
    return workspace;
  }
  const parent=await verify('parent');await verify('task');
  const control=action=>f.write('orchestration.run.control',{instanceId,action,reasonDigest:hash(action)});
  await control('PAUSE');await control('TAKE_OVER');
  writeFileSync(join(f.repository,'src','file'),'child only');
  f.git('-C',f.repository,'-c','user.name=Local','-c','user.email=test@example.invalid','commit','-am','changed');
  assert.deepEqual((await control('RETURN')).affectedTaskIds,['task']);
  f.git('-C',f.repository,'checkout','--detach',f.baseCommit);
  writeFileSync(join(parent.directory,'src','file'),'unexpected drift');
  const request=await f.envelope('orchestration.run.control',{instanceId,action:'RESUME',reasonDigest:hash('resume')});
  assert.equal((await f.post(request,'operator',403)).code,'WORKSPACE_SCOPE');
  const {run}=await f.read('orchestration.run.inspect',{instanceId});
  assert.equal(run.control.state,'PAUSED');
  assert.deepEqual(run.tasks.map(t=>t.progress.phase),['VERIFIED','PENDING']);
});

async function sharedProfile(t){
  const f=await setup(t,2),{root,workflow}=f;
  const save=(file,payload)=>writeFileSync(join(root,file),JSON.stringify(payload),{mode:0o600});
  const roleIds=['design','review'];
  workflow.roles=roleIds.map(id=>({id,profileId:'shared',route:'opencode',tools:['read'],paths:['src']}));
  workflow.tasks=roleIds.map(roleId=>({id:roleId,roleId,purpose:'design',dependsOn:[],writePaths:[]}));
  for(const scope of ['project','instance','profile','credential'])workflow.budget[scope]={...workflow.budget[scope],concurrency:2};
  const key=randomBytes(32).toString('hex'),endpoint='https://model.example.test/v1',model='example',provider='sample';
  const credential={id:'one',authentication:'apiKey',state:'ACTIVE',revision:1,expiresAt:Date.now()+120000,
    principalId:actor.id,principalRevision:1,projectId,identityId:'unit',provider,endpoint,models:[model],keyDigest:byteDigest(key)};
  mkdirSync(join(root,'model-keys'),{mode:0o700});
  save('model-keys/one.json',{schema:'runtime-model-api-key/v1',grantDigest:hash({workspaceId,credential}),apiKey:key});
  const profile={id:'shared',roleIds,revision:1,projectId,bindingId:'binding',provider,endpoint,protocol:'openai-chat',
    keyRef:'one',model,expectedModel:model,reasoning:['medium'],dataClasses:['source'],maxCostMicros:null,fallback:'disabled'};
  const challenge=randomBytes(16).toString('hex');
  const verification={bindingDigest:hash({workspaceId,credential,profile}),identityId:'unit',
    requestedModel:model,observedModel:model,protocol:profile.protocol,requestId:'probe',
    challenge,verifiedAt:Date.now()-1,expiresAt:Date.now()+120000,
    events:[{type:'start'},{type:'tool-call',callId:'one',tool:'echo',input:challenge},
      {type:'tool-result',callId:'one',outputDigest:hash(challenge)},{type:'complete'}]
      .map((e,sequence)=>({...e,sequence,requestId:'probe'}))};
  save('model-profiles.json',{schema:'runtime-model-profiles/v1',workspaceId,credentials:[credential],profiles:[{...profile,verification}]});
  return {f,root,key,model,roleIds};
}

for(const automatic of [false,true])test('Missing OpenCode blocks only its role before reservation or workspace allocation, automatic='+automatic,async t=>{
  const {f,root}=await sharedProfile(t);
  f.workflow.roles[1]={id:'review',route:'host-subagent',profileId:'local',tools:['read'],paths:['src']};
  if(automatic)rmSync(join(root,'model-profiles.json'));
  await f.activate(automatic);
  const inspect=()=>f.read('orchestration.run.inspect',{instanceId});
  const prepare=taskId=>f.envelope('orchestration.task.prepare',{instanceId,taskId});
  const trees=join(root,'task-trees');
  if(!automatic){
    const request=await prepare('design');
    assert.equal((await f.post(request,'operator',409)).code,'MISSING_OPENCODE');
    assert.equal((await f.read('runtime.status')).revision,request.expectedRevision);
    assert.equal(await f.read('orchestration.budget.inspect'),null);
    assert.ok(!existsSync(trees));
    await f.post(await prepare('review'));
  }
  const deadline=Date.now()+8000;
  let state=await inspect();
  while(automatic&&Date.now()<deadline&&(!state.status[0].issue||!state.status[1].operationId)){
    await new Promise(resolve=>setTimeout(resolve,50));
    state=await inspect();
  }
  if(automatic)assert.equal(state.status[0].issue,'MISSING_OPENCODE');
  assert.equal(state.status[0].operationId,null);
  assert.ok(state.status[1].operationId);
  assert.deepEqual(state.run.tasks.map(task=>task.progress.phase),['PENDING','OFFERED']);
  assert.equal(readdirSync(trees).length,1);
  await f.write('orchestration.run.control',{instanceId,action:'PAUSE',reasonDigest:hash('manual check')});
  assert.equal((await inspect()).run.control.state,'PAUSED');
});

test('OpenCode admission rechecks the binary before dispatch and removes an untouched tree on digest mismatch',async t=>{
  const {f,root}=await sharedProfile(t);
  const path=join(root,'opencode'),version='0.0.1';
  writeFileSync(path,'changed',{mode:0o700});
  const pin={workspaceId,path,version,digest:byteDigest('original'),origin:'npm:opencode-darwin-'+process.arch+'@'+version};
  writeFileSync(join(root,'opencode.json'),JSON.stringify({schema:'runtime-opencode/v1',...pin,qualificationDigest:hash(pin)}),{mode:0o600});
  await f.activate();
  const request=await f.envelope('orchestration.task.prepare',{instanceId,taskId:'design'});
  assert.equal((await f.post(request,'operator',409)).code,'EXECUTOR_CHANGED');
  assert.equal((await f.read('runtime.status')).revision,request.expectedRevision);
  assert.equal(await f.read('orchestration.budget.inspect'),null);
  assert.deepEqual(readdirSync(join(root,'task-trees')),[]);
});

test('shared OpenCode profile retains one budget identity for independent task reservations and bills after restart',async t=>{
  const {f,root,roleIds,model}=await sharedProfile(t);
  const save=(file,payload)=>writeFileSync(join(root,file),JSON.stringify(payload),{mode:0o600});
  // Non-running fixture. Exercise preparation and retained billing inputs only.
  const path=join(root,'opencode'),version='0.0.1',stub='synthetic intent only';
  writeFileSync(path,stub,{mode:0o700});
  const pin={workspaceId,path,version,digest:byteDigest(stub),origin:'npm:opencode-darwin-'+process.arch+'@'+version};
  save('opencode.json',{schema:'runtime-opencode/v1',...pin,qualificationDigest:hash(pin)});
  await f.activate();
  for(const taskId of roleIds)await f.write('orchestration.task.prepare',{instanceId,taskId});
  await f.restart(s=>{
    const rows=readBudgetLedger(workspaceId,projectId,(kind,id)=>s.object(projectId,kind,id)).reservations;
    assert.equal(rows.length,2);
    const bills=rows.map(({request},i)=>{
      const tree=s.object(projectId,'orchestration-tree',request.operationId);
      assert.ok(existsSync(tree.directory));
      assert.equal(existsSync(join(tree.directory,'.git')),false);
      const binding=s.object(projectId,'orchestration-binding',request.operationId),requestId='synthetic-'+i;
      return modelBilling(binding,{...request,requestId},{origin:'model-service',requestId,identityId:'unit',model,tokens:3+i,costMicros:null});
    });
    assert.equal(bills[0].budgetId,bills[1].budgetId);
    assert.ok(rows.every(({request})=>request.budgetId===bills[0].budgetId));
    for(const key of ['requestId','operationId','roleId','attemptId','taskId'])assert.notEqual(bills[0][key],bills[1][key]);
    assert.deepEqual(bills.map(b=>b.costMicros),[null,null]);
  });
});

// node --test-name-pattern=Playwright test/regression/runtime-v011-m12.test.mjs --profile-smoke
// Real isolated browser and HTTP MCP. Only the upstream provider is synthetic.
// This fixture cannot supply acceptance evidence.
if(import.meta.main&&process.argv[2]==='--profile-smoke'){
  const {browserJourney}=await import('./runtime-v011-m11.test.mjs');
  test('Playwright UI-03 confirms one bounded synthetic echo and independently saves the binding',async t=>{
    const {f,key,model}=await sharedProfile(t);
    await f.write('orchestration.workflow.save',{workflow:f.workflow,draftRevision:0});
    const role=f.workflow.roles[0],scope={dataClasses:['source'],reservedCostMicros:null};
    const {bindingDigest}=await f.read('orchestration.profile.inspect',{role,scope});
    const checkId='synthetic',method='PAID_ECHO';
    f.protect('profile-check',checkId,{schema:'runtime-profile-check/v2',workspaceId,projectId,checkId,
      principalId:actor.id,principalRevision:actor.revision,bindingDigest,method,expiresAt:Date.now()+60000,
      maxRequests:1,maxOutputTokens:64,timeoutMs:45000,maxCostMicros:null});
    let calls=0,nonce;
    t.mock.method(https,'request',(url,options,done)=>{
      calls++;
      assert.equal(options.method,'POST');
      assert.ok(options.headers.Authorization==='Bearer '+key);
      const req=new EventEmitter();
      let body='';
      req.write=chunk=>{body+=chunk;return true;};
      req.end=chunk=>{
        if(chunk)req.write(chunk);
        const parsed=JSON.parse(body);
        nonce=parsed.messages[0].content.match(/^Reply with exactly: ([0-9a-f]{32})$/)?.[1];
        assert.ok(nonce&&parsed.model===model&&parsed.max_tokens===64);
        const res=Readable.from([Buffer.from(JSON.stringify({id:'chatcmpl-sample',object:'chat.completion',model,
          choices:[{index:0,finish_reason:'stop',message:{role:'assistant',content:nonce}}],
          usage:{prompt_tokens:12,completion_tokens:23,total_tokens:35}}))]);
        res.statusCode=200;
        res.headers={'content-type':'application/json'};
        done(res);
      };
      return req;
    });
    const result=await browserJourney({origin:f.origin,projectId,serviceId:(await f.read('runtime.status')).serviceId,
      headers:{Authorization:f.headers.authorization},subject:{version:'0.11.0',caseId:'UI-03',instanceId},
      inputs:{roleId:role.id,checkId,scope,bindingDigest,method}});
    const {facts,profileProof,trace}=result;
    assert.equal(calls,1);
    assert.equal(facts.connections,1);
    assert.equal(facts.principalId,actor.id);
    assert.equal(facts.principalRevision,actor.revision);
    assert.equal(facts.method,method);
    assert.equal(facts.initialMethod,'GET_MODEL');
    assert.equal(new Set(Object.values(profileProof.rpc)).size,4);
    assert.deepEqual(trace.events.filter(e=>e.action==='confirm').map(e=>e.operation),[
      'orchestration.profile.test','runtime.receipt.read','runtime.status','orchestration.profile.inspect',
      'orchestration.profile.save','runtime.receipt.read','runtime.status']);
    for(const secret of [key,nonce,'Reply with exactly','chatcmpl-sample'])
      assert.ok(!JSON.stringify(result).includes(secret));
  });
}

test('UI-03 profile metadata requires exact authority and verified identity, replays safely and saves only a scoped reference',async t=>{
  const {f,key,model}=await sharedProfile(t);
  const input={role:f.workflow.roles[0],scope:{dataClasses:['source'],reservedCostMicros:null}};
  const inspect=()=>f.read('orchestration.profile.inspect',input);
  const {bindingDigest}=await inspect();
  const grant=(checkId,overrides={})=>{
    f.protect('profile-check',checkId,{schema:'runtime-profile-check/v1',workspaceId,projectId,checkId,
      principalId:actor.id,principalRevision:1,bindingDigest,method:'GET_MODEL',expiresAt:Date.now()+60000,
      maxRequests:1,maxCostMicros:0,...overrides});
    return {...input,checkId,bindingDigest};
  };
  let calls=0,redirect=false,lost=false;
  t.mock.method(https,'request',(url,options,done)=>{
    calls++;
    assert.equal(url,'https://model.example.test/v1/models/'+model);
    assert.equal(options.method,'GET');
    assert.equal(options.agent,false);
    assert.ok(options.headers.Authorization==='Bearer '+key);
    const req=new EventEmitter();
    req.end=()=>{
      if(lost)return req.emit('error',new Error('lost'));
      const res=Readable.from([Buffer.from(JSON.stringify({id:model}))]);
      res.statusCode=redirect?307:200;
      res.headers={'content-type':'application/json',location:'https://other.invalid'};
      done(res);
    };
    return req;
  });
  const testOp='orchestration.profile.test',saveOp='orchestration.profile.save';
  await f.post(await f.envelope(testOp,grant('foreign',{projectId:'different'})),'operator',403);
  await f.post(await f.envelope(testOp,grant('paid',{maxCostMicros:1})),'operator',403);
  const args=grant('first');
  await f.post(await f.envelope(saveOp,args),'operator',409);
  assert.equal(calls,0);
  const request=await f.envelope(testOp,args);
  const client=await f.client();
  t.after(()=>client.close());
  const call=async(operation,input={},write)=>{
    const response=await client.callTool({name:write?'runtime_write':'runtime_read',arguments:{operation,input,projectId,...write}});
    assert.ok(!response.isError,response.content[0].text);
    assert.ok(!response.content[0].text.includes(key));
    return JSON.parse(response.content[0].text).result;
  };
  const submit=async command=>{
    const {requestId,expectedRevision}=command;
    const preview=await call('runtime.card.preview',command);
    await call('runtime.card.submit',preview,{requestId,expectedRevision});
    return (await call('runtime.receipt.read',{requestId})).result;
  };
  await call('runtime.card.select');
  // A valid free grant never permits a paid test, even with a signed preview.
  const paid=await f.envelope(testOp,{...args,method:'PAID_ECHO'});
  const preview=await call('runtime.card.preview',paid);
  const refusal=await f.post({...paid,operation:'runtime.card.submit',input:preview},'operator',403);
  assert.equal(refusal.code,'PROFILE_GRANT');
  assert.equal(calls,0);
  await submit(request);
  await f.post(request);
  assert.equal((await inspect()).connection.status,'VERIFIED');
  await f.post(await f.envelope(testOp,args),'operator',409);
  assert.equal(calls,1);
  const saved=await submit(await f.envelope(saveOp,args));
  await client.close();
  await f.restart();
  const current=await inspect();
  assert.equal(current.saved.checkDigest,saved.checkDigest);
  assert.ok(!JSON.stringify(current).includes(key));
  assert.equal((await f.read('orchestration.profile.inspect',{...input,role:f.workflow.roles[1]})).saved,null);
  redirect=true;
  const next=grant('second'),retry=await f.envelope(testOp,next);
  await f.post(retry);
  await f.post(retry);
  await f.post(await f.envelope(saveOp,next),'operator',409);
  assert.equal(calls,2);
  assert.equal((await inspect()).connection.status,'REJECTED');
  redirect=false;lost=true;
  const missed=await f.envelope(testOp,grant('third'));
  await f.post(missed,'operator',502);
  await f.restart();
  await f.post(missed);
  const last=(await inspect()).connection;
  assert.equal(last.status,'UNRESOLVED');
  const fresh=grant('fourth');
  await f.post(await f.envelope(testOp,fresh),'operator',409);
  const action='orchestration.profile.reconcile',subject={checkId:'third',bindingDigest};
  await f.post(await f.envelope(action,subject),'reviewer',409);
  t.mock.method(Date,'now',()=>last.deadline+100);
  const proof={schema:'runtime-profile-check-proof/v1',...subject,projectId,workspaceId,reviewerId:'reviewer',
    reviewerRevision:1,observedAt:Date.now(),evidenceDigest:hash('readback'),outcome:'NO_EFFECT',
    permitDigest:last.permitDigest,requestId:last.requestId};
  f.protect('profile-check-proof','third',{...proof,requestId:'wrong'});
  await f.post(await f.envelope(action,subject),'reviewer',409);
  f.protect('profile-check-proof','third',proof);
  await f.post(await f.envelope(action,subject),'reviewer');
  assert.equal((await inspect()).connection.status,'RECONCILED');
  await f.post(await f.envelope(testOp,missed.input),'operator',409);
  assert.equal(calls,3);
  lost=false;
  await f.write(testOp,fresh);
  assert.equal(calls,4);
  assert.equal((await inspect()).connection.status,'VERIFIED');
});

// Exercise the same public CLI in fresh processes. Tests supply only the project contract.
function pipelineFixture(t){
  const dir=realpathSync(mkdtempSync(join(tmpdir(),'runtime-isolated-registration-')));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  const home=join(dir,'ledger'),other=join(dir,'other'),root=join(dir,'project');
  for(const p of [home,other,root,join(root,'source')])mkdirSync(p,{mode:0o700});
  writeFileSync(join(root,'source','input'),'project');
  writeFileSync(join(root,'source','other'),'different');
  writeFileSync(join(root,'adapter.py'),String.raw`
import hashlib,json,sys
from pathlib import Path
q=json.load(sys.stdin)
r={k:q[k] for k in ('projectId','runId','operationId','action')}
r.update(schema='project-pipeline-response/v1',status='PASS')
a=q['action']
if a=='describe':
    v=dict(capabilities='describe validate plan execute verify readback cleanup status reconcile'.split())
elif a=='validate':
    v=dict(sourceCommit=q['sourceCommit'],valid=True,inputs={'input':hashlib.sha256(b'project').hexdigest()})
elif a=='plan':
    v=dict(jobs=[dict(id=j,action=j) for j in ('execute','verify','readback','cleanup')],rationale='recover an interrupted qualification')
elif a=='execute':
    if q['runId']=='pending':
        sys.exit(3)
    r.update(status='FAIL')
    v=dict(cleanupRequired=q['runId']=='owned')
elif a=='cleanup':
    path=Path('work')/(q['runId']+'-cleanup')
    with path.open('x') as f:
        f.write('clean')
    v=dict(summary='project confirmed cleanup',clean=True,evidenceSha256=hashlib.sha256(path.read_bytes()).hexdigest())
else:
    raise ValueError(a)
print(json.dumps(dict(r,result=v)))
`);
  const entry=join(import.meta.dirname,'../../tools/release/controller/project.py');
  const scope=['--root',root,'--source','a'.repeat(40)];
  function call(op,args=[],ok=true,state=home,interruption=false){
    const interrupt=String.raw`
import os,sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]).parent))
sys.argv=sys.argv[1:]
import project,project_store
original=project_store.write
def interrupt(path,*a,**kw):
    original(path,*a,**kw)
    if path.suffix=='.grant':
        os._exit(91)
project_store.write=interrupt
sys.exit(project.cli())
`;
    const child=spawnSync('/usr/bin/python3',['-IB',...(interruption?['-c',interrupt]:[]),entry,op,
      '--home',state,'--project','example',...args],{encoding:'utf8',timeout:30000});
    assert.ifError(child.error);
    if(interruption){assert.equal(child.status,91,child.stderr);return;}
    const row=JSON.parse(child.stdout);
    assert.equal(child.status,ok?0:1,JSON.stringify(row));
    assert.equal(row.releaseAuthorized,false);
    return row;
  }
  call('init',[...scope,'--input','input']);
  return {call,scope,root,home,other,run:name=>['--grant',join(home,'example.grant'),'--run',name]};
}

test('M12 project onboarding rejects changed explicit inputs on first registration and replay',t=>{
  const {call,scope,home}=pipelineFixture(t);
  assert.equal(call('register',[...scope,'--input','other'],false).reason,'BINDING_DRIFT');
  assert.equal(existsSync(join(home,'example.grant')),false);
  call('register',[...scope,'--input','input']);
  for(const name of ['other','../adapter.py'])call('register',[...scope,'--input',name],false);
  assert.equal(call('register',scope).state,'UNCHANGED');
});
test('M12 one root retains its journal across unconfirmed operations and revocation',t=>{
  const {call,scope,other,run}=pipelineFixture(t);
  call('register',scope);
  const initial=call('start',run('pending'),false);
  assert.equal(initial.state,'UNKNOWN');
  assert.equal(call('register',scope,false,other).reason,'ROOT_ALREADY_BOUND');
  assert.equal(call('resume',run('pending'),false).operationId,initial.operationId);
  call('revoke');
  assert.equal(call('register',scope,false,other).reason,'ROOT_ALREADY_BOUND');
  assert.equal(existsSync(join(other,'example.grant')),false);
});
test('M12 interrupted registration recovers only its original grant and never adopts replacement bytes',t=>{
  for(const replace of [false,true]){
    const {call,scope,home,other}=pipelineFixture(t);
    call('register',scope,false,home,true);
    const path=join(home,'example.grant'),bytes=replace?randomBytes(32):readFileSync(path);
    if(replace)writeFileSync(path,bytes);
    call('register',scope,false,other);
    const row=call('register',scope,!replace);
    assert.equal(replace?row.reason:row.state,replace?'GRANT_REJECTED':'REGISTERED');
    assert.deepEqual(readFileSync(path),bytes);
    if(!replace)assert.equal(call('register',scope).state,'UNCHANGED');
  }
});
test('M12 confirmed failure permits only explicitly requested cleanup and cannot turn into success',t=>{
  const {call,scope,root,run}=pipelineFixture(t);
  call('register',scope);
  for(const name of ['owned','unrequested']){
    const auth=run(name);
    assert.equal(call('start',auth,false).state,'FAIL');
    assert.equal(existsSync(join(root,'work',name+'-cleanup')),false);
    assert.equal(call('resume',auth,false).state,'FAIL');
    assert.equal(call('resume',auth,false).state,'FAIL');
    assert.equal(existsSync(join(root,'work',name+'-cleanup')),name==='owned');
    const jobs=call('evidence',auth,false).events.filter(e=>e.dispatch).map(e=>e.dispatch.action);
    assert.deepEqual(jobs,name==='owned'?['execute','cleanup']:['execute']);
  }
});

test('M12 isolates versioned Xcode to the current Python framework and its matching executable',()=>{
  const controller=join(import.meta.dirname,'../../tools/release/controller');
  execFileSync('/usr/bin/python3',['-IB','-c',String.raw`
import sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from project_protocol import xcode_python_framework
for version in ('16.4','26.1.1'):
    p=Path('/Applications/Xcode_'+version+'.app/Contents/Developer/Library/Frameworks/Python3.framework/Versions/3.9')
    assert xcode_python_framework(p,p/'bin/python3')==p
    assert xcode_python_framework(p,p/'bin/python3.9')==p
    for other in [p.parent,p/'lib',Path('/Users/test')/p.relative_to('/'),Path('/Applications/Other.app/Contents/Developer/Library/Frameworks/Python3.framework/Versions/3.9')]:
        assert xcode_python_framework(other,other/'bin/python3') is None
    for binary in [p/'bin/other',p/'lib/python3',p.parent/'3.10/bin/python3',Path('/usr/bin/python3')]:
        assert xcode_python_framework(p,binary) is None
`,controller]);
});

test('RET-01 selects only the first accepted start in the original project, instance and attempt',t=>{
  const root=realpathSync(mkdtempSync(join(tmpdir(),'runtime-timing-')));
  const store=new RuntimeStore(root,workspaceId);
  t.after(()=>{store.close();rmSync(root,{recursive:true,force:true});});
  const operationId='work',attemptId='attempt',who={...actor,projects:[projectId,'other']};
  function append(type,extra={},project=projectId){
    const data={operationId,instanceId,...extra};
    const revision=store.revision(project);
    return store.mutate(who,{projectId:project,operation:type,input:data,requestId:'audit-'+revision,
      permission:'execution.request',expectedRevision:revision},()=>({objects:[],value:data,event:{type,data}}));
  }
  const queue=append('task-prepared',{attemptId,route:'opencode'});
  append('worker-claimed',{attemptId});
  append('worker-observed',{state:'RUNNING',auditOnly:true});
  append('worker-observed',{state:'RUNNING',auditOnly:false,instanceId:'other'});
  append('worker-observed',{state:'RUNNING',auditOnly:false},'other');
  append('host-observed',{state:'RUNNING'});
  const inspect=()=>store.taskTimings(actor,projectId,instanceId).get(operationId);
  assert.equal(inspect().startMs,null);
  assert.throws(()=>store.taskTimings(actor,'other',instanceId),e=>e.code==='FORBIDDEN');
  const started=append('worker-observed',{state:'RUNNING',auditOnly:false});
  assert.equal(inspect().startMs,Date.parse(started.at));
  append('worker-observed',{state:'RUNNING',auditOnly:false});
  const finished=append('task-reconciled',{state:'VERIFIED'});
  assert.deepEqual(inspect(),{attemptId,route:'opencode',queuedMs:Date.parse(queue.at),
    startMs:Date.parse(started.at),endMs:Date.parse(finished.at)});
});

test('Memory resumes an unsettled host observation through CLI and MCP without replaying the offer',async t=>{
  const f=await setup(t);
  await f.activate();
  const {operationId}=await f.write('orchestration.task.prepare',{instanceId,taskId:'task'});
  const request=await f.envelope('orchestration.retrospective.create',{instanceId});
  const original=await f.post(request);
  const {report}=original.result;
  assert.deepEqual(report.blocked,['task']);
  assert.equal(report.observations[0].operationId,operationId);
  assert.equal(report.diagnosis,'AWAITING_HOST');
  assert.equal(report.attempts,0);
  assert.equal(report.tokens,null);
  assert.equal(report.workMs,null);
  await f.restart();
  assert.deepEqual(await f.post(request),original);
  const c=await f.client();
  try{
    const query={projectId,operation:'orchestration.memory.search',input:{reportId:report.id}};
    const reply=await c.callTool({name:'runtime_read',arguments:query});
    assert.ok(!reply.isError,reply.content[0].text);
    const page=JSON.parse(reply.content[0].text).result;
    assert.equal(page.records.length,1);
    assert.equal(page.records[0].receiptDigest,hash(original));
    assert.equal(page.records[0].instanceId,instanceId);
    const {promisify}=await import('node:util'),{execFile}=await import('node:child_process');
    const ref=join(f.root,'test-client.json'),body=join(f.root,'test-request.json');
    writeFileSync(ref,JSON.stringify({schema:'runtime-client-credential/v1',workspaceId,projectId,
      principalId:actor.id,token:f.headers.authorization.slice(7)}),{mode:0o600});
    writeFileSync(body,JSON.stringify(query),{mode:0o600});
    const {stdout}=await promisify(execFile)(process.execPath,[fileURLToPath(new URL('../../dist/server/cli.js',import.meta.url)),
      'request','--url',f.origin,'--project',projectId,'--token-ref',ref,'--request-ref',body],{timeout:15000});
    assert.deepEqual(JSON.parse(stdout).result.records,page.records);
    assert.deepEqual(await f.read('orchestration.memory.read',{id:page.records[0].id}),page.records[0]);
    assert.equal((await f.read('orchestration.run.inspect',{instanceId})).status[0].operationId,operationId);
    assert.equal((await f.read('runtime.status')).revision,original.revision);
  }finally{await c.close();}
});

test('A change of acceptance is advisory only, independent rejection is revision-bound across restart',async t=>{
  const f=await setup(t);
  await f.activate();
  const {reportId}=await f.write('orchestration.retrospective.create',{instanceId});
  const action='CHANGE_ACCEPTANCE';
  const preview=await f.read('orchestration.adjustment.preview',{instanceId,action});
  assert.equal(preview.applicable,false);
  assert.equal(preview.dispatches,0);
  const {proposalId,digest}=await f.write('orchestration.adjustment.propose',{instanceId,reportId,action});
  const input={instanceId,proposalId,expectedDigest:digest,decision:'APPROVE'};
  const approval=await f.envelope('orchestration.adjustment.decide',input);
  await f.post(approval,'operator',403);
  assert.equal((await f.post(approval,'reviewer',403)).code,'ADJUSTMENT_SCOPE');
  const denied=await f.envelope(approval.operation,{...input,decision:'REJECT'});
  await f.post({...denied,input:{...denied.input,expectedDigest:hash('other')}},'reviewer',409);
  const [a,b]=await Promise.all([f.post(denied,'reviewer'),f.post(denied,'reviewer')]);
  assert.deepEqual(a,b);
  assert.equal(a.result.state,'REJECTED');
  assert.equal((await f.post(approval,'reviewer',409)).code,'REVISION_CONFLICT');
  await f.restart();
  const view=await f.read('orchestration.adjustment.preview',{instanceId,proposalId});
  assert.equal(view.status,'REJECTED');
  assert.equal(view.digest,a.result.digest);
  assert.deepEqual(await f.post(denied,'reviewer'),a);
  assert.equal(await f.read('orchestration.budget.inspect'),null);
  assert.deepEqual((await f.read('orchestration.lesson.search')).lessons,[]);
  assert.deepEqual((await f.read('orchestration.retrospective.read',{instanceId})).adjustment,a.result.adjustment);
});

test('Memory rejects stale proposal inputs and client-supplied execution facts without issuing a second task',async t=>{
  const f=await setup(t);
  await f.activate();
  const {reportId}=await f.write('orchestration.retrospective.create',{instanceId});
  const {operationId}=await f.write('orchestration.task.prepare',{instanceId,taskId:'task'});
  const request=await f.envelope('orchestration.adjustment.propose',{instanceId,reportId});
  assert.equal((await f.post(request,'operator',409)).code,'STALE_ADJUSTMENT');
  await f.post({...request,input:{...request.input,automatic:true}},'operator',400);
  assert.equal((await f.read('orchestration.run.inspect',{instanceId})).status[0].operationId,operationId);
  assert.equal((await f.read('runtime.status')).revision,request.expectedRevision);
});

test('RET-06 observations survive idle polling and restart with one trigger and no external dispatch',{timeout:20000},async t=>{
  const f=await setup(t);
  writeFileSync(join(f.root,'improvement-'+projectId+'.json'),JSON.stringify({
    schema:'runtime-improvement/v1',workspaceId,projectId,automatic:false,expiresAt:Date.now()+60000,
    repeat:3,stallMs:1,cooldownMs:50,maxReplans:1}),{mode:0o600});
  await f.activate(false);
  let report;
  for(let i=0;!report&&i<80;i++){
    await new Promise(resolve=>setTimeout(resolve,100));
    ({report}=await f.read('orchestration.retrospective.read',{instanceId}));
  }
  assert.equal(report.diagnosis,'NO_PROGRESS');
  assert.equal(report.attempts,0);
  assert.deepEqual(report.unknown,[]);
  await f.restart();
  await new Promise(resolve=>setTimeout(resolve,1800));
  const page=await f.read('orchestration.memory.search',{type:'retrospective-created'});
  assert.equal(page.records.length,1);
  assert.equal(page.records[0].reportId,report.id);
  assert.equal(await f.read('orchestration.budget.inspect'),null);
  assert.equal((await f.read('orchestration.run.inspect',{instanceId})).run.tasks[0].progress.phase,'PENDING');
  assert.equal((await f.read('orchestration.retrospective.read',{instanceId})).adjustment,null);
});

test('RET-07 CI classification requires an observed cause, unknown external effects force readback',async()=>{
  const {ciDiagnosis}=await import('../../dist/orchestration/monitor.js');
  assert.equal(ciDiagnosis('FAILED','RUNNER_CAPACITY_CANCELLED',0),'ENVIRONMENT');
  assert.equal(ciDiagnosis('FAILED','COMPILATION_FAILED',1),'PRODUCT');
  assert.equal(ciDiagnosis('UNKNOWN','COMPILATION_FAILED',1),'RECONCILE');
  assert.equal(ciDiagnosis('FAILED','CANCELLED',0),'UNCLASSIFIED');
  assert.equal(ciDiagnosis('FAILED','COMPILATION_FAILED',0),'UNCLASSIFIED');
  assert.equal(ciDiagnosis('CI_RUNNING',null,0),null);
});
