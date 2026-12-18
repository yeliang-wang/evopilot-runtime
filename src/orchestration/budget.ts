// The service resolves the profile, credential reference and limits. Read, check
// and persist the ledger in the same RuntimeStore.mutate as the task transition.
import { byteDigest, valueDigest } from '../lifecycle/base.js';
import { exact, record, reject, slug } from '../server/errors.js';
import { authorize, type Principal } from '../server/security.js';
import type { StoredObject } from '../server/store.js';

interface Amounts {
  tokens: number | null;
  costMicros: number | null;
  wallMs: number;
}
export interface BudgetLimit extends Amounts {
  concurrency: number;
  maxRetries?: number;
}
type Group = 'instance' | 'role' | 'profile' | 'credential';
export type BudgetScope = {kind:'project'} | {kind:Group; id:string};
export interface BudgetPolicy {
  project: BudgetLimit;
  instance: BudgetLimit;
  role: BudgetLimit;
  profile: BudgetLimit;
  credential: BudgetLimit;
  overrides?: {kind:Group; id:string; limit:BudgetLimit}[];
  maxRetries: number;
  failureThreshold: number;
}

export interface BudgetRequest extends Amounts {
  workspaceId: string;
  projectId: string;
  instanceId: string;
  roleId: string;
  taskId: string;
  attemptId: string;
  operationId: string;
  profileId: string;
  keyRefDigest: string | null; // A host never imports a model credential.
  budgetId?: string;
}
export interface BudgetSettlement {
  attemptId: string;
  tokens: number | null;
  costMicros: number | null;
  outcome: 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  failureDigest: string | null;
}
export interface BudgetReservation {
  request: BudgetRequest;
  startedAt: number;
  deadlineMs: number;
  retry: boolean;
  settlement: BudgetSettlement | null;
  settledAt: number | null;
}

export interface RetryGrantRequest {
  instanceId: string;
  taskId: string;
  authorizationId: string;
  delta: number;
}
export interface RetryDecision {
  subjectDigest: string;
  principalId: string;
  principalRevision: number;
  expiresAt: number;
  decision: 'APPROVED' | 'REJECTED';
}
interface RetryGrant extends RetryGrantRequest, RetryDecision { grantedAt: number }
export interface BudgetLedger {
  schema: 'runtime-budget/v1';
  workspaceId: string;
  projectId: string;
  policy: BudgetPolicy;
  reservations: BudgetReservation[];
  grants: RetryGrant[];
  digest: string;
}

function integer(value:number, min=0) {
  if (!Number.isSafeInteger(value) || value < min)
    reject('INVALID_BUDGET', 'Expected a bounded budget quantity');
  return value;
}
function fingerprint(value:string) {
  if (typeof value !== 'string' || !/^sha256:[0-9a-f]{64}$/.test(value))
    reject('INVALID_DIGEST', 'Expected a SHA-256 reference');
}
function checkAmounts(value:Pick<Amounts,'tokens'|'costMicros'>, min=0) {
  if (value.tokens !== null) integer(value.tokens, min);
  if (value.costMicros !== null) integer(value.costMicros, min);
}
function checkScope(kind:string, id:string) {
  if (kind === 'credential') return fingerprint(id);
  if (!['role','profile','instance'].includes(kind)) reject('INVALID_BUDGET', 'Invalid budget scope');
  slug(id);
}
function checkLimit(limit:BudgetLimit) {
  exact(record(limit), ['concurrency','tokens','costMicros','wallMs'], ['maxRetries']);
  integer(limit.concurrency);
  integer(limit.wallMs);
  checkAmounts(limit);
  if (limit.maxRetries !== undefined) integer(limit.maxRetries);
}
function checkPolicy(policy:BudgetPolicy) {
  const levels = ['project','instance','role','profile','credential'] as const;
  exact(record(policy), [...levels,'maxRetries','failureThreshold'], ['overrides']);
  integer(policy.maxRetries);
  integer(policy.failureThreshold, 1);
  for (const level of levels) checkLimit(policy[level]);
  const seen = new Set<string>();
  if (policy.overrides !== undefined && !Array.isArray(policy.overrides))
    reject('INVALID_BUDGET', 'Invalid budget overrides');
  for (const entry of policy.overrides ?? []) {
    exact(record(entry), ['kind','id','limit']);
    checkScope(entry.kind, entry.id);
    checkLimit(entry.limit);
    const key = entry.kind + ':' + entry.id;
    if (seen.has(key)) reject('INVALID_BUDGET', 'Ambiguous budget override');
    seen.add(key);
  }
}

