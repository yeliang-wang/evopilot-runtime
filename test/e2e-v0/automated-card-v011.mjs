// Limited Preview only. Chromium supplies the clicks. Runtime owns every MCP outcome.
import assert from 'node:assert/strict';
import {createHash, randomBytes} from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import {createConnection} from 'node:net';
import {dirname, join, resolve, sep} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {setTimeout as sleep} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';
import {parseArgs} from 'node:util';

process.umask(0o077);
assert.equal(process.version, 'v24.14.0');
const {values} = parseArgs({options:{input:{type:'string'},out:{type:'string'}}});
const out = resolve(values.out);
const sha = data => createHash('sha256').update(data).digest('hex');
const pin = path => sha(fs.readFileSync(path));
const read = path => JSON.parse(fs.readFileSync(path,'utf8'));
const {packageRoot,manifestPath,playwrightPath,...subject} = read(values.input);
const {nonce} = subject;
assert.deepEqual(Object.keys(subject).sort(),
  ['archiveSha256','artifactId','artifactSha256','manifestSha256','nonce','runId','sourceCommit','version']);
assert.equal(subject.version,'0.11.0');
assert.match(subject.sourceCommit,/^[a-f0-9]{40}$/);
assert.match(nonce,/^[a-f0-9]{32}$/);
for (const k of ['artifactId','runId']) assert(Number.isSafeInteger(subject[k]) && subject[k]>0);
for (const k of ['archiveSha256','artifactSha256','manifestSha256']) assert.match(subject[k],/^[a-f0-9]{64}$/);
for (const p of [packageRoot,manifestPath,playwrightPath,dirname(out)]) assert.equal(fs.realpathSync(p),p);
assert(!out.startsWith(packageRoot+sep));
assert.equal(pin(manifestPath),subject.manifestSha256);
const manifest = read(manifestPath);
assert.equal(manifest.schema,'runtime-standalone-distribution/v1');
assert.equal(manifest.version,subject.version);
assert.equal(manifest.archiveDigest,subject.archiveSha256);
const driverSha256 = pin(import.meta.filename);

// Check the complete extracted standalone tree before importing it and after shutdown.
function verifyPackage() {
  let count = 0;
  function visit(dir) {
    for (const entry of fs.readdirSync(dir,{withFileTypes:true})) {
      const path = join(dir,entry.name);
      if (entry.isDirectory()) { visit(path); continue; }
      const expected = manifest.files[path.slice(packageRoot.length+1)];
      if (entry.isSymbolicLink()) {
        assert.deepEqual(expected,{type:'symlink',target:fs.readlinkSync(path)});
        assert(fs.realpathSync(path).startsWith(packageRoot+sep));
      } else {
        const stat = fs.lstatSync(path);
        assert(stat.isFile() && stat.nlink===1);
        assert.deepEqual(expected,{type:'file',bytes:stat.size,mode:stat.mode & 0o777,sha256:pin(path)});
      }
      count++;
    }
  }
  visit(packageRoot);
  assert.equal(count,Object.keys(manifest.files).length);
  const pkg = read(join(packageRoot,'package.json'));
  assert.equal(pkg.name,'@evopilot-next/runtime');
  assert.equal(pkg.version,subject.version);
}
verifyPackage();
const packaged = path => import(pathToFileURL(join(packageRoot,path)));
const {startRuntimeServer} = await packaged('dist/server/http.js');
const {initializeCredentials,tokenDigest,currentPrincipal} = await packaged('dist/server/security.js');
const {readWidgetResource,widgetResource} = await packaged('dist/orchestration/widgets.js');
const {loadPublisherBase,valueDigest} = await packaged('dist/lifecycle/base.js');
const {compileLifecycle} = await packaged('dist/lifecycle/compiler.js');
const {stringify} = await packaged('node_modules/yaml/dist/index.js');
const sdk = 'node_modules/@modelcontextprotocol/sdk/dist/esm/client/';
const {Client} = await packaged(sdk+'index.js');
const {StreamableHTTPClientTransport} = await packaged(sdk+'streamableHttp.js');
const {chromium} = await import(pathToFileURL(playwrightPath));

