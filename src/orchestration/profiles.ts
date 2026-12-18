import { authorize, type Principal } from '../server/security.js';
import { valueDigest } from '../lifecycle/base.js';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { canonical, exact, record, reject, slug, string } from '../server/errors.js';

export interface RoleProfile {
  id:string; route:'host-subagent'|'opencode'; profileId:string;
  tools:string[]; paths:string[]; reasoning?:string;
}

function safeId(input:unknown):string {
  const id=slug(input);
  if (containsInlineSecret(id)) reject('INLINE_SECRET','A non-secret identifier is required');
  return id;
}

export function boundedList(input:unknown, parse:(item:unknown)=>string, allowEmpty=false):string[] {
  if (!Array.isArray(input) || (!allowEmpty && !input.length) || input.length>64)
    return reject('PROFILE_LIST','Expected a bounded list');
  const items=Array.from(input,parse);
  if (new Set(items).size!==items.length) reject('PROFILE_LIST','Duplicate entries are not allowed');
  return items;
}

export function rolePath(input:unknown):string {
  const path=string(input,512);
  if (!/^[\p{L}\p{M}\p{Nd}_ ./-]+$/u.test(path) || path.split('/').some(part=>
    !part || part!==part.trim() || part.endsWith('.') || /^\.(git|opencode|env(?:\..*)?)$/i.test(part)))
    reject('ROLE_PATH','Use a repository-relative path without control files or traversal');
  return path;
}

/** The project selects an opaque profile ID, never a model URL, authentication
 * method, key, fallback, or claim about the actual executor's identity. */
export function validateRole(input:unknown):RoleProfile {
  const r=record(input);
  exact(r,['id','route','profileId','tools','paths'],['reasoning']);
  if (containsInlineSecret(canonical(r))) reject('INLINE_SECRET','Use non-secret role settings');
  const {route}=r;
  if (route!=='host-subagent' && route!=='opencode')
    return reject('ROLE_ROUTE','Select one permitted execution route');
  const tools=boundedList(r.tools,safeId,true), paths=boundedList(r.paths,rolePath,true);
  if (tools.some(t=>!['read','write','edit'].includes(t)) || (tools.length && !paths.length))
    reject('ROLE_TOOLS','Use scoped repository tools only');
  const role:RoleProfile={id:safeId(r.id),route,profileId:safeId(r.profileId),tools,paths};
  if (Object.hasOwn(r,'reasoning')) {
    if (route!=='opencode') reject('ROLE_ROUTE','Host delegation does not configure a model');
    role.reasoning=safeId(r.reasoning);
  }
  return role;
}

export function modelName(input:unknown):string {
  const name=string(input,128);
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]*(?:\/[A-Za-z0-9][A-Za-z0-9_.-]*)?$/.test(name) ||
      /^(unknown|unverified|none|null)$/i.test(name) || containsInlineSecret(name))
    reject('MODEL_IDENTITY','An exact model identity is required');
  return name;
}

/** A protected provider registration pins the full base URI including its path.
 * Workers must also enforce the destination at egress and disable redirects. */
