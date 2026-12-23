import { memoryMonitor } from '../orchestration/memory-service.js';
import {projectPipelineMonitor,projectRunMonitor} from '../orchestration/monitor.js';
import {limitedPreview} from './preview.js';
import {exact,record,reject,ServiceError,string} from './errors.js';
import {authorize,type Principal} from './security.js';
import type {RuntimeStore,DashboardEventPage} from './store.js';
import {candidateDigest,inspectInstance,type LifecycleInstance} from '../lifecycle/instance.js';
import {valueDigest} from '../lifecycle/base.js';
import type {StagePhase,StageProgress,StageRequest} from '../lifecycle/execution.js';
import type {GitLabInfrastructureFailure,PlatformRunObservation} from '../adapters/platforms.js';
import {validateCandidateInput,type CandidateInput,type VerifiedCiArtifact} from '../adapters/artifacts.js';

// Browser access is a deliberately smaller surface than the Agent HTTP API.
// No execution, approval, release, owner mutation or legacy operation is routed.
export const DASHBOARD_READS=['runtime.status','runtime.receipt.read','lifecycle.base.inspect','lifecycle.definition.inspect','lifecycle.definition.read','lifecycle.definition.source.read','lifecycle.definition.validate'] as const;
export const DASHBOARD_WRITES=['lifecycle.draft.save','lifecycle.definition.save-and-activate'] as const;
export function dashboardEnvelope(value:unknown,projectId:string):Record<string,unknown>{
  const envelope=record(value),operation=string(envelope.operation);
  if(![...DASHBOARD_READS,...DASHBOARD_WRITES].includes(operation as never))reject('DASHBOARD_OPERATION','This operation is not available in the Dashboard',403);
  exact(envelope,(DASHBOARD_WRITES as readonly string[]).includes(operation)?['operation','projectId','input','requestId','expectedRevision']:['operation','projectId','input']);
  if(envelope.projectId!==projectId)reject('FORBIDDEN','Browser request belongs to another project',403);record(envelope.input);return envelope;
}

const stagePhases:readonly StagePhase[]=['DISPATCHING','WAITING_AGENT','CI_PENDING','CI_RUNNING','RUNNING','UNKNOWN','COMPLETE','FAILED'];
const intentStates=['QUEUED','CLAIMED','STOPPED','COMPLETED'] as const;
const digestPattern=/^sha256:[a-f0-9]{64}$/;
const reasonCode=(value:unknown)=>typeof value==='string'&&/^[A-Z][A-Z0-9_]{0,79}$/.test(value)?value:null;

function ciSnapshot(store:RuntimeStore,projectId:string,request:StageRequest,progress:StageProgress|null){
  const run=store.object(projectId,'ci-stage-run',request.id) as {requestId?:unknown;runId?:unknown}|null;
  const handle=progress?.handle;
  if(!run||run.requestId!==handle?.requestId){
    // The platform result can be retained before its stage observation commits.
    const retained=store.object(projectId,'ci-stage-observation',request.id) as PlatformRunObservation|null;
    if(retained?.schema==='runtime-ci-observation/v1'&&retained.requestId===run?.requestId&&
      retained.inputDigest===request.inputDigest&&retained.runId===run?.runId){
      return ciIdentity(retained.provider,retained.runId);
    }
    return ciIdentity(handle?.provider,null);
  }
  return ciIdentity(handle?.provider,run.runId);
}

function ciIdentity(providerValue:unknown,runId:unknown){
  const provider=providerValue==='github'||providerValue==='gitlab'?providerValue:null;
  const pipelineId=provider!==null&&typeof runId==='string'&&/^[1-9][0-9]{0,19}$/.test(runId)?runId:null;
  return {provider,pipelineId};
}

