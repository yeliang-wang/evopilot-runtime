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


    def test_integration_bindings(self):
        read = lambda name: json.loads((ROOT / 'governance' / name).read_bytes())
        protocol = read('release/project-pipeline-v1.json')
        roadmap = read('roadmap-v011.json')
        for other in ('acceptance-v011.json', 'release/roadmap-v011.json'):
            self.assertEqual(read(other)['integrationPolicy'], protocol['integrationPolicy'])
        self.assertEqual(roadmap['integrationScope']['answers'], dict.fromkeys('ABCDE', 'Y'))
        self.assertEqual(protocol['clientRequest'], dict(option='--request-id',
            actions=['start', 'resume', 'reconcile'], scope=['project', 'local-owner', 'request-id'],
            conflict='REQUEST_CONFLICT', legacy='no-backfill', unknown='reconcile-only'))
        self.assertEqual(protocol['monitor'], dict(readOnly=True, requiresExpiry=True,
            states=['waiting','running','failed','recovering','completed'], counts=['executed','reused']))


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

    def write_adapter(self):
        (self.root/'adapter.py').write_text(r'''
import hashlib, json, sys, socket, time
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
    if q['runId']=='reuse':
        res['jobs'][0]['id']='new-job'
elif act=='reconcile':
    res=dict(state='COMPLETE',receipt=json.loads(Path('work/original').read_bytes()))
else:
    res=dict(summary='isolated',evidenceSha256=hashlib.sha256(b'isolated').hexdigest(),clean=True,businessPassed=True)
    if act=='execute' and q['runId']=='holder':
        Path('work/active').write_text(q['operationId'])
        deadline=time.monotonic()+15
        while not Path('work/release').exists():
            if time.monotonic()>=deadline:
                sys.exit(3)
            time.sleep(.02)
    elif act=='execute' and q['runId']=='fault':
        obj['status']='FAIL'
        res=dict(reason='INVALID',summary='isolated failure')
    elif act=='execute' and q['runId']=='reuse':
        res.update(reuse=[dict(runId='lost',jobId='execute',evidenceSha256=res['evidenceSha256'])])
    elif act=='execute':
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

    def test_contention_has_no_dispatch_then_independent_job_fails(self):
        import sqlite3
        import subprocess
        import sys
        import time
        from contextlib import closing
        self.write_adapter()
        args = self.setup_args()
        self.command('init', *args, '--input', 'contract')
        if sys.platform != 'darwin' or not Path('/usr/bin/sandbox-exec').is_file():
            self.assertEqual(self.command('register', *args, success=False)['reason'], 'ISOLATION_UNAVAILABLE')
            return
        self.command('register', *args)
        auth = ['--grant', self.home/'example.grant', '--run']
        cmd = [sys.executable, '-IB', self.program, 'start', '--home', self.home, '--project', 'example',
               *auth, 'holder', '--step']
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                deadline = time.monotonic() + 10
                while not (self.root/'work/active').exists():
                    self.assertIsNone(process.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                busy = self.command('start', *auth, 'contender', '--step', success=False)
                self.assertEqual(busy, dict(state='BLOCKED', reason='BUSY', releaseAuthorized=False))
                self.assertIsNone(process.poll())
            finally:
                (self.root/'work/release').touch()
                output, error = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, error)
            self.assertEqual(json.loads(output)['state'], 'READY')

        failed = self.command('start', *auth, 'fault', '--step', success=False)
        self.assertEqual(failed['state'], 'FAIL')
        self.assertEqual(self.command('status', *auth, 'fault', success=False), failed)
        events = self.command('evidence', *auth, 'fault', success=False)['events']
        self.assertEqual(events[-2], dict(dispatch=events[-1]['request']))
        self.assertEqual(events[-1]['response']['status'], 'FAIL')
        self.assertNotEqual(events[-1]['request']['operationId'], (self.root/'work/active').read_text())
        self.assertEqual(self.command('resume', *auth, 'holder')['state'], 'PASS')
        ledger = self.home/'example/journal.sqlite3'
        with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
            self.assertEqual(db.execute("SELECT id FROM runs WHERE id='contender'").fetchall(), [])
            self.assertEqual(db.execute("SELECT seq FROM events WHERE run='contender'").fetchall(), [])

    def test_adapter_isolation_and_lost_receipt(self):
        import sys
        args = self.setup_args()
        (self.home/'private').write_text('sibling')
        self.write_adapter()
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


    def protected(self, lifetime=120):
        import sys
        import time
        if sys.platform != 'darwin' or not Path('/usr/bin/sandbox-exec').is_file():
            self.skipTest('macOS isolated pipeline adapter')
        self.write_adapter()
        args = self.setup_args()
        self.command('init', *args, '--input', 'contract')
        until = int(time.time()) + lifetime
        registration = self.command('register', *args, '--valid-until', until)
        repeated = self.command('register', *args, '--valid-until', until)
        self.assertEqual(repeated['protectionDigest'], registration['protectionDigest'])
        self.assertEqual(self.command('register', *args, success=False)['reason'], 'BINDING_DRIFT')
        return ['--grant', self.home/'example.grant', '--protection-digest',
                registration['protectionDigest'], '--entry', 'project']

    def projection(self, run):
        import hashlib
        import sqlite3
        from contextlib import closing
        ledger = self.home/'example/journal.sqlite3'
        with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro', uri=True)) as db:
            raw, state, binding, seq = db.execute(
                'SELECT m.data,r.data,b.binding,(SELECT MAX(seq) FROM events WHERE run=m.id)'
                ' FROM monitor m JOIN runs r ON r.id=m.id CROSS JOIN registration b WHERE m.id=?',
                (run,)).fetchone()
            facts = json.loads(state)['monitor']
            self.assertEqual(facts['sequence'], seq)
            self.assertEqual(json.loads(raw), dict(schema='runtime-project-monitor/v1',
                projectId='example', runId=run, ledgerId=json.loads(binding)['ledgerId'],
                runDigest=hashlib.sha256(state).hexdigest(), bindingDigest=hashlib.sha256(binding).hexdigest(),
                **facts))
            return facts

    def test_duplicate_cross_entry_and_read_only_contention(self):
        import sqlite3
        import subprocess
        import sys
        import time
        from contextlib import closing
        auth = self.protected()
        start = ['--run', 'holder', '--step', '--request-id', 'request-a']
        cmd = [sys.executable, '-IB', self.program, 'start', '--home', self.home, '--project', 'example']
        ledger = self.home/'example/journal.sqlite3'
        with subprocess.Popen([*cmd,*start,*auth], stdout=subprocess.PIPE) as winner:
            try:
                deadline = time.monotonic() + 10
                while not (self.root/'work/active').exists():
                    self.assertIsNone(winner.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                self.assertEqual(self.projection('holder')['state'], 'running')
                with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro', uri=True)) as db:
                    self.assertEqual(db.execute('SELECT requestId,response FROM client_requests').fetchall(),
                                     [('request-a', None)])
                with subprocess.Popen([*cmd,*start,*auth[:-1],'ci'], stdout=subprocess.PIPE) as waiter:
                    try:
                        conflict = self.command('start', *auth, '--run', 'holder', '--request-id', 'request-a',
                                                success=False)
                        self.assertEqual(conflict['reason'], 'REQUEST_CONFLICT')
                        self.assertIsNone(waiter.poll())
                    finally:
                        (self.root/'work/release').touch()
                    second = json.loads(waiter.communicate(timeout=10)[0])
            finally:
                (self.root/'work/release').touch()
                first = json.loads(winner.communicate(timeout=10)[0])
        self.assertEqual(first['state'], 'READY')
        self.assertEqual(first, second)
        self.assertEqual(self.projection('holder')['state'], 'waiting')
        self.assertEqual(self.command('start', *auth, *start[:-1], 'other', success=False)['reason'],
                         'RUN_ALREADY_EXISTS')
        self.assertEqual(self.command('resume', *auth, '--run', 'holder', '--request-id', 'next')['state'], 'PASS')
        self.assertEqual(self.command('start', *auth, *start), first)
        facts = self.projection('holder')
        self.assertEqual((facts['state'], facts['executed'], facts['reused']), ('completed',4,0))
        with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro', uri=True)) as db:
            self.assertEqual(db.execute('SELECT params,receiptId FROM client_requests WHERE requestId=?',
                              ('request-a',)).fetchall(), [(first['paramsDigest'],first['receiptId'])])
        self.command('revoke')
        self.assertEqual(self.command('start', *auth, *start, success=False)['reason'], 'REVOKED')

    def test_both_entries_require_matching_protection_and_grant(self):
        import sqlite3
        from contextlib import closing
        auth = self.protected()
        self.assertEqual(self.command('start', *auth[:2], '--run', 'attempt', success=False)['reason'],
                         'REQUEST_ID_REQUIRED')
        for entry in ('ci','project'):
            start = ['--run', 'attempt', '--request-id', 'request-a','--entry', entry]
            for fragment in (auth[:2], [*auth[:3], '0'*64], ['--grant', self.home/'fake', *auth[2:4]]):
                row = self.command('start', *start, *fragment, success=False)
                self.assertEqual(row['state'], 'BLOCKED')
        (self.root/'source/contract').write_text('drift')
        self.assertEqual(self.command('start', *auth[:4], *start, success=False)['reason'], 'BINDING_DRIFT')
        ledger = self.home/'example/journal.sqlite3'
        with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro', uri=True)) as db:
            for table in ('client_requests','events','runs','monitor'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone(), (0,))

    def test_expires_before_dispatch(self):
        import time
        auth = self.protected(5)
        time.sleep(5)
        for entry in ('ci','project'):
            result = self.command('start', *auth[:-1], entry, '--run', 'holder', '--request-id', 'expired',
                                  success=False)
            self.assertEqual(result['reason'], 'EXPIRED')
        self.assertFalse((self.root/'work/active').exists())

    def test_protected_reconciliation_preserves_initial_receipt(self):
        (self.home/'private').write_text('sibling')
        auth = self.protected() + ['--run', 'lost']
        first = self.command('start', *auth, '--request-id', 'first', success=False)
        self.assertEqual(first['state'], 'UNKNOWN')
        self.assertEqual(self.projection('lost')['state'], 'failed')
        self.assertEqual(self.command('resume', *auth, '--request-id', 'resume', success=False)['reason'],
                         'RECONCILE_REQUIRED')
        self.assertEqual(self.command('reconcile', *auth, '--request-id', 'probe')['state'], 'READY')
        self.assertEqual(self.command('start', *auth, '--request-id', 'first', success=False), first)
        self.assertEqual(self.command('resume', *auth, '--request-id', 'finish')['state'], 'PASS')
        events = self.command('evidence', *auth[:2], '--run', 'lost')['events']
        self.assertEqual([e['recovering'] for e in events if 'recovering' in e], [first['operationId']])
        self.assertEqual(self.projection('lost')['executed'], 4)
        result = self.command('start', *auth[:6], '--run', 'reuse', '--request-id', 'reuse-one')
        self.assertEqual(result['state'], 'PASS')
        self.assertEqual(self.projection('reuse')['reused'], 1)


    def test_hard_exit_on_each_side_of_dispatch(self):
        import signal
        import subprocess
        import sys
        auth = self.protected()
        # Kill only the test's controller process, immediately after the real commit.
        wrapper = """
import os,signal,sys
sys.path.insert(0,sys.argv.pop(1))
import project
method=sys.argv.pop(1)
original=getattr(project.Ledger,method)
def interrupt(db,*args):
    result=original(db,*args)
    if method=='claim' or args[0]['state']==sys.argv[0]:
        os.kill(os.getpid(),signal.SIGKILL)
    return result
sys.argv[0]=sys.argv.pop(1)
setattr(project.Ledger,method,interrupt)
sys.exit(project.cli())
"""
        def kill(method, when, request):
            proc = subprocess.run([sys.executable,'-IB','-c',wrapper,self.program.parent,method,when,
                    'start','--home',self.home,'--project','example',*auth,'--run','holder',
                    '--request-id',request], capture_output=True, timeout=20)
            self.assertEqual(proc.returncode,-signal.SIGKILL,proc.stderr[:400])

        kill('claim','unused','begin')
        aborted = self.command('start', *auth, '--run','holder','--request-id','begin',success=False)
        self.assertEqual(aborted['reason'],'INTERRUPTED_BEFORE_DISPATCH')
        self.assertFalse((self.root/'work/active').exists())
        (self.root/'work/release').touch()
        kill('save','PASS','finish')
        recovered = self.command('start', *auth, '--run','holder','--request-id','finish')
        self.assertEqual(recovered['state'],'PASS')
        self.assertEqual(self.command('start', *auth, '--run','holder','--request-id','finish'), recovered)
        self.assertEqual(self.projection('holder')['executed'],4)
        self.assertEqual(self.command('start', *auth, '--run','holder','--request-id','begin',success=False),
                         aborted)

    def test_expiry_during_validation_blocks_planning(self):
        import sys
        import time
        if sys.platform != 'darwin' or not Path('/usr/bin/sandbox-exec').is_file():
            self.skipTest('macOS isolated pipeline adapter')
        self.write_adapter()
        adapter = self.root/'adapter.py'
        adapter.write_text(adapter.read_text().replace("elif act=='validate':",
             "elif act=='validate':\n    if q['runId']=='slow':time.sleep(5)").replace(
             "elif act=='plan':", "elif act=='plan':\n    Path('work/planned').touch()"))
        args = self.setup_args()
        self.command('init', *args, '--input','contract')
        reg = self.command('register', *args, '--valid-until', int(time.time())+5)
        out = self.command('start','--grant',self.home/'example.grant','--run','slow',
                           '--protection-digest',reg['protectionDigest'],'--entry','ci',
                           '--request-id','timeout',success=False)
        self.assertEqual(out['reason'],'EXPIRED')
        self.assertFalse((self.root/'work/planned').exists())

    def test_reading_legacy_journal_cannot_install_new_schema(self):
        import sqlite3
        from contextlib import closing
        folder = self.home/'example'
        folder.mkdir(mode=0o700)
        ledger = folder/'journal.sqlite3'
        with closing(sqlite3.connect(ledger)) as db:
            db.executescript('CREATE TABLE registration(id INTEGER PRIMARY KEY, binding BLOB, '
                             'grantHash TEXT, revoked INTEGER);')
        ledger.chmod(0o600)
        before = ledger.read_bytes()
        for operation in ('status','evidence'):
            self.command(operation,'--grant',self.home/'example.grant','--run','demo',success=False)
            self.assertEqual(ledger.read_bytes(),before)


if __name__ == '__main__':
    unittest.main()
