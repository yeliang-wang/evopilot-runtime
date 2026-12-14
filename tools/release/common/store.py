"""Private, durable acceptance run state. This module never invokes a product entry point."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path


class StoreError(RuntimeError):
    """A run identity, journal, or filesystem invariant could not be established."""


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}\Z")
_PENDING = re.compile(r"\.pending-[0-9a-f]{32}\Z")
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_NOFOLLOW | os.O_NONBLOCK
_MAX_BYTES = 32 * 1024 * 1024
_SCHEMA = "datarig-e2e-run-store/v1"


def _verify_json_keys(value) -> None:
    if isinstance(value, dict):
        for key, entry in value.items():
            if not isinstance(key, str):
                raise StoreError("JSON object keys must be strings")
            _verify_json_keys(entry)
    elif isinstance(value, (list, tuple)):
        for entry in value:
            _verify_json_keys(entry)


def _json_bytes(value: dict) -> bytes:
    if not isinstance(value, dict):
        raise StoreError("a store document must be a JSON object")
    try:
        _verify_json_keys(value)
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as error:
        raise StoreError("a store document contains non-JSON data") from error
    if len(encoded) > _MAX_BYTES:
        raise StoreError("store document exceeds the size limit")
    return encoded


def canonical_sha(value: dict) -> str:
    return "sha256:" + hashlib.sha256(_json_bytes(value)).hexdigest()


def _unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise StoreError("duplicate key in a store document")
        obj[key] = value
    return obj


def _invalid_constant(_value):
    raise StoreError("invalid constant in a store document")


def _identifier(value: str, kind: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise StoreError(f"invalid {kind} identity")
    return value


def _private_directory(fd: int) -> None:
    metadata = os.fstat(fd)
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
        raise StoreError("run directories must be owned by the current user and mode 0700")


def _private_file(fd: int) -> None:
    metadata = os.fstat(fd)
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or stat.S_IMODE(metadata.st_mode) != 0o600 or metadata.st_nlink != 1):
        raise StoreError("run files must be owned single-link regular files and mode 0600")


def _directory(parent: int, name: str, *, create: bool) -> int:
    if create:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
        else:
            os.fsync(parent)
    fd = os.open(name, _DIR_FLAGS, dir_fd=parent)
    try:
        _private_directory(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _absolute_directory(path: Path, *, create: bool) -> int:
    fd = os.open(path.anchor, _DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                child = _directory(fd, part, create=True)
            os.close(fd)
            fd = child
        _private_directory(fd)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read(directory: int, name: str) -> dict | None:
    try:
        fd = os.open(name, os.O_RDONLY | _FILE_FLAGS, dir_fd=directory)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        _private_file(stream.fileno())
        if os.fstat(stream.fileno()).st_size > _MAX_BYTES:
            raise StoreError("store document exceeds the size limit")
        encoded = stream.read(_MAX_BYTES + 1)
    if len(encoded) > _MAX_BYTES:
        raise StoreError("store document exceeds the size limit")
    try:
        document = json.loads(encoded.decode("utf-8"), object_pairs_hook=_unique_pairs,
                              parse_constant=_invalid_constant)
    except (UnicodeError, ValueError, RecursionError) as error:
        raise StoreError("invalid or interrupted store document") from error
    if not isinstance(document, dict):
        raise StoreError("invalid store document")
    return document


def _publish(directory: int, name: str, document: dict, *, replace: bool) -> None:
    source = ".pending-" + uuid.uuid4().hex
    encoded = _json_bytes(document) + b"\n"
    if len(encoded) > _MAX_BYTES:
        raise StoreError("store document exceeds the size limit")
    fd = os.open(source, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FILE_FLAGS, mode=0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(source, name, src_dir_fd=directory, dst_dir_fd=directory)
        else:
            os.link(source, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
    finally:
        try:
            os.unlink(source, dir_fd=directory)
        except FileNotFoundError:
            pass
    os.fsync(directory)


class RunStore:
    """Open the existing private acceptance root, or create it without following links."""

    def __init__(self, root: Path, *, create: bool = True):
        self.root = Path(root).absolute()
        if self.root == Path(self.root.anchor) or ".." in self.root.parts:
            raise StoreError("invalid private acceptance root")
        try:
            fd = _absolute_directory(self.root, create=create)
            os.close(fd)
        except OSError as error:
            raise StoreError("cannot open the private acceptance root safely") from error

    @contextlib.contextmanager
    def lock(self, run_id: str, *, create: bool = True):
        """Hold one exclusive lock for the entire observation or update sequence."""
        run_id = _identifier(run_id, "run")
        with contextlib.ExitStack() as stack:
            try:
                root = _absolute_directory(self.root, create=False)
                stack.callback(os.close, root)
                runs = _directory(root, "runs", create=create)
                stack.callback(os.close, runs)
                run = _directory(runs, run_id, create=create)
                stack.callback(os.close, run)
                names = set(os.listdir(run))
                if not create and "plan.json" not in names:
                    raise StoreError("run does not have a frozen plan")
                if "plan.json" not in names and any(name != "run.lock" and not _PENDING.fullmatch(name) for name in names):
                    raise StoreError("run directory collides with existing data")
                flags = os.O_RDWR | _FILE_FLAGS | (os.O_CREAT if create else 0)
                lock_file = os.open("run.lock", flags, mode=0o600, dir_fd=run)
                stack.callback(os.close, lock_file)
                _private_file(lock_file)
                try:
                    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise StoreError("run is already locked") from error
            except OSError as error:
                raise StoreError("cannot open the private run safely") from error
            record = RunRecord(run, run_id)
            stack.callback(record._close)
            yield record


class RunRecord:
    """A locked run. The caller keeps the lock across native observation and durable writes."""

    def __init__(self, directory: int, run_id: str):
        self._directory = directory
        self.run_id = run_id

    def _close(self) -> None:
        self._directory = None

    @property
    def _fd(self) -> int:
        if self._directory is None:
            raise StoreError("run lock is no longer held")
        return self._directory

    def _read_payload(self, directory: int, name: str, kind: str, plan_digest: str | None) -> dict | None:
        try:
            document = _read(directory, name)
        except OSError as error:
            raise StoreError("cannot read the private run document safely") from error
        if document is None:
            return None
        if (set(document) != {"schema", "runId", "kind", "digest", "planDigest", "payload"}
                or document["schema"] != _SCHEMA or document["runId"] != self.run_id or document["kind"] != kind
                or document["planDigest"] != plan_digest or document["digest"] != canonical_sha(document["payload"])):
            raise StoreError("stored run identity or document digest differs")
        return document["payload"]

    def _write_payload(self, directory: int, name: str, kind: str, plan_digest: str | None,
                       payload: dict, *, replace: bool = False) -> None:
        try:
            _publish(directory, name, {"schema": _SCHEMA, "runId": self.run_id, "kind": kind,
                                       "planDigest": plan_digest, "digest": canonical_sha(payload),
                                       "payload": payload}, replace=replace)
        except OSError as error:
            raise StoreError("cannot publish the private run document safely") from error

    def initialize(self, frozen: dict) -> dict:
        digest = canonical_sha(frozen)
        retained = self.frozen()
        if retained is not None:
            if canonical_sha(retained) != digest:
                raise StoreError("run ID is already bound to a different frozen plan")
            return retained
        self._require_no_pending_write()
        self._write_payload(self._fd, "plan.json", "plan", None, frozen)
        return self.frozen()

    def frozen(self) -> dict | None:
        return self._read_payload(self._fd, "plan.json", "plan", None)

    def _plan_digest(self) -> str:
        frozen = self.frozen()
        if frozen is None:
            raise StoreError("run does not have a frozen plan")
        return canonical_sha(frozen)

    def state(self) -> dict | None:
        return self._read_payload(self._fd, "ledger.json", "ledger", self._plan_digest())

    def save_state(self, state: dict) -> None:
        present = self.state() is not None
        self._require_no_pending_write()
        self._write_payload(self._fd, "ledger.json", "ledger", self._plan_digest(), state, replace=present)

    @contextlib.contextmanager
    def _subdirectory(self, name: str, *, create: bool = False):
        try:
            fd = _directory(self._fd, name, create=create)
        except FileNotFoundError:
            if create:
                raise StoreError("private run directory disappeared")
            yield None
            return
        except OSError as error:
            raise StoreError("cannot open the private run subdirectory safely") from error
        try:
            yield fd
        finally:
            os.close(fd)

    def _read_attempt(self, subdirectory: str, kind: str, attempt_id: str) -> dict | None:
        assert_digest = self._plan_digest()
        attempt_id = _identifier(attempt_id, "attempt")
        with self._subdirectory(subdirectory) as fd:
            if fd is None:
                return None
            return self._read_payload(fd, attempt_id + ".json", kind + ":" + attempt_id, assert_digest)

    def intent(self, attempt_id: str) -> dict | None:
        return self._read_attempt("intents", "intent", attempt_id)

    def evidence(self, attempt_id: str) -> dict | None:
        return self._read_attempt("evidence", "evidence", attempt_id)

    def write_intent(self, attempt_id: str, payload: dict) -> None:
        attempt_id = _identifier(attempt_id, "attempt")
        if self.intent(attempt_id) is not None:
            raise StoreError("attempt already has an immutable intent")
        self._require_no_pending_write()
        with self._subdirectory("intents", create=True) as fd:
            self._write_payload(fd, attempt_id + ".json", "intent:" + attempt_id, self._plan_digest(), payload)

    def write_evidence(self, attempt_id: str, payload: dict) -> None:
        attempt_id = _identifier(attempt_id, "attempt")
        if self.intent(attempt_id) is None:
            raise StoreError("evidence has no published attempt intent")
        existing = self.evidence(attempt_id)
        if existing is not None:
            if canonical_sha(existing) != canonical_sha(payload):
                raise StoreError("attempt evidence is immutable")
            return
        self._require_no_pending_write()
        with self._subdirectory("evidence", create=True) as fd:
            self._write_payload(fd, attempt_id + ".json", "evidence:" + attempt_id, self._plan_digest(), payload)

    def pending_intents(self) -> dict[str, dict]:
        self._plan_digest()
        with self._subdirectory("intents") as fd:
            if fd is None:
                return {}
            result = {}
            for name in sorted(os.listdir(fd)):
                if _PENDING.fullmatch(name):
                    continue
                if not name.endswith(".json"):
                    raise StoreError("unexpected file in attempt intents")
                attempt_id = _identifier(name[:-5], "attempt")
                retained = self.intent(attempt_id)
                if retained is None:
                    raise StoreError("published attempt intent disappeared")
                if self.evidence(attempt_id) is None:
                    result[attempt_id] = retained
            return result

    def pending_writes(self) -> tuple[str, ...]:
        pending = [name for name in os.listdir(self._fd) if _PENDING.fullmatch(name)]
        for child in ("intents", "evidence"):
            with self._subdirectory(child) as fd:
                if fd is not None:
                    pending.extend(child + "/" + name for name in os.listdir(fd) if _PENDING.fullmatch(name))
        return tuple(sorted(pending))

    def _require_no_pending_write(self) -> None:
        if self.pending_writes():
            raise StoreError("an interrupted write must be reconciled before updating the run")
