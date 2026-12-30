"""Replay redacted native receipts and independent Runtime audit for the R3 scenarios."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from http.client import HTTPException
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
from urllib.parse import unquote
import zlib

from common.sandbox import read_json, require, sha256
from common.store import canonical_sha
from controller.github import GitHub

ROOT = Path(__file__).resolve().parents[2]
VERSION = '0.11.0'


def _pipeline_module(name, folder='test/acceptance/v011'):
    path = ROOT / folder / (name + '.py')
    require(path.is_file() and path.resolve() == path, 'Missing project verifier')
    spec = importlib.util.spec_from_file_location(name.replace('-', '_') + '_v011', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


NEUTRAL = _pipeline_module('neutral-projects')
PIPE = _pipeline_module('project-pipeline')
SELF = _pipeline_module('self-production')
AUTOMATED = _pipeline_module('automated-card-v011', 'test/e2e-v0')

MAX_CAPTURE = 32 * 1024 * 1024
MAX_SCANLINES = 128 * 1024 * 1024
PATTERNS = {
    ':id': r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}',
    ':version': r'[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?',
    ':sha': r'[a-f0-9]{64}',
    ':model': r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}',
    ':glm': r'(?i)glm-[0-9][a-z0-9.-]*',
}
SUBJECT = ('caseId', 'version', 'sourceCommit', 'artifactSha256', 'kind',
           'hostId', 'instanceId', 'operationId')
HEADER = set(SUBJECT) | {'schema', 'origin', 'receiptId', 'capturedAt', 'facts'}
EXECUTION_ROUTES = ['host-subagent', 'opencode']
SUBSCENARIOS = {'HOST-08': 'EXEC-01', 'HOST-03': 'LLM-02', 'ORCH-01': 'ORCH-02', 'ORCH-04': 'HUM-05',
                'REC-01': 'REC-05', 'AUTH-07': 'AUTH-08', 'BUD-01': 'BUD-02', 'DASH-02': 'DASH-04'}
MODEL_ACCESS = dict(runtimeLauncher='opencode', route='api', modelAuthentication=['apiKey'],
                    credentialSource='scopedReference', ambientCredentials=False, authenticationFallback=False,
                    automaticPaidFallback=False, requiredDistinctModels=2, modelDiversityScope='release-qualification',
                    hostCredentialImport=False, automaticRouteChange=False)
SERVICE_INDEPENDENCE = dict(mode='background-service', clients=['cli', 'http-mcp'],
                            inventoryRequired=False, hostCredentialImports=False,
                            hostDelegationRequired=False, disconnect='independent-continues-host-waits',
                            reconnect='original-receipt')
SERVICE_CASES = ('HOST-01', 'HOST-02', 'HOST-03', 'R3-HOST-03')
MODEL_CHANGE = dict(caseId='LLM-08', disabled='reject-even-if-approved', controlled='approval-required',
                    priorOutcome='FAILED', independentApproval=True, automaticSwitch=False, providerAttempts=2)
PROVIDER_ROLES = {
    'LLM-08': ['first', 'next'],
    'LLM-01': ['developer', 'tester'], 'LLM-03': ['developer', 'tester'], 'LLM-07': ['developer', 'tester'],
    'HOST-03': ['developer'], 'AUTH-01': ['developer'], 'AUTH-02': ['tester'],
    'AUTH-03': ['developer'], 'AUTH-06': ['developer'],
    'R3-HOST-03': ['developer', 'tester'], 'R3-BUD-01': ['developer', 'tester'],
    'R3-ORCH-01': ['developer'],
}
# These are observed identifiers. The key reference digest covers its opaque registration ID,
# never the secret or a reusable grant. Compare actual model IDs, not profile labels.
BINDING_FIELDS = ('Model', 'Binding', 'Profile', 'Identity', 'KeyRefDigest', 'Budget', 'Request')



def private(path, *, folder=False):
    info = path.lstat()
    require(path.is_absolute() and path.resolve() == path and not path.is_relative_to(ROOT)
            and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == (0o700 if folder else 0o600)
            and (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
            'Expected a private unlinked input')
    return path


def inventory(folder, case, *, candidate=None):
    if case['id'] == 'PIPE-01':
        return PIPE.inventory(folder, case)
    private(folder, folder=True)
    names = {p.name for p in folder.iterdir()}
    # An attached scenario has its own inventory and audit. Keep its digest separate
    # to avoid a circular hash when it binds the parent's original evidence.
    if case['id'] in SUBSCENARIOS and 'r3' in names:
        private(folder / 'r3', folder=True)
        names.remove('r3')
    spec = case['limitedPreview'] if AUTOMATED.selected(case, candidate) else case
    evidence = spec['evidence']
    require(names == set(evidence), 'Wrong evidence inventory')
    pins = {}
    for name in evidence:
        path = private(folder / name)
        limit = 262144 if case['id'] == 'UI-10' and name.endswith('.yaml') else 65536
        require(0 < path.stat().st_size <= (MAX_CAPTURE if name == 'capture.png' else limit),
                'Invalid observation length')
        pins[name] = sha256(path)
    return pins


# These checks use an installed candidate and an independent service transcript.
# Development-only DOM fixtures cannot establish a Desktop or browser observation.
CARD_ROUTES = {
    'UI-03': ('testProfile/orchestration.profile.test', 'confirm/orchestration.profile.test',
              'saveProfile/orchestration.profile.save', 'confirm/orchestration.profile.save',
              'profile/orchestration.profile.inspect'),
    'UI-04': ('confirm/orchestration.workflow.save', 'diff/orchestration.workflow.validate',
              'team/orchestration.workflow.inspect'),
    'UI-05': ('confirm/orchestration.run.start', 'status/orchestration.run.inspect'),
    'UI-06': ('status/orchestration.run.inspect',),
    'UI-07': ('confirm/orchestration.run.control', 'confirm/orchestration.run.control'),
    'UI-08': ('confirm/lifecycle.authority.record', 'reload/runtime.status', 'replay/lifecycle.authority.record'),
    'UI-12': ('source/lifecycle.definition.inspect', 'source/lifecycle.definition.source.read',
              'source/lifecycle.base.inspect'),
}
HOST_ROUTES = {
    'UI-09': ('card-allowed', 'card-denied', 'text-allowed', 'text-denied'),
    'UI-11': ('reconnect', 'receipt', 'expired', 'foreign'),
}
MEMORY_CASES = tuple([f'MEM-{i:02}' for i in range(1, 11)] + [f'RET-{i:02}' for i in range(5, 19)])
FACT_CHOICES = {
    ':failure': ('WORKER_EXIT', 'QUALITY_REJECT'),
    ':phase': ('FAILED', 'REJECTED'),
    ':interruption': ('QUOTA_PAUSE', 'REAUTHORIZATION'),
    ':disposition': ('RECONCILE', 'COMPENSATION_DECISION'),
}


def qualification_contract(rows):
    cases = {row['id']: row for row in rows}
    AUTOMATED.validate_contract(cases)
    require(tuple(row['id'] for row in rows[-24:]) == MEMORY_CASES, 'Incomplete project memory matrix')
    for key in MEMORY_CASES:
        row = cases[key]
        require(row['phase'] == 'pre' and row['evidence'] == ['native.json', 'audit.json']
                and row['origin'] == {'MEM-03': 'runtime-service', 'RET-11': 'desktop'}.get(key, 'runtime-memory')
                and row['kind'] in (('live',) if key in ('MEM-03', 'RET-11') else ('live', 'fault'))
                and all(row['audit'].get(a) == '@' + n for a, n in (
                    ('originalOperation', 'sourceOperation'), ('ledgerDigest', 'sourceDigest'),
                    ('workspace', 'workspaceId'), ('project', 'projectId'), ('environment', 'environmentDigest')))
                and canonical_sha({'value': row['audit'].get('implicitGrants')}) == canonical_sha({'value': 0}),
                'Memory source or permission mismatch: ' + key)
    for key in (*CARD_ROUTES, *HOST_ROUTES, 'UI-01', 'UI-02', 'UI-10'):
        row = cases[key]
        automatic = key in CARD_ROUTES
        require(row['kind'] == 'live' and row['origin'] == ('browser' if automatic else 'desktop')
                and row['native']['client'] == ('playwright' if automatic else 'codex-desktop')
                and (row['native'].get('transport') == 'http-mcp' if automatic else row['native'].get('os') == 'darwin')
                and ('capture.png' in row['evidence']) == (key in ('UI-01', 'UI-02', 'UI-10')),
                'Wrong UI evidence boundary: ' + key)
        if automatic or key in HOST_ROUTES:
            files = ['native.json', 'audit.json', 'card.json' if automatic else 'host.json']
            if key == 'UI-03':
                files.extend(('profile-check.json', 'echo.json'))
                require(row['native'].get('method') == 'PAID_ECHO' and row['native'].get('initialMethod') == 'GET_MODEL'
                        and row['native'].get('explicitSelection') is True and row['native'].get('chargeWarning') is True
                        and row['audit'].get('providerReply') == '@responseDigest'
                        and row['audit'].get('providerRequest') == '@providerRequestDigest'
                        and row['audit'].get('verifiedBinding') == '@bindingDigest'
                        and all(row['audit'].get(k) == ':sha' for k in ('receiptDigest', 'ledgerDigest'))
                        and all(matches(row['audit'].get(k), 0, {}) for k in (
                            'logSecrets', 'plaintextKeys', 'artifactSecrets', 'taskBudgetDebits', 'executionGrants')),
                        'UI-03 requires an explicit paid check with independent receipts, ledger and provider readback')
            if key == 'UI-08':
                files.append('rejection.json')
                require(row['native'].get('action') == 'reject' and row['native'].get('replayError') == 'CARD_STALE'
                        and row['audit'].get('rejected') == '@candidate'
                        and all(row['audit'].get(k) == ':sha' for k in ('observationRef', 'ledgerDigest')),
                        'UI-08 requires explicit rejection and the original service records')
            require(row['evidence'] == files
                    and row['audit'].get('observedTrace') == '@traceSha256',
                    'Missing original event transcript: ' + key)
    rotation = cases['AUTH-06']
    require(rotation['kind'] == 'live' and rotation['origin'] == 'credential-store'
            and rotation['evidence'] == ['native.json', 'audit.json', 'developer.json', 'developer-grant.json',
                                         'rotation.json']
            and rotation['native'].get('oldDenial') == 'MODEL_CREDENTIAL'
            and rotation['audit'].get('rotationDigest') == ':sha'
            and rotation.get('compare') == ['oldKeyRefDigest != developerKeyRefDigest', 'oldBinding != developerBinding']
            and all(matches(rotation['audit'].get(k), 0, {}) for k in (
                'oldUses', 'foreignUses', 'replaysSent', 'aliasUses', 'modelFallbacks', 'providerMutations', 'dailyMutations')),
            'AUTH-06 requires scoped revocation, distinct protected credentials and replay denials')
    require(cases['AUTH-05']['kind'] == 'fault' and cases['LLM-08']['kind'] == 'live'
            and cases['LLM-08']['native'].get('firstOutcome') == 'FAILED'
            and cases['DEL-04']['audit'].get('recoveredReport') == '@reportDigest'
            and 'firstSession != nextSession' in cases['DEL-04']['compare'],
            'Missing recovery or installed memory journey')


def _verify_journey(folder, native, pins, receipts):
    key, facts = native['caseId'], native['facts']
    automatic = key in CARD_ROUTES
    filename = 'card.json' if automatic else 'host.json'
    trace = read_json(folder / filename)
    require(isinstance(trace, dict) and isinstance(trace.get('events'), list)
            and 0 < len(trace['events']) <= 256 and pins[filename] == 'sha256:' + facts['traceSha256'],
            'Missing or unbound journey events')
    events = trace['events']
    expected = dict(subject={k: native[k] for k in SUBJECT}, projectId=facts['projectId'],
                    client=facts['client'], events=events)
    if automatic:
        expected.update(schema='runtime-card-journey/v1', transport='http-mcp', resourceSha256=facts['resourceSha256'])
    else:
        expected.update(schema='runtime-desktop-journey/v1', os='darwin')
    require(trace == expected, 'Journey subject mismatch')
    end = timestamp(native['capturedAt'])
    previous = None
    actions = []
    for event in events:
        require(isinstance(event, dict) and 'at' in event, 'Invalid journey event')
        at = timestamp(event['at'])
        require((previous is None or previous <= at) and at <= end, 'Journey event out of order')
        previous = at
        if automatic:
            require(set(event) == {'action', 'operation', 'requestSha256', 'responseSha256', 'at'}
                    and all(matches(event[k], ':sha', {}) for k in ('requestSha256', 'responseSha256'))
                    and all(matches(event[k], ':id', {}) for k in ('action', 'operation')), 'Invalid MCP event')
            actions.append(event['action'] + '/' + event['operation'])
        else:
            require(set(event) == {'action', 'hostEventId', 'receiptId', 'operation', 'at'}
                    and all(matches(event[k], ':id', {}) for k in ('hostEventId', 'receiptId', 'operation')),
                    'Invalid Desktop event')
            actions.append(event['action'])
            receipts.extend((event['hostEventId'], event['receiptId']))
    if not automatic:
        primary = 2 if key == 'UI-09' else 1
        require(tuple(actions) == HOST_ROUTES[key]
                and events[primary]['operation'] == facts['textOperation' if key == 'UI-09' else 'pending']
                and len(receipts) == len(set(receipts)), 'Missing or replayed Desktop evidence')
        return
    prefix = ['select/runtime.card.select', 'select/runtime.status', 'select/lifecycle.instance.list']
    required = list(CARD_ROUTES[key])
    confirms = [a for a in required if a.startswith('confirm/')]
    writes = [a for a in actions if a.startswith('confirm/') and a in {
        'confirm/orchestration.profile.test', 'confirm/orchestration.profile.save',
        'confirm/orchestration.workflow.save', 'confirm/orchestration.run.start',
        'confirm/orchestration.run.control', 'confirm/lifecycle.authority.record'}]
    require(actions[:3] == prefix and writes == confirms, 'Missing selection or wrong number of submissions')
    cursor = 3
    for action in required:
        require(action in actions[cursor:], 'Missing ordered card operation: ' + action)
        cursor = actions.index(action, cursor) + 1
        if action in confirms:
            require(actions[cursor:cursor+2] == ['confirm/runtime.receipt.read', 'confirm/runtime.status'],
                    'Missing original confirmation receipt')
            cursor += 2
    return events


def _verify_ui03(folder, native, audit, events, receipts):
    """Join the original one-shot permit, durable ledger and HTTP MCP replies without retaining a body."""
    f, a = native['facts'], audit['facts']
    proof, echo = (read_json(folder / name) for name in ('profile-check.json', 'echo.json'))
    subject = {k: native[k] for k in SUBJECT}
    require(set(proof) == {'schema', 'subject', 'rpc', 'test', 'observed', 'save', 'ledger'}
            and proof['schema'] == 'runtime-ui03-profile-check/v1' and proof['subject'] == subject,
            'UI-03 missing original profile records')
    test, observed, save, ledger, rpc = (proof[k] for k in ('test', 'observed', 'save', 'ledger', 'rpc'))
    require(set(rpc) == {'test', 'testRead', 'save', 'saveRead'}
            and canonical_sha(dict(test=test, observed=observed, save=save)) == 'sha256:' + a['receiptDigest']
            and canonical_sha(ledger) == 'sha256:' + a['ledgerDigest'],
            'UI-03 independent receipt or ledger mismatch')
    common = dict(workspaceId=f['workspaceId'], projectId=f['projectId'], principalId=f['principalId'],
                  principalRevision=f['principalRevision'], checkId=f['checkId'], bindingDigest='sha256:' + f['bindingDigest'],
                  method='PAID_ECHO', maxRequests=1, maxOutputTokens=64, timeoutMs=45000, maxCostMicros=None)
    expires = test['result']['expiresAt']
    permit = dict(common, schema='runtime-profile-check/v2', expiresAt=expires)
    permit_digest = canonical_sha(permit)
    request, challenge = ledger['requestDigest'], ledger['challengeDigest']
    require(all(isinstance(d, str) and re.fullmatch('sha256:[a-f0-9]{64}', d) for d in (request, challenge))
            and len({request, challenge, 'sha256:' + f['responseDigest'], 'sha256:' + f['providerRequestDigest']}) == 4,
            'UI-03 missing or reused provider identifiers')
    usage = {k: echo[k] for k in ('inputTokens', 'outputTokens', 'tokens')}
    require(all(matches(v, ':positive', {}) and v <= 2**53 - 1 for v in usage.values())
            and usage['outputTokens'] <= 64 and usage['tokens'] == usage['inputTokens'] + usage['outputTokens'],
            'UI-03 invalid or incomplete provider usage')
    # Independent observer hashes the original request, reply and returned text.
    # The echoed value is checked against the pre-dispatch challenge without exporting either.
    reply = dict(usage, responseDigest='sha256:' + f['responseDigest'], costMicros=None, http=200,
                 providerRequestDigest='sha256:' + f['providerRequestDigest'], observedModel=f['observedModel'])
    expected = dict(reply, schema='runtime-ui03-provider/v1', subject=subject, origin='model-service',
                    receiptId=echo['receiptId'], sentAt=echo['sentAt'], receivedAt=echo['receivedAt'],
                    provider=f['provider'], requestedModel=f['model'], checkId=f['checkId'], protocol='openai-chat',
                    method='POST', path='/chat/completions', content='synthetic', stream=False, tools=0,
                    requests=1, redirects=0, retries=0, fallbacks=0, maxOutputTokens=64, finishReason='stop',
                    requestDigest=request, echoDigest=challenge)
    require(canonical_sha(echo) == canonical_sha(expected), 'UI-03 independent provider readback mismatch')
    deadline, checked = ledger['deadline'], ledger['checkedAt']
    require(all(type(n) is int and 0 < n <= 2**53 - 1 for n in (deadline, checked, expires)),
            'UI-03 invalid grant or request interval')
    initial = dict(common, schema='runtime-profile-ledger/v1', permitDigest=permit_digest,
                   requestId=f['testRequest'], requestDigest=request, challengeDigest=challenge, deadline=deadline,
                   status='UNRESOLVED', checkedAt=None, **dict.fromkeys(reply))
    require(canonical_sha(ledger) == canonical_sha(dict(initial, status='VERIFIED', checkedAt=checked, **reply)),
            'UI-03 grant, billing or provider result differs from the dedicated ledger')
    profile = dict(profileId=f['profile'], roleId=f['roleId'], expiresAt=expires)
    intent = dict(initial, **profile, ledgerDigest=canonical_sha(initial), receiptId=None)
    connection = dict(ledger, **profile, ledgerDigest=canonical_sha(ledger), receiptId=observed['requestId'])
    saved = dict(profile, checkId=f['checkId'], bindingDigest=common['bindingDigest'], permitDigest=permit_digest,
                 method='PAID_ECHO', checkDigest=canonical_sha(connection), ledgerDigest=canonical_sha(ledger))
    revision = test['revision']
    require(matches(revision, ':positive', {}) and test['requestDigest'] != save['requestDigest']
            and observed['requestDigest'] == canonical_sha(dict(operation='profile-check-result',
                projectId=f['projectId'], input=connection))[7:], 'UI-03 missing original result receipt')
    for i, (row, request_id, operation, result) in enumerate((
            (test, f['testRequest'], 'orchestration.profile.test', intent),
            (observed, observed['requestId'], 'profile-check-result', connection),
            (save, f['saveRequest'], 'orchestration.profile.save', saved))):
        require(matches(row['requestDigest'], ':sha', {}) and canonical_sha(row) == canonical_sha(dict(
            requestId=request_id, operation=operation, projectId=f['projectId'], principalId=f['principalId'],
            revision=revision+i, requestDigest=row['requestDigest'], at=row['at'], result=dict(result, releaseAuthorized=False))),
            'UI-03 wrong permit, principal, mode, status, revision or saved binding')
    # Match the signed preview path and the exact two service receipts read
    # through HTTP MCP. No signed form or credential is exported in the trace.
    relevant = [e for e in events if e['operation'] in (
        'orchestration.profile.test', 'orchestration.profile.save', 'runtime.receipt.read')]
    require([e['action'] for e in relevant] == ['testProfile', 'confirm', 'confirm', 'saveProfile', 'confirm', 'confirm']
            and not any(e['action'] == 'replay' for e in events), 'UI-03 unexpected preview, retry or replay')
    for index, key, row in ((1, 'test', test), (2, 'testRead', test), (4, 'save', save), (5, 'saveRead', save)):
        packet = json.dumps(dict(requestId=rpc[key], result=row), sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        reply_bytes = json.dumps(dict(content=[dict(type='text', text=packet)]), separators=(',', ':'), ensure_ascii=False)
        require(hashlib.sha256(reply_bytes.encode()).hexdigest() == relevant[index]['responseSha256'],
                'UI-03 unbound HTTP MCP submission or receipt readback')
    def ms(row):
        return round(timestamp(row['at']).timestamp() * 1000)

    sent, received = (timestamp(echo[k]).timestamp() * 1000 for k in ('sentAt', 'receivedAt'))
    require(ms(relevant[0]) <= ms(test) <= sent <= received <= checked <= ms(observed)
            <= ms(relevant[1]) <= ms(relevant[3]) <= ms(save) <= ms(relevant[4]) < expires
            and checked <= deadline <= min(expires, ms(test) + 45000),
            'UI-03 missing pre-dispatch intent, timely observation or valid separate save')
    receipts.extend((f['checkId'], f['testRequest'], f['saveRequest'], observed['requestId'],
                     f['providerRequestDigest'], echo['receiptId'], *rpc.values()))


def _ui08_replies(events, rpc, receipt, replay_error):
    # Reconstruct the original MCP envelopes without exporting a signed card.
    def encoded(data, *, ordered=False):
        return json.dumps(data, ensure_ascii=False, separators=(',', ':'), sort_keys=not ordered)

    require(set(rpc) == {'confirm', 'read', 'replay'}, 'UI-08 missing MCP reply identifiers')
    selected = [e for e in events if e['action'] == 'replay' or e['operation'] == 'runtime.receipt.read'
                or (e['operation'] == 'lifecycle.authority.record' and e['action'] == 'confirm')]
    require([(e['action'], e['operation']) for e in selected] == [
        ('confirm', 'lifecycle.authority.record'), ('confirm', 'runtime.receipt.read'),
        ('replay', 'lifecycle.authority.record')]
        and selected[0]['requestSha256'] == selected[2]['requestSha256']
        and timestamp(receipt['at']) <= timestamp(selected[0]['at']), 'UI-08 missing or different replay')
    for event, role in zip(selected, ('confirm', 'read', 'replay')):
        packet = dict(requestId=rpc[role])
        if role == 'replay':
            packet['error'] = dict(code=replay_error,
                                   message='Read the original receipt and review the current project revision')
        else:
            packet['result'] = receipt
        reply = dict(content=[dict(type='text', text=encoded(packet, ordered=role == 'replay'))])
        if role == 'replay':
            reply['isError'] = True
        require(hashlib.sha256(encoded(reply, ordered=True).encode()).hexdigest() == event['responseSha256'],
                'UI-08 unbound rejection, readback or stale-card response')


def _ui08_ledger(proof, audit, stage_id):
    ledger, facts = proof['ledger'], audit['facts']
    require(set(ledger) == {'releaseDecisions', 'stage-request', 'stage-progress', 'stage-execution-intent',
                            'audit', 'receipts'}
            and ledger['releaseDecisions'] == [proof['decision']['ref']]
            and canonical_sha(ledger) == 'sha256:' + facts['ledgerDigest'], 'UI-08 incomplete ledger')
    requests, progress, intents = (ledger[k] for k in ('stage-request', 'stage-progress', 'stage-execution-intent'))
    ids = proof['instance']['requestIds']
    require(isinstance(ids, list) and all(isinstance(x, dict) for x in (requests, progress, intents))
            and len(ids) == len(requests) and set(ids) == set(requests) == set(progress)
            and set(intents) <= set(requests) and all(matches(i, ':id', {}) for i in ids)
            and all(matches(v, ':id', {}) for v in requests.values())
            and [i for i in ids if requests[i] == 'release-decision'] == [stage_id]
            and 'publication' not in requests.values(), 'UI-08 missing stage or extra release/publication request')
    pending = 0
    for i, row in progress.items():
        require(set(row) == {'phase', 'terminal'} and type(row['terminal']) is bool
                and row['phase'] == ('FAILED' if i == stage_id else 'COMPLETE'),
                'UI-08 unresolved or inconsistent stage progress')
        pending += int(not row['terminal'])
    for state in intents.values():
        require(state in ('QUEUED', 'CLAIMED', 'STOPPED', 'COMPLETED'), 'UI-08 invalid execution intent')
        pending += int(state in ('QUEUED', 'CLAIMED'))

    # Both projections are ordered by original revision, starting at one.
    entries, receipts = ledger['audit'], ledger['receipts']
    require(isinstance(entries, list) and isinstance(receipts, list)
            and len(entries) == facts['afterRevision'] and entries == receipts
            and all(isinstance(row, list) and len(row) == 3 and matches(row[0], ':id', {})
                    and matches(row[1], ':id', {}) and matches(row[2], ':sha', {}) for row in entries)
            and len({(p, r) for p, r, _ in entries}) == len(entries), 'UI-08 unmatched audit or receipt')
    for row in (proof['receipt'], proof['observedReceipt']):
        require(entries[row['revision'] - 1] == [row['principalId'], row['requestId'], canonical_sha(row)[7:]],
                'UI-08 receipt differs from committed audit')
    require(audit['cleanup']['pendingOperations'] == pending, 'UI-08 unreported pending operations')


def _verify_ui08(folder, native, audit, events, receipts):
    proof = read_json(folder / 'rejection.json')
    f, a = native['facts'], audit['facts']
    require(set(proof) == {'schema', 'subject', 'rpc', 'receipt', 'observedReceipt', 'decision', 'instanceRelease',
                           'revocation', 'material', 'progress', 'instance', 'ledger'}
            and proof['schema'] == 'runtime-ui08-rejection/v1'
            and proof['subject'] == {k: native[k] for k in SUBJECT}, 'UI-08 unbound rejection proof')
    stage_id, instance_id = f['stageRequestId'], native['instanceId']
    scope = dict(workspaceId=f['workspaceId'], projectId=f['projectId'])
    candidate, material = 'sha256:' + f['candidate'], 'sha256:' + f['materialDigest']
    decision, receipt, observed = proof['decision'], proof['receipt'], proof['observedReceipt']
    authority = decision['ref']
    require(isinstance(authority, str) and re.fullmatch('authority:sha256:[a-f0-9]{64}', authority)
            and proof['instanceRelease'] == dict(authorityRef=authority) and proof['revocation'] is None
            and decision == dict(scope, ref=authority, kind='release', choice='REJECT', principalId=receipt['principalId'],
                                 reviewDigest='sha256:' + f['reviewDigest'], subject=dict(instanceId=instance_id,
                                 candidateDigest=candidate, releaseMaterialDigest=material, expiresAt=decision['subject']['expiresAt']))
            and proof['material'] == dict(scope, instanceId=instance_id, stageRequestId=stage_id,
                                         candidateDigest=candidate, digest=material, releaseAuthorized=False)
            and proof['material']['releaseAuthorized'] is False, 'UI-08 superseded, revoked or unrelated rejection')
    result = dict(authorityRef=authority, status='REJECTED', kind='release', reviewDigest=decision['reviewDigest'],
                  instanceId=instance_id, executionDispatched=False)
    for row, operation, revision in ((receipt, 'lifecycle.authority.record', f['beforeRevision'] + 1),
                                     (observed, 'lifecycle.stage.observed', f['beforeRevision'] + 2)):
        require(set(row) == {'projectId', 'requestId', 'operation', 'principalId', 'revision', 'requestDigest', 'result', 'at'}
                and row['projectId'] == f['projectId'] and row['operation'] == operation
                and matches(row['revision'], ':positive', {}) and row['revision'] == revision
                and matches(row['requestDigest'], ':sha', {}), 'UI-08 wrong receipt or intervening write')
    require(receipt['requestId'] == f['requestId'] and canonical_sha(receipt['result']) == canonical_sha(result)
            and observed['revision'] == a['afterRevision'] and observed['principalId'] == 'runtime:observer',
            'UI-08 unexpected release decision, dispatch or replay effect')
    _ui08_replies(events, proof['rpc'], receipt, f['replayError'])

    progress, instance = proof['progress'], proof['instance']
    observation = progress['observation']
    reason, ref = 'RELEASE_REJECTED', 'sha256:' + a['observationRef']
    evidence = dict(schema='runtime-stage-observation/v1', requestId=stage_id, observation=observation,
                    reason=reason, observedAt=progress['observedAt'])
    require(canonical_sha(evidence) == ref and progress['terminal'] is True
            and progress == dict(requestId=stage_id, phase='FAILED', terminal=True, reason=reason,
                                observation=observation, observationRef=ref, observedAt=evidence['observedAt'],
                                handle=dict(releaseRequestId=stage_id))
            and observed['result'] == dict(stageRequestId=stage_id, phase='FAILED', observationRef=ref)
            and observed['requestDigest'] == canonical_sha(dict(projectId=f['projectId'], operation=observed['operation'],
                input=dict(stageRequestId=stage_id, observationRef=ref, reason=reason)))[7:],
            'UI-08 missing exact immutable rejection observation')
    outcome = observation['outcome']
    rejected = 'runtime:release-rejected/' + authority + '/' + material
    for expiry in (decision['subject']['expiresAt'], outcome['expiresAt']):
        require(isinstance(expiry, str) and expiry.endswith('Z')
                and timestamp(observed['at']) < datetime.fromisoformat(expiry[:-1] + '+00:00'),
                'UI-08 expired decision or request')
    require(all(re.fullmatch('sha256:[a-f0-9]{64}', observation[k]) for k in ('inputDigest', 'adapterDigest'))
            and observation == dict(requestId=stage_id, inputDigest=observation['inputDigest'],
                adapterDigest=observation['adapterDigest'], phase='FAILED', handle=progress['handle'], outcome=outcome)
            and outcome == dict(requestId=stage_id, inputDigest=observation['inputDigest'], status='FAILED',
                               checks=[], receiptRef=rejected, expiresAt=outcome['expiresAt'])
            and timestamp(receipt['at']) <= timestamp(progress['observedAt']) <= timestamp(observed['at'])
            <= timestamp(audit['capturedAt']), 'UI-08 out-of-order or mismatched terminal outcome')
    stage = dict(requestId=stage_id, inputDigest=outcome['inputDigest'], status='FAILED', receiptRef=rejected,
                 attempts=1, outcomeDigest=canonical_sha(outcome), expiresAt=outcome['expiresAt'])
    publication = dict(attempts=0, status='PENDING', requestId=None)
    require(canonical_sha(instance) == canonical_sha(dict(id=instance_id, candidateDigest=candidate,
            requestIds=instance['requestIds'], stages={'release-decision': stage, 'publication': publication})),
            'UI-08 candidate, terminal state or publication changed')
    _ui08_ledger(proof, audit, stage_id)
    receipts.extend([f['requestId'], stage_id, observed['requestId'], authority, *proof['rpc'].values()])


def _verify_interruption(native):
    facts = native['facts']
    completed, paused, recovered, settled = (timestamp(facts[k]) for k in (
        'completedAt', 'pausedAt', 'recoveredAt', 'settledAt'))
    require(completed <= paused < recovered <= settled <= timestamp(native['capturedAt']),
            'Quota recovery must reconcile the original successful request before settlement')


def matches(value, spec, context):
    if isinstance(spec, str):
        if spec.startswith('@'):
            spec = context[spec[1:]]
        elif spec == ':utc':
            timestamp(value)
            return True
        elif spec in FACT_CHOICES:
            return value in FACT_CHOICES[spec]
        elif spec == ':count':
            return type(value) is int and value >= 0
        elif spec == ':atMostOnce':
            return type(value) is int and value in (0, 1)
        elif spec == ':positive':
            return type(value) is int and value > 0
        elif spec in PATTERNS:
            return isinstance(value, str) and re.fullmatch(PATTERNS[spec], value) is not None and value.lower() not in (
                'unknown', 'pending', 'unavailable', 'deferred', 'mock', 'simulated', 'skipped', 'null')
        else:
            require(not spec.startswith(':'), 'Unknown fact type')
    return type(value) is type(spec) and value == spec


def compare(expression, facts):
    # Only the fixed catalog contains comparisons. Never evaluate input as code.
    tokens = expression.split()
    if len(tokens) == 5:
        a, op, b, eq, result = tokens
        require(op in ('+', '-') and eq == '=' and all(type(facts[k]) is int for k in (a, b, result)),
                'Invalid arithmetic')
        return facts[result] == (facts[a] + facts[b] if op == '+' else facts[a] - facts[b])
    a, op, b = tokens
    if op == '!=':
        return type(facts[a]) is type(facts[b]) and facts[a] != facts[b]
    require(op in ('<', '<=') and type(facts[a]) is type(facts[b]) is int, 'Invalid comparison')
    return facts[a] < facts[b] if op == '<' else facts[a] <= facts[b]


def service_contract(rows):
    indexed = {row['id']: row for row in rows if row['id'] in SERVICE_CASES}
    require(set(indexed) == set(SERVICE_CASES), 'Missing independent service checks')
    for key, row in indexed.items():
        n, a = row['native'], row['audit']
        require(row['kind'] == 'live' and row['origin'] == 'runtime-service'
                and not {'codexExecutables', 'codexConfigs', 'codexIdentities'}.intersection(set(n) | set(a))
                and n.get('service') == ':id' and a.get('runningService') == '@service'
                and canonical_sha({k: a.get(k) for k in ('hostCredentialImports', 'hostDelegations')})
                == canonical_sha(dict(hostCredentialImports=0, hostDelegations=0)),
                'Require service evidence independent of Codex credentials and delegation')
    life, mcp = indexed['HOST-01'], indexed['HOST-02']
    require(life['native'].get('client') == 'cli' and life.get('compare') == ['initialPid != restartedPid']
            and life['audit'].get('cliReadback') == '@service' and life['audit'].get('stopped') is True
            and life['audit'].get('launcherExited') is True
            and mcp['native'].get('client') == 'http-mcp' and mcp['native'].get('owner') == ':id'
            and all(mcp['native'].get(k) == ':sha' for k in ('draft', 'validationDigest', 'workflowDigest'))
            and mcp.get('compare') == ['draft != validationDigest', 'draft != workflowDigest',
                                       'validationDigest != workflowDigest']
            and mcp['audit'].get('activeDraft') == '@draft'
            and mcp['audit'].get('activeValidation') == '@validationDigest'
            and mcp['audit'].get('activeWorkflow') == '@workflowDigest'
            and mcp['audit'].get('activatedBy') == '@owner' and mcp['audit'].get('ownerDecision') == ':id'
            and mcp['audit'].get('activeProject') == '@projectId',
            'Service restart or scoped MCP activation checks missing')


def check_facts(case, c, instance, native, audit):
    require(isinstance(native, dict) and isinstance(audit, dict)
            and set(native) == set(case['native']) and set(audit) == set(case['audit'])
            and not set(native).intersection(audit), 'Missing, extra or ambiguous observations')
    values = {**native, **audit}
    # Candidate pins take precedence over identically named observation fields.
    context = {**values, **{key: c[key] for key in (
        'runId', 'sourceCommit', 'artifactId', 'artifactSha256', 'tag', 'version', 'releaseId') if key in c},
        'instanceId': instance}
    for group in ('native', 'audit'):
        for name, spec in case[group].items():
            # EXEC-01 binds the observed OpenCode version, distinct from Runtime's version.
            ref = values if name == 'allowedVersion' else context
            require(matches(values[name], spec, ref), 'Observation mismatch: ' + name)
    for condition in case.get('compare', []):
        require(compare(condition, values), 'Observation mismatch: ' + condition)


def timestamp(value):
    require(isinstance(value, str) and value.endswith('Z'), 'Expected UTC observation time')
    stamp = datetime.fromisoformat(value[:-1] + '+00:00')
    require(stamp <= datetime.now(timezone.utc), 'Future observation')
    return stamp


def _scanlines(header):
    require(len(header) == 13, 'Invalid PNG header')
    width, height, depth, color, compression, method, interlace = struct.unpack('>IIBBBBB', header)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    require(0 < width <= 16384 and 0 < height <= 16384 and depth in depths.get(color, ())
            and compression == method == 0 and interlace in (0, 1), 'Unsupported PNG header')
    # Adam7 encodes seven independently filtered subimages. Empty passes have no rows.
    passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
              (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)) if interlace else ((0, 0, 1, 1),)
    rows = []
    for x, y, dx, dy in passes:
        columns = len(range(x, width, dx))
        if columns:
            stride = 1 + (columns * depth * channels[color] + 7) // 8
            rows.extend([stride] * len(range(y, height, dy)))
    require(0 < sum(rows) <= MAX_SCANLINES, 'PNG decompression budget exceeded')
    return rows, color, depth


def check_capture(path):
    """Validate a complete, bounded static PNG. Pixel meaning still needs independent review."""
    with path.open('rb') as stream:
        raw = stream.read(MAX_CAPTURE + 1)
    require(len(raw) <= MAX_CAPTURE and raw[:8] == b'\x89PNG\r\n\x1a\n', 'Invalid PNG signature or size')
    offset = 8
    compressed = bytearray()
    rows = None
    palette = data = ended = False
    for _ in range(65536):
        require(offset + 12 <= len(raw), 'Truncated PNG')
        size, kind = struct.unpack_from('>I4s', raw, offset)
        end = offset + 8 + size
        require(end + 4 <= len(raw) and re.fullmatch(b'[A-Za-z]{2}[A-Z][A-Za-z]', kind)
                and zlib.crc32(raw[offset + 4:end]) == struct.unpack_from('>I', raw, end)[0],
                'Invalid PNG chunk or CRC')
        payload = raw[offset + 8:end]
        offset = end + 4
        if rows is None:
            require(kind == b'IHDR', 'Missing initial PNG header')
            rows, color, depth = _scanlines(payload)
        elif kind == b'PLTE':
            require(not palette and not data and color not in (0, 4) and size % 3 == 0
                    and 0 < size <= 768 and (color != 3 or size // 3 <= 1 << depth), 'Invalid PNG palette')
            palette = True
        elif kind == b'IDAT':
            require(not ended and (color != 3 or palette), 'Invalid PNG data sequence')
            data = True
            compressed.extend(payload)
        elif kind == b'IEND':
            require(compressed and not payload and offset == len(raw), 'Missing PNG data or trailing bytes')
            break
        else:
            require(kind[0] & 0x20 and kind not in (b'acTL', b'fcTL', b'fdAT'), 'Unknown critical or animated PNG')
            ended = data
    else:
        raise ValueError('PNG chunk count limit')
    size = sum(rows)
    decoder = zlib.decompressobj()
    try:
        decoded = decoder.decompress(compressed, size + 1)
    except zlib.error as error:
        raise ValueError('Unreadable PNG image data') from error
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail
            and len(decoded) == size, 'Invalid PNG image length')
    offset = 0
    for stride in rows:
        require(decoded[offset] <= 4, 'Unknown PNG scanline filter')
        offset += stride


def distinct(first, second):
    require(first['project'] == second['project']
            and all(first[k] != second[k] for k in BINDING_FIELDS),
            'Expected two independent model calls, bindings, API identities and budgets in one project')


def _verify_exchanges(role, native, audit, grant, provider, grant_fields, provider_fields, receipts, seen):
    """Bind one tool task to every approved exchange and to the independent billing export."""
    facts, observed = native['facts'], audit['facts']
    grants, calls = grant.get('exchanges'), provider.get('exchanges')
    limit = grant.get('maxCalls')
    require(type(limit) is int and 1 <= limit <= 2 and isinstance(grants, list)
            and isinstance(calls, list) and len(grants) == len(calls) == limit,
            'Missing or unauthorized model exchange')
    task = {key: grant.get(key) for key in ('taskId', 'attemptId', 'runtimeOperationId')}
    require(all(matches(value, ':id', {}) for value in task.values())
            and task['taskId'] not in seen['tasks']
            and task['taskId'] == observed.get(role + 'Task', task['taskId']),
            'Missing or reused role task')
    # Registration and authorization precede the response. The provider request ID
    # on the grant is a readback join, never evidence of pre-authorization by itself.
    route = {k: grant.get(k) for k in ('workspaceId', 'principalId', 'provider', 'requestedModel')}
    require(all(matches(v, ':model' if k == 'requestedModel' else ':id', {}) for k, v in route.items()),
            'Invalid grant route')
    cap = grant.get('maxTokens')
    require(matches(cap, ':positive', {}) and cap <= 2**53 - 1, 'Invalid token authorization')
    grant_fields.update(route, maxTokens=cap)
    tool_id = provider.get('toolCallSha256')
    finished = provider.get('toolCompletedAt')
    require(matches(tool_id, ':sha', {}), 'Missing original tool identity')
    completed = timestamp(finished)
    provider_fields.update(route, toolCallSha256=tool_id, toolCompletedAt=finished,
                           toolExit=0, workerExit=0, state='SUBMITTED')
    seen['tasks'].add(task['taskId'])
    receipts.extend((task['attemptId'], task['runtimeOperationId']))
    if native['caseId'] in ('AUTH-01', 'AUTH-06'):
        require(observed['authorizedTasks'] == 1 and observed['authorizedCalls'] == limit,
                'Authorization count does not match task or exchanges')

    grant_fields.update(task, schema='runtime-v011-api-key-grant/v2', maxCalls=limit, exchanges=grants)
    provider_fields.update(task, schema='runtime-v011-provider/v3', exchanges=calls)
    prev = timestamp(grant['capturedAt'])
    total = 0
    for seq, (permit, call) in enumerate(zip(grants, calls), 1):
        require(isinstance(permit, dict) and isinstance(call, dict), 'Invalid exchange record')
        pair = dict(sequence=seq, requestId=call.get('requestId'), grantId=call.get('grantId'),
                    requestSha256=call.get('requestSha256'), purpose='tool' if seq == 1 else 'tool-result',
                    toolResultSha256=None if seq == 1 else provider_fields['toolResultSha256'])
        if seq == 2:
            # The authorized wire status can differ from the local tool output.
            status = call.get('returnedStatusSha256')
            require(matches(status, ':sha', {}), 'Missing returned tool status')
            pair.update(toolCallSha256=tool_id, returnedStatusSha256=status)
        require(matches(pair['grantId'], ':id', {}) and matches(pair['requestId'], ':id', {})
                and (seq != 1 or pair['requestId'] == provider_fields['requestId']),
                'Unbound exchange identity')
        response = call.get('responseSha256')
        for digest in (pair['requestSha256'], response):
            require(matches(digest, ':sha', {}) and digest not in seen['messages'], 'Reused or invalid exchange')
            seen['messages'].add(digest)
        tokens, cost = call.get('tokens'), call.get('costMicros')
        require(matches(tokens, ':positive', {}) and (cost is None or type(cost) is int and cost >= 0),
                'Missing or invalid exchange usage')
        allowed, received = permit.get('authorizedAt'), call.get('receivedAt')
        require(total + tokens <= cap, 'Authorized token budget exceeded')
        require(canonical_sha(permit) == canonical_sha(dict(pair, authorizedAt=allowed, remainingTokens=cap-total))
                and canonical_sha(call) == canonical_sha(dict(pair, receivedAt=received, responseSha256=response,
                                                            tokens=tokens, costMicros=cost)),
                'Grant does not match provider exchange')
        require(prev <= timestamp(allowed) <= timestamp(received)
                and (seq != 1 or allowed == grant['capturedAt']), 'Out-of-order model exchange')
        prev = timestamp(received)
        if seq == 1:
            require(prev <= completed <= timestamp(native['capturedAt']), 'Unbound tool execution')
            prev = completed if limit == 2 else prev
        receipts.extend((pair['grantId'], pair['requestId']))
        total += tokens
        if cost is None:
            seen['missingCost'] = True

    require(prev == timestamp(provider['capturedAt']) <= timestamp(native['capturedAt'])
            and total == provider_fields.get('tokens', total), 'Incomplete role usage or late model result')
    proof = dict(grant=grant, firstResponse=calls[0]['responseSha256'], toolCallSha256=tool_id,
                 toolCompletedAt=finished, toolResultSha256=provider_fields['toolResultSha256'],
                 toolExit=0, workerExit=0, state='SUBMITTED',
                 continuation=calls[1]['requestSha256'] if limit == 2 else None)
    require(canonical_sha(proof) == 'sha256:' + observed[role + 'ExecutionDigest'],
            'Independent grant and tool execution mismatch')
    ledger = dict(task, **route, role=role, model=facts[role + 'Model'], identityId=facts[role + 'Identity'],
                  projectId=facts['projectId'], instanceId=native['instanceId'], bindingId=facts[role + 'Binding'],
                  profileId=facts[role + 'Profile'], keyRefDigest=facts[role + 'KeyRefDigest'],
                  budgetId=facts[role + 'Budget'], exchanges=calls)
    require(canonical_sha(ledger) == 'sha256:' + observed[role + 'LedgerDigest'],
            'Independent role ledger mismatch')


def _verify_api_call(folder, role, native, audit, receipts, seen):
    facts = native['facts']
    grant = read_json(folder / (role + '-grant.json'))
    provider = read_json(folder / (role + '.json'))
    identity = facts[role + 'Identity']
    model, request = facts[role + 'Model'], facts[role + 'Request']
    # A route label cannot identify the credential used. Bind the explicit authorization
    # event and independent service response to the same role, identity and request.
    change = native['caseId'] == 'LLM-08'
    common = dict(role=facts['roleId'] if change else role, authentication='apiKey', route='api', model=model,
                  requestId=request, identityId=identity)
    grant_fields = dict(common, schema='runtime-v011-api-key-grant/v1', origin='credential-store',
                        executor='opencode', credentialSource='scopedReference', state='ACTIVE',
                        legacyImports=0, ambientCredentialUses=0, projectId=facts['projectId'],
                        bindingId=facts[role + 'Binding'], profileId=facts[role + 'Profile'],
                        keyRefDigest=facts[role + 'KeyRefDigest'], budgetId=facts[role + 'Budget'])
    if native['caseId'] == 'AUTH-06':
        try:
            _verify_rotation(folder, native, audit, grant, receipts)
        except (KeyError, TypeError, AttributeError, IndexError) as error:
            raise ValueError('AUTH-06 malformed rotation evidence') from error
    if native['caseId'] in ('AUTH-01', 'AUTH-03'):
        grant_fields['owner'] = audit['facts'].get('owner', facts.get('owner'))
    provider_fields = dict(common, schema='runtime-v011-provider/v2', origin='model-service')
    if role + 'Tokens' in facts:
        provider_fields['tokens'] = facts[role + 'Tokens']
    if change:
        for fields in (grant_fields, provider_fields):
            fields.update(taskId=facts['taskId'], attemptId=facts[role + 'Attempt'],
                          runtimeOperationId=facts[role + 'Operation'])
    if change:
        provider_fields.update(responseSha256=facts[role + 'Response'], provider=facts[role + 'Provider'],
                               requestedModel=facts[role + 'Requested'], costMicros=facts[role + 'CostMicros'])
    else:
        require(matches(provider.get('toolResultSha256'), ':sha', {}), 'Missing provider tool result')
        provider_fields['toolResultSha256'] = provider['toolResultSha256']
        _verify_exchanges(role, native, audit, grant, provider, grant_fields, provider_fields, receipts, seen)
    envelope = {k: native[k] for k in SUBJECT}
    for row, fields in ((grant, grant_fields), (provider, provider_fields)):
        require(set(row) == set(fields) | set(SUBJECT) | {'receiptId', 'capturedAt'}
                and canonical_sha({k: row[k] for k in fields}) == canonical_sha(fields)
                and all(row[k] == v for k, v in envelope.items()) and row['kind'] == 'live',
                'Unbound API key grant or model receipt')
    require(timestamp(grant['capturedAt']) <= timestamp(provider['capturedAt']) <= timestamp(audit['capturedAt']),
            'API key grant or response outside the observed execution')
    if change:
        decision_at = timestamp(audit['facts']['approvedAt'])
        if role == 'first':
            require(timestamp(audit['facts']['plannedAt']) <= timestamp(grant['capturedAt'])
                    and timestamp(provider['capturedAt']) <= timestamp(audit['facts']['settledAt']),
                    'First response must precede settlement')
        else:
            require(decision_at <= timestamp(grant['capturedAt']), 'Replacement predates approval')
        receipts.append(request)
    receipts.extend((grant['receiptId'], provider['receiptId']))
    return dict(project=canonical_sha(dict(id=facts['projectId'])),
                **{k: canonical_sha(dict(id=facts[role + k].casefold())) for k in BINDING_FIELDS})


def _verify_rotation(folder, native, audit, grant, receipts):
    """Check the isolated store's redacted readbacks against the independent OpenCode grant."""
    f = native['facts']
    proof = read_json(folder / 'rotation.json')
    require(set(proof) == {'schema', 'subject', 'origin', 'before', 'after', 'events', 'foreignProject',
                           'otherUser', 'aliasRef', 'priorProcess', 'nextProcess'}
            and proof['schema'] == 'runtime-auth06-rotation/v1' and proof['origin'] == 'credential-store'
            and proof['subject'] == {k: native[k] for k in SUBJECT}
            and canonical_sha(proof) == 'sha256:' + audit['facts']['rotationDigest'],
            'AUTH-06 missing or unbound rotation record')
    scope = dict(workspaceId=f['workspaceId'], projectId=f['projectId'], principalId=f['owner'],
                 principalRevision=f['principalRevision'], role='developer')
    require(all(grant[k] == scope[k] for k in ('workspaceId', 'projectId', 'principalId', 'role'))
            and all(matches(proof[k], ':id', {}) for k in ('foreignProject', 'otherUser', 'priorProcess', 'nextProcess'))
            and proof['foreignProject'] != f['projectId'] and proof['otherUser'] != f['owner']
            and proof['priorProcess'] != proof['nextProcess']
            and matches(proof['aliasRef'], ':sha', {})
            and proof['aliasRef'] not in (f['oldKeyRefDigest'], f['developerKeyRefDigest']),
            'AUTH-06 missing independent restart, alias or foreign scope')
    # credentialTag is a run-local equality tag from the protected store, never a
    # digest of the registration ID or an exported secret or reusable key hash.
    a, b = proof['before'], proof['after']
    for row, prefix, provider, requested in (
            (a, 'old', f['oldProvider'], f['oldRequested']),
            (b, 'developer', grant['provider'], grant['requestedModel'])):
        expected = dict(scope, provider=provider, requestedModel=requested, model=f[prefix + 'Model'],
                        profileId=f[prefix + 'Profile'], bindingId=f[prefix + 'Binding'],
                        identityId=f[prefix + 'Identity'], keyRefDigest=f[prefix + 'KeyRefDigest'],
                        authentication='apiKey', credentialSource='scopedReference', state='ACTIVE')
        require(all(matches(row[k], ':sha', {}) for k in ('bindingDigest', 'verificationDigest', 'credentialTag'))
                and canonical_sha(row) == canonical_sha(dict(expected, bindingDigest=row['bindingDigest'],
                    verificationDigest=row['verificationDigest'], credentialTag=row['credentialTag'])),
                'AUTH-06 wrong credential, binding, scope or model')
    require(all(a[k] != b[k] for k in ('bindingDigest', 'verificationDigest', 'credentialTag',
                                       'bindingId', 'keyRefDigest'))
            and len({row[k] for row in (a, b) for k in ('credentialTag', 'keyRefDigest')}) == 4,
            'AUTH-06 reference or model change alone cannot establish a new credential')
    # The denial and the restart must still resolve against A's original role,
    # profile and model. Only after that readback may B be registered.
    old, new = canonical_sha(a), canonical_sha(b)
    revoked = canonical_sha(dict(a, state='REVOKED'))
    events = proof['events']
    require(isinstance(events, list) and len(events) == 12, 'AUTH-06 incomplete credential timeline')
    expected = [
        ('resolve', old, 'ACTIVE', {}),
        ('stop', old, 'STOPPED', dict(inFlight=0)),
        ('revoke', old, 'REVOKED', dict(after=revoked, affectedReferences=1)),
        ('reread', revoked, 'REVOKED', {}),
        ('resolve', old, 'MODEL_CREDENTIAL', dict(current=revoked)),
        ('restart', old, 'MODEL_CREDENTIAL', dict(current=revoked)),
        ('replay', old, 'MODEL_CREDENTIAL', dict(current=revoked, originalRequest=events[0]['requestId'])),
        ('alias', old, 'MODEL_CONFLICT', dict(aliasRef=proof['aliasRef'], credentialTag=a['credentialTag'])),
        ('register', new, 'ACTIVE', dict(retained=revoked)),
        ('foreign-project', new, 'MODEL_SCOPE', dict(projectId=proof['foreignProject'])),
        ('foreign-user', new, 'MODEL_SCOPE', dict(principalId=proof['otherUser'])),
        ('resolve', new, 'ACTIVE', dict(taskId=grant['taskId'], attemptId=grant['attemptId'],
                                       runtimeOperationId=grant['runtimeOperationId'], synthetic=True)),
    ]
    previous = None
    for i, (entry, (action, binding, outcome, extra)) in enumerate(zip(events, expected)):
        at = timestamp(entry['at'])
        require((previous is None or previous <= at) and at <= timestamp(grant['capturedAt'])
                and canonical_sha(entry) == canonical_sha(dict(action=action, at=entry['at'], sequence=i + 1,
                    requestId=entry['requestId'], snapshot=binding, outcome=outcome, dispatches=0,
                    process=proof['priorProcess'] if i < 5 else proof['nextProcess'], **extra)),
                'AUTH-06 invalid credential order, denial, retained binding or dispatch')
        previous = at
        receipts.append(entry['requestId'])
    require(grant['taskId'] not in receipts, 'AUTH-06 task must be independent of prior requests')


