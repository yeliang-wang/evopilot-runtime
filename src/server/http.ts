import { createOrchestrationService } from '../orchestration/service.js';
import { ORCHESTRATION_READS, ORCHESTRATION_WRITES } from '../orchestration/operations.js';
import { createWidgetService } from '../orchestration/widgets.js';
import { FEEDBACK_ACTIVATE, FEEDBACK_ACTIVATION_PREVIEW, FEEDBACK_PROJECT_INSPECT, FEEDBACK_PROJECT_SAVE, FEEDBACK_PROJECT_VALIDATE, inspectFeedbackProjectDraft, readSavedFeedbackProjectDraft, saveFeedbackProjectDraft } from '../feedback-loop/project.js';
import { createFeedbackActivationService, feedbackMonitorSnapshot, type FeedbackActivationRegistry } from '../feedback-loop/service.js';
import { createFeedbackWorkflowWorker, type FeedbackWorkflowRegistration } from '../feedback-loop/worker.js';
import { createCorrectionService, CORRECTION_READS, CORRECTION_WRITES } from '../lifecycle/correction.js';
import { QUALIFICATION_READS, QUALIFICATION_WRITES } from '../lifecycle/evidence-qualification.js';
import type {RegisteredQualificationService} from '../adapters/bindings.js';
import type {PrincipalLookup} from '../adapters/authority.js';
import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { canonical, canonicalReadback, exact, record, reject, ServiceError, slug, string } from './errors.js';
import { authenticate, authorize, assertCredentials, currentPrincipal, type Principal } from './security.js';
import { RuntimeStore,type DashboardEventPage } from './store.js';
import { handleMcp, HTTP_PROTOCOLS, READ_OPERATIONS, WRITE_OPERATIONS } from './mcp.js';
import { createDefinitionService, DEFINITION_READS } from '../lifecycle/service.js';
import { validateBindings, type DefinitionBindingProvider } from '../lifecycle/bindings.js';
import type { Compilation } from '../lifecycle/compiler.js';
import { rejectedReleaseProgress, type AuthorityResolver } from '../lifecycle/instance.js';
import { createAuthorityService, AUTHORITY_READS, AUTHORITY_WRITES, type AuthorityPolicyProvider } from '../adapters/authority.js';
import { createExecutionService, EXECUTION_READS, EXECUTION_WRITES, type StageAdapter, type StageServices, type StageRequest, type StageProgress } from '../lifecycle/execution.js';
import { createPreparationService, PREPARATION_READS, PREPARATION_WRITES, type PreparationValidator } from '../lifecycle/preparation.js';
import { createAgentService, AGENT_READS, AGENT_WRITES } from '../lifecycle/agent.js';
import { createImplementationReviewService, IMPLEMENTATION_REVIEW_READS, IMPLEMENTATION_REVIEW_WRITES, type ImplementationReviewBindings } from '../lifecycle/implementation-review.js';

import {createExtensionReviewService,EXTENSION_REVIEW_READS,EXTENSION_REVIEW_WRITES,type ExtensionReviewBindings} from '../lifecycle/extension-review.js';
import {createLegacyGateway,readLegacyBinding} from '../compat/gateway.js';
import {LEGACY_READ,LEGACY_WRITE} from '../compat/catalog.js';
import type {Providers as LegacyProviders} from '../service.js';
import type {LegacyProviderFactory} from '../compat/provider-context.js';
import {createBrowserSessions} from './browser-session.js';
import {dashboardEnvelope,monitorEvents,monitorSnapshot} from './dashboard.js';
import {serveDashboard} from './static-ui.js';
import {createUsageService,USAGE_READS,USAGE_WRITES} from '../usage/service.js';
import {createUsageWorker} from '../usage/worker.js';
import {limitedPreview, previewAllows, previewState, previewUnavailable, supportedOperations, visiblePermissions} from './preview.js';
import {acquireUpgradeSourceLease,loadServiceUpgradeContext,verifyHistoricalRecord,type VerifiedServiceUpgrade} from '../lifecycle/base-upgrade.js';

const VERSION = String(JSON.parse(readFileSync(new URL('../../package.json', import.meta.url), 'utf8')).version);
export interface ServerOptions { stateRoot: string; workspaceId: string; port?: number; legacyBindingRef?:string; }
export type FeedbackWorkflowFactory = (store: RuntimeStore, principals: PrincipalLookup) =>
  readonly FeedbackWorkflowRegistration[];
type FeedbackChannelHandle = {url:string;close():Promise<void>};
export type FeedbackChannelFactory = (store: RuntimeStore, principals: PrincipalLookup) =>
  Promise<readonly FeedbackChannelHandle[]>;