export function modelEndpoint(input:unknown):string {
  const text=string(input,512);
  let url:URL;
  try { url=new URL(text); } catch { return reject('MODEL_ENDPOINT','Invalid model endpoint'); }
  if (url.protocol!=='https:' || url.username || url.password || /[?#]/.test(text) ||
      !/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*$/.test(url.hostname) ||
      /\.(localhost|local|internal)$/.test(url.hostname) ||
      !/^\/(?:[A-Za-z0-9._-]+\/)*[A-Za-z0-9._-]*$/.test(url.pathname) ||
      (text!==url.href && text!==url.origin) || containsInlineSecret(text))
    reject('MODEL_ENDPOINT','Use an exact trusted HTTPS endpoint');
  return text;
}

export function checkModelDestination(approved:string, target:string, redirected=false):void {
  if (redirected!==false || modelEndpoint(approved)!==target)
    reject('MODEL_DESTINATION','Endpoint changes and redirects require a new binding',403);
}

export function modelDataClasses(input:unknown):string[] {
  return boundedList(input,item=>{
    const label=safeId(item);
    if (!['public','synthetic','project','source','internal'].includes(label))
      reject('MODEL_DATA','This data cannot be transferred to a model',403);
    return label;
  });
}

export interface ModelScope { dataClasses:string[]; reservedCostMicros:number|null; }

/** The server derives labels from retained source records. Never use a model's
 * own labels to reclassify restricted material or send a whole task object. */
export function modelContext(role:RoleProfile, scope:ModelScope, input:unknown) {
  const {paths,tools}=validateRole(role), allowed=modelDataClasses(scope.dataClasses);
  if (!Array.isArray(input) || input.length>64 || !tools.includes('read'))
    return reject('MODEL_DATA','A bounded authorized read is required',403);
  if (containsInlineSecret(canonical(input))) reject('INLINE_SECRET','Credentials must stay outside prompts');
  return Array.from(input,item=>{
    const v=record(item); exact(v,['path','dataClass','text']);
    const path=rolePath(v.path);
    if (!allowed.includes(slug(v.dataClass)) || !paths.some(p=>path===p || path.startsWith(p+'/')))
      reject('MODEL_DATA','Input exceeds the approved role or data scope',403);
    if (typeof v.text!=='string' || /-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:api[_-]?key|password|token|secret)\s*[:=]/i.test(v.text))
      return reject('MODEL_DATA','Unsafe model input',403);
    return {path,text:v.text};
  });
}

export interface ModelBinding {
  workspaceId:string; projectId:string; principalId:string; principalRevision:number;
  roleId:string; roleDigest:string; scopeDigest:string;
  profileId:string; profileDigest:string; bindingId:string;
  provider:string; endpoint:string; model:string; observedModel:string; identityId:string;
  authentication:'apiKey'; credentialSource:'scopedReference'; protocol:ProbeTarget['protocol'];
  keyRefDigest:string; credentialRevision:number; reasoning:string;
  verifiedAt:number; verificationDigest:string; fallback:'disabled'|'approval-required';
}

export interface ProbeTarget {
  bindingDigest:string; identityId:string; model:string; expectedModel:string;
  protocol:'openai-chat'|'openai-responses'|'anthropic-messages';
}

/** Validate the protected adapter's normalized observation of a one-tool
 * challenge. The challenge is generated locally before the probe. No model or
 * client assertion of "supports streaming" or "tool success" is sufficient. */
export function verifyModelProbe(target:ProbeTarget, input:unknown, now=Date.now()) {
  const v=record(input);
  exact(v,['bindingDigest','identityId','requestedModel','observedModel','protocol','requestId',
    'challenge','events','verifiedAt','expiresAt']);
  if (v.bindingDigest!==target.bindingDigest || v.identityId!==target.identityId ||
      v.requestedModel!==target.model || modelName(v.observedModel)!==target.expectedModel)
    reject('MODEL_IDENTITY','Probe does not identify the pinned provider, model and key',409);
  if (v.protocol!==target.protocol) reject('MODEL_PROTOCOL','Incompatible provider protocol',409);
  const verifiedAt=Number(v.verifiedAt), expiresAt=Number(v.expiresAt);
  if (!Number.isSafeInteger(v.verifiedAt) || !Number.isSafeInteger(v.expiresAt) ||
      verifiedAt<1 || verifiedAt>now || expiresAt<=now)
    reject('MODEL_STALE','Refresh the provider verification',409);
  const requestId=string(v.requestId,128), challenge=string(v.challenge,128);
  if (!/^[A-Za-z0-9_-]{16,128}$/.test(challenge) || !/^[A-Za-z0-9_.-]+$/.test(requestId))
    reject('MODEL_PROBE','Expected a probe request and challenge');
  if (!Array.isArray(v.events) || v.events.length!==4)
    return reject('MODEL_STREAM','Incomplete streamed tool response',409);
  const [start,call,result,end]=Array.from(v.events,(event,index)=>{
    const e=record(event);
    if (e.sequence!==index || e.requestId!==requestId)
      reject('MODEL_STREAM','Missing, reordered or unrelated stream event',409);
    return e;
  });
  const base=['sequence','requestId','type'];
  exact(start,base); exact(call,[...base,'callId','tool','input']);
  exact(result,[...base,'callId','outputDigest']); exact(end,base);
  if (start.type!=='start' || end.type!=='complete')
    reject('MODEL_STREAM','Missing stream boundary',409);
  if (call.type!=='tool-call' || call.tool!=='echo' || call.input!==challenge ||
      result.type!=='tool-result' || string(call.callId,128)!==result.callId ||
      result.outputDigest!==valueDigest(challenge))
    reject('MODEL_TOOL','Tool invocation and result must match the challenge',409);
  return {observedModel:target.expectedModel,verifiedAt,verificationDigest:valueDigest(v)};
}