def _verify_model_change(folder, native, audit, receipts):
    # The two provider observations are sequential attempts by the same role.
    # A model switch can reuse a profile or API identity, unlike LLM-07.
    f, a = native['facts'], audit['facts']
    require((f['firstFailureSource'], f['firstTaskPhase']) in
            (('WORKER_EXIT', 'FAILED'), ('QUALITY_REJECT', 'REJECTED'))
            and a['verifier'].casefold() != f['actor'].casefold(),
            'Require an independently verified terminal failure, never an uncertain attempt')
    decision = read_json(folder / 'change.json')
    expected = {k: native[k] for k in SUBJECT}
    expected.update(schema='runtime-v011-model-change/v1', origin='runtime-decision',
                    projectId=f['projectId'], taskId=f['taskId'], roleId=f['roleId'],
                    previousAttemptId=f['firstAttempt'], attemptId=f['nextAttempt'],
                    previousBinding=f['firstBinding'], nextBinding=f['nextBinding'],
                    principalId=f['approver'], subjectDigest=f['changeSubject'],
                    decisionId=a['authorizedChange'], decision='APPROVED', evidenceDigest=f['firstProof'],
                    capturedAt=a['approvedAt'])
    link = dict(decisionId=a['authorizedChange'], subjectDigest='sha256:' + f['changeSubject'],
                previousAttemptId=f['firstAttempt'], attemptId=f['nextAttempt'])
    require(canonical_sha(link) == 'sha256:' + a['changeWrite']
            and canonical_sha(decision) == canonical_sha(expected)
            and f['disabledApprover'].casefold() != f['disabledActor'].casefold()
            and f['actor'].casefold() != f['approver'].casefold()
            and f['firstBinding'].casefold() != f['nextBinding'].casefold()
            and timestamp(a['settledAt']) <= timestamp(a['deniedAt']) < timestamp(a['approvedAt'])
            <= timestamp(audit['capturedAt']), 'Unbound or out-of-order model change')
    receipts.extend([a['authorizedChange'], f['disabledDecision']])