const stateRoot = join(out,'state'), auth = join(stateRoot,'auth.json');
const id = prefix => prefix+'-'+nonce;
const [first,second,dropProject,parity] = ['qa-first','qa-second','qa-drop','qa-parity'].map(id);
const workspaceId = id('auto'), principal = 'isolated-card';
const draft = 'lifecycle.draft.save', activate = 'lifecycle.definition.activate';
const submit = 'runtime.card.submit', preview = 'runtime.card.preview', select = 'runtime.card.select';
const status = 'runtime.status', receipt = 'runtime.receipt.read', validate = 'lifecycle.definition.validate';
const inspect = 'lifecycle.definition.inspect', source = 'lifecycle.definition.source.read';
const expiresAt = new Date(Date.now()+750000).toISOString();
const gateway = randomBytes(32).toString('hex'), secrets = [gateway];
const writes = new Set(), records = new Map(), traces = new Set();
let caseId='UI-01', mode='card', rev=0, token, projects, service, browser, proxy, client;
let widget, origin, wire, failed, droppedPeer, definitions;
fs.mkdirSync(out);
fs.mkdirSync(stateRoot);
function scan(text) {
  assert(!secrets.some(s=>text.includes(s)));
  assert.doesNotMatch(text,/Bearer\s+[a-z0-9_+-]{10,}|sk-[a-z0-9]{16,}/i);
}
function save(file,body) {
  if (typeof body==='string') scan(body);
  fs.writeFileSync(join(out,file),body,{flag:'wx',flush:true});
}
function log(event,data) {
  const line = JSON.stringify({at:new Date().toISOString(),event,caseId,rev,mode,...data});
  scan(line);
  assert(!line.includes('"signature":'));
  fs.appendFileSync(join(out,'trace.jsonl'),line+'\n',{flush:true});
}
function role(permission) {
  if (rev) fs.unlinkSync(auth);
  token = randomBytes(32).toString('hex');
  secrets.push(token);
  projects = caseId==='UI-01' ? [first,second] : caseId==='UI-02' ? [second] : [first,second,dropProject,parity];
  const permissions = permission ? ['read',permission] : ['read'];
  initializeCredentials(stateRoot,workspaceId,[{projects,id:principal,permissions,revision:++rev,expiresAt,tokenDigest:tokenDigest(token)}]);
  const actor = currentPrincipal(stateRoot,workspaceId,principal);
  assert.deepEqual(actor.permissions,permissions);
  assert.equal(actor.revision,rev);
  log('role',{permissions,projects,principal,expiresAt});
}
function sanitize(text) {
  return text.replace(/signature(\\?"\s*:\s*\\?")([0-9a-f]{64})/g,
    (_,delimiter,signature)=>'signatureSha256'+delimiter+sha(signature));
}
function redact(value) {
  if (!value?.card?.signature) return value;
  const {signature,...card} = value.card;
  return {card:{...card,signatureSha256:sha(signature)}};
}
const query = (operation,projectId,input={}) => ({operation,projectId,input});
const saveDraft = (projectId,label,expectedRevision,yaml='projectId: '+projectId+'\n') =>
  ({...query(draft,projectId,{yaml}),requestId:id(label),expectedRevision});
const submission = card => ({...query(submit,card.projectId,{card}),requestId:card.requestId,expectedRevision:card.expectedRevision});
const unpack = reply => JSON.parse(reply.content[0].text);