// Page the two append-only histories. Only an open reservation may transition
// in place, once. Each page stays below the store's ordinary object limits even
// when every hold settles, so history never needs to be evicted to make room.
const pageSize = 100;
const bucket = 'orchestration-budget';
const segments = ['reservations','grants'] as const;
type Body = Omit<BudgetLedger,'digest'>;
function header(b:Body) {
  return {schema:b.schema, workspaceId:b.workspaceId, projectId:b.projectId, policy:b.policy,
    reservations:b.reservations.length, grants:b.grants.length};
}
function ledgerDigest(body:Body) {
  const parts = [valueDigest(header(body))];
  for (const key of segments) {
    for (let i=0; i<body[key].length; i+=pageSize)
      parts.push(valueDigest(body[key].slice(i, i+pageSize)));
  }
  return byteDigest(parts.join('\n'));
}
function seal(body:Body):BudgetLedger {
  return {...body, digest:ledgerDigest(body)};
}
function corrupt():never {
  return reject('CORRUPT_BUDGET', 'Budget records are incomplete or have changed', 503);
}
function verify(ledger:BudgetLedger) {
  exact(record(ledger), ['schema','workspaceId','projectId','policy','reservations','grants','digest']);
  if (ledger.schema !== 'runtime-budget/v1' || !Array.isArray(ledger.reservations) ||
      !Array.isArray(ledger.grants) || ledger.digest !== ledgerDigest(ledger)) corrupt();
}

export function createBudgetLedger(workspaceId:string, projectId:string, policy:BudgetPolicy):BudgetLedger {
  checkPolicy(policy);
  return seal({schema:'runtime-budget/v1', workspaceId:slug(workspaceId), projectId:slug(projectId),
    policy:structuredClone(policy), reservations:[], grants:[]});
}
export function budgetObjects(ledger:BudgetLedger, previous?:BudgetLedger | null):StoredObject[] {
  verify(ledger);
  const objects:StoredObject[] = [{kind:bucket, id:'current', value:{...header(ledger),digest:ledger.digest}}];
  for (const key of segments) {
    for (let i=0; i<ledger[key].length; i+=pageSize) {
      const page = ledger[key].slice(i, i+pageSize);
      if (!previous || page.some((row, j) => row !== previous[key][i+j]))
        objects.push({kind:bucket, id:key+'-'+i, value:page});
    }
  }
  return objects;
}

export function readBudgetLedger(workspaceId:string, projectId:string,
                                 read:(kind:string,id:string)=>unknown):BudgetLedger | null {
  const raw = read(bucket, 'current');
  if (raw === null) {
    if (segments.some(key => read(bucket, key+'-0') !== null)) corrupt();
    return null;
  }
  const head = record(raw);
  exact(head, ['schema','workspaceId','projectId','policy','reservations','grants','digest']);
  if (head.schema !== 'runtime-budget/v1' || head.workspaceId !== slug(workspaceId) ||
      head.projectId !== slug(projectId) || typeof head.digest !== 'string') corrupt();
  const policy = head.policy as BudgetPolicy;
  checkPolicy(policy);
  const ledger:BudgetLedger = {schema:head.schema, workspaceId, projectId, policy,
    reservations:[], grants:[], digest:head.digest};
  for (const key of segments) {
    const count = integer(head[key] as number);
    for (let i=0; i<count; i+=pageSize) {
      const page = read(bucket, key+'-'+i);
      if (!Array.isArray(page) || page.length !== Math.min(pageSize, count-i)) corrupt();
      ledger[key].push(...page);
    }
  }
  verify(ledger);
  return ledger;
}

function scopes(request:BudgetRequest) {
  const result:BudgetScope[] = [{kind:'project'}, {kind:'instance',id:request.instanceId},
    {kind:'role',id:request.roleId}, {kind:'profile',id:request.profileId}];
  if (request.keyRefDigest !== null) result.push({kind:'credential',id:request.keyRefDigest});
  return result;
}
function matches(request:BudgetRequest, scope:BudgetScope) {
  switch (scope.kind) {
    case 'project': return true;
    case 'instance': return request.instanceId === scope.id;
    case 'role': return request.roleId === scope.id;
    case 'profile': return request.profileId === scope.id;
    case 'credential': return request.keyRefDigest === scope.id;
  }
}
function add(a:number|null, b:number|null) {
  return a === null || b === null ? null : integer(a+b);
}
function remaining(limit:number|null, actual:number|null, reserved:number|null) {
  if (limit === null || reserved === null || actual === null) return null;
  return Math.max(0, limit-actual-reserved);
}

