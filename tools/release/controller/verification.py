"""Runtime v0.10 evidence adapter. Local custody never proves GitHub availability."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/release"))
from common.release_lifecycle import digest, read, read_bytes, require, verify_checkout


def _expect(actual, expected, label):
    require(isinstance(actual, dict), f"Missing {label}")
    for key, value in expected.items():
        require(type(actual.get(key)) is type(value) and actual[key] == value,
                f"{label} mismatch: {key}")


def _pins(contract, *keys):
    return {key: contract[key] for key in keys}


def _v010(contract):
    _expect(contract, {"version": "0.10.0", "tag": "v0.10.0", "platform": "darwin-arm64",
                       "workflow": ".github/workflows/ci.yml", "attempt": 1,
                       "entryMode": "SIMULATED_EXPERT", "conclusion": "success"}, "v0.10 contract")


def verify_ci(contract: dict, run: dict, artifact: dict) -> None:
    """Validate the original GitHub run and artifact API objects at read time."""
    _v010(contract)
    sha = contract["sourceCommit"]
    _expect(run, {"id": contract["runId"], "run_attempt": contract["attempt"],
                  "path": contract["workflow"], "head_branch": contract["branch"],
                  "head_sha": sha, "status": "completed", "conclusion": "success"}, "CI run")
    repo = {"id": contract["repositoryId"], "full_name": contract["repository"]}
    for key in ("repository", "head_repository"):
        _expect(run.get(key), repo, key)
    _expect(artifact, {"id": contract["artifactId"], "expired": False,
                       "name": f"evopilot-runtime-{sha}-package",
                       "digest": "sha256:" + contract["artifactSha256"]}, "CI artifact")
    _expect(artifact.get("workflow_run"), {"id": contract["runId"], "head_sha": sha,
                                           "repository_id": repo["id"],
                                           "head_repository_id": repo["id"],
                                           "head_branch": contract["branch"]}, "artifact producer")
    expiry = artifact.get("expires_at")
    require(isinstance(expiry, str) and expiry.endswith("Z") and
            datetime.fromisoformat(expiry[:-1] + "+00:00") > datetime.now(timezone.utc),
            "Original CI artifact unavailable or expired")
    size = artifact.get("size_in_bytes")
    require(type(size) is int and 0 < size <= 256 * 1024 * 1024, "Invalid artifact length")


def _verify_review(contract, review):
    _v010(contract)
    _expect(review, {**_pins(contract, "version", "repository", "repositoryId", "tag", "sourceCommit",
                             "reviewDigest", "targetDigest", "files", "notesSha256"),
                     "prerelease": True, "releaseAuthorized": False}, "publication review")
    _expect(review.get("sourceCi"), _pins(contract, "repositoryId", "runId", "artifactId",
                                          "artifactSha256", "sourceCommit", "conclusion"), "source CI")
    _expect(review.get("acceptance"), {**_pins(contract, "pre", "post", "deferred", "entryMode"),
                                       "liveE2E": [], "simulatedE2E": ["EXPERT-SIMULATED", "FRESH-SIMULATED"]},
            "acceptance")
    # v0.10 signs the compact, insertion-ordered JSON produced by the native gate.
    body = {key: value for key, value in review.items() if key != "reviewDigest"}
    require(digest(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode())
            == contract["reviewDigest"], "Original review digest mismatch")


def _private_evidence(evidence, directory):
    for path in (evidence / "PUBLICATION-INPUT.json", evidence / "PUBLICATION-REVIEW.json",
                 evidence / "MAIN-SYNC-REVIEW.json", evidence / "MAIN-DOCS-CHECK.json",
                 evidence / "MAIN-DOCS-TEST.log", directory / "source-artifact.zip",
                 directory / "SOURCE-CI-READBACK.json", directory / "source-ci.log"):
        info = path.lstat()
        require(path == path.resolve() and stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                info.st_uid == os.getuid() and not info.st_mode & 0o077,
                f"Private regular evidence file required: {path.name}")


def _verify_archive(contract, directory):
    raw = read_bytes(directory / "source-artifact.zip")
    require(digest(raw) == "sha256:" + contract["artifactSha256"], "Original CI ZIP digest mismatch")
    files = contract["files"]
    dist = directory / "distribution"
    require(sorted(path.name for path in dist.iterdir()) == sorted(files), "Distribution inventory mismatch")
    # Never extract supplied archive paths. Compare both retained copies to each pin.
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(sorted(archive.namelist()) == sorted(files), "CI ZIP inventory mismatch")
        for name, pin in files.items():
            require(archive.getinfo(name).file_size == pin["bytes"], f"ZIP length mismatch: {name}")
            data = archive.read(name)
            require(digest(data) == "sha256:" + pin["sha256"] and data == read_bytes(dist / name),
                    f"Candidate file mismatch: {name}")


def _verify_log(log, passed):
    for name in ("tests", "pass", "fail", "cancelled", "skipped", "todo"):
        counts = re.findall(r"ℹ " + name + r" (\d+)\b", log)
        require(counts == [str(passed if name in ("tests", "pass") else 0)],
                f"Regression log mismatch: {name}")


def _verify_source(contract, evidence, directory, draft, report):
    saved = read(directory / "SOURCE-CI-READBACK.json")
    require(saved == read(evidence / "artifacts/source-ci.json"), "Source CI readback changed")
    _expect(saved, {**draft["sourceCi"], **_pins(report, "archiveSha256", "manifestSha256"),
                    "files": draft["files"], "localEvidenceArchiveMatches": True,
                    "releaseAuthorized": False, "formalAcceptance": False}, "CI readback")
    _expect(saved["tests"], {"total": 1796, "passed": 1796, "failed": 0, "skipped": 0}, "source tests")
    log = read_bytes(directory / "source-ci.log").decode()
    _verify_log(log, saved["tests"]["passed"])
    for line in (f"SHA256 digest of uploaded artifact zip is {contract['artifactSha256']}",
                 f"actions/runs/{contract['runId']}/artifacts/{contract['artifactId']}"):
        require(line in log, "Source upload log does not match the reviewed candidate")
    lines = set(log.splitlines())
    for row in report["cases"]:
        if row["evidenceKind"] != "LOCAL_AUTOMATED" or row["id"].startswith("DASH-"):
            continue
        item = read(Path(row["artifacts"][0]["ref"]))
        _expect(item, {"caseId": row["id"], "status": "PASS",
                       "sourceCommit": contract["sourceCommit"]}, "local case")
        require(item["tests"], "Missing local test")
        for test in item["tests"]:
            marker = "✔ " + test["name"] + " ("
            require(test["local"].startswith(marker) and marker in test["github"] and test["github"] in lines,
                    f"Missing local or CI result: {row['id']}")
    return saved["tests"]


def _git(repo, *args):
    result = subprocess.run(["/usr/bin/git", "--no-replace-objects", "-c", "core.fsmonitor=false", *args],
                            cwd=repo, capture_output=True, timeout=20,
                            env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
                                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_OPTIONAL_LOCKS": "0"})
    require(result.returncode == 0, f"Candidate Git preflight failed: {args[0]}")
    return result.stdout


def _verify_main(contract, candidate, evidence):
    main = read(evidence / "MAIN-SYNC-REVIEW.json")
    before, after, source = (contract[k] for k in ("mainBefore", "mainAfter", "sourceCommit"))
    _expect(main, {"mainBefore": before, "mainAfter": after, "exactReleaseSource": source,
                   "testsPassed": 12, "documentsChecked": 24}, "main synchronization")
    for ancestor in (before, source):
        _git(candidate, "merge-base", "--is-ancestor", ancestor, after)
    paths = _git(candidate, "diff", "--no-ext-diff", "--name-only", source, after).decode().splitlines()
    require(paths == main["paths"], "Unreviewed main synchronization delta")
    link = f"https://github.com/{contract['repository']}/releases/tag/{contract['tag']}".encode()
    for name in ("README.md", "README_CN.md", "docs/runtime-v010-preview.md", "docs/zh-CN/runtime-v010-preview.md"):
        content = _git(candidate, "show", after + ":" + name)
        require(b"v0.10.0 Preview" in content and (name.startswith("docs/") or link in content),
                f"Missing main Preview documentation: {name}")
    _expect(read(evidence / "MAIN-DOCS-CHECK.json"), {"owner": "runtime", "authority": False,
            "version": contract["version"], "checkedDocuments": main["documentsChecked"]}, "main documentation")
    _verify_log(read_bytes(evidence / "MAIN-DOCS-TEST.log").decode(), main["testsPassed"])
    return main


def _native(repo, payload):
    # Only these two fixed, read-only product validators are callable. Do not
    # pass the operator's HOME, NODE_OPTIONS, provider credentials or Git config.
    script = """
        import {readFileSync} from 'node:fs';
        import {pathToFileURL} from 'node:url';
        const gate = await import(pathToFileURL(process.argv[1]));
        const input = JSON.parse(readFileSync(0, 'utf8'));
        if (input.draft) console.log(JSON.stringify(gate.prepareV010ReleaseReview(input.draft)));
        else { gate.verifyV010SimulatedExpertProof(input.proof, input.expected); console.log('{}'); }
    """
    node = shutil.which("node")
    require(node, "Node required for native v0.10 verification")
    with tempfile.TemporaryDirectory(prefix="runtime-review-") as home:
        result = subprocess.run([node, "--input-type=module", "-e", script, str(repo / "scripts/release-gate-v010.mjs")],
                                cwd=home, input=json.dumps(payload), text=True, capture_output=True, timeout=45,
                                env={"HOME": home, "TMPDIR": home, "PATH": "/usr/bin:/bin"})
    require(result.returncode == 0, "Native v0.10 release evidence rejected")
    return json.loads(result.stdout)


def _expert(contract, proof):
    plugin, runtime = proof["plugin"], proof["runtime"]
    _expect(runtime, {"workspaceId": "simulated-expert", "projectId": "feedback-lab"}, "isolated service")
    require(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", runtime["serviceId"]) and
            re.fullmatch(r"evopilot-runtime@evopilot-runtime-[a-f0-9]{16}", plugin["id"]),
            "Missing isolated service or plugin identity")
    skill = ROOT / "plugins/codex/skills/evopilot-runtime-expert"
    _expect(plugin, {"version": contract["version"], "skillSha256": digest(read_bytes(skill / "SKILL.md"))[7:],
                     "configurationSha256": digest(read_bytes(skill / "references/configuration.md"))[7:]},
            "installed plugin")
    _expect(proof["authorization"], {"execution": False, "release": False}, "synthetic evidence")
    require(proof.get("nativeCodexVersion") and
            re.fullmatch(r"[0-9a-f]{64}", proof.get("nativeCodexExecutableSha256", "")) and
            re.fullmatch(r"[0-9a-f]{64}", proof.get("savedYamlSha256", "")) and
            re.fullmatch(r"sha256:[0-9a-f]{64}", proof.get("activationId", "")), "Missing native Expert identity")
    calls = proof["checkedCalls"]
    operations = ["runtime.status", "lifecycle.definition.validate", "lifecycle.definition.save-and-activate",
                  "feedback.project.validate", "feedback.project.validate", "feedback.project.draft.save",
                  "runtime.receipt.read", "runtime.receipt.read", "feedback.project.inspect",
                  "feedback.project.activation.preview", "feedback.project.activate",
                  "feedback.project.activate", "runtime.receipt.read", "feedback.project.inspect"]
    require([item["operation"] for item in calls] == operations, "Incomplete HTTP MCP journey")
    require(len({call.get("requestId") for call in calls if call.get("requestId")}) == len(calls),
            "Missing or reused MCP request")
    for index, call in enumerate(calls):
        if index not in (3, 10):
            require("rejection" not in call and re.fullmatch(r"[0-9a-f]{64}", call.get("resultSha256", "")),
                    "Missing MCP result digest")
    require(calls[3].get("rejection") == "FEEDBACK_REVIEW_WINDOW" and
            calls[10].get("rejection") == "FEEDBACK_ACTIVATION_DECISION" and
            calls[5]["resultSha256"] == calls[6]["resultSha256"] == calls[7]["resultSha256"] and
            calls[11]["resultSha256"] == calls[12]["resultSha256"], "Invalid restart or activation receipts")
    return {"serviceId": runtime["serviceId"], "pluginId": plugin["id"]}


def verify_fresh(contract: dict, review: dict, proof: dict, isolation: dict) -> None:
    """Check native post-publication proof against separately observed session facts."""
    _verify_review(contract, review)
    expected = {"caseId": "FRESH-SIMULATED", "sourceCommit": contract["sourceCommit"],
                "archiveSha256": contract["files"]["evopilot-runtime-0.10.0-darwin-arm64.tar.gz"]["sha256"],
                "manifestSha256": contract["files"]["distribution-manifest.json"]["sha256"]}
    _native(ROOT, {"proof": proof, "expected": expected})
    observed = _expert(contract, proof)
    _expect(isolation, {**observed, "source": "GITHUB_PUBLIC", "cacheEmpty": True, "freshHome": True},
            "fresh installation")
    for key in ("serviceId", "pluginId"):
        previous = isolation.get("previous" + key[0].upper() + key[1:])
        require(previous and previous != observed[key], "Reused pre-publication installation")
    require(isolation.get("cleanup") == {"processes": [], "directories": [], "leases": []},
            "Post-publication cleanup incomplete")


def verify_candidate(contract: dict, candidate_path: Path, evidence_dir: Path) -> dict:
    """Reconstruct the reviewed object without re-packaging or writing into its checkout."""
    candidate, evidence = Path(candidate_path).resolve(strict=True), Path(evidence_dir).resolve(strict=True)
    verify_checkout(candidate, contract["sourceCommit"], include_untracked=True)
    directory = evidence / f"source-ci-{contract['runId']}"
    _private_evidence(evidence, directory)
    review = read(evidence / "PUBLICATION-REVIEW.json")
    _verify_review(contract, review)
    for path in ("scripts/release-gate-v010.mjs", "scripts/roadmap-v010.mjs",
                 "vendor/compatibility/v1/decision-evidence.mjs", "vendor/compatibility/v1/native.mjs"):
        require((candidate / path).resolve() == candidate / path and
                read_bytes(candidate / path) == _git(candidate, "show", contract["sourceCommit"] + ":" + path),
                "Unverified native gate")
    _verify_archive(contract, directory)
    draft = read(evidence / "PUBLICATION-INPUT.json")
    _expect(draft, _pins(review, "sourceCommit", "sourceCi"), "review input")
    for name, pin in contract["files"].items():
        _expect(draft["files"].get(name), {**pin, "ref": str(directory / "distribution" / name)}, name)
    _expect(draft["acceptance"], {"ref": str(evidence / "PRE-RELEASE-EVIDENCE.json"),
                                  "sha256": review["acceptance"]["reportSha256"]}, "acceptance pin")
    _expect(draft["releaseNotes"], {"ref": str(evidence / "RELEASE-NOTES.md"),
                                    "sha256": contract["notesSha256"]}, "release notes")
    prepared = _native(candidate, {"draft": draft})
    require(review == prepared["review"], "Reviewed object differs from native release gate")
    report = prepared["report"]
    expert_case = next(case for case in report["cases"] if case["id"] == "EXPERT-SIMULATED")
    expert = read(Path(expert_case["artifacts"][0]["ref"]))
    return {**prepared, "expert": _expert(contract, expert),
            "sourceTests": _verify_source(contract, evidence, directory, draft, report),
            "main": _verify_main(contract, candidate, evidence)}
