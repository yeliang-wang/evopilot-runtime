import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,readFileSync,writeFileSync,copyFileSync,rmSync,mkdirSync} from 'node:fs';
import {resolve,dirname,join} from 'node:path';
import {tmpdir} from 'node:os';
import {evaluateV011,coversMilestone,validateModelAccess,validateVersionScope} from '../../scripts/roadmap-v011.mjs';

const root = resolve(import.meta.dirname,'../..');
const scope = {mode:'gate',intent:'runtime-v0.11/M2: bounded runner',files:['src/orchestration/executor.ts']};
test('R3 preserves 88 original main cases and requires SELF-01 before DEL-04',()=>assert.equal(evaluateV011(root,{mode:'check'}).status,'VALID'));
test('a plan does not authorize an implementation file',()=>assert.equal(evaluateV011(root,scope).status,'BLOCKED'));
test('old grants cannot select an unrecognized work packet',()=>assert.equal(evaluateV011(root,{...scope,intent:'runtime-v0.11/M13: new executor'}).status,'UNKNOWN'));
test('roadmap check cannot authorize promotion',()=>{
  const r=evaluateV011(root,{mode:'release'});
  assert.equal(r.status,'BLOCKED');
  assert.equal(r.releaseAuthorized,false);
});
for (const file of ['governance/acceptance-v011.json','governance/target-v011.json','governance/roadmap-v011.json',
                    'docs/architecture/runtime-v011-project-pipeline.md','docs/zh-CN/runtime-v011-project-pipeline.md',
                    'governance/release/target-v011.json']){
  test('reject changed '+file,t=>{
    const dir=mkdtempSync(join(tmpdir(),'v011-check-'));
    t.after(()=>rmSync(dir,{recursive:true,force:true}));
    const target='governance/target-v011.json';
    const paths=[target,...Object.keys(JSON.parse(readFileSync(join(root,target))).pins)];
    for(const p of paths){
      mkdirSync(dirname(join(dir,p)),{recursive:true});
      copyFileSync(join(root,p),join(dir,p));
    }
    writeFileSync(join(dir,file),'{}');
    const r=evaluateV011(dir,{mode:'check'});
    assert.equal(r.status,'DEVIATION');
    assert.match(r.reasons[0],/digest changed|Contract drift/);
  });
}

test('M12 cannot authorize M1 through substring matching or a malformed list',()=>{
  const packets=JSON.parse(readFileSync(join(root,'governance/target-v011.json'))).workPackets;
  for(const grants of ['M12',['M12'],null,[],{},['M1','M1'],['M1','M13'],['M1',1],['M1','constructor']]){
    assert.equal(coversMilestone(grants,'M1',packets),false);
  }
  assert.equal(coversMilestone(['M12'],'M12',packets),true);
  assert.equal(coversMilestone(['M12','M1'],'M1',packets),true);
});

test('OpenCode accepts only the bound API key route and only the host can delegate to a subagent',()=>{
  const policy=JSON.parse(readFileSync(join(root,'governance/roadmap-v011.json')));
  validateModelAccess(policy);
  for (const change of [
    {modelAuthentication:[]},{modelAuthentication:['oauth']},{modelAuthentication:['subscription']},
    {modelAuthentication:['apiKey','anonymous']},{modelAuthentication:['apiKey','apiKey']},
    {credentialSource:'host'},{ambientCredentials:true},{authenticationFallback:true},
    {hostCredentialImport:true},{executionRoutes:['opencode']},{executionRoutes:['host-subagent']},
    {runtimeLauncher:'codex'},{automaticRouteChange:true},{routeSelection:'automatic'},
    {sharedAgent:'unrestricted'},{selfApproval:true},{monitorWrites:true},{profileReuse:false},
    {desktopSimulation:'release'},{modelDiversityScope:'per-run'},{unresolvedEffect:'retry'},
    {requiredSubscenarios:[]},{hostIndependent:false},{hostRole:'executor'},{executor:'codex'},{requiredDistinctModels:1},
  ]) assert.throws(()=>validateModelAccess({...policy,...change}));
});