// Only tools/list differs on the text connection. The gateway forwards the entire
// original request and response for each Runtime operation, except one lost reply.
async function forward(req,res) {
  assert.equal(req.headers.authorization,'Bearer '+gateway);
  assert.equal(req.url,'/'+mode+'/mcp');
  if (req.method==='GET') {
    const probe=await fetch(origin+'/mcp',{headers:{authorization:'Bearer '+token},redirect:'error',signal:AbortSignal.timeout(12000)});
    assert.equal(probe.status,405);
    res.writeHead(probe.status,{allow:probe.headers.get('allow'),'content-type':probe.headers.get('content-type')});
    res.end(Buffer.from(await probe.arrayBuffer()));
    return;
  }
  assert.equal(req.method,'POST');
  let raw = '';
  for await (const chunk of req.setEncoding('utf8')) raw+=chunk;
  const msg = JSON.parse(raw), q = msg.params?.arguments, peer = req.socket.remotePort;
  assert(['initialize','notifications/initialized','tools/list','resources/read','tools/call'].includes(msg.method));
  if (q) {
    assert(projects.includes(q.projectId));
    assert([draft,activate,submit,preview,select,status,receipt,validate,inspect,source,
      'lifecycle.base.inspect','lifecycle.instance.list','runtime.projects.list'].includes(q.operation));
    if (q.operation===preview) assert.equal(q.input.operation,draft);
    if (q.operation===submit) assert.equal(q.input.card.operation,draft);
    assert.equal(msg.params.name,q.requestId?'runtime_write':'runtime_read');
    if (q.requestId) {
      assert(!writes.has(q.requestId) && writes.size<9);
      writes.add(q.requestId);
    }
  }
  const headers = {authorization:'Bearer '+token};
  for (const k of ['content-type','accept','mcp-protocol-version']) if (req.headers[k]) headers[k]=req.headers[k];
  const response = await fetch(origin+'/mcp',{method:'POST',body:raw,headers,redirect:'error',signal:AbortSignal.timeout(12000)});
  let body = Buffer.from(await response.arrayBuffer());
  scan(body.toString());
  if (msg.method==='tools/list') {
    const obj = JSON.parse(body), original = obj.result.tools;
    if (mode==='text') {
      obj.result.tools=original.map(({_meta,...tool})=>tool);
      body=Buffer.from(JSON.stringify(obj));
    }
    definitions=obj.result.tools;
    log('tools',{tools:definitions,original,peer});
  }
  if (q) {
    assert.equal(response.status,200);
    const envelope = unpack(JSON.parse(body).result);
    const {operation,projectId:project} = q;
    const trace = response.headers.get('x-request-id'), result = envelope.result??null;
    assert(trace && !traces.has(trace) && trace===envelope.requestId);
    traces.add(trace);
    const requestId = q.requestId??q.input.requestId??null;
    if (q.requestId && !envelope.error) {
      assert.equal(result.requestId,requestId);
      assert.equal(result.principalId,principal);
      assert.equal(result.revision,q.expectedRevision+1);
      assert.equal(result.result.status,operation===activate?'BLOCKED':'DRAFT');
      assert.equal(result.result.activeRevisionId,null);
      assert.equal(result.result.executionAuthorized,false);
      assert.equal(result.result.releaseAuthorized,false);
      records.set(requestId,result);
    }
    if (operation===receipt) assert.deepEqual(result,records.get(requestId));
    if (operation===status) {
      assert.equal(result.serviceId,service.identity.serviceId);
      assert.equal(result.workspaceId,workspaceId);
      assert.equal(result.projectId,project);
    }
    if (operation===source) {
      const bytes=Buffer.from(result.data,'base64');
      assert.equal(result.nextOffset,null);
      assert.equal(result.totalBytes,bytes.length);
      assert.equal(result.sourceDigest,'sha256:'+sha(bytes));
      assert.deepEqual(bytes,fs.readFileSync(join(out,result.revisionId===records.get(id('initial')).result.revisionId?'initial.yaml':'fixed.yaml')));
    }
    if (operation===validate) {
      assert.equal(result.compilation.issues.length,q.input.yaml.includes('defaultBranch: isolated-testing')?0:1);
      assert.equal(result.ready,false);
      assert.equal(result.validationDigest,null);
    }
    const drop = operation===submit && requestId===id('drop');
    if (droppedPeer) assert.notEqual(peer,droppedPeer);
    const rawRequest=sanitize(raw), rawResponse=sanitize(body.toString());
    log('rpc',{rawRequest,rawResponse,operation,id:requestId,project,error:envelope.error?.code??null,trace,request:sha(rawRequest),
      response:sha(rawResponse),drop,peer,arguments:{...q,input:redact(q.input)},result:redact(result),http:response.status});
    if (drop) {
      assert(!droppedPeer && records.has(requestId) && !res.headersSent);
      droppedPeer=peer;
      req.socket.destroy();
      log('disconnect',{peer,headersSent:res.headersSent,destroyed:req.socket.destroyed});
      return;
    }
  }
  const outgoing = {connection:'close'};
  for (const k of ['content-type','x-request-id','mcp-protocol-version']) if (response.headers.has(k)) outgoing[k]=response.headers.get(k);
  res.writeHead(response.status,outgoing);
  res.end(body);
}
async function connect(channel) {
  if (client) await client.close();
  mode=channel;
  client = new Client({name:'isolated-test-'+channel,version:'1'},{capabilities:{}});
  await client.connect(new StreamableHTTPClientTransport(new URL(wire+'/'+channel+'/mcp'),
    {requestInit:{headers:{Authorization:'Bearer '+gateway},redirect:'error'}}));
  assert.equal(client.getServerVersion().version,subject.version);
  const tools=(await client.listTools()).tools;
  assert.deepEqual(tools,definitions);
  const reader=tools.find(t=>t.name==='runtime_read');
  if (channel==='text') assert(!reader._meta?.ui);
  else assert.equal(reader._meta.ui.resourceUri,widgetResource.uri);
}
async function exchange(q,expected=null) {
  if (failed) throw failed;
  const reply=await client.callTool({name:q.requestId?'runtime_write':'runtime_read',arguments:q});
  assert.equal(unpack(reply).error?.code??null,expected);
  return reply;
}
async function result(q,expected) { return unpack(await exchange(q,expected)).result; }
async function review(payload,expected=null) {
  const {projectId,...input}=payload;
  await result(query(select,projectId));
  const reply=await exchange(query(preview,projectId,input),expected);
  if (expected) return;
  const card=unpack(reply).result.card;
  assert.equal(card.requestId,input.requestId);
  assert.deepEqual(card.input,input.input);
  return {reply,card};
}

