// v0.10 browser acceptance. Only the Runtime under test serves pages and events.
import assert from 'node:assert/strict';
import { createHash, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs';
import { createServer, request } from 'node:http';
import { tmpdir } from 'node:os';
import { isAbsolute, join } from 'node:path';
import { chromium, expect } from '@playwright/test';
import { stringify } from 'yaml';
import { startRuntimeServer } from '../../../dist/server/http.js';
import { initializeCredentials, tokenDigest } from '../../../dist/server/security.js';
import { retainFeedbackChannelEvent } from '../../../dist/feedback-loop/ingress.js';
import { reserveFeedbackReviewNotification, retainFeedbackProgress,
  retainFeedbackReview, retainFeedbackVeto } from '../../../dist/feedback-loop/service.js';

const [output, ...extra] = process.argv.slice(2);
assert(output && isAbsolute(output) && !extra.length,
  'Usage: node dashboard.mjs ABSOLUTE_NEW_OUTPUT');
mkdirSync(output, { mode: 0o700 });
const packageRoot = process.cwd();
const metadata = JSON.parse(readFileSync(join(packageRoot, 'package.json'), 'utf8'));
assert.equal(metadata.name, '@evopilot-next/runtime');
assert.equal(metadata.version, '0.10.0');
const { design } = JSON.parse(readFileSync(join(packageRoot, 'governance/acceptance-v010.json'), 'utf8'));
const workspaceId = 'dashboard-lab';
const projectId = 'taskboard';
const digest = value => createHash('sha256').update(value).digest('hex');
const write = (name, bytes) => writeFileSync(join(output, name), bytes, { flag: 'wx', mode: 0o600 });

async function screenshot(page, name) {
  const bytes = await page.screenshot({ fullPage: true, animations: 'disabled' });
  write(name, bytes);
  return { name, sha256: digest(bytes) };
}

// Only interrupt the real SSE transport. Snapshot and receipt reads remain available.
async function interruptibleLoopback(origin) {
  const streams = new Set();
  let offline = false;
  const proxy = createServer((req, res) => {
    const url = new URL(req.url, origin);
    if (url.origin !== origin || req.headers.host !== '127.0.0.1:' + proxy.address().port) return res.destroy();
    const stream = url.pathname === '/api/v1/dashboard/events';
    if (stream && offline) return res.destroy();
    const headers = { ...req.headers, host: url.host };
    if (headers.origin) {
      if (headers.origin !== 'http://' + req.headers.host) return res.destroy();
      headers.origin = origin;
    }
    const upstream = request(url, { method: req.method, headers }, response => {
      res.writeHead(response.statusCode, response.headers);
      response.on('error', () => res.destroy());
      response.pipe(res);
    });
    upstream.on('error', () => res.destroy());
    if (stream) streams.add(res);
    res.once('close', () => { streams.delete(res); upstream.destroy(); });
    req.pipe(upstream);
  });
  proxy.listen(0, '127.0.0.1');
  await once(proxy, 'listening');
  return {
    origin: 'http://127.0.0.1:' + proxy.address().port,
    disconnect() {
      assert(streams.size > 0);
      offline = true;
      for (const stream of streams) stream.destroy();
    },
    reconnect() { offline = false; },
    close: () => new Promise(resolve => { proxy.close(resolve); proxy.closeAllConnections(); }),
  };
}

async function run(browser, id, permission, journey) {
  await using cleanup = new AsyncDisposableStack();
  const stateRoot = mkdtempSync(join(realpathSync(tmpdir()), 'runtime-dashboard-'));
  cleanup.defer(() => rmSync(stateRoot, { recursive: true, force: true }));
  const actor = {
    id: 'fixture-browser', projects: [projectId], permissions: ['read', permission],
    revision: 1, expiresAt: new Date(Date.now() + 300_000).toISOString(),
  };
  const token = randomBytes(32).toString('hex');
  initializeCredentials(stateRoot, workspaceId, [{ ...actor, tokenDigest: tokenDigest(token) }]);
  // Capture the service-owned store via the workflow factory without registering any workers.
  let store;
  const server = await startRuntimeServer({ stateRoot, workspaceId }, ...Array(10), current => {
    store = current;
    return [];
  });
  cleanup.defer(() => server.close());
  assert.equal(server.identity.version, metadata.version);
  const proxy = id === 'DASH-02' ? await interruptibleLoopback(server.url) : null;
  if (proxy) cleanup.defer(() => proxy.close());
  const origin = proxy?.origin ?? server.url;
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, serviceWorkers: 'block' });
  cleanup.defer(() => page.close());
  page.setDefaultTimeout(10_000);
  const faults = [];
  page.on('pageerror', error => faults.push(error.name));
  await page.route('**/*', route => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    faults.push('unexpected destination');
    return route.abort();
  });
  async function post(path, body) {
    const response = await fetch(server.url + '/api/v1/' + path, {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(5000),
      headers: { authorization: 'Bearer ' + token, 'content-type': 'application/json' },
      body: JSON.stringify({ projectId, ...body }),
    });
    assert.equal(response.status, 200, body.operation ?? path);
    return (await response.json()).result;
  }
  const call = (operation, input = {}, fields = {}) => post('request', { operation, input, ...fields });
  async function connect(path) {
    await page.goto(origin + path);
    const { code } = await post('dashboard-code', {});
    await page.getByLabel('一次性连接码').fill(code);
    await page.getByRole('button', { name: '连接项目' }).click();
  }
  const observations = await journey({ page, connect, call, proxy, actor, store });
  assert.deepEqual(faults, []);
  assert.match(design[id], /^[0-9a-f]{64}$/);
  return {
    case: id, status: 'PASS', verification: 'LOCAL_AUTOMATED', source: 'FIXTURE',
    runtimeVersion: metadata.version, packageSource: 'BUILD',
    chromium: browser.version(), designSha256: design[id], ...observations,
  };
}

