// Synthetic provider only. Real loopback dispatcher, signed cards, protected
// grants, service ledger and restarts. Does not claim live acceptance.
import test from 'node:test';
import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { EventEmitter } from 'node:events';
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import https from 'node:https';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { Readable } from 'node:stream';
import { byteDigest, valueDigest } from '../../dist/lifecycle/base.js';
import { startRuntimeServer } from '../../dist/server/http.js';
import { initializeCredentials, tokenDigest } from '../../dist/server/security.js';
import { RuntimeStore } from '../../dist/server/store.js';

const workspaceId='unit',projectId='alpha',principalId='operator',principalRevision=1;
const profileTest='orchestration.profile.test',save='orchestration.profile.save',reconcile='orchestration.profile.reconcile';
const model='alias',observedModel='pinned',provider='registered',endpoint='https://model.example.test/v1';
const role={id:'design',route:'opencode',profileId:'shared',tools:['read'],paths:['src']};
const scope={dataClasses:['synthetic'],reservedCostMicros:null};
const method='PAID_ECHO',limits={maxRequests:1,maxOutputTokens:64,timeoutMs:45000,maxCostMicros:null};
const opaque=()=>randomBytes(32).toString('hex');

const standard={model,observedModel,provider,endpoint};
const coding={provider:'zhipu',model:'glm-4.7',observedModel:'glm-4.7',
  endpoint:'https://open.bigmodel.cn/api/coding/paas/v4'};