// Serve only a blank local frame host. The sandboxed card and the notification
// come directly from MCP. Each click is constrained to its expected RPC sequence.
async function mount(projectId,reply,card) {
  const page=await browser.newPage({viewport:{width:920,height:1750},serviceWorkers:'block'});
  page.setDefaultTimeout(15000);
  page.on('pageerror',error=>{failed=error;});
  page.on('console',line=>{try { scan(line.text()); } catch (error) { failed=error; }});
  const host=origin+'/isolated-card-host';
  await page.route('**/*',route=>route.request().url()===host
    ? route.fulfill({contentType:'text/html',body:'<!doctype html><body></body>'}) : route.abort());
  await page.goto(host);
  let pending=[];
  await page.exposeBinding('forward',async ({frame},params)=>{
    try {
      assert.equal(frame,page.mainFrame());
      const q=params.arguments;
      assert.equal(params.name,q.requestId?'runtime_write':'runtime_read');
      assert.deepEqual(q,pending.shift());
      return await exchange(q);
    } catch (error) {
      if (!failed && card?.requestId===id('drop') && params.arguments.operation===submit &&
          droppedPeer && records.has(card.requestId) && error.name==='TypeError') {
        log('interrupted',{name:error.name});
      } else failed=error;
      return null;
    }
  });
  await page.evaluate(({text,projectId,reply})=>{
    const frame=document.createElement('iframe');
    frame.sandbox='allow-scripts';
    frame.width='880'; frame.height='1700';
    window.addEventListener('message',async event=>{
      if (event.source!==frame.contentWindow || event.data?.jsonrpc!=='2.0') return;
      const {method,id,params}=event.data;
      const send=msg=>frame.contentWindow.postMessage({jsonrpc:'2.0',...msg},'*');
      if (method==='ui/initialize' && params.protocolVersion==='2026-01-26')
        send({id,result:{protocolVersion:params.protocolVersion}});
      if (method==='ui/notifications/initialized') {
        send({method:'ui/notifications/tool-input',params:{arguments:{projectId}}});
        send({method:'ui/notifications/tool-result',params:reply});
      }
      if (method==='tools/call') {
        const result=await window.forward(params);
        send(result?{id,result}:{id,error:{code:-32603,message:'Disconnected'}});
      }
    });
    frame.srcdoc=text;
    document.body.append(frame);
  },{text:widget,projectId,reply});
  const view=page.frameLocator('iframe');
  const field=name=>view.locator('#'+name);
  if (card) {
    await field('review').waitFor();
    const {schema,signature,...expected}=card;
    assert.deepEqual(JSON.parse(await field('action').textContent()),expected);
    assert(card.expiresAt>Date.now());
  }
  async function click(name,...planned) {
    pending=planned;
    await view.locator('[data-action="'+name+'"]').click();
    await view.locator('#project:enabled').waitFor();
    if (failed) throw failed;
    assert.deepEqual(pending,[]);
    const body=await view.locator('body').innerText();
    scan(body); assert(!body.includes('"signature"'));
    const note=await field('note').textContent(), scope=await field('scope').textContent();
    const requestId=await field('request').inputValue(), result=JSON.parse(await field('result').textContent()||'null');
    log('click',{name,note,scope,requestId,result});
    return {note,scope,requestId,result};
  }
  async function capture(label) {
    const png=await page.locator('iframe').screenshot({animations:'disabled'});
    const file=label+'.png';
    save(file,png);
    log('capture',{file,sha256:sha(png),bytes:png.length});
  }
  async function openEditor() {
    await view.locator('summary').filter({hasText:'项目配置与流程图'}).click();
    assert.equal(await field('source').inputValue(),'');
  }
  async function editor(expected) {
    const value=await field('source').inputValue();
    assert.equal(value,expected);
    log('editor',{sha256:sha(value),bytes:Buffer.byteLength(value)});
  }
  return {field,page,click,capture,openEditor,editor};
}

