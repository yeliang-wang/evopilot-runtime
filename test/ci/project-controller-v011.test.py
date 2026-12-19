"""Protocol and onboarding tests. No production access or acceptance credit."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class ReleaseContract(unittest.TestCase):
    def test_published_operations(self):
        protocol = json.loads((ROOT / 'governance/release/project-pipeline-v1.json').read_bytes())
        self.assertEqual(protocol['schema'], 'runtime-project-pipeline/v1')
        self.assertEqual(protocol['actions'], 'describe validate plan execute status verify evidence reconcile resume promote publish readback rollback cleanup'.split())
        self.assertTrue(set(protocol['required']) <= set(protocol['actions']))
        self.assertFalse(protocol['network'] or protocol['modelCalls'] or protocol['automaticFallback'])
        self.assertEqual(protocol['unknown'], 'reconcile-only')

    def test_pilot_matrix(self):
        matrix = ['datarig', 'evopilot-runtime', 'evopilot-ontology', 'evopilot-harness']
        for name in ('roadmap-v011', 'acceptance-v011', 'release/roadmap-v011'):
            row = json.loads((ROOT / 'governance' / (name + '.json')).read_bytes())
            self.assertEqual(row['projectMatrix'], matrix)


class IsolatedController(unittest.TestCase):
    def setUp(self):
        import tempfile
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name).resolve()
        self.root, self.home = root/'project', root/'state'
        self.root.mkdir(mode=0o700)
        self.home.mkdir(mode=0o700)
        (self.root/'source').mkdir(mode=0o700)
        (self.root/'source/contract').write_bytes(b'project')
        self.config = self.root/'.evopilot/pipeline.yaml'
        self.program = ROOT/'tools/release/controller/project.py'

    def command(self, op, *options, project='example', success=True):
        import subprocess
        import sys
        cmd = [sys.executable, '-IB', str(self.program), op, '--home', str(self.home),
               '--project', project, *map(str, options)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode == 0, success, (p.stdout[:300], p.stderr[:300]))
        row = json.loads(p.stdout)
        self.assertFalse(row['releaseAuthorized'])
        return row

    def setup_args(self):
        return ['--root', self.root, '--source', 'a'*40]

    def test_deterministic_init_and_incomplete_block(self):
        args = self.setup_args()
        self.assertEqual(self.command('scan', *args)['mode'], 'NEW')
        self.assertFalse(self.config.exists())
        self.command('init', *args)
        initial = self.config.read_bytes()
        self.command('init', *args)
        self.assertEqual(self.config.read_bytes(), initial)
        self.command('register', *args, success=False)
        self.assertFalse((self.home/'example.grant').exists())
        self.assertFalse(any((self.root/'source').glob('.evopilot*')))

    def test_existing_controller_preserved_and_future_schema_rejected(self):
        args = self.setup_args()
        old = self.root/'source/tools/gitlab/release_lifecycle.py'
        old.parent.mkdir(parents=True)
        old.write_bytes(b'raise AssertionError("must not execute")')
        self.assertEqual(self.command('scan', *args)['mode'], 'COMPATIBLE')
        self.command('init', *args)
        self.assertEqual(old.read_bytes(), b'raise AssertionError("must not execute")')
        future = '{"schema":"project-pipeline/v99"}'
        self.config.write_text(future)
        for op in ('init','migrate','register'):
            self.command(op, *args, success=False)
            self.assertEqual(self.config.read_text(),future)

    def test_scope_refuses_symlinks_and_path_traversal(self):
        args = self.setup_args()
        self.command('init', *args, project='../sibling', success=False)
        self.root.joinpath('.evopilot').symlink_to(self.home)
        self.command('init', *args, success=False)
        self.assertFalse((self.home/'pipeline.yaml').exists())

    def test_reversible_template_migration_detects_drift(self):
        args = self.setup_args()
        self.command('init', *args)
        original = json.loads(self.config.read_bytes())
        original['schema'] = 'project-pipeline/v0'
        before = json.dumps(original)
        self.config.write_text(before)
        self.command('migrate', *args)
        migrated = self.config.read_bytes()
        self.assertEqual(json.loads(migrated)['schema'], 'project-pipeline/v1')
        self.config.write_bytes(migrated+b' ')
        self.command('rollback', *args, success=False)
        self.config.write_bytes(migrated)
        self.command('rollback', *args)
        self.assertEqual(self.config.read_text(), before)


    def test_repository_config_is_not_silently_replaced(self):
        cfg = self.root/'source/.evopilot/pipeline.yaml'
        cfg.parent.mkdir()
        cfg.write_text('{"schema":"project-pipeline/v99"}')
        self.command('init', *self.setup_args(), success=False)
        self.assertFalse(self.config.exists())
        self.assertFalse((self.root/'adapter.py').exists())

    def test_incomplete_template_can_be_bound_after_failed_registration(self):
        args = self.setup_args()
        self.command('init', *args)
        self.command('register', *args, success=False)
        self.command('bind', *args, '--input', 'contract', success=False)
        (self.root/'adapter.py').write_text('raise SystemExit(7)')
        self.assertEqual(self.command('bind', *args, '--input', 'contract')['state'], 'BOUND')
        self.command('init', *args, '--input', '../adapter.py', success=False)
        (self.root/'source/contract').write_bytes(b'changed')
        self.assertEqual(self.command('register', *args, success=False)['reason'], 'BINDING_DRIFT')

    def test_no_implicit_adapter_execution_or_unregistered_plan(self):
        import sys
        sys.path.insert(0, str(self.program.parent))
        try:
            from project_protocol import check_plan, REQUIRED, parse
            with self.assertRaises(ValueError):
                parse(b'{"projectId":"a","projectId":"b"}')
            for jobs in [('execute','promote','readback','cleanup'), ('execute','verify','cleanup','readback'),
                         ('execute','verify','readback','publish'), ('verify','verify','readback','cleanup')]:
                with self.assertRaises(ValueError):
                    check_plan({'rationale':'project policy','jobs':[{'id':'a'+str(n),'action':j}
                               for n,j in enumerate(jobs)]}, REQUIRED)
        finally:
            sys.path.pop(0)

    def test_adapter_isolation_and_lost_receipt(self):
        import sys
        args = self.setup_args()
        (self.home/'private').write_text('sibling')
        (self.root/'adapter.py').write_text(r'''
import hashlib, json, sys, socket
from pathlib import Path
q=json.load(sys.stdin)
act=q['action']
obj={k:q[k] for k in ['projectId','action','operationId','runId']}
obj.update(schema='project-pipeline-response/v1', status='PASS')
if act=='describe':
    res=dict(capabilities='describe validate plan execute verify readback cleanup status reconcile'.split())
elif act=='validate':
    res=dict(valid=True,sourceCommit=q['sourceCommit'],inputs={'contract':hashlib.sha256(b'project').hexdigest()})
elif act=='plan':
    res=dict(jobs=[dict(id=k,action=k) for k in ['execute','verify','readback','cleanup']],rationale='sandbox probe')
elif act=='reconcile':
    res=dict(state='COMPLETE',receipt=json.loads(Path('work/original').read_bytes()))
else:
    res=dict(summary='isolated',evidenceSha256=hashlib.sha256(b'isolated').hexdigest(),clean=True,businessPassed=True)
    if act=='execute':
        for test in [lambda:Path('../state/private').read_bytes(),lambda:Path('source/escape').write_text('x'),
                     lambda:socket.socket().bind(('127.0.0.1',0))]:
            try:
                test()
            except PermissionError:
                continue
            raise RuntimeError('escaped')
        with Path('work/original').open('x') as f:
            json.dump(dict(obj,result=res),f)
        sys.exit(2)
print(json.dumps(dict(obj,result=res)))
''')
        self.command('init', *args, '--input', 'contract')
        if sys.platform != 'darwin' or not Path('/usr/bin/sandbox-exec').is_file():
            self.assertEqual(self.command('register', *args, success=False)['reason'], 'ISOLATION_UNAVAILABLE')
            return
        self.command('register', *args)
        auth = ['--grant', self.home/'example.grant','--run','first']
        lost = self.command('start', *auth, success=False)
        self.assertEqual(lost['state'], 'UNKNOWN')
        self.assertFalse((self.root/'source/escape').exists())
        self.assertEqual(self.command('resume', *auth, success=False)['operationId'],lost['operationId'])
        self.assertEqual(self.command('start', *auth[:-1], 'other', success=False)['reason'],'RECONCILE_REQUIRED')
        self.assertEqual(self.command('reconcile', *auth)['completed'], 1)
        self.assertEqual(self.command('resume', *auth)['state'], 'PASS')
        self.assertEqual(self.command('start', *auth)['completed'], 4)
        events=self.command('evidence', *auth)['events']
        self.assertEqual(sum('dispatch' in e for e in events), 4)
        self.command('revoke')
        self.assertEqual(self.command('resume', *auth,success=False)['reason'], 'REVOKED')


if __name__ == '__main__':
    unittest.main()
