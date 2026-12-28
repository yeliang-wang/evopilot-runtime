import { execFileSync, spawn } from 'node:child_process';
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import { lookup } from 'node:dns';
import { constants, chmodSync, copyFileSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync,
  rmSync, writeFileSync } from 'node:fs';
import { createServer, type IncomingMessage } from 'node:http';
import https from 'node:https';
import { BlockList } from 'node:net';
import { join } from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import { byteDigest, valueDigest } from '../lifecycle/base.js';
import { canonical, record, reject, ServiceError, string } from '../server/errors.js';
import { type Principal, readPrivateJson } from '../server/security.js';
import { ModelKeyBroker } from './credentials.js';
import { checkedChatBody, type OpenCodeIntent, type OpenCodeTask, openCodeArgs,
  eventSession, prepareOpenCode, type ProviderCall, readChatStream, readOpenCodeOutput, type ChatHistory } from './executor.js';
import { classifyModelFailure, modelEndpoint } from './profiles.js';

export interface WorkerHooks {
  // Launch must atomically consume the original durable claim exactly once.
  // Exchange must recheck the current lease, remaining budget and authority.
  authorize(intent:OpenCodeIntent,phase:'launch'|'exchange'):void;
  started(intent:OpenCodeIntent,pid:number,processDigest:string):void;
  // The service commits each numbered intent before egress and the matched
  // provider receipt before its response is released to the child.
  sending(intent:OpenCodeIntent,sequence:number,requestDigest:string):void;
  received(intent:OpenCodeIntent,sequence:number,call:ProviderCall):void;
  session(intent:OpenCodeIntent,sessionId:string):void;
}
export interface WorkerReceipt {
  operationId:string; attemptId:string; generation:number; state:'SUBMITTED'|'FAILED'|'UNKNOWN';
  pid:number|null; processDigest:string|null; sessionId:string|null; exit:number|null;
  resultDigest:string|null; sourceDigest:string; reason:string|null; tokens:number|null;
  costMicros:null; calls:ProviderCall[]; independentlyVerified:false;
}

const blocked=new BlockList();
for (const [base,bits] of [
  ['0.0.0.0',8],['10.0.0.0',8],['100.64.0.0',10],['127.0.0.0',8],['169.254.0.0',16],
  ['172.16.0.0',12],['192.0.0.0',24],['192.0.2.0',24],['192.168.0.0',16],
  ['198.18.0.0',15],['198.51.100.0',24],['203.0.113.0',24],['224.0.0.0',3],
] as const) blocked.addSubnet(base,bits);

