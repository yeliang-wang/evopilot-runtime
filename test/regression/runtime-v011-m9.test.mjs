import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {chmodSync,copyFileSync,linkSync,mkdirSync,mkdtempSync,readFileSync,realpathSync,renameSync,rmSync,
 statSync,symlinkSync,unlinkSync,writeFileSync} from 'node:fs';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {DatabaseSync} from 'node:sqlite';
import {valueDigest as hash} from '../../dist/lifecycle/base.js';
import {projectRunMonitor} from '../../dist/orchestration/monitor.js';
import {dashboardEnvelope,monitorEvents,monitorSnapshot} from '../../dist/server/dashboard.js';
import {canonical} from '../../dist/server/errors.js';
import {RuntimeStore} from '../../dist/server/store.js';
import {initializeCredentials} from '../../dist/server/security.js';
import {budgetObjects,createBudgetLedger,reserveBudget,settleBudget} from '../../dist/orchestration/budget.js';
import {claimOperation,observeOperation,operationObject,prepareOperation} from '../../dist/orchestration/journal.js';
import {claimDelegation,offerDelegation,observeDelegation} from '../../dist/orchestration/host-delegation.js';
import {summarizeInstance,taskLayout,lastHostReport,isProjectPipeline,pipelineStates,isMemoryProjection,memoryDuration,memoryLabel} from '../../dashboard/src/model.ts';

