import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {lstatSync, readFileSync, realpathSync} from 'node:fs';
import {isAbsolute, resolve} from 'node:path';

const pin = 'b48c59d8df7b08101221a4d06e4060b8479b94a1047946e417fc2f61c129416e';
const hash = raw => createHash('sha256').update(raw).digest('hex');
const result = (status,reason) => ({status,reasons:[reason],productAcceptance:'NOT_EVALUATED',releaseAuthorized:false});
const receiptSubject='runtime-v0.11/M12: MODEL-RECEIPTS';
const receiptIntent=receiptSubject+' reconcile each authorized provider exchange, tool result and role total';
const cardSubject='runtime-v0.11/M12: UI-02-SOURCE';
const cardIntent=cardSubject+' restore verified card source readback';

const automatedIntent='runtime-v0.11/M12: AUTOMATED-CARD-01 qualify packaged Chromium and HTTP MCP for UI-01 UI-02 UI-09 UI-11 in Limited Preview only, keep Desktop qualification separate';
const limitedIntent='runtime-v0.11/M12: LIMITED-PREVIEW-01 qualify only the fixed 102 cases and seven pairs for v0.11.0 Preview';
const echoIntent='runtime-v0.11/M12: PROFILE-ECHO-02 disable thinking only for zhipu glm-4.7 paid echo on pinned coding endpoint';
const profileIntent='runtime-v0.11/M12: PROFILE-CHECK-01 keep GET_MODEL and add explicit bounded paid echo for UI-03 with scoped reference revocation for AUTH-06';
const rejectIntent='runtime-v0.11/M12: UI-08-REJECT close only the exact rejected release stage while preserving the original decision, stale replay rejection and zero publish';
const memoryIntent='runtime-v0.11/M12: PROJECT-MEMORY-01 unify scoped memory, supervised replanning and acceptance efficiency for Runtime';
const draftIntent='runtime-v0.11/M12: UI-10-DRAFT require Desktop evidence for independent valid and unknown-field drafts with admission denial';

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
  if (/AUTOMATED[\W_]*CARD/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===automatedIntent ? roadmap.automatedCardScope.paths : [];
  if (/LIMITED[\W_]*PREVIEW/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===limitedIntent ? roadmap.limitedPreviewScope.paths : [];
  if (/PROFILE[\W_]*ECHO/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===echoIntent ? roadmap.profileEchoScope.paths : [];
  if (/PROFILE[\W_]*CHECK/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===profileIntent ? roadmap.profileCheckScope.paths : [];
  if (/UI[\W_]*08/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===rejectIntent ? roadmap.ui08Scope.paths : [];
  if (/PROJECT[\W_]*MEMORY/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===memoryIntent ? [...roadmap.memoryScope.paths,roadmap.memoryIndex.path] : [];
  if (/UI[\W_]*10/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===draftIntent ? roadmap.ui10Scope.paths : [];
  if (/UI[\W_]*02/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===cardIntent ? roadmap.ui02Scope.paths : [];
  if (/MODEL[\W_]*RECEIPTS?/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent===receiptIntent ? roadmap.receiptScope.paths : [];
  if (/STREAM[\W_]*01/i.test(intent.normalize('NFKC')))
    return key==='M12' && intent==='runtime-v0.11/M12: STREAM-01 verify tool continuations' ? roadmap.streamScope.paths : [];
  if (/LLM[\W_]*08/i.test(intent.normalize('NFKC')))
    return key==='M12' && /^runtime-v0\.11\/M12: LLM-08 \S/.test(intent) ? roadmap.modelChangeScope.paths : [];
  if (/SERVICE[\W_]*INDEPENDENCE/i.test(intent.normalize('NFKC')))
    return key==='M12' && /^runtime-v0\.11\/M12: SERVICE-INDEPENDENCE \S/.test(intent) ? roadmap.serviceScope.paths : [];
  if (/SELF[\W_]*01/i.test(intent.normalize('NFKC')))
    return key==='M12' && /^runtime-v0\.11\/M12: SELF-01 \S/.test(intent) ? roadmap.selfScope.paths : [];
  if (/DELIVERY[\W_]*REPAIR/i.test(intent.normalize('NFKC')))
    return key==='M12' && /^runtime-v0\.11\/M12: DELIVERY-REPAIR \S/.test(intent) ? roadmap.deliveryScope.paths : [];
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

export function checkDeliveryScope(target,roadmap,engineering) {
  const scope=roadmap.deliveryScope;
  assert.equal(scope.source,'159f648b6fdb236c5f397784dd0d3e7ca138a901');
  assert.equal(scope.priorTarget,'85efb73c5b962f18ae9404b95fbd323ccad87419a6342d1af112f598db6fe3be');
  assert.equal(target.deliveryDecisionDigest,scope.decisionSha256);
  const allowed=new Set([...target.governance,...target.engineering,...target.workPackets.M11.paths,...target.workPackets.M12.paths]);
  assert.equal(scope.paths.length,21);
  assert.equal(new Set(scope.paths).size,21);
  assert(scope.paths.every(f=>allowed.has(f)));
  for(const contract of [roadmap,engineering]) {
    assert.equal(contract.deliveryDecisionSha256,scope.decisionSha256);
    assert.deepEqual(contract.deliveryRepair,{phase:'DEL-04',method:'GET',attempts:3,
      transientHttp:[502,503,504],reuseWrites:false,prePublishProbe:true,
      expertGuides:['configuration','correction','execution','recovery','usage']});
  }
}

function verifyDeliveryApproval(a,scope) {
  function pinned(path,digest) {
    const s=lstatSync(path);
    assert(isAbsolute(path)&&realpathSync(path)===path&&s.isFile()&&s.nlink===1&&s.uid===process.getuid()&&!(s.mode&0o077)&&s.size<65536);
    const raw=readFileSync(path);
    assert.equal(hash(raw),digest);
    return raw;
  }
  const d=JSON.parse(pinned(a.deliveryDecisionRef,scope.decisionSha256));
  assert.equal(d.subject,'runtime-v0.11/M12: DELIVERY-REPAIR');
  assert.equal(d.answer,'Y');
  assert.equal(d.source,scope.source);
  assert.equal(d.priorTarget,scope.priorTarget);
  assert.deepEqual(d.reviews,scope.reviews);
  for(const key of ['releaseAuthorized','otherRepositoryAccess','extraSpendAuthorized','production','repeatRehearsalAuthorized'])
    assert.equal(d[key],false);
  const paths=new Set();
  for(const part of ['readback','expert']) {
    const refs=a.deliveryReviewRefs[part],pins=scope.reviews[part];
    pinned(refs.review,pins.review);
    const review=JSON.parse(pinned(refs.scope,pins.scope));
    assert.equal(review.source,scope.source);
    assert.equal(review.authorized,false);
    for(const name of Object.keys(review.current))paths.add(name);
  }
  assert.deepEqual([...paths].sort(),scope.paths);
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
  assert.equal(roadmap.pre,113);
  assert.equal(engineering.qualification.pre,113);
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

export function checkSelfScope(target,roadmap,engineering,acceptance) {
  const scope=roadmap.selfScope;
  const policy={caseId:'SELF-01',phase:'pre',projectId:'evopilot-runtime',mode:'COMPATIBLE',
    distribution:'immutable-source-ci',domain:'persistent-owner',successSequence:1,
    independentReadback:true,postContinuity:'DEL-04',otherProjects:false,releaseAuthorized:false};
  for(const item of [roadmap,engineering,acceptance]){
    assert.deepEqual(item.selfProduction,policy);
    assert.equal(item.selfDecisionSha256,scope.decisionSha256);
  }
  assert.equal(scope.decisionSha256,target.selfDecisionDigest);
  assert.equal(scope.source,roadmap.deliveryScope.source);
  assert.deepEqual(acceptance.cases.filter(x=>x.id==='SELF-01').map(x=>x.phase),['pre']);
  assert.deepEqual(Object.keys(target.workPackets).filter(k=>target.workPackets[k].acceptance.includes('SELF-01')),['M12']);
  const allowed=new Set([...target.engineering,...target.governance,...target.workPackets.M11.paths,...target.workPackets.M12.paths]);
  assert.equal(scope.paths.length,40);
  assert.equal(new Set(scope.paths).size,40);
  assert(scope.paths.every(f=>allowed.has(f)));
  assert.deepEqual(engineering.sequence.slice(engineering.sequence.indexOf('source-ci'),engineering.sequence.indexOf('promotion')),
    ['source-ci','self-production','candidate-acceptance','independent-decision']);
  assert.deepEqual(engineering.runtimeProject.onboarding,{before:'S3',distribution:'immutable-source-ci',
    productionSequence:1,requirePackageDigest:true,externalEffects:'authorized-release-host-only'});
}

function verifySelfApproval(auth,scope) {
  function pinned(path,digest) {
    const st=lstatSync(path);
    assert(isAbsolute(path)&&realpathSync(path)===path&&st.isFile()&&st.nlink===1&&st.uid===process.getuid()&&!(st.mode&0o077)&&st.size<65536);
    const data=readFileSync(path);
    assert.equal(hash(data),digest);
    return data;
  }
  const decision=JSON.parse(pinned(auth.selfDecisionRef,scope.decisionSha256));
  assert.equal(decision.subject,'runtime-v0.11/M12: SELF-01');
  assert.equal(decision.instruction,'完成上一轮 SELF-01 首个生产项目接入方案的治理修订。');
  for(const key of ['source','priorTarget','paths','references'])assert.deepEqual(decision[key],scope[key]);
  for(const key of ['extraSpendAuthorized','releaseAuthorized','registrationExecuted','otherProjectAccess'])
    assert.equal(decision[key],false);
  const docs={};
  for(const name of ['goal','review','scope','acceptance','delta','priorGate'])
    docs[name]=pinned(auth.selfRefs[name],scope.references[name]);
  const draft=JSON.parse(docs.scope);
  assert.equal(draft.review,hash(docs.review));
  assert.equal(draft.source,scope.source);
  assert.deepEqual([...Object.keys(draft.worktree),'CHANGELOG.md'].sort(),scope.paths);
  for(const text of [decision.instruction,'SELF-01 未通过，禁止发布。','发布前 89 项主验收','CHANGELOG'])
    assert(docs.goal.toString().includes(text));
}

export function outsideServiceScope(paths,tracked,untracked) {
  return (tracked+untracked).split('\0').find(name=>name && !paths.includes(name));
}

export function checkServiceScope(target,roadmap,engineering,acceptance) {
  const scope=roadmap.serviceScope;
  const expected={mode:'background-service',clients:['cli','http-mcp'],inventoryRequired:false,
    hostCredentialImports:false,hostDelegationRequired:false,
    disconnect:'independent-continues-host-waits',reconnect:'original-receipt'};
  for(const contract of [roadmap,engineering,acceptance])assert.deepEqual(contract.serviceIndependence,expected);
  assert.match(scope.source,/^[a-f0-9]{40}$/);
  assert.match(scope.priorTarget,/^[a-f0-9]{64}$/);
  assert.match(scope.decisionSha256,/^[a-f0-9]{64}$/);
  assert.equal(scope.decisionSha256,target.serviceDecisionDigest);
  assert.equal(scope.decisionSha256,engineering.serviceDecisionSha256);
  const allowed=new Set([...target.governance,...target.engineering,...target.workPackets.M12.paths]);
  assert.equal(scope.paths.length,new Set(scope.paths).size);
  const drivers=['tools/release/controller/v011.py','scripts/roadmap-v011.mjs'];
  assert(scope.paths.length>0 && scope.paths.every(f=>allowed.has(f) &&
    (/^(docs|governance|test)\//.test(f) || ['README.md','README_CN.md','CHANGELOG.md',...drivers].includes(f))));
  assert.deepEqual(engineering.preparationGroups.serviceBindings,['HOST-02']);
  for(const id of ['HOST-01','HOST-02','HOST-03','EXEC-05','HOST-04','HOST-08'])
    assert(acceptance.cases.some(row=>row.id===id&&row.phase==='pre'));
}

export function checkModelChangeScope(target,roadmap,engineering,acceptance) {
  const expected={caseId:'LLM-08',disabled:'reject-even-if-approved',controlled:'approval-required',
    priorOutcome:'FAILED',independentApproval:true,automaticSwitch:false,providerAttempts:2};
  for(const doc of [roadmap,engineering,acceptance])assert.deepEqual(doc.modelChangeAcceptance,expected);
  const scope=roadmap.modelChangeScope;
  assert.match(scope.source,/^[a-f0-9]{40}$/);
  assert.match(scope.priorTarget,/^[a-f0-9]{64}$/);
  assert.match(scope.decisionSha256,/^[a-f0-9]{64}$/);
  assert.equal(scope.decisionSha256,target.modelChangeDecisionDigest);
  assert.equal(scope.decisionSha256,engineering.modelChangeDecisionSha256);
  assert(scope.paths.length>0 && scope.paths.length===new Set(scope.paths).size);
  assert(scope.paths.every(path=>roadmap.serviceScope.paths.includes(path)));
  assert(acceptance.cases.some(row=>row.id==='LLM-08' && row.phase==='pre'));
}

export function checkStreamScope(target,roadmap,engineering,contract) {
  const expected={caseId:'LLM-01',firstId:'required',emptyId:'same-index-only',
    nullArguments:'identified-continuation-only',rewriteStream:false,redispatch:false};
  for(const doc of [roadmap,engineering,contract])assert.deepEqual(doc.streamAcceptance,expected);
  const scope=roadmap.streamScope;
  assert.equal(hash(JSON.stringify(scope)),'b213fb9e0d34f86a1cba1721171b917dae395e7f7c31457a62ce1e79e63468dc');
  assert.equal(scope.decisionSha256,target.streamDecisionDigest);
  assert.equal(scope.decisionSha256,engineering.streamDecisionSha256);
  assert(contract.pre.includes('LLM-01'));
}

export function checkReceiptScope(target,roadmap,engineering,contract,releaseTarget,acceptance) {
  const expected={provider:'runtime-v011-provider/v3',grant:'runtime-v011-api-key-grant/v2',
    maxExchanges:2,taskCount:1,continuation:'tool-result-only',billing:'per-request',
    redispatch:false,changeCase:'LLM-08'};
  for(const doc of [roadmap,engineering,contract,acceptance])assert.deepEqual(doc.receiptAcceptance,expected);
  const scope=roadmap.receiptScope;
  assert.equal(hash(JSON.stringify(scope)),'0a45fa3cbcf068f2cf030b587228663742b4c522524aab0e2541ba95e24207c4');
  for(const binding of [target,releaseTarget]){
    assert.equal(binding.receiptDecisionDigest,scope.decisionSha256);
    assert.equal(binding.releaseAuthorized,false);
  }
  assert.equal(engineering.receiptDecisionSha256,scope.decisionSha256);
  assert(contract.pre.includes(expected.changeCase));
  assert.deepEqual(contract.modelChangeAcceptance,roadmap.modelChangeAcceptance);
}

export function checkDraftScope(target,roadmap,engineering,contract,releaseTarget,acceptance) {
  const scope=roadmap.ui10Scope;
  assert.equal(hash(JSON.stringify(scope)),'05949d1b3f20605df5ae19f55875495b740e61910f32518dfa9b116e6cd609b6');
  assert.equal(engineering.ui10DecisionSha256,scope.decisionSha256);
  for(const binding of [target,releaseTarget]){
    assert.equal(binding.ui10DecisionDigest,scope.decisionSha256);
    assert.equal(binding.releaseAuthorized,false);
  }
  const expected={caseId:'UI-10',desktop:'required',sameCandidate:true,sameProject:true,
    channels:['graph','natural','yaml'],validEffective:'semanticDigest',unknownDraft:'full-parsed-object',
    unknownField:'preserved',unknownError:'UNKNOWN_FIELD',unknownEffective:'null',
    activation:'denied-unchanged',replay:'reject',serviceChange:false};
  for(const doc of [roadmap,engineering,contract,acceptance])assert.deepEqual(doc.ui10Acceptance,expected);
  const catalog='test/e2e-v0/cases/product/lifecycle-v011.json';
  assert.deepEqual(Object.keys(contract.ui10Inputs).sort(),[catalog,'test/e2e-v0/product_v011.py']);
  assert.equal(hash(JSON.stringify(contract.ui10Inputs)),'b8ff69b4df0d84f7c8f53366f82379f0437ab78b5db22c2e20284e7ceae885ed');
  assert.equal(contract.inputs[catalog],contract.profileCheckInputs[catalog]);
  const binding=roadmap.memoryScope;
  assert.equal(hash(JSON.stringify(binding)),'e7454e36944f7d36137286967ca70f3cf1d0fa5709f46c5679f35b62061e2673');
  assert.equal(binding.source,scope.source);
  assert.equal(engineering.memoryDecisionSha256,binding.decisionSha256);
  for(const item of [target,releaseTarget])assert.equal(item.memoryDecisionDigest,binding.decisionSha256);
  for(const item of [roadmap,engineering,contract,acceptance])
    assert.equal(hash(JSON.stringify(item.efficiencyPolicy)),'b7292c7ec4bafe9d20900f5e2ecba57024d451373af81118ea3b5bab418f1e2c');
  const extra=contract.efficiencyPolicy.memory.firstRun;
  assert.deepEqual(contract.pre.slice(89),extra);
  assert.deepEqual(acceptance.cases.filter(c=>c.phase==='pre').map(c=>c.id),contract.pre);
  assert.deepEqual(Object.keys(contract.memoryInputs).sort(),['test/ci/release-acceptance-v011.test.py',
    catalog,'test/e2e-v0/product_v011.py','test/test-common/e2e/runner/acceptance_v011.py']);
  for(const [file,digest] of Object.entries(contract.ui10Inputs)){
    assert.match(digest,/^[0-9a-f]{64}$/);
    assert.notEqual(digest,roadmap.receiptSnapshot[file]);
  }
}

export function checkCardSourceScope(target,roadmap,engineering,contract,releaseTarget,acceptance,read) {
  const expected={caseId:'UI-02',relatedCase:'UI-10',offsetEcho:'optional-exact',
    continuity:'requested-offset-and-nextOffset',encoding:'base64',pageBytes:32768,maxBytes:262144,
    revision:'fixed',sourceDigest:'sha256',decode:'utf8-after-assembly',failure:'preserve-input',
    serviceChange:false,desktop:'required'};
  for(const doc of [roadmap,engineering,contract,acceptance])assert.deepEqual(doc.ui02Acceptance,expected);
  checkDraftScope(target,roadmap,engineering,contract,releaseTarget,acceptance);
  const {ui02Scope:scope,receiptScope,receiptSnapshot:pins}=roadmap;
  assert.equal(hash(JSON.stringify(scope)),'4dc2583c65ea954fafcfe1057defee544fc583c56dcd5031ffe42e02ab73d744');
  assert.equal(scope.source,receiptScope.source);
  assert.equal(engineering.ui02DecisionSha256,scope.decisionSha256);
  for(const binding of [target,releaseTarget]){
    assert.equal(binding.ui02DecisionDigest,scope.decisionSha256);
    assert.equal(binding.releaseAuthorized,false);
  }
  for(const id of [expected.caseId,expected.relatedCase]){
    assert(contract.pre.includes(id) && engineering.preparationGroups.desktop.includes(id));
    assert(acceptance.cases.some(row=>row.id===id && row.phase==='pre'));
    assert(target.workPackets.M11.acceptance.includes(id));
  }
  // Both approvals share a Git baseline. The later approval binds the earlier
  // uncommitted Target through the exact manifest, never through HEAD.
  assert.deepEqual(Object.keys(pins),receiptScope.paths);
  assert.equal(hash(receiptScope.paths.map(name=>pins[name]+' '+name+'\n').join('')),scope.previousPins);
  assert.equal(pins['governance/target-v011.json'],scope.priorTarget);
  for(const name of receiptScope.paths){
    if(!scope.paths.includes(name))assert.equal(hash(read(name)),contract.profileCheckInputs[name]??pins[name],'MODEL-RECEIPTS drift in '+name);
  }
  const additions=scope.paths.filter(name=>!receiptScope.paths.includes(name));
  assert.deepEqual(additions,['src/orchestration/widgets.ts','test/regression/runtime-v011-m11.test.mjs']);
  assert(additions.every(name=>target.workPackets.M11.paths.includes(name)));
}

export function checkRejectionScope(target,roadmap,engineering,contract,releaseTarget,acceptance,read) {
  const scope=roadmap.ui08Scope;
  assert.equal(hash(JSON.stringify(scope)),'d2003f5bed80505cf85a04787ae5a544611d5d3a128accbbd09c2c4492d1d09a');
  assert.equal(engineering.ui08DecisionSha256,scope.decisionSha256);
  for(const doc of [target,releaseTarget]){
    assert.equal(doc.ui08DecisionDigest,scope.decisionSha256);
    assert.equal(doc.releaseAuthorized,false);
  }
  const expected={caseId:'UI-08',decision:'REJECT',stage:'release-decision',phase:'FAILED',
    terminal:true,exactMaterial:true,automaticRetry:false,publicationAttempts:0,pendingOperations:0};
  for(const doc of [roadmap,engineering,contract,acceptance])assert.deepEqual(doc.ui08Acceptance,expected);
  assert(contract.pre.includes('UI-08') && engineering.preparationGroups.browser.includes('UI-08'));
  assert.equal(hash(JSON.stringify(contract.memoryInputs)),'64782bffd3b06cb0eab756efca85865125d4b42c020b6a35330c19f7f3864241');
  const inputs=contract.ui08Inputs;
  assert.deepEqual(Object.keys(inputs).sort(),['test/ci/release-acceptance-v011.test.py',
    'test/e2e-v0/cases/product/lifecycle-v011.json','test/e2e-v0/product_v011.py']);
  assert.equal(hash(JSON.stringify(inputs)),'776ba03438e07b96788153617f0837ea2326d96b40f531302a860ffdef7c25e6');
  const latest=contract.profileCheckInputs;
  assert.deepEqual(Object.keys(latest).sort(),Object.keys(contract.memoryInputs).sort());
  for(const path of Object.keys(latest))
    assert.equal(hash(read(path)),latest[path],'UI-08 verifier drift in '+path);
  const review=roadmap.profileCheckScope;
  assert.equal(hash(JSON.stringify(review)),'7be6cd383105c82a74904713457cd7088bf154d2b83c6f6cf7137e91c5e46075');
  assert.equal(review.source,scope.source);
  assert.equal(review.priorDecision,scope.decisionSha256);
  assert.equal(engineering.profileCheckDecisionSha256,review.decisionSha256);
  for(const doc of [target,releaseTarget])assert.equal(doc.profileCheckDecisionDigest,review.decisionSha256);
  const connection={default:'GET_MODEL',optIn:'PAID_ECHO',requests:1,maxOutputTokens:64,timeoutMs:45000,
    automaticFallback:false,tools:false,liveProvider:true,revokeBeforeReplace:true,revokeVendorKey:false};
  for(const doc of [roadmap,engineering,contract,acceptance])assert.deepEqual(doc.profileCheckAcceptance,connection);
  const echo=roadmap.profileEchoScope;
  assert.equal(hash(JSON.stringify(echo)),'b48cb91688af528c3d64d5bad2a6652e655eac5b48bd2f947a1b6ea249bc6c7b');
  assert.equal(echo.priorDecision,review.decisionSha256);
  assert.equal(engineering.profileEchoDecisionSha256,echo.decisionSha256);
  for(const doc of [target,releaseTarget])assert.equal(doc.profileEchoDecisionDigest,echo.decisionSha256);
  const route={method:'PAID_ECHO',protocol:'openai-chat',provider:'zhipu',model:'glm-4.7',observedModel:'glm-4.7',
    endpoint:'https://open.bigmodel.cn/api/coding/paas/v4/chat/completions',thinking:{type:'disabled'}};
  for(const doc of [roadmap,engineering,contract,acceptance])assert.deepEqual(doc.profileEchoRoute,route);
  for(const [group,id] of [['model','AUTH-06'],['browser','UI-03']])
    assert(contract.pre.includes(id) && engineering.preparationGroups[group].includes(id));
}

function verifyScopedDecision(path,scope,subject) {
  const st=lstatSync(path);
  assert(isAbsolute(path)&&realpathSync(path)===path&&st.isFile()&&st.nlink===1&&
    st.uid===process.getuid()&&!(st.mode&0o077)&&st.size<32768);
  const raw=readFileSync(path);
  assert.equal(hash(raw),scope.decisionSha256);
  const decision=JSON.parse(raw);
  assert.equal(decision.subject,subject);
  if(['runtime-v0.11/M12: LLM-08','runtime-v0.11/M12: STREAM-01',receiptSubject,cardSubject,draftIntent,memoryIntent,rejectIntent,profileIntent,echoIntent].includes(subject)){
    assert.equal(decision.answer,'Y');
    assert.equal(decision.modelDispatch,false);
  }
  if(subject===receiptSubject || subject===cardSubject)assert.equal(decision.pushAuthorized,false);
  if(subject===cardSubject)assert.equal(decision.previousPins,scope.previousPins);
  if(subject===draftIntent || subject===memoryIntent || subject===rejectIntent || subject===profileIntent || subject===echoIntent){
    assert.equal(decision.pushAuthorized,false);
    assert.equal(decision.scopeSha256,scope.scopeSha256);
    assert.equal(decision.reviewSha256,scope.reviewSha256);
  }
  for(const field of ['source','priorTarget','paths'])assert.deepEqual(decision[field],scope[field]);
  for(const field of ['releaseAuthorized','extraSpendAuthorized','productionWrite','otherProjectAccess'])
    assert.equal(decision[field],false);
  return decision;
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
    checkDeliveryScope(target,roadmap,engineering);
    checkSelfScope(target,roadmap,engineering,acceptance);
    checkServiceScope(target,roadmap,engineering,acceptance);
    checkModelChangeScope(target,roadmap,engineering,acceptance);
    const releaseTarget=JSON.parse(read('governance/release/target-v011.json'));
    const contractBytes=read('test/e2e-v0/versions/0.11.0-contract.json');
    assert.equal(hash(contractBytes),releaseTarget.contractDigest,'Contract drift in v0.11 acceptance');
    const contract=JSON.parse(contractBytes);
    checkStreamScope(target,roadmap,engineering,contract);
    checkReceiptScope(target,roadmap,engineering,contract,releaseTarget,acceptance);
    checkCardSourceScope(target,roadmap,engineering,contract,releaseTarget,acceptance,read);
    checkRejectionScope(target,roadmap,engineering,contract,releaseTarget,acceptance,read);
    const limited=roadmap.limitedPreviewScope;
    assert.equal(hash(JSON.stringify(limited)),'5365e960f574a5ea8c128d953eca1cf1f288f9528254c112cf361b4a3745a645');
    assert.equal(limited.priorDecision,roadmap.profileEchoScope.decisionSha256);
    assert.equal(engineering.limitedPreviewDecisionSha256,limited.decisionSha256);
    for(const doc of [target,releaseTarget])assert.equal(doc.limitedPreviewDecisionDigest,limited.decisionSha256);
    const automated=roadmap.automatedCardScope;
    assert.equal(hash(JSON.stringify(automated)),'47e1afff8d25d9031b25ff031d33bf0155630ba2d07e4bd1bf5c20b171e5c38e');
    assert.equal(automated.priorDecision,limited.decisionSha256);
    assert.equal(automated.subject,automatedIntent);
    assert.equal(engineering.automatedCardDecisionSha256,automated.decisionSha256);
    for(const doc of [target,releaseTarget])assert.equal(doc.automatedCardDecisionDigest,automated.decisionSha256);
    const route={id:'AUTOMATED-CARD-01',profile:'limited-preview-01',cases:['UI-01','UI-02','UI-09','UI-11'],
      host:'isolated-chromium',transport:'http-mcp',schema:'runtime-automated-card/v1',
      desktopQualified:false,inheritance:false};
    for(const doc of [roadmap,engineering,acceptance,contract])assert.deepEqual(doc.automatedCard,route);
    const preview=roadmap.limitedPreview;
    assert.equal(hash(JSON.stringify(preview)),'a76c0c8dbfbf115ca7996e423a4e43a7f539042abe9dee51b575ec6fdebd7632');
    for(const doc of [engineering,acceptance,contract])assert.deepEqual(doc.limitedPreview,preview);
    assert.deepEqual(contract.pre.filter(id=>!preview.deferred.includes(id)),preview.pre);
    assert.deepEqual(contract.requiredSubscenarios.filter(id=>preview.pre.includes(id)),preview.requiredSubscenarios);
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
    assert.equal(cases.length,114);
    assert.equal(cases.filter(c=>c.phase==='pre').length,113);
    assert.deepEqual(cases.filter(c=>c.phase==='post').map(c=>c.id),['DEL-04']);
    const ids = new Set(cases.map(c=>c.id));
    assert.equal(ids.size,114);
    assert.deepEqual(new Set(Object.values(target.workPackets).flatMap(m=>m.acceptance)),ids);
    const git=(...args)=>execFileSync('git',args,{cwd:base,encoding:'utf8',stdio:['ignore','pipe','pipe']});
    git('merge-base','--is-ancestor',target.sourceBaseline,'HEAD');
    const allowed=new Set([...target.engineering,...target.governance,...Object.values(target.workPackets).flatMap(m=>m.paths)]);
    const diffs=[git('diff','--name-only','-z','--no-renames',target.sourceBaseline,'--'),git('ls-files','-z','--others','--exclude-standard')];
    for(const name of diffs.flatMap(s=>s.split('\0')).filter(Boolean)){
      if(!allowed.has(name))return result('BOUNDARY_CHANGE','Change outside R3 scope: '+name);
      read(name);
    }
    const {source,priorTarget,paths}=roadmap.serviceScope;
    git('merge-base','--is-ancestor',source,'HEAD');
    assert.equal(hash(git('show',source+':governance/target-v011.json')),priorTarget);
    // The service and model-change scopes closed at STREAM-01.
    const stream=roadmap.streamScope;
    const receipt=roadmap.receiptScope;
    const card=roadmap.ui02Scope;
    git('merge-base','--is-ancestor',stream.source,receipt.source);
    git('merge-base','--is-ancestor',receipt.source,'HEAD');
    assert.equal(hash(git('show',receipt.source+':governance/target-v011.json')),receipt.priorTarget);
    assert.equal(hash(git('show',stream.source+':governance/target-v011.json')),stream.priorTarget);
    const delta=git('diff','--name-only','-z','--no-renames',source,stream.source,'--');
    const extra=outsideServiceScope(paths,delta,'');
    if(extra)return result('BOUNDARY_CHANGE','Change outside service scope: '+extra);
    const modelScope=roadmap.modelChangeScope;
    git('merge-base','--is-ancestor',source,modelScope.source);
    git('merge-base','--is-ancestor',modelScope.source,stream.source);
    assert.equal(hash(git('show',modelScope.source+':governance/target-v011.json')),modelScope.priorTarget);
    const outside=outsideServiceScope(modelScope.paths,git('diff','--name-only','-z','--no-renames',modelScope.source,stream.source,'--'),'');
    if(outside)return result('BOUNDARY_CHANGE','Change outside LLM-08 scope: '+outside);
    const unexpected=outsideServiceScope(stream.paths,git('diff','--name-only','-z','--no-renames',stream.source,receipt.source,'--'),'');
    if(unexpected)return result('BOUNDARY_CHANGE','Change outside STREAM-01 scope: '+unexpected);
    const draft=roadmap.ui10Scope;
    git('merge-base','--is-ancestor',receipt.source,draft.source);
    git('merge-base','--is-ancestor',draft.source,'HEAD');
    assert.equal(hash(git('show',draft.source+':governance/target-v011.json')),draft.priorTarget);
    const cumulative=[...receipt.paths,...card.paths];
    const unapproved=outsideServiceScope(cumulative,git('diff','--name-only','-z','--no-renames',receipt.source,draft.source,'--'),'');
    if(unapproved)return result('BOUNDARY_CHANGE','Change outside MODEL-RECEIPTS and UI-02-SOURCE: '+unapproved);
    const memory=roadmap.memoryScope;
    const index=roadmap.memoryIndex;
    assert.equal(index.path,'test/e2e-v0/README.md');
    assert.equal(index.prior,memory.decisionSha256);
    assert.equal(index.after,'81b22b565766a9acacfa60ac5f277739fff53879201b7f2cbeb1f8759b84c04c');
    assert.equal(hash(git('show',limited.source+':'+index.path)),index.after);
    assert.equal(hash(read(index.path)),target.pins[index.path]);
    const rejection=roadmap.ui08Scope;
    git('merge-base','--is-ancestor',draft.source,rejection.source);
    git('merge-base','--is-ancestor',rejection.source,'HEAD');
    assert.equal(hash(git('show',rejection.source+':governance/target-v011.json')),rejection.priorTarget);
    const excess=outsideServiceScope([...memory.paths,index.path],git('diff','--name-only','-z','--no-renames',draft.source,rejection.source,'--'),'');
    if(excess)return result('BOUNDARY_CHANGE','Change outside PROJECT-MEMORY-01: '+excess);
    // UI-08 and the subsequent connection review share a Git base. Pin the
    // UI-08-only edits separately, so the later scope cannot reopen them.
    const retained={
      "docs/architecture/runtime-v011-release-rejection.md": "f2f8be7bb65442950337efd62bf3baf892794f35ff503118e1d122071471ad05",
      "src/adapters/authority.ts": "659d704be1d48551aaadb53db54413191e85ae6a065dd535d224902b4e76da1c",
      "src/adapters/bindings.ts": "a6ea620e11d9be79b5e4bf59372c287da2dc827c1abd4ab2eb0c42d9e314b7fe",
      "src/adapters/release-stages.ts": "8221b360f2097e10542a0d8dac69a2def96c4208b2f63bf4faf16a56df28da46",
      "src/lifecycle/execution.ts": "0626556155a0f94e6545c68a5938f418beac9fa727d203e2b8d59bd3553366c2",
      "src/lifecycle/instance.ts": "09ed6b0c29bf823a805617ef3b25f0df6d2fb71de8855f716eceab4a8192a144",
      "test/regression/execution-v090.test.mjs": "638525737183b60fcdc9771b54c1ac733193b777b2087a6086cec2cf54ce4f76"
    };
    for(const [path,digest] of Object.entries(retained))assert.equal(hash(read(path)),digest,'Earlier edit changed: '+path);
    const echo=roadmap.profileEchoScope;
    for(const [start,end,paths] of [
      [rejection,echo,[...Object.keys(retained),...roadmap.profileCheckScope.paths]],
      [echo,limited,echo.paths],
      [limited,automated,limited.paths]
    ]){
      git('merge-base','--is-ancestor',start.source,end.source);
      assert.equal(hash(git('show',end.source+':governance/target-v011.json')),end.priorTarget);
      const prior=outsideServiceScope(paths,git('diff','--name-only','-z','--no-renames',start.source,end.source,'--'),'');
      if(prior)return result('BOUNDARY_CHANGE','Change outside earlier review: '+prior);
    }
    git('merge-base','--is-ancestor',automated.source,'HEAD');
    const scopeDiff=['--name-only','-z','--no-renames',automated.source,'--'];
    const drift=outsideServiceScope(automated.paths,
      git('diff',...scopeDiff)+git('diff','--cached',...scopeDiff),diffs[1]);
    if(drift)return result('BOUNDARY_CHANGE','Change outside AUTOMATED-CARD-01: '+drift);
    if(request.mode==='check')return result('VALID','R3 routes, eight R3 scenarios, 18 PIPE-01 scenarios, SELF-01 and 113 + 1 full inventory verified. Limited Preview requires 102 + 1 and seven pairs. Four packaged card checks exclude native Desktop qualification.');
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
    verifyDeliveryApproval(a,roadmap.deliveryScope);
    verifySelfApproval(a,roadmap.selfScope);
    git('merge-base','--is-ancestor',roadmap.deliveryScope.source,'HEAD');
    const files=implementationPaths(target,roadmap,key,request.intent);
    verifyScopedDecision(a.serviceDecisionRef,roadmap.serviceScope,'runtime-v0.11/M12: SERVICE-INDEPENDENCE');
    verifyScopedDecision(a.modelChangeDecisionRef,modelScope,'runtime-v0.11/M12: LLM-08');
    verifyScopedDecision(a.streamDecisionRef,stream,'runtime-v0.11/M12: STREAM-01');
    verifyScopedDecision(a.receiptDecisionRef,receipt,receiptSubject);
    const approval=verifyScopedDecision(a.ui02DecisionRef,card,cardSubject);
    assert.equal(hash(readFileSync(a.ui02ReviewRef)),approval.reviewSha256);
    const reviewed=verifyScopedDecision(a.ui10DecisionRef,draft,draftIntent);
    assert.equal(hash(readFileSync(a.ui10ReviewRef)),reviewed.reviewSha256);
    assert.equal(hash(readFileSync(a.ui10ScopeRef)),reviewed.scopeSha256);
    const local=verifyScopedDecision(a.memoryDecisionRef,memory,memoryIntent);
    for(const [ref,digest] of [['memoryReviewRef','reviewSha256'],['memoryScopeRef','scopeSha256'],
      ['memoryPlanRef','plan'],['memoryMatrixRef','matrix'],['efficiencyDecisionRef','efficiencyDecision']])
      assert.equal(hash(readFileSync(a[ref])),local[digest]);
    assert.equal(hash(readFileSync(a.indexRef)),'1a97112301728c47b39cdbe278bdb0636f86ba8b621a7863e9c9e04476fe542f');
    assert.deepEqual(JSON.parse(readFileSync(a.indexRef)),index);
    const verified=verifyScopedDecision(a.ui08DecisionRef,rejection,rejectIntent);
    assert.equal(hash(readFileSync(a.ui08ReviewRef)),verified.reviewSha256);
    assert.equal(hash(readFileSync(a.ui08ScopeRef)),verified.scopeSha256);
    const profile=verifyScopedDecision(a.profileCheckDecisionRef,roadmap.profileCheckScope,profileIntent);
    assert.equal(hash(readFileSync(a.profileCheckReviewRef)),profile.reviewSha256);
    assert.equal(hash(readFileSync(a.profileCheckScopeRef)),profile.scopeSha256);
    assert.equal(profile.priorDecision,rejection.decisionSha256);
    assert.equal(profile.before['governance/target-v011.json'],profile.priorTarget);
    if(request.intent!==automatedIntent || files.length!==automated.paths.length)return result('BOUNDARY_CHANGE','Require scoped AUTOMATED-CARD-01 decision');
    const approvedEcho=verifyScopedDecision(a.profileEchoDecisionRef,echo,echoIntent);
    assert.equal(hash(readFileSync(a.profileEchoReviewRef)),approvedEcho.reviewSha256);
    assert.equal(hash(readFileSync(a.profileEchoScopeRef)),approvedEcho.scopeSha256);
    assert.equal(approvedEcho.priorDecision,roadmap.profileCheckScope.decisionSha256);
    const currentDecision=verifyScopedDecision(a.limitedDecisionRef,limited,limitedIntent);
    assert.equal(currentDecision.answer,'Y');
    assert.equal(currentDecision.modelDispatch,false);
    assert.equal(currentDecision.priorDecision,echo.decisionSha256);
    for (const [path,field] of [[a.limitedReviewRef,'reviewSha256'],[a.limitedScopeRef,'scopeSha256']]){
      assert.equal(hash(readFileSync(path)),limited[field]);
      assert.equal(currentDecision[field],limited[field]);
    }
    const approvedCard=verifyScopedDecision(a.automatedDecisionRef,automated,automatedIntent);
    assert.equal(approvedCard.priorDecision,limited.decisionSha256);
    assert.equal(approvedCard.answer,'Y');
    assert.equal(approvedCard.pushAuthorized,false);
    assert.equal(approvedCard.modelDispatch,false);
    for(const [path,field] of [[a.automatedReviewRef,'reviewSha256'],[a.automatedScopeRef,'scopeSha256'],
                               [a.automatedReplyRef,'replySha256']]){
      assert.equal(hash(readFileSync(path)),automated[field]);
      assert.equal(approvedCard[field],automated[field]);
    }
    if(request.files.length!==files.length || new Set(request.files).size!==files.length ||
       request.files.some(file=>!files.includes(file)))return result('BOUNDARY_CHANGE','Require exact AUTOMATED-CARD-01 files');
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