async function fixture(t,{model,observedModel,provider,endpoint}=standard) {
  const root=realpathSync(mkdtempSync(join(tmpdir(),'runtime-check-')));
  let server,seq=0;
  t.after(async()=>{await server?.close();rmSync(root,{recursive:true,force:true});});
  const tokens={operator:opaque(),reviewer:opaque()};
  initializeCredentials(root,workspaceId,Object.entries(tokens).map(([id,token])=>({
    id,projects:[projectId,'other'],revision:1,expiresAt:'2099-01-01T00:00:00Z',tokenDigest:tokenDigest(token),
    permissions:id===principalId?['read','execution.request','draft.write']:['read','execution.request','decision.record'],
  })));
  const file=(name,data)=>writeFileSync(join(root,name),JSON.stringify(data),{mode:0o600});
  mkdirSync(join(root,'model-keys'),{mode:0o700});
  const key=opaque(),expiresAt=Date.now()+300000;
  const credential={id:'first',authentication:'apiKey',state:'ACTIVE',revision:1,expiresAt,principalId,principalRevision,
    projectId,identityId:'fixture',provider,endpoint,models:[...new Set([model,observedModel])],keyDigest:byteDigest(key)};
  const profile={id:role.profileId,roleIds:[role.id],revision:1,projectId,bindingId:'binding',provider,endpoint,protocol:'openai-chat',
    keyRef:credential.id,model,expectedModel:observedModel,reasoning:['medium'],dataClasses:['synthetic','source'],
    maxCostMicros:null,fallback:'disabled'};
  const challenge=opaque(),verifiedAt=Date.now()-100;
  const install=(c=credential,p=profile,secret=key,retained=[],override={})=>{
    file('model-keys/'+c.id+'.json',{schema:'runtime-model-api-key/v1',grantDigest:valueDigest({workspaceId,credential:c}),apiKey:secret});
    const verification={bindingDigest:valueDigest({workspaceId,credential:c,profile:p}),identityId:c.identityId,
      requestedModel:model,observedModel,protocol:p.protocol,requestId:'probe',challenge,verifiedAt,expiresAt,
      events:[{type:'start'},{type:'tool-call',callId:'one',tool:'echo',input:challenge},
        {type:'tool-result',callId:'one',outputDigest:valueDigest(challenge)},{type:'complete'}]
        .map((event,sequence)=>({...event,sequence,requestId:'probe'})),...override};
    file('model-profiles.json',{schema:'runtime-model-profiles/v1',workspaceId,credentials:[...retained,c],profiles:[{...p,verification}]});
  };
  install();
  const calls=[],forbidden=[key,challenge,...Object.values(tokens)];
  const mock={http:200,amend:()=>{},onSend:()=>{},contentType:'application/json'};
  t.mock.method(https,'request',(url,options,done)=>{
    // Read through a separate connection at request creation, before req.end
    // supplies any bytes. Uncommitted intent must not count as authorization.
    let committed;
    if(mock.checkId){
      const db=new DatabaseSync(join(root,'service.sqlite'),{readOnly:true});
      try{
        const row=db.prepare('SELECT data FROM objects WHERE project_id=? AND kind=? AND id=?')
          .get(projectId,'orchestration-profile-ledger',mock.checkId);
        committed=row&&JSON.parse(row.data);
      }finally{db.close();}
    }
    const req=new EventEmitter();
    req.end=body=>{
      const call={url,method:options.method,agent:options.agent,signal:options.signal,committed,
        noBody:body===undefined,contentLength:options.headers['Content-Length'],
        authenticated:options.headers.Authorization==='Bearer '+key,tls:options.rejectUnauthorized};
      calls.push(call);
      const nonce=body?JSON.parse(body).messages[0].content.slice('Reply with exactly: '.length):null;
      if(nonce)forbidden.push(nonce);
      const response=nonce?{id:'chatcmpl-'+calls.length,object:'chat.completion',model:observedModel,
        choices:[{index:0,finish_reason:'stop',message:{role:'assistant',content:nonce}}],
        usage:{prompt_tokens:15,completion_tokens:18,total_tokens:33}}:{id:observedModel};
      mock.amend(response);
      if(nonce){
        const plain={model,messages:[{role:'user',content:'Reply with exactly: '+nonce}],max_tokens:64,stream:false};
        const validChallenge=/^[a-f0-9]{32}$/.test(nonce);
        Object.assign(call,{challengeDigest:byteDigest(nonce),requestDigest:byteDigest(body),
          length:Buffer.byteLength(body),valid:validChallenge&&body===JSON.stringify(plain),
          disabled:validChallenge&&body===JSON.stringify({...plain,thinking:{type:'disabled'}})});
      }
      const bytes=Buffer.from(JSON.stringify(response));
      call.responseDigest=byteDigest(bytes);
      const finish=()=>{
        if(mock.lost)return req.emit('error',new Error(key));
        const res=Readable.from([bytes]);
        res.statusCode=mock.http;
        res.headers={'content-type':mock.contentType,location:'https://other.invalid'};
        done(res);
      };
      mock.onSend();
      if(mock.hold)mock.hold(finish);else finish();
    };
    return req;
  });
  const safe=raw=>assert.ok(!forbidden.some(s=>raw.includes(s)),'authentication or synthetic message leaked');
  const post=async (envelope,status=200,who=principalId,project=projectId)=>{
    const response=await fetch(server.url+'/api/v1/request',{method:'POST',headers:{
      authorization:'Bearer '+tokens[who],'content-type':'application/json'},body:JSON.stringify({projectId:project,...envelope})});
    const raw=await response.text();
    safe(raw);
    const {result,error}=JSON.parse(raw);
    assert.equal(response.status,status,error?.code);
    return error??result;
  };
  const read=(operation,input={})=>post({operation,input});
  const restart=async check=>{
    if(server){
      await server.close();server=null;
      safe(readFileSync(join(root,'service.sqlite')).toString('utf8'));
      const store=new RuntimeStore(root,workspaceId);
      try{check?.(store);}finally{store.close();}
    }
    server=await startRuntimeServer({stateRoot:root,workspaceId});
    await read('runtime.card.select');
  };
  await restart();
  const inspect=(subject={role,scope})=>read('orchestration.profile.inspect',subject);
  const {bindingDigest}=await inspect();
  const protect=(category,checkId,data)=>file(category+'-'+valueDigest([workspaceId,projectId,checkId]).slice(7)+'.json',data);
  const issue=(checkId,changes={},paid=true)=>{
    const grant={schema:paid?'runtime-profile-check/v2':'runtime-profile-check/v1',workspaceId,projectId,
      principalId,principalRevision,checkId,bindingDigest,expiresAt,
      ...(paid?{method,...limits}:{method:'GET_MODEL',maxRequests:1,maxCostMicros:0}),...changes};
    protect('profile-check',checkId,grant);
    return {grant,args:{role,scope,checkId,bindingDigest:grant.bindingDigest,...(paid?{method}:{})}};
  };
  const envelope=async(operation,input)=>({operation,input,requestId:'req-'+(++seq),expectedRevision:(await read('runtime.status')).revision});
  const preview=async command=>({operation:'runtime.card.submit',input:await read('runtime.card.preview',command),
    requestId:command.requestId,expectedRevision:command.expectedRevision});
  const submit=async(operation,input,status)=>post(await preview(await envelope(operation,input)),status);
  return {post,read,restart,inspect,issue,protect,envelope,preview,submit,bindingDigest,calls,mock,profile,credential,install,key};
}

