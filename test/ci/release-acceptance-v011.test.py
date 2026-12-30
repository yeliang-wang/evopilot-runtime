"""Offline engineering checks only. No provider calls, credentials, or product credit."""
from __future__ import annotations

from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from http.client import IncompleteRead, RemoteDisconnected
import hashlib
import json
from multiprocessing import get_context
import os
from pathlib import Path
import runpy
import shutil
import socket
import sqlite3
import ssl
import struct
import sys
import tempfile
from threading import Event
import time
from types import SimpleNamespace
import unittest
import zipfile
import zlib
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/release'))
sys.path.insert(0, str(ROOT / 'tools/release/controller'))
sys.path.insert(0, str(ROOT / 'test/test-common/e2e/runner'))
import acceptance_v011 as suite
import index as rs
import v011
from common.sandbox import read_json, sha256
from common.store import canonical_sha, RunRecord

PRODUCT = suite.product
SELF = PRODUCT.SELF
CATALOG = read_json(suite.SCENARIOS)
CASES = {x['id']: x for x in CATALOG['cases']}
CHILDREN = {x['parent']: x for x in CATALOG['subscenarios']}
ALL_CASES = {**CASES, **{x['id']: x for x in CHILDREN.values()}}
TOOL = 'sha256:' + 'c' * 64


def write(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)


def synthetic_self(c, tool, evidence):
    # Journal-only fixture at the private host boundary. The actual reader
    # has no environment, path or input option selecting a test registration.
    header = {k: str(i) * 64 for i, k in enumerate(
        ('anchorDigest', 'registrationDigest', 'approvalDigest', 'ledgerDigest', 'effectsDigest'), 1)}
    ctx = dict(operation='self-execute', serviceId='test-service', endMs=1000, resultDigest='6' * 64)
    requests = dict(start=dict(receiptId='self-first', requestId='self-start', planDigest='7' * 64),
                    resume=dict(receiptId='self-next'))
    return SELF._indexes(c, (header, ctx, requests), dict(capturedMs=2000, monitor=dict(fixture=True)))


def restart_unavailable(state, public, evidence, binding):
    """Fresh Python process, existing locked S3 and post journal, no network."""
    fixture = AcceptanceTest()
    fixture.mock_candidate()
    try:
        with patch.object(PRODUCT, 'ROOT', evidence.parent / 'docs-source'), \
                patch.object(PRODUCT.PIPE, 'verify_controller_member'), \
                patch.object(suite.GitHub, '_fetch', return_value=(504, None, b'')) as fetch:
            with fixture.assertRaisesRegex(ValueError, 'Incomplete published'):
                suite.published(state, 'fixture', public, TOOL, None, evidence, False, binding=binding)
            fetch.assert_called_once()
    finally:
        fixture.doCleanups()


class AcceptanceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.evidence = self.base / 'evidence'
        self.evidence.mkdir(mode=0o700)
        self.state = self.base / 'state'
        self.dist = self.evidence / 'source-ci-42/distribution'
        self.dist.mkdir(parents=True)
        self.root = self.evidence / 'acceptance-v011'
        self.pre, self.post = self.root / 'pre', self.root / 'post'
        version = suite.registry()
        self.c = dict(version=suite.VERSION, tag='v0.11.0', repository='yeliang-wang/evopilot-runtime',
                      repositoryId=1416265295, workflow='.github/workflows/ci.yml', conclusion='success',
                      runId=42, artifactId=81, sourceCommit='a' * 40, attempt=2, artifactSha256='b' * 64,
                      pre=version['pre'], post=version['post'], deferred=[], files={})
        for name in suite.FILES:
            path = self.dist / name
            path.write_text((self.c['sourceCommit'] if name == 'source-revision.txt' else name) + '\n')
            self.c['files'][name] = dict(sha256=sha256(path)[7:], bytes=path.stat().st_size)
        self.binding = dict(runId='fixture', version=suite.VERSION, ciRunId=42, artifactId=81,
                            sourceCommit=self.c['sourceCommit'], toolDigest=TOOL, siteNonce='a' * 64,
                            artifactSha256=self.c['artifactSha256'], attempt=2)

        # Keep the real anonymous-only transport and stub only the HTTPS boundary.
        self.asset_ids = {name: i for i, name in enumerate(sorted(suite.FILES), 10)}
        self.public = dict(self.c, releaseId=5, assetIds=self.asset_ids)
        self.repo = dict(id=self.c['repositoryId'], full_name=self.c['repository'], private=False)
        self.ref = dict(ref='refs/tags/v0.11.0', object=dict(type='commit', sha=self.c['sourceCommit']))
        self.commit = dict(sha=self.c['sourceCommit'])
        page = 'https://github.com/' + self.c['repository'] + '/releases/'
        self.assets = [dict(id=self.asset_ids[k], name=k, state='uploaded', size=pin['bytes'],
                            digest='sha256:' + pin['sha256'], browser_download_url=page + 'download/v0.11.0/' + k)
                       for k, pin in self.c['files'].items()]
        self.release = dict(id=5, draft=False, prerelease=True, tag_name='v0.11.0',
                            target_commitish=self.c['sourceCommit'], html_url=page + 'tag/v0.11.0', assets=self.assets)
        self.downloads = {'/' + self.c['repository'] + '/releases/download/v0.11.0/' + k:
                          (self.dist / k).read_bytes() for k in suite.FILES}
        fetch = patch.object(suite.GitHub, '_fetch', side_effect=self.anonymous_fetch)
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def anonymous_fetch(self, host, path, method='GET', data=None, headers=None, **options):
        self.assertEqual(method, 'GET')
        self.assertIsNone(data)
        self.assertNotIn('Authorization', headers or {})
        if host == 'raw.githubusercontent.com':
            prefix = '/' + PRODUCT.DOC_REPO + '/v0.11.0/'
            self.assertTrue(path.startswith(prefix))
            return 200, None, (PRODUCT.ROOT / path[len(prefix):]).read_bytes()
        if host == 'github.com':
            if path == '/' + PRODUCT.DOC_REPO + '/releases/tag/v0.11.0':
                return 200, None, b'preview'
            return 200, None, self.downloads[path]
        self.assertEqual(host, 'api.github.com')
        root = '/repos/' + self.c['repository']
        objects = {root: self.repo, root + '/git/ref/tags/v0.11.0': self.ref,
                   root + '/releases/tags/v0.11.0': self.release,
                   root + '/commits/' + self.c['sourceCommit']: self.commit}
        return 200, None, json.dumps(objects[path]).encode()

    def test_registry_and_history(self):
        status = suite.cli(['version-status', '--version', suite.VERSION], TOOL)
        self.assertEqual(status['productAcceptance'], 'NOT_EVALUATED')
        self.assertFalse(status['releaseAuthorized'])
        self.assertEqual(status['post'], ['DEL-04'])
        self.assertEqual(len(status['pre']), 113)
        self.assertEqual(status['pre'][88], 'SELF-01')
        self.assertEqual(status['selfProduction'], SELF.POLICY)
        self.assertEqual(status['pipelineScenarios'], ['EQ-%02d' % i for i in range(1, 19)])
        self.assertEqual(len(set(status['pre'] + status['post'])), 114)
        self.assertEqual(status['deferred'], [])
        self.assertEqual(status['revision'], 'R3')
        self.assertEqual(status['projectMatrix'], ['relay', 'parcel', 'catalog', 'rules'])
        self.assertIs(status['crossProjectIsolation'], True)
        self.assertIs(status['adapterOnlyPolicy']['production'], False)
        self.assertIs(status['adapterOnlyPolicy']['externalInputs'], False)
        self.assertEqual(status['adapterOnlyPolicy']['projectAcceptance'], 'separate-after-release')
        with patch.object(PRODUCT.NEUTRAL, 'PROJECTS', ('relay', 'parcel', 'catalog', 'external')):
            with self.assertRaisesRegex(ValueError, 'External project'):
                suite.registry()
        self.assertEqual(status['executionRoutes'], ['host-subagent', 'opencode'])
        self.assertEqual(status['requiredSubscenarios'],
                         ['HOST-08', 'HOST-03', 'ORCH-01', 'ORCH-04', 'REC-01', 'AUTH-07', 'BUD-01', 'DASH-02'])
        self.assertEqual(status['modelAccess']['modelAuthentication'], ['apiKey'])
        self.assertEqual(status['modelAccess']['requiredDistinctModels'], 2)
        self.assertFalse(status['modelAccess']['authenticationFallback'])
        previous = read_json(suite.BASE / 'versions/0.10.0-contract.json')
        self.assertEqual(previous['deferred'], ['EXPERT-REAL', 'CHANNEL-REAL', 'FRESH-REPLAY'])
        self.assertTrue(set(previous['deferred']).isdisjoint(CASES))
        for key in ('LLM-03', 'AUTH-01', 'AUTH-02', 'HOST-03', 'EXEC-05', 'UI-01', 'DEL-04'):
            self.assertEqual(CASES[key]['kind'], 'live')
        self.assertEqual(CASES['AUTH-04']['kind'], 'fault')
        self.assertEqual(CASES['AUTH-08']['kind'], 'static')

    def use_limited(self):
        profile = suite.limited_profile(suite.registry())
        self.release['body'] = 'LIMITED-PREVIEW-01 AUTOMATED-CARD-01'
        for candidate in (self.c, self.public):
            candidate.update({key: profile[key] for key in ('pre', 'post', 'deferred')})
        return profile

    def test_limited_profile_and_candidate_are_exact(self):
        full = suite.cli(['version-status', '--version', suite.VERSION], TOOL)
        profile = self.use_limited()
        self.assertEqual(full['limitedPreview'], profile)
        self.assertEqual((len(full['pre']), len(full['requiredSubscenarios'])), (113, 8))
        self.assertEqual((len(profile['pre']), len(profile['requiredSubscenarios'])), (102, 7))
        self.assertIn('ORCH-02', profile['pre'])
        self.assertEqual(profile['deferredSubscenarios'], ['R3-ORCH-01'])
        self.assertEqual(suite.verify_distribution(self.c, self.dist), canonical_sha(self.c['files']))
        for change in (dict(pre=full['pre']), dict(pre=profile['pre'][::-1]), dict(post=[]),
                       dict(pre=[k for k in profile['pre'] if k != 'ORCH-02']),
                       dict(deferred=[]), dict(deferred=profile['deferred'] + ['ORCH-02']),
                       dict(requiredSubscenarios=full['requiredSubscenarios']), dict(deferredSubscenarios=[]),
                       dict(prerelease=False), dict(formalAcceptance=True), dict(releaseAuthorized=True),
                       dict(inheritance=True), dict(dualModelQualified=True)):
            with self.subTest(change=change):
                with self.assertRaises(ValueError):
                    suite.limited_profile(dict(limitedPreview=dict(profile, **change)))
                with self.assertRaises(ValueError):
                    suite.verify_distribution(dict(self.c, **change), self.dist)
        with patch.object(suite, 'read_json', side_effect=lambda path: dict(read_json(path), limitedPreview={})
                          if path == suite.SOURCE else read_json(path)), self.assertRaises(ValueError):
            suite.registry()

    def test_limited_fresh_run_and_public_readback(self):
        profile = self.use_limited()
        path = self.base / 'limited.json'
        write(path, self.c)
        with suite.trusted_history(lambda _: self.fail('Limited Preview consulted history')):
            selected = suite.cli(['select', '--version', suite.VERSION, '--binding', str(path),
                                  '--evidence-dir', str(self.evidence)], TOOL)
            self.assertEqual(selected['selection']['execute'], profile['pre'])
            self.assertEqual(selected['selection']['inherited'], {})
            self.assertEqual(selected['requiredSubscenarios'], profile['requiredSubscenarios'])
            self.assertFalse(self.state.exists())
            self.synthetic_journal()
            planned = self.action('plan', binding=self.binding)
            self.assertEqual(planned['pending'], profile['pre'])
            self.assertEqual(planned['decision'], 'INCOMPLETE')
            self.assertEqual(self.action('run', step=True, binding=self.binding)['passed'], 1)
            self.assertEqual(self.action('status', binding=self.binding)['decision'], 'INCOMPLETE')
            report = self.action('resume', binding=self.binding)
        self.assertEqual((report['decision'], report['passed'], report['covered']), ('PASS', 102, 102))
        self.assertEqual(report['executed'], profile['pre'])
        self.assertEqual(set(report['subscenarioReceipts']), set(profile['requiredSubscenarios']))
        self.assertEqual(report['inherited'], [])
        self.assertEqual(sum(row['required'] for row in report['byLayer'].values()), 102)
        self.public.update(reviewDigest=TOOL, notesSha256=hashlib.sha256(self.release['body'].encode()).hexdigest())
        self.assertEqual(self.action('plan', 'published', binding=self.binding)['pending'], ['DEL-04'])
        post = self.action('run', 'published', binding=self.binding)
        self.assertEqual(post['cases'], {'DEL-04': 'PASS'})
        for row in (selected, planned, report, post):
            self.assertEqual(row['profile'], profile['id'])
            self.assertEqual(row['deferred'], profile['deferred'])
            self.assertEqual(row['deferredSubscenarios'], ['R3-ORCH-01'])
            self.assertFalse(row['formalAcceptance'] or row['dualModelQualified'] or row['releaseAuthorized'])
        with patch.dict(self.release, body=self.release['body'] + 'changed'), self.assertRaises(ValueError):
            self.action('report', 'published', binding=self.binding)

    def test_limited_rejects_missing_pairs_and_inherited_evidence(self):
        profile = self.use_limited()
        self.synthetic_journal()
        for key in profile['requiredSubscenarios']:
            path = self.pre / key / 'r3' / 'native.json'
            data = path.read_bytes()
            path.unlink()
            with self.subTest(parent=key), self.assertRaises(ValueError):
                self.action('plan')
            path.write_bytes(data)
            path.chmod(0o600)
        plan = suite.freeze('fixture', 'candidate', self.c, TOOL, self.evidence, None, None)
        self.assertIsNone(plan['dependencies'])
        plan['selection']['execute'] = profile['pre'][1:]
        plan['selection']['inherited'][profile['pre'][0]] = {}
        with suite.RunStore(self.state / 'pre').lock('fixture') as record:
            record.initialize(plan)
            with self.assertRaisesRegex(ValueError, 'fresh evidence'):
                suite.summarize(record, suite.Verifier(plan))
        shutil.rmtree(self.pre / 'ORCH-02')
        with self.assertRaisesRegex(ValueError, 'Missing or foreign'):
            self.action('plan')

    def test_limited_readback_requires_public_disclosure_and_prerelease(self):
        self.use_limited()
        for change in (dict(body=''), dict(body='Full qualification'), dict(prerelease=False),
                       dict(body='LIMITED-PREVIEW-01'), dict(body='AUTOMATED-CARD-01')):
            with self.subTest(change=change), patch.dict(self.release, change), self.assertRaises(ValueError):
                suite.public_readback(self.public)
        with self.assertRaises(ValueError):
            suite.public_readback(dict(self.public, notesSha256='0' * 64))

    def test_automated_cards_have_disjoint_limited_and_desktop_inputs(self):
        cards = PRODUCT.AUTOMATED
        full = dict(self.c)
        self.use_limited()
        self.assertEqual(set(suite.automated_route(suite.registry())['cases']), set(cards.IDS))
        for key in cards.IDS:
            row, folder = CASES[key], self.pre / key
            folder.mkdir(mode=0o700, parents=True)
            self.assertTrue(cards.selected(row, self.c))
            self.assertFalse(cards.selected(row, full))
            with self.assertRaisesRegex(ValueError, 'qualification scope'):
                PRODUCT.verify(row, dict(full, deferred=['other']), folder)
            for name in row['evidence']:
                write(folder / name, dict(origin='desktop'))
            PRODUCT.inventory(folder, row, candidate=full)
            with self.assertRaisesRegex(ValueError, 'inventory'):
                PRODUCT.verify(row, self.c, folder)
            (folder / row['evidence'][2]).unlink()
            for name in row['limitedPreview']['evidence']:
                write(folder / name, dict(origin='automated-card', passed=True))
            with self.assertRaisesRegex(ValueError, 'inventory'):
                PRODUCT.verify(row, full, folder)
            # A pair of hand-entered indexes cannot replace the protected originals.
            with self.assertRaisesRegex(ValueError, 'automated card evidence'):
                PRODUCT.verify(row, self.c, folder)
            for change in (dict(origin='desktop'), dict(client='codex-desktop'), dict(transport='dom'),
                           dict(schema='runtime-desktop-journey/v1'), dict(evidence=row['evidence'])):
                with self.subTest(key=key, change=change), patch.dict(row['limitedPreview'], change), \
                        self.assertRaises(ValueError):
                    cards.validate_contract(CASES)
        with patch.dict(CASES['UI-10'], limitedPreview=CASES['UI-01']['limitedPreview']), self.assertRaises(ValueError):
            cards.validate_contract(CASES)

    def test_automated_cards_bind_driver_artifact_identity_and_cleanup(self):
        cards = PRODUCT.AUTOMATED
        subject = cards._subject(self.c, '1' * 32)
        pins = {'trace.jsonl': 'a' * 64, 'selection.png': 'b' * 64}
        summary = dict(subject=subject, driverSha256=sha256(cards.DRIVER)[7:], files=pins,
                       workspaceId='auto-' + subject['nonce'], serviceId='12345678-1234-1234-1234-123456789012',
                       origin='http://127.0.0.1:3001', proxy='http://127.0.0.1:3002', chromium='150.1.2.3',
                       widgetSha256=cards.WIDGET, desktop=False, passed=True, cleanup=cards.CLEAN)
        cards._attest(summary, subject, pins)
        for field in subject:
            with self.subTest(identity=field), self.assertRaises(ValueError):
                cards._attest(dict(summary, subject=dict(subject, **{field: 'other'})), subject, pins)
        for change in (dict(driverSha256='1'*64), dict(widgetSha256='0'*64), dict(desktop=True),
                       dict(proxy=summary['origin']), dict(origin='http://example.invalid:3000'), dict(passed=1),
                       dict(files={}), dict(hostEventId='fabricated'), dict(chromium='codex-desktop'),
                       *[dict(cleanup=dict(cards.CLEAN, **{k: False})) for k in cards.CLEAN]):
            with self.subTest(change=change), self.assertRaises(ValueError):
                cards._attest(dict(summary, **change), subject, pins)
        for text in ('{"signature":"secret"}', 'Bearer synthetic', '{"apiKey":"secret"}', '{"token":"raw"}'):
            with self.assertRaises(ValueError):
                cards._clean(text)
        with self.assertRaises(ValueError):
            cards.parse('{"event":"role","event":"click"}')

    def test_automated_cards_require_live_ordered_http_originals(self):
        cards = PRODUCT.AUTOMATED
        nonce = '1' * 32
        summary = dict(subject=cards._subject(self.c, nonce))
        project = 'qa-second-' + nonce
        trace = '12345678-1234-1234-1234-123456789012'
        args = dict(projectId=project, operation=cards.SELECT, input={})
        result = dict(projectId=project, selected=True)
        request = dict(jsonrpc='2.0', id=3, method='tools/call', params=dict(name='runtime_read', arguments=args))
        response = dict(jsonrpc='2.0', id=3, result=dict(content=[
            dict(type='text', text=json.dumps(dict(requestId=trace, result=result)))]))
        start = '2026-01-01T00:00:01.000Z'
        row = dict(at=start, event='rpc', caseId='UI-01', rev=1, mode='card', arguments=args, result=result,
                   operation=cards.SELECT, project=project, trace=trace, id=None, error=None, drop=False, peer=12345,
                   rawRequest=json.dumps(request), rawResponse=json.dumps(response), http=200)
        row.update(request=cards.digest(row['rawRequest']), response=cards.digest(row['rawResponse']))

        def replay(*rows):
            obj = cards.Replay(self.base, summary, rows, cards._time(start), cards._time(start) + 5000)
            obj.key, obj.rev = 'UI-01', 1
            return obj

        obj = replay(row, row)
        obj.select(project)
        with self.assertRaisesRegex(ValueError, 'Replayed MCP'):
            obj.select(project)
        wrong = json.dumps(dict(response, id=9))
        for change in (dict(rev=2), dict(at='2026-01-01T00:00:00.900Z'), dict(mode='text'), dict(drop=True),
                       dict(trace='87654321-1234-1234-1234-123456789012'), dict(rawRequest='{}'), dict(peer=0),
                       dict(response='a'*64), dict(rawResponse=wrong, response=cards.digest(wrong)),
                       dict(result=dict(result, selected=False)), dict(event='click'), dict(hostEventId='manual')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay(dict(row, **change)).select(project)
        obj = replay(row)
        obj.expiry = cards._time(start)
        with self.assertRaisesRegex(ValueError, 'expired principal'):
            obj.select(project)
        obj = replay(row)
        obj.disconnected = row['peer']
        with self.assertRaises(ValueError):
            obj.select(project)

    def test_registration_and_inputs_are_pinned(self):
        for path in (suite.SOURCE, suite.SCENARIOS, suite.PROFILE, suite.BASE / 'versions/0.10.0-contract.json'):
            with self.subTest(path=path), patch.object(suite, 'sha256', side_effect=lambda p:
                    'sha256:' + 'f' * 64 if p == path else sha256(p)), self.assertRaises(ValueError):
                suite.registry()

    def test_exact_distribution(self):
        self.assertEqual(suite.verify_distribution(self.c, self.dist), canonical_sha(self.c['files']))
        for change in (dict(artifactId=True), dict(attempt=0), dict(pre=self.c['pre'][:-1]),
                       dict(version='0.10.0'), dict(artifactSha256='stale'), dict(sourceCommit='d' * 40)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                suite.verify_distribution(dict(self.c, **change), self.dist)
        (self.dist / 'SHA256SUMS').write_text('modified')
        with self.assertRaises(ValueError):
            suite.verify_distribution(self.c, self.dist)

    def test_status_only_or_unknown_source_does_not_satisfy_any_case(self):
        for row in ALL_CASES.values():
            with self.subTest(case=row['id']), self.assertRaises(ValueError):
                PRODUCT.check_facts(row, self.c, 'test', dict(status='PASS'), dict(cleanupVerified=True))

    def test_service_receipts_require_restart_and_scoped_activation(self):
        for key, n, a, wrong_n, wrong_a in [
            ('HOST-01', dict(client='cli', initialPid=21, restartedPid=22, installed=suite.VERSION,
                             restarts=1, httpStatus=200), dict(cliReadback='r1', launcherExited=True,
                             stopped=True, health='ok'), dict(initialPid=22, restartedPid=False, client='desktop'),
             dict(cliReadback='changed', launcherExited=False, stopped=False)),
            ('HOST-02', dict(client='http-mcp', codexFields=0, projectId='demo', draft='a'*64,
                             validationDigest='b'*64, workflowDigest='c'*64, owner='owner-1'),
             dict(activeProject='demo', state='ACTIVE', activeDraft='a'*64, activeValidation='b'*64,
                  activeWorkflow='c'*64, activatedBy='owner-1', ownerDecision='decision-1'),
             dict(client='codex', codexFields=1, validationDigest='a'*64, workflowDigest='b'*64),
             dict(activeProject='other', state='DRAFT', activeDraft='b'*64, activeValidation='c'*64,
                  activeWorkflow='a'*64, activatedBy='other', ownerDecision='unknown')),
        ]:
            n.update(service='r1')
            a.update(runningService='r1', hostCredentialImports=0, hostDelegations=0)
            PRODUCT.check_facts(CASES[key], self.c, 'instance', n, a)
            if key == 'HOST-02':
                with patch.dict(n, validationDigest=n['draft']), patch.dict(a, activeValidation=n['draft']), \
                        self.assertRaises(ValueError):
                    PRODUCT.check_facts(CASES[key], self.c, 'instance', n, a)
            wrong_a.update(hostCredentialImports=1, hostDelegations=1, runningService='r2')
            for facts, mutations in [(n, wrong_n), (a, wrong_a)]:
                for field, value in mutations.items():
                    with self.subTest(key=key, field=field), patch.dict(facts, {field:value}), self.assertRaises(ValueError):
                        PRODUCT.check_facts(CASES[key], self.c, 'instance', n, a)
            with self.assertRaises(ValueError):
                PRODUCT.check_facts(CASES[key], self.c, 'instance',
                                    dict(codexExecutables=0, codexIdentities=0, codexConfigs=0), a)

    def test_mcp_requires_the_frozen_cli_service(self):
        inputs = {}
        for key in ('HOST-01', 'HOST-02'):
            rows = self.api_observations(key)
            n = dict(service='r1')
            a = dict(runningService='r1', hostCredentialImports=0, hostDelegations=0)
            if key == 'HOST-01':
                n.update(client='cli', initialPid=21, restartedPid=22, installed=suite.VERSION, restarts=1, httpStatus=200)
                a.update(cliReadback='r1', launcherExited=True, stopped=True, health='ok')
            else:
                n.update(client='http-mcp', codexFields=0, projectId='demo', draft='a'*64,
                         validationDigest='b'*64, workflowDigest='c'*64, owner='owner-1')
                a.update(activeProject='demo', state='ACTIVE', activeDraft='a'*64, activeValidation='b'*64,
                         activeWorkflow='c'*64, activatedBy='owner-1', ownerDecision='decision-1')
            rows['native.json'].update(facts=n, receiptId='native-'+key)
            rows['audit.json'].update(facts=a, receiptId='audit-'+key)
            inputs[key] = self.verify_api(key, rows)['digest']
        verifier = suite.Verifier(dict(mode='candidate', evidence=str(self.evidence), candidate=self.c, inputs=inputs))
        verifier.read('HOST-02')
        n['service'] = a['runningService'] = 'r2'
        inputs['HOST-02'] = self.verify_api('HOST-02', rows)['digest']
        with self.assertRaisesRegex(ValueError, 'same Runtime service'):
            verifier.read('HOST-02')

    def test_service_registry_rejects_machine_inventory_and_weakening(self):
        rows = list(ALL_CASES.values())
        PRODUCT.service_contract(rows)
        for key in PRODUCT.SERVICE_CASES:
            row = ALL_CASES[key]
            for target, change in [(row, dict(kind='static')), (row['native'], dict(codexExecutables=0)),
                                   (row['audit'], dict(hostCredentialImports=False)),
                                   (row['audit'], dict(hostDelegations=1))]:
                with self.subTest(key=key, change=change), patch.dict(target, change), self.assertRaises(ValueError):
                    PRODUCT.service_contract(rows)

    def test_cross_receipt_relations_and_strict_types(self):
        def check(key, facts, audit):
            PRODUCT.check_facts(CASES[key], self.c, 'test', facts, audit)

        facts = dict(left='tree-1', right='tree-2', aStart=1, aEnd=3, bStart=2, bEnd=4)
        audit = dict(firstTree='tree-1', secondTree='tree-2', peak=2)
        check('ORCH-02', facts, audit)
        for change in (dict(bStart=3), dict(left='tree-2'), dict(aStart=True), dict(bEnd=0)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check('ORCH-02', dict(facts, **change), audit)
        with self.assertRaises(ValueError):
            check('RET-01', dict(queuedMs=1, startMs=3, endMs=7), dict(waitMs=2, workMs=3))
        with self.assertRaises(ValueError):
            check('EXEC-02', dict(launches=False, children=0), dict(denial='NO_AUTHORITY', dispatches=0))

    @staticmethod
    def ledger_digest(rows, role):
        facts, provider = rows['native.json']['facts'], rows[role + '.json']
        return canonical_sha(dict(role=role, model=facts[role + 'Model'], identityId=facts[role + 'Identity'],
                                  workspaceId=provider['workspaceId'], projectId=facts['projectId'],
                                  instanceId=provider['instanceId'], principalId=provider['principalId'],
                                  requestedModel=provider['requestedModel'], provider=provider['provider'],
                                  bindingId=facts[role + 'Binding'], profileId=facts[role + 'Profile'],
                                  keyRefDigest=facts[role + 'KeyRefDigest'],
                                  budgetId=facts[role + 'Budget'], taskId=provider['taskId'],
                                  attemptId=provider['attemptId'], runtimeOperationId=provider['runtimeOperationId'],
                                  exchanges=provider['exchanges']))[7:]

    @staticmethod
    def execution_digest(rows, role):
        provider = rows[role + '.json']
        calls = provider['exchanges']
        proof = {k: provider[k] for k in ('toolCallSha256', 'toolCompletedAt', 'toolResultSha256',
                                        'toolExit', 'workerExit', 'state')}
        proof.update(grant=rows[role + '-grant.json'], firstResponse=calls[0]['responseSha256'],
                     continuation=calls[1]['requestSha256'] if len(calls) == 2 else None)
        return canonical_sha(proof)[7:]

    def add_exchanges(self, rows, role, calls):
        provider, grant = rows[role + '.json'], rows[role + '-grant.json']
        prefix = provider['caseId'] + '-' + role
        for item in (provider, grant):
            item.update(workspaceId='workspace', principalId='test-user', provider='vendor',
                        requestedModel=provider['model'], taskId='task-' + prefix, attemptId='attempt-' + prefix,
                        runtimeOperationId='operation-' + prefix, exchanges=[])
        grant.update(schema='runtime-v011-api-key-grant/v2', maxCalls=calls, maxTokens=256)
        provider.update(schema='runtime-v011-provider/v3', toolResultSha256=canonical_sha(dict(tool=prefix))[7:],
                        toolCallSha256=canonical_sha(dict(call=prefix))[7:], toolExit=0, workerExit=0,
                        toolCompletedAt='2026-01-01T11:59:55Z', state='SUBMITTED')
        for i in range(calls):
            request = provider['requestId'] if not i else provider['requestId'] + '-' + str(i + 1)
            pair = dict(sequence=i + 1, requestId=request, grantId=f'grant-{prefix}-{i}',
                        requestSha256=canonical_sha(dict(request=request))[7:],
                        purpose='tool-result' if i else 'tool',
                        toolResultSha256=provider['toolResultSha256'] if i else None)
            if i:
                pair.update(toolCallSha256=provider['toolCallSha256'], returnedStatusSha256='9' * 64)
            grant['exchanges'].append(dict(pair, remainingTokens=256-i, authorizedAt=f'2026-01-01T11:59:{54 + 2 * i}Z'))
            tokens = 1 if i + 1 < calls else provider.get('tokens', 12) - i
            provider['exchanges'].append(dict(pair, receivedAt=f'2026-01-01T11:59:{55 + 2 * i}Z',
                                              responseSha256=canonical_sha(dict(response=request))[7:],
                                              tokens=tokens, costMicros=None))
        grant['capturedAt'] = grant['exchanges'][0]['authorizedAt']
        provider['capturedAt'] = provider['exchanges'][-1]['receivedAt']
        rows['audit.json']['facts'][role + 'LedgerDigest'] = self.ledger_digest(rows, role)
        rows['audit.json']['facts'][role + 'ExecutionDigest'] = self.execution_digest(rows, role)

    def api_observations(self, key, *, calls=1, **overrides):
        # Test-only identifiers in an isolated folder. Never export them as product evidence.
        fields = dict(caseId=key, version=suite.VERSION, sourceCommit=self.c['sourceCommit'],
                      artifactSha256=self.c['artifactSha256'], instanceId='fixture', hostId='test-host',
                      operationId='test-operation-' + key, capturedAt='2026-01-01T12:00:00Z', kind='live')
        n = dict(executor='opencode', route='api', projectId='example')
        a = dict(authentication='apiKey', credentialSource='scopedReference', project='example',
                 nonKeyDispatches=0, unauthorizedDispatches=0, ambientCredentialUses=0,
                 authenticationFallbacks=0, paidFallbacks=0)
        native = dict(fields, schema='runtime-v011-observation/v1', receiptId='test-native',
                      origin=ALL_CASES[key]['origin'], facts=n)
        audit = dict(fields, schema='runtime-v011-audit/v1', origin='runtime-audit', receiptId='test-audit',
                     facts=a, cleanup=dict(openResources=0, pendingOperations=0, unownedDeletions=0))
        rows = {'native.json': native, 'audit.json': audit}
        for role in ALL_CASES[key].get('providers', []):
            profile = 'shared' if key in ('R3-HOST-03', 'R3-BUD-01') else role
            model = 'beta-2' if profile == 'tester' else 'alpha-1'
            request = 'request-' + role if key == 'LLM-08' else f'request-{key}-{role}'
            data = dict(Model='glm-1-test' if key == 'HOST-03' else model, Binding='svc-' + profile,
                        Profile='profile-' + profile, Identity='identity-' + profile, Budget='budget-' + profile,
                        KeyRefDigest=('b' if profile == 'tester' else 'a') * 64, Request=request)
            if role == 'tester' or key == 'HOST-03':
                data.update(overrides)
            n.update({role + k: v for k, v in data.items()})
            a[role + 'ActualModel'] = data['Model']
            a[role + 'RequestId'] = data['Request']
            a[role + 'BilledBudget'] = data['Budget']
            details = dict(fields, role=role, model=data['Model'], identityId=data['Identity'],
                           authentication='apiKey', route='api', requestId=data['Request'])
            provider = dict(details, schema='runtime-v011-provider/v2', origin='model-service',
                            receiptId=role + '-service', toolResultSha256='d' * 64)
            grant = dict(details, schema='runtime-v011-api-key-grant/v1', origin='credential-store',
                         receiptId=role + '-grant', state='ACTIVE', credentialSource='scopedReference',
                         projectId='example', executor='opencode', legacyImports=0, ambientCredentialUses=0,
                         bindingId=data['Binding'], keyRefDigest=data['KeyRefDigest'],
                         profileId=data['Profile'], budgetId=data['Budget'])
            if key in ('AUTH-01', 'AUTH-03'):
                grant['owner'] = 'test-user'
            if key in ('LLM-07', 'AUTH-02') or key.startswith('R3-'):
                tokens = 12 if role == 'developer' else 37
                unit = 'Usage' if key.startswith('R3-') else 'Total'
                n[role + 'Tokens'] = a[role + unit] = provider['tokens'] = tokens
            rows[role + '.json'] = provider
            rows[role + '-grant.json'] = grant
            if key != 'LLM-08':
                self.add_exchanges(rows, role, calls)
        if key == 'AUTH-01':
            n.update(exit=0)
            a.update(owner='test-user', authorizedTasks=1, authorizedCalls=calls, legacyImports=0)
        elif key == 'AUTH-02':
            n.update(exit=0, nonKeyAttempts=5, missingReference='BLOCKED')
            a.update(firstBudgetDebits=0, nonKeyDenials=5, missingReferenceDispatches=0)
        elif key == 'AUTH-03':
            n.update(desktopProcesses=0, restarts=1, owner='test-user', beforeRestart='a' * 64, exit=0)
            a.update(principal='test-user', afterExpiry='BLOCKED', dispatchesAfterExpiry=0)
        elif key == 'AUTH-06':
            n.update(old='REVOKED', new='ACTIVE', oldKeyRefDigest='e' * 64, foreignProject='DENIED', otherUser='DENIED')
            a.update(authorizedTasks=1, authorizedCalls=calls, oldUses=0, foreignUses=0, legacyImports=0)
            self.add_rotation(rows)
        elif key == 'LLM-01':
            n.update(toolResults=2)
            a.update(verifiedBindings=2)
        elif key == 'LLM-03':
            n.update(devTree='work-a', testTree='work-b', devExit=0, testExit=0)
            a.update(devInstance='fixture', testInstance='fixture', toolResults=2)
        elif key == 'LLM-07':
            n.update(price=None)
            a.update(missingCost=None, crossBudgetDebits=0)
        elif key == 'HOST-03':
            a.update(runningService='runtime-1', hostCredentialImports=0, hostDelegations=0)
            n.update(service='runtime-1', before='1' * 64, after='2' * 64,
                     exit=0, tests=1, failures=0)
            a.update(tested='2' * 64, sandbox='PREPARED', publishes=0)
        return rows

    def verify_api(self, key, rows):
        case = ALL_CASES[key]
        folder = self.pre / case['parent'] / 'r3' if 'parent' in case else self.pre / key
        self.write_observations(folder, rows)
        return PRODUCT.verify(case, self.c, folder)

    def write_observations(self, folder, rows):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        files = {}
        for name, row in rows.items():
            if name != 'audit.json':
                if name == 'capture.png':
                    (folder / name).write_bytes(row)
                    (folder / name).chmod(0o600)
                else:
                    write(folder / name, row)
                files[name] = sha256(folder / name)
        write(folder / 'audit.json', dict(rows['audit.json'], files=files))

    def add_rotation(self, rows):
        native, audit = rows['native.json'], rows['audit.json']
        grant, f, a = rows['developer-grant.json'], native['facts'], audit['facts']
        f.update(workspaceId='workspace', owner='test-user', principalRevision=2, oldBinding='old-binding',
                 oldProfile='old-profile', oldModel='alpha-1', oldIdentity='old-identity', oldProvider='vendor',
                 oldRequested='alpha-1', oldDenial='MODEL_CREDENTIAL')
        a.update(verifiedOwner='test-user', verifiedWorkspace='workspace', replaysSent=0, aliasUses=0,
                 modelFallbacks=0, providerMutations=0, dailyMutations=0)
        scope = dict(workspaceId='workspace', projectId='example', principalId='test-user', principalRevision=2,
                     role='developer', authentication='apiKey', credentialSource='scopedReference', state='ACTIVE',
                     provider='vendor', requestedModel='alpha-1', model='alpha-1')
        before = dict(scope, profileId='old-profile', bindingId='old-binding', identityId='old-identity',
                      keyRefDigest='e'*64, verificationDigest='1'*64, credentialTag='2'*64, bindingDigest='3'*64)
        after = dict(scope, profileId='profile-developer', bindingId='svc-developer', identityId='identity-developer',
                     keyRefDigest='a'*64, verificationDigest='4'*64, credentialTag='5'*64, bindingDigest='6'*64)
        old, new, revoked = canonical_sha(before), canonical_sha(after), canonical_sha(dict(before, state='REVOKED'))
        events = []

        def record(action, snapshot, result, **details):
            index = len(events)
            events.append(dict(action=action, snapshot=snapshot, outcome=result, sequence=index + 1,
                               requestId=f'rotation-{index}', at=f'2026-01-01T11:59:{30 + index}Z',
                               dispatches=0, process='prior' if index < 5 else 'next', **details))

        record('resolve', old, 'ACTIVE')
        record('stop', old, 'STOPPED', inFlight=0)
        record('revoke', old, 'REVOKED', after=revoked, affectedReferences=1)
        record('reread', revoked, 'REVOKED')
        record('resolve', old, 'MODEL_CREDENTIAL', current=revoked)
        record('restart', old, 'MODEL_CREDENTIAL', current=revoked)
        record('replay', old, 'MODEL_CREDENTIAL', current=revoked, originalRequest='rotation-0')
        record('alias', old, 'MODEL_CONFLICT', aliasRef='7'*64, credentialTag='2'*64)
        record('register', new, 'ACTIVE', retained=revoked)
        record('foreign-project', new, 'MODEL_SCOPE', projectId='foreign')
        record('foreign-user', new, 'MODEL_SCOPE', principalId='other')
        record('resolve', new, 'ACTIVE', taskId=grant['taskId'], attemptId=grant['attemptId'],
               runtimeOperationId=grant['runtimeOperationId'], synthetic=True)
        rows['rotation.json'] = dict(schema='runtime-auth06-rotation/v1', subject={k:native[k] for k in PRODUCT.SUBJECT},
            origin='credential-store', before=before, after=after, events=events, foreignProject='foreign',
            otherUser='other', aliasRef='7'*64, priorProcess='prior', nextProcess='next')
        a['rotationDigest'] = canonical_sha(rows['rotation.json'])[7:]

    def test_auth06_requires_original_binding_revocation_then_scoped_replacement(self):
        rows = self.api_observations('AUTH-06', calls=2)
        self.assertEqual(len(self.verify_api('AUTH-06', rows)['apiBindings']), 1)
        proof, audit = rows['rotation.json'], rows['audit.json']['facts']
        events = proof['events']
        for obj, changes in (
            (proof, dict(origin='manual', nextProcess='prior', events=events[:4] + events[5:], otherUser='test-user')),
            (proof['subject'], dict(artifactSha256='1'*64, operationId='other')),
            (proof['before'], dict(credentialTag='5'*64, keyRefDigest='a'*64, state='REVOKED')),
            (proof['after'], dict(verificationDigest='1'*64, bindingDigest='3'*64, credentialTag='2'*64,
                                  principalId='other', role='tester', projectId='foreign', principalRevision=1)),
            (events[1], dict(inFlight=1)), (events[2], dict(affectedReferences=2, outcome='EXPIRED')),
            (events[3], dict(snapshot=events[0]['snapshot'])),
            (events[4], dict(outcome='MODEL_SCOPE', snapshot=events[-1]['snapshot'], dispatches=1)),
            (events[5], dict(process='prior', current='changed')),
            (events[6], dict(originalRequest='other', dispatches=True)),
            (events[7], dict(credentialTag='5'*64, aliasRef='e'*64)),
            (events[8], dict(retained=None, at=events[0]['at'])),
            (events[9], dict(projectId='example')), (events[10], dict(principalId='test-user')),
            (events[11], dict(at='2026-01-01T11:59:59Z', taskId='other', synthetic=False)),
            (audit, dict(replaysSent=1, aliasUses=1, dailyMutations=1, providerMutations=1, modelFallbacks=1)),
        ):
            for field, value in changes.items():
                with self.subTest(field=field), patch.dict(obj, {field:value}), patch.dict(
                        audit, rotationDigest=canonical_sha(proof)[7:]), self.assertRaises(ValueError):
                    self.verify_api('AUTH-06', rows)

    def ui03_rows(self):
        # Offline shape check only. No card, secret, provider API or product credit.
        rows = self.api_observations('UI-03')
        native, audit = rows['native.json'], rows['audit.json']
        subject = {k:native[k] for k in PRODUCT.SUBJECT}
        pin = lambda c: 'sha256:' + c*64
        start, expiry = 1767268800000, 1767268860000
        now = native['capturedAt']
        common = dict(workspaceId='workspace', projectId='example', principalId='tester', principalRevision=1,
                      checkId='one-echo', method='PAID_ECHO', bindingDigest=pin('a'), maxRequests=1,
                      maxOutputTokens=64, timeoutMs=45000, maxCostMicros=None)
        grant = dict(common, schema='runtime-profile-check/v2', expiresAt=expiry)
        profile = dict(profileId='profile', roleId='developer', expiresAt=expiry)
        reply = dict(providerRequestDigest=pin('b'), responseDigest=pin('c'), inputTokens=15, outputTokens=12,
                     tokens=27, http=200, costMicros=None, observedModel='example-1')
        rows['echo.json'] = dict(reply, subject=subject, receiptId='provider-read', origin='model-service',
            schema='runtime-ui03-provider/v1', sentAt=now, receivedAt=now, checkId='one-echo', protocol='openai-chat',
            provider='vendor', requestedModel='example', method='POST', path='/chat/completions', content='synthetic',
            stream=False, tools=0, requests=1, redirects=0, retries=0, fallbacks=0, maxOutputTokens=64,
            finishReason='stop', requestDigest=pin('d'), echoDigest=pin('e'))
        initial = dict(common, schema='runtime-profile-ledger/v1', requestId='test-request', requestDigest=pin('d'),
                       challengeDigest=pin('e'), permitDigest=canonical_sha(grant), status='UNRESOLVED',
                       checkedAt=None, deadline=start+45000, **dict.fromkeys(reply))
        ledger = dict(initial, status='VERIFIED', checkedAt=start, **reply)
        intent = dict(initial, **profile, ledgerDigest=canonical_sha(initial), receiptId=None)
        connection = dict(ledger, **profile, ledgerDigest=canonical_sha(ledger), receiptId='service-reply')
        saved = dict(profile, method='PAID_ECHO', bindingDigest=pin('a'), permitDigest=canonical_sha(grant),
                     checkId='one-echo', checkDigest=canonical_sha(connection), ledgerDigest=canonical_sha(ledger))

        def receipt(request, operation, revision, result):
            return dict(projectId='example', principalId='tester', requestId=request, operation=operation, at=now,
                        revision=revision, result=dict(result, releaseAuthorized=False),
                        requestDigest=canonical_sha(dict(operation=operation, projectId='example', input=result))[7:])

        test = receipt('test-request', 'orchestration.profile.test', 3, intent)
        observed = receipt('service-reply', 'profile-check-result', 4, connection)
        save = receipt('save-request', 'orchestration.profile.save', 5, saved)
        rpc = dict(test='rpc-1', testRead='rpc-2', save='rpc-3', saveRead='rpc-4')
        rows['profile-check.json'] = dict(schema='runtime-ui03-profile-check/v1', subject=subject, rpc=rpc,
                                          test=test, observed=observed, save=save, ledger=ledger)
        native['facts'] = dict(client='playwright', profile='profile', connections=1, cardSecrets=0, transport='http-mcp',
            projectId='example', resourceSha256='1'*64, checkId='one-echo', workspaceId='workspace',
            principalId='tester', principalRevision=1, roleId='developer', bindingDigest='a'*64, provider='vendor',
            model='example', observedModel='example-1', initialMethod='GET_MODEL', method='PAID_ECHO',
            explicitSelection=True, chargeWarning=True, testRequest='test-request', saveRequest='save-request',
            providerRequestDigest='b'*64, responseDigest='c'*64)
        audit['facts'] = dict(savedProfile='profile', logSecrets=0, credentialReferences=1, reviewedProject='example',
            installedResource='1'*64, providerCheck='one-echo', authentication='apiKey', plaintextKeys=0,
            methodVerified='PAID_ECHO', verifiedBinding='a'*64, providerReply='c'*64, providerRequest='b'*64,
            credentialSource='scopedReference', taskBudgetDebits=0, executionGrants=0, artifactSecrets=0)
        events = []
        for route in ('select/runtime.card.select', 'select/runtime.status', 'select/lifecycle.instance.list',
                      'testProfile/orchestration.profile.test', 'confirm/orchestration.profile.test',
                      'confirm/runtime.receipt.read', 'confirm/runtime.status', 'saveProfile/orchestration.profile.save',
                      'confirm/orchestration.profile.save', 'confirm/runtime.receipt.read', 'confirm/runtime.status',
                      'profile/orchestration.profile.inspect'):
            action, operation = route.split('/')
            events.append(dict(action=action, operation=operation, at=now, requestSha256='1'*64, responseSha256='2'*64))
        for idx, key, row in ((4, 'test', test), (5, 'testRead', test), (8, 'save', save), (9, 'saveRead', save)):
            body = json.dumps(dict(requestId=rpc[key], result=row), sort_keys=True, separators=(',', ':'))
            envelope = json.dumps(dict(content=[dict(type='text', text=body)]), separators=(',', ':'))
            events[idx]['responseSha256'] = hashlib.sha256(envelope.encode()).hexdigest()
        rows['card.json'] = dict(schema='runtime-card-journey/v1', subject=subject, projectId='example', events=events,
                                 client='playwright', transport='http-mcp', resourceSha256='1'*64)
        return rows

    def verify_ui03(self, rows):
        proof, audit = rows['profile-check.json'], rows['audit.json']['facts']
        audit['observedTrace'] = rows['native.json']['facts']['traceSha256'] = hashlib.sha256(
            json.dumps(rows['card.json']).encode()).hexdigest()
        audit['ledgerDigest'] = canonical_sha(proof['ledger'])[7:]
        audit['receiptDigest'] = canonical_sha({k:proof[k] for k in ('test', 'observed', 'save')})[7:]
        return self.verify_api('UI-03', rows)

    def test_ui03_explicit_paid_check_matches_provider_ledger_receipts_and_separate_save(self):
        rows = self.ui03_rows()
        self.assertEqual(len(self.verify_ui03(rows)['receipts']), 12)
        proof, echo, trace = rows['profile-check.json'], rows['echo.json'], rows['card.json']['events']
        for obj, changes in (
            (rows['native.json']['facts'], dict(method='GET_MODEL', initialMethod='PAID_ECHO', explicitSelection=False,
                                              chargeWarning=False, cardSecrets=1, principalRevision=2, checkId='other')),
            (rows['audit.json']['facts'], dict(taskBudgetDebits=1, executionGrants=1, artifactSecrets=1, logSecrets=1)),
            (proof, dict(unknown='body')), (proof['rpc'], dict(testRead='rpc-1', saveRead='other')),
            (proof['test']['result'], dict(method='GET_MODEL', status='VERIFIED', expiresAt=1, timeoutMs=45001)),
            (proof['observed'], dict(projectId='foreign', principalId='other', revision=6, requestDigest='8'*64)),
            (proof['save']['result'], dict(checkDigest='other', method='GET_MODEL', releaseAuthorized=True)),
            (proof['ledger'], dict(method='GET_MODEL', maxOutputTokens=65, maxRequests=True, timeoutMs=50000,
                                   maxCostMicros=0, checkedAt=1, deadline=1767268845001, permitDigest='8'*64,
                                   principalRevision=True, responseDigest='other', costMicros=0)),
            (echo, dict(origin='fixture', method='GET', content='project', body='private', protocol='other',
                        path='/models', observedModel='other', requests=2, stream=True, tools=1, finishReason='length',
                        retries=1, redirects=1, fallbacks=1, inputTokens=True, outputTokens=65, tokens=26, costMicros=0,
                        echoDigest='sha256:'+'9'*64, providerRequestDigest='sha256:'+'9'*64, responseDigest='other',
                        requestDigest='other', sentAt='2026-01-01T11:59:59Z', receivedAt='2026-01-01T12:00:01Z')),
            (trace[3], dict(action='auto')), (trace[5], dict(responseSha256='3'*64)),
            (trace[8], dict(responseSha256='3'*64)),
            (rows['card.json'], dict(events=trace[:7]+trace[8:])),
        ):
            for field, value in changes.items():
                with self.subTest(field=field), patch.dict(obj, {field:value}), self.assertRaises(ValueError):
                    self.verify_ui03(rows)

    def test_profile_check_rejects_legacy_evidence_and_weaker_scenarios(self):
        for key, target, change in (
            ('UI-03', 'native', dict(method='GET_MODEL')), ('UI-03', 'audit', dict(providerReply=':sha')),
            ('AUTH-06', 'native', dict(oldDenial='MODEL_SCOPE')), ('AUTH-06', 'audit', dict(aliasUses=False)),
        ):
            with patch.dict(CASES[key][target], change), self.assertRaises(ValueError):
                PRODUCT.qualification_contract(list(CASES.values()))
            with patch.dict(CASES[key], evidence=CASES[key]['evidence'][:-1]), self.assertRaises(ValueError):
                PRODUCT.qualification_contract(list(CASES.values()))

    def ui08_rows(self):
        # Offline shapes only. No card signature, service database, access or release.
        rows = self.api_observations('UI-08')
        native, audit = rows['native.json'], rows['audit.json']
        subject = {k: native[k] for k in PRODUCT.SUBJECT}
        now, expiry = native['capturedAt'], '2026-01-01T13:00:00Z'
        pin = lambda c: 'sha256:' + c * 64
        scope = dict(projectId='test-project', workspaceId='test-workspace')
        stage_id, authority = 'release-request', 'authority:' + pin('a')
        rpc = dict(confirm='rpc-confirm', read='rpc-read', replay='rpc-replay')
        native['facts'] = dict(scope, client='playwright', transport='http-mcp', resourceSha256='b'*64,
            candidate='c'*64, action='reject', replays=1, beforeRevision=1, requestId='card-request',
            stageRequestId=stage_id, reviewDigest='d'*64, materialDigest='e'*64, replayError='CARD_STALE')
        decision = dict(scope, ref=authority, choice='REJECT', kind='release', principalId='reviewer',
            reviewDigest=pin('d'), subject=dict(instanceId='fixture', candidateDigest=pin('c'),
            releaseMaterialDigest=pin('e'), expiresAt=expiry))
        receipt = dict(projectId=scope['projectId'], requestId='card-request', principalId='reviewer', revision=2,
            requestDigest='1'*64, operation='lifecycle.authority.record', at=now, result=dict(status='REJECTED',
            authorityRef=authority, executionDispatched=False, instanceId='fixture', kind='release', reviewDigest=pin('d')))
        stage = dict(requestId=stage_id, inputDigest=pin('f'))
        outcome = dict(stage, status='FAILED', expiresAt=expiry, checks=[],
                       receiptRef='runtime:release-rejected/' + authority + '/' + pin('e'))
        observation = dict(stage, phase='FAILED', outcome=outcome, adapterDigest=pin('0'),
                           handle=dict(releaseRequestId=stage_id))
        evidence = dict(schema='runtime-stage-observation/v1', requestId=stage_id, observedAt=now,
                        reason='RELEASE_REJECTED', observation=observation)
        ref = canonical_sha(evidence)
        progress = dict(requestId=stage_id, observedAt=now, observationRef=ref, phase='FAILED', terminal=True,
                        handle=observation['handle'], reason='RELEASE_REJECTED', observation=observation)
        request = dict(operation='lifecycle.stage.observed', projectId=scope['projectId'],
                       input=dict(stageRequestId=stage_id, observationRef=ref, reason='RELEASE_REJECTED'))
        observed = dict(projectId=scope['projectId'], requestId='observe-one', principalId='runtime:observer',
                        operation=request['operation'], at=now, revision=3, requestDigest=canonical_sha(request)[7:],
                        result=dict(stageRequestId=stage_id, phase='FAILED', observationRef=ref))
        entries = [['executor', 'preparation', '2'*64]] + [
            [row['principalId'], row['requestId'], canonical_sha(row)[7:]] for row in (receipt, observed)]
        ledger = {'stage-request': {'prior': 'verification', stage_id: 'release-decision'},
                  'stage-progress': {'prior': dict(phase='COMPLETE', terminal=True),
                                     stage_id: dict(phase='FAILED', terminal=True)},
                  'stage-execution-intent': {}, 'audit': entries, 'receipts': [row[:] for row in entries],
                  'releaseDecisions': [authority]}
        stages = {'publication': dict(attempts=0, status='PENDING', requestId=None),
                  'release-decision': dict(stage, status='FAILED', attempts=1, expiresAt=expiry,
                      receiptRef=outcome['receiptRef'], outcomeDigest=canonical_sha(outcome))}
        rows['rejection.json'] = dict(schema='runtime-ui08-rejection/v1', subject=subject, rpc=rpc, decision=decision,
            instanceRelease=dict(authorityRef=authority), revocation=None, receipt=receipt, observedReceipt=observed,
            material=dict(scope, instanceId='fixture', stageRequestId=stage_id, digest=pin('e'),
                          candidateDigest=pin('c'), releaseAuthorized=False), progress=progress,
            instance=dict(id='fixture', candidateDigest=pin('c'), requestIds=['prior', stage_id], stages=stages),
            ledger=ledger)
        events = []
        for route in ('select/runtime.card.select', 'select/runtime.status', 'select/lifecycle.instance.list',
                      'confirm/lifecycle.authority.record', 'confirm/runtime.receipt.read', 'confirm/runtime.status',
                      'reload/runtime.status', 'replay/lifecycle.authority.record'):
            action, operation = route.split('/')
            events.append(dict(action=action, operation=operation, requestSha256='1'*64, responseSha256='2'*64, at=now))
        for index, key in ((3, 'confirm'), (4, 'read'), (7, 'replay')):
            packet = dict(requestId=rpc[key], result=receipt)
            if key == 'replay':
                packet = dict(requestId=rpc[key], error=dict(code='CARD_STALE',
                    message='Read the original receipt and review the current project revision'))
            body = json.dumps(packet, sort_keys=key != 'replay', separators=(',', ':'))
            reply = dict(content=[dict(type='text', text=body)])
            if key == 'replay':
                reply['isError'] = True
            events[index]['responseSha256'] = hashlib.sha256(json.dumps(reply, separators=(',', ':')).encode()).hexdigest()
        rows['card.json'] = dict(schema='runtime-card-journey/v1', subject=subject, events=events, client='playwright',
                                 transport='http-mcp', projectId=scope['projectId'], resourceSha256='b'*64)
        audit['facts'] = dict(rejected='c'*64, decisions=1, replayEffects=0, productPublishes=0,
            reviewedProject=scope['projectId'], installedResource='b'*64, afterRevision=3, observationRef=ref[7:])
        return rows

    def verify_ui08(self, rows):
        # Re-pin the mutated trace, ledger and every attachment, leaving cleanup at zero.
        facts = rows['audit.json']['facts']
        facts['ledgerDigest'] = canonical_sha(rows['rejection.json']['ledger'])[7:]
        facts['observedTrace'] = rows['native.json']['facts']['traceSha256'] = hashlib.sha256(
            json.dumps(rows['card.json']).encode()).hexdigest()
        return self.verify_api('UI-08', rows)

    def test_ui08_requires_rejection_and_original_terminal_observation(self):
        rows = self.ui08_rows()
        self.assertEqual(len(self.verify_ui08(rows)['receipts']), 9)
        proof = rows['rejection.json']
        progress, instance = proof['progress'], proof['instance']
        events = rows['card.json']['events']
        for target, changes in [
                (rows['native.json']['facts'], dict(action='approve', replayError='CARD_EXPIRED', requestId='other')),
                (rows['audit.json']['facts'], dict(afterRevision=4, observationRef='9'*64)),
                (proof['decision'], dict(choice='APPROVE', projectId='other', workspaceId='other', reviewDigest='stale')),
                (proof['decision']['subject'], dict(expiresAt=proof['receipt']['at'], releaseMaterialDigest='other')),
                (proof, dict(revocation=dict(reason='REVOKED'), instanceRelease=dict(authorityRef='replacement'))),
                (proof['material'], dict(stageRequestId='other', candidateDigest='other', releaseAuthorized=0)),
                (proof['receipt']['result'], dict(status='APPROVED', executionDispatched=True, authorityRef='other')),
                (proof['observedReceipt'], dict(operation='lifecycle.stage.reconcile', revision=4, requestDigest='8'*64)),
                (proof['observedReceipt']['result'], dict(phase='UNKNOWN', stageRequestId='other')),
                (progress, dict(terminal=False, reason='AUTHORITY_REVOKED', observationRef='wrong', phase='RUNNING')),
                (progress['observation']['outcome'], dict(receiptRef='other', status='COMPLETE')),
                (instance, dict(candidateDigest='other', requestIds=['release-request'])),
                (instance['stages']['release-decision'], dict(status='UNKNOWN', attempts=2)),
                (instance['stages']['publication'], dict(attempts=1, status='RUNNING', requestId='publish')),
                (events[3], dict(responseSha256='3'*64)), (events[4], dict(responseSha256='4'*64)),
                (events[-1], dict(requestSha256='5'*64, responseSha256='6'*64)),
                (rows['card.json'], dict(events=events + [events[-1]]))]:
            for field, value in changes.items():
                with self.subTest(field=field), patch.dict(target, {field: value}), self.assertRaises(ValueError):
                    self.verify_ui08(rows)

    def test_ui08_zero_summary_cannot_hide_unfinished_or_missing_service_rows(self):
        rows = self.ui08_rows()
        proof, ledger = rows['rejection.json'], rows['rejection.json']['ledger']
        for obj in (proof, ledger, proof['progress']):
            for key in list(obj):
                if key == 'ledger':
                    continue
                with self.subTest(omitted=key), patch.dict(obj), self.assertRaises(ValueError):
                    del obj[key]
                    self.verify_ui08(rows)
        for change in [
                {'stage-execution-intent': {'prior': state}} for state in ('QUEUED', 'CLAIMED', 'UNKNOWN')
        ] + [
                {'stage-progress': {}}, {'stage-request': {}},
                {'stage-request': dict(ledger['stage-request'], prior='publication')},
                {'stage-request': dict(ledger['stage-request'], prior='release-decision')},
                {'stage-progress': dict(ledger['stage-progress'], prior=dict(phase='COMPLETE', terminal=False))},
                {'stage-progress': dict(ledger['stage-progress'], prior=dict(phase='RUNNING', terminal=False))},
                dict(releaseDecisions=ledger['releaseDecisions'] * 2), dict(receipts=ledger['receipts'][:-1]),
                dict(audit=ledger['audit'][::-1]), dict(audit=[], receipts=[])]:
            with self.subTest(field=next(iter(change))), patch.dict(ledger, change), self.assertRaises(ValueError):
                self.verify_ui08(rows)
        with patch.dict(CASES['UI-08'], evidence=['native.json', 'audit.json', 'card.json']), self.assertRaises(ValueError):
            PRODUCT.qualification_contract(list(CASES.values()))

    def model_change_rows(self):
        # Synthetic verifier inputs only. No model, approval store or remote service.
        rows = self.api_observations('LLM-08')
        n, a = rows['native.json']['facts'], rows['audit.json']['facts']
        n.update(policy='approval-required', taskId='task', roleId='writer', actor='operator', approver='reviewer',
                 firstFailureSource='WORKER_EXIT', firstTaskPhase='FAILED', firstVerification='c'*64,
                 firstOutcome='FAILED', firstProof='a'*64, changeSubject='b'*64, unauthorizedCalls=0,
                 disabledPolicy='disabled', disabledTask='fixed', disabledDecision='approved-fixed',
                 disabledSubject='c'*64, disabledRevision=5, disabledApprover='owner', disabledActor='writer',
                 disabledAttempt='fixed-first', disabledBinding='base', disabledTarget='other', disabledOutcome='FAILED')
        a.update(crossBudgetDebits=0, disabledResult='MODEL_CHANGE', disabledApproval='APPROVED',
                 verifiedFailure='WORKER_EXIT', verifiedProof='c'*64, unknownRetries=0,
                 plannedAt='2026-01-01T11:50:00Z', verifier='verifier',
                 disabledReviewed='approved-fixed', disabledSubjectDigest='c'*64, disabledBy='owner',
                 disabledAfter=5, disabledFor='fixed', disabledPrior='fixed-first', disabledCalls=0, denials=1,
                 unauthorizedResult='DENIED', deniedCode='BINDING_REQUIRED', authorizedChange='approved-change',
                 approval='APPROVED', subjectDigest='b'*64, approvedBy='reviewer', originalTask='task',
                 originalAttempt='attempt-first', originalProof='a'*64, settled='FAILED', resumedAs='attempt-next',
                 replacementCalls=1, automaticSwitches=0, settledAt='2026-01-01T11:56:00Z',
                 deniedAt='2026-01-01T11:57:00Z', approvedAt='2026-01-01T11:58:00Z')
        a['changeWrite'] = canonical_sha(dict(decisionId=a['authorizedChange'], subjectDigest='sha256:'+n['changeSubject'],
                                              previousAttemptId='attempt-first', attemptId='attempt-next'))[7:]
        for slot, model, digest, when in [('first', 'alpha', 'e', '11:55'), ('next', 'beta', 'f', '11:59')]:
            n[slot+'Attempt'] = 'attempt-'+slot
            n[slot+'Operation'] = 'operation-'+slot
            n[slot+'Response'] = a[slot+'Verified'] = digest*64
            n[slot+'Tokens'] = a[slot+'Total'] = 13
            n[slot+'Profile'] = 'shared'
            n[slot+'Model'] = a[slot+'ActualModel'] = model
            grant, response = rows[slot+'-grant.json'], rows[slot+'.json']
            for item in (grant, response):
                item.update(role='writer', taskId='task', attemptId=n[slot+'Attempt'], model=model,
                            runtimeOperationId=n[slot+'Operation'], capturedAt='2026-01-01T'+when+':00Z')
            grant['profileId'] = 'shared'
            del response['toolResultSha256']
            n[slot+'Provider'] = a[slot+'Service'] = 'provider'
            n[slot+'Requested'] = a[slot+'RequestedModel'] = model
            n[slot+'CostMicros'] = a[slot+'Cost'] = None
            response.update(tokens=13, responseSha256=digest*64, provider='provider', requestedModel=model, costMicros=None)
        decision = {k: rows['native.json'][k] for k in PRODUCT.SUBJECT}
        decision.update(schema='runtime-v011-model-change/v1', origin='runtime-decision',
                        projectId='example', taskId='task', roleId='writer', previousAttemptId='attempt-first',
                        attemptId='attempt-next', previousBinding='svc-first', nextBinding='svc-next',
                        principalId='reviewer', subjectDigest='b'*64, decisionId='approved-change',
                        decision='APPROVED', evidenceDigest='a'*64, capturedAt=a['approvedAt'])
        rows['change.json'] = decision
        return rows

    def test_model_change_requires_both_policies_and_ordered_receipts(self):
        rows = self.model_change_rows()
        self.assertEqual(len(self.verify_api('LLM-08', rows)['apiBindings']), 2)
        n, a = rows['native.json']['facts'], rows['audit.json']['facts']
        with patch.dict(n, firstFailureSource='QUALITY_REJECT', firstTaskPhase='REJECTED'), \
                patch.dict(a, verifiedFailure='QUALITY_REJECT'):
            self.assertEqual(len(self.verify_api('LLM-08', rows)['apiBindings']), 2)
            with patch.dict(n, firstTaskPhase='UNKNOWN'), self.assertRaises(ValueError):
                self.verify_api('LLM-08', rows)
        for target, changes in [
            (n, dict(disabledPolicy='approval-required', disabledTarget='base', disabledOutcome='UNKNOWN',
                     disabledApprover='writer', firstOutcome='SUCCEEDED', nextAttempt='attempt-first',
                     nextProfile='other', policy='disabled', unauthorizedCalls=False, actor='reviewer')),
            (a, dict(disabledAfter=6, disabledApproval='REJECTED', disabledResult='BINDING_REQUIRED',
                     verifier=n['actor'], plannedAt='2026-01-01T11:55:01Z', unknownRetries=1,
                     disabledCalls=1, disabledPrior='wrong', deniedAt=a['approvedAt'], automaticSwitches=1,
                     settled='UNKNOWN', replacementCalls=2, settledAt='2026-01-01T11:54:00Z', changeWrite='9'*64)),
            (rows['change.json'], dict(principalId='operator', subjectDigest='a'*64, previousAttemptId='wrong',
                                       nextBinding='wrong', evidenceDigest='c'*64, taskId='wrong')),
            (rows['next-grant.json'], dict(capturedAt=a['deniedAt'], attemptId='attempt-first', role='other')),
            (rows['first.json'], dict(tokens=0, costMicros=0, responseSha256=n['firstProof'], runtimeOperationId='wrong')),
        ]:
            for name, value in changes.items():
                with self.subTest(name=name), patch.dict(target, {name: value}), self.assertRaises(ValueError):
                    self.verify_api('LLM-08', rows)
        with patch.dict(n, firstOutcome='UNKNOWN'), patch.dict(a, settled='UNKNOWN'), self.assertRaises(ValueError):
            self.verify_api('LLM-08', rows)

    def test_real_provider_requires_correlated_receipts(self):
        key = 'AUTH-01'
        rows = self.api_observations(key)
        self.assertEqual(self.verify_api(key, rows)['caseId'], key)
        for change in (dict(kind='simulated'), dict(origin='client'), dict(model='beta-2'), dict(route='subscription'),
                       dict(sourceCommit='d' * 40), dict(requestId='other'), dict(instanceId='other'),
                       dict(receiptId='test-audit'), dict(capturedAt='2099-12-12T12:30:00Z'),
                       dict(schema='runtime-v011-provider/v1', route='api'), dict(identityId='other')):
            with self.subTest(change=change), patch.dict(rows['developer.json'], change), self.assertRaises(ValueError):
                self.verify_api(key, rows)
        with patch.dict(rows['native.json'], status='PASS'), self.assertRaises(ValueError):
            self.verify_api(key, rows)
        with patch.dict(rows['audit.json']['cleanup'], pendingOperations=1), self.assertRaises(ValueError):
            self.verify_api(key, rows)
        self.verify_api(key, rows)
        (self.pre / key / 'developer-grant.json').unlink()
        with self.assertRaises(ValueError):
            PRODUCT.verify(CASES[key], self.c, self.pre / key)

    def test_tool_continuation_keeps_one_task_and_both_receipts_per_role(self):
        for key, case in ALL_CASES.items():
            if not case.get('providers') or key == 'LLM-08':
                continue
            with self.subTest(case=key):
                rows = (self.r3_observations(case['parent'], calls=2) if 'parent' in case
                        else self.api_observations(key, calls=2))
                proof = self.verify_api(key, rows)
                self.assertEqual(len(proof['apiBindings']), len(case['providers']))
                for role in case['providers']:
                    service = rows[role + '.json']
                    for field in ('attemptId', 'runtimeOperationId'):
                        self.assertIn(canonical_sha(dict(id=service[field])), proof['receipts'])
                    for exchange in service['exchanges']:
                        for field in ('requestId', 'grantId'):
                            self.assertIn(canonical_sha(dict(id=exchange[field])), proof['receipts'])

    def reject_rehashed(self, rows, role='developer'):
        # Rebuild both audit layers so a stale hash alone cannot satisfy a negative.
        digest = self.ledger_digest(rows, role)
        with patch.dict(rows['audit.json']['facts'], {role + 'LedgerDigest': digest}), self.assertRaises(ValueError):
            self.verify_api(rows['native.json']['caseId'], rows)

    def test_execution_is_bound_even_if_billing_and_file_hashes_are_rebuilt(self):
        single = self.api_observations('LLM-03')
        for field in ('toolCallSha256', 'toolResultSha256'):
            with patch.dict(single['developer.json'], {field: single['tester.json'][field]}):
                self.reject_rehashed(single)
        rows = self.api_observations('LLM-03', calls=2)
        p, g = rows['developer.json'], rows['developer-grant.json']
        for field in ('principalId', 'workspaceId', 'provider', 'requestedModel'):
            with patch.dict(g, {field: 'other'}), patch.dict(p, {field: 'other'}):
                self.reject_rehashed(rows)
        with patch.dict(p, exchanges=p['exchanges'][:1], capturedAt=p['exchanges'][0]['receivedAt']), patch.dict(
                g, maxCalls=1, exchanges=g['exchanges'][:1]):
            self.reject_rehashed(rows)

    def test_tool_continuation_requires_completion_and_remaining_budget(self):
        rows = self.api_observations('AUTH-01', calls=2)
        p, g = rows['developer.json'], rows['developer-grant.json']
        for item, change in ((p, dict(workerExit=1)), (p, dict(toolExit=True)), (p, dict(state='UNKNOWN')),
                             (p, dict(toolCompletedAt=g['capturedAt'])), (p, dict(toolCompletedAt=p['capturedAt'])),
                             (g['exchanges'][1], dict(remainingTokens=256)), (g, dict(maxTokens=True)),
                             (p['exchanges'][1], dict(tokens=256)), (p['exchanges'][1], dict(toolCallSha256='4'*64))):
            with self.subTest(change=change), patch.dict(item, change), patch.dict(
                    rows['audit.json']['facts'], developerExecutionDigest=self.execution_digest(rows, 'developer')):
                self.reject_rehashed(rows)

    def test_tool_exchange_limits_and_exact_envelopes(self):
        for key in ('AUTH-01', 'AUTH-06'):
            for calls in (1, 2):
                rows = self.api_observations(key, calls=calls)
                grant, service = rows['developer-grant.json'], rows['developer.json']
                for target, changes in (
                    (rows['audit.json']['facts'], [dict(authorizedTasks=True), dict(authorizedTasks=2),
                        dict(authorizedCalls=3 - calls), dict(authorizedCalls=True)]),
                    (rows['audit.json']['cleanup'], [dict(openResources=1), dict(unownedDeletions=1)]),
                    (grant, [dict(maxCalls=True), dict(maxCalls=3 - calls), dict(maxCalls=0),
                             dict(schema='runtime-v011-api-key-grant/v1'), dict(exchanges=[])]),
                    (service, [dict(schema='runtime-v011-provider/v2'), dict(exchanges=[])]),
                ):
                    for change in changes:
                        with self.subTest(case=key, calls=calls, change=change), patch.dict(target, change):
                            self.reject_rehashed(rows)
                with patch.dict(rows['audit.json']['facts'], developerLedgerDigest='0' * 64), self.assertRaises(ValueError):
                    self.verify_api(key, rows)
        self.reject_rehashed(self.api_observations('LLM-01', calls=3))

    def test_tool_exchange_order_scope_and_evidence(self):
        rows = self.api_observations('AUTH-01', calls=2)
        grant, service = rows['developer-grant.json'], rows['developer.json']
        grants, replies = grant['exchanges'], service['exchanges']
        for item in (grant, service):
            for field in ('taskId', 'attemptId', 'runtimeOperationId'):
                with self.subTest(origin=item['origin'], field=field), patch.dict(item, {field: 'other'}):
                    self.reject_rehashed(rows)
            for exchanges in (item['exchanges'][0:1], list(reversed(item['exchanges']))):
                with self.subTest(origin=item['origin'], rows=len(exchanges)), patch.dict(item, exchanges=exchanges):
                    self.reject_rehashed(rows)
            for change in (dict(requestId='unbound'), dict(grantId='unbound'), dict(requestSha256='9' * 64),
                           dict(budgetId='other'), dict(model='other')):
                with self.subTest(origin=item['origin'], change=change), patch.dict(item['exchanges'][1], change):
                    self.reject_rehashed(rows)
        for index, changes in [
            (0, [dict(sequence=True), dict(requestId='wrong-first'), dict(purpose='tool-result'),
                 dict(toolResultSha256=service['toolResultSha256'])]),
            (1, [dict(sequence=1), dict(sequence=3), dict(purpose='tool'), dict(purpose='retry'),
                 dict(toolResultSha256=None), dict(toolResultSha256='8' * 64), dict(requestSha256='invalid'),
                 dict(requestId=grants[0]['requestId']), dict(grantId=grants[0]['grantId']),
                 dict(requestSha256=grants[0]['requestSha256'])]),
        ]:
            for change in changes:
                with self.subTest(index=index, change=change), patch.dict(grants[index], change), patch.dict(
                        replies[index], change):
                    self.reject_rehashed(rows)
        for change in (dict(responseSha256='invalid'), dict(responseSha256=replies[0]['responseSha256']),
                       dict(responseSha256=replies[1]['requestSha256'])):
            with self.subTest(change=change), patch.dict(replies[1], change):
                self.reject_rehashed(rows)

    def test_tool_exchange_timeline_and_cost(self):
        rows = self.api_observations('AUTH-01', calls=2)
        grant, service = rows['developer-grant.json'], rows['developer.json']
        grants, replies = grant['exchanges'], service['exchanges']
        for item, change in (
            (grant, dict(capturedAt='2026-01-01T11:59:50Z')),
            (service, dict(capturedAt='2026-01-01T11:59:58Z')),
            (rows['native.json'], dict(capturedAt='2026-01-01T11:59:56Z')),
            (replies[0], dict(receivedAt='2026-01-01T11:59:53Z')),
            (grants[1], dict(authorizedAt=grants[0]['authorizedAt'])),
            (grants[1], dict(authorizedAt='2026-01-01T11:59:58Z')),
            (grants[1], dict(authorizedAt='2026-01-01T11:59:56')),
            (replies[0], dict(costMicros=False)), (replies[0], dict(costMicros=-1)),
            (replies[0], dict(costMicros=0.5)), (replies[0], dict(tokens=None)),
        ):
            with self.subTest(change=change), patch.dict(item, change):
                self.reject_rehashed(rows)
        grants[1]['authorizedAt'] = replies[0]['receivedAt']
        rows['audit.json']['facts']['developerExecutionDigest'] = self.execution_digest(rows, 'developer')
        replies[0]['costMicros'], replies[1]['costMicros'] = 0, 42
        rows['audit.json']['facts']['developerLedgerDigest'] = self.ledger_digest(rows, 'developer')
        self.verify_api('AUTH-01', rows)

    def test_tool_exchange_replay_across_roles(self):
        rows = self.r3_observations('HOST-03', calls=2)
        rows['native.json']['facts']['devTask'] = rows['audit.json']['facts']['developerTask'] = 'foreign-task'
        self.reject_rehashed(rows)
        for rows in (self.api_observations('LLM-07', calls=2), self.r3_observations('BUD-01', calls=2)):
            dev, tester, grant = rows['developer.json'], rows['tester.json'], rows['tester-grant.json']
            for field in ('taskId', 'attemptId', 'runtimeOperationId'):
                change = {field: dev[field]}
                with self.subTest(field=field), patch.dict(tester, change), patch.dict(grant, change):
                    self.reject_rehashed(rows, 'tester')
            for field in ('requestId', 'grantId', 'requestSha256', 'responseSha256'):
                change = {field: dev['exchanges'][1][field]}
                authorization = {} if field == 'responseSha256' else change
                with self.subTest(field=field), patch.dict(tester['exchanges'][1], change), patch.dict(
                        grant['exchanges'][1], authorization):
                    self.reject_rehashed(rows, 'tester')

    def test_tool_exchange_unknown_price_cannot_be_reported_as_zero(self):
        for rows in (self.api_observations('LLM-07', calls=2), self.r3_observations('BUD-01', calls=2)):
            with self.subTest(case=rows['native.json']['caseId']):
                for role in ('developer', 'tester'):
                    for exchange in rows[role + '.json']['exchanges']:
                        exchange['costMicros'] = 0
                rows['audit.json']['facts']['developerLedgerDigest'] = self.ledger_digest(rows, 'developer')
                self.reject_rehashed(rows, 'tester')

    def test_tool_exchange_billing_requires_complete_per_role_usage(self):
        rows = self.api_observations('LLM-07', calls=2)
        developer, tester = rows['developer.json']['exchanges'], rows['tester.json']['exchanges']
        for field in ('tokens', 'costMicros'):
            with self.subTest(missing=field), patch.dict(tester[1]):
                del tester[1][field]
                self.reject_rehashed(rows, 'tester')
        for value in (True, 1.0, None, 0, -1):
            with self.subTest(tokens=value), patch.dict(tester[0], tokens=value):
                self.reject_rehashed(rows, 'tester')
        for item, change in ((rows['tester-grant.json'], dict(budgetId='budget-developer')),
                             (rows['audit.json']['facts'], dict(testerBilledBudget='budget-developer')),
                             (rows['audit.json']['facts'], dict(crossBudgetDebits=1))):
            with self.subTest(change=change), patch.dict(item, change):
                self.reject_rehashed(rows, 'tester')
        # Moving a token between roles preserves the overall bill.
        developer[1]['tokens'] += 1
        tester[1]['tokens'] -= 1
        rows['audit.json']['facts']['developerLedgerDigest'] = self.ledger_digest(rows, 'developer')
        self.reject_rehashed(rows, 'tester')

    def test_route_alone_cannot_convert_legacy_grants(self):
        rows = self.api_observations('AUTH-01')
        for bad in ('subscription', 'oauth', 'anonymous', 'host', 'session', 'automatic'):
            for name in ('developer.json', 'developer-grant.json'):
                with self.subTest(mode=bad, source=name), patch.dict(
                        rows[name], route='api', authentication=bad), self.assertRaises(ValueError):
                    self.verify_api('AUTH-01', rows)
        for bad in (dict(legacyImports=1), dict(ambientCredentialUses=1), dict(credentialSource='auto'),
                    dict(state='EXPIRED'), dict(state='REVOKED'), dict(projectId='other'),
                    dict(keyRefDigest='e' * 64), dict(executor='other'), dict(budgetId='other'),
                    dict(capturedAt='2026-01-01T12:01:00Z')):
            with self.subTest(change=bad), patch.dict(rows['developer-grant.json'], bad), self.assertRaises(ValueError):
                self.verify_api('AUTH-01', rows)

    def test_real_models_are_distinct_even_with_separate_roles(self):
        for key in ('LLM-01', 'LLM-03', 'LLM-07'):
            self.assertEqual(len(self.verify_api(key, self.api_observations(key))['apiBindings']), 2)
            for bad in (dict(Model='alpha-1'), dict(Model='ALPHA-1'), dict(Model='alias/alpha-1'),
                        dict(Profile='profile-developer'), dict(Identity='identity-developer'),
                        dict(Binding='svc-developer'), dict(KeyRefDigest='a' * 64),
                        dict(Budget='budget-developer'), dict(Request=f'request-{key}-developer')):
                with self.subTest(case=key, change=bad), self.assertRaises(ValueError):
                    self.verify_api(key, self.api_observations(key, **bad))
        rows = self.api_observations('LLM-07')
        with patch.dict(rows['audit.json']['facts'], missingCost=0), self.assertRaises(ValueError):
            self.verify_api('LLM-07', rows)
        with patch.dict(rows['tester.json'], tokens=12), self.assertRaises(ValueError):
            self.verify_api('LLM-07', rows)

    def test_second_api_identity_is_checked_against_retained_first_call(self):
        inputs = {}
        verifier = suite.Verifier(dict(mode='candidate', evidence=str(self.evidence), candidate=self.c, inputs=inputs))
        for key in ('AUTH-01', 'AUTH-02'):
            inputs[key] = self.verify_api(key, self.api_observations(key))['digest']
        self.assertEqual(verifier.read('AUTH-02')['caseId'], 'AUTH-02')
        for change in (dict(Budget='budget-developer'), dict(KeyRefDigest='a' * 64),
                       dict(Identity='identity-developer'), dict(Model='ALPHA-1')):
            inputs['AUTH-02'] = self.verify_api('AUTH-02', self.api_observations('AUTH-02', **change))['digest']
            with self.subTest(change=change), self.assertRaises(ValueError):
                verifier.read('AUTH-02')

    def test_non_key_dispatch_fallback_expiry_rotation_and_host(self):
        for key, bad in (('AUTH-02', dict(nonKeyDispatches=1)), ('AUTH-02', dict(unauthorizedDispatches=1)),
                         ('AUTH-02', dict(missingReferenceDispatches=1)), ('AUTH-02', dict(firstBudgetDebits=1)),
                         ('AUTH-03', dict(dispatchesAfterExpiry=1)), ('AUTH-03', dict(authenticationFallbacks=1)),
                         ('AUTH-03', dict(paidFallbacks=1)), ('AUTH-06', dict(oldUses=1)),
                         ('AUTH-06', dict(foreignUses=1)), ('HOST-03', dict(ambientCredentialUses=1)),
                         ('HOST-03', dict(hostDelegations=1)), ('HOST-03', dict(hostCredentialImports=1))):
            rows = self.api_observations(key)
            self.verify_api(key, rows)
            with self.subTest(case=key, change=bad), patch.dict(rows['audit.json']['facts'], bad), self.assertRaises(ValueError):
                self.verify_api(key, rows)
        for key, bad in (('AUTH-03', dict(beforeRestart='b' * 64)), ('AUTH-06', dict(oldKeyRefDigest='a' * 64))):
            rows = self.api_observations(key)
            with self.subTest(case=key), patch.dict(rows['native.json']['facts'], bad), self.assertRaises(ValueError):
                self.verify_api(key, rows)
        with self.assertRaises(ValueError):
            self.verify_api('HOST-03', self.api_observations('HOST-03', Model='alpha-1'))

    def r3_observations(self, parent, *, calls=1):
        child = CHILDREN[parent]
        rows = self.api_observations(child['id'], calls=calls)
        n, a = rows['native.json']['facts'], rows['audit.json']['facts']
        if not child.get('providers'):
            n.clear()
            a.clear()
        n.update(parentDigest='8' * 64, projectId='example')
        a.update(parentProof='8' * 64, project='example', hostCredentialImports=0, automaticRouteChanges=0)
        if parent == 'HOST-08':
            n.update(route='host-subagent', opencodeExecutables=0, modelKeys=0, client='client', agent='worker',
                     child='task', leaseGeneration=5, inputDigest='1' * 64, scopeDigest='2' * 64,
                     intentSeq=3, claimSeq=4, launchSeq=5, completedSeq=6, result='3' * 64, hostStarts=1)
            a.update(authenticatedClient='client', assignedAgent='worker', claimedGeneration=5,
                     assignedInput='1' * 64, allowedScope='2' * 64, childReadback='task', verifiedResult='3' * 64,
                     verifier='reviewer', independentCheck='4' * 64, verificationExit=0, runtimeLaunches=0,
                     selfReportedPasses=0, missingCapability='WAITING_HOST', missingHost='WAITING_HOST',
                     unavailableHostLaunches=0)
        elif parent == 'HOST-03':
            a.update(runningService='runtime-1', hostDelegations=0)
            n.update(service='runtime-1', devRoute='opencode', testRoute='opencode',
                     devTask=rows['developer.json']['taskId'], testTask=rows['tester.json']['taskId'],
                     devTree='a', testTree='b', devScope='1' * 64,
                     testScope='2' * 64, devExit=0, testExit=0)
            a.update(developerTask=n['devTask'], testerTask=n['testTask'], developerScope='1' * 64,
                     testerScope='2' * 64, roleLedgerRows=2, permissionLeaks=0)
        elif parent == 'ORCH-01':
            n.update(designRoute='host-subagent', testRoute='host-subagent', devRoute='opencode', designChild='design',
                     testChild='test', designEnd=2, devStart=3, testStart=4, testEnd=5, devEnd=7, disconnectedAt=6,
                     devTree='a', testTree='b', candidate=self.c['artifactSha256'], devExit=0)
            a.update(dependency='design', parallelChild='test', devCandidate=n['candidate'], testCandidate=n['candidate'],
                     pendingVerification='WAITING_HOST', earlyReleases=0, conflictingWrites=0)
        elif parent == 'ORCH-04':
            n.update(route='host-subagent', designer='actor', author='actor', testWriter='actor', designEnd=2,
                     writeStart=3, writeEnd=4, testStart=5, contextResets=2, scopeRechecks=2, attemptsAtSelfReview=1,
                     attemptsAtSelfApproval=1, forgedAttempts=1)
            a.update(reusedAgent='actor', permissionLeaks=0, conflictDenials=1, concurrentWriterOverlaps=0,
                     selfReview='DENIED', selfApproval='DENIED', forgedIdentity='DENIED', decisions=0,
                     unsafeReuse='NEW_INSTANCE_REQUIRED')
        elif parent == 'REC-01':
            n.update(route='host-subagent', firstClient='a', secondClient='b', claims=2, starts=1, child='task',
                     oldPid=1, newPid=2, disconnects=1, replays=2, outcome='UNKNOWN', lateReceipt='late')
            a.update(successfulClaims=1, replayedChild='task', recoveredInstance='fixture', originalLookup='task',
                     redispatches=0, switchedAttempts=0, conflictingWrites=0, state='RECONCILE',
                     lateAudit='late', lateOverwrites=0)
        elif parent == 'AUTH-07':
            n.update(delegationRoute='host-subagent', workerRoute='opencode', importAttempts=1, redirectAttempts=2,
                     delegationAttempts=3, runtimeCredentialHits=0, workerCredentialHits=0, redirectCredentialHits=0,
                     forwardedSessions=0, forwardedKeys=0, unreadableTargets=0)
            a.update(importDenials=1, redirectDenials=2, scopeDenials=3, forgedHost='DENIED',
                     unauthorizedStarts=0, secretPersistence=0)
        elif parent == 'BUD-01':
            n.update(devRoute='opencode', testRoute='opencode', devReservation='dev', testReservation='test',
                     credentialLimit=50, projectLimit=60, peakReserved=50, settlementAttempts=3, price=None)
            a.update(totalDebits=49, settlements=2, duplicateDebits=0, extraReservation='DENIED',
                     openHolds=0, actualCost=None)
        elif parent == 'DASH-02':
            n.update(displayedInstance='fixture', designRoute='host-subagent', devRoute='opencode',
                     waitReason='HOST_DISCONNECTED', restored='task', evidence='1' * 64, hostModel=None,
                     hostCost=None, writeStatus=403)
            a.update(actualHostRoute='host-subagent', actualWorkerRoute='opencode', originalChild='task',
                     originalDigest='1' * 64, recordedWait='HOST_DISCONNECTED', principal='monitor', writes=0)
            def chunk(kind, data):
                return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
            rows['capture.png'] = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 6, 0, 0, 0))
                                   + chunk(b'IDAT', zlib.compress(bytes(5))) + chunk(b'IEND', b''))
        return rows

    def test_r3_complete_independent_receipts_and_negative_observations(self):
        negatives = {
            'HOST-08': (dict(modelKeys=1, claimSeq=6, hostStarts=0), dict(verifier='worker', runtimeLaunches=1)),
            'HOST-03': (dict(service='wrong', testTree='a', testerModel='other'), dict(testerUsage=12, hostDelegations=1)),
            'ORCH-01': (dict(devStart=1, devEnd=4, testRoute='opencode'), dict(testCandidate='c' * 64, earlyReleases=1)),
            'ORCH-04': (dict(writeStart=1, contextResets=0), dict(selfReview='PASS', selfApproval='PASS', permissionLeaks=1)),
            'REC-01': (dict(starts=2, secondClient='a'), dict(lateOverwrites=1, redispatches=1, switchedAttempts=1)),
            'AUTH-07': (dict(workerCredentialHits=1, forwardedSessions=1), dict(redirectDenials=1, unauthorizedStarts=1)),
            'BUD-01': (dict(peakReserved=51, projectLimit=40), dict(duplicateDebits=1, actualCost=0, totalDebits=48)),
            'DASH-02': (dict(writeStatus=200, hostCost=0), dict(originalChild='unrelated', writes=1)),
        }
        self.assertEqual(set(negatives), set(CHILDREN))
        for parent, (bad_native, bad_audit) in negatives.items():
            key = CHILDREN[parent]['id']
            rows = self.r3_observations(parent)
            proof = self.verify_api(key, rows)
            self.assertEqual(proof['parentDigest'], 'sha256:' + '8' * 64)
            for name, mutations in [('native.json', bad_native), ('audit.json', bad_audit)]:
                for field, value in mutations.items():
                    with self.subTest(parent=parent, field=field), patch.dict(
                            rows[name]['facts'], {field: value}), self.assertRaises(ValueError):
                        self.verify_api(key, rows)
            for bad in (dict(kind='simulated'), dict(caseId=parent), dict(sourceCommit='8' * 40)):
                with self.subTest(parent=parent, bad=bad), patch.dict(rows['native.json'], bad), self.assertRaises(ValueError):
                    self.verify_api(key, rows)
            if 'developer-grant.json' in rows:
                with patch.dict(rows['developer-grant.json'], credentialSource='host'), self.assertRaises(ValueError):
                    self.verify_api(key, rows)

    def test_r3_missing_child_cannot_be_counted_as_parent(self):
        self.synthetic_journal()
        for parent in CHILDREN:
            file = self.pre / parent / 'r3' / 'audit.json'
            backup = file.read_bytes()
            file.unlink()
            with self.subTest(parent=parent), self.assertRaises(ValueError):
                self.action('plan')
            file.write_bytes(backup)
            file.chmod(0o600)
        self.action('plan')
        (self.pre / 'HOST-08/r3/native.json').write_text('drift')
        with self.assertRaises(ValueError):
            self.action('run')

    def test_r3_parent_digest_is_checked_before_credit(self):
        self.synthetic_journal()
        self.action('plan')
        original = self.verify.side_effect

        def changed(case, c, folder):
            result = original(case, c, folder)
            if case.get('parent') == 'ORCH-01':
                result['parentDigest'] = 'sha256:' + '0' * 64
            return result

        self.verify.side_effect = changed
        result = self.action('run')
        self.assertEqual(result['decision'], 'FAIL')
        self.assertEqual(result['cases']['ORCH-01'], 'FAIL')
        self.assertNotIn('ORCH-01', result['subscenarioReceipts'])

    def synthetic_journal(self):
        # Isolate journal semantics from native verification. No synthetic PASS export.
        fixture = runpy.run_path(str(ROOT / 'test/ci/project-pipeline-v011.test.py'))
        member = patch.object(PRODUCT.PIPE, 'verify_controller_member')
        member.start()
        self.addCleanup(member.stop)
        for key, case in CASES.items():
            if key in self.c['deferred']:
                continue
            folder = self.root / case['phase'] / key
            folder.mkdir(mode=0o700, parents=True)
            folder.parent.chmod(0o700)
            if key == 'PIPE-01':
                fixture['write_pipeline'](folder, self.c, case)
                continue
            if key == 'SELF-01':
                for name, data in synthetic_self(self.c, TOOL, self.evidence).items():
                    (folder / name).write_bytes(data)
                    (folder / name).chmod(0o600)
                continue
            spec = case['limitedPreview'] if PRODUCT.AUTOMATED.selected(case, self.c) else case
            for name in spec['evidence']:
                write(folder / name, dict(synthetic=key))
            if key in CHILDREN:
                (folder / 'r3').mkdir(mode=0o700)
                for name in CHILDREN[key]['evidence']:
                    write(folder / 'r3' / name, dict(synthetic=CHILDREN[key]['id']))
        shutil.copytree(self.dist, self.post / 'distribution')
        # DEL-04 always uses the full native and audit verifier plus mocked HTTPS.
        self.write_observations(self.post / 'DEL-04', self.documentation_fixture('DEL-04'))
        self.mock_candidate()

    def mock_candidate(self):
        real_verify = PRODUCT.verify
        protected = patch.object(SELF, 'collect', side_effect=synthetic_self)
        self.addCleanup(protected.stop)
        self.self_read = protected.start()

        def stub(case, c, folder):
            if case['id'] == 'PIPE-01':
                return real_verify(case, c, folder)
            bindings = [dict(project='fixture', **{k: role for k in PRODUCT.BINDING_FIELDS})
                        for role in case.get('providers', [])]
            result = dict(caseId=case['id'], kind=case['kind'],
                          digest=canonical_sha(PRODUCT.inventory(folder, case, candidate=c)),
                          operation=case['id'], apiBindings=bindings, receipts=[case['id'] + '-test-only'])
            if case['id'] in ('HOST-01', 'HOST-02'):
                result['serviceDigest'] = canonical_sha(dict(serviceId='fixture'))
            if 'parent' in case:
                result['parentDigest'] = canonical_sha(PRODUCT.inventory(folder.parent, CASES[case['parent']]))
            return result
        mocked = patch.object(PRODUCT, 'verify', side_effect=stub)
        self.addCleanup(mocked.stop)
        self.verify = mocked.start()

    def action(self, action, mode='candidate', tool=TOOL, **options):
        c = self.public if mode == 'published' else self.c
        return suite.dispatch(self.state, 'fixture', action, mode, tool, c=c, evidence=self.evidence, **options)

    @staticmethod
    def ci_snapshot(c, dist):
        # ZIPs and raw CI response shapes are isolated fixtures. The HTTP
        # boundary, operator and all real environments stay disconnected.
        archive = dist.parent / 'source-artifact.zip'
        with zipfile.ZipFile(archive, 'w') as data:
            for name in sorted(c['files']):
                data.write(dist / name, name)
        archive.chmod(0o600)
        c['artifactSha256'] = sha256(archive)[7:]
        repo = dict(id=c['repositoryId'], full_name=c['repository'])
        run = dict(id=c['runId'], status='completed', conclusion='success', run_attempt=c['attempt'],
                   path=c['workflow'], head_sha=c['sourceCommit'], head_branch='source',
                   run_started_at='2026-01-01T10:00:00Z', updated_at='2026-01-01T10:08:00Z',
                   repository=repo, head_repository=repo)
        artifact = dict(id=c['artifactId'], expired=False, name='evopilot-runtime-' + c['sourceCommit'] + '-package',
                        created_at='2026-01-01T10:07:00Z', digest=sha256(archive),
                        expires_at='2099-12-31T23:59:59Z', size_in_bytes=archive.stat().st_size,
                        workflow_run=dict(id=c['runId'], head_sha=c['sourceCommit'], repository_id=repo['id'],
                                          head_repository_id=repo['id'], head_branch='source'))
        return dict(branch='source', responses={'actions/runs/%d' % c['runId']: run,
                                               'actions/artifacts/%d' % c['artifactId']: artifact})

    def history_fixture(self):
        import verification
        target_ci = self.ci_snapshot(self.c, self.dist)
        self.public['artifactSha256'] = self.binding['artifactSha256'] = self.c['artifactSha256']
        self.synthetic_journal()
        source = {k: self.c[k] for k in suite.PINS}
        source.update(runId=41, artifactId=80, sourceCommit='d' * 40, files=dict(source['files']))
        old = self.base / 'prior'
        old.mkdir(mode=0o700)
        dist = old / 'source-ci-41/distribution'
        shutil.copytree(self.dist, dist)
        revision = dist / 'source-revision.txt'
        revision.write_text(source['sourceCommit'] + '\n')
        source['files'][revision.name] = dict(bytes=revision.stat().st_size, sha256=sha256(revision)[7:])
        source_ci = self.ci_snapshot(source, dist)
        folder = old / 'acceptance-v011/pre'
        shutil.copytree(self.pre, folder)
        key = 'CFG-03'
        rows = self.api_observations(key)
        for row in rows.values():
            row.update(sourceCommit=source['sourceCommit'], artifactSha256=source['artifactSha256'])
        rows['native.json']['facts'] = dict(cycle='REJECTED', bypass='REJECTED')
        rows['audit.json']['facts'] = dict(invalidDrafts=2, activations=0)
        self.write_observations(folder / key, rows)
        verify = self.verify.side_effect

        def original(case, candidate, path):
            if case['id'] == key:
                return PRODUCT.verify_local(case, candidate, path)
            return verify(case, candidate, path)
        self.verify.side_effect = original
        self.changes = {'README.md'}

        def tree(root, *args):
            self.assertEqual(args[:-1], ('ls-tree', '-rz', '--full-tree'))
            paths = [*suite._DEPENDENCIES, 'README.md', 'src/server/store.ts']
            return b''.join(('100644 blob ' + ('f' if args[-1] == self.c['sourceCommit'] and
                              path in self.changes else 'a') * 40 + '\t' + path + '\0').encode() for path in paths)
        mock = patch.object(verification, '_git', side_effect=tree)
        self.git_tree = mock.start()
        self.addCleanup(mock.stop)
        state = self.base / 'prior-state'
        binding = dict(self.binding, runId='previous', sourceCommit=source['sourceCommit'],
                       artifactSha256=source['artifactSha256'], artifactId=80, ciRunId=41, siteNonce='8'*64)
        plan = suite.freeze('previous', 'candidate', source, TOOL, old, binding, None)
        with suite.RunStore(state / 'pre').lock('previous') as record:
            record.initialize(plan)
            executor = suite.Verifier(plan, record)
            suite.execute_cases(record, 'runtime', [dict(id=key, dependsOn=[])], executor)
            prior = suite.summarize(record, executor)
        pins = {k: self.c[k] for k in suite.PINS}
        target = canonical_sha(dict(candidate=pins, toolDigest=TOOL, contractDigest=canonical_sha(suite.registry())))
        self.previous = plan
        self.anchor = dict(targetDigest=target, state=str(state), runId='previous', planDigest=prior['planDigest'],
                           receipts=prior['receipts'], expiresAt=int(time.time()) + 3600, environment=TOOL,
                           sourceEnvironment=TOOL, sourceCi=source_ci, targetCi=target_ci)
        self.binding_path = self.base / 'target.json'
        self.select_args = ['select', '--version', suite.VERSION, '--binding', str(self.binding_path),
                            '--evidence-dir', str(self.evidence)]
        write(self.binding_path, self.c)

    def test_history_is_independent_of_candidate_claims_and_conservative_on_unknowns(self):
        self.history_fixture()
        write(self.binding_path, dict(self.c, history=self.anchor, selection={'execute': []}))
        plan = suite.cli(self.select_args, TOOL)
        self.assertEqual(plan['selection']['execute'], self.c['pre'])
        self.assertEqual(plan['productAcceptance'], 'NOT_EVALUATED')
        self.assertFalse(plan['formalAcceptance'] or self.state.exists())
        with suite.trusted_history(lambda _: self.anchor):
            for path in ('src/server/store.ts', 'test/regression/runtime-v011-m5.test.mjs'):
                with self.subTest(path=path):
                    self.changes = {path}
                    self.assertEqual(suite.cli(self.select_args, TOOL)['selection']['execute'], self.c['pre'])
            self.changes = {'test/regression/runtime-v011-m8.test.mjs'}
            self.assertEqual(list(suite.cli(self.select_args, TOOL)['selection']['inherited']), ['CFG-03'])
            self.git_tree.side_effect = ValueError('missing revision')
            self.assertEqual(suite.cli(self.select_args, TOOL)['selection']['execute'], self.c['pre'])
        self.fetch.assert_not_called()

    def test_fresh_and_inherited_have_separate_receipts_and_no_post_release_shortcut(self):
        self.history_fixture()
        shutil.rmtree(self.pre / 'CFG-03')
        with suite.trusted_history(lambda _: self.anchor):
            plan = self.action('plan', binding=self.binding)
            self.assertEqual((plan['inherited'], plan['passed'], plan['covered']), (['CFG-03'], 0, 1))
            self.assertEqual(len(plan['pending']), 112)
            self.assertEqual(self.action('run', binding=self.binding, step=True)['covered'], 2)
            report = self.action('resume', binding=self.binding)
            self.assertEqual((report['decision'], report['passed'], report['covered']), ('PASS', 112, 113))
            self.assertEqual(report['cases']['CFG-03'], 'INHERITED')
            self.assertEqual(report['byLayer']['L1']['inherited'], 1)
            self.assertEqual(sum(row['required'] for row in report['byLayer'].values()), 113)
            self.assertNotIn('CFG-03', report['receipts'])
            self.assertEqual(report['selection']['inherited']['CFG-03']['sourceCommit'], 'd'*40)
            self.assertEqual(len(report['subscenarioReceipts']), 8)
            self.assertTrue(set(CHILDREN) | set(PRODUCT.SUBSCENARIOS.values()) |
                            set(suite.registry()['efficiencyPolicy']['memory']['firstRun']) <= set(report['executed']))
            self.public['reviewDigest'] = 'sha256:' + '9'*64
            self.assertEqual(self.action('plan', 'published', binding=self.binding)['pending'], ['DEL-04'])
            self.assertEqual(self.action('run', 'published', binding=self.binding)['decision'], 'PASS')
            (self.base / 'prior/acceptance-v011/pre/CFG-03/native.json').write_text('{}')
            with self.assertRaises(ValueError):
                self.action('report', 'published', binding=self.binding)
        with self.assertRaises(ValueError):
            self.action('report', binding=self.binding)

    def test_old_ci_operation_and_receipt_must_be_original_and_still_qualified(self):
        self.history_fixture()
        with suite.trusted_history(lambda _: self.anchor):
            for delta in (dict(planDigest=TOOL), dict(environment='sha256:'+'1'*64), dict(expiresAt=0),
                          dict(targetDigest=TOOL), dict(receipts={'CFG-03': TOOL}), dict(receipts={'MEM-01': TOOL}),
                          dict(receipts={'R3-BUD-01': TOOL}), dict(receipts={'AUTH-02': TOOL})):
                with self.subTest(delta=delta), patch.dict(self.anchor, delta), self.assertRaises(ValueError):
                    suite.cli(self.select_args, TOOL)
            run = self.anchor['sourceCi']['responses']['actions/runs/41']
            with patch.dict(run, run_attempt=4), self.assertRaisesRegex(ValueError, 'attempt'):
                suite.cli(self.select_args, TOOL)
            artifact = self.anchor['sourceCi']['responses']['actions/artifacts/80']
            with patch.dict(run, updated_at='2026-01-01T13:00:00Z'), \
                    patch.dict(artifact, created_at='2026-01-01T12:30:00Z'), self.assertRaisesRegex(ValueError, 'predates'):
                suite.cli(self.select_args, TOOL)
            legacy = dict(self.previous, dependencies=None)
            with patch.object(RunRecord, 'frozen', return_value=legacy), \
                    patch.dict(self.anchor, planDigest=canonical_sha(legacy)):
                self.assertEqual(suite.cli(self.select_args, TOOL)['selection']['execute'], self.c['pre'])
            wrong = dict(self.previous, releaseAttempt=dict(self.previous['releaseAttempt'], attempt=7))
            with patch.object(RunRecord, 'frozen', return_value=wrong), \
                    patch.dict(self.anchor, planDigest=canonical_sha(wrong)), self.assertRaisesRegex(ValueError, 'attempt'):
                suite.cli(self.select_args, TOOL)
            chain = dict(self.previous, selection=dict(inherited={'CFG-01': {}}))
            with patch.object(RunRecord, 'frozen', return_value=chain), \
                    patch.dict(self.anchor, planDigest=canonical_sha(chain)), self.assertRaisesRegex(ValueError, 'chained'):
                suite.cli(self.select_args, TOOL)
            (self.base / 'prior/source-ci-41/source-artifact.zip').write_bytes(b'substitution')
            with self.assertRaisesRegex(ValueError, 'archive length'):
                suite.cli(self.select_args, TOOL)
        self.fetch.assert_not_called()

    def test_duplicate_operation_cannot_cross_sources(self):
        self.history_fixture()
        shutil.rmtree(self.pre / 'CFG-03')
        with suite.trusted_history(lambda _: self.anchor):
            plan = self.action('plan', binding=self.binding)
            stub = self.verify.side_effect
            def duplicate(case, c, folder):
                result = stub(case, c, folder)
                if case['id'] == 'EXEC-01':
                    result['operation'] = plan['selection']['inherited']['CFG-03']['receipts'][0]
                return result
            self.verify.side_effect = duplicate
            with self.assertRaisesRegex(ValueError, 'Reused operation'):
                self.action('run', binding=self.binding, step=True)

    def test_empty_missing_extra_and_linked_inputs(self):
        with self.assertRaises((OSError, ValueError)):
            self.action('plan')
        self.synthetic_journal()
        path = self.pre / 'AUTH-01/developer.json'
        path.unlink()
        with self.assertRaises(ValueError):
            self.action('plan')
        path.symlink_to('native.json')
        with self.assertRaises(ValueError):
            self.action('plan')
        (self.pre / 'DEL-04').mkdir()
        with self.assertRaises(ValueError):
            self.action('plan')

    def test_phase_split_recovery_and_stale_inputs(self):
        self.synthetic_journal()
        self.assertEqual(self.action('plan')['required'], 113)
        with self.assertRaises(ValueError):
            self.action('plan', 'published')
        self.assertEqual(self.action('run', step=True)['passed'], 1)
        with self.assertRaises(ValueError):
            self.action('resume', tool='sha256:' + 'd' * 64)
        report = self.action('resume')
        self.assertEqual(report['passed'], 113)
        self.assertEqual(report['production']['firstSequence'], 1)
        self.assertEqual(set(report['projectReceipts']), set(suite.registry()['projectMatrix']) | {'isolation'})
        self.assertEqual(set(report['pipelineReceipts']), set(PRODUCT.PIPE.REQUIRED))
        self.assertEqual(len(set(report['pipelineReceipts'].values())), 18)
        self.assertEqual(set(report['subscenarioReceipts']), set(CHILDREN))
        self.assertEqual(len(set(report['subscenarioReceipts'].values())), 8)
        self.assertNotIn('DEL-04', self.action('report')['cases'])
        with self.assertRaises(ValueError):
            suite.dispatch(self.state, 'fixture', 'plan', 'published', TOOL, c=self.c, evidence=self.evidence)
        self.assertEqual(self.action('plan', 'published')['required'], 1)
        result = self.action('run', 'published')
        self.assertEqual(result['cases'], {'DEL-04': 'PASS'})
        self.assertEqual(result['production'], report['production'])
        self.assertEqual(result['subscenarioReceipts'], {})
        self.assertEqual(result['pipelineReceipts'], {})
        self.assertFalse(result['releaseAuthorized'])
        (self.pre / 'AUTH-03/native.json').write_text('changed')
        with self.assertRaises(ValueError):
            self.action('report', 'published')

    def test_pipe_requires_every_observation_and_pins_across_resume(self):
        self.synthetic_journal()
        for key in PRODUCT.PIPE.REQUIRED:
            path = self.pre / 'PIPE-01' / key / 'audit.json'
            data = path.read_bytes()
            path.unlink()
            with self.subTest(missing=key), self.assertRaises((ValueError, OSError)):
                self.action('plan')
            path.write_bytes(data)
            path.chmod(0o600)
        report = self.action('plan')
        self.assertEqual(report['pipelineReceipts'], {})
        (self.pre / 'PIPE-01/EQ-17/native.json').write_text('{}')
        with self.assertRaises(ValueError):
            self.action('resume')

    def test_self_missing_unconfirmed_and_substituted_indexes_are_not_credit(self):
        self.synthetic_journal()
        index = self.pre / 'SELF-01/native.json'
        original = index.read_bytes()
        index.unlink()
        with self.assertRaises(ValueError):
            self.action('plan')
        index.write_bytes(original)
        index.chmod(0o600)
        self.action('plan')
        self.self_read.side_effect = ValueError('Unconfirmed domain')
        result = self.action('run')
        self.assertEqual(result['decision'], 'FAIL')
        self.assertEqual(result['passed'], 88)
        self.assertEqual(result['cases']['SELF-01'], 'FAIL')
        self.assertIsNone(result['production'])
        with self.assertRaises(ValueError):
            self.action('plan', 'published')
        self.fetch.assert_not_called()

    def test_self_rechecked_during_preflight_and_after_last_get(self):
        self.prepare_publication()
        args = self.state, 'fixture', self.c, TOOL, None, self.evidence
        with patch.object(SELF, 'collect', side_effect=ValueError('Revoked')), self.assertRaisesRegex(ValueError, 'Revoked'):
            suite.candidate(*args, True, binding=self.binding)
        self.fetch.assert_not_called()

        def revoked_during_get(*args, **kwargs):
            self.self_read.side_effect = ValueError('Lost first registration')
            return self.anonymous_fetch(*args, **kwargs)
        self.fetch.side_effect = revoked_during_get
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.assertEqual(self.rounds()[-1]['outcome'], 'INVALID')
        self.assertEqual(self.fetch.call_count, 22)

    def test_self_controller_observation_cannot_issue_mutating_requests(self):
        ctx = dict(entry=str(self.base / 'installed/project.py'), directory=str(self.base), protection='f' * 64)
        with patch.object(SELF.subprocess, 'Popen') as launch:
            process = launch.return_value.__enter__.return_value
            process.communicate.return_value = (b'{}', None)
            for action in ('start', 'resume', 'reconcile', 'status', 'evidence'):
                process.returncode = int(action == 'reconcile')
                SELF._read_cli(ctx, action)
                cmd = launch.call_args.args[0]
                self.assertEqual('--read-only' in cmd, action in ('start', 'resume', 'reconcile'))
                self.assertEqual('--step' in cmd, action == 'start')
                self.assertEqual(launch.call_args.kwargs['env'], {'PATH': '/usr/bin:/bin'})
            for action in ('admit', 'register', 'publish', 'revoke'):
                with self.assertRaises(ValueError):
                    SELF._read_cli(ctx, action)
            self.assertEqual(launch.call_count, 5)

    def test_controller_binding_and_readback(self):
        self.synthetic_journal()
        args = self.state, 'fixture', self.c, TOOL, None, self.evidence
        result = suite.candidate(*args, False, binding=self.binding)
        self.assertEqual(result, suite.candidate(*args, True, binding=self.binding))
        with self.assertRaises(ValueError):
            suite.candidate(*args, True, binding=dict(self.binding, siteNonce='b' * 64))
        with self.assertRaises(ValueError):
            self.action('report')
        self.c.update(releaseId=5, assetIds=self.asset_ids, reviewDigest='sha256:' + '9' * 64)
        post = suite.published(*args, False, binding=self.binding)
        self.assertNotEqual(result, post)
        self.assertEqual(post, suite.published(*args, True, binding=self.binding))
        (self.post / 'distribution/SHA256SUMS').write_text('wrong')
        with self.assertRaises(ValueError):
            suite.published(*args, True, binding=self.binding)

    def documentation_fixture(self, key):
        root = self.base / 'docs-source'
        source = patch.object(PRODUCT, 'ROOT', root)
        source.start()
        self.addCleanup(source.stop)
        for pair in PRODUCT.DOC_PAIRS:
            for lang, name in enumerate(pair):
                doc = root / name
                doc.parent.mkdir(parents=True, exist_ok=True)
                links = ['[local](' + doc.name + ')']
                if pair in PRODUCT.DOC_PAIRS[:2]:
                    links.extend(['[releases](' + PRODUCT.RELEASES + ')', '[install](' + PRODUCT.INSTALL[lang] + ')',
                                  '[' + PRODUCT.TARGET_LABEL[lang] + '](' + PRODUCT.TARGET + ')'])
                if pair == PRODUCT.DOC_PAIRS[0]:
                    links.extend('[source](' + url + ')' for url in sorted(PRODUCT.ATTRIBUTION))
                doc.write_text('\n'.join(links))
        rows = self.api_observations(key)
        native, audit = rows['native.json'], rows['audit.json']
        if key == 'DEL-02':
            native['kind'] = audit['kind'] = 'static'
            native['facts'] = dict(english=4, chinese=4, brokenLinks=0, enInventory='1' * 64, zhInventory='1' * 64)
            audit['facts'] = dict(revision=self.c['sourceCommit'], versionRead=suite.VERSION, inconsistencies=0)
        else:
            self.c.update(releaseId=5)
            rows['capture.png'] = self.r3_observations('DASH-02')['capture.png']
            native['facts'] = dict(release=5, tag=self.c['tag'], head=self.c['sourceCommit'], authenticated=False,
                                   memoryProject='demo', firstSession='session-1', nextSession='session-2',
                                   memoryOperation='job', reportDigest='a'*64, evidenceDigest='b'*64,
                                   downloaded=6, installationWasEmpty=True, serviceVersion=suite.VERSION,
                                   pluginVersion=suite.VERSION, service='service', plugin='plugin',
                                   expertOperation='test', client='codex-desktop', englishLinks=13,
                                   chineseLinks=13, brokenLinks=0)
            audit['facts'] = dict(actualService='service', actualPlugin='plugin', readBack='test',
                                  recoveredProject='demo', recoveredOperation='job', recoveredReport='a'*64,
                                  recoveredEvidence='b'*64, memoryService='service', implicitGrants=0,
                                  modelTurn='turn', dailyWrites=0)
        identity, probes = PRODUCT.documentation_links(self.c, key)
        rows['links.json'] = dict(identity, capturedAt=native['capturedAt'], anonymousGET={
            url: dict(http=200, exit=0, bytes=42, sha256='3' * 64, fragmentFound=True if '#' in url else None)
            for url in probes})
        return rows

    def test_candidate_links_require_complete_anonymous_receipts_except_planned_target(self):
        key = 'DEL-02'
        rows = self.documentation_fixture(key)
        report = rows['links.json']
        probes = report['anonymousGET']
        self.assertNotIn(PRODUCT.TARGET, probes)
        self.assertIn(PRODUCT.RELEASES, probes)
        self.assertEqual(self.verify_api(key, rows)['caseId'], key)
        post = probes['https://x.com/poteto/status/2107510472601985336']
        for obj, change in ((post, dict(exit=28)), (post, dict(http=404)), (post, dict(bytes=0)),
                            (report, dict(authenticated=True)), (report, dict(sourceCommit='9' * 40)),
                            (report, dict(anonymousGET={})), (probes[PRODUCT.INSTALL[1]], dict(fragmentFound=False)),
                            (report['documents']['README.md'], dict(sha256='0' * 64))):
            with self.subTest(change=change), patch.dict(obj, change), self.assertRaises(ValueError):
                self.verify_api(key, rows)
        readme = PRODUCT.ROOT / 'README_CN.md'
        original = readme.read_text()
        for before, after in ((PRODUCT.TARGET, PRODUCT.TARGET + '.1'), (PRODUCT.TARGET_LABEL[1], 'download'),
                              (PRODUCT.TARGET, PRODUCT.TARGET.replace('runtime', 'other')),
                              (PRODUCT.INSTALL[1], PRODUCT.INSTALL[0]), ('[local](README_CN.md)', '[bad](absent)'),
                              ('[source](https://x.com/poteto/status/2107510472601985336)', '')):
            readme.write_text(original.replace(before, after))
            with self.subTest(before=before), self.assertRaises(ValueError):
                PRODUCT.documentation_links(self.c, key)
        self.fetch.assert_not_called()

    def test_post_links_require_live_exact_page_and_both_tagged_languages(self):
        key = 'DEL-04'
        rows = self.documentation_fixture(key)
        probes = rows['links.json']['anonymousGET']
        self.assertIn(PRODUCT.TARGET, probes)
        pages = {('github.com', '/yeliang-wang/evopilot-runtime/releases/tag/v0.11.0'): (200, None, b'page')}
        for pair in PRODUCT.DOC_PAIRS:
            for name in pair:
                pages['raw.githubusercontent.com', '/yeliang-wang/evopilot-runtime/v0.11.0/' + name] = (
                    200, None, (PRODUCT.ROOT / name).read_bytes())
        self.fetch.side_effect = lambda host, path: pages[host, path]
        self.assertEqual(self.verify_api(key, rows)['caseId'], key)
        self.assertEqual(len(self.fetch.call_args_list), 9)
        with patch.dict(probes[PRODUCT.TARGET], http=404), self.assertRaises(ValueError):
            self.verify_api(key, rows)
        with patch.dict(rows['native.json']['facts'], englishLinks=1), self.assertRaises(ValueError):
            self.verify_api(key, rows)
        for address in pages:
            wrong = (302, PRODUCT.RELEASES, b'other') if address[0] == 'github.com' else (200, None, b'stale')
            with self.subTest(address=address), patch.dict(pages, {address: wrong}), self.assertRaises(ValueError):
                self.verify_api(key, rows)
        self.fetch.side_effect = TimeoutError()
        with self.assertRaises(ValueError):
            self.verify_api(key, rows)

    def test_public_observer_requires_the_exact_release_and_downloads(self):
        result = suite.public_readback(self.public)
        self.assertEqual(result['releaseId'], 5)
        self.assertEqual(len(result['assets']), 6)
        self.assertEqual(len([x for x in self.fetch.call_args_list if x.args[0] == 'github.com']), 6)
        for target, change in ((self.repo, {'private': True}), (self.repo, {'id': 17}),
                               (self.ref['object'], {'sha': 'd' * 40}), (self.commit, {'sha': 'f' * 40}),
                               (self.release, {'draft': True}), (self.release, {'id': 19}),
                               (self.release, {'tag_name': 'v0.10.0'}), (self.release, {'assets': self.assets[:-1]}),
                               (self.assets[0], {'id': 123}), (self.assets[0], {'size': 1}),
                               (self.assets[0], {'browser_download_url': 'https://example.invalid/asset'}),
                               (self.downloads, {next(iter(self.downloads)): b'substitute'})):
            with self.subTest(change=change), patch.dict(target, change), self.assertRaises(ValueError):
                suite.public_readback(self.public)
        with self.assertRaises(ValueError):
            suite.public_readback(dict(self.c, releaseId=5))
        self.fetch.side_effect = lambda *a, **k: (404, None, b'')
        with self.assertRaisesRegex(ValueError, '404'):
            suite.public_readback(self.public)

    def prepare_publication(self):
        self.synthetic_journal()
        suite.candidate(self.state, 'fixture', self.c, TOOL, None, self.evidence, False, binding=self.binding)
        self.public['reviewDigest'] = 'sha256:' + '9' * 64
        self.post_run = self.state / 'post/runs/fixture'

    def published(self, readonly=False):
        return suite.published(self.state, 'fixture', self.public, TOOL, None, self.evidence, readonly,
                               binding=self.binding)

    def rounds(self):
        return [read_json(item)['payload'] for item in sorted((self.post_run / 'evidence').glob('*-get-*.json'))]

    def test_get_transport_classifies_only_known_anonymous_failures(self):
        get = PRODUCT.AnonymousGET._fetch
        address = ('api.github.com', '/repos/' + PRODUCT.DOC_REPO)
        for request in (dict(method='POST'), dict(method='PATCH'), dict(method='DELETE'), dict(data=b'data'),
                        dict(headers={'Authorization': 'secret'}), dict(headers={'Proxy-Authorization': 'secret'})):
            with self.subTest(request=request), self.assertRaises(ValueError):
                get(*address, **request)
        with self.assertRaises(ValueError):
            get('example.invalid', '/')
        self.fetch.assert_not_called()
        for error in (TimeoutError(), socket.timeout(), ConnectionResetError(), BrokenPipeError(),
                      ConnectionAbortedError(), RemoteDisconnected()):
            self.fetch.side_effect = error
            with self.subTest(error=error), self.assertRaises(PRODUCT.TransientGET):
                suite.public_readback(self.public)
        for status in (502, 503, 504):
            self.fetch.side_effect = lambda *a, **kw: (status, None, b'')
            with self.subTest(status=status), self.assertRaisesRegex(PRODUCT.TransientGET, 'HTTP_%d' % status):
                suite.public_readback(self.public)
        for error in (ssl.SSLCertVerificationError(), ConnectionRefusedError(), IncompleteRead(b''), OSError()):
            self.fetch.side_effect = error
            with self.subTest(error=error), self.assertRaises(ValueError) as caught:
                suite.public_readback(self.public)
            self.assertNotIsInstance(caught.exception, PRODUCT.TransientGET)
        for status in (201, 301, 401, 403, 404, 408, 429, 500, 501):
            self.fetch.side_effect = lambda *a, **kw: (status, None, b'')
            with self.subTest(status=status), self.assertRaises(ValueError) as caught:
                suite.public_readback(self.public)
            self.assertNotIsInstance(caught.exception, PRODUCT.TransientGET)

    def test_del04_restarts_the_entire_observation_and_seals_each_round(self):
        self.prepare_publication()
        def late_timeout(host, path, **kwargs):
            if path.endswith(PRODUCT.DOC_PAIRS[-1][-1]):
                raise TimeoutError('never persist network details')
            return self.anonymous_fetch(host, path, **kwargs)

        self.fetch.side_effect = late_timeout
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.assertEqual(self.fetch.call_count, 19)
        self.fetch.reset_mock()
        self.fetch.side_effect = self.anonymous_fetch
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published(readonly=True)
        self.fetch.assert_not_called()
        first, = self.rounds()
        self.assertEqual(first['outcome'], 'TIMEOUT')
        self.assertNotIn('network details', str(first))
        with patch.object(suite.Verifier, 'start', side_effect=AssertionError('redispatch')):
            report = self.published()
        self.assertEqual(self.fetch.call_count, 22)
        self.assertEqual(self.fetch.call_args_list[0].args, ('api.github.com', '/repos/' + PRODUCT.DOC_REPO))
        self.assertEqual(sum(c.args[1] in self.downloads for c in self.fetch.call_args_list), 6)
        self.assertEqual(sum(c.args[0] == 'raw.githubusercontent.com' for c in self.fetch.call_args_list), 8)
        original, second = self.rounds()
        self.assertEqual(original, first)
        self.assertEqual(second['outcome'], 'PASS')
        self.assertEqual(second['intent']['previous'], canonical_sha(first))
        self.assertEqual(first['intent']['operationId'], second['intent']['operationId'])
        self.fetch.reset_mock()
        self.assertEqual(self.published(readonly=True), report)
        self.assertEqual(self.fetch.call_count, 22)
        self.assertEqual(self.rounds(), [first, second])
        with patch.dict(self.assets[0], id=999), self.assertRaises(ValueError):
            self.published(readonly=True)

    def test_del04_interruption_resumes_once_under_an_exclusive_lock(self):
        self.prepare_publication()
        self.fetch.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.published()
        self.assertEqual(self.rounds(), [])
        entered, proceed = Event(), Event()
        def hold(*args, **kwargs):
            entered.set()
            self.assertTrue(proceed.wait(20))
            return self.anonymous_fetch(*args, **kwargs)
        self.fetch.side_effect = hold
        with ThreadPoolExecutor(1) as pool:
            winner = pool.submit(self.published)
            try:
                self.assertTrue(entered.wait(20))
                with self.assertRaisesRegex(RuntimeError, 'already locked'):
                    self.published()
            finally:
                proceed.set()
            self.assertTrue(winner.result(timeout=20))
        self.assertEqual(self.fetch.call_count, 23)
        self.assertEqual([row['outcome'] for row in self.rounds()], ['INTERRUPTED', 'PASS'])

    def test_del04_three_round_limit_survives_process_restart(self):
        self.prepare_publication()
        self.fetch.side_effect = ConnectionResetError()
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        child = get_context('spawn').Process(target=restart_unavailable,
                                            args=(self.state, self.public, self.evidence, self.binding))
        child.start()
        child.join(30)
        if child.is_alive():
            child.terminate()
            child.join()
            self.fail('Restart did not finish')
        self.assertEqual(child.exitcode, 0)
        self.fetch.side_effect = lambda *a, **kw: (503, None, b'')
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.fetch.reset_mock()
        self.fetch.side_effect = self.anonymous_fetch
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.fetch.assert_not_called()
        self.assertEqual([row['outcome'] for row in self.rounds()], ['DISCONNECTED', 'HTTP_504', 'HTTP_503'])

    def test_del04_identity_drift_and_permanent_errors_never_recover(self):
        self.prepare_publication()
        self.fetch.side_effect = lambda *a, **kw: (502, None, b'')
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.fetch.reset_mock()
        self.fetch.side_effect = self.anonymous_fetch
        for subject, change in ((self.binding, dict(siteNonce='2' * 64)), (self.public, dict(attempt=7)),
                                (self.public, dict(reviewDigest='sha256:' + '7' * 64)),
                                (self.public, dict(releaseId=7)), (self.asset_ids, {'SHA256SUMS': 92})):
            with self.subTest(change=change), patch.dict(subject, change), self.assertRaises((ValueError, RuntimeError)):
                self.published()
        audit = self.post / 'DEL-04/audit.json'
        original = audit.read_bytes()
        audit.write_text('{}')
        with self.assertRaises((ValueError, RuntimeError)):
            self.published()
        audit.write_bytes(original)
        self.fetch.assert_not_called()
        with patch.dict(self.downloads, {next(iter(self.downloads)): b'drift'}), self.assertRaises(ValueError):
            self.published()
        self.fetch.reset_mock()
        with self.assertRaises(ValueError):
            self.published()
        self.fetch.assert_not_called()
        self.assertEqual([row['outcome'] for row in self.rounds()], ['HTTP_502', 'INVALID'])

    def test_del04_does_not_recover_bare_intent_or_an_old_ledger(self):
        self.prepare_publication()
        with patch.object(suite.Verifier, 'start', side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.published()
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        plan = read_json(self.post_run / 'plan.json')
        plan['payload']['schema'] = 'runtime-v011-e2e/v1'
        plan['digest'] = canonical_sha(plan['payload'])
        write(self.post_run / 'plan.json', plan)
        with self.assertRaisesRegex(RuntimeError, 'different frozen plan'):
            self.published()
        self.assertEqual(read_json(self.post_run / 'plan.json'), plan)
        self.fetch.assert_not_called()

    def test_del04_authentication_failure_is_terminal(self):
        self.prepare_publication()
        self.fetch.side_effect = lambda *a, **kw: (401, None, b'')
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.fetch.assert_called_once()
        self.fetch.reset_mock()
        self.fetch.side_effect = self.anonymous_fetch
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.fetch.assert_not_called()
        self.assertEqual([row['outcome'] for row in self.rounds()], ['INVALID'])

    def test_del04_rejects_rehashed_non_get_marker(self):
        self.prepare_publication()
        self.fetch.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.published()
        self.fetch.reset_mock()
        self.fetch.side_effect = self.anonymous_fetch
        marker, = (self.post_run / 'intents').glob('*-get-*.json')
        row = read_json(marker)
        row['payload']['method'] = 'POST'
        row['digest'] = canonical_sha(row['payload'])
        write(marker, row)
        with self.assertRaisesRegex(ValueError, 'Invalid DEL-04 round'):
            self.published()
        self.fetch.assert_not_called()

    def test_del04_missing_cleanup_remains_blocked(self):
        self.prepare_publication()
        audit = self.post / 'DEL-04/audit.json'
        row = read_json(audit)
        del row['cleanup']
        write(audit, row)
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.assertEqual(self.rounds(), [])
        self.fetch.assert_not_called()

    def test_del04_does_not_retry_with_unresolved_writes(self):
        self.prepare_publication()
        self.fetch.side_effect = RemoteDisconnected()
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.fetch.reset_mock()
        self.fetch.side_effect = self.anonymous_fetch
        with suite.RunStore(self.state / 'post', create=False).lock('fixture', create=False) as record:
            record.write_intent('foreign', dict(method='POST'))
        with self.assertRaisesRegex(ValueError, 'Incomplete published'):
            self.published()
        self.fetch.assert_not_called()
        self.assertEqual(len(self.rounds()), 1)

    def test_local_candidate_copy_alone_cannot_complete_del04(self):
        self.synthetic_journal()
        self.action('plan')
        self.assertEqual(self.action('run')['decision'], 'PASS')
        self.fetch.assert_not_called()
        self.action('plan', 'published')
        self.fetch.side_effect = lambda *a, **k: (404, None, b'')
        result = self.action('run', 'published')
        self.assertEqual(result['cases'], {'DEL-04': 'FAIL'})
        self.assertEqual(result['passed'], 0)

    def test_site_recovers_original_nonce_and_saved_evidence_before_ledger(self):
        # Real outer SQLite intent, runner, locked plan, immutable proof and ledger.
        # Only native observations are synthetic. An incomplete preflight may not advance them.
        self.synthetic_journal()
        plan = dict(contract=self.c, toolDigest=TOOL, evidence=str(self.evidence),
                    version=suite.VERSION, repository=self.c['repository'])
        with closing(v011.ReleaseState(self.state)) as journal:
            journal.begin('fixture', plan)
            args = rs, journal, 'fixture', self.state, plan
            with patch.object(RunRecord, 'save_state', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    v011._site(*args, readonly=False)
            intent = journal.intent('fixture', 'S3')
            self.assertIsNone(journal.receipt('fixture', 'S3'))
        with closing(v011.ReleaseState(self.state)) as journal:
            args = rs, journal, 'fixture', self.state, plan
            with patch.object(RunRecord, 'save_state', side_effect=AssertionError('preflight wrote ledger')):
                with self.assertRaisesRegex(ValueError, 'Incomplete'):
                    v011._site(*args, readonly=True)
            original = suite.Verifier.start
            started = []

            def monitor(verifier, case, operation_id):
                started.append(case['id'])
                return original(verifier, case, operation_id)

            # This isolated failure-recovery test has no running production service.
            proof = canonical_sha({name: hashlib.sha256(data).hexdigest() for name, data in
                                   synthetic_self(self.c, TOOL, self.evidence).items()})
            with patch.object(suite.Verifier, 'start', monitor), patch.object(v011, '_live_self', return_value=proof) as live:
                report = v011._site(*args, readonly=False)
                self.assertEqual(report, v011._site(*args, readonly=False))
                self.assertEqual(report, v011._site(*args, readonly=True))
                self.assertEqual(live.call_count, 3)
                self.assertEqual(report['site']['productionDigest'], proof)
                live.return_value = 'sha256:' + '9' * 64
                with self.assertRaisesRegex(ValueError, 'stale S3'):
                    v011._site(*args, readonly=True)
            self.assertEqual(started, self.c['pre'][1:])
            self.assertEqual(journal.intent('fixture', 'S3'), intent)
            self.assertEqual(report['site']['attempt'], canonical_sha(intent['binding']))

    def test_controller_never_reissues_an_unconfirmed_intent(self):
        self.synthetic_journal()
        args = self.state, 'fixture', self.c, TOOL, None, self.evidence
        with patch.object(suite.Verifier, 'start', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                suite.candidate(*args, False, binding=self.binding)
        with patch.object(suite.Verifier, 'start', side_effect=AssertionError('duplicate launch')):
            for readonly in (True, False):
                with self.assertRaisesRegex(ValueError, 'Incomplete'):
                    suite.candidate(*args, readonly, binding=self.binding)
        self.assertEqual(self.action('status', binding=self.binding)['decision'], 'BLOCKED')

    def test_capture_requires_a_decodable_complete_png(self):
        def chunk(kind, value):
            return (struct.pack('>I', len(value)) + kind + value
                    + struct.pack('>I', zlib.crc32(kind + value)))

        def header(width=1, height=1):
            return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))

        path = self.base / 'capture.png'
        end = chunk(b'IEND', b'')
        deflate = zlib.compress(b'\x00\x10\x20\x30\xff')
        valid = header() + chunk(b'IDAT', deflate[:3]) + chunk(b'IDAT', deflate[3:]) + end
        path.write_bytes(valid)
        PRODUCT.check_capture(path)
        fake = header()[:24] + end
        self.assertEqual(len(fake), 36)
        bad_crc = bytearray(valid)
        bad_crc[-13] ^= 1
        for bad in (fake, bad_crc, valid + b'after', valid[:-1], header() + end,
                    header() + chunk(b'IDAT', deflate[:-2]) + end,
                    header() + chunk(b'IDAT', b'bad stream') + end,
                    header() + chunk(b'IDAT', deflate + deflate) + end,
                    header() + chunk(b'IDAT', zlib.compress(b'\x05abcd')) + end,
                    header() + chunk(b'IDAT', zlib.compress(b'x' * 1000)) + end,
                    header(16384, 16384) + chunk(b'IDAT', deflate) + end):
            path.write_bytes(bad)
            with self.subTest(size=len(bad)), self.assertRaises(ValueError):
                PRODUCT.check_capture(path)

    def test_interruption_does_not_redispatch(self):
        self.synthetic_journal()
        self.action('plan')
        self.verify.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.action('run')
        self.assertEqual(self.action('status')['decision'], 'BLOCKED')
        self.assertEqual(self.action('resume')['decision'], 'BLOCKED')
        self.assertEqual(self.verify.call_count, 1)

    def test_crash_after_receipt_before_ledger(self):
        self.synthetic_journal()
        self.action('plan')
        with patch.object(RunRecord, 'save_state', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.action('run')
        with patch.object(suite.Verifier, 'start', side_effect=AssertionError('re-executed')):
            recovered = self.action('resume', step=True)
        self.assertEqual(recovered['passed'], 1)
        self.assertEqual(recovered['decision'], 'INCOMPLETE')

    def test_invalid_proof_stops_following_cases(self):
        self.synthetic_journal()
        self.action('plan')
        self.verify.side_effect = ValueError('invalid proof')
        result = self.action('run')
        self.assertEqual(result['decision'], 'FAIL')
        self.assertEqual(result['passed'], 0)
        self.assertEqual(self.verify.call_count, 1)
        with self.assertRaises(ValueError):
            self.action('resume')


class ProductionReaderTest(unittest.TestCase):
    """Destructive negatives stay entirely inside a temporary engineering domain."""

    def setUp(self):
        import project_store
        import project_protocol as wire
        import project
        fixture = runpy.run_path(str(ROOT / 'test/ci/release-sandbox-v011.test.py'))['CandidateTest']()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.c, self.evidence = fixture.c, fixture.evidence
        self.base = base = fixture.root / 'synthetic-owner'
        self.home = home = base / 'registry'
        self.root = root = fixture.root / 'adapter-project'
        self.registry = home / 'registry.sqlite3'
        self.approval = base / 'approvals/admission-one.json'
        self.transcript = base / 'observations/admission-one.json'
        directory = home / 'bindings/admission-one'
        self.journal = directory / SELF.PROJECT / 'journal.sqlite3'
        self.args = self.c, TOOL, self.evidence
        for folder in (base, home, home / 'bindings', directory, root, base / 'approvals',
                       base / 'observations', base / 'candidates', base / 'decisions', base / 'rollback'):
            folder.mkdir(mode=0o700)
        for obj, name in ((SELF, '_base'), (project_store, 'production_base'), (project, 'production_base')):
            local = patch.object(obj, name, return_value=base, create=True)
            local.start()
            self.addCleanup(local.stop)
        for key in ('project', 'project_store', 'project_protocol'):
            name = SELF.CONTROLLER + key + '.py'
            fixture.tree[name] = (ROOT / name).read_bytes()
        fixture.repin(fixture.assets(), fixture.names)
        self.service = service = base / 'candidates' / self.c['artifactSha256']
        for folder in (service, service / 'package', service / 'data'):
            folder.mkdir(mode=0o700)
        for name, data in fixture.tree.items():
            path = service / 'package' / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
            path.chmod(0o644)
        shutil.copyfile(fixture.run / 'distribution' / SELF.MANIFEST, service / SELF.MANIFEST)
        (service / SELF.MANIFEST).chmod(0o600)
        identity = dict(serviceId='12345678-1234-4000-8123-123456789012', workspaceId='synthetic', version='0.11.0')
        write(service / 'connection.json', dict(identity, schema='runtime-host-connection/v1', projectId=SELF.PROJECT,
                                               principalId='operator', origin='http://127.0.0.1:12345',
                                               tokenRef=str(service / 'client.json')))
        token = os.urandom(32).hex()
        write(service / 'client.json', dict(schema='runtime-client-credential/v1', workspaceId=identity['workspaceId'],
              projectId=SELF.PROJECT, principalId='operator', token=token))
        write(service / 'data/auth.json', dict(schema='runtime-auth/v1', workspaceId=identity['workspaceId'],
              principals=[dict(id='operator', revision=1, projects=[SELF.PROJECT], permissions=['read'],
                               expiresAt='2099-01-01T00:00:00Z', tokenDigest=hashlib.sha256(token.encode()).hexdigest())]))
        self.service_db = service / 'data/service.sqlite'
        self.service_db.touch(mode=0o600)
        with closing(sqlite3.connect(self.service_db)) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE service_meta(singleton INTEGER PRIMARY KEY, workspace_id TEXT, service_id TEXT)')
            db.execute('INSERT INTO service_meta VALUES(1,?,?)', (identity['workspaceId'], identity['serviceId']))
        write(service / 'service.stdout.log', dict(identity, ready=True, url='http://127.0.0.1:12345'))
        anchor = dict(schema='runtime-production-anchor/v1', serviceId=identity['serviceId'], registryId='2' * 64,
                      ownerUid=os.getuid(), home=str(home), device=home.stat().st_dev, inode=home.stat().st_ino)
        write(base / 'anchor.json', anchor)
        adapter = runpy.run_path(str(ROOT / SELF.ADAPTER))
        shutil.copyfile(ROOT / SELF.ADAPTER, root / 'adapter.py')
        for name in adapter['project_inputs']():
            path = root / 'source' / name
            path.parent.mkdir(exist_ok=True, parents=True)
            if name == 'candidate.json':
                write(path, {k: self.c[k] for k in ('version', 'repository', 'repositoryId', 'sourceCommit',
                                                    'runId', 'attempt', 'artifactId', 'artifactSha256', 'files')})
            else:
                shutil.copyfile((fixture.run if name.startswith('distribution/') else ROOT) / name, path)
        wire.init(root, SELF.PROJECT, self.c['sourceCommit'], adapter['project_inputs'](), 'init')
        cfg = wire.verify_config(root, SELF.PROJECT, self.c['sourceCommit'])
        subject = dict(requestId='admission-one', projectId=SELF.PROJECT, sourceCommit=self.c['sourceCommit'],
                       candidateDigest=wire.digest(self.c), serviceId=identity['serviceId'])
        self.decision = base / 'decisions/admission-one.json'
        self.rollback = base / 'rollback/admission-one.json'
        write(self.decision, dict(subject, synthetic='decision'))
        write(self.rollback, dict(subject, synthetic='rollback'))
        approval = dict(subject, schema='runtime-production-admission/v1',
                        repository=self.c['repository'], repositoryId=self.c['repositoryId'],
                        anchorDigest=wire.digest(anchor), root=str(root), toolDigest=TOOL[7:],
                        controllerDigest=project.identity(), configDigest=wire.digest(cfg),
                        validUntil=int(time.time()) + 900, decisionDigest=sha256(self.decision)[7:],
                        rollbackDigest=sha256(self.rollback)[7:], previous=None)
        write(self.approval, approval)

        def execute(folder, req, **kwargs):
            stamp = time.time_ns() // 1000000
            response = adapter['handle'](req, folder)
            return dict(request=req, response=wire.check_response(req, response), adapterPid=os.getpid(),
                        startMs=stamp, endMs=time.time_ns() // 1000000)

        frozen = dict(config=cfg, root=str(root), controller=project.identity(), validUntil=approval['validUntil'],
                      admission=approval, capabilities=SELF.ACTIONS,
                      describe=execute(root, wire.request(cfg, 'registration', 'describe', {})),
                      validate=execute(root, wire.request(cfg, 'registration', 'validate', project.INTENT)))
        with closing(project_store.Ledger(directory, SELF.PROJECT, True)) as journal:
            journal.register(frozen)
            binding = journal.binding()
        self.journal.chmod(0o600)
        pin = wire.digest(binding)
        write(base / 'first.json', dict(schema='runtime-production-first/v1', sequence=1, requestId='admission-one',
                                        anchorDigest=wire.digest(anchor), approvalDigest=wire.digest(approval),
                                        bindingDigest=pin))
        with closing(sqlite3.connect(self.registry)) as db, db:
            db.executescript('''
                CREATE TABLE anchor(id INTEGER PRIMARY KEY CHECK(id=1), data BLOB NOT NULL);
                CREATE TABLE intents(requestId TEXT PRIMARY KEY, approval BLOB NOT NULL, frozen BLOB NOT NULL);
                CREATE TABLE successes(sequence INTEGER PRIMARY KEY, requestId TEXT UNIQUE NOT NULL,
                                       bindingDigest TEXT NOT NULL);
            ''')
            db.execute('INSERT INTO anchor VALUES (1,?)', (wire.canonical(anchor),))
            db.execute('INSERT INTO intents VALUES (?,?,?)', ('admission-one', wire.canonical(approval),
                                                              wire.canonical(frozen)))
            db.execute('INSERT INTO successes VALUES (1,?,?)', ('admission-one', pin))
        self.registry.chmod(0o600)
        args = dict(run=SELF.RUN, project=SELF.PROJECT, entry='project', grant=directory / (SELF.PROJECT + '.grant'),
                    protection_digest=wire.protection(binding), read_only=False)
        replies = {}
        with patch.object(project, 'invoke', side_effect=execute):
            for action in ('start', 'resume'):
                request = SimpleNamespace(**args, action=action, request_id='self-' + action, step=action == 'start')
                replies[action] = dict(project.requested(directory, request), releaseAuthorized=False)
        self.assertEqual(replies['resume']['state'], 'PASS')
        for path in (root / 'work' / SELF.RUN).rglob('*.json'):
            path.chmod(0o600)
        with closing(project_store.Ledger(directory, SELF.PROJECT, False, reader=True)) as journal:
            state = journal.read(SELF.RUN)
            responses = dict(project_store.summary(state), releaseAuthorized=False)
            replies['status'] = responses
            replies['evidence'] = wire.digest(dict(responses, events=journal.events(SELF.RUN), registration=binding))
        replies['reconcile'] = dict(state='BLOCKED', reason='NO_PENDING_OPERATION', releaseAuthorized=False)
        entry = dict(projectId=SELF.PROJECT, readers=[dict(principalId='operator', revision=1)],
                     ledgerPath=str(self.journal), ledgerId=binding['ledgerId'], bindingDigest=pin,
                     dev=str(self.journal.stat().st_dev), ino=str(self.journal.stat().st_ino),
                     expiresAt='2099-01-01T00:00:00Z')
        write(service / 'data/project-monitor.json', dict(schema='runtime-project-monitor-registry/v1',
              workspaceId=identity['workspaceId'], projects=[entry]))
        monitor = dict(stale=False, runs=[dict(runId=SELF.RUN, **state['monitor'])])
        pids = iter(range(100, 107))
        def original(action):
            return dict(pid=next(pids), response=replies[action])
        with patch.object(SELF, '_read_cli', side_effect=lambda ctx, action: original(action)):
            proof = SELF.observe(*self.args, original('start'), original('resume'), monitor)
        write(self.transcript, proof)

    def test_independent_readback_is_read_only_and_rejects_false_restarts(self):
        files = (self.journal, self.registry, self.transcript)
        before = [sha256(p) for p in files]
        folder = self.evidence / 'acceptance-v011/pre/SELF-01'
        folder.mkdir(parents=True, mode=0o700)
        with patch.object(SELF, '_read_cli', side_effect=AssertionError('No CLI on recheck')):
            for name, data in SELF.collect(*self.args).items():
                (folder / name).write_bytes(data)
                (folder / name).chmod(0o600)
            observed = PRODUCT.verify_local(CASES['SELF-01'], self.c, folder, tool=TOOL)
            self.assertEqual(observed['production']['firstSequence'], 1)
            self.assertEqual(before, [sha256(p) for p in files])
            with self.assertRaises(ValueError):
                PRODUCT.verify_local(CASES['SELF-01'], self.c, folder, tool='sha256:' + '0' * 64)
        proof = read_json(self.transcript)
        calls = proof['calls']
        for item, change in ((calls['replayStart'], dict(pid=calls['start']['pid'])),
                             (calls['replayResume']['response'], dict(receiptId='foreign')),
                             (calls['reconcile']['response'], dict(reason='RECONCILE_REQUIRED')),
                             (proof['monitor'], dict(stale=True)), (proof['monitor']['runs'][0], dict(reused=1)),
                             (proof, dict(token='forbidden')), (proof, dict(capturedMs=1))):
            with self.subTest(change=change), patch.dict(item, change), self.assertRaises(ValueError):
                write(self.transcript, proof)
                SELF.collect(*self.args)

    def test_domain_revocation_pending_and_orphaned_records_always_block(self):
        for path, sql in (
            (self.registry, 'UPDATE successes SET sequence=2'),
            (self.registry, "INSERT INTO intents SELECT 'pending',approval,frozen FROM intents"),
            (self.journal, 'UPDATE registration SET revoked=1'),
            (self.journal, 'DELETE FROM events WHERE seq=4'),
            (self.journal, 'UPDATE client_requests SET response=NULL'),
            (self.journal, 'DELETE FROM monitor'),
        ):
            original = path.read_bytes()
            with self.subTest(sql=sql):
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(sql)
                with self.assertRaises(ValueError):
                    SELF.collect(*self.args)
                path.write_bytes(original)
        with patch.object(SELF.time, 'time', return_value=read_json(self.approval)['validUntil']):
            with self.assertRaises(ValueError):
                SELF.collect(*self.args)
        with patch.object(SELF, '_base', return_value=self.root), self.assertRaises((ValueError, OSError)):
            SELF.collect(*self.args)

    def test_rotation_cannot_reassign_an_old_transcript_to_a_new_grant(self):
        grant = self.journal.parents[1] / (SELF.PROJECT + '.grant')
        grant.write_bytes(b'g' * 32)
        pin = sha256(grant)[7:]
        with closing(sqlite3.connect(self.journal)) as db, db:
            binding, = db.execute('SELECT binding FROM registration').fetchone()
            owner = SELF.digest([SELF.PROJECT, json.loads(binding)['ledgerId'], os.getuid(), pin])
            db.execute('UPDATE registration SET grantHash=?', (pin,))
            db.execute('UPDATE client_requests SET owner=?', (owner,))
        with self.assertRaisesRegex(ValueError, 'readback evidence'):
            SELF.collect(*self.args)

    def test_authority_files_are_pinned_to_original_bytes_and_subject(self):
        approval = read_json(self.approval)
        for path, field in ((self.decision, 'decisionDigest'), (self.rollback, 'rollbackDigest')):
            raw = path.read_bytes()
            with self.subTest(field=field):
                path.write_bytes(raw + b'\n')
                with self.assertRaisesRegex(ValueError, 'Changed admission authority'):
                    SELF.collect(*self.args)
                write(path, dict(json.loads(raw), requestId='foreign'))
                with self.assertRaisesRegex(ValueError, 'authority subject'):
                    SELF._authority(self.base, dict(approval, **{field: sha256(path)[7:]}))
                path.unlink()
                with self.assertRaises(OSError):
                    SELF.collect(*self.args)
                path.write_bytes(raw)
                path.chmod(0o600)

    def test_client_binding_is_current_private_and_never_exported(self):
        path = self.service / 'client.json'
        client = read_json(path)
        for data in (self.transcript.read_bytes(), *SELF.collect(*self.args).values()):
            self.assertNotIn(client['token'].encode(), data)
        for change in (dict(token='a' * 64), dict(principalId='foreign'), dict(projectId='other'),
                       dict(workspaceId='other'), dict(unexpected=True)):
            write(path, dict(client, **change))
            with self.subTest(field=list(change)), self.assertRaisesRegex(ValueError, 'client authority'):
                SELF.collect(*self.args)
        write(path, client)
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'client authority'):
            SELF.collect(*self.args)

    def test_read_service_id_in_live_wal_and_never_create_sidecars(self):
        folder = self.service_db.parent
        # macOS can retain an empty WAL on close. Exercise the checkpointed
        # database and the live WAL profile explicitly.
        checkpoint = self.base / 'synthetic-checkpoint'
        checkpoint.mkdir(mode=0o700)
        shutil.copyfile(self.service_db, checkpoint / 'service.sqlite')
        (checkpoint / 'service.sqlite').chmod(0o600)
        SELF._service_identity(checkpoint, read_json(self.service / 'connection.json'))
        self.assertEqual(set(checkpoint.iterdir()), {checkpoint / 'service.sqlite'})
        with closing(sqlite3.connect(self.service_db)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute('SELECT * FROM service_meta').fetchall()
            opened = set(folder.iterdir())
            self.assertTrue({folder / 'service.sqlite-wal', folder / 'service.sqlite-shm'} <= opened)
            SELF.collect(*self.args)
            self.assertEqual(opened, set(folder.iterdir()))
            db.execute("UPDATE service_meta SET service_id='foreign'")
            db.commit()
            with self.assertRaisesRegex(ValueError, 'service identity drift'):
                SELF.collect(*self.args)
            self.assertEqual(opened, set(folder.iterdir()))

    def test_service_change_only_on_explicit_rebind_preserves_original_anchor(self):
        anchor = read_json(self.base / 'anchor.json')
        service_id = 'abcd1234-1234-4000-8123-123456789012'
        candidate = dict(self.c, artifactId=9001)
        approval = dict(read_json(self.approval), requestId='second', previous='admission-one',
                        root=str(self.root.parent / 'replacement'), candidateDigest=SELF.digest(candidate),
                        serviceId=service_id)
        subject = {k: approval[k] for k in ('requestId', 'projectId', 'sourceCommit', 'candidateDigest', 'serviceId')}
        for name, field in (('decisions', 'decisionDigest'), ('rollback', 'rollbackDigest')):
            path = self.base / name / 'second.json'
            write(path, dict(subject, synthetic=name))
            approval[field] = sha256(path)[7:]
        second = self.base / 'approvals/second.json'
        write(second, approval)
        (self.home / 'bindings/second').mkdir(mode=0o700)
        with closing(sqlite3.connect(self.registry)) as db, db:
            raw, = db.execute('SELECT frozen FROM intents').fetchone()
            frozen = dict(json.loads(raw), root=approval['root'], admission=approval)
            db.execute('INSERT INTO intents VALUES(?,?,?)', ('second', SELF.canonical(approval),
                                                            SELF.canonical(frozen)))
            db.execute("INSERT INTO successes VALUES(2,'second',?)", ('6' * 64,))
        original, first, successor, *_ = SELF._history(self.base, self.home, candidate, TOOL)
        self.assertEqual(original, anchor)
        self.assertEqual(first['requestId'], 'admission-one')
        self.assertEqual(successor['serviceId'], service_id)
        with self.assertRaisesRegex(ValueError, 'unrelated production approval'):
            SELF.collect(*self.args)
        approval['previous'] = None
        write(second, approval)
        with closing(sqlite3.connect(self.registry)) as db, db:
            db.execute("UPDATE intents SET approval=? WHERE requestId='second'", (SELF.canonical(approval),))
        with self.assertRaisesRegex(ValueError, 'Wrong first project or rebind'):
            SELF._history(self.base, self.home, candidate, TOOL)

    def test_monitor_reader_must_still_hold_read_authority(self):
        path = self.service / 'data/auth.json'
        auth = read_json(path)
        for change in (dict(permissions=[]), dict(projects=['foreign']), dict(revision=2),
                       dict(expiresAt='2000-01-01T00:00:00Z')):
            with self.subTest(change=change), patch.dict(auth['principals'][0], change), self.assertRaises(ValueError):
                write(path, auth)
                SELF.collect(*self.args)

    def test_repacked_application_forged_effects_and_cleanup_residue(self):
        work = self.root / 'work' / SELF.RUN
        for path in (self.base / 'anchor.json', self.base / 'first.json', self.approval, work / 'result.json',
                     next((work / 'receipts').iterdir()), self.service / 'package' / SELF.CONTROLLER / 'project.py',
                     self.service / 'service.stdout.log', self.root / 'source' / SELF.CONTROLLER / 'index.py',
                     self.evidence / 'source-ci-19/source-artifact.zip'):
            raw = path.read_bytes()
            with self.subTest(path=path.name):
                path.write_bytes(b'{}')
                with self.assertRaises((ValueError, KeyError)):
                    SELF.collect(*self.args)
                path.write_bytes(raw)
        (work / 'unclaimed').touch()
        with self.assertRaises(ValueError):
            SELF.collect(*self.args)


if __name__ == '__main__':
    unittest.main()
