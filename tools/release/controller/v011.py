"""R3 engineering checks and read-only release preflight for Runtime 0.11.0."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing, contextmanager, redirect_stdout
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import io
import json
import os
import posixpath
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tarfile
import zipfile
import zlib

from common import release_learning as learning, run as ci
from common.release_lifecycle import private_path, read, read_bytes, require, Waiting
from common.source_tree import file_digest
from common.store import RunStore, canonical_sha
from host import private_json
from state import ReleaseState
from verification import _expect, _git, _verify_archive, _verify_log

ROOT = Path(__file__).resolve().parents[3]
GOV = ROOT / 'governance/release'
SUITE = ROOT / 'test/e2e-v0/versions'
VERSION = '0.11.0'
BASELINE = '2c3185f30a109bd4b181725500bbc9d70bcd6f1d'
HISTORICAL_TOOL = 'sha256:b92e6d5a2d190f837961a02b10084f2ec3832e3b6157558d8263deb0780ae00e'
# canonical_sha({path: sha256(blob)}) for BASELINE under ROOTS, excluding index.py.
HISTORICAL_INPUTS = 'sha256:ecdb359e92746696d70768019b02b32b79a694c395ba6488333f9dcd08692f0e'
# Keep the allow-list independent from a mutable Target. Product scope is
# enforced separately by the product Roadmap and its own work packets.
ROOTS = ('governance/release/', 'tools/release/', 'test/e2e-v0/', 'test/test-common/e2e/', 'test/ci/')
PACKET = {
    'test/e2e-v0/automated-card-v011.mjs', 'test/e2e-v0/automated-card-v011.py',
    'tools/release/runtime-project/adapter.py', 'tools/release/runtime-project/contract.json',
    'test/acceptance/v011/self-production.py',
    'governance/release/roadmap-v011.json', 'governance/release/target-v011.json',
    'tools/release/controller/index.py', 'tools/release/controller/v011.py',
    'test/e2e-v0/versions/0.11.0.json', 'test/e2e-v0/versions/0.11.0-contract.json',
    'test/e2e-v0/cases/product/lifecycle-v011.json', 'test/e2e-v0/profiles/acceptance-v011.json',
    'test/e2e-v0/product_v011.py', 'test/e2e-v0/README-v011.md',
    'test/test-common/e2e/runner/acceptance_v011.py',
    'test/ci/release-sandbox-v011.test.py', 'test/ci/release-acceptance-v011.test.py',
    'test/ci/project-pipeline-v011.test.py', 'test/acceptance/v011/project-pipeline.py',
    'test/ci/project-controller-v011.test.py', 'test/acceptance/v011/project-matrix.py',
    'governance/release/project-pipeline-v1.json', 'test/e2e-v0/README.md',
    'test/acceptance/v011/neutral-projects.py', 'test/ci/neutral-projects-v011.test.py',
}
EXPERT_GUIDES = ('configuration', 'correction', 'execution', 'recovery', 'usage')
EXPERT_ROOT = 'plugins/codex/skills/evopilot-runtime-expert/'
CHECKS = tuple(ci.Check(name, 'test/ci/release-' + name + '.test.py',
                        r'^Ran [1-9][0-9]* tests? in .+\n\nOK\n?\Z')
               for name in ('sandbox-v011', 'acceptance-v011')) + (
    ci.Check('neutral-projects-v011', 'test/ci/neutral-projects-v011.test.py',
             r'^Ran [1-9][0-9]* tests? in .+\n\nOK\n?\Z'),
    ci.Check('project-controller-v011', 'test/ci/project-controller-v011.test.py',
             r'^Ran [1-9][0-9]* tests? in .+\n\nOK\n?\Z'),
    ci.Check('project-pipeline-v011', 'test/ci/project-pipeline-v011.test.py',
             r'^Ran [1-9][0-9]* tests? in .+\n\nOK\n?\Z'),
)


def _pin(path):
    require(path.is_file() and path.resolve() == path, 'Missing or linked input: ' + path.name)
    return file_digest(path).hexdigest()


def _scope(paths):
    require(len(paths) == len(PACKET) and set(paths) == PACKET, 'Unexpected RS1 work packet')
    _git(ROOT, 'merge-base', '--is-ancestor', BASELINE, 'HEAD')
    changed = set()
    for args in (('diff', '--no-ext-diff', '--name-only', '-z', '--no-renames', BASELINE),
                 ('ls-files', '-z', '--others', '--exclude-standard')):
        changed.update(filter(None, _git(ROOT, *args, '--', *ROOTS).decode().split('\0')))
    changed.discard('test/ci/roadmap-v011.test.mjs')  # Bound by the product Target.
    # Package source is bound separately to the candidate and product Target.
    product_controller = {'tools/release/controller/' + name + '.py'
                          for name in ('project', 'project_protocol', 'project_store')}
    allowed = read(ROOT / 'governance/target-v011.json')['workPackets']['M12']['paths']
    require(product_controller <= set(allowed), 'Unbound pipeline controller')
    changed -= product_controller
    require(not changed - PACKET, 'Outside RS1 packet: ' + ','.join(sorted(changed - PACKET)))
    # Include every shared and historical engineering dependency in the current
    # digest. A new tool cannot inherit the rehearsal or readiness of a prior one.
    original = _git(ROOT, 'ls-tree', '-rz', '--name-only', BASELINE, '--', *ROOTS)
    # README moved into the approved packet. Still validate its original
    # baseline bytes in the historical inventory, and hash current bytes below.
    inventory = set(filter(None, original.decode().split('\0'))) - PACKET
    frozen = {name: _pin(ROOT / name) for name in inventory}
    guide = 'test/e2e-v0/README.md'
    frozen[guide] = sha256(_git(ROOT, 'show', BASELINE + ':' + guide)).hexdigest()
    require(canonical_sha(frozen) == HISTORICAL_INPUTS, 'Historical RS1 input drift')
    # The independent service observer also runs during production qualification.
    observers = {'test/acceptance/v011/' + name + '.mjs' for name in ('real-journey', 'release-readback')}
    return canonical_sha({**frozen, **{name: _pin(ROOT / name) for name in PACKET | observers}})


def gate(rs):
    target = read(GOV / 'target-v011.json')
    packet = target['workPackets']['RS1']
    _expect(target, dict(schema='evopilot-evolution-target/v1', id='runtime-sandbox-RS1-v011',
                         targetVersion=VERSION, engineeringBaseline=BASELINE, releaseAuthorized=False,
                         roadmapDigest=_pin(GOV / 'roadmap-v011.json'),
                         acceptanceDigest=_pin(GOV / 'acceptance.json'),
                         sharedSourceDigest=_pin(ROOT / 'tools/release/common/sources.json'),
                         contractDigest=_pin(SUITE / '0.11.0-contract.json'),
                         versionRegistry={VERSION: _pin(SUITE / '0.11.0.json')}), 'RS1 R3 target')
    require(packet['paths'] == read(ROOT / 'governance/target-v011.json')['engineering'],
            'Product and sandbox engineering scope differ')
    policy = read(ROOT / 'governance/roadmap-v011.json')
    _expect(policy, dict(revision='R3', modelAuthentication=['apiKey'],
                         executionRoutes=['host-subagent', 'opencode'], runtimeLauncher='opencode',
                         hostRole='expert-and-delegator', hostCredentialImport=False, hostIndependent=True,
                         automaticRouteChange=False, credentialSource='scopedReference',
                         ambientCredentials=False, authenticationFallback=False, monitorWrites=False,
                         selfApproval=False, sharedAgent='serial-isolated-only', routeSelection='per-role',
                         profileReuse=True, modelDiversityScope='release-qualification',
                         requiredDistinctModels=2, desktopSimulation='development-only',
                         unresolvedEffect='reconcile-before-dispatch'), 'R3 execution policy')
    require('executor' not in policy, 'Stale exclusive R2 executor')
    tool = _scope(packet['paths'])
    legacy = read(GOV / 'target.json')
    original = read(GOV / 'roadmap.json')
    historical = read(GOV / 'versions/0.10.0.json')
    rs.test_root(legacy)
    rs.acceptance.registry(historical, legacy, original)
    roadmap = read(GOV / 'roadmap-v011.json')
    _expect(roadmap, dict(schema='runtime-release-engineering/v1', owner='runtime', milestone='RS1',
                          revision='0.11.0-R3', modelAuthentication=['apiKey'],
                          executionRoutes=['host-subagent', 'opencode'],
                          delegationReviewSha256='c6475bcad738f60ef4e9763f86dd070506059f0bf5f598b0eab7bc26126028d3',
                          requiredSubscenarios=['HOST-08', 'HOST-03', 'ORCH-01', 'ORCH-04',
                                                'REC-01', 'AUTH-07', 'BUD-01', 'DASH-02'],
                          amendmentSha256='399946ac2c2267b2a20fd51aed37b38859a3766082134c17be993d9bdf6cb519',
                          language='Python', sequence=[*original['sequence'][:6], 'self-production',
                                                       *original['sequence'][6:]],
                          upstream=rs.parity()['commit'],
                          reviewSha256='d9ad226990074b5f94e4981385d4a902ae21ce385ed6baa5b9bdd731bd2ea82e',
                          historical=dict(version='0.10.0', source=BASELINE, toolDigest=HISTORICAL_TOOL,
                                          deferred=historical['deferred'], checks=[x.id for x in rs.CHECKS])),
            'RS1 R3 roadmap')
    require(policy.get('amendmentDigest') == roadmap['amendmentSha256']
            and policy.get('delegationReviewDigest') == roadmap['delegationReviewSha256']
            and policy.get('requiredSubscenarios') == roadmap['requiredSubscenarios'],
            'Execution policy and engineering evidence mismatch')
    decision = policy['receiptScope']['decisionSha256']
    require(decision == roadmap['receiptDecisionSha256'] == target['receiptDecisionDigest']
            == read(ROOT / 'governance/target-v011.json')['receiptDecisionDigest']
            and canonical_sha(policy['receiptAcceptance']) == canonical_sha(roadmap['receiptAcceptance'])
            == canonical_sha(read(SUITE / '0.11.0-contract.json')['receiptAcceptance']),
            'Model exchange policy or reviewed scope mismatch')
    integration = policy['integrationScope']
    protocol = read(GOV / 'project-pipeline-v1.json')
    require(integration['answers'] == dict.fromkeys('ABCDE', 'Y')
            and integration['decisionSha256'] == policy['integrationDecisionSha256']
            == roadmap['integrationDecisionSha256'] == target['integrationDecisionDigest']
            and policy['integrationPolicy'] == roadmap['integrationPolicy'] == protocol['integrationPolicy']
            and protocol['clientRequest']['unknown'] == 'reconcile-only'
            and protocol['monitor']['readOnly'] is True and protocol['monitor']['requiresExpiry'] is True,
            'Integration policy or decision drift')
    matrix = ['relay', 'parcel', 'catalog', 'rules']
    adapter_policy = dict(origin='runtime-generated-only', compatible=matrix[:2], new=matrix[2:],
                          externalInputs=False, production=False, projectAcceptance='separate-after-release',
                          historicalReceipts='audit-only')
    require(canonical_sha(policy.get('adapterOnlyPolicy')) == canonical_sha(adapter_policy)
            == canonical_sha(roadmap.get('adapterOnlyPolicy'))
            and policy['adapterOnlyScope']['decisionSha256'] == policy['adapterOnlyDecisionSha256']
            == roadmap['adapterOnlyDecisionSha256'] == target['adapterOnlyDecisionDigest'],
            'Adapter-only qualification drift')
    require(roadmap.get('projectMatrix') == policy.get('projectMatrix') == matrix
            and policy['matrixScope']['reviewSha256'] == roadmap['matrixReviewSha256'],
            'Project matrix mismatch')
    pipeline = ['EQ-%02d' % n for n in range(1, 19)]
    require(roadmap.get('pipelineScenarios') == policy.get('pipelineScenarios') == pipeline
            and roadmap.get('pipelineReviewSha256') == policy['pipelineScope']['reviewSha256']
            and policy.get('pre') == 113, 'Project pipeline scope mismatch')
    self_policy = dict(caseId='SELF-01', phase='pre', projectId='evopilot-runtime', mode='COMPATIBLE',
                       distribution='immutable-source-ci', domain='persistent-owner', successSequence=1,
                       independentReadback=True, postContinuity='DEL-04', otherProjects=False, releaseAuthorized=False)
    require(policy.get('selfProduction') == roadmap.get('selfProduction') == self_policy
            and policy['selfScope']['decisionSha256'] == target['selfDecisionDigest']
            == policy['selfDecisionSha256'] == roadmap['selfDecisionSha256']
            and roadmap['sequence'][5:9] == ['source-ci', 'self-production', 'candidate-acceptance', 'independent-decision'],
            'Runtime first production admission required')
    require(policy['serviceScope']['decisionSha256'] == target['serviceDecisionDigest']
            == roadmap['serviceDecisionSha256']
            and roadmap['preparationGroups'].get('serviceBindings') == ['HOST-02'],
            'Missing service independence decision or client binding checks')
    decision = policy['deliveryScope']['decisionSha256']
    require(decision == target['deliveryDecisionDigest'] == policy['deliveryDecisionSha256']
            == roadmap['deliveryDecisionSha256'] and policy['deliveryRepair'] == roadmap['deliveryRepair']
            == dict(phase='DEL-04', method='GET', attempts=3, transientHttp=[502, 503, 504],
                    reuseWrites=False, prePublishProbe=True, expertGuides=list(EXPERT_GUIDES)),
            'Delivery repair scope drift')
    _expect(roadmap['qualification'], dict(**original['qualification'], requireCurrentToolDigest=True,
                                          requireIndependentDecision=True, pre=113, post=['DEL-04'], deferred=[]),
            'RS1 R3 qualification')
    inventory = read(GOV / 'acceptance.json')
    require(list(inventory['required']) == packet['acceptance'] == ['R%02d' % n for n in range(1, 13)]
            and inventory['allowSkipped'] is False and inventory['productEvidenceIndependent'] is True
            and inventory['required']['R12']['requiresLive'] is True, 'Engineering inventory mismatch')
    import acceptance_v011
    c = acceptance_v011.registry()
    require(c['version'] == VERSION and len(set(c['pre'])) == len(c['pre']) == 113
            and canonical_sha(c['adapterOnlyPolicy']) == canonical_sha(adapter_policy)
            and c.get('projectMatrix') == matrix and c.get('crossProjectIsolation') is True
            and 'SELF-01' in c['pre'] and c['selfProduction'] == self_policy
            and 'PIPE-01' in c['pre'] and c.get('pipelineScenarios') == pipeline
            and 'DEL-04' not in c['pre'] and c['post'] == ['DEL-04'] and c['deferred'] == [],
            'Require 113 pre-release cases and DEL-04 after publication')
    require(c.get('revision') == 'R3' and c.get('requiredSubscenarios') == roadmap['requiredSubscenarios'],
            'R3 requires all eight additional scenario receipts')
    require(canonical_sha(c['serviceIndependence']) == canonical_sha(roadmap['serviceIndependence'])
            == canonical_sha(policy['serviceIndependence']), 'Service independence policy mismatch')
    check_limited(policy, roadmap, target, c)
    check_model_change(policy, roadmap, target, c)
    check_card_source(policy, roadmap, target, c)
    check_service_guides(c, ROOT)
    return c, tool


# Pin the separately reviewed Preview scope, independent of the full registry.
LIMITED_DIGEST = 'sha256:25a5bdb46015c15a86cb53a3023a2dc9e1b3547f86b7e70cbdee90a72e95d350'
LIMITED_DECISION = '68a30feb81597b5a3ccbd4968d29983ceb0abb4c2c0eb26deb553a8d59c5039b'
CARD_DECISION = 'c50a8b5b0922690e76dbc2409c67febe4d10ae8376ed3f2caba8f86cd7ebc81b'
NOTICE_BYTES = 1378
NOTICE_SHA256 = 'dda89ffe7eefc039cb2118cd5b95fba79a72ca4e15f911ced554714bfa76c784'


def check_limited(policy, roadmap, target, contract):
    import acceptance_v011
    profile = acceptance_v011.limited_profile(contract)
    route = acceptance_v011.automated_route(contract)
    product = read(ROOT / 'governance/target-v011.json')
    official = read(ROOT / 'governance/acceptance-v011.json')
    require(policy['automatedCardScope']['decisionSha256'] == CARD_DECISION
            == roadmap['automatedCardDecisionSha256'] == product['automatedCardDecisionDigest']
            == target['automatedCardDecisionDigest']
            and policy['automatedCardScope']['priorDecision'] == LIMITED_DECISION
            and all(acceptance_v011.automated_route(doc) == route for doc in (policy, roadmap, official)),
            'Automated card approval drift')
    require(policy['limitedPreviewScope']['decisionSha256'] == LIMITED_DECISION
            == roadmap['limitedPreviewDecisionSha256'] == product['limitedPreviewDecisionDigest']
            == target['limitedPreviewDecisionDigest']
            and canonical_sha(profile) == LIMITED_DIGEST
            and all(canonical_sha(doc.get('limitedPreview')) == LIMITED_DIGEST
                    for doc in (policy, roadmap, official)), 'Limited Preview scope drift')


def candidate_scope(catalog, candidate, notes):
    # Only the complete catalog or its one approved ordered subset is legal.
    scope = catalog
    if candidate.get('deferred'):
        scope = catalog['limitedPreview']
        require(canonical_sha(scope) == LIMITED_DIGEST
                and candidate.get('desktopQualified', False) is False
                and sha256(notes[:NOTICE_BYTES]).hexdigest() == NOTICE_SHA256,
                'Limited Preview requires the reviewed bilingual disclosure')
    else:
        require(b'LIMITED-PREVIEW-01' not in notes and b'AUTOMATED-CARD-01' not in notes, 'Full candidate has limited notes')
    _expect(candidate, {field: scope[field] for field in ('pre', 'post', 'deferred')},
            'Candidate qualification scope')


def check_model_change(policy, roadmap, target, contract):
    expected = dict(caseId='LLM-08', disabled='reject-even-if-approved', controlled='approval-required',
                    priorOutcome='FAILED', independentApproval=True, automaticSwitch=False, providerAttempts=2)
    require(all(canonical_sha(doc.get('modelChangeAcceptance', {})) == canonical_sha(expected)
                for doc in (policy, roadmap, contract)) and 'LLM-08' in contract['pre']
            and policy['modelChangeScope']['decisionSha256'] == target['modelChangeDecisionDigest']
            == roadmap['modelChangeDecisionSha256'], 'LLM-08 branch or decision mismatch')


def check_ui10(policy, roadmap, target, contract):
    """Bind both Desktop paths and the two superseding evidence inputs."""
    official = read(ROOT / 'governance/acceptance-v011.json')
    product = read(ROOT / 'governance/target-v011.json')
    scope = policy.get('ui10Scope', {})
    expected = dict(caseId='UI-10', desktop='required', sameCandidate=True, sameProject=True,
                    channels=['graph', 'natural', 'yaml'], validEffective='semanticDigest',
                    unknownDraft='full-parsed-object', unknownField='preserved', unknownError='UNKNOWN_FIELD',
                    unknownEffective='null', activation='denied-unchanged', replay='reject', serviceChange=False)
    catalog = 'test/e2e-v0/cases/product/lifecycle-v011.json'
    paths = {catalog, 'test/e2e-v0/product_v011.py'}
    require(canonical_sha(scope) == 'sha256:c2f3252b5efca2ae2a659576469bdeaf02010a3cf9c6a7d8e8fe6bafb5956e63'
            and scope['decisionSha256'] == roadmap.get('ui10DecisionSha256')
            == target.get('ui10DecisionDigest') == product.get('ui10DecisionDigest')
            and all(canonical_sha(doc.get('ui10Acceptance', {})) == canonical_sha(expected)
                    for doc in (policy, roadmap, contract, official))
            and {case['id'] for case in official['cases'] if case['phase'] == 'pre'} == set(contract['pre'])
            and 'UI-10' in contract['pre'] and contract['post'] == ['DEL-04']
            and len(contract['pre']) == 113 and len(official['subscenarios']) == 8,
            'UI-10 Desktop draft qualification drift')
    # Superseding evidence rules keep the reviewed UI-10 baseline immutable.
    scope = policy['memoryScope']
    require(canonical_sha(scope) == 'sha256:9fef872d05803a79c43b342004f6788f5d0febb73564d0120df66ba15c9eee88'
            and scope['decisionSha256'] == roadmap['memoryDecisionSha256']
            == target['memoryDecisionDigest'] == product['memoryDecisionDigest']
            and all(canonical_sha(v['efficiencyPolicy']) == 'sha256:99939db9a2961f5f04cb52551a952e79943f7d07b4655fc5537b9573852ac91c'
                    for v in (policy, roadmap, contract, official)), 'Memory scope or policy drift')
    review = policy['ui08Scope']
    expected = dict(caseId='UI-08', decision='REJECT', stage='release-decision', phase='FAILED',
                    terminal=True, exactMaterial=True, automaticRetry=False, publicationAttempts=0, pendingOperations=0)
    require(canonical_sha(review) == 'sha256:440bca716ac783bf02c1b0fd9778244ce73fb3f806f380f3d6a741650f26c72c'
            and review['decisionSha256'] == roadmap['ui08DecisionSha256']
            == target['ui08DecisionDigest'] == product['ui08DecisionDigest']
            and all(canonical_sha(doc.get('ui08Acceptance', {})) == canonical_sha(expected)
                    for doc in (policy, roadmap, contract, official))
            and 'UI-08' in roadmap['preparationGroups']['browser']
            and 'UI-08' in contract['pre'], 'UI-08 rejection policy drift')
    scope = policy['profileCheckScope']
    expected = dict(default='GET_MODEL', optIn='PAID_ECHO', requests=1, maxOutputTokens=64, timeoutMs=45000,
                    automaticFallback=False, tools=False, liveProvider=True, revokeBeforeReplace=True, revokeVendorKey=False)
    require(canonical_sha(scope) == 'sha256:e82909f31c88b926d037bae4b4f8d7c539169b1711d45b1569b4c8ab96c3265c' and scope['priorDecision'] == review['decisionSha256']
            and scope['decisionSha256'] == roadmap['profileCheckDecisionSha256']
            == target['profileCheckDecisionDigest'] == product['profileCheckDecisionDigest']
            and all(canonical_sha(doc.get('profileCheckAcceptance', {})) == canonical_sha(expected)
                    for doc in (policy, roadmap, contract, official))
            and {'UI-03', 'AUTH-06'} <= set(contract['pre'])
            and 'UI-03' in roadmap['preparationGroups']['browser'] and 'AUTH-06' in roadmap['preparationGroups']['model']
            and canonical_sha(contract['ui08Inputs']) == 'sha256:695be73e9ea306ef01e00ae46aa4dbaee18a8ab3ec53df97e12f1fbbaecdd5ee', 'Profile-check policy drift')
    echo = policy['profileEchoScope']
    route = dict(method='PAID_ECHO', protocol='openai-chat', provider='zhipu',
                 model='glm-4.7', observedModel='glm-4.7',
                 endpoint='https://open.bigmodel.cn/api/coding/paas/v4/chat/completions',
                 thinking=dict(type='disabled'))
    require(canonical_sha(echo) == 'sha256:44cbdc413406eb4d23d0eef98a1be6b3439e38f6b2993f339e9f5f1406bfd7f4'
            and echo['priorDecision'] == scope['decisionSha256']
            and echo['decisionSha256'] == roadmap['profileEchoDecisionSha256']
            == target['profileEchoDecisionDigest'] == product['profileEchoDecisionDigest']
            and all(canonical_sha(doc.get('profileEchoRoute', {})) == canonical_sha(route)
                    for doc in (policy, roadmap, contract, official)), 'Paid echo route or scope drift')
    current = contract['profileCheckInputs']
    require(set(current) == set(contract['memoryInputs'])
            and canonical_sha(contract['memoryInputs']) == 'sha256:f2eefe64eac5acadf1e7d7e4fd90188002936246754ea55e025d3321154b3be3'
            and set(contract['memoryInputs']) == paths | {'test/ci/release-acceptance-v011.test.py',
            'test/test-common/e2e/runner/acceptance_v011.py'}
            and all(_pin(ROOT / name) == value for name, value in current.items()),
            'Memory verifier snapshot drift')
    require(set(contract.get('ui10Inputs', {})) == paths
            and contract['inputs'][catalog] == current[catalog]
            and canonical_sha(contract['ui10Inputs']) == 'sha256:b8ff69b4df0d84f7c8f53366f82379f0437ab78b5db22c2e20284e7ceae885ed'
            and all(contract['ui10Inputs'][name] != policy['receiptSnapshot'][name]
                    for name in paths),
            'UI-10 verifier snapshot drift')


def check_card_source(policy, roadmap, target, contract):
    expected = dict(caseId='UI-02', relatedCase='UI-10', offsetEcho='optional-exact',
                    continuity='requested-offset-and-nextOffset', encoding='base64', pageBytes=32768,
                    maxBytes=262144, revision='fixed', sourceDigest='sha256', decode='utf8-after-assembly',
                    failure='preserve-input', serviceChange=False, desktop='required')
    official = read(ROOT / 'governance/acceptance-v011.json')
    product = read(ROOT / 'governance/target-v011.json')
    scope = policy['ui02Scope']
    require(canonical_sha(scope) == 'sha256:2cc1bcad2e1bc039bd44ab37872a1c31f343403d8c2a66bc1ddea8243ea3c78e'
            and scope['decisionSha256'] == roadmap['ui02DecisionSha256']
            == target['ui02DecisionDigest'] == product['ui02DecisionDigest']
            and product['releaseAuthorized'] is target['releaseAuthorized'] is False
            and all(canonical_sha(doc.get('ui02Acceptance', {})) == canonical_sha(expected)
                    for doc in (policy, roadmap, contract, official))
            and all(case in contract['pre'] and case in roadmap['preparationGroups']['desktop']
                    and case in product['workPackets']['M11']['acceptance'] for case in ('UI-02', 'UI-10')),
            'UI-02 card or Desktop qualification drift')
    # The previous local amendment shares a Git baseline with the card repair.
    # Keep the original manifest intact. Two files have later UI-10 pins.
    check_ui10(policy, roadmap, target, contract)
    current = contract['profileCheckInputs']
    pins = policy['receiptSnapshot']
    manifest = ''.join(f'{digest} {name}\n' for name, digest in pins.items()).encode()
    require(sha256(manifest).hexdigest() == scope['previousPins']
            and list(pins) == policy['receiptScope']['paths']
            and scope['source'] == policy['receiptScope']['source']
            and pins['governance/target-v011.json'] == scope['priorTarget']
            and all(_pin(ROOT / name) == current.get(name, pins[name])
                    for name in pins.keys() - set(scope['paths'])),
            'MODEL-RECEIPTS snapshot drift')


def check_service_guides(contract, root):
    # Compare the current obligations only. Historical coverage ratios are immutable.
    count = len(contract['pre'])
    guides = (('docs/runtime-v011-preview.md', r'(\d+) pre-publication cases'),
              ('docs/zh-CN/runtime-v011-preview.md', r'发布前(?:共)?\s*(\d+)\s*项'),
              ('test/e2e-v0/README.md', r'发布前(?:共)?\s*(\d+)\s*项'),
              ('test/e2e-v0/README-v011.md', r'\| candidate \| (\d+) \|'))
    for name, pattern in guides:
        path = root / name
        require(path.is_file() and path.resolve() == path, 'Missing service guide')
        text = path.read_text(encoding='utf-8')
        if name == 'test/e2e-v0/README.md':
            text = '\n'.join(line for line in text.splitlines() if line.startswith('| 0.11.0 |'))
        require(re.findall(pattern, text) == [str(count)] and 'SELF-01' in text and 'PIPE-01' in text,
                'Service acceptance inventory drift in ' + name)



def identity(rs):
    _, tool = gate(rs)
    return dict(version=VERSION, sourceCommit=_git(ROOT, 'rev-parse', 'HEAD').decode().strip(),
                toolDigest=tool, releaseProfileDigest=ci.file_digest(SUITE / '0.11.0-contract.json'),
                inventoryDigest=canonical_sha({x.id: [x.script, x.assertion] for x in CHECKS}))


@contextmanager
def _inventory(rs):
    # Configure the unchanged DataRig host hooks for just this invocation.
    previous = ci.CHECKS, ci.identity
    ci.CHECKS, ci.identity = CHECKS, lambda: identity(rs)
    try:
        yield
    finally:
        ci.CHECKS, ci.identity = previous


def _private(path, *, directory=False):
    info = path.lstat()
    require(path.resolve() == path and not path.is_relative_to(ROOT) and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == (0o700 if directory else 0o600)
            and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
            'Expected private evidence: ' + path.name)
    return path


def runtime_project_review(project, protocol):
    """Check our own draft against the shared wire contract. Never bind or dispatch a project."""
    import project_protocol as wire
    _expect(project, dict(projectId='evopilot-runtime', mode='COMPATIBLE', schema=wire.SCHEMA,
                          engine='tools/release/controller/index.py', ci='.github/workflows/ci.yml',
                          onboarding=dict(before='S3', distribution='immutable-source-ci',
                              productionSequence=1, requirePackageDigest=True,
                              externalEffects='authorized-release-host-only')), 'Runtime project boundary')
    admission = dict(action='admit', mode='COMPATIBLE', anchor='runtime-production-anchor/v1',
                     approval='runtime-production-admission/v1', recovery='same-request-only',
                     isolatedEvidence=False, releaseAuthorized=False)
    require(isinstance(protocol.get('productionAdmission'), dict)
            and canonical_sha(protocol['productionAdmission']) == canonical_sha(admission),
            'Unexpected production admission authority')
    require(protocol['modelCalls'] is False and protocol['automaticFallback'] is False and
            protocol['mode'] == 'isolated' and protocol['network'] is False and
            protocol['required'] and set(protocol['required']) == wire.REQUIRED and
            protocol['request'] == 'project-pipeline-request/v1' and
            protocol['response'] == 'project-pipeline-response/v1' and
            protocol['unknown'] == 'reconcile-only', 'Unexpected adapter contract')
    plan = project['reviewPlan']
    wire.check_plan(plan, wire.REQUIRED)
    require([(job['id'], job['action']) for job in plan['jobs']] ==
            [('inventory', 'execute'), ('checkpoint', 'verify'), ('audit', 'readback'), ('cleanup', 'cleanup')],
            'Unexpected Runtime review jobs')
    return dict(projectId=project['projectId'], mode=project['mode'], schema=wire.SCHEMA,
                scope='offline-plan-only', onboarding='REQUIRED_BEFORE_S3', registration='NOT_EVALUATED',
                planDigest=wire.digest(plan), releaseAuthorized=False)


def reserved_local_review(directory, resolve, subject, request_id, checkpoint, tool):
    """Bounded synthetic checkpoint review. The owner supplies the grant resolver, never the job."""
    import sqlite3
    import time
    _private(directory, directory=True)
    fields = {'workspace', 'project', 'actor', 'revision', 'policyDigest', 'toolDigest', 'action', 'synthetic'}
    require(set(subject) == fields and subject['action'] == 'review-synthetic-checkpoint'
            and subject['synthetic'] is True and subject['project'] in ('relay', 'parcel', 'catalog', 'rules')
            and type(subject['revision']) is int and subject['revision'] > 0
            and all(re.fullmatch('[a-z][a-z0-9-]{0,63}', v) for v in (request_id, subject['workspace'], subject['actor']))
            and subject['toolDigest'] == tool and re.fullmatch('sha256:[a-f0-9]{64}', tool)
            and subject['policyDigest'] == canonical_sha(read(GOV / 'roadmap-v011.json')['efficiencyPolicy']),
            'Unsupported local operation')
    def decision():
        row = resolve(dict(subject))
        require(isinstance(row, dict) and set(row) == {'grantId', 'scope', 'root', 'expires', 'limit'}
                and row['root'] == str(directory) and row['scope'] == canonical_sha(subject)
                and re.fullmatch('[a-z][a-z0-9-]{0,63}', row['grantId'])
                and type(row['expires']) is int and row['expires'] > time.time()
                and type(row['limit']) is int and 0 < row['limit'] <= 100, 'Missing or expired reusable grant')
        return row
    grant = decision()
    path = directory / 'local-review.sqlite'
    try:
        os.close(os.open(path, os.O_EXCL | os.O_CREAT | os.O_WRONLY, 0o600))
    except FileExistsError:
        pass
    _private(path)
    key = canonical_sha(dict(subject=subject, checkpoint=checkpoint, decision=grant))
    with closing(sqlite3.connect(path, timeout=2)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS uses(grantId TEXT, requestId TEXT, pin TEXT, authority TEXT, result TEXT, PRIMARY KEY(grantId,requestId))')
        with db:
            db.execute('BEGIN IMMEDIATE')
            require(canonical_sha(decision()) == canonical_sha(grant), 'Grant changed')
            args = (grant['grantId'], request_id)
            prior = db.execute('SELECT pin,result FROM uses WHERE grantId=? AND requestId=?', args).fetchone()
            if prior:
                require(prior[0] == key, 'Request conflict')
                require(prior[1] is not None, 'Unresolved review')
                return json.loads(prior[1])
            rows = db.execute('SELECT authority,result FROM uses WHERE grantId=?', args[:1]).fetchall()
            require(all(v == canonical_sha(grant) and r is not None for v, r in rows), 'Unresolved or changed grant')
            require(len(rows) < grant['limit'], 'Review limit reached')
            db.execute('INSERT INTO uses VALUES(?,?,?,?,NULL)', (*args, key, canonical_sha(grant)))
        # An interruption after this point leaves a reservation. Never repeat it implicitly.
        import acceptance_v011
        result = review_checkpoint(acceptance_v011.registry(), read(GOV / 'roadmap-v011.json')['preparationGroups'],
                                   checkpoint['expected'], checkpoint['observed'])
        with db:
            require(canonical_sha(decision()) == canonical_sha(grant), 'Grant changed')
            db.execute('UPDATE uses SET result=? WHERE grantId=? AND requestId=?', (json.dumps(result), *args))
        return result


def preparation(contract, groups, *, observed=(), paired=()):
    """Planning inventory only. Never consume this summary as an acceptance receipt."""
    pre, required = set(contract['pre']), set(contract['requiredSubscenarios'])
    indexed = [case for cases in groups.values() for case in cases]
    require(len(indexed) == len(set(indexed)) and set(indexed) <= pre and required <= pre,
            'Unknown or overlapping preparation groups')
    seen, children = set(observed), set(paired)
    require(seen <= pre and children <= required & seen, 'Unknown or orphaned preparation entry')
    pending = (required & seen) - children
    missing = (pre - seen) | pending
    by_resource = {key: sorted(missing.intersection(cases)) for key, cases in groups.items()}
    by_resource['other'] = sorted(missing.difference(indexed))
    return dict(scope='planning-only', releaseAuthorized=False, formalAcceptance=False,
                total=len(pre), missing=len(missing), pendingPairs=sorted(pending), byResource=by_resource)


def review_checkpoint(contract, groups, expected, checkpoint):
    """Summarize a previously audited index. Only accept the original locked identity."""
    fields = ('sourceCommit', 'runId', 'attempt', 'artifactId', 'artifactSha256', 'toolDigest')
    require(all(expected.get(k) and expected[k] == checkpoint.get(k) for k in fields),
            'Checkpoint identity changed')
    audit = checkpoint['audit']
    require(canonical_sha(checkpoint) == expected['checkpointDigest'] and
            audit['sourceCommit'] == expected['sourceCommit']
            and audit['run'] == expected['runId']
            and audit['totalPre'] == len(contract['pre']) and audit['attached'] == contract['requiredSubscenarios']
            and audit['post'] == contract['post'], 'Stale observation index')
    rows, paired = audit['individual'], audit['paired']
    catalog = read(SUITE.parent / 'cases/product/lifecycle-v011.json')
    kinds = {case['id']: case['kind'] for case in catalog['cases'] + catalog['subscenarios']}
    for key, row in list(rows.items()) + list(paired.items()):
        observation = row['verified']
        require(key in kinds and observation['caseId'] == key and observation['kind'] == kinds[key]
                and re.fullmatch('sha256:[0-9a-f]{64}', observation.get('digest', '')),
                'Misdirected observation')
        if key == 'PIPE-01':
            for field, names in [('scenarioReceipts', set(contract['pipelineScenarios'])),
                                 ('projectReceipts', set(contract['projectMatrix']) | {'isolation'})]:
                proofs = observation.get(field, {})
                require(isinstance(proofs, dict) and set(proofs) == names and
                        all(isinstance(v, str) and re.fullmatch('sha256:[0-9a-f]{64}', v)
                            for v in proofs.values()) and len(set(proofs.values())) == len(names),
                        'Incomplete project checkpoint')
    parents = []
    for key, row in paired.items():
        parent = key.removeprefix('R3-')
        require(key == 'R3-' + parent and parent in rows and row['verified']['kind'] == 'live' and
                row['verified']['parentDigest'] == rows[parent]['verified']['digest'], 'Wrong parent')
        parents.append(parent)
    return preparation(contract, groups, observed=rows, paired=parents)


def preview_groups(preview, groups, route):
    cards = route['cases']
    require(set(cards) <= set(groups['desktop']) & set(preview['pre']), 'Missing card preparation')
    selected = {name: [key for key in cases if key in preview['pre'] and key not in cards]
                for name, cases in groups.items()}
    selected['automatedCard'] = list(cards)
    return selected


def readiness(rs, directory):
    _private(directory, directory=True)
    report = private_json(directory / 'result.json')
    binding = identity(rs)
    for check in CHECKS:
        log = _private(directory / (check.id + '.log'))
        require(re.search(check.assertion, log.read_text(), re.MULTILINE), 'Missing self-test assertions')
    with _inventory(rs):
        require(report['status'] == 'PASS' and report['runId'] and
                ci.read_current_receipt(directory, report['runId'], binding) == report,
                'Missing or stale 0.11.0 self-tests')
    # Surface resource dependencies before building a new candidate. Never inspect credentials.
    import acceptance_v011
    project = read(GOV / 'roadmap-v011.json')
    contract = acceptance_v011.registry()
    groups = project['preparationGroups']
    inventory = preparation(contract, groups)
    preview = acceptance_v011.limited_profile(contract)
    selected = preview_groups(preview, groups, acceptance_v011.automated_route(contract))
    limited = preparation(preview, selected)
    limited.update(profile=preview['id'], requiredSubscenarios=preview['requiredSubscenarios'],
                   deferred=preview['deferred'], deferredSubscenarios=preview['deferredSubscenarios'],
                   post=preview['post'], inheritance=False)
    inventory['runtimeProject'] = runtime_project_review(project['runtimeProject'],
                                                         read(GOV / 'project-pipeline-v1.json'))
    return dict(state='READY', scope='sandbox-only', releaseAuthorized=False, preparation=inventory,
                limitedPreviewPreparation=limited, receiptDigest=canonical_sha(report), **binding)


def checks(rs, directory):
    binding = identity(rs)
    directory.mkdir(mode=0o700)
    with _inventory(rs), redirect_stdout(sys.stderr):
        code = ci.run_checks(directory)
    require(not code and binding == identity(rs), 'Sandbox self-tests failed or inputs changed')
    readiness(rs, directory)
    return private_json(directory / 'result.json')


def observe_ci(c, get):
    """Only inspect the named source run and artifact. Never dispatch a workflow."""
    run = get(c, 'actions/runs/%d' % c['runId'])
    source = c['sourceCommit']
    _expect(run, dict(id=c['runId'], run_attempt=c['attempt'], path=c['workflow'],
                      head_branch=c['branch'], head_sha=source), 'CI run')
    repo = dict(id=c['repositoryId'], full_name=c['repository'])
    for key in ('repository', 'head_repository'):
        _expect(run.get(key), repo, key)
    if run['status'] in ('queued', 'in_progress'):
        advice = learning.recovery_action('PIPELINE_OBSERVATION_TIMEOUT', stage='PIPELINE_OBSERVATION',
            mutation_state='READ_ONLY', expected_pipeline_id=c['runId'], observed_pipeline_id=run['id'],
            pipeline_state='running')
        raise Waiting('Observe the original source CI run: ' + advice)
    _expect(run, dict(status='completed', conclusion='success'), 'CI outcome')
    artifact = get(c, 'actions/artifacts/%d' % c['artifactId'])
    _expect(artifact, dict(id=c['artifactId'], expired=False, name=f'evopilot-runtime-{source}-package',
                           digest='sha256:' + c['artifactSha256']), 'CI artifact')
    _expect(artifact.get('workflow_run'), dict(id=c['runId'], head_sha=source,
            repository_id=repo['id'], head_repository_id=repo['id'], head_branch=c['branch']), 'CI producer')
    # A run ID survives a rerun. Reject artifacts retained from an earlier
    # attempt even when the branch, source commit and artifact name match.
    def instant(value):
        require(isinstance(value, str) and value.endswith('Z'), 'Missing CI observation time')
        return datetime.fromisoformat(value[:-1] + '+00:00')
    expiry, size = artifact['expires_at'], artifact['size_in_bytes']
    require(instant(run['run_started_at']) <= instant(artifact['created_at']) <= instant(run['updated_at']),
            'Artifact not produced in the observed attempt')
    require(instant(expiry) > datetime.now(timezone.utc) and type(size) is int
            and 0 < size <= 256 * 1024 * 1024, 'Expired or unavailable artifact')
    return dict(runId=run['id'], attempt=run['run_attempt'], artifactId=artifact['id'],
                digest=artifact['digest'], bytes=size, expiresAt=expiry)


# Node's spec reporter can emit identical names in different nested suites.
# Bind the sorted multiset, including duplicates, from the full R2 baseline.
REGRESSION_COUNT = 1797
REGRESSION_DIGEST = 'sha256:004c5767e98c6e3f434a8066ee081515a6d9cc845c5dea1b90cf74973370bb71'


def verify_regressions(names, additions):
    require(isinstance(additions, list) and all(isinstance(name, str) and name.strip() for name in additions)
            and len(names) == REGRESSION_COUNT + len(additions), 'Regression inventory count mismatch')
    remaining = Counter(names)
    remaining.subtract(additions)
    require(all(n >= 0 for n in remaining.values()) and
            canonical_sha(dict(tests=sorted(remaining.elements()))) == REGRESSION_DIGEST,
            'Regression inventory missing or substituted baseline tests')


def _json(data):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), 'Duplicate package metadata key')
        return obj
    value = json.loads(data.decode(), object_pairs_hook=unique)
    require(isinstance(value, dict), 'Invalid package metadata')
    return value


def _tar(raw, metadata, *, standalone):
    """Read bounded regular files in memory. Never extract or follow a link."""
    inventory, documents, expanded = {}, {}, 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as data, tarfile.open(fileobj=data, mode='r:') as archive:
            for item in archive:
                path = item.name
                require(re.fullmatch(r'package/[A-Za-z0-9_@. /+-]+', path)
                        and all(part not in ('', '.', '..') for part in path.split('/')),
                        'Unsafe package path')
                name = path[8:]
                require(name not in inventory and len(inventory) < 20000, 'Duplicate or excessive package entries')
                if standalone and item.issym():
                    require(item.mode == 0o777 and item.size == 0 and not posixpath.isabs(item.linkname)
                            and not re.search(r'[\x00-\x1f\x7f\\]', item.linkname), 'Unsafe package link')
                    inventory[name] = dict(type='symlink', target=item.linkname)
                    continue
                expanded += item.size
                require(item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not item.issparse()
                        and item.mode in (0o644, 0o755) and 0 <= item.size <= 32 << 20
                        and expanded <= 512 << 20, 'Unsupported package entry')
                with archive.extractfile(item) as stream:
                    content = stream.read()
                require(len(content) == item.size, 'Truncated package entry')
                inventory[name] = dict(type='file', sha256=sha256(content).hexdigest(),
                                       bytes=item.size, mode=item.mode)
                if name in metadata:
                    documents[name] = _json(content)
            # Validate gzip integrity and reject a second payload after the end marker.
            data.seek(archive.offset)
            tail = data.read(12289)
            require(1024 <= len(tail) <= 12288 and not any(tail), 'Invalid package terminator')
    except (tarfile.TarError, EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise ValueError('Invalid package archive') from error
    for name, entry in inventory.items():
        require(not any(str(parent) in inventory for parent in Path(name).parents), 'Package path conflict')
        if entry['type'] == 'symlink':
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), entry['target']))
            require(inventory.get(target, {}).get('type') == 'file', 'Escaping or unresolved package link')
    return inventory, documents


def verify_packages(c, candidate, distribution):
    """Mirror the Runtime publisher's full npm and standalone distribution profiles."""
    def material(name, maximum):
        path = distribution / name
        pin = c['files'][name]
        require(0 < path.stat().st_size == pin['bytes'] <= maximum, 'Invalid asset size')
        data = path.read_bytes()
        require(sha256(data).hexdigest() == pin['sha256'], 'Asset changed during validation')
        return data

    version = c['version']
    sums = ''.join(c['files'][name]['sha256'] + '  ' + name + '\n'
                   for name in sorted(c['files']) if name != 'SHA256SUMS')
    require(material('SHA256SUMS', 4096) == sums.encode(), 'SHA256SUMS mismatch')
    require(material('source-revision.txt', 41) == (c['sourceCommit'] + '\n').encode(), 'Source mismatch')
    lock_bytes = material('runtime-dependency-lock.json', 2 << 20)
    require(lock_bytes == read_bytes(candidate / 'package-lock.json'), 'Source dependency lock mismatch')
    lock = _json(lock_bytes)
    pkg = _json(read_bytes(candidate / 'package.json'))
    identity = dict(name='@evopilot-next/runtime', version=version)
    _expect(pkg, identity, 'Runtime package')
    _expect(lock, dict(**identity, lockfileVersion=3), 'Runtime lock')
    _expect(lock['packages'][''], dict(**identity, dependencies=pkg['dependencies']), 'Root dependencies')
    production = {key: entry for key, entry in lock['packages'].items() if key and not entry.get('dev')}
    require(production and pkg['dependencies'] and all(
        re.fullmatch(r'\d+\.\d+\.\d+', expected) and
        production['node_modules/' + name]['version'] == expected
        for name, expected in pkg['dependencies'].items()), 'Missing or unpinned dependency')

    plugin = 'plugins/codex/.codex-plugin/plugin.json'
    hidden = 'node_modules/.package-lock.json'
    standalone = 'evopilot-runtime-' + version + '-darwin-arm64.tar.gz'
    manifest = _json(material('distribution-manifest.json', 8 << 20))
    metadata = {hidden, plugin} | {name + '/package.json' for name in production}
    files, docs = _tar(material(standalone, 256 << 20), metadata, standalone=True)
    expected = dict(schema='runtime-standalone-distribution/v1', version=version,
                    archiveDigest=c['files'][standalone]['sha256'], files=files)
    require(canonical_sha(manifest) == canonical_sha(expected), 'Standalone manifest mismatch')
    require(files['package-lock.json']['sha256'] == sha256(lock_bytes).hexdigest(),
            'Standalone dependency lock mismatch')
    _expect(docs[hidden], dict(**identity, lockfileVersion=3, packages=production), 'Installed lock')
    for name, pin in production.items():
        _expect(docs[name + '/package.json'], dict(name=name.split('node_modules/')[-1],
                                                   version=pin['version']), 'Installed dependency')
    _expect(docs[plugin], dict(name='evopilot-runtime', version=version), 'Plugin identity')
    npm, _ = _tar(material('evopilot-next-runtime-' + version + '.tgz', 256 << 20), set(), standalone=False)
    require(npm == {name: pin for name, pin in files.items()
                    if name != 'package-lock.json' and not name.startswith('node_modules/')},
            'npm and standalone package mismatch')
    required = {'package.json', 'dist/index.js', 'dist/index.d.ts', 'dist/server/cli.js',
                'dist/installation/installer.js', 'dist/host/header-helper.js', 'dist/dashboard/index.html',
                plugin, 'plugins/codex/mcp.template.json', 'plugins/codex/skills/evopilot-runtime-expert/SKILL.md'}
    required.update(EXPERT_ROOT + 'references/' + guide + '.md' for guide in EXPERT_GUIDES)
    required.update('tools/release/controller/' + n + '.py'
                    for n in ('project', 'project_protocol', 'project_store'))
    require(required <= npm.keys() and all(npm[key]['bytes'] > 0 for key in required),
            'Incomplete Runtime distribution')
    # Keep the explicit list independent from the installer's copy list.
    skill = read_bytes(candidate / EXPERT_ROOT / 'SKILL.md')
    for guide in EXPERT_GUIDES:
        link = 'references/' + guide + '.md'
        require(('](' + link + ')').encode() in skill and npm[EXPERT_ROOT + link]['bytes'] <= 65536,
                'Missing or oversized Expert guide: ' + guide)
    # npm excludes .gitignore from shipped directories. Every other declared
    # source entry must match the clean Git checkout, including the plugin.
    tracked = _git(candidate, 'ls-tree', '-rz', '--name-only', c['sourceCommit'], '--',
                   'package.json', *pkg['files']).decode().split('\0')
    shipped = {key for key in tracked if key and Path(key).name != '.gitignore'}
    require(shipped == {key for key in npm if not key.startswith('dist/')}
            and all(_pin(candidate / key) == npm[key]['sha256'] for key in shipped),
            'Package source inventory mismatch')


