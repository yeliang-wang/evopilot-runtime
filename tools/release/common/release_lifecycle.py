"""DataRig (Apache-2.0), extracted for reuse. Provider imports and stage bindings separated."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from types import SimpleNamespace
from .lifecycle_heartbeat import LifecycleHeartbeat

# GitLab's specific exception type is absent on non-GitLab hosts.
operator = SimpleNamespace(ApiError=())
STAGES = ()
STATE_SCHEMA = "datarig-release-lifecycle-state/v1"
MAX_INPUT = 16 * 1024 * 1024
COMMIT = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class Waiting(RuntimeError):
    """An exact approval or an authoritative result remains pending."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_bytes(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_INPUT + 1)
    require(len(data) <= MAX_INPUT, "Release lifecycle input exceeds the size limit")
    return data


def read(path):
    return json.loads(read_bytes(path))


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def atomic_bytes(path, data):
    fd, temporary = tempfile.mkstemp(prefix=".new-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        Path(temporary).unlink(missing_ok=True)


def atomic_write(path, value):
    atomic_bytes(path, (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode())


def private_path(value):
    path = Path(value)
    require(path.is_absolute() and path == path.resolve(), "Release lifecycle paths must be canonical and absolute")
    return path


def verify_checkout(repo, source, *, include_untracked=False):
    require(subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                    text=True).strip() == source,
            "Check out the exact controller commit before local verification")
    untracked = "normal" if include_untracked else "no"
    require(not subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain", f"--untracked-files={untracked}"]),
            "Use a clean checkout for release verification")


class Lifecycle:
    def __init__(self, directory, plan, state, workflow):
        self.directory = directory
        self.plan = plan
        self.state = state
        self.workflow = workflow
        self.repo = Path(plan["repo"])
        self.product_repo = Path(plan.get("productRepo", plan["repo"]))
        self.site_workspace = Path(plan["siteWorkspace"])
        self.source_commit = plan["sourceCommit"]
        self.candidate_id = self.state.get("candidateId", plan.get("candidateId"))
        self.candidate = None

    def save(self):
        atomic_write(self.directory / "state.json", self.state)

    def input(self, name, *, field=None, optional=False):
        path = (Path(self.plan[field]) if field in self.plan
                else Path(self.plan["inputsDir"]) / name)
        if not path.is_file():
            if optional and name not in self.state["inputDigests"]:
                return None
            raise Waiting("待提供输入 " + name)
        path = private_path(path)
        require(not any(path.is_relative_to(repo) for repo in (self.repo, self.product_repo)),
                "Release approval and private input files belong outside the source tree")
        data = read_bytes(path)
        checksum = digest(data)
        previous = self.state["inputDigests"].get(name)
        require(previous in (None, checksum), "Already-bound lifecycle input changed: " + name)
        # Pass an immutable private byte copy to the step and keep its deterministic identity on resume.
        target = self.directory / "inputs" / name
        if not target.exists():
            atomic_bytes(target, data)
        require(digest(read_bytes(target)) == checksum, "Retained lifecycle input changed: " + name)
        if previous is None:
            self.state["inputDigests"][name] = checksum
            self.save()
        return target

    def run_stages(self):
        for index, (key, label) in enumerate(STAGES):
            if self.state["stages"].get(key, {}).get("state") == "COMPLETE":
                continue
            self.state.update(activeStage=key, state="RUNNING")
            self.state.pop("detail", None)
            self.save()
            with LifecycleHeartbeat(label) as heartbeat:
                try:
                    evidence = getattr(self, key)(heartbeat)
                except Waiting as error:
                    self.state.update(state="WAITING", detail=str(error))
                    self.progress(label, "等待审批或远程回执", index, blocked=1)
                    break
                except (KeyError, TypeError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
                    detail = (f"GitLab API 请求未确认（HTTP {error.status}）" if isinstance(error, operator.ApiError)
                              else str(error))
                    self.state.update(state="BLOCKED", detail=detail[:512])
                    self.progress(label, "已保存断点和现有证据", index, blocked=1)
                    break
                self.state["stages"][key] = {"state": "COMPLETE", **evidence}
                self.save()
                self.progress(label, "本阶段已取得证据", index + 1)
        else:
            self.state.update(state="PUBLISHED", activeStage=None)
        self.save()


    @staticmethod
    def progress(label, activity, completed, *, blocked=0):
        print(f"[发布进度] 阶段 {label}｜{activity}｜已完成 / 失败 / 阻塞 / 总项数 "
              f"{completed} / 0 / {blocked} / {len(STAGES)}", file=sys.stderr, flush=True)


def load_state(directory):
    state = read(directory / "state.json")
    require(state.get("schema") == STATE_SCHEMA and state["planDigest"] == digest(read_bytes(directory / "plan.json")),
            "Frozen release lifecycle plan changed")
    return state

def show_state(state):
    print(json.dumps({key: value for key, value in state.items()
                      if key not in {"inputDigests", "authorizedManifest"}}, ensure_ascii=False))
    return 2 if state["state"] == "BLOCKED" else 0

