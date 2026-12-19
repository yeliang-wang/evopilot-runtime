"""Offline RS1 engineering evidence only. Run historical checks at their source."""
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/release/controller'))
import index as rs
import v011 as current
from host import Binding, ReleaseHost


class PrivateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()


class VersionTest(PrivateTest):
    def test_historical_source_in_isolation(self):
        # Do not mix the changed controller with a historical engineering Target.
        # A no-checkout local clone copies Git objects without touching the
        # original refs, worktree list, local configuration or untracked files.
        repo, output = self.root / 'baseline', self.root / 'checks'
        node = shutil.which('node')
        self.assertTrue(node, 'Node 24.14.0 required by the historical native verifier')
        env = dict(PATH='/usr/bin:/bin:' + str(Path(node).parent), HOME=str(self.root), TMPDIR=str(self.root),
                   GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_REPLACE_OBJECTS='1')
        self.assertEqual(subprocess.check_output(['node', '--version'], env=env).strip(), b'v24.14.0')
        subprocess.run(['git', 'clone', '--quiet', '--local', '--no-hardlinks', '--no-checkout',
                        str(rs.ROOT), str(repo)], check=True, env=env, timeout=60)
        subprocess.run(['git', 'checkout', '--quiet', '--detach', current.BASELINE],
                       cwd=repo, check=True, env=env, timeout=60)

        def historical(*args):
            result = subprocess.run([sys.executable, '-B', 'tools/release/controller/index.py', *args],
                                    cwd=repo, capture_output=True, env=env, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr.decode() + result.stdout.decode())
            return json.loads(result.stdout)

        self.assertEqual(historical('gate')['toolDigest'], current.HISTORICAL_TOOL)
        report = historical('checks', '--state-dir', str(output))
        self.assertEqual([r['id'] for r in report['checks']], [check.id for check in rs.CHECKS])
        self.assertEqual(report['summary'], dict(completed=7, failed=0, blocked=0, total=7))
        ready = historical('readiness', '--state-dir', str(output))
        self.assertEqual(ready['toolDigest'], current.HISTORICAL_TOOL)
        self.assertFalse(ready['releaseAuthorized'])
        counts = {}
        for check in rs.CHECKS:
            result = (output / (check.id + '.log')).read_text()
            matches = re.findall(r'^Ran (\d+) tests in .+\n\nOK$', result, re.MULTILINE)
            self.assertEqual(len(matches), 1)
            counts[check.id] = int(matches[0])
        self.assertEqual(sum(counts.values()), 64)
        print(json.dumps(dict(historical='0.10.0', source=current.BASELINE,
                              toolDigest=ready['toolDigest'], tests=counts,
                              productAcceptance='NOT_EVALUATED')), file=sys.stderr)

    def test_version_selection_is_explicit(self):
        for op in (['gate'], ['e2e', 'version-status'], ['rehearse'], ['preflight']):
            for versions in ([], ['--version', '0.10.0'], ['--version=0.11.1'],
                             ['--version', current.VERSION, '--version', current.VERSION]):
                with self.subTest(op=op, versions=versions), self.assertRaisesRegex(ValueError, 'version'):
                    current.cli(op + versions, rs)

    def test_current_scope(self):
        result = current.cli(['gate', '--version', current.VERSION], rs)
        self.assertEqual(result['status'], 'ALIGNED')
        self.assertFalse(result['releaseAuthorized'])
        self.assertNotEqual(result['toolDigest'], current.HISTORICAL_TOOL)
        self.assertEqual(result['version'], '0.11.0')

    def test_r3_no_implicit_delegation_or_release_waiver(self):
        read = current.read
        for key, value in (('executionRoutes', ['opencode']), ('automaticRouteChange', True),
                           ('hostCredentialImport', True), ('selfApproval', True),
                           ('runtimeLauncher', 'codex'), ('desktopSimulation', 'release'),
                           ('requiredDistinctModels', 1), ('authenticationFallback', True)):
            def changed(path):
                data = read(path)
                if path == current.ROOT / 'governance/roadmap-v011.json':
                    data[key] = value
                return data
            with self.subTest(key=key), patch.object(current, 'read', side_effect=changed):
                with self.assertRaisesRegex(ValueError, 'R3 execution policy'):
                    current.gate(rs)

    def test_generated_only_policy_is_mandatory(self):
        self.assertIn('neutral-projects-v011', [check.id for check in current.CHECKS])
        self.assertIn('test/acceptance/v011/neutral-projects.py', current.PACKET)
        read = current.read
        for key, value in [('production', True), ('externalInputs', 0),
                           ('historicalReceipts', 'accepted'), ('new', ['parcel', 'rules'])]:
            def changed(path):
                data = read(path)
                if path == current.ROOT / 'governance/roadmap-v011.json':
                    data['adapterOnlyPolicy'][key] = value
                return data
            with self.subTest(key=key), patch.object(current, 'read', side_effect=changed):
                with self.assertRaisesRegex(ValueError, 'Adapter-only qualification drift'):
                    current.gate(rs)

    def test_project_receipts_are_mandatory_and_new_tools_cannot_reuse_old_checks(self):
        self.assertIn('test/acceptance/v011/project-pipeline.py', current.PACKET)
        self.assertIn('project-pipeline-v011', [c.id for c in current.CHECKS])
        read = current.read

        def changed(path):
            data = read(path)
            if path == current.ROOT / 'governance/roadmap-v011.json':
                data['pipelineScenarios'].pop()
            return data

        with patch.object(current, 'read', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'Project pipeline scope'):
                current.gate(rs)

    def test_expanded_target_and_unknown_sandbox_files_fail(self):
        paths = list(current.PACKET)
        with self.assertRaisesRegex(ValueError, 'work packet'):
            current._scope(paths + ['tools/release/unreviewed.py'])
        with patch.object(current, '_git', side_effect=[b'', b'test/e2e-v0/versions/0.10.0.json\0', b'']):
            with self.assertRaisesRegex(ValueError, 'Outside'):
                current._scope(paths)

    def test_tampered_checks_and_stale_tool(self):
        here, binding = self.root, {'toolDigest': 'test-only'}
        rows = []
        for check in current.CHECKS:
            log = here / (check.id + '.log')
            log.write_text('Ran 2 tests in 0.01s\n\nOK\n')
            log.chmod(0o600)
            rows.append(rs.ci.result_row(check, log, 'PASS', 'fixture', 0))
        report = dict(schema=rs.ci.REPORT_SCHEMA, runId='fixture', status='PASS',
                      checks=rows, summary=rs.ci.counts(rows), **binding)
        path = here / 'result.json'
        with patch.object(current, 'identity', return_value=binding):
            rs.ci.write_report(path, report)
            self.assertEqual(current.readiness(rs, here)['scope'], 'sandbox-only')
            rs.ci.write_report(path, dict(report, toolDigest='stale'))
            with self.assertRaisesRegex(ValueError, 'stale'):
                current.readiness(rs, here)
            rs.ci.write_report(path, report)
            log.write_text('Ran 3 tests in 0.01s\n\nOK\n')
            with self.assertRaisesRegex(ValueError, 'stale'):
                current.readiness(rs, here)
            log.write_text('Ran 3 tests in 0.01s\n\nOK (skipped=1)\n')
            with self.assertRaisesRegex(ValueError, 'assertions'):
                current.readiness(rs, here)
        self.assertIs(rs.ci.CHECKS, rs.CHECKS)


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.c = dict(version=current.VERSION, repository='example/fixture', repositoryId=42,
                      runId=12, artifactId=13, branch='source', sourceCommit='a' * 40, attempt=2,
                      workflow='.github/workflows/ci.yml', artifactSha256='b' * 64)
        repo = dict(id=42, full_name='example/fixture')
        self.run = dict(id=12, status='completed', conclusion='success', run_attempt=2,
                        path=self.c['workflow'], head_sha='a' * 40, head_branch='source',
                        run_started_at='2026-01-01T12:00:00Z', updated_at='2026-01-01T12:08:00Z',
                        repository=repo, head_repository=repo)
        self.upload = dict(id=13, expired=False, name='evopilot-runtime-' + 'a' * 40 + '-package',
                           created_at='2026-01-01T12:07:00Z',
                           digest='sha256:' + 'b' * 64, expires_at='2099-12-31T23:59:59Z', size_in_bytes=100,
                           workflow_run=dict(id=12, head_sha='a' * 40, repository_id=42,
                                             head_repository_id=42, head_branch='source'))

    def observe(self):
        def get(c, path):
            return {'actions/runs/12': self.run, 'actions/artifacts/13': self.upload}[path]
        return current.observe_ci(self.c, get)

    def test_ci_identity_and_retention(self):
        self.assertEqual(self.observe()['artifactId'], 13)
        for target, delta in [(self.run, dict(run_attempt=1)), (self.run, dict(head_repository={})),
                              (self.upload, dict(expired=True)), (self.upload, dict(digest='other')),
                              (self.upload, dict(expires_at='2000-01-01T00:00:00Z')),
                              (self.upload, dict(created_at='2026-01-01T11:59:50Z')),
                              (self.upload['workflow_run'], dict(repository_id=3))]:
            with self.subTest(delta=delta), patch.dict(target, delta), self.assertRaises(ValueError):
                self.observe()

    def test_ci_uncertain_result_only_observes_original(self):
        self.run.update(status='in_progress')
        with self.assertRaises(rs.Waiting):
            self.observe()
        self.run.update(id=99)
        with self.assertRaises(ValueError):
            self.observe()


