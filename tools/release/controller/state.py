"""Runtime-only SQLite journal. A durable intent is not permission to dispatch."""

from __future__ import annotations

import fcntl
import json
import os
import sqlite3
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import store
from common.release_lifecycle import digest, private_path, require

_REPO = Path(__file__).resolve().parents[3]
_APPLICATION = 0x45565253  # EVRS
_SCHEMA = (
    """CREATE TABLE runs (
        id TEXT PRIMARY KEY, repository TEXT COLLATE NOCASE, version TEXT,
        plan TEXT NOT NULL, head TEXT NOT NULL, count INTEGER NOT NULL,
        UNIQUE(repository, version))""",
    """CREATE TABLE events (
        run TEXT REFERENCES runs(id), seq INTEGER, kind TEXT NOT NULL, stage TEXT NOT NULL,
        at INTEGER NOT NULL, data TEXT NOT NULL, request TEXT UNIQUE, hash TEXT NOT NULL,
        PRIMARY KEY(run, seq))""",
)


def _encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def _identifier(value: str) -> str:
    require(isinstance(value, str) and 0 < len(value) <= 512 and value.strip() == value
            and value.isprintable(), "Invalid release journal identifier")
    return value


def _object(value: dict) -> str:
    try:
        return store._json_bytes(value).decode()
    except store.StoreError as error:
        raise ValueError("Invalid release journal object") from error