const workspaceId='fixture',projectId='alpha',instanceId='run',pinsDigest=hash('pins'),authorityDigest=hash('permission');
const actor={id:'operator',projects:[projectId],revision:1,permissions:['read','execution.request'],expiresAt:'2099-01-01T00:00:00Z'};
const reader={...actor,id:'monitor',permissions:['read']};
function fixture(){
 const records=new Map();
 const write=({kind,id,value})=>records.set(kind+'/'+id,value);
 const store={workspaceId,object:(p,k,id)=>{assert.equal(p,projectId);return records.get(k+'/'+id)??null;}};
 const common={concurrency:5,tokens:null,costMicros:null,wallMs:10000};
 let ledger=createBudgetLedger(workspaceId,projectId,{project:common,instance:common,role:common,
   profile:common,credential:common,maxRetries:2,failureThreshold:3});
 const run={schema:'runtime-orchestration/v1',projectId,instanceId,pinsDigest,authorityDigest,
   control:{state:'ACTIVE'},tasks:[],principalId:'private-operator'};
 const scopeDigest=hash('scope'),inputDigest=hash('input');
 for(const [taskId,roleId,route,dependsOn] of [['design','architect','host-subagent',[]],
    ['develop','developer','opencode',['design']],['test','tester','host-subagent',['design']]]){
   const attemptId=taskId+'-attempt',operationId=taskId+'-operation',host=route==='host-subagent';
   const ids={workspaceId,projectId,instanceId,taskId,roleId,attemptId,operationId};
   ledger=reserveBudget(ledger,{...ids,profileId:'shared',keyRefDigest:host?null:hash('secret-key'),
     tokens:null,wallMs:500,costMicros:null},100).ledger;
   const intent={...ids,inputDigest,scopeDigest,authorityDigest,generation:1,deadlineMs:600};
   const prepared=prepareOperation(store,{...intent,route});
   prepared.objects.forEach(write);
   const binding={hostId:'host',sessionId:'private-session',agentId:'private-agent',contextId:'private-context',
     scopeDigest,supportsDelegation:true};
   const holder=hash(binding);
   let op=claimOperation(prepared.operation,holder,110,200);
   const state=taskId==='test'?'RUNNING':'SUBMITTED';
   const externalId='private-child',resultDigest=state==='RUNNING'?null:hash('candidate');
   if(host){
     let d=offerDelegation({...intent,principalId:actor.id,principalRevision:1,hostId:'host'});
     d=claimDelegation(d,actor,binding,d.intentDigest,110,200);
     for(const phase of state==='RUNNING'?['RUNNING']:['RUNNING','SUBMITTED']){
       d=observeDelegation(d,actor,binding,{generation:1,sequence:d.sequence+1,previousDigest:d.digest,childId:externalId,
         state:phase,resultDigest:phase==='RUNNING'?null:resultDigest},120).delegation;
     }
     write({kind:'orchestration-host',id:operationId,value:d});
   }else{
     write({kind:'orchestration-worker-receipt',id:operationId,value:{operationId,attemptId,generation:1,
       sourceDigest:hash('worker'),sessionId:'private-session',calls:[{model:'provider/observed-model',requestId:'request-123',
         identityId:'private-key',requestDigest:hash('request'),responseDigest:hash('response')}] }});
   }
   op=observeOperation(op,{operationId,attemptId,inputDigest,state,externalId,resultDigest,generation:1,
     sourceDigest:hash('observation')},{worker:holder},130).operation;
   write(operationObject(op));
   run.tasks.push({pin:{id:taskId,roleId,route,scopeDigest,dependsOn,writePaths:['private-path']},
     progress:{generation:1,attemptId,inputDigest,phase:taskId==='test'?'RUNNING':host?'VERIFIED':'REJECTED'}});
 }
 for(const [taskId,decision] of [['design','ACCEPT'],['develop','REJECT']]){
   const attemptId=taskId+'-attempt',operationId=taskId+'-operation';
   const {intentDigest}=store.object(projectId,'orchestration-operation',operationId);
   write({kind:'orchestration-proof',id:operationId,value:{schema:'runtime-task-proof/v1',workspaceId,projectId,instanceId,
     intentDigest,evidenceDigest:hash(taskId),decision,verifierId:'private-verifier'}});
   ledger=settleBudget(ledger,{attemptId,outcome:decision==='ACCEPT'?'SUCCEEDED':'FAILED',
     tokens:taskId==='develop'?45:null,costMicros:null,failureDigest:decision==='REJECT'?hash('rejected'):null},160).ledger;
 }
 budgetObjects(ledger).forEach(write);
 write({kind:'orchestration-run',id:instanceId,value:run});
 return {run,store,records,snapshot:(now=400)=>projectRunMonitor(store,reader,projectId,now)(instanceId,pinsDigest)};
}
test('DASH-01 / DASH-04 snapshot is project scoped and excludes private records and write operations',()=>{
 const {snapshot,store,run}=fixture();
 const projected=snapshot();
 assert.ok(!JSON.stringify(projected).includes('private-'));
 assert.throws(()=>projectRunMonitor(store,reader,'other'),{status:403});
 assert.equal(projectRunMonitor(store,reader,projectId)('legacy',pinsDigest),null);
 for(const operation of ['orchestration.run.start','orchestration.host.claim','orchestration.run.control'])
   assert.throws(()=>dashboardEnvelope({operation,projectId,input:{}},projectId),{status:403});
 assert.equal(summarizeInstance({id:instanceId,stages:{},orchestration:projected}).state,'需核对');
 run.projectId='other';
 assert.throws(()=>snapshot(),{code:'MONITOR_INTEGRITY'});
});
test('DASH-02 / LLM-09 mixed task graph retains dependencies, exact observation, evidence and review',()=>{
 const {snapshot}=fixture();
 const run=snapshot(),[design,dev,tests]=run.tasks;
 const {positions}=taskLayout(run.tasks);
 assert.equal(positions.get(dev.id).x,positions.get(tests.id).x);
 assert.notEqual(positions.get(dev.id).y,positions.get(tests.id).y);
 assert.deepEqual(dev.dependsOn,[design.id]);
 assert.equal(dev.roleId,'developer');
 const [call]=dev.attempts;
 assert.equal(call.actualRoute,'opencode');
 assert.equal(call.observedModel,'provider/observed-model');
 assert.equal(call.requestId,'request-123');
 assert.equal(call.decision,'REJECT');
 assert.equal(call.evidenceDigest,hash('develop'));
 assert.equal(call.tokens,45);
 assert.equal(tests.attempts[0].actualRoute,'host-subagent');
 assert.equal(tests.attempts[0].observedModel,null);
 assert.equal(tests.attempts[0].costMicros,null);
 assert.equal(tests.waiting,'HOST_DISCONNECTED');
 assert.equal(tests.attempts[0].recovery,'RECONCILE');
 // A trusted readback can settle a task without any later host event.
 // The last report must stay historical even after an ACCEPT or REJECT.
 const latest={...tests.attempts[0],hostState:'RUNNING',recovery:'READ_RECEIPT',waiting:null};
 for(const decision of ['ACCEPT','REJECT',null]){
   assert.equal(lastHostReport({...latest,decision}),'当时仍在执行');
 }
 assert.equal(lastHostReport({...latest,hostState:'UNKNOWN'}),'结果待核对');
 assert.equal(lastHostReport({...latest,hostState:'private-unsupported'}),'未知');
 for(const hostState of [null,'OFFERED','CLAIMED']){
   assert.equal(lastHostReport({...latest,hostState}),null);
 }
 assert.equal(lastHostReport({...call,hostState:'RUNNING'}),null);
});
test('DASH-03 replace a gapped snapshot from original attempts without replaying event bodies',()=>{
 const {snapshot,records}=fixture();
 assert.equal(snapshot(180).tasks[2].waiting,null);
 const after=snapshot();
 assert.deepEqual(snapshot(),after);
 assert.equal(new Set(after.tasks.flatMap(t=>t.attempts.map(a=>a.attemptId))).size,3);
 const event=monitorEvents({projectId,cursor:'opaque',watermark:{sequence:3000,revision:3000},
   gap:{code:'CURSOR_EXPIRED'},events:[{seq:3000,revision:3000,type:'fixture',at:100,data:'private'}]});
 assert.equal(event.gap.code,'CURSOR_EXPIRED');
 assert.ok(!JSON.stringify(event).includes('private'));
 records.get('orchestration-worker-receipt/develop-operation').attemptId='other';
 assert.throws(()=>snapshot(),{code:'MONITOR_INTEGRITY'});
});

