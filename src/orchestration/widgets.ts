import { createHash, createHmac, randomBytes, randomUUID, timingSafeEqual } from 'node:crypto';
import { containsInlineSecret } from '../lifecycle/compiler.js';
import { canonical, exact, record, reject, slug, string } from '../server/errors.js';
import { authorize, type Permission, type Principal } from '../server/security.js';
import { requireDigest } from './host-delegation.js';
import { modelDataClasses, validateRole } from './profiles.js';

const actions = new Map<string,Permission>([
  ['lifecycle.draft.save','draft.write'],
  ['lifecycle.definition.activate','definition.activate'],
  ['lifecycle.definition.save-and-activate','definition.activate'],
  ['lifecycle.instance.create','execution.request'],
  ['lifecycle.authority.record','decision.record'],
  ['orchestration.retrospective.create','execution.request'],
  ['orchestration.adjustment.propose','execution.request'],
  ['orchestration.adjustment.decide','decision.record'],
  ['orchestration.profile.test','execution.request'],
  ['orchestration.profile.save','execution.request'],
  ['orchestration.workflow.save','draft.write'],
  ['orchestration.workflow.activate','definition.activate'],
  ['orchestration.run.start','execution.request'],
  ['orchestration.run.control','execution.request'],
  ['orchestration.task.prepare','execution.request'],
  ['orchestration.task.reconcile','execution.request'],
]);

function checkAction(actor:Principal,projectId:string,operation:string,data:Record<string,unknown>,now:number) {
  const permission = actions.get(operation);
  if (!permission) reject('CARD_OPERATION','Use a supported management action',403);
  authorize(actor,projectId,permission,now);
  if (operation === 'lifecycle.definition.save-and-activate') authorize(actor,projectId,'draft.write',now);
  const serialized = canonical(data);
  if (containsInlineSecret(serialized) || (typeof data.yaml === 'string' && containsInlineSecret(data.yaml)) ||
      /"(?:authorization|api[_-]?key|passphrase|privateKey|clientSecret|accessToken|refreshToken)"\s*:/i.test(serialized))
    reject('INLINE_SECRET','Only protected credential references are allowed');
  if (operation === 'orchestration.profile.test' || operation === 'orchestration.profile.save') {
    exact(data,['role','scope','checkId','bindingDigest'],['method']);
    if (data.method!==undefined && data.method!=='GET_MODEL' && data.method!=='PAID_ECHO')
      reject('PROFILE_METHOD','Select a supported connection check');
    slug(data.checkId);
    requireDigest(data.bindingDigest);
    if (validateRole(data.role).route!=='opencode') reject('MODEL_ROLE','Select a registered model role');
    const scope=record(data.scope);
    exact(scope,['dataClasses','reservedCostMicros']);
    modelDataClasses(scope.dataClasses);
    if (scope.reservedCostMicros!==null &&
        (!Number.isSafeInteger(scope.reservedCostMicros) || Number(scope.reservedCostMicros)<1))
      reject('MODEL_BUDGET','Use a positive reservation or null');
  }
  if (operation === 'orchestration.retrospective.create') {
    exact(data,['instanceId']);
    slug(data.instanceId);
  }
  if (operation === 'orchestration.adjustment.propose') {
    exact(data,['instanceId','reportId'],['action']);
    slug(data.instanceId);
    slug(data.reportId);
    if (data.action!==undefined && data.action!=='PRIORITIZE_INDEPENDENT')
      reject('CARD_OPERATION','Use the project review process for a change of scope');
  }
  if (operation === 'orchestration.adjustment.decide') {
    exact(data,['instanceId','proposalId','expectedDigest','decision']);
    slug(data.instanceId);
    slug(data.proposalId);
    requireDigest(data.expectedDigest);
    if (data.decision!=='APPROVE' && data.decision!=='REJECT')
      reject('CARD_DECISION','Review the specific adjustment before deciding');
  }
  if (operation === 'lifecycle.authority.record') {
    exact(data,['kind','subject','reviewDigest','decision','evidenceRef']);
    const subject = record(data.subject);
    if (data.kind !== 'release' || (data.decision !== 'APPROVE' && data.decision !== 'REJECT'))
      reject('CARD_DECISION','Use the reviewed release candidate and explicit decision');
    exact(subject,['instanceId','candidateDigest','expiresAt']);
    slug(subject.instanceId);
    requireDigest(subject.candidateDigest);
    requireDigest(data.reviewDigest);
    string(data.evidenceRef,8192);
    const expires = Date.parse(string(subject.expiresAt,64));
    if (!(expires > now)) reject('CARD_EXPIRED','The reviewed subject has expired',409);
    return expires;
  }
  return Date.parse(actor.expiresAt);
}