function candidateOrigin(store:RuntimeStore,projectId:string,request:StageRequest,instance:LifecycleInstance){
  const source=store.object(projectId,'stage-candidate-source',request.id) as {
    schema:string;requestId:string;requestDigest:string;pinsDigest:string;outcomeDigest:string;input:CandidateInput;digest:string;
  }|null;
  const artifact=store.object(projectId,'ci-stage-artifact',request.id) as VerifiedCiArtifact|null;
  const run=store.object(projectId,'ci-stage-observation',request.id) as PlatformRunObservation|null;
  if(!source||!artifact||!run)return null;
  const {digest,...body}=source;
  const {provider,pipelineId}=ciIdentity(run.provider,run.runId);
  if(body.schema!=='runtime-candidate-source-evidence/v1'||body.requestId!==request.id||body.requestDigest!==request.digest||
    body.pinsDigest!==instance.pinsDigest||body.outcomeDigest!==instance.stages.candidate?.outcomeDigest||digest!==valueDigest(body)||
    artifact.schema!=='runtime-ci-verified-artifact/v1'||artifact.status!=='PASSED'||artifact.artifactsVerified!==true||
    artifact.candidateDigest!==instance.candidateDigest||artifact.inputDigest!==request.inputDigest||
    run.schema!=='runtime-ci-observation/v1'||run.status!=='PASSED'||run.inputDigest!==request.inputDigest||
    run.commit!==request.plan.parameters.commit||!(/^[a-f0-9]{40}(?:[a-f0-9]{24})?$/).test(run.commit)||
    run.requestId!==artifact.requestId||provider===null||pipelineId===null||artifact.runId!==pipelineId)return null;
  try{
    const {archive}=validateCandidateInput(source.input,{commit:run.commit,candidateDigest:instance.candidateDigest},provider,run.repositoryId);
    if(archive.runId!==pipelineId||archive.archiveDigest!==artifact.archiveDigest||
      valueDigest(archive)!==valueDigest(artifact.sourceArchive)||
      provider==='gitlab'&&!run.jobs.some(job=>job.jobId===archive.jobId&&job.runId===pipelineId&&job.commit===run.commit&&
        job.provider===provider&&job.projectId===projectId&&job.repositoryId===run.repositoryId&&job.status==='PASSED'))return null;
    return {provider,sourceCommit:run.commit,pipelineId,jobId:archive.jobId,archiveDigest:archive.archiveDigest};
  }catch(error){if(error instanceof ServiceError)return null;throw error;}
}

function recoverySnapshot(store:RuntimeStore,projectId:string,instance:LifecycleInstance){
  const requests=new Map<string,StageRequest[]>();
  let recordsComplete=true;
  for(const id of instance.requestIds){
    const request=store.object(projectId,'stage-request',id) as StageRequest|null;
    if(!request||request.id!==id||request.projectId!==projectId||request.instanceId!==instance.id||
      request.pinsDigest!==instance.pinsDigest||!Object.hasOwn(instance.stages,request.stageId)){
      recordsComplete=false;
      continue;
    }
    const history=requests.get(request.stageId)??[];
    history.push(request);
    requests.set(request.stageId,history);
  }
  function attempt(request:StageRequest,ordinal:number,previousRequestId:string|null){
    const rawProgress=store.object(projectId,'stage-progress',request.id) as StageProgress|null;
    const progress=rawProgress?.requestId===request.id?rawProgress:null;
    const phase=progress&&stagePhases.includes(progress.phase)?progress.phase:null;
    const {provider,pipelineId}=ciSnapshot(store,projectId,request,progress);
    const execution=store.object(projectId,'stage-execution-intent',request.id) as {
      schema?:unknown;stageRequestId?:unknown;stageRequestDigest?:unknown;digest?:unknown;
      mode?:unknown;state?:typeof intentStates[number];reason?:unknown;
    }|null;
    let intent:null|{mode:'dispatch'|'advance';state:typeof intentStates[number]}=null;
    if(execution?.schema==='runtime-stage-execution-intent/v1'&&execution.stageRequestId===request.id&&
      execution.stageRequestDigest===request.digest&&(execution.mode==='dispatch'||execution.mode==='advance')&&
      execution.state&&intentStates.includes(execution.state)){
      const {digest,...body}=execution;
      if(digest===valueDigest(body))intent={mode:execution.mode,state:execution.state};
    }
    let infrastructureFailure=false;
    if(phase==='FAILED'&&provider==='gitlab'&&pipelineId!==null){
      const original=store.object(projectId,'ci-infrastructure-failure',request.id) as {
        requestDigest:string;failure:GitLabInfrastructureFailure;digest:string;
      }|null;
      if(original){
        const {digest,...body}=original;
        infrastructureFailure=body.requestDigest===request.digest&&body.failure?.schema==='runtime-gitlab-infrastructure-failure/v1'&&
          body.failure.reason==='runner_system_failure'&&body.failure.inputDigest===request.inputDigest&&
          body.failure.runId===pipelineId&&digest===valueDigest(body);
      }
    }
    const blocker=reasonCode(intent?.state==='STOPPED'?execution?.reason:null)??reasonCode(progress?.reason)??
      (intent?.state==='STOPPED'?'EXECUTION_STOPPED':phase==='UNKNOWN'?'STAGE_OUTCOME_UNCONFIRMED':
        infrastructureFailure?'RUNNER_SYSTEM_FAILURE':phase==='FAILED'?'STAGE_FAILED':null);
    const observationRef=typeof progress?.observationRef==='string'&&digestPattern.test(progress.observationRef)?progress.observationRef:null;
    return {ordinal,requestId:request.id,previousRequestId,phase,provider,pipelineId,observationRef,blocker,intent};
  }
  const recovery=Object.fromEntries(Object.entries(instance.stages).filter(([,stage])=>stage.attempts>0).map(([stageId,stage])=>{
    const history=requests.get(stageId)??[];
    const historyComplete=recordsComplete&&history.length===stage.attempts&&history.at(-1)?.id===stage.requestId;
    // Never guess a predecessor or ordinal when a historical record is missing.
    const attempts=historyComplete?history.map((request,index)=>attempt(request,index+1,history[index-1]?.id??null)):
      history.filter(request=>request.id===stage.requestId).map(request=>attempt(request,stage.attempts,null));
    return [stageId,{attempts,historyComplete}];
  }));
  const current=instance.stages.candidate;
  const verification=instance.definition.nodes.find(node=>node.id==='verification');
  const candidateRequest=requests.get('candidate')?.at(-1);
  const outcome=current?.requestId?store.object(projectId,'stage-progress',current.requestId) as StageProgress|null:null;
  const observed=outcome?.observation?.outcome;
  const candidateHandoff=instance.candidateDigest&&current?.status==='PASSED'&&verification&&instance.stages.verification?.status==='PENDING'&&
    Date.parse(current.expiresAt??'')>Date.now()&&outcome?.requestId===current.requestId&&outcome.phase==='COMPLETE'&&observed?.candidate&&
    valueDigest(observed)===current.outcomeDigest&&candidateDigest(observed.candidate)===instance.candidateDigest?
    {candidateDigest:instance.candidateDigest,nextStageId:'verification' as const,status:'WAITING_E2E' as const,
      blockingStageIds:verification.dependsOn.filter(id=>instance.stages[id]?.status!=='PASSED'||Date.parse(instance.stages[id]?.expiresAt??'')<=Date.now()),
      origin:candidateRequest?.id===current.requestId?candidateOrigin(store,projectId,candidateRequest,instance):null}:null;
  return {recovery,candidateHandoff};
}

