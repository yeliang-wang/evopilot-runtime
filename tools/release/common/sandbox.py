from __future__ import annotations

from dataclasses import dataclass
import hashlib

import json

from pathlib import Path, PurePosixPath
import re

from typing import Callable, Protocol

TERMINAL = {"PASS", "FAIL", "BLOCKED_BY_DEPENDENCY", "NOT_EXECUTED_SAFETY_STOP"}
CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")

class AcceptanceError(ValueError):
    """A plan or an observation violates the acceptance contract."""

def require(condition: bool, message: str) -> None:
    if not condition:
        raise AcceptanceError(message)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as stream:
        value = json.load(stream, object_pairs_hook=unique_keys)
    require(isinstance(value, dict), f"Expected an object in {path.name}")
    return value


def unique_keys(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result

def order_cases(cases: list[dict]) -> list[dict]:
    pending = {}
    for case in cases:
        case_id = case.get("id")
        require(isinstance(case_id, str) and CASE_ID.fullmatch(case_id) is not None,
                f"Invalid case ID: {case_id}")
        require(case_id not in pending, f"Duplicate case ID: {case_id}")
        dependencies = case.get("dependsOn")
        require(isinstance(dependencies, list) and all(isinstance(key, str) for key in dependencies),
                f"Invalid dependencies: {case_id}")
        require(len(set(dependencies)) == len(dependencies), f"Duplicate dependencies: {case_id}")
        pending[case_id] = case
    ordered = []
    ready = set()
    for case_id, case in pending.items():
        require(set(case["dependsOn"]) <= pending.keys(), f"Unknown dependency: {case_id}")
    while pending:
        available = [key for key, case in pending.items() if set(case["dependsOn"]) <= ready]
        require(bool(available), "Cycle in the case dependencies")
        for key in available:
            ordered.append(pending.pop(key))
            ready.add(key)
    return ordered

@dataclass(frozen=True)
class Observation:
    operation_id: str
    state: str
    evidence: dict
    cleanup_verified: bool = False


class NativeExecutor(Protocol):
    def start(self, case: dict, operation_id: str) -> Observation: ...
    def observe(self, operation_id: str) -> Observation: ...


def execute_cases(record, target: str, cases: list[dict], executor: NativeExecutor,
                  check_assertions: Callable[[dict, dict], dict] | None = None) -> dict:
    """Execute after admission. Durable intents let recovery observe rather than resubmit."""
    require(check_assertions is not None or not any(case.get("assertions") for case in cases),
            "Business cases require a verifier over the frozen fixtures and native observations")
    state = record.state() or {"cases": {}}
    results = state["cases"]
    for case in cases:
        case_id = case["id"]
        key = f"{target}:{case_id}"
        operation_id = "e2e-" + hashlib.sha256(f"{record.run_id}:{key}".encode()).hexdigest()[:48]
        if results.get(key, {}).get("status") in TERMINAL:
            continue
        if state.get("safetyStop"):
            results[key] = {"status": "NOT_EXECUTED_SAFETY_STOP"}
        elif any(results.get(f"{target}:{dependency}", {}).get("status") != "PASS"
                 for dependency in case["dependsOn"]):
            results[key] = {"status": "BLOCKED_BY_DEPENDENCY"}
        else:
            intent = {"case": key, "operationId": operation_id}
            previous = record.intent(operation_id)
            require(previous is None or previous == intent, f"Intent binding differs for {key}")
            saved = record.evidence(operation_id)
            if saved is None:
                try:
                    if previous is None:
                        record.write_intent(operation_id, intent)
                        observation = executor.start(case, operation_id)
                    else:
                        observation = executor.observe(operation_id)
                except (TimeoutError, ConnectionError):
                    observation = observe_transport(executor, operation_id)
                if observation.operation_id != operation_id:
                    observation = Observation(operation_id, "UNKNOWN", {"reason": "OBSERVATION_BINDING_MISMATCH"})
                if observation.state == "RUNNING":
                    state["decision"] = "RUNNING"
                    record.save_state(state)
                    return state
                saved = {"intent": intent, "state": observation.state,
                         "cleanupVerified": observation.cleanup_verified, "raw": observation.evidence}
                record.write_evidence(operation_id, saved)
            require(saved.get("intent") == intent, f"Evidence binding differs for {key}")
            if saved.get("state") not in {"PASS", "FAIL"} or not saved.get("cleanupVerified") or not saved.get("raw"):
                state["safetyStop"] = True
                results[key] = {"status": "FAIL", "reason": "TASK_STATE_OR_CLEANUP_UNVERIFIED"}
            else:
                status = saved["state"]
                result = {"status": status, "evidenceId": operation_id}
                if status == "PASS" and case.get("assertions"):
                    checks = check_assertions(case, saved["raw"])
                    require(checks.get("caseId") == case_id and type(checks.get("passed")) is bool,
                            f"Assertion report binding differs for {key}")
                    result.update(status="PASS" if checks["passed"] else "FAIL", assertions=checks)
                results[key] = result
        record.save_state(state)
    state["decision"] = "PASS" if results and all(row["status"] == "PASS" for row in results.values()) else "FAIL"
    record.save_state(state)
    return state


def observe_transport(executor: NativeExecutor, operation_id: str) -> Observation:
    try:
        return executor.observe(operation_id)
    except (TimeoutError, ConnectionError):
        return Observation(operation_id, "UNKNOWN", {"reason": "TRANSPORT_UNVERIFIED"})