async function bounded(stream:IncomingMessage,limit:number) {
  const chunks:Buffer[]=[];
  let size=0;
  for await (const chunk of stream) {
    if ((size+=chunk.length)>limit) reject('MODEL_LIMIT','Provider exchange exceeded its bound');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

async function sendChat(task:OpenCodeTask,body:string,key:string,signal:AbortSignal,history:ChatHistory,
                        observed:(call:ProviderCall)=>void) {
  // Construct a fresh, direct TLS request. No ambient proxy, redirects, child
  // headers, user-supplied path, or second DNS resolution after the check.
  const base=modelEndpoint(task.binding.endpoint).replace(/\/$/,'');
  const response=await new Promise<IncomingMessage>((resolve,fail)=>{
    const call=https.request(base+'/chat/completions',{
      method:'POST',agent:false,signal,family:4,rejectUnauthorized:true,
      lookup(host,options,done) {
        lookup(host,{family:4},(error,address)=>{
          if (error || blocked.check(address)) return done(new Error('Destination unavailable'),'',4);
          done(null,address,4);
        });
      },
      headers:{Authorization:'Bearer '+key,'Content-Type':'application/json',Accept:'text/event-stream',
        'Content-Length':Buffer.byteLength(body)},
    },resolve);
    call.on('error',fail);
    call.end(body);
  });
  const bytes=await bounded(response,2097152);
  if (response.statusCode!==200) {
    let code;
    try {code=string(record(record(JSON.parse(bytes.toString('utf8'))).error).code);}
    catch { /* Unknown provider error payloads are discarded. */ }
    const {reason}=classifyModelFailure(response.statusCode??null,code);
    return reject(reason,'The provider refused or interrupted the request',502);
  }
  if (!/^text\/event-stream(?:;|$)/i.test(response.headers['content-type']??'') || bytes.includes(key))
    reject('MODEL_PROTOCOL','Invalid response type or unsafe provider output');
  readChatStream(task,body,bytes,history,observed);
  return bytes;
}

/** A protected one-shot metadata check. Never generate text, forward user
 * content, accept caller URLs, follow redirects or return the response body.
 * A pre-existing protocol/stream/tool verification remains mandatory. */
export function profileMetadataEndpoint(binding:OpenCodeTask['binding']){
  if(binding.protocol!=='openai-chat'||!/^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$/.test(binding.observedModel))
    reject('PROFILE_CHECK','A bounded OpenAI-compatible metadata check is required',409);
  return modelEndpoint(binding.endpoint).replace(/\/$/,'')+'/models/'+encodeURIComponent(binding.observedModel);
}

type CheckTask=Pick<OpenCodeTask,'projectId'|'role'|'scope'|'binding'>;

// Direct one-shot TLS for both modes. There is deliberately no fallback,
// redirect handler, connection pool, SDK retry policy or client-supplied URL.
function checkRequest(endpoint:string,key:string,timeoutMs:number,body?:string){
  if(!Number.isSafeInteger(timeoutMs)||timeoutMs<1)reject('PROFILE_GRANT','Expired check permission',403);
  return new Promise<IncomingMessage>((resolve,fail)=>{
    const req=https.request(endpoint,{method:body===undefined?'GET':'POST',agent:false,family:4,rejectUnauthorized:true,
      signal:AbortSignal.timeout(timeoutMs),
      lookup(host,options,done){
        lookup(host,{family:4},(error,address)=>{
          if(error||blocked.check(address))return done(new Error('Destination unavailable'),'',4);
          done(null,address,4);
        });
      },headers:{Authorization:'Bearer '+key,Accept:'application/json',
        ...(body===undefined?{}:{'Content-Type':'application/json','Content-Length':Buffer.byteLength(body)})}},resolve);
    req.on('error',fail);
    if(body===undefined)req.end();else req.end(body);
  });
}

export const echoLimits=Object.freeze({maxRequests:1,maxOutputTokens:64,timeoutMs:45000,maxCostMicros:null});
const noUsage={inputTokens:null,outputTokens:null,tokens:null,costMicros:null} as const;
const emptyObservation={...noUsage,observedModel:null,providerRequestDigest:null,responseDigest:null};
function positive(n:unknown):n is number{return typeof n==='number'&&Number.isSafeInteger(n)&&n>0;}

async function observeEcho(response:IncomingMessage,key:string,nonce:string,expected:string){
  const http=response.statusCode??0;
  const unknown={...emptyObservation,http,status:'UNRESOLVED'} as const;
  if(http!==200||!/^application\/json(?:;|$)/i.test(response.headers['content-type']??'')){
    response.destroy();
    // Definitive refusals consume the check. Transport failures may have
    // generated a bill and must stay open for independent reconciliation.
    return http>=300&&http<500&&http!==408?{...unknown,status:'REJECTED' as const}:unknown;
  }
  const bytes=await bounded(response,65536);
  if(bytes.includes(key))return unknown;
  try{
    const data=record(JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes)));
    if(canonical(data).includes(key)||typeof data.id!=='string'||!/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(data.id)||
       data.id===nonce||data.object!=='chat.completion'||data.error!=null)return unknown;
    const receipt={...unknown,responseDigest:byteDigest(bytes),providerRequestDigest:byteDigest(data.id)};
    if(!data.usage||typeof data.usage!=='object'||Array.isArray(data.usage))return receipt;
    const usage=record(data.usage);
    const {prompt_tokens:inputTokens,completion_tokens:outputTokens,total_tokens:tokens}=usage;
    if(!positive(inputTokens)||!positive(outputTokens)||!positive(tokens)||inputTokens+outputTokens!==tokens)return receipt;
    // Preserve real usage even when the provider violated the output limit,
    // returned another model, or failed the synthetic challenge.
    const result={...receipt,status:'REJECTED' as const,inputTokens,outputTokens,tokens,
      observedModel:data.model===expected?expected:null};
    if(!result.observedModel||outputTokens>echoLimits.maxOutputTokens||
       !Array.isArray(data.choices)||data.choices.length!==1)return result;
    const choice=data.choices[0],message=choice?.message;
    if(choice?.index!==0||choice.finish_reason!=='stop'||message?.role!=='assistant'||message.content!==nonce||
       message.tool_calls!=null||message.function_call!=null||message.refusal!=null)return result;
    return {...result,status:'VERIFIED' as const};
  }catch{return unknown;}
}

