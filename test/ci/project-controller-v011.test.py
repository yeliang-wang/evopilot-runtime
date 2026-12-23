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
        matrix = ['relay', 'parcel', 'catalog', 'rules']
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
        observation = self.command('memory', *auth, 'fault', success=False)['memory']
        self.assertEqual(observation['schema'], 'runtime-project-observation/v1')
        self.assertFalse(observation['authorizationGranted'])
        self.assertEqual(observation['next'], [])
        self.assertNotIn('isolated failure', json.dumps(observation))
        self.assertEqual(observation['events'][-2]['operationDigest'], observation['events'][-1]['operationDigest'])
        self.assertEqual(self.command('evidence', *auth, 'fault', success=False)['events'], events)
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


class ProductionRegistry(unittest.TestCase):
    """Synthetic owner and projects only. No environment or CLI production-root override."""

    bootstrap = r"""
import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import project_store
base = Path(sys.argv.pop(1))
project_store.production_base = lambda: base
import project
assert project_store.production_base() == base
stop = sys.argv.pop(1)
if stop in ('seal','unconfirmed'):
    def interrupt(*args):
        os.kill(os.getpid(), signal.SIGKILL)
    setattr(project_store.Registry,'verify_seal' if stop=='seal' else 'observed',interrupt)
elif stop:
    original = project.Ledger.register
    def interrupt(db, binding):
        if stop == 'after':
            original(db, binding)
        os.kill(os.getpid(), signal.SIGKILL)
    project.Ledger.register = interrupt
sys.exit(project.cli())
"""
    adapter = r"""
import hashlib, json, sys, time
from pathlib import Path
q = json.load(sys.stdin)
action = q['action']
result = dict(summary='local test', evidenceSha256='a'*64, clean=True, businessPassed=True)
with Path('work/seen').open('a') as log:
    print(action, file=log)
if action == 'describe':
    deadline = time.monotonic()+12
    while Path('work/hold').exists():
        if time.monotonic() > deadline:
            sys.exit(3)
        time.sleep(.02)
    result = dict(capabilities='describe validate plan execute verify readback cleanup status reconcile publish'.split())
elif action == 'validate':
    result = dict(valid=True, sourceCommit=q['sourceCommit'],
                  inputs={'contract':hashlib.sha256(b'local').hexdigest()})
elif action == 'plan':
    result = dict(jobs=[dict(id=k,action=k) for k in ['execute','verify','readback','cleanup']],
                  rationale='test project')
    if q['runId'] == 'unsafe':
        result['jobs'].insert(2, dict(id='external',action='publish'))
print(json.dumps(dict(schema='project-pipeline-response/v1', result=result, status='PASS',
                      **{k:q[k] for k in ('projectId','runId','operationId','action')})))
"""

    def setUp(self):
        import hashlib
        import os
        import tempfile
        self.sha = lambda raw: hashlib.sha256(raw).hexdigest()
        self.digest = lambda row: self.sha(json.dumps(row, sort_keys=True, separators=(',',':')).encode())
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.base = self.temp/'owner'
        self.home = self.base/'registry'
        self.approvals = self.base/'approvals'
        self.isolated = self.temp/'isolated'
        self.controller = ROOT/'tools/release/controller'
        for folder in (self.base, self.home, self.approvals, self.isolated):
            folder.mkdir(mode=0o700)
        self.anchor = dict(schema='runtime-production-anchor/v1', serviceId='service-a',
                           ownerUid=os.getuid(), home=str(self.home), device=self.home.stat().st_dev,
                           inode=self.home.stat().st_ino, registryId='1'*64)
        self.store(self.base/'anchor.json', self.anchor)
        self.a = self.prepare('one', 'alpha')

    @staticmethod
    def store(path, row):
        path.write_text(json.dumps(row, sort_keys=True, separators=(',',':')))
        path.chmod(0o600)

    def cmd(self, *args, stop=''):
        import sys
        return [sys.executable, '-IB', '-c', self.bootstrap, str(self.controller), str(self.base),
                stop, *map(str, args)]

    def call(self, *args, success=True):
        import subprocess
        proc = subprocess.run(self.cmd(*args), capture_output=True, timeout=25)
        self.assertEqual(proc.returncode, 0 if success else 1, (proc.stdout[:400], proc.stderr[:400]))
        row = json.loads(proc.stdout)
        self.assertFalse(row['releaseAuthorized'])
        if not success:
            self.assertEqual(row['state'], 'BLOCKED')
        return row

    def prepare(self, request, project, previous=None):
        import time
        root = self.temp/request
        root.mkdir(mode=0o700)
        (root/'source').mkdir(mode=0o700)
        (root/'source/release_lifecycle.py').write_text('# detected only')
        (root/'source/contract').write_text('local')
        (root/'adapter.py').write_text(self.adapter)
        self.call('init', '--home', self.isolated, '--project', project, '--root', root,
                  '--source', 'a'*40, '--input', 'contract')
        controller = self.digest({n:self.sha((self.controller/(n+'.py')).read_bytes())
                                  for n in ('project','project_protocol','project_store')})
        row = dict(schema='runtime-production-admission/v1', anchorDigest=self.digest(self.anchor),
                   serviceId=self.anchor['serviceId'],
                   requestId=request, projectId=project, repository='example/'+project,
                   repositoryId=1 if project == 'alpha' else 2, sourceCommit='a'*40,
                   candidateDigest=self.digest(request), toolDigest='c'*64, controllerDigest=controller,
                   configDigest=self.sha((root/'.evopilot/pipeline.yaml').read_bytes()), root=str(root),
                   validUntil=int(time.time())+300, decisionDigest='d'*64, rollbackDigest='e'*64,
                   previous=previous)
        self.store(self.approvals/(request+'.json'), row)
        return row

    def admit(self, row, home=None):
        return ['admit', '--project', row['projectId'], '--request-id', row['requestId'],
                '--root', row['root'], '--source', row['sourceCommit'],
                '--home', home or self.home, '--approval-digest', self.digest(row)]

    def binding(self, row):
        return self.home/'bindings'/row['requestId']

    def ledger(self, row):
        return self.binding(row)/row['projectId']/'journal.sqlite3'

    def journal(self, sql):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect((self.home/'registry.sqlite3').as_uri()+'?mode=ro', uri=True)) as db:
            return db.execute(sql).fetchall()

    def task_options(self, row, receipt):
        return ['--home',self.binding(row),'--project',row['projectId'],'--run','probe',
                '--grant',self.binding(row)/(row['projectId']+'.grant'),'--entry','project',
                '--protection-digest',receipt['protectionDigest']]

    def test_competing_processes_and_historical_first_after_revocation(self):
        import subprocess
        import time
        other = self.prepare('two','beta')
        hold = Path(self.a['root'])/'work/hold'
        hold.touch()
        with subprocess.Popen(self.cmd(*self.admit(self.a)), stdout=subprocess.PIPE) as winner:
            try:
                deadline = time.monotonic()+10
                while not hold.with_name('seen').exists():
                    self.assertIsNone(winner.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(.02)
                contender = self.call(*self.admit(other), success=False)
                self.assertEqual(contender['reason'], 'BUSY')
                self.assertFalse((Path(other['root'])/'work/seen').exists())
            finally:
                hold.unlink()
                out = winner.communicate(timeout=20)[0]
        receipt = json.loads(out)
        self.assertEqual(receipt['sequence'], 1)
        self.assertEqual(self.call(*self.admit(self.a)), receipt)
        self.assertEqual(hold.with_name('seen').read_text().splitlines(), ['describe','validate'])
        self.call('revoke', '--home', self.binding(self.a), '--project','alpha')
        self.call(*self.admit(self.a), success=False)
        self.assertEqual(self.call(*self.admit(other))['sequence'], 2)
        self.assertEqual(self.journal('SELECT sequence,requestId FROM successes ORDER BY sequence'),
                         [(1,'one'), (2,'two')])
        self.assertEqual(json.loads((self.base/'first.json').read_bytes()),
                         dict(schema='runtime-production-first/v1', anchorDigest=self.digest(self.anchor),
                              requestId='one', approvalDigest=self.digest(self.a),
                              bindingDigest=receipt['bindingDigest'], sequence=1))

    def interrupted(self, when):
        import signal
        import subprocess
        args = self.admit(self.a)
        proc = subprocess.run(self.cmd(*args,stop=when), capture_output=True, timeout=25)
        self.assertEqual(proc.returncode, -signal.SIGKILL, (proc.stdout,proc.stderr))
        self.assertEqual(self.journal('SELECT requestId FROM intents'), [('one',)])
        self.assertFalse(self.journal('SELECT * FROM successes'))
        self.call(*args, success=False)
        self.call(*self.admit(self.prepare('two','beta')), success=False)
        self.assertEqual((self.base/'first.json').exists(), when == 'seal')
        if when == 'unconfirmed':
            self.assertEqual(self.call(*args,'--recover',success=False)['reason'], 'UNCONFIRMED_ADMISSION')
            self.assertFalse(self.ledger(self.a).exists())
            self.assertEqual((Path(self.a['root'])/'work/seen').read_text().splitlines(), ['describe','validate'])
            return
        result = self.call(*args, '--recover')
        self.assertEqual((result['state'],result['sequence']), ('REGISTERED',1))
        self.assertEqual(self.call(*args), result)
        self.assertEqual((Path(self.a['root'])/'work/seen').read_text().splitlines(), ['describe','validate'])
        self.assertEqual(self.journal('SELECT requestId FROM successes'), [('one',)])

    def test_interrupted_before_journal_requires_explicit_recovery(self):
        self.interrupted('before')

    def test_interrupted_after_journal_does_not_redispatch(self):
        self.interrupted('after')

    def test_first_seal_without_commit_is_only_a_pending_intent(self):
        self.interrupted('seal')

    def test_incomplete_discovery_blocks_without_reissuing_adapter_calls(self):
        self.interrupted('unconfirmed')

    def test_unknown_first_or_missing_history_never_bootstraps_a_second_time(self):
        self.call(*self.admit(self.a))
        another = self.prepare('two','beta')
        path = self.base/'first.json'
        seal = json.loads(path.read_bytes())
        for drift in (dict(sequence=True),dict(requestId='two'),dict(bindingDigest='9'*64)):
            self.store(path,dict(seal,**drift))
            self.call(*self.admit(another),success=False)
        self.store(path,seal)
        for item in list(self.home.iterdir()):
            item.rename(self.temp/item.name)
        self.assertEqual(self.call(*self.admit(another),success=False)['reason'],'MISSING_HISTORY')
        self.assertEqual(list(self.home.iterdir()),[])
        self.assertFalse((Path(another['root'])/'work/seen').exists())

    def test_nested_roots_and_publication_stages_are_rejected(self):
        receipt = self.call(*self.admit(self.a))
        another = self.prepare('two','beta')
        nested = Path(self.a['root'])/'work/nested'
        Path(another['root']).rename(nested)
        another['root'] = str(nested)
        self.store(self.approvals/'two.json',another)
        self.call(*self.admit(another),success=False)
        self.assertFalse((nested/'work/seen').exists())
        options = self.task_options(self.a,receipt)
        options[options.index('probe')] = 'unsafe'
        result = self.call('start',*options,'--request-id','unauthorized',success=False)
        self.assertEqual(result['reason'],'QUALIFICATION_ONLY')
        self.assertEqual((Path(self.a['root'])/'work/seen').read_text().splitlines(),
                         ['describe','validate','validate','plan'])

    def test_alternate_home_legacy_journal_and_displaced_history_block(self):
        import shutil
        self.call(*self.admit(self.a, self.isolated), success=False)
        alias = self.temp/'alias'
        alias.symlink_to(self.home)
        self.call(*self.admit(self.a, alias), success=False)
        legacy = self.home/'beta'
        legacy.mkdir(mode=0o700)
        (legacy/'journal.sqlite3').write_bytes(b'unknown')
        self.call(*self.admit(self.a), success=False)
        self.assertFalse((Path(self.a['root'])/'work/seen').exists())
        legacy.rename(self.temp/'old')
        self.call(*self.admit(self.a))
        for home in (self.base, self.home, self.home/'bindings', self.binding(self.a)):
            self.call('register','--project','beta','--home',home,'--root',self.a['root'],
                      '--source',self.a['sourceCommit'], success=False)
            self.assertFalse((home/'beta').exists())
        replacement = self.temp/'moved'
        self.home.rename(replacement)
        shutil.copytree(replacement, self.home)
        self.call(*self.admit(self.a), success=False)
        self.call(*self.admit(self.prepare('two','beta')), success=False)

    def test_approval_and_binding_are_exact_and_private(self):
        approval = self.approvals/'one.json'
        missing = dict(self.a)
        del missing['serviceId']
        self.store(approval,missing)
        self.call(*self.admit(missing),success=False)
        for malformed in (dict(validUntil=1),dict(anchorDigest='9'*64),dict(controllerDigest='b'*64),
                          dict(serviceId='different-service'),
                          dict(configDigest='3'*64),dict(repositoryId=True),dict(unknown=True)):
            row = dict(self.a, **malformed)
            self.store(approval,row)
            self.call(*self.admit(row), success=False)
        self.store(approval,self.a)
        approval.chmod(0o644)
        self.call(*self.admit(self.a), success=False)
        self.assertFalse((Path(self.a['root'])/'work/seen').exists())
        approval.chmod(0o600)
        receipt = self.call(*self.admit(self.a))
        changed = dict(self.a,candidateDigest='7'*64)
        self.store(approval,changed)
        self.call(*self.admit(changed), success=False)
        self.call(*self.admit(self.a), success=False)
        self.call('start',*self.task_options(self.a,receipt),'--request-id','first',success=False)
        self.assertEqual((Path(self.a['root'])/'work/seen').read_text().splitlines(), ['describe','validate'])

    def test_explicit_rebinding_preserves_first_and_blocks_old_dispatch(self):
        first = self.call(*self.admit(self.a))
        new = self.prepare('two','alpha')
        self.call(*self.admit(new), success=False)
        wrong = dict(new,previous='one',repositoryId=2)
        self.store(self.approvals/'two.json', wrong)
        self.call(*self.admit(wrong), success=False)
        new.update(previous='one',serviceId='../foreign')
        self.store(self.approvals/'two.json',new)
        self.call(*self.admit(new),success=False)
        new.update(serviceId='30a611f0-7e52-45b9-8cd6-379bfd34d041')
        self.store(self.approvals/'two.json',new)
        second = self.call(*self.admit(new))
        self.assertEqual(second['sequence'], 2)
        self.assertEqual(json.loads((self.base/'anchor.json').read_bytes()),self.anchor)
        self.assertEqual([json.loads(raw)['serviceId'] for raw, in
                         self.journal('SELECT approval FROM intents ORDER BY rowid')],
                         [self.a['serviceId'],new['serviceId']])
        self.assertEqual(json.loads((self.base/'first.json').read_bytes())['requestId'], 'one')
        self.call('start',*self.task_options(self.a,first),'--request-id','old',success=False)
        self.assertEqual(self.call('start',*self.task_options(new,second),'--request-id','new')['state'], 'PASS')

    def test_read_only_probes_cannot_claim_or_execute(self):
        receipt = self.call(*self.admit(self.a))
        opts = self.task_options(self.a, receipt)
        args = ['start',*opts,'--request-id','client']
        seen = Path(self.a['root'])/'work/seen'
        before = self.ledger(self.a).read_bytes(),seen.read_bytes()
        self.assertEqual(self.call(*args,'--read-only',success=False)['reason'],'REQUEST_NOT_FOUND')
        self.assertEqual(before,(self.ledger(self.a).read_bytes(),seen.read_bytes()))
        result = self.call(*args)
        self.assertEqual(result['state'], 'PASS')
        before = self.ledger(self.a).read_bytes(),seen.read_bytes()
        self.assertEqual(self.call(*args,'--read-only'),result)
        self.assertEqual(self.call(*args,'--read-only','--step',success=False)['reason'],'REQUEST_CONFLICT')
        self.assertEqual(self.call('reconcile',*opts,'--request-id','probe','--read-only',
                                   success=False)['reason'], 'NO_PENDING_OPERATION')
        self.assertEqual(before,(self.ledger(self.a).read_bytes(),seen.read_bytes()))
        self.assertEqual(seen.read_text().splitlines().count('execute'),1)


if __name__ == '__main__':
    unittest.main()
