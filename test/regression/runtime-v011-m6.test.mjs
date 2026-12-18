import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { mkdtempSync, realpathSync, rmSync, copyFileSync, chmodSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { RuntimeStore } from '../../dist/server/store.js';
import { valueDigest as hash } from '../../dist/lifecycle/base.js';
import { prepareOperation, readOperation, operationObject, claimOperation, observeOperation, recoveryAction } from '../../dist/orchestration/journal.js';
import { initialControl, intervene, assertReusable } from '../../dist/orchestration/recovery.js';
import { freshProgress } from '../../dist/orchestration/scheduler.js';

const actor={id:'operator',revision:1,projects:['p'],permissions:['read','execution.request'],expiresAt:'2099-01-01T00:00:00Z'};
const intent={workspaceId:'ws',projectId:'p',instanceId:'run',taskId:'build',roleId:'dev',attemptId:'try-1',
  operationId:'ci-1',generation:1,route:'ci',inputDigest:hash('in'),authorityDigest:hash('auth'),scopeDigest:hash('scope'),deadlineMs:900};
const fact={operationId:'ci-1',attemptId:'try-1',generation:1,inputDigest:hash('in'),externalId:'pipeline-123',
  state:'RUNNING',resultDigest:null,sourceDigest:hash('source')};
const request=(id,rev)=>({operation:'example',requestId:id,projectId:'p',permission:'execution.request',input:intent,expectedRevision:rev});
const result=objects=>({objects,value:{operationId:intent.operationId},event:{type:'operation',data:{id:intent.operationId}}});
const root=t=>{const p=mkdtempSync(join(realpathSync(tmpdir()),'runtime-recovery-'));t.after(()=>rmSync(p,{recursive:true,force:true}));return p;};
function start(db){
  const seed=prepareOperation(db,intent);
  db.mutate(actor,request('intent',0),()=>result(seed.objects));
  return seed.operation;
}
test('crash after commit, restart, receipt replay and race do not grant a second launch',t=>{
  const path=root(t);
  const script=`
    import { RuntimeStore } from '${new URL('../../dist/server/store.js',import.meta.url)}';
    import { prepareOperation,claimOperation,operationObject } from '${new URL('../../dist/orchestration/journal.js',import.meta.url)}';
    const db=new RuntimeStore(process.argv[1],'ws');
    const seed=prepareOperation(db,${JSON.stringify(intent)});
    db.mutate(${JSON.stringify(actor)},${JSON.stringify(request('intent',0))},()=>({... ${JSON.stringify(result([]))},objects:seed.objects}));
    const claimed=claimOperation(seed.operation,'${hash('a')}',100,50);
    db.mutate(${JSON.stringify(actor)},${JSON.stringify(request('launch',1))},()=>({... ${JSON.stringify(result([]))},objects:[operationObject(claimed)]}));
    process.kill(process.pid,'SIGKILL');`;
  const child=spawnSync(process.execPath,['--input-type=module','-e',script,path],{timeout:10000});
  assert.equal(child.signal,'SIGKILL',child.stderr.toString());
  const db=new RuntimeStore(path,'ws');t.after(()=>db.close());
  assert.throws(()=>new RuntimeStore(path,'ws'),{code:'WRITER_ACTIVE'});
  const original=db.receipt(actor,'p','launch');
  assert.deepEqual(db.mutate(actor,request('launch',1),()=>assert.fail()),original);
  const claimed=readOperation(db,'p','ci-1');
  assert.equal(recoveryAction(claimed,151),'RECONCILE');
  assert.throws(()=>claimOperation(claimed,hash('b'),152,40),{code:'RECONCILE_REQUIRED'});
  assert.throws(()=>prepareOperation(db,{...intent,operationId:'ci-2'}),{code:'OPERATION_EXISTS'});
  assert.equal(observeOperation(claimed,fact,{worker:hash('a')},152).disposition,'AUDIT_ONLY');
  const recovery=observeOperation(claimed,fact,{readback:true},152);
  assert.equal(recovery.operation.externalId,'pipeline-123');
  const recovered=observeOperation(recovery.operation,{...fact,state:'SUBMITTED',resultDigest:hash('done')},{readback:true},153);
  assert.equal(recoveryAction(recovered.operation,154),'READ_RECEIPT');
});
test('CI follows only the original pipeline and unknown outcomes never permit a retry',t=>{
  const db=new RuntimeStore(root(t),'ws');t.after(()=>db.close());
  const claim=claimOperation(start(db),hash('a'),10,80);
  const running=observeOperation(claim,fact,{worker:hash('a')},12).operation;
  assert.equal(recoveryAction(running,15),'FOLLOW_ORIGINAL');
  assert.throws(()=>observeOperation(running,{...fact,externalId:'different'},{readback:true},16),{code:'FACT_SCOPE'});
  assert.throws(()=>observeOperation(running,fact,{worker:hash('b')},16),{code:'WRONG_HOLDER'});
  const unknown=observeOperation(running,{...fact,externalId:null,state:'UNKNOWN'},{worker:hash('a')},17).operation;
  assert.equal(unknown.externalId,'pipeline-123');
  assert.equal(recoveryAction(unknown,18),'RECONCILE');
  assert.equal(observeOperation(unknown,fact,{worker:hash('a')},20).disposition,'AUDIT_ONLY');
  assert.throws(()=>claimOperation(unknown,hash('a'),20,20),{code:'RECONCILE_REQUIRED'});
});
test('first durable v0.11 write raises the marker atomically, prior snapshot restores and object rollback fails closed',t=>{
  const p=root(t),backup=root(t);
  let db=new RuntimeStore(p,'ws');
  db.mutate(actor,request('old',0),()=>result([{kind:'stage-execution-intent',id:'old',value:{v:5}}]));
  const old=db.receipt(actor,'p','old');
  assert.throws(()=>db.mutate(actor,request('rejected',1),()=>result(prepareOperation(db,intent).objects),
    ()=>({...actor,revision:2})),{code:'AUTHORITY_CHANGED'});
  db.close();
  const file=join(p,'service.sqlite');
  function inspect(version,sql){
    const raw=new DatabaseSync(file);
    try{assert.equal(raw.prepare('pragma user_version').get().user_version,version);if(sql)raw.exec(sql);}finally{raw.close();}
  }
  inspect(5);
  const dest=join(backup,'service.sqlite');copyFileSync(file,dest);chmodSync(dest,0o600);
  db=new RuntimeStore(p,'ws');
  db.mutate(actor,request('created',1),()=>result(prepareOperation(db,intent).objects));db.close();
  inspect(6);
  db=new RuntimeStore(p,'ws');assert.deepEqual(db.receipt(actor,'p','old'),old);db.close();
  inspect(6,"DELETE FROM objects WHERE kind='orchestration-attempt'");
  assert.throws(()=>new RuntimeStore(p,'ws'),{code:'CORRUPT_STATE'});
  const restored=new RuntimeStore(backup,'ws');
  assert.deepEqual(restored.receipt(actor,'p','old'),old);assert.equal(restored.revision('p'),1);restored.close();
});
test('takeover requires quiescence, authenticated return and selective evidence invalidation',()=>{
  const item=(id,dependsOn=[])=>({pin:{id,dependsOn,writePaths:[id]},progress:{...freshProgress(2),phase:'VERIFIED',attemptId:id}});
  const tasks=[item('a'),item('b',['a']),item('c')];
  const go=(state,action,who=actor,readback={codeDigest:hash('base'),affectedTaskIds:[]})=>
    intervene('p',state,tasks,who,action,hash('reason'),readback,Date.now());
  const paused=go(initialControl(hash('base')),'PAUSE').control;
  tasks[0].progress.phase='UNKNOWN';
  assert.throws(()=>go(paused,'TAKE_OVER'),{code:'RECONCILE_REQUIRED'});
  const cancelled=go(paused,'CANCEL');
  assert.equal(cancelled.outstanding.length,1);
  assert.throws(()=>go(cancelled.control,'RESUME'),{code:'TERMINAL'});
  tasks[0].progress.phase='VERIFIED';
  const held=go(paused,'TAKE_OVER').control;
  assert.throws(()=>go(held,'RETURN',{...actor,id:'imposter'}),{code:'WRONG_OWNER'});
  assert.throws(()=>go(held,'RETURN',{...actor,expiresAt:'2001-01-01'}),{code:'FORBIDDEN'});
  const outside={codeDigest:hash('new'),affectedTaskIds:[]};
  assert.throws(()=>go(held,'RETURN',actor,outside),{code:'IMPACT_UNKNOWN'});
  const unchanged=go(held,'RETURN',actor,{...outside,impactDigest:hash('diff outside roles')});
  assert.deepEqual(unchanged.tasks.map(t=>t.progress.phase),['VERIFIED','VERIFIED','VERIFIED']);
  const restored=go(held,'RETURN',actor,{codeDigest:hash('new'),affectedTaskIds:['a']});
  assert.equal(restored.control.state,'PAUSED');
  assert.deepEqual(restored.tasks.map(t=>t.progress.phase),['PENDING','PENDING','VERIFIED']);
});
test('same actual agent needs a reset context and non-accumulating permissions, never an independent role',()=>{
  const binding={hostId:'desktop',agentId:'worker',contextId:'one',sessionId:'s'};
  const prior={binding,purpose:'design',attemptId:'one',tools:['read','write'],paths:['src'],settled:true};
  const use={...prior,purpose:'develop',attemptId:'two',binding:{...binding,contextId:'two'},paths:['src/a']};
  const cap={isolatedContext:true,attenuatedPermissions:true};
  assertReusable([prior],use,cap);
  for(const change of [{purpose:'review'},{binding},{tools:['shell']},{paths:['other']}]){
    assert.throws(()=>assertReusable([prior],{...use,...change},cap));
  }
  assert.throws(()=>assertReusable([{...prior,settled:false}],use,cap),{code:'AGENT_BUSY'});
  assert.throws(()=>assertReusable([prior],use,{...cap,isolatedContext:false}),{code:'NEW_AGENT_REQUIRED'});
});