/** Only the two digests leave this closure before the durable one-shot claim.
 * The message is generated here, never taken from the caller or the project. */
export function preparePaidEcho(root:string,actor:Principal,task:CheckTask){
  const {binding,projectId,role,scope}=task;
  if(binding.protocol!=='openai-chat')reject('PROFILE_CHECK','OpenAI chat protocol required',409);
  const endpoint=modelEndpoint(binding.endpoint).replace(/\/$/,'')+'/chat/completions';
  const nonce=randomBytes(16).toString('hex');
  // PROFILE-ECHO-02 reserves the short echo budget for the literal reply.
  // Include the route-specific option before hashing the bytes for the ledger.
  const disableThinking=binding.provider==='zhipu' && binding.model==='glm-4.7' &&
    binding.observedModel==='glm-4.7' && endpoint==='https://open.bigmodel.cn/api/coding/paas/v4/chat/completions';
  const body=JSON.stringify({model:binding.model,messages:[{role:'user',content:'Reply with exactly: '+nonce}],
    max_tokens:echoLimits.maxOutputTokens,stream:false,
    ...(disableThinking?{thinking:{type:'disabled'}}:{})});
  let spent=false;
  async function dispatch(authorizeOnce:()=>number){
    if(spent)reject('RECONCILE_REQUIRED','Read the original check',409);
    spent=true;
    let result:Awaited<ReturnType<typeof observeEcho>>|undefined;
    await new ModelKeyBroker(root,binding.workspaceId).withKey(actor,projectId,role,scope,binding,async key=>{
      const timeout=Math.min(echoLimits.timeoutMs,authorizeOnce()-Date.now());
      result=await observeEcho(await checkRequest(endpoint,key,timeout,body),key,nonce,binding.observedModel);
    });
    return result??reject('PROFILE_CHECK','Missing connection evidence',409);
  }
  return {requestDigest:byteDigest(body),challengeDigest:byteDigest(nonce),dispatch};
}

export async function checkProfileConnection(root:string,actor:Principal,task:CheckTask,
                                             authorizeOnce:()=>number){
  const {projectId,role,scope,binding}=task;
  const endpoint=profileMetadataEndpoint(binding);
  let result:{status:'VERIFIED'|'REJECTED';responseDigest:string|null;http:number}|undefined;
  await new ModelKeyBroker(root,binding.workspaceId).withKey(actor,projectId,role,scope,binding,async key=>{
    const timeoutMs=Math.min(10000,authorizeOnce()-Date.now());
    const response=await checkRequest(endpoint,key,timeoutMs);
    const http=response.statusCode??0;
    if(!http)reject('PROFILE_CHECK','No provider response',409);
    result={status:'REJECTED',responseDigest:null,http};
    if(http!==200||!/^application\/json(?:;|$)/i.test(response.headers['content-type']??'')){
      response.destroy();
      return;
    }
    const body=await bounded(response,65536);
    if(body.includes(key))return;
    try{
      if(record(JSON.parse(body.toString('utf8'))).id===binding.observedModel)
        result={status:'VERIFIED',responseDigest:byteDigest(body),http};
    }catch{ /* Completed but malformed responses cannot establish model identity. */ }
  });
  return result??reject('PROFILE_CHECK','Missing connection evidence',409);
}

function total(calls:ProviderCall[]) {
  if (!calls.length) return null;
  let count=0;
  for (const call of calls) {
    if (call.tokens===null || !Number.isSafeInteger(count+call.tokens)) return null;
    count+=call.tokens;
  }
  return count;
}

function synchronous(result:unknown) {
  if (result!==undefined) reject('WORKER_AUTHORITY','A synchronous committed service check is required',403);
}

function journal(effect:()=>void) {
  try {synchronous(effect());}
  catch {reject('WORKER_JOURNAL','Reconcile the original worker journal before continuing',409);}
}