// This per-service signature binds what the user inspected. It is neither a
// credential nor approval evidence. Restart invalidates outstanding forms.
// The real operation always goes through the normal authenticated dispatcher.
export function createWidgetService() {
  const key = randomBytes(32);
  const selections = new Map<string,{revision:number; projectId:string; nonce:string}>();
  function current(actor:Principal,projectId:string,now:number) {
    authorize(actor,projectId,'read',now);
    if (!Number.isSafeInteger(now) || now < 0 || !Number.isFinite(Date.parse(actor.expiresAt)))
      reject('CARD_EXPIRED','Check the current principal and clock',403);
  }
  function select(actor:Principal,projectId:string,now=Date.now()) {
    current(actor,projectId,now);
    selections.set(actor.id,{revision:actor.revision,projectId,nonce:randomUUID()});
    return {projectId,selected:true};
  }
  function sign(actor:Principal,projectId:string,body:unknown) {
    const context = selections.get(actor.id);
    if (!context || context.revision !== actor.revision || context.projectId !== projectId)
      reject('CARD_SCOPE','Select the current project before reviewing this action',403);
    return createHmac('sha256',key).update(canonical({context,principalId:actor.id,body})).digest();
  }
  function preview(actor:Principal,projectId:string,input:Record<string,unknown>,revision:number,now=Date.now()) {
    current(actor,projectId,now);
    exact(input,['operation','input','requestId','expectedRevision']);
    if (input.expectedRevision !== revision || !Number.isSafeInteger(revision) || revision < 0)
      reject('CARD_STALE','Reload the project revision',409);
    const operation = string(input.operation), data = record(input.input), requestId = slug(input.requestId);
    const expiresAt = Math.min(now+300000, Date.parse(actor.expiresAt),checkAction(actor,projectId,operation,data,now));
    const body = {schema:'runtime-action-card/v1',projectId,operation,input:structuredClone(data),
      requestId,expectedRevision:revision,expiresAt};
    return {card:{...body,signature:sign(actor,projectId,body).toString('hex')}};
  }
  function submit(actor:Principal,projectId:string,input:Record<string,unknown>,requestId:string,
                  expectedRevision:number,revision:number,now=Date.now()) {
    current(actor,projectId,now);
    exact(input,['card']);
    const card = record(input.card);
    exact(card,['schema','projectId','operation','input','requestId','expectedRevision','expiresAt','signature']);
    const {signature,...body} = card;
    if (body.schema !== 'runtime-action-card/v1' || projectId !== body.projectId || requestId !== body.requestId ||
        expectedRevision !== body.expectedRevision || typeof signature !== 'string' || !/^[0-9a-f]{64}$/.test(signature) ||
        !timingSafeEqual(sign(actor,projectId,body),Buffer.from(signature,'hex')))
      reject('CARD_SCOPE','Card context or reviewed action changed',403);
    if (Number(body.expiresAt) <= now) reject('CARD_EXPIRED','Review the current action again',409);
    if (revision !== expectedRevision)
      reject('CARD_STALE','Read the original receipt and review the current project revision',409);
    const operation = string(body.operation), data = record(body.input);
    checkAction(actor,projectId,operation,data,now);
    return {projectId,operation,input:structuredClone(data),requestId,expectedRevision};
  }
  return {select,preview,submit};
}

// MCP Apps 2026-01-26. No browser credentials, external connections or
// executable content from a project. Only the embedding host may send RPC.
export const widgetResource = {
  uri:'ui://evopilot-runtime/workflow-v1.html', name:'EvoPilot Runtime', mimeType:'text/html;profile=mcp-app',
  _meta:{ui:{prefersBorder:true,csp:{connectDomains:[],resourceDomains:[],frameDomains:[],baseUriDomains:[]}}},
};
export const widgetMeta = {ui:{resourceUri:widgetResource.uri}};

