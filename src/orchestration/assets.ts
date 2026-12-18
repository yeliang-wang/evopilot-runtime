import { requireCurrentBase, valueDigest } from '../lifecycle/base.js';
import { bindingRequirements, validateBindings, type BindingValidation,
  type DefinitionBindingProvider } from '../lifecycle/bindings.js';
import { atPath, bindingPattern, containsInlineSecret, type EffectiveDefinition } from '../lifecycle/compiler.js';
import { canonical, exact, record, reject, slug, string } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';
import { requireDigest } from './host-delegation.js';

type Owner='ontology'|'harness';
interface Fact { revision:string; factsDigest:string }
interface AssetPin {
  owner:Owner; id:string; version:string; digest:string; projectId:string; visibility:'public'|'private';
  adapterRef:string; mappingRef:string; standardRef:string;
  publication:Fact; adapter:Fact; mapping:Fact; standard:Fact;
}
export interface AssetPins {
  schema:'runtime-asset-pins/v1'; workspaceId:string; projectId:string; semanticDigest:string;
  ontology:AssetPin; harness:AssetPin; readOnly:true; digest:string;
}
const blocked=():never=>reject('ASSET_NOT_CURRENT','Fresh registered publication and origin evidence required',409);

export function authorizeAssetRead(actor:Principal,projectId:string,operation:string):void {
  if(operation!=='native.package.readback'||!Number.isFinite(Date.parse(actor.expiresAt)))
    reject('ASSET_OPERATION_FORBIDDEN','Only published asset readback is available',403);
  authorize(actor,projectId,'read');
}
function selection(workspaceId:string,definition:EffectiveDefinition,actor:Principal) {
  slug(workspaceId);
  authorizeAssetRead(actor,definition.projectId,'native.package.readback');
  requireCurrentBase(definition.base);
  if(definition.schema!=='runtime-effective-lifecycle/v1'||definition.semantic.projectId!==definition.projectId||
    valueDigest(definition.semantic)!==definition.semanticDigest)blocked();
  const select=(owner:Owner):Omit<AssetPin,'publication'|'adapter'|'mapping'|'standard'>=>{
    const item=record(atPath(definition.semantic,'assets.'+owner));
    exact(item,['adapterRef','projectId','visibility','id','version','digest','standardRef','mappingRef','targetLevel']);
    const visibility=item.visibility,projectId=slug(item.projectId),version=string(item.version,128);
    if(visibility!=='private'&&visibility!=='public')return blocked();
    if(visibility==='private'&&projectId!==definition.projectId)
      reject('ASSET_SCOPE','Private asset belongs to another project',403);
    authorizeAssetRead(actor,projectId,'native.package.readback');
    if(!/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(version)||containsInlineSecret(canonical(item)))
      return blocked();
    const ref=(value:unknown)=>{
      const name=string(value);
      if(!bindingPattern.test(name))blocked();
      return name;
    };
    return {owner,projectId,visibility,version,id:slug(item.id),
      digest:requireDigest(item.digest),adapterRef:ref(item.adapterRef),mappingRef:ref(item.mappingRef),
      standardRef:ref(item.standardRef)};
  };
  return {ontology:select('ontology'),harness:select('harness')};
}

// In-process use only. The registered binding provider owns publication readback,
// package byte verification, compatibility and grade checks. Never deserialize a
// validation supplied by a host, YAML or MCP caller as trusted publication data.
export function pinValidatedAssets(workspaceId:string,definition:EffectiveDefinition,actor:Principal,
  validation:BindingValidation,previous?:AssetPins|string):AssetPins {
  const selected=selection(workspaceId,definition,actor),now=Date.now();
  if(validation?.ready!==true||!Array.isArray(validation.checks)||!Array.isArray(validation.issues)||
    validation.issues.length||!validation.expiresAt||!(Date.parse(validation.expiresAt)>now))return blocked();
  const required=bindingRequirements(definition);
  const checks=new Map(validation.checks.map(c=>{
    exact(record(c),['path','inputDigest','status','revision','factsDigest','evidenceRef','expiresAt']);
    return [string(c.path,512),c];
  }));
  if(required.length!==checks.size||validation.checks.length!==checks.size)blocked();
  let expiry=Infinity;
  for(const expected of required){
    const check=checks.get(expected.path);
    if(!check||check.inputDigest!==expected.inputDigest||check.status!=='VALID'||
      !(Date.parse(check.expiresAt)>now)||containsInlineSecret(canonical(check)))return blocked();
    for(const value of [string(check.evidenceRef,1024),string(check.revision,128)]){
      if(!value.trim()||/^(unknown|missing|latest|pending)$/i.test(value.trim()))blocked();
    }
    requireDigest(check.factsDigest);
    expiry=Math.min(expiry,Date.parse(check.expiresAt));
  }
  // Match validateBindings' stable stamp. Freshness and receipt locations
  // change across reads and must never take the place of stable owner facts.
  const stable=[...checks.values()].sort((a,b)=>a.path.localeCompare(b.path))
    .map(({path,inputDigest,revision,factsDigest,status})=>({path,inputDigest,revision,factsDigest,status}));
  if(valueDigest(stable)!==validation.stamp||Date.parse(validation.expiresAt)!==expiry)blocked();
  function pin(owner:Owner):AssetPin {
    function fact(suffix:string):Fact {
      const check=checks.get('assets.'+owner+suffix);
      if(!check)return blocked();
      return {revision:check.revision,factsDigest:check.factsDigest};
    }
    return {...selected[owner],publication:fact(''),adapter:fact('.adapterRef'),
      mapping:fact('.mappingRef'),standard:fact('.standardRef')};
  }
  const body={schema:'runtime-asset-pins/v1' as const,workspaceId,projectId:definition.projectId,
    semanticDigest:definition.semanticDigest,ontology:pin('ontology'),harness:pin('harness'),readOnly:true as const};
  const digest=valueDigest(body);
  if(previous!==undefined){
    const expected=typeof previous==='string'?previous:previous?.digest;
    if(expected!==digest||typeof previous!=='string'&&canonical(previous)!==canonical({...body,digest}))
      reject('ASSET_DRIFT','Pinned asset bytes, registration or selection changed. Pause and reconcile',409);
  }
  return {...body,digest};
}

// No owner command, mutation permit or caller-selected endpoint crosses this boundary.
export async function pinPublishedAssets(workspaceId:string,definition:EffectiveDefinition,actor:Principal,
  trustedBindings:DefinitionBindingProvider,previous?:AssetPins|string):Promise<AssetPins> {
  selection(workspaceId,definition,actor);
  const validation=await validateBindings(definition,actor,trustedBindings);
  return pinValidatedAssets(workspaceId,definition,actor,validation,previous);
}
