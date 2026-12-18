import { lstatSync, realpathSync } from 'node:fs';
import { join } from 'node:path';
import { byteDigest, valueDigest } from '../lifecycle/base.js';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { canonical, exact, record, reject, ServiceError, slug, string } from '../server/errors.js';
import { authorize, currentPrincipal, type Principal, readPrivateJson } from '../server/security.js';
import {
  boundedList, checkModelDestination, modelDataClasses, modelEndpoint, modelName,
  type ModelBinding, type ModelScope, type ProbeTarget, type RoleProfile, validateRole, verifyModelProbe,
} from './profiles.js';

export type { ModelBinding, ModelScope } from './profiles.js';

interface KeyRegistration {
  id:string; authentication:'apiKey'; state:'ACTIVE'|'REVOKED'; revision:number; expiresAt:number;
  principalId:string; principalRevision:number; projectId:string; identityId:string;
  provider:string; endpoint:string; models:string[]; keyDigest:string;
}

interface Registration {
  id:string; projectId:string; roleIds:string[]; revision:number; bindingId:string;
  provider:string; endpoint:string; protocol:ProbeTarget['protocol']; keyRef:string;
  model:string; expectedModel:string; reasoning:string[]; dataClasses:string[];
  maxCostMicros:number|null; fallback:'disabled'|'approval-required';
}

function positive(value:unknown):number {
  if (!Number.isSafeInteger(value) || Number(value)<1)
    reject('MODEL_LIMIT','A positive bounded integer is required');
  return Number(value);
}

function keyRegistration(input:unknown):KeyRegistration {
  const k=record(input);
  exact(k,['id','authentication','state','revision','expiresAt','principalId','principalRevision',
    'projectId','identityId','provider','endpoint','models','keyDigest']);
  if (k.authentication!=='apiKey' || (k.state!=='ACTIVE' && k.state!=='REVOKED') ||
      !/^sha256:[0-9a-f]{64}$/.test(string(k.keyDigest,71)))
    return reject('MODEL_CREDENTIAL','A protected API key registration is required',403);
  return {
    id:slug(k.id),authentication:k.authentication,state:k.state,revision:positive(k.revision),
    expiresAt:positive(k.expiresAt),principalId:slug(k.principalId),principalRevision:positive(k.principalRevision),
    projectId:slug(k.projectId),identityId:slug(k.identityId),provider:slug(k.provider),
    endpoint:modelEndpoint(k.endpoint),models:boundedList(k.models,modelName),keyDigest:String(k.keyDigest),
  };
}

function registration(input:unknown):{profile:Registration;verification:unknown} {
  const p=record(input);
  exact(p,['id','projectId','roleIds','revision','bindingId','provider','endpoint','protocol','keyRef',
    'model','expectedModel','reasoning','dataClasses','maxCostMicros','fallback','verification']);
  if ((p.fallback!=='disabled' && p.fallback!=='approval-required') ||
      (p.protocol!=='openai-chat' && p.protocol!=='openai-responses' && p.protocol!=='anthropic-messages'))
    return reject('MODEL_PROFILE','Unsupported model protocol or fallback policy');
  return {profile:{
    id:slug(p.id),projectId:slug(p.projectId),roleIds:boundedList(p.roleIds,slug),
    revision:positive(p.revision),bindingId:slug(p.bindingId),provider:slug(p.provider),
    endpoint:modelEndpoint(p.endpoint),protocol:p.protocol,keyRef:slug(p.keyRef),
    model:modelName(p.model),expectedModel:modelName(p.expectedModel),
    reasoning:boundedList(p.reasoning,slug),dataClasses:modelDataClasses(p.dataClasses),
    maxCostMicros:p.maxCostMicros===null?null:positive(p.maxCostMicros),fallback:p.fallback,
  },verification:p.verification};
}

function privateDirectory(path:string) {
  const stat=lstatSync(path);
  if (realpathSync(path)!==path || !stat.isDirectory() || stat.uid!==process.getuid?.() ||
      (stat.mode & 0o777)!==0o700)
    reject('UNSAFE_MODEL_STORE','Use a protected local model store',503);
}

function loadCatalog(root:string, workspaceId:string) {
  const file=record(readPrivateJson(join(root,'model-profiles.json')));
  exact(file,['schema','workspaceId','credentials','profiles']);
  if (file.schema!=='runtime-model-profiles/v1' || file.workspaceId!==workspaceId ||
      !Array.isArray(file.credentials) || file.credentials.length>128 ||
      !Array.isArray(file.profiles) || file.profiles.length>128 || containsInlineSecret(canonical(file)))
    return reject('MODEL_CATALOG','Invalid protected model catalog',403);
  const keys=file.credentials.map(keyRegistration), profiles=file.profiles.map(registration);
  // A single reference may back many authorized roles. Aliases of one key
  // must not create independent quota pools, including after revocation.
  for (const values of [keys.map(k=>k.id),keys.map(k=>k.keyDigest),
                        profiles.map(p=>p.profile.id),profiles.map(p=>p.profile.bindingId)]) {
    if (new Set(values).size!==values.length)
      reject('MODEL_CONFLICT','Ambiguous model or credential registration',409);
  }
  return {keys,profiles};
}