test('paid echo requires a signed card, explicit mode and exact independent authority before spending',async t=>{
  const f=await fixture(t);
  const {args}=f.issue('check');
  assert.equal((await f.post(await f.envelope(profileTest,args),403)).code,'CARD_REQUIRED');
  const {method:unused,...legacy}=args;
  await f.post(await f.envelope(profileTest,legacy),403);
  await f.post(await f.envelope(profileTest,{...legacy,method:'GET_MODEL'}),403);
  const card=await f.preview(await f.envelope(profileTest,args));
  card.input.card.input.method='GET_MODEL';
  assert.equal((await f.post(card,403)).code,'CARD_SCOPE');
  for(const change of [{projectId:'other'},{workspaceId:'other'},{principalId:'reviewer'},{principalRevision:2},
    {bindingDigest:valueDigest('foreign')},{checkId:'other'},{schema:'runtime-profile-check/v1'},
    {method:'GET_MODEL'},{maxRequests:2},{maxOutputTokens:65},{timeoutMs:45001},{maxCostMicros:0},{expiresAt:1}]){
    f.issue('check',change);
    assert.equal((await f.submit(profileTest,args,403)).code,'PROFILE_GRANT');
  }
  f.issue('check',{},false);
  await f.submit(profileTest,args,403);
  for(const extra of [{endpoint},{messages:[]},{tools:[]},{key:'x'},{stream:true},{scope:{...scope,options:{}}}]){
    await f.post({operation:'runtime.card.preview',input:await f.envelope(profileTest,{...args,...extra})},400);
  }
  f.issue('check');
  await f.submit(save,args,409);
  const capped={role,scope:{...scope,reservedCostMicros:10}};
  for(const maxCostMicros of [null,10]){
    f.install(undefined,{...f.profile,maxCostMicros});
    const {bindingDigest}=await f.inspect(capped);
    const {args}=f.issue('cap',{bindingDigest});
    assert.equal((await f.submit(profileTest,{...args,...capped},409)).code,'MODEL_BUDGET');
  }
  f.install(undefined,{...f.profile,protocol:'openai-responses'});
  const unsupported=f.issue('protocol',{bindingDigest:(await f.inspect()).bindingDigest});
  await f.submit(profileTest,unsupported.args,409);
  f.install(undefined,undefined,undefined,[],{events:[]});
  await f.submit(profileTest,args,409);
  assert.equal(f.calls.length,0);
  assert.equal((await f.read('runtime.status')).revision,0);
});

