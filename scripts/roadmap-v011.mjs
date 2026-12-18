import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {lstatSync, readFileSync, realpathSync} from 'node:fs';
import {isAbsolute, resolve} from 'node:path';

const pin = '660c0dc27601fc5bc834094f8bed1a0df75c6e9aaf6caba1cb17f94fe73727ec';
const hash = raw => createHash('sha256').update(raw).digest('hex');
const result = (status,reason) => ({status,reasons:[reason],productAcceptance:'NOT_EVALUATED',releaseAuthorized:false});

// A string such as "M12" must never confer M1 through substring matching.
export function coversMilestone(grants,key,packets) {
  return Array.isArray(grants) && grants.length > 0 &&
    grants.length === new Set(grants).size &&
    grants.every(id=>typeof id==='string' && Object.hasOwn(packets,id)) &&
    grants.includes(key);
}

// Admission of a change to the authentication contract. Runtime still validates
// the actual credential before each dispatch and when resuming an operation.
export function validateModelAccess(policy) {
  assert.equal(policy.revision,'R2-api-key');
  assert.equal(policy.executor,'opencode');
  assert.equal(policy.hostRole,'expert');
  assert.equal(policy.hostIndependent,true);
  assert.deepEqual(policy.modelAuthentication,['apiKey']);
  assert.equal(policy.credentialSource,'scopedReference');
  assert.equal(policy.ambientCredentials,false);
  assert.equal(policy.authenticationFallback,false);
  assert.equal(policy.requiredDistinctModels,2);
}

export function evaluateV011(root,request) {
  try {
    const base = realpathSync(root);
    const read = name => {
      const p = resolve(base,name);
      assert(!isAbsolute(name) && p === base+'/'+name && realpathSync(p) === p && lstatSync(p).isFile(),'Unsafe contract path');
      return readFileSync(p);
    };
    const targetBytes=read('governance/target-v011.json');
    assert.equal(hash(targetBytes),pin,'R2 Target digest changed');
    const target=JSON.parse(targetBytes);
    for (const [file,digest] of Object.entries(target.pins)) assert.equal(hash(read(file)),digest,'Contract drift in '+file);
    const roadmap=JSON.parse(read('governance/roadmap-v011.json'));
    validateModelAccess(roadmap);
    const engineering=JSON.parse(read('governance/release/roadmap-v011.json'));
    assert.equal(roadmap.amendmentDigest,engineering.amendmentSha256);
    assert.deepEqual(roadmap.modelAuthentication,engineering.modelAuthentication);
    assert.equal(target.amendmentDigest,roadmap.amendmentDigest);
    const {cases}=JSON.parse(read('governance/acceptance-v011.json'));
    assert.equal(target.roadmapDigest,target.pins['governance/roadmap-v011.json']);
    assert.equal(target.releaseAuthorized,false);
    assert.equal(target.targetVersion,'0.11.0');
    assert.deepEqual(Object.keys(roadmap.milestones),Object.keys(target.workPackets));
    assert.equal(cases.length,88);
    assert.equal(cases.filter(c=>c.phase==='pre').length,87);
    assert.deepEqual(cases.filter(c=>c.phase==='post').map(c=>c.id),['DEL-04']);
    const ids = new Set(cases.map(c=>c.id));
    assert.equal(ids.size,88);
    assert.deepEqual(new Set(Object.values(target.workPackets).flatMap(m=>m.acceptance)),ids);
    const git=(...args)=>execFileSync('git',args,{cwd:base,encoding:'utf8',stdio:['ignore','pipe','pipe']});
    git('merge-base','--is-ancestor',target.sourceBaseline,'HEAD');
    const allowed=new Set([...target.engineering,...target.governance,...Object.values(target.workPackets).flatMap(m=>m.paths)]);
    const diffs=[git('diff','--name-only','-z','--no-renames',target.sourceBaseline,'--'),git('ls-files','-z','--others','--exclude-standard')];
    for(const name of diffs.flatMap(s=>s.split('\0')).filter(Boolean)){
      if(!allowed.has(name))return result('BOUNDARY_CHANGE','Change outside R2 scope: '+name);
      read(name);
    }
    if(request.mode==='check')return result('VALID','R2 API key amendment, scope and 87 + 1 inventory verified.');
    if(request.mode==='release')return result('BLOCKED','Use the Python candidate preflight with live R12, CI, qualified evidence and an independent release decision.');
    const key=/^runtime-v0\.11\/(M(?:1[0-2]|[1-9])): \S.+$/.exec(request.intent??'')?.[1];
    if(!key || request.mode!=='gate')return result('UNKNOWN','Expected runtime-v0.11/Mn: specific work');
    if(!request.authorization || !request.files?.length)return result('BLOCKED','Provide an owner-only implementation binding and exact files.');
    const authPath=request.authorization;
    const s=lstatSync(authPath);
    assert(isAbsolute(authPath)&&realpathSync(authPath)===authPath&&s.isFile()&&s.nlink===1&&s.uid===process.getuid()&&!(s.mode&0o077)&&s.size<32768,'Unsafe approval file');
    const a=JSON.parse(readFileSync(authPath,'utf8'));
    assert.equal(a.schema,'runtime-v011-implementation-authorization/v1');
    assert.equal(a.targetId,target.id);
    assert.equal(a.decision,'IMPLEMENT');
    assert.equal(a.targetDigest,pin);
    assert.equal(a.reviewDigest,roadmap.reviewDigest);
    assert.equal(hash(readFileSync(a.reviewRef)),a.reviewDigest);
    assert.equal(a.amendmentDigest,roadmap.amendmentDigest);
    assert.equal(hash(readFileSync(a.amendmentRef)),a.amendmentDigest);
    assert.equal(a.releaseAuthorized,false);
    assert.equal(a.extraSpendAuthorized,false);
    if (!coversMilestone(a.milestones,key,target.workPackets))
      return result('BLOCKED','Missing or invalid milestone grant.');
    if(request.files.some(file=>!target.workPackets[key].paths.includes(file))) return result('BOUNDARY_CHANGE','File outside '+key);
    return result('ALIGNED','R2 '+key+' exact change set only. Sandbox readiness remains independently required.');
  } catch (e) { return result('DEVIATION',e.code==='ERR_ASSERTION'? e.message.split('\n')[0]:'Invalid governance input or baseline'); }
}

export function mainV011(root,argv){
  const req={files:[]};
  let valid=true;
  for(let i=0;i<argv.length;i++){
    const arg=argv[i];
    if(arg==='--json')continue;
    if(['--check','--gate','--release'].includes(arg)&&!req.mode)req.mode=arg.slice(2);
    else if(arg==='--version'&&argv[i+1]==='0.11.0')i++;
    else if(['--intent','--file','--authorization'].includes(arg)&&argv[i+1]&&!argv[i+1].startsWith('--')){
      const val=argv[++i];
      if(arg==='--file')req.files.push(val);
      else if(Object.hasOwn(req,arg.slice(2)))valid=false;
      else req[arg.slice(2)]=val;
    }else valid=false;
  }
  const out=valid?evaluateV011(root,req):result('UNKNOWN','Invalid arguments');
  process.stdout.write(JSON.stringify(out)+'\n');
  process.exitCode=['ALIGNED','VALID'].includes(out.status)?0:1;
}
