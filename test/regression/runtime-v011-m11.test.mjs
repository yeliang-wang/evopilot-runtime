import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createHash, randomBytes } from 'node:crypto';
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { Script } from 'node:vm';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { parse } from 'yaml';
import { lifecycle, yaml } from '../fixtures/lifecycle-v090.mjs';
import { runtimePluginMaterial } from '../../dist/host/plugin.js';
import { verifyInstalledExpert } from '../acceptance/v011/real-journey.mjs';
import { valueDigest } from '../../dist/lifecycle/base.js';
import { compileLifecycle } from '../../dist/lifecycle/compiler.js';
import { startRuntimeServer } from '../../dist/server/http.js';
import { initializeCredentials, tokenDigest } from '../../dist/server/security.js';
import {
  createWidgetService, editWorkflowBranch, readWidgetResource, widgetMeta, widgetResource,
} from '../../dist/orchestration/widgets.js';

const actor = {id:'owner',projects:['alpha','beta'],permissions:['read','draft.write','definition.activate','execution.request','decision.record'],
  revision:1,expiresAt:'2099-01-01T00:00:00Z'};
const request = {operation:'orchestration.run.start',input:{instanceId:'job',automatic:false,
  workflowDigest:valueDigest('workflow'),permitDigest:valueDigest('permit')},requestId:'request-1',expectedRevision:3};
const selected = () => {
  const widgets = createWidgetService();
  widgets.select(actor,'alpha',100);
  return widgets;
};
const submit = (widgets,preview,now=120) => widgets.submit(actor,'alpha',preview,request.requestId,3,3,now);

test('UI-01/11 bind the exact actor, project selection, scope, validity, revision and request across reconnect', () => {
  const w = createWidgetService();
  assert.throws(() => w.preview(actor,'alpha',request,3,110),{code:'CARD_SCOPE'});
  assert.throws(() => w.select(actor,'foreign',110),{code:'FORBIDDEN'});
  assert.deepEqual(w.select(actor,'alpha',110),{projectId:'alpha',selected:true});
  const preview = JSON.parse(JSON.stringify(w.preview(actor,'alpha',request,3,110)));
  assert.deepEqual(submit(w,preview),{...request,projectId:'alpha'});
  for (const altered of [{input:{...request.input,automatic:true}},{operation:'orchestration.task.prepare'},
    {expiresAt:90000000},{signature:'0'.repeat(64)}])
    assert.throws(() => submit(w,{card:{...preview.card,...altered}}),{code:'CARD_SCOPE'});
  for (const changes of [{id:'other'},{revision:2}])
    assert.throws(() => w.submit({...actor,...changes},'alpha',preview,'request-1',3,3,120),{code:'CARD_SCOPE'});
  assert.throws(() => w.submit({...actor,permissions:['read']},'alpha',preview,'request-1',3,3,120),{code:'FORBIDDEN'});
  assert.throws(() => w.submit(actor,'beta',preview,'request-1',3,3,120),{code:'CARD_SCOPE'});
  assert.throws(() => w.submit(actor,'alpha',preview,'new-request',3,3,120),{code:'CARD_SCOPE'});
  assert.throws(() => w.submit(actor,'alpha',preview,'request-1',4,4,120),{code:'CARD_SCOPE'});
  assert.throws(() => w.submit(actor,'alpha',preview,'request-1',3,4,120),{code:'CARD_STALE'});
  assert.throws(() => submit(w,preview,preview.card.expiresAt),{code:'CARD_EXPIRED'});
  assert.throws(() => submit(selected(),preview),{code:'CARD_SCOPE'});
  w.select(actor,'beta',130);
  w.select(actor,'alpha',140);
  assert.throws(() => submit(w,preview,150),{code:'CARD_SCOPE'});
});

const profileSubject={
  role:{id:'design',profileId:'shared',route:'opencode',tools:['read'],paths:['src']},
  scope:{dataClasses:['source'],reservedCostMicros:null},checkId:'check',bindingDigest:valueDigest('binding')
};

test('UI-03 signs the exact mode and binding and rejects profile overrides before review',()=>{
  const w=selected();
  for(const operation of ['orchestration.profile.test','orchestration.profile.save']){
    const preview=input=>w.preview(actor,'alpha',{...request,operation,input},3,110);
    for(const method of ['GET_MODEL','PAID_ECHO']){
      const input={...profileSubject,method};
      const reviewed=preview(input);
      assert.deepEqual(submit(w,reviewed).input,input);
      for(const alteration of [{method:method==='GET_MODEL'?'PAID_ECHO':'GET_MODEL'},{bindingDigest:valueDigest('other')}]){
        const changed={...reviewed.card,input:{...input,...alteration}};
        assert.throws(()=>submit(w,{card:changed}),{code:'CARD_SCOPE'});
      }
    }
    for(const change of [{method:'AUTO'}, {method:null}, {messages:[]}, {tools:[]}, {endpoint:'other'}, {maxOutputTokens:65},
      {role:{...profileSubject.role,model:'other'}}, {scope:{...profileSubject.scope,prompt:'private'}}])
      assert.throws(()=>preview({...profileSubject,method:'PAID_ECHO',...change}));
  }
});