DOC_PAIRS = (
    ('README.md', 'README_CN.md'),
    ('docs/runtime-v011-preview.md', 'docs/zh-CN/runtime-v011-preview.md'),
    ('docs/runtime-v011-migration.md', 'docs/zh-CN/runtime-v011-migration.md'),
    ('docs/architecture/runtime-release-sandbox.md', 'docs/zh-CN/runtime-release-sandbox.md'),
)
DOC_REPO = 'yeliang-wang/evopilot-runtime'
DOC_BASE = 'https://github.com/' + DOC_REPO
RELEASES = DOC_BASE + '/releases'
TARGET = RELEASES + '/tag/v' + VERSION
INSTALL = (DOC_BASE + '/blob/v0.10.0/README.md#install-a-release-tarball',
           DOC_BASE + '/blob/v0.10.0/README_CN.md#安装发行包')
TARGET_LABEL = ('v0.11.0 target after publication', 'v0.11.0 发布后目标')
ATTRIBUTION = {
    'https://github.com/ythx-101/live-panel-skill/blob/main/examples/loop-poteto/preview-light.webp',
    'https://github.com/ythx-101/live-panel-skill/blob/main/NOTICE',
    'https://x.com/poteto/status/2107510472601985336',
}


def documentation_links(c, key):
    """Rebuild the inventory from the candidate source. Never follow an evidence-supplied URL."""
    require(c['repository'] == DOC_REPO and c['tag'] == 'v' + VERSION and c['version'] == VERSION
            and key in ('DEL-02', 'DEL-04'), 'Unexpected documentation subject')
    docs, probes = {}, set()
    for pair in DOC_PAIRS:
        languages = []
        for language, name in enumerate(pair):
            path = ROOT / name
            require(path.resolve() == path and path.is_file(), 'Missing candidate document')
            text = path.read_text(encoding='utf-8')
            links = re.findall(r'\]\(([^\s)]+)(?:\s+"[^"]*")?\)', text)
            require(links and len(links) == text.count(']('), 'Incomplete Markdown link inventory')
            docs[name] = dict(sha256=sha256(path)[7:], links=links)
            external = set()
            for link in links:
                if link.startswith('https://'):
                    external.add(link)
                    continue
                relative = unquote(link.split('#')[0].split('?')[0])
                require(not re.match(r'^[a-zA-Z][\w+.-]*:', relative) and not relative.startswith('/'),
                        'Unexpected link protocol')
                local = (path.parent / relative).resolve() if relative else path
                require(local.is_relative_to(ROOT) and local.exists(), 'Missing local link in ' + name)
            if pair in DOC_PAIRS[:2]:
                planned = '[' + TARGET_LABEL[language] + '](' + TARGET + ')'
                require(planned in text and text.count(TARGET) == 1
                        and {RELEASES, INSTALL[language], TARGET} <= external
                        and all(url in (RELEASES, TARGET) for url in external if '/releases' in url),
                        'Missing published entry or ambiguous release target')
            else:
                require(TARGET not in text, 'Undeclared release target')
            if pair == DOC_PAIRS[0]:
                require(ATTRIBUTION <= external, 'Missing workflow attribution')
            probes.update(external)
            languages.append(sorted(url.replace(INSTALL[1], INSTALL[0]).replace('/README_CN.md', '/README.md')
                                    for url in external))
        require(languages[0] == languages[1], 'Bilingual external link drift')
    if key == 'DEL-02':
        probes.remove(TARGET)
    identity = dict(schema='runtime-v011-links/v1', caseId=key, repository=DOC_REPO, tag=c['tag'],
                    version=VERSION, sourceCommit=c['sourceCommit'], artifactSha256=c['artifactSha256'],
                    releaseId=c['releaseId'] if key == 'DEL-04' else None, authenticated=False, documents=docs)
    return identity, probes


