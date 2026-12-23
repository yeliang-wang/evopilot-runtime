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

test('UI-03/04/07/09 management previews unwrap only the original text operation, never arbitrary dispatch or secrets', () => {
  const w = selected();
  for (const [operation,input] of [
    ['orchestration.profile.test',{checkId:'test',bindingDigest:valueDigest('binding')}],
    ['orchestration.profile.save',{checkId:'test',bindingDigest:valueDigest('binding')}],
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
