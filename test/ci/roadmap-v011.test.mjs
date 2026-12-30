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
                    'governance/release/target-v011.json','test/e2e-v0/versions/0.11.0-contract.json']){
  test('reject changed '+file,t=>{
    const dir=mkdtempSync(join(tmpdir(),'v011-check-'));
    t.after(()=>rmSync(dir,{recursive:true,force:true}));
    const target='governance/target-v011.json';
    const paths=[target,...Object.keys(JSON.parse(readFileSync(join(root,target))).pins),
      'test/regression/cli.test.mjs','test/regression/reference.test.mjs','test/e2e-v0/versions/0.11.0-contract.json'];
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

test('MODEL-RECEIPTS covers only the reviewed acceptance changes after STREAM-01',async()=>{
  const {implementationPaths,outsideServiceScope}=await import('../../scripts/roadmap-v011.mjs');
  const target=JSON.parse(readFileSync(join(root,'governance/target-v011.json')));
  const roadmap=JSON.parse(readFileSync(join(root,'governance/roadmap-v011.json')));
  const intent='runtime-v0.11/M12: MODEL-RECEIPTS reconcile each authorized provider exchange, tool result and role total';
  const paths=implementationPaths(target,roadmap,'M12',intent);
  assert.equal(paths,roadmap.receiptScope.paths);
  assert.equal(paths.length,23);
  assert.deepEqual(implementationPaths(target,roadmap,'M1',intent),[]);
  for(const bad of [intent+' STREAM-01',intent+' LLM-08',intent.replace('MODEL-RECEIPTS','model_receipts'),
    intent.replace('MODEL-RECEIPTS','MODEL RECEIPTS'),intent.replace('M12','M1'),intent.split(' reconcile')[0]])
    assert.deepEqual(implementationPaths(target,roadmap,'M12',bad),[]);
  const parser='src/orchestration/executor.ts', verifier='test/e2e-v0/product_v011.py';
  assert.equal(outsideServiceScope(roadmap.streamScope.paths,parser+'\0',''),undefined);
  assert.equal(outsideServiceScope(roadmap.streamScope.paths,verifier+'\0',''),verifier);
  assert.equal(outsideServiceScope(paths,verifier+'\0',''),undefined);
  assert.equal(outsideServiceScope(paths,parser+'\0',''),parser);
  assert.equal(outsideServiceScope(paths,'',parser+'\0'),parser);
});

test('MODEL-RECEIPTS binds both targets and keeps billing per request and LLM-08 independent',async()=>{
  const {checkReceiptScope}=await import('../../scripts/roadmap-v011.mjs');
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json',
    'governance/release/target-v011.json','governance/acceptance-v011.json'].map(
    path=>JSON.parse(readFileSync(join(root,path))));
  checkReceiptScope(...docs);
  for(const change of [
    v=>v[1].receiptScope.paths.push('src/orchestration/executor.ts'),
    v=>v[1].receiptScope.source=v[1].streamScope.source,
    v=>v[1].receiptScope.priorTarget=v[1].streamScope.priorTarget,
    v=>v[1].receiptScope.decisionSha256=v[1].streamScope.decisionSha256,
    v=>v[0].receiptDecisionDigest='',
    v=>v[4].receiptDecisionDigest='',
    v=>v[4].releaseAuthorized=true,
    v=>v[2].receiptDecisionSha256='',
    v=>v[1].receiptAcceptance.provider='runtime-v011-provider/v2',
    v=>v[2].receiptAcceptance.grant='runtime-v011-api-key-grant/v1',
    v=>v[3].receiptAcceptance.maxExchanges=3,
    v=>v[5].receiptAcceptance.taskCount=2,
    v=>v[3].receiptAcceptance.continuation='retry',
    v=>v[1].receiptAcceptance.billing='role-total',
    v=>v[2].receiptAcceptance.redispatch=true,
    v=>v[5].receiptAcceptance.changeCase='LLM-01',
    v=>v[3].pre=v[3].pre.filter(id=>id!=='LLM-08'),
    v=>v[3].modelChangeAcceptance.independentApproval=false,
  ]){
    const bad=structuredClone(docs);
    change(bad);
    assert.throws(()=>checkReceiptScope(...bad));
  }
});

test('UI-02-SOURCE permits only the reviewed M12 intent and two M11 files beyond the prior scope',async()=>{
  const {implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const [t,r]=['target','roadmap'].map(name=>JSON.parse(readFileSync(join(root,'governance',name+'-v011.json'))));
  const intent='runtime-v0.11/M12: UI-02-SOURCE restore verified card source readback';
  const paths=implementationPaths(t,r,'M12',intent);
  assert.equal(paths,r.ui02Scope.paths);
  assert.equal(paths.length,21);
  assert.deepEqual(paths.filter(p=>!r.receiptScope.paths.includes(p)),
    ['src/orchestration/widgets.ts','test/regression/runtime-v011-m11.test.mjs']);
  assert.deepEqual(implementationPaths(t,r,'M11',intent),[]);
  for(const bad of [intent+' MODEL-RECEIPTS',intent+' STREAM-01',intent.replace('M12','M11'),
    intent.replace('UI-02-SOURCE','ui_02_source'),intent.replace('UI-02','ＵＩ－０２'),intent.split(' restore')[0]])
    assert.deepEqual(implementationPaths(t,r,'M12',bad),[]);
});

test('UI-02-SOURCE preserves real Desktop requirements and verifies the uncommitted MODEL-RECEIPTS snapshot',async()=>{
  const {checkCardSourceScope}=await import('../../scripts/roadmap-v011.mjs');
  const read=path=>readFileSync(join(root,path));
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json',
    'governance/release/target-v011.json','governance/acceptance-v011.json'].map(path=>JSON.parse(read(path)));
  checkCardSourceScope(...docs,read);
  for(const change of [
    v=>v[1].ui02Scope.paths.push('src/lifecycle/service.ts'),
    v=>v[1].ui02Scope.priorTarget=v[1].receiptScope.priorTarget,
    v=>v[1].ui02Scope.previousPins='0'.repeat(64),
    v=>v[1].receiptSnapshot['governance/target-v011.json']='0'.repeat(64),
    v=>v[0].ui02DecisionDigest='',v=>v[4].ui02DecisionDigest='',v=>v[2].ui02DecisionSha256='',
    v=>v[4].releaseAuthorized=true,v=>v[1].ui02Acceptance.offsetEcho='required',
    v=>v[2].ui02Acceptance.sourceDigest='optional',v=>v[3].ui02Acceptance.failure='replace-input',
    v=>v[5].ui02Acceptance.serviceChange=true,v=>v[2].preparationGroups.desktop=['UI-02'],
    v=>v[3].pre=v[3].pre.filter(id=>id!=='UI-02'),
  ]){
    const bad=structuredClone(docs);
    change(bad);
    assert.throws(()=>checkCardSourceScope(...bad,read));
  }
  const frozen=docs[1].receiptScope.paths.filter(p=>!docs[1].ui02Scope.paths.includes(p));
  assert.equal(frozen.length,4);
  for(const file of frozen)
    assert.throws(()=>checkCardSourceScope(...docs,p=>p===file?'changed':read(p)),/MODEL-RECEIPTS drift/);
});

test('UI-10 requires both Desktop drafts and admits only the reviewed local change set',async()=>{
  const {checkDraftScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json',
    'governance/release/target-v011.json','governance/acceptance-v011.json']
    .map(path=>JSON.parse(readFileSync(join(root,path))));
  checkDraftScope(...docs);
  const [target,roadmap]=docs;
  const intent='runtime-v0.11/M12: UI-10-DRAFT require Desktop evidence for independent valid and unknown-field drafts with admission denial';
  const files=implementationPaths(target,roadmap,'M12',intent);
  assert.equal(files,roadmap.ui10Scope.paths);
  assert.equal(new Set(files).size,24);
  assert(!files.some(f=>f.startsWith('src/')));
  for(const invalid of [intent+' UI-02-SOURCE',intent+' MODEL-RECEIPTS',
    intent.replace('UI-10','ＵＩ－１０'),intent.replace('UI-10','ui_10'),intent.split(' require')[0]])
    assert.deepEqual(implementationPaths(target,roadmap,'M12',invalid),[]);
  assert.deepEqual(implementationPaths(target,roadmap,'M11',intent),[]);
  for(const change of [
    v=>v[1].ui10Scope.paths.push('src/lifecycle/compiler.ts'),
    v=>v[1].ui10Scope.source=v[1].ui02Scope.source,
    v=>v[0].ui10DecisionDigest='',v=>v[2].ui10DecisionSha256='',v=>v[4].ui10DecisionDigest='',
    v=>v[5].ui10Acceptance.activation='allowed',v=>v[3].ui10Acceptance.channels.pop(),
    v=>v[1].ui10Acceptance.unknownEffective='semanticDigest',v=>v[2].ui10Acceptance.desktop='mock',
    v=>v[2].ui10Acceptance.sameCandidate=1,v=>v[3].ui10Acceptance.sameProject=false,
    v=>delete v[3].ui10Inputs['test/e2e-v0/product_v011.py'],
    v=>v[3].ui10Inputs['test/e2e-v0/cases/product/lifecycle-v011.json']='0'.repeat(64),
  ]){
    const changed=structuredClone(docs);
    change(changed);
    assert.throws(()=>checkDraftScope(...changed));
  }
});

test('memory revision keeps 89 obligations, 8 pairs and 24 fresh cases', async () => {
  const {checkDraftScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json',
    'governance/release/target-v011.json','governance/acceptance-v011.json']
    .map(path=>JSON.parse(readFileSync(join(root,path))));
  const [target,roadmap,,contract]=docs;
  const intent='runtime-v0.11/M12: PROJECT-MEMORY-01 unify scoped memory, supervised replanning and acceptance efficiency for Runtime';
  assert.equal(new Set(implementationPaths(target,roadmap,'M12',intent)).size,80);
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent+' override'),[]);
  assert.equal(contract.pre.length,113);
  assert.equal(contract.requiredSubscenarios.length,8);
  assert.equal(contract.pre[88],'SELF-01');
  assert.deepEqual(contract.pre.slice(89),roadmap.efficiencyPolicy.memory.firstRun);
  for (const change of [v=>v[3].pre.pop(),v=>v[1].memoryScope.paths.pop(),
    v=>v[2].efficiencyPolicy.eligible.push('MEM-01'),v=>v[0].memoryDecisionDigest='',
    v=>v[5].efficiencyPolicy.desktop.pop(),v=>v[3].efficiencyPolicy.unknown='skip']){
    const bad=structuredClone(docs);
    change(bad);
    assert.throws(()=>checkDraftScope(...bad));
  }
});