test('one random POST commits a durable isolated ledger, independently readable receipts and a separate verified save',async t=>{
  const f=await fixture(t),{grant,args}=f.issue('success');
  const original=await f.envelope(profileTest,args),card=await f.preview(original);
  let complete,started;
  const pending=new Promise(resolve=>{started=resolve;});
  f.mock.hold=resume=>{complete=resume;started();};
  const submit=f.post(card);
  await Promise.race([pending,submit]);
  const {connection:reserved,profileLedger:initial}=await f.inspect();
  assert.equal(reserved.status,'UNRESOLVED');
  assert.equal(reserved.ledgerDigest,valueDigest(initial));
  assert.equal(reserved.permitDigest,valueDigest(grant));
  assert.equal(reserved.receiptId,null);
  assert.ok(reserved.deadline<=Date.now()+45000);
  assert.equal((await f.post(original)).result.ledgerDigest,reserved.ledgerDigest);
  await f.post(card,409);
  await f.submit(profileTest,f.issue('duplicate').args,409);
  await f.submit(save,args,409);
  complete();
  const receipt=await submit;
  assert.deepEqual(receipt.result,{...reserved,releaseAuthorized:false});
  assert.equal(f.calls.length,1);
  const [call]=f.calls;
  assert.equal(call.url,endpoint+'/chat/completions');
  assert.equal(call.method,'POST');
  assert.equal(call.agent,false);
  assert.ok(call.authenticated&&call.tls&&call.valid&&call.signal instanceof AbortSignal);
  const {connection,profileLedger,saved,model:requested}=await f.inspect();
  assert.equal(requested,model);
  assert.equal(saved,null);
  const expected={...initial,status:'VERIFIED',checkedAt:connection.checkedAt,http:200,providerRequestDigest:byteDigest('chatcmpl-1'),
    responseDigest:call.responseDigest,observedModel,inputTokens:15,outputTokens:18,tokens:33,costMicros:null};
  assert.equal(initial.requestDigest,call.requestDigest);
  assert.equal(initial.challengeDigest,call.challengeDigest);
  assert.deepEqual(profileLedger,expected);
  assert.deepEqual(connection,{...expected,roleId:role.id,profileId:role.profileId,expiresAt:grant.expiresAt,
    receiptId:connection.receiptId,ledgerDigest:valueDigest(expected)});
  const observed=await f.read('runtime.receipt.read',{requestId:connection.receiptId});
  assert.equal(observed.operation,'profile-check-result');
  assert.deepEqual(observed.result,{...connection,releaseAuthorized:false});
  await f.post(await f.envelope(save,args),403);
  const savedReceipt=await f.submit(save,args);
  assert.equal(savedReceipt.result.checkDigest,valueDigest(connection));
  assert.equal(savedReceipt.result.ledgerDigest,connection.ledgerDigest);
  await f.restart(store=>assert.deepEqual(store.object(projectId,'orchestration-profile-ledger',args.checkId),expected));
  assert.equal((await f.inspect()).saved.checkDigest,savedReceipt.result.checkDigest);
  assert.deepEqual(await f.post(original),receipt);
  await f.submit(profileTest,args,409);
  const free=f.issue(args.checkId,{},false).args;
  await f.post(await f.envelope(profileTest,free),409);
  await f.post(await f.envelope(save,free),409);
  assert.equal(await f.read('orchestration.budget.inspect'),null);
  assert.equal(f.calls.length,1);
});