class CandidateTest(PrivateTest):
    @staticmethod
    def pack(files):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w:gz', format=tarfile.USTAR_FORMAT) as archive:
            for name, data in files.items():
                item = tarfile.TarInfo('package/' + name)
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
        return stream.getvalue()

    def fixture(self):
        # Same layout as buildStandaloneDistribution. No install or execution.
        identity = dict(name='@evopilot-next/runtime', version='0.11.0')
        pkg = dict(**identity, dependencies=dict(example='1.0.0'), files=['dist', 'plugins'])
        production = {'node_modules/example': dict(version='1.0.0')}
        hidden = dict(**identity, packages=production, lockfileVersion=3)
        lock = dict(hidden, packages={'': pkg, **production})
        lock_bytes = json.dumps(lock).encode()
        (self.source / 'package-lock.json').write_bytes(lock_bytes)
        self.shipped = {
            'package.json': json.dumps(pkg).encode(),
            'plugins/codex/.codex-plugin/plugin.json': b'{"name":"evopilot-runtime","version":"0.11.0"}',
            'plugins/codex/mcp.template.json': b'{}',
            'plugins/codex/skills/evopilot-runtime-expert/SKILL.md': b'Test skill',
        }
        self.shipped.update({'tools/release/controller/' + n + '.py': b'# fixture'
                             for n in ('project', 'project_protocol', 'project_store')})
        for name, data in self.shipped.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.npm = {**self.shipped, **{key: b'// fixture' for key in (
            'dist/index.js', 'dist/index.d.ts', 'dist/server/cli.js', 'dist/installation/installer.js',
            'dist/host/header-helper.js', 'dist/dashboard/index.html')}}
        self.tree = {
            **self.npm, 'package-lock.json': lock_bytes,
            'node_modules/example/package.json': b'{"name":"example","version":"1.0.0"}',
            'node_modules/.package-lock.json': json.dumps(hidden).encode(),
        }

    def assets(self):
        standalone = self.pack(self.tree)
        inventory = {k: dict(type='file', sha256=rs.sha(v), bytes=len(v), mode=0o644)
                     for k, v in self.tree.items()}
        manifest = dict(schema='runtime-standalone-distribution/v1', version='0.11.0',
                        archiveDigest=rs.sha(standalone), files=inventory)
        return {
            'runtime-dependency-lock.json': self.tree['package-lock.json'],
            'evopilot-runtime-0.11.0-darwin-arm64.tar.gz': standalone,
            'evopilot-next-runtime-0.11.0.tgz': self.pack(self.npm),
            'distribution-manifest.json': json.dumps(manifest).encode(),
            'source-revision.txt': (self.c['sourceCommit'] + '\n').encode(),
        }

    def repin(self, assets, names):
        # Deliberately refresh every caller-controlled pin, including the outer
        # ZIP and both test summaries. Only independent checks can detect drift.
        sums = ''.join(rs.sha(assets[name]) + '  ' + name + '\n' for name in sorted(assets))
        assets.setdefault('SHA256SUMS', sums.encode())
        with zipfile.ZipFile(self.archive, 'w') as z:
            for name, data in assets.items():
                (self.run / 'distribution' / name).write_bytes(data)
                z.writestr(name, data)
                self.c['files'][name] = dict(sha256=rs.sha(data), bytes=len(data))
        self.c['artifactSha256'] = rs.sha(self.archive.read_bytes())
        self.archive.chmod(0o600)
        self.c['sourceTests'] = len(names)
        self.log = (''.join(f'  ✔ {name} (1.00ms)\n' for name in names) +
                    f'ℹ tests {len(names)}\nℹ pass {len(names)}\nℹ fail 0\n'
                    'ℹ skipped 0\nℹ cancelled 0\nℹ todo 0\n')
        for path, value in [(self.evidence / 'CANDIDATE.json', json.dumps(self.c)),
                            (self.evidence / 'RELEASE-NOTES.md', 'fixture'),
                            (self.evidence / 'local-regression.log', self.log),
                            (self.run / 'source-ci.log', self.log +
                             'SHA256 digest of uploaded artifact zip is ' + self.c['artifactSha256'] +
                             '\nactions/runs/19/artifacts/7')]:
            path.write_text(value)
            path.chmod(0o600)

    def setUp(self):
        super().setUp()
        import acceptance_v011
        self.source = self.root / 'source'
        self.source.mkdir()
        self.evidence = self.root / 'evidence'
        self.evidence.mkdir(mode=0o700)
        self.run = self.evidence / 'source-ci-19'
        (self.run / 'distribution').mkdir(parents=True)
        self.archive = self.run / 'source-artifact.zip'
        revision = 'a' * 40
        catalog = acceptance_v011.registry()
        self.c = dict(version='0.11.0', tag='v0.11.0', sourceCommit=revision, files={},
                      repository='yeliang-wang/evopilot-runtime', repositoryId=1416265295,
                      platform='darwin-arm64', workflow='.github/workflows/ci.yml', conclusion='success',
                      releaseAuthorized=False, targetDigest=current._pin(rs.ROOT / 'governance/target-v011.json'),
                      pre=catalog['pre'], post=['DEL-04'], deferred=[], branch='source', mainBefore='b' * 40,
                      runId=19, artifactId=7, attempt=1, notesSha256=rs.sha(b'fixture'))
        self.fixture()
        # Synthetic names exercise duplicate nested cases at the full denominator.
        self.names = ['case-%d' % (i // 2) for i in range(current.REGRESSION_COUNT)]
        self.repin(self.assets(), self.names)

        def git(root, *args):
            if args == ('rev-parse', 'HEAD'):
                return revision.encode()
            if args == ('rev-parse', '--show-toplevel'):
                return str(root).encode()
            if args[0] == 'ls-tree':
                return '\0'.join(self.shipped).encode()
            return b''

        for method in (patch.object(current, '_git', side_effect=git),
                       patch.object(current, 'REGRESSION_DIGEST', rs.canonical_sha(dict(tests=sorted(self.names)))),
                       patch.object(current, 'readiness', return_value=dict(
                           sourceCommit=revision, toolDigest='fixture', receiptDigest='check')),
                       patch.object(current, 'observe_ci', side_effect=lambda *_: dict(bytes=self.archive.stat().st_size))):
            method.start()
            self.addCleanup(method.stop)

    def inspect(self):
        return current._candidate(rs, self.root / 'state', self.source, self.evidence)

    def test_both_logs_cannot_shrink_or_replace_the_same_baseline(self):
        for names in (['case-0'], self.names[:-1] + ['case-0'], self.names[:-1] + ['replacement']):
            self.repin(self.assets(), names)
            with self.subTest(count=len(names)), self.assertRaisesRegex(ValueError, 'Regression inventory'):
                self.inspect()
        self.c['additionalRegressionNames'] = ['new', 'case-0']
        self.repin(self.assets(), list(reversed(self.names)) + ['new', 'case-0'])
        self.assertEqual(self.inspect()['contract'], self.c)
        self.repin(self.assets(), self.names[:-1] + ['new', 'case-0', 'case-0'])
        with self.assertRaisesRegex(ValueError, 'Regression inventory'):
            self.inspect()

    def test_rehashed_inconsistent_assets_never_qualify(self):
        for name, replacement, reason in [
            ('SHA256SUMS', b'other', 'SHA256SUMS'),
            ('distribution-manifest.json', b'{}', 'manifest'),
            ('runtime-dependency-lock.json', b'{}', 'dependency lock'),
            ('evopilot-next-runtime-0.11.0.tgz', b'placeholder', 'package archive'),
            ('evopilot-next-runtime-0.11.0.tgz', self.pack({'package.json': b'{}'}), 'npm and standalone'),
            ('evopilot-runtime-0.11.0-darwin-arm64.tar.gz', b'placeholder', 'package archive'),
        ]:
            self.repin({**self.assets(), name: replacement}, self.names)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, reason):
                self.inspect()
        # Also update the manifest correctly, but ship a different dependency.
        self.tree['node_modules/example/package.json'] = b'{"name":"example","version":"2.0.0"}'
        self.repin(self.assets(), self.names)
        with self.assertRaisesRegex(ValueError, 'Installed dependency'):
            self.inspect()

    def test_reconstruct_original_zip_and_logs(self):
        self.assertEqual(self.inspect()['contract'], self.c)
        (self.evidence / 'local-regression.log').write_text(self.log.replace('case', 'different'))
        with self.assertRaisesRegex(ValueError, 'Regression inventory'):
            self.inspect()
        (self.evidence / 'local-regression.log').write_text(self.log)
        self.archive.write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'ZIP digest'):
            self.inspect()

    def test_pending_decision_and_notes_cannot_be_substituted(self):
        path = self.evidence / 'CANDIDATE.json'
        path.write_text(json.dumps(dict(self.c, releaseAuthorized=True)))
        with self.assertRaisesRegex(ValueError, 'releaseAuthorized'):
            self.inspect()
        path.write_text(json.dumps(self.c))
        (self.evidence / 'RELEASE-NOTES.md').write_bytes(b'updated')
        with self.assertRaisesRegex(ValueError, 'notes drift'):
            self.inspect()


