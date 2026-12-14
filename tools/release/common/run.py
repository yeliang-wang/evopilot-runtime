"""DataRig (Apache-2.0), extracted for reuse. The host supplies the checks and identity."""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from runpy import run_path
import subprocess
import sys
import tempfile
import uuid


from .lifecycle_heartbeat import LifecycleHeartbeat

REPORT_SCHEMA = "datarig-ci-checks/v1"
RUN_ID_ENV = "DATARIG_CI_CHECK_RUN_ID"
VALID_STATUS = {"PASS", "FAIL", "BLOCKED"}


@dataclass(frozen=True)
class Check:
    id: str
    script: str
    assertion: str

    @property
    def argv(self):
        return [sys.executable, "-B", self.script]


def python_environment():
    env = os.environ.copy()
    # Several legacy standalone test scripts use assert statements.
    env.pop("PYTHONOPTIMIZE", None)
    return env


def file_digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def result_row(check, output, status, reason, exit_code=None):
    return {
        "id": check.id,
        "command": ["python3", "-B", check.script],
        "status": status,
        "reason": reason,
        "exitCode": exit_code,
        "evidence": output.name,
        "evidenceDigest": file_digest(output),
    }


def run_check(check, output):
    log = output / f"{check.id}.log"
    try:
        child = subprocess.run(
            check.argv, cwd=REPO, env=python_environment(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", check=False, timeout=300,
        )
    except subprocess.TimeoutExpired as error:
        log.write_bytes(error.stdout or b"")
        return result_row(check, log, "BLOCKED", "check exceeded its 300-second budget")
    except OSError as error:
        log.write_text(type(error).__name__ + "\n", encoding="utf-8")
        return result_row(check, log, "BLOCKED", "could not start the check")
    log.write_text(child.stdout, encoding="utf-8")
    if child.returncode:
        return result_row(check, log, "FAIL", "check returned a nonzero status", child.returncode)
    if not re.search(check.assertion, child.stdout, re.MULTILINE):
        return result_row(check, log, "FAIL", "required assertion receipt is absent", 0)
    return result_row(check, log, "PASS", "required assertion receipt verified", 0)


def counts(rows):
    return {
        "completed": sum(row["status"] == "PASS" for row in rows),
        "failed": sum(row["status"] == "FAIL" for row in rows),
        "blocked": sum(row["status"] == "BLOCKED" for row in rows),
        "total": len(rows),
    }


def progress_counts(summary, total):
    # Progress counts finished failures as completed, while legacy receipts count passes only.
    return {**summary, "completed": summary["completed"] + summary["failed"], "total": total}


def verdict(rows):
    if [row["id"] for row in rows] != [check.id for check in CHECKS]:
        return "FAIL"
    if not rows or any(row["status"] not in VALID_STATUS for row in rows):
        return "FAIL"
    if any(row["status"] == "FAIL" for row in rows):
        return "FAIL"
    if any(row["status"] == "BLOCKED" for row in rows):
        return "BLOCKED"
    return "PASS"


def write_report(path, report):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".report-", mode="w", encoding="utf-8", delete=False,
    ) as stream:
        temporary = Path(stream.name)
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def run_checks(output):
    with LifecycleHeartbeat("固定 CI 检查") as heartbeat:
        heartbeat.set_activity("核对提交和检查清单")
        run_id = os.environ.get(RUN_ID_ENV) or uuid.uuid4().hex
        binding = identity()
        rows = []
        heartbeat.observe("已核对检查清单", completed=0, failed=0, blocked=0, total=len(CHECKS), status="RUNNING")
        for check in CHECKS:
            heartbeat.set_activity(f"运行检查 {check.id}")
            row = run_check(check, output)
            rows.append(row)
            heartbeat.observe(f"检查 {check.id}：{row['status']}",
                              **progress_counts(counts(rows), len(CHECKS)), status="RUNNING")
            print(
                f"[{row['status']}] {row['id']} {' '.join(row['command'])} | "
                f"{row['reason']} | {output / row['evidence']}",
                flush=True,
            )
            if row["status"] != "PASS":
                print((output / row["evidence"]).read_text(encoding="utf-8"), end="", flush=True)
        heartbeat.set_activity("写入固定检查回执")
        summary = counts(rows)
        status = verdict(rows)
        report = {
            "schema": REPORT_SCHEMA, "runId": run_id, **binding,
            "status": status, "summary": summary, "checks": rows,
        }
        write_report(output / "result.json", report)
        heartbeat.observe("固定检查回执已写入", **progress_counts(summary, len(CHECKS)), status=status)
        print("已完成 / 失败 / 阻塞 / 总项数  " + " / ".join(map(str, summary.values())))
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]


def read_current_receipt(output, run_id, binding):
    path = output / "result.json"
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
        rows = receipt["checks"]
        if (receipt["schema"] == REPORT_SCHEMA and receipt["runId"] == run_id
                and all(receipt[key] == value for key, value in binding.items())
                and receipt["summary"] == counts(rows)
                and receipt["status"] == verdict(rows)
                and len(rows) == len(CHECKS)
                and all(row["id"] == check.id
                        and row["command"] == ["python3", "-B", check.script]
                        and row["evidence"] == f"{check.id}.log"
                        and valid_result_code(row)
                        and row["evidenceDigest"] == file_digest(output / row["evidence"])
                        for row, check in zip(rows, CHECKS))):
            return receipt
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def valid_result_code(row):
    code = row["exitCode"]
    if row["status"] == "BLOCKED":
        return code is None
    if row["status"] == "PASS":
        return type(code) is int and code == 0
    # A zero-exit command can still fail if its required assertion receipt is absent.
    return row["status"] == "FAIL" and type(code) is int