test('a verified check cannot save after grant replacement, expiry, revocation, key alias or binding drift',async t=>{
  const f=await fixture(t),{args,grant}=f.issue('replace');
  await f.submit(profileTest,args);
  f.issue(args.checkId,{expiresAt:grant.expiresAt+1});
  await f.submit(save,args,409);
  f.issue(args.checkId,{expiresAt:1});
  await f.submit(save,args,403);
  f.issue(args.checkId);
  const revoked={...f.credential,state:'REVOKED'};
  f.install(revoked);
  await f.restart();
  const command={operation:'orchestration.profile.inspect',input:{role,scope}};
  assert.equal((await f.post(command,403)).code,'MODEL_CREDENTIAL');
  await f.submit(save,args,403);
  await f.submit(profileTest,f.issue('revoked').args,403);
  const next={...f.credential,id:'second',identityId:'replacement'};
  const changed={...f.profile,keyRef:next.id,revision:2};
  f.install(next,changed,f.key,[revoked]);
  assert.equal((await f.post(command,409)).code,'MODEL_CONFLICT');
  const fresh=opaque();
  f.install({...next,keyDigest:byteDigest(fresh)},changed,fresh,[revoked]);
  const current=await f.inspect();
  assert.notEqual(current.bindingDigest,args.bindingDigest);
  assert.equal(current.saved,null);
  await f.post(command,403,'reviewer');
  await f.post(command,403,principalId,'other');
  await f.submit(save,args,409);
  await f.submit(profileTest,args,409);
  assert.equal(f.calls.length,1);
});

test('no redirect, tool, mismatched model, replayed id or inaccurate usage may establish paid success',async t=>{
  const f=await fixture(t);
  await f.submit(profileTest,f.issue('first').args);
  const denied=[
    [307],[401],[429],[200,r=>{r.model=model;}],
    [200,r=>{r.choices[0].finish_reason='length';}],
    [200,r=>{r.choices[0].message.content='different';}],
    [200,r=>{r.choices[0].message.tool_calls=[{}];}],
    [200,r=>{r.choices[0].message.function_call={};}],
    [200,r=>{r.choices.push(r.choices[0]);}],
    [200,r=>{r.usage={prompt_tokens:1,completion_tokens:65,total_tokens:66};}],
    [200,r=>{r.usage.total_tokens=0;}],
    [200,r=>{r.id='chatcmpl-1';}],
    [200,r=>{r.usage.completion_tokens='18';}],
    [200,r=>{r.id=f.key;}],
    [200,r=>{delete r.usage;}],
    [200,r=>{delete r.id;}],
  ];
  for(const [index,[http,amend=()=>{}]] of denied.entries()){
    f.mock.http=http;f.mock.amend=amend;
    const {args}=f.issue('bad-'+index);
    const original=await f.envelope(profileTest,args);
    await f.post(await f.preview(original));
    await f.post(original);
    const {connection}=await f.inspect();
    assert.notEqual(connection.status,'VERIFIED');
    assert.equal(connection.costMicros,null);
    assert.equal(connection.checkId,args.checkId);
    if(index===5)assert.equal(connection.tokens,33);
    if(index===14){
      assert.equal(connection.status,'UNRESOLVED');
      assert.equal(connection.providerRequestDigest,byteDigest('chatcmpl-'+f.calls.length));
      assert.equal(connection.responseDigest,f.calls.at(-1).responseDigest);
    }
    await f.submit(save,args,409);
    assert.equal(f.calls.length,index+2);
    assert.ok(f.calls.every(c=>c.method==='POST'));
    assert.equal(new Set(f.calls.map(c=>c.challengeDigest)).size,f.calls.length);
    if(connection.status==='UNRESOLVED')await closeUnknown(t,f,connection);
  }
});

