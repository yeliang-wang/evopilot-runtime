import type {Session,MonitorPage,Pending,CompletedAuthorityResponse} from './types';
import {isFeedbackMonitorPage,isMemoryProjection,isProjectPipeline} from './model';
export class ApiError extends Error {constructor(readonly code:string,message:string,readonly status=0){super(message);}}
export async function json<T>(path:string,options:RequestInit={}):Promise<T>{
 let response:Response;try{response=await fetch(path,{...options,credentials:'same-origin',redirect:'error',signal:options.signal??AbortSignal.timeout(20000)});}catch{throw new ApiError('TRANSPORT_UNKNOWN','连接中断。请核对原请求，不要重复提交。');}
 if(!response.headers.get('content-type')?.startsWith('application/json')||!response.body)throw new ApiError('INVALID_RESPONSE','服务返回了无法识别的响应。');
 const reader=response.body.getReader(),parts:Uint8Array[]=[];let size=0;try{for(;;){const part=await reader.read();if(part.done)break;size+=part.value.length;if(size>262144)throw new ApiError('RESPONSE_LIMIT','服务响应超出读取上限。');parts.push(part.value);}}finally{reader.releaseLock();}
 const bytes=new Uint8Array(size);let offset=0;for(const part of parts){bytes.set(part,offset);offset+=part.length;}let value:{result?:T;error?:{code?:string;message?:string}};
 try{value=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes)) as typeof value;}catch{throw new ApiError('INVALID_RESPONSE','服务响应不完整。');}
 if(!value||typeof value!=='object'||Array.isArray(value))throw new ApiError('INVALID_RESPONSE','服务响应结构无效。');
 if(!response.ok||value.error)throw new ApiError(value.error?.code??'REQUEST_FAILED',value.error?.message??'请求未完成。',response.status);
 if(!Object.hasOwn(value,'result'))throw new ApiError('INVALID_RESPONSE','服务未返回结果。');return value.result as T;
}
export const currentSession=()=>json<Session>('/api/v1/dashboard/session');
export async function connect(code:string):Promise<Session>{await json('/api/v1/dashboard/session',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({code})});return currentSession();}
export const disconnect=(s:Session)=>json('/api/v1/dashboard/logout',{method:'POST',headers:{'content-type':'application/json','x-runtime-csrf':s.csrf},body:'{}'});
export const call=<T>(s:Session,operation:string,input:Record<string,unknown>={},extra:Record<string,unknown>={},signal?:AbortSignal)=>json<T>('/api/v1/dashboard/request',{method:'POST',headers:{'content-type':'application/json','x-runtime-csrf':s.csrf},body:JSON.stringify({operation,projectId:s.projectId,input,...extra}),signal});
export const FEEDBACK_DRAFT_SAVE = 'feedback.project.draft.save';

interface FeedbackDraft {
 status: 'DRAFT';
 draftDigest: string;
 configuration: Record<string, unknown>;
 missingFields: string[];
 yaml?: string;
 yamlDigest?: string;
}

export interface FeedbackDraftView {
 revision: number;
 draft: FeedbackDraft | null;
 active?: {activationId: string; draftDigest: string; matchesSavedDraft: boolean};
}

export interface FeedbackDraftReceipt {
 projectId: string;
 requestId: string;
 operation: string;
 principalId: string;
 revision: number;
 result: FeedbackDraft;
}

export const inspectFeedbackDraft=(s:Session,signal?:AbortSignal)=>
 call<FeedbackDraftView>(s,'feedback.project.inspect',{},{},signal);
export const validateFeedbackDraft=(s:Session,yaml:string)=>
 call<{structure:'VALID';draftDigest:string;providerBindings:'NOT_EVALUATED'}>(s,'feedback.project.validate',{yaml});
export const writeFeedbackDraft=(s:Session,yaml:string,requestId:string,expectedRevision:number)=>
 call<FeedbackDraftReceipt>(s,FEEDBACK_DRAFT_SAVE,{yaml},{requestId,expectedRevision});
export async function source(s:Session,revisionId:string):Promise<string>{let offset=0;const parts:Uint8Array[]=[];let total=0;for(let n=0;n<9;n++){
 const page=await call<{revisionId:string;data:string;nextOffset:number|null;totalBytes:number}>(s,'lifecycle.definition.source.read',{revisionId,offset});
 if(page.revisionId!==revisionId||page.totalBytes>262144||page.totalBytes<0)throw new ApiError('SOURCE_CHANGED','源码读取与选定修订不一致。');
 const bytes=Uint8Array.from(atob(page.data),c=>c.charCodeAt(0));total+=bytes.length;if(total>page.totalBytes||page.nextOffset!==null&&page.nextOffset!==total)throw new ApiError('SOURCE_CHANGED','源码分块不连续。');parts.push(bytes);
 if(page.nextOffset===null){if(total!==page.totalBytes)throw new ApiError('SOURCE_CHANGED','源码分块不完整。');const all=new Uint8Array(total);let at=0;for(const part of parts){all.set(part,at);at+=part.length;}return new TextDecoder('utf-8',{fatal:true}).decode(all);}offset=page.nextOffset;
 }throw new ApiError('SOURCE_LIMIT','源码分块超过上限。');}