test('UI-03 requires local paid selection, a matching inspect and an unchanged confirmation',async ()=>{
  const {text}=readWidgetResource(widgetResource.uri);
  const fields=Object.fromEntries([...text.matchAll(/ id="([^"]+)"/g)].map(([,id])=>[id,{value:''}]));
  const listeners={},calls=[],w=selected(),{role,bindingDigest}=profileSubject;
  const info={provider:'sample',model:'alias',observedModel:'actual',bindingDigest,profileId:role.profileId};
  const addEventListener=(name,fn)=>{listeners[name]=fn;};
  const document={addEventListener,getElementById:id=>fields[id],querySelectorAll:()=>[]};
  fields.graph.replaceChildren=fields.project.replaceChildren=()=>{};
  let substitute=false,denial='PROFILE_GRANT';
  const send=msg=>listeners.message({source:parent,origin:'https://host.invalid',data:{jsonrpc:'2.0',...msg}});
  const content=result=>({content:[{type:'text',text:JSON.stringify({result})}]});
  const parent={postMessage({method,id,params}){
    if(method==='ui/initialize')return send({id,result:{protocolVersion:params.protocolVersion}});
    if(method==='ui/notifications/initialized')return;
    const {operation,input}=structuredClone(params.arguments);
    calls.push(operation);
    const reply=result=>send({id,result:content(result)});
    if(operation==='runtime.card.select')return reply({selected:true,projectId:'alpha'});
    if(operation==='runtime.status')return reply({projectId:'alpha',revision:3});
    if(operation==='lifecycle.instance.list')return reply({instances:[]});
    if(operation==='orchestration.profile.inspect')return reply(info);
    if(operation==='runtime.card.preview'){
      if(substitute)input.input.method='PAID_ECHO';
      return reply(w.preview(actor,'alpha',input,3));
    }
    if(operation==='runtime.card.submit')return send({id,result:{isError:true,
      content:[{type:'text',text:JSON.stringify({error:{code:denial}})}]}});
    if(operation==='runtime.receipt.read')return reply({projectId:'alpha',requestId:input.requestId,result:{status:'UNRESOLVED'}});
    throw Error('UNEXPECTED_OPERATION');
  }};
  new Script(text.match(/<script>([\s\S]*?)<\/script>/)[1]).runInNewContext({
    window:{parent,addEventListener},document,crypto,setTimeout(){},Option:class {}});
  const click=action=>listeners.click({target:{dataset:{action}}});
  const operation='orchestration.profile.test',input={...profileSubject,method:'PAID_ECHO'};
  send({method:'ui/notifications/tool-input',params:{arguments:{projectId:'alpha'}}});
  send({method:'ui/notifications/tool-result',params:content(w.preview(actor,'alpha',{...request,operation,input},3))});
  await click('confirm');
  assert.deepEqual(calls,[]);
  fields.project.value='alpha';
  await click('select');
  assert.equal(fields.profileMethod.value,'GET_MODEL');
  fields.workflow.value=JSON.stringify({roles:[role]});
  fields.role.value=role.id;
  fields.checkId.value=input.checkId;
  fields.classes.value='source';
  substitute=true;
  await click('testProfile');
  assert.equal(fields.review.hidden,true);
  substitute=false;
  await click('testProfile');
  assert.deepEqual(JSON.parse(fields.action.textContent).input,profileSubject);
  assert.match(fields.profileReview.textContent,/免费.*GET/);
  await click('confirm');
  assert.match(fields.note.textContent,/PROFILE_GRANT/);
  assert.equal(fields.profileMethod.value,'GET_MODEL');
  assert.equal(calls.filter(op=>op==='runtime.card.submit').length,1);
  fields.profileMethod.value='PAID_ECHO';
  listeners.input();
  await click('testProfile');
  assert.deepEqual(JSON.parse(fields.action.textContent).input,input);
  for(const word of ['sample','alias','actual','可能计费','人民币','1 次 POST','64','45 秒'])
    assert.ok(fields.profileReview.textContent.includes(word),word);
  listeners.input();
  await click('confirm');
  assert.equal(fields.review.hidden,true);
  assert.equal(fields.profileReview.textContent,'');
  await click('testProfile');
  await click('dismiss');
  await click('confirm');
  info.connection={checkId:input.checkId,method:'PAID_ECHO',status:'UNRESOLVED'};
  await click('saveProfile');
  assert.equal(fields.review.hidden,true);
  assert.equal(calls.filter(op=>op==='runtime.card.submit').length,1);
  await click('select');
  assert.equal(fields.profileMethod.value,'GET_MODEL');
  fields.profileMethod.value='PAID_ECHO';
  denial='MODEL_CREDENTIAL';
  await click('testProfile');
  await click('confirm');
  assert.deepEqual(calls.slice(-3),['runtime.card.submit','runtime.receipt.read','runtime.status']);
  assert.match(fields.note.textContent,/对账/);
  denial='MODEL_WORKER_FAILED';
  await click('testProfile');
  await click('confirm');
  assert.match(fields.note.textContent,/请保留原请求并回读/);
  await click('testProfile');
  assert.equal(fields.review.hidden,true);
  assert.equal(calls.filter(op=>op==='runtime.card.submit').length,3);
});

test('UI-03/04/07/09 management previews unwrap only the original text operation, never arbitrary dispatch or secrets', () => {
  const w = selected();
  for (const [operation,input] of [
    ['orchestration.profile.test',profileSubject],
    ['orchestration.profile.save',profileSubject],
    ['orchestration.workflow.save',{draftRevision:0,workflow:{roles:[]}}],
    ['orchestration.workflow.activate',{validationDigest:valueDigest('preview')}],
    ['orchestration.run.control',{instanceId:'job',action:'TAKE_OVER',reasonDigest:valueDigest('pause')}],
    ['orchestration.run.control',{instanceId:'job',action:'RETURN',reasonDigest:valueDigest('reviewed')}],
  ]) {
    const envelope = {...request,operation,input};
    const reviewed = w.preview(actor,'alpha',envelope,3,110);
    assert.deepEqual(submit(w,reviewed),{projectId:'alpha',...envelope});
  }
  for (const operation of ['runtime.card.submit','runtime.card.preview','runtime.legacy.write',
    'orchestration.host.claim','lifecycle.stage.request','orchestration.workflow.inspect'])
    assert.throws(() => w.preview(actor,'alpha',{...request,operation},3,110),{code:'CARD_OPERATION'});
  for (const input of [{yaml:'project: alpha\napi_key: private-sample'}, {accessToken:'private-sample'},
    {workflow:{roles:[{password:'private-sample'}]}}])
    assert.throws(() => w.preview(actor,'alpha',{...request,operation:'lifecycle.draft.save',input},3,110),
      e => e.code === 'INLINE_SECRET' && !e.message.includes('private-sample'));
});

test('UI-08 candidate, decision, evidence and expiry are bound before the server rechecks independent authority', () => {
  const w = selected();
  const input = {kind:'release',subject:{instanceId:'job',candidateDigest:valueDigest('exact'),expiresAt:new Date(300).toISOString()},
    reviewDigest:valueDigest('review'),evidenceRef:'protected:fixture',decision:'REJECT'};
  const action = {...request,operation:'lifecycle.authority.record',input};
  const reviewed = w.preview(actor,'alpha',action,3,115);
  assert.deepEqual(submit(w,reviewed),{...action,projectId:'alpha'});
  assert.equal(reviewed.card.expiresAt,300);
  assert.throws(() => submit(w,reviewed,300),{code:'CARD_EXPIRED'});
  assert.throws(() => w.preview(actor,'alpha',action,3,300),{code:'CARD_EXPIRED'});
  for (const change of [{decision:'APPROVE'},{subject:{...input.subject,candidateDigest:valueDigest('new')}},
    {evidenceRef:'protected:other'},{reviewDigest:valueDigest('stale')}])
    assert.throws(() => submit(w,{card:{...reviewed.card,input:{...input,...change}}}),{code:'CARD_SCOPE'});
  assert.throws(() => w.preview({...actor,permissions:['read']},'alpha',action,3,110),{code:'FORBIDDEN'});
});

test('UI-10 graph branch patch preserves unknown fields, line endings and comments, and refuses ambiguous edits', () => {
  const original = yaml(lifecycle()).replace('defaultBranch: synthetic-fixture','defaultBranch: synthetic-fixture # preserve');
  const natural = lifecycle();
  natural.config.implementation.defaultBranch = 'feature/r3';
  const edited = editWorkflowBranch(original,'feature/r3');
  assert.equal(compileLifecycle(edited,'alpha').effective.semanticDigest,
    compileLifecycle(yaml(natural),'alpha').effective.semanticDigest);
  const withUnknown = (original+'unknown:\n  nested: original\n').replaceAll('\n','\r\n');
  const patched = editWorkflowBranch(withUnknown,'feature/r3');
  assert.deepEqual(parse(patched).unknown,parse(withUnknown).unknown);
  assert.equal(patched,withUnknown.replace('defaultBranch: synthetic-fixture','defaultBranch: "feature/r3"'));
  assert.equal(compileLifecycle(patched,'alpha').valid,false);
  for (const unsafe of [original+original,'{}','---\n'+original,original.replace('defaultBranch: synthetic-fixture','defaultBranch: &alias x')])
    assert.throws(() => editWorkflowBranch(unsafe,'main'),/UNSUPPORTED_YAML_EDIT/);
  assert.throws(() => editWorkflowBranch(original,'main\nremovedGates: true'),/UNSUPPORTED_YAML_EDIT/);
});

test('MCP Apps resource is self-contained, hash-constrained and has no external or direct service channel', () => {
  const {text,mimeType,_meta} = readWidgetResource(widgetMeta.ui.resourceUri);
  assert.equal(mimeType,'text/html;profile=mcp-app');
  assert.deepEqual(_meta.ui.csp.connectDomains,[]);
  assert.deepEqual(_meta.ui.csp.resourceDomains,[]);
  assert.throws(() => readWidgetResource(widgetResource.uri+'?project=other'),{code:'NOT_FOUND'});
  assert.doesNotMatch(text,/innerHTML|eval\(|fetch\(|XMLHttpRequest|localStorage|unsafe-inline|https?:\/\//);
  assert.match(text,/ui\/notifications\/initialized/);
  assert.match(text,/ui\/notifications\/tool-result/);
  for (const [,tag,source] of text.matchAll(/<(style|script)>([\s\S]*?)<\/\1>/g)) {
    if (tag === 'script') new Script(source);
    assert.ok(text.includes(tag+"-src 'sha256-"+createHash('sha256').update(source).digest('base64')+"'"));
  }
});

test('MCP loopback UI-02/09/11 text parity, original receipts and invalidated pending cards after restart', async t => {
  const root = mkdtempSync(join(realpathSync(tmpdir()),'runtime-widget-'));
  const token = randomBytes(32).toString('hex');
  initializeCredentials(root,'fixture',[{...actor,tokenDigest:tokenDigest(token)}]);
  const start = () => startRuntimeServer({stateRoot:root,workspaceId:'fixture'});
  let server = await start();
  const connect = async () => {
    const client = new Client({name:'fixture',version:'1'},{capabilities:{}});
    await client.connect(new StreamableHTTPClientTransport(new URL(server.url+'/mcp'),
      {requestInit:{headers:{authorization:'Bearer '+token}}}));
    return client;
  };
  let client = await connect();
  t.after(async () => {await client.close(); await server.close(); rmSync(root,{recursive:true,force:true});});
  const call = async (operation,input={},write) => {
    const response = await client.callTool({name:write?'runtime_write':'runtime_read',
      arguments:{operation,input,projectId:'alpha',...write}});
    return JSON.parse(response.content[0].text);
  };
  const tools = (await client.listTools()).tools;
  assert.deepEqual(tools.map(t => t.name),['runtime_read','runtime_write']);
  assert.equal(tools[0]._meta.ui.resourceUri,widgetResource.uri);
  const original = {operation:'lifecycle.draft.save',input:{yaml:'projectId: alpha\n'},requestId:'draft-1',expectedRevision:0};
  await call('runtime.card.select');
  const {result} = await call('runtime.card.preview',original);
  const write = {requestId:original.requestId,expectedRevision:original.expectedRevision};
  const first = (await call('runtime.card.submit',result,write)).result;
  assert.equal(first.operation,original.operation);
  assert.equal(first.result.status,'DRAFT');
  assert.deepEqual((await call(original.operation,original.input,write)).result,first);
  assert.equal((await call('runtime.status')).result.revision,1);
  const pending = (await call('runtime.card.preview',{...original,requestId:'pending',expectedRevision:1})).result;
  await client.close();
  await server.close();
  server = await start();
  client = await connect();
  await call('runtime.card.select');
  assert.equal((await call('runtime.card.submit',pending,{requestId:'pending',expectedRevision:1})).error.code,'CARD_SCOPE');
  assert.deepEqual((await call('runtime.receipt.read',{requestId:original.requestId})).result,first);
  assert.equal((await call('runtime.status')).result.revision,1);
});

const skillDir = 'skills/evopilot-runtime-expert/';
const correction = skillDir + 'references/correction.md';
const staticFiles = ['.codex-plugin/plugin.json', skillDir + 'SKILL.md', skillDir + 'agents/openai.yaml',
  ...['configuration','execution','recovery','correction','usage'].map(n => skillDir + 'references/' + n + '.md')];
const sha = raw => createHash('sha256').update(raw).digest('hex');
function put(path, bytes) {
  mkdirSync(dirname(path), {recursive:true,mode:0o700});
  writeFileSync(path, bytes, {mode:0o600});
}

function expertFixture(t) {
  const base = mkdtempSync(join(realpathSync(tmpdir()), 'runtime-expert-'));
  t.after(() => rmSync(base, {recursive:true,force:true}));
  const root = join(base, 'runtime'), pkg = join(root, 'package');
  const repo = resolve(import.meta.dirname, '../..');
  const source = join(pkg, 'plugins/codex');
  const manifest = {version:'0.11.0',files:{}};
  for (const name of [...staticFiles, 'mcp.template.json']) {
    const raw = readFileSync(join(repo, 'plugins/codex', name));
    put(join(source, name), raw);
    manifest.files['plugins/codex/' + name] = {type:'file',bytes:raw.length,sha256:sha(raw)};
  }
  put(join(pkg, 'package.json'), JSON.stringify({version:manifest.version}));
  put(join(pkg, 'dist/host/header-helper.js'), '// never run');
  const tokenRef = join(root, 'client.json'), connection = join(root, 'connection.json');
  put(tokenRef, 'unusable fixture');
  put(connection, JSON.stringify({schema:'runtime-host-connection/v1',workspaceId:'fixture',projectId:'alpha',
    principalId:'host',serviceId:'fixture',origin:'http://127.0.0.1:19000',version:manifest.version,tokenRef}));
  return {base,root,source,manifest,generate:() => runtimePluginMaterial(pkg,connection,realpathSync(process.execPath))};
}

test('Runtime Expert material includes all five guides and enforces the static file boundary', t => {
  const {base,source,generate} = expertFixture(t);
  put(join(source, skillDir, 'references/unlisted.md'), 'not a plugin resource');
  const {files} = generate();
  assert.deepEqual([...files.keys()].sort(), [...staticFiles,'.mcp.json'].sort());
  for (const name of staticFiles) assert.deepEqual(files.get(name), readFileSync(join(source, name)));
  const path = join(source, correction);
  const retained = join(base, 'retained.md');
  put(retained, readFileSync(path));
  rmSync(path);
  assert.throws(generate, {code:'ENOENT'});
  symlinkSync(retained, path);
  assert.throws(generate, {code:'PLUGIN_CONTENT'});
  rmSync(path);
  put(path, Buffer.alloc(65537));
  assert.throws(generate, {code:'PLUGIN_CONTENT'});
});

test('Runtime Expert observation rejects incomplete, changed or misdirected installed guides', t => {
  const {base,root,manifest,generate} = expertFixture(t);
  const market = 'evopilot-runtime-' + sha(root).slice(0, 16);
  const staged = join(root, 'plugin');
  const cache = join(base, 'home/.codex/plugins/cache', market, 'evopilot-runtime', manifest.version);
  const skill = {enabled:true,name:'evopilot-runtime:evopilot-runtime-expert',pluginId:'evopilot-runtime@' + market,
    path:join(cache, skillDir, 'SKILL.md')};
  const check = () => verifyInstalledExpert(root, manifest, skill);
  const {files} = generate();
  for (const dir of [staged,cache]) {
    for (const [name,raw] of files) put(join(dir, name), raw);
  }
  assert.equal(verifyInstalledExpert(root, manifest).codexExpert, 'NOT_EVALUATED');
  assert.equal(verifyInstalledExpert(root, manifest, {...skill,path:join(staged, skillDir, 'SKILL.md'),
    pluginId:null}).codexExpert.source, 'installation');
  const {codexExpert} = check();
  assert.equal(codexExpert.source, 'cache');
  assert.equal(codexExpert.expert['references/correction.md'], sha(files.get(correction)));
  for (const change of [{enabled:false},{pluginId:'foreign'},{path:join(root,'package/plugins/codex',skillDir,'SKILL.md')}])
    assert.throws(() => verifyInstalledExpert(root, manifest, {...skill,...change}));
  for (const dir of [staged,cache]) {
    const path = join(dir, correction);
    rmSync(path); // Reproduce the old generator's exact omission.
    assert.throws(check, {code:'ENOENT'});
    symlinkSync(join(root, 'package/plugins/codex', correction), path);
    assert.throws(check);
    rmSync(path);
    put(path, Buffer.alloc(files.get(correction).length));
    assert.throws(check);
    put(path, files.get(correction));
  }
  // Even a matching manifest and two byte-identical copies cannot legitimize
  // broken links, removed instructions, path escapes or missing headings.
  for (const [name,find,replacement] of [
    ['SKILL.md','[correction](references/correction.md)',''],
    ['SKILL.md','references/correction.md','references/execution.md'],
    ['SKILL.md','references/correction.md','../references/correction.md'],
    ['SKILL.md','references/correction.md','references/%2e%2e/correction.md'],
    ['references/configuration.md','(execution.md)','(recovery.md)'],
    ['references/configuration.md','## Role workflows and delegated tasks','## Removed'],
  ]) {
    const key = skillDir + name, pin = manifest.files['plugins/codex/' + key];
    const raw = Buffer.from(files.get(key).toString().replace(find,replacement));
    for (const dir of [staged,cache]) put(join(dir,key),raw);
    manifest.files['plugins/codex/' + key] = {...pin,bytes:raw.length,sha256:sha(raw)};
    assert.throws(check);
    manifest.files['plugins/codex/' + key] = pin;
    for (const dir of [staged,cache]) put(join(dir,key),files.get(key));
  }
  assert.deepEqual(check().codexExpert, codexExpert);
});

// Drive the shipped inline script through its MCP Apps messages and click handler.
// Use the service's actual pages, changing only the fields under test.
test('UI-02 source read accepts omitted or exact offsets and never replaces edits with unverified bytes', async t => {
  const {RuntimeStore} = await import('../../dist/server/store.js');
  const {createDefinitionService} = await import('../../dist/lifecycle/service.js');
  const root = mkdtempSync(join(realpathSync(tmpdir()),'runtime-widget-source-'));
  const store = new RuntimeStore(root,'fixture');
  t.after(() => { store.close(); rmSync(root,{recursive:true,force:true}); });
  const service = createDefinitionService(store);
  const inspect = 'lifecycle.definition.inspect', read = 'lifecycle.definition.source.read', base = 'lifecycle.base.inspect';
  async function draft(yaml) {
    const revision = store.revision('alpha');
    await service.write(actor,'alpha','lifecycle.draft.save',{yaml},'source-'+revision,revision,() => actor);
    const info = await service.read(actor,'alpha',inspect,{});
    const pages = [];
    for (const offset of Buffer.byteLength(yaml) > 32768 ? [0,32768] : [0]) {
      const page = await service.read(actor,'alpha',read,{revisionId:info.draft.id,offset});
      assert.equal(Object.hasOwn(page,'offset'),false);
      pages.push(page);
    }
    return {info,pages};
  }
  const empty = await draft('');
  const source = '#'.padEnd(32767,'x')+'界\nprojectId: alpha\n';
  const original = await draft(source);
  assert.deepEqual(original.pages.map(p => p.nextOffset),[32768,null]);
  const stages = await service.read(actor,'alpha',base,{});
  const {text} = readWidgetResource(widgetResource.uri);
  const elements = Object.fromEntries([...text.matchAll(/ id="([^"]+)"/g)].map(([,id]) => [id,{value:''}]));
  const events = {}, addEventListener = (name,listener) => { events[name] = listener; };
  const document = {addEventListener,getElementById:id => elements[id],querySelectorAll:() => [],createElement:() => ({})};
  elements.graph = {replaceChildren(){},append(){}};
  elements.project.value = 'alpha';
  const click = action => events.click({target:{dataset:{action}}});
  const deliver = data => events.message({source:parent,origin:'https://host.invalid',data:{jsonrpc:'2.0',...data}});
  const calls = [], writes = [];
  let fixture, index;
  const parent = {postMessage({method,id,params}) {
    if (method === 'ui/initialize') return deliver({id,result:{protocolVersion:params.protocolVersion}});
    if (method === 'ui/notifications/initialized') return;
    calls.push(structuredClone(params));
    const {operation} = params.arguments;
    const result = operation === 'runtime.card.select' ? {selected:true,projectId:'alpha'}
      : operation === 'runtime.status' ? {projectId:'alpha',revision:store.revision('alpha')}
      : operation === 'lifecycle.instance.list' ? []
      : operation === inspect ? fixture.info : operation === base ? stages
      : operation === read ? fixture.pages[index++] : undefined;
    deliver({id,result:{content:[{type:'text',text:JSON.stringify({result})}]}});
  }};
  new Script(text.match(/<script>([\s\S]*?)<\/script>/)[1]).runInNewContext({
    window:{parent,addEventListener,crypto},document,crypto,atob,btoa,TextDecoder,TextEncoder,setTimeout(){}});
  await click('select');
  async function check(label,input,expected,offsets) {
    fixture = input;
    index = calls.length = writes.length = 0;
    elements.note.textContent = 'SOURCE_CHANGED';
    elements.source = {get value(){return writes.at(-1) ?? 'unsaved';},set value(value){writes.push(value);}};
    await click('source');
    const request = (operation,input={}) => ({name:'runtime_read',arguments:{projectId:'alpha',operation,input}});
    const revisionId = (input.info.draft ?? input.info.active).id;
    assert.deepEqual(calls,[request(inspect),...offsets.map(offset => request(read,{revisionId,offset})),
      ...(expected === null ? [] : [request(base)])],label);
    assert.deepEqual(writes,expected === null ? [] : [expected],label);
    if (expected === null) assert.match(elements.note.textContent,/^[A-Z_]+/,label);
    else assert.match(elements.note.textContent,/已回读并校验/,label);
  }
  await check('empty draft',empty,'',[0]);
  await check('split UTF-8 without offset',original,source,[0,32768]);
  const echoed = structuredClone(original);
  echoed.info.active = echoed.info.draft;
  echoed.info.draft = null;
  echoed.pages[0].offset = 0;
  echoed.pages[1].offset = 32768;
  await check('active source with echoed offsets',echoed,source,[0,32768]);

  const other = valueDigest('different');
  for (const [label,page,change] of [
    ['wrong offset',1,{offset:0}],['null offset',0,{offset:null}],['wrong revision',1,{revisionId:other}],
    ['early end',0,{nextOffset:null}],['gap',0,{nextOffset:32769}],['overlap',0,{nextOffset:32767}],
    ['no progress',0,{data:'',nextOffset:0}],['extra page',1,{nextOffset:Buffer.byteLength(source)}],
    ['oversized source',0,{totalBytes:262145}],['non-integer total',0,{totalBytes:32768.5}],
    ['total changed',1,{totalBytes:Buffer.byteLength(source)+1}],['too short',0,{totalBytes:32767}],
    ['encoding changed',1,{encoding:'hex'}],['invalid base64',1,{data:'!'}],
    ['noncanonical base64',1,{data:original.pages[1].data+' '}],
    ['missing cursor',1,{nextOffset:undefined}],['wrong page digest',1,{sourceDigest:other}],
  ]) {
    const altered = structuredClone(original);
    Object.assign(altered.pages[page],change);
    await check(label,altered,null,page ? [0,32768] : [0]);
  }
  // The last page still has the correct total. Trusting each total in isolation would accept this.
  const inconsistent = structuredClone(original);
  inconsistent.pages[0].totalBytes++;
  await check('first total disagrees with final total',inconsistent,null,[0,32768]);
  for (const [label,byte] of [['changed content',65],['invalid UTF-8 with matching digest',255]]) {
    const altered = structuredClone(original);
    const bytes = Buffer.from(source);
    bytes[bytes.length-1] = byte;
    altered.pages[1].data = bytes.subarray(32768).toString('base64');
    if (byte === 255) {
      altered.info.draft.sourceDigest = 'sha256:'+sha(bytes);
      for (const page of altered.pages) page.sourceDigest = altered.info.draft.sourceDigest;
    }
    await check(label,altered,null,[0,32768]);
  }
  // Exercise the read limit without sending a maximum-sized YAML in a larger write envelope.
  const limit = 'x'.repeat(262144);
  const offsets = Array.from({length:8},(_,i)=>i*32768);
  const sourceDigest = 'sha256:'+sha(limit);
  const info = structuredClone(original.info);
  info.draft.sourceDigest = sourceDigest;
  const pages = offsets.map(offset=>({...original.pages[0],sourceDigest,totalBytes:limit.length,
    data:Buffer.from(limit.slice(offset,offset+32768)).toString('base64'),nextOffset:offset+32768<limit.length?offset+32768:null}));
  await check('eight pages at read limit',{info,pages},limit,offsets);
  assert.equal(store.revision('alpha'),2);
});

// Exercise the packaged card script in a local DOM fixture. The independent text
// edit is a compiler control. Desktop and natural-language receipts are separate.
test('UI-10 separates valid branch semantics from unknown-field draft preservation', async t => {
  const {RuntimeStore} = await import('../../dist/server/store.js');
  const {createDefinitionService} = await import('../../dist/lifecycle/service.js');
  const {syntheticBindings} = await import('../fixtures/lifecycle-v090.mjs');
  const root = mkdtempSync(join(realpathSync(tmpdir()),'runtime-widget-branch-'));
  const store = new RuntimeStore(root,'fixture');
  t.after(() => { store.close(); rmSync(root,{recursive:true,force:true}); });
  const service = createDefinitionService(store,syntheticBindings().provider);
  const read = (operation,input={}) => service.read(actor,'alpha',operation,input);
  const validate = source => read('lifecycle.definition.validate',{yaml:source});
  const activate = async (source,validationDigest) => {
    const revision = store.revision('alpha');
    const receipt = await service.write(actor,'alpha','lifecycle.definition.save-and-activate',
      {yaml:source,validationDigest},'branch-'+revision,revision,() => actor);
    return receipt.result;
  };
  const initial = yaml(lifecycle()).replace('defaultBranch: synthetic-fixture','defaultBranch: synthetic-fixture # keep');
  const branch = 'feature/ui10';
  const original = await validate(initial);
  assert.equal(original.ready,true);
  const active = await activate(initial,original.validationDigest);
  assert.equal(active.status,'ACTIVE');
  const inspect = () => read('lifecycle.definition.inspect');
  const baseline = (await inspect()).active;
  assert.equal(baseline.id,active.revisionId);

  const {text} = readWidgetResource(widgetResource.uri);
  const fields = Object.fromEntries([...text.matchAll(/ id="([^"]+)"/g)].map(([,id]) => [id,{value:''}]));
  const listeners = {}, addEventListener = (name,fn) => { listeners[name] = fn; };
  const document = {addEventListener,getElementById:id => fields[id],querySelectorAll:() => []};
  fields.project.value = 'alpha';
  fields.graph = {replaceChildren(){},append(){}};
  const calls = [];
  const deliver = (id,result) => listeners.message({source:parent,origin:'https://host.invalid',data:{jsonrpc:'2.0',id,result}});
  const parent = {postMessage({method,id,params}) {
    if (method === 'ui/initialize') return deliver(id,{protocolVersion:params.protocolVersion});
    if (method === 'ui/notifications/initialized') return;
    const {operation,input} = params.arguments;
    calls.push(operation);
    const reply = result => deliver(id,{content:[{type:'text',text:JSON.stringify({result})}]});
    if (operation === 'runtime.card.select') return reply(createWidgetService().select(actor,'alpha'));
    if (operation === 'runtime.status') return reply({projectId:'alpha',revision:store.revision('alpha')});
    if (operation === 'lifecycle.instance.list') return reply([]);
    if (operation === 'lifecycle.definition.validate') return validate(input.yaml).then(reply);
    throw new Error('UNEXPECTED_CARD_OPERATION');
  }};
  new Script(text.match(/<script>([\s\S]*?)<\/script>/)[1]).runInNewContext({
    window:{parent,addEventListener,crypto},document,crypto,setTimeout(){}});
  const click = action => listeners.click({target:{dataset:{action}}});
  await click('select');
  const variants = async source => {
    fields.source.value = source;
    fields.branch.value = branch;
    calls.length = 0;
    await click('branch');
    assert.deepEqual(calls,[]);
    const graph = fields.source.value;
    assert.equal(graph,source.replace('defaultBranch: synthetic-fixture','defaultBranch: "feature/ui10"'));
    const typed = source.replace('defaultBranch: synthetic-fixture','defaultBranch: feature/ui10');
    const exported = yaml(parse(graph));
    assert.equal(new Set([graph,typed,exported]).size,3);
    return [graph,typed,exported];
  };
  const target = parse(initial);
  assert.notEqual(target.config.implementation.defaultBranch,branch);
  target.config.implementation.defaultBranch = branch;
  const expected = compileLifecycle(yaml(target),'alpha').effective.semanticDigest;
  assert.notEqual(expected,baseline.semanticDigest);
  await t.test('valid graph, text and re-exported YAML compile to the reviewed target', async () => {
    for (const source of await variants(initial)) {
      assert.deepEqual(parse(source),target);
      const check = await validate(source);
      assert.equal(check.ready,true);
      assert.equal(check.compilation.valid,true);
      assert.equal(check.compilation.effective.semanticDigest,expected);
    }
    assert.deepEqual((await inspect()).active,baseline);
  });

  await t.test('unknown subtree survives every draft and blocks activation without replacing the active revision', async () => {
    const key = 'x-ui10', extra = {nested:{label:'保留',enabled:false,weights:[7,8]},limits:{value:0}};
    const source = initial + yaml({[key]:extra});
    assert.deepEqual(parse(source),{...parse(initial),[key]:extra});
    const draft = {...target,[key]:extra};
    const issues = rows => rows.map(({code,path}) => [code,path]);
    const variantsWithUnknown = await variants(source);
    await click('activateYaml');
    assert.deepEqual(calls,['lifecycle.definition.validate']);
    assert.equal(JSON.parse(fields.result.textContent).ready,false);
    assert.equal(fields.review.hidden,true);
    for (const text of variantsWithUnknown) {
      assert.deepEqual(parse(text),draft);
      const check = await validate(text);
      assert.equal(check.ready,false);
      assert.equal(check.validationDigest,null);
      assert.equal(check.compilation.valid,false);
      assert.equal(check.compilation.effective,null);
      assert.deepEqual(issues(check.issues),[['UNKNOWN_FIELD',key]]);
      const denied = await activate(text,check.validationDigest);
      assert.equal(denied.status,'BLOCKED');
      assert.deepEqual(issues(denied.issues),[['UNKNOWN_FIELD',key]]);
      assert.equal(denied.semanticDigest,null);
      assert.equal(denied.activeRevisionId,baseline.id);
      const current = await inspect();
      assert.deepEqual(current.active,baseline);
      assert.equal(current.draft.id,denied.revisionId);
      const page = await read('lifecycle.definition.source.read',{revisionId:current.draft.id});
      assert.equal(page.nextOffset,null);
      const bytes = Buffer.from(page.data,'base64');
      assert.equal(page.sourceDigest,'sha256:'+sha(bytes));
      assert.equal(bytes.toString(),text);
      assert.deepEqual(parse(bytes.toString()),draft);
    }
  });
});

// Explicit browser runs only. A normal offline regression run does not imply
// browser coverage. A requested run must launch Chromium or fail.
const cardCases = {
  'UI-03':['orchestration.profile.test','orchestration.profile.save'],
  'UI-04':['orchestration.workflow.save'],
  'UI-05':['orchestration.run.start'],
  'UI-06':[],
  'UI-07':['orchestration.run.control','orchestration.run.control'],
  'UI-08':['lifecycle.authority.record'],
  'UI-12':[],
};
const digest = data => sha(JSON.stringify(data));
const bare = hash => {
  assert.match(hash,/^sha256:[0-9a-f]{64}$/);
  return hash.slice(7);
};

export async function browserJourney({origin,projectId,serviceId,headers,subject,inputs,retain}) {
  const {caseId,instanceId} = subject;
  assert.ok(Object.hasOwn(cardCases,caseId));
  assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
  assert.ok(process.env.NODE_USE_ENV_PROXY !== '1' && !process.execArgv.includes('--use-env-proxy') &&
    !process.env.NODE_OPTIONS?.includes('--use-env-proxy'));
  // Keep bearer material in Node. Independent HTTP reads never pass through
  // the iframe host or the MCP transport under test.
  async function post(body,path='/api/v1/request') {
    const response = await fetch(origin+path,{method:'POST',redirect:'error',signal:AbortSignal.timeout(15000),
      headers:{...headers,'content-type':'application/json'},body:JSON.stringify({projectId,...body})});
    const message = await response.json();
    assert.ok(response.ok && !message.error,message.error?.code);
    assert.equal(message.requestId,response.headers.get('x-request-id'));
    return message.result;
  }
  const read = (operation,input={}) => post({operation,input});
  const before = await read('runtime.status');
  assert.equal(before.projectId,projectId);
  assert.equal(before.version,subject.version);
  assert.equal(before.serviceId,serviceId);
  const {chromium} = await import('@playwright/test');
  const browser = await chromium.launch({headless:true});
  const client = new Client({name:'runtime-card-host',version:'1'},{capabilities:{}});
  try {
    await client.connect(new StreamableHTTPClientTransport(new URL(origin+'/mcp'),
      {requestInit:{headers,redirect:'error'}}));
    const reader = (await client.listTools()).tools.find(tool => tool.name==='runtime_read');
    const uri = reader._meta.ui.resourceUri;
    assert.equal(uri,widgetResource.uri);
    const {contents} = await client.readResource({uri});
    assert.equal(contents.length,1);
    const resource = contents[0];
    assert.equal(resource.uri,uri);
    assert.equal(resource.mimeType,widgetResource.mimeType);
    const resourceSha256 = sha(resource.text);
    assert.equal(resourceSha256,sha(readWidgetResource(uri).text));
    const events = [], receipts = [], errors = [], rpc = {};
    let profileProof;
    let action, submission, preview, previewReply, clicks;
    const scan = text => {
      assert.ok(!text.includes(headers.Authorization.slice(7)) &&
        !/Bearer\s+[a-z\d._-]{12,}|\bsk-[a-z\d_-]{16,}|"(?:api[_-]?key|password|authorization|accessToken)"\s*:/i.test(text),
      'Unexpected credential in browser journey');
    };
    async function relay(params) {
      const {name,arguments:args} = params;
      assert.equal(args.projectId,projectId);
      const write = args.operation==='runtime.card.submit';
      if (write) assert.match(args.requestId,/^card-[0-9a-f]{32}$/);
      assert.equal(name,write?'runtime_write':'runtime_read');
      const operation = write ? args.input.card.operation :
        args.operation==='runtime.card.preview' ? args.input.operation : args.operation;
      if (write) {
        if (action==='replay') {
          assert.equal(caseId,'UI-08');
          assert.deepEqual(params,submission);
        } else {
          assert.equal(action,'confirm');
          assert.equal(operation,cardCases[caseId][receipts.length]);
          assert.deepEqual(args.input.card,preview);
          assert.equal(args.requestId,preview.requestId);
          assert.equal(args.expectedRevision,preview.expectedRevision);
          retain?.(args.requestId,operation);
          submission = params;
        }
      }
      scan(JSON.stringify(params));
      const reply = await client.callTool(params);
      scan(JSON.stringify(reply));
      const response = JSON.parse(reply.content[0].text);
      events.push({action,operation,requestSha256:digest(params),responseSha256:digest(reply),at:new Date().toISOString()});
      if (caseId==='UI-03' && action==='confirm') {
        if (write) rpc[receipts.length?'save':'test']=response.requestId;
        if (operation==='runtime.receipt.read') rpc[receipts.length===1?'testRead':'saveRead']=response.requestId;
      }
      if (action==='replay') {
        assert.equal(response.error.code,'CARD_STALE');
      } else {
        assert.ok(!reply.isError && !response.error,response.error?.code);
        if (args.operation==='runtime.card.preview') {
          preview=response.result.card;
          previewReply=reply;
        }
        if (write) receipts.push(response.result);
        if (args.operation==='runtime.receipt.read') assert.deepEqual(response.result,receipts.at(-1));
      }
      return reply;
    }
    const page = await browser.newPage({serviceWorkers:'block'});
    page.setDefaultTimeout(caseId==='UI-03'?60000:15000);
    page.on('pageerror',()=>errors.push('Page error'));
    page.on('console',line=>{try{scan(line.text());}catch{errors.push('Console disclosure');}});
    const host = origin+'/isolated-card-host';
    await page.route('**/*',route=>route.request().url()===host
      ?route.fulfill({contentType:'text/html',body:'<!doctype html><body></body>'}):route.abort());
    await page.goto(host);
    await page.exposeBinding('forward',async ({frame},params)=>{
      try {
        assert.equal(frame,page.mainFrame());
        return await relay(params);
      } catch (error) {
        errors.push(error.message);
        return null;
      }
    });
    // The host supplies only the MCP Apps handshake and a scoped RPC bridge.
    // Serve exactly the resource text obtained over MCP inside a sandboxed frame.
    const mount=async prior=>page.evaluate(({text,projectId,prior})=>{
      const frame=document.createElement('iframe');
      frame.sandbox='allow-scripts';
      frame.width='970';frame.height='650';
      window.addEventListener('message',async event=>{
        if (event.source!==frame.contentWindow || event.data?.jsonrpc!=='2.0') return;
        const {method,id,params}=event.data;
        const send=msg=>frame.contentWindow.postMessage({jsonrpc:'2.0',...msg},'*');
        if (method==='ui/initialize' && params.protocolVersion==='2026-01-26')
          send({id,result:{protocolVersion:params.protocolVersion}});
        if (method==='ui/notifications/initialized') {
          send({method:'ui/notifications/tool-input',params:{arguments:{projectId}}});
          if (prior) send({method:'ui/notifications/tool-result',params:prior});
        }
        if (method==='tools/call') {
          const result=await window.forward(params);
          send(result?{id,result}:{id,error:{code:-32603,message:'Blocked'}});
        }
      });
      frame.srcdoc=text;
      document.body.replaceChildren(frame);
    },{text:resource.text,projectId,prior});
    await mount();
    const card = page.frameLocator('iframe');
    const field = id=>card.locator('#'+id);
    const result = async ()=>JSON.parse(await field('result').textContent());
    async function click(name,twice=false) {
      action=name;
      const target=card.locator('[data-action="'+name+'"]');
      if (twice) {
        // Observe trusted physical input even if the control disappears
        // immediately after the first press. Never synthesize click events.
        await target.evaluate(button=>{
          const presses=[];
          window.addEventListener('pointerdown',e=>{
            if (e.isTrusted) presses.push([e.clientX,e.clientY,e.target===button]);
          },true);
          window.presses=presses;
        });
        await target.dblclick();
        const presses=await field('project').evaluate(()=>window.presses);
        assert.equal(presses.length,2);
        assert.equal(presses[0][2],true);
        assert.deepEqual(presses[0].slice(0,2),presses[1].slice(0,2));
        clicks=presses.length;
      } else await target.click();
      await card.locator('#project:enabled').waitFor();
      assert.deepEqual(errors,[]);
      scan(await card.locator('body').innerText());
      assert.doesNotMatch(await field('note').textContent(),/^[A-Z_]+/);
    }
    async function confirm(name,operation,expected,twice=false,inspectPreview) {
      await click(name);
      await field('review').waitFor();
      const displayed=JSON.parse(await field('action').textContent());
      assert.equal(displayed.projectId,projectId);
      assert.equal(displayed.operation,operation);
      assert.equal(displayed.requestId,preview.requestId);
      assert.deepEqual(displayed.input,expected);
      assert.deepEqual(preview.input,expected);
      await inspectPreview?.();
      const count=receipts.length;
      await click('confirm',twice);
      assert.equal(receipts.length,count+1);
      const receipt=receipts.at(-1);
      assert.equal(receipt.operation,operation);
      assert.equal(receipt.requestId,displayed.requestId);
      assert.equal(receipt.projectId,projectId);
      assert.deepEqual(await read('runtime.receipt.read',{requestId:receipt.requestId}),receipt);
      return receipt;
    }
    await card.locator('#project option').waitFor({state:'attached'});
    assert.equal(await field('project').inputValue(),projectId);
    await click('select');
    const selected=await result();
    assert.equal(selected.revision,before.revision);
    const facts={client:'playwright',transport:'http-mcp',resourceSha256,projectId};
    const workflow=()=>read('orchestration.workflow.inspect');
    const inspect=()=>read('orchestration.run.inspect',{instanceId});
    const open=label=>card.locator('summary').filter({hasText:label}).click();
    await field('instance').fill(instanceId);
    if (caseId==='UI-03'||caseId==='UI-04') {
      await open('团队、模型与预算');
      await click('team');
      const team=JSON.parse(await field('workflow').inputValue());
      const original=await workflow();
      assert.deepEqual(team,original.draft.input);
      const role=team.roles.find(r=>r.id===inputs.roleId);
      assert.ok(role);
      if (caseId==='UI-03') {
        assert.equal(role.route,'opencode');
        const {checkId,scope}=inputs;
        await field('role').fill(role.id);
        await field('checkId').fill(checkId);
        await field('classes').fill(scope.dataClasses.join(','));
        if (scope.reservedCostMicros!==null) await field('cost').fill(String(scope.reservedCostMicros));
        const profile=()=>read('orchestration.profile.inspect',{role,scope});
        const {bindingDigest,provider,model,observedModel}=await profile();
        assert.equal(bindingDigest,inputs.bindingDigest);
        const method=inputs.method;
        assert.equal(method,'PAID_ECHO','A paid check requires explicit opt-in in the isolated plan');
        const selector=field('profileMethod'),initialMethod=await selector.inputValue();
        assert.equal(initialMethod,'GET_MODEL');
        await selector.selectOption(method);
        assert.equal(await selector.inputValue(),method);
        const args={role,scope,checkId,bindingDigest,method};
        const reviewed=async terms=>{
          const summary=field('profileReview');
          assert.ok(await summary.isVisible());
          const visible=await summary.innerText();
          for(const term of [provider,model,observedModel,...terms])assert.ok(visible.includes(term));
        };
        const tested=await confirm('testProfile','orchestration.profile.test',args,false,
          ()=>reviewed(['可能计费','人民币','1 次 POST','64','45 秒']));
        const {connection}=await result();
        assert.equal(connection.status,'VERIFIED');
        assert.equal(connection.requestId,tested.requestId);
        assert.equal(connection.checkId,checkId);
        assert.equal(connection.method,method);
        assert.equal(connection.http,200);
        assert.equal(connection.observedModel,observedModel);
        const observed=await read('runtime.receipt.read',{requestId:connection.receiptId});
        const save=await confirm('saveProfile','orchestration.profile.save',args,false,()=>reviewed(['仅保存','不发送']));
        await click('profile');
        const saved=await result();
        assert.deepEqual(saved,await profile());
        assert.equal(saved.saved.checkDigest,valueDigest(connection));
        assert.equal(saved.saved.profileId,role.profileId);
        assert.equal(connection.ledgerDigest,valueDigest(saved.profileLedger));
        profileProof={schema:'runtime-ui03-profile-check/v1',subject,rpc,test:tested,observed,save,ledger:saved.profileLedger};
        scan(JSON.stringify(profileProof));
        Object.assign(facts,{profile:role.profileId,connections:events.filter(e=>e.action==='confirm' &&
          e.operation==='orchestration.profile.test').length,cardSecrets:0,checkId,workspaceId:before.workspaceId,
          principalId:connection.principalId,principalRevision:connection.principalRevision,roleId:role.id,
          bindingDigest:bare(bindingDigest),provider,model,observedModel,initialMethod,method,explicitSelection:true,
          chargeWarning:true,testRequest:tested.requestId,saveRequest:save.requestId,
          providerRequestDigest:bare(connection.providerRequestDigest),responseDigest:bare(connection.responseDigest)});
      } else {
        assert.notEqual(role.profileId,inputs.profileId);
        role.profileId=inputs.profileId;
        await field('workflow').fill(JSON.stringify(team));
        const saved=await confirm('saveTeam','orchestration.workflow.save',{draftRevision:original.draft.revision,workflow:team});
        await click('diff');
        const {diff}=await result();
        assert.ok(diff.roles.changed.includes(role.id));
        assert.deepEqual(diff,(await read('orchestration.workflow.validate')).diff);
        await click('team');
        const {draft}=await workflow();
        assert.deepEqual(JSON.parse(await field('workflow').inputValue()),draft.input);
        assert.deepEqual(draft.input,team);
        assert.equal(draft.digest,saved.result.digest);
        Object.assign(facts,{old:bare(original.draft.digest),edited:bare(draft.digest),diff:bare(valueDigest(diff))});
      }
    }
    if (caseId==='UI-05'||caseId==='UI-07') await open('启动与人工干预');
    if (caseId==='UI-05') {
      const {workflowDigest,permitDigest}=inputs;
      assert.equal((await workflow()).active.digest,workflowDigest);
      assert.ok(selected.instances.some(i=>i.id===instanceId&&!i.orchestration));
      await field('workflowDigest').fill(workflowDigest);
      await field('permit').fill(permitDigest);
      // Drive a real double-click on the committing control. The first click
      // clears the preview and disables input while the receipt is pending.
      const start=await confirm('start','orchestration.run.start',
        {instanceId,workflowDigest,permitDigest,automatic:false},true);
      assert.equal(start.result.instanceId,instanceId);
      await click('status');
      const viewed=await result();
      assert.equal(viewed.run.instanceId,instanceId);
      assert.deepEqual(viewed.run,(await inspect()).run);
      Object.assign(facts,{clicks,displayedInstance:viewed.run.instanceId});
    }
    if (caseId==='UI-07') {
      assert.equal((await inspect()).run.control.state,'PAUSED');
      for (const [control,state,key] of [['TAKE_OVER','TAKEN_OVER','takeover'],['RETURN','PAUSED','returned']]) {
        const reasonDigest=inputs[key];
        await field('control').selectOption(control);
        await field('reason').fill(reasonDigest);
        const receipt=await confirm('control','orchestration.run.control',{instanceId,action:control,reasonDigest});
        assert.equal(receipt.result.control.state,state);
        assert.deepEqual(receipt.result.control,(await inspect()).run.control);
        facts[key]=receipt.requestId;
      }
    }
    if (caseId==='UI-08') {
      await open('发布决定');
      const {candidateDigest,expiresAt,evidenceRef}=inputs;
      const review={kind:'release',subject:{instanceId,candidateDigest,expiresAt}};
      const {reviewDigest}=await read('lifecycle.authority.preview',review);
      await field('candidate').fill(candidateDigest);
      await field('expiry').fill(expiresAt);
      await field('evidence').fill(evidenceRef);
      await field('choice').selectOption('REJECT');
      const receipt=await confirm('decision','lifecycle.authority.record',
        {...review,reviewDigest,decision:'REJECT',evidenceRef});
      assert.equal(receipt.result.status,'REJECTED');
      await click('reload');
      // Reopen the original signed tool result without selecting again.
      // The stale submission must originate in the card, with identical bytes.
      await mount(previewReply);
      await field('review').waitFor();
      action='replay';
      await card.locator('[data-action="confirm"]').click();
      await card.locator('#project:enabled').waitFor();
      assert.match(await field('note').textContent(),/^CARD_STALE/);
      const current=await read('lifecycle.authority.inspect',{authorityRef:receipt.result.authorityRef});
      assert.equal(current.decision.subject.candidateDigest,candidateDigest);
      assert.equal(current.decision.choice,'REJECT');
      assert.equal(current.executionDispatched,false);
      assert.equal(current.projectRevision,receipt.revision);
      Object.assign(facts,{candidate:bare(candidateDigest),action:'reject',replays:1});
    }
    if (caseId==='UI-06'||caseId==='UI-12') {
      const legacy=caseId==='UI-12';
      const monitor=await browser.newPage({serviceWorkers:'block'});
      monitor.setDefaultTimeout(15000);
      await monitor.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
      await monitor.goto(origin+(legacy?'/lifecycle':'/monitor?instance='+encodeURIComponent(instanceId)));
      const ticket=await post({mode:'monitor'},'/api/v1/dashboard-code');
      await monitor.locator('#connection-code').fill(ticket.code);
      await monitor.locator('form button').click();
      if (legacy) {
        await open('项目配置与流程图');
        await click('source');
        const text=await field('source').inputValue();
        const {draft}=await read('lifecycle.definition.inspect');
        const {instance}=await read('lifecycle.instance.inspect',{instanceId});
        assert.equal(instance.id,instanceId);
        assert.ok(selected.instances.some(i=>i.id===instance.id&&i.definitionRevisionId===instance.pins.definitionRevisionId));
        assert.equal(sha(text),bare(draft.sourceDigest));
        assert.equal(sha(text),inputs.draft);
        assert.equal(bare(valueDigest(instance)),inputs.instance);
        const editor=monitor.locator('#lifecycle-yaml[readonly]');
        await editor.waitFor();
        await monitor.waitForFunction(expected=>document.getElementById('lifecycle-yaml')?.value===expected,text);
        const denied=await monitor.evaluate(async ({projectId,expectedRevision})=>{
          const url='/api/v1/dashboard/';
          const {result}=await (await fetch(url+'session')).json();
          const statuses=[];
          for (const operation of ['lifecycle.draft.save','lifecycle.definition.save-and-activate']) {
            const response=await fetch(url+'request',{method:'POST',headers:{'content-type':'application/json',
              'x-runtime-csrf':result.csrf},body:JSON.stringify({projectId,operation,requestId:'probe-'+crypto.randomUUID(),
              expectedRevision,input:{yaml:'projectId: '+projectId+'\n'}})});
            statuses.push([response.status,(await response.json()).error?.code]);
          }
          return {permissions:result.permissions,statuses};
        },{projectId,expectedRevision:before.revision});
        assert.deepEqual(denied,{permissions:['read'],statuses:[[403,'FORBIDDEN'],[403,'FORBIDDEN']]});
        await monitor.getByRole('button',{name:'查看只读总览'}).click();
        await monitor.waitForURL(origin+'/overview');
        Object.assign(facts,{draft:sha(text),instance:bare(valueDigest(instance)),link:'READ_ONLY'});
      } else {
        await click('status');
        const viewed=await result();
        assert.equal(viewed.run.instanceId,instanceId);
        assert.equal(viewed.revision,before.revision);
        assert.deepEqual(viewed.run,(await inspect()).run);
        await monitor.locator('.monitor-strip[data-snapshot-revision="'+viewed.revision+'"]').waitFor();
        const monitorInstance=await monitor.locator('#instance').inputValue();
        assert.equal(monitorInstance,instanceId);
        const snapshot=await read('lifecycle.instance.list',{revision:viewed.revision});
        assert.ok(snapshot.readOnly&&snapshot.instances.some(r=>r.id===instanceId&&r.orchestration));
        let cursor,tip;
        for (let i=0;i<100;i++) {
          const batch=await read('runtime.events.read',cursor?{cursor}:{});
          if (!batch.events.length) break;
          cursor=batch.cursor;
          tip=batch.events.at(-1);
          if (tip.revision===viewed.revision) break;
        }
        assert.equal(tip.revision,viewed.revision);
        Object.assign(facts,{cardInstance:viewed.run.instanceId,monitorInstance,cursor:tip.seq});
      }
      await monitor.getByRole('button',{name:'断开项目连接'}).click();
      await monitor.locator('#connection-code').waitFor();
    }
    const after=await read('runtime.status');
    assert.equal(after.serviceId,before.serviceId);
    assert.deepEqual(receipts.map(r=>r.operation),cardCases[caseId]);
    assert.equal(after.revision,before.revision+receipts.length+(caseId==='UI-03'?1:0));
    assert.deepEqual(errors,[]);
    const trace={schema:'runtime-card-journey/v1',subject,projectId,client:'playwright',
      transport:'http-mcp',resourceSha256,events};
    return {trace,facts,requests:receipts.map(r=>r.requestId),profileProof};
  } finally {
    try { await client.close(); } finally { await browser.close(); }
  }
}

// node test/regression/runtime-v011-m11.test.mjs --card-smoke
// Synthetic isolated engineering check only. Do not write acceptance evidence.
if (import.meta.main && process.argv[2]==='--card-smoke') test('Playwright original iframe and loopback MCP',async t=>{
  const {syntheticBindings}=await import('../fixtures/lifecycle-v090.mjs');
  const root=mkdtempSync(join(realpathSync(tmpdir()),'runtime-card-browser-'));
  const token=randomBytes(32).toString('hex'),projectId='alpha';
  initializeCredentials(root,'fixture',[{...actor,tokenDigest:tokenDigest(token)}]);
  const server=await startRuntimeServer({stateRoot:root,workspaceId:'fixture'},syntheticBindings().provider);
  t.after(async()=>{await server.close();rmSync(root,{recursive:true,force:true});});
  const headers={Authorization:'Bearer '+token};
  let revision=0;
  async function setup(operation,input,write=false) {
    const response=await fetch(server.url+'/api/v1/request',{method:'POST',redirect:'error',
      headers:{...headers,'content-type':'application/json'},body:JSON.stringify({projectId,operation,input,
        ...(write?{requestId:'seed-'+revision,expectedRevision:revision}:{})})});
    const {result,error}=await response.json();
    assert.equal(response.status,200,error?.code);
    if (!write) return result;
    revision=result.revision;
    return result.result;
  }
  const source=yaml(lifecycle());
  const check=await setup('lifecycle.definition.validate',{yaml:source});
  const {activeRevisionId}=await setup('lifecycle.definition.save-and-activate',
    {yaml:source,validationDigest:check.validationDigest},true);
  const limit={concurrency:1,tokens:null,costMicros:null,wallMs:1000};
  const workflow={definitionRevisionId:activeRevisionId,subprocesses:[],
    roles:[{id:'design',route:'host-subagent',profileId:'local',tools:['read'],paths:['src']}],
    tasks:[{id:'task',roleId:'design',purpose:'design',dependsOn:[],writePaths:[]}],
    budget:{project:limit,instance:limit,role:limit,profile:limit,credential:limit,maxRetries:0,failureThreshold:2}};
  await setup('orchestration.workflow.save',{workflow,draftRevision:0},true);
  const {validationDigest}=await setup('orchestration.workflow.validate',{});
  await setup('orchestration.workflow.activate',{validationDigest},true);
  const {trace,facts}=await browserJourney({origin:server.url,projectId,serviceId:server.identity.serviceId,headers,
    subject:{version:'0.11.0',caseId:'UI-04',instanceId:'isolated'},inputs:{roleId:'design',profileId:'replacement'}});
  assert.notEqual(facts.old,facts.edited);
  assert.deepEqual(trace.events.filter(e=>e.action==='confirm').map(e=>e.operation),
    ['orchestration.workflow.save','runtime.receipt.read','runtime.status']);
});

// node --test-name-pattern=Playwright test/regression/runtime-v011-m11.test.mjs --card-plan /private/plan.json
// Use a new 0700 folder with one 0600 plan for a separately authorized isolated
// service. Retain each write ID before dispatch. Never retry a pending operation.
// Attach card.json to the evidence set after independent native/audit collection.
// measurements.json is private working material, not a verdict or audit receipt.
// UI-12 needs the pre-migration source and canonical instance digests, then
// independent stopped-writer backup/restore checks on the matching old binaries.
if (import.meta.main && process.argv[2]==='--card-plan') test('Playwright installed card journey',async ()=>{
  const {execFileSync}=await import('node:child_process');
  const {readHostConnection,hostHeaders,readPrivateJson}=await import('../../dist/server/security.js');
  const {privateDirectory}=await import('../acceptance/v011/release-readback.mjs');
  const path=process.argv[3];
  assert.equal(process.argv.length,4);
  privateDirectory(dirname(path));
  assert.equal(realpathSync(path),path);
  const plan=readPrivateJson(path);
  const {subject,projectId,serviceId,installation,evidence,inputs}=plan;
  assert.equal(plan.schema,'runtime-isolated-card-plan/v1');
  assert.deepEqual(Object.keys(subject).sort(),['artifactSha256','caseId','hostId','instanceId','kind','operationId',
    'sourceCommit','version']);
  assert.equal(subject.kind,'live');
  assert.ok(Object.hasOwn(cardCases,subject.caseId));
  for (const value of [subject.instanceId,subject.hostId,subject.operationId])
    assert.match(value,/^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$/);
  assert.notEqual(projectId,'evopilot-runtime');
  privateDirectory(installation);
  privateDirectory(evidence);
  const connectionPath=join(installation,'connection.json');
  const verify=()=>{
    const observation=JSON.parse(execFileSync(process.execPath,
      [resolve(import.meta.dirname,'../acceptance/v011/real-journey.mjs'),evidence,installation],
      {encoding:'utf8',stdio:['ignore','pipe','pipe'],timeout:300000,env:{PATH:process.env.PATH}}));
    const connection=readHostConnection(connectionPath);
    for (const key of ['version','sourceCommit','artifactSha256']) assert.equal(observation[key],subject[key]);
    assert.equal(connection.serviceId,serviceId);
    assert.equal(connection.serviceId,observation.serviceId);
    assert.equal(connection.projectId,projectId);
    assert.equal(connection.tokenRef,join(installation,'client.json'));
    return connection;
  };
  const connection=verify();
  const out=join(dirname(path),'collection');
  mkdirSync(out,{mode:0o700});
  const save=(name,data)=>{
    const raw=JSON.stringify(data)+'\n';
    writeFileSync(join(out,name),raw,{mode:0o600,flag:'wx'});
    return sha(raw);
  };
  const retain=(requestId,operation)=>save(requestId+'.json',{subject,projectId,serviceId,requestId,operation});
  const {trace,facts,requests,profileProof}=await browserJourney({origin:connection.origin,headers:hostHeaders(connection),
    serviceId,subject,projectId,inputs,retain});
  assert.deepEqual(verify(),connection);
  assert.deepEqual(readPrivateJson(path),plan);
  const traceSha256=save('card.json',trace);
  if(profileProof)save('profile-check.json',profileProof);
  save('measurements.json',{subject,serviceId,capturedAt:new Date().toISOString(),requests,
    facts:{...facts,traceSha256},productAcceptance:'NOT_EVALUATED',releaseAuthorized:false});
});

test('RET-11 adjustment review binds the exact proposal, digest, decision and live revision',()=>{
  const w=selected();
  const input={instanceId:'job',proposalId:'plan',expectedDigest:valueDigest('before'),decision:'REJECT'};
  const command={...request,operation:'orchestration.adjustment.decide',input};
  const signed=w.preview(actor,'alpha',command,3,110);
  assert.deepEqual(submit(w,signed),{projectId:'alpha',...command});
  for(const changes of [{instanceId:'different'},{decision:'APPROVE'},{proposalId:'another'},
                        {expectedDigest:valueDigest('other')}]){
    const card={...signed.card,input:{...input,...changes}};
    assert.throws(()=>submit(w,{card}),{code:'CARD_SCOPE'});
  }
  for(const change of [{decision:''},{decision:'AUTO'},{expectedDigest:'missing'},{extra:true}])
    assert.throws(()=>w.preview(actor,'alpha',{...command,input:{...input,...change}},3,110));
  assert.throws(()=>w.submit(actor,'alpha',signed,command.requestId,3,4,120),{code:'CARD_STALE'});
  const operator={...actor,permissions:['read','execution.request']};
  assert.throws(()=>w.preview(operator,'alpha',command,3,110),{code:'FORBIDDEN'});
  const proposal={...request,operation:'orchestration.adjustment.propose',input:{instanceId:'job',reportId:'report'}};
  assert.throws(()=>w.preview(operator,'alpha',{...proposal,input:{...proposal.input,action:'RELEASE'}},3,110),
    {code:'CARD_OPERATION'});
  const {text}=readWidgetResource(widgetResource.uri);
  assert.match(text,/data-action="rejectPlan"/);
  assert.match(text,/data-action="approvePlan" hidden/);
  assert.doesNotMatch(text,/orchestration\.adjustment\.(apply|evaluate)/);
});

// UI event handling in isolation. This checks the preview boundary only and
// cannot establish an authenticated Expert decision or acceptance result.
test('RET-11 advisory changes expose only explicit rejection and clear the review on scope edits',async ()=>{
  const {text}=readWidgetResource(widgetResource.uri);
  const fields=Object.fromEntries([...text.matchAll(/ id="([^"]+)"/g)].map(([,id])=>[id,{value:''}]));
  fields.graph.replaceChildren=()=>{};
  const listeners={},calls=[],proposalId='change',digest=valueDigest('candidate');
  const addEventListener=(name,fn)=>{listeners[name]=fn;};
  const document={addEventListener,getElementById:id=>fields[id],querySelectorAll:()=>[]};
  const view={projectId:'alpha',instanceId:'job',proposalId,reportId:'report',action:'CHANGE_ACCEPTANCE',
    previousPriority:['check'],priority:['check'],blocked:['check'],unknown:[],impact:'ADVISORY_ONLY',
    applicable:false,status:'PENDING_DECISION',digest,expiresAt:Date.now()+60000};
  const parent={postMessage({method,id,params}){
    const send=result=>listeners.message({source:parent,origin:'https://host.invalid',data:{jsonrpc:'2.0',id,result}});
    if(method==='ui/initialize')return send({protocolVersion:params.protocolVersion});
    if(method==='ui/notifications/initialized')return;
    calls.push(params);
    const {operation,input}=params.arguments;
    const reply=result=>send({content:[{type:'text',text:JSON.stringify({result})}]});
    if(operation==='runtime.card.select')return reply({selected:true,projectId:'alpha'});
    if(operation==='runtime.status')return reply({projectId:'alpha',revision:3});
    if(operation==='lifecycle.instance.list')return reply({instances:[]});
    if(operation==='orchestration.retrospective.read')return reply({adjustment:{id:proposalId}});
    if(operation==='orchestration.adjustment.preview')return reply(view);
    if(operation==='runtime.card.preview')return reply(selected().preview(actor,'alpha',structuredClone(input),3));
    throw Error('UNEXPECTED_OPERATION');
  }};
  new Script(text.match(/<script>([\s\S]*?)<\/script>/)[1]).runInNewContext({
    window:{parent,addEventListener,crypto},document,crypto,setTimeout(){}});
  const click=action=>listeners.click({target:{dataset:{action}}});
  fields.project.value='alpha';
  await click('select');
  fields.instance.value='job';
  await click('plan');
  assert.equal(fields.adjustment.hidden,false);
  assert.equal(fields.allowPlan.hidden,true);
  assert.match(fields.proposal.textContent,/变更验收要求/);
  const reads=calls.length;
  await click('approvePlan');
  assert.equal(calls.length,reads);
  assert.equal(fields.review.hidden,true);
  await click('rejectPlan');
  const displayed=JSON.parse(fields.action.textContent);
  assert.equal(displayed.operation,'orchestration.adjustment.decide');
  assert.deepEqual(displayed.input,{instanceId:'job',decision:'REJECT',proposalId,expectedDigest:digest});
  assert.equal(displayed.expectedRevision,3);
  fields.instance.value='other';
  listeners.input();
  await click('rejectPlan');
  assert.equal(fields.adjustment.hidden,true);
  assert.equal(fields.review.hidden,true);
  assert.equal(calls.length,reads+1);
  assert.ok(calls.every(call=>call.name==='runtime_read'));
});
