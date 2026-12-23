import { DatabaseSync } from 'node:sqlite';
import { constants, closeSync, fstatSync, lstatSync, openSync, readFileSync, realpathSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { byteDigest, valueDigest } from '../lifecycle/base.js';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { canonical, digest, exact, record, reject, slug, string } from '../server/errors.js';
import { authorize, currentPrincipal, ensurePrivateRoot, privateFile, readPrivateJson, type Principal } from '../server/security.js';
import type { RuntimeStore } from '../server/store.js';

export interface MemoryLesson {
  id:string; instanceId:string; fingerprint:string; policyDigest:string; conditionDigest:string;
  evidenceDigest:string; status:'VERIFIED'|'REVOKED'|'INCONCLUSIVE'; action:'PRIORITIZE_INDEPENDENT';
  at:number; expiresAt?:number;
}
type Event = ReturnType<RuntimeStore['memoryEvents']>[number];
type Binding = {root:string; registrationId:string; priorRoots:string[]; retentionDays:number; hold:boolean};
type Source = {id:string; revision:number; page:(after:number)=>Event[]; lesson:(id:string)=>unknown};
const DAY = 86400000;
const lessonKind = 'orchestration-memory-lesson';
const invalid = ():never => reject('MEMORY_INTEGRITY','Check the protected project memory source and binding',409);
const missing = ():never => reject('NOT_FOUND','Memory record unavailable in this project',404);
const hash = (v:unknown) => typeof v==='string' && /^sha256:[a-f0-9]{64}$/.test(v) ? v : null;
const safeId = (v:unknown) => typeof v==='string' && /^[a-z0-9][a-z0-9._:-]{0,127}$/i.test(v) &&
  !containsInlineSecret(v) ? v : null;
const dataOf = (e:Event) => e.data && typeof e.data==='object' && !Array.isArray(e.data) ? record(e.data) : {};
function protectedRoot(v:unknown){
  const root=string(v,4096);
  const stat=lstatSync(root);
  if(resolve(root)!==root || realpathSync(root)!==root || !stat.isDirectory() || stat.uid!==process.getuid?.()
    || (stat.mode&0o777)!==0o700) invalid();
  return root;
}

// The only path input is an operator-protected registration. An unregistered
// service still has a private index, never shared by project name or directory.
function binding(root:string,workspaceId:string,projectId:string,serviceId:string):Binding {
  const path=join(root,'memory.json');
  const local={root,registrationId:serviceId,priorRoots:[],retentionDays:30,hold:false};
  if(!lstatSync(path,{throwIfNoEntry:false}))return local;
  const config=record(readPrivateJson(path));
  exact(config,['schema','workspaceId','root','projects']);
  if(config.schema!=='runtime-memory/v1'||config.workspaceId!==workspaceId||
    !Array.isArray(config.projects)||config.projects.length>1000)return invalid();
  const projects=config.projects.map(record);
  if(new Set(projects.map(p=>slug(p.projectId))).size!==projects.length)return invalid();
  const item=projects.find(p=>p.projectId===projectId);
  if(!item)return local;
  exact(item,['projectId','registrationId'],['priorRoots','retentionDays','hold']);
  const prior=item.priorRoots??[], days=item.retentionDays??30, hold=item.hold??false;
  if(!Array.isArray(prior)||prior.length>8||new Set(prior).size!==prior.length||
    typeof hold!=='boolean'||!Number.isSafeInteger(days)||Number(days)<1||Number(days)>3650)return invalid();
  return {root:protectedRoot(config.root),registrationId:slug(item.registrationId),
    priorRoots:prior.map(v=>string(v,4096)),retentionDays:Number(days),hold};
}

function openIndex(root:string,workspaceId:string){
  ensurePrivateRoot(root);
  const path=join(root,'memory.sqlite');
  privateFile(path,true);
  for(const suffix of ['-wal','-shm','-journal'])if(lstatSync(path+suffix,{throwIfNoEntry:false}))privateFile(path+suffix);
  const db=new DatabaseSync(path,{allowExtension:false,timeout:500});
  try{
    db.exec('PRAGMA trusted_schema=OFF; PRAGMA synchronous=FULL; PRAGMA secure_delete=ON; BEGIN IMMEDIATE');
    const version=db.prepare('PRAGMA user_version').get()?.user_version;
    if(version===0){
      if(db.prepare('SELECT 1 FROM sqlite_master LIMIT 1').get())invalid();
      db.exec(`CREATE TABLE identity(workspace TEXT NOT NULL);
        CREATE TABLE sources(scope TEXT,source TEXT,watermark INTEGER NOT NULL,conflict INTEGER NOT NULL,
          PRIMARY KEY(scope,source));
        CREATE TABLE memory_records(id TEXT PRIMARY KEY,scope TEXT NOT NULL,source TEXT NOT NULL,
          revision INTEGER NOT NULL,source_digest TEXT NOT NULL,at INTEGER NOT NULL,log INTEGER NOT NULL,
          detail TEXT,UNIQUE(scope,source,revision));
        CREATE INDEX by_project ON memory_records(scope,at);
        CREATE TABLE cleanup(scope TEXT,receipt TEXT PRIMARY KEY,at INTEGER NOT NULL,removed INTEGER NOT NULL);
        PRAGMA user_version=1;`);
      db.prepare('INSERT INTO identity VALUES(?)').run(workspaceId);
    }else if(version!==1||db.prepare('SELECT workspace FROM identity').get()?.workspace!==workspaceId)invalid();
    db.exec('COMMIT');
    return db;
  }catch(error){db.close();throw error;}
}

// Only a reviewed, stopped predecessor may enter the same registration. A
// missing predecessor cannot be replaced with its cached decisions or lessons.
function previous(path:string,projectId:string,workspaceId:string,config:Binding,opened:DatabaseSync[]):Source {
  const root=protectedRoot(path), file=join(root,'service.sqlite');
  const old=binding(root,workspaceId,projectId,'');
  if(old.registrationId!==config.registrationId)return invalid();
  privateFile(file);
  for(const suffix of ['-wal','-shm','-journal'])if(lstatSync(file+suffix,{throwIfNoEntry:false}))invalid();
  // Even readOnly connections can create WAL sidecars. The prior installation
  // must be quiescent and SQLite must treat its snapshot as immutable.
  const uri=pathToFileURL(file);
  uri.search='?mode=ro&immutable=1';
  const db=new DatabaseSync(uri,{readOnly:true,allowExtension:false,timeout:100});
  opened.push(db);
  db.exec('PRAGMA trusted_schema=OFF; PRAGMA query_only=ON; BEGIN');
  const meta=db.prepare('SELECT workspace_id,service_id FROM service_meta WHERE singleton=1').get();
  if(meta?.workspace_id!==workspaceId||!safeId(meta.service_id))return invalid();
  const revision=Number(db.prepare('SELECT revision FROM project_revisions WHERE project_id=?').get(projectId)?.revision??0);
  return {id:String(meta.service_id),revision,page(after){
    return db.prepare(`SELECT e.seq,e.revision,e.type,e.data,e.at,a.event_digest,a.receipt_digest,a.request_id
      FROM events e JOIN audit a ON a.project_id=e.project_id AND a.revision=e.revision
      WHERE e.project_id=? AND e.revision>? ORDER BY e.revision LIMIT 50`).all(projectId,after).map(row=>{
      const event={seq:Number(row.seq),revision:Number(row.revision),type:String(row.type),
        data:JSON.parse(String(row.data)) as unknown,at:String(row.at),requestId:String(row.request_id),
        receiptDigest:String(row.receipt_digest)};
      if(row.event_digest!==digest({projectId,revision:event.revision,type:event.type,data:event.data,at:event.at}))invalid();
      return event;
    });
  },lesson(id){
    const row=db.prepare('SELECT data FROM objects WHERE project_id=? AND kind=? AND id=?').get(projectId,lessonKind,id);
    return row?JSON.parse(String(row.data)) as unknown:null;
  }};
}

// Never persist prompts, messages, paths, model replies, log text or arbitrary
// object bodies. A retained event digest is not an original evidence file.
function project(event:Event){
  const data=dataOf(event);
  return {type:slug(event.type),at:event.at,sequence:event.seq,revision:event.revision,
    requestId:safeId(event.requestId),receiptDigest:hash(event.receiptDigest)??hash('sha256:'+event.receiptDigest),
    instanceId:safeId(data.instanceId),goalId:safeId(data.goalId),goalDigest:hash(data.goalDigest),
    version:safeId(data.version),attemptId:safeId(data.attemptId),operationId:safeId(data.operationId),
    taskId:safeId(data.taskId),runId:safeId(data.runId),pipelineId:safeId(data.pipelineId),stage:safeId(data.stage),
    state:safeId(data.state),exitCode:Number.isSafeInteger(data.exitCode)?Number(data.exitCode):null,
    fingerprint:hash(data.fingerprint),lessonId:safeId(data.lessonId),policyDigest:hash(data.policyDigest),
    reportId:safeId(data.reportId),adjustmentId:safeId(data.adjustmentId),artifactDigest:hash(data.artifactDigest),
    evidenceDigest:hash(data.evidenceDigest),fileDigest:hash(data.fileDigest),
    commit:typeof data.commit==='string'&&/^[a-f0-9]{40}$/.test(data.commit)?data.commit:null};
}
type Detail=ReturnType<typeof project>;

function evidence(root:string,projectId:string,item:Detail){
  if(!item.fileDigest)return item.evidenceDigest?'DIGEST_ONLY':'UNKNOWN';
  const path=join(root,'evidence',projectId,item.fileDigest.slice(7));
  try{
    if(!lstatSync(path,{throwIfNoEntry:false}))return 'MISSING';
    if(realpathSync(path)!==path)return 'DAMAGED';
    privateFile(path);
    const fd=openSync(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
    try{
      const file=fstatSync(fd);
      if(!file.isFile()||file.nlink!==1||file.size>8*1024*1024||file.uid!==process.getuid?.()||
        (file.mode&0o777)!==0o600)return 'DAMAGED';
      return byteDigest(readFileSync(fd))===item.fileDigest?'VERIFIED':'DAMAGED';
    }finally{closeSync(fd);}
  }catch{return 'DAMAGED';}
}

type IndexContext = {
  db:DatabaseSync; scope:string; config:Binding; sources:Map<string,Source>;
  status:{revision:number;indexed:number;gaps:number;conflicts:number;stale:boolean;cleanupReceipt:string|null};
};

// A projection only advances across contiguous project revisions. Sequence
// numbers in the service ledger are global, so gaps there are normal.
function advance(db:DatabaseSync,scope:string,source:Source){
  const old=db.prepare('SELECT watermark,conflict FROM sources WHERE scope=? AND source=?').get(scope,source.id);
  let watermark=Number(old?.watermark??0), conflict=!!old?.conflict||watermark>source.revision;
  const find=db.prepare('SELECT source_digest FROM memory_records WHERE scope=? AND source=? AND revision=?');
  const insert=db.prepare('INSERT INTO memory_records VALUES(?,?,?,?,?,?,?,?)');
  const count=Number(db.prepare('SELECT count(*) AS n FROM memory_records WHERE scope=? AND source=? AND revision<=?')
    .get(scope,source.id,watermark)?.n);
  if(count!==watermark)watermark=0;
  for(let page=0;page<8 && !conflict;page++){
    const start=watermark;
    const events=source.page(Math.max(0,watermark-1));
    for(const event of events){
      if(!Number.isSafeInteger(event.revision)||event.revision<1||event.revision>source.revision||
         !Number.isSafeInteger(event.seq)||event.seq<1||!Number.isFinite(Date.parse(event.at)))return invalid();
      const row=find.get(scope,source.id,event.revision),sourceDigest=valueDigest(event);
      if(row){
        if(row.source_digest!==sourceDigest){conflict=true;break;}
      }else{
        const id=digest([scope,source.id,event.revision]);
        const log=['execution-log','diagnostic-log','worker-log'].includes(event.type);
        insert.run(id,scope,source.id,event.revision,sourceDigest,Date.parse(event.at),log?1:0,canonical(project(event)));
      }
    }
    while(!conflict&&watermark<source.revision&&find.get(scope,source.id,watermark+1))watermark++;
    if(watermark===start||watermark>=source.revision)break;
  }
  db.prepare('INSERT OR REPLACE INTO sources VALUES(?,?,?,?)').run(scope,source.id,watermark,conflict?1:0);
  return {watermark,conflict,gap:watermark!==source.revision};
}

function committedLesson(source:Source,event:Event,lessonId:string,projectId:string):MemoryLesson|null {
  const candidate=source.lesson(lessonId);
  if(!candidate)return null;
  const value=record(candidate), writes=dataOf(event).orchestrationWrites;
  const key=digest([projectId,lessonKind,lessonId]), original=digest(value);
  if(!Array.isArray(writes)||!writes.some(pair=>Array.isArray(pair)&&pair[0]===key&&pair[1]===original))return null;
  if(value.id!==lessonId||!safeId(value.instanceId)||value.instanceId!==dataOf(event).instanceId||value.action!=='PRIORITIZE_INDEPENDENT'||
    ![value.fingerprint,value.policyDigest,value.conditionDigest,value.evidenceDigest].every(hash)||
    !['VERIFIED','REVOKED','INCONCLUSIVE'].includes(String(value.status))||
    !Number.isSafeInteger(value.at)||Number(value.at)<0||Number(value.at)>Date.parse(event.at)||
    (value.expiresAt!==undefined&&!Number.isSafeInteger(value.expiresAt)))return null;
  const {id,instanceId,fingerprint,policyDigest,conditionDigest,evidenceDigest,status,action,at,expiresAt}=value;
  return {id,instanceId,fingerprint,policyDigest,conditionDigest,evidenceDigest,status,action,at,
    ...(expiresAt!==undefined?{expiresAt}:{})} as MemoryLesson;
}

export class ProjectMemory {
  private closed=false;
  constructor(private readonly store:RuntimeStore){}
  close(){this.closed=true;}

  private authorize(actor:Principal,projectId:string){
    if(this.closed)reject('CLOSED','Memory store closed',503);
    authorize(actor,projectId,'read');
    const {root,workspaceId}=this.store;
    let principal:Principal|null;
    try{principal=currentPrincipal(root,workspaceId,actor.id);}
    catch{return reject('FORBIDDEN','Cannot confirm current project authority',403);}
    if(!principal||principal.revision!==actor.revision)return reject('FORBIDDEN','Refresh project authority',403);
    authorize(principal,projectId,'read');
  }

  private access<T>(actor:Principal,projectId:string,read:(context:IndexContext)=>T):T {
    this.authorize(actor,projectId);
    const store=this.store,{root,workspaceId,serviceId}=store;
    const config=binding(root,workspaceId,projectId,serviceId);
    const scope=digest({workspaceId,projectId,registrationId:config.registrationId});
    const sources=new Map<string,Source>(), opened:DatabaseSync[]=[];
    const revision=store.revision(projectId);
    sources.set(serviceId,{id:serviceId,revision,page:after=>store.memoryEvents(actor,projectId,after),
      lesson:id=>store.object(projectId,lessonKind,id)});
    const db=openIndex(config.root,workspaceId);
    try{
      let gaps=0, conflicts=0, indexed=0;
      for(const path of config.priorRoots){
        try{
          const prior=previous(path,projectId,workspaceId,config,opened);
          if(sources.has(prior.id)){conflicts++;continue;}
          sources.set(prior.id,prior);
        }catch{gaps++;}
      }
      db.exec('BEGIN IMMEDIATE');
      for(const source of sources.values()){
        const progress=advance(db,scope,source);
        if(source.id===serviceId)indexed=progress.watermark;
        if(progress.gap)gaps++;
        if(progress.conflict)conflicts++;
      }
      for(const row of db.prepare('SELECT source FROM sources WHERE scope=?').iterate(scope))
        if(!sources.has(String(row.source)))gaps++;
      if(!config.hold){
        const at=Date.now(), cutoff=at-config.retentionDays*DAY;
        const removed=db.prepare('UPDATE memory_records SET detail=NULL WHERE scope=? AND log=1 AND at<=? AND detail IS NOT NULL')
          .run(scope,cutoff).changes;
        if(removed){
          const receipt=valueDigest({scope,at,cutoff,removed});
          db.prepare('INSERT INTO cleanup VALUES(?,?,?,?)').run(scope,receipt,at,removed);
        }
      }
      const receipt=db.prepare('SELECT receipt FROM cleanup WHERE scope=? ORDER BY at DESC LIMIT 1').get(scope);
      const status={revision,indexed,gaps,conflicts,stale:!!(gaps||conflicts),cleanupReceipt:receipt?String(receipt.receipt):null};
      this.authorize(actor,projectId);
      if(canonical(config)!==canonical(binding(root,workspaceId,projectId,serviceId)))invalid();
      db.exec('COMMIT');
      const result=read({db,scope,config,sources,status});
      this.authorize(actor,projectId);
      if(canonical(config)!==canonical(binding(root,workspaceId,projectId,serviceId)))invalid();
      return result;
    }finally{
      for(const source of opened)source.close();
      db.close();
    }
  }

  sync(actor:Principal,projectId:string){return this.access(actor,projectId,ctx=>ctx.status);}
  summary(actor:Principal,projectId:string){return this.sync(actor,projectId);}

  search(actor:Principal,projectId:string,input:Record<string,unknown>={}){
    return this.access(actor,projectId,({db,scope,config,sources,status})=>{
      const filters=['instanceId','goalId','goalDigest','version','operationId','taskId','requestId','runId',
        'fingerprint','lessonId','type','reportId','adjustmentId','policyDigest','state'];
      exact(record(input),[],['id','limit','after',...filters]);
      const limit=input.limit===undefined?20:Number(input.limit);
      if((input.limit!==undefined&&typeof input.limit!=='number')||!Number.isSafeInteger(limit)||limit<1||limit>50)
        return reject('INVALID_LIMIT','Use a page size between 1 and 50');
      const args:(string|number)[]=[scope];
      let query='SELECT id,source,source_digest,detail,revision FROM memory_records WHERE scope=? AND detail IS NOT NULL';
      if(input.id!==undefined){query+=' AND id=?';args.push(slug(input.id));}
      for(const key of filters)if(input[key]!==undefined){
        query+=" AND json_extract(detail,'$."+key+"')=?";
        args.push(string(input[key],128));
      }
      if(input.after!==undefined){
        const cursor=slug(input.after);
        const prior=db.prepare('SELECT at,revision FROM memory_records WHERE scope=? AND id=?').get(scope,cursor);
        if(!prior)return reject('INVALID_CURSOR','Unknown project memory reference');
        query+=' AND (at<? OR (at=? AND (revision<? OR (revision=? AND id>?))))';
        args.push(Number(prior.at),Number(prior.at),Number(prior.revision),Number(prior.revision),cursor);
      }
      const rows=db.prepare(query+' ORDER BY at DESC,revision DESC,id LIMIT ?').all(...args,limit+1);
      const records=rows.slice(0,limit).map(row=>{
        const source=sources.get(String(row.source));
        const event=source?.page(Number(row.revision)-1)[0];
        const verified=event&&event.revision===row.revision&&valueDigest(event)===row.source_digest&&
          canonical(project(event))===row.detail&&row.id===digest([scope,row.source,row.revision]);
        const detail=verified?project(event):null;
        const base={id:String(row.id),workspaceId:this.store.workspaceId,projectId,sourceId:String(row.source),
          sourceDigest:String(row.source_digest),revision:Number(row.revision)};
        if(!detail||!source||!event||detail.lessonId&&!committedLesson(source,event,detail.lessonId,projectId))
          return {...base,origin:'UNKNOWN' as const,evidence:'UNKNOWN' as const};
        return {...base,...detail,origin:'SERVICE' as const,evidence:evidence(config.root,projectId,detail)};
      });
      return {...status,records,next:rows.length>limit?records.at(-1)!.id:null};
    });
  }

  read(actor:Principal,projectId:string,id:string){
    return this.search(actor,projectId,{id:slug(id),limit:1}).records[0]??missing();
  }

  lesson(actor:Principal,projectId:string,id:string):MemoryLesson|null {
    return this.lessons(actor,projectId,slug(id))[0]??null;
  }

  lessons(actor:Principal,projectId:string,id?:string):MemoryLesson[]{
    return this.access(actor,projectId,({db,scope,config,sources,status})=>{
      if(status.stale)return [];
      const rows=db.prepare(`SELECT source,source_digest,detail,revision FROM memory_records
        WHERE scope=? AND json_extract(detail,'$.lessonId') IS NOT NULL ORDER BY at DESC,revision DESC LIMIT 501`).all(scope);
      if(rows.length>500)return reject('MEMORY_LIMIT','Narrow the retained lesson history before relying on this projection',409);
      const latest=new Map<string,MemoryLesson>();
      for(const row of rows){
        const source=sources.get(String(row.source));
        const event=source?.page(Number(row.revision)-1)[0];
        if(!source||!event||event.revision!==row.revision||valueDigest(event)!==row.source_digest||
          canonical(project(event))!==row.detail)return [];
        const item=project(event),lesson=committedLesson(source,event,item.lessonId!,projectId);
        if(!lesson||item.fileDigest&&evidence(config.root,projectId,item)!=='VERIFIED')return [];
        const key=digest([lesson.fingerprint,lesson.policyDigest,lesson.conditionDigest]);
        const prior=latest.get(key);
        if(!prior||prior.at<lesson.at||prior.at===lesson.at&&lesson.status!=='VERIFIED')latest.set(key,lesson);
      }
      const now=Date.now();
      return [...latest.values()].filter(v=>(id===undefined||v.id===id)&&v.status==='VERIFIED'&&v.at<=now&&
        now<Math.min(v.at+config.retentionDays*DAY,v.expiresAt??Infinity));
    });
  }
}
