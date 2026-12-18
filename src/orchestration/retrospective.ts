import { valueDigest } from '../lifecycle/base.js';
import { evidenceValueDigest, exact, record, reject, slug } from '../server/errors.js';
import { requireDigest } from './host-delegation.js';

export interface RetrospectiveAttempt {
  taskId:string; roleId:string; attemptId:string; operationId:string;
  queuedMs:number|null; startMs:number|null; endMs:number|null;
  tokens:number|null; costMicros:number|null;
  outcome:'SUCCEEDED'|'FAILED'|'CANCELLED';
  failureDigest:string|null;
  // Supply separately when a repeated failure fingerprint differs from the
  // digest of the original immutable evidence associated with this operation.
  evidenceDigest?:string|null;
}
export interface RetrospectiveInput {
  workspaceId:string; projectId:string; instanceId:string;
  baseDigest:string; policyDigest:string; attempts:readonly RetrospectiveAttempt[];
}
type Timing=RetrospectiveAttempt & {waitMs:number|null; workMs:number|null};
interface RoleTotals {
  roleId:string; attempts:number; tokens:number|null; costMicros:number|null;
  unmeteredTokens:number; unmeteredCost:number;
}
interface Failure {
  taskId:string; roleId:string; attemptId:string; operationId:string;
  failureDigest:string; evidenceDigest:string;
}
interface Recommendation {
  id:string; status:'PENDING_REVIEW'; action:'REVIEW_FAILURES'|'REVIEW_METERING'|'REVIEW_QUEUE'|'REVIEW_REWORK';
  subjectDigest:string; baseDigest:string; policyDigest:string;
}
export interface Retrospective extends RetrospectiveInput {
  schema:'runtime-retrospective/v1'; attempts:Timing[]; roles:RoleTotals[]; failures:Failure[];
  rework:{taskId:string;attemptIds:string[]}[]; recommendations:Recommendation[];
  writes:0; digest:string;
}

function amount(n:number|null):number|null {
  if(n!==null&&(!Number.isSafeInteger(n)||n<0))
    reject('INVALID_MEASUREMENT','Expected an actual nonnegative measurement or null');
  return n;
}
function add(a:number|null,b:number|null):number|null {
  return a===null||b===null?null:amount(a+b);
}
const interval=(a:number|null,b:number|null)=>a===null||b===null?null:amount(b-a);

// Input rows are service observations, in original attempt order. Never use a
// reservation or a wall-clock budget as a measured start, end, cost or usage.
export function buildRetrospective(input:RetrospectiveInput):Retrospective {
  exact(record(input),['workspaceId','projectId','instanceId','baseDigest','policyDigest','attempts']);
  const workspaceId=slug(input.workspaceId),projectId=slug(input.projectId),instanceId=slug(input.instanceId);
  const baseDigest=requireDigest(input.baseDigest),policyDigest=requireDigest(input.policyDigest);
  if(!Array.isArray(input.attempts))reject('INVALID_TIMELINE','Expected service attempt records');
  const roles=new Map<string,RoleTotals>(),history=new Map<string,string[]>();
  const seenAttempts=new Set<string>(),seenOperations=new Set<string>();
  const failures:Failure[]=[];
  const attempts=input.attempts.map((row:RetrospectiveAttempt):Timing=>{
    exact(record(row),['taskId','roleId','attemptId','operationId','queuedMs','startMs','endMs',
      'tokens','costMicros','outcome','failureDigest'],['evidenceDigest']);
    const taskId=slug(row.taskId),roleId=slug(row.roleId),attemptId=slug(row.attemptId),operationId=slug(row.operationId);
    if(seenAttempts.has(attemptId)||seenOperations.has(operationId))
      reject('DUPLICATE_ATTEMPT','A replay cannot contribute usage twice',409);
    seenAttempts.add(attemptId);
    seenOperations.add(operationId);
    const queued=amount(row.queuedMs),start=amount(row.startMs),end=amount(row.endMs);
    if(queued!==null&&end!==null&&end<queued)reject('INVALID_TIMELINE','Finish precedes queue time');
    const waitMs=interval(queued,start),workMs=interval(start,end);
    const tokens=amount(row.tokens),costMicros=amount(row.costMicros);
    if(row.evidenceDigest!==undefined&&row.evidenceDigest!==null)requireDigest(row.evidenceDigest);
    if(row.outcome==='FAILED'){
      const failureDigest=requireDigest(row.failureDigest);
      const evidenceDigest=requireDigest(row.evidenceDigest===undefined?failureDigest:row.evidenceDigest);
      failures.push({taskId,roleId,attemptId,operationId,failureDigest,evidenceDigest});
    }else if(!['SUCCEEDED','CANCELLED'].includes(row.outcome)||row.failureDigest!==null){
      reject('INVALID_OUTCOME','Only verified terminal attempts are eligible');
    }
    const total=roles.get(roleId)??{roleId,attempts:0,tokens:0,costMicros:0,unmeteredTokens:0,unmeteredCost:0};
    total.attempts++;
    total.tokens=add(total.tokens,tokens);
    total.costMicros=add(total.costMicros,costMicros);
    if(tokens===null)total.unmeteredTokens++;
    if(costMicros===null)total.unmeteredCost++;
    roles.set(roleId,total);
    const ids=history.get(taskId)??[];
    ids.push(attemptId);
    history.set(taskId,ids);
    return {...row,waitMs,workMs};
  });
  const rework=[...history].filter(([,ids])=>ids.length>1).map(([taskId,attemptIds])=>({taskId,attemptIds}));
  const observations={workspaceId,projectId,instanceId,baseDigest,policyDigest,attempts,roles:[...roles.values()],failures,rework};
  const subjectDigest=valueDigest(observations);
  const recommendations:Recommendation[]=[];
  function propose(action:Recommendation['action']){
    const id='review-'+valueDigest({subjectDigest,action}).slice(7,47);
    recommendations.push({id,status:'PENDING_REVIEW',action,baseDigest,policyDigest,subjectDigest});
  }
  if(failures.length)propose('REVIEW_FAILURES');
  if(rework.length)propose('REVIEW_REWORK');
  if(attempts.some(a=>a.tokens===null||a.costMicros===null))propose('REVIEW_METERING');
  if(attempts.some(a=>a.waitMs!==null&&a.waitMs>0))propose('REVIEW_QUEUE');
  const body={schema:'runtime-retrospective/v1' as const,...observations,recommendations,writes:0 as const};
  return {...body,digest:valueDigest(body)};
}

// The caller supplies a project-scoped original record reader. Only the
// verified link leaves this boundary, never private diagnostics or credentials.
export function resolveFailureEvidence(report:Retrospective,attemptId:string,read:(operationId:string)=>unknown) {
  const {digest,...body}=report;
  if(body.schema!=='runtime-retrospective/v1'||digest!==valueDigest(body))
    reject('CORRUPT_RETROSPECTIVE','Retrospective integrity check failed',409);
  slug(attemptId);
  const failure=report.failures.find(f=>f.attemptId===attemptId);
  if(!failure)return reject('NOT_FOUND','No such failure in this retrospective',404);
  const {operationId,evidenceDigest}=failure;
  try{
    const original=read(operationId);
    if(original!==null&&original!==undefined&&evidenceValueDigest(original)===evidenceDigest)
      return {operationId,attemptId,evidenceDigest};
  }catch{/* Do not forward reader errors or their contents. */}
  return reject('FAILURE_EVIDENCE_CHANGED','Original evidence is missing or has changed',409);
}
