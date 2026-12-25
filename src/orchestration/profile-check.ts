import { randomUUID } from 'node:crypto';
import { valueDigest } from '../lifecycle/base.js';
import { exact, record, reject, slug, string } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';
import type { Mutation, MutationResult, RuntimeStore, StoredObject } from '../server/store.js';
import { ModelKeyBroker } from './credentials.js';
import { requireDigest } from './host-delegation.js';
import { bounded, privateRecord } from './operations.js';
import { type ModelScope, validateRole } from './profiles.js';
import { echoLimits, preparePaidEcho } from './worker.js';

const method='PAID_ECHO',checkKind='orchestration-profile-check',usedKind='orchestration-check-grant';
const ledgerKind='orchestration-profile-ledger',providerKind='orchestration-profile-provider';
const pendingKind='orchestration-profile-pending';
const item=(kind:string,id:string,value:unknown):StoredObject=>({kind,id,value});
const mutation=(type:string,data:Record<string,unknown>,objects:StoredObject[]):MutationResult=>
  ({objects,value:{...data,releaseAuthorized:false},event:{type,data}});

// A credential or scope change must not hide an unresolved claim
// for the same actor and role. Only a terminal observation or proof closes it.
function pending(actorId:string,roleId:string,checkId:string,status:string){
  return item(pendingKind,valueDigest([actorId,roleId]),{checkId,status});
}
export function checkNoPendingEcho(store:RuntimeStore,p:string,actorId:string,roleId:string){
  const prior=store.object(p,pendingKind,valueDigest([actorId,roleId]));
  if(prior&&record(prior).status==='UNRESOLVED')
    reject('RECONCILE_REQUIRED','Reconcile the original paid connection check',409);
}

function originalLedger(store:RuntimeStore,p:string,last:Record<string,unknown>){
  const ledger=store.object(p,ledgerKind,slug(last.checkId));
  if(!ledger||valueDigest(ledger)!==last.ledgerDigest)
    return reject('PROFILE_CHECK','Original connection ledger required',409);
  const {profileId,roleId,expiresAt,receiptId,ledgerDigest,...facts}=last;
  if(valueDigest(facts)!==ledgerDigest)reject('PROFILE_CHECK','Connection and ledger differ',409);
  return record(ledger);
}

export function inspectPaidLedger(store:RuntimeStore,p:string,current:unknown){
  if(!current||record(current).method!==method)return {};
  return {profileLedger:originalLedger(store,p,record(current))};
}