class TransientGET(ValueError):
    """A sanitized transport outcome, raised only at the anonymous HTTPS boundary."""


class AnonymousGET(GitHub):
    TRANSIENT = ('TIMEOUT', 'DISCONNECTED', 'HTTP_502', 'HTTP_503', 'HTTP_504')

    @staticmethod
    def _fetch(host, path, method='GET', data=None, headers=None, **options):
        # Keep GitHub's HTTPSConnection, redirect allowlist and size limits. No
        # ambient credentials, custom headers or proxy configuration are used.
        require(method == 'GET' and data is None and host in (
            'api.github.com', 'github.com', 'raw.githubusercontent.com',
            'release-assets.githubusercontent.com', 'objects.githubusercontent.com')
            and (headers is None or headers == {'Accept': 'application/vnd.github+json',
                                                'Content-Type': 'application/json'}),
            'Expected anonymous GitHub GET')
        if headers is not None:
            options['headers'] = headers
        try:
            response = GitHub._fetch(host, path, **options)
        except (TimeoutError, socket.timeout) as error:  # Distinct on Python 3.9.
            raise TransientGET('TIMEOUT') from error
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError) as error:
            raise TransientGET('DISCONNECTED') from error
        status = response[0]
        require(type(status) is int, 'Invalid HTTP status')
        if status in (502, 503, 504):
            raise TransientGET('HTTP_%d' % status)
        if host == 'api.github.com':
            require(status == 200, 'GitHub HTTP %d' % status)
        return response