// Unknown actuals propagate; estimates are never substituted for metered use.
// An overdue worker retains both its slot and at least its original time hold.
function usage(ledger:BudgetLedger, scope:BudgetScope, nowMs:number) {
  const limit = scope.kind === 'project' ? ledger.policy.project :
    ledger.policy.overrides?.find(x => x.kind === scope.kind && x.id === scope.id)?.limit
    ?? ledger.policy[scope.kind];
  const actual:Amounts = {tokens:0,costMicros:0,wallMs:0};
  const reserved:Amounts = {tokens:0,costMicros:0,wallMs:0};
  let openHolds = 0, settlements = 0, retries = 0, overruns = 0;
  for (const row of ledger.reservations) {
    const {request,settlement} = row;
    if (!matches(request, scope)) continue;
    if (row.retry) retries++;
    if (!settlement) {
      openHolds++;
      reserved.tokens = add(reserved.tokens, request.tokens);
      reserved.costMicros = add(reserved.costMicros, request.costMicros);
      reserved.wallMs = integer(reserved.wallMs + Math.max(request.wallMs, nowMs-row.startedAt));
      continue;
    }
    settlements++;
    actual.tokens = add(actual.tokens, settlement.tokens);
    actual.costMicros = add(actual.costMicros, settlement.costMicros);
    actual.wallMs = integer(actual.wallMs + (row.settledAt! - row.startedAt));
    if (row.settledAt! > row.deadlineMs ||
        (request.tokens !== null && settlement.tokens !== null && settlement.tokens > request.tokens) ||
        (request.costMicros !== null && settlement.costMicros !== null && settlement.costMicros > request.costMicros))
      overruns++;
  }
  return {limit, openHolds, settlements, retries, actual, reserved, overruns,
    inFlightOverrunPossible:openHolds > 0,
    remaining:{
      concurrency:Math.max(0,limit.concurrency-openHolds),
      tokens:remaining(limit.tokens, actual.tokens, reserved.tokens),
      costMicros:remaining(limit.costMicros, actual.costMicros, reserved.costMicros),
      wallMs:Math.max(0,limit.wallMs-actual.wallMs-reserved.wallMs),
      retries:limit.maxRetries === undefined ? null : Math.max(0,limit.maxRetries-retries),
    }};
}
export function budgetUsage(ledger:BudgetLedger, scope:BudgetScope, nowMs=0) {
  verify(ledger);
  if (record(scope).kind !== 'project') {
    exact(record(scope), ['kind','id']);
    if (scope.kind !== 'project') checkScope(scope.kind,scope.id);
  } else exact(record(scope), ['kind']);
  return usage(ledger,scope,integer(nowMs));
}

function status(ledger:BudgetLedger, instanceId:string, taskId:string, nowMs:number) {
  const rows = ledger.reservations.filter(r => r.request.instanceId === instanceId && r.request.taskId === taskId);
  const last = rows.at(-1);
  const retries = Math.max(0,rows.length-1);
  const maxRetries = ledger.grants.filter(g => g.instanceId === instanceId && g.taskId === taskId)
    .reduce((total, g) => integer(total+g.delta), ledger.policy.maxRetries);
  const failureDigest = last?.settlement?.failureDigest ?? null;
  let consecutiveFailures = 0;
  if (failureDigest !== null) {
    for (let i=rows.length-1; i>=0 && rows[i].settlement?.failureDigest === failureDigest; i--)
      consecutiveFailures++;
  }
  let state:'READY'|'RESERVED'|'PAUSED'|'SUCCEEDED'|'CANCELLED' = 'READY';
  let reason:'TIME_LIMIT'|'REPEATED_FAILURE'|'RETRY_LIMIT'|null = null;
  if (last) {
    if ((last.settledAt ?? nowMs) >= last.deadlineMs) reason = 'TIME_LIMIT';
    else if (!last.settlement) state = 'RESERVED';
    else if (last.settlement.outcome !== 'FAILED') state = last.settlement.outcome;
    else if (consecutiveFailures >= ledger.policy.failureThreshold) reason = 'REPEATED_FAILURE';
    else if (retries >= maxRetries) reason = 'RETRY_LIMIT';
    if (reason) state = 'PAUSED';
  }
  return {state, reason, retries, maxRetries, consecutiveFailures, failureDigest,
    lastAttemptId:last?.request.attemptId ?? null, deadlineMs:last?.deadlineMs ?? null};
}
export function budgetStatus(ledger:BudgetLedger, instanceId:string, taskId:string, nowMs:number) {
  verify(ledger);
  return status(ledger,slug(instanceId),slug(taskId),integer(nowMs));
}