test('M12 allows only the paired version correction and leaves test behavior intact',()=>{
  const target=JSON.parse(readFileSync(join(root,'governance/target-v011.json')));
  const roadmap=JSON.parse(readFileSync(join(root,'governance/roadmap-v011.json')));
  const files=Object.keys(roadmap.versionScope.files);
  const before=file=>readFileSync(join(root,file),'utf8').replaceAll("'0.11.0'","'0.10.0'");
  const after=file=>before(file).replaceAll("'0.10.0'","'0.11.0'");
  for(const file of files) assert.equal(before(file).split("'0.10.0'").length-1,2);
  for(const version of [before,after])validateVersionScope(target,roadmap,version);
  for(const bad of [f=>f===files[0]?before(f):after(f), f=>after(f).replace('assert.equal','assert.notEqual')])
    assert.throws(()=>validateVersionScope(target,roadmap,bad),/reviewed pair/);
  const other=structuredClone(target);
  other.workPackets.M1.paths.push(files[0]);
  assert.throws(()=>validateVersionScope(other,roadmap,after));
});

test('PIPE-01 adds one mandatory case and retains 18 ordered checks without expansion',async()=>{
  const {checkPipelineScope}=await import('../../scripts/roadmap-v011.mjs');
  const load=file=>JSON.parse(readFileSync(join(root,'governance',file+'-v011.json')));
  const input=[load('target'),load('roadmap'),load('release/roadmap'),load('acceptance')];
  checkPipelineScope(...input);
  for(const mutate of [
    x=>x[3].pipelineScenarios.pop(),
    x=>x[1].projectMatrix.push('evopilot'),
    x=>x[2].projectMatrix.pop(),
    x=>x[3].crossProjectIsolation=false,
    x=>x[2].pipelineScenarios.fill('EQ-01'),
    x=>x[1].pipelineScope.paths.push('src/adapters/bindings.ts'),
    x=>x[2].qualification.pre--,
    x=>x[3].cases.find(c=>c.id==='PIPE-01').phase='post',
    x=>x[0].workPackets.M1.acceptance.push('PIPE-01'),
  ]){
    const changed=structuredClone(input);
    mutate(changed);
    assert.throws(()=>checkPipelineScope(...changed));
  }
});

