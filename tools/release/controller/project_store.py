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

from project_protocol import canonical, directory, file, need, write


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
        self.db = sqlite3.connect(str(path), timeout=2)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS registration(id INTEGER PRIMARY KEY CHECK(id=1),
                binding BLOB NOT NULL, grantHash TEXT NOT NULL, revoked INTEGER NOT NULL);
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

    def register(self, binding):
        token = secrets.token_bytes(32)
        write(self.grant, token)
        with self.db:
            self.db.execute('INSERT INTO registration VALUES(1,?,?,0)',
                            (canonical(binding), sha256(token).hexdigest()))

    def authorize(self, path):
        row = self.db.execute('SELECT grantHash, revoked FROM registration').fetchone()
        need(row and not row[1], 'REVOKED')
        need(path == self.grant and not path.stat().st_mode & 0o077, 'GRANT_SCOPE')
        need(secrets.compare_digest(row[0], sha256(file(path,32)).hexdigest()),
             'GRANT_REJECTED')

    def revoke(self):
        with self.db:
            need(self.db.execute('UPDATE registration SET revoked=1').rowcount, 'NOT_REGISTERED')
        self.grant.unlink(missing_ok=True)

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
