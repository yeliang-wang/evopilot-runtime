"""Private per-project journal. Commit requests before dispatch and preserve observations."""
from contextlib import contextmanager
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time

from project_protocol import canonical, directory, file, need, write, digest


@contextmanager
def locked(directory_path):
    fd = os.open(directory(directory_path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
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

    def events(self, run):
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT data FROM events WHERE run=? ORDER BY seq', (run,))]