class RecoveryTest(PrivateTest):
    def setUp(self):
        super().setUp()
        self.plan = dict(version=current.VERSION, repository='example/fixture', toolDigest='test-only',
                         evidence=str(self.root / 'evidence'), contract=dict(sourceCommit='a' * 40,
                         artifactSha256='b' * 64, mainBefore='c' * 40, runId=5, attempt=1, artifactId=6))
        self.rehearsal = dict(origin='github-live', toolDigest='test-only', mode='private-authenticated',
                              cleanup='verified', productionReadback=False, actor=2, journalDigest='fixture')
        (self.root / 'rehearsal').mkdir()
        for method in (patch.object(current, '_candidate', return_value=self.plan),
                       patch.object(rs, 'github_get', return_value=dict(commit=dict(sha='c' * 40))),
                       patch.object(rs, 'rehearsal', return_value=self.rehearsal)):
            method.start()
            self.addCleanup(method.stop)
        probe = patch('acceptance_v011.candidate', return_value='sha256:' + 'd' * 64)
        self.probe = probe.start()
        self.addCleanup(probe.stop)

    def action(self, operation='site', host=None):
        return current.release_check(rs, operation, self.root, 'run', None, None, host=host)

    def test_standalone_report_cannot_qualify(self):
        with self.assertRaises((ValueError, RuntimeError, OSError)):
            self.action('preflight')
        self.probe.assert_not_called()

    def test_resume_same_nonce_and_read_only_preflight(self):
        self.probe.side_effect = [TimeoutError()] + ['sha256:' + 'd' * 64] * 3
        with self.assertRaises(TimeoutError):
            self.action()
        self.assertEqual(self.action(), self.action())
        with self.assertRaises(rs.Waiting):
            self.action('preflight')
        self.assertEqual([x.args[-1] for x in self.probe.call_args_list], [False, False, False, True])
        self.assertEqual(len({x.kwargs['binding']['siteNonce'] for x in self.probe.call_args_list}), 1)

    def test_receipt_or_input_drift(self):
        self.action()
        self.probe.return_value = 'sha256:' + 'e' * 64
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.action('preflight')
        self.plan.update(toolDigest='changed')
        with self.assertRaisesRegex(ValueError, 'inputs'):
            self.action()

    def test_live_r12_and_operator_are_independent(self):
        self.action()
        for change in [dict(origin='simulated'), dict(toolDigest='old'), dict(cleanup='pending')]:
            with patch.dict(self.rehearsal, change), self.assertRaisesRegex(ValueError, 'Live R12'):
                self.action('preflight')
        with self.assertRaisesRegex(rs.Waiting, 'authenticated decision'):
            self.action('preflight')

    def test_exact_current_decision_qualifies_preflight_only(self):
        review = self.action()
        pins = Binding('run', 2, review['planDigest'], 'fixture')
        ticket = dict(sourceCommit='a' * 40, reviewDigest=review['reviewDigest'],
                      validUntil=time.time_ns() // 1_000_000 + 60_000)
        host = ReleaseHost(pins, None, native_ticket=lambda *_: ticket, authorize=lambda *_: False,
                           fresh=lambda *_: self.fail('Unexpected installation'))
        result = self.action('preflight', host)
        self.assertEqual((result['state'], result['scope']), ('READY', 'preflight-only'))
        self.assertFalse(result['releaseAuthorized'])
        for change in [dict(validUntil=0), dict(reviewDigest='wrong'), dict(sourceCommit='0' * 40)]:
            with patch.dict(ticket, change), self.assertRaisesRegex(ValueError, 'decision'):
                self.action('preflight', host)


class R2DeliveryTests(PrivateTest):
    def test_cli_or_missing_host_cannot_publish(self):
        with self.assertRaises(rs.Waiting):
            rs.deliver_v011(self.root, 'run', None, None, host=None)
        with self.assertRaises(SystemExit), patch('sys.stderr', io.StringIO()):
            current.cli(['publish', '--version', '0.11.0'], rs)

    def test_r2_preview_pins_source_and_both_document_languages(self):
        notes = b'R2 release notes'
        (self.root / 'RELEASE-NOTES.md').write_bytes(notes)
        c = dict(version='0.11.0', tag='v0.11.0', repository='example/fixture', repositoryId=12,
                 files={'x': {'sha256': 'a'*64}}, sourceCommit='b'*40, mainBefore='c'*40,
                 notesSha256=rs.sha(notes))
        with patch.object(subprocess, 'check_output', return_value=b'content') as git:
            view = rs.preview(c, self.root, self.root, 2)
            self.assertEqual(view.source, view.sync)
            self.assertEqual(view.title, 'EvoPilot Runtime v0.11.0 Preview')
            self.assertEqual(set(view.docs), {'README.md', 'README_CN.md',
                              'docs/runtime-v011-preview.md', 'docs/zh-CN/runtime-v011-preview.md'})
            self.assertTrue(all(call.args[0][2].startswith(view.source + ':')
                                for call in git.call_args_list))
            (self.root / 'RELEASE-NOTES.md').write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'notes changed'):
                rs.preview(c, self.root, self.root, 2)

    def test_post_install_recovery_never_reissues_publication_or_install(self):
        # Exercise the real frozen S3 state and journal. No network or installer in this test.
        from unittest.mock import Mock
        base = self.root / 'evidence'
        (base / 'source-ci-5/distribution').mkdir(parents=True)
        (base / 'source-ci-5/distribution/x').write_bytes(b'fixture')
        c = dict(sourceCommit='a'*40, artifactSha256='b'*64, mainBefore='c'*40, runId=5,
                 attempt=1, artifactId=6, files={'x': {}})
        plan = dict(version=current.VERSION, repository='example/fixture', toolDigest='test-only',
                    candidate=str(self.root/'candidate'), evidence=str(base), contract=c)
        check = patch.object(current, '_candidate', return_value=plan)
        host = Mock()
        host.actor_id = 7
        calls = []
        def recover(reviewed, key, first):
            calls.append((key['attempt'], first))
            if first:
                raise TimeoutError('Interrupted after installation')
            return dict(attempt=key['attempt'], reviewDigest=key['reviewDigest'], releaseId=8,
                        sourceCommit=c['sourceCommit'], cleaned=True, realDesktop=True, auditDigest='audit')
        host.fresh_or_reconcile.side_effect = recover
        def publish(journal, run_id, *args):
            remote = Mock()
            def commit(files):
                key = run_id, 'github.publish', 'sha256:'+'a'*64, {'name': 'fixture'}
                self.assertTrue(journal.claim(*key))
                journal.reconcile(*key, dict(id=8, assets={'x': 9}))
                return 8
            remote.publish.side_effect = commit
            remote.verify_docs.return_value = {'README.md':'verified'}
            return remote
        with check, patch('acceptance_v011.candidate', return_value='sha256:'+'d'*64), \
                patch.object(current, '_qualify'), patch.object(rs, 'preview'), \
                patch.object(rs, 'Promotion', side_effect=publish), \
                patch('acceptance_v011.published', return_value='sha256:'+'e'*64) as post, \
                patch.object(rs, 'file_digest') as digest:
            digest.return_value.hexdigest.return_value = 'audit'
            current.release_check(rs, 'site', self.root, 'run', None, None)
            def resume():
                return rs.deliver_v011(self.root, 'run', None, None, host=host)
            with self.assertRaises(TimeoutError):
                resume()
            post.assert_not_called()
            result = resume()
            self.assertEqual(calls, [(calls[0][0], True), (calls[0][0], False)])
            self.assertEqual(result['dailyInstallation'], 'NOT_EVALUATED')
            self.assertEqual(result['releaseId'], 8)
            self.assertEqual(post.call_args.args[2]['assetIds'], {'x': 9})
            digest.return_value.hexdigest.return_value = 'stale'
            with self.assertRaisesRegex(ValueError, 'Unbound post-release'):
                resume()


if __name__ == '__main__':
    unittest.main()