function checkTime(ledger:BudgetLedger, nowMs:number) {
  integer(nowMs);
  if (ledger.reservations.some(r => (r.settledAt ?? r.startedAt) > nowMs) ||
      ledger.grants.some(g => g.grantedAt > nowMs))
    reject('BUDGET_CLOCK_REGRESSION', 'Reconcile the service clock before continuing', 409);
}
function checkRequest(ledger:BudgetLedger, request:BudgetRequest) {
  const ids = ['workspaceId','projectId','instanceId','roleId','taskId','attemptId','operationId','profileId'] as const;
  exact(record(request), [...ids,'keyRefDigest','tokens','costMicros','wallMs'], ['budgetId']);
  for (const key of ids) slug(request[key]);
  if (request.budgetId !== undefined) slug(request.budgetId);
  if (request.keyRefDigest !== null) fingerprint(request.keyRefDigest);
  checkAmounts(request, 1);
  integer(request.wallMs, 1);
  if (request.workspaceId !== ledger.workspaceId || request.projectId !== ledger.projectId)
    reject('BUDGET_SCOPE', 'Budget belongs to another project or workspace', 403);
}
function admit(ledger:BudgetLedger, request:BudgetRequest, retry:boolean, nowMs:number) {
  for (const scope of scopes(request)) {
    const {limit,remaining} = usage(ledger,scope,nowMs);
    if (!remaining.concurrency) reject('CONCURRENCY_LIMIT', 'No available execution slot', 409);
    if (request.wallMs > remaining.wallMs) reject('TIME_LIMIT', 'Insufficient execution time', 409);
    if (retry && remaining.retries === 0) reject('RETRY_LIMIT', 'Retry allowance exhausted', 409);
    for (const key of ['tokens','costMicros'] as const) {
      if (limit[key] === null) continue;
      const amount = request[key], available = remaining[key];
      if (amount === null || available === null)
        reject('BUDGET_UNKNOWN', 'A finite budget requires known usage and reservation', 409);
      if (amount > available)
        reject(key === 'tokens' ? 'TOKEN_LIMIT' : 'COST_LIMIT', 'Insufficient remaining budget', 409);
    }
  }
}
export function reserveBudget(ledger:BudgetLedger, request:BudgetRequest, nowMs:number) {
  verify(ledger);
  checkRequest(ledger,request);
  integer(nowMs);
  const old = ledger.reservations.find(r => r.request.attemptId === request.attemptId ||
    r.request.operationId === request.operationId);
  if (old) {
    if (valueDigest(old.request) !== valueDigest(request))
      reject('RESERVATION_CONFLICT', 'Attempt or operation already has another reservation', 409);
    return {ledger, reservation:old, replay:true};
  }
  checkTime(ledger,nowMs);
  const task = status(ledger,request.instanceId,request.taskId,nowMs);
  if (task.state !== 'READY')
    reject(task.reason ?? 'TASK_NOT_READY', 'Reconcile the original attempt before retry', 409);
  const retry = task.lastAttemptId !== null;
  if (retry && ledger.reservations.find(row => row.request.attemptId === task.lastAttemptId)!.request.roleId !== request.roleId)
    reject('BUDGET_SCOPE', 'Retry must retain the original task role', 403);
  admit(ledger,request,retry,nowMs);
  const reservation:BudgetReservation = {request:{...request}, startedAt:nowMs,
    deadlineMs:integer(nowMs+request.wallMs), retry, settlement:null, settledAt:null};
  return {ledger:seal({...ledger,reservations:[...ledger.reservations,reservation]}), reservation, replay:false};
}

