import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {lstatSync, readFileSync, realpathSync} from 'node:fs';
import {isAbsolute, resolve} from 'node:path';

const pin = '85efb73c5b962f18ae9404b95fbd323ccad87419a6342d1af112f598db6fe3be';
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
  assert.equal(policy.revision,'R3');
  assert(!Object.hasOwn(policy,'executor'));
  assert.deepEqual(policy.executionRoutes,['host-subagent','opencode']);
  assert.equal(policy.runtimeLauncher,'opencode');
  assert.equal(policy.hostRole,'expert-and-delegator');
  assert.equal(policy.hostCredentialImport,false);
  assert.equal(policy.automaticRouteChange,false);
  assert.equal(policy.routeSelection,'per-role');
  assert.equal(policy.profileReuse,true);
  assert.equal(policy.sharedAgent,'serial-isolated-only');
  assert.equal(policy.selfApproval,false);
  assert.equal(policy.modelDiversityScope,'release-qualification');
  assert.equal(policy.desktopSimulation,'development-only');
  assert.equal(policy.unresolvedEffect,'reconcile-before-dispatch');
  assert.equal(policy.monitorWrites,false);
  assert.deepEqual(policy.requiredSubscenarios,['HOST-08','HOST-03','ORCH-01','ORCH-04','REC-01','AUTH-07','BUD-01','DASH-02']);
  assert.equal(policy.hostIndependent,true);
  assert.deepEqual(policy.modelAuthentication,['apiKey']);
  assert.equal(policy.credentialSource,'scopedReference');
  assert.equal(policy.ambientCredentials,false);
  assert.equal(policy.authenticationFallback,false);
  assert.equal(policy.requiredDistinctModels,2);
}

// The amended Target covers one atomic pair of literal-only test updates.
export function validateVersionScope(target,roadmap,read) {
  const scope=roadmap.versionScope;
  assert.equal(target.versionScopeDigest,scope.reviewSha256);
  const files=['test/regression/cli.test.mjs','test/regression/reference.test.mjs'];
  assert.deepEqual(Object.keys(scope.files),files);
  for(const file of files) {
    const owners=Object.keys(target.workPackets).filter(key=>target.workPackets[key].paths.includes(file));
    assert.deepEqual(owners,['M12']);
  }
  const states=files.map(file=>hash(read(file)));
  assert(['before','after'].some(state=>files.every((file,i)=>states[i]===scope.files[file][state])),
    'M12 requires the reviewed pair of exact version assertions');
}

// Never fall back to the full M12 packet for a pipeline amendment request.
export function implementationPaths(target,roadmap,key,intent) {
  if (/ADAPTER[\W_]*ONLY/i.test(intent.normalize('NFKC')))
    return key==='M12' && /^runtime-v0\.11\/M12: ADAPTER-ONLY \S/.test(intent) ? roadmap.adapterOnlyScope.paths : [];
  if (/INTEGRATION-AE/i.test(intent.normalize('NFKC')))
    return key==='M12' && /^runtime-v0\.11\/M12: INTEGRATION-AE /.test(intent) ? roadmap.integrationScope.paths : [];
  if (/^runtime-v0\.11\/M12: MATRIX-01 /.test(intent))
    return roadmap.matrixScope.paths;
  if (/PIPE-01/i.test(intent.normalize('NFKC')))
    return key==='M12' ? roadmap.pipelineScope.paths : [];
  return target.workPackets[key].paths;
}