def _candidate(rs, directory, candidate, evidence):
    import acceptance_v011
    candidate = private_path(candidate)
    evidence = _private(private_path(evidence), directory=True)
    roots = [ROOT, candidate, evidence, directory]
    require(all(not a.is_relative_to(b) for i, a in enumerate(roots)
                for j, b in enumerate(roots) if i != j), 'Require separate source, evidence and state')
    checks = readiness(rs, directory / 'checks')
    c = private_json(evidence / 'CANDIDATE.json')
    catalog = acceptance_v011.registry()
    _expect(c, dict(version=VERSION, tag='v' + VERSION, sourceCommit=checks['sourceCommit'],
                    repository='yeliang-wang/evopilot-runtime', repositoryId=1416265295, platform='darwin-arm64',
                    workflow='.github/workflows/ci.yml', conclusion='success', releaseAuthorized=False,
                    targetDigest=_pin(ROOT / 'governance/target-v011.json')), 'R3 candidate')
    metadata = {'platform', 'releaseAuthorized', 'targetDigest', 'branch', 'mainBefore',
                'sourceTests', 'notesSha256'}
    if 'additionalRegressionNames' in c:
        metadata.add('additionalRegressionNames')
    require(set(c) == set(acceptance_v011.PINS) | metadata
            and all(set(pin) == {'sha256', 'bytes'} for pin in c['files'].values())
            and isinstance(c['branch'], str) and c['branch']
            and re.fullmatch('[a-f0-9]{40}', c['mainBefore'])
            and all(type(c[k]) is int and c[k] > 0 for k in ('runId', 'attempt', 'artifactId', 'sourceTests')),
            'Invalid candidate identity or regression count')
    notes = read_bytes(_private(evidence / 'RELEASE-NOTES.md'))
    require(notes.strip() and rs.sha(notes) == c['notesSha256'], 'Release notes drift')
    candidate_scope(catalog, c, notes)
    for repo in (ROOT, candidate):
        require(_git(repo, 'rev-parse', '--show-toplevel').decode().strip() == str(repo)
                and _git(repo, 'rev-parse', 'HEAD').decode().strip() == c['sourceCommit']
                and not _git(repo, 'status', '--porcelain', '--untracked-files=all'),
                'Release requires clean exact source and tool checkouts')
    _git(candidate, 'merge-base', '--is-ancestor', c['mainBefore'], c['sourceCommit'])
    require(read(candidate / 'package.json')['version'] == VERSION, 'Package version drift')
    source = evidence / ('source-ci-%d' % c['runId'])
    acceptance_v011.verify_distribution(c, source / 'distribution')
    archive = _private(source / 'source-artifact.zip')
    try:
        _verify_archive(c, source)
    except zipfile.BadZipFile as error:
        raise ValueError('Invalid source artifact') from error
    verify_packages(c, candidate, source / 'distribution')
    logs, tests = {}, []
    for path in (evidence / 'local-regression.log', source / 'source-ci.log'):
        raw = read_bytes(_private(path))
        log = raw.decode()
        _verify_log(log, c['sourceTests'])
        tests.append(sorted(re.findall(r'✔ (.+) \([0-9.]+ms\)', log)))
        logs[path.name] = rs.sha(raw)
    require(tests[0] == tests[1] and len(tests[0]) == c['sourceTests'], 'Regression inventory mismatch')
    verify_regressions(tests[0], c.get('additionalRegressionNames', []))
    require(f"SHA256 digest of uploaded artifact zip is {c['artifactSha256']}" in log and
            f"actions/runs/{c['runId']}/artifacts/{c['artifactId']}" in log, 'CI upload identity drift')
    ci_run = observe_ci(c, rs.github_get)
    require(archive.stat().st_size == ci_run['bytes'], 'CI archive size mismatch')
    return dict(schema='runtime-v011-site/v1', repository=c['repository'], version=VERSION,
                toolDigest=checks['toolDigest'], checks=checks['receiptDigest'], contract=c,
                candidate=str(candidate), evidence=str(evidence), sourceCi=ci_run, regressions=logs)