// A controlled graph edit changes exactly one existing simple scalar in an
// ordinary block mapping. Preserve comments, unknown keys and original line
// endings byte-for-byte. Refuse ambiguous YAML and leave it to the source editor.
export function editWorkflowBranch(source:string,branch:string):string {
  const ambiguous = () => { throw new Error('UNSUPPORTED_YAML_EDIT'); };
  if (!/^[a-zA-Z0-9][a-zA-Z0-9./_-]{0,127}$/.test(branch) || branch.includes('..') ||
      /^(?:---|\.\.\.|%|\t)|[&*!][a-zA-Z0-9]/m.test(source)) ambiguous();
  const lines = source.split('\n');
  const stack:string[] = [];
  let matches = 0;
  for (let i=0; i<lines.length; i++) {
    const line = lines[i];
    if (/^\s*(?:#|$)/.test(line)) continue;
    const match = /^( *)([a-zA-Z0-9_-]+):(?=\s|$)/.exec(line);
    if (!match) {
      if (!line.startsWith(' ') || line.startsWith('\t')) ambiguous();
      continue;
    }
    const level = match[1].length / 2;
    if (!Number.isInteger(level) || level > stack.length) ambiguous();
    stack.length = level;
    stack.push(match[2]);
    if (stack.join('.') !== 'config.implementation.defaultBranch') continue;
    const scalar = /^( +defaultBranch: +)(?:[a-zA-Z0-9./_-]+|"[a-zA-Z0-9./_-]+"|'[a-zA-Z0-9./_-]+')([ ]*(?:#[^\r]*)?\r?)$/.exec(line);
    if (!scalar) return ambiguous();
    lines[i] = scalar[1]+JSON.stringify(branch)+scalar[2];
    matches++;
  }
  if (matches !== 1) ambiguous();
  return lines.join('\n');
}

function mountWidget(editBranch:typeof editWorkflowBranch) {
  type Data = Record<string,unknown>;
  const data = (v:unknown):Data => v && typeof v === 'object' && !Array.isArray(v) ? v as Data : {};
  const el = (id:string) => document.getElementById(id)!;
  const field = (id:string) => el(id) as HTMLInputElement;
  const get = (id:string) => field(id).value.trim();
  const set = (id:string,value:string) => {field(id).value = value;};
  const note = (message:string) => {el('note').textContent = message;};
  const show = (result:unknown) => {el('result').textContent = JSON.stringify(result,null,2);};
  const projects = el('project') as HTMLSelectElement;
  const options = (ids:string[]) => projects.replaceChildren(...ids.map(id => new Option(id,id)));
  let selected = '', anchor = '', origin = '', revision = -1, draftRevision = 0, pending = '';
  let card:Data|null = null, busy = false, seq = 1;
  let adjustment:Data|null = null;
  function forgetAdjustment() {
    adjustment = null;
    el('proposal').textContent = '';
    el('adjustment').hidden = true;
  }
  const rpc = new Map<number,{resolve:(result:Data)=>void; reject:(error:Error)=>void}>();
  const send = (msg:Data) => window.parent.postMessage({jsonrpc:'2.0',...msg},origin && origin !== 'null' ? origin : '*');
  const unpack = (msg:Data) => {
    const text = Array.isArray(msg.content) && msg.content.find(c => c.type === 'text')?.text;
    if (!text) throw new Error('INVALID_RESPONSE');
    const payload = JSON.parse(text);
    if (msg.isError || payload.error) throw new Error(payload.error?.code ?? 'BLOCKED');
    return payload.result;
  };
  async function tool(operation:string,input:Data={},write?:Data,projectId=selected,timeout=30000) {
    if (!projectId || !origin) throw new Error('SELECT_PROJECT');
    const id = ++seq;
    const result = new Promise<Data>((resolve,reject) => {
      rpc.set(id,{resolve,reject});
      setTimeout(() => {
        if (rpc.delete(id)) reject(new Error('RECEIPT_REQUIRED'));
      },timeout);
    });
    send({id,method:'tools/call',params:{name:write?'runtime_write':'runtime_read',
      arguments:{projectId,operation,input,...write}}});
    return unpack(await result);
  }
  function clearReview() {
    card = null;
    el('review').hidden = true;
    el('action').textContent = '';
    el('profileReview').textContent = '';
    el('confirm').textContent = '确认提交';
  }
  function review(value:Data) {
    if (value.projectId !== selected) throw new Error('CARD_SCOPE');
    card = value;
    el('action').textContent = JSON.stringify({projectId:selected,operation:card.operation,input:card.input,
      requestId:card.requestId,expectedRevision:card.expectedRevision,expiresAt:card.expiresAt},null,2);
    el('review').hidden = false;
    note('核对范围、内容与有效期。确认只会提交当前请求。');
  }
  async function preview(operation:string,input:Data,profile?:Data) {
    if (pending) throw new Error('RECEIPT_REQUIRED');
    const requestId = 'card-'+Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('');
    const result = await tool('runtime.card.preview',{operation,input,expectedRevision:revision,requestId});
    if (profile) {
      // MCP orders object keys canonically. Compare the entire form, including
      // the chosen method, without depending on the editor's property order.
      const ordered = (v:unknown) => JSON.stringify(v,(_,item)=>item && typeof item==='object' && !Array.isArray(item)
        ? Object.fromEntries(Object.keys(item).sort().map(k=>[k,item[k]])) : item);
      const reviewed=result.card;
      if (reviewed.operation!==operation || reviewed.requestId!==requestId || reviewed.expectedRevision!==revision ||
          ordered(reviewed.input)!==ordered(input)) throw new Error('CARD_SCOPE');
      const {provider,model,observedModel}=profile;
      if (![provider,model,observedModel].every(id=>typeof id==='string' && id)) throw new Error('MODEL_CHANGED');
      const paid=input.method==='PAID_ECHO',save=operation==='orchestration.profile.save';
      const details=save?'仅保存已验证的配置引用，不发送模型请求。':
        paid?'短消息回显可能计费，费用未知，无人民币硬上限。仅 1 次 POST，最多 64 个输出 token，最多 45 秒。仅回显随机串，不发送项目内容，不调用工具。':
        '免费查询模型元数据，仅 1 次 GET，不生成内容。';
      el('profileReview').textContent='供应商 '+provider+' · 请求模型 '+model+' · 已核实模型 '+observedModel+'。'+details+
        '不会自动重试或切换模式、模型。测试和保存均不授予执行权限。';
      if (paid && !save) el('confirm').textContent='确认测试（可能计费）';
    } else if (result.card.operation==='orchestration.profile.test' || result.card.operation==='orchestration.profile.save') {
      throw new Error('REVIEW_REQUIRED');
    }
    review(result.card);
  }
  const graph = (nodes:unknown) => {
    el('graph').replaceChildren();
    if (!Array.isArray(nodes)) return;
    for (const node of nodes) {
      const part = document.createElement('li');
      const parents = node.dependsOn ?? node.requires;
      part.textContent = (parents?.length ? parents.join(' + ')+' → ' : '')+node.id;
      el('graph').append(part);
    }
  };
  async function refresh() {
    const status = await tool('runtime.status');
    if (status.projectId !== selected || !Number.isSafeInteger(status.revision)) throw new Error('CARD_SCOPE');
    revision = status.revision;
    el('scope').textContent = selected+' · r'+revision;
  }
  async function fetchSource() {
    const info = await tool('lifecycle.definition.inspect');
    const summary = info.draft ?? info.active;
    if (!summary) return show(await tool('lifecycle.base.inspect'));
    const {id,sourceDigest} = summary;
    if (typeof id !== 'string' || !id || typeof sourceDigest !== 'string' || !/^sha256:[a-f0-9]{64}$/.test(sourceDigest))
      throw new Error('INVALID_RESPONSE');
    const pageSize = 32768;
    let bytes:Uint8Array<ArrayBuffer>|undefined;
    let offset = 0;
    for (;;) {
      const page = await tool('lifecycle.definition.source.read',{revisionId:id,offset});
      // The service returns a continuation cursor. An offset echo is optional.
      if (page.revisionId !== id || page.sourceDigest !== sourceDigest ||
          (Object.hasOwn(page,'offset') && page.offset !== offset)) throw new Error('SOURCE_CHANGED');
      if (!Number.isSafeInteger(page.totalBytes) || page.totalBytes < 0 || page.totalBytes > 262144 ||
          page.encoding !== 'base64' || typeof page.data !== 'string' || page.data.length > 4*Math.ceil(pageSize/3))
        throw new Error('INVALID_RESPONSE');
      bytes ??= new Uint8Array(page.totalBytes);
      if (page.totalBytes !== bytes.length) throw new Error('SOURCE_CHANGED');
      const chunk = atob(page.data);
      const end = offset + chunk.length;
      if (chunk.length > pageSize || btoa(chunk) !== page.data || end > bytes.length ||
          (!chunk.length && bytes.length) || page.nextOffset !== (end === bytes.length ? null : end))
        throw new Error('INVALID_RESPONSE');
      for (let i=0; i<chunk.length; i++) bytes[offset+i] = chunk.charCodeAt(i);
      if (page.nextOffset === null) break;
      offset = end;
    }
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256',bytes));
    const hex = Array.from(hash,b=>b.toString(16).padStart(2,'0')).join('');
    if ('sha256:'+hex !== sourceDigest) throw new Error('SOURCE_CHANGED');
    // A multi-byte character may span pages. Decode only after byte verification.
    const source = new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(bytes);
    const base = await tool('lifecycle.base.inspect');
    graph(base.stages);
    set('source',source);
    show(info);
    note('已回读并校验项目配置。');
  }
  async function receipt() {
    const requestId = pending || get('request');
    const result = await tool('runtime.receipt.read',{requestId});
    if (result.requestId !== requestId || result.projectId !== selected) throw new Error('CARD_SCOPE');
    pending = '';
    await refresh();
    show(result);
    note(result.result?.status==='UNRESOLVED' && result.operation==='orchestration.profile.test'
      ? '已回读原始请求。请查看连接结果，未核清时仅对账，不要重发。' : '已回读原始回执。');
  }
  async function execute(action:string) {
    if (action === 'confirm') {
      if (!card || card.projectId !== selected || pending || Number(card.expiresAt) <= Date.now())
        throw new Error('CARD_EXPIRED');
      const reviewed = card;
      const paidTest=reviewed.operation==='orchestration.profile.test' && data(reviewed.input).method==='PAID_ECHO';
      forgetAdjustment();
      clearReview();
      pending = String(reviewed.requestId);
      set('request',pending);
      note('正在提交。若断连，请按原请求 ID 回读。');
      try {
        await tool('runtime.card.submit',{card:reviewed},{requestId:pending,expectedRevision:reviewed.expectedRevision},
          selected,paidTest?55000:30000);
      } catch (error) {
        if (error instanceof Error && (['CARD_SCOPE','CARD_EXPIRED','CARD_STALE'].includes(error.message) ||
          (['orchestration.profile.test','orchestration.profile.save'].includes(String(reviewed.operation)) &&
            ['BINDING_REQUIRED','PROFILE_GRANT','PROFILE_CHECK','MODEL_CHANGED','RECONCILE_REQUIRED',
              'REVISION_CONFLICT','FORBIDDEN','MODEL_BUDGET','MODEL_PROTOCOL','MODEL_AUTHORITY',
              'MODEL_CREDENTIAL','MODEL_SCOPE'].includes(error.message)))) {
          // Expiry or revocation can occur after the paid intent was recorded.
          // Read that original request before clearing a refused submission.
          if (paidTest) {
            try {
              await receipt();
              return note(error.message+' · 已登记原始请求。请查看连接结果，未核清时仅对账，不要重发。');
            }
            catch (readError) {
              if (readError instanceof Error && readError.message==='NOT_FOUND') pending='';
            }
          } else pending = '';
        }
        throw error;
      }
      await receipt();
      if(reviewed.operation==='orchestration.profile.test'){
        const {role,scope,checkId,bindingDigest,method='GET_MODEL'}=data(reviewed.input);
        const info=await tool('orchestration.profile.inspect',{role,scope});
        if(info.bindingDigest!==bindingDigest || info.connection?.checkId!==checkId ||
           info.connection.requestId!==reviewed.requestId || (info.connection.method??'GET_MODEL')!==method)
          throw new Error('PROFILE_CHANGED');
        show(info);
        note(info.connection.status==='VERIFIED'?(paidTest?'短消息回显已核实，费用未知。可单独保存配置引用。':'模型元数据已核实，可保存配置引用。'):
          info.connection.status==='REJECTED'?'连接未通过，请检查配置与权限。':'检查未核清。请保留回执，不要重发。');
      }
      return;
    }
    clearReview();
    if (action !== 'rejectPlan' && action !== 'approvePlan') forgetAdjustment();
    if (action === 'dismiss') return note('已暂缓，未提交请求。');
    if (action === 'receipt') return receipt();
    if (action === 'list') {
      if (pending) throw new Error('RECEIPT_REQUIRED');
      const visible:string[] = [];
      let cursor:string|null = null;
      do {
        const page = await tool('runtime.projects.list',cursor?{cursor}:{},undefined,anchor);
        visible.push(...page.projects.map((p:Data) => p.projectId));
        cursor = page.nextCursor;
      } while (cursor && visible.length < 1000);
      options(visible);
      return;
    }
    if (action === 'select') {
      if (pending) throw new Error('RECEIPT_REQUIRED');
      const project = projects.value;
      const result = await tool('runtime.card.select',{},undefined,project);
      if (result.projectId !== project || !result.selected) throw new Error('CARD_SCOPE');
      selected = project;
      revision = -1;
      draftRevision = 0;
      for (const input of document.querySelectorAll('textarea,input')) (input as HTMLInputElement).value = '';
      field('automatic').checked = false;
      set('choice','');
      set('control','PAUSE');
      set('profileMethod','GET_MODEL');
      graph([]);
      show({});
      await refresh();
      show(await tool('lifecycle.instance.list'));
      note('已选择项目。请先回读，再修改。');
      return;
    }
    if (!selected || projects.value !== selected) throw new Error('SELECT_PROJECT');
    const instanceId = get('instance');
    switch (action) {
      case 'reload': await refresh(); return show(await tool('orchestration.budget.inspect'));
      case 'source': return fetchSource();
      case 'branch': set('source',editBranch(field('source').value,get('branch'))); return note('本地已修改默认分支，请校验完整 YAML。');
      case 'saveYaml': return preview('lifecycle.draft.save',{yaml:field('source').value});
      case 'checkYaml':
      case 'activateYaml': {
        const yaml = field('source').value;
        const check = await tool('lifecycle.definition.validate',{yaml});
        graph(check.compilation?.effective?.nodes);
        show({ready:check.ready,issues:check.issues,semanticDigest:check.compilation?.effective?.semanticDigest});
        if (action === 'activateYaml' && check.ready)
          await preview('lifecycle.definition.save-and-activate',{yaml,validationDigest:check.validationDigest});
        return;
      }
      case 'team': {
        const team = await tool('orchestration.workflow.inspect');
        draftRevision = team.draft?.revision ?? 0;
        set('workflow',JSON.stringify(team.draft?.input ?? {},null,2));
        set('workflowDigest',team.active?.digest ?? '');
        return show({draftRevision,missing:team.draft?.missing,active:team.active?.digest});
      }
      case 'testProfile':
      case 'saveProfile':
      case 'profile': {
        const role = JSON.parse(get('workflow')).roles.find((r:Data) => r.id === get('role'));
        if (!role || role.route !== 'opencode' ||
            Object.keys(role).some(k=>!['id','route','profileId','tools','paths','reasoning'].includes(k)))
          throw new Error('MODEL_ROLE');
        const scope = {dataClasses:get('classes').split(',').map(x => x.trim()).filter(Boolean),
          reservedCostMicros:get('cost') ? Number(get('cost')) : null};
        const current=await tool('orchestration.profile.inspect',{role,scope});
        if(action==='profile')return show(current);
        const checkId=get('checkId'),method=get('profileMethod');
        if(!/^[a-z0-9][a-z0-9-]{0,63}$/.test(checkId) || /^(sk-|glpat-).{16,}/.test(checkId))
          throw new Error('PROFILE_CHECK_ID');
        if(method!=='GET_MODEL' && method!=='PAID_ECHO')throw new Error('PROFILE_METHOD');
        const last=current.connection;
        if(action==='saveProfile' && (last?.status!=='VERIFIED' || last.checkId!==checkId ||
            (last.method??'GET_MODEL')!==method || last.bindingDigest!==current.bindingDigest || last.expiresAt<=Date.now()))
          throw new Error('PROFILE_CHECK');
        return preview(action==='testProfile'?'orchestration.profile.test':'orchestration.profile.save',
          {role,scope,checkId,bindingDigest:current.bindingDigest,...(method==='PAID_ECHO'?{method}:{})},current);
      }
      case 'saveTeam': return preview('orchestration.workflow.save',{draftRevision,workflow:JSON.parse(get('workflow'))});
      case 'diff':
      case 'activateTeam': {
        const validated = await tool('orchestration.workflow.validate');
        show({diff:validated.diff,effective:validated.effective});
        if (action === 'activateTeam') await preview('orchestration.workflow.activate',{validationDigest:validated.validationDigest});
        return;
      }
      case 'start': return preview('orchestration.run.start',{instanceId,workflowDigest:get('workflowDigest'),
        permitDigest:get('permit'),automatic:field('automatic').checked});
      case 'status': return show(await tool('orchestration.run.inspect',{instanceId}));
      case 'memory': return show(await tool('orchestration.memory.search',instanceId?{instanceId}:{}));
      case 'lessons': return show(await tool('orchestration.lesson.search',instanceId?{instanceId}:{}));
      case 'report': return show(await tool('orchestration.retrospective.read',{instanceId}));
      case 'createReport': return preview('orchestration.retrospective.create',{instanceId});
      case 'plan':
      case 'proposePlan': {
        const latest = action==='plan' ? await tool('orchestration.retrospective.read',{instanceId}) : null;
        const proposalId = latest?.adjustment?.id;
        const view = await tool('orchestration.adjustment.preview',{instanceId,...(proposalId?{proposalId}:{})});
        if (view.projectId!==selected || view.instanceId!==instanceId || typeof view.reportId!=='string' ||
            (proposalId && view.proposalId!==proposalId) ||
            !Array.isArray(view.priority) || !Array.isArray(view.blocked) || !Array.isArray(view.unknown))
          throw new Error('INVALID_RESPONSE');
        show(view);
        if (action==='proposePlan') {
          if (view.proposalId || view.action!=='PRIORITIZE_INDEPENDENT') throw new Error('PROJECT_REVIEW_REQUIRED');
          return preview('orchestration.adjustment.propose',{instanceId,reportId:view.reportId,action:view.action});
        }
        if (!view.proposalId || view.status!=='PENDING_DECISION') {
          return note('当前没有待决定的提案。请核对下方状态与效果。');
        }
        if (typeof view.digest!=='string' || !/^sha256:[a-f0-9]{64}$/.test(view.digest))
          throw new Error('INVALID_RESPONSE');
        if (!Number.isSafeInteger(view.expiresAt) || Number(view.expiresAt)<=Date.now())
          throw new Error('CARD_EXPIRED');
        adjustment = view;
        const labels:Record<string,string> = {PRIORITIZE_INDEPENDENT:'优先处理独立任务',CHANGE_ACCEPTANCE:'变更验收要求',
          INCREASE_COST:'增加费用',CHANGE_ROLE:'变更角色',CHANGE_BASE:'修改 Base',RELEASE:'发布'};
        el('proposal').textContent = JSON.stringify({项目:selected,实例:instanceId,报告:view.reportId,
          提案:view.proposalId,摘要:view.digest,变更:labels[String(view.action)]??view.action,原顺序:view.previousPriority??view.before??'未记录',
          提议顺序:view.priority,阻塞:view.blocked,待核对:view.unknown,
          影响:view.impact==='ADVISORY_ONLY'?'仅供审议，不执行变更':view.impact==='SCHEDULING_ONLY'?'仅调整任务顺序':'待核对',
          回退:view.rollback==='RESTORE_ORDER'?'恢复原顺序':view.rollback==='NO_EFFECT'?'无执行效果':'待核对',
          额外费用微单位:view.additionalCostMicros,新增授权数:view.additionalGrants,
          失效时间:new Date(Number(view.expiresAt)).toISOString()},null,2);
        el('adjustment').hidden = false;
        el('allowPlan').hidden = !view.applicable || view.action!=='PRIORITIZE_INDEPENDENT';
        return note('核对差异和影响后选择决定，下一步还需确认提交。');
      }
      case 'rejectPlan':
      case 'approvePlan': {
        if (!adjustment || adjustment.instanceId!==instanceId || Number(adjustment.expiresAt)<=Date.now() ||
            (action==='approvePlan' && (!adjustment.applicable || adjustment.action!=='PRIORITIZE_INDEPENDENT')))
          throw new Error('REVIEW_REQUIRED');
        const {proposalId,digest} = adjustment;
        return preview('orchestration.adjustment.decide',{instanceId,proposalId,expectedDigest:digest,
          decision:action==='rejectPlan'?'REJECT':'APPROVE'});
      }
      case 'control': return preview('orchestration.run.control',{instanceId,action:get('control'),reasonDigest:get('reason')});
      case 'decision': {
        const subject = {instanceId,candidateDigest:get('candidate'),expiresAt:get('expiry')};
        const review = await tool('lifecycle.authority.preview',{kind:'release',subject});
        if (review.subject?.candidateDigest !== subject.candidateDigest) throw new Error('CANDIDATE_REQUIRED');
        show({subject:review.subject,reviewDigest:review.reviewDigest});
        return preview('lifecycle.authority.record',{kind:'release',subject,reviewDigest:review.reviewDigest,
          decision:get('choice'),evidenceRef:get('evidence')});
      }
    }
  }
  const fail = (e:Error) => note((/^[A-Z0-9_]+$/.test(e.message) ? e.message : 'INVALID_INPUT') +
    (pending ? ' · 请保留原请求并回读 '+pending : ' · 请核对权限和当前配置。'));
  document.addEventListener('input',()=>{clearReview();forgetAdjustment();});
  document.addEventListener('click',async event => {
    const action = (event.target as HTMLElement)?.dataset?.action;
    if (!action || busy) return;
    busy = true;
    const controls = Array.from(document.querySelectorAll('button,input,select,textarea')) as HTMLButtonElement[];
    for (const control of controls) control.disabled = true;
    try { await execute(action); } catch (error) { fail(error as Error); }
    finally {
      busy = false;
      for (const control of controls) control.disabled = false;
    }
  });
  window.addEventListener('message',event => {
    if (event.source !== window.parent || window.parent === window || (origin && event.origin !== origin)) return;
    const msg = data(event.data);
    if (msg.jsonrpc !== '2.0') return;
    if (!origin) {
      if (msg.id !== 1 || data(msg.result).protocolVersion !== '2026-01-26') return;
      origin = event.origin;
      send({method:'ui/notifications/initialized',params:{}});
      note('选择一个有权访问的项目。');
      return;
    }
    if (typeof msg.id === 'number' && rpc.has(msg.id)) {
      const call = rpc.get(msg.id)!;
      rpc.delete(msg.id);
      if (msg.error) call.reject(new Error('HOST_ERROR'));
      else call.resolve(data(msg.result));
    } else if (msg.method === 'ui/notifications/tool-input' && !anchor) {
      const id = data(data(msg.params).arguments).projectId;
      if (typeof id === 'string' && /^[a-z0-9][a-z0-9-]{0,63}$/.test(id)) {
        anchor = id;
        options([anchor]);
      }
    } else if (msg.method === 'ui/notifications/tool-result' && anchor && !selected) {
      try {
        const result = unpack(data(msg.params));
        if (Array.isArray(result?.projects)) options(result.projects.map((p:Data) => p.projectId));
        if (result?.card?.schema === 'runtime-action-card/v1' && result.card.projectId === anchor) {
          if (result.card.operation==='orchestration.adjustment.decide' ||
              (result.card.operation==='orchestration.profile.test' || result.card.operation==='orchestration.profile.save') &&
                data(result.card.input).method==='PAID_ECHO')
            throw new Error('REVIEW_REQUIRED');
          selected = anchor;
          el('scope').textContent = selected;
          review(result.card);
        }
      } catch (error) { fail(error as Error); }
    }
  });
  if (window.parent !== window) send({id:1,method:'ui/initialize',params:{protocolVersion:'2026-01-26',
    appInfo:{name:'evopilot-runtime',version:'0.11.0'},appCapabilities:{availableDisplayModes:['inline']}}});
}

const style = `
:root{color-scheme:light dark;font:14px/1.55 system-ui,sans-serif;color:light-dark(#182631,#ebf2f7);--line:light-dark(#d9e3e8,#40515e);--accent:light-dark(#00685b,#88dcc7);--wash:light-dark(#f4f8f9,#202932)}
*{box-sizing:border-box}body{margin:0;padding:16px;max-width:850px;margin-inline:auto}
h1{margin:0;font-size:18px;letter-spacing:-.4px}header,section{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
header{justify-content:space-between;margin-bottom:12px}small,summary,#scope{color:var(--accent);font-weight:600}
fieldset,details,#review{margin:10px 0;padding:10px 12px;border:1px solid var(--line);border-radius:10px}
summary{cursor:pointer;font-size:15px}p{margin:8px 0}label{display:block;margin:8px 0}
input,textarea,select,button{border:1px solid var(--line);border-radius:7px;font:inherit;background:transparent;color:inherit;padding:7px 10px;max-width:100%}
input:not([type=checkbox]),textarea{display:block;width:100%;margin-top:4px}
textarea,pre{font:12px/1.6 ui-monospace,monospace;tab-size:2}textarea{min-height:132px;resize:vertical}
button{font-weight:560;cursor:pointer}button:hover,pre,#review{background:var(--wash)}button:disabled{cursor:wait;opacity:.5}
.primary{background:var(--accent);color:light-dark(white,#082923)}.primary:hover{filter:brightness(.9);background:var(--accent)}
pre{overflow:auto;padding:10px;max-height:280px;white-space:pre-wrap;overflow-wrap:anywhere;border-radius:7px}
#note{font-size:13px;overflow-wrap:anywhere}#profileReview{overflow-wrap:anywhere}#graph{padding-left:20px}#graph:empty,#result:empty,#profileReview:empty{display:none}`;

const layout = `
<header><h1>EvoPilot Runtime</h1><small id="scope">项目工作流</small></header>
<section><select id="project" aria-label="项目"></select><button data-action="list">项目列表</button>
<button data-action="select" class="primary">选择项目</button><button data-action="reload">刷新预算</button></section>
<p id="note" role="status">等待宿主连接。若无法加载，请使用相同的 MCP 文本操作。</p>
<details><summary>项目配置与流程图</summary>
<p>回读原始草稿，补齐缺项。图中只开放实施阶段的默认分支。其他字段请在 YAML 中修改。</p>
<section><button data-action="source">回读配置</button><button data-action="checkYaml">校验与预览</button></section>
<ol id="graph"></ol><label>实施阶段 · 默认分支<input id="branch"></label><button data-action="branch">应用到 YAML</button>
<label>项目 YAML<textarea spellcheck="false" id="source"></textarea></label>
<section><button data-action="saveYaml">保存草稿</button><button data-action="activateYaml">审阅启用</button></section>
</details>
<details><summary>团队、模型与预算</summary>
<p>先回读工作流。使用已登记的配置 ID。请勿输入密钥、令牌或登录信息。</p>
<button data-action="team">回读工作流</button>
<label>工作流 JSON<textarea spellcheck="false" id="workflow"></textarea></label>
<label>OpenCode 角色 ID<input id="role"></label>
<label>数据类别，用英文逗号分隔<input id="classes"></label>
<label>任务预留费用，单位为百万分之一货币单位<input id="cost" type="number" min="1"></label>
<label>受保护的连接检查 ID<input id="checkId"></label>
<label>连接检查方式 <select id="profileMethod" autocomplete="off">
<option value="GET_MODEL" selected>免费查询模型元数据（GET）</option>
<option value="PAID_ECHO">短消息回显（POST，可能计费）</option></select></label>
<p>短消息需单独授权，费用未知，无人民币硬上限。最多 1 次请求、64 个输出 token、45 秒。失败后不会自动切换。</p>
<section><button data-action="profile">查看连接结果</button>
<button data-action="testProfile">预览连接测试</button>
<button data-action="saveProfile">保存已验证的配置引用</button></section>
<section><button data-action="saveTeam">保存团队草稿</button>
<button data-action="diff">检查已保存的差异</button><button data-action="activateTeam">审阅启用</button></section>
</details>
<label>实例 ID<input id="instance"></label>
<section><button data-action="status">查看状态与在途任务</button></section>
<details><summary>启动与人工干预</summary>
<label>已启用工作流摘要<input id="workflowDigest"></label><label>执行许可摘要<input id="permit"></label>
<label><input type="checkbox" id="automatic"> 在已授权范围内自动推进</label>
<button data-action="start">审阅启动请求</button>
<label>干预理由摘要<input id="reason"></label>
<section><select id="control" aria-label="干预操作"><option value="PAUSE">暂停</option><option value="TAKE_OVER">接管</option>
<option value="RETURN">归还</option><option value="RESUME">恢复</option><option value="CANCEL">取消</option></select>
<button data-action="control">审阅干预请求</button></section></details>
<details><summary>项目记忆与执行复盘</summary>
<p>按上方实例 ID 核对报告。留空时可检索当前项目的记忆。经验只供参考。</p>
<section><button data-action="memory">检索记忆</button><button data-action="lessons">查阅经验</button>
<button data-action="report">回读复盘</button><button data-action="createReport">审阅生成报告请求</button></section>
<section><button data-action="plan">查看调整与效果</button><button data-action="proposePlan">审阅独立任务排序提案</button></section>
<aside id="adjustment" hidden><strong>待决定的计划调整</strong><pre id="proposal"></pre>
<p>驳回将保留原计划。接受仅记录排序决定，执行时仍须核对权限和预算。变更验收、费用、角色、Base 或发布须单独审议。</p>
<section><button data-action="rejectPlan">驳回提案</button><button id="allowPlan" data-action="approvePlan" hidden>接受排序提案</button></section>
</aside></details>
<details><summary>发布决定</summary>
<p>仅记录由服务核验的人类决定。提交不会发布软件。</p>
<label>候选摘要<input id="candidate"></label><label>决定有效期，含时区<input id="expiry"></label>
<label>受保护的证据引用<input id="evidence"></label>
<section><select id="choice" aria-label="发布决定"><option value="">请选择</option><option value="REJECT">拒绝</option><option value="APPROVE">批准</option></select>
<button data-action="decision">查看候选与决定</button></section></details>
<aside hidden id="review"><strong>待确认请求</strong><p id="profileReview"></p><pre id="action"></pre>
<section><button id="confirm" class="primary" data-action="confirm">确认提交</button><button data-action="dismiss">暂缓</button></section></aside>
<label>原请求 ID<input id="request"></label><button data-action="receipt">回读原始回执</button>
<pre id="result" aria-live="polite"></pre>`;

export function readWidgetResource(uri:string) {
  if (uri !== widgetResource.uri) reject('NOT_FOUND','Unknown Runtime card',404);
  const script = '('+mountWidget.toString()+')('+editWorkflowBranch.toString()+');';
  const hash = (source:string) => "'sha256-"+createHash('sha256').update(source).digest('base64')+"'";
  const csp = "default-src 'none'; base-uri 'none'; form-action 'none'; script-src "+hash(script)+"; style-src "+hash(style);
  const text = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>EvoPilot Runtime</title>
<style>${style}</style></head><body>${layout}<script>${script}</script></body></html>`;
  return {uri,mimeType:widgetResource.mimeType,text,_meta:widgetResource._meta};
}