test('UI-08-REJECT binds the exact reviewed files, original verifier snapshot and terminal outcome',async()=>{
  const {checkRejectionScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const read=path=>readFileSync(join(root,path));
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json',
    'governance/release/target-v011.json','governance/acceptance-v011.json'].map(path=>JSON.parse(read(path)));
  const [target,roadmap,,contract]=docs;
  const intent='runtime-v0.11/M12: UI-08-REJECT close only the exact rejected release stage while preserving the original decision, stale replay rejection and zero publish';
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent),roadmap.ui08Scope.paths);
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent+' extra'),[]);
  assert.deepEqual(implementationPaths(target,roadmap,'M11',intent),[]);
  checkRejectionScope(...docs,read);
  for(const mutate of [d=>d[1].ui08Scope.paths.pop(),d=>d[0].ui08DecisionDigest='',
    d=>d[2].ui08DecisionSha256='',d=>d[4].releaseAuthorized=true,d=>d[5].ui08Acceptance.terminal=false,
    d=>d[2].ui08Acceptance.publicationAttempts=1,d=>d[1].ui08Acceptance.decision='APPROVE',
    d=>d[3].ui08Acceptance.pendingOperations=false,d=>d[3].ui08Acceptance.automaticRetry=true,
    d=>d[3].memoryInputs['test/e2e-v0/product_v011.py']='',d=>d[3].ui08Inputs.extra='']){
    const bad=structuredClone(docs);
    mutate(bad);
    assert.throws(()=>checkRejectionScope(...bad,read));
  }
  for(const name of Object.keys(contract.memoryInputs))
    assert.throws(()=>checkRejectionScope(...docs,p=>p===name?'changed':read(p)),/UI-08 verifier drift/);
});

