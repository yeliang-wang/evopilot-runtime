"""Classify release recovery from bounded facts and retain redacted observations."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
from stat import S_ISDIR, S_ISREG


RULESET_VERSION = "datarig-release-recovery/v1"
RESUME_PIPELINE_OBSERVATION = "RESUME_PIPELINE_OBSERVATION"
RESAMPLE_SITE_CLOCK = "RESAMPLE_SITE_CLOCK"
REPRODUCE_OFFLINE = "REPRODUCE_OFFLINE"
RECONCILE_WITHOUT_REPLAY = "RECONCILE_WITHOUT_REPLAY"

_STAGES = {"INPUTS", "PIPELINE_OBSERVATION", "PRE_PROBE", "TERMINAL_COLLECTION", "OTHER"}
_CODES = {
    "RC_RELEASE_TITLE_INVALID",
    "PIPELINE_OBSERVATION_TIMEOUT",
    "TEST_SITE_CLOCK_SAMPLE_UNVERIFIED",
    "TEST_SITE_COMMON_WINDOW_TOO_SHORT",
    "TEST_DUAL_SITE_EVIDENCE_UNVERIFIED",
    "FORMAL_RECEIPT_SCHEMA_MISMATCH",
    "UNKNOWN",
}
_MUTATION_STATES = {"READ_ONLY", "NOT_STARTED", "TERMINAL", "UNKNOWN"}
_ACTIVE_PIPELINES = {"created", "waiting_for_resource", "preparing", "pending", "running", "scheduled"}
_PIPELINE_STATES = _ACTIVE_PIPELINES | {"success", "failed", "canceled", "skipped", "manual"}
_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}")
_PROJECT = re.compile(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*")
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def validate_release_title(version: str, release_notes: bytes) -> None:
    """Apply the formal importer's exact byte check before submitting CI."""
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ValueError("RC_RELEASE_VERSION_INVALID")
    expected = f"# DataRig {version}".encode("ascii")
    if not isinstance(release_notes, bytes) or expected not in release_notes.split(b"\n"):
        raise ValueError("RC_RELEASE_TITLE_INVALID")


def recovery_action(code: str, *, stage: str, mutation_state: str,
                    expected_pipeline_id: int | None = None, observed_pipeline_id: int | None = None,
                    pipeline_state: str | None = None, approved_window_digest: str | None = None,
                    observed_window_digest: str | None = None) -> str:
    """Recommend observation or local regression work. Never authorize a mutation."""
    if not all(isinstance(value, str) for value in (code, stage, mutation_state)):
        return RECONCILE_WITHOUT_REPLAY
    if (code == "PIPELINE_OBSERVATION_TIMEOUT" and stage == "PIPELINE_OBSERVATION"
            and mutation_state == "READ_ONLY" and type(expected_pipeline_id) is int and expected_pipeline_id > 0
            and type(observed_pipeline_id) is int and observed_pipeline_id == expected_pipeline_id
            and isinstance(pipeline_state, str) and pipeline_state in _ACTIVE_PIPELINES | {"success"}):
        return RESUME_PIPELINE_OBSERVATION
    if (code in {"TEST_SITE_CLOCK_SAMPLE_UNVERIFIED", "TEST_SITE_COMMON_WINDOW_TOO_SHORT"}
            and stage == "PRE_PROBE" and mutation_state == "NOT_STARTED"
            and isinstance(approved_window_digest, str) and _DIGEST.fullmatch(approved_window_digest)
            and approved_window_digest == observed_window_digest):
        return RESAMPLE_SITE_CLOCK
    if ((code == "RC_RELEASE_TITLE_INVALID" and stage == "INPUTS" and mutation_state == "NOT_STARTED")
            or (code in {"TEST_DUAL_SITE_EVIDENCE_UNVERIFIED", "FORMAL_RECEIPT_SCHEMA_MISMATCH"}
                and stage == "TERMINAL_COLLECTION" and mutation_state == "TERMINAL")):
        return REPRODUCE_OFFLINE
    return RECONCILE_WITHOUT_REPLAY


