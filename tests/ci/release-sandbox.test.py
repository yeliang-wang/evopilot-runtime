"""Offline engineering checks. Synthetic observations cannot qualify a Preview."""

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/release/controller"))
import verification as verify


def sha(data):
    return verify.digest(data)[7:]


def synthetic_review(contract):
    # Never import private evidence into the test tree or sign a release decision.
    review = {key: contract[key] for key in ("repository", "repositoryId", "tag", "version",
                                               "sourceCommit", "targetDigest", "files", "notesSha256")}
    review.update(prerelease=True, releaseAuthorized=False,
                  sourceCi={key: contract[key] for key in ("repositoryId", "runId", "artifactId",
                                                           "artifactSha256", "sourceCommit", "conclusion")},
                  acceptance={**{key: contract[key] for key in ("pre", "post", "deferred", "entryMode")},
                              "liveE2E": [], "simulatedE2E": ["EXPERT-SIMULATED", "FRESH-SIMULATED"]})
    contract["reviewDigest"] = review["reviewDigest"] = verify.digest(
        json.dumps(review, separators=(",", ":")).encode())
    return review


def fresh(contract):
    skill = ROOT / "plugins/codex/skills/evopilot-runtime-expert"
    plugin = "evopilot-runtime@evopilot-runtime-" + "a" * 16
    service = "025f1ec6-917e-4822-90bc-390cf1ba9525"
    operations = ("runtime.status lifecycle.definition.validate lifecycle.definition.save-and-activate "
                  "feedback.project.validate feedback.project.validate feedback.project.draft.save "
                  "runtime.receipt.read runtime.receipt.read feedback.project.inspect "
                  "feedback.project.activation.preview feedback.project.activate feedback.project.activate "
                  "runtime.receipt.read feedback.project.inspect").split()
    calls = [{"operation": name, "resultSha256": sha(name.encode()), "requestId": str(i)}
             for i, name in enumerate(operations)]
    for index, rejection in ((3, "FEEDBACK_REVIEW_WINDOW"), (10, "FEEDBACK_ACTIVATION_DECISION")):
        del calls[index]["resultSha256"]
        calls[index]["rejection"] = rejection
    for index, saved in ((6, 5), (7, 5), (12, 11)):
        calls[index]["resultSha256"] = calls[saved]["resultSha256"]
    proof = {
        "schema": "runtime-v010-simulated-expert/v1", "caseId": "FRESH-SIMULATED",
        "sourceCommit": contract["sourceCommit"], "verification": "CODEX_EXPERT_SIMULATED",
        "archiveSha256": contract["files"]["evopilot-runtime-0.10.0-darwin-arm64.tar.gz"]["sha256"],
        "manifestSha256": contract["files"]["distribution-manifest.json"]["sha256"],
        "status": "PASS", "actualDesktop": False, "actualModelTurn": False, "syntheticOwner": True,
        "assertions": dict.fromkeys(("installedPlugin", "nativeHttpMcp", "rejectedInvalidYaml",
                                      "exactSavedYaml", "originalReceiptAfterRestart", "exactFixtureActivation"), True),
        "plugin": {"id": plugin, "version": contract["version"], "skillSha256": sha((skill / "SKILL.md").read_bytes()),
                   "configurationSha256": sha((skill / "references/configuration.md").read_bytes())},
        "runtime": {"serviceId": service, "workspaceId": "simulated-expert", "projectId": "feedback-lab"},
        "authorization": {"execution": False, "release": False}, "checkedCalls": calls,
        "nativeCodexVersion": "fixture", "nativeCodexExecutableSha256": sha(b"host"),
        "savedYamlSha256": sha(b"yaml"), "activationId": verify.digest(b"activation"),
    }
    isolation = {"serviceId": service, "pluginId": plugin, "previousServiceId": "pre",
                 "previousPluginId": "before", "source": "GITHUB_PUBLIC", "cacheEmpty": True,
                 "freshHome": True, "cleanup": {"processes": [], "directories": [], "leases": []}}
    return proof, isolation