function providerBridge(root:string,actor:Principal,task:OpenCodeTask,intent:OpenCodeIntent,
                        broker:ModelKeyBroker,hooks:WorkerHooks,signal:AbortSignal) {
  const calls:ProviderCall[]=[], history:ChatHistory=[];
  const ticket=randomBytes(32).toString('hex'), expected=Buffer.from('Bearer '+ticket);
  let busy=false,unaccounted=false,port=0,reason:string|null=null;
  const server=createServer({maxHeaderSize:8192,requestTimeout:10000},async (req,res)=>{
    const supplied=Buffer.from(req.headers.authorization??'');
    if (supplied.length!==expected.length || !timingSafeEqual(supplied,expected) ||
        req.headers.host!=='127.0.0.1:'+port || req.method!=='POST' || req.url!=='/v1/chat/completions') {
      res.writeHead(403).end();return;
    }
    if (busy || reason || signal.aborted || calls.length>=task.maxCalls) {
      reason??='MODEL_LIMIT';res.writeHead(403).end();return;
    }
    busy=true;
    try {
      const raw=await bounded(req,262144);
      const remaining=calls.length ? total(calls) : 0;
      if (remaining===null || raw.includes(ticket)) reject('MODEL_LIMIT','Invalid model exchange');
      const body=checkedChatBody(task,raw,task.maxTokens-remaining,history);
      const requestDigest=byteDigest(body);
      if (body.includes(root) || body.includes(task.directory) || calls.some(call=>call.requestDigest===requestDigest) ||
          signal.aborted || Date.now()>=task.deadlineMs || reason)
        reject('MODEL_RECONCILE','The original provider exchange must be reconciled',409);
      synchronous(hooks.authorize(intent,'exchange'));
      await broker.withKey(actor,task.projectId,task.role,task.scope,task.binding,async key=>{
        if (body.includes(key)) reject('MODEL_DATA','Credential detected in model request');
        try {
          const sequence=calls.length+1;
          journal(()=>hooks.sending(intent,sequence,requestDigest));
          if (signal.aborted || Date.now()>=task.deadlineMs)
            reject('MODEL_RECONCILE','Reconcile the expired request before continuing',409);
          unaccounted=true;
          const bytes=await sendChat(task,body,key,signal,history,call=>{
            if (calls.some(c=>c.requestId===call.requestId)) reject('MODEL_RECONCILE','Duplicate provider receipt');
            calls.push(call);
            journal(()=>hooks.received(intent,sequence,call));
            unaccounted=false;
          });
          if (reason || (total(calls)??0)>task.maxTokens)
            reject('MODEL_LIMIT','Model reservation exceeded');
          res.writeHead(200,{'Content-Type':'text/event-stream'}).end(bytes);
        } catch (error) {
          reason=error instanceof ServiceError?error.code:'TRANSPORT_FAILURE';
          throw error;
        }
      });
    } catch (error) {
      reason??=error instanceof ServiceError?error.code:'MODEL_RECONCILE';
      if (!res.headersSent) res.writeHead(403).end();
    } finally { busy=false; }
  });
  server.on('error',()=>{reason='TRANSPORT_FAILURE';});
  return {
    calls,ticket,
    get tokens() {return unaccounted?null:total(calls);},
    get reason() {return busy?'TRANSPORT_FAILURE':reason;},
    listen:()=>new Promise<number>((resolve,fail)=>{
      server.once('error',fail);
      server.listen(0,'127.0.0.1',()=>{
        const address=server.address();
        if (!address || typeof address==='string') return fail(new Error('Loopback unavailable'));
        port=address.port;resolve(port);
      });
    }),
    close(){server.close();server.closeAllConnections();},
  };
}

