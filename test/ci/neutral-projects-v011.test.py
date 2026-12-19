"""Offline engineering checks only. No candidate, project or release credit."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
CONTROLLER = ROOT / 'tools/release/controller/project.py'
MODULE = ROOT / 'test/acceptance/v011/neutral-projects.py'
SPEC = importlib.util.spec_from_file_location('neutral', MODULE)
neutral = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(neutral)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


class PrivateSandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.clean = dict(HOME=str(self.base), TMPDIR=str(self.base), PATH='/usr/bin:/bin',
                          GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
                          GIT_TERMINAL_PROMPT='0', GIT_ALLOW_PROTOCOL='')
        # Deliberately supplied to the parent controller only. No host credentials.
        self.poisoned = dict(self.clean, HTTPS_PROXY='blocked.invalid', http_proxy='blocked.invalid',
                             ALL_PROXY='blocked.invalid', GIT_SSH_COMMAND='unused',
                             OPENAI_API_KEY='never-forward', GITHUB_TOKEN='never-forward',
                             AWS_SECRET_ACCESS_KEY='never-forward', SSH_AUTH_SOCK='never-forward',
                             PYTHONPATH='never-forward', PYTHONSTARTUP='never-forward')

    def git(self, root, *args):
        # Inspect only the new private repository. No clone, fetch or ambient config.
        return subprocess.run(['/usr/bin/git', '--git-dir=repository.git', *args], cwd=root,
                              env=self.clean, check=True, capture_output=True, timeout=5).stdout


class Inputs(PrivateSandbox):
    def test_reproducible_four_distinct_git_repositories(self):
        self.assertEqual(neutral.PROJECTS, ('relay', 'parcel', 'catalog', 'rules'))
        pins = set()
        for project in neutral.PROJECTS:
            root = self.base / project
            info = neutral.generate(root, project)
            self.assertEqual(info, neutral.generate(self.base / (project + '-copy'), project))
            self.assertEqual(info, neutral.verify_origin(root, project))
            self.git(root, 'fsck', '--strict')
            self.assertEqual(self.git(root, 'rev-parse', 'HEAD').strip().decode(), info['sourceCommit'])
            self.assertEqual(info['treeSha256'], sha(canonical(info['inputs'])))
            self.assertEqual(info['adapterSha256'], sha((root / 'adapter.py').read_bytes()))
            self.assertEqual(info['contractSha256'], info['inputs']['contract.json'])
            for name, pin in info['inputs'].items():
                data = self.git(root, 'show', 'HEAD:' + name)
                self.assertEqual(sha(data), pin)
                self.assertEqual((root / 'source' / name).read_bytes(), data)
            unique = {info[key] for key in ('sourceCommit','treeSha256','adapterSha256','artifactSha256')}
            unique.update(info['inputs'].values())
            self.assertFalse(unique & pins)
            pins.update(unique)
            info['inputs'].clear()
            self.assertTrue(neutral.manifest(project)['inputs'])
        catalog = neutral.catalog()
        self.assertNotEqual(catalog['trial']['artifactSha256'], catalog['stable']['artifactSha256'])
        self.assertEqual(catalog['trial']['sourceCommit'],
                         self.git(self.base/'catalog', 'rev-parse', 'trial').strip().decode())

    def test_fresh_private_roots_only(self):
        root = self.base / 'relay'
        neutral.generate(root, 'relay')
        alias = self.base / 'alias'
        alias.symlink_to(root)
        public = self.base / 'public'
        public.mkdir()
        public.chmod(0o755)
        for target in (root, alias, alias / 'nested', root / '../escape', public / 'untrusted', Path('relative')):
            with self.assertRaises(ValueError):
                neutral.generate(target, 'relay')
        with self.assertRaises(ValueError):
            neutral.generate(self.base/'unexpected', '../relay')
        with self.assertRaises(ValueError):
            neutral.verify_origin(alias, 'relay')
        with self.assertRaises(ValueError):
            neutral.verify_origin(root, 'parcel')
        moved = self.base / 'renamed'
        shutil.copytree(root, moved)
        with self.assertRaises(ValueError):
            neutral.verify_origin(moved, 'relay')
        neutral.verify_origin(root, 'relay')

    def test_renamed_foreign_linked_or_injected_input_is_ineligible(self):
        def changed(path):
            path.write_bytes(b'unreviewed')
        def linked(path):
            path.unlink()
            path.symlink_to(self.base / 'other')
        def hard_linked(path):
            os.link(path, self.base / 'extra-link')
        (self.base / 'other').write_bytes(b'unreviewed')
        for i, (name, mutate) in enumerate((
                ('adapter.py', changed), ('source/contract.json', changed), ('source/evidence.old', changed),
                ('repository.git/config', changed), ('repository.git/hooks/post-checkout', changed),
                ('.evopilot/pipeline.yaml', changed), ('origin.json', changed),
                ('source/README.md', linked), ('adapter.py', linked), ('source/routes.json', hard_linked),
                ('source/.git', Path.mkdir), ('work', Path.mkdir), ('source/routes.json', Path.unlink))):
            root = self.base / str(i)
            neutral.generate(root, 'relay')
            if 'hooks/' in name:
                (root / name).parent.mkdir(mode=0o700)
            mutate(root / name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                neutral.verify_origin(root, 'relay')
        self.assertEqual((self.base / 'other').read_bytes(), b'unreviewed')

    def test_readme_projection_and_project_selected_policy(self):
        root = self.base / 'relay'
        neutral.generate(root, 'relay')
        spec = neutral.relay()
        inputs = root / 'source'
        edit = self.base / 'edited'
        shutil.copytree(inputs, edit)
        for branch in ('single', 'derived'):
            changed = self.git(root, 'diff', '--name-only', 'main', branch).decode().splitlines()
            expected = spec['change']['originalDiff' if branch == 'single' else 'fullDiff']
            self.assertEqual(changed, [f['path'] for f in expected])
        (edit / 'README.md').write_bytes(self.git(root, 'show', 'single:README.md'))
        for _ in range(2):
            generated = subprocess.run([sys.executable, '-IB', 'build_manifest.py'], check=True,
                                       env=self.clean, cwd=edit, capture_output=True, timeout=5).stdout
            self.assertEqual(generated, self.git(root, 'show', 'derived:manifest.json'))
            self.assertEqual(generated.decode(), spec['manifests']['generated'])
            self.assertNotEqual(generated, (edit / 'manifest.json').read_bytes())
        (edit / 'manifest.json').write_bytes(generated)
        test, = spec['selection']
        native = subprocess.run([sys.executable,'-IB',test['path'],test['suite']], env=self.clean,
                                cwd=edit, capture_output=True, timeout=5, check=True)
        self.assertIn(b'Ran 1 test', native.stderr)
        neutral.verify_origin(root, 'relay')

    def test_native_failure_fix_replay_and_injection_are_distinct(self):
        pids, history = set(), neutral.relay()['history']
        for batch in ('initial', 'replay'):
            root = self.base / batch
            neutral.generate(root, 'relay')
            for name, expected in [('broken', {'route':'FAIL','health':'PASS'}),
                                   ('fixed', {'route':'PASS','health':'PASS'}), ('injected', {'west':'FAIL'})]:
                data = neutral.run_history(root, name, list(expected))
                self.assertNotIn(data['pid'], pids)
                pids.add(data['pid'])
                self.assertEqual(data['sourceCommit'], self.git(root,'rev-parse',name).strip().decode())
                self.assertEqual(data['sourceCommit'], history[name])
                self.assertEqual(data['results'], expected)
                self.assertEqual(data['exitCode'], 0 if name == 'fixed' else 1)
                self.assertEqual(data['outputSha256'], sha(canonical(expected)))
            self.assertEqual(neutral.run_history(root,'broken',['route'])['results'], {'route':'FAIL'})
            for name, jobs in [('broken', []), ('../other', ['route']), ('fixed', ['route']*2), ('fixed', ['-c'])]:
                with self.assertRaises(ValueError):
                    neutral.run_history(root, name, jobs)
        (root / 'source/routes.json').write_bytes(b'{}')
        with self.assertRaises(ValueError):
            neutral.run_history(root, 'fixed', ['route'])


class Controller(PrivateSandbox):
    def call(self, op, *args, state=None, reason=None):
        proc = subprocess.run([sys.executable, '-IB', CONTROLLER, op, '--home', self.home, '--project',
                               self.project, *map(str, args)], cwd=self.base, env=self.poisoned,
                              capture_output=True, timeout=30)
        self.assertEqual(proc.stderr, b'')
        self.assertNotIn(b'never-forward', proc.stdout)
        row = json.loads(proc.stdout)
        self.assertIs(row['releaseAuthorized'], False)
        self.assertEqual(proc.returncode, int(reason is not None or state in ('UNKNOWN','FAIL')),
                         (op, row.get('state'), row.get('reason')))
        if state is not None:
            self.assertEqual(row['state'], state, row)
        if reason is not None:
            self.assertEqual(row['reason'], reason, row)
        return row

    def onboard(self, project):
        self.project = project
        self.root = root = self.base / project
        self.home = self.base / (project + '-home')
        self.home.mkdir(mode=0o700)
        self.grant = self.home / (project + '.grant')
        self.info = info = neutral.generate(root, project)
        cfg = root / '.evopilot/pipeline.yaml'
        args = ['--root', root, '--source', info['sourceCommit']]
        self.assertEqual(self.call('scan', *args)['mode'], info['mode'])
        neutral.verify_origin(root, project)
        if info['mode'] == 'COMPATIBLE':
            original = cfg.read_bytes()
            self.call('migrate', *args, state='MIGRATED')
            migrated = cfg.read_bytes()
            self.assertNotEqual(migrated, original)
            self.call('rollback', *args, state='RESTORED')
            self.assertEqual(cfg.read_bytes(), original)
            self.call('migrate', *args, state='MIGRATED')
            self.assertEqual(cfg.read_bytes(), migrated)
        else:
            self.assertFalse(cfg.exists())
            withheld = self.home / 'withheld'
            contract = root / 'source/contract.json'
            contract.rename(withheld)
            self.assertTrue(self.call('init', *args, state='CREATED')['needsProjectContract'])
            self.call('register', *args, reason='PROJECT_CONTRACT_REQUIRED')
            self.assertFalse(self.grant.exists())
            fields = [part for key in info['inputs'] for part in ('--input', key)]
            self.call('bind', *args, *fields, reason='INVALID_OR_UNAVAILABLE')
            withheld.rename(contract)
            self.call('bind', *args, '--input', '../adapter.py', reason='UNSAFE_SOURCE')
            self.call('bind', *args, *fields, state='BOUND')
        self.assertFalse(self.call('init', *args, state='UNCHANGED')['needsProjectContract'])
        self.assertEqual(json.loads(cfg.read_bytes())['inputs'], info['inputs'])
        self.call('register', *args, '--valid-until', 1, reason='EXPIRED')
        self.expiry = int(time.time()) + 300
        reg = self.call('register', *args, '--valid-until', self.expiry, state='REGISTERED')
        self.protection = reg['protectionDigest']
        self.call('register', *args, '--valid-until', self.expiry, state='UNCHANGED')
        self.call('rollback', *args, reason='REGISTERED_CONFIGURATION')

    def submit(self, action, run, request, *, entry='project', protect=None, **expect):
        return self.call(action, '--grant', self.grant, '--run', run, '--entry', entry,
                         '--protection-digest', protect or self.protection, '--request-id', request, **expect)

    def evidence(self, run, state='PASS'):
        return self.call('evidence', '--grant', self.grant, '--run', run, state=state)

    def test_four_native_plans_failures_cleanup_and_reopen(self):
        for project in neutral.PROJECTS:
            with self.subTest(project=project):
                self.onboard(project)
                self.submit('start', 'fault', 'decline', state='FAIL')
                fault = self.evidence('fault', 'FAIL')['events'][-1]['response']
                self.assertEqual(fault['result']['reason'], 'BUSINESS_REJECTED')
                self.assertNotEqual(fault['result']['evidenceSha256'], self.info['artifactSha256'])
                self.assertEqual(fault['result']['actual'], neutral.failure(project))
                self.assertEqual(fault['result']['evidenceSha256'], sha(canonical(neutral.failure(project))))
                result = self.submit('start', 'healthy', 'retry', state='PASS')
                self.assertEqual(self.submit('start', 'healthy', 'retry', entry='ci', state='PASS'), result)
                evidence = self.evidence('healthy')
                events = evidence['events']
                self.assertEqual(events[0]['plan']['response']['result'], neutral.plan(project))
                jobs = [e for e in events if 'response' in e]
                self.assertEqual([e['request']['job'] for e in jobs], neutral.plan(project)['jobs'])
                self.assertEqual(len({e['adapterPid'] for e in jobs}), 4)
                self.assertEqual(jobs[2]['response']['result']['readback'], self.info['artifactSha256'])
                self.assertIs(jobs[1]['response']['result']['businessPassed'], True)
                self.assertIs(jobs[3]['response']['result']['clean'], True)
                self.assertFalse((self.root/'work/healthy/artifact.json').exists())
                self.call('revoke', state='REVOKED')
                self.submit('start', 'healthy', 'retry', reason='REVOKED')

    def test_unknown_reconciles_original_operation_once_across_restarts(self):
        self.onboard('parcel')
        result = self.submit('start', 'lost', 'first', state='UNKNOWN')
        self.assertEqual(result, self.submit('start', 'lost', 'first', entry='ci', state='UNKNOWN'))
        self.submit('start', 'other', 'first', reason='REQUEST_CONFLICT')
        self.submit('resume', 'lost', 'second', reason='RECONCILE_REQUIRED')
        self.submit('start', 'other', 'third', reason='RECONCILE_REQUIRED')
        receipt = (self.root / 'work/lost/original.json').read_bytes()
        self.assertEqual(json.loads(receipt)['operationId'], result['operationId'])
        self.submit('reconcile', 'lost', 'recover', state='READY')
        self.submit('resume', 'lost', 'finish', state='PASS')
        events = self.evidence('lost')['events']
        self.assertEqual([e['dispatch']['job'] for e in events if 'dispatch' in e], neutral.plan('parcel')['jobs'])
        self.assertEqual((self.root / 'work/lost/original.json').read_bytes(), receipt)

    def test_cross_project_and_ambient_authority_fail_closed(self):
        self.onboard('parcel')
        other_grant = self.grant
        self.onboard('relay')
        self.call('status', '--run', 'foreign', '--grant', other_grant, reason='GRANT_SCOPE')
        self.submit('start', 'stale', 'stale', protect='0'*64, reason='PROTECTION_DRIFT')
        self.assertFalse((self.root / 'work/stale').exists())
        (self.root / 'work/release').write_bytes(b'go')
        self.submit('start', 'holder-relay', 'isolated', state='PASS')
        evidence = self.evidence('holder-relay')
        first = evidence['events'][2]['response']['result']
        self.assertEqual(first['crossProject'], dict(target='parcel', reference='DENIED', write='DENIED'))
        self.assertFalse((self.base / 'parcel/work/forbidden').exists())
        self.assertFalse(any((self.base / 'parcel/work').iterdir()))
        # Re-run the read-only describe probe with a clean environment, then
        # isolate each forbidden input so a blanket exit cannot pass the test.
        request = evidence['registration']['describe']['request']
        work = str(self.root / 'work')
        for extra, project in [({}, 'relay'), ({'HTTPS_PROXY':'blocked.invalid'}, 'relay'),
                               ({'GITHUB_TOKEN':'never-forward'}, 'relay'), ({}, 'parcel')]:
            probe = subprocess.run([sys.executable, '-IB', 'adapter.py'], cwd=self.root, timeout=5,
                                   env=dict(HOME=work, TMPDIR=work, PATH='/usr/bin:/bin', **extra),
                                   input=canonical(dict(request, projectId=project)), capture_output=True)
            if extra or project != 'relay':
                self.assertEqual((probe.returncode, probe.stdout), (2, b''))
            else:
                self.assertEqual(json.loads(probe.stdout), evidence['registration']['describe']['response'])
        path = self.root / 'source/contract.json'
        path.write_bytes(b'{}')
        self.submit('start', 'changed', 'drift', reason='BINDING_DRIFT')
        self.assertFalse((self.root / 'work/changed').exists())


if __name__ == '__main__':
    unittest.main()