async function editor({ page, connect, call }) {
  const refs = ['feedbackBindingRef', 'reviewBindingRef', 'linearTeamRef', 'githubRepositoryRef',
    'cursorAgentRef', 'harnessRuleRef', 'mergePolicyRef'];
  const bindings = Object.fromEntries(refs.map((name, i) => [name, 'binding:fixture/ref-' + i]));
  const yaml = '# Original review comment\n' + stringify({ workspaceId, projectId, reviewWindowMinutes: 60, ...bindings });
  const save = 'feedback.project.draft.save';
  const seed = await call(save, { yaml }, { requestId: 'seed-draft', expectedRevision: 0 });
  await connect('/lifecycle');
  const graph = page.getByLabel('反馈生命周期流程和返回路径');
  const source = page.getByRole('textbox', { name: 'Feedback Project Lifecycle YAML' });
  await expect(source).toHaveValue(yaml);
  await expect(graph).toBeVisible();
  await expect(graph.getByRole('button')).toHaveCount(7);
  const bounds = await graph.boundingBox();
  assert(bounds.y + bounds.height <= (await source.boundingBox()).y);
  const edge = await graph.getByText('验证失败', { exact: true }).locator('..').locator('path').evaluate(path => {
    const point = ({ x, y }) => ({ x, y });
    function node(id) {
      const element = path.ownerSVGElement.querySelector('[data-sc-node="' + id + '"]');
      const position = element.transform.baseVal.consolidate().matrix;
      const rect = element.querySelector('rect').getBBox();
      return { centerX: position.e + rect.width / 2, bottom: position.f + rect.height };
    }
    return {
      first: point(path.getPointAtLength(0)), last: point(path.getPointAtLength(path.getTotalLength())),
      verify: node('verify'), repair: node('repair-pr'), reproduce: node('reproduce'),
    };
  });
  assert.equal(edge.first.x, edge.verify.centerX);
  assert.equal(edge.first.y, edge.verify.bottom);
  assert.equal(edge.last.x, edge.repair.centerX);
  assert(edge.last.y >= edge.repair.bottom && edge.last.y - edge.repair.bottom <= 3);
  assert.notEqual(edge.last.x, edge.reproduce.centerX);

  await graph.getByRole('button', { name: '接收反馈', exact: true }).click();
  const edit = yaml.replace(bindings.feedbackBindingRef, 'binding:fixture/changed');
  await page.getByLabel('反馈通道', { exact: true }).fill('binding:fixture/changed');
  await expect(source).toHaveValue(edit);
  async function submit(name, operation) {
    const [response] = await Promise.all([
      page.waitForResponse(r => r.url().endsWith('/api/v1/dashboard/request') &&
        r.request().method() === 'POST' && r.request().postDataJSON().operation === operation),
      page.getByRole('button', { name, exact: true }).click(),
    ]);
    return response;
  }
  await source.fill(edit.replace('reviewWindowMinutes: 60', 'reviewWindowMinutes: 30'));
  const invalid = await submit('校验 YAML', 'feedback.project.validate');
  assert(!invalid.ok());
  const rejection = (await invalid.json()).error.code;
  assert.equal(rejection, 'FEEDBACK_REVIEW_WINDOW');
  await expect(page.getByRole('alert')).toBeVisible();
  assert.equal((await call('feedback.project.inspect')).draft.yaml, yaml);
  await source.fill(edit);
  assert((await submit('校验 YAML', 'feedback.project.validate')).ok());
  await expect(page.getByText('YAML 结构校验通过。')).toBeVisible();
  const response = await submit('保存草稿', save);
  assert(response.ok());
  await expect(page.getByText('草稿已保存并读回。')).toBeVisible();
  const { requestId } = response.request().postDataJSON();
  const originalReceipt = await call('runtime.receipt.read', { requestId });
  assert.deepEqual(originalReceipt, (await response.json()).result);
  assert.equal(originalReceipt.revision, seed.revision + 1);
  assert.equal(originalReceipt.operation, save);
  assert.equal(originalReceipt.result.activationAuthorized, false);
  assert.equal(originalReceipt.result.yaml, edit);
  assert.equal(originalReceipt.result.yamlDigest, 'sha256:' + digest(edit));
  await page.reload();
  await expect(source).toHaveValue(edit);
  const current = await call('feedback.project.inspect');
  assert.equal(current.draft.yaml, edit);
  assert(!current.active);
  const screenshotFile = await screenshot(page, 'DASH-01-local-browser-readback.png');
  return { edge, rejection, originalReceipt, active: false, reloadedYamlMatches: true, screenshots: [screenshotFile] };
}