function stage(root:string,home:string,task:OpenCodeTask,intent:OpenCodeIntent,port:number,ticket:string) {
  const binary=join(home,'opencode'), profile=join(home,'worker.sb');
  const config=join(home,'config'), cache=join(home,'cache'), data=join(home,'data');
  const state=join(home,'state'), tmp=join(home,'tmp');
  for (const name of [config,join(config,'opencode'),cache,data,state,tmp]) mkdirSync(name,{mode:0o700});
  const pin=record(readPrivateJson(join(root,'opencode.json')));
  const source=string(pin.path,4096);
  if (valueDigest({workspaceId:pin.workspaceId,path:source,version:pin.version,digest:pin.digest,origin:pin.origin})
      !==intent.qualificationDigest || pin.qualificationDigest!==intent.qualificationDigest)
    reject('EXECUTOR_CHANGED','The qualified executable registration changed before launch',409);
  copyFileSync(source,binary,constants.COPYFILE_EXCL|constants.COPYFILE_FICLONE);
  chmodSync(binary,0o500);
  if (byteDigest(readFileSync(binary))!==intent.binaryDigest) reject('EXECUTOR_CHANGED','Binary changed before launch');
  const {provider,model}=task.binding;
  const permissions=(paths:string[])=>{
    const entries:Record<string,string>={'*':'deny'};
    for (const name of paths) {
      const absolute=join(task.directory,name);
      const suffix=lstatSync(absolute,{throwIfNoEntry:false})?.isDirectory()?'/**':'';
      entries[name+suffix]='allow';
      entries[absolute.slice(1)+suffix]='allow';
    }
    return entries;
  };
  const canRead=task.role.tools.includes('read') && task.scope.dataClasses.includes('source');
  const settings={
    model:provider+'/'+model,small_model:provider+'/'+model,enabled_providers:[provider],
    provider:{[provider]:{npm:'@ai-sdk/openai-compatible',name:provider,
      options:{baseURL:'http://127.0.0.1:'+port+'/v1',apiKey:'{env:RUNTIME_MODEL_BRIDGE}',includeUsage:true},
      models:{[model]:{name:model}}}},
    permission:{'*':'deny',read:permissions(canRead?task.role.paths:[]),
                edit:permissions(task.writePaths)},
    mcp:{},plugin:[],share:'disabled',autoupdate:false,compaction:{auto:false,prune:false},
  };
  // OpenCode initializes this file on first launch. The child must never
  // need write access to its configuration.
  writeFileSync(join(config,'opencode','.gitignore'),'*\n',{mode:0o400,flag:'wx'});
  writeFileSync(join(config,'opencode','opencode.json'),JSON.stringify(settings),{mode:0o400,flag:'wx'});
  const allow=(action:string,path:string)=>{
    const absolute=join(task.directory,path);
    const rule=lstatSync(absolute,{throwIfNoEntry:false})?.isDirectory()?'subpath':'literal';
    return '(allow '+action+' ('+rule+' '+JSON.stringify(absolute)+'))';
  };
  // Resolve the single system table. A version wildcard in the sandbox
  // would also admit additional files introduced after this check.
  const tables=readdirSync('/usr/share/icu').filter(name=>/^icudt[0-9]+l[.]dat$/.test(name));
  if (tables.length!==1) reject('WORKER_UNAVAILABLE','Expected one macOS ICU table',409);
  const icu=join('/usr/share/icu',tables[0]!);
  const info=lstatSync(icu);
  if (!info.isFile() || info.uid!==0 || (info.mode&0o022))
    reject('WORKER_UNAVAILABLE','Expected a protected macOS ICU table',409);
  const q=JSON.stringify;
  const rules=[
    '(version 1)','(deny default)',
    '(allow process-exec (literal '+q(binary)+'))',
    '(allow sysctl-read)',
    // Bun loads the system ICU table before parsing the task. Darwin getcwd
    // needs the exact task directory, not read access to any of its files.
    '(allow file-read* (literal '+q(icu)+'))',
    '(allow file-read-data (literal '+q(task.directory)+'))',
    '(allow file-read* (literal "/") (subpath "/System/Library") (subpath "/usr/lib") (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random") (subpath "/private/var/db/timezone") (subpath '+q(home)+'))',
    '(allow file-read-metadata (subpath '+q(task.directory)+'))',
    '(allow file-write-data (literal "/dev/null"))',
    '(allow network-outbound (remote tcp "localhost:'+port+'"))',
    ...[cache,data,state,tmp].map(p=>'(allow file-write* (subpath '+q(p)+'))'),
    ...(canRead?task.role.paths.map(p=>allow('file-read*',p)):[]),
    ...task.writePaths.map(p=>allow('file-write*',p)),
    // A service registration above the task is not a project configuration.
    '(deny file-read* (with errno 2) (literal '+q(join(root,'opencode.json'))+'))',
    '(deny file-read-metadata (with errno 2) (literal '+q(join(root,'opencode.json'))+'))',
  ];
  writeFileSync(profile,rules.join('\n')+'\n',{mode:0o400,flag:'wx'});
  const env={
    HOME:home,XDG_CONFIG_HOME:config,XDG_CACHE_HOME:cache,XDG_DATA_HOME:data,XDG_STATE_HOME:state,
    TMPDIR:tmp,PATH:'/usr/bin:/bin',TERM:'dumb',RUNTIME_MODEL_BRIDGE:ticket,
    OPENCODE_DISABLE_AUTOUPDATE:'1',OPENCODE_DISABLE_MODELS_FETCH:'1',OPENCODE_DISABLE_PROJECT_CONFIG:'1',
    OPENCODE_DISABLE_CLAUDE_CODE:'1',OPENCODE_DISABLE_DEFAULT_PLUGINS:'1',OPENCODE_DISABLE_EXTERNAL_SKILLS:'1',
  };
  return {env,args:['-f',profile,binary,...openCodeArgs(task)]};
}