/** Monitor payload contains the pinned graph and observed stage facts only.
 * It never includes YAML, semantic configuration, credentials or editor payload.
 * The instance retains its original definition even after active changes. */
export function monitorSnapshot(store:RuntimeStore,actor:Principal,projectId:string,input:Record<string,unknown>){
  authorize(actor,projectId,'read');exact(input,[],['after','revision']);
  const revision=store.revision(projectId);
  if(input.revision!==undefined&&input.revision!==revision)reject('MONITOR_REVISION_CHANGED','Refresh the monitor snapshot before continuing pagination',409);
  if(input.after!==undefined&&input.revision===undefined)reject('MONITOR_REVISION_REQUIRED','Pagination must retain its original project revision');
  const after=input.after===undefined?undefined:string(input.after),page=store.monitorInstances(actor,projectId,after);
  const runMonitor=projectRunMonitor(store,actor,projectId);
  function project(row:unknown){
    const instance=inspectInstance(row as LifecycleInstance);
    if(instance.pins.projectId!==projectId)reject('CORRUPT_INSTANCE','Stored monitor instance belongs to another project',503);
    const orchestration=runMonitor(instance.id,instance.pinsDigest);
    const memory=orchestration?memoryMonitor(store,projectId,instance.id):null;
    return{...(memory?{memory}:{}),...(orchestration?{orchestration}:{}),id:instance.id,createdAt:instance.createdAt,definitionRevisionId:instance.pins.definitionRevisionId,base:instance.pins.base,goalRef:instance.pins.goalRef,targetRef:instance.pins.targetRef,loopRef:instance.pins.loopRef,candidateDigest:instance.candidateDigest,graph:instance.definition.nodes.map(n=>({id:n.id,source:n.source,stage:n.stage,dependsOn:n.dependsOn,checks:n.checks})),stages:instance.stages,...recoverySnapshot(store,projectId,instance)};
  }
  const instances:ReturnType<typeof project>[]=[];let bytes=2048;
  for(const row of page.rows){const instance=project(row),size=Buffer.byteLength(JSON.stringify(instance));if(bytes+size>200000)break;instances.push(instance);bytes+=size;}
  if(page.rows.length&&!instances.length)reject('MONITOR_LIMIT','One instance exceeds the supported monitor page',413);
  const projectPipeline=limitedPreview?undefined:projectPipelineMonitor(store,actor,projectId);
  return{projectId,revision,instances,...(projectPipeline?{projectPipeline}:{}),
    nextAfter:instances.length<page.rows.length?instances.at(-1)!.id:page.nextAfter,observedAt:new Date().toISOString(),readOnly:true};
}
export function monitorEvents(value:DashboardEventPage){
  // Keep the authenticated cursor/gap semantics, redact every event data body.
  return{projectId:value.projectId,cursor:value.cursor,watermark:value.watermark,gap:value.gap,events:value.events.map(value=>{const event=record(value);return{seq:event.seq,revision:event.revision,type:event.type,at:event.at};})};
}
