// The service supplies the isolated worktree, reservations and active model
// binding. Neither a command line nor an executable path is a project option.
import { closeSync, constants, fstatSync, lstatSync, openSync, readFileSync, realpathSync } from 'node:fs';
import { basename, dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { byteDigest, valueDigest } from '../lifecycle/base.js';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { canonical, exact, record, reject, ServiceError, slug, string } from '../server/errors.js';
import { readPrivateJson } from '../server/security.js';
import { type ModelBinding, type ModelScope, type RoleProfile, validateRole, modelContext, modelDataClasses, rolePath } from './profiles.js';

export interface OpenCodeTask {
  workspaceId:string; projectId:string; instanceId:string; taskId:string;
  attemptId:string; operationId:string; generation:number; deadlineMs:number;
  role:RoleProfile; scope:ModelScope; binding:ModelBinding;
  directory:string; writePaths:string[]; prompt:string; maxCalls:number; maxTokens:number;
}

export interface ProviderCall {
  requestId:string; model:string; identityId:string; tokens:number|null; costMicros:null;
  requestDigest:string; responseDigest:string;
}

function inaccessible():never {
  return reject('UNSAFE_EXECUTOR','An isolated, locally qualified OpenCode binary is required',409);
}

// Admission checks the protected registration and file metadata. The complete
// content digest is still checked when preparing the intent and again at launch.
function registeredBinary(root:string, workspaceId:string) {
  try {
    const dir=lstatSync(root);
    if (realpathSync.native(root)!==root || !dir.isDirectory() || (dir.mode&0o777)!==0o700 ||
        dir.uid!==process.getuid?.()) inaccessible();
    const registration=join(root,'opencode.json');
    if (!lstatSync(registration,{throwIfNoEntry:false})) return null;
    const pin=record(readPrivateJson(registration));
    exact(pin,['schema','workspaceId','origin','path','version','digest','qualificationDigest']);
    const path=string(pin.path,4096), version=string(pin.version,64), digest=string(pin.digest,71);
    const origin='npm:opencode-darwin-'+process.arch+'@'+version;
    if (pin.schema!=='runtime-opencode/v1' || pin.workspaceId!==workspaceId ||
        pin.origin!==origin || !/^\d+\.\d+\.\d+$/.test(version) || !/^sha256:[0-9a-f]{64}$/.test(digest) ||
        basename(path)!=='opencode' || resolve(path)!==path) inaccessible();
    if (pin.qualificationDigest!==valueDigest({workspaceId,path,version,digest,origin}))
      reject('EXECUTOR_CHANGED','Requalify the executable origin, digest and version before launch',409);
    const file=lstatSync(path,{throwIfNoEntry:false});
    if (!file) return null;
    if (!file.isFile() || realpathSync.native(path)!==path || file.nlink!==1 || (file.mode&0o6022) || !(file.mode&0o111) ||
        (file.uid!==0 && file.uid!==process.getuid?.()) || file.size<1 || file.size>536870912) inaccessible();
    return {path,version,digest,qualificationDigest:String(pin.qualificationDigest)};
  } catch(error) {
    if (error instanceof ServiceError) throw error;
    return inaccessible();
  }
}

export function openCodeAvailable(root:string, workspaceId:string):boolean {
  return registeredBinary(root,workspaceId)!==null;
}

function qualifiedBinary(root:string, workspaceId:string) {
  const pin=registeredBinary(root,workspaceId);
  if (!pin) return reject('MISSING_OPENCODE','Register the approved OpenCode executable before dispatch',409);
  if (byteDigest(readFileSync(pin.path))!==pin.digest)
    reject('EXECUTOR_CHANGED','Requalify the executable origin, digest and version before launch',409);
  return pin;
}

export function openCodeArgs(task:OpenCodeTask):string[] {
  return ['run','--pure','--format','json','--title','runtime-'+task.operationId,
    '--dir',task.directory,'--model',task.binding.provider+'/'+task.binding.model];
}

function includes(paths:string[],path:string) {
  return paths.some(scope=>path===scope || path.startsWith(scope+'/'));
}

function checkTree(task:OpenCodeTask,root:string) {
  const directory=string(task.directory,4096), tree=lstatSync(directory,{bigint:true});
  if (!isAbsolute(directory) || directory==='/' || realpathSync.native(directory)!==directory ||
      !tree.isDirectory() || tree.uid!==BigInt(process.getuid!()) || (tree.mode&0o022n)!==0n ||
      directory===root || root.startsWith(directory+'/'))
    reject('UNSAFE_WORKSPACE','Use a separate, task-owned worktree');
  if (!Array.isArray(task.writePaths) || task.writePaths.length>64 ||
      new Set(task.writePaths).size!==task.writePaths.length ||
      task.writePaths.some(p=>!includes(task.role.paths,string(p,512))) ||
      (task.writePaths.length && !task.role.tools.some(t=>t==='edit'||t==='write')))
    reject('PATH_AUTHORITY','Requested writes exceed the role',403);
  validateRole({...task.role,paths:task.writePaths,tools:[]});
  for (const path of new Set([...task.role.paths,...task.writePaths])) {
    const absolute=join(directory,path);
    let stat;
    try {stat=lstatSync(absolute);}
    catch (error) {
      if ((error as NodeJS.ErrnoException).code!=='ENOENT' || !includes(task.writePaths,path) ||
          realpathSync.native(dirname(absolute))!==dirname(absolute)) inaccessible();
      continue;
    }
    if (realpathSync.native(absolute)!==absolute || (!stat.isDirectory() && (!stat.isFile() || stat.nlink!==1)))
      reject('UNSAFE_WORKSPACE','Task paths must be local directories or unlinked regular files');
  }
  return valueDigest({directory,device:String(tree.dev),inode:String(tree.ino),writePaths:task.writePaths});
}

export function safeModelText(text:string):boolean {
  return !containsInlineSecret(text) &&
    !/-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:api[_-]?key|password|secret|authorization|access[_-]?token)\s*[:=]/i.test(text);
}