def _read_published_docs(docs):
    # The candidate source, public tag and exact downloaded package are bound by
    # separate checks. Reject redirects, including a redirect to a different tag.
    try:
        status, _, page = AnonymousGET._fetch('github.com', '/' + DOC_REPO + '/releases/tag/v' + VERSION)
        require(status == 200 and page, 'Exact public release page unavailable')
        for name, item in docs.items():
            status, _, body = AnonymousGET._fetch('raw.githubusercontent.com', '/' + DOC_REPO + '/v' + VERSION + '/' + name)
            require(status == 200 and hashlib.sha256(body).hexdigest() == item['sha256'],
                    'Published documentation mismatch: ' + name)
    except (HTTPException, OSError) as error:
        raise ValueError('Incomplete public documentation readback') from error


def _verify_links(c, folder, native):
    key = native['caseId']
    report = read_json(folder / 'links.json')
    identity, probes = documentation_links(c, key)
    responses = report.pop('anonymousGET')
    require(timestamp(report.pop('capturedAt')) <= timestamp(native['capturedAt'])
            and canonical_sha(report) == canonical_sha(identity)
            and isinstance(responses, dict) and set(responses) == probes, 'Unbound documentation links')
    for url, row in responses.items():
        require(isinstance(row, dict) and set(row) == {'http', 'exit', 'bytes', 'sha256', 'fragmentFound'}
                and type(row['http']) is int and row['http'] == 200
                and type(row['exit']) is int and row['exit'] == 0
                and matches(row['bytes'], ':positive', {}) and matches(row['sha256'], ':sha', {})
                and row['fragmentFound'] is (True if '#' in url else None), 'Unverified anonymous link')
    if key == 'DEL-04':
        docs = identity['documents']
        for language, field in enumerate(('englishLinks', 'chineseLinks')):
            require(native['facts'][field] == sum(len(docs[pair[language]]['links']) for pair in DOC_PAIRS),
                    'Wrong documentation coverage')
        return docs