const encode=value=>Buffer.from(canonical(value));
const pin=bytes=>createHash('sha256').update(bytes).digest('hex');
function pipelineFixture(t){
 const root=mkdtempSync(join(realpathSync(tmpdir()),'pipeline-monitor-'));
 const stateRoot=join(root,'state'),folder=join(root,projectId);
 const registry=join(stateRoot,'project-monitor.json'),ledgerPath=join(folder,'journal.sqlite3');
 initializeCredentials(stateRoot,workspaceId,[{...reader,tokenDigest:pin('test-credential')}]);
 const store=new RuntimeStore(stateRoot,workspaceId);
 mkdirSync(folder,{mode:0o700});
 const db=new DatabaseSync(ledgerPath);
 t.after(()=>{db.close();store.close();rmSync(root,{recursive:true,force:true});});
 chmodSync(ledgerPath,0o600);
 db.exec(`CREATE TABLE registration(id INTEGER PRIMARY KEY,binding BLOB NOT NULL,revoked INTEGER NOT NULL);
  CREATE TABLE runs(id TEXT PRIMARY KEY,data BLOB NOT NULL);
  CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT,run TEXT NOT NULL,data BLOB NOT NULL);
  CREATE INDEX events_run_seq ON events(run,seq);
  CREATE TABLE monitor(id TEXT PRIMARY KEY,data BLOB NOT NULL)`);
 const ledgerId=pin('first-ledger');
 const binding={ledgerId,validUntil:Math.floor(Date.now()/1000)+3600,config:{projectId},root:'private-path'};
 const bindingDigest=pin(encode(binding));
 db.prepare('INSERT INTO registration VALUES(1,?,0)').run(encode(binding));
 const info=statSync(ledgerPath,{bigint:true});
 const grant={projectId,ledgerPath,ledgerId,bindingDigest,dev:String(info.dev),ino:String(info.ino),
              readers:[{principalId:reader.id,revision:reader.revision}],expiresAt:reader.expiresAt};
 const enroll=(patch={},workspace=workspaceId)=>writeFileSync(registry,encode({
   schema:'runtime-project-monitor-registry/v1',workspaceId:workspace,projects:[{...grant,...patch}],
 }),{mode:0o600});
 const observe=(who=reader,project=projectId,input={})=>monitorSnapshot(store,who,project,input);
 const emit=(runId,state,executed,reused,lease=['running','recovering'].includes(state)?
  {observedUntil:Math.floor(Date.now()/1000)+185}:{})=>{
  const event=encode({proof:'private-proof',...(state==='running'?{dispatch:{}}:{})});
  const sequence=Number(db.prepare('INSERT INTO events(run,data) VALUES(?,?)').run(runId,event).lastInsertRowid);
  const monitor={state,sequence,executed,reused};
  const original=encode({projectId,runId,bindingDigest,monitor,plan:'private-plan',...lease});
  const projection={schema:'runtime-project-monitor/v1',projectId,runId,bindingDigest,ledgerId,
                    runDigest:pin(original),...monitor};
  db.prepare('INSERT OR REPLACE INTO runs VALUES(?,?)').run(runId,original);
  db.prepare('INSERT OR REPLACE INTO monitor VALUES(?,?)').run(runId,encode(projection));
  return {runId,...monitor};
 };
 return {registry,ledgerPath,db,grant,binding,enroll,observe,emit};
}

