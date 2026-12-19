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

from project_protocol import canonical, directory, file, need, write, digest


@contextmanager
def locked(directory_path):
    fd = os.open(directory(directory_path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


class Ledger:
    def __init__(self, home, project, create):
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
        self.db = sqlite3.connect(str(path), timeout=2)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS registration(id INTEGER PRIMARY KEY CHECK(id=1),
                binding BLOB NOT NULL, grantHash TEXT NOT NULL, revoked INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS pending_registration(id INTEGER PRIMARY KEY CHECK(id=1),
                binding BLOB NOT NULL, grantHash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, data BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, run TEXT NOT NULL, data BLOB NOT NULL);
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
            self.db.execute('INSERT INTO events(run,data) VALUES(?,?)', (run, canonical(event)))
            self.db.execute('INSERT INTO runs VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data',
                            (run, canonical(state)))

    def events(self, run):
        return [json.loads(row[0]) for row in self.db.execute(
            'SELECT data FROM events WHERE run=? ORDER BY seq', (run,))]