# Recompile inside the fixed local build. Evidence is data on stdin, never JS,
# a module name or a command. Do not infer an effective digest from a draft.
_UI10_REPLAY = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {parseDocument} from 'yaml';
import {compileLifecycle} from './dist/lifecycle/compiler.js';
import {valueDigest,byteDigest} from './dist/lifecycle/base.js';
import {editWorkflowBranch} from './dist/orchestration/widgets.js';
const {project,branch,key,sources}=JSON.parse(readFileSync(0));
const parse=text=>{
  assert(Buffer.byteLength(text)<=262144);
  const doc=parseDocument(text,{version:'1.2',strict:true,uniqueKeys:true,stringKeys:true});
  assert(!doc.errors.length&&!doc.warnings.length);
  return doc.toJS({maxAliasCount:0});
};
const base=parse(sources.valid.initial), extra=parse(sources.unknown.initial);
assert(!Object.hasOwn(base,key) && Object.hasOwn(extra,key));
assert(extra[key] && typeof extra[key]==='object' && Object.keys(extra[key]).length);
assert.deepEqual(extra,{...base,[key]:extra[key]});
const initial=compileLifecycle(sources.valid.initial,project);
assert(initial.valid && base.config.implementation.defaultBranch!==branch);
const result={unknown:valueDigest(extra[key]),rows:{},denials:{}};
for(const group of ['valid','unknown']){
  const valid=group==='valid', source=sources[group], target=structuredClone(valid?base:extra);
  target.config.implementation.defaultBranch=branch;
  assert.equal(source.graph,editWorkflowBranch(source.initial,branch));
  for(const channel of ['initial','graph','natural','yaml']){
    const text=source[channel], compiled=compileLifecycle(text,project);
    if(channel!=='initial')assert.deepEqual(parse(text),target);
    assert.equal(compiled.valid,valid);
    if(valid){
      assert(compiled.effective);
      if(channel!=='initial')assert.notEqual(compiled.effective.semanticDigest,initial.effective.semanticDigest);
    }else{
      assert.equal(compiled.effective,null);
      assert.deepEqual(compiled.issues.map(x=>[x.code,x.path]),[['UNKNOWN_FIELD',key]]);
    }
    if(!valid && channel!=='initial'){
      const operation='lifecycle.definition.save-and-activate';
      result.denials[channel]={revisionId:valueDigest({yaml:text,compilation:compiled}),issues:compiled.issues,
        requestDigest:valueDigest({operation,projectId:project,input:{yaml:text,validationDigest:null}}).slice(7)};
    }
    result.rows[group+'-'+channel]={source:byteDigest(text),draft:valueDigest(parse(text)),
      semantic:compiled.effective?.semanticDigest??null};
  }
}
process.stdout.write(JSON.stringify(result));
"""


def _ui10_replay(project, branch, key, sources):
    import json
    import subprocess
    data = dict(project=project, branch=branch, key=key, sources=sources)
    try:
        check = subprocess.run(['node', '--no-warnings', '--input-type=module', '-e', _UI10_REPLAY],
                               cwd=ROOT, env={'PATH': os.environ['PATH']}, timeout=15,
                               input=json.dumps(data).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('UI-10 compiler unavailable') from exc
    require(check.returncode == 0, 'UI-10 invalid draft, wrong target or unverified compiler')
    return json.loads(check.stdout)


def _verify_ui10(folder, native, audit, receipts):
    trace = read_json(folder / 'roundtrip.json')
    require(isinstance(trace, dict), 'UI-10 trace must be an object')
    fields = {'schema', 'subject', 'project', 'branch', 'unknownKey', 'activeBefore', 'activeAfter', 'rows'}
    require(set(trace) == fields and trace['schema'] == 'runtime-ui10-roundtrip/v1'
            and trace['subject'] == {k: native[k] for k in SUBJECT}
            and matches(trace['project'], ':id', {}) and matches(trace['unknownKey'], ':id', {})
            and isinstance(trace['branch'], str) and trace['branch']
            and matches(trace['activeBefore'], ':sha', {}) and trace['activeAfter'] == trace['activeBefore'],
            'Unbound UI-10 project, target or active revision')
    groups = ('valid', 'unknown')
    channels = ('graph', 'natural', 'yaml')
    sources = {g: {k: (folder / f'{g}-{k}.yaml').read_bytes().decode('utf-8')
                   for k in ('initial', *channels)} for g in groups}
    replay = _ui10_replay(trace['project'], trace['branch'], trace['unknownKey'], sources)
    rows = trace['rows']
    require(isinstance(rows, dict) and set(rows) == {f'{g}-{k}' for g in groups for k in channels}, 'UI-10 missing or mixed channels')
    facts, checked = native['facts'], audit['facts']
    require(replay['unknown'][7:] == facts['unknownBefore'] == facts['unknownAfter'] == checked['preserved'],
            'UI-10 unknown subtree mismatch')
    actions = {'graph': 'card.branch', 'natural': 'expert.edit', 'yaml': 'yaml.export'}
    plan = dict(project=trace['project'], branch=trace['branch'], key=trace['unknownKey'],
                active=trace['activeBefore'], valid=replay['rows']['valid-initial']['source'],
                unknown=replay['rows']['unknown-initial']['source'])
    require(facts['plan'] == checked['reviewedPlan'] == canonical_sha(plan)[7:]
            and trace['activeAfter'] == checked['active'] == facts['originalActive'],
            'UI-10 reviewed inputs or active definition changed')
    start = len(receipts)
    revisions = []
    audit_rows = {}
    for group in groups:
        valid = group == 'valid'
        for channel in channels:
            name = f'{group}-{channel}'
            row, computed = rows[name], replay['rows'][name]
            expected = dict(subject=trace['subject'], project=trace['project'], action=actions[channel],
                            input=replay['rows'][group + ('-graph' if channel == 'yaml' else '-initial')]['source'],
                            **computed)
            require(isinstance(row, dict) and set(row) == set(expected) | {'hostEvent', 'validation', 'denial'}
                    and all(row[k] == v for k, v in expected.items()), 'UI-10 channel binding mismatch')
            receipts.append(row['hostEvent'])
            validation = row['validation']
            issues = [] if valid else replay['denials'][channel]['issues']
            require(isinstance(validation, dict)
                    and set(validation) == {'receiptId', 'source', 'effective', 'issues', 'ready', 'validationDigest'}
                    and (matches(validation['validationDigest'], ':sha', {}) if valid
                         else validation['validationDigest'] is None)
                    and validation['source'] == computed['source'] and validation['issues'] == issues
                    and validation['effective'] == computed['semantic'] and validation['ready'] is valid,
                    'UI-10 compile or validation mismatch')
            receipts.append(validation['receiptId'])
            if valid:
                require(row['denial'] is None and facts[channel] == checked['effective'] == computed['semantic'][7:],
                        'UI-10 active semantics mismatch')
            else:
                denial = row['denial']
                bound = replay['denials'][channel]
                require(isinstance(denial, dict) and set(denial) == {'projectId', 'requestId', 'operation',
                        'principalId', 'revision', 'requestDigest', 'result', 'at'}
                        and denial['projectId'] == trace['project']
                        and denial['operation'] == 'lifecycle.definition.save-and-activate'
                        and matches(denial['principalId'], ':id', {})
                        and type(denial['revision']) is int and denial['revision'] > 0
                        and denial['requestDigest'] == bound['requestDigest']
                        and timestamp(denial['at']) <= timestamp(native['capturedAt']),
                        'UI-10 missing or unbound activation receipt')
                result = dict(status='BLOCKED', revisionId=bound['revisionId'], issues=issues,
                              activeRevisionId='sha256:' + trace['activeBefore'], semanticDigest=None,
                              executionAuthorized=False, releaseAuthorized=False)
                require(isinstance(denial['result'], dict) and canonical_sha(denial['result']) == canonical_sha(result),
                        'UI-10 activation was not blocked by the unknown field')
                receipts.append(denial['requestId'])
                revisions.append(denial['revision'])
                audit_rows[channel] = canonical_sha(denial)[7:]
                require(facts['draft'] == checked['draftReadback'] == computed['draft'][7:],
                        'UI-10 full draft mismatch')
    require(len(set(revisions)) == 3 and all(checked[k + 'Receipt'] == v for k, v in audit_rows.items()),
            'UI-10 reused revision or independent receipt digest mismatch')
    require(len(receipts) == start + 15 and all(matches(k, ':id', {}) for k in receipts)
            and len(set(receipts)) == len(receipts), 'UI-10 event or receipt replay')


def verify_local(case, c, folder, *, tool=None):
    """Check all frozen inputs and cleanup before entering DEL-04's GET-only phase."""
    if case['id'] == 'PIPE-01':
        return PIPE.verify_pipeline(folder, c, case)
    if case['id'] in AUTOMATED.IDS:
        # Direct receipt replay must enforce the same profile as the common runner.
        import acceptance_v011 as suite
        scope = suite._scope(c, suite.registry())
        if scope['deferred']:
            return AUTOMATED.verify(case, c, folder)
    pins = inventory(folder, case)
    native = read_json(folder / 'native.json')
    audit = read_json(folder / 'audit.json')
    require(set(native) == HEADER and set(audit) == HEADER | {'files', 'cleanup'}
            and native['schema'] == 'runtime-v011-observation/v1'
            and audit['schema'] == 'runtime-v011-audit/v1'
            and native['caseId'] == case['id'] and native['kind'] == case['kind']
            and native['origin'] == case['origin'] and audit['origin'] == 'runtime-audit'
            and all(native[k] == c[k] for k in ('version', 'sourceCommit', 'artifactSha256'))
            and all(native[k] == audit[k] for k in SUBJECT)
            and all(matches(native[k], ':id', {}) for k in ('hostId', 'instanceId', 'operationId'))
            and timestamp(native['capturedAt']) <= timestamp(audit['capturedAt']), 'Unbound observation')
    require(audit['files'] == {k: v for k, v in pins.items() if k != 'audit.json'}
            and canonical_sha(audit['cleanup']) == canonical_sha(dict(
                pendingOperations=0, openResources=0, unownedDeletions=0)), 'Unverified evidence or cleanup')
    check_facts(case, c, native['instanceId'], native['facts'], audit['facts'])
    if 'capture.png' in pins:
        check_capture(folder / 'capture.png')
    docs = _verify_links(c, folder, native) if case['id'] in ('DEL-02', 'DEL-04') else None
    receipts = [native['receiptId'], audit['receiptId']]
    if case['id'] in CARD_ROUTES or case['id'] in HOST_ROUTES:
        events = _verify_journey(folder, native, pins, receipts)
        if case['id'] == 'UI-03':
            try:
                _verify_ui03(folder, native, audit, events, receipts)
            except (KeyError, TypeError, AttributeError, IndexError) as error:
                raise ValueError('UI-03 missing or malformed paid check evidence') from error
        if case['id'] == 'UI-08':
            try:
                _verify_ui08(folder, native, audit, events, receipts)
            except (KeyError, TypeError, AttributeError, IndexError) as error:
                raise ValueError('UI-08 missing or malformed rejection evidence') from error
    elif case['id'] == 'AUTH-05':
        _verify_interruption(native)
    elif case['id'] == 'UI-10':
        _verify_ui10(folder, native, audit, receipts)
    roles = PROVIDER_ROLES.get(case['id'], [])
    require(case.get('providers', []) == roles, 'Unexpected model verification profile')
    seen = dict(tasks=set(), messages=set(), missingCost=False)
    bindings = [_verify_api_call(folder, role, native, audit, receipts, seen) for role in roles]
    if case['id'] in ('LLM-07', 'R3-BUD-01'):
        require(seen['missingCost'], 'Missing price must be observed in the original ledger')
    if case['id'] in ('R3-HOST-03', 'R3-BUD-01'):
        first, second = bindings
        require(first['Request'] != second['Request'] and
                all(first[k] == second[k] for k in BINDING_FIELDS if k != 'Request'),
                'Expected separate requests on one shared API profile')
    elif case['id'] == 'LLM-08':
        _verify_model_change(folder, native, audit, receipts)
    elif len(bindings) == 2:
        distinct(*bindings)
    require(all(matches(key, ':id', {}) for key in receipts)
            and len(set(receipts)) == len(receipts), 'Invalid or duplicate receipt identity')
    require(pins == inventory(folder, case), 'Evidence changed during verification')
    result = dict(caseId=case['id'], kind=case['kind'], digest=canonical_sha(pins), apiBindings=bindings,
                  operation=canonical_sha(dict(id=native['operationId'])),
                  receipts=[canonical_sha(dict(id=key)) for key in receipts])
    if case['id'] in ('HOST-01', 'HOST-02'):
        result['serviceDigest'] = canonical_sha(dict(serviceId=native['facts']['service']))
    if 'parent' in case:
        result['parentDigest'] = 'sha256:' + native['facts']['parentDigest']
    if docs is not None:
        result['publishedDocuments'] = docs
    if case['id'] == 'SELF-01':
        SELF.validate_case(case)
        # The two protected observations are indexes. Only the original production
        # domain, actual work and independently recorded readback establish credit.
        original = SELF.collect(c, tool, folder.parents[2])
        require(set(original) == set(pins) and all(
            'sha256:' + hashlib.sha256(data).hexdigest() == pins[name]
            for name, data in original.items()) and inventory(folder, case) == pins,
            'SELF-01 production evidence changed')
        result['production'] = dict(indexDigest=result['digest'],
                                    applicationSha256=native['facts']['applicationSha256'],
                                    **audit['facts'])
    return result


def verify(case, c, folder):
    result = verify_local(case, c, folder)
    if case['id'] == 'DEL-04':
        _read_published_docs(result.pop('publishedDocuments'))
    return result
