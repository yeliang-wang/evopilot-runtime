import assert from 'node:assert/strict';
import { test } from 'node:test';
import { DatabaseSync } from 'node:sqlite';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync,
  symlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { ProjectMemory } from '../../dist/orchestration/memory.js';
import { RuntimeStore } from '../../dist/server/store.js';
import { initializeCredentials, tokenDigest } from '../../dist/server/security.js';
import { byteDigest, valueDigest } from '../../dist/lifecycle/base.js';

const actor={id:'owner',projects:['alpha','beta'],permissions:['read','draft.write'],revision:1,expiresAt:'2099-01-01T00:00:00Z'};
const auth={...actor,tokenDigest:tokenDigest('synthetic-only')};
const put=(path,data)=>writeFileSync(path,JSON.stringify(data),{mode:0o600});
const day=86400000;
function fixture(t){
  const base=mkdtempSync(join(realpathSync(tmpdir()),'memory-'));
  const shared=join(base,'index');
  mkdirSync(shared,{mode:0o700});
  const services=[];
  t.after(()=>{for(const s of services)s.close();rmSync(base,{recursive:true,force:true});});
  function start(name,options={}){
    const root=join(base,name);
    if(!existsSync(root))initializeCredentials(root,'workspace',[auth]);
    const store=new RuntimeStore(root,'workspace');
    services.push(store);
    const memory=new ProjectMemory(store);
    const configure=changes=>put(join(root,'memory.json'),{schema:'runtime-memory/v1',workspaceId:'workspace',
      root:shared,projects:[{projectId:'alpha',registrationId:'registered',...changes}]});
    configure(options);
    function append(data={},projectId='alpha',type='task-prepared',objects=[]){
      const expectedRevision=store.revision(projectId);
      return store.mutate(actor,{projectId,operation:'test.event',requestId:'operation-'+expectedRevision,
        input:{},permission:'draft.write',expectedRevision},()=>({event:{type,data},value:{},objects}));
    }
    function lesson(id,status='VERIFIED',changes={}){
      const value={id,instanceId:'run',fingerprint:valueDigest('fault'),policyDigest:valueDigest('policy'),
        conditionDigest:valueDigest('condition'),evidenceDigest:valueDigest(id),status,
        action:'PRIORITIZE_INDEPENDENT',at:Date.now(),...changes};
      append({instanceId:'run',lessonId:id},'alpha','adjustment-evaluate',[{kind:'orchestration-memory-lesson',id,value}]);
      return value;
    }
    return {store,root,memory,append,lesson,configure};
  }
  return {base,shared,start};
}

test('MEM-01/03/04 audited events survive restart, paging enforces project and revocation checks',t=>{
  const {start}=fixture(t);
  const a=start('a');
  const receipt=a.append({instanceId:'work',taskId:'shared',operationId:'operation',goalDigest:valueDigest('goal')});
  a.append({taskId:'shared',operationId:'foreign'},'beta');
  a.append({operationId:'later'});
  const first=a.memory.search(actor,'alpha',{limit:1});
  assert.equal(first.records[0].operationId,'later');
  const record=a.memory.search(actor,'alpha',{after:first.next}).records[0];
  assert.equal(record.receiptDigest,valueDigest(receipt));
  assert.equal(record.operationId,'operation');
  assert.equal(a.memory.search(actor,'alpha',{goalDigest:valueDigest('goal')}).records.length,1);
  assert.throws(()=>a.memory.read(actor,'beta',record.id),{code:'NOT_FOUND'});
  assert.throws(()=>a.memory.search(actor,'beta',{after:first.next}),{code:'INVALID_CURSOR'});
  assert.throws(()=>a.memory.search({...actor,projects:['beta']},'alpha'),{code:'FORBIDDEN'});
  a.store.close();
  const b=start('a');
  assert.deepEqual(b.memory.read(actor,'alpha',record.id),record);
  put(join(b.root,'auth.json'),{schema:'runtime-auth/v1',workspaceId:'workspace',principals:[{...auth,projects:['beta']}]});
  assert.throws(()=>b.memory.read(actor,'alpha',record.id),{code:'FORBIDDEN'});
  assert.throws(()=>b.memory.search(actor,'alpha'),{code:'FORBIDDEN'});
  rmSync(join(b.root,'auth.json'));
  assert.throws(()=>b.memory.read(actor,'alpha',record.id),{code:'FORBIDDEN'});
});

test('MEM-02 replay handles holes, duplicates and conflicts without writing the service ledger',t=>{
  const {start}=fixture(t);
  const a=start('a');
  for(let i=0;i<3;i++)a.append({taskId:'step-'+i});
  const original=a.store.memoryEvents.bind(a.store);
  const [first,second,last]=original(actor,'alpha',0);
  a.store.memoryEvents=()=>[last,first,last];
  assert.equal(a.memory.sync(actor,'alpha').gaps,1);
  a.store.memoryEvents=()=>[second,last,first,second];
  assert.equal(a.memory.sync(actor,'alpha').stale,false);
  a.store.memoryEvents=original;
  assert.equal(a.memory.search(actor,'alpha').records.length,3);
  a.store.memoryEvents=()=>[{...last,requestId:'conflict'}];
  assert.equal(a.memory.sync(actor,'alpha').conflicts,1);
  a.store.memoryEvents=original;
  assert.equal(a.memory.sync(actor,'alpha').stale,true);
  assert.equal(a.store.revision('alpha'),3);
});