/** A PID alone can name a different process after a restart. Compare the
 * kernel-reported start time, process group and the original operation title.
 * An unavailable match never establishes completion or permission to kill. */
export function openCodeProcessDigest(pid:number,intent:OpenCodeIntent):string|null {
  if (!Number.isSafeInteger(pid) || pid<1) return null;
  try {
    const line=execFileSync('/bin/ps',['-ww','-p',String(pid),'-o','lstart=,pgid=,ucomm=,command='],{
      env:{PATH:'/bin:/usr/bin',LC_ALL:'C'},stdio:['ignore','pipe','ignore'],timeout:1500,
      maxBuffer:16384,encoding:'utf8',
    }).trim();
    const parts=/^(.{24})\s+([0-9]+)\s+opencode\s+(.+)$/.exec(line);
    if (!parts || Number(parts[2])!==pid ||
        !parts[3].includes(' run --pure --format json --title runtime-'+intent.operationId+' --dir ')) return null;
    return valueDigest({pid,start:parts[1],intentDigest:intent.digest});
  } catch { return null; }
}

async function launch(task:OpenCodeTask,intent:OpenCodeIntent,staged:ReturnType<typeof stage>,
                      hooks:WorkerHooks,bridge:ReturnType<typeof providerBridge>,abort:AbortController) {
  const child=spawn('/usr/bin/sandbox-exec',staged.args,{shell:false,detached:true,cwd:task.directory,
    env:staged.env,stdio:['pipe','pipe','pipe']});
  const pid=child.pid??null, chunks:Buffer[]=[], errors=createHash('sha256');
  let size=0, reason:string|null=null,processDigest:string|null=null;
  const stop=(why:string)=>{
    reason??=why;
    abort.abort();
    if (child.exitCode===null && child.signalCode===null) child.kill('SIGKILL');
  };
  child.on('error',()=>{reason??='WORKER_PROCESS';});
  child.stdin.on('error',()=>stop('WORKER_INPUT'));
  const decoder=new StringDecoder('utf8');
  let pending='',sessionId:string|null=null;
  const observeSession=(line:string)=>{
    if (!line) return;
    try {
      const id=eventSession(line);
      if (sessionId===null) {
        sessionId=id;
        synchronous(hooks.session(intent,id));
      } else if (id!==sessionId) stop('EXECUTOR_SESSION');
    } catch {stop('EXECUTOR_SESSION');}
  };
  const collect=(buf:Buffer,out:boolean)=>{
    if ((size+=buf.length)>2097152) stop('WORKER_LIMIT');
    else if (out) {
      chunks.push(buf);
      const lines=(pending+decoder.write(buf)).split(/\r?\n/);
      pending=lines.pop()!;
      for (const line of lines) observeSession(line);
    }
    else errors.update(buf);
  };
  child.stdout.on('data',chunk=>collect(chunk,true));
  child.stderr.on('data',chunk=>collect(chunk,false));
  const closed=new Promise<number|null>(resolve=>child.once('close',resolve));
  const timer=setTimeout(()=>stop('WORKER_TIMEOUT'),Math.max(1,task.deadlineMs-Date.now()));
  try {
    // sandbox-exec already carries the full OpenCode argv. Wait for exec
    // on this child before recording a worker identity or sending the input.
    const until=Math.min(task.deadlineMs,Date.now()+1500);
    while (pid!==null && !reason && child.exitCode===null && child.signalCode===null && Date.now()<until) {
      processDigest=openCodeProcessDigest(pid,intent);
      if (processDigest) break;
      await new Promise<void>(resolve=>setTimeout(resolve,10));
    }
    if (Date.now()>=task.deadlineMs) stop('WORKER_TIMEOUT');
    else if (pid===null || !processDigest || reason) stop('WORKER_IDENTITY');
    else {
      synchronous(hooks.started(intent,pid,processDigest));
      child.stdin.end(task.prompt);
    }
  } catch {stop('WORKER_AUTHORITY');}
  const exit=await closed;
  clearTimeout(timer);
  observeSession(pending+decoder.end());
  reason??=bridge.reason??(exit===null?'WORKER_SIGNAL':null);
  const calls=bridge.calls.slice(), output=Buffer.concat(chunks);
  let resultDigest:string|null=null;
  if (!reason && exit===0) {
    try {
      const receipt=readOpenCodeOutput(task,output);
      if (sessionId!==receipt.sessionId) reject('EXECUTOR_SESSION','Session receipt mismatch');
      if (!calls.length) reason='MODEL_RECEIPT_MISSING';
      else resultDigest=receipt.resultDigest;
    } catch {reason='WORKER_OUTPUT';}
  }
  const state:WorkerReceipt['state']=reason || exit===null?'UNKNOWN':exit===0?'SUBMITTED':'FAILED';
  const receipt={
    operationId:intent.operationId,attemptId:intent.attemptId,generation:intent.generation,
    state,pid,processDigest,sessionId,exit,resultDigest,reason:reason??(state==='FAILED'?'WORKER_EXIT':null),tokens:bridge.tokens,
    costMicros:null,calls,independentlyVerified:false as const,
  };
  return {...receipt,sourceDigest:valueDigest({intentDigest:intent.digest,receipt,outputDigest:byteDigest(output),stderrDigest:errors.digest('hex')})};
}