test('PIPE-01 punctuation and case never widen the reviewed paths',async()=>{
  const {implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const load=file=>JSON.parse(readFileSync(join(root,'governance',file+'-v011.json')));
  const target=load('target'), roadmap=load('roadmap');
  for(const intent of ['PIPE-01','PIPE-01：流水线','pipe-01 integration','check PIPE-01.']){
    const scope=implementationPaths(target,roadmap,'M12','runtime-v0.11/M12: '+intent);
    assert(scope.includes('test/acceptance/v011/project-pipeline.py'));
    assert(!scope.includes('package.json')&&!scope.includes('src/index.ts'));
    assert.deepEqual(implementationPaths(target,roadmap,'M2',intent),[]);
  }
});

test('integration review is exact and does not reopen either earlier packet',async()=>{
  const {implementationPaths,checkPipelineScope}=await import('../../scripts/roadmap-v011.mjs');
  const load=file=>JSON.parse(readFileSync(join(root,'governance',file+'-v011.json')));
  const inputs=[load('target'),load('roadmap'),load('release/roadmap'),load('acceptance')];
  const [t,r]=inputs;
  const paths=intent=>implementationPaths(t,r,'M12','runtime-v0.11/M12: '+intent);
  const f='src/adapters/bindings.ts';
  assert(paths('INTEGRATION-AE explicit registration').includes(f));
  assert(!paths('MATRIX-01 project').includes(f));
  assert(!paths('PIPE-01 project').includes(f));
  assert.deepEqual(paths('integration-ae project'),[]);
  for(const change of [x=>x[1].integrationScope.answers.A='N',x=>x[2].integrationPolicy.monitor='write',
    x=>x[1].integrationScope.paths.push('src/server/http.ts'),x=>x[3].integrationDecisionSha256='',
    x=>x[0].workPackets.M12.paths.splice(x[0].workPackets.M12.paths.indexOf(f),1)]){
    const copy=structuredClone(inputs);
    change(copy);
    assert.throws(()=>checkPipelineScope(...copy));
  }
});

test('adapter-only amendment admits only generated projects in the reviewed files', async()=>{
  const {implementationPaths,checkPipelineScope}=await import('../../scripts/roadmap-v011.mjs');
  const load=file=>JSON.parse(readFileSync(join(root,'governance',file+'-v011.json')));
  const inputs=[load('target'),load('roadmap'),load('release/roadmap'),load('acceptance')];
  const [t,r]=inputs;
  const intent='runtime-v0.11/M12: ADAPTER-ONLY onboarding';
  const paths=implementationPaths(t,r,'M12',intent);
  assert.equal(paths.length,29);
  assert(paths.includes('test/acceptance/v011/neutral-projects.py'));
  assert(!paths.some(p=>p.startsWith('src/')||p==='tools/release/controller/project.py'));
  for(const name of ['adapter-only','ADAPTER_ONLY','ADAPTER-ONLY：','ADAPTER ONLY'])
    assert.deepEqual(implementationPaths(t,r,'M12',intent.replace('ADAPTER-ONLY',name)),[]);
  assert.deepEqual(implementationPaths(t,r,'M1',intent),[]);
  for(const change of [x=>x[2].adapterOnlyPolicy.production=true,x=>x[1].adapterOnlyPolicy.externalInputs=0,
    x=>x[3].adapterOnlyPolicy.historicalReceipts='accepted',x=>x[1].adapterOnlyScope.paths.push('src/index.ts'),
    x=>x[1].adapterOnlyScope.reviewSha256='',x=>x[3].adapterOnlyDecisionSha256='',
    x=>x[2].projectMatrix.reverse(),x=>x[1].adapterOnlyPolicy.compatible=['catalog','rules']]){
    const copy=structuredClone(inputs);
    change(copy);
    assert.throws(()=>checkPipelineScope(...copy));
  }
});

test('delivery repair preserves the original write boundary and both reviewed subjects',async()=>{
  const {checkDeliveryScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const inputs=['target','roadmap','release/roadmap'].map(name=>
    JSON.parse(readFileSync(join(root,'governance',name+'-v011.json'))));
  checkDeliveryScope(...inputs);
  const [target,roadmap]=inputs;
  const intent='runtime-v0.11/M12: DELIVERY-REPAIR Expert guides and public reads';
  const paths=implementationPaths(target,roadmap,'M12',intent);
  assert(paths.includes('src/host/plugin.ts')&&!paths.includes('tools/release/controller/github.py'));
  assert.deepEqual(implementationPaths(target,roadmap,'M11',intent),[]);
  for(const mutate of [r=>r[1].deliveryRepair.method='POST',r=>r[2].deliveryRepair.attempts++,
    r=>r[2].deliveryRepair.transientHttp.push(403),r=>r[1].deliveryRepair.expertGuides.splice(1,1),
    r=>r[1].deliveryScope.paths.push('src/index.ts'),r=>r[0].deliveryDecisionDigest='']){
    const changed=structuredClone(inputs);mutate(changed);assert.throws(()=>checkDeliveryScope(...changed));
  }
});

test('SELF-01 keeps production admission separate from generated PIPE-01 projects',async()=>{
  const {checkSelfScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const inputs=['target','roadmap','release/roadmap','acceptance'].map(n=>
    JSON.parse(readFileSync(join(root,'governance',n+'-v011.json'))));
  checkSelfScope(...inputs);
  const [t,r]=inputs;
  const paths=(key,name)=>implementationPaths(t,r,key,'runtime-v0.11/'+key+': '+name+' first admission');
  assert(paths('M12','SELF-01').includes('tools/release/runtime-project/adapter.py'));
  for(const alias of ['SELF_01','self-01','SELF 01','SELF-01:'])assert.deepEqual(paths('M12',alias),[]);
  assert.deepEqual(paths('M1','SELF-01'),[]);
  for(const mutate of [v=>v[2].runtimeProject.onboarding.before='post',v=>v[2].sequence.reverse(),
    v=>v[1].selfProduction.otherProjects=true,v=>v[3].selfProduction.successSequence=2,
    v=>v[0].selfDecisionDigest='',v=>v[3].cases.find(x=>x.id==='SELF-01').phase='post',
    v=>v[2].selfProduction.independentReadback=false,v=>v[0].workPackets.M1.acceptance.push('SELF-01')]){
    const copy=structuredClone(inputs);
    mutate(copy);
    assert.throws(()=>checkSelfScope(...copy));
  }
});

test('M12 service independence requires scoped CLI and MCP with no machine inventory',async()=>{
  const {checkServiceScope,implementationPaths,outsideServiceScope}=await import('../../scripts/roadmap-v011.mjs');
  const inputs=['target','roadmap','release/roadmap','acceptance'].map(name=>
    JSON.parse(readFileSync(join(root,'governance',name+'-v011.json'))));
  checkServiceScope(...inputs);
  const [target,roadmap]=inputs;
  const files=roadmap.serviceScope.paths;
  assert.equal(outsideServiceScope(files,'README.md\0',''),undefined);
  assert.equal(outsideServiceScope(files,'README.md\0src/server/cli.ts\0',''),'src/server/cli.ts');
  assert.equal(outsideServiceScope(files,'','src/server/cli.ts\0'),'src/server/cli.ts');
  const intent='runtime-v0.11/M12: SERVICE-INDEPENDENCE verify clients';
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent),roadmap.serviceScope.paths);
  for(const wrong of ['SERVICE_INDEPENDENCE','SERVICE INDEPENDENCE','service-independence'])
    assert.deepEqual(implementationPaths(target,roadmap,'M12',intent.replace('SERVICE-INDEPENDENCE',wrong)),[]);
  for(const change of [
    v=>v[1].serviceIndependence.inventoryRequired=true,v=>v[2].serviceIndependence.clients.pop(),
    v=>v[3].serviceIndependence.hostCredentialImports=true,v=>v[3].serviceIndependence.hostDelegationRequired=true,
    v=>v[1].serviceScope.paths.push('src/index.ts'),v=>v[0].serviceDecisionDigest='',
    v=>v[3].cases.find(c=>c.id==='EXEC-05').phase='post',
  ]){
    const bad=structuredClone(inputs);
    change(bad);
    assert.throws(()=>checkServiceScope(...bad));
  }
});

test('LLM-08 requires two policies and cannot authorize product changes',async()=>{
  const {checkModelChangeScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const docs=['target','roadmap','release/roadmap','acceptance'].map(name=>
    JSON.parse(readFileSync(join(root,'governance',name+'-v011.json'))));
  checkModelChangeScope(...docs);
  const [target,roadmap]=docs;
  const intent='runtime-v0.11/M12: LLM-08 verify model change';
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent),roadmap.modelChangeScope.paths);
  assert.deepEqual(implementationPaths(target,roadmap,'M1',intent),[]);
  for (const change of [
    v=>v[1].modelChangeScope.paths.push('src/orchestration/service.ts'),
    v=>v[2].modelChangeAcceptance.priorOutcome='UNKNOWN',
    v=>v[1].modelChangeAcceptance.providerAttempts=1,
    v=>v[3].modelChangeAcceptance.automaticSwitch=true,
    v=>v[0].modelChangeDecisionDigest='',
  ]){
    const bad=structuredClone(docs);
    change(bad);
    assert.throws(()=>checkModelChangeScope(...bad));
  }
});

test('STREAM-01 binds only the reviewed tool parser, case and decision',async()=>{
  const {checkStreamScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json'].map(
    path=>JSON.parse(readFileSync(join(root,path))));
  checkStreamScope(...docs);
  const [target,roadmap]=docs;
  const intent='runtime-v0.11/M12: STREAM-01 verify tool continuations';
  assert.equal(implementationPaths(target,roadmap,'M12',intent),roadmap.streamScope.paths);
  assert.deepEqual(implementationPaths(target,roadmap,'M1',intent),[]);
  for(const bad of [intent+' LLM-08',intent.replace('STREAM-01','stream_01')])
    assert.deepEqual(implementationPaths(target,roadmap,'M12',bad),[]);
  for (const change of [
    v=>v[1].streamScope.paths.push('src/orchestration/service.ts'),
    v=>v[1].streamScope.source='0'.repeat(40),
    v=>v[2].streamAcceptance.firstId='optional',
    v=>v[3].streamAcceptance.rewriteStream=true,
    v=>v[0].streamDecisionDigest='',
  ]){
    const bad=structuredClone(docs);
    change(bad);
    assert.throws(()=>checkStreamScope(...bad));
  }
});
