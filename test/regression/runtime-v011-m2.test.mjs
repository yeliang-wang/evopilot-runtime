import test from 'node:test';
import assert from 'node:assert/strict';
import {offerDelegation,claimDelegation,observeDelegation,readDelegation} from '../../dist/orchestration/host-delegation.js';
import {valueDigest} from '../../dist/lifecycle/base.js';

const actor={id:'owner',projects:['sample'],permissions:['read','execution.request'],revision:1,expiresAt:'2090-01-01T00:00:00Z'};
const intent={workspaceId:'workspace',projectId:'sample',instanceId:'instance',taskId:'task',roleId:'design',
  attemptId:'attempt',operationId:'operation',principalId:actor.id,principalRevision:1,hostId:'codex',
  inputDigest:valueDigest('input'),scopeDigest:valueDigest('scope'),authorityDigest:valueDigest('authority'),
  generation:1,deadlineMs:10000};
const host={hostId:'codex',sessionId:'session',agentId:'agent',contextId:'ctx',scopeDigest:intent.scopeDigest,supportsDelegation:true};
const offer=offerDelegation(intent);
const claim=claimDelegation(offer,actor,host,offer.intentDigest,1,1000);
const start={generation:1,sequence:1,previousDigest:claim.digest,childId:'child-1',state:'RUNNING',resultDigest:null};
const run=observeDelegation(claim,actor,host,start,2).delegation;
const finish={...start,sequence:2,previousDigest:run.digest,state:'SUBMITTED',resultDigest:valueDigest('output')};
test('delegation needs a live scoped host, protected principal and exact offer',()=>{
  for(const binding of [{...host,supportsDelegation:false},{...host,scopeDigest:valueDigest('other')},{...host,apiKey:'not-allowed'}])
    assert.throws(()=>claimDelegation(offer,actor,binding,offer.intentDigest,1,100));
  for(const who of [{...actor,id:'other'},{...actor,projects:['other']},{...actor,revision:2}])
    assert.throws(()=>claimDelegation(offer,who,host,offer.intentDigest,1,100));
  assert.throws(()=>claimDelegation(offer,actor,host,offer.intentDigest,10000,10),{code:'DEADLINE'});
  assert.throws(()=>claimDelegation(claim,actor,host,offer.intentDigest,2,20),{code:'HOST_ALREADY_CLAIMED'});
  assert.throws(()=>readDelegation({...offer,runtimeStartsAgent:true}),{code:'CORRUPT_DELEGATION'});
});
test('child reports are ordered, idempotent and cannot confer acceptance',()=>{
  const done=observeDelegation(run,actor,host,finish,3).delegation;
  assert.equal(done.state,'SUBMITTED');
  assert.equal(done.independentlyVerified,false);
  assert.equal(done.releaseAuthorized,false);
  assert.equal(observeDelegation(done,actor,host,finish,4).disposition,'REPLAY');
  assert.throws(()=>observeDelegation(run,actor,host,{...finish,state:'PASS'},3));
  assert.throws(()=>observeDelegation(run,actor,host,{...finish,sequence:4},3));
  assert.throws(()=>observeDelegation(run,actor,host,{...finish,childId:'other'},3));
  assert.throws(()=>observeDelegation(run,actor,{...host,sessionId:'foreign'},finish,3));
  assert.throws(()=>observeDelegation(claim,actor,host,{...finish,sequence:1,previousDigest:claim.digest},3));
});
test('expired, uncertain and fenced claims may retain evidence but cannot submit',()=>{
  const unknown=observeDelegation(run,actor,host,{...finish,state:'UNKNOWN',resultDigest:null},5).delegation;
  for(const [d,event,at] of [[unknown,finish,6],[run,finish,1001],[run,{...finish,generation:2},6]]){
    const result=observeDelegation(d,actor,host,event,at);
    assert.equal(result.disposition,'AUDIT_ONLY');
    assert.deepEqual(result.delegation,d);
  }
});

import { execFileSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { EventEmitter } from 'node:events';
import { Readable } from 'node:stream';
import https from 'node:https';
import { symlinkSync, chmodSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { byteDigest } from '../../dist/lifecycle/base.js';
import { initializeCredentials,tokenDigest } from '../../dist/server/security.js';
import { ModelKeyBroker } from '../../dist/orchestration/credentials.js';
import { checkedChatBody,checkTool,openCodeArgs,prepareOpenCode,readChatStream,readOpenCodeOutput } from '../../dist/orchestration/executor.js';
import { runOpenCode,openCodeProcessDigest } from '../../dist/orchestration/worker.js';

const workerRole={id:'developer',route:'opencode',profileId:'model',tools:['read','edit'],paths:['input.ts','output.ts']};
const workerScope={dataClasses:['synthetic'],reservedCostMicros:10};
const workerModel={provider:'sample',model:'example',observedModel:'example',reasoning:'medium',identityId:'unit'};
const noopJournal={sending(){},received(){},session(){}};
const fixture={prompt:'Synthetic prompt',role:workerRole,scope:workerScope,directory:'/task',writePaths:['output.ts'],binding:workerModel};
const buffer=v=>Buffer.from(JSON.stringify(v));
const chat={model:'example',stream:true,messages:[{role:'user',content:'Synthetic prompt'}],tools:[{type:'function',function:{name:'edit'}}]};
const streamBody=(filePath,extra={})=>{
  const delta=filePath?{tool_calls:[{index:0,id:'call-1',type:'function',function:{name:'edit',arguments:JSON.stringify({filePath,oldString:'base',newString:'done'})}}]}:{content:'DONE'};
  const events=[
    {id:'request',model:'example',choices:[{index:0,delta,finish_reason:null}]},
    {id:'request',model:'example',choices:[{index:0,delta:{},finish_reason:filePath?'tool_calls':'stop'}],usage:{total_tokens:7},...extra},
  ];
  return Buffer.from(events.map(v=>'data: '+JSON.stringify(v)+'\n\n').join('')+'data: [DONE]\n\n');
};

test('The OpenCode boundary accepts only pinned model settings, scoped tools and complete streams',()=>{
  const body=checkedChatBody(fixture,buffer(chat),100);
  assert.equal(JSON.parse(body).max_tokens,100);
  assert.equal(readChatStream(fixture,body,streamBody('output.ts')).tokens,7);
  assert.equal(readChatStream(fixture,body,streamBody(null,{usage:null})).tokens,null);
  for (const mod of [{model:'wrong'},{stream:false},{reasoning_effort:'high'},{baseURL:'https://other.example'},
    {tools:[{type:'function',function:{name:'shell'}}]},{messages:[{role:'user',content:'password=sensitive'}]},
    {messages:[{role:'user',content:[{type:'image_url',image_url:'https://other.example'}]}]}])
    assert.throws(()=>checkedChatBody(fixture,buffer({...chat,...mod}),100));
  for (const out of [streamBody('input.ts'),streamBody('../output.ts'),streamBody(null,{model:'wrong'}),
                     streamBody(null,{id:'other'}),streamBody(null).subarray(0,-15)])
    assert.throws(()=>readChatStream(fixture,body,out));
  const observed=[];
  assert.throws(()=>readChatStream(fixture,body,streamBody('input.ts'),[],call=>observed.push(call)),{code:'TOOL_DENIED'});
  assert.equal(observed[0].tokens,7);
  for (const [tool,path] of [['edit','input.ts'],['write','output.ts'],['bash','input.ts'],['read','/private'],
                              ['edit','/task2/output.ts'],['read','output.ts/../private']])
    assert.throws(()=>checkTool(fixture,tool,path));
  checkTool(fixture,'read','/task/input.ts');checkTool(fixture,'edit','output.ts');
});

test('One OpenCode session can submit evidence but cannot self-verify or start an unauthorized child',()=>{
  const event={type:'step_finish',sessionID:'s1'}, line=JSON.stringify(event);
  assert.deepEqual(readOpenCodeOutput(fixture,Buffer.from(line)),{sessionId:'s1',resultDigest:byteDigest(line)});
  for (const v of [{...event,sessionID:'s2'},{...event,type:'error'},{...event,type:'tool_use',
    part:{tool:'task',state:{status:'completed',input:{filePath:'input.ts'}}}}])
    assert.throws(()=>readOpenCodeOutput(fixture,Buffer.from(JSON.stringify(v)+'\n'+line)));
  assert.equal(openCodeProcessDigest(-1,{}),null);
});

function workerFixture(t,scope=workerScope) {
  const root=realpathSync(mkdtempSync(join(tmpdir(),'runtime-test-')));
  t.after(()=>rmSync(root,{recursive:true,force:true}));
  const directory=join(root,'isolated'), path=join(root,'opencode');
  const save=(name,value)=>writeFileSync(join(root,name),JSON.stringify(value),{mode:0o600});
  for (const d of [directory,join(root,'model-keys')]) mkdirSync(d,{mode:0o700});
  writeFileSync(join(directory,'input.ts'),'input');writeFileSync(join(directory,'output.ts'),'base');
  const workspaceId='workspace',projectId='sample',key=randomBytes(32).toString('hex');
  initializeCredentials(root,workspaceId,[{...actor,tokenDigest:tokenDigest(randomBytes(32).toString('hex'))}]);
  const provider='sample',endpoint='https://model.example.test/v1',model='example';
  const credential={id:'one',authentication:'apiKey',state:'ACTIVE',revision:1,expiresAt:Date.now()+120000,
    principalId:actor.id,principalRevision:1,projectId,identityId:'unit',provider,endpoint,models:[model],keyDigest:byteDigest(key)};
  save('model-keys/one.json',{schema:'runtime-model-api-key/v1',grantDigest:valueDigest({workspaceId,credential}),apiKey:key});
  const profile={id:workerRole.profileId,roleIds:[workerRole.id],revision:1,projectId,bindingId:'binding',
    provider,endpoint,protocol:'openai-chat',keyRef:'one',model,expectedModel:model,
    reasoning:['medium'],dataClasses:scope.dataClasses,maxCostMicros:10,fallback:'disabled'};
  const challenge=randomBytes(16).toString('hex');
  const verification={bindingDigest:valueDigest({workspaceId,credential,profile}),identityId:'unit',
    requestedModel:model,observedModel:model,protocol:profile.protocol,requestId:'probe',
    challenge,verifiedAt:Date.now()-1,expiresAt:Date.now()+120000,
    events:[{type:'start'},{type:'tool-call',callId:'one',tool:'echo',input:challenge},
      {type:'tool-result',callId:'one',outputDigest:valueDigest(challenge)},{type:'complete'}]
      .map((e,sequence)=>({...e,sequence,requestId:'probe'}))};
  save('model-profiles.json',{schema:'runtime-model-profiles/v1',workspaceId,credentials:[credential],profiles:[{...profile,verification}]});
  const binding=new ModelKeyBroker(root,workspaceId).resolve(actor,projectId,workerRole,scope);
  const task={...fixture,scope,workspaceId,projectId,directory,instanceId:'instance',taskId:'task',attemptId:'worker',
    operationId:'one',generation:1,deadlineMs:Date.now()+30000,binding,prompt:'synthetic intent',maxCalls:2,maxTokens:100};
  function pin(){
    chmodSync(path,0o700);
    const version='0.0.1',digest=byteDigest(readFileSync(path));
    const source={workspaceId,path,version,digest,origin:'npm:opencode-darwin-'+process.arch+'@'+version};
    const config={schema:'runtime-opencode/v1',...source,qualificationDigest:valueDigest(source)};
    save('opencode.json',config);return config;
  }
  return {root,path,task,key,pin,save};
}

test('OpenCode absence is distinct from a corrupt registration, a dangling link or a changed binary',async t=>{
  const {root,path,task,pin,save}=workerFixture(t);
  const {openCodeAvailable}=await import('../../dist/orchestration/executor.js');
  const available=()=>openCodeAvailable(root,task.workspaceId);
  assert.equal(available(),false);
  assert.throws(()=>prepareOpenCode(root,task),{code:'MISSING_OPENCODE'});
  writeFileSync(path,'synthetic executable');const config=pin();
  assert.equal(available(),true);
  assert.throws(()=>openCodeAvailable(root,'foreign'),{code:'UNSAFE_EXECUTOR'});
  rmSync(path);
  assert.equal(available(),false);
  assert.throws(()=>prepareOpenCode(root,task),{code:'MISSING_OPENCODE'});
  symlinkSync('absent',path);
  assert.throws(available,{code:'UNSAFE_EXECUTOR'});
  rmSync(path);
  save('opencode.json',{...config,qualificationDigest:valueDigest('tampered')});
  assert.throws(available,{code:'EXECUTOR_CHANGED'});
  save('opencode.json',config);
  writeFileSync(path,'new content',{mode:0o700});
  assert.throws(()=>prepareOpenCode(root,task),{code:'EXECUTOR_CHANGED'});
});

test('The intent pins binary, version, input and argument identity before launch',async t=>{
  const {root,path,task,key,pin,save}=workerFixture(t);
  writeFileSync(path,'synthetic non-executable');const config=pin();
  const plan=prepareOpenCode(root,task);
  assert.deepEqual(openCodeArgs(task).slice(0,4),['run','--pure','--format','json']);
  assert.equal(plan.argumentDigest,valueDigest(openCodeArgs(task)));
  for (const text of [root,key,task.prompt]) assert.equal(JSON.stringify(plan).includes(text),false);
  for (const mod of [{maxCalls:0},{deadlineMs:1},{writePaths:['outside']},{prompt:'password=not-allowed'},
    {args:['--bypass']},{projectId:'other'},{role:{...workerRole,route:'host-subagent'}}])
    assert.throws(()=>prepareOpenCode(root,{...task,...mod}));
  let starts=0;
  const hooks={...noopJournal,authorize(){},started(){starts++;}};
  await assert.rejects(runOpenCode(root,actor,{...task,prompt:'other'},plan,hooks));
  await assert.rejects(runOpenCode(root,{...actor,permissions:[]},task,plan,hooks));
  save('opencode.json',{...config,version:'9.9.9'});
  assert.throws(()=>prepareOpenCode(root,task));
  save('opencode.json',config);
  writeFileSync(path,'altered binary');assert.throws(()=>prepareOpenCode(root,task));
  assert.equal(starts,0);
});

// Synthetic, network-free local stand-in. The child cannot read service state,
// write an ungranted path or inherit a model key. No model is invoked.
test('A sandboxed synthetic process needs a durable claim and an independent provider receipt',
  {skip:process.platform!=='darwin'},async t=>{
    const {root,path,task,pin}=workerFixture(t);
    execFileSync('/usr/bin/cc',['-x','c','-o',path,'-'],{input:`
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main() {
  char line[128];
  if (!fgets(line,sizeof line,stdin)) return 1;
  if (getenv("OPENAI_API_KEY") || !getenv("RUNTIME_MODEL_BRIDGE")) return 2;
  if (fopen("../auth.json","r") || fopen("input.ts","w")) return 3;
  FILE* f=fopen("output.ts","w");
  if (!f) return 4;
  fputs("synthetic",f);fclose(f);
  puts("{\\"sessionID\\":\\"fake-session\\",\\"type\\":\\"step_finish\\"}");
  return 0;
}
`});
    pin();
    const plan=prepareOpenCode(root,task);
    let starts=0;
    const hooks={...noopJournal,authorize(){throw Error('denied');},started(){starts++;}};
    await assert.rejects(runOpenCode(root,actor,task,plan,hooks));assert.equal(starts,0);
    let original,observed;
    const receipt=await runOpenCode(root,actor,task,plan,{
      ...noopJournal,session(_intent,id){observed=id;},
      authorize(i,phase){assert.equal(phase,'launch');assert.equal(i.digest,plan.digest);},
      started(i,pid,digest){
        starts++;
        assert.equal(execFileSync('/bin/ps',['-p',String(pid),'-o','ucomm='],{encoding:'utf8'}).trim(),'opencode');
        original=openCodeProcessDigest(pid,i);
        assert.equal(original,digest);
      },
    });
    assert.equal(starts,1);assert.equal(receipt.processDigest,original);
    assert.equal(receipt.exit,0,JSON.stringify(receipt));assert.equal(receipt.sessionId,'fake-session');assert.equal(observed,'fake-session');
    assert.equal(receipt.reason,'MODEL_RECEIPT_MISSING');assert.equal(receipt.state,'UNKNOWN');
    assert.equal(receipt.independentlyVerified,false);assert.equal(receipt.tokens,null);
    assert.equal(readFileSync(join(task.directory,'input.ts'),'utf8'),'input');
    assert.equal(readFileSync(join(task.directory,'output.ts'),'utf8'),'synthetic');
    assert.equal(openCodeProcessDigest(receipt.pid,plan),null);
});

// The child speaks HTTP only to the worker's ephemeral loopback listener.
// Replace HTTPS at the Node boundary before starting the worker. No DNS,
// provider connection, third-party process or actual credential is involved.
test('Worker gates every model exchange and never replays redirects or uncertain calls',
  {skip:process.platform!=='darwin'},async t=>{
    const {root,path,task,pin,key}=workerFixture(t,{...workerScope,dataClasses:['source']});
    execFileSync('/usr/bin/cc',['-x','c','-o',path,'-'],{input:String.raw`
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <arpa/inet.h>
#include <sys/socket.h>
int main(){
  char path[4096],cfg[8192]={0},line[64],wire[4096];
  if(!fgets(line,sizeof line,stdin))return 1;
  puts("{\"sessionID\":\"child\",\"type\":\"step_start\"}");fflush(stdout);
  if(!strncmp(line,"timeout",7)){sleep(15);return 2;}
  snprintf(path,sizeof path,"%s/opencode/opencode.json",getenv("XDG_CONFIG_HOME"));
  FILE *f=fopen(path,"r");if(!f)return 3;
  fread(cfg,1,sizeof(cfg)-1,f);fclose(f);
  char* host=strstr(cfg,"http://127.0.0.1:");if(!host)return 4;
  int port=atoi(host+strlen("http://127.0.0.1:"));
  int rounds=strncmp(line,"multi",5)==0 ? 2 : 1;
  for(int i=0;i<rounds;i++){
    int fd=socket(AF_INET,SOCK_STREAM,0);if(fd<0)return 5;
    struct sockaddr_in address={0};
    address.sin_family=AF_INET;address.sin_port=htons(port);address.sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    if(connect(fd,(struct sockaddr*)&address,sizeof address))return 6;
    char body[1024];
    const char* prompt=(strcmp(line,"drift")==0 || (i && !strcmp(line,"multi-drift")))? "altered" : line;
    const char* history=",{\"role\":\"assistant\",\"tool_calls\":[{\"id\":\"read-1\",\"type\":\"function\",\"function\":{\"name\":\"read\",\"arguments\":\"{\\\"filePath\\\":\\\"input.ts\\\"}\"}}]},"
      "{\"role\":\"tool\",\"tool_call_id\":\"read-1\",\"content\":\"input\"}";
    snprintf(body,sizeof body,"{\"model\":\"example\",\"stream\":true,\"tools\":[{\"type\":\"function\",\"function\":{\"name\":\"read\"}}],"
      "\"messages\":[{\"role\":\"user\",\"content\":\"%s\"}%s]}",prompt,i?history:"");
    int n=snprintf(wire,sizeof wire,"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\nConnection: close\r\nContent-Length: %zu\r\n\r\n%s",
      port,getenv("RUNTIME_MODEL_BRIDGE"),strlen(body),body);
    if(write(fd,wire,n)!=n)return 7;
    if(read(fd,wire,sizeof wire)<12 || memcmp(wire,"HTTP/1.1 200",12))return 8;
    while(read(fd,wire,sizeof wire)>0){}
    close(fd);
  }
  puts("{\"sessionID\":\"child\",\"type\":\"step_finish\"}");return 0;
}
`});
    pin();
    const journal=[], sessions=[];
    let status=200,calls=0,authorized=false,allowed=true;
    t.mock.method(https,'request',(url,options,received)=>{
      calls++;
      authorized=url==='https://model.example.test/v1/chat/completions' &&
        options.headers.Authorization==='Bearer '+key && options.agent===false && options.rejectUnauthorized;
      const req=new EventEmitter();
      req.end=body=>{
        assert.equal(body.includes(key),false);
        assert.equal(journal.at(-1).digest,byteDigest(body));
        const {id,seq}=journal.at(-1);
        journal.push({event:'upstream'});
        if(seq===2)assert.deepEqual(JSON.parse(body).messages.at(-1),{role:'tool',tool_call_id:'read-1',content:'input'});
        const firstRead={id:'request-read',model:'example',usage:{total_tokens:6},choices:[{index:0,finish_reason:'tool_calls',
          delta:{tool_calls:[{index:0,id:'read-1',type:'function',function:{name:'read',arguments:'{"filePath":"input.ts"}'}}]}}]};
        const res=Readable.from([id.startsWith('multi')&&seq===1?
          Buffer.from('data: '+JSON.stringify(firstRead)+'\n\ndata: [DONE]\n\n'):streamBody(null)]);
        res.statusCode=status;res.headers={'content-type':'text/event-stream',location:'https://elsewhere.example'};
        received(res);
      };
      return req;
    });
    const hooks={
      authorize(i,phase){if(phase==='exchange'&&!allowed)throw Error('revoked');},started(){},
      sending(i,seq,digest){
        if(i.operationId==='failed-intent')throw Error('durable write failed');
        journal.push({event:'sending',id:i.operationId,seq,digest});
      },
      received(i,seq,call){
        if(i.operationId==='failed-receipt')throw Error('durable write failed');
        journal.push({event:'received',id:i.operationId,seq,digest:call.requestDigest,call});
      },
      session(i,id){sessions.push([i.operationId,id]);},
    };
    const run=(id,ms=15000)=>{
      const attempt={...task,prompt:id,operationId:id,attemptId:id,deadlineMs:Date.now()+ms};
      return runOpenCode(root,actor,attempt,prepareOpenCode(root,attempt),hooks);
    };
    for(const id of ['drift','failed-intent']){
      const blocked=await run(id);
      assert.equal(blocked.state,'UNKNOWN');
      if(id==='failed-intent')assert.equal(blocked.reason,'WORKER_JOURNAL');
      assert.equal(calls,0);assert.equal(journal.length,0);
    }
    const ok=await run('success');
    assert.equal(ok.exit,0,JSON.stringify(ok));assert.equal(ok.state,'SUBMITTED');
    assert.equal(ok.independentlyVerified,false);assert.equal(ok.tokens,7);assert.equal(ok.costMicros,null);
    assert.equal(ok.calls[0].requestId,'request');assert.ok(authorized);
    assert.equal(JSON.stringify(ok).includes(key),false);
    assert.deepEqual(journal,[{event:'sending',id:'success',seq:1,digest:ok.calls[0].requestDigest},
      {event:'upstream'},{event:'received',id:'success',seq:1,digest:ok.calls[0].requestDigest,call:ok.calls[0]}]);
    assert.deepEqual(sessions.filter(([id])=>id==='success'),[['success','child']]);
    status=307;
    const redirect=await run('redirect');
    assert.equal(redirect.state,'UNKNOWN');assert.equal(redirect.reason,'MODEL_DESTINATION');
    assert.equal(redirect.sessionId,'child');assert.equal(calls,2);
    allowed=false;
    const denied=await run('revoked');
    assert.equal(denied.state,'UNKNOWN');assert.equal(calls,2);
    allowed=true;status=200;
    const lost=await run('failed-receipt');
    assert.equal(lost.state,'UNKNOWN');assert.equal(lost.reason,'WORKER_JOURNAL');assert.equal(lost.resultDigest,null);
    assert.equal(lost.calls.length,1);assert.equal(calls,3);
    const timeout=await run('timeout',3500);
    assert.equal(timeout.state,'UNKNOWN');assert.equal(timeout.reason,'WORKER_TIMEOUT');
    assert.deepEqual(sessions.filter(([id])=>id==='timeout'),[['timeout','child']]);
    assert.equal(timeout.sessionId,'child');assert.equal(timeout.tokens,null);assert.equal(calls,3);
    const multi=await run('multi');
    assert.equal(multi.state,'SUBMITTED',JSON.stringify(multi));assert.equal(multi.tokens,13);assert.equal(calls,5);
    assert.deepEqual(journal.filter(x=>x.id==='multi').map(x=>[x.event,x.seq]),[
      ['sending',1],['received',1],['sending',2],['received',2],
    ]);
    const drift=await run('multi-drift');
    assert.equal(drift.state,'UNKNOWN');assert.equal(drift.reason,'MODEL_DATA');assert.equal(calls,6);
    assert.deepEqual(journal.filter(x=>x.id==='multi-drift').map(x=>x.seq),[1,1]);
});

test('Every model turn remains bound to the original prompt, issued calls and authorized source data',t=>{
  const {task:base}=workerFixture(t);
  const task={...base,scope:{...base.scope,dataClasses:['source']}};
  const history=[];
  const system={role:'system',content:'Do not forward local control text'};
  const user={role:'user',content:[{type:'text',text:task.prompt}]};
  const tools=[{type:'function',function:{name:'read',description:'untrusted tool description'}}];
  const send=(messages,state=history,current=task)=>checkedChatBody(current,buffer({...chat,tools,messages}),100,state);
  const first=send([system,user]);
  assert.equal(first.includes(system.content),false);
  assert.equal(first.includes(tools[0].function.description),false);
  const call={id:'read-1',type:'function',function:{name:'read',arguments:'{"filePath":"input.ts"}'}};
  const stream=Buffer.from([
    {index:0,id:'read-1',type:'function',function:{name:'read',arguments:'{"filePath":'}},
    {index:0,function:{arguments:'"input.ts"}'}},
  ].map((item,i)=>'data: '+JSON.stringify({id:'request',model:'example',
    choices:[{index:0,delta:{tool_calls:[item]},finish_reason:i===1?'tool_calls':null}]})).join('\n\n')+'\n\ndata: [DONE]\n\n');
  readChatStream(task,first,stream,history);
  const assistant={role:'assistant',content:null,tool_calls:[call]};
  const read={role:'tool',tool_call_id:'read-1',content:'<path>input.ts</path>\n<type>file</type>\n<content>1: input\n\n(End of file - total 1 lines)\n</content>'};
  for (const messages of [
    [user,read], [user,assistant], [user,user,assistant,read],
    [{role:'user',content:task.prompt+' more'},assistant,read],
    [user,{...assistant,content:'other session'},read],
    [user,{...assistant,tool_calls:[{...call,id:'wrong'}]},read],
    [user,{...assistant,tool_calls:[{...call,function:{name:'read',arguments:'{"filePath":"output.ts"}'}}]},read],
    [user,assistant,{...read,tool_call_id:'wrong'}], [user,assistant,{...read,content:'unrelated data'}],
    [user,assistant,read,read],
  ]) assert.throws(()=>send(messages,structuredClone(history)));
  assert.throws(()=>send([user,assistant,read],structuredClone(history),base),{code:'MODEL_DATA'});
  assert.throws(()=>send([user,assistant,read],[]));
  assert.throws(()=>readChatStream(task,first,stream,structuredClone(history)),{code:'MODEL_TOOL'});
  const second=send([system,user,assistant,read]);
  const messages=JSON.parse(second).messages;
  assert.deepEqual(messages.at(-1),{role:'tool',tool_call_id:'read-1',content:'input'});
  assert.equal(messages[1].content,task.prompt);
  assert.equal(second.includes('<path>'),false);
  writeFileSync(join(task.directory,'input.ts'),'changed');
  assert.equal(send([user,assistant,read]),second);
  assert.throws(()=>send([user,assistant,{...read,content:'changed'}]));
  const fresh=[];
  readChatStream(task,first,stream,fresh);
  assert.throws(()=>send([user,assistant,read],fresh));
  writeFileSync(join(task.directory,'input.ts'),'password=restricted');
  assert.throws(()=>send([user,assistant,{...read,content:'password=restricted'}],fresh));
});

test('OpenCode paired edit and write declarations cannot add tool authority',()=>{
  const tools=['edit','read','write'].map(name=>({type:'function',function:{name,description:'not trusted'}}));
  const input=buffer({...chat,tools});
  for(const name of ['edit','write']){
    const task={...fixture,role:{...fixture.role,tools:['read',name]},scope:{...workerScope,dataClasses:['source']}};
    const body=checkedChatBody(task,input,100);
    assert.deepEqual(JSON.parse(body).tools.map(t=>t.function.name).sort(),['read',name].sort());
    assert(!body.includes('not trusted'));
    const other=name==='edit'?'write':'edit';
    assert.throws(()=>checkTool(task,other,'output.ts'),{code:'TOOL_DENIED'});
    const bad=Buffer.from(streamBody('output.ts').toString().replace('"name":"edit"','"name":"'+other+'"'));
    assert.throws(()=>readChatStream(task,body,bad));
    for(const names of [[other],[name,other,other],[name,'shell'],['read','read']])
      assert.throws(()=>checkedChatBody(task,buffer({...chat,tools:names.map(n=>({type:'function',function:{name:n}}))}),100));
  }
});

test('Darwin Worker initializes a read-only OpenCode home and can resolve cwd without reading sibling contents',
  {skip:process.platform!=='darwin'},async t=>{
    const {root,path,task,pin}=workerFixture(t);
    const tables=readdirSync('/usr/share/icu').filter(name=>/^icudt[0-9]+l[.]dat$/.test(name));
    assert.equal(tables.length,1);
    writeFileSync(join(task.directory,'ungranted.txt'),'private');
    execFileSync('/usr/bin/cc',['-x','c','-o',path,'-'],{input:String.raw`
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/stat.h>
#include <errno.h>
#include <spawn.h>
int main() {
  char line[128], cwd[4096], file[4096];
  if (!fgets(line,sizeof line,stdin)) return 1;
  if (!getcwd(cwd,sizeof cwd)) return 2;
  FILE *icu=fopen("/usr/share/icu/${tables[0]}","r");
  if (!icu || fgetc(icu)==EOF || fopen("/usr/share/icu/icutzformat.txt","r")) return 6;
  fclose(icu);
  snprintf(file,sizeof file,"%s/opencode/.gitignore",getenv("XDG_CONFIG_HOME"));
  struct stat st;
  if (stat(file,&st) || (st.st_mode & 0777)!=0400 || !fopen(file,"r") || fopen(file,"a")) return 3;
  if (fopen("ungranted.txt","r") || fopen("ungranted.txt","a") || fopen("../opencode.json","r")) return 4;
  if (fopen("input.ts","r") || fopen("input.ts","a") || fopen("/etc/hosts","r")) return 5;
  if (lstat("../opencode.json",&st)==0 || errno!=ENOENT) return 7;
  char *args[]={"git","--version",NULL}, *env[]={NULL};
  pid_t pid;
  if (posix_spawn(&pid,"/usr/bin/git",NULL,NULL,args,env)!=EPERM) return 8;
  puts("{\"sessionID\":\"worker-boot\",\"type\":\"step_finish\"}");
  return 0;
}`});
    pin();
    const receipt=await runOpenCode(root,actor,task,prepareOpenCode(root,task),{...noopJournal,authorize(){},started(){}});
    assert.equal(receipt.exit,0);
    assert.equal(receipt.reason,'MODEL_RECEIPT_MISSING');
    assert.equal(receipt.independentlyVerified,false);
    assert.equal(readFileSync(join(task.directory,'ungranted.txt'),'utf8'),'private');
});

const streamCases=()=>{
  const body=checkedChatBody(fixture,buffer(chat),100);
  const args={filePath:'output.ts',oldString:'base',newString:'done'};
  const encoded=JSON.stringify(args);
  const fragment=(id,text,name)=>({index:0,id,type:'function',function:{name,arguments:text}});
  const start=fragment('call-1',encoded.slice(0,7),'edit');
  const rest=fragment('',encoded.slice(7));
  const end=fragment('',null);
  const raw=(...items)=>{
    const chunks=items.map(item=>({choices:[{index:0,delta:{tool_calls:[item]},finish_reason:null}]}));
    chunks.push({choices:[{index:0,delta:{},finish_reason:'tool_calls'}]},
      {choices:[],usage:{total_tokens:309}});
    return Buffer.from(chunks.map(v=>'data: '+JSON.stringify({id:'request',model:'example',...v})+'\n\n').join('')+'data: [DONE]\n\n');
  };
  return {body,args,fragment,start,rest,end,raw};
};

test('STREAM-01 empty continuations preserve call identity, arguments and raw digest',()=>{
  const {body,args,start,rest,end,raw}=streamCases();
  const bytes=raw(start,rest,end),digest=byteDigest(bytes),history=[],seen=[];
  const call=readChatStream(fixture,body,bytes,history,item=>seen.push(item));
  assert.equal(call.tokens,309);
  assert.equal(call.responseDigest,digest);
  assert.equal(byteDigest(bytes),digest);
  assert.deepEqual(seen,[call]);
  assert.deepEqual(history[0].tools,[{id:'call-1',name:'edit',args}]);
  assert.throws(()=>readChatStream(fixture,body,bytes,history),{code:'MODEL_TOOL'});
  assert.equal(history.length,1);
});

test('STREAM-01 rejects unidentified, conflicting, incomplete and unauthorized tool calls',()=>{
  const {body,args,fragment,start,rest,end,raw}=streamCases();
  for(const bytes of [
    ...['',undefined,null,7,' '].map(id=>raw({...start,id},rest,end)),
    ...['call-2',' ',23].map(id=>raw(start,{...rest,id},end)),
    raw(start,{...rest,index:1},end),raw(start,rest,{...end,index:1}),
    raw(fragment('call-1',null,'edit'),rest),raw(start,fragment('',false),end),
    raw(start,end),raw(start,rest,fragment('',null,'read')),
    raw(fragment('call-1',JSON.stringify(args),'shell'),end),
    raw(fragment('call-1',JSON.stringify({...args,filePath:'input.ts'}),'edit'),end),
    raw(start,rest,end).subarray(0,-14),
    Buffer.from(raw(start,rest,end).toString().replace('"example"','"unexpected"')),
  ]){
    const history=[];
    assert.throws(()=>readChatStream(fixture,body,bytes,history));
    assert.deepEqual(history,[]);
  }
});

test('STREAM-01 interleaved tool deltas retain their own arguments and identities',()=>{
  const {body,args,fragment,raw}=streamCases();
  const second={...args,oldString:'done',newString:'reviewed'};
  const split=arg=>{
    const text=JSON.stringify(arg);
    return [text.slice(0,-4),text.slice(-4)];
  };
  const [firstHead,firstTail]=split(args),[secondHead,secondTail]=split(second);
  const other=(...values)=>({...fragment(...values),index:1});
  const heads=[fragment('edit-a',firstHead,'edit'),other('edit-b',secondHead,'edit')];
  const history=[];
  readChatStream(fixture,body,raw(...heads,other('',secondTail),fragment('',firstTail),
    other('',null),fragment('',null)),history);
  assert.deepEqual(history[0].tools,[{id:'edit-a',name:'edit',args},{id:'edit-b',name:'edit',args:second}]);
  assert.throws(()=>readChatStream(fixture,body,raw(...heads,other('edit-a',secondTail),
    fragment('',firstTail))),{code:'MODEL_TOOL'});
});