class RuntimeEvidence(unittest.TestCase):
    def setUp(self):
        self.contract = verify.read(ROOT / "governance/release/versions/0.10.0.json")
        self.review = synthetic_review(self.contract)

    def test_R01_local_failure_missing_case_or_wrong_version_blocks_before_dispatch(self):
        verify._verify_review(self.contract, self.review)
        for path, value in [("pre", self.contract["pre"][:-1]), ("post", []),
                            ("pre", self.contract["pre"][:-1] + ["DOCS-CI-X"]),
                            ("pre", self.contract["pre"][:-1] + self.contract["pre"][:1])]:
            with self.subTest(path=path, value=value), self.assertRaises(ValueError):
                verify._verify_review({**self.contract, path: value}, self.review)
        with self.assertRaises(ValueError):
            verify._verify_review(dict(self.contract, version="0.9.0"), self.review)
        with tempfile.TemporaryDirectory() as temp, patch.object(verify, "verify_checkout",
                side_effect=ValueError("dirty checkout")), patch.object(verify, "_native") as native:
            root = Path(temp)
            (root / "PUBLICATION-REVIEW.json").write_text(json.dumps(self.review))
            with self.assertRaisesRegex(ValueError, "dirty checkout"):
                verify.verify_candidate(self.contract, root, root)
            native.assert_not_called()

    def test_R01_failed_skipped_absent_duplicate_counts_and_review_drift(self):
        log = "ℹ tests 2\nℹ pass 2\nℹ fail 0\nℹ cancelled 0\nℹ skipped 0\nℹ todo 0"
        verify._verify_log(log, 2)
        for bad in ("", log + "\nℹ pass 2", log.replace("fail 0", "fail 1"), log.replace("skipped 0", "skipped 1")):
            with self.subTest(log=bad), self.assertRaises(ValueError):
                verify._verify_log(bad, 2)
        with self.assertRaisesRegex(ValueError, "digest"):
            verify._verify_review(self.contract, dict(self.review, extraAuthority=True))

    def test_R03_original_zip_cannot_be_replaced_or_relabelled(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dist = root / "distribution"
            dist.mkdir()
            archive = root / "source-artifact.zip"
            with zipfile.ZipFile(archive, "w") as output:
                for name in self.contract["files"]:
                    data = name.encode()
                    self.contract["files"][name] = {"sha256": sha(data), "bytes": len(data)}
                    (dist / name).write_bytes(data)
                    output.writestr(name, data)
            self.contract["artifactSha256"] = sha(archive.read_bytes())
            verify._verify_archive(self.contract, root)
            for name in ("distribution-manifest.json", "evopilot-runtime-0.10.0-darwin-arm64.tar.gz"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    (dist / name).write_bytes(b"same-name-substitution")
                    verify._verify_archive(self.contract, root)
                (dist / name).write_bytes(name.encode())
            with zipfile.ZipFile(archive, "a") as output:
                output.writestr("unexpected", b"junk")
            with self.assertRaisesRegex(ValueError, "digest"):
                verify._verify_archive(self.contract, root)
            self.contract["artifactSha256"] = sha(archive.read_bytes())
            with self.assertRaisesRegex(ValueError, "inventory"):
                verify._verify_archive(self.contract, root)

    def test_R03_ci_rejects_old_workflow_attempt_platform_expiry_and_forks(self):
        c = self.contract
        repo = {"id": c["repositoryId"], "full_name": c["repository"]}
        producer = {"id": c["runId"], "head_sha": c["sourceCommit"], "head_branch": c["branch"]}
        run = dict(producer, run_attempt=c["attempt"], path=c["workflow"], status="completed",
                   conclusion="success", repository=repo, head_repository=repo)
        artifact = {"id": c["artifactId"], "expired": False, "expires_at": "2099-01-01T00:00:00Z",
                    "size_in_bytes": 11329466, "name": f"evopilot-runtime-{c['sourceCommit']}-package",
                    "digest": "sha256:" + c["artifactSha256"],
                    "workflow_run": dict(producer, repository_id=repo["id"], head_repository_id=repo["id"])}
        verify.verify_ci(c, run, artifact)
        for target, changes in ((c, {"platform": "linux-x64"}), (run, {"run_attempt": 2}),
                                (run, {"run_attempt": True}), (run, {"head_repository": dict(repo, id=1)}),
                                (run, {"path": ".github/workflows/release.yml"}), (run, {"conclusion": "failure"}),
                                (artifact, {"digest": "sha256:" + "0"*64}), (artifact, {"expired": True}),
                                (artifact, {"expires_at": "2000-01-01T00:00:00Z"}), (artifact, {"id": 7}),
                                (artifact, {"workflow_run": dict(artifact["workflow_run"], id=2)})):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify.verify_ci(*(dict(obj, **changes) if obj is target else obj for obj in (c, run, artifact)))

    def test_R04_expert_cannot_reuse_service_cache_or_claim_real_execution(self):
        proof, isolation = fresh(self.contract)
        verify.verify_fresh(self.contract, self.review, proof, isolation)
        for changes in ({"serviceId": "daily"}, {"cacheEmpty": False}, {"freshHome": False},
                        {"source": "LOCAL"}, {"previousServiceId": isolation["serviceId"]},
                        {"previousPluginId": isolation["pluginId"]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify.verify_fresh(self.contract, self.review, proof, dict(isolation, **changes))
        for changes in ({"actualDesktop": True}, {"actualModelTurn": True}, {"caseId": "EXPERT-SIMULATED"},
                        {"checkedCalls": []}, {"archiveSha256": "0"*64}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                verify.verify_fresh(self.contract, self.review, dict(proof, **changes), isolation)
        repeated = copy.deepcopy(proof)
        repeated["checkedCalls"][7]["requestId"] = repeated["checkedCalls"][6]["requestId"]
        with self.assertRaisesRegex(ValueError, "reused MCP"):
            verify.verify_fresh(self.contract, self.review, repeated, isolation)
        proof["checkedCalls"][7]["resultSha256"] = "0"*64
        with self.assertRaisesRegex(ValueError, "restart"):
            verify.verify_fresh(self.contract, self.review, proof, isolation)

    def test_R10_failed_install_or_incomplete_cleanup_blocks_closure(self):
        proof, isolation = fresh(self.contract)
        with self.assertRaisesRegex(ValueError, "Native"):
            verify.verify_fresh(self.contract, self.review, dict(proof, status="FAILED"), isolation)
        for item in ("directories", "processes", "leases"):
            with self.subTest(residue=item), self.assertRaisesRegex(ValueError, "cleanup"):
                dirty = copy.deepcopy(isolation)
                dirty["cleanup"][item].append("owned-but-not-removed")
                verify.verify_fresh(self.contract, self.review, proof, dirty)


if __name__ == "__main__":
    unittest.main()