// Only a verified terminal outcome can release a hold. A disconnected, late
// or unverified observation stays with recovery until the original effect is
// reconciled. A real overrun must still be recorded at its full measured cost.
export function settleBudget(ledger:BudgetLedger, settlement:BudgetSettlement, nowMs:number) {
  verify(ledger);
  integer(nowMs);
  exact(record(settlement), ['attemptId','tokens','costMicros','outcome','failureDigest']);
  slug(settlement.attemptId);
  checkAmounts(settlement);
  if (settlement.outcome === 'FAILED') {
    if (settlement.failureDigest === null) reject('INVALID_BUDGET', 'Failure needs a stable fingerprint');
    fingerprint(settlement.failureDigest);
  } else if (!['SUCCEEDED','CANCELLED'].includes(settlement.outcome) || settlement.failureDigest !== null) {
    reject('INVALID_BUDGET', 'Expected a verified terminal outcome');
  }
  const index = ledger.reservations.findIndex(row => row.request.attemptId === settlement.attemptId);
  if (index < 0) reject('RESERVATION_MISSING', 'Unknown budget reservation', 404);
  const old = ledger.reservations[index];
  if (old.settlement) {
    if (valueDigest(old.settlement) !== valueDigest(settlement))
      reject('SETTLEMENT_CONFLICT', 'Attempt already settled with another result', 409);
    return {ledger, reservation:old, replay:true};
  }
  checkTime(ledger,nowMs);
  const reservation:BudgetReservation = {...old,settledAt:nowMs,settlement:{...settlement}};
  return {ledger:seal({...ledger,reservations:ledger.reservations.with(index,reservation)}), reservation, replay:false};
}

export function retryGrantDigest(ledger:BudgetLedger, request:RetryGrantRequest) {
  verify(ledger);
  exact(record(request), ['instanceId','taskId','authorizationId','delta']);
  slug(request.instanceId);
  slug(request.taskId);
  slug(request.authorizationId);
  integer(request.delta,1);
  return valueDigest({action:'budget.retry.increase',workspaceId:ledger.workspaceId,projectId:ledger.projectId,
    ledgerDigest:ledger.digest,request});
}

// The resolver is the service's protected decision reader, never request data.
// A grant adds to this task only. No grant resets attempts, clears a repeated
// failure, lifts a shared limit or authorizes a provider call.
export function grantBudgetRetries(ledger:BudgetLedger, request:RetryGrantRequest, actor:Principal, nowMs:number,
                                   resolveDecision:(id:string)=>RetryDecision|null) {
  const current = retryGrantDigest(ledger,request);
  integer(nowMs);
  authorize(actor,ledger.projectId,'decision.record',nowMs);
  const old = ledger.grants.find(g => g.authorizationId === request.authorizationId);
  if (old && (old.instanceId !== request.instanceId || old.taskId !== request.taskId || old.delta !== request.delta ||
      old.principalId !== actor.id || old.principalRevision !== actor.revision))
    reject('GRANT_CONFLICT', 'Authorization already applied to another subject', 409);
  const decision = resolveDecision(request.authorizationId);
  const subjectDigest = old?.subjectDigest ?? current;
  if (!decision || decision.decision !== 'APPROVED' || decision.subjectDigest !== subjectDigest ||
      !Number.isSafeInteger(decision.expiresAt) || decision.expiresAt <= nowMs ||
      decision.principalId !== actor.id || decision.principalRevision !== actor.revision ||
      !Number.isFinite(Date.parse(actor.expiresAt)))
    reject('BUDGET_APPROVAL_REQUIRED', 'A current scoped human decision is required', 403);
  if (old) return {ledger,grant:old,replay:true};
  checkTime(ledger,nowMs);
  const task = status(ledger,request.instanceId,request.taskId,nowMs);
  if (task.reason !== 'RETRY_LIMIT')
    reject('GRANT_NOT_APPLICABLE', 'Only an exhausted retry allowance may be extended', 409);
  integer(task.maxRetries+request.delta);
  const grant:RetryGrant = {...request, grantedAt:nowMs,subjectDigest,decision:'APPROVED',
    principalId:slug(actor.id),principalRevision:integer(actor.revision,1),expiresAt:decision.expiresAt};
  return {ledger:seal({...ledger,grants:[...ledger.grants,grant]}),grant,replay:false};
}