export async function writePaidCheck(store:RuntimeStore,actor:Principal,request:Mutation&{input:Record<string,unknown>},
                                     reauthorize:()=>Principal){
  const {projectId:p,input,requestId}=request,workspaceId=store.workspaceId;
  const role=validateRole(input.role),scope=record(input.scope) as unknown as ModelScope,checkId=slug(input.checkId);
  // This protocol can enforce a token ceiling but cannot promise a monetary
  // ceiling. The broker also refuses null reservations on capped profiles.
  if(scope.reservedCostMicros!==null)reject('MODEL_BUDGET','A monetary ceiling cannot be guaranteed for this check',409);
  const broker=new ModelKeyBroker(store.root,workspaceId);
  const resolve=()=>broker.resolve(actor,p,role,scope);
  const binding=resolve(),bindingDigest=valueDigest(binding);
  if(bindingDigest!==input.bindingDigest)reject('MODEL_CHANGED','Inspect the current binding',409);
  const common={workspaceId,projectId:p,principalId:actor.id,principalRevision:actor.revision,
    checkId,bindingDigest,method,...echoLimits};
  function grant(){
    const permit=privateRecord(store,'profile-check',p,checkId);
    const expiresAt=permit.expiresAt;
    const expected={...common,schema:'runtime-profile-check/v2',expiresAt};
    if(typeof expiresAt!=='number'||!Number.isSafeInteger(expiresAt)||expiresAt<=Date.now()||
       valueDigest(permit)!==valueDigest(expected))
      return reject('PROFILE_GRANT','Current one-shot paid permission required',403);
    return {expiresAt,permitDigest:valueDigest(permit)};
  }
  const {expiresAt,permitDigest}=grant();
  const profile={profileId:binding.profileId,roleId:role.id,expiresAt};
  const ref={...profile,checkId,bindingDigest,permitDigest,method};
  const marker={...ref,provider:binding.provider};
  const current=()=>store.object(p,checkKind,bindingDigest);
  function verify(){
    const now=reauthorize();
    authorize(now,p,'execution.request');
    if(now.id!==actor.id||now.revision!==actor.revision||grant().permitDigest!==permitDigest||
       valueDigest(resolve())!==bindingDigest)reject('PROFILE_GRANT','Connection authority changed',403);
  }
  const mutate=(apply:()=>MutationResult)=>store.mutate(actor,request,apply,reauthorize);
  if(request.operation==='orchestration.profile.save')return mutate(()=>{
    authorize(reauthorize(),p,'draft.write');
    verify();
    const last=record(current()??{});
    if(last.method!==method||last.status!=='VERIFIED'||last.checkId!==checkId||last.bindingDigest!==bindingDigest||
       last.principalId!==actor.id||last.principalRevision!==actor.revision||last.permitDigest!==permitDigest||
       last.observedModel!==binding.observedModel||last.expiresAt!==expiresAt||
       valueDigest(store.object(p,usedKind,checkId))!==valueDigest(marker))
      reject('PROFILE_CHECK','A matching verified paid connection is required',409);
    originalLedger(store,p,last);
    const observed=store.receipt(actor,p,slug(last.receiptId));
    const original=store.receipt(actor,p,string(last.requestId)),intent=record(original.result);
    if(observed.operation!=='profile-check-result'||valueDigest(observed.result)!==valueDigest({...last,releaseAuthorized:false})||
       original.operation!=='orchestration.profile.test'||intent.status!=='UNRESOLVED'||intent.permitDigest!==permitDigest||
       intent.requestDigest!==last.requestDigest||intent.challengeDigest!==last.challengeDigest)
      reject('PROFILE_CHECK','Original intent and result receipts required',409);
    const data={...ref,checkDigest:valueDigest(last),ledgerDigest:last.ledgerDigest};
    return mutation('profile-saved',data,[item('orchestration-profile-saved',bindingDigest,data)]);
  });

  const echo=preparePaidEcho(store.root,actor,{projectId:p,role,scope,binding});
  const deadline=Math.min(expiresAt,Date.parse(actor.expiresAt),Date.now()+echoLimits.timeoutMs);
  const initial={schema:'runtime-profile-ledger/v1',...common,permitDigest,requestId,
    requestDigest:echo.requestDigest,challengeDigest:echo.challengeDigest,deadline,
    status:'UNRESOLVED',checkedAt:null,providerRequestDigest:null,responseDigest:null,observedModel:null,
    inputTokens:null,outputTokens:null,tokens:null,costMicros:null,http:null};
  const intent={...initial,...profile,ledgerDigest:valueDigest(initial),receiptId:null};
  let claimed=false;
  const receipt=mutate(()=>{
    verify();
    checkNoPendingEcho(store,p,actor.id,role.id);
    if(store.object(p,usedKind,checkId)||store.object(p,ledgerKind,checkId)||record(current()??{}).status==='UNRESOLVED')
      reject('RECONCILE_REQUIRED','Inspect the original connection check',409);
    claimed=true;
    return mutation('profile-check-requested',intent,[item(usedKind,checkId,marker),item(checkKind,bindingDigest,intent),
      item(ledgerKind,checkId,initial),pending(actor.id,role.id,checkId,initial.status)]);
  });
  if(!claimed)return receipt;
  function verifyClaim(){
    verify();
    if(Date.now()>=deadline||valueDigest(current())!==valueDigest(intent)||
       valueDigest(store.object(p,ledgerKind,checkId))!==intent.ledgerDigest||
       valueDigest(store.object(p,usedKind,checkId))!==valueDigest(marker))
      reject('PROFILE_CHECK','Reconcile the original paid request',409);
    return deadline;
  }
  const observation=await echo.dispatch(verifyClaim);
  verifyClaim();
  const receiptId=randomUUID();
  const providerId=observation.providerRequestDigest?valueDigest([binding.provider,observation.providerRequestDigest]):null;
  const duplicate=providerId&&store.object(p,providerKind,providerId);
  // An ambiguous provider ID is never treated as a second bill or verified
  // success. Keep its response digest and require independent readback.
  const ledger={...initial,...(duplicate?{http:observation.http,responseDigest:observation.responseDigest}:observation),
    checkedAt:Date.now()};
  const result={...ledger,...profile,ledgerDigest:valueDigest(ledger),receiptId};
  store.mutate(actor,{operation:'profile-check-result',projectId:p,requestId:receiptId,permission:'execution.request',
    expectedRevision:store.revision(p),input:result},()=>{
    verifyClaim();
    const objects=[item(ledgerKind,checkId,ledger),item(checkKind,bindingDigest,result),
      pending(actor.id,role.id,checkId,ledger.status)];
    if(providerId&&!duplicate)objects.push(item(providerKind,providerId,{checkId,requestId}));
    return mutation('profile-check-observed',result,objects);
  },reauthorize);
  return receipt;
}