export async function runOpenCode(root:string,actor:Principal,input:OpenCodeTask,pinned:OpenCodeIntent,
                                 hooks:WorkerHooks):Promise<WorkerReceipt> {
  if (process.platform!=='darwin') reject('WORKER_UNAVAILABLE','macOS process isolation is required',409);
  for (const name of ['authorize','started','session','sending','received'] as const) {
    if (typeof hooks[name]!=='function') reject('WORKER_AUTHORITY','Durable worker hooks required',403);
  }
  const task=structuredClone(input), intent=prepareOpenCode(root,task);
  if (valueDigest(intent)!==valueDigest(pinned))
    reject('EXECUTOR_CHANGED','Reconcile changes to the original execution binding',409);
  const broker=new ModelKeyBroker(root,task.workspaceId), abort=new AbortController();
  const verify=()=>{
    const current=broker.resolve(actor,task.projectId,task.role,task.scope);
    if (valueDigest(current)!==intent.bindingDigest || Date.now()>=intent.deadlineMs)
      reject('MODEL_CHANGED','Recheck the scoped model and worker deadline',409);
  };
  verify();
  const bridge=providerBridge(root,actor,task,intent,broker,hooks,abort.signal);
  let home:string|undefined;
  try {
    const port=await bridge.listen();
    home=mkdtempSync(join(root,'worker-'));
    const staged=stage(root,home,task,intent,port,bridge.ticket);
    verify();
    synchronous(hooks.authorize(intent,'launch'));
    return await launch(task,intent,staged,hooks,bridge,abort);
  } catch(error) {
    if (error instanceof ServiceError) throw error;
    return reject('WORKER_UNAVAILABLE','Reconcile the protected worker before continuing',503);
  } finally {
    abort.abort();
    bridge.close();
    // Only the fresh worker home is disposable. Never traverse the worktree
    // or delete service state in response to a submitted result.
    if (home) {
      try {rmSync(home,{recursive:true,force:true});}
      catch { /* A private residual home cannot be reused by another worker. */ }
    }
  }
}