@dataclass(frozen=True)
class LearningScope:
    tenant: str
    operator: str
    project: str

    def __post_init__(self) -> None:
        if (not all(isinstance(identity, str) and _IDENTITY.fullmatch(identity)
                    for identity in (self.tenant, self.operator))
                or not isinstance(self.project, str) or not 0 < len(self.project) <= 255
                or not _PROJECT.fullmatch(self.project)
                or any(part in {".", ".."} for part in self.project.split("/"))):
            raise ValueError("Release observations require tenant, operator and project identities")


@dataclass(frozen=True)
class ReleaseObservation:
    stage: str
    code: str
    mutation_state: str
    evidence_digest: str
    expected_pipeline_id: int | None = None
    observed_pipeline_id: int | None = None
    pipeline_state: str | None = None
    approved_window_digest: str | None = None
    observed_window_digest: str | None = None

    def __post_init__(self) -> None:
        if (not isinstance(self.stage, str) or self.stage not in _STAGES
                or not isinstance(self.code, str) or self.code not in _CODES
                or not isinstance(self.mutation_state, str) or self.mutation_state not in _MUTATION_STATES
                or not isinstance(self.evidence_digest, str) or not _DIGEST.fullmatch(self.evidence_digest)):
            raise ValueError("Release observation requires a known stage, classification and evidence digest")
        if any(value is not None and (type(value) is not int or value < 1)
               for value in (self.expected_pipeline_id, self.observed_pipeline_id)):
            raise ValueError("Release observation Pipeline IDs must be positive integers")
        if self.pipeline_state is not None and (not isinstance(self.pipeline_state, str)
                                                or self.pipeline_state not in _PIPELINE_STATES):
            raise ValueError("Release observation requires a known Pipeline state")
        if any(value is not None and (not isinstance(value, str) or not _DIGEST.fullmatch(value))
               for value in (self.approved_window_digest, self.observed_window_digest)):
            raise ValueError("Release observation window references must be exact digests")


def _encoded(document: dict) -> bytes:
    return (json.dumps(document, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _open_private_directory(path: str | Path, *, parent: int | None = None) -> int:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    status = os.fstat(fd)
    if not S_ISDIR(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o077:
        os.close(fd)
        raise ValueError("Release learning directories must be owner-only")
    return fd


def record_observation(root: Path, scope: LearningScope, observation: ReleaseObservation) -> Path:
    """Retain versioned facts under one scope. Shared rules change through regression-tested source."""
    if type(scope) is not LearningScope or type(observation) is not ReleaseObservation:
        raise ValueError("Release learning requires a validated scope and observation")
    root = Path(root)
    if not root.is_absolute() or root.resolve() != root or root.is_relative_to(Path(__file__).resolve().parents[2]):
        raise ValueError("Release learning requires a private path outside the source checkout")
    directory_name = sha256(_encoded(asdict(scope))).hexdigest()
    facts = asdict(observation)
    evidence_digest = facts.pop("evidence_digest")
    record = {
        "schema": "datarig-release-observation/v1",
        "ruleset": RULESET_VERSION,
        "scope": asdict(scope),
        "evidenceDigest": evidence_digest,
        "facts": facts,
        "action": recovery_action(**facts),
    }
    contents = _encoded(record)
    name = sha256(contents).hexdigest() + ".json"
    root.mkdir(mode=0o700, exist_ok=True)
    parent = _open_private_directory(root)
    try:
        try:
            os.mkdir(directory_name, mode=0o700, dir_fd=parent)
            os.fsync(parent)
        except FileExistsError:
            pass
        folder = _open_private_directory(directory_name, parent=parent)
        try:
            temporary = ".observation-" + secrets.token_hex(12)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(contents)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, name, src_dir_fd=folder, dst_dir_fd=folder, follow_symlinks=False)
                    os.fsync(folder)
                except FileExistsError:
                    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                    with os.fdopen(fd, "rb") as retained:
                        status = os.fstat(retained.fileno())
                        if (not S_ISREG(status.st_mode) or status.st_uid != os.getuid() or status.st_mode & 0o077
                                or retained.read(len(contents) + 1) != contents):
                            raise ValueError("Retained release observation changed")
            finally:
                os.unlink(temporary, dir_fd=folder)
        finally:
            os.close(folder)
    finally:
        os.close(parent)
    return root / directory_name / name