/** Capture before claiming. Recompute the same intent immediately before the
 * restricted worker starts. Only digests, never prompt, paths or raw args,
 * are exposed in the operation record. */
export function prepareOpenCode(root:string,task:OpenCodeTask) {
  try {
    const ids=['workspaceId','projectId','instanceId','taskId','attemptId','operationId'] as const;
    exact(record(task),[...ids,'generation','deadlineMs','role','scope','binding','directory','writePaths',
      'prompt','maxCalls','maxTokens']);
    for (const id of ids) slug(task[id]);
    const role=validateRole(task.role), b=task.binding;
    if (role.route!=='opencode' || b.protocol!=='openai-chat' || b.authentication!=='apiKey' ||
        b.credentialSource!=='scopedReference' || b.workspaceId!==task.workspaceId ||
        b.projectId!==task.projectId || b.roleId!==role.id || b.profileId!==role.profileId ||
        b.roleDigest!==valueDigest(role) || b.scopeDigest!==valueDigest(task.scope))
      reject('EXECUTOR_SCOPE','Expected a verified scoped OpenCode task',403);
    modelDataClasses(task.scope.dataClasses);
    for (const number of [task.generation,task.deadlineMs,task.maxCalls,task.maxTokens])
      if (!Number.isSafeInteger(number) || number<1) reject('EXECUTOR_LIMIT','Finite worker limits are required');
    if (task.maxCalls>64 || task.deadlineMs<=Date.now() || task.deadlineMs-Date.now()>2147483647)
      reject('EXECUTOR_LIMIT','Call limit or worker deadline exceeded');
    if (typeof task.prompt!=='string' || !task.prompt.trim() || Buffer.byteLength(task.prompt)>65536 ||
        !safeModelText(task.prompt) || task.prompt.includes(root))
      reject('EXECUTOR_INPUT','Use bounded, minimized model input without credentials');
    const workspaceDigest=checkTree(task,root), pin=qualifiedBinary(root,task.workspaceId);
    if (pin.path.startsWith(task.directory+'/')) inaccessible();
    const intent={
      schema:'runtime-opencode-intent/v1', program:'opencode',command:'run',version:pin.version,
      binaryDigest:pin.digest,qualificationDigest:pin.qualificationDigest,
      workspaceId:task.workspaceId,projectId:task.projectId,instanceId:task.instanceId,taskId:task.taskId,
      roleId:role.id,attemptId:task.attemptId,operationId:task.operationId,generation:task.generation,
      deadlineMs:task.deadlineMs,workspaceDigest,inputDigest:byteDigest(task.prompt),
      scopeDigest:valueDigest({role,scope:task.scope,maxCalls:task.maxCalls,maxTokens:task.maxTokens}),
      bindingDigest:valueDigest(b),argumentDigest:valueDigest(openCodeArgs(task)),
    } as const;
    return Object.freeze({...intent,digest:valueDigest(intent)});
  } catch(error) {
    if (error instanceof ServiceError) throw error;
    return inaccessible();
  }
}
export type OpenCodeIntent=ReturnType<typeof prepareOpenCode>;

