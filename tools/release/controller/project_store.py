"""Private per-project journal. Commit requests before dispatch and preserve observations."""
from contextlib import closing, contextmanager
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import pwd
import secrets
import sqlite3
import stat
import time

from project_protocol import (admission, canonical, directory, file, need, write, digest, hex_digest,
                              private_record, production_anchor)


@contextmanager
def locked(directory_path, *, reader=False):
    fd = os.open(directory(directory_path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, (fcntl.LOCK_SH if reader else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def summary(state):
    pending = state['pending']
    result = dict(state=state['state'], runId=state['runId'], planDigest=state['planDigest'],
                  completed=state['completed'], total=len(state['plan']['jobs']),
                  operationId=pending['operationId'] if pending else None)
    if 'cleanupState' in state:
        result['cleanupState'] = state['cleanupState']
    return result


class Ledger:
    def __init__(self, home, project, create, *, reader=False):
        self.grant = home / (project + '.grant')
        self.folder = home / project
        if create:
            self.folder.mkdir(mode=0o700, exist_ok=True)
        path = directory(self.folder) / 'journal.sqlite3'
        for suffix in ('', '-wal', '-shm', '-journal'):
            entry = Path(str(path)+suffix)
            if os.path.lexists(entry):
                info = entry.lstat()
                need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                     info.st_uid == os.getuid() and not info.st_mode & 0o077, 'UNSAFE_JOURNAL')
        need(create or path.exists(), 'NOT_REGISTERED')
        self.path = path
        if reader:
            self.db = sqlite3.connect(path.as_uri()+'?mode=ro', timeout=2, uri=True)
            self.db.execute('PRAGMA query_only=ON')
            return
        initialize = create and not path.exists()
        self.db = sqlite3.connect(str(path), timeout=2)
        self.db.execute('PRAGMA synchronous=FULL')
        if not initialize:
            return
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS registration(id INTEGER PRIMARY KEY CHECK(id=1),
                binding BLOB NOT NULL, grantHash TEXT NOT NULL, revoked INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS pending_registration(id INTEGER PRIMARY KEY CHECK(id=1),
                binding BLOB NOT NULL, grantHash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, data BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, data BLOB NOT NULL);
            CREATE INDEX IF NOT EXISTS events_run_seq ON events(run,seq);
            CREATE TABLE IF NOT EXISTS monitor(id TEXT PRIMARY KEY,data BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS client_requests(
                owner TEXT NOT NULL, requestId TEXT NOT NULL, params TEXT NOT NULL,
                run TEXT NOT NULL, receiptId TEXT UNIQUE NOT NULL, startSeq INTEGER NOT NULL, response BLOB,
                PRIMARY KEY(owner,requestId));
        """)

    def close(self):
        self.db.close()

    def binding(self):
        row = self.db.execute('SELECT binding,revoked FROM registration').fetchone()
        if not row:
            return None
        need(not row[1], 'REVOKED')
        return json.loads(row[0])

    def pending(self):
        row = self.db.execute('SELECT binding FROM pending_registration').fetchone()
        return json.loads(row[0]) if row else None

    def check_root(self, root, binding, *, preparing=False):
        # This public pin is not a capability. The nonce and the journal identity
        # distinguish two homes, copied databases and replacement databases.
        marker = directory(root / '.evopilot') / 'ledger.json'
        if binding is None:
            need(not os.path.lexists(marker), 'ROOT_ALREADY_BOUND')
            return
        need('ledgerId' in binding and binding['root'] == str(root), 'LEGACY_OR_FOREIGN_LEDGER')
        info = self.path.stat()
        pin = canonical(dict(schema='project-ledger/v1', identity=digest([
            str(root), str(self.path), info.st_dev, info.st_ino, binding['ledgerId']])))
        if preparing and not os.path.lexists(marker):
            write(marker, pin)
        need(os.path.lexists(marker) and file(marker) == pin, 'ROOT_ALREADY_BOUND')

    def register(self, binding):
        # Persist intent first. Neither the pending row nor a grant on disk
        # alone authorizes work. An interrupted registration is recoverable.
        pending = self.pending()
        if pending:
            need(binding == pending, 'REGISTRATION_DRIFT')
        else:
            need(not os.path.lexists(self.grant), 'UNOWNED_GRANT')
            binding = dict(binding, ledgerId=secrets.token_hex(32))
            with self.db:
                self.db.execute('INSERT INTO pending_registration VALUES(1,?,?)',
                                (canonical(binding), ''))
        self.check_root(Path(binding['root']), binding, preparing=True)
        if not os.path.lexists(self.grant):
            token = secrets.token_bytes(32)
            with self.db:
                self.db.execute('UPDATE pending_registration SET grantHash=?',
                                (sha256(token).hexdigest(),))
            write(self.grant, token)
        grant_hash, = self.db.execute('SELECT grantHash FROM pending_registration').fetchone()
        self.check_grant(self.grant, grant_hash)
        with self.db:
            self.db.execute('INSERT INTO registration VALUES(1,?,?,0)',
                            (canonical(binding), grant_hash))
            self.db.execute('DELETE FROM pending_registration')

    def check_grant(self, path, grant_hash):
        need(path == self.grant and not path.stat().st_mode & 0o077, 'GRANT_SCOPE')
        need(secrets.compare_digest(grant_hash, sha256(file(path,32)).hexdigest()),
             'GRANT_REJECTED')

    def authorize(self, path):
        row = self.db.execute('SELECT grantHash, revoked FROM registration').fetchone()
        need(row and not row[1], 'REVOKED')
        self.check_grant(path, row[0])
        binding = self.binding()
        if 'admission' in binding:
            # Also check immediately before each dispatch. A copied journal,
            # superseded approval or missing registry is never an isolated grant.
            with registry(self.folder.parent.parent.parent) as history:
                history.active(self.folder.parent, binding)
        self.check_root(Path(binding['root']), binding)
        if 'validUntil' in binding:
            need(type(binding['validUntil']) is int and time.time() < binding['validUntil'], 'EXPIRED')
        return digest([binding['config']['projectId'], binding['ledgerId'], os.getuid(), row[0]])

    def lookup(self, owner, client_id, params):
        row = self.db.execute('SELECT params,receiptId,response FROM client_requests '
                              'WHERE owner=? AND requestId=?', (owner, client_id)).fetchone()
        if row is None:
            return None
        need(row[0] == params, 'REQUEST_CONFLICT')
        if row[2] is None:
            return dict(state='UNKNOWN', requestId=client_id, receiptId=row[1],
                        paramsDigest=params, reason='RECONCILE_REQUIRED')
        result = json.loads(row[2])
        need(result['paramsDigest'] == params and result['receiptId'] == row[1] and
             result['requestId'] == client_id, 'REQUEST_DRIFT')
        return result

    def claim(self, owner, client_id, params, run):
        receipt = 'receipt-'+secrets.token_hex(16)
        with self.db:
            self.db.execute('INSERT INTO client_requests SELECT ?,?,?,?,?,COALESCE(MAX(seq),0),NULL FROM events',
                            (owner, client_id, params, run, receipt))
        return receipt

    def settle(self, receipt, result):
        with self.db:
            need(self.db.execute('UPDATE client_requests SET response=? '
                                 'WHERE receiptId=? AND response IS NULL',
                                 (canonical(result), receipt)).rowcount == 1, 'REQUEST_DRIFT')

    def recover_claim(self, owner):
        # Called only by the next authenticated exclusive writer. No later
        # mutating request is allowed to overtake an unsettled one.
        rows = self.db.execute('SELECT owner,requestId,params,run,receiptId,startSeq '
                               'FROM client_requests WHERE response IS NULL LIMIT 2').fetchall()
        if not rows:
            return
        need(len(rows) == 1 and rows[0][0] == owner, 'REQUEST_DRIFT')
        _, request_id, params, run, receipt, start = rows[0]
        state = self.read(run)
        result = dict(state='BLOCKED', reason='INTERRUPTED_BEFORE_DISPATCH', runId=run)
        if state and state['monitor']['sequence'] > start:
            latest, = self.db.execute('SELECT MAX(seq) FROM events WHERE run=?', (run,)).fetchone()
            need(latest == state['monitor']['sequence'] and state['runId'] == run and
                 state['bindingDigest'] == digest(self.binding()) and state['planDigest'] == digest(state['plan']),
                 'RUN_DRIFT')
            result = summary(state)
            if state['state'] == 'UNKNOWN':
                need(result['operationId'], 'RUN_DRIFT')
                if state['monitor']['state'] in ('running','recovering'):
                    self.save(state, dict(unconfirmed=result['operationId']))
                result.update(reason='RECONCILE_REQUIRED')
        self.settle(receipt, dict(result, requestId=request_id, receiptId=receipt, paramsDigest=params))

    def revoke(self):
        with self.db:
            need(self.db.execute('UPDATE registration SET revoked=1').rowcount, 'NOT_REGISTERED')
        if os.path.lexists(self.grant):
            expected, = self.db.execute('SELECT grantHash FROM registration').fetchone()
            self.check_grant(self.grant, expected)
            self.grant.unlink()

    def unresolved(self):
        return self.db.execute("SELECT 1 FROM runs WHERE json_extract(CAST(data AS TEXT),'$.state')='UNKNOWN' LIMIT 1").fetchone()

    def read(self, run):
        row = self.db.execute('SELECT data FROM runs WHERE id=?', (run,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, state, event):
        run = state['runId']
        with self.db:
            seq = self.db.execute('INSERT INTO events(run,data) VALUES(?,?)',
                                  (run, canonical(event))).lastrowid
            binding = self.binding()
            if 'validUntil' in binding:
                phase = ('running' if 'dispatch' in event else 'recovering' if 'recovering' in event
                         else {'READY':'waiting', 'PASS':'completed'}.get(state['state'], 'failed'))
                count = state.get('monitor', {}).get('executed', 0) + int('dispatch' in event)
                info = dict(state=phase, executed=count, reused=len(state.get('reused', [])), sequence=seq)
                state['monitor'] = info
                if phase in ('running', 'recovering'):
                    state['observedUntil'] = int(time.time()) + 185
                else:
                    state.pop('observedUntil', None)
                projection = dict(schema='runtime-project-monitor/v1', projectId=state['projectId'],
                                  runId=run, ledgerId=binding['ledgerId'], runDigest=digest(state),
                                  bindingDigest=state['bindingDigest'], **info)
                self.db.execute('INSERT OR REPLACE INTO monitor VALUES(?,?)', (run, canonical(projection)))
            self.db.execute('INSERT INTO runs VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',
                            (run, canonical(state)))

    def memory_view(self, state):
        """Expose stable links and counters. Do not export adapter text, grants or paths."""
        run = state['runId']
        binding = self.binding()
        need(state['bindingDigest'] == digest(binding) and state['projectId'] == binding['config']['projectId'],
             'BINDING_DRIFT')
        rows = self.db.execute('SELECT seq,data FROM events WHERE run=? ORDER BY seq DESC LIMIT 101', (run,))
        history = []
        for seq, raw in rows:
            event = json.loads(raw)
            req = event.get('dispatch') or event.get('request')
            kind = 'dispatch' if 'dispatch' in event else 'result' if 'response' in event else (
                'unknown' if 'unconfirmed' in event else 'recovery' if 'recovering' in event else 'observation')
            op = req.get('operationId') if req else event.get('unconfirmed') or event.get('recovering')
            if req:
                need(req['projectId'] == state['projectId'] and req['runId'] == run, 'FOREIGN_EVENT')
            history.append(dict(sequence=seq, kind=kind, eventDigest=sha256(raw).hexdigest(),
                                operationDigest=digest(op) if op else None))
        need(history and history[0]['sequence'] == state.get('monitor', {}).get('sequence', history[0]['sequence']),
             'INCOMPLETE_HISTORY')
        pending = state['pending']
        allowed = []
        # Derive options only from the adapter's frozen plan and reported cleanup.
        if pending:
            allowed = ['reconcile']
        elif state.get('cleanupState') == 'REQUIRED':
            allowed = ['cleanup']
        elif state['state'] == 'READY' and state['completed'] < len(state['plan']['jobs']):
            allowed = [state['plan']['jobs'][state['completed']]['action']]
        return dict(schema='runtime-project-observation/v1', projectId=state['projectId'], runId=run,
                    bindingDigest=state['bindingDigest'], sourceCommit=state['sourceCommit'],
                    stateDigest=digest(state), sequence=history[0]['sequence'], events=history[:100][::-1],
                    truncated=len(history)>100, next=allowed, authorizationGranted=False)

    def events(self, run):
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT data FROM events WHERE run=? ORDER BY seq', (run,))]


def production_base():
    # The login record is the authority, not HOME, cwd, the adapter or its arguments.
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / '.evopilot-runtime-production-v011'


def overlap(left, right):
    # Protect the fixed spelling and case-insensitive aliases on macOS.
    a, b = Path(str(left).casefold()), Path(str(right).casefold())
    return a == b or a in b.parents or b in a.parents


def flush_directory(path):
    fd = os.open(directory(path), os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def registry(home, *, writer=False):
    """The caller holds a flock on home, also across any per-project commit."""
    base = production_base()
    need(home == base / 'registry', 'PRODUCTION_HOME_REQUIRED')
    anchor = production_anchor(base)
    path = home / 'registry.sqlite3'
    entries = {p.name for p in home.iterdir()}
    initial = not entries
    if initial:
        need(writer and not os.path.lexists(base / 'first.json'), 'MISSING_HISTORY')
        (home / 'bindings').mkdir(mode=0o700)
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    else:
        need(entries == {'registry.sqlite3','bindings'} or
             writer and entries == {'registry.sqlite3','bindings','registry.sqlite3-journal'},
             'UNKNOWN_HISTORY')
        directory(home / 'bindings')
        for name in entries - {'bindings'}:
            info = (home / name).lstat()
            need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                 and info.st_mode & 0o777 == 0o600, 'UNSAFE_JOURNAL')
    mode = 'rw' if writer else 'ro'
    with closing(sqlite3.connect(path.as_uri()+'?mode='+mode, timeout=2, uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA synchronous=FULL' if writer else 'PRAGMA query_only=ON')
        if initial:
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE anchor(id INTEGER PRIMARY KEY CHECK(id=1), data BLOB NOT NULL);
                CREATE TABLE intents(requestId TEXT PRIMARY KEY, approval BLOB NOT NULL, frozen BLOB NOT NULL);
                CREATE TABLE successes(sequence INTEGER PRIMARY KEY, requestId TEXT UNIQUE NOT NULL,
                                       bindingDigest TEXT NOT NULL);
            """)
            with db:
                db.execute('INSERT INTO anchor VALUES(1,?)', (canonical(anchor),))
            flush_directory(home)
        need(set(db.execute("SELECT name,type FROM sqlite_master WHERE type!='index'")) ==
             {(name,'table') for name in ('anchor','intents','successes')}
             and db.execute('PRAGMA journal_mode').fetchone() == ('delete',)
             and db.execute('PRAGMA quick_check').fetchall() == [('ok',)]
             and db.execute('SELECT * FROM anchor').fetchall() == [(1,canonical(anchor))],
             'DOMAIN_DRIFT')
        yield Registry(db,base,anchor)


class Registry:
    """Ordered successes and immutable, recoverable intents shared by all projects."""

    def __init__(self, db, base, anchor):
        self.db, self.base, self.anchor = db, base, anchor
        self.bindings = base / 'registry/bindings'
        self.first = base / 'first.json'
        self.latest, self.successes, self.intents = {}, {}, {}
        for key, raw, frozen in db.execute('SELECT requestId,approval,frozen FROM intents'):
            approval = admission(base,anchor,key)
            record = json.loads(frozen)
            need(key not in self.intents and raw == canonical(approval) and frozen == canonical(record)
                 and canonical(record['admission']) == raw and 'ledgerId' not in record
                 and record['root'] == approval['root'] and record['controller'] == approval['controllerDigest']
                 and record['validUntil'] == approval['validUntil']
                 and digest(record['config']) == approval['configDigest']
                 and record['config']['projectId'] == approval['projectId']
                 and record['config']['sourceCommit'] == approval['sourceCommit'], 'ADMISSION_DRIFT')
            self.intents[key] = record
        for seq,key,pin in db.execute('SELECT sequence,requestId,bindingDigest FROM successes ORDER BY sequence'):
            need(seq == len(self.successes)+1 and key in self.intents and key not in self.successes
                 and hex_digest(pin), 'UNKNOWN_HISTORY')
            approval = self.intents[key]['admission']
            project = approval['projectId']
            self.lineage(approval)
            with closing(Ledger(self.bindings/key, project, False, reader=True)) as ledger:
                rows = ledger.db.execute('SELECT binding,revoked FROM registration').fetchall()
                need(len(rows) == 1 and rows[0][1] in (0,1) and not ledger.pending(), 'UNKNOWN_HISTORY')
                record = json.loads(rows[0][0])
                need(hex_digest(record['ledgerId']) and record == dict(self.intents[key],ledgerId=record['ledgerId'])
                     and rows[0][0] == canonical(record) and digest(record) == pin, 'BINDING_DRIFT')
            self.latest[project] = key
            self.successes[key] = seq,pin
            if seq == 1:
                self.verify_seal(key,pin)
        pending = set(self.intents) - set(self.successes)
        need(len(pending) <= 1, 'UNKNOWN_HISTORY')
        self.pending = next(iter(pending), None)
        if not self.successes and os.path.lexists(self.first):
            need(self.pending and private_record(self.first)['requestId'] == self.pending, 'FIRST_DRIFT')
        known = {directory(p).name for p in self.bindings.iterdir()}
        need(set(self.successes) <= known <= set(self.intents), 'UNKNOWN_HISTORY')
        for key in known:
            project = self.intents[key]['admission']['projectId']
            folder = self.bindings/key
            need({p.name for p in folder.iterdir()} <= {project,project+'.grant'}, 'UNKNOWN_HISTORY')
            if os.path.lexists(folder/project):
                allowed = {'journal.sqlite3','journal.sqlite3-journal'}
                need({p.name for p in directory(folder/project).iterdir()} <= allowed, 'UNKNOWN_HISTORY')

    def lineage(self, approval):
        prior = self.latest.get(approval['projectId'])
        need(approval['previous'] == prior, 'PREVIOUS_ADMISSION_REQUIRED')
        for key in self.successes:
            old = self.intents[key]['admission']
            same = old['projectId'] == approval['projectId']
            need((old['repositoryId'] == approval['repositoryId']) == same
                 and (old['repository'] == approval['repository']) == same
                 and not overlap(old['root'],approval['root']), 'ADMISSION_DRIFT')

    def active(self, folder, binding):
        key = self.latest.get(binding['config']['projectId'])
        need(not self.pending and key and folder == self.bindings/key
             and digest(binding) == self.successes[key][1], 'INACTIVE_ADMISSION')

    def prepare(self, key, pinned):
        # A crash even during discovery must not cause a repeat adapter call.
        with self.db:
            self.db.execute('INSERT INTO intents VALUES(?,?,?)',
                            (key, canonical(pinned['admission']), canonical(pinned)))
        self.intents[key] = pinned

    def observed(self, key, frozen):
        pinned = self.intents[key]
        with self.db:
            need(self.db.execute('UPDATE intents SET frozen=? WHERE requestId=? AND frozen=?',
                                 (canonical(frozen), key, canonical(pinned))).rowcount == 1,
                 'REGISTRATION_DRIFT')
        self.intents[key] = frozen

    def seal(self, key, pin):
        return dict(schema='runtime-production-first/v1',anchorDigest=digest(self.anchor),requestId=key,
                    approvalDigest=digest(self.intents[key]['admission']),bindingDigest=pin,sequence=1)

    def verify_seal(self, key, pin):
        need(canonical(private_record(self.first)) == canonical(self.seal(key,pin)), 'FIRST_DRIFT')

    def complete(self, key, binding):
        seq, pin = len(self.successes)+1, digest(binding)
        need(binding == dict(self.intents[key],ledgerId=binding['ledgerId']), 'BINDING_DRIFT')
        if seq == 1:
            # A crash between the seal and the success leaves one recoverable
            # intent. The identical seal is required before it can be completed.
            if not os.path.lexists(self.first):
                write(self.first, canonical(self.seal(key,pin)))
                flush_directory(self.base)
            self.verify_seal(key,pin)
        with self.db:
            self.db.execute('INSERT INTO successes VALUES(?,?,?)', (seq,key,pin))
        return seq