async function selection() {
  const reply=await exchange(query('runtime.projects.list',first));
  assert.deepEqual(unpack(reply).result.projects,[first,second].map(projectId=>({projectId,revision:0})));
  const view=await mount(first,reply);
  const dropdown=view.field('project');
  await dropdown.locator('option').nth(1).waitFor({state:'attached'});
  const options=await dropdown.locator('option').allTextContents();
  assert.deepEqual(options,[first,second]);
  const from=await dropdown.inputValue();
  assert.equal(from,first);
  await dropdown.selectOption({index:1});
  const to=await dropdown.inputValue();
  assert.equal(to,second);
  log('selection',{projects:options,from,to});
  const picked=await view.click('select',query(select,second),query(status,second),query('lifecycle.instance.list',second));
  assert.equal(picked.scope,second+' · r0');
  assert.deepEqual(picked.result.instances,[]);
  assert.equal(writes.size,0);
  await view.capture('selection');

  // A separate negative observation. Never follow a failed validation with an
  // automatic source click or count this as one of the two populated checks.
  caseId='UI-02';
  await view.openEditor();
  await view.editor('');
  const empty=await view.click('checkYaml',query(validate,second,{yaml:''}));
  assert.equal(empty.result.ready,false);
  assert.equal(empty.result.issues[0].code,'YAML_STRUCTURE');
  assert.equal(empty.result.issues[0].message,'INVALID_INPUT');
  await view.capture('empty');
  await view.page.close();
}

async function confirm(project,label,revision,yaml,interrupt=false) {
  const {reply,card}=await review(saveDraft(project,label,revision,yaml));
  const view=await mount(project,reply,card);
  const readback=[query(receipt,project,{requestId:card.requestId}),query(status,project)];
  let shown=await view.click('confirm',submission(card),...(interrupt?[]:readback));
  if (interrupt) {
    assert(droppedPeer && shown.note.includes(card.requestId));
    assert.equal(shown.requestId,card.requestId);
    await view.capture('interrupted');
    await connect('card');
    assert.equal((await result(query(status,project))).revision,1);
    shown=await view.click('receipt',...readback);
  }
  assert.equal(shown.requestId,card.requestId);
  assert.equal(shown.scope,project+' · r'+(revision+1));
  assert.deepEqual(shown.result,records.get(card.requestId));
  return view;
}