export function checkTool(task:OpenCodeTask,tool:unknown,file:unknown) {
  const name=slug(tool), input=string(file,4096);
  const path=rolePath(isAbsolute(input)?relative(task.directory,input):input);
  if (!task.role.tools.includes(name) || !['read','write','edit'].includes(name) ||
      resolve(task.directory,path)!==resolve(task.directory,input) ||
      !includes(task.role.paths,path) || (name!=='read' && !includes(task.writePaths,path)))
    reject('TOOL_DENIED','The requested tool or path exceeds this task',403);
  return path;
}

function opaque(value:unknown) {
  const id=string(value,128);
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(id) || containsInlineSecret(id))
    reject('INVALID_EXECUTOR_ID','An opaque non-secret reference is required');
  return id;
}

function json(text:string):Record<string,unknown> {
  try { return record(JSON.parse(text)); }
  catch { return reject('MODEL_PROTOCOL','Invalid response from the execution adapter',409); }
}

interface IssuedTool {
  id:string; name:string; args:Record<string,unknown>;
  result?:{digest:string;content:string};
}
interface ChatTurn { content:string; reasoning:string; tools:IssuedTool[]; }
// In-memory only, private to one worker. Never include message or tool text
// in the provider receipt, logs, operation journal or persistent service state.
export type ChatHistory=ChatTurn[];

function messageText(value:unknown):string {
  if (typeof value==='string') return value;
  if (!Array.isArray(value)) return reject('MODEL_DATA','Text content required',403);
  return value.map(item=>{
    const part=record(item);exact(part,['type','text']);
    if (part.type!=='text' || typeof part.text!=='string') return reject('MODEL_DATA','Text content required',403);
    return part.text;
  }).join('');
}

function toolArgs(task:OpenCodeTask,name:string,args:unknown) {
  if (typeof args!=='string') return reject('MODEL_TOOL','Expected encoded tool arguments');
  const value=json(args);
  value.filePath=checkTool(task,name,value.filePath);
  if (name==='read') {
    if (!task.scope.dataClasses.includes('source')) reject('MODEL_DATA','Source transfer is not authorized',403);
    exact(value,['filePath'],['offset','limit']);
    for (const n of [value.offset,value.limit]) {
      if (n!==undefined && (!Number.isSafeInteger(n) || Number(n)<1))
        reject('MODEL_TOOL','Invalid read range');
    }
  } else if (name==='edit') {
    exact(value,['filePath','oldString','newString'],['replaceAll']);
    if (typeof value.oldString!=='string' || typeof value.newString!=='string' ||
        (value.replaceAll!==undefined && typeof value.replaceAll!=='boolean'))
      reject('MODEL_TOOL','Invalid edit request');
  } else {
    exact(value,['filePath','content']);
    if (typeof value.content!=='string') reject('MODEL_TOOL','Invalid write request');
  }
  return value;
}

