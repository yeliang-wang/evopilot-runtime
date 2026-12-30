"""AUTOMATED-CARD-01. Launch a fresh isolated driver and replay the original files.

Only the explicit CLI launches Chromium. S3 is a read-only replay, with no
choice of driver, alternate evidence root, fixture or supplied observations.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
DRIVER = Path(__file__).with_suffix('.mjs')
if __name__ == '__main__':
    sys.path[:0] = [str(ROOT / k) for k in ('tools/release', 'test/test-common/e2e/runner', 'test/e2e-v0')]

from common.sandbox import read_json, require, sha256, unique_keys
from common.store import canonical_sha
import product_v011 as product

IDS = ('UI-01', 'UI-02', 'UI-11', 'UI-09')
SCHEMA = 'runtime-automated-card/v1'
ORIGINALS = 'automated-card-v011'
SPEC = dict(origin='automated-card', client='playwright', transport='http-mcp',
            schema=SCHEMA, evidence=['native.json', 'audit.json'])
PNG = ('selection', 'empty', 'initial', 'fixed', 'interrupted', 'drop', 'allow')
MANIFEST = 'distribution-manifest.json'
ARCHIVE = 'evopilot-runtime-0.11.0-darwin-arm64.tar.gz'
HEX = r'[a-f0-9]{64}'
UUID = r'[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}'
ACTOR = 'isolated-card'
SAVE = 'lifecycle.draft.save'
VALIDATE = 'lifecycle.definition.validate'
ACTIVATE = 'lifecycle.definition.activate'
SELECT = 'runtime.card.select'
PREVIEW = 'runtime.card.preview'
SUBMIT = 'runtime.card.submit'
RECEIPT = 'runtime.receipt.read'
STATUS = 'runtime.status'
WIDGET = '230c1601c913b91ca98e60fd804f8487be501dad50d6670d47eedf190a02cc74'
CLEAN = dict(authRemoved=True, serviceClosed=True, browserClosed=True, proxyClosed=True)


def selected(case, candidate):
    return case['id'] in IDS and bool(candidate and candidate.get('deferred'))


def validate_contract(cases):
    require({k for k, row in cases.items() if 'limitedPreview' in row} == set(IDS),
            'Wrong automated card qualification scope')
    fields = {'setup', 'steps', 'expected', 'cleanup'}
    for key in IDS:
        v = cases[key]['limitedPreview']
        require(isinstance(v, dict) and set(v) == SPEC.keys() | fields
                and all(isinstance(v[k], str) and v[k].strip() for k in fields)
                and all(v[k] == x for k, x in SPEC.items()), 'Wrong automated card boundary: ' + key)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def exact(value, expected, name):
    require(canonical(value) == canonical(expected), 'Automated card mismatch: ' + name)


def digest(value):
    return hashlib.sha256(value.encode() if isinstance(value, str) else canonical(value)).hexdigest()


def parse(text):
    value = json.loads(text, object_pairs_hook=unique_keys)
    require(isinstance(value, dict), 'Expected card object')
    return value


def _clean(text):
    require(not re.search(r'(?i)bearer\s+\S+|(?:sk-|gh[pousr]_)[a-z0-9_-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY|'
                          r'"(?:signature|authorization|api[_-]?key|accessToken|password|clientSecret|token)"\s*:', text),
            'Sensitive automated card evidence')


def _subject(c, nonce):
    require(re.fullmatch('[a-f0-9]{32}', nonce), 'Invalid automated run identity')
    return dict(sourceCommit=c['sourceCommit'], version=c['version'], artifactSha256=c['artifactSha256'],
                artifactId=c['artifactId'], runId=c['runId'], nonce=nonce,
                manifestSha256=c['files'][MANIFEST]['sha256'], archiveSha256=c['files'][ARCHIVE]['sha256'])


def _time(value):
    require(isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z', value),
            'Expected millisecond UTC event')
    return round(datetime.fromisoformat(value[:-1] + '+00:00').timestamp() * 1000)


def _port(value):
    require(type(value) is int and 1024 <= value <= 65535, 'Invalid TCP peer')
    return value


def _private(folder, names):
    product.private(folder, folder=True)
    require({p.name for p in folder.iterdir()} == set(names), 'Unexpected automated card inventory')


def _files(folder):
    limits = {'trace.jsonl': 8 << 20, 'state/service.sqlite': 16 << 20, 'state/writer-lock.sqlite': 0,
              'initial.yaml': 65536, 'fixed.yaml': 65536, 'summary.json': 65536,
              **{name + '.png': product.MAX_CAPTURE for name in PNG}}
    _private(folder, {k.split('/')[0] for k in limits})
    _private(folder / 'state', {'service.sqlite', 'writer-lock.sqlite'})
    pins = {}
    for name, limit in limits.items():
        path = product.private(folder / name)
        require(int(limit > 0) <= path.stat().st_size <= limit, 'Automated card file length')
        pins[name] = sha256(path)[7:]
    require(len(set(pins.values())) == len(pins), 'Replayed automated card files')
    return pins


def _wire(row, arguments, error):
    for name in ('request', 'response'):
        original = row['raw' + name.title()]
        require(digest(original) == row[name], 'Altered HTTP MCP body')
    request, response = parse(row['rawRequest']), parse(row['rawResponse'])
    tool = 'runtime_write' if 'requestId' in arguments else 'runtime_read'
    require(type(request['id']) is int and request['id'] >= 0, 'Invalid MCP ID')
    exact(request, dict(jsonrpc='2.0', id=request['id'], method='tools/call',
                        params=dict(name=tool, arguments=arguments)), 'HTTP MCP request')
    body = response['result']
    message = body['content'][0]['text']
    expected = dict(content=[dict(type='text', text=message)])
    envelope = dict(requestId=row['trace'])
    if error:
        expected['isError'] = True
        detail = parse(message)['error']
        require(isinstance(detail['message'], str) and detail['message'].strip() and row['result'] is None,
                'Missing original denial')
        envelope['error'] = dict(code=error, message=detail['message'])
    else:
        envelope['result'] = row['result']
        if row['operation'] == PREVIEW:
            expected['structuredContent'] = row['result']
    exact(response, dict(jsonrpc='2.0', id=request['id'], result=expected), 'HTTP MCP response')
    exact(parse(message), envelope, 'HTTP MCP payload')


class Replay:
    """Consume the exact trace once in order, including negative observations."""

    def __init__(self, folder, summary, rows, start, end):
        self.folder, self.summary, self.rows = folder, summary, iter(rows)
        self.nonce = summary['subject']['nonce']
        self.first, self.second, self.drop, self.parity = ['qa-' + self.id(k) for k in (
            'first', 'second', 'drop', 'parity')]
        self.now, self.end, self.rev, self.mode = start, end, 0, 'card'
        self.seen, self.commits, self.tools = set(), [], None
        self.disconnected, self.expiry = None, None

    def id(self, label):
        return label + '-' + self.nonce

    def event(self, event_name, fields='', **expected):
        row = next(self.rows)
        base = dict(at=row['at'], event=event_name, caseId=self.key, rev=self.rev, mode=self.mode)
        data = {k: row[k] for k in fields.split()}
        exact(row, {**base, **expected, **data}, self.key + ' ' + event_name)
        now = _time(row['at'])
        require(self.now <= now <= self.end and (self.expiry is None or now < self.expiry),
                'Reordered event or expired principal')
        self.now = now
        return data

    def role(self, permission=None):
        self.rev += 1
        projects = [self.second] if self.key == 'UI-02' else [self.first, self.second]
        if self.rev >= 5:
            projects.extend([self.drop, self.parity])
        row = self.event('role', 'expiresAt', permissions=['read'] + ([permission] if permission else []),
                         principal=ACTOR, projects=projects)
        self.expiry = _time(row['expiresAt'])
        require(self.now < self.expiry <= self.now + 900000, 'Invalid authority interval')

    def connect(self, mode='card'):
        self.mode = mode
        v = self.event('tools', 'original tools peer')
        original = v['original']
        require(_port(v['peer']) != self.disconnected and [x['name'] for x in original] == ['runtime_read', 'runtime_write']
                and original[0]['_meta'] == {'ui': {'resourceUri': 'ui://evopilot-runtime/workflow-v1.html'}}
                and {SELECT, PREVIEW, STATUS, RECEIPT} <= set(original[0]['inputSchema']['properties']['operation']['enum'])
                and {SAVE, SUBMIT, ACTIVATE} <= set(original[1]['inputSchema']['properties']['operation']['enum']),
                'Missing MCP card tools')
        if self.tools is None:
            require(digest(original) == 'fd770bb70772d59fd89e56c8b8c6f4d444963cc35feda36eadc6c885e6a353b9',
                    'Changed packaged tool definitions')
            self.tools = original
        exact(original, self.tools, 'Original MCP tool definitions')
        stripped = [{k: value for k, value in t.items() if k != '_meta'} for t in original]
        exact(v['tools'], original if mode == 'card' else stripped, 'Visible MCP tools')

    def rpc(self, operation, project, data=None, *, write=None, error=None, drop=False):
        arguments = dict(projectId=project, operation=operation, input=data or {})
        if write:
            arguments.update(requestId=self.id(write[0]), expectedRevision=write[1])
        row = self.event('rpc', 'trace request response rawRequest rawResponse peer result',
                         operation=operation, project=project, arguments=arguments, error=error, http=200,
                         drop=drop, id=arguments.get('requestId') or arguments['input'].get('requestId'))
        _wire(dict(row, operation=operation), arguments, error)
        require(re.fullmatch(UUID, row['trace']) and _port(row['peer']) != self.disconnected
                and row['trace'] not in self.seen and row['response'] not in self.seen, 'Replayed MCP response')
        self.seen.update([row['trace'], row['response']])
        if drop:
            self.disconnected = row['peer']
        if write and not error:
            action = arguments['input']['card'] if operation == SUBMIT else arguments
            value = row['result']
            business = {k: action[k] for k in ('projectId', 'operation', 'input')}
            exact(value, dict(projectId=project, principalId=ACTOR, operation=action['operation'],
                              revision=write[1] + 1, requestId=arguments['requestId'], requestDigest=digest(business),
                              result=value['result'], at=value['at']), 'Service receipt')
            b = value['result']
            require(b['status'] == ('BLOCKED' if operation == ACTIVATE else 'DRAFT')
                    and b['activeRevisionId'] is None and b['releaseAuthorized'] is False
                    and b['executionAuthorized'] is False and _time(value['at']) <= self.now,
                    'Unexpected service write or authority')
            self.commits.append((value, business['input']))
        return row['result']

    def select(self, project):
        exact(self.rpc(SELECT, project), dict(projectId=project, selected=True), 'Project selection')

    def status(self, project, revision):
        value = self.rpc(STATUS, project)
        require(value['projectId'] == project and value['serviceId'] == self.summary['serviceId']
                and type(value['revision']) is int and value['revision'] == revision, 'Wrong service or revision')

    def preview(self, project, label, revision, text, error=None):
        self.select(project)
        action = dict(requestId=self.id(label), operation=SAVE, expectedRevision=revision, input=dict(yaml=text))
        result = self.rpc(PREVIEW, project, action, error=error)
        if not error:
            card = result['card']
            expiry = card['expiresAt']
            require(type(expiry) is int and self.now + 295000 <= expiry <= min(self.now + 300000, self.expiry)
                    and re.fullmatch(HEX, card['signatureSha256']), 'Wrong card lifetime or signature digest')
            exact(result, dict(card=dict(action, projectId=project, schema='runtime-action-card/v1',
                                         expiresAt=expiry, signatureSha256=card['signatureSha256'])), 'Card preview')
            return card

    def submit(self, card, label, error=None):
        value = self.rpc(SUBMIT, card['projectId'], dict(card=card), write=(label, card['expectedRevision']),
                         error=error, drop=label == 'drop')
        require((self.now >= card['expiresAt']) == (error == 'CARD_EXPIRED'), 'Unexpected card expiration')
        return value

    def capture(self, label):
        path = self.folder / (label + '.png')
        product.check_capture(path)
        self.event('capture', file=path.name, sha256=sha256(path)[7:], bytes=path.stat().st_size)
        require(abs(self.now - path.stat().st_mtime * 1000) < 5000, 'Stale screenshot')

    def click(self, name, project, revision, note, result, request=''):
        self.event('click', name=name, requestId=request, scope=f'{project} · r{revision}', note=note, result=result)

    def readback(self, receipt, name='confirm'):
        project, request = receipt['projectId'], receipt['requestId']
        exact(self.rpc(RECEIPT, project, dict(requestId=request)), receipt, 'Original receipt')
        self.status(project, receipt['revision'])
        self.click(name, project, receipt['revision'], '已回读原始回执。', receipt, request)

    def selection(self):
        self.key = 'UI-01'
        self.role()
        self.connect()
        projects = [self.first, self.second]
        exact(self.rpc('runtime.projects.list', self.first), dict(nextCursor=None, hasMore=False,
              projects=[dict(projectId=p, revision=0) for p in projects]), 'Fresh projects')
        self.event('selection', projects=projects, to=self.second, **{'from': self.first})
        self.select(self.second)
        self.status(self.second, 0)
        result = self.rpc('lifecycle.instance.list', self.second)
        exact(result, dict(projectId=self.second, revision=0, instances=[], readOnly=True, nextAfter=None,
                           observedAt=result['observedAt']), 'Fresh instance list')
        self.click('select', self.second, 0, '已选择项目。请先回读，再修改。', result)
        self.capture('selection')

    def editor(self, label, text, revision, request, path, issue):
        self.event('editor', bytes=len(text.encode()), sha256=digest(text))
        value = self.rpc(VALIDATE, self.second, dict(yaml=text))
        compilation = value['compilation']
        fixed = label == 'fixed'
        require(value['ready'] is False and value['validationDigest'] is None
                and compilation['valid'] is fixed and compilation['sourceDigest'] == 'sha256:' + digest(text)
                and [(x['path'], x['code']) for x in value['issues']] == [(path, issue)]
                and compilation['issues'] == ([] if fixed else value['issues']), 'Wrong draft validation')
        shown = dict(ready=False, issues=value['issues'])
        if fixed:
            shown['semanticDigest'] = compilation['effective']['semanticDigest']
            require(value['bindings']['issues'] == value['issues'], 'Missing binding rejection')
        if label == 'empty':
            require(value['issues'][0]['message'] == 'INVALID_INPUT', 'Lost empty editor failure')
        note = '已回读并校验项目配置。' if request else '已选择项目。请先回读，再修改。'
        self.click('checkYaml', self.second, revision, note, shown, request)
        self.capture(label)

    def drafts(self):
        self.key = 'UI-02'
        self.editor('empty', '', 0, '', '$', 'YAML_STRUCTURE')
        initial, fixed = [(self.folder / (k + '.yaml')).read_bytes().decode() for k in ('initial', 'fixed')]
        line = '    defaultBranch: isolated-testing\n'
        require(initial.strip() and 'defaultBranch:' not in initial and fixed.count(line) == 1
                and fixed.replace(line, '') == initial and '\nprojectId: ' + self.second + '\n' in initial,
                'Only the default branch may change')
        # The synthetic fixture is constant apart from this fresh project identity.
        require(digest(initial.replace(self.second, 'PROJECT')) ==
                'df8a01981ee4315307b3b115707318273d7ccae425fe8bd07fd7eb978d0dd119', 'Unknown card fixture')
        _clean(fixed)
        for label, revision, text, path, issue in (
                ('initial', 1, initial, 'config.implementation.defaultBranch', 'REQUIRED_FIELD'),
                ('fixed', 3, fixed, '$', 'BINDINGS_UNAVAILABLE')):
            self.role('draft.write')
            card = self.preview(self.second, label, revision - 1, text)
            receipt = self.submit(card, label)
            self.readback(receipt)
            rid = receipt['result']['revisionId']
            info = self.rpc('lifecycle.definition.inspect', self.second)
            require(info['active'] is None and info['draft']['id'] == rid
                    and info['draft']['sourceDigest'] == 'sha256:' + digest(text), 'Unexpected active draft')
            page = self.rpc('lifecycle.definition.source.read', self.second, dict(revisionId=rid, offset=0))
            exact(page, dict(revisionId=rid, totalBytes=len(text.encode()), nextOffset=None, encoding='base64',
                             sourceDigest='sha256:' + digest(text), data=base64.b64encode(text.encode()).decode()),
                  'MCP draft source')
            self.rpc('lifecycle.base.inspect', self.second)
            self.click('source', self.second, revision, '已回读并校验项目配置。', info, self.id(label))
            self.editor(label, text, revision, self.id(label), path, issue)
            if revision == 1:
                self.role('definition.activate')
                blocked = self.rpc(ACTIVATE, self.second, dict(revisionId=rid, validationDigest=None), write=('deny', 1))
                require(blocked['result']['revisionId'] == rid
                        and [(i['path'], i['code']) for i in blocked['result']['issues']] == [(path, issue)],
                        'Wrong activation denial')

    def recovery(self):
        self.key = 'UI-11'
        self.role('draft.write')
        project = self.drop
        text = 'projectId: ' + project + '\n'
        card = self.preview(project, 'drop', 0, text)
        saved = self.submit(card, 'drop')
        self.event('disconnect', peer=self.disconnected, headersSent=False, destroyed=True)
        self.event('interrupted', name='TypeError')
        self.event('click', name='confirm', scope=project, requestId=self.id('drop'), result=None,
                   note='HOST_ERROR · 请保留原请求并回读 ' + self.id('drop'))
        self.capture('interrupted')
        self.connect()
        self.status(project, 1)
        self.readback(saved, 'receipt')
        self.capture('drop')
        expired = self.preview(project, 'expiry', 1, text)
        self.event('wait', expiresAt=expired['expiresAt'])
        before = self.now
        self.submit(expired, 'expiry', 'CARD_EXPIRED')
        require(self.now - before >= 300000, 'Unobserved expiration')
        self.status(project, 1)
        foreign = self.preview(project, 'scope', 1, text)
        self.select(self.first)
        self.submit(foreign, 'scope', 'CARD_SCOPE')
        self.status(project, 1)

    def compare(self):
        self.key = 'UI-09'
        project = self.parity
        text = 'projectId: ' + project + '\n'
        card = self.preview(project, 'allow', 0, text)
        saved = self.submit(card, 'allow')
        self.readback(saved)
        self.capture('allow')
        self.role()
        self.preview(project, 'forbid', 1, text, 'FORBIDDEN')
        self.connect('text')
        self.role('draft.write')
        plain = self.rpc(SAVE, project, dict(yaml=text), write=('text', 1))
        require(plain['requestDigest'] == saved['requestDigest'], 'Card and text inputs differ')
        self.role()
        self.rpc(SAVE, project, dict(yaml=text), write=('readonly', 2), error='FORBIDDEN')
        self.status(project, 2)
        require(next(self.rows, None) is None, 'Unexpected event after parity case')

    def ledger(self):
        path = self.folder / 'state/service.sqlite'
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True, timeout=0)) as db:
            db.executescript('PRAGMA trusted_schema=OFF; PRAGMA query_only=ON; PRAGMA temp_store=MEMORY;')
            query = db.execute
            names = 'service_meta project_revisions objects receipts events audit sqlite_sequence'.split()
            require(set(query("SELECT name,type FROM sqlite_master WHERE type!='index'")) == {(k, 'table') for k in names}
                    and query('PRAGMA quick_check').fetchall() == [('ok',)]
                    and query('SELECT workspace_id,service_id FROM service_meta').fetchall() ==
                    [(self.summary['workspaceId'], self.summary['serviceId'])]
                    and dict(query('SELECT project_id,revision FROM project_revisions')) ==
                    {self.second: 3, self.drop: 1, self.parity: 2}, 'Unexpected service ledger')
            events = query('SELECT seq,project_id,revision,type,data,at FROM events ORDER BY seq').fetchall()
            records = query('SELECT project_id,principal_id,request_id,request_digest,data FROM receipts').fetchall()
            audit = query('SELECT project_id,revision,principal_id,request_id,request_digest,receipt_digest,'
                          'event_digest FROM audit').fetchall()
            require(len(self.commits) == len(events) == len(records) == len(audit) == 6, 'Wrong service effects')
            objects = {(p, k, i): parse(data) for p, k, i, data in query('SELECT project_id,kind,id,data FROM objects')}
            expected, pointers = set(), {}
            for index, (receipt, data) in enumerate(self.commits):
                p, rev, rid = receipt['projectId'], receipt['revision'], receipt['result']['revisionId']
                actor, key, request = ACTOR, receipt['requestId'], receipt['requestDigest']
                save = receipt['operation'] == SAVE
                event = 'definition-draft-saved' if save else 'definition-activation-blocked'
                at, body = receipt['at'], parse(events[index][4])
                exact(events[index], (index + 1, p, rev, event, canonical(body).decode(), at), 'Service event')
                value = dict(projectId=p, revision=rev, type=event, data=body, at=at)
                require(body['actorId'] == actor and body['revisionId'] == rid
                        and body['executionAuthorized'] is False and body['releaseAuthorized'] is False
                        and (p, actor, key, request, canonical(receipt).decode()) in records
                        and (p, rev, actor, key, request, digest(receipt), digest(value)) in audit,
                        'MCP and service events, audit or original receipts differ')
                if save:
                    ref = p, 'definition-revision', rid
                    require(objects[ref]['yaml'] == data['yaml']
                            and body['sourceDigest'] == 'sha256:' + digest(data['yaml']), 'Ledger draft differs')
                    pointers[p] = rid
                    expected.add(ref)
            for project, rid in pointers.items():
                ref = project, 'definition-pointer', 'draft'
                exact(objects[ref], dict(revisionId=rid), 'Original draft pointer')
                expected.add(ref)
            require(expected == objects.keys(), 'Unexpected active revision or other service state')


def _attest(summary, subject, pins):
    for origin in (summary['origin'], summary['proxy']):
        require(re.fullmatch(r'http://127\.0\.0\.1:[0-9]{4,5}', origin), 'Nonlocal automated driver')
        _port(int(origin.rsplit(':', 1)[1]))
    require(summary['origin'] != summary['proxy'] and re.fullmatch(UUID, summary['serviceId'])
            and re.fullmatch(r'\d+\.\d+\.\d+\.\d+', summary['chromium'])
            and DRIVER.resolve(strict=True) == DRIVER, 'Invalid service, browser or driver')
    exact(summary, dict(subject=subject, driverSha256=sha256(DRIVER)[7:], workspaceId='auto-' + subject['nonce'],
                        serviceId=summary['serviceId'], origin=summary['origin'], proxy=summary['proxy'],
                        chromium=summary['chromium'], widgetSha256=WIDGET, desktop=False, passed=True,
                        cleanup=CLEAN, files={k: v for k, v in pins.items() if k != 'summary.json'}),
          'Driver subject, inputs or cleanup')


def _indexes(evidence, c):
    root = product.private(evidence, folder=True) / ORIGINALS
    _private(root, {'original', 'launch.json'})
    folder = root / 'original'
    pins = _files(folder)
    launch_path = product.private(root / 'launch.json')
    require(0 < launch_path.stat().st_size <= 8192, 'Invalid launch receipt')
    launch = read_json(launch_path)
    summary = read_json(folder / 'summary.json')
    subject = _subject(c, launch['nonce'])
    _attest(summary, subject, pins)
    start, end = launch['startMs'], launch['endMs']
    require(type(start) is type(end) is int and 300000 <= end - start <= 600000
            and end <= time.time() * 1000, 'Invalid Chromium observation period')
    expected = _launch_receipt(subject, summary, start, end, c['attempt'])
    exact(launch, expected, 'Original driver output')
    raw = (folder / 'trace.jsonl').read_bytes().decode()
    _clean(raw)
    rows = [parse(line) for line in raw.splitlines()]
    replay = Replay(folder, summary, rows, start, end)
    replay.selection()
    replay.drafts()
    replay.recovery()
    replay.compare()
    replay.ledger()
    require(pins == _files(folder) and launch == read_json(launch_path), 'Originals changed during replay')
    indexes = {}
    for key in IDS:
        events = [row for row in rows if row['caseId'] == key]
        header = dict(schema=SCHEMA, caseId=key, subject=subject, serviceId=summary['serviceId'],
                      operationId=key + '-' + subject['nonce'], desktopQualified=False)
        native = dict(header, origin=SPEC['origin'], client='playwright', chromium=summary['chromium'],
                      transport='http-mcp', widgetSha256=WIDGET, eventsSha256=digest(events),
                      captures={r['file']: r['sha256'] for r in events if r['event'] == 'capture'})
        audit = dict(header, origin='runtime-audit', files=pins, nativeSha256=digest(native),
                     launchSha256=digest(launch), cleanup=CLEAN,
                     receipts=[digest(r['result']) for r in events if r.get('operation') in (SUBMIT, SAVE, ACTIVATE)
                               and r['error'] is None])
        indexes[key] = {'native.json': canonical(native), 'audit.json': canonical(audit)}
    return indexes


def verify(case, c, folder):
    require(selected(case, c) and folder.name == case['id'] and folder.parent.name == 'pre'
            and folder.parent.parent.name == 'acceptance-v011', 'Unexpected card qualification path')
    try:
        pins = product.inventory(folder, case, candidate=c)
        expected = _indexes(folder.parents[2], c)[case['id']]
        require(pins == {k: 'sha256:' + hashlib.sha256(v).hexdigest() for k, v in expected.items()}
                and pins == product.inventory(folder, case, candidate=c), 'Replaced automated card indexes')
        return dict(caseId=case['id'], kind='live', digest=canonical_sha(pins), apiBindings=[],
                    operation=canonical_sha(dict(id=json.loads(expected['native.json'])['operationId'])),
                    receipts=[*pins.values(), *json.loads(expected['audit.json'])['receipts']])
    except (KeyError, TypeError, IndexError, AttributeError, StopIteration, sqlite3.Error, OSError) as exc:
        raise ValueError('Incomplete automated card evidence') from exc


def _launch_receipt(subject, summary, start, end, attempt):
    return dict(schema='runtime-automated-card-launch/v1', nonce=subject['nonce'], attempt=attempt,
                startMs=start, endMs=end, collectorSha256=sha256(Path(__file__))[7:],
                stdoutSha256=digest(summary), driverSha256=summary['driverSha256'])


# The driver can only read its inputs and dependencies under /Users, and can
# only write to its fresh temporary directory. Never pass inherited credentials.
PROFILE = r"""
(version 1)
(allow default)
(deny network*)
(allow network-bind (local tcp "localhost:*"))
(allow network-inbound (local tcp "localhost:*"))
(allow network-outbound (remote tcp "localhost:*"))
(deny file-write*)
(allow file-write* (subpath (param "WORK")) (literal "/dev/null"))
(deny file-read-data (subpath "/Users"))
(allow file-read-data (subpath (param "WORK")) (subpath (param "PKG"))
 (subpath (param "PLAY")) (subpath (param "CORE")) (subpath (param "BROWSER")))