test('PROFILE-CHECK-01 keeps paid checks explicit, bounded and separate from vendor key management',async()=>{
  const {checkRejectionScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const read=path=>readFileSync(join(root,path));
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json',
    'governance/release/target-v011.json','governance/acceptance-v011.json'].map(path=>JSON.parse(read(path)));
  const [target,roadmap]=docs;
  const intent='runtime-v0.11/M12: PROFILE-CHECK-01 keep GET_MODEL and add explicit bounded paid echo for UI-03 with scoped reference revocation for AUTH-06';
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent),roadmap.profileCheckScope.paths);
  assert.equal(roadmap.profileCheckScope.paths.length,42);
  assert.deepEqual(implementationPaths(target,roadmap,'M11',intent),[]);
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent+' extra'),[]);
  for(const change of [d=>d[1].profileCheckScope.paths.pop(),d=>d[2].profileCheckDecisionSha256='',
    d=>d[0].profileCheckDecisionDigest='',d=>d[4].profileCheckDecisionDigest='',
    d=>d[3].profileCheckInputs.extra='',d=>d[3].ui08Inputs['test/e2e-v0/product_v011.py']='',
    d=>d[5].profileCheckAcceptance.default='PAID_ECHO',d=>d[2].profileCheckAcceptance.requests=2,
    d=>d[1].profileCheckAcceptance.timeoutMs=46000,d=>d[3].profileCheckAcceptance.maxOutputTokens=65,
    d=>d[3].profileCheckAcceptance.automaticFallback=true,d=>d[3].profileCheckAcceptance.revokeVendorKey=true]){
    const bad=structuredClone(docs);
    change(bad);
    assert.throws(()=>checkRejectionScope(...bad,read));
  }
});