function seedMonitor(store, actor) {
  const scope = {provider:'callback',installationId:'adapter',tenantId:'team',channelId:'channel'};
  const route = {workspaceId,projectId,scope};
  const caseEnvelope = {
    schema:'runtime-feedback-channel-event/v1',scope,eventId:'message-event',messageId:'feedback-message',
    actorId:'reporter',action:{kind:'feedback',text:'Do not expose the private report in the dashboard.'},
  };
  const reviewScope = {workspaceId,projectId,channel:{...scope,channelId:'review-channel'},allowedActorIds:['reviewer']};
  const candidate = {
    workspaceId,projectId,repositoryId:'99',pullRequestId:'17',head:'a'.repeat(40),base:'b'.repeat(40),
    evidenceDigest:'c'.repeat(64),policyDigest:'d'.repeat(64),
  };
  const {caseId} = retainFeedbackChannelEvent(store,route,actor,caseEnvelope);
  const advance = (stage,status,reason,ref,reviewId) => retainFeedbackProgress(
    store,actor,projectId,caseId,{stage,status,reason,ref,...(reviewId ? {reviewId} : {})},
  );
  assert.throws(() => advance('verify','RUNNING','VERIFICATION_STARTED','fixture:verifier'), {code:'FEEDBACK_PROGRESS_INVALID'});
  advance('issue','COMPLETE','ISSUE_LINKED','fixture:issue');
  advance('reproduce','RUNNING','CURSOR_STARTED','fixture:cursor');
  advance('repair','COMPLETE','PR_UPDATED','fixture:pr');
  advance('verify','FAILED','VERIFICATION_FAILED','fixture:failed-check');
  const returned = advance('repair','RUNNING','VERIFICATION_FAILED','fixture:failed-check');
  const afterProgress = store.revision(projectId);
  assert.equal(returned.timeline.at(-1).returnFrom,'verify');
  advance('repair','RUNNING','VERIFICATION_FAILED','fixture:failed-check');
  assert.equal(store.revision(projectId),afterProgress);
  advance('verify','COMPLETE','VERIFICATION_PASSED','fixture:passing-check');
  const notice = reserveFeedbackReviewNotification(store,actor,reviewScope,candidate).intent;
  const review = retainFeedbackReview(store,actor,reviewScope,candidate,notice.intentRef,'review-notice',Date.now());
  advance('review','WAITING','REVIEW_OPENED','fixture:review',review.id);
  const seedBranch = label => retainFeedbackChannelEvent(store,route,actor,{
    ...caseEnvelope,eventId:'event-'+label,messageId:'message-'+label,
  }).caseId;
  const progressFor = (branchId,stage,status,reason,ref,reviewId) => retainFeedbackProgress(
    store,actor,projectId,branchId,{stage,status,reason,ref,...(reviewId ? {reviewId} : {})},
  );
  const needsInfo = seedBranch('needs-info');
  progressFor(needsInfo,'issue','COMPLETE','ISSUE_LINKED','fixture:needs-info-issue');
  progressFor(needsInfo,'reproduce','WAITING','TRIAGE_PENDING','fixture:needs-info-triage');
  progressFor(needsInfo,'receive','WAITING','ORIGINAL_SUPPLEMENT_PENDING','fixture:needs-info-reply');
  const vetoCase = seedBranch('vetoed');
  progressFor(vetoCase,'issue','COMPLETE','ISSUE_LINKED','fixture:veto-issue');
  progressFor(vetoCase,'reproduce','RUNNING','CURSOR_STARTED','fixture:veto-original');
  progressFor(vetoCase,'repair','COMPLETE','PR_UPDATED','fixture:veto-pr');
  progressFor(vetoCase,'verify','COMPLETE','VERIFICATION_PASSED','fixture:veto-verification');
  const vetoCandidate = {...candidate,pullRequestId:'18'};
  const vetoNotice = reserveFeedbackReviewNotification(store,actor,reviewScope,vetoCandidate).intent;
  const vetoWindow = retainFeedbackReview(store,actor,reviewScope,vetoCandidate,vetoNotice.intentRef,'veto-notice',Date.now());
  progressFor(vetoCase,'review','WAITING','REVIEW_OPENED','fixture:veto-review',vetoWindow.id);
  retainFeedbackVeto(store,actor,reviewScope,{
    ...caseEnvelope,scope:reviewScope.channel,eventId:'veto-event',messageId:'veto-notice',
    actorId:'reviewer',action:{kind:'veto',reviewId:vetoWindow.id},
  },() => vetoWindow.openedAt+10);
  progressFor(vetoCase,'repair','RUNNING','CANDIDATE_VETOED',vetoWindow.id);
  const revision = store.revision(projectId);
  return { caseId, review, needsInfo, vetoCase, revision, privateText: caseEnvelope.action.text };
}