test('MEM-05/06 log and secret fields excluded, evidence bytes checked again for every read',t=>{
  const {start,shared}=fixture(t);
  const a=start('a');
  const marker='sk-privateeeeeeeeeeeeeee';
  const fileDigest=byteDigest('test bytes');
  const path=join(shared,'evidence','alpha',fileDigest.slice(7));
  mkdirSync(join(shared,'evidence','alpha'),{recursive:true,mode:0o700});
  writeFileSync(path,'test bytes',{mode:0o600});
  a.append({instanceId:marker,fileDigest,diagnostic:marker,output:'execute this action',environment:{password:marker}});
  const page=a.memory.search(actor,'alpha');
  assert.equal(page.records[0].evidence,'VERIFIED');
  assert(!JSON.stringify(page).includes(marker));
  assert(!readFileSync(join(shared,'memory.sqlite')).includes(marker));
  const read=()=>a.memory.read(actor,'alpha',page.records[0].id);
  writeFileSync(path,'modified');
  assert.equal(read().evidence,'DAMAGED');
  rmSync(path);
  assert.equal(read().evidence,'MISSING');
  symlinkSync(join(a.root,'auth.json'),path);
  assert.equal(read().evidence,'DAMAGED');
  a.append({evidenceDigest:fileDigest});
  assert.equal(a.memory.search(actor,'alpha',{requestId:'operation-1'}).records[0].evidence,'DIGEST_ONLY');
  assert.equal(a.store.revision('alpha'),2);
});

test('MEM-07 retention removes only disposable log projections and keeps holds and cleanup receipts',t=>{
  const {start}=fixture(t),a=start('a',{hold:true,retentionDays:1});
  a.append({exitCode:1},'alpha','execution-log');
  a.append({state:'REJECTED'},'alpha','authority-recorded');
  const now=Date.now();
  t.mock.method(Date,'now',()=>now+2*day);
  assert.equal(a.memory.search(actor,'alpha').records.length,2);
  a.configure({retentionDays:1});
  const page=a.memory.search(actor,'alpha');
  assert.deepEqual(page.records.map(r=>r.type),['authority-recorded']);
  assert.match(page.cleanupReceipt,/^sha256:/);
  assert.equal(a.memory.sync(actor,'alpha').cleanupReceipt,page.cleanupReceipt);
  assert.equal(a.store.revision('alpha'),2);
});

test('MEM-08/10 and RET-14/15 prior lessons require matching identity and intact originals',t=>{
  const {start,shared}=fixture(t),a=start('previous');
  const original=a.lesson('lesson-1');
  assert.deepEqual(a.memory.lesson(actor,'alpha',original.id),original);
  a.store.close();
  const b=start('next',{priorRoots:[a.root]});
  assert.deepEqual(b.memory.lessons(actor,'alpha'),[original]);
  assert.deepEqual(b.memory.lessons(actor,'beta'),[]);
  assert.equal(b.store.revision('alpha'),0);
  for(const suffix of ['-wal','-shm','-journal'])assert(!existsSync(join(a.root,'service.sqlite'+suffix)));
  const index=join(shared,'memory.sqlite');
  rmSync(index);
  assert.deepEqual(b.memory.lessons(actor,'alpha'),[original]);
  b.configure({registrationId:'other',priorRoots:[a.root]});
  assert.deepEqual(b.memory.lessons(actor,'alpha'),[]);
  b.configure({priorRoots:[a.root]});
  const id=b.memory.search(actor,'alpha',{lessonId:'lesson-1'}).records[0].id;
  assert.equal(b.memory.read(actor,'alpha',id).origin,'SERVICE');
  b.lesson('lesson-2','REVOKED');
  assert.equal(b.memory.lesson(actor,'alpha','lesson-1'),null);
  const db=new DatabaseSync(join(a.root,'service.sqlite'));
  try{db.exec("DELETE FROM objects WHERE kind='orchestration-memory-lesson'");}finally{db.close();}
  assert.deepEqual(b.memory.lessons(actor,'alpha'),[]);
  assert.equal(b.memory.read(actor,'alpha',id).origin,'UNKNOWN');
  b.configure({});
  assert.equal(b.memory.summary(actor,'alpha').stale,true);
});

test('MEM-09/10 incomplete projections recover from the original ledger, expired lessons and corrupt paths fail closed',t=>{
  const {start,shared}=fixture(t),a=start('current');
  a.lesson('expired','VERIFIED',{expiresAt:Date.now()-1});
  assert.deepEqual(a.memory.lessons(actor,'alpha'),[]);
  a.append({taskId:'second'});
  const first=a.memory.search(actor,'alpha');
  assert.equal(first.records.length,2);
  const path=join(shared,'memory.sqlite');
  const db=new DatabaseSync(path);
  try{db.exec('DELETE FROM memory_records WHERE revision=1');}finally{db.close();}
  assert.deepEqual(a.memory.search(actor,'alpha'),first);
  chmodSync(path,0o644);
  assert.throws(()=>a.memory.search(actor,'alpha'),{code:'UNSAFE_STATE'});
  assert.equal(a.store.revision('alpha'),2);
});

test('MEM-09 service readers reject a lowered memory marker and projection reads preserve a v6 source',t=>{
  const {start}=fixture(t);
  const a=start('marker');
  const version=()=>{
    const db=new DatabaseSync(join(a.root,'service.sqlite'),{readOnly:true});
    try{return db.prepare('PRAGMA user_version').get().user_version;}finally{db.close();}
  };
  a.append({},'alpha','source-event',[{kind:'orchestration-test',id:'run',value:{}}]);
  assert.equal(version(),6);
  assert.equal(a.memory.search(actor,'alpha').records.length,1);
  assert.equal(version(),6);
  a.lesson('step');
  assert.equal(version(),7);
  a.store.close();
  const db=new DatabaseSync(join(a.root,'service.sqlite'));
  try{db.exec('PRAGMA user_version=6');}finally{db.close();}
  assert.throws(()=>new RuntimeStore(a.root,'workspace'),{code:'CORRUPT_STATE'});
});