export async function startRuntimeServer(options: ServerOptions, trustedBindings?:DefinitionBindingProvider, trustedAuthorities?:AuthorityResolver, trustedPolicy?:AuthorityPolicyProvider, trustedExecutor?:StageAdapter|((store:RuntimeStore,services:StageServices)=>StageAdapter), trustedPreparation?:PreparationValidator, trustedImplementationReview?:ImplementationReviewBindings, trustedExtensionReview?:((store:RuntimeStore)=>ExtensionReviewBindings), trustedLegacyProviders?:LegacyProviders|LegacyProviderFactory, trustedQualification?:((store:RuntimeStore,principals:PrincipalLookup)=>RegisteredQualificationService), trustedFeedback?:FeedbackActivationRegistry, trustedWorkflows?:FeedbackWorkflowFactory, trustedChannels?:FeedbackChannelFactory) {
  const config = record(options); exact(config,['stateRoot','workspaceId'],['port','legacyBindingRef']);
  string(options.stateRoot,4096); slug(options.workspaceId);
  if(options.legacyBindingRef!==undefined)string(options.legacyBindingRef,4096);
  if (options.port !== undefined && (!Number.isSafeInteger(options.port) || options.port < 0 || options.port > 65535)) reject('INVALID_PORT','Invalid loopback port');
  if (limitedPreview && (options.legacyBindingRef || trustedBindings || trustedAuthorities || trustedPolicy || trustedExecutor || trustedPreparation || trustedImplementationReview || trustedExtensionReview || trustedLegacyProviders || trustedQualification || trustedFeedback || trustedWorkflows || trustedChannels)) previewUnavailable();
  previewState(options.stateRoot, options.workspaceId);
  assertCredentials(options.stateRoot,options.workspaceId);
  const sourceLease=limitedPreview?null:await acquireUpgradeSourceLease(options.stateRoot);
  const throwCleanupErrors=(errors:unknown[]):void=>{if(errors.length===1)throw errors[0];if(errors.length>1)throw new AggregateError(errors,'Runtime cleanup failed',{cause:errors[0]});};
  let store:RuntimeStore;
  try{store=new RuntimeStore(options.stateRoot, options.workspaceId);}catch(error){const errors=[error];try{sourceLease?.close();}catch(cleanup){errors.push(cleanup);}throwCleanupErrors(errors);throw error;}
  const closeStore=(errors:unknown[]=[])=>{
    try{store.close();}catch(error){errors.push(error);}
    finally{try{sourceLease?.close();}catch(error){errors.push(error);}}
    throwCleanupErrors(errors);
  };
  let history:VerifiedServiceUpgrade|null;
  try{
    history=limitedPreview?null:loadServiceUpgradeContext(options.stateRoot,options.workspaceId,store.serviceId);
    if(history)for(const row of history.context.historicalRecords)verifyHistoricalRecord(history,row.projectId,row.kind,row.id,store.object(row.projectId,row.kind,row.id));
  }catch(error){closeStore([error]);throw error;}
  let initialServices;
  try{
    const preparations=createPreparationService(store,trustedPreparation);
    const authorities=createAuthorityService(store,trustedPolicy,id=>currentPrincipal(options.stateRoot,options.workspaceId,id),preparations.verify);
    const definitions=createDefinitionService(store,trustedBindings,trustedAuthorities??authorities.resolveExecution,trustedAuthorities?undefined:authorities.verifyExecution,authorities.resolveRelease,history,trustedAuthorities?undefined:authorities.recovery);
    const extensionReviews=createExtensionReviewService(store,trustedExtensionReview?.(store),id=>currentPrincipal(options.stateRoot,options.workspaceId,id));
    initialServices={preparations,authorities,definitions,extensionReviews};
  }catch(error){closeStore([error]);throw error;}
  const {preparations,authorities,definitions,extensionReviews}=initialServices;
  const feedbackActivation = createFeedbackActivationService(store,async (actor,projectId) => {
    const active = store.object(projectId,'definition-pointer','active') as {
      revisionId:string; semanticDigest:string; bindingStamp:string;
    } | null;
    if (!active) return reject('FEEDBACK_LIFECYCLE_REQUIRED','Activate the exact Project Lifecycle first.',409);
    const {compilation} = await definitions.read(actor,projectId,'lifecycle.definition.read',{revisionId:active.revisionId}) as {compilation:Compilation};
    const definition = compilation.effective;
    if (!compilation.valid || !definition || definition.semanticDigest !== active.semanticDigest) {
      return reject('FEEDBACK_LIFECYCLE_REQUIRED','The active Project Lifecycle failed integrity checks.',409);
    }
    const checked = await validateBindings(definition,actor,trustedBindings);
    if (!checked.ready || !checked.stamp || checked.stamp !== active.bindingStamp || !checked.expiresAt) {
      return reject('FEEDBACK_LIFECYCLE_BINDINGS','Verify the current Project Lifecycle bindings first.',409);
    }
    return {revisionId:active.revisionId,semanticDigest:active.semanticDigest,bindingStamp:checked.stamp,validUntil:Date.parse(checked.expiresAt)};
  },trustedFeedback);
  let qualifications:RegisteredQualificationService|undefined;
  try{qualifications=trustedQualification?.(store,id=>currentPrincipal(options.stateRoot,options.workspaceId,id));}catch(error){closeStore([error]);throw error;}
  let execution:ReturnType<typeof createExecutionService>|null;
  try{execution=limitedPreview?null:createExecutionService(store,{bindings:trustedBindings,authorities:trustedAuthorities??authorities.resolveExecution,verifyAuthority:trustedAuthorities?undefined:authorities.verifyExecution,recovery:trustedAuthorities?undefined:authorities.recovery,releaseAuthority:authorities.resolveRelease,principal:id=>currentPrincipal(options.stateRoot,options.workspaceId,id),verifyProjectReviews:extensionReviews.verifyPassed,verifyProjectReviewState:extensionReviews.verifyCurrentDecisions,adapter:typeof trustedExecutor==='function'?trustedExecutor(store,{releaseAuthority:authorities.resolveRelease,releaseRejection:trustedAuthorities?undefined:authorities.resolveReleaseRejection,authorityPolicy:trustedPolicy,extensionReviews}):trustedExecutor});}
  catch(e){closeStore([e]);throw e;}
  const getExecution=()=>execution??previewUnavailable();
  const original=(actor:Principal,projectId:string,stageRequestId:string)=>getExecution().read(actor,projectId,'lifecycle.stage.request.inspect',{stageRequestId}) as {request:StageRequest;progress:StageProgress};
  const corrections=createCorrectionService(store,{original,stageAdmission:(actor,projectId,instanceId,stageId)=>definitions.read(actor,projectId,'lifecycle.stage.admission',{instanceId,stageId}),repairAdmission:(actor,projectId,stageRequestId,correctionRef)=>getExecution().correctionAdmission(actor,projectId,stageRequestId,correctionRef)});
  function checkCorrectionSource(actor:Principal,projectId:string,input:Record<string,unknown>){
    const {request,progress}=original(actor,projectId,string(input.stageRequestId));
    if(rejectedReleaseProgress(request.stageId,progress))reject('RELEASE_REJECTED','A rejected release requires a new review',409);
  }
  const agents=createAgentService(store,(actor,projectId,id)=>getExecution().authorizeOriginal(actor,projectId,id));
  const implementationReviews=createImplementationReviewService(store,trustedImplementationReview,id=>currentPrincipal(options.stateRoot,options.workspaceId,id));
  let legacy:ReturnType<typeof createLegacyGateway>|undefined;
  const cards=createWidgetService();
  const orchestration=limitedPreview?null:createOrchestrationService(store,{bindings:trustedBindings,
    admit:async(actor,p,id)=>definitions.read(actor,p,'lifecycle.stage.admission',{instanceId:id,stageId:'implementation'})});
  const feedbackWorkers: ReturnType<ReturnType<typeof createFeedbackWorkflowWorker>['start']>[] = [];
  let feedbackChannels: readonly FeedbackChannelHandle[] = [];
  // Each owner must be closed even if an earlier owner fails. Keep the original
  // failure as the cause instead of allowing a cleanup error to replace it.
  async function closeServices(errors:unknown[]=[]):Promise<void>{
    for (const result of await Promise.allSettled(feedbackChannels.map(channel=>channel.close()))) {
      if (result.status==='rejected') errors.push(result.reason);
    }
    for (const result of await Promise.allSettled(feedbackWorkers.map(worker=>worker.stop()))) {
      if (result.status==='rejected') errors.push(result.reason);
    }
    try{await orchestration?.close();}catch(error){errors.push(error);}
    try{await legacy?.close();}catch(error){errors.push(error);}
    finally{
      try{await execution?.close();}catch(error){errors.push(error);}
      finally{closeStore(errors);}
    }
  }
  try{if(options.legacyBindingRef)legacy=createLegacyGateway(store,readLegacyBinding(options.legacyBindingRef),trustedLegacyProviders);}
  catch(error){await closeServices([error]);throw error;}
  const streams = new Set<ServerResponse>();
  const browserSessions=createBrowserSessions(id=>currentPrincipal(options.stateRoot,options.workspaceId,id));
  const usage=createUsageService(store),usageWorker=limitedPreview?null:createUsageWorker(store,id=>currentPrincipal(options.stateRoot,options.workspaceId,id));
  let port = 0, closing = false;
  const status = () => ({ product: 'evopilot-runtime', version: VERSION, developmentTarget: VERSION, contract: 'runtime-service/v1', workspaceId: options.workspaceId, serviceId: store.serviceId, transport: 'streamable-http', protocols: HTTP_PROTOCOLS, operations: supportedOperations([...READ_OPERATIONS,...WRITE_OPERATIONS]), ...(limitedPreview ? {distributionProfile:'limited-preview'} : {}), legacy:legacy?{bound:true,migrationDigest:legacy.inspect().migrationDigest,revisionNamespace:'original-family'}:null, independentLlm: false, productAcceptance: 'NOT_EVALUATED' });
  function principal(req: IncomingMessage) { return authenticate(options.stateRoot,options.workspaceId,req.headers.authorization); }
  async function dispatch(req: IncomingMessage, value: unknown,reauthenticate=()=>principal(req),reviewed=false): Promise<unknown> {
    const envelope = record(value); exact(envelope,['operation','projectId','input'],['requestId','expectedRevision']);
    const projectId = slug(envelope.projectId), operation = string(envelope.operation), input = record(envelope.input);
    const actor = reauthenticate(); authorize(actor,projectId,'read');
    previewAllows(operation);
    if(operation===LEGACY_READ||operation===LEGACY_WRITE){
      if(!legacy)reject('LEGACY_NOT_BOUND','No verified legacy migration is bound to this service',409);
      if(operation===LEGACY_READ){exact(envelope,['operation','projectId','input']);return legacy.read(actor,projectId,input,reauthenticate);}
      exact(envelope,['operation','projectId','input','requestId','expectedRevision']);
      if(!Number.isSafeInteger(envelope.expectedRevision)||Number(envelope.expectedRevision)<0)reject('INVALID_REVISION','Use the original legacy family revision');
      return legacy.write(actor,projectId,input,string(envelope.requestId),Number(envelope.expectedRevision),reauthenticate);
    }
    if(WRITE_OPERATIONS.includes(operation as typeof WRITE_OPERATIONS[number])){
      exact(envelope,['operation','projectId','input','requestId','expectedRevision']);if(!Number.isSafeInteger(envelope.expectedRevision)||Number(envelope.expectedRevision)<0)reject('INVALID_REVISION','Expected a nonnegative revision');
      if(operation==='runtime.card.submit'){
        const next=cards.submit(actor,projectId,input,string(envelope.requestId),Number(envelope.expectedRevision),store.revision(projectId));
        return dispatch(req,next,reauthenticate,true);
      }
      if(ORCHESTRATION_WRITES.some(x=>x===operation))return (orchestration??previewUnavailable()).write(
        actor,projectId,operation,input,string(envelope.requestId),Number(envelope.expectedRevision),reauthenticate,req.headers['x-runtime-delegation'],reviewed);
      if(operation==='lifecycle.stage.request'&&input.stageId==='implementation'&&
          !store.findReceipt(actor,projectId,string(envelope.requestId))){
        if(store.revision(projectId)!==envelope.expectedRevision)reject('REVISION_CONFLICT','Read current project revision',409);
        orchestration?.checkDelivery(actor,projectId,string(input.instanceId));
      }
      if(operation==='lifecycle.correction.propose'&&!store.findReceipt(actor,projectId,string(envelope.requestId))){
        authorize(actor,projectId,'draft.write');checkCorrectionSource(actor,projectId,input);
      }
      if (operation===FEEDBACK_PROJECT_SAVE) return saveFeedbackProjectDraft(store,actor,projectId,input,string(envelope.requestId),Number(envelope.expectedRevision),reauthenticate);
      if (operation===FEEDBACK_ACTIVATE) return feedbackActivation.activate(actor,projectId,input,string(envelope.requestId),Number(envelope.expectedRevision),reauthenticate);
      if(QUALIFICATION_WRITES.includes(operation as typeof QUALIFICATION_WRITES[number])){if(!qualifications)reject('QUALIFICATION_UNAVAILABLE','No registered qualification service is configured',409);return qualifications.write(actor,projectId,operation,input,string(envelope.requestId),Number(envelope.expectedRevision),reauthenticate);}
      if(USAGE_WRITES.includes(operation as typeof USAGE_WRITES[number]))return usage.write(actor,projectId,operation,input,string(envelope.requestId),Number(envelope.expectedRevision),reauthenticate);
      const service=CORRECTION_WRITES.includes(operation as typeof CORRECTION_WRITES[number])?corrections:EXTENSION_REVIEW_WRITES.includes(operation as typeof EXTENSION_REVIEW_WRITES[number])?extensionReviews:IMPLEMENTATION_REVIEW_WRITES.includes(operation as typeof IMPLEMENTATION_REVIEW_WRITES[number])?implementationReviews:AGENT_WRITES.includes(operation as typeof AGENT_WRITES[number])?agents:PREPARATION_WRITES.includes(operation as typeof PREPARATION_WRITES[number])?preparations:AUTHORITY_WRITES.includes(operation as typeof AUTHORITY_WRITES[number])?authorities:EXECUTION_WRITES.includes(operation as typeof EXECUTION_WRITES[number])?getExecution():definitions;
      return service.write(actor,projectId,operation,input,string(envelope.requestId),Number(envelope.expectedRevision),reauthenticate);
    }
    exact(envelope,['operation','projectId','input']);
    if(operation==='runtime.card.select'){exact(input,[]);return cards.select(actor,projectId);}
    if(operation==='runtime.card.preview')return cards.preview(actor,projectId,input,store.revision(projectId));
    if(ORCHESTRATION_READS.some(x=>x===operation))return (orchestration??previewUnavailable()).read(actor,projectId,operation,input,req.headers['x-runtime-delegation']);
    if(QUALIFICATION_READS.includes(operation as typeof QUALIFICATION_READS[number])){if(!qualifications)reject('QUALIFICATION_UNAVAILABLE','No registered qualification service is configured',409);return qualifications.read(actor,projectId,operation,input);}
    if(operation==='lifecycle.correction.admission'){
      authorize(actor,projectId,'execution.request');checkCorrectionSource(actor,projectId,input);
    }
    if(CORRECTION_READS.includes(operation as typeof CORRECTION_READS[number]))return corrections.read(actor,projectId,operation,input);
    if(USAGE_READS.includes(operation as typeof USAGE_READS[number]))return usage.read(actor,projectId,operation,input);
    if(DEFINITION_READS.includes(operation as typeof DEFINITION_READS[number]))return definitions.read(actor,projectId,operation,input);
    if(AUTHORITY_READS.includes(operation as typeof AUTHORITY_READS[number]))return authorities.read(actor,projectId,operation,input);
    if(EXECUTION_READS.includes(operation as typeof EXECUTION_READS[number]))return getExecution().read(actor,projectId,operation,input);
    if(PREPARATION_READS.includes(operation as typeof PREPARATION_READS[number]))return preparations.read(actor,projectId,operation,input);
    if(AGENT_READS.includes(operation as typeof AGENT_READS[number]))return agents.read(actor,projectId,operation,input);
    if(EXTENSION_REVIEW_READS.includes(operation as typeof EXTENSION_REVIEW_READS[number]))return extensionReviews.read(actor,projectId,operation,input);
    if(IMPLEMENTATION_REVIEW_READS.includes(operation as typeof IMPLEMENTATION_REVIEW_READS[number]))return implementationReviews.read(actor,projectId,operation,input);
    switch (operation) {
      case FEEDBACK_ACTIVATION_PREVIEW: exact(input,[]); return feedbackActivation.preview(actor,projectId);
      case FEEDBACK_PROJECT_INSPECT: exact(input,[]); return readSavedFeedbackProjectDraft(store,actor,projectId);
      case FEEDBACK_PROJECT_VALIDATE: return inspectFeedbackProjectDraft(input, options.workspaceId, projectId);
      case 'runtime.status': exact(input,[]); return { ...status(), projectId, revision: store.revision(projectId),observationWorker:execution?.health(projectId)??null,usageWorker:usageWorker?.health(projectId)??null };
      case 'runtime.projects.list': exact(input,[],['cursor','limit']); return store.projects(actor,input.cursor===undefined?undefined:string(input.cursor,2048),input.limit===undefined?50:input.limit as number);
      case 'lifecycle.instance.list': return monitorSnapshot(store,actor,projectId,input);
      case 'runtime.events.read': exact(input,[],['cursor']); return store.events(actor,projectId,input.cursor === undefined ? undefined : string(input.cursor,1024));
      case 'runtime.receipt.read': exact(input,['requestId']); return store.receipt(actor,projectId,string(input.requestId));
      default: return reject('UNKNOWN_OPERATION','Unsupported Runtime operation',404);
    }
  }
  function json(res: ServerResponse, code: number, value: unknown, operation?:unknown) {
    const body = canonicalReadback(operation,value); res.writeHead(code,{ 'content-type':'application/json; charset=utf-8','cache-control':'no-store' }); res.end(body);
  }
  async function body(req: IncomingMessage): Promise<unknown> {
    if (!/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(req.headers['content-type'] ?? '')) return reject('CONTENT_TYPE','JSON content type required',415);
    let size = 0; const chunks: Buffer[] = [];
    // Keep the response socket alive long enough to deliver a bounded rejection.
    // The default async iterator destroys IncomingMessage when the loop throws.
    for await (const chunk of req.iterator({destroyOnReturn:false})) {
      const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk); size += bytes.length;
      if (size > 262144) return reject('INPUT_LIMIT','Request exceeds 256 KiB',413);
      chunks.push(bytes);
    }
    let result: unknown;
    try { result = JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch { return reject('INVALID_JSON','Malformed JSON'); }
    canonical(result); return result;
  }
  function boundary(req: IncomingMessage): URL {
    const host = req.headers.host;
    if (!['127.0.0.1:'+port,'localhost:'+port].includes(host ?? '')) reject('INVALID_HOST','Loopback Host required',403);
    const counts = new Map<string,number>();
    for (let i=0;i<req.rawHeaders.length;i+=2) { const name=req.rawHeaders[i].toLowerCase(); counts.set(name,(counts.get(name)??0)+1); }
    if (['host','authorization','origin','cookie','x-runtime-csrf'].some(k => (counts.get(k)??0)>1)) reject('INVALID_HEADERS','Duplicate security header');
    if (req.headers.origin && req.headers.origin !== 'http://'+host) reject('INVALID_ORIGIN','Same-origin access required',403);
    const url = new URL(req.url ?? '/','http://'+host);
    if (url.origin !== 'http://'+host) reject('INVALID_HOST','Absolute request target does not match the listener',403);
    if (url.username || url.password || [...url.searchParams.keys()].some(k => /token|secret|password|key/i.test(k))) reject('SECRET_IN_URL','Credentials must not be placed in URLs');
    if (req.headers['sec-fetch-site'] === 'cross-site') reject('CROSS_SITE','Cross-site access is not allowed',403);
    return url;
  }
  function stream(req: IncomingMessage, res: ServerResponse, projectId: string, initial?: string,reauthenticate=()=>principal(req),monitor=false) {
    if (streams.size >= 32) reject('STREAM_LIMIT','Too many event streams',429);
    let cursor = initial, stopped = false, timer: ReturnType<typeof setInterval> | undefined;
    const readPage=()=>monitor?store.dashboardEvents(reauthenticate(),projectId,cursor):store.events(reauthenticate(),projectId,cursor);
    let first:ReturnType<RuntimeStore['events']>|DashboardEventPage|null=null,invalidCursor=false;
    try{first=readPage();cursor=first.cursor;}
    catch(error){
      // EventSource cannot inspect a non-2xx response body. Only after current
      // Dashboard authentication succeeded, surface this rejected cursor as an
      // explicit error frame so the client can reconnect at the current tip.
      // Scope/credential failures and the generic Agent stream keep HTTP errors.
      if(!monitor||!(error instanceof ServiceError)||error.code!=='INVALID_CURSOR')throw error;
      invalidCursor=true;
    }
    res.writeHead(200,{ 'content-type':'text/event-stream','cache-control':'no-store','connection':'keep-alive','x-accel-buffering':'no' });
    streams.add(res);
    const stop = () => { if(stopped)return;stopped=true;if(timer)clearInterval(timer);streams.delete(res);res.end(); };
    const send = (event: string, data: unknown) => {
      if (res.writableLength > 262144) { stop(); return; }
      const output=monitor&&['snapshot','events','heartbeat','reset'].includes(event)?monitorEvents(data as DashboardEventPage):data;
      res.write('event: '+event+'\ndata: '+JSON.stringify(output)+'\n\n');
    };
    if(invalidCursor){send('error',{code:'INVALID_CURSOR'});stop();return;}
    if(!first){stop();return;}
    send(monitor&&'gap' in first&&first.gap?'reset':'snapshot',first);
    timer = setInterval(() => {
      try {
        const next=readPage();cursor=next.cursor;
        send(monitor&&'gap' in next&&next.gap?'reset':next.events.length?'events':'heartbeat',next);
      } catch (e) { send('error',{ code: e instanceof ServiceError ? e.code : 'SERVICE_UNAVAILABLE' }); stop(); }
    },1000);
    timer.unref(); req.once('close',stop); res.once('close',stop);
  }
  const server = createServer(async (req,res) => {
    const requestId = randomUUID();
    res.setHeader('x-request-id',requestId); res.setHeader('x-content-type-options','nosniff');
    res.setHeader('content-security-policy',"default-src 'self'; frame-ancestors 'none'; base-uri 'none'");
    try {
      if(closing)reject('STOPPING','Service is stopping',503);
      const url=boundary(req);
      if(serveDashboard(url.pathname,req.method,res))return;
      if(url.pathname==='/api/v1/dashboard-code'&&req.method==='POST'){
        const actor=principal(req),input=record(await body(req));exact(input,['projectId'],['mode']);
        // Existing v0.10 editor clients omit mode during migration. A monitor
        // ticket can never recover the originating manager's permissions.
        const mode=input.mode===undefined?'legacy':string(input.mode);
        if(mode!=='monitor'&&mode!=='legacy')reject('BROWSER_MODE','Select monitor or legacy');
        const authorization=req.headers.authorization;
        const scoped=(who:Principal):Principal=>mode==='monitor'?{...who,permissions:['read']}:who;
        authorize(actor,slug(input.projectId),'read');
        json(res,200,{requestId,result:browserSessions.issue(scoped(actor),slug(input.projectId),url.origin,()=>{
          const current=authenticate(options.stateRoot,options.workspaceId,authorization);
          authorize(current,slug(input.projectId),'read');
          return scoped(current);
        })});return;
      }
      if(url.pathname.startsWith('/api/v1/dashboard/')){
        const origin=url.origin;
        if(req.method==='POST'&&req.headers.origin!==origin)reject('CSRF','Dashboard POST requires its exact browser Origin',403);
        if(url.pathname==='/api/v1/dashboard/session'&&req.method==='POST'){
          const input=record(await body(req));exact(input,['code']);const result=browserSessions.exchange(input.code,origin),{cookie,...view}=result;
          res.setHeader('set-cookie',cookie);json(res,200,{requestId,result:view});return;
        }
        const authenticated=()=>browserSessions.authenticate(req.headers.cookie,origin);
        const session=authenticated();
        if(url.pathname==='/api/v1/dashboard/session'&&req.method==='GET'){
          json(res,200,{requestId,result:{projectId:session.projectId,principalId:session.actor.id,permissions:visiblePermissions(session.actor.permissions).filter(p=>['read','draft.write','definition.activate'].includes(p)),...(limitedPreview?{distributionProfile:'limited-preview'}:{}),csrf:session.csrf,expiresAt:session.expiresAt,serviceId:store.serviceId,workspaceId:store.workspaceId}});return;
        }
        if(req.method==='POST')browserSessions.authenticate(req.headers.cookie,origin,session.projectId,string(req.headers['x-runtime-csrf'],128));
        if(url.pathname==='/api/v1/dashboard/logout'&&req.method==='POST'){
          exact(record(await body(req)),[]);res.setHeader('set-cookie',browserSessions.close(req.headers.cookie,origin,string(req.headers['x-runtime-csrf'],128)));json(res,200,{requestId,result:{disconnected:true}});return;
        }
        if(url.pathname==='/api/v1/dashboard/request'&&req.method==='POST'){
          const request=record(await body(req));
          const feedbackDraft=[FEEDBACK_PROJECT_INSPECT,FEEDBACK_PROJECT_SAVE,FEEDBACK_PROJECT_VALIDATE].some(operation=>operation===request.operation);
          if(feedbackDraft&&request.projectId!==session.projectId)reject('FORBIDDEN','Browser request belongs to another project',403);
          const envelope=feedbackDraft?request:dashboardEnvelope(request,session.projectId);
          const result=await dispatch(req,envelope,()=>authenticated().actor);
          authenticated();json(res,200,{requestId,result},envelope.operation);return;
        }
        if(url.pathname==='/api/v1/dashboard/monitor'&&req.method==='GET'){
          const input=Object.fromEntries(url.searchParams);exact(input,[],['after','revision']);
          const result=monitorSnapshot(store,session.actor,session.projectId,{...(input.after?{after:input.after}:{}),...(input.revision!==undefined?{revision:Number(input.revision)}:{})});
          const feedbackMonitor=!limitedPreview && store.objectsPage(session.projectId,'feedback-case','',1).length>0;
          json(res,200,{requestId,result:feedbackMonitor?{...result,feedbackMonitor}:result});return;
        }
        if(url.pathname==='/api/v1/dashboard/feedback-monitor'&&req.method==='GET'){
          if(limitedPreview)previewUnavailable();
          const input=Object.fromEntries(url.searchParams);exact(input,[],['after','revision']);
          const result=feedbackMonitorSnapshot(store,session.actor,session.projectId,
            input.after===undefined?undefined:string(input.after),input.revision===undefined?undefined:Number(input.revision));
          json(res,200,{requestId,result});return;
        }
        if(url.pathname==='/api/v1/dashboard/events'&&req.method==='GET'){
          exact(Object.fromEntries(url.searchParams),[],['cursor']);stream(req,res,session.projectId,url.searchParams.get('cursor')??undefined,()=>authenticated().actor,true);return;
        }
        reject('NOT_FOUND','Dashboard endpoint not found',404);
      }
      principal(req);
      if (url.pathname === '/mcp') {
        const protocol=req.headers['mcp-protocol-version'];
        if (protocol !== undefined && (Array.isArray(protocol) || !HTTP_PROTOCOLS.includes(protocol as typeof HTTP_PROTOCOLS[number]))) reject('UNSUPPORTED_PROTOCOL','Unsupported MCP protocol version');
        if (req.method !== 'POST') { res.setHeader('allow','POST'); json(res,405,{ error:{code:'METHOD_NOT_ALLOWED',message:'This stateless MCP endpoint accepts POST'} }); return; }
        const message=await body(req);
        if (protocol === undefined && (!message || typeof message !== 'object' || Array.isArray(message) || record(message).method !== 'initialize')) reject('UNSUPPORTED_PROTOCOL','MCP protocol header is required after initialization');
        await handleMcp(req,res,message,VERSION,v=>dispatch(req,v),requestId); return;
      }
      if (req.method === 'POST' && url.pathname === '/api/v1/request') { const input=await body(req); const result=await dispatch(req,input); json(res,200,{requestId,result},record(input).operation); return; }
      if (req.method === 'GET' && url.pathname === '/api/v1/status') { json(res,200,{requestId,result:await dispatch(req,{operation:'runtime.status',projectId:url.searchParams.get('projectId'),input:{}})});return; }
      if (req.method === 'GET' && url.pathname === '/api/v1/events') {
        const projectId=slug(url.searchParams.get('projectId')); stream(req,res,projectId,url.searchParams.get('cursor') ?? undefined);return;
      }
      reject('NOT_FOUND','Endpoint not found',404);
    } catch (e) {
      const error=e instanceof ServiceError?e:new ServiceError('INTERNAL','Request could not be completed',500);
      // Preserve the negotiated connection while returning 413 before EOF.
      // Forcing close here can reset a client still uploading before it reads
      // the rejection. Discard remaining bytes without buffering; the existing
      // request timeout still bounds an unfinished upload.
      if(error.status===413)req.resume();
      if(!res.headersSent)json(res,error.status,{requestId,error:{code:error.code,message:error.message}});else res.end();
    }
  });
  server.requestTimeout=15000;server.headersTimeout=10000;server.keepAliveTimeout=5000;server.maxRequestsPerSocket=100;
  try { await new Promise<void>((resolve,reject) => {server.once('error',reject);server.listen(options.port ?? 0,'127.0.0.1',() => {server.removeListener('error',reject);resolve();});}); }
  catch(e){const errors=[e];try{usageWorker?.close();}catch(error){errors.push(error);}finally{await closeServices(errors);}throw e;}
  const address=server.address(); if(!address || typeof address==='string'){
    const errors:unknown[]=[new ServiceError('START_FAILED','No loopback listener',500)];
    try{usageWorker?.close();}catch(error){errors.push(error);}finally{await closeServices(errors);}
    return reject('START_FAILED','No loopback listener',500);
  }
  port=address.port;
  const legacyIntentSource=legacy?.intentSource(actor=>{const current=currentPrincipal(options.stateRoot,options.workspaceId,actor.id);if(!current)reject('UNAUTHENTICATED','Original principal is no longer available',401);return current;});
  async function close(errors:unknown[]=[]){
    if(closing)return;closing=true;
    try{usageWorker?.close();}catch(error){errors.push(error);}
    finally{
      try{browserSessions.clear();for(const res of streams)res.end();streams.clear();}catch(error){errors.push(error);}
      finally{
        try{server.closeAllConnections();await new Promise<void>(resolve=>server.close(()=>resolve()));}catch(error){errors.push(error);}
        finally{await closeServices(errors);}
      }
    }
  }
  try {
    const lookup = (id:string)=>currentPrincipal(options.stateRoot,options.workspaceId,id);
    const registrations = trustedWorkflows?.(store,lookup) ?? [];
    const projects = new Set<string>();
    for (const registration of registrations) {
      if (registration.workspaceId!==options.workspaceId || projects.has(registration.projectId)) {
        reject('FEEDBACK_WORKER_REGISTRATION','Use one protected feedback worker registration per selected project.',409);
      }
      projects.add(registration.projectId);
    }
    feedbackChannels=await trustedChannels?.(store,lookup) ?? [];
    for (const registration of registrations) {
      const handle = createFeedbackWorkflowWorker(store,registration).start();
      handle.done.catch(()=>{}); // closeServices observes the same terminal handle.
      feedbackWorkers.push(handle);
    }
  } catch(error) { await close([error]); throw error; }
  return Object.freeze({url:'http://127.0.0.1:'+port,port,identity:status(),legacyIntentSource,
    qualification:qualifications?.native,feedbackChannels:feedbackChannels.map(channel=>channel.url),close:()=>close()});
}