async function closeUnknown(t,f,c) {
  const now=Date.now;
  const clock=t.mock.method(Date,'now',()=>Math.max(now(),c.deadline+1));
  try{
    const subject={checkId:c.checkId,bindingDigest:c.bindingDigest};
    const command=await f.envelope(reconcile,subject);
    const proof={schema:'runtime-profile-check-proof/v2',workspaceId,projectId,...subject,
      reviewerId:'reviewer',reviewerRevision:1,observedAt:Date.now(),evidenceDigest:valueDigest('independent'),
      permitDigest:c.permitDigest,requestId:c.requestId,method,ledgerDigest:c.ledgerDigest,requestDigest:c.requestDigest,
      outcome:'BILLED',providerRequestDigest:c.providerRequestDigest??valueDigest(c.checkId),
      inputTokens:c.inputTokens??15,outputTokens:c.outputTokens??18,tokens:c.tokens??33,costMicros:null};
    f.protect('profile-check-proof',c.checkId,{...proof,ledgerDigest:valueDigest('foreign')});
    await f.post(command,409,'reviewer');
    if(c.checkId==='bad-11'){
      f.protect('profile-check-proof',c.checkId,{...proof,providerRequestDigest:byteDigest('chatcmpl-1')});
      await f.post(command,409,'reviewer');
    }
    f.protect('profile-check-proof',c.checkId,proof);
    const receipt=await f.post(command,200,'reviewer');
    assert.equal(receipt.result.status,'RECONCILED');
    const {connection,profileLedger}=await f.inspect();
    assert.equal(connection.ledgerDigest,valueDigest(profileLedger));
    assert.equal(profileLedger.status,'RECONCILED');
    assert.equal(profileLedger.tokens,proof.tokens);
  }finally{clock.mock.restore();}
}

test('lost paid response survives restart; only an independent matching v2 reconciliation closes its slot',async t=>{
  const f=await fixture(t),{args}=f.issue('unknown');
  f.mock.lost=true;
  const original=await f.envelope(profileTest,args);
  await f.post(await f.preview(original),502);
  await f.restart();
  const {connection,profileLedger}=await f.inspect();
  assert.equal(connection.status,'UNRESOLVED');
  assert.equal(profileLedger.costMicros,null);
  assert.equal(profileLedger.tokens,null);
  assert.equal(connection.ledgerDigest,valueDigest(profileLedger));
  await f.post(original);
  await f.submit(profileTest,args,409);
  await f.submit(profileTest,f.issue('later').args,409);
  f.install(undefined,{...f.profile,revision:2});
  const replacement=f.issue('rebound',{bindingDigest:(await f.inspect()).bindingDigest});
  await f.submit(profileTest,replacement.args,409);
  f.install();
  await f.post(await f.envelope(profileTest,f.issue('free',{},false).args),409);
  const subject={checkId:args.checkId,bindingDigest:args.bindingDigest};
  await f.post(await f.envelope(reconcile,subject),409,'reviewer');
  const clock=t.mock.method(Date,'now',()=>connection.deadline+1);
  f.protect('profile-check-proof',args.checkId,{schema:'runtime-profile-check-proof/v1',...subject,workspaceId,projectId,
    reviewerId:'reviewer',reviewerRevision:1,observedAt:Date.now(),evidenceDigest:valueDigest('independent'),
    permitDigest:connection.permitDigest,requestId:connection.requestId,outcome:'NO_EFFECT'});
  await f.post(await f.envelope(reconcile,subject),409,'reviewer');
  clock.mock.restore();
  await closeUnknown(t,f,connection);
  await f.submit(profileTest,args,409);
  await f.submit(save,args,409);
  assert.equal(f.calls.length,1);
});

for(const late of [true,false])test('paid check cannot be saved or redispatched after '+
  (late?'its deadline':'in-flight revocation'),async t=>{
    const f=await fixture(t),{args}=f.issue('pending');
    const now=Date.now();
    f.mock.onSend=()=>{
      if(late)t.mock.method(Date,'now',()=>now+46000);
      else f.issue(args.checkId,{expiresAt:1});
    };
    const original=await f.envelope(profileTest,args);
    await f.post(await f.preview(original),late?409:403);
    assert.equal((await f.inspect()).connection.status,'UNRESOLVED');
    await f.post(original);
    await f.submit(save,args,late?409:403);
    assert.equal(f.calls.length,1);
  });

