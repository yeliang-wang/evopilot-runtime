import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createHash, randomBytes } from 'node:crypto';
import { mkdtempSync, realpathSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { Script } from 'node:vm';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { parse } from 'yaml';
import { lifecycle, yaml } from '../fixtures/lifecycle-v090.mjs';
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
