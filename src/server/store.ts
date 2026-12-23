import { DatabaseSync } from 'node:sqlite';
import { createHmac, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';
import { join } from 'node:path';
import { existsSync } from 'node:fs';
import { canonical, canonicalEvidence, digest, exact, record, reject, slug, string } from './errors.js';
import { authorize, ensurePrivateRoot, privateFile, type Principal, type Permission } from './security.js';

export interface Mutation { projectId: string; operation: string; requestId: string; expectedRevision: number; input: unknown; permission: Permission; }
export interface StoredObject { kind: string; id: string; value: unknown; }
export interface MutationResult { value: unknown; objects?: StoredObject[]; event: { type: string; data: unknown }; }
export interface Receipt { projectId: string; requestId: string; operation: string; principalId: string; revision: number; requestDigest: string; result: unknown; at: string; }
// A live Dashboard replay bound, not audit retention or an expiry on the generic
// event reader. Usage and other durable consumers must still read all history.
export const DASHBOARD_REPLAY_EVENT_LIMIT=1000;
export interface DashboardEventPage {
  projectId:string;events:unknown[];cursor:string;watermark:{sequence:number;revision:number};
  gap:null|{code:'CURSOR_EXPIRED';afterSequence:number;afterRevision:number;resumeSequence:number;resumeRevision:number;windowEvents:number};
}

// Only fixed adapters can produce these original evidence records. No public
// mutation accepts an object kind or arbitrary evidence payload.
const LARGE_EVIDENCE_KINDS=new Set(['plan-stage-native-receipt','stage-native-receipt','stage-evaluation-run','owner-feedback-event','owner-feedback-inbox','publication-harness-receipt','closure-harness-receipt','release-stage-material','closure-evidence','closure-harness-input','closure-harness-action','extension-native-action','extension-native-receipt']);
// These additive records require correction-aware readers. Ordinary service
// state stays at version 1; the first committed feature write raises the same
// database transaction to version 2 so an older constructor refuses to open it.
const CORRECTION_STATE_KINDS=new Set(['lifecycle-correction-proposal','lifecycle-recovery-admission','lifecycle-recovery-ledger','lifecycle-evidence-qualification','ci-acceptance-capture']);
const FEEDBACK_STATE_KINDS = new Set([
  'feedback-project-draft','feedback-activation','feedback-channel-event','feedback-review-window','feedback-review-intent',
]);

/** Owns one local writer. The OS releases the separate SQLite exclusive lock after process death. */
export class RuntimeStore {
  private lock: DatabaseSync;
  private db: DatabaseSync;
  private closed = false;
  readonly serviceId: string;
  private cursorKey: Buffer;
  constructor(readonly root: string, readonly workspaceId: string) {
    slug(workspaceId); ensurePrivateRoot(root);
    const lockPath = join(root, 'writer-lock.sqlite'); privateFile(lockPath, true);
    this.lock = new DatabaseSync(lockPath);
    try { this.lock.exec('PRAGMA busy_timeout=0; BEGIN EXCLUSIVE;'); }
    catch { this.lock.close(); reject('WRITER_ACTIVE', 'This state directory already has a writer', 409); }
    let database: DatabaseSync | undefined;
    try {
      const path = join(root, 'service.sqlite'); privateFile(path, true);
      for (const suffix of ['-wal','-shm','-journal']) if (existsSync(path + suffix)) privateFile(path + suffix);
      database = new DatabaseSync(path); this.db = database;
      const version = Number(database.prepare('PRAGMA user_version').get()!.user_version);
      if (![0, 1, 2, 3, 4, 5, 6, 7].includes(version)) reject('INCOMPATIBLE_STATE', 'Unsupported service state schema', 409);
      if (version === 0 && Number(database.prepare("SELECT count(*) AS n FROM sqlite_master WHERE type='table'").get()!.n) !== 0) reject('INCOMPATIBLE_STATE', 'Existing unrecognized database will not be adopted', 409);
      if (version !== 0) {
        const tables=database.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name").all().map(r=>String(r.name));
        if (tables.join(',') !== 'audit,events,objects,project_revisions,receipts,service_meta') reject('CORRUPT_STATE','Required service tables are missing or unexpected',503);
        if(database.prepare('PRAGMA quick_check').get()!.quick_check !== 'ok')reject('CORRUPT_STATE','Service database integrity check failed',503);
      }
      database.exec('PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=0; BEGIN IMMEDIATE;');
      database.exec(`CREATE TABLE IF NOT EXISTS service_meta (singleton INTEGER PRIMARY KEY CHECK(singleton=1), workspace_id TEXT NOT NULL, service_id TEXT NOT NULL, cursor_key TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS project_revisions (project_id TEXT PRIMARY KEY, revision INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS objects (project_id TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(project_id,kind,id));
        CREATE TABLE IF NOT EXISTS receipts (project_id TEXT NOT NULL, principal_id TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(project_id,principal_id,request_id));
        CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, revision INTEGER NOT NULL, type TEXT NOT NULL, data TEXT NOT NULL, at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS events_project_seq ON events(project_id,seq);
        CREATE INDEX IF NOT EXISTS events_project_revision ON events(project_id,revision);
        CREATE TABLE IF NOT EXISTS audit (project_id TEXT NOT NULL, revision INTEGER NOT NULL, principal_id TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL, receipt_digest TEXT NOT NULL, event_digest TEXT NOT NULL, PRIMARY KEY(project_id,revision));`);
      database.prepare('INSERT OR IGNORE INTO service_meta VALUES(1,?,?,?)').run(workspaceId, randomUUID(), randomBytes(32).toString('hex'));
      const meta = database.prepare('SELECT * FROM service_meta WHERE singleton=1').get()!;
      if (meta.workspace_id !== workspaceId || typeof meta.service_id !== 'string' || typeof meta.cursor_key !== 'string' || !/^[a-f0-9]{64}$/.test(meta.cursor_key)) reject('WRONG_WORKSPACE', 'State identity does not match the requested workspace', 409);
      this.serviceId = meta.service_id; this.cursorKey = Buffer.from(meta.cursor_key, 'hex');
      this.verifyLedger();
      this.verifyOrchestration(version);
      if (version === 0) database.exec('PRAGMA user_version=1;');
      database.exec('COMMIT;');
    } catch (e) { database?.close(); this.lock.close(); throw e; }
  }
  private guard(): void { if (this.closed) reject('CLOSED', 'Service store is closed', 503); }
  private verifyLedger(): void {
    // Every receipt is still verified. The revision index avoids scanning the
    // project's complete event history twice for each original receipt.
    const totals=this.db.prepare('SELECT (SELECT count(*) FROM audit) AS audit,(SELECT count(*) FROM receipts) AS receipts,(SELECT count(*) FROM events) AS events,COALESCE((SELECT sum(revision) FROM project_revisions),0) AS revision').get()!;
    if(totals.audit!==totals.receipts || totals.audit!==totals.events || totals.audit!==totals.revision)reject('CORRUPT_STATE','Receipt, audit and event counts disagree',503);
    for(const row of this.db.prepare('SELECT * FROM receipts').all()) {
      const receipt=record(JSON.parse(String(row.data)) as unknown);
      exact(receipt,['projectId','requestId','operation','principalId','revision','requestDigest','result','at']);
      if(receipt.projectId!==row.project_id || receipt.principalId!==row.principal_id || receipt.requestId!==row.request_id || receipt.requestDigest!==row.request_digest || !Number.isSafeInteger(receipt.revision) || Number(receipt.revision)<1)reject('CORRUPT_STATE','Receipt identity mismatch',503);
      const audit=this.db.prepare('SELECT * FROM audit WHERE project_id=? AND revision=?').get(String(row.project_id),Number(receipt.revision));
      if(!audit || audit.principal_id!==row.principal_id || audit.request_id!==row.request_id || audit.request_digest!==row.request_digest || audit.receipt_digest!==digest(receipt))reject('CORRUPT_STATE','Receipt audit mismatch',503);
      if(this.db.prepare('SELECT count(*) AS n FROM events WHERE project_id=? AND revision=?').get(String(row.project_id),Number(receipt.revision))!.n!==1 || this.revision(String(row.project_id))<Number(receipt.revision))reject('CORRUPT_STATE','Receipt event/revision mismatch',503);
      const event=this.db.prepare('SELECT type,data,at FROM events WHERE project_id=? AND revision=?').get(String(row.project_id),Number(receipt.revision))!;
      if(audit.event_digest!==digest({projectId:row.project_id,revision:receipt.revision,type:event.type,data:JSON.parse(String(event.data)) as unknown,at:event.at}))reject('CORRUPT_STATE','Event audit mismatch',503);
    }
  }
  // The event is already covered by the ledger audit. Rebuild just the
  // latest object commitments so a stale page cannot resurrect a spent lease.
  private verifyOrchestration(version:number):void {
    const expected=new Map<string,string>();
    for(const row of this.db.prepare("SELECT data FROM events WHERE json_type(data,'$.orchestrationWrites') IS NOT NULL ORDER BY seq").iterate()){
      const writes=record(JSON.parse(String(row.data))).orchestrationWrites;
      if(!Array.isArray(writes))return reject('CORRUPT_STATE','Invalid orchestration journal',503);
      for(const entry of writes){
        if(!Array.isArray(entry)||entry.length!==2||!entry.every(x=>typeof x==='string'&&/^[0-9a-f]{64}$/.test(x)))
          return reject('CORRUPT_STATE','Invalid orchestration commitment',503);
        expected.set(entry[0],entry[1]);
      }
    }
    const memory=!!this.db.prepare("SELECT 1 FROM objects WHERE kind GLOB 'orchestration-memory-*' LIMIT 1").get();
    if((version===7)!==memory||(version>=6)!==(expected.size>0))reject('CORRUPT_STATE','Orchestration state marker mismatch',503);
    for(const row of this.db.prepare("SELECT project_id,kind,id,data FROM objects WHERE kind GLOB 'orchestration-*'").iterate()){
      const key=digest([row.project_id,row.kind,row.id]);
      if(expected.get(key)!==digest(JSON.parse(String(row.data))))reject('CORRUPT_STATE','Orchestration object mismatch',503);
      expected.delete(key);
    }
    if(expected.size)reject('CORRUPT_STATE','Orchestration object missing',503);
  }
  revision(projectId: string): number { this.guard(); slug(projectId); return Number(this.db.prepare('SELECT revision FROM project_revisions WHERE project_id=?').get(projectId)?.revision ?? 0); }
  object(projectId: string, kind: string, id: string): unknown | null {
    this.guard(); slug(projectId); slug(kind); string(id);
    const row = this.db.prepare('SELECT data FROM objects WHERE project_id=? AND kind=? AND id=?').get(projectId,kind,id);
    return row ? JSON.parse(String(row.data)) as unknown : null;
  }
  /** Bounded source replay for the private projection. Never return raw rows to clients. */
  memoryEvents(principal:Principal,projectId:string,afterRevision:number){
    this.guard();authorize(principal,slug(projectId),'read');
    if(!Number.isSafeInteger(afterRevision)||afterRevision<0)reject('INVALID_CURSOR','Expected a committed revision');
    const rows=this.db.prepare(`SELECT e.seq,e.revision,e.type,e.data,e.at,a.request_id,a.receipt_digest,a.event_digest
      FROM events e JOIN audit a USING(project_id,revision)
      WHERE e.project_id=? AND e.revision>? ORDER BY e.revision LIMIT 50`).all(projectId,afterRevision);
    return rows.map(row=>{
      const revision=Number(row.revision),type=String(row.type),data=JSON.parse(String(row.data)) as unknown,at=String(row.at);
      if(digest({projectId,revision,type,data,at})!==row.event_digest)reject('CORRUPT_STATE','Memory source audit mismatch',503);
      return {revision,seq:Number(row.seq),type,data,at,receiptDigest:String(row.receipt_digest),requestId:String(row.request_id)};
    });
  }
  /** Service times from the same committed events as the exported receipts.
   * A lease alone does not establish that a child ran. Never use audit-only
   * observations or a later progress update to move an attempt's start. */
  taskTimings(principal:Principal,projectId:string,instanceId:string){
    this.guard();authorize(principal,projectId,'read');slug(instanceId);
    const times=new Map<string,{attemptId:string;route:string;queuedMs:number;startMs:number|null;endMs:number|null}>();
    const events=this.db.prepare(`SELECT type,at,data FROM events WHERE project_id=?
      AND type IN ('task-prepared','host-observed','worker-observed','task-reconciled')
      AND json_extract(data,'$.instanceId')=? ORDER BY seq`);
    for(const row of events.iterate(projectId,instanceId)){
      const event=record(JSON.parse(String(row.data)) as unknown);
      const id=slug(event.operationId),at=Date.parse(String(row.at));
      if(!Number.isSafeInteger(at))reject('CORRUPT_STATE','Invalid task event time',503);
      if(row.type==='task-prepared'){
        if(times.has(id))reject('CORRUPT_STATE','Duplicate task preparation',503);
        times.set(id,{attemptId:slug(event.attemptId),route:string(event.route),queuedMs:at,startMs:null,endMs:null});
        continue;
      }
      const timing=times.get(id);
      if(!timing||timing.endMs!==null)continue;
      if(row.type==='task-reconciled'){timing.endMs=at;continue;}
      if(timing.startMs!==null||event.state!=='RUNNING')continue;
      if((row.type==='host-observed'&&timing.route==='host-subagent'&&event.auditOnly===undefined)||
         (row.type==='worker-observed'&&timing.route==='opencode'&&event.auditOnly===false))timing.startMs=at;
    }
    return times;
  }
  /** Internal bounded object traversal. Public callers must authorize their
   * project before using a feature-specific projection; kinds never come from
   * an HTTP input. This also keeps usage data inside existing backup/receipts. */
  objectsPage(projectId:string,kind:string,after='',limit=100):{id:string;value:unknown}[]{
    this.guard();slug(projectId);slug(kind);
    if(!Number.isSafeInteger(limit)||limit<1||limit>200)reject('INVALID_LIMIT','Invalid internal object page');
    return this.db.prepare('SELECT id,data FROM objects WHERE project_id=? AND kind=? AND id>? ORDER BY id LIMIT ?').all(projectId,kind,after,limit).map(r=>({id:String(r.id),value:JSON.parse(String(r.data)) as unknown}));
  }
  usageSourcePage(after?:{projectId:string;id:string}):{projectId:string;id:string}[]{
    this.guard();
    return this.db.prepare("SELECT project_id,id FROM objects WHERE kind='usage-source' AND (project_id>? OR (project_id=? AND id>?)) ORDER BY project_id,id LIMIT 50").all(after?.projectId??'',after?.projectId??'',after?.id??'').map(r=>({projectId:String(r.project_id),id:String(r.id)}));
  }
  usageThreadOwner(threadId:string,epoch:string):{projectId:string;id:string}|null{
    this.guard();const row=this.db.prepare("SELECT project_id,id FROM objects WHERE kind='usage-source' AND json_extract(data,'$.threadId')=? AND json_extract(data,'$.epoch')=? LIMIT 1").get(threadId,epoch);
    return row?{projectId:String(row.project_id),id:String(row.id)}:null;
  }
  usageThreadSources(threadId:string):{projectId:string;id:string}[]{
    this.guard();return this.db.prepare("SELECT project_id,id FROM objects WHERE kind='usage-source' AND json_extract(data,'$.threadId')=? ORDER BY project_id,id LIMIT 100").all(threadId).map(r=>({projectId:String(r.project_id),id:String(r.id)}));
  }
  /** Internal bounded scan for the owned worker, never an HTTP cross-project read.
   * An existing request alone permits inspection. A first dispatch also needs
   * an authenticated, unclaimed continuation from the same project ledger. */
  orchestrationPage(after?:{projectId:string;id:string}):{projectId:string;id:string}[]{
    this.guard();
    return this.db.prepare("SELECT project_id,id FROM objects WHERE kind='orchestration-run' AND json_extract(data,'$.control.state')='ACTIVE' AND (project_id>? OR (project_id=? AND id>?)) ORDER BY project_id,id LIMIT 50")
      .all(after?.projectId??'',after?.projectId??'',after?.id??'').map(row=>({projectId:String(row.project_id),id:String(row.id)}));
  }
  pendingStageRequests(after?:{projectId:string;id:string}):{rows:{projectId:string;id:string}[];next:{projectId:string;id:string}|null}{
    this.guard();if(after){slug(after.projectId);string(after.id);}
    const rows=this.db.prepare("SELECT project_id,id FROM objects WHERE kind='stage-progress' AND json_extract(data,'$.terminal')=0 AND (project_id>? OR (project_id=? AND id>?)) ORDER BY project_id,id LIMIT 50").all(after?.projectId??'',after?.projectId??'',after?.id??'').map(r=>({projectId:String(r.project_id),id:String(r.id)}));
    return{rows,next:rows.length===50?rows.at(-1)!:null};
  }
  monitorInstances(principal:Principal,projectId:string,after?:string):{rows:unknown[];nextAfter:string|null}{
    this.guard();authorize(principal,projectId,'read');if(after!==undefined)string(after);
    const rows=this.db.prepare("SELECT id,data FROM objects WHERE project_id=? AND kind='lifecycle-instance' AND id>? ORDER BY id LIMIT 51").all(projectId,after??'');
    const page=rows.slice(0,50);return{rows:page.map(r=>JSON.parse(String(r.data)) as unknown),nextAfter:rows.length>50?String(page.at(-1)!.id):null};
  }
  projects(principal: Principal, cursor?:string, limit=50): {projects:{ projectId: string; revision: number }[];nextCursor:string|null;hasMore:boolean} {
    this.guard();
    if(!principal.permissions.includes('read')||Date.parse(principal.expiresAt)<=Date.now())reject('FORBIDDEN','Current project read permission is required',403);
    if(!Number.isSafeInteger(limit)||limit<1||limit>100)reject('INVALID_LIMIT','Project page size must be an integer from 1 to 100');
    const ids=[...new Set(principal.projects)].sort();ids.forEach(slug);
    const scopeDigest=digest({projects:ids,permissions:[...principal.permissions].sort(),expiresAt:principal.expiresAt});let after='';
    if(cursor!==undefined){
      string(cursor,2048);const[body,signature,extra]=cursor.split('.'),expected=createHmac('sha256',this.cursorKey).update(body).digest('base64url');
      if(extra||!signature||! /^[A-Za-z0-9_-]+$/.test(body)||! /^[A-Za-z0-9_-]{43}$/.test(signature)||!timingSafeEqual(Buffer.from(signature),Buffer.from(expected)))reject('INVALID_CURSOR','Project cursor is invalid');
      let data:Record<string,unknown>;try{data=record(JSON.parse(Buffer.from(body,'base64url').toString('utf8')));exact(data,['kind','serviceId','principalId','principalRevision','scopeDigest','after']);}catch{return reject('INVALID_CURSOR','Project cursor is invalid');}
      if(data.kind!=='runtime-project-list/v1'||data.serviceId!==this.serviceId||data.principalId!==principal.id||data.principalRevision!==principal.revision||data.scopeDigest!==scopeDigest||typeof data.after!=='string'||!ids.includes(data.after))reject('INVALID_CURSOR','Project cursor belongs to a different current scope');
      after=data.after;
    }
    const remaining=ids.filter(id=>id>after),selected=remaining.slice(0,limit),hasMore=remaining.length>selected.length;
    const body=Buffer.from(canonical({kind:'runtime-project-list/v1',serviceId:this.serviceId,principalId:principal.id,principalRevision:principal.revision,scopeDigest,after:selected.at(-1)??after})).toString('base64url');
    return{projects:selected.map(projectId=>({projectId,revision:this.revision(projectId)})),hasMore,nextCursor:hasMore?body+'.'+createHmac('sha256',this.cursorKey).update(body).digest('base64url'):null};
  }
  receipt(principal: Principal, projectId: string, requestId: string): Receipt {
    const saved=this.findReceipt(principal,projectId,requestId);
    if(!saved)return reject('NOT_FOUND','Receipt not found',404);
    return saved;
  }
  findReceipt(principal: Principal, projectId: string, requestId: string): Receipt|null {
    this.guard(); authorize(principal, projectId, 'read'); string(requestId);
    const row = this.db.prepare('SELECT data FROM receipts WHERE project_id=? AND principal_id=? AND request_id=?').get(projectId, principal.id, requestId);
    return row?JSON.parse(String(row.data)) as Receipt:null;
  }
  mutate(principal: Principal, request: Mutation, operation: () => MutationResult, reauthorize?: () => Principal): Receipt {
    this.guard(); authorize(principal, request.projectId, request.permission);
    string(request.operation); string(request.requestId); canonical(request.input);
    if (!Number.isSafeInteger(request.expectedRevision) || request.expectedRevision < 0) reject('INVALID_REVISION', 'Expected a nonnegative revision');
    const requestDigest = digest({ operation: request.operation, projectId: request.projectId, input: request.input });
    this.db.exec('BEGIN IMMEDIATE;');
    try {
      const old = this.db.prepare('SELECT request_digest,data FROM receipts WHERE project_id=? AND principal_id=? AND request_id=?').get(request.projectId, principal.id, request.requestId);
      if (old) {
        if (old.request_digest !== requestDigest) reject('REQUEST_CONFLICT', 'Request ID already binds different content', 409);
        if(reauthorize){const current=reauthorize();authorize(current,request.projectId,request.permission);if(current.id!==principal.id || current.revision!==principal.revision)reject('AUTHORITY_CHANGED','Authority changed during this request',409);}
        this.db.exec('COMMIT;'); return JSON.parse(String(old.data)) as Receipt;
      }
      const revision = this.revision(request.projectId);
      if (revision !== request.expectedRevision) reject('REVISION_CONFLICT', 'Project revision changed', 409);
      const result = operation();
      if (!result || typeof result !== 'object' || 'then' in result) reject('INVALID_TRANSACTION', 'Transaction callback must be synchronous');
      canonical(result.value); slug(result.event.type); const writes=(result.objects??[]).filter(o=>o.kind.startsWith('orchestration-'))
        .map(o=>[digest([request.projectId,o.kind,o.id]),digest(o.value)]);
      if(new Set(writes.map(w=>w[0])).size!==writes.length)reject('DUPLICATE_OBJECT','Conflicting orchestration writes');
      if(result.event.data && typeof result.event.data==='object' && Object.hasOwn(result.event.data,'orchestrationWrites'))
        reject('INVALID_EVENT','Reserved orchestration ledger field');
      const eventValue=writes.length?{...record(result.event.data),orchestrationWrites:writes}:result.event.data;
      const eventData = canonical(eventValue);
      if (Buffer.byteLength(eventData) > 65536) reject('EVENT_LIMIT', 'Event exceeds 64 KiB', 413);
      for (const item of result.objects ?? []) {
        slug(item.kind); string(item.id);
        this.db.prepare('INSERT INTO objects VALUES(?,?,?,?) ON CONFLICT(project_id,kind,id) DO UPDATE SET data=excluded.data').run(request.projectId,item.kind,item.id,LARGE_EVIDENCE_KINDS.has(item.kind)?canonicalEvidence(item.value):canonical(item.value));
      }
      // Fail closed when an older writer cannot honor the retained semantics.
      // Later writes must never lower this marker.
      const featureVersion = result.objects?.some(item=>item.kind.startsWith('orchestration-memory-')) ? 7 : writes.length ? 6 : result.objects?.some(item=>item.kind==='stage-execution-intent') ? 5 :
        result.objects?.some(item=>FEEDBACK_STATE_KINDS.has(item.kind)) ? 4 :
        result.objects?.some(item=>item.kind==='lifecycle-loop-budget') ? 3 :
        result.objects?.some(item=>CORRECTION_STATE_KINDS.has(item.kind)) ? 2 : 1;
      if(Number(this.db.prepare('PRAGMA user_version').get()!.user_version)<featureVersion)this.db.exec('PRAGMA user_version='+featureVersion+';');
      if (reauthorize) {
        const current = reauthorize(); authorize(current, request.projectId, request.permission);
        if (current.id !== principal.id || current.revision !== principal.revision) reject('AUTHORITY_CHANGED', 'Authority changed during this request', 409);
      }
      const at = new Date().toISOString();
      const receipt: Receipt = { projectId: request.projectId, requestId: request.requestId, operation: request.operation, principalId: principal.id, revision: revision+1, requestDigest, result: result.value, at };
      this.db.prepare('INSERT INTO project_revisions VALUES(?,?) ON CONFLICT(project_id) DO UPDATE SET revision=excluded.revision').run(request.projectId, revision+1);
      this.db.prepare('INSERT INTO receipts VALUES(?,?,?,?,?)').run(request.projectId,principal.id,request.requestId,requestDigest,canonical(receipt));
      this.db.prepare('INSERT INTO audit VALUES(?,?,?,?,?,?,?)').run(request.projectId,revision+1,principal.id,request.requestId,requestDigest,digest(receipt),digest({projectId:request.projectId,revision:revision+1,type:result.event.type,data:eventValue,at}));
      this.db.prepare('INSERT INTO events(project_id,revision,type,data,at) VALUES(?,?,?,?,?)').run(request.projectId,revision+1,result.event.type,eventData,at);
      this.db.exec('COMMIT;'); return receipt;
    } catch (e) { this.db.exec('ROLLBACK;'); throw e; }
  }
  events(principal: Principal, projectId: string, cursor?: string): { events: unknown[]; cursor: string } {
    this.guard(); authorize(principal,projectId,'read');
    let after = 0;
    if (cursor) {
      string(cursor, 1024); const [body, signature, extra] = cursor.split('.');
      const expected = createHmac('sha256', this.cursorKey).update(body).digest('base64url');
      if (extra || !signature || !/^[A-Za-z0-9_-]+$/.test(body) || !/^[A-Za-z0-9_-]{43}$/.test(signature) || !timingSafeEqual(Buffer.from(signature),Buffer.from(expected))) reject('INVALID_CURSOR', 'Cursor is invalid');
      let decoded: Record<string, unknown>;
      try { decoded = record(JSON.parse(Buffer.from(body,'base64url').toString('utf8'))); exact(decoded, ['projectId','after','serviceId']); } catch { return reject('INVALID_CURSOR', 'Cursor is invalid'); }
      if (decoded.projectId !== projectId || decoded.serviceId !== this.serviceId || !Number.isSafeInteger(decoded.after) || Number(decoded.after) < 0) reject('INVALID_CURSOR', 'Cursor belongs to a different scope');
      after = Number(decoded.after);
    }
    const rows = this.db.prepare('SELECT seq,revision,type,data,at FROM events WHERE project_id=? AND seq>? ORDER BY seq LIMIT 50').all(projectId,after);
    const events: unknown[] = []; let bytes = 1024;
    for (const row of rows) {
      const item = { seq: Number(row.seq), revision: Number(row.revision), type: String(row.type), data: JSON.parse(String(row.data)) as unknown, at: String(row.at) };
      const size = Buffer.byteLength(canonical(item)); if (bytes + size > 262144) break;
      events.push(item); bytes += size; after = item.seq;
    }
    const body = Buffer.from(canonical({projectId,after,serviceId:this.serviceId})).toString('base64url');
    return { events, cursor: body + '.' + createHmac('sha256',this.cursorKey).update(body).digest('base64url') };
  }
  dashboardEvents(principal:Principal,projectId:string,cursor?:string):DashboardEventPage {
    this.guard();authorize(principal,projectId,'read');
    if(cursor!==undefined&&(typeof cursor!=='string'||cursor.length===0))reject('INVALID_CURSOR','Dashboard cursor must be a nonempty authenticated reference');
    // Validate scope/signature before exposing a watermark or treating a cursor
    // as recoverable. The existing bounded reader retains its exact semantics.
    const page=cursor===undefined?null:this.events(principal,projectId,cursor);
    const tip=this.db.prepare('SELECT seq,revision FROM events WHERE project_id=? ORDER BY seq DESC LIMIT 1').get(projectId);
    const watermark={sequence:tip?Number(tip.seq):0,revision:tip?Number(tip.revision):0};
    const body=Buffer.from(canonical({projectId,after:watermark.sequence,serviceId:this.serviceId})).toString('base64url');
    const tipCursor=body+'.'+createHmac('sha256',this.cursorKey).update(body).digest('base64url');
    if(!page)return{projectId,events:[],cursor:tipCursor,watermark,gap:null};
    const afterSequence=Number(record(JSON.parse(Buffer.from(cursor!.split('.')[0],'base64url').toString('utf8')) as unknown).after);
    const after=afterSequence===0?null:this.db.prepare('SELECT revision FROM events WHERE project_id=? AND seq=?').get(projectId,afterSequence);
    if(afterSequence!==0&&!after)reject('INVALID_CURSOR','Cursor does not identify an original event in this project');
    const afterRevision=after?Number(after.revision):0;
    if(watermark.revision-afterRevision>DASHBOARD_REPLAY_EVENT_LIMIT)return{projectId,events:[],cursor:tipCursor,watermark,gap:{code:'CURSOR_EXPIRED',afterSequence,afterRevision,resumeSequence:watermark.sequence,resumeRevision:watermark.revision,windowEvents:DASHBOARD_REPLAY_EVENT_LIMIT}};
    return{projectId,...page,watermark,gap:null};
  }
  close(): void {
    if (this.closed) return;
    this.closed = true;
    try { this.db.close(); } finally { this.lock.close(); }
  }
}