function assertEchoWire(call,url,disabled,checkId){
  assert.equal(call.url,url);
  assert.equal(call.method,'POST');
  assert.equal(call.agent,false);
  assert.ok(call.authenticated&&call.tls&&call.signal instanceof AbortSignal);
  assert.equal(call.contentLength,call.length);
  assert.equal(call.disabled,disabled);
  assert.equal(call.valid,!disabled);
  assert.equal(call.committed.checkId,checkId);
  assert.equal(call.committed.method,method);
  assert.equal(call.committed.status,'UNRESOLVED');
  assert.equal(call.committed.requestDigest,call.requestDigest);
  assert.equal(call.committed.challengeDigest,call.challengeDigest);
  for(const [field,value] of Object.entries(limits))assert.equal(call.committed[field],value);
}

for(const [label,change,disabled] of [
  ['exact route',{},true],
  ['normalized trailing slash',{endpoint:coding.endpoint+'/'},true],
  ['different provider',{provider:'zhipu-alt'},false],
  ['requested alias',{model:'glm-4.7-latest'},false],
  ['observed variant',{observedModel:'glm-4.7-flash'},false],
  ['requested case',{model:'GLM-4.7'},false],
  ['observed case',{observedModel:'GLM-4.7'},false],
  ['another model',{model:'glm-4.6',observedModel:'glm-4.6'},false],
  ['different host',{endpoint:'https://open.bigmodel.cn.example.test/api/coding/paas/v4'},false],
  ['different port',{endpoint:'https://open.bigmodel.cn:8443/api/coding/paas/v4'},false],
  ['non-coding path',{endpoint:'https://open.bigmodel.cn/api/paas/v4'},false],
  ['path suffix',{endpoint:coding.endpoint+'/extra'},false],
  ['path case',{endpoint:'https://open.bigmodel.cn/api/Coding/paas/v4'},false],
])test('PROFILE-ECHO-02 paid bytes and committed digest: '+label,async t=>{
  const route={...coding,...change};
  const f=await fixture(t,route),{args}=f.issue('wire');
  f.mock.checkId=args.checkId;
  const original=await f.envelope(profileTest,args);
  const receipt=await f.post(await f.preview(original));
  assert.equal(f.calls.length,1);
  const [call]=f.calls;
  assertEchoWire(call,route.endpoint.replace(/\/$/,'')+'/chat/completions',disabled,args.checkId);
  assert.equal(receipt.result.ledgerDigest,valueDigest(call.committed));
  assert.equal(receipt.result.requestDigest,call.requestDigest);
  const {connection,profileLedger}=await f.inspect();
  assert.equal(connection.status,'VERIFIED');
  assert.equal(connection.observedModel,route.observedModel);
  assert.equal(connection.ledgerDigest,valueDigest(profileLedger));
  assert.equal(profileLedger.requestDigest,call.requestDigest);
  assert.equal(profileLedger.responseDigest,call.responseDigest);
  if(disabled){
    await f.submit(save,args);
    await f.restart();
    assert.deepEqual((await f.inspect()).profileLedger,profileLedger);
    assert.deepEqual(await f.post(original),receipt);
    await f.submit(profileTest,args,409);
    assert.equal(f.calls.length,1);
  }
});

test('PROFILE-ECHO-02 keeps free metadata bodyless and refuses unsupported paid protocols before dispatch',async t=>{
  const f=await fixture(t,coding);
  for(const http of [200,404]){
    f.mock.http=http;
    const {args}=f.issue('free-'+http,{},false);
    await f.post(await f.envelope(profileTest,args));
    const {connection,profileLedger}=await f.inspect();
    assert.equal(connection.status,http===200?'VERIFIED':'REJECTED');
    assert.equal(profileLedger,undefined);
    const call=f.calls.at(-1);
    assert.equal(call.method,'GET');
    assert.equal(call.url,coding.endpoint+'/models/glm-4.7');
    assert.ok(call.noBody);
    assert.equal(call.contentLength,undefined);
  }
  f.install(undefined,{...f.profile,protocol:'openai-responses'});
  const {args}=f.issue('unsupported',{bindingDigest:(await f.inspect()).bindingDigest});
  assert.equal((await f.submit(profileTest,args,409)).code,'PROFILE_CHECK');
  assert.equal(f.calls.length,2);
});