// Derive the outbound text from an independently opened, scoped source file.
// Never copy CLI diagnostics, annotations or a model-provided classification.
function sourceReply(task:OpenCodeTask,args:Record<string,unknown>,reported:string):string {
  const path=checkTool(task,'read',args.filePath), file=join(task.directory,path);
  let fd:number|undefined;
  try {
    const before=lstatSync(file,{bigint:true});
    if (!before.isFile() || before.nlink!==1n || before.size>262144n || realpathSync.native(file)!==file)
      reject('MODEL_DATA','A bounded, unlinked source file is required',403);
    fd=openSync(file,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
    const unchanged=()=>{
      const s=fstatSync(fd!,{bigint:true});
      if (before.dev!==s.dev || before.ino!==s.ino || before.ctimeNs!==s.ctimeNs ||
          before.size!==s.size || realpathSync.native(file)!==file)
        reject('MODEL_DATA','The original source file changed during readback',409);
    };
    unchanged();
    const text=new TextDecoder('utf-8',{fatal:true}).decode(readFileSync(fd)).replaceAll('\r\n','\n');
    unchanged();
    const start=Number(args.offset??1)-1, limit=Math.min(2000,Number(args.limit??2000));
    const selected=text.split('\n').slice(start,start+limit).join('\n').replace(/\n$/,'');
    if (selected.includes('\0') || !safeModelText(selected)) reject('MODEL_DATA','Unsafe file content',403);
    const raw=reported.replaceAll('\r\n','\n').replace(/\n$/,'');
    if (raw!==selected) {
      // OpenCode also returns a path header and numbered lines. Verify each
      // visible line, then discard all framing instead of forwarding it.
      const numbered=raw.split('\n').flatMap(line=>{
        const match=/^\s*(?:<content>)?\s*(\d+)(?::|\|) (.*)$/.exec(line);
        return match?[{index:Number(match[1]),text:match[2]}]:[];
      });
      if (!numbered.length || numbered.some((line,index)=>line.index!==start+index+1) ||
          numbered.map(line=>line.text).join('\n')!==selected)
        reject('MODEL_DATA','Tool text differs from authorized source readback',403);
    }
    return modelContext(task.role,task.scope,[{path,text:selected,dataClass:'source'}])[0].text;
  } catch (error) {
    if (error instanceof ServiceError) throw error;
    return reject('MODEL_DATA','Cannot verify source readback',403);
  } finally {if (fd!==undefined) closeSync(fd);}
}

function checkedMessages(task:OpenCodeTask,messages:unknown[],history:ChatHistory) {
  let cursor=0;
  // The isolated CLI can prepend its own system prompt. Replace it with
  // Runtime's scoped instructions. Only the exact approved user text leaves.
  while (cursor<messages.length && record(messages[cursor]).role==='system') {
    const m=record(messages[cursor++]);exact(m,['role','content']);messageText(m.content);
  }
  const user=record(messages[cursor++]);exact(user,['role','content']);
  const prompt=messageText(user.content);
  if (user.role!=='user' || (prompt!==task.prompt && prompt!=='\n'+task.prompt))
    reject('MODEL_DATA','The approved task prompt is required on every turn',403);
  const result:Record<string,unknown>[]=[
    {role:'system',content:'Use only the provided repository tools with relative paths. No shell or subagents.'},
    {role:'user',content:task.prompt},
  ];
  for (const turn of history) {
    const m=record(messages[cursor++]);
    exact(m,['role','tool_calls'],['content','reasoning_content']);
    if (!turn.tools.length || m.role!=='assistant' || !Array.isArray(m.tool_calls) ||
        m.tool_calls.length!==turn.tools.length ||
        (m.content!=null && messageText(m.content)!==turn.content) ||
        (m.reasoning_content!=null && m.reasoning_content!==turn.reasoning))
      reject('MODEL_TOOL','Expected the original provider turn',403);
    const pending=new Map(turn.tools.map(t=>[t.id,t]));
    const matched=new Set<string>();
    const tool_calls=m.tool_calls.map(item=>{
      const call=record(item), fn=record(call.function), issued=pending.get(opaque(call.id));
      exact(call,['id','type','function']);exact(fn,['name','arguments']);
      if (!issued || matched.has(issued.id) || call.type!=='function' || fn.name!==issued.name ||
          valueDigest(toolArgs(task,issued.name,fn.arguments))!==valueDigest(issued.args))
        return reject('MODEL_TOOL','Expected a tool call from the original provider response',403);
      matched.add(issued.id);
      return {id:issued.id,type:'function',function:{name:issued.name,arguments:canonical(issued.args)}};
    });
    result.push({role:'assistant',content:turn.content||null,tool_calls,
      ...(m.reasoning_content==null?{}:{reasoning_content:turn.reasoning})});
    for (let n=0;n<turn.tools.length;n++) {
      const tool=record(messages[cursor++]);
      exact(tool,['role','tool_call_id','content'],['name']);
      const issued=pending.get(opaque(tool.tool_call_id));
      if (tool.role!=='tool' || !issued || (tool.name!==undefined && tool.name!==issued.name))
        reject('MODEL_TOOL','Expected a result for a pending tool call',403);
      const text=messageText(tool.content),digest=byteDigest(text);
      if (issued.result && issued.result.digest!==digest)
        reject('MODEL_TOOL','Previously observed tool text changed',403);
      // A write result can contain unrelated diagnostics. Do not transmit it
      // or treat a CLI status string as independent verification.
      issued.result??={digest,content:issued.name==='read'?sourceReply(task,issued.args,text):
        'Tool returned. Verify changes independently.'};
      result.push({role:'tool',tool_call_id:issued.id,content:issued.result.content});
      pending.delete(issued.id);
    }
  }
  if (cursor!==messages.length) reject('MODEL_DATA','Unbound chat history or tool output',403);
  return result;
}

function toolDefinition(task:OpenCodeTask,value:unknown) {
  const t=record(value),name=slug(record(t.function).name);
  if (t.type!=='function' || !task.role.tools.includes(name) || !['read','edit','write'].includes(name))
    reject('TOOL_DENIED','Unsupported tool declaration',403);
  // Keep the OpenAI-compatible tool schema, never client-provided free text.
  const text={type:'string'},integer={type:'integer',minimum:1};
  const fields=name==='read'?{offset:integer,limit:integer}:name==='edit'?
    {oldString:text,newString:text,replaceAll:{type:'boolean'}}:{content:text};
  const required=name==='read'?['filePath']:name==='edit'?['filePath','oldString','newString']:['filePath','content'];
  return {type:'function',function:{name,description:name+' a repository file by relative path',
    parameters:{type:'object',properties:{filePath:text,...fields},required,additionalProperties:false}}};
}

/** Serialize only approved values. Child-provided instructions, model options,
 * tool schemas, prior replies and arbitrary user text cannot widen egress. */
export function checkedChatBody(task:OpenCodeTask,body:Buffer,remaining:number,history:ChatHistory=[]):string {
  if (body.length>262144 || !Number.isSafeInteger(remaining) || remaining<=0)
    reject('MODEL_LIMIT','Model input or remaining token limit exceeded');
  const input=json(body.toString('utf8'));
  exact(input,['model','stream','messages'],['tools','tool_choice','temperature','top_p','max_tokens',
    'max_completion_tokens','stream_options','parallel_tool_calls','reasoning_effort','frequency_penalty',
    'presence_penalty','stop','seed']);
  if (input.model!==task.binding.model || input.stream!==true || !Array.isArray(input.messages) ||
      !input.messages.length || (input.reasoning_effort!==undefined && input.reasoning_effort!==task.binding.reasoning))
    reject('MODEL_SCOPE','Model, reasoning, messages or stream is outside the approved scope',403);
  modelDataClasses(task.scope.dataClasses);
  const messages=checkedMessages(task,input.messages,history);
  const tools=input.tools??[];
  if (!Array.isArray(tools) || tools.length>3) reject('TOOL_DENIED','Unexpected tool request',403);
  // OpenCode 1.19 advertises edit and write as a pair under one permission.
  // Drop the ungranted partner before building the provider's tool schemas.
  // A standalone ungranted declaration or a call still fails closed.
  const names=tools.map(t=>{
    if (record(t).type!=='function') reject('TOOL_DENIED','Unexpected tool type',403);
    return slug(record(record(t).function).name);
  });
  if (new Set(names).size!==names.length) reject('TOOL_DENIED','Duplicate tool declaration',403);
  const paired=names.includes('edit') && names.includes('write') &&
    task.role.tools.some(t=>t==='edit'||t==='write');
  const declared=tools.filter((_,i)=>!paired || (names[i]!=='edit' && names[i]!=='write') ||
    task.role.tools.includes(names[i]!)).map(t=>toolDefinition(task,t)).filter(t=>
    t.function.name==='read'?task.scope.dataClasses.includes('source'):task.writePaths.length>0);
  if (input.max_tokens!==undefined && input.max_completion_tokens!==undefined)
    reject('MODEL_LIMIT','Ambiguous completion limit');
  const field=input.max_completion_tokens===undefined?'max_tokens':'max_completion_tokens';
  const requested=input[field]??remaining;
  if (!Number.isSafeInteger(requested) || Number(requested)<=0) reject('MODEL_LIMIT','Invalid completion limit');
  const wire=canonical({model:task.binding.model,stream:true,messages,...(declared.length?{tools:declared}:{}),
    [field]:Math.min(Number(requested),remaining),reasoning_effort:task.binding.reasoning,stream_options:{include_usage:true}});
  if (!safeModelText(wire)) reject('MODEL_DATA','Unsafe outbound content',403);
  return wire;
}

/** Validate the complete bounded SSE transaction before releasing any tool
 * invocation to the child. A partial stream is an unknown external effect. */
export function readChatStream(task:OpenCodeTask,body:string,raw:Buffer,history:ChatHistory=[],
                               observed?:(call:ProviderCall)=>void):ProviderCall {
  const calls=new Map<number,{id:string;name:string;args:string}>();
  let content='',reasoning='';
  let done=false,finished=false,id:string|undefined,tokens:number|null=null;
  for (const line of raw.toString('utf8').split(/\r?\n/)) {
    if (!line || line.startsWith(':')) continue;
    if (done || !line.startsWith('data:')) reject('MODEL_STREAM','Invalid event framing');
    const text=line.slice(5).trim();
    if (text==='[DONE]') {done=true;continue;}
    const v=json(text), requestId=opaque(v.id);
    if ((id!==undefined && id!==requestId) || v.model!==task.binding.observedModel || v.error)
      reject('MODEL_IDENTITY','Unexpected model or request identity in response');
    id=requestId;
    if (v.usage!=null) {
      const count=record(v.usage).total_tokens;
      if (count!=null) {
        if (!Number.isSafeInteger(count) || Number(count)<0 || (tokens!==null && count!==tokens))
          reject('MODEL_USAGE','Invalid or conflicting provider usage');
        tokens=Number(count);
      }
    }
    if (!Array.isArray(v.choices) || v.choices.length>1) reject('MODEL_STREAM','Invalid model choices');
    for (const choice of v.choices) {
      const c=record(choice), delta=record(c.delta);
      if (finished || c.index!==0 || delta.function_call) reject('MODEL_STREAM','Unexpected choice or function');
      if ((delta.content!=null && typeof delta.content!=='string') ||
          (delta.reasoning_content!=null && typeof delta.reasoning_content!=='string'))
        reject('MODEL_STREAM','Unexpected model text');
      content+=delta.content??'';
      reasoning+=delta.reasoning_content??'';
      if (delta.tool_calls!==undefined) {
        if (!Array.isArray(delta.tool_calls)) reject('MODEL_TOOL','Invalid tool response');
        for (const item of delta.tool_calls) {
          const t=record(item), f=record(t.function), index=Number(t.index);
          const part=calls.get(index);
          // Some providers repeat an empty ID and end arguments with null.
          // Neither can establish a new call or change an existing identity.
          const terminator=f.arguments===null && part?.name && !f.name;
          if (!Number.isSafeInteger(t.index) || index<0 || index>=64 ||
              (f.name!==undefined && typeof f.name!=='string') ||
              (!terminator && f.arguments!==undefined && typeof f.arguments!=='string'))
            reject('MODEL_TOOL','Invalid tool response');
          if ((t.type!=null && t.type!=='function') ||
              (part && t.id!=null && t.id!=='' && part.id!==t.id))
            reject('MODEL_TOOL','Conflicting tool identity');
          calls.set(index,{id:part?.id??opaque(t.id),name:(part?.name??'')+(f.name??''),args:(part?.args??'')+(f.arguments??'')});
        }
      }
      if (c.finish_reason!=null) {
        if (c.finish_reason!==(calls.size?'tool_calls':'stop')) reject('MODEL_STREAM','Model turn did not complete');
        finished=true;
      }
    }
  }
  if (!done || !id || !finished) return reject('MODEL_STREAM','Incomplete provider stream');
  // A completed, metered request remains an external effect even when its
  // proposed tool action is refused. Commit the receipt before that check.
  const receipt:ProviderCall=Object.freeze({requestId:id,model:task.binding.observedModel,
    identityId:task.binding.identityId,tokens,costMicros:null,
    requestDigest:byteDigest(body),responseDigest:byteDigest(raw)});
  observed?.(receipt);
  const declared=json(body).tools;
  const seen=new Set(history.flatMap(t=>t.tools.map(item=>item.id)));
  const tools=Array.from(calls.values(),({id,name,args})=>{
    if (seen.has(id) || !Array.isArray(declared) || !declared.some(d=>record(record(d).function).name===name))
      reject('MODEL_TOOL','Unexpected or reused tool call',403);
    seen.add(id);
    return {id,name,args:toolArgs(task,name,args)};
  });
  history.push({content,reasoning,tools});
  return receipt;
}

/** Report the first complete observation even when the worker later times out. */
export function eventSession(line:string) { return opaque(json(line).sessionID); }

/** A successful process can only submit evidence for an independent verifier. */
export function readOpenCodeOutput(task:OpenCodeTask,output:Buffer) {
  let sessionId:string|undefined, finished=false;
  for (const line of output.toString('utf8').split(/\r?\n/)) {
    if (!line) continue;
    const event=json(line), session=opaque(event.sessionID);
    if (sessionId && sessionId!==session) reject('EXECUTOR_SESSION','Unexpected additional agent session');
    sessionId=session;
    if (event.type==='tool_use') {
      const part=record(event.part), state=record(part.state);
      checkTool(task,part.tool,record(state.input).filePath);
      if (state.status!=='completed') reject('EXECUTOR_TOOL','Incomplete tool operation');
    } else if (!['step_start','text','reasoning','step_finish'].includes(string(event.type)))
      reject('EXECUTOR_OUTPUT','Unexpected or failed executor event');
    finished=event.type==='step_finish';
  }
  if (!sessionId || !finished) return reject('EXECUTOR_OUTPUT','Missing completed session');
  return {sessionId,resultDigest:byteDigest(output)};
}