function optionalAmount(input:unknown):number|null {
  if (input===null || input===undefined) return null;
  if (!Number.isSafeInteger(input) || Number(input)<0)
    reject('MODEL_USAGE','Usage must be a nonnegative integer or unknown');
  return Number(input);
}

/** No automatic route change or retry. Even after repair reconcile the original
 * request before allocating another attempt. Preserve unavailable limits. */
export function classifyModelFailure(status:number|null, code?:string, remaining?:number|null, resetAt?:number|null) {
  const quotaRemaining=optionalAmount(remaining);
  const reason=status===401 || status===403 || code==='invalid_api_key' || code==='auth_expired' ? 'AUTH_EXPIRED'
    : status===402 || code==='insufficient_quota' || code==='quota_exhausted' || (status===429 && quotaRemaining===0) ? 'QUOTA_EXHAUSTED'
    : status===429 || code==='rate_limit_exceeded' ? 'RATE_LIMITED'
    : status===null || status===408 || status>=500 ? 'TRANSPORT_FAILURE'
    : status>=300 && status<400 ? 'MODEL_DESTINATION' : 'MODEL_PROTOCOL';
  return {reason,quotaRemaining,resetAt:optionalAmount(resetAt),state:'PAUSED',nextAction:'RECONCILE'} as const;
}

export interface ModelRequest {
  workspaceId:string; projectId:string; instanceId:string; roleId:string; profileId:string;
  taskId:string; attemptId:string; operationId:string; budgetId?:string; keyRefDigest:string|null;
  costMicros:number|null; requestId:string;
}

function requestReference(input:unknown) {
  const id=string(input,128);
  if (!/^[A-Za-z0-9][A-Za-z0-9_.-]*$/.test(id) || containsInlineSecret(id))
    reject('MODEL_REQUEST','Use the original non-secret request reference');
  return id;
}

/** Join the original reservation to independent provider or host readback.
 * The adapter supplies input from the correlated service receipt only. A host
 * self-report is not readback. Pass null when no independent record exists. */
export function modelBilling(binding:ModelBinding|null, request:ModelRequest, input:unknown) {
  const {workspaceId,projectId,instanceId,roleId,profileId,taskId,attemptId,operationId,keyRefDigest}=request;
  for (const id of [workspaceId,projectId,instanceId,roleId,profileId,taskId,attemptId,operationId]) safeId(id);
  const budgetId=safeId(request.budgetId??operationId), requestId=requestReference(request.requestId);
  const estimateMicros=optionalAmount(request.costMicros);
  const v=input===null?null:record(input);
  if (binding!==null) {
    if (workspaceId!==binding.workspaceId || projectId!==binding.projectId || roleId!==binding.roleId ||
        profileId!==binding.profileId || keyRefDigest!==binding.keyRefDigest)
      reject('MODEL_BILLING','Reservation does not match the authorized role and credential',409);
    if (!v) return reject('MODEL_IDENTITY','Reconcile missing provider identity before settlement',409);
    exact(v,['origin','requestId','identityId','model','tokens','costMicros']);
    if (v.origin!=='model-service' || v.requestId!==requestId || v.identityId!==binding.identityId ||
        modelName(v.model)!==binding.observedModel)
      reject('MODEL_IDENTITY','Provider readback differs from the pinned call',409);
  } else {
    if (keyRefDigest!==null) reject('MODEL_ROUTE','Host usage has no Runtime model key');
    if (v) {
      exact(v,['origin','requestId','model','tokens','costMicros']);
      if (v.origin!=='host-readback' || v.requestId!==requestId)
        reject('MODEL_IDENTITY','Original host readback required',409);
    }
  }
  const tokens=optionalAmount(v?.tokens), costMicros=optionalAmount(v?.costMicros);
  return {
    workspaceId,projectId,instanceId,roleId,profileId,taskId,attemptId,operationId,budgetId,requestId,
    route:binding?'opencode' as const:'host-subagent' as const,
    provider:binding?.provider??null, bindingId:binding?.bindingId??null,
    identityId:binding?.identityId??null,keyRefDigest,requestedModel:binding?.model??null,
    observedModel:v?.model==null?null:modelName(v.model),origin:v?.origin??null,
    tokens,estimateMicros,costMicros,overrun:estimateMicros===null || costMicros===null?null:costMicros>estimateMicros,
    receiptDigest:v?valueDigest(v):null,
  };
}