async function populated(label,revision,yaml) {
  role('draft.write');
  const view=await confirm(second,label,revision,yaml);
  const revisionId=records.get(id(label)).result.revisionId;
  await view.openEditor();
  const loaded=await view.click('source',query(inspect,second),query(source,second,{revisionId,offset:0}),query('lifecycle.base.inspect',second));
  assert.equal(loaded.note,'已回读并校验项目配置。');
  assert.equal(loaded.result.active,null);
  assert.equal(loaded.result.draft.id,revisionId);
  assert(yaml.trim());
  await view.editor(yaml);
  const checked=await view.click('checkYaml',query(validate,second,{yaml}));
  const expected=revision===0 ? ['config.implementation.defaultBranch','REQUIRED_FIELD'] : ['$','BINDINGS_UNAVAILABLE'];
  assert.deepEqual(checked.result.issues.map(issue=>[issue.path,issue.code]),[expected]);
  assert.equal(checked.result.ready,false);
  if (revision===2) await view.field('source').evaluate(el=>{
    el.scrollTop=Math.max(0,el.value.slice(0,el.value.indexOf('defaultBranch:')).split('\n').length-3)*parseFloat(getComputedStyle(el).lineHeight);
  });
  await view.capture(label);
  await view.page.close();
  return revisionId;
}

// Derive synthetic bindings from this candidate's own publisher schema. No
// provider, instance, active lifecycle or external credential is configured.
function lifecycle(projectId) {
  const {base,pin}=loadPublisherBase(), data={};
  for (const {id,path,providers,type,rules} of base.fields) {
    if (!providers.includes('github')) continue;
    let value=rules.fixed;
    if (value===undefined) switch (type) {
      case 'string': case 'slug': value='synthetic-fixture'; break;
      case 'version': value='1.0.0'; break;
      case 'digest': value=valueDigest({synthetic:path}); break;
      case 'bindingRef': value='binding:synthetic/'+id.toLowerCase(); break;
      case 'credentialRef': value='credential:synthetic/'+id.toLowerCase(); break;
      case 'repositoryPath': value='.github/workflows/test.yml'; break;
      case 'httpsOrigin': value='https://synthetic.invalid'; break;
      case 'enum': value=rules.values[0]; break;
      case 'integer': value=rules.minimum; break;
      case 'stringList': value=[...(rules.contains??rules.values.slice(0,1))]; break;
      case 'bindingList': value=['binding:synthetic/'+id.toLowerCase()]; break;
      case 'pathList': value=['README.md']; break;
      default: throw Error('Unhandled fixture field '+path);
    }
    const parts=path.split('.');
    let parent=data;
    for (const part of parts.slice(0,-1)) parent=parent[part]??={};
    parent[parts.at(-1)]=value;
  }
  data.extends={...pin};
  data.projectId=projectId;
  data.config.implementation.provider='github';
  data.config.publication.channel='github-release';
  for (const owner of ['ontology','harness']) data.assets[owner].projectId=projectId;
  return data;
}

async function drafts() {
  const data=lifecycle(second);
  data.config.implementation.defaultBranch='isolated-testing';
  const fixed=stringify(data,{lineWidth:0});
  delete data.config.implementation.defaultBranch;
  const initial=stringify(data,{lineWidth:0});
  assert.equal(fixed.replace('    defaultBranch: isolated-testing\n',''),initial);
  assert.deepEqual(compileLifecycle(initial,second).issues.map(i=>i.code),['REQUIRED_FIELD']);
  assert(compileLifecycle(fixed,second).valid);
  save('initial.yaml',initial);
  save('fixed.yaml',fixed);
  const revisionId=await populated('initial',0,initial);
  role('definition.activate');
  const blocked=await result({...query(activate,second,{revisionId,validationDigest:null}),requestId:id('deny'),expectedRevision:1});
  assert.equal(blocked.result.revisionId,revisionId);
  assert.deepEqual(blocked.result.issues.map(i=>i.code),['REQUIRED_FIELD']);
  await populated('fixed',2,fixed);
}

async function recovery() {
  caseId='UI-11';
  role('draft.write');
  const view=await confirm(dropProject,'drop',0,undefined,true);
  await view.capture('drop');
  await view.page.close();
  const expired=await review(saveDraft(dropProject,'expiry',1));
  log('wait',{expiresAt:expired.card.expiresAt});
  await sleep(300200);
  assert(Date.now()>expired.card.expiresAt);
  await result(submission(expired.card),'CARD_EXPIRED');
  assert.equal((await result(query(status,dropProject))).revision,1);
  const switched=await review(saveDraft(dropProject,'scope',1));
  await result(query(select,first));
  await result(submission(switched.card),'CARD_SCOPE');
  assert.equal((await result(query(status,dropProject))).revision,1);
}