function readKey(root:string, workspaceId:string, credential:KeyRegistration):string {
  const directory=join(root,'model-keys');
  privateDirectory(directory);
  const key=record(readPrivateJson(join(directory,credential.id+'.json')));
  exact(key,['schema','grantDigest','apiKey']);
  // The separate key file pins the entire authorized grant, including the
  // exact endpoint, model list, key bytes, principal, revision and expiry.
  if (key.schema!=='runtime-model-api-key/v1' ||
      key.grantDigest!==valueDigest({workspaceId,credential}) ||
      typeof key.apiKey!=='string' || !/^[A-Za-z0-9._~+\/-]{16,4096}={0,2}$/.test(key.apiKey) ||
      /^(?:glpat-|gh[pousr]_|github_pat_|eyJ[^.]*\.)/.test(key.apiKey) ||
      byteDigest(key.apiKey)!==credential.keyDigest)
    return reject('MODEL_CREDENTIAL','The protected model API key does not match its grant',403);
  return key.apiKey;
}

/** Construct only from the service's private state root. The operator installs
 * protected key files and atomically replaces the catalog to rotate or revoke
 * grants. Never cache credentials, even between preflight and worker startup. */
export class ModelKeyBroker {
  readonly #root:string;
  readonly #workspaceId:string;
  constructor(root:string,workspaceId:string) {
    this.#root=root;
    this.#workspaceId=slug(workspaceId);
  }

  #lookup(actor:Principal,projectId:string,input:RoleProfile,scope:ModelScope,now:number) {
    const role=validateRole(input), workspaceId=this.#workspaceId;
    if (role.route!=='opencode') reject('MODEL_ROUTE','Host delegation cannot use Runtime model credentials',403);
    positive(now);
    authorize(actor,projectId,'execution.request',now);
    exact(record(scope),['dataClasses','reservedCostMicros']);
    const labels=modelDataClasses(scope.dataClasses);
    const cost=scope.reservedCostMicros===null?null:positive(scope.reservedCostMicros);
    try {
      privateDirectory(this.#root);
      const current=currentPrincipal(this.#root,workspaceId,slug(actor.id));
      if (!current || current.revision!==actor.revision)
        return reject('MODEL_AUTHORITY','The original principal and revision are required',403);
      authorize(current,projectId,'execution.request',now);
      const {keys,profiles}=loadCatalog(this.#root,workspaceId);
      const selected=profiles.find(p=>p.profile.id===role.profileId);
      if (!selected || selected.profile.projectId!==projectId || !selected.profile.roleIds.includes(role.id))
        return reject('MODEL_SCOPE','No authorized role profile for this project',403);
      const {profile,verification}=selected, reasoning=role.reasoning??profile.reasoning[0];
      if (!profile.reasoning.includes(reasoning) || labels.some(label=>!profile.dataClasses.includes(label)))
        reject('MODEL_SCOPE','Reasoning or data exceeds the authorized profile',403);
      if (profile.maxCostMicros!==null && (cost===null || cost>profile.maxCostMicros))
        reject('MODEL_BUDGET','A reservation within this profile limit is required',409);
      const credential=keys.find(k=>k.id===profile.keyRef);
      if (!credential || credential.state!=='ACTIVE' || credential.expiresAt<=now)
        return reject('MODEL_CREDENTIAL','The scoped API key is missing, revoked or expired',403);
      if (credential.projectId!==projectId || credential.principalId!==current.id ||
          credential.principalRevision!==current.revision || credential.provider!==profile.provider ||
          !credential.models.includes(profile.model) || !credential.models.includes(profile.expectedModel))
        reject('MODEL_SCOPE','The API key is not authorized for this request',403);
      checkModelDestination(credential.endpoint,profile.endpoint);
      const probe=verifyModelProbe({
        bindingDigest:valueDigest({workspaceId,credential,profile}),identityId:credential.identityId,
        model:profile.model,expectedModel:profile.expectedModel,protocol:profile.protocol,
      },verification,now);
      const binding:ModelBinding={
        workspaceId,projectId,principalId:current.id,principalRevision:current.revision,
        roleId:role.id,roleDigest:valueDigest(role),scopeDigest:valueDigest(scope),
        profileId:profile.id,profileDigest:valueDigest(profile),bindingId:profile.bindingId,
        provider:profile.provider,endpoint:profile.endpoint,model:profile.model,identityId:credential.identityId,
        authentication:'apiKey',credentialSource:'scopedReference',protocol:profile.protocol,
        keyRefDigest:valueDigest({workspaceId,keyRef:credential.id,revision:credential.revision}),credentialRevision:credential.revision,
        reasoning,fallback:profile.fallback,...probe,
      };
      return {binding:Object.freeze(binding),key:readKey(this.#root,workspaceId,credential)};
    } catch (error) {
      if (error instanceof ServiceError) throw error;
      return reject('MODEL_UNAVAILABLE','Protected model registration unavailable',503);
    }
  }

  resolve(actor:Principal,projectId:string,role:RoleProfile,scope:ModelScope,now=Date.now()):ModelBinding {
    return this.#lookup(actor,projectId,role,scope,now).binding;
  }

  /** Only the restricted worker may supply this callback. Its result and
   * exceptions are never propagated as model evidence or service responses. */
  async withKey(actor:Principal,projectId:string,role:RoleProfile,scope:ModelScope,
                pinned:ModelBinding,consume:(apiKey:string)=>Promise<void>):Promise<void> {
    const {binding,key}=this.#lookup(actor,projectId,role,scope,Date.now());
    if (valueDigest(binding)!==valueDigest(pinned))
      reject('MODEL_CHANGED','Reconcile and reauthorize the changed binding before dispatch',409);
    try { await consume(key); }
    catch { reject('MODEL_WORKER_FAILED','Reconcile the original worker request before retrying',502); }
  }
}
