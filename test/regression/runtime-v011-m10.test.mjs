import test from 'node:test';
import assert from 'node:assert/strict';
import {lifecycle,syntheticBindings,yaml} from '../fixtures/lifecycle-v090.mjs';
import {compileLifecycle} from '../../dist/lifecycle/compiler.js';
import {valueDigest} from '../../dist/lifecycle/base.js';
import {validateBindings} from '../../dist/lifecycle/bindings.js';
import {authorizeAssetRead,pinPublishedAssets,pinValidatedAssets} from '../../dist/orchestration/assets.js';

const actor={id:'reader',projects:['alpha'],permissions:['read'],revision:1,expiresAt:'2099-01-01T00:00:00Z'};
function fixture(){
  const data=lifecycle();
  const definition=compileLifecycle(yaml(data),'alpha').effective;
  const {provider,state}=syntheticBindings();
  const faults=new Map();
  const registered=async(...args)=>(await provider(...args)).map(c=>({...c,...faults.get(c.path)}));
  const pin=previous=>pinPublishedAssets('workspace',definition,actor,registered,previous);
  return {definition,state,faults,pin,registered};
}
for(const [i,owner] of ['ontology','harness'].entries()){
  test('ASSET-0'+(i+1)+' exact '+owner+' selection requires current publication and origin checks',async()=>{
    const {definition,state,faults,pin}=fixture();
    const first=await pin(),selected=definition.semantic.assets[owner],path='assets.'+owner;
    assert.equal(first[owner].digest,selected.digest);
    assert.equal(first[owner].version,selected.version);
    assert.equal(first[owner].adapterRef,selected.adapterRef);
    assert.equal(first[owner].adapter.revision,state.revision);
    assert.equal(first.readOnly,true);
    assert.deepEqual(await pin(first),first);
    for(const suffix of ['','.standardRef','.mappingRef','.adapterRef']){
      for(const status of ['UNKNOWN','INVALID','MISSING']){
        faults.set(path+suffix,{status});
        await assert.rejects(()=>pin(),{code:'ASSET_NOT_CURRENT'});
      }
      faults.clear();
    }
    const count=state.calls;
    for(const version of ['latest','main','^1.0','*','01.0.0']){
      selected.version=version;
      definition.semanticDigest=valueDigest(definition.semantic);
      await assert.rejects(()=>pin(),{code:'ASSET_NOT_CURRENT'});
    }
    assert.equal(state.calls,count);
  });
}
test('ASSET-03 repeated readback binds owner bytes, adapter, standard, mapping and project',async()=>{
  const {pin,definition,faults,registered}=fixture(),first=await pin();
  for(const owner of ['ontology','harness']){
    for(const suffix of ['','.adapterRef','.mappingRef','.standardRef']){
      faults.set('assets.'+owner+suffix,{factsDigest:valueDigest('changed')});
      await assert.rejects(()=>pin(first.digest),{code:'ASSET_DRIFT'});
      faults.clear();
    }
  }
  const validation=await validateBindings(definition,actor,registered);
  const consume=(result,prior)=>pinValidatedAssets('workspace',definition,actor,result,prior);
  assert.deepEqual(consume(validation,first),first);
  const forged=structuredClone(first);
  forged.harness.digest=valueDigest('replacement');
  assert.throws(()=>consume(validation,forged),{code:'ASSET_DRIFT'});
  assert.throws(()=>pinValidatedAssets('other',definition,actor,validation,first),{code:'ASSET_DRIFT'});
  for(const corrupt of [
    v=>v.checks.pop(),
    v=>v.checks.push(v.checks[0]),
    v=>v.checks[0].status='UNKNOWN',
    v=>v.checks[0].evidenceRef='unknown',
    v=>v.checks[0].inputDigest=valueDigest('other'),
    v=>v.checks[0].expiresAt='2001-01-01T00:00:00Z',
    v=>v.checks[0].factsDigest=valueDigest('other'),
    v=>v.stamp=null,
    v=>v.ready=false,
  ]){
    const bad=structuredClone(validation);
    corrupt(bad);
    assert.throws(()=>consume(bad),{code:'ASSET_NOT_CURRENT'});
  }
  definition.semantic.assets.ontology.digest=valueDigest('changed bytes');
  definition.semanticDigest=valueDigest(definition.semantic);
  assert.throws(()=>consume(validation),{code:'ASSET_NOT_CURRENT'});
  await assert.rejects(()=>pin(first),{code:'ASSET_DRIFT'});
});
test('ASSET-04 publication, mutation and foreign project are refused before provider access',async()=>{
  const {state,pin,registered,definition}=fixture();
  for(const operation of ['native.package.publish','native.package.validate','feedback.ingest','write'])
    assert.throws(()=>authorizeAssetRead(actor,'alpha',operation),{status:403});
  for(const wrong of [{projects:['other']},{permissions:[]},{expiresAt:'2001-01-01T00:00:00Z'}])
    await assert.rejects(()=>pinPublishedAssets('workspace',definition,{...actor,...wrong},registered),{status:403});
  definition.semantic.assets.harness.projectId='other';
  definition.semanticDigest=valueDigest(definition.semantic);
  await assert.rejects(()=>pin(),{status:403});
  assert.equal(state.calls,0);
});