for(const [label,http,amend] of [
  ['parameter refusal',400,()=>{}],
  ['truncated echo',200,r=>{r.choices[0].finish_reason='length';}],
  ['incorrect echo',200,r=>{r.choices[0].message.content='different';}],
  ['wrong response model',200,r=>{r.model='glm-4.7-flash';}],
])test('PROFILE-ECHO-02 rejects '+label+' without fallback or replay spending',async t=>{
  const f=await fixture(t,coding),{args}=f.issue('denied');
  Object.assign(f.mock,{checkId:args.checkId,http,amend});
  const original=await f.envelope(profileTest,args);
  const receipt=await f.post(await f.preview(original));
  const {connection}=await f.inspect();
  assert.equal(connection.status,'REJECTED');
  assert.equal(connection.http,http);
  assert.equal(connection.tokens,http===200?33:null);
  assertEchoWire(f.calls[0],coding.endpoint+'/chat/completions',true,args.checkId);
  assert.equal(connection.requestDigest,f.calls[0].requestDigest);
  await f.submit(save,args,409);
  assert.deepEqual(await f.post(original),receipt);
  assert.equal(f.calls.length,1);
});

for(const [outputTokens,finish,status] of [
  [64,'stop','VERIFIED'],
  [64,'length','REJECTED'],
  [65,'stop','REJECTED'],
])test('PROFILE-ECHO-02 exact echo at '+outputTokens+' output tokens with '+finish+' accounts once',async t=>{
  const f=await fixture(t,coding),{args}=f.issue('boundary');
  f.mock.checkId=args.checkId;
  f.mock.amend=response=>{
    response.choices[0].finish_reason=finish;
    response.usage.completion_tokens=outputTokens;
    response.usage.total_tokens=response.usage.prompt_tokens+outputTokens;
  };
  const original=await f.envelope(profileTest,args);
  const receipt=await f.post(await f.preview(original));
  const {connection,profileLedger}=await f.inspect();
  assertEchoWire(f.calls[0],coding.endpoint+'/chat/completions',true,args.checkId);
  assert.equal(connection.status,status);
  assert.equal(connection.ledgerDigest,valueDigest(profileLedger));
  assert.equal(profileLedger.responseDigest,f.calls[0].responseDigest);
  assert.equal(profileLedger.inputTokens,15);
  assert.equal(profileLedger.outputTokens,outputTokens);
  assert.equal(profileLedger.tokens,15+outputTokens);
  assert.deepEqual(await f.post(original),receipt);
  assert.deepEqual((await f.inspect()).profileLedger,profileLedger);
  assert.equal(f.calls.length,1);
});

test('PROFILE-ECHO-02 timeout preserves the exact unresolved intent across restart and reconciliation',async t=>{
  const f=await fixture(t,coding),{args}=f.issue('timeout');
  f.mock.checkId=args.checkId;
  let clock;
  f.mock.onSend=()=>{clock=t.mock.method(Date,'now',()=>f.calls[0].committed.deadline+1);};
  const original=await f.envelope(profileTest,args);
  try{await f.post(await f.preview(original),409);}finally{clock?.mock.restore();}
  assertEchoWire(f.calls[0],coding.endpoint+'/chat/completions',true,args.checkId);
  await f.restart();
  const {connection,profileLedger}=await f.inspect();
  assert.deepEqual(profileLedger,f.calls[0].committed);
  assert.equal((await f.post(original)).result.requestDigest,profileLedger.requestDigest);
  await f.submit(profileTest,f.issue('later').args,409);
  await closeUnknown(t,f,connection);
  assert.equal((await f.inspect()).profileLedger.requestDigest,profileLedger.requestDigest);
  await f.submit(profileTest,args,409);
  await f.submit(save,args,409);
  assert.equal(f.calls.length,1);
});
