// Service-private bindings. Never accept a tree path, receipt or cleanup grant
// from an executor. Stop/fence the writer before inspection and cleanup.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { closeSync, constants, fchmodSync, fstatSync, lstatSync, mkdirSync, openSync, readFileSync,
  readdirSync, realpathSync, rmdirSync, unlinkSync, writeFileSync, type BigIntStats } from 'node:fs';
import { isAbsolute, join, resolve } from 'node:path';
import { byteDigest, valueDigest } from '../lifecycle/base.js';
import { canonical, exact, record, reject, ServiceError, slug, string } from '../server/errors.js';

export interface WorkspaceInput {
  repository:string; root:string; baseCommit:string; projectId:string;
  instanceId:string; taskId:string; attemptId:string; writePaths:string[];
}
export interface TaskWorkspace extends WorkspaceInput {
  treeId:string; directory:string; repositoryId:string; registrationDigest:string; bindingDigest:string;
}
interface FileVersion { digest:string; mode:number }
interface Change { path:string; before:FileVersion|null; after:FileVersion|null }
export interface WorkspaceManifest {
  treeId:string; bindingDigest:string; baseCommit:string; changes:Change[];
  addedDirectories:string[]; removedDirectories:string[];
  parentManifestDigests:string[]; inputCandidateDigest:string;
  candidateDigest:string; inventoryDigest:string; manifestDigest:string;
}
export interface WorkspaceDependency {workspace:TaskWorkspace; manifest:WorkspaceManifest}
interface Inherited {parents:TaskWorkspace[]; parentManifestDigests:string[]; paths:string[]; inputCandidateDigest:string}
interface Entry { path:string; identity:string; version:FileVersion|null }
const maxBytes=64*1024*1024;
const ids=['projectId','instanceId','taskId','attemptId'] as const;
const inputs=[...ids,'repository','root','baseCommit','writePaths'];
const unsafe=():never=>reject('UNSAFE_WORKSPACE','Cannot establish safe workspace ownership',409);
const conflict=():never=>reject('WORKSPACE_CONFLICT','Conflicting or stale workspace changes',409);