async function compare() {
  caseId='UI-09';
  const view=await confirm(parity,'allow',0);
  await view.capture('allow');
  await view.page.close();
  role();
  await review(saveDraft(parity,'forbid',1),'FORBIDDEN');
  await connect('text');
  role('draft.write');
  await result(saveDraft(parity,'text',1));
  role();
  await result(saveDraft(parity,'readonly',2),'FORBIDDEN');
  assert.equal((await result(query(status,parity))).revision,2);
  assert.equal(records.get(id('allow')).requestDigest,records.get(id('text')).requestDigest);
}

function stopped(url) {
  return new Promise(resolve=>{
    const socket=createConnection({host:'127.0.0.1',port:Number(new URL(url).port)});
    socket.setTimeout(2500);
    socket.on('error',error=>resolve(error.code==='ECONNREFUSED'));
    const active=()=>{socket.destroy(); resolve(false);};
    socket.once('connect',active);
    socket.once('timeout',active);
  });
}

let chromiumVersion;
const cleanup={};
try {
  role();
  service=await startRuntimeServer({workspaceId,stateRoot,port:0});
  origin=service.url;
  assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
  proxy=http.createServer((req,res)=>forward(req,res).catch(error=>{failed=error; res.destroy();}));
  await new Promise((resolve,reject)=>proxy.once('error',reject).listen(0,'127.0.0.1',resolve));
  wire='http://127.0.0.1:'+proxy.address().port;
  await connect('card');
  widget=(await client.readResource({uri:widgetResource.uri})).contents[0].text;
  assert.equal(widget,readWidgetResource(widgetResource.uri).text);
  const {PATH,HOME,TMPDIR,LANG}=process.env;
  browser=await chromium.launch({headless:true,timeout:15000,env:{PATH,HOME,TMPDIR,LANG},
    args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']});
  chromiumVersion=browser.version();
  await selection();
  await drafts();
  await recovery();
  await compare();
  if (failed) throw failed;
  assert.equal(writes.size,9);
  assert.equal(records.size,6);
} finally {
  const closed=await Promise.allSettled([
    browser?.close(),client?.close(),service?.close(),
    proxy?.listening ? new Promise(resolve=>proxy.close(resolve)) : undefined,
  ]);
  if (fs.existsSync(auth)) fs.unlinkSync(auth);
  assert(closed.every(item=>item.status==='fulfilled'));
  cleanup.authRemoved=!fs.existsSync(auth);
  cleanup.serviceClosed=!!service && await stopped(origin);
  cleanup.browserClosed=!browser?.isConnected();
  cleanup.proxyClosed=!proxy?.listening && !!wire && await stopped(wire);
}
assert(Object.values(cleanup).every(Boolean));
verifyPackage();
assert.equal(driverSha256,pin(import.meta.filename));
// Runtime has closed its writer. An immutable reader must not recreate WAL or SHM.
assert.deepEqual(fs.readdirSync(stateRoot).sort(),['service.sqlite','writer-lock.sqlite']);
const ledger=pathToFileURL(join(stateRoot,'service.sqlite')).href+'?mode=ro&immutable=1';
const db=new DatabaseSync(ledger,{readOnly:true});
try {
  assert.equal(db.prepare('PRAGMA integrity_check').get().integrity_check,'ok');
  for (const table of ['receipts','audit','events']) assert.equal(db.prepare('SELECT count(*) AS n FROM '+table).get().n,6);
} finally { db.close(); }
const files={};
for (const file of fs.readdirSync(out,{recursive:true})) {
  if (file==='state') continue;
  const meta=fs.lstatSync(join(out,file));
  assert(meta.isFile() && meta.nlink===1 && (meta.mode & 0o777)===0o600);
  files[file]=pin(join(out,file));
}
const summary={subject,driverSha256,workspaceId,serviceId:service.identity.serviceId,origin,proxy:wire,
  chromium:chromiumVersion,widgetSha256:sha(widget),desktop:false,passed:true,cleanup,files};
save('summary.json',JSON.stringify(summary,null,2)+'\n');
console.log(JSON.stringify(summary));
