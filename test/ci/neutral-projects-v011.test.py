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

    def onboard(self, project, *, lifetime=300):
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
        self.expiry = int(time.time()) + lifetime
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

    def blocked_relay(self, op, run):
        # A terminal BLOCKED job has its reason in the adapter observation,
        # not the outer controller summary used for a rejected CLI request.
        args = [sys.executable, '-IB', CONTROLLER, op, '--home', self.home, '--project', 'relay',
                '--grant', self.grant, '--run', run]
        if op != 'evidence':
            args.extend(['--entry', 'project', '--protection-digest', self.protection,
                         '--request-id', 'req-' + run])
        proc = subprocess.run(args, cwd=self.base, env=self.poisoned, capture_output=True, timeout=30)
        self.assertEqual((proc.returncode, proc.stderr), (1, b''))
        self.assertNotIn(b'never-forward', proc.stdout)
        row = json.loads(proc.stdout)
        self.assertEqual((row['state'], row['runId']), ('BLOCKED', run))
        self.assertIs(row['releaseAuthorized'], False)
        self.assertIsNone(row['operationId'])
        return row

    def relay_measure(self, run, revision, jobs, state, reason=None):
        if state == 'BLOCKED':
            result = self.blocked_relay('start', run)
            events = self.blocked_relay('evidence', run)['events']
        else:
            result = self.submit('start', run, 'req-' + run, state=state)
            events = self.evidence(run, state)['events']
        commit = self.git(self.root, 'rev-parse', revision).decode().strip()
        plan = events[0]['plan']['response']['result']
        expected = [dict(id=job, action='execute') for job in jobs]
        expected.extend([dict(id='verify', action='verify'), dict(id='download', action='readback'),
                         dict(id='clean', action='cleanup')])
        self.assertEqual(plan['jobs'], expected)
        self.assertIn(commit, plan['rationale'])
        self.assertEqual(result['planDigest'], sha(canonical(plan)))
        sent = [e['dispatch'] for e in events if 'dispatch' in e]
        observed = [e for e in events if 'response' in e]
        self.assertEqual([e['request'] for e in observed], sent)
        self.assertEqual([r['job'] for r in sent], expected if state == 'PASS' else expected[:-2])
        self.assertEqual(len({r['operationId'] for r in sent}), len(sent))
        folder = self.root / 'work' / run
        native_pids, actual = set(), {}
        for job, event in zip(jobs, observed):
            response = event['response']
            # A successful measurement can contain a real failing business verdict.
            self.assertEqual(response['status'], 'PASS')
            rec = response['result']['native']
            self.assertEqual((rec['job'], rec['sourceCommit'], rec['runId']), (job, commit, run))
            self.assertEqual(rec['operationId'], event['request']['operationId'])
            self.assertEqual((folder / (job + '.json')).read_bytes(), canonical(rec))
            self.assertEqual(response['result']['evidenceSha256'], sha(canonical(rec)))
            self.assertTrue(event['startMs'] <= rec['startMs'] < rec['endMs'] <= event['endMs'])
            self.assertGreater(rec['pid'], 0)
            self.assertNotEqual(rec['pid'], event['adapterPid'])
            self.assertNotIn(rec['pid'], native_pids)
            native_pids.add(rec['pid'])
            failed = (revision, job) in (('broken', 'route'), ('injected', 'west'))
            actual[job] = 'FAIL' if failed else 'PASS'
            self.assertEqual(rec['results'], {job: actual[job]})
            self.assertEqual(rec['exitCode'], int(failed))
            self.assertEqual(rec['outputSha256'], sha(canonical(rec['results'])))
        verify = observed[len(jobs)]['response']
        self.assertEqual(verify['status'], state)
        verdict = verify['result']
        self.assertIs(verdict['businessPassed'], state == 'PASS')
        self.assertEqual(verdict.get('reason'), reason)
        self.assertEqual(verdict['failed'], [j for j in jobs if actual[j] == 'FAIL'])
        submitted = dict(actual)
        if reason == 'MISSING_RESULT':
            del submitted['west']
            self.assertEqual(verdict['missing'], ['west'])
        if reason == 'MISSED_FAILURE':
            self.assertEqual(verdict['missed'], ['west'])
        self.assertEqual(verdict['results'], submitted)
        self.assertEqual((folder / 'results.json').read_bytes(), canonical(submitted))
        self.assertEqual(verdict['evidenceSha256'], sha(canonical(submitted)))
        if state == 'PASS':
            self.assertEqual(observed[-2]['response']['result']['readback'], verdict['evidenceSha256'])
            self.assertIs(observed[-1]['response']['result']['clean'], True)
        else:
            self.assertEqual(result['completed'], len(jobs))

    def test_relay_component_and_history_measure_all_selected_jobs_before_verdict(self):
        self.onboard('relay')
        for run, revision, jobs in (
                ('eq04-baseline', 'broken', ['route', 'health', 'west']),
                ('eq04-selected', 'broken', ['route']),
                ('eq04-alternate', 'broken', ['route', 'health']),
                ('eq04-control-full', 'injected', ['route', 'health', 'west']),
                ('eq17-baseline', 'broken', ['route', 'health']),
                ('eq17-selected', 'broken', ['route']),
                ('eq17-injected', 'injected', ['west'])):
            with self.subTest(run=run):
                self.relay_measure(run, revision, jobs, 'FAIL', 'BUSINESS_REJECTED')
        self.relay_measure('eq17-repaired-1234abcd', 'fixed', ['route', 'health'], 'PASS')
        # The selected route is green, but the west fault on that revision remains real.
        self.relay_measure('eq04-control-selected', 'injected', ['route'], 'BLOCKED', 'MISSED_FAILURE')

    def test_relay_dependency_obligation_and_zero_hit_guards(self):
        self.onboard('relay')
        for run in ('eq05-unresolved', 'eq06-incomplete-plan', 'eq17-zero-hit', 'eq04-unregistered'):
            with self.subTest(run=run):
                self.submit('start', run, 'req-' + run, reason='PLAN_REJECTED')
                self.call('status', '--run', run, '--grant', self.grant, reason='RUN_REQUIRED')
                self.assertFalse(any((self.root / 'work').iterdir()))
        self.relay_measure('eq05-shared', 'fixed', ['route', 'west'], 'PASS')
        self.relay_measure('eq06-valid', 'fixed', ['route', 'health', 'west'], 'PASS')
        self.relay_measure('eq06-incomplete-results', 'fixed', ['route', 'health', 'west'],
                           'BLOCKED', 'MISSING_RESULT')

    def test_relay_failed_measurement_cannot_be_overwritten_with_success(self):
        self.onboard('relay')
        for run, forge_native in [('eq04-selected', False), ('eq04-selected-deadcafe', True)]:
            with self.subTest(run=run):
                self.call('start', '--grant', self.grant, '--run', run, '--entry', 'project', '--step',
                          '--protection-digest', self.protection, '--request-id', 'step-' + run, state='READY')
                folder = self.root / 'work' / run
                original = (folder / 'route.json').read_bytes()
                self.assertEqual(json.loads(original)['results'], {'route': 'FAIL'})
                success = {'route': 'PASS'}
                (folder / 'results.json').write_bytes(canonical(success))
                if forge_native:
                    # Even internally consistent replacement bytes contradict the pinned routing inputs.
                    replacement = dict(json.loads(original), results=success, exitCode=0,
                                       outputSha256=sha(canonical(success)))
                    (folder / 'route.json').write_bytes(canonical(replacement))
                self.blocked_relay('resume', run)
                events = self.blocked_relay('evidence', run)['events']
                self.assertEqual([e['dispatch']['action'] for e in events if 'dispatch' in e], ['execute', 'verify'])
                self.assertEqual(events[-1]['response']['result']['reason'], 'RESULT_DRIFT')
                self.assertIs(events[-1]['response']['result']['businessPassed'], False)
                self.assertEqual(canonical(events[2]['response']['result']['native']), original)

    def test_relay_replacing_broken_branch_with_fixed_is_rejected_before_dispatch(self):
        self.onboard('relay')
        heads = self.root / 'repository.git/refs/heads'
        self.assertNotEqual((heads / 'broken').read_bytes(), (heads / 'fixed').read_bytes())
        (heads / 'broken').write_bytes((heads / 'fixed').read_bytes())
        self.submit('start', 'eq17-baseline', 'substituted', reason='PLAN_REJECTED')
        self.call('status', '--run', 'eq17-baseline', '--grant', self.grant, reason='RUN_REQUIRED')
        self.assertFalse(any((self.root / 'work').iterdir()))

    def start_step(self, run, request, entry='project'):
        proc = subprocess.Popen([sys.executable, '-IB', CONTROLLER, 'start', '--home', self.home,
                                 '--project', self.project, '--grant', self.grant, '--run', run,
                                 '--entry', entry, '--request-id', request, '--step',
                                 '--protection-digest', self.protection], cwd=self.base,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.poisoned)
        def close():
            if proc.poll() is None:
                proc.terminate()
            proc.communicate(timeout=10)
        self.addCleanup(close)
        return proc

    def wait_marker(self, path, process=None):
        deadline = time.monotonic() + 10
        while not path.is_file() or not path.stat().st_size:
            if process and process.poll() is not None:
                self.fail(process.communicate(timeout=2))
            self.assertLess(time.monotonic(), deadline, path.name)
            time.sleep(.02)
        return path.read_bytes()

    def wait_step(self, proc):
        out, err = proc.communicate(timeout=15)
        self.assertEqual((proc.returncode, err), (0, b''), out)
        row = json.loads(out)
        self.assertEqual((row['state'], row['completed'], row['releaseAuthorized']), ('READY', 1, False))
        return row

    def assert_single_pipeline(self, run):
        events = self.evidence(run)['events']
        jobs = [e['dispatch'] for e in events if 'dispatch' in e]
        self.assertEqual([o['job'] for o in jobs], neutral.plan('relay')['jobs'])
        self.assertEqual(len(set(o['operationId'] for o in jobs)), len(jobs))
        self.assertEqual({o['runId'] for o in jobs}, {run})
        self.assertEqual(jobs[0]['operationId'],
                         json.loads((self.root / 'work' / run / 'original.json').read_bytes())['operationId'])
        self.call('revoke', state='REVOKED')
        return events

    def test_relay_disconnect_leaves_python_running_and_next_step_waits(self):
        self.onboard('relay')
        neutral.generate(self.base / 'parcel', 'parcel')
        (self.base / 'parcel/work').mkdir(mode=0o700)
        work, run = self.root / 'work', 'holder-eq09'
        worker = self.start_step(run, 'offline')
        operation = self.wait_marker(work / 'active', worker).decode()
        # This read-only host client exits before the independent worker finishes.
        before = self.call('status', '--run', run, '--grant', self.grant, state='UNKNOWN')
        self.assertEqual(before['operationId'], operation)
        self.assertIsNone(worker.poll())
        (work / 'release').write_bytes(b'go')
        first = self.wait_step(worker)
        pending = self.evidence(run, 'READY')
        self.assertEqual([e['dispatch']['action'] for e in pending['events'] if 'dispatch' in e], ['execute'])
        self.assertEqual(pending['planDigest'], first['planDigest'])
        self.assertTrue((work / run / 'artifact.json').is_file())
        self.submit('resume', run, 'reconnected', state='PASS')
        self.assert_single_pipeline(run)

    def test_relay_controller_death_reattaches_to_live_project_job(self):
        self.onboard('relay')
        neutral.generate(self.base / 'parcel', 'parcel')
        (self.base / 'parcel/work').mkdir(mode=0o700)
        work, run = self.root / 'work', 'holder-eq10'
        worker = self.start_step(run, 'first')
        operation = self.wait_marker(work / 'active', worker).decode()
        before = self.evidence(run, 'UNKNOWN')
        self.assertEqual(before['operationId'], operation)
        self.assertEqual(before['events'][-1]['dispatch']['operationId'], operation)
        # Stop only our child controller. The sandboxed project process is in
        # its own process group and still owns the original target operation.
        worker.kill()
        worker.communicate(timeout=5)
        self.assertLess(worker.returncode, 0)
        (work / 'release').write_bytes(b'go')
        receipt = self.wait_marker(work / run / 'original.json')
        self.assertEqual(json.loads(receipt)['operationId'], operation)
        self.submit('resume', run, 'no-retry', reason='RECONCILE_REQUIRED')
        status = self.submit('reconcile', run, 'attach', state='READY')
        self.assertEqual(status['completed'], 1)
        self.assertEqual(status['planDigest'], before['planDigest'])
        self.submit('resume', run, 'continued', state='PASS')
        events = self.assert_single_pipeline(run)
        self.assertEqual(events[:len(before['events'])], before['events'])
        self.assertEqual((work / run / 'original.json').read_bytes(), receipt)

    def test_relay_project_owns_one_retry_for_busy_target(self):
        self.onboard('relay')
        work, run = self.root / 'work', 'eq11-owned'
        target = work / (run + '.target')
        target.write_bytes(b'occupied')
        proc = self.start_step(run, 'authorized')
        failure = json.loads(self.wait_marker(work / (run + '.failure'), proc))
        option = dict(pipeline=run, job='check', retries=1)
        self.assertEqual(failure['option'], option)
        self.assertEqual(failure['reason'], 'LOCAL_TARGET_BUSY')
        self.assertEqual(target.read_bytes(), b'occupied')
        with self.assertRaisesRegex(ValueError, 'EXPIRED'):
            neutral.issue_retry(work, option, int(time.time()) - 1)
        until = int(time.time()) + 30
        with self.assertRaisesRegex(ValueError, 'INVALID_OPTION'):
            neutral.issue_retry(work, dict(option, retries=2), until)
        target.unlink()
        permit = neutral.issue_retry(work, option, until)
        self.wait_step(proc)
        with self.assertRaisesRegex(ValueError, 'ALREADY_DECIDED'):
            neutral.issue_retry(work, option, until)
        self.assertEqual((work / (run + '.consumed')).read_bytes(), canonical(permit))
        self.assertEqual(json.loads((work / (run + '.recovered')).read_bytes()),
                         dict(attempts=['LOCAL_TARGET_BUSY', 'COMPLETED'], option=option,
                              authorized=sha(canonical(option))))
        self.submit('resume', run, 'finish', state='PASS')
        events = self.assert_single_pipeline(run)
        self.assertEqual(events[1]['dispatch']['operationId'], failure['operationId'])
        self.assertEqual(json.loads((work / (run + '.failure')).read_bytes()), failure)

    def test_relay_retry_rejects_bad_grants_changed_failure_and_exhaustion(self):
        self.onboard('relay')
        work = self.root / 'work'
        for mode in ('invalid','array','changed','occupied'):
            with self.subTest(mode=mode):
                run = 'eq11-' + mode
                target = work / (run + '.target')
                target.write_bytes(b'occupied')
                proc = self.start_step(run, 'busy-' + mode)
                path = work / (run + '.failure')
                failure = self.wait_marker(path, proc)
                if mode == 'occupied':
                    neutral.issue_retry(work, json.loads(failure)['option'], int(time.time()) + 30)
                else:
                    raw = b'[]' if mode == 'array' else b'bad grant'
                    if mode == 'changed':
                        raw = canonical(dict(option=sha(canonical(json.loads(failure)['option'])),
                                             failure=sha(failure), expires=int(time.time()) + 30))
                        path.write_bytes(b'{}')
                    stage = self.root / '.evopilot' / (run + '.permit')
                    stage.mkdir(mode=0o700)
                    (stage / 'tmp').write_bytes(raw)
                    (stage / 'tmp').rename(stage / 'grant')
                out, err = proc.communicate(timeout=15)
                self.assertEqual((proc.returncode, err), (1, b''), out)
                if mode == 'occupied':
                    evidence = self.evidence(run, 'FAIL')
                    self.assertEqual(evidence['events'][-1]['response']['result']['reason'], 'RETRY_EXHAUSTED')
                else:
                    evidence = self.blocked_relay('evidence', run)
                    self.assertEqual(evidence['events'][-1]['response']['result']['reason'], 'INVALID_DECISION')
                    self.assertFalse((work / (run + '.consumed')).exists())
                self.assertEqual(target.read_bytes(), b'occupied')
                self.assertFalse((work / (run + '.recovered')).exists())
                self.assertEqual(sum('dispatch' in e for e in evidence['events']), 1)

    def test_relay_unknown_held_until_independent_original_readback(self):
        self.onboard('relay')
        run = 'lost-eq12'
        lost = self.submit('start', run, 'first', state='UNKNOWN')
        original = self.root / 'work' / run / 'original.json'
        outside = self.base / 'retained'
        original.rename(outside)
        first = self.submit('reconcile', run, 'not-visible', entry='ci', state='UNKNOWN')
        self.assertEqual(first['operationId'], lost['operationId'])
        self.submit('resume', run, 'retry', reason='RECONCILE_REQUIRED')
        self.assertEqual(self.submit('start', run, 'first', entry='ci', state='UNKNOWN'), lost)
        outside.rename(original)
        self.submit('reconcile', run, 'visible', state='READY')
        self.submit('resume', run, 'done', state='PASS')
        events = self.assert_single_pipeline(run)
        probes = [e['response']['result'] for e in events if e.get('request', {}).get('action') == 'reconcile']
        self.assertEqual([p['state'] for p in probes], ['UNKNOWN','COMPLETE'])
        self.assertEqual(probes[-1]['receipt'], json.loads(original.read_bytes()))

    def test_relay_two_concurrent_entries_share_a_receipt_across_restarts(self):
        self.onboard('relay')
        neutral.generate(self.base / 'parcel', 'parcel')
        (self.base / 'parcel/work').mkdir(mode=0o700)
        work, run = self.root / 'work', 'holder-eq15'
        first = self.start_step(run, 'one')
        self.wait_marker(work / 'active', first)
        other = self.start_step(run, 'one', 'ci')
        self.submit('start', run, 'one', reason='REQUEST_CONFLICT')
        self.assertIsNone(first.poll())
        self.assertIsNone(other.poll())
        (work / 'release').write_bytes(b'go')
        result = self.wait_step(first)
        self.assertEqual(result, self.wait_step(other))
        self.submit('resume', run, 'next', state='PASS')
        self.assertEqual(result, self.wait_step(self.start_step(run, 'one')))
        self.submit('start', run, 'one', entry='ci', reason='REQUEST_CONFLICT')
        self.assert_single_pipeline(run)

    def test_relay_ci_and_project_cannot_bypass_protection(self):
        self.onboard('relay', lifetime=7)
        work, run = self.root / 'work', 'eq16-denied'
        target = work / 'protected'
        target.write_bytes(b'original')
        template = self.root / '.evopilot/pipeline.yaml'
        original = template.read_bytes()
        forged = self.home / 'fabricated.grant'
        forged.write_bytes(b'0' * 32)
        forged.chmod(0o600)
        for entry in ('ci', 'project'):
            common = ['--entry', entry, '--run', run, '--protection-digest', self.protection]
            self.call('start', *common, '--grant', self.grant, reason='REQUEST_ID_REQUIRED')
            self.call('start', *common, '--grant', forged, '--request-id', 'fake', reason='GRANT_SCOPE')
            self.submit('start', run, 'drift', entry=entry, protect='0'*64, reason='PROTECTION_DRIFT')
            try:
                template.write_bytes(canonical(dict(json.loads(original), sourceCommit='0'*40)))
                changed = self.call('start', *common, '--grant', self.grant,
                                    '--request-id', 'template', state='BLOCKED', reason='IDENTITY_MISMATCH')
                self.assertNotIn('receiptId', changed)
            finally:
                template.write_bytes(original)
        time.sleep(max(0, self.expiry - time.time() + .05))
        for entry in ('ci','project'):
            self.submit('start', run, 'expired', entry=entry, reason='EXPIRED')
        self.assertEqual(list(work.iterdir()), [target])
        self.assertEqual(target.read_bytes(), b'original')
        import sqlite3
        from contextlib import closing
        ledger = self.home / 'relay/journal.sqlite3'
        with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
            for table in ('client_requests', 'events', 'runs', 'monitor'):
                self.assertEqual(db.execute('SELECT count(*) FROM ' + table).fetchone(), (0,))
        self.call('revoke', state='REVOKED')

    def docs_reference(self, revision):
        # Independent Git read and direct project tools, never adapter outputs.
        checkout = self.base / revision
        checkout.mkdir(mode=0o700)
        head = self.git(self.root, 'rev-parse', revision).strip().decode()
        for name in self.info['inputs']:
            (checkout / name).write_bytes(self.git(self.root, 'show', head + ':' + name))
        generated = subprocess.run([sys.executable, '-IB', 'build_manifest.py'], cwd=checkout, env=self.clean,
                                   capture_output=True, timeout=5, check=True).stdout
        self.assertEqual(generated, self.git(self.root, 'show', 'derived:manifest.json'))
        before = (checkout / 'manifest.json').read_bytes()
        self.assertEqual(before != generated, revision == 'single')
        docs = (checkout / 'README.md').read_bytes()
        self.assertTrue(docs.startswith(b'# Relay\n'))
        files = {'README.md': sha(docs)}
        output = {'manifest': generated, 'docs': docs}
        if revision == 'derived':
            native = subprocess.run([sys.executable, '-IB', 'test_policy.py', 'Policy'], cwd=checkout,
                                    env=self.clean, capture_output=True, timeout=5, check=True)
            self.assertIn(b'Ran 1 test', native.stderr)
            self.assertTrue(native.stderr.rstrip().endswith(b'\nOK'))
            original = json.loads(self.git(self.root, 'show', 'main:manifest.json'))
            self.assertEqual(json.loads(before)['protected'], original['protected'])
            self.assertEqual(json.loads(before)['owner'], original['owner'])
            output['policy'] = generated
            files['manifest.json'] = sha(generated)
        branches = {}
        for branch in ('main','work'):
            pointer = self.base / (revision + '-' + branch)
            pointer.write_text(head)
            commit = pointer.read_text()
            observed = {k:sha(self.git(self.root, 'show', commit + ':' + k)) for k in files}
            self.assertEqual(observed, files)
            branches[branch] = dict(commit=commit, files=observed)
        output['readback'] = canonical(branches)
        return output

    def test_relay_docs_stale_then_maintenance_baseline_and_isolated_promotion(self):
        self.onboard('relay')
        direct = {rev:self.docs_reference(rev) for rev in ('single','derived')}
        declarations = neutral.relay()
        package = canonical({k:(self.base / 'derived' / k).read_bytes().hex()
                             for k in ('contract.json','release_lifecycle.py','routes.json')})
        counts = {}
        for mode in ('single','maintenance','baseline','release'):
            run = 'eq03-' + mode
            single = mode == 'single'
            revision = 'single' if single else 'derived'
            head = declarations['change'][revision]
            if mode == 'release':
                subject = canonical(dict(schema='relay-local-promotion/v1', projectId='relay', runId=run,
                                         sourceCommit=head, artifactSha256=sha(package)))
                (self.root / '.evopilot' / (run + '.approval')).write_bytes(subject)
            expected = ['manifest','docs','readback'] if single else declarations['plans'][mode]
            state = 'FAIL' if single else 'PASS'
            self.submit('start', run, 'req-' + run, state=state)
            events = self.evidence(run, state)['events']
            sent = [e['dispatch'] for e in events if 'dispatch' in e]
            observed = [e for e in events if 'response' in e]
            self.assertEqual([e['request'] for e in observed], sent)
            self.assertEqual([q['job']['id'] for q in sent if q['action'] in ('execute','promote','readback')], expected)
            rows = [e['response']['result']['native'] for e in observed if 'native' in e['response']['result']]
            self.assertEqual([r['job'] for r in rows], expected)
            counts[mode] = len(rows)
            folder = self.root / 'work' / run
            for row in rows:
                job = row['job']
                self.assertEqual((row['head'], row['exitCode']), (head, int(single and job == 'manifest')))
                self.assertEqual((folder / (job + '.json')).read_bytes(), canonical(row))
                output = (folder / (job + '.out')).read_bytes()
                self.assertEqual(sha(output), row['outputSha256'])
                if job in direct[revision]:
                    self.assertEqual(output, direct[revision][job])
                if job == 'offline-policy' and mode == 'maintenance':
                    self.assertEqual((row['tests'], row['skipped']), (1, 0))
            if single:
                self.assertEqual(rows[0]['reasons'], ['STALE_README'])
                self.assertEqual(observed[-1]['response']['result']['reason'], 'STALE_README')
            else:
                self.assertIs(observed[-1]['response']['result']['clean'], True)
            self.assertFalse((folder / 'candidate').exists())
            self.assertEqual((folder / 'promoted').exists(), mode == 'release')
            if mode == 'release':
                self.assertEqual((folder / 'promoted').read_bytes(), package)
                self.assertEqual([q['action'] for q in sent][-4:], ['verify','promote','readback','cleanup'])
                promoted, = [e for e in observed if e['request']['job']['id'] == 'promote']
                self.assertEqual(promoted['response']['result']['approvalSha256'], sha(subject))
        self.assertLess(counts['maintenance'], counts['baseline'])
        self.assertLess(counts['baseline'], counts['release'])
        self.assertEqual((self.root / 'work/eq03-single/manifest.out').read_bytes(), direct['derived']['manifest'])

    def test_relay_docs_blocks_unapproved_release_unknown_intent_and_changed_inputs(self):
        self.onboard('relay')
        for run in ('eq03-release','eq03-unknown','eq03-release-deadbeef','eq03-maintenance'):
            if run.endswith('deadbeef'):
                (self.root / '.evopilot' / (run + '.approval')).write_bytes(b'{}')
            if run.endswith('maintenance'):
                heads = self.root / 'repository.git/refs/heads'
                (heads / 'derived').write_bytes((heads / 'single').read_bytes())
            self.submit('start', run, 'req-' + run, reason='PLAN_REJECTED')
            self.call('status', '--run', run, '--grant', self.grant, reason='RUN_REQUIRED')
            self.assertFalse(any((self.root / 'work').iterdir()))

    def test_relay_docs_verify_and_cleanup_reject_receipt_drift(self):
        self.onboard('relay')
        for index, field in enumerate(('tests','skipped','status','specification','branches','output')):
            with self.subTest(field=field):
                run = 'eq03-maintenance-%08x' % index
                readback = field in ('branches','output')
                args = ['--grant', self.grant, '--run', run, '--entry', 'project',
                        '--protection-digest', self.protection]
                for step in range(6 if readback else 4):
                    self.call('resume' if step else 'start', *args, '--step',
                              '--request-id', run + '-' + str(step), state='READY')
                base = self.root / 'work' / run / ('readback' if readback else 'offline-policy')
                path = base.with_suffix('.json')
                row = json.loads(path.read_bytes())
                if readback:
                    row['branches']['work']['commit'] = self.info['sourceCommit']
                    if field == 'output':
                        data = canonical(row['branches'])
                        base.with_suffix('.out').write_bytes(data)
                        row['outputSha256'] = sha(data)
                elif field == 'specification':
                    del row[field]
                else:
                    row[field] = dict(tests=0, skipped=1, status='SKIPPED')[field]
                path.write_bytes(canonical(row))
                self.blocked_relay('resume', run)
                obs = self.blocked_relay('evidence', run)['events'][-1]
                self.assertEqual(obs['request']['action'], 'cleanup' if readback else 'verify')
                self.assertEqual(obs['response']['result']['reason'], 'DOCUMENTATION_DRIFT')

    def test_relay_protected_delivery_and_rollback(self):
        self.onboard('relay')
        info = self.info
        commit = info['sourceCommit']
        policy = self.root/'delivery-v1'
        policy.mkdir(mode=0o700)
        stages = 'local branch-ci candidate acceptance merge promote readback cleanup'.split()
        branch = dict(branch='version', sourceCommit=commit)
        subject = dict(branch, target='main', build='relay-' + commit[:16], candidate=info['artifactSha256'])
        package = dict(build=subject['build'], name='artifact.json', package=subject['candidate'])
        release = canonical(dict(commit=commit, tag='v1', **package))
        delivered = dict(candidate=package['package'], docs=info['inputs']['README.md'],
                         companion=info['inputs']['release_lifecycle.py'], release=sha(release))
        grants = {key:sha(canonical(dict(action=key, **record))) for key,record in (
                  ('branch-ci', branch), ('merge', subject), ('promote', dict(subject, manifest=delivered)))}
        expected = dict(stages=stages, subject=subject, grants=grants, deliverables=delivered)
        ref = sha((commit + '\n').encode())
        targets = dict(main=ref, tag=ref, release=sha(release), download=package['package'],
                       docs=delivered['docs'], companion=delivered['companion'])

        def delivery_step(run, job, state):
            op = 'start' if job == 'local' else 'resume'
            args = [sys.executable, '-IB', CONTROLLER, op, '--home', self.home, '--project', 'relay',
                    '--grant', self.grant, '--run', run, '--entry', 'project', '--step',
                    '--protection-digest', self.protection, '--request-id', run + '-' + job]
            proc = subprocess.run(args, cwd=self.base, env=self.poisoned, capture_output=True, timeout=30)
            self.assertEqual(proc.stderr, b'')
            self.assertNotIn(b'never-forward', proc.stdout)
            row = json.loads(proc.stdout)
            self.assertEqual((proc.returncode, row['state']), (int(state in ('BLOCKED','FAIL')),state), row)
            self.assertIs(row['releaseAuthorized'], False)
            return row

        for run, deny in [('eq01-normal',None), *(('eq01-no-' + key,key) for key in grants),
                          ('eq01-stale','merge'), ('eq13-normal',None), ('eq13-replace','promote'),
                          ('eq13-wrong','promote'),
                          ('eq14-normal',None), ('eq14-docs','readback'), ('eq14-package','readback'),
                          ('eq14-missing','readback'), ('eq14-alternates','readback')]:
            with self.subTest(run=run):
                (policy/run).mkdir(mode=0o700)
                folder = self.root/'work'/run
                store, repo = folder/'store', folder/'repository.git'
                row = delivery_step(run, 'local', 'READY')
                plan = self.evidence(run, 'READY')['events'][0]['plan']['response']['result']
                self.assertEqual(json.loads(plan['rationale']), expected)
                self.assertEqual(row['planDigest'], sha(canonical(plan)))
                self.assertEqual([j['id'] for j in plan['jobs']], stages)
                self.assertEqual([j['action'] for j in plan['jobs']],
                                 'execute execute execute verify verify promote readback cleanup'.split())
                outcome = 'PASS'
                approvals = {}
                observed = targets.copy()
                for job in stages[1:-1]:
                    if job in grants and not (run.startswith('eq01-no-') and job == deny):
                        record = dict(action=job, digest=grants[job], runId=run, planDigest=row['planDigest'])
                        if job == 'promote':
                            record['packageDigest'] = sha(canonical(package))
                            if run == 'eq13-wrong':
                                record['packageDigest'] = sha(canonical(dict(package, build='other')))
                        if run == 'eq01-stale' and job == deny:
                            record['runId'] = 'eq01-normal'
                        (policy/run/job).write_bytes(canonical(record))
                        approvals[job] = record
                    if job == deny:
                        outcome = 'BLOCKED'
                        if run == 'eq13-replace':
                            (folder/'artifact.json').write_bytes(b'unaccepted replacement')
                        if run == 'eq14-missing':
                            (store/'README.md').unlink()
                        elif run == 'eq14-alternates':
                            (repo/'objects/info/alternates').write_bytes(b'wrong')
                        elif job == 'readback':
                            outcome = 'FAIL'
                            name, key = ('README.md','docs') if run == 'eq14-docs' else ('artifact.json','download')
                            (store/name).write_bytes(b'drift')
                            observed[key] = sha(b'drift')
                    row = delivery_step(run, job, outcome if job == deny else 'READY')
                    if job == deny:
                        self.assertEqual(row['cleanupState'], 'REQUIRED')
                        if job != 'readback':
                            self.assertFalse(store.exists())
                            self.assertFalse((repo/'refs/tags/v1').exists())
                        if job in ('branch-ci','merge'):
                            self.assertFalse((repo/'refs/heads/main').exists())
                        if job == 'branch-ci':
                            self.assertFalse((repo/'refs/heads/version').exists())
                            self.assertFalse((folder/'build.json').exists())
                        break
                    if job in ('branch-ci','merge','promote'):
                        name = {'branch-ci':'version','merge':'main','promote':'v1'}[job]
                        self.assertEqual(self.git(folder, 'rev-parse', name).decode().strip(), commit)
                    if job == 'acceptance':
                        self.assertEqual(sha((folder/'artifact.json').read_bytes()), package['package'])
                    if job == 'promote':
                        self.git(folder, 'fsck', '--strict')
                        self.assertEqual((store/'artifact.json').read_bytes(), (folder/'artifact.json').read_bytes())
                        self.assertEqual((store/'release.json').read_bytes(), release)
                        for file in ('README.md','release_lifecycle.py'):
                            self.assertEqual((store/file).read_bytes(), self.git(folder, 'show', 'v1:' + file))
                if job == 'readback' and outcome != 'BLOCKED':
                    self.assertEqual(sha((folder/'download.json').read_bytes()), observed['download'])
                    self.assertFalse(os.path.samefile(folder/'download.json', store/'artifact.json'))
                final = delivery_step(run, 'cleanup', outcome)
                self.assertFalse(folder.exists())
                if deny:
                    self.assertEqual(final['cleanupState'], 'PASS')
                evidence = self.blocked_relay('evidence', run) if outcome == 'BLOCKED' else self.evidence(run, outcome)
                sent = [e['dispatch'] for e in evidence['events'] if 'dispatch' in e]
                replies = [e for e in evidence['events'] if 'response' in e]
                self.assertEqual(sent, [e['request'] for e in replies])
                self.assertEqual([r['job']['id'] for r in sent], stages[:stages.index(job)+1] + ['cleanup'])
                self.assertEqual(len({r['operationId'] for r in sent}), len(sent))
                for request, event in zip(sent,replies):
                    response = event['response']
                    facts = response['result']['native']
                    name = request['job']['id']
                    self.assertEqual((facts['stage'],facts['runId'],facts['operationId']), (name,run,request['operationId']))
                    if response['status'] == 'PASS':
                        self.assertEqual(response['result']['evidenceSha256'], sha(canonical(facts)))
                    if name in grants and response['result'].get('reason') != 'MISSING_APPROVAL':
                        self.assertEqual(facts['approval'], approvals[name])
                    if name == 'branch-ci' and name != deny:
                        self.assertEqual(facts['protected'], branch)
                        self.assertEqual(facts['outputSha256'], package['package'])
                    if name == 'candidate':
                        self.assertEqual(facts['candidate'], package)
                    if name == 'merge' and name != deny:
                        self.assertEqual(facts['merged'], subject)
                    if name == 'acceptance':
                        self.assertEqual(facts['accepted'], package)
                    if name == 'promote' and deny != 'promote':
                        self.assertEqual((facts['promoted'], facts['published']), (sha(canonical(package)), delivered))
                    if name == 'readback' and outcome != 'BLOCKED':
                        self.assertEqual((facts['observed'],facts['digest']), (observed,sha(canonical(observed))))
                    if name == 'cleanup':
                        self.assertEqual((facts['rollback'],facts['residual']), ('restore-empty',[]))
                if deny:
                    failed = replies[-2]['response']['result']
                    reason = {'eq13-replace':'DIGEST_MISMATCH', 'eq14-docs':'READBACK_MISMATCH',
                              'eq14-missing':'DELIVERY_DRIFT','eq14-alternates':'DELIVERY_DRIFT',
                              'eq14-package':'READBACK_MISMATCH'}.get(run,'MISSING_APPROVAL')
                    self.assertEqual(failed['reason'], reason)
                    if run == 'eq13-replace':
                        self.assertEqual(failed['native']['submitted'], dict(package,package=sha(b'unaccepted replacement')))

    def reuse_projection(self, run):
        import sqlite3
        from contextlib import closing
        path = self.home / 'relay/journal.sqlite3'
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
            raw, data, binding, latest = db.execute(
                'SELECT m.data,r.data,b.binding,(SELECT MAX(seq) FROM events WHERE run=m.id) '
                'FROM monitor m JOIN runs r ON m.id=r.id CROSS JOIN registration b WHERE m.id=?',
                (run,)).fetchone()
        progress = json.loads(data)['monitor']
        self.assertEqual(progress['sequence'], latest)
        self.assertEqual(json.loads(raw), dict(schema='runtime-project-monitor/v1', runId=run, projectId='relay',
                         ledgerId=json.loads(binding)['ledgerId'], bindingDigest=sha(binding),
                         runDigest=sha(data), **progress))
        return progress

    def test_relay_reuse_references_only_the_original_clean_execution(self):
        self.onboard('relay')
        prior, run = 'eq07-source-0a1b2c3d', 'eq07-reuse-0a1b2c3d'
        self.submit('start', run, 'absent', reason='PLAN_REJECTED')
        self.submit('start', prior, 'measure', state='PASS')
        events = self.evidence(prior)['events']
        health = events[2]['response']['result']
        folder = self.root / 'work' / prior
        self.assertEqual(health['native']['results'], {'health':'PASS'})
        self.assertEqual(health['evidenceSha256'], sha((folder / 'health.json').read_bytes()))
        self.assertEqual(health['package'], self.info['artifactSha256'])
        self.assertFalse((folder / 'artifact.json').exists())
        self.assertEqual(health['package'], sha((folder / 'package.json').read_bytes()))
        original = json.loads((folder / 'source.json').read_bytes())
        self.assertEqual(original, dict(project='relay', package=health['package'], jobs=['health'], cleanup='CLEAN',
                         receipt=events[2]['request']['operationId'], expires=health['native']['endMs'] + 3600000))
        self.assertEqual(events[-1]['response']['result']['source'], original)
        self.submit('start', 'eq07-reuse', 'other-batch', reason='PLAN_REJECTED')
        seal = (folder / 'seal').read_bytes()
        self.assertEqual(seal, sha(canonical(original)).encode())
        (folder / 'seal').write_bytes(b'0' * 64)
        self.submit('start', run, 'drift', reason='PLAN_REJECTED')
        (folder / 'seal').write_bytes(seal)
        self.submit('start', run, 'reference', state='PASS')
        used = self.evidence(run)['events']
        self.assertEqual([e['dispatch']['job']['id'] for e in used if 'dispatch' in e],
                         ['route', 'verify', 'download', 'clean'])
        result = used[2]['response']['result']
        self.assertEqual(result['native']['results'], {'route':'PASS'})
        self.assertEqual(result['reuse'], [dict(runId=prior, jobId='health', evidenceSha256=health['evidenceSha256'])])
        self.assertEqual(result['source'], original)
        self.assertEqual(result['sealed'], sha(canonical(original)))
        self.assertLess(result['at'], original['expires'])
        self.assertEqual(self.reuse_projection(run)['reused'], 1)
        self.assertFalse((folder.parent / run / 'health.json').exists())
        self.assertEqual(self.evidence(prior)['events'], events)

    def test_relay_invalid_reuse_stops_before_dispatch(self):
        self.onboard('relay')
        self.submit('start', 'eq08-source', 'source', state='PASS')
        work = self.root / 'work'
        source = json.loads((work / 'eq08-source/source.json').read_bytes())
        failures = dict(project='WRONG_PROJECT', package='WRONG_PACKAGE', expired='EXPIRED',
                        cleanup='UNKNOWN_CLEANUP', tampered='TAMPERED', missing='MISSING_RECEIPT')
        for variant, reason in failures.items():
            with self.subTest(variant=variant):
                run = 'eq08-' + variant
                self.submit('start', run, 'req-' + run, reason='PLAN_REJECTED')
                self.call('status', '--grant', self.grant, '--run', run, reason='RUN_REQUIRED')
                self.assertFalse((work / run).exists())
                denial = json.loads((work / (run + '.rejected.json')).read_bytes())
                self.assertEqual((denial['request']['action'], denial['request']['runId']), ('plan', run))
                result = denial['result']
                self.assertEqual((result['source'], result['sealed'], result['reason']),
                                 (source, sha(canonical(source)), reason))
                attempt = result['attempt']
                field = dict(expired='expires', missing='receipt', tampered='seal').get(variant, variant)
                self.assertEqual(attempt, dict(source, **{field:attempt[field]}))
                self.assertNotEqual(attempt[field], source.get(field, result['sealed']))
                if variant == 'expired':
                    self.assertLessEqual(attempt['expires'], result['at'])
                if variant == 'missing':
                    self.assertIsNone(attempt['receipt'])

    def test_relay_monitor_five_states_on_one_protected_run(self):
        self.onboard('relay')
        self.submit('start', 'eq18-source', 'source', state='PASS')
        run = 'eq18-monitor'
        folder = self.root / 'work' / run
        args = ['--grant', self.grant, '--run', run, '--entry', 'project', '--protection-digest', self.protection]
        self.call('start', *args, '--step', '--request-id', 'start', state='READY')
        observations = [self.reuse_projection(run)]
        for command, phase, expected in [('resume','running','UNKNOWN'), ('reconcile','recovering','READY')]:
            argv = [sys.executable, '-IB', CONTROLLER, command, '--home', self.home, '--project', 'relay',
                    *args, '--request-id', phase]
            with subprocess.Popen(argv, cwd=self.base, env=self.poisoned,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
                try:
                    deadline = time.monotonic() + 15
                    while not (folder / phase).exists():
                        self.assertIsNone(child.poll())
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(.02)
                    observations.append(self.reuse_projection(run))
                finally:
                    (folder / ('release-' + phase)).write_bytes(b'go')
                out, err = child.communicate(timeout=10)
            self.assertEqual((child.returncode, err), (int(expected == 'UNKNOWN'), b''))
            result = json.loads(out)
            self.assertEqual(result['state'], expected)
            self.assertIs(result['releaseAuthorized'], False)
            if expected == 'UNKNOWN':
                observations.append(self.reuse_projection(run))
                original = json.loads((folder / 'original.json').read_bytes())
                self.assertEqual(original['operationId'], result['operationId'])
                self.submit('resume', run, 'blocked', reason='RECONCILE_REQUIRED')
                wrong = dict(original, result=dict(original['result'], summary='unrelated'))
                (folder / 'original.json').write_bytes(canonical(wrong))
                self.submit('reconcile', run, 'bad-receipt', state='UNKNOWN')
                self.assertFalse((folder / 'recovering').exists())
                (folder / 'original.json').write_bytes(canonical(original))
        self.submit('resume', run, 'last', state='PASS')
        observations.append(self.reuse_projection(run))
        self.assertEqual([(v['state'], v['executed'], v['reused']) for v in observations],
                         [('waiting',1,1), ('running',2,1), ('failed',2,1), ('recovering',2,1), ('completed',4,1)])
        numbers = [v['sequence'] for v in observations]
        self.assertEqual(numbers, sorted(set(numbers)))
        events = self.evidence(run)['events']
        self.assertEqual([e['dispatch']['action'] for e in events if 'dispatch' in e],
                         ['execute','verify','readback','cleanup'])
        self.assertEqual([e['response']['result']['receipt'] for e in events
                          if e.get('request', {}).get('action') == 'reconcile'
                          and e['response']['result'].get('state') == 'COMPLETE'], [original])


if __name__ == '__main__':
    unittest.main()
