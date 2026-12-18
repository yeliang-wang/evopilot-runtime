import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync,readFileSync,writeFileSync,copyFileSync,rmSync,mkdirSync} from 'node:fs';
import {resolve,dirname,join} from 'node:path';
import {tmpdir} from 'node:os';
import {evaluateV011,coversMilestone,validateModelAccess} from '../../scripts/roadmap-v011.mjs';

const root = resolve(import.meta.dirname,'../..');
const scope = {mode:'gate',intent:'runtime-v0.11/M2: bounded runner',files:['src/orchestration/executor.ts']};
test('R3 requires the original 88 conditions',()=>assert.equal(evaluateV011(root,{mode:'check'}).status,'VALID'));
test('a plan does not authorize an implementation file',()=>assert.equal(evaluateV011(root,scope).status,'BLOCKED'));
test('old grants cannot select an unrecognized work packet',()=>assert.equal(evaluateV011(root,{...scope,intent:'runtime-v0.11/M13: new executor'}).status,'UNKNOWN'));
test('roadmap check cannot authorize promotion',()=>{
  const r=evaluateV011(root,{mode:'release'});
  assert.equal(r.status,'BLOCKED');
  assert.equal(r.releaseAuthorized,false);
});
for (const file of ['governance/acceptance-v011.json','governance/target-v011.json','governance/roadmap-v011.json']){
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