/** Independent, post-deadline readback only. No proof can restore the
 * original grant, verify a connection or authorize another model call. */
export function reconcilePaidCheck(store:RuntimeStore,actor:Principal,p:string,last:Record<string,unknown>){
  const initial=originalLedger(store,p,last),checkId=slug(last.checkId),bindingDigest=requireDigest(last.bindingDigest);
  const proof=privateRecord(store,'profile-check-proof',p,checkId);
  if(proof.schema!=='runtime-profile-check-proof/v2')reject('PROFILE_PROOF','Paid evidence required',409);
  exact(proof,['schema','workspaceId','projectId','checkId','bindingDigest','permitDigest','method','ledgerDigest',
    'requestId','requestDigest','reviewerId','reviewerRevision','evidenceDigest','outcome','observedAt',
    'providerRequestDigest','inputTokens','outputTokens','tokens','costMicros']);
  const {providerRequestDigest,inputTokens,outputTokens,tokens,costMicros,outcome}=proof;
  if(proof.workspaceId!==store.workspaceId||proof.projectId!==p||proof.method!==method||proof.checkId!==checkId||
     proof.bindingDigest!==bindingDigest||proof.permitDigest!==last.permitDigest||proof.ledgerDigest!==last.ledgerDigest||
     proof.requestId!==last.requestId||proof.requestDigest!==last.requestDigest||proof.reviewerId!==actor.id||
     proof.reviewerRevision!==actor.revision||bounded(proof.observedAt)<bounded(last.deadline)||bounded(proof.observedAt)>Date.now()||
     (outcome!=='NO_EFFECT'&&outcome!=='REJECTED'&&outcome!=='BILLED'))
    reject('PROFILE_PROOF','Independent evidence for this exact paid request required',409);
  if(providerRequestDigest!==null)requireDigest(providerRequestDigest);
  if(costMicros!==null)bounded(costMicros,0);
  const usage={providerRequestDigest,inputTokens,outputTokens,tokens,costMicros};
  if((tokens===null?inputTokens!==null||outputTokens!==null:bounded(tokens)!==bounded(inputTokens)+bounded(outputTokens))||
     (outcome==='BILLED'&&(tokens===null||providerRequestDigest===null))||
     (outcome==='NO_EFFECT'&&Object.values(usage).some(x=>x!==null))||
     Object.entries(usage).some(([k,v])=>initial[k]!==null&&initial[k]!==v))
    reject('PROFILE_PROOF','Inconsistent provider usage readback',409);
  const ledger={...initial,...usage,status:'RECONCILED',outcome,evidenceDigest:requireDigest(proof.evidenceDigest),
    proofDigest:valueDigest(proof)};
  const result={...last,...ledger,ledgerDigest:valueDigest(ledger)};
  const objects=[item(ledgerKind,checkId,ledger),item(checkKind,bindingDigest,result),
    pending(slug(last.principalId),slug(last.roleId),checkId,ledger.status)];
  if(providerRequestDigest!==null){
    const marker=record(store.object(p,usedKind,checkId));
    const providerId=valueDigest([slug(marker.provider),providerRequestDigest]);
    const prior=store.object(p,providerKind,providerId);
    if(prior&&(record(prior).checkId!==checkId||record(prior).requestId!==last.requestId))
      reject('PROFILE_PROOF','Another check already used this provider receipt',409);
    if(!prior)objects.push(item(providerKind,providerId,{checkId,requestId:last.requestId}));
  }
  return mutation('profile-check-reconciled',result,objects);
}