test('PROFILE-ECHO-02 pins the paid GLM route and only reopens the reviewed paths',async()=>{
  const {checkRejectionScope,implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const read=path=>readFileSync(join(root,path));
  const docs=['governance/target-v011.json','governance/roadmap-v011.json',
    'governance/release/roadmap-v011.json','test/e2e-v0/versions/0.11.0-contract.json',
    'governance/release/target-v011.json','governance/acceptance-v011.json'].map(path=>JSON.parse(read(path)));
  const [target,roadmap]=docs;
  const intent='runtime-v0.11/M12: PROFILE-ECHO-02 disable thinking only for zhipu glm-4.7 paid echo on pinned coding endpoint';
  const paths=implementationPaths(target,roadmap,'M12',intent);
  assert.equal(paths.length,28);
  assert.deepEqual(paths.filter(p=>p.startsWith('src/')),['src/orchestration/worker.ts']);
  assert.deepEqual(implementationPaths(target,roadmap,'M11',intent),[]);
  assert.deepEqual(implementationPaths(target,roadmap,'M12',intent+' extra'),[]);
  checkRejectionScope(...docs,read);
  for(const change of [d=>d[1].profileEchoScope.paths.pop(),d=>d[1].profileEchoScope.priorDecision='',
    d=>d[0].profileEchoDecisionDigest='',d=>d[4].profileEchoDecisionDigest='',d=>d[2].profileEchoDecisionSha256='',
    d=>d[1].profileEchoRoute.method='GET_MODEL',d=>d[2].profileEchoRoute.observedModel='alias',
    d=>d[3].profileEchoRoute.thinking.type='enabled',d=>d[5].profileEchoRoute.endpoint+='?other']){
    const bad=structuredClone(docs);
    change(bad);
    assert.throws(()=>checkRejectionScope(...bad,read));
  }
});

test('AUTOMATED-CARD-01 rejects out-of-scope index entries even with an unchanged working file',async t=>{
  const {execFileSync}=await import('node:child_process');
  const tmp=mkdtempSync(join(tmpdir(),'echo-index-'));
  t.after(()=>rmSync(tmp,{recursive:true,force:true}));
  const options={cwd:root,env:{...process.env,GIT_INDEX_FILE:join(tmp,'index')},encoding:'utf8'};
  const git=(...args)=>execFileSync('git',args,options);
  const path='src/orchestration/profiles.ts';
  git('read-tree','HEAD');
  const blob=git('rev-parse','HEAD:src/orchestration/worker.ts').trim();
  git('update-index','--cacheinfo','100644,'+blob+','+path);
  const code="import {evaluateV011} from './scripts/roadmap-v011.mjs';"+
    "console.log(JSON.stringify(evaluateV011(process.cwd(),{mode:'check'})))";
  const result=JSON.parse(execFileSync(process.execPath,['--input-type=module','-e',code],options));
  assert.equal(result.status,'BOUNDARY_CHANGE');
  assert.deepEqual(result.reasons,['Change outside AUTOMATED-CARD-01: '+path]);
});

test('LIMITED-PREVIEW-01 binds one ordered subset without changing full acceptance',async()=>{
  const {implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const read=path=>JSON.parse(readFileSync(join(root,path)));
  const target=read('governance/target-v011.json');
  const road=read('governance/roadmap-v011.json');
  const full=read('test/e2e-v0/versions/0.11.0-contract.json');
  const scope=road.limitedPreviewScope, preview=full.limitedPreview;
  const paths=implementationPaths(target,road,'M12',scope.subject);
  assert.equal(paths.length,27);
  assert.equal(paths.some(path=>path.startsWith('src/')||path.startsWith('plugins/')),false);
  assert.deepEqual(implementationPaths(target,road,'M12',scope.subject+' extra'),[]);
  assert.deepEqual(implementationPaths(target,road,'M11',scope.subject),[]);
  assert.deepEqual(preview.deferred,['AUTH-01','AUTH-02','AUTH-03','AUTH-06','EXEC-05',
    'LLM-01','LLM-03','LLM-07','LLM-08','ORCH-01','UI-10']);
  assert.equal(full.pre.length,113);
  assert.equal(full.requiredSubscenarios.length,8);
  assert.deepEqual(full.deferred,[]);
  assert.deepEqual(preview.pre,full.pre.filter(id=>!preview.deferred.includes(id)));
  assert.equal(preview.pre.length,102);
  assert.deepEqual(preview.requiredSubscenarios,full.requiredSubscenarios.filter(id=>id!=='ORCH-01'));
  assert.deepEqual(preview.deferredSubscenarios,['R3-ORCH-01']);
  assert.deepEqual(preview.post,['DEL-04']);
  for(const name of ['formalAcceptance','inheritance','dualModelQualified','releaseAuthorized'])
    assert.equal(preview[name],false);
  assert.equal(preview.prerelease,true);
  assert.equal(evaluateV011(root,{mode:'release'}).status,'BLOCKED');
});

test('AUTOMATED-CARD-01 is a separate local review, never Desktop or release authority',async()=>{
  const {implementationPaths}=await import('../../scripts/roadmap-v011.mjs');
  const read=path=>JSON.parse(readFileSync(join(root,path)));
  const target=read('governance/target-v011.json'), road=read('governance/roadmap-v011.json');
  const scope=road.automatedCardScope, route=road.automatedCard;
  assert.equal(scope.paths.length,33);
  assert.equal(new Set(scope.paths).size,33);
  assert(!scope.paths.some(p=>p.startsWith('src/')||p.startsWith('plugins/')));
  assert.deepEqual(implementationPaths(target,road,'M12',scope.subject),scope.paths);
  assert.deepEqual(implementationPaths(target,road,'M12',scope.subject+' extra'),[]);
  assert.deepEqual(implementationPaths(target,road,'M11',scope.subject),[]);
  assert.equal(scope.priorDecision,road.limitedPreviewScope.decisionSha256);
  assert.equal(route.desktopQualified,false);
  assert.equal(route.inheritance,false);
  assert.deepEqual(route.cases,['UI-01','UI-02','UI-09','UI-11']);
  assert(route.cases.every(id=>road.limitedPreview.pre.includes(id)));
  assert.equal(target.releaseAuthorized,false);
});
