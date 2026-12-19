import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {chmodSync,existsSync,linkSync,lstatSync,mkdirSync,mkdtempSync,readFileSync,
  realpathSync,rmSync,symlinkSync,truncateSync,unlinkSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {inspectRepository,verifyIntegratedCandidate,createTaskWorkspace,initialCandidateDigest,inspectTaskWorkspace,prepareWorkspaceMerge,cleanupTaskWorkspace}
  from '../../dist/orchestration/workspace.js';

const git=(cwd,...args)=>execFileSync('/usr/bin/git',args,{
  cwd,env:{PATH:'/usr/bin:/bin',GIT_CONFIG_GLOBAL:'/dev/null',GIT_CONFIG_NOSYSTEM:'1',
    GIT_OPTIONAL_LOCKS:'0',GIT_ALLOW_PROTOCOL:''},encoding:'utf8',stdio:'pipe'
}).trim();
const content=path=>readFileSync(path,'utf8');
function fixture(t) {
  const temp=realpathSync(mkdtempSync(join(tmpdir(),'runtime-m4-')));
  t.after(()=>rmSync(temp,{force:true,recursive:true}));
  const repository=join(temp,'source'),root=join(temp,'private'),sentinel=join(temp,'user');
  mkdirSync(root,{mode:0o700});
  writeFileSync(sentinel,'keep');
  git(temp,'init','--template=',repository);
  const commit=()=>git(repository,'-c','user.name=Local','-c','user.email=local@example.invalid','commit','-m','local');
  mkdirSync(join(repository,'src'));
  writeFileSync(join(repository,'src/a'),'base');
  writeFileSync(join(repository,'.gitignore'),'*.ignored\n');
  git(repository,'add','.');
  commit();
  writeFileSync(join(repository,'src/b'),'base');
  git(repository,'add','.');
  commit();
  const input={repository,root,baseCommit:git(repository,'rev-parse','HEAD'),writePaths:['src'],
    projectId:'project',instanceId:'instance',taskId:'task',attemptId:'attempt'};
  const create=(changes={},prior=[])=>createTaskWorkspace({...input,...changes},prior);
  return {repository,root,sentinel,input,create,commit};
}
const file=(w,name='src/a')=>join(w.directory,name);
test('ORCH-02 separate physical detached worktrees share only the pinned candidate',t=>{
  const {create,repository,input}=fixture(t),original=git(repository,'worktree','list','--porcelain');
  const a=create(),b=create({taskId:'other'});
  assert.notEqual(a.treeId,b.treeId);
  assert.notEqual(lstatSync(file(a)).ino,lstatSync(file(b)).ino);
  assert.notEqual(lstatSync(file(a)).ino,lstatSync(join(repository,'src/a')).ino);
  assert.equal(git(a.directory,'rev-parse','HEAD'),input.baseCommit);
  assert.equal(git(a.directory,'rev-parse','--abbrev-ref','HEAD'),'HEAD');
  assert.equal(git(a.directory,'remote'),'');
  assert.equal(git(repository,'worktree','list','--porcelain'),original);
  assert.equal(inspectTaskWorkspace(a).candidateDigest,inspectTaskWorkspace(b).candidateDigest);
  assert.throws(()=>create(),{code:'WORKSPACE_IO'});
  writeFileSync(file(a),'left');
  assert.equal(content(file(b)),'base');
  writeFileSync(file(b,'src/b'),'right');
  const first=inspectTaskWorkspace(a),second=inspectTaskWorkspace(b);
  assert.deepEqual(first.changes.map(c=>c.path),['src/a']);
  assert.deepEqual(prepareWorkspaceMerge(b,second.manifestDigest,[first]),second);
  cleanupTaskWorkspace(JSON.parse(JSON.stringify(a)),first.manifestDigest);
  assert.equal(existsSync(a.directory),false);
  assert.equal(content(file(b,'src/b')),'right');
  cleanupTaskWorkspace(b,second.manifestDigest);
  assert.equal(git(repository,'status','--porcelain'),'');
});
test('ORCH-03 merge fencing catches conflicting receipts, index, working files and base drift',t=>{
  const {create,repository,commit}=fixture(t),a=create(),b=create({taskId:'other'});
  writeFileSync(file(a),'left');
  writeFileSync(file(b),'right');
  const first=prepareWorkspaceMerge(a,inspectTaskWorkspace(a).manifestDigest);
  const second=inspectTaskWorkspace(b);
  const attempt=prior=>prepareWorkspaceMerge(b,second.manifestDigest,prior);
  const blocked=fn=>assert.throws(fn,{code:'WORKSPACE_CONFLICT'});
  blocked(()=>attempt([first]));
  blocked(()=>attempt([{...first,changes:[]}]));
  const source=join(repository,'src/a');
  writeFileSync(source,content(file(a)));
  blocked(()=>attempt());
  assert.equal(content(source),'left');
  git(repository,'add','src/a');
  writeFileSync(source,'base');
  blocked(()=>attempt());
  commit();
  blocked(()=>attempt());
  assert.throws(()=>create({taskId:'third'}),{code:'WORKSPACE_CONFLICT'});
});
test('ORCH-06 clean success, scoped changes and unknown files require independent ownership',t=>{
  const {create,sentinel}=fixture(t),clean=create();
  cleanupTaskWorkspace(clean);
  assert.equal(existsSync(clean.directory),false);
  const w=create({taskId:'dirty'});
  writeFileSync(file(w),'change');
  const receipt=inspectTaskWorkspace(w);
  assert.throws(()=>cleanupTaskWorkspace(w),{code:'WORKSPACE_RETAINED'});
  writeFileSync(file(w,'src/user.ignored'),'keep');
  assert.throws(()=>cleanupTaskWorkspace(w,receipt.manifestDigest),{code:'WORKSPACE_RETAINED'});
  assert.throws(()=>prepareWorkspaceMerge(w,receipt.manifestDigest),{code:'WORKSPACE_CONFLICT'});
  assert.equal(content(file(w,'src/user.ignored')),'keep');
  writeFileSync(file(w,'other.ignored'),'user');
  assert.throws(()=>inspectTaskWorkspace(w),{code:'WORKSPACE_SCOPE'});
  assert.throws(()=>cleanupTaskWorkspace(w,receipt.manifestDigest),{code:'WORKSPACE_SCOPE'});
  assert.equal(content(file(w,'other.ignored')),'user');
  assert.equal(content(sentinel),'keep');
});
test('paths, linked files, directories, pinned symlinks and Git metadata fail closed',t=>{
  const {create,sentinel,root,repository,commit}=fixture(t);
  for(const path of ['.','..','/abs','a/../b','a\\b','./src','src/.GIT/config','a//b','src/'])
    assert.throws(()=>create({writePaths:[path]}));
  const alias=join(root,'alias');
  symlinkSync(root,alias);
  assert.throws(()=>create({root:alias}));
  assert.throws(()=>create({baseCommit:'HEAD'}));
  const w=create({writePaths:['src/a']});
  for(const link of [symlinkSync,linkSync]){
    unlinkSync(file(w));
    link(sentinel,file(w));
    assert.throws(()=>inspectTaskWorkspace(w),{code:'UNSAFE_WORKSPACE'});
    assert.throws(()=>cleanupTaskWorkspace(w),{code:'UNSAFE_WORKSPACE'});
    assert.equal(content(sentinel),'keep');
  }
  const other=create({taskId:'second'});
  symlinkSync(root,file(other,'src/link'));
  assert.throws(()=>inspectTaskWorkspace(other),{code:'UNSAFE_WORKSPACE'});
  unlinkSync(file(other,'src/link'));
  writeFileSync(file(other,'.git'),'gitdir: '+join(repository,'.git')+'\n');
  assert.throws(()=>cleanupTaskWorkspace(other),{code:'UNSAFE_WORKSPACE'});
  symlinkSync(sentinel,join(repository,'src/link'));
  git(repository,'add','src/link');
  commit();
  assert.throws(()=>create({taskId:'third',baseCommit:git(repository,'rev-parse','HEAD')}),{code:'UNSAFE_WORKSPACE'});
});
test('unregistered and substituted trees are retained, including private metadata',t=>{
  const {create,root,sentinel}=fixture(t),w=create();
  for(const patch of [{taskId:'foreign'},{directory:root},{writePaths:['outside']}]){
    assert.throws(()=>cleanupTaskWorkspace({...w,...patch}),{code:'UNSAFE_WORKSPACE'});
  }
  const dir=join(root,w.treeId);
  writeFileSync(join(dir,'unowned'),'keep');
  assert.throws(()=>cleanupTaskWorkspace(w),{code:'UNSAFE_WORKSPACE'});
  assert.equal(content(join(dir,'unowned')),'keep');
  unlinkSync(join(dir,'registration.json'));
  assert.throws(()=>cleanupTaskWorkspace(w),{code:'WORKSPACE_IO'});
  assert.equal(content(file(w)),'base');
  assert.equal(content(sentinel),'keep');
});
test('file creation, deletion and executable mode are bound to the exact manifest',t=>{
  const {create}=fixture(t),w=create();
  mkdirSync(file(w,'src/sub'));
  writeFileSync(file(w,'src/sub/new'),'added');
  unlinkSync(file(w));
  chmodSync(file(w,'src/b'),0o755);
  const manifest=inspectTaskWorkspace(w);
  assert.deepEqual(manifest.changes.map(c=>c.path),['src/a','src/b','src/sub/new']);
  assert.equal(manifest.changes[0].after,null);
  assert.equal(manifest.changes[2].before,null);
  assert.equal(manifest.changes[1].after.mode,0o755);
  assert.deepEqual(prepareWorkspaceMerge(w,manifest.manifestDigest),manifest);
  cleanupTaskWorkspace(w,manifest.manifestDigest);
});
test('ORCH-06 an interrupted cleanup retains the task and sibling files for reconciliation',t=>{
  const {create,sentinel}=fixture(t),w=create();
  const locked=file(w,'src/locked');
  mkdirSync(locked);
  writeFileSync(join(locked,'file'),'task');
  chmodSync(locked,0o500);
  try{
    const accepted=inspectTaskWorkspace(w);
    assert.throws(()=>cleanupTaskWorkspace(w,accepted.manifestDigest),{code:'UNSAFE_WORKSPACE'});
    assert.equal(content(join(locked,'file')),'task');
    assert.equal(content(file(w,'src/b')),'base');
    assert.equal(content(sentinel),'keep');
    assert.deepEqual(inspectTaskWorkspace(w),accepted);
  }finally{chmodSync(locked,0o700);}
});

test('read-only design and review tasks refuse any file change',t=>{
  const {create}=fixture(t);
  const workspace=create({writePaths:[]});
  assert.deepEqual(inspectTaskWorkspace(workspace).changes,[]);
  writeFileSync(file(workspace),'unexpected edit');
  assert.throws(()=>inspectTaskWorkspace(workspace),{code:'WORKSPACE_SCOPE'});
});

function verified(workspace){
  const current=inspectTaskWorkspace(workspace);
  return {workspace,manifest:prepareWorkspaceMerge(workspace,current.manifestDigest)};
}
const task=(id,writePaths=[])=>({taskId:id,attemptId:'try-'+id,writePaths});

test('ORCH-02 parallel contributions compose exact binary bytes, modes and deletions for read-only verification',t=>{
  const {create,repository}=fixture(t);
  const dev=create(task('code',['src/a','src/new'])),testDesign=create(task('spec',['src/b']));
  const original=initialCandidateDigest(dev);
  const binary=Buffer.from([0,1,2,10,255,0]);
  writeFileSync(file(dev),binary);
  chmodSync(file(dev),0o755);
  mkdirSync(file(dev,'src/new/sub'),{recursive:true});
  writeFileSync(file(dev,'src/new/sub/c'),'nested');
  unlinkSync(file(testDesign,'src/b'));
  const a=verified(dev),b=verified(testDesign);
  assert.equal(a.manifest.inputCandidateDigest,original);
  assert.notEqual(a.manifest.candidateDigest,original);
  const review=create(task('review'),[a,b]),verify=create(task('verify'),[b,a]);
  const snapshot=inspectTaskWorkspace(review);
  assert.deepEqual(snapshot.changes,[]);
  assert.equal(snapshot.inputCandidateDigest,snapshot.candidateDigest);
  assert.equal(initialCandidateDigest(verify),snapshot.candidateDigest);
  assert.notEqual(snapshot.candidateDigest,a.manifest.candidateDigest);
  assert.notEqual(snapshot.candidateDigest,b.manifest.candidateDigest);
  assert.deepEqual(readFileSync(file(review)),binary);
  assert.notEqual(lstatSync(file(review)).ino,lstatSync(file(dev)).ino);
  assert.equal(lstatSync(file(review)).mode&0o777,0o755);
  assert.equal(content(file(review,'src/new/sub/c')),'nested');
  assert.equal(existsSync(file(review,'src/b')),false);
  assert.equal(git(repository,'status','--porcelain'),'');
  assert.equal(content(join(repository,'src/a')),'base');
  assert.equal(content(join(repository,'src/b')),'base');
  cleanupTaskWorkspace(review);
  assert.deepEqual(readFileSync(file(dev)),binary);
  writeFileSync(file(verify),'outside');
  assert.throws(()=>inspectTaskWorkspace(verify),{code:'WORKSPACE_SCOPE'});
});

test('ORCH-03 transitive inputs must be complete, bound to the same instance and independently rechecked',t=>{
  const {create,repository}=fixture(t);
  const first=create(task('first',['src/a']));
  writeFileSync(file(first),'first change');
  const a=verified(first);
  const second=create(task('second',['src']),[a]);
  assert.equal(initialCandidateDigest(second),a.manifest.candidateDigest);
  writeFileSync(file(second,'src/b'),'second change');
  const b=verified(second);
  assert.deepEqual(b.manifest.changes.map(c=>c.path),['src/b']);
  assert.deepEqual(b.manifest.parentManifestDigests,[a.manifest.manifestDigest]);
  const third=create(task('third'),[b,a]);
  assert.equal(initialCandidateDigest(third),b.manifest.candidateDigest);
  assert.equal(content(file(third)),'first change');
  assert.equal(content(file(third,'src/b')),'second change');
  assert.throws(()=>create(task('partial'),[b]),{code:'WORKSPACE_CONFLICT'});
  assert.throws(()=>create(task('duplicate'),[a,a]),{code:'WORKSPACE_CONFLICT'});
  assert.throws(()=>create({...task('wrong'),instanceId:'foreign'},[a]),{code:'WORKSPACE_CONFLICT'});
  assert.throws(()=>create(task('swapped'),[{...a,manifest:b.manifest}]),{code:'WORKSPACE_CONFLICT'});
  for(const field of ['candidateDigest','inputCandidateDigest','manifestDigest']){
    const changed=structuredClone(a);
    changed.manifest[field]='sha256:'+'f'.repeat(64);
    assert.throws(()=>create(task('forged'),[changed]),{code:'WORKSPACE_CONFLICT'});
  }
  const thirdReceipt=inspectTaskWorkspace(third);
  writeFileSync(join(repository,'src/a'),'local edit');
  assert.throws(()=>prepareWorkspaceMerge(third,thirdReceipt.manifestDigest,[a.manifest,b.manifest]),{code:'WORKSPACE_CONFLICT'});
  writeFileSync(join(repository,'src/a'),'base');
  writeFileSync(file(first),'stale');
  assert.throws(()=>prepareWorkspaceMerge(third,thirdReceipt.manifestDigest,[a.manifest,b.manifest]),{code:'WORKSPACE_CONFLICT'});
  assert.throws(()=>create(task('drift'),[a,b]),{code:'WORKSPACE_CONFLICT'});
  assert.equal(content(file(third)),'first change');
  assert.equal(git(repository,'status','--porcelain'),'');
});
test('ORCH-03 reject overlapping parallel and serial changes and links introduced after review',t=>{
  const {create,sentinel,repository}=fixture(t);
  const left=create(task('left',['src'])),right=create(task('right',['src']));
  writeFileSync(file(left),'left');
  writeFileSync(file(right),'right');
  const a=verified(left),b=verified(right);
  assert.throws(()=>create(task('conflict'),[a,b]),{code:'WORKSPACE_CONFLICT'});
  const serial=create(task('serial',['src']),[a]);
  writeFileSync(file(serial),'second');
  assert.throws(()=>inspectTaskWorkspace(serial),{code:'WORKSPACE_CONFLICT'});
  unlinkSync(file(left));
  symlinkSync(sentinel,file(left));
  assert.throws(()=>create(task('link'),[a]),{code:'UNSAFE_WORKSPACE'});
  assert.equal(content(sentinel),'keep');
  assert.equal(content(join(repository,'src/a')),'base');
});

test('integrated candidate binds real committed bytes, index and executable bits, never a supplied HEAD',t=>{
  const {create,repository,commit,input,sentinel}=fixture(t);
  const w=create();
  assert.equal(verifyIntegratedCandidate(repository,initialCandidateDigest(w)),input.baseCommit);
  writeFileSync(file(w),'approved');
  chmodSync(file(w),0o755);
  const approved=verified(w).manifest.candidateDigest;
  assert.throws(()=>verifyIntegratedCandidate(repository,approved),{code:'WORKSPACE_CONFLICT'});
  const target=join(repository,'src/a');
  writeFileSync(target,'approved');
  chmodSync(target,0o755);
  git(repository,'add','src/a');
  assert.throws(()=>verifyIntegratedCandidate(repository,approved),{code:'WORKSPACE_CONFLICT'});
  commit();
  const integrated=git(repository,'rev-parse','HEAD');
  assert.notEqual(integrated,input.baseCommit);
  assert.equal(verifyIntegratedCandidate(repository,approved),integrated);
  chmodSync(target,0o644);
  assert.throws(()=>verifyIntegratedCandidate(repository,approved));
  chmodSync(target,0o755);
  git(repository,'update-index','--assume-unchanged','src/a');
  writeFileSync(target,'hidden change');
  assert.throws(()=>verifyIntegratedCandidate(repository,approved));
  writeFileSync(target,'approved');
  writeFileSync(join(repository,'untracked.ignored'),'user');
  assert.throws(()=>verifyIntegratedCandidate(repository,approved));
  unlinkSync(join(repository,'untracked.ignored'));
  unlinkSync(target);
  symlinkSync(sentinel,target);
  assert.throws(()=>verifyIntegratedCandidate(repository,approved),{code:'UNSAFE_WORKSPACE'});
  assert.equal(content(sentinel),'keep');
});
test('integrated candidate rejects unsupported gitlinks and oversized physical files',t=>{
  const {create,repository,commit,input}=fixture(t),digest=initialCandidateDigest(create());
  const oversized=join(repository,'huge');
  writeFileSync(oversized,'');
  truncateSync(oversized,64*1024*1024+1);
  assert.throws(()=>verifyIntegratedCandidate(repository,digest),{code:'UNSAFE_WORKSPACE'});
  unlinkSync(oversized);
  git(repository,'update-index','--add','--cacheinfo','160000,'+input.baseCommit+',submodule');
  commit();
  assert.throws(()=>verifyIntegratedCandidate(repository,digest),{code:'UNSAFE_WORKSPACE'});
});

test('REC-06 Git handback uses scoped inputs, both sides of renames and no uncommitted changes',t=>{
  const {repository,input,commit}=fixture(t);
  const tasks=[{id:'design',paths:['SRC/a']},{id:'build',paths:['src/c']},
    {id:'b',paths:['src/b']},{id:'all',paths:['src']}].map(({id,paths})=>({pin:{id},paths}));
  const inspect=()=>inspectRepository(repository,input.baseCommit,tasks);
  assert.deepEqual(inspect().affectedTaskIds,[]);
  git(repository,'mv','src/a','src/c');
  assert.throws(inspect,{code:'UNPINNED_EDITS'});
  commit();
  const impact=inspect();
  assert.deepEqual(impact.affectedTaskIds,['design','build','all']);
  assert.match(impact.impactDigest,/^sha256:[0-9a-f]{64}$/);
  assert.deepEqual(inspect(),impact);
  assert.deepEqual(inspectRepository(repository,input.baseCommit,[tasks[2]]).affectedTaskIds,[]);
  assert.throws(()=>inspectRepository(repository,'1'.repeat(40),tasks));
});
test('OpenCode keeps Git metadata outside the checkout and verifies the same candidate as Host',t=>{
  const {input,create,repository}=fixture(t);
  const worker=createTaskWorkspace(input,[],'opencode'),host=create({taskId:'review'});
  const base=join(input.root,worker.treeId),store=join(base,'store.git');
  assert.equal(existsSync(file(worker,'.git')),false);
  assert.equal(git(store,'rev-parse','HEAD'),input.baseCommit);
  assert.equal(git(store,'rev-parse','--abbrev-ref','HEAD'),'HEAD');
  assert.equal(git(store,'remote'),'');
  assert.equal(initialCandidateDigest(worker),initialCandidateDigest(host));
  writeFileSync(file(worker),'worker');
  const manifest=inspectTaskWorkspace(worker);
  assert.deepEqual(manifest.changes.map(c=>c.path),['src/a']);
  const child=create({taskId:'child',attemptId:'child-attempt',writePaths:[]},[{workspace:worker,manifest}]);
  assert.equal(content(file(child)),'worker');
  assert.equal(initialCandidateDigest(child),manifest.candidateDigest);
  assert.equal(content(join(repository,'src/a')),'base');
  cleanupTaskWorkspace(child);
  cleanupTaskWorkspace(worker,manifest.manifestDigest);
  assert.equal(existsSync(base),false);
  const other=createTaskWorkspace({...input,taskId:'other'},[],'opencode');
  writeFileSync(file(other,'.git'),'gitdir: ../store.git');
  assert.throws(()=>inspectTaskWorkspace(other),{code:'UNSAFE_WORKSPACE'});
  assert.throws(()=>cleanupTaskWorkspace(other));
  assert.equal(existsSync(file(other,'.git')),true);
});
