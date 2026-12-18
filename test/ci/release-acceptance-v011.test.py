"""Offline engineering checks only. No provider calls, credentials, or product credit."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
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
CASES = {x['id']: x for x in read_json(suite.SCENARIOS)['cases']}
TOOL = 'sha256:' + 'c' * 64


def write(path, value):
    path.write_text(json.dumps(value))
    path.chmod(0o600)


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
        if host == 'github.com':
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
        self.assertEqual(len(status['pre']), 87)
        self.assertEqual(len(set(status['pre'] + status['post'])), 88)
        self.assertEqual(status['deferred'], [])
        previous = read_json(suite.BASE / 'versions/0.10.0-contract.json')
        self.assertEqual(previous['deferred'], ['EXPERT-REAL', 'CHANNEL-REAL', 'FRESH-REPLAY'])
        self.assertTrue(set(previous['deferred']).isdisjoint(CASES))
        for key in ('LLM-03', 'AUTH-01', 'AUTH-02', 'HOST-03', 'EXEC-05', 'UI-01', 'DEL-04'):
            self.assertEqual(CASES[key]['kind'], 'live')
        self.assertEqual(CASES['AUTH-04']['kind'], 'fault')
        self.assertEqual(CASES['AUTH-08']['kind'], 'static')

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
        for row in CASES.values():
            with self.subTest(case=row['id']), self.assertRaises(ValueError):
                PRODUCT.check_facts(row, self.c, 'test', dict(status='PASS'), dict(cleanupVerified=True))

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
            check('LLM-07', dict(gptTokens=2, glmTokens=7, price=None),
                  dict(gptTotal=2, glmTotal=7, missingCost=0))
        with self.assertRaises(ValueError):
            check('EXEC-02', dict(launches=False, children=0), dict(denial='NO_AUTHORITY', dispatches=0))

    def test_real_provider_requires_correlated_receipts(self):
        # Synthetic documents exercise parsing locally. Never feed these to a release controller.
        case = CASES['AUTH-01']
        folder = self.base / case['id']
        folder.mkdir(mode=0o700)
        fields = dict(caseId=case['id'], version=suite.VERSION, sourceCommit=self.c['sourceCommit'],
                      artifactSha256=self.c['artifactSha256'], instanceId='fixture', hostId='test-host',
                      operationId='test-operation', capturedAt='2026-01-01T12:00:00Z', kind='live')
        native = dict(fields, schema='runtime-v011-observation/v1', receiptId='test-native', origin='opencode',
                      facts=dict(executor='opencode', route='subscription', apiKeys=0, desktopImports=0,
                                 request='request-1', model='gpt-1-test', exit=0))
        provider = dict(fields, schema='runtime-v011-provider/v1', origin='gpt', receiptId='test-gpt',
                        requestId='request-1', model='gpt-1-test', route='subscription', toolResultSha256='d' * 64)
        audit = dict(fields, schema='runtime-v011-audit/v1', origin='runtime-audit', receiptId='test-audit',
                     facts=dict(owner='test-user', subscriptionRequest='request-1', apiCalls=0, actualModel='gpt-1-test'),
                     cleanup=dict(openResources=0, pendingOperations=0, unownedDeletions=0))

        def verify(first=native, second=provider, third=audit):
            write(folder / 'native.json', first)
            write(folder / 'gpt.json', second)
            files = {k: sha256(folder / k) for k in ('native.json', 'gpt.json')}
            write(folder / 'audit.json', dict(third, files=files))
            return PRODUCT.verify(case, self.c, folder)

        self.assertEqual(verify()['caseId'], case['id'])
        for change in (dict(kind='simulated'), dict(origin='glm'), dict(model='gpt-2-test'), dict(route='api'),
                       dict(sourceCommit='d' * 40), dict(requestId='other'), dict(instanceId='other'),
                       dict(receiptId='test-audit'), dict(capturedAt='2099-12-12T12:30:00Z')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(second=dict(provider, **change))
        with self.assertRaises(ValueError):
            verify(first=dict(native, status='PASS'))
        with self.assertRaises(ValueError):
            verify(third=dict(audit, cleanup=dict(openResources=0, pendingOperations=1, unownedDeletions=0)))
        verify()
        (folder / 'gpt.json').unlink()
        with self.assertRaises(ValueError):
            PRODUCT.verify(case, self.c, folder)

    def synthetic_journal(self):
        # Isolate journal semantics from native verification. No synthetic PASS export.
        for key, case in CASES.items():
            folder = self.root / case['phase'] / key
            folder.mkdir(mode=0o700, parents=True)
            folder.parent.chmod(0o700)
            for name in case['evidence']:
                write(folder / name, dict(synthetic=key))
        shutil.copytree(self.dist, self.post / 'distribution')

        def stub(case, c, folder):
            return dict(caseId=case['id'], digest=canonical_sha(PRODUCT.inventory(folder, case)),
                        operation=case['id'], receipts=[case['id'] + '-test-only'])
        mocked = patch.object(PRODUCT, 'verify', side_effect=stub)
        self.addCleanup(mocked.stop)
        self.verify = mocked.start()

    def action(self, action, mode='candidate', tool=TOOL, **options):
        c = self.public if mode == 'published' else self.c
        return suite.dispatch(self.state, 'fixture', action, mode, tool, c=c, evidence=self.evidence, **options)

    def test_empty_missing_extra_and_linked_inputs(self):
        with self.assertRaises((OSError, ValueError)):
            self.action('plan')
        self.synthetic_journal()
        path = self.pre / 'AUTH-01/gpt.json'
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
        self.assertEqual(self.action('plan')['required'], 87)
        with self.assertRaises(ValueError):
            self.action('plan', 'published')
        self.assertEqual(self.action('run', step=True)['passed'], 1)
        with self.assertRaises(ValueError):
            self.action('resume', tool='sha256:' + 'd' * 64)
        self.assertEqual(self.action('resume')['passed'], 87)
        self.assertNotIn('DEL-04', self.action('report')['cases'])
        with self.assertRaises(ValueError):
            suite.dispatch(self.state, 'fixture', 'plan', 'published', TOOL, c=self.c, evidence=self.evidence)
        self.assertEqual(self.action('plan', 'published')['required'], 1)
        result = self.action('run', 'published')
        self.assertEqual(result['cases'], {'DEL-04': 'PASS'})
        self.assertFalse(result['releaseAuthorized'])
        (self.pre / 'AUTH-03/native.json').write_text('changed')
        with self.assertRaises(ValueError):
            self.action('report', 'published')

    def test_controller_binding_and_readback(self):
        self.synthetic_journal()
        args = self.state, 'fixture', self.c, TOOL, None, self.evidence
        result = suite.candidate(*args, False, binding=self.binding)
        self.assertEqual(result, suite.candidate(*args, True, binding=self.binding))
        with self.assertRaises(ValueError):
            suite.candidate(*args, True, binding=dict(self.binding, siteNonce='b' * 64))
        with self.assertRaises(ValueError):
            self.action('report')
        self.c.update(releaseId=5, assetIds=self.asset_ids)
        post = suite.published(*args, False, binding=self.binding)
        self.assertNotEqual(result, post)
        self.assertEqual(post, suite.published(*args, True, binding=self.binding))
        (self.post / 'distribution/SHA256SUMS').write_text('wrong')
        with self.assertRaises(ValueError):
            suite.published(*args, True, binding=self.binding)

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

            with patch.object(suite.Verifier, 'start', monitor):
                report = v011._site(*args, readonly=False)
                self.assertEqual(report, v011._site(*args, readonly=False))
                self.assertEqual(report, v011._site(*args, readonly=True))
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


if __name__ == '__main__':
    unittest.main()