test('EQ-18 pipeline readback works without lifecycle instances and never exports private records',t=>{
 const {emit,observe,enroll,ledgerPath}=pipelineFixture(t);
 assert.equal(observe().projectPipeline,undefined);
 enroll();
 assert.deepEqual(observe().projectPipeline,{stale:false,runs:[]});
 const states=['waiting','running','failed','recovering','completed'];
 assert.deepEqual(Object.keys(pipelineStates),states);
 const expected=states.map((state,i)=>emit('run-'+i,state,i,2)).reverse();
 const before=readFileSync(ledgerPath);
 const snapshot=observe();
 assert.equal(snapshot.readOnly,true);
 assert.deepEqual(snapshot.instances,[]);
 assert.deepEqual(snapshot.projectPipeline,{stale:false,runs:expected});
 assert.equal(isProjectPipeline(snapshot.projectPipeline),true);
 assert.doesNotMatch(JSON.stringify(snapshot),/private-|ledger|observedUntil|[a-f0-9]{64}|journal\.sqlite3/);
 assert.deepEqual(readFileSync(ledgerPath),before);
 for(const patch of [{state:'running-again'},{reused:-1},{executed:1.2},{sequence:0},{raw:'secret'}])
  assert.equal(isProjectPipeline({stale:false,runs:[{...expected[0],...patch}]}),false);
 assert.equal(isProjectPipeline({stale:true,runs:expected}),false);
 for(let i=5;i<25;i++)emit('run-'+i,'waiting',0,0);
 const latest=emit('run-0','running',1,0);
 const recent=observe().projectPipeline.runs;
 assert.equal(recent.length,20);
 assert.deepEqual(recent[0],latest);
});

test('EQ-18 pipeline authorization is local, project-specific, revocable and time limited',t=>{
 const {emit,observe,enroll,db,binding,ledgerPath}=pipelineFixture(t);
 emit('run','waiting',0,0);
 enroll();
 assert.equal(observe(actor).projectPipeline,undefined);
 assert.equal(observe({...reader,revision:2}).projectPipeline,undefined);
 assert.throws(()=>observe({...reader,permissions:[]}),{status:403});
 assert.throws(()=>observe(reader,'other'),{status:403});
 for(const input of [{ledgerPath},{projectId:'other'},{runs:[]}])
  assert.throws(()=>observe(reader,projectId,input),{code:'INVALID_FIELDS'});
 for(const operation of ['pipeline.start','pipeline.register','pipeline.publish'])
  assert.throws(()=>dashboardEnvelope({operation,projectId,input:{}},projectId),{status:403});
 enroll({},'other');
 assert.equal(observe().projectPipeline,undefined);
 enroll({projectId:'other'});
 assert.equal(observe().projectPipeline,undefined);
 const stale=()=>assert.deepEqual(observe().projectPipeline,{stale:true,runs:[]});
 for(const patch of [{expiresAt:'2000-01-01T00:00:00Z'},{ledgerId:pin('other')},{bindingDigest:pin('other')},
                      {dev:'0'},{ino:'0'}]){enroll(patch);stale();}
 enroll();
 db.exec('UPDATE registration SET revoked=1');
 stale();
 db.exec('UPDATE registration SET revoked=0');
 for(const change of [{validUntil:1},{validUntil:null},{config:{projectId:'other'}},{ledgerId:pin('other')}]){
  const replacement=encode({...binding,...change});
  db.prepare('UPDATE registration SET binding=?').run(replacement);
  enroll({bindingDigest:pin(replacement)});
  stale();
 }
});

test('EQ-18 mismatched journal rows and old schemas cannot produce a live read',t=>{
 const {observe,enroll,emit,db}=pipelineFixture(t);
 enroll();
 emit('run','completed',4,2);
 const view=JSON.parse(Buffer.from(db.prepare('SELECT data FROM monitor').get().data));
 const stale=()=>assert.deepEqual(observe().projectPipeline,{stale:true,runs:[]});
 for(const change of [{runId:'other'},{ledgerId:pin('other')},{bindingDigest:pin('other')},{state:'running'},
                      {executed:3},{reused:0},{sequence:2},{runDigest:pin('other')},{raw:'private-proof'}]){
  db.prepare('UPDATE monitor SET data=?').run(encode({...view,...change}));
  stale();
 }
 db.prepare('UPDATE monitor SET data=?').run(encode(view));
 assert.equal(observe().projectPipeline.stale,false);
 db.exec("INSERT INTO events(run,data) VALUES('run',x'7b7d')");
 stale();
 db.exec('DELETE FROM events WHERE seq=2; DELETE FROM runs');
 stale();
 db.exec('DROP TABLE monitor');
 stale();
});