(deny process-exec (subpath "/Applications") (literal "/usr/bin/security") (literal "/bin/launchctl")
 (literal "/usr/bin/open") (literal "/usr/bin/osascript"))
"""


def _create(path, data):
    with path.open('xb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _run(root, subject, package, manifest, playwright, attempt):
    require(sys.platform == 'darwin' and os.uname().machine == 'arm64'
            and package.is_absolute() and package.resolve(strict=True) == package and package.is_dir()
            and not package.is_relative_to(ROOT) and not root.is_relative_to(package)
            and playwright.resolve(strict=True) == playwright == ROOT / 'node_modules/playwright/index.mjs',
            'Expected a separate installation and repository Playwright on Darwin arm64')
    browsers = Path(pwd.getpwuid(os.geteuid()).pw_dir) / 'Library/Caches/ms-playwright'
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        for name in ('tmp', 'home'):
            (work / name).mkdir(mode=0o700)
        _create(work / DRIVER.name, DRIVER.read_bytes())
        _create(work / MANIFEST, manifest.read_bytes())
        _create(work / 'input.json', canonical(dict(subject, packageRoot=str(package), playwrightPath=str(playwright),
                                                    manifestPath=str(work / MANIFEST))))
        env = dict(PATH='/usr/local/bin:/usr/bin:/bin', LANG='en_US.UTF-8', HOME=str(work / 'home'),
                   TMPDIR=str(work / 'tmp'), PLAYWRIGHT_BROWSERS_PATH=str(browsers))
        args = ['/usr/bin/sandbox-exec', '-D', f'WORK={work}', '-D', f'PKG={package}',
                '-D', f'PLAY={playwright.parent}', '-D', f'CORE={playwright.parents[1] / "playwright-core"}',
                '-D', f'BROWSER={browsers}', '-p', PROFILE, '/usr/local/bin/node', '--no-warnings',
                DRIVER.name, '--input', 'input.json', '--out', 'original']
        start = time.time_ns() // 1000000
        try:
            run = subprocess.run(args, cwd=work, env=env, capture_output=True, timeout=590, stdin=subprocess.DEVNULL)
        finally:
            # Retain even an incomplete result. Never auto-retry or reuse a failed attempt.
            if (work / 'original').is_dir() and not os.path.lexists(work / 'original/state/auth.json'):
                (work / 'original').rename(root / 'original')
        end = time.time_ns() // 1000000
        require(run.returncode == 0 and not run.stderr and len(run.stdout) <= 65536
                and not any((work / 'home').iterdir()) and not any((work / 'tmp').iterdir()),
                'Browser driver failed or left an open profile')
        summary = parse(run.stdout.decode())
        _attest(summary, subject, _files(root / 'original'))
        exact(summary, read_json(root / 'original/summary.json'), 'Browser stdout')
        _create(root / 'launch.json', canonical(_launch_receipt(subject, summary, start, end, attempt)))


def main():
    import acceptance_v011 as suite
    sys.path.insert(0, str(ROOT / 'tools/release/controller'))
    from v011 import _tar
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('candidate', 'evidence', 'package-root', 'playwright'):
        parser.add_argument('--' + arg, type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    c = read_json(args.candidate)
    require(c['deferred'], 'Automated cards apply only to Limited Preview')
    evidence = product.private(args.evidence, folder=True)
    source = evidence / ('source-ci-%d' % c['runId'])
    dist = source / 'distribution'
    suite.verify_distribution(c, dist)
    responses = {'actions/runs/%d' % c['runId']: read_json(product.private(source / 'run.json')),
                 'actions/artifacts/%d' % c['artifactId']: read_json(product.private(source / 'artifact.json'))}
    suite._ci_snapshot(c, evidence, dict(branch=c['branch'], responses=responses))
    inventory, _ = _tar((dist / ARCHIVE).read_bytes(), set(), standalone=True)
    exact(read_json(dist / MANIFEST)['files'], inventory, 'Standalone package and manifest')
    pre = evidence / 'acceptance-v011/pre'
    for directory in (pre.parent, pre):
        directory.mkdir(mode=0o700, exist_ok=True)
        product.private(directory, folder=True)
    require(not any(os.path.lexists(pre / key) for key in IDS), 'Never overwrite card evidence')
    root = evidence / ORIGINALS
    root.mkdir(mode=0o700)
    _run(root, _subject(c, secrets.token_hex(16)), args.package_root, dist / MANIFEST, args.playwright, c['attempt'])
    for key, files in _indexes(evidence, c).items():
        (pre / key).mkdir(mode=0o700)
        for name, body in files.items():
            _create(pre / key / name, body)
    print(json.dumps(dict(collected=list(IDS), desktopQualified=False, releaseAuthorized=False)))


if __name__ == '__main__':
    main()
