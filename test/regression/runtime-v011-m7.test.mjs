import assert from 'node:assert/strict';
import { mkdtempSync, realpathSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { valueDigest } from '../../dist/lifecycle/base.js';
import { RuntimeStore } from '../../dist/server/store.js';
import { canonical, ServiceError } from '../../dist/server/errors.js';
import {
  createBudgetLedger, budgetObjects, readBudgetLedger, budgetStatus, budgetUsage,
  reserveBudget, settleBudget, retryGrantDigest, grantBudgetRetries,
} from '../../dist/orchestration/budget.js';

const workspaceId = 'test-workspace', projectId = 'demo';
const credential = valueDigest({workspaceId,keyRef:'shared'});
const common = {concurrency:10,tokens:5000,costMicros:null,wallMs:50000};
const policy = {
  project:common, instance:common, role:common, profile:common, credential:common,
  maxRetries:2, failureThreshold:3,
};
const start = overrides => createBudgetLedger(workspaceId,projectId,{...policy,...overrides});
const request = (id,changes={}) => ({
  workspaceId,projectId,instanceId:'run',roleId:'dev',taskId:'task-'+id,
  attemptId:'attempt-'+id,operationId:'operation-'+id,profileId:'shared',keyRefDigest:credential,
  tokens:100,costMicros:null,wallMs:1000,...changes,
});
const receipt = (id,changes={}) => ({
  attemptId:'attempt-'+id,outcome:'SUCCEEDED',tokens:30,costMicros:null,failureDigest:null,...changes,
});
const failure = (id,cause) => receipt(id,{outcome:'FAILED',failureDigest:valueDigest(cause)});
const project = {kind:'project'};
const actor = {
  id:'operator', revision:1, projects:[projectId], expiresAt:'2099-01-01T00:00:00Z',
  permissions:['read','execution.request','decision.record'],
};
const denied = (code,fn) => assert.throws(fn,e => e instanceof ServiceError && e.code === code);

// Exercise the same synchronous SQLite transaction and durable receipt paths
// as the service. Each competing client reads the balance inside the writer.
function fixture(t,overrides={}) {
  const root = mkdtempSync(join(realpathSync(tmpdir()),'runtime-budget-'));
  let store = new RuntimeStore(root,workspaceId), sequence = 0;
  t.after(() => { store.close(); rmSync(root,{recursive:true,force:true}); });
  const read = () => readBudgetLedger(workspaceId,projectId,(kind,id) => store.object(projectId,kind,id));
  function write(input, run, requestId='request-'+(++sequence)) {
    return store.mutate(actor,{projectId,operation:'fixture.budget',requestId,expectedRevision:store.revision(projectId),
      permission:'execution.request',input},() => {
      const old = read();
      const {ledger,replay} = run(old ?? start(overrides));
      const result = {digest:ledger.digest,replay};
      return {objects:budgetObjects(ledger,old),value:result,event:{type:'budget-recorded',data:result}};
    });
  }
  return {read,write,
    reserve:(input,now,id) => write(input,l => reserveBudget(l,input,now),id),
    settle:(input,now,id) => write(input,l => settleBudget(l,input,now),id),
    restart:() => { store.close(); store = new RuntimeStore(root,workspaceId); },
  };
}

test('BUD-01/02 project admission across instances, distinct settlement clients and replay after restart', async t => {
  const db = fixture(t,{project:{...common,concurrency:2}});
  const proposals = [1,2,3].map(i => request(i,{instanceId:'run-'+i}));
  const attempts = await Promise.allSettled(proposals.map(r => Promise.resolve().then(() => db.reserve(r,10))));
  assert.deepEqual(attempts.map(a => a.status),['fulfilled','fulfilled','rejected']);
  assert.equal(attempts[2].reason.code,'CONCURRENCY_LIMIT');
  assert.equal(budgetUsage(db.read(),project).openHolds,2);
  const writes = await Promise.all(['client-a','client-b'].map(id =>
    Promise.resolve().then(() => db.settle(receipt(1),20,id))));
  assert.deepEqual(writes.map(r => r.result.replay),[false,true]);
  assert.equal(writes[0].result.digest,writes[1].result.digest);
  db.restart();
  assert.deepEqual(db.settle(receipt(1),30,'client-a'),writes[0]);
  assert.equal(db.reserve(proposals[0],40).result.replay,true);
  denied('SETTLEMENT_CONFLICT',() => db.settle(receipt(1,{tokens:31}),50));
  denied('REQUEST_CONFLICT',() => db.settle(receipt(1,{tokens:31}),50,'client-a'));
  const after = budgetUsage(db.read(),project);
  assert.deepEqual([after.openHolds,after.settlements,after.actual.tokens,after.reserved.tokens],[1,1,30,100]);
  db.reserve(proposals[2],50);
  db.settle(receipt(2),51);
  db.settle(receipt(3),52);
  assert.equal(budgetUsage(db.read(),project).openHolds,0);
});

test('R3-BUD-01 shared profile and credential retain distinct role usage and unknown price', () => {
  const capped = {...common,tokens:200};
  let ledger = start({project:capped,instance:capped,profile:capped,credential:capped});
  const dev = request(1,{budgetId:'shared'});
  const tester = request(2,{budgetId:'shared',roleId:'test'});
  ledger = reserveBudget(ledger,dev,10).ledger;
  ledger = reserveBudget(ledger,tester,20).ledger;
  assert.deepEqual(ledger.reservations.map(r => r.request.attemptId),['attempt-1','attempt-2']);
  assert.equal(budgetUsage(ledger,project).reserved.tokens,200);
  denied('TOKEN_LIMIT',() => reserveBudget(ledger,request(3,{tokens:1}),21));
  ledger = settleBudget(ledger,receipt(1,{tokens:80,costMicros:53}),30).ledger;
  ledger = settleBudget(ledger,receipt(2,{tokens:35}),40).ledger;
  const replay = settleBudget(ledger,receipt(1,{tokens:80,costMicros:53}),50);
  assert.equal(replay.replay,true);
  assert.equal(replay.ledger.digest,ledger.digest);
  for (const scope of [project,{kind:'instance',id:'run'},{kind:'credential',id:credential},{kind:'profile',id:'shared'}]) {
    const u = budgetUsage(ledger,scope);
    assert.deepEqual([u.settlements,u.openHolds,u.remaining.tokens],[2,0,85]);
    assert.deepEqual(u.actual,{tokens:115,wallMs:40,costMicros:null});
  }
  assert.deepEqual(budgetUsage(ledger,{kind:'role',id:'dev'}).actual,{tokens:80,costMicros:53,wallMs:20});
  assert.deepEqual(budgetUsage(ledger,{kind:'role',id:'test'}).actual,{tokens:35,costMicros:null,wallMs:20});
});

test('Each scope independently constrains concurrent and cumulative usage, including one credential behind two profiles', () => {
  const distinct = {instanceId:'other',roleId:'test',profileId:'other',keyRefDigest:valueDigest('other')};
  for (const [kind,binding] of Object.entries({
    project:{}, instance:{instanceId:'run'}, role:{roleId:'dev'},
    profile:{profileId:'shared'}, credential:{keyRefDigest:credential},
  })) {
    const same = {...distinct,...binding};
    const limit = {concurrency:1,tokens:110,costMicros:80,wallMs:1000};
    const p = kind === 'project' ? {project:limit} : {overrides:[{kind,id:Object.values(binding)[0],limit}]};
    const first = request(1,{costMicros:80});
    const next = changes => request(2,{...same,tokens:1,costMicros:1,wallMs:1,...changes});
    const held = reserveBudget(start(p),first,10).ledger;
    denied('CONCURRENCY_LIMIT',() => reserveBudget(held,next(),11));
    if (kind !== 'project') assert.equal(reserveBudget(held,request(2,distinct),12).replay,false);
    const settled = settleBudget(held,receipt(1,{costMicros:50}),100).ledger;
    denied('TOKEN_LIMIT',() => reserveBudget(settled,next({tokens:81}),110));
    denied('COST_LIMIT',() => reserveBudget(settled,next({costMicros:31}),110));
    denied('TIME_LIMIT',() => reserveBudget(settled,next({wallMs:911}),110));
    assert.equal(reserveBudget(settled,next({tokens:80,costMicros:30,wallMs:910}),110).replay,false);
  }
});

test('BUD-03 deadline pauses without releasing the slot or treating an uncertain effect as a retry', () => {
  const ledger = reserveBudget(start({project:{...common,concurrency:1}}),request(1,{wallMs:50}),100).ledger;
  assert.equal(budgetStatus(ledger,'run','task-1',149).state,'RESERVED');
  const status = budgetStatus(ledger,'run','task-1',150);
  assert.deepEqual([status.state,status.reason,status.retries],['PAUSED','TIME_LIMIT',0]);
  assert.equal(budgetUsage(ledger,project,180).reserved.wallMs,80);
  denied('TIME_LIMIT',() => reserveBudget(ledger,request(2,{taskId:'task-1'}),180));
  denied('INVALID_BUDGET',() => settleBudget(ledger,receipt(1,{outcome:'UNKNOWN'}),180));
  denied('CONCURRENCY_LIMIT',() => reserveBudget(ledger,request(2),180));
  const reconciled = settleBudget(ledger,receipt(1),180).ledger;
  assert.equal(budgetStatus(reconciled,'run','task-1',200).reason,'TIME_LIMIT');
  const u = budgetUsage(reconciled,project,200);
  assert.deepEqual([u.openHolds,u.actual.wallMs,u.overruns],[0,80,1]);
});

test('BUD-04 same-cause failures stop exactly at the threshold across restarts and distinct errors reset only the streak', t => {
  const db = fixture(t,{maxRetries:6});
  const task = i => request(i,{taskId:'build'});
  for (const [i,cause] of ['network','network','compile','compile','compile'].entries()) {
    db.reserve(task(i),10*i);
    db.settle(failure(i,cause),10*i+1);
    db.restart();
    assert.equal(budgetStatus(db.read(),'run','build',10*i+2).consecutiveFailures,[1,2,1,2,3][i]);
  }
  const s = budgetStatus(db.read(),'run','build',100);
  assert.deepEqual([s.state,s.reason,s.failureDigest,s.retries],['PAUSED','REPEATED_FAILURE',valueDigest('compile'),4]);
  denied('REPEATED_FAILURE',() => db.reserve(task(6),100));
  assert.equal(db.read().reservations.length,5);
});

test('BUD-05 an exact, current, authenticated retry increase survives restart without resetting consumption', t => {
  const db = fixture(t);
  const task = i => request(i,{taskId:'retry'});
  for (let i=0;i<=2;i++) {
    db.reserve(task(i),10*i);
    db.settle(failure(i,'cause-'+i),10*i+1);
  }
  const status = () => budgetStatus(db.read(),'run','retry',100);
  assert.equal(status().retries,2);
  db.restart();
  assert.deepEqual([status().reason,status().retries],['RETRY_LIMIT',2]);
  denied('RETRY_LIMIT',() => db.reserve(task(3),30));
  const input = {instanceId:'run',taskId:'retry',authorizationId:'decision',delta:1};
  const decision = {subjectDigest:retryGrantDigest(db.read(),input),principalId:actor.id,principalRevision:actor.revision,
    expiresAt:50,decision:'APPROVED'};
  const apply = (grant=input,approval=decision,principal=actor,now=30) =>
    db.write(grant,l => grantBudgetRetries(l,grant,principal,now,id => id === 'decision' ? approval : null));
  for (const bad of [null,{...decision,decision:'REJECTED'},{...decision,expiresAt:30},
    {...decision,principalId:'other'},{...decision,principalRevision:2},{...decision,subjectDigest:valueDigest('other')}])
    denied('BUDGET_APPROVAL_REQUIRED',() => apply(input,bad));
  for (const change of [{delta:2},{taskId:'other'},{instanceId:'other'},{authorizationId:'other'}])
    denied('BUDGET_APPROVAL_REQUIRED',() => apply({...input,...change}));
  for (const change of [{permissions:['read']},{projects:['other']},{expiresAt:'1970-01-01T00:00:00Z'}])
    denied('FORBIDDEN',() => apply(input,decision,{...actor,...change}));
  assert.equal(db.read().grants.length,0);
  assert.equal(apply().result.replay,false);
  db.restart();
  assert.equal(apply().result.replay,true);
  denied('GRANT_CONFLICT',() => apply({...input,delta:2}));
  assert.deepEqual([status().state,status().maxRetries,status().retries],['READY',3,2]);
  db.reserve(task(3),31);
  db.settle(failure(3,'different'),32);
  assert.deepEqual([status().reason,status().retries],['RETRY_LIMIT',3]);
  assert.equal(db.read().grants.length,1);
});

test('Unknown usage remains unknown under finite limits, observed overruns are never discarded', () => {
  const p = {...common,costMicros:70};
  const capped = start({credential:p});
  for (const change of [{costMicros:null},{tokens:null}])
    denied('BUDGET_UNKNOWN',() => reserveBudget(capped,request(1,{costMicros:40,...change}),10));
  const held = reserveBudget(capped,request(1,{costMicros:40}),10).ledger;
  assert.equal(budgetUsage(held,project).inFlightOverrunPossible,true);
  for (const change of [{tokens:null,costMicros:10},{tokens:12,costMicros:null}]) {
    const settled = settleBudget(held,receipt(1,change),20).ledger;
    const usage = budgetUsage(settled,{kind:'credential',id:credential});
    assert.deepEqual(usage.actual,{...change,wallMs:10});
    assert.equal(usage.openHolds,0);
    denied('BUDGET_UNKNOWN',() => reserveBudget(settled,request(2,{costMicros:10}),30));
  }
  const settled = settleBudget(held,receipt(1,{tokens:120,costMicros:81}),20).ledger;
  const u = budgetUsage(settled,{kind:'credential',id:credential});
  assert.deepEqual([u.actual.costMicros,u.overruns,u.remaining.costMicros],[81,1,0]);
  denied('COST_LIMIT',() => reserveBudget(settled,request(2,{costMicros:1}),30));
  const free = {...common,tokens:null};
  const host = start({project:free,instance:free,role:free,profile:free,credential:{...common,concurrency:0}});
  const r = request(1,{tokens:null,costMicros:null,keyRefDigest:null});
  const end = settleBudget(reserveBudget(host,r,10).ledger,receipt(1,{tokens:null}),20).ledger;
  assert.deepEqual(budgetUsage(end,project).actual,{tokens:null,costMicros:null,wallMs:10});
  assert.equal(budgetUsage(end,{kind:'credential',id:credential}).settlements,0);
});

test('Attempt and operation identity, immutable task role, terminal outcomes and independent shared retry limits', () => {
  const req = request(1);
  const original = reserveBudget(start({role:{...common,maxRetries:1}}),req,10).ledger;
  const held = JSON.parse(JSON.stringify(original));
  assert.equal(reserveBudget(held,req,20).replay,true);
  for (const change of [{taskId:'other'},{attemptId:'other'},{operationId:'other'},{tokens:1},
    {roleId:'other'},{keyRefDigest:null},{profileId:'other'}])
    denied('RESERVATION_CONFLICT',() => reserveBudget(held,{...req,...change},20));
  denied('TASK_NOT_READY',() => reserveBudget(held,request(2,{taskId:req.taskId}),20));
  for (const outcome of ['SUCCEEDED','CANCELLED']) {
    const end = settleBudget(held,receipt(1,{outcome}),20).ledger;
    denied('TASK_NOT_READY',() => reserveBudget(end,request(2,{taskId:req.taskId}),30));
  }
  assert.deepEqual(original,held);
  let ledger = settleBudget(held,failure(1,'compile'),20).ledger;
  denied('BUDGET_SCOPE',() => reserveBudget(ledger,request(2,{taskId:req.taskId,roleId:'new'}),21));
  ledger = reserveBudget(ledger,request(2,{taskId:req.taskId}),21).ledger;
  ledger = reserveBudget(ledger,request(3),22).ledger;
  ledger = settleBudget(ledger,failure(3,'other'),23).ledger;
  denied('RETRY_LIMIT',() => reserveBudget(ledger,request(4,{taskId:'task-3'}),24));
  assert.equal(budgetUsage(ledger,{kind:'role',id:'dev'}).retries,1);
});

test('Malformed amounts, unknown fields, untrusted input and conflicting time cannot alter the balance', () => {
  const ledger = start();
  for (const bad of [-1,0,1.5,Number.MAX_SAFE_INTEGER+1,Infinity,NaN,'1'])
    for (const field of ['tokens','costMicros','wallMs'])
      denied('INVALID_BUDGET',() => reserveBudget(ledger,request(1,{[field]:bad}),10));
  for (const field of ['workspaceId','projectId'])
    denied('BUDGET_SCOPE',() => reserveBudget(ledger,request(1,{[field]:'other'}),10));
  denied('INVALID_FIELDS',() => reserveBudget(ledger,request(1,{apiKey:'unsafe'}),10));
  denied('INVALID_DIGEST',() => reserveBudget(ledger,request(1,{keyRefDigest:'raw'}),10));
  denied('INVALID_BUDGET',() => reserveBudget(ledger,request(1),Number.MAX_SAFE_INTEGER));
  const override = {kind:'role',id:'test',limit:common};
  denied('INVALID_BUDGET',() => start({overrides:[override,override]}));
  denied('RESERVATION_MISSING',() => settleBudget(ledger,receipt(1),10));
  const held = reserveBudget(ledger,request(1),10).ledger;
  denied('BUDGET_CLOCK_REGRESSION',() => settleBudget(held,receipt(1),9));
  for (const change of [{tokens:-1},{costMicros:NaN},{outcome:'FAILED'},{failureDigest:valueDigest('other')}])
    denied('INVALID_BUDGET',() => settleBudget(held,receipt(1,change),20));
  held.policy.maxRetries++;
  denied('CORRUPT_BUDGET',() => reserveBudget(held,request(2),20));
});

test('SQLite object pages preserve early reservation identity beyond one object and fail closed on missing or altered pages', () => {
  const limit = {concurrency:500,tokens:50000,costMicros:null,wallMs:500000};
  let ledger = start({project:limit,instance:limit,role:limit,profile:limit,credential:limit});
  const long = i => request(i,Object.fromEntries(['taskId','attemptId','operationId','instanceId','roleId','profileId','budgetId']
    .map(k => [k,'a'.repeat(60)+i])));
  for (let i=1;i<=340;i++) ledger = reserveBudget(ledger,long(i),100).ledger;
  denied('INPUT_LIMIT',() => canonical(ledger));
  const pages = new Map(budgetObjects(ledger).map(item => [item.id,JSON.parse(canonical(item.value))]));
  const read = (kind,id) => pages.get(id) ?? null;
  const restore = () => readBudgetLedger(workspaceId,projectId,read);
  assert.equal(restore().digest,ledger.digest);
  const first = long(1);
  const settled = settleBudget(ledger,receipt(1,{attemptId:first.attemptId}),150).ledger;
  const updates = budgetObjects(settled,ledger);
  assert.equal(updates.length,2);
  for (const item of updates) pages.set(item.id,JSON.parse(canonical(item.value)));
  assert.equal(reserveBudget(restore(),first,160).replay,true);
  assert.equal(budgetUsage(restore(),project).openHolds,339);
  denied('CORRUPT_BUDGET',() => readBudgetLedger(workspaceId,'other',read));
  const original = pages.get('reservations-100');
  pages.delete('reservations-100');
  denied('CORRUPT_BUDGET',restore);
  pages.set('reservations-100',original);
  original[0].startedAt++;
  denied('CORRUPT_BUDGET',restore);
  pages.delete('current');
  denied('CORRUPT_BUDGET',restore);
});