export function checkPipelineScope(target,roadmap,engineering,acceptance) {
  const scenarios=Array.from({length:18},(_,i)=>'EQ-'+String(i+1).padStart(2,'0'));
  const projects=['relay','parcel','catalog','rules'];
  const replacement=roadmap.adapterOnlyScope;
  assert.equal(replacement.priorTarget,'80623c9d8b87848ea471e668c3078fa87194b797108f30992965d34f5190163d');
  assert.equal(replacement.scopeSha256,'6e1953ebaddf8b38814459c954b813428c0f123a611e2087185376bff246c078');
  assert.equal(replacement.reviewSha256,'361bc3ba46ab1f3c57da2ccacb7060c3c7f157548c448e456dcf6f01bd4741bd');
  assert.equal(replacement.decisionSha256,target.adapterOnlyDecisionDigest);
  assert.equal(new Set(replacement.paths).size,29);
  assert.equal(replacement.paths.length,29);
  assert(replacement.paths.every(path=>target.governance.includes(path)||target.engineering.includes(path)));
  for(const contract of [roadmap,engineering,acceptance]){
    assert.equal(contract.adapterOnlyDecisionSha256,replacement.decisionSha256);
    assert.deepEqual(contract.adapterOnlyPolicy,{origin:'runtime-generated-only',compatible:projects.slice(0,2),
      new:projects.slice(2),externalInputs:false,production:false,projectAcceptance:'separate-after-release',
      historicalReceipts:'audit-only'});
  }
  for(const contract of [roadmap,engineering,acceptance])assert.deepEqual(contract.projectMatrix,projects);
  assert.equal(acceptance.crossProjectIsolation,true);
  assert.equal(engineering.matrixReviewSha256,target.matrixReviewDigest);
  assert.equal(roadmap.matrixScope.reviewSha256,target.matrixReviewDigest);
  assert.deepEqual(roadmap.pipelineScenarios,scenarios);
  assert.deepEqual(engineering.pipelineScenarios,scenarios);
  assert.deepEqual(acceptance.pipelineScenarios,scenarios);
  assert.equal(roadmap.pre,88);
  assert.equal(engineering.qualification.pre,88);
  assert.equal(target.pipelineReviewDigest,roadmap.pipelineScope.reviewSha256);
  assert.equal(engineering.pipelineReviewSha256,target.pipelineReviewDigest);
  assert.deepEqual(acceptance.cases.filter(c=>c.id==='PIPE-01').map(c=>c.phase),['pre']);
  assert.deepEqual(Object.keys(target.workPackets).filter(k=>target.workPackets[k].acceptance.includes('PIPE-01')),['M12']);
  const allowed=new Set([...target.engineering,...target.governance,...target.workPackets.M12.paths]);
  const grant=roadmap.integrationScope;
  const binding='src/adapters/bindings.ts';
  assert.deepEqual(grant.answers,{A:'Y',B:'Y',C:'Y',D:'Y',E:'Y'});
  assert.equal(grant.decisionSha256,target.integrationDecisionDigest);
  assert.equal(grant.references.paths,roadmap.matrixScope.scopeSha256);
  assert.equal(grant.priorTarget,'36d94fe71ce359e15f2d4de33b18b176531df48b9b47148ef4670d67b9971a15');
  for(const contract of [roadmap,engineering,acceptance]){
    assert.equal(contract.integrationDecisionSha256,grant.decisionSha256);
    assert.deepEqual(contract.integrationPolicy,roadmap.integrationPolicy);
  }
  const extra=[binding,'src/server/dashboard.ts','src/orchestration/monitor.ts',
    'test/regression/runtime-v011-m9.test.mjs','test/regression/runtime-v011-m12.test.mjs',
    ...['Monitor.tsx','types.ts','model.ts','api.ts','styles.css'].map(f=>'dashboard/src/'+f)];
  assert.deepEqual(grant.paths,[...new Set([...roadmap.matrixScope.paths,...extra])]);
  assert(grant.paths.every(p=>allowed.has(p)||target.workPackets.M9.paths.includes(p)));
  assert(allowed.has(binding));
  assert(!roadmap.matrixScope.paths.includes(binding));
  assert(roadmap.pipelineScope.paths.every(p=>p!==binding&&allowed.has(p)));
  assert(roadmap.matrixScope.paths.every(p=>allowed.has(p)));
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
    assert.equal(hash(targetBytes),pin,'R3 Target digest changed');
    const target=JSON.parse(targetBytes);
    for (const [file,digest] of Object.entries(target.pins)) assert.equal(hash(read(file)),digest,'Contract drift in '+file);
    const roadmap=JSON.parse(read('governance/roadmap-v011.json'));
    validateModelAccess(roadmap);
    validateVersionScope(target,roadmap,read);
    const engineering=JSON.parse(read('governance/release/roadmap-v011.json'));
    assert.equal(roadmap.amendmentDigest,engineering.amendmentSha256);
    assert.deepEqual(roadmap.modelAuthentication,engineering.modelAuthentication);
    assert.deepEqual(roadmap.executionRoutes,engineering.executionRoutes);
    assert.deepEqual(roadmap.requiredSubscenarios,engineering.requiredSubscenarios);
    assert.equal(roadmap.delegationReviewDigest,engineering.delegationReviewSha256);
    assert.equal(target.delegationReviewDigest,roadmap.delegationReviewDigest);
    assert.equal(target.amendmentDigest,roadmap.amendmentDigest);
    const acceptance=JSON.parse(read('governance/acceptance-v011.json'));
    checkPipelineScope(target,roadmap,engineering,acceptance);
    const {cases,subscenarios}=acceptance;
    assert.equal(acceptance.revision,roadmap.revision);
    assert.deepEqual(acceptance.executionRoutes,roadmap.executionRoutes);
    assert.deepEqual(acceptance.requiredSubscenarios,roadmap.requiredSubscenarios);
    assert.deepEqual(subscenarios.map(s=>s.parent),roadmap.requiredSubscenarios);
    assert.deepEqual(subscenarios.map(s=>s.paired),
      ['EXEC-01','LLM-02','ORCH-02','HUM-05','REC-05','AUTH-08','BUD-02','DASH-04']);
    const pre=new Set(cases.filter(c=>c.phase==='pre').map(c=>c.id));
    for (const sub of subscenarios) {
      assert(sub.id==='R3-'+sub.parent && sub.phase==='pre' && pre.has(sub.parent) && pre.has(sub.paired));
      assert(typeof sub.observe==='string' && sub.observe.trim());
    }
    assert.equal(target.roadmapDigest,target.pins['governance/roadmap-v011.json']);
    assert.equal(target.releaseAuthorized,false);
    assert.equal(target.targetVersion,'0.11.0');
    assert.deepEqual(Object.keys(roadmap.milestones),Object.keys(target.workPackets));
    assert.equal(cases.length,89);
    assert.equal(cases.filter(c=>c.phase==='pre').length,88);
    assert.deepEqual(cases.filter(c=>c.phase==='post').map(c=>c.id),['DEL-04']);
    const ids = new Set(cases.map(c=>c.id));
    assert.equal(ids.size,89);
    assert.deepEqual(new Set(Object.values(target.workPackets).flatMap(m=>m.acceptance)),ids);
    const git=(...args)=>execFileSync('git',args,{cwd:base,encoding:'utf8',stdio:['ignore','pipe','pipe']});
    git('merge-base','--is-ancestor',target.sourceBaseline,'HEAD');
    const allowed=new Set([...target.engineering,...target.governance,...Object.values(target.workPackets).flatMap(m=>m.paths)]);
    const diffs=[git('diff','--name-only','-z','--no-renames',target.sourceBaseline,'--'),git('ls-files','-z','--others','--exclude-standard')];
    for(const name of diffs.flatMap(s=>s.split('\0')).filter(Boolean)){
      if(!allowed.has(name))return result('BOUNDARY_CHANGE','Change outside R3 scope: '+name);
      read(name);
    }
    if(request.mode==='check')return result('VALID','R3 routes, eight R3 scenarios, 18 PIPE-01 scenarios and 88 + 1 inventory verified.');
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
    assert.equal(a.delegationReviewDigest,roadmap.delegationReviewDigest);
    assert.equal(hash(readFileSync(a.delegationReviewRef)),a.delegationReviewDigest);
    assert.equal(a.delegationDecision,'Y');
    assert.equal(a.versionScopeDecision,'Y');
    assert.equal(a.previousTargetDigest,roadmap.versionScope.priorTarget);
    assert.equal(a.versionScopeDigest,target.versionScopeDigest);
    assert.equal(hash(readFileSync(a.versionScopeRef)),a.versionScopeDigest);
    assert.equal(hash(readFileSync(a.versionPatchRef)),roadmap.versionScope.patchSha256);
    assert.equal(a.releaseAuthorized,false);
    assert.equal(a.extraSpendAuthorized,false);
    const current=roadmap.adapterOnlyScope;
    const authorization=readFileSync(a.adapterOnlyDecisionRef);
    assert.equal(hash(authorization),current.decisionSha256);
    const change=JSON.parse(authorization);
    assert.equal(change.answer,'Y');
    assert.equal(change.subject,'runtime-v0.11/M12: ADAPTER-ONLY');
    assert.equal(change.production,false);
    assert.equal(change.priorTarget,current.priorTarget);
    assert.equal(a.adapterOnlyPriorTarget,current.priorTarget);
    assert.equal(change.reviewSha256,current.reviewSha256);
    assert.equal(hash(readFileSync(a.adapterOnlyReviewRef)),current.reviewSha256);
    const scopeBytes=readFileSync(a.adapterOnlyScopeRef);
    assert.equal(hash(scopeBytes),current.scopeSha256);
    assert.equal(change.scopeSha256,current.scopeSha256);
    const approved=JSON.parse(scopeBytes);
    assert.equal(approved.commit,current.source);
    assert.equal(approved.priorTarget,current.priorTarget);
    assert.equal(approved.productChanges,false);
    for(const record of [approved,change]){
      assert.equal(record.releaseAuthorized,false);
      assert.equal(record.otherRepositoryAccess,false);
    }
    assert.deepEqual([...Object.keys(approved.existing),...approved.new],current.paths);
    git('merge-base','--is-ancestor',current.source,'HEAD');
    const scope=roadmap.pipelineScope;
    assert.equal(a.pipelineDecision,'Y');
    assert.equal(hash(readFileSync(a.pipelineDecisionRef)),scope.decisionSha256);
    assert.equal(a.pipelinePriorTarget,scope.priorTarget);
    assert.equal(hash(readFileSync(a.pipelineReviewRef)),scope.reviewSha256);
    assert.equal(hash(readFileSync(a.pipelineCaseRef)),scope.caseSha256);
    assert.equal(hash(readFileSync(a.pipelineScopeRef)),scope.scopeSha256);
    assert.deepEqual(JSON.parse(readFileSync(a.pipelineScopeRef)).paths,scope.paths);
    const matrix=roadmap.matrixScope;
    assert.equal(a.matrixDecision,'Y');
    assert.equal(a.matrixPriorTarget,matrix.priorTarget);
    assert.equal(hash(readFileSync(a.matrixDecisionRef)),matrix.decisionSha256);
    assert.equal(hash(readFileSync(a.matrixReviewRef)),matrix.reviewSha256);
    assert.equal(hash(readFileSync(a.matrixScopeRef)),matrix.scopeSha256);
    // The superseded private project baseline is never opened by this gate.
    const coverage=JSON.parse(readFileSync(a.matrixScopeRef));
    assert.deepEqual(coverage.runtime,matrix.paths);
    assert.equal(matrix.baselineSha256,'285016c7ea876da72efabad190de3c0ac5c6ae2465090c34a896bd9f50397996');
    assert.equal(coverage.otherRepositoryWrites,false);
    const integration=roadmap.integrationScope;
    assert.equal(a.integrationPriorTarget,integration.priorTarget);
    const decisionBytes=readFileSync(a.integrationDecisionRef);
    assert.equal(hash(decisionBytes),integration.decisionSha256);
    const decision=JSON.parse(decisionBytes);
    assert.equal(decision.source,integration.source);
    assert.equal(decision.priorTarget,integration.priorTarget);
    assert.deepEqual(decision.answers,integration.answers);
    assert.deepEqual(decision.references,integration.references);
    for(const [name,digest] of Object.entries(integration.references))
      assert.equal(hash(readFileSync(a.integrationReviewRefs[name])),digest);
    for(const flag of ['extraSpendAuthorized','releaseAuthorized','productionOnboarding','otherRepositoryWrites'])
      assert.equal(decision[flag],false);
    git('merge-base','--is-ancestor',integration.source,'HEAD');
    if (!coversMilestone(a.milestones,key,target.workPackets))
      return result('BLOCKED','Missing or invalid milestone grant.');
    const files=implementationPaths(target,roadmap,key,request.intent);
    if(!files.length || request.files.some(file=>!files.includes(file))) return result('BOUNDARY_CHANGE','File outside '+key);
    return result('ALIGNED','R3 '+key+' exact change set only. Sandbox readiness remains independently required.');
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