class ReleaseState:
    """Keep the original plan and a hash-linked, append-only log under one lock.

    The rolling head detects lost or altered records. It is not a signature:
    admissibility still requires independent checks of the original evidence.
    """

    def __init__(self, directory: str | Path, read_only: bool = False):
        root = private_path(directory)
        require(not root.is_relative_to(_REPO), "Release journal belongs outside source")
        self.path = root / "release.sqlite3"
        self.read_only = read_only
        try:
            directory_fd = store._absolute_directory(root, create=not read_only)
            try:
                # Serialize first creation separately. Never replace missing or
                # truncated state with a new empty journal after a restart.
                fcntl.flock(directory_fd, fcntl.LOCK_SH if read_only else fcntl.LOCK_EX)
                self._open(directory_fd)
            finally:
                os.close(directory_fd)
        except store.StoreError as error:
            raise ValueError("Invalid private release journal") from error

    def _open(self, directory_fd: int) -> None:
        marker = "release.sqlite3.initialized"
        expected = {"application": _APPLICATION, "version": 1}
        retained = store._read(directory_fd, marker)
        create = retained is None and not self.read_only
        if create:
            require(not self.path.exists(), "Unidentified release journal")
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        else:
            require(retained == expected and self.path.exists(), "Missing original release journal")
        info = self.path.lstat()
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
                and info.st_uid == os.geteuid() and info.st_nlink == 1,
                "Expected private release journal file")
        mode = "ro" if self.read_only else "rw"
        self._db = sqlite3.connect(self.path.as_uri() + "?mode=" + mode, uri=True,
                                   isolation_level=None, timeout=15)
        try:
            self._db.execute("PRAGMA trusted_schema = OFF")
            self._db.execute("PRAGMA foreign_keys = ON")
            if self.read_only:
                self._db.execute("PRAGMA query_only = ON")
            else:
                self._db.execute("PRAGMA synchronous = FULL")
                self._db.execute("PRAGMA fullfsync = ON")
            with self._transaction(write=not self.read_only, initialize=create) as db:
                if create:
                    for ddl in _SCHEMA:
                        db.execute(ddl)
                    db.execute(f"PRAGMA application_id = {_APPLICATION}")
                    db.execute("PRAGMA user_version = 1")

            if create:
                store._publish(directory_fd, marker, expected, replace=False)
        except BaseException:
            self.close()
            raise

    @contextmanager
    def _transaction(self, write: bool = False, initialize: bool = False):
        require(not (write and self.read_only), "Read-only release journal")
        with self._db as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            # A newer controller may have upgraded this database since open.
            if not initialize:
                app = db.execute("PRAGMA application_id").fetchone()[0]
                version = db.execute("PRAGMA user_version").fetchone()[0]
                schema = tuple(row[0] for row in db.execute(
                    "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY rowid"))
                require((app, version, schema) == (_APPLICATION, 1, _SCHEMA),
                        "Unknown or changed release journal schema")
            yield db

    def close(self) -> None:
        self._db.close()

    def _read(self, run_id: str) -> dict:
        row = self._db.execute("SELECT repository,version,plan,head,count FROM runs WHERE id=?",
                               (_identifier(run_id),)).fetchone()
        require(row is not None, "Unknown release run")
        repo, version, plan, head, count = row
        frozen = json.loads(plan)
        require(isinstance(frozen, dict) and (repo, version) == (frozen.get("repository"), frozen.get("version")),
                "Release plan identity changed")
        previous = digest(plan.encode())
        latest, latest_state, intents, receipts = None, None, {}, {}
        for seq, kind, stage, at, raw, request, checksum in self._db.execute(
                "SELECT seq,kind,stage,at,data,request,hash FROM events WHERE run=? ORDER BY seq",
                (run_id,)):
            expected = digest(_encode([previous, run_id, seq, kind, stage, at, raw, request]).encode())
            require(expected == checksum, "Release journal event changed")
            previous = checksum
            data = json.loads(raw)
            latest = dict(sequence=seq, stage=stage, kind=kind, atNs=at, data=data, digest=checksum)
            if kind == "event":
                latest_state = data
            elif kind == "intent":
                intents[stage] = dict(action=stage, requestId=request, binding=data)
            elif kind == "receipt":
                receipts[stage] = data
        require(latest is not None and latest["sequence"] == count and previous == head,
                "Release journal is incomplete")
        return dict(runId=run_id, repository=repo, version=version, planDigest=digest(plan.encode()),
                    latest=latest, latestState=latest_state, eventCount=count,
                    intents=intents, receipts=receipts)

    def _append(self, run_id: str, count: int, head: str, kind: str, stage: str,
                data: dict, request: Optional[str] = None) -> None:
        fields = [run_id, count + 1, kind, _identifier(stage), time.time_ns(), _object(data), request]
        checksum = digest(_encode([head, *fields]).encode())
        self._db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)", (*fields, checksum))
        self._db.execute("UPDATE runs SET head=?, count=count+1 WHERE id=?", (checksum, run_id))

    def _add(self, snapshot: dict, kind: str, stage: str, data: dict,
             request: Optional[str] = None) -> None:
        self._append(snapshot["runId"], snapshot["eventCount"], snapshot["latest"]["digest"],
                     kind, stage, data, request)

    def begin(self, run_id: str, plan: dict) -> None:
        raw = _object(plan)
        repo, version = _identifier(plan.get("repository")), _identifier(plan.get("version"))
        with self._transaction(write=True) as db:
            if db.execute("SELECT 1 FROM runs WHERE id=?", (_identifier(run_id),)).fetchone():
                self._check(run_id, raw)
                return
            require(not db.execute("SELECT 1 FROM runs WHERE repository=? AND version=?",
                                   (repo, version)).fetchone(), "Resume the existing release run")
            checksum = digest(raw.encode())
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?,0)", (run_id, repo, version, raw, checksum))
            self._append(run_id, 0, checksum, "plan", "S0", {"planDigest": checksum})

    def _check(self, run_id: str, raw: str) -> None:
        require(self._read(run_id)["planDigest"] == digest(raw.encode()), "Frozen release plan changed")

    def check(self, run_id: str, plan: dict) -> None:
        with self._transaction():
            self._check(run_id, _object(plan))

    def record(self, run_id: str, stage: str, data: dict) -> None:
        with self._transaction(write=True):
            self._add(self._read(run_id), "event", stage, data)

    def status(self, run_id: str) -> dict:
        with self._transaction():
            view = self._read(run_id)
            intents, receipts = view.pop("intents"), view.pop("receipts")
            view["pending"] = [item for key, item in intents.items() if key not in receipts]
            return view

    def event_history(self, run_id: str):
        """Read the hash-checked sequence of local observations in one snapshot."""
        with self._transaction():
            self._read(run_id)
            return [(stage, json.loads(raw)) for stage, raw in self._db.execute(
                "SELECT stage, data FROM events WHERE run=? AND kind='event' ORDER BY seq", (run_id,))]

    def intent(self, run_id: str, action: str) -> Optional[dict]:
        """Read the original binding even after the receipt has been reconciled."""
        with self._transaction():
            return self._read(run_id)["intents"].get(_identifier(action))

    def has_intent(self, run_id: str, action: str) -> bool:
        with self._transaction():
            return _identifier(action) in self._read(run_id)["intents"]

    def receipt(self, run_id: str, action: str) -> Optional[dict]:
        with self._transaction():
            return self._read(run_id)["receipts"].get(_identifier(action))

    @staticmethod
    def _matches(view: dict, action: str, request_id: str, binding: dict) -> bool:
        original = view["intents"].get(_identifier(action))
        request = dict(action=action, requestId=_identifier(request_id), binding=binding)
        require(isinstance(binding, dict) and binding, "Missing release request binding")
        require(original is None or _object(original) == _object(request), "Release request changed")
        return original is not None

    def claim(self, run_id: str, action: str, request_id: str, binding: dict) -> bool:
        """Only the first caller may dispatch. Every subsequent call must observe."""
        with self._transaction(write=True) as db:
            view = self._read(run_id)
            if self._matches(view, action, request_id, binding):
                return False
            require(not db.execute("SELECT 1 FROM events WHERE request=?", (request_id,)).fetchone(),
                    "Release request already bound")
            self._add(view, "intent", action, binding, request_id)
            return True

    def reconcile(self, run_id: str, action: str, request_id: str, binding: dict, receipt: dict) -> None:
        """Persist one original result after the adapter has verified the remote object."""
        with self._transaction(write=True):
            view = self._read(run_id)
            require(self._matches(view, action, request_id, binding), "No matching release request")
            require(isinstance(receipt, dict) and receipt, "Missing release receipt")
            original = view["receipts"].get(action)
            if original is not None:
                require(_object(original) == _object(receipt), "Original release receipt changed")
                return
            self._add(view, "receipt", action, receipt)