function guarded<T>(action:()=>T):T {
  try{return action();}catch(error){
    if(error instanceof ServiceError)throw error;
    return reject('WORKSPACE_IO','Workspace operation failed. Preserve the task for reconciliation',409);
  }
}
function git(directory:string,args:string[],input?:Buffer|string):Buffer {
  return execFileSync('/usr/bin/git',['--no-replace-objects','-c','core.hooksPath=/dev/null',
    '-c','core.fsmonitor=false','-c','gc.auto=0','-C',directory,...args],{
    input,stdio:['pipe','pipe','pipe'],maxBuffer:maxBytes,timeout:30000,
    env:{PATH:'/usr/bin:/bin',LC_ALL:'C',GIT_CONFIG_NOSYSTEM:'1',GIT_CONFIG_GLOBAL:'/dev/null',
      GIT_OPTIONAL_LOCKS:'0',GIT_NO_LAZY_FETCH:'1',GIT_ALLOW_PROTOCOL:'',GIT_LITERAL_PATHSPECS:'1'}
  });
}
function relativePath(value:string):string {
  const path=string(value,512);
  if(path.includes('\\')||path.includes(':')||path.split('/').some(part=>
    !part || part==='.'||part==='..'||part.toLowerCase()==='.git'||/[. ]$/.test(part)))unsafe();
  return path;
}
const inside=(path:string,parent:string)=>path===parent||path.startsWith(parent+'/');
const key=(path:string)=>path.normalize('NFD').toLowerCase();
function overlaps(a:string,b:string):boolean {return inside(key(a),key(b))||inside(key(b),key(a));}
const stat=(path:string)=>lstatSync(path,{bigint:true});
const inode=(s:BigIntStats)=>[s.dev,s.ino,s.uid,s.mode].join(':');
const stamp=(s:BigIntStats)=>inode(s)+':'+s.ctimeNs;
function directoryId(path:string,privateDir=false):string {
  if(!isAbsolute(string(path,4096))||resolve(path)!==path||realpathSync.native(path)!==path)unsafe();
  const s=stat(path);
  if(!s.isDirectory()||(privateDir&&(s.uid!==BigInt(process.getuid!())||(s.mode&0o077n)!==0n)))unsafe();
  return inode(s);
}
function check(w:WorkspaceInput):string {
  for(const id of ids)slug(w[id]);
  if(!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(string(w.baseCommit))||
    !Array.isArray(w.writePaths)||w.writePaths.length>128||
    new Set(w.writePaths.map(p=>key(relativePath(p)))).size!==w.writePaths.length)unsafe();
  directoryId(w.root,true);
  if(overlaps(string(w.repository,4096),w.root))unsafe();
  return 'tree-'+valueDigest(ids.map(k=>w[k])).slice(7,47);
}
function pinned(w:Pick<WorkspaceInput,'repository'|'baseCommit'>,expected?:string) {
  const repositoryId=directoryId(w.repository);
  if(expected!==undefined&&repositoryId!==expected)conflict();
  const result=git(w.repository,['rev-parse','--show-toplevel','--verify','HEAD^{commit}']).toString();
  if(result!==w.repository+'\n'+w.baseCommit+'\n')conflict();
  return repositoryId;
}
function read(path:string,s=stat(path)):Buffer {
  if(!s.isFile()||s.nlink!==1n||s.size>maxBytes||realpathSync.native(path)!==path)unsafe();
  const fd=openSync(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
  try{
    const verify=()=>{if(stamp(fstatSync(fd,{bigint:true}))!==stamp(s))unsafe();};
    verify();
    const data=readFileSync(fd);
    verify();
    return data;
  }finally{closeSync(fd);}
}
const version=(s:BigIntStats,data:Buffer):FileVersion=>({digest:byteDigest(data),mode:Number(s.mode&0o777n)});
const inventoryDigest=(entries:Entry[])=>byteDigest(JSON.stringify(entries));

// Include ignored/untracked files, empty directories and private Git metadata.
// Git status alone would silently omit some of these.
function inventory(base:string,source=false):Entry[] {
  const entries:Entry[]=[],seen=new Set<string>();
  let size=0;
  function visit(dir:string) {
    const current=join(base,dir),before=stat(current);
    if(!before.isDirectory()||realpathSync.native(current)!==current)unsafe();
    for(const raw of readdirSync(current,{encoding:'buffer'}).sort(Buffer.compare)){
      const name=raw.toString(),path=dir?dir+'/'+name:name;
      if(source&&path==='.git')continue;
      if(!Buffer.from(name).equals(raw)||entries.length>=30000||seen.has(key(path)))unsafe();
      seen.add(key(path));
      if(source)relativePath(path);
      else if(path.startsWith('tree/')&&path!=='tree/.git')relativePath(path.slice(5));
      const file=join(base,path),s=stat(file);
      if(s.dev!==before.dev||s.uid!==before.uid||(s.mode&0o7000n)!==0n)unsafe();
      if(s.isDirectory()){
        entries.push({path,identity:inode(s),version:null});
        visit(path);
      }else{
        if((size+=Number(s.size))>maxBytes*4)unsafe();
        entries.push({path,identity:stamp(s),version:version(s,read(file,s))});
      }
    }
    if(stamp(stat(current))!==stamp(before))unsafe();
  }
  visit('');
  return source?entries.map(e=>({...e,path:'tree/'+e.path})):entries;
}

function committedFiles(w:Pick<WorkspaceInput,'repository'|'baseCommit'>){
  const objects=new Set([w.baseCommit,git(w.repository,['rev-parse',w.baseCommit+'^{tree}']).toString().trim()]);
  const listing=git(w.repository,['ls-tree','-r','-t','-l','-z',w.baseCommit]);
  let size=0;
  const files=new Map<string,{mode:string;oid:string}>();
  if(!Buffer.from(listing.toString()).equals(listing))unsafe();
  for(const row of listing.toString().split('\0').slice(0,-1)){
    const [mode,type,oid,length]=row.slice(0,row.indexOf('\t')).split(/ +/);
    const path=relativePath(row.slice(row.indexOf('\t')+1));
    if(type==='blob'&&(mode==='100644'||mode==='100755')){
      const bytes=Number(length);
      if(!Number.isSafeInteger(bytes)||bytes<0||bytes>maxBytes||(size+=bytes)>maxBytes*2)unsafe();
      files.set(path,{mode,oid});
    }else if(type!=='tree'||mode!=='040000')unsafe();
    if(objects.size>=30000||files.size>=30000)unsafe();
    objects.add(oid);
  }
  return {objects,files};
}
function matchCommit(directory:string,algorithm:string,files:ReturnType<typeof committedFiles>['files'],initial:Entry[]){
  for(const entry of initial){
    if(!isCode(entry)||!entry.version)continue;
    const path=entry.path.slice(5),expected=files.get(path),bytes=read(join(directory,path));
    const oid=createHash(algorithm).update('blob '+bytes.length+'\0').update(bytes).digest('hex');
    if(entry.version.digest!==byteDigest(bytes)||!expected||expected.oid!==oid||expected.mode!==((entry.version.mode&0o100)?'100755':'100644'))unsafe();
    files.delete(path);
  }
  if(files.size)unsafe();
}
// Copy only this commit and its tree objects into a shallow, private Git store.
// A linked worktree of the user's repository would expose its refs, hooks,
// remotes and object database. No branch, alternate, hard link or fetch is used.
type CheckoutRoute='host'|'opencode';
function checkout(w:WorkspaceInput,base:string,directory:string,route:CheckoutRoute) {
  const algorithm=w.baseCommit.length===40?'sha1':'sha256';
  const {objects,files}=committedFiles(w);
  const store=join(base,'store.git');
  git(base,['init','--bare','--template=','--object-format='+algorithm,store]);
  const pack=git(w.repository,['pack-objects','--stdout','--no-reuse-delta'],[...objects].join('\n')+'\n');
  git(store,['index-pack','--stdin'],pack);
  writeFileSync(join(store,'shallow'),w.baseCommit+'\n',{flag:'wx',mode:0o600});
  if(route==='opencode'){
    // OpenCode probes a visible .git entry and tries to start Git. Keep the
    // index and detached HEAD in the private store, outside the worker view.
    mkdirSync(directory,{mode:0o700});
    git(store,['--work-tree='+directory,'checkout','--detach',w.baseCommit]);
    if(git(store,['rev-parse','HEAD']).toString().trim()!==w.baseCommit)unsafe();
    if(lstatSync(join(directory,'.git'),{throwIfNoEntry:false}))unsafe();
  }else{
    git(store,['worktree','add','--detach',directory,w.baseCommit]);
    if(git(directory,['rev-parse','HEAD']).toString().trim()!==w.baseCommit)unsafe();
  }
  const initial=inventory(base);
  matchCommit(directory,algorithm,files,initial);
  return initial;
}
function isCode(e:Entry){return e.path.startsWith('tree/')&&e.path!=='tree/.git';}
type Contents=Map<string,FileVersion|null>;
function contents(entries:Entry[]):Contents {
  return new Map(entries.filter(isCode).map(e=>[e.path.slice(5),e.version]));
}
// Bind Git-visible paths, exact file bytes and the executable bit. Empty
// directories, umask, inode and full modes stay in the ownership inventory.
function candidate(files:Contents):string {
  const rows=[...files].sort(([a],[b])=>a<b?-1:a>b?1:0);
  return byteDigest(JSON.stringify(rows.flatMap(([path,v])=>v?[[path,v.digest,!!(v.mode&0o100)]]:[])));
}
function overlay(files:Contents,m:WorkspaceManifest) {
  for(const path of m.addedDirectories){
    if(files.has(path)&&files.get(path)!==null)conflict();
    files.set(path,null);
  }
  for(const change of m.changes){
    const before=files.get(change.path);
    if(before===null||valueDigest(before??null)!==valueDigest(change.before))conflict();
    if(change.after===null)files.delete(change.path);
    else files.set(change.path,change.after);
  }
  for(const path of m.removedDirectories){
    if(files.get(path)!==null)conflict();
    files.delete(path);
  }
}
function dependencyPlan(input:WorkspaceInput,repositoryId:string,prior:readonly WorkspaceDependency[]) {
  if(!Array.isArray(prior)||prior.length>128)conflict();
  const tasks=new Set([input.taskId]),attempts=new Set([input.attemptId]);
  const verified=new Map<string,WorkspaceDependency>();
  const changed=new Map<string,TaskWorkspace>();
  for(const {workspace:w,manifest:expected} of prior){
    if(!w||!expected||w.root!==input.root||w.repository!==input.repository||w.repositoryId!==repositoryId||
       w.projectId!==input.projectId||w.instanceId!==input.instanceId||w.baseCommit!==input.baseCommit||
       tasks.has(w.taskId)||attempts.has(w.attemptId))conflict();
    tasks.add(w.taskId);attempts.add(w.attemptId);
    const manifest=review(w).manifest;
    if(canonical(manifest)!==canonical(expected))conflict();
    for(const change of manifest.changes){
      if([...changed.keys()].some(path=>overlaps(change.path,path)))conflict();
      changed.set(change.path,w);
    }
    verified.set(manifest.manifestDigest,{workspace:w,manifest});
  }
  // A missing ancestor must not turn a transitive dependency into a partial
  // candidate. Order is deterministic even for independent parallel branches.
  const ordered=[...verified.values()].map(d=>d.manifest).sort((a,b)=>
    a.parentManifestDigests.length-b.parentManifestDigests.length||a.manifestDigest.localeCompare(b.manifestDigest));
  for(const m of ordered){
    const ancestors=new Set(m.parentManifestDigests);
    if(ancestors.has(m.manifestDigest)||ancestors.size!==m.parentManifestDigests.length)conflict();
    for(const id of ancestors){
      const parent=verified.get(id);
      if(!parent||parent.manifest.parentManifestDigests.some(dep=>!ancestors.has(dep)))conflict();
    }
  }
  const parents=ordered.map(m=>verified.get(m.manifestDigest)!.workspace);
  return {ordered,changed,parents};
}
function materialize(base:string,directory:string,initial:Entry[],plan:ReturnType<typeof dependencyPlan>) {
  const original=contents(initial),merged=new Map(original);
  for(const m of plan.ordered){
    const input=new Map(original);
    for(const parent of plan.ordered)if(m.parentManifestDigests.includes(parent.manifestDigest))overlay(input,parent);
    if(candidate(input)!==m.inputCandidateDigest)conflict();
    overlay(input,m);
    if(candidate(input)!==m.candidateDigest)conflict();
    overlay(merged,m);
  }
  // The target is an exclusive fresh checkout. Only replace exact checkout
  // identities. Never follow links or modify any parent or original source.
  const owned=new Map(initial.filter(isCode).map(e=>[e.path.slice(5),e.identity]));
  for(const [path,v] of merged){
    if(v===null&&!original.has(path)){
      const dir=join(directory,relativePath(path));
      directoryId(resolve(dir,'..'));
      mkdirSync(dir,{mode:0o700});
    }
  }
  for(const [path,w] of plan.changed){
    const file=join(directory,relativePath(path));
    directoryId(resolve(file,'..'));
    const expected=merged.get(path);
    const source=join(w.directory,path);
    const bytes=expected?read(source):null;
    if(bytes&&valueDigest(version(stat(source),bytes))!==valueDigest(expected))conflict();
    if(original.has(path)){
      const s=stat(file);
      if(stamp(s)!==owned.get(path)||!s.isFile()||s.nlink!==1n)unsafe();
      unlinkSync(file);
    }
    if(bytes&&expected){
      const fd=openSync(file,constants.O_WRONLY|constants.O_CREAT|constants.O_EXCL|constants.O_NOFOLLOW,0o600);
      try{writeFileSync(fd,bytes);fchmodSync(fd,expected.mode);}finally{closeSync(fd);}
    }
  }
  for(const [path,v] of [...original].reverse()){
    if(v===null&&!merged.has(path)){
      const dir=join(directory,path);
      if(directoryId(dir)!==owned.get(path))unsafe();
      rmdirSync(dir);
    }
  }
  const entries=plan.ordered.length?inventory(base):initial;
  const inputCandidateDigest=candidate(merged);
  if(candidate(contents(entries))!==inputCandidateDigest)conflict();
  const inherited:Inherited={inputCandidateDigest,parents:plan.parents,paths:[...plan.changed.keys()],
    parentManifestDigests:plan.ordered.map(m=>m.manifestDigest)};
  return {entries,inherited};
}
function registration(w:WorkspaceInput,base:string,initial:Entry[],inherited:Inherited) {
  return {rootId:directoryId(w.root,true),baseId:directoryId(base,true),initial,inherited};
}
export function createTaskWorkspace(input:WorkspaceInput,prior:readonly WorkspaceDependency[]=[],route:CheckoutRoute='host'):TaskWorkspace {
  return guarded(()=>{
    exact(record(input),inputs);
    if(route!=='host'&&route!=='opencode')unsafe();
    const treeId=check(input),base=join(input.root,treeId),directory=join(base,'tree');
    const repositoryId=pinned(input),plan=dependencyPlan(input,repositoryId,prior);
    mkdirSync(base,{mode:0o700}); // exclusive per attempt, including failed/replayed attempts
    const {entries,inherited}=materialize(base,directory,checkout(input,base,directory,route),plan);
    for(const {workspace,manifest} of prior){
      if(review(workspace).manifest.manifestDigest!==manifest.manifestDigest)conflict();
    }
    unchangedSource(input,plan.ordered.flatMap(m=>m.changes));
    pinned(input,repositoryId);
    const data=JSON.stringify(registration(input,base,entries,inherited));
    const path=join(base,'registration.json');
    writeFileSync(path,data,{flag:'wx',mode:0o600});
    const registrationDigest=valueDigest({identity:stamp(stat(path)),digest:byteDigest(data)});
    const body={...input,writePaths:[...input.writePaths],treeId,directory,repositoryId,registrationDigest};
    return {...body,bindingDigest:valueDigest(body)};
  });
}
function review(w:TaskWorkspace) {
  exact(record(w),[...inputs,'treeId','directory','repositoryId','registrationDigest','bindingDigest']);
  const {bindingDigest,...body}=w;
  if(valueDigest(body)!==bindingDigest||w.treeId!==check(w))unsafe();
  const base=join(w.root,w.treeId);
  if(w.directory!==join(base,'tree'))unsafe();
  directoryId(base,true);
  const path=join(base,'registration.json'),s=stat(path),data=read(path,s);
  if(valueDigest({identity:stamp(s),digest:byteDigest(data)})!==w.registrationDigest)unsafe();
  const {initial,inherited}=JSON.parse(data.toString()) as {initial:Entry[];inherited:Inherited};
  if(JSON.stringify(registration(w,base,initial,inherited))!==data.toString()||
    candidate(contents(initial))!==inherited.inputCandidateDigest)unsafe();
  const entries=inventory(base),code=entries.filter(isCode);
  const metadata=(e:Entry)=>!isCode(e)&&e.path!=='registration.json';
  if(inventoryDigest(entries.filter(metadata))!==inventoryDigest(initial.filter(metadata)))unsafe();
  const previous=new Map(initial.filter(isCode).map(e=>[e.path,e]));
  const current=new Map(code.map(e=>[e.path,e]));
  const changes:Change[]=[],directories:string[]=[];
  for(const path of new Set([...previous.keys(),...current.keys()])){
    const before=previous.get(path),after=current.get(path);
    if(before?.identity===after?.identity&&before?.version?.digest===after?.version?.digest)continue;
    const name=path.slice(5);
    if(before&&after&&(!before.version||!after.version))unsafe();
    if(!before?.version&&!after?.version){directories.push(name);continue;}
    if(!w.writePaths.some(scope=>inside(name,scope)))reject('WORKSPACE_SCOPE','Change outside the task write scope',403);
    if(inherited.paths.some(path=>overlaps(path,name)))conflict();
    if(before?.version&&after?.version&&valueDigest(before.version)===valueDigest(after.version))unsafe();
    changes.push({path:name,before:before?.version??null,after:after?.version??null});
  }
  if(directories.some(dir=>!changes.some(c=>inside(c.path,dir))))unsafe();
  const candidateDigest=candidate(contents(entries));
  const {parentManifestDigests,inputCandidateDigest}=inherited;
  const addedDirectories=directories.filter(path=>current.has('tree/'+path));
  const removedDirectories=directories.filter(path=>!current.has('tree/'+path));
  const manifest={treeId:w.treeId,bindingDigest,baseCommit:w.baseCommit,changes,candidateDigest,
    parentManifestDigests,inputCandidateDigest,addedDirectories,removedDirectories,
    inventoryDigest:inventoryDigest(entries)};
  return {base,entries,parents:inherited.parents,manifest:{...manifest,manifestDigest:valueDigest(manifest)}};
}
export function inspectTaskWorkspace(workspace:TaskWorkspace):WorkspaceManifest {
  return guarded(()=>review(workspace).manifest);
}

export function initialCandidateDigest(workspace:TaskWorkspace):string {
  return inspectTaskWorkspace(workspace).inputCandidateDigest;
}

// Resolve the actual committed source identity only after the index, file
// inventory and every Git blob agree with the independently tested candidate.
export function verifyIntegratedCandidate(repository:string,expectedDigest:string):string {
  return guarded(()=>{
    if(!/^sha256:[a-f0-9]{64}$/.test(string(expectedDigest)))conflict();
    const repositoryId=directoryId(repository),gitPath=join(repository,'.git'),metadata=stat(gitPath);
    if(!metadata.isDirectory()&&(!metadata.isFile()||metadata.nlink!==1n))unsafe();
    const baseCommit=git(repository,['rev-parse','--verify','HEAD^{commit}']).toString().trim();
    if(!/^(?:[a-f0-9]{40}|[a-f0-9]{64})$/.test(baseCommit))unsafe();
    const source={repository,baseCommit};
    function current(){
      pinned(source,repositoryId);
      if(git(repository,['diff-index','--cached','--no-ext-diff','--no-textconv','--no-renames',
        '--name-only','-z',baseCommit,'--']).length)conflict();
    }
    current();
    const {files}=committedFiles(source),entries=inventory(repository,true);
    matchCommit(repository,baseCommit.length===40?'sha1':'sha256',files,entries);
    if(candidate(contents(entries))!==expectedDigest||
       inventoryDigest(inventory(repository,true))!==inventoryDigest(entries))conflict();
    current();
    return baseCommit;
  });
}

function sourceVersion(repository:string,path:string):FileVersion|null {
  let current=repository;
  for(const part of path.split('/')){
    current=join(current,part);
    const s=lstatSync(current,{bigint:true,throwIfNoEntry:false});
    if(!s)return null;
    if(current===join(repository,path))return version(s,read(current,s));
    if(!s.isDirectory())unsafe();
  }
  return unsafe();
}

function unchangedSource(workspace:WorkspaceInput,changes:Change[]){
  if(changes.length){
    const {repository,baseCommit}=workspace;
    const staged=git(repository,['diff-index','--cached','--no-ext-diff','--no-textconv',
      '--no-renames','--name-only','-z',baseCommit,'--']);
    if(!Buffer.from(staged.toString()).equals(staged))unsafe();
    for(const path of staged.toString().split('\0').slice(0,-1)){
      if(changes.some(c=>overlaps(c.path,path)))conflict();
    }
    for(const change of changes){
      const current=sourceVersion(repository,change.path);
      if(valueDigest(current)!==valueDigest(change.before))conflict();
    }
  }
}

// The integrator serializes this check with recording the accepted manifest.
// No source files are overwritten and no Git commit or approval is implied.
export function prepareWorkspaceMerge(workspace:TaskWorkspace,expectedManifestDigest:string,
  prior:readonly WorkspaceManifest[]=[]):WorkspaceManifest {
  return guarded(()=>{
    const {manifest,parents}=review(workspace);
    if(expectedManifestDigest!==manifest.manifestDigest)conflict();
    for(const {manifestDigest,...other} of prior){
      if(valueDigest(other)!==manifestDigest||other.baseCommit!==manifest.baseCommit||
        other.treeId===manifest.treeId||other.changes.some(a=>manifest.changes.some(b=>overlaps(a.path,b.path))))conflict();
    }
    pinned(workspace,workspace.repositoryId);
    const changes=[...manifest.changes];
    for(const [index,parent] of parents.entries()){
      const actual=review(parent).manifest;
      if(actual.manifestDigest!==manifest.parentManifestDigests[index]||
        prior.length&&!prior.some(m=>m.manifestDigest===actual.manifestDigest))conflict();
      changes.push(...actual.changes);
    }
    unchangedSource(workspace,changes);
    pinned(workspace,workspace.repositoryId);
    return manifest;
  });
}

// Only the service can supply an independently verified, task-owned change
// receipt. Without one, even a single in-scope or ignored addition is retained.
export function cleanupTaskWorkspace(workspace:TaskWorkspace,acceptedManifestDigest?:string):void {
  guarded(()=>{
    const {base,entries,manifest}=review(workspace);
    if(acceptedManifestDigest===undefined?manifest.changes.length!==0:acceptedManifestDigest!==manifest.manifestDigest)
      reject('WORKSPACE_RETAINED','Task ownership must be reconciled before cleanup',409);
    // Check parent permissions before deleting any file, even if the
    // current service account has elevated filesystem access.
    for(const entry of entries){
      if(!entry.version&&(stat(join(base,entry.path)).mode&0o700n)!==0o700n)unsafe();
    }
    if(inventoryDigest(inventory(base))!==manifest.inventoryDigest)unsafe();
    // Never use recursive removal, force or prune. The private object store
    // belongs only to this task. Remove its registration last.
    const files=entries.reverse().filter(e=>e.path!=='registration.json');
    files.push(entries.find(e=>e.path==='registration.json')!);
    for(const entry of files){
      const path=join(base,entry.path),s=stat(path);
      if(realpathSync.native(path)!==path||(entry.version?stamp(s):inode(s))!==entry.identity)unsafe();
      if(entry.version)unlinkSync(path);
      else rmdirSync(path);
    }
    rmdirSync(base);
  });
}

// A hand-back uses the real tree and index. Uncommitted edits are never
// silently omitted from the next detached worktree.
export function inspectRepository(repository:string,baseCommit:string,tasks:readonly {pin:{id:string};paths:readonly string[]}[]){
  return guarded(()=>{
    directoryId(repository);
    if(!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(baseCommit))unsafe();
    const head=git(repository,['rev-parse','--verify','HEAD^{commit}']).toString().trim();
    if(git(repository,['status','--porcelain=v1','--untracked-files=all','--ignore-submodules=none','-z']).length)
      reject('UNPINNED_EDITS','Commit and review manual changes before handing back',409);
    // Both sides of a rename are inputs. Read raw, NUL-delimited names so
    // unusual filenames cannot hide a change or select a different task.
    const diff=git(repository,['diff-tree','-r','--no-commit-id','--no-ext-diff','--no-textconv',
      '--no-renames','--name-only','-z',baseCommit,head,'--']);
    if(!Buffer.from(diff.toString()).equals(diff)||(diff.length&&diff.at(-1)!==0))unsafe();
    const paths=diff.toString().split('\0').slice(0,-1).map(relativePath);
    const affectedTaskIds=tasks.filter(task=>task.paths.some(scope=>
      paths.some(path=>overlaps(path,relativePath(scope))))).map(t=>t.pin.id);
    pinned({repository,baseCommit:head});
    return {codeDigest:valueDigest(head),affectedTaskIds,
      impactDigest:valueDigest({baseCommit,head,paths,affectedTaskIds})};
  });
}