/** Only for the separate dual-model qualification. Sharing a profile is
 * allowed in daily workflows and is never evidence of independent models. */
export function assertIndependentModels(a:ReturnType<typeof modelBilling>, b:ReturnType<typeof modelBilling>) {
  if (a.route!=='opencode' || b.route!=='opencode' || a.workspaceId!==b.workspaceId ||
      a.projectId!==b.projectId || a.instanceId!==b.instanceId)
    reject('MODEL_DIVERSITY','Two verified OpenCode calls in one instance are required',409);
  for (const field of ['roleId','profileId','taskId','attemptId','operationId','requestId','budgetId',
                       'observedModel','identityId','keyRefDigest','bindingId','receiptDigest'] as const) {
    const first=a[field], second=b[field];
    if (!first || !second || first.toLowerCase()===second.toLowerCase())
      reject('MODEL_DIVERSITY','Distinct models, credentials, requests and budget receipts are required',409);
  }
}

export interface ModelChange {
  instanceId:string; taskId:string; previousAttemptId:string; attemptId:string;
  previous:ModelBinding; next:ModelBinding;
  reconciledOutcome:'FAILED'|'CANCELLED'; evidenceDigest:string;
}

/** Only the service may pass the protected decision and the reconciled old
 * outcome. Consume the returned link atomically with the fresh reservation. */
export function authorizeModelChange(actor:Principal, change:ModelChange, decision:unknown, now=Date.now()) {
  const {previous,next}=change;
  authorize(actor,previous.projectId,'decision.record',now);
  for (const id of [change.instanceId,change.taskId,change.previousAttemptId,change.attemptId]) safeId(id);
  if (previous.fallback!=='approval-required' || previous.workspaceId!==next.workspaceId ||
      previous.projectId!==next.projectId || previous.roleId!==next.roleId ||
      previous.principalId!==next.principalId || previous.authentication!=='apiKey' || next.authentication!=='apiKey' ||
      !['FAILED','CANCELLED'].includes(change.reconciledOutcome) ||
      !/^sha256:[a-f0-9]{64}$/.test(string(change.evidenceDigest)) || change.previousAttemptId===change.attemptId)
    reject('MODEL_CHANGE','A reconciled failed or cancelled attempt and a new scoped binding are required',409);
  const d=record(decision), subjectDigest=valueDigest(change);
  exact(d,['decisionId','principalId','principalRevision','subjectDigest','decision','expiresAt']);
  if (d.subjectDigest!==subjectDigest || d.principalId!==actor.id || d.principalRevision!==actor.revision ||
      d.decision!=='APPROVED' || !Number.isSafeInteger(d.expiresAt) || Number(d.expiresAt)<=now)
    reject('MODEL_AUTHORITY','A current protected decision for this exact change is required',403);
  return {decisionId:safeId(d.decisionId),subjectDigest,previousAttemptId:change.previousAttemptId,attemptId:change.attemptId};
}