type LifecycleMonitorPage = MonitorPage & {feedbackMonitor?: true};
const monitorQuery = (after?: string, revision?: number) =>
 after ? '?' + new URLSearchParams({after,revision:String(revision)}).toString() : '';
export async function monitor(after?:string,revision?:number){
 const page=await json<LifecycleMonitorPage>('/api/v1/dashboard/monitor' + monitorQuery(after,revision));
 if(page.projectPipeline!==undefined&&!isProjectPipeline(page.projectPipeline))
  throw new ApiError('INVALID_RESPONSE','无法核对项目流水线状态。');
 return page;
}
export async function feedbackMonitor(after?: string, revision?: number) {
 const result = await json<unknown>('/api/v1/dashboard/feedback-monitor' + monitorQuery(after,revision));
 if (!isFeedbackMonitorPage(result)) throw new ApiError('INVALID_RESPONSE','反馈监控快照无效。');
 return result;
}
const pendingKey=(s:Session)=>'evopilot.pending.'+s.serviceId+'.'+s.projectId+'.'+s.principalId;
export function savePending(s:Session,operation:string):Pending{const pending={projectId:s.projectId,principalId:s.principalId,serviceId:s.serviceId,requestId:crypto.randomUUID(),operation};sessionStorage.setItem(pendingKey(s),JSON.stringify(pending));return pending;}
function completedAuthorityResponse(value:unknown):value is CompletedAuthorityResponse{
 if(!value||typeof value!=='object'||Array.isArray(value))return false;
 const v=value as Record<string,unknown>;if(Object.keys(v).sort().join(',')!=='code,status')return false;
 return v.status===401&&(v.code==='UNAUTHENTICATED'||v.code==='BROWSER_SESSION_REVOKED')||v.status===403&&v.code==='FORBIDDEN';
}
const definitionWrite=(operation:string)=>operation==='lifecycle.draft.save'||operation==='lifecycle.definition.save-and-activate'||operation===FEEDBACK_DRAFT_SAVE;
const samePending=(a:Pending|null,b:Pending)=>!!a&&(['serviceId','projectId','principalId','requestId','operation'] as const).every(key=>a[key]===b[key]);
export function loadPending(s:Session):Pending|null{try{
 const raw=sessionStorage.getItem(pendingKey(s));if(!raw||raw.length>8192)return null;
 const value=JSON.parse(raw) as Record<string,unknown>|null;if(!value||typeof value!=='object'||Array.isArray(value)||value.serviceId!==s.serviceId||value.projectId!==s.projectId||value.principalId!==s.principalId||typeof value.requestId!=='string'||!value.requestId||value.requestId.length>128||typeof value.operation!=='string'||!value.operation||value.operation.length>128)return null;
 const pending:Pending={serviceId:s.serviceId,projectId:s.projectId,principalId:s.principalId,requestId:value.requestId,operation:value.operation};
 // An invalid or unknown marker must retain the pending request as UNKNOWN.
 if(definitionWrite(pending.operation)&&completedAuthorityResponse(value.completedAuthorityResponse))pending.completedAuthorityResponse=value.completedAuthorityResponse;
 return pending;
}catch{return null;}}
export function recordCompletedAuthorityResponse(s:Session,pending:Pending,error:unknown):Pending|null{
 if(!definitionWrite(pending.operation)||!(error instanceof ApiError))return null;
 const observed={status:error.status,code:error.code};if(!completedAuthorityResponse(observed))return null;
 if(!samePending(loadPending(s),pending))throw new Error('原请求身份已变化，请保留并核对。');
 const updated:Pending={...pending,completedAuthorityResponse:observed};sessionStorage.setItem(pendingKey(s),JSON.stringify(updated));return updated;
}
export function clearPending(s:Session,expected?:Pending):void{
 if(expected&&!samePending(loadPending(s),expected))throw new Error('原请求身份已变化，未清除待核对状态。');
 sessionStorage.removeItem(pendingKey(s));
}

export async function readMonitorPages(projectId:string,pages:number,instanceId=''){
 let current=await monitor(),count=1;
 const revision=current.revision,all:MonitorPage['instances']=[],seen=new Set<string>();
 for(;;){
  if(current.projectId!==projectId||current.revision!==revision||current.readOnly!==true||
     !Number.isSafeInteger(revision)||revision<0||!Array.isArray(current.instances))
   throw new ApiError('SNAPSHOT_STALE','项目或修订变化，请重新核对。',409);
  for(const item of current.instances){
   if(item.memory!==undefined&&!isMemoryProjection(item.memory))
    throw new ApiError('INVALID_RESPONSE','实例复盘摘要无效，请重新核对。');
   if(seen.has(item.id))throw new ApiError('SNAPSHOT_STALE','实例分页重复，请重新核对。',409);
   seen.add(item.id);
   all.push(item);
  }
  if(!current.nextAfter||count>=pages&&(!instanceId||seen.has(instanceId)))break;
  if(!current.instances.length||current.nextAfter!==current.instances.at(-1)?.id)
   throw new ApiError('SNAPSHOT_STALE','无法确认实例分页位置。',409);
  count++;
  current=await monitor(current.nextAfter,revision);
 }
 return {...current,instances:all};
}