test('EQ-18 refuses a missing projection or original even outside the latest twenty runs',t=>{
 const {observe,enroll,emit,db}=pipelineFixture(t);
 enroll();
 for(let i=0;i<22;i++)emit('run-'+i,'completed',4,0);
 assert.equal(observe().projectPipeline.runs.length,20);
 for(const change of ["DELETE FROM monitor WHERE id='run-0'","DELETE FROM runs WHERE id='run-0'",
                      "UPDATE monitor SET id='other' WHERE id='run-0'"]){
  db.exec(change);
  assert.deepEqual(observe().projectPipeline,{stale:true,runs:[]});
  db.exec("DELETE FROM monitor WHERE id='other'");
  emit('run-0','completed',4,0);
  for(let i=1;i<22;i++)emit('run-'+i,'completed',4,0);
  assert.equal(observe().projectPipeline.runs.length,20);
 }
});

test('EQ-18 running and recovering observations expire independently of the registration',t=>{
 const {observe,enroll,emit}=pipelineFixture(t);
 enroll();
 const now=Math.floor(Date.now()/1000);
 for(const state of ['running','recovering']){
  for(const lease of [{},{observedUntil:now},{observedUntil:now+300},{observedUntil:now+1.5},
                      {observedUntil:String(now+185)}]){
   emit('run',state,1,0,lease);
   assert.deepEqual(observe().projectPipeline,{stale:true,runs:[]});
  }
  const expected=emit('run',state,1,0);
  assert.deepEqual(observe().projectPipeline,{stale:false,runs:[expected]});
 }
 emit('run','completed',4,0,{observedUntil:now+185});
 assert.deepEqual(observe().projectPipeline,{stale:true,runs:[]});
});

test('EQ-18 refuses replacement, linked or unprotected files and returns no path',t=>{
 const {observe,enroll,emit,registry,ledgerPath}=pipelineFixture(t);
 enroll();
 emit('run','waiting',0,0);
 const stale=()=>assert.deepEqual(observe().projectPipeline,{stale:true,runs:[]});
 for(const path of [registry,ledgerPath]){
  chmodSync(path,0o644);stale();chmodSync(path,0o600);
  linkSync(path,path+'.copy');stale();unlinkSync(path+'.copy');
  renameSync(path,path+'.original');symlinkSync(path+'.original',path);stale();
  unlinkSync(path);renameSync(path+'.original',path);
 }
 symlinkSync('missing',ledgerPath+'-wal');stale();unlinkSync(ledgerPath+'-wal');
 assert.equal(observe().projectPipeline.stale,false);
 renameSync(ledgerPath,ledgerPath+'.original');
 copyFileSync(ledgerPath+'.original',ledgerPath);
 stale();
});

test('DASH memory summaries preserve gaps, zero durations and historical effects without changing execution',()=>{
 const memory={at:100,blocked:['plan'],unknown:['host'],completed:1,failures:1,
   waitMs:null,workMs:0,diagnosis:'RECONCILE',adjustment:'ROLLED_BACK',effect:'REGRESSION',
   previousPriority:['build','review'],priority:['review','build'],stale:true,lessons:1,
   history:[{at:95,action:'PRIORITIZE_INDEPENDENT',effect:null}]};
 assert.ok(isMemoryProjection(memory));
 assert.equal(memoryDuration(0),'0 毫秒');
 assert.equal(memoryDuration(null),'未知');
 assert.equal(memoryLabel(memory.effect),'出现回归');
 const original={id:instanceId,createdAt:'2026-01-01T00:00:00Z',stages:{build:{status:'RUNNING'}}};
 const row=summarizeInstance({...original,memory});
 assert.deepEqual(row.memory,memory);
 assert.equal(row.state,summarizeInstance(original).state);
 assert.equal(summarizeInstance(original).memory,undefined);
 for(const patch of [{stale:1},{at:1e16},{workMs:-1},{lessons:'2'},{waitMs:undefined},
   {blocked:[{title:'private'}]},{unknown:['<script>']},{priority:['invalid path']},
   {diagnosis:'raw instructions with a secret'},{source:'private'},
   {history:[{...memory.history[0],raw:'private'}]}])
   assert.equal(isMemoryProjection({...memory,...patch}),false);
 for(const operation of ['memory.search','memory.read','lesson.search','retrospective.read','retrospective.create',
   'adjustment.preview','adjustment.propose','adjustment.decide','adjustment.apply','adjustment.evaluate','adjustment.invalidate'])
   assert.throws(()=>dashboardEnvelope({operation:'orchestration.'+operation,projectId,input:{}},projectId),
     {code:'DASHBOARD_OPERATION',status:403});
});