def _live_self(plan):
    # Outside the offline suite. An independent read-only client checks launchd
    # and the pinned service before sending a credential to its loopback origin.
    from product_v011 import SELF
    c, tool, evidence = plan['contract'], plan['toolDigest'], Path(plan['evidence'])
    root = SELF._base() / 'candidates' / c['artifactSha256']
    before = SELF._snapshot(c, tool, evidence)
    _, ctx, expected = before
    try:
        reply = subprocess.run(['node', str(ROOT / 'test/acceptance/v011/real-journey.mjs'),
                                str(evidence), str(root), '--production-monitor'],
                               cwd=ROOT, env={'PATH': '/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin'},
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               stdin=subprocess.DEVNULL, check=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError('Cannot verify the active SELF-01 service') from exc
    require(len(reply.stdout) <= 1 << 20, 'Oversized service observation')
    SELF.exact(_json(reply.stdout), dict(serviceId=ctx['serviceId'], projectPipeline=expected['monitor']),
               'Live SELF-01 monitor mismatch')
    observations = SELF.collect(c, tool, evidence)
    SELF.exact(SELF._snapshot(c, tool, evidence), before, 'Production changed during live read')
    return canonical_sha({name: sha256(data).hexdigest() for name, data in observations.items()})


def _site(rs, journal, run_id, directory, plan, *, readonly, delivery=False):
    """Freeze a unique S3 attempt. Lost responses allow observation only."""
    import acceptance_v011
    c, tool = plan['contract'], plan['toolDigest']
    previous = journal.intent(run_id, 'S3')
    require(previous or not readonly, 'No release-bound S3 attempt')
    nonce = previous['binding']['siteNonce'] if previous else secrets.token_hex(32)
    binding = dict(runId=run_id, toolDigest=tool, sourceCommit=c['sourceCommit'],
                   artifactSha256=c['artifactSha256'], version=VERSION, attempt=c['attempt'],
                   ciRunId=c['runId'], artifactId=c['artifactId'], siteNonce=nonce)
    request = canonical_sha(binding)
    key = run_id, 'S3', request, binding
    if previous:
        require(previous['requestId'] == request and previous['binding'] == binding, 'S3 identity changed')
    if not readonly and not previous:
        require(journal.claim(*key), 'Observe the original S3 attempt')
    args = (directory / 'acceptance-v011', run_id, c, tool, rs.github_get, Path(plan['evidence']))
    receipt = acceptance_v011.candidate(*args, readonly, binding=binding)
    require(re.fullmatch('sha256:[a-f0-9]{64}', receipt), 'Missing S3 receipt')
    observed = _live_self(plan)
    proof = dict(attempt=request, reportDigest=receipt, productionDigest=observed)
    if readonly:
        require(journal.receipt(run_id, 'S3') == proof, 'Missing or stale S3 receipt')
    else:
        journal.reconcile(*key, proof)
    pending = journal.status(run_id)['pending']
    require(not pending or (delivery is True and all(
        row['action'] == 'fresh' or row['action'].startswith('github.') for row in pending)),
        'Unreconciled operation')
    review = canonical_sha(dict(plan=plan, site=proof))
    return dict(plan, contract=dict(c, reviewDigest=review), site=proof)


def _anonymous_preflight(c):
    """Use the same anonymous transport as DEL-04, before creating the tag or making the draft public."""
    from controller.github import GitHub
    from product_v011 import DOC_PAIRS, DOC_REPO
    head = c['sourceCommit']
    require(c['repository'] == DOC_REPO and c['repositoryId'] == 1416265295
            and re.fullmatch('[0-9a-f]{40}', head), 'Wrong public probe subject')
    base = '/repos/' + DOC_REPO
    remote = GitHub('')
    repo = remote.api(base, public=True)
    require(repo['full_name'] == DOC_REPO and repo['id'] == c['repositoryId']
            and repo['private'] is False, 'Unexpected public repository')
    require(remote.api(base + '/commits/' + head, public=True)['sha'] == head, 'Public source changed')
    status, _, page = remote._fetch('github.com', '/' + DOC_REPO + '/releases')
    require(status == 200 and page, 'Public releases unavailable')
    names = [name for pair in DOC_PAIRS for name in pair]
    require(len(names) == len(set(names)) == 8, 'Public probe coverage changed')
    for name in names:
        status, _, content = remote._fetch('raw.githubusercontent.com', '/' + DOC_REPO + '/' + head + '/' + name)
        require(status == 200 and sha256(content).hexdigest() == _pin(ROOT / name),
                'Anonymous preflight mismatch: ' + name)


def _before_public_write(directory, run_id, contract):
    # Do not issue a new connectivity probe during recovery of a pending write or after publication.
    with closing(ReleaseState(directory, read_only=True)) as ledger:
        if ledger.has_intent(run_id, 'github.publish') or ledger.status(run_id)['pending']:
            return
        if not ledger.has_intent(run_id, 'github.tag') or all(
                ledger.receipt(run_id, 'github.upload:' + name) for name in contract['files']):
            _anonymous_preflight(contract)


def _qualify(rs, directory, run_id, plan, host, *, synced=False):
    """The independent operator supplies the reviewed host and current decision."""
    c = plan['contract']
    main = c['sourceCommit'] if synced is True else c['mainBefore']
    require(rs.github_get(c, 'branches/main')['commit']['sha'] == main, 'Unreviewed main')
    if not (directory / 'rehearsal').exists():
        raise Waiting('Live private R12 qualification required')
    proof = rs.rehearsal(directory, 'inspect', plan['toolDigest'])
    _expect(proof, dict(origin='github-live', mode='private-authenticated', toolDigest=plan['toolDigest'],
                        cleanup='verified', productionReadback=False), 'Live R12')
    if host is None:
        raise Waiting('Independent authenticated decision required for ' + canonical_sha(plan))
    facts = dict(R11='sandbox-only', R12=proof, main=main)
    require(host.qualified(plan, facts, read(GOV / 'acceptance.json')) is True and
            host.authenticate_native_decision(plan, run_id) is True, 'Exact current decision required')
    _before_public_write(directory, run_id, c)
    require(_live_self(plan) == plan['site']['productionDigest'], 'SELF-01 changed during probe')
    require(host.authenticate_native_decision(plan, run_id) is True, 'Decision expired during probe')
    return dict(state='READY', scope='preflight-only', version=VERSION, planDigest=canonical_sha(plan),
                r12Digest=proof['journalDigest'], reviewDigest=c['reviewDigest'], releaseAuthorized=False)


def release_check(rs, operation, directory, run_id, candidate, evidence, *, host=None):
    require(operation in ('site', 'preflight'), 'Unsupported release operation')
    _private(directory, directory=True)
    readonly = operation == 'preflight'
    plan = _candidate(rs, directory, candidate, evidence)
    with RunStore(directory, create=not readonly).lock(run_id, create=not readonly) as record:
        with closing(ReleaseState(directory, read_only=readonly)) as journal:
            if not readonly and record.frozen() is None:
                journal.begin(run_id, plan)
                require(journal.status(run_id)['eventCount'] == 1, 'Missing original site run')
                record.initialize(plan)
            require(record.frozen() == plan, 'Release inputs changed')
            journal.check(run_id, plan)
            reviewed = _site(rs, journal, run_id, directory, plan, readonly=readonly)
            if readonly:
                return _qualify(rs, directory, run_id, reviewed, host)
            return dict(state='READY', scope='S3-only', version=VERSION, planDigest=canonical_sha(reviewed),
                        reviewDigest=reviewed['contract']['reviewDigest'], releaseAuthorized=False)


def cli(argv, rs):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--version', action='append')
    if argv[:1] == ['e2e']:
        selector, _ = parser.parse_known_args(argv[1:])
        require(selector.version == [VERSION], 'Specify --version 0.11.0 exactly once')
        _, tool = gate(rs)
        import acceptance_v011
        return acceptance_v011.cli(argv[1:], tool)
    parser.add_argument('operation', choices=('parity', 'gate', 'checks', 'readiness', 'site', 'preflight',
                                             'rehearse', 'reconcile', 'cleanup-rehearsal'))
    parser.add_argument('--upstream', type=Path)
    parser.add_argument('--state-dir', type=Path)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--run-id')
    args = parser.parse_args(argv)
    if args.operation == 'parity':
        require(args.version in (None, [VERSION]), 'Unknown sandbox version')
        return rs.parity(args.upstream)
    require(args.version == [VERSION], 'Specify --version 0.11.0 once. Replay 0.10.0 at ' + BASELINE)
    if args.operation == 'gate':
        return dict(status='ALIGNED', scope='sandbox-only', releaseAuthorized=False, **identity(rs))
    require(args.state_dir, 'Specify --state-dir')
    directory = private_path(args.state_dir)
    require(not directory.is_relative_to(ROOT), 'Private root required')
    if args.operation == 'checks':
        return checks(rs, directory)
    if args.operation == 'readiness':
        return readiness(rs, directory)
    if args.operation in ('rehearse', 'reconcile', 'cleanup-rehearsal'):
        return rs.rehearsal(directory, args.operation, gate(rs)[1])
    require(args.run_id and args.candidate and args.evidence, 'Specify --run-id, --candidate and --evidence')
    try:
        return release_check(rs, args.operation, directory, args.run_id, args.candidate, args.evidence)
    except Waiting as error:
        return dict(state='WAITING', reason=str(error), releaseAuthorized=False)
