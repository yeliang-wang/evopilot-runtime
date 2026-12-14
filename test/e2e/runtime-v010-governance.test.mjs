import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import test from 'node:test';
import { evaluateV010 } from '../../scripts/roadmap-v010.mjs';
import { verifyV010AcceptanceCoverage, verifyV010SimulatedExpertProof } from '../../scripts/release-gate-v010.mjs';

const root = fileURLToPath(new URL('../../', import.meta.url));
const read = name => JSON.parse(readFileSync(new URL('../../governance/' + name, import.meta.url)));
const inventory = read('acceptance-v010.json');
const boundary = read('roadmap-v010.json').acceptanceBoundary;
const deferredCases = ['EXPERT-REAL', 'CHANNEL-REAL', 'FRESH-REPLAY'];
const simulatedCases = ['EXPERT-SIMULATED', 'FRESH-SIMULATED'];

function exampleReport() {
  return {
    liveEntry: 'codex-expert',
    entryMode: 'SIMULATED_EXPERT',
    deferred: [...deferredCases],
    cases: inventory.cases.filter(row => row.phase === 'pre').map(row => ({
      id: row.id, status: 'PASS', evidenceKind: row.verification, artifacts: [{}],
    })),
  };
}

test('simulated installed Expert acceptance has fixed pre and post cases and visible original deferrals', () => {
  assert.equal(evaluateV010(root, { mode: 'check' }).status, 'VALID');
  const simulated = inventory.cases.filter(row => row.verification === 'CODEX_EXPERT_SIMULATED');
  assert.deepEqual(simulated.map(row => [row.id, row.phase]), [['EXPERT-SIMULATED', 'pre'], ['FRESH-SIMULATED', 'post']]);
  const deferred = inventory.cases.filter(row => row.phase === 'deferred');
  assert.deepEqual(deferred.map(row => row.id), deferredCases);
  assert(deferred.every(row => row.verification === 'DEFERRED'));
  assert.deepEqual(deferred.filter(row => row.originalVerification).map(row => [row.id, row.originalVerification, row.originalPhase]),
    [['EXPERT-REAL', 'CODEX_DESKTOP_E2E', 'pre'], ['FRESH-REPLAY', 'CODEX_DESKTOP_E2E', 'post']]);
  assert.equal(inventory.cases.filter(row => row.phase === 'pre').length, 18);
  assert.equal(inventory.cases.filter(row => row.phase === 'post').length, 2);
  assert.equal(inventory.cases.filter(row => row.verification === 'CODEX_DESKTOP_E2E').length, 0);
  assert.deepEqual(boundary.liveE2E, []);
  assert.deepEqual(boundary.simulatedE2E, simulatedCases);
  assert.equal(evaluateV010(root, { mode: 'release' }).releaseAuthorized, false);
  verifyV010AcceptanceCoverage(exampleReport(), inventory, boundary);
});

test('release review rejects missing checks, misclassified Expert evidence and unapproved live provider evidence', () => {
  for (const { change, reason } of [
    { change: report => report.cases.shift(), reason: /deep-equal/ },
    { change: report => report.cases[0].evidenceKind = 'LOCAL_AUTOMATED', reason: /EXPERT-SIMULATED/ },
    { change: report => report.cases[0].evidenceKind = 'CODEX_DESKTOP_E2E', reason: /EXPERT-SIMULATED/ },
    { change: report => report.cases.find(row => row.id === 'AGENT-ACTUAL').evidenceKind = 'CODEX_DESKTOP_E2E', reason: /AGENT-ACTUAL/ },
    { change: report => report.cases.find(row => row.id === 'DOCS-CI').status = 'SKIP', reason: /DOCS-CI/ },
    { change: report => report.cases[0].artifacts = [], reason: /EXPERT-SIMULATED/ },
    { change: report => report.cases[0].id = 'FRESH-SIMULATED', reason: /deep-equal/ },
    { change: report => report.cases.push({ id: 'EXPERT-REAL', status: 'PASS', evidenceKind: 'CODEX_DESKTOP_E2E', artifacts: [{}] }), reason: /deep-equal/ },
    { change: report => report.deferred = ['CHANNEL-REAL'], reason: /deep-equal/ },
    { change: report => report.entryMode = 'ACTUAL_EXPERT', reason: /SIMULATED_EXPERT/ },
    { change: report => report.liveEntry = 'callback-reference', reason: /codex-expert/ },
  ]) {
    const report = exampleReport();
    change(report);
    assert.throws(() => verifyV010AcceptanceCoverage(report, inventory, boundary), reason);
  }
});

const packageIdentity = {
  sourceCommit: 'a'.repeat(40),
  archiveSha256: 'b'.repeat(64),
  manifestSha256: 'c'.repeat(64),
};

function simulatedProof(caseId) {
  return {
    ...packageIdentity, caseId, schema: 'runtime-v010-simulated-expert/v1', verification: 'CODEX_EXPERT_SIMULATED',
    status: 'PASS', actualDesktop: false, actualModelTurn: false, syntheticOwner: true,
    assertions: {
      installedPlugin: true, nativeHttpMcp: true, rejectedInvalidYaml: true, exactSavedYaml: true,
      originalReceiptAfterRestart: true, exactFixtureActivation: true,
    },
  };
}

test('simulated Expert proof is bound to an exact package and release phase', () => {
  for (const caseId of simulatedCases) {
    const proof = simulatedProof(caseId);
    const expected = { ...packageIdentity, caseId };
    assert.doesNotThrow(() => verifyV010SimulatedExpertProof(proof, expected));
    for (const key of Object.keys(packageIdentity)) {
      const wrongPackage = { ...proof, [key]: '0'.repeat(packageIdentity[key].length) };
      assert.throws(() => verifyV010SimulatedExpertProof(wrongPackage, expected), key);
    }
    const otherCase = simulatedCases.find(other => other !== caseId);
    assert.throws(() => verifyV010SimulatedExpertProof(simulatedProof(otherCase), expected));
  }
});

test('simulated Expert proof rejects live claims and missing or unsuccessful journey assertions', () => {
  const caseId = 'EXPERT-SIMULATED';
  const expected = { ...packageIdentity, caseId };
  for (const change of [
    { actualDesktop: true }, { actualModelTurn: true }, { syntheticOwner: false },
    { verification: 'CODEX_DESKTOP_E2E' }, { status: 'SKIP' },
  ]) assert.throws(() => verifyV010SimulatedExpertProof({ ...simulatedProof(caseId), ...change }, expected));
  for (const key of Object.keys(simulatedProof(caseId).assertions)) {
    const proof = simulatedProof(caseId);
    proof.assertions[key] = false;
    assert.throws(() => verifyV010SimulatedExpertProof(proof, expected), key);
    delete proof.assertions[key];
    assert.throws(() => verifyV010SimulatedExpertProof(proof, expected), key);
  }
});