async function monitor({ page, connect, call, proxy, actor, store }) {
  const { caseId, review, needsInfo, vetoCase, revision, privateText } = seedMonitor(store, actor);
  // Observe the native browser transport without replacing EventSource or injecting frames.
  const cdp = await page.context().newCDPSession(page);
  const frames = [];
  const connections = new Map();
  await cdp.send('Network.enable');
  cdp.on('Network.requestWillBeSent', ({ requestId, request }) => {
    const url = new URL(request.url);
    if (url.pathname === '/api/v1/dashboard/events') connections.set(requestId, url.searchParams.get('cursor'));
  });
  cdp.on('Network.eventSourceMessageReceived', ({ requestId, eventName, data }) => {
    frames.push({ requestId, type: eventName, data: JSON.parse(data) });
  });
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith('/api/v1/dashboard/feedback-monitor') && r.ok()),
    connect('/monitor'),
  ]);
  const { result: snapshot } = await response.json();
  assert.equal(snapshot.readOnly, true);
  assert.equal(snapshot.revision, revision);
  assert.equal(snapshot.cases.length, 3);
  assert(!JSON.stringify(snapshot).includes(privateText));
  const panel = page.getByTestId('feedback-monitor');
  await expect(panel).toHaveAttribute('data-stale', 'false');
  await expect(page.getByText('v0.10.0 Preview · 开发候选', { exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: '实时事件时间线' })).toBeVisible();
  const screenshots = [];
  const branches = [];
  for (const [id, reason, from, to, stage, file] of [
    [caseId, 'VERIFICATION_FAILED', 'verify', 'repair', 'review', 'verification-repair'],
    [needsInfo, 'ORIGINAL_SUPPLEMENT_PENDING', 'reproduce', 'receive', 'receive', 'needs-info'],
    [vetoCase, 'CANDIDATE_VETOED', 'review', 'repair', 'repair', 'veto-repair'],
  ]) {
    const branch = snapshot.cases.find(item => item.id === id);
    const entry = branch.timeline.find(item => item.returnFrom === from);
    assert.equal(entry.reason, reason);
    assert.equal(entry.stage, to);
    assert.equal(branch.stage, stage);
    await page.getByLabel('反馈案件').selectOption(id);
    await expect(panel.locator('[data-current=true]')).toHaveAttribute('data-feedback-stage', stage);
    const graph = panel.getByRole('img', { name: '执行流程' });
    const edge = graph.locator('[data-return-from="' + from + '"][data-return-to="' + to + '"]');
    await expect(edge.locator('path')).toBeVisible();
    await expect(edge.locator('title')).toHaveText(reason);
    const visited = await graph.locator('[data-from][data-visited=true]').evaluateAll(edges =>
      edges.map(e => [e.dataset.from, e.dataset.to]));
    const stages = id === needsInfo ? ['receive', 'issue', 'reproduce']
      : ['receive', 'issue', 'reproduce', 'repair', 'verify', 'review'];
    assert.deepEqual(visited, stages.slice(1).map((next, i) => [stages[i], next]));
    if (id === caseId) {
      assert.equal(branch.review.deadline, review.openedAt + 3_600_000);
      await expect(panel.getByTestId('feedback-review-deadline')).toHaveAttribute('datetime',
        new Date(branch.review.deadline).toISOString());
      await expect(panel.getByTestId('feedback-review-countdown')).toHaveText(/^(60:00|59:[0-5]\d)$/);
    }
    if (id === vetoCase) {
      assert.equal(branch.review.state, 'VETOED');
      await expect(panel.getByText('已要求修改', { exact: true })).toBeVisible();
    }
    const detail = panel.locator('[data-feedback-event="' + entry.id + '"]');
    await detail.locator('summary').click();
    await expect(detail.getByText(reason, { exact: true })).toBeVisible();
    await expect(detail.getByText(entry.ref, { exact: true })).toBeVisible();
    await expect(detail.getByText('回退路径')).toBeVisible();
    await expect(page.getByText(privateText)).toHaveCount(0);
    await expect(page.getByRole('button', { name: /保存|批准|合并/ })).toHaveCount(0);
    const shot = await screenshot(page, 'DASH-02-' + file + '.png');
    screenshots.push(shot);
    branches.push({ caseId: id, entry, visited, screenshot: shot.name });
  }

  await expect.poll(() => frames.length).toBeGreaterThan(0);
  proxy.disconnect();
  await expect(panel).toHaveAttribute('data-stale', 'true');
  const last = frames.at(-1);
  assert.equal(last.data.projectId, projectId);
  assert.equal(last.data.watermark.revision, revision);
  assert(last.data.cursor);
  const lateEntry = retainFeedbackProgress(store, actor, projectId, vetoCase, {
    stage: 'repair', status: 'RUNNING', reason: 'FIXTURE_REPAIR_RESUMED_WHILE_OFFLINE', ref: 'fixture:late-repair',
  }).timeline.at(-1);
  assert.equal(store.revision(projectId), revision + 1);
  proxy.reconnect();
  await expect(panel).toHaveAttribute('data-stale', 'false', { timeout: 15_000 });
  await expect(panel).toHaveAttribute('data-snapshot-revision', String(revision + 1));
  const resumed = frames.find(frame => frame.requestId !== last.requestId &&
    frame.data.events?.some(event => event.revision === revision + 1));
  assert(resumed, 'Expected the original offline event on the new browser stream');
  const cursor = connections.get(resumed.requestId);
  assert(cursor === last.data.cursor, 'Browser did not reconnect with the last observed cursor');
  assert.equal(resumed.data.gap, null);
  assert.equal(resumed.data.watermark.revision, revision + 1);
  const replay = await call('runtime.events.read', { cursor });
  const nativeEvent = replay.events.find(event => event.data.id === lateEntry.id);
  assert.equal(nativeEvent.type, 'feedback-progress-retained');
  const { data, ...redacted } = nativeEvent;
  assert.deepEqual(resumed.data.events, [redacted]);
  const detail = panel.locator('[data-feedback-event="' + lateEntry.id + '"]');
  await detail.locator('summary').click();
  await expect(detail.getByText(lateEntry.ref, { exact: true })).toBeVisible();
  screenshots.push(await screenshot(page, 'DASH-02-reconnected.png'));

  const originalReceipts = [];
  for (const branch of [...branches, { caseId: vetoCase, entry: lateEntry }]) {
    const requestId = branch.entry.id;
    const receipt = await call('runtime.receipt.read', { requestId });
    assert.equal(receipt.operation, 'feedback.progress.retain');
    assert.equal(receipt.requestId, requestId);
    assert.equal(receipt.result.id, requestId);
    assert.equal(receipt.result.caseId, branch.caseId);
    assert.equal(receipt.projectId, projectId);
    originalReceipts.push(receipt);
  }
  assert.equal(originalReceipts.at(-1).revision, nativeEvent.revision);
  return {
    revision, caseId, review: { id: review.id, deadline: review.deadline }, branches,
    originalReceipts, lateEntry, nativeEvent, observedRealBrowserConnection: true, offlineAndReconnected: true,
    lastWatermark: last.data.watermark, resumedWatermark: resumed.data.watermark,
    lastCursorSha256: digest(last.data.cursor), resumedFromSha256: digest(cursor), screenshots,
  };
}

const browser = await chromium.launch({ headless: true });
try {
  const editorReport = await run(browser, 'DASH-01', 'draft.write', editor);
  const monitorReport = await run(browser, 'DASH-02', 'execution.request', monitor);
  write('DASH-01-OBSERVATIONS.json', JSON.stringify(editorReport, null, 2) + '\n');
  write('DASH-02-CURSOR-OBSERVATIONS.json', JSON.stringify(monitorReport, null, 2) + '\n');
  console.log(JSON.stringify({ status: 'PASS', cases: [editorReport.case, monitorReport.case] }));
} finally {
  await browser.close();
}
