"""R3 version adapter for the common Python runner. Only anonymous readback may use the network."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
from http.client import HTTPException
from pathlib import Path
import re
from subprocess import TimeoutExpired
import sys
import time

from common.sandbox import Observation, execute_cases, order_cases, read_json, require, sha256
from common.store import RunStore, canonical_sha
from controller.github import GitHub

ROOT = Path(__file__).resolve().parents[4]
BASE = ROOT / 'test/e2e-v0'
sys.path.insert(0, str(BASE))
import product_v011 as product

VERSION = product.VERSION
SCENARIOS = BASE / 'cases/product/lifecycle-v011.json'
PROFILE = BASE / 'profiles/acceptance-v011.json'
SOURCE = ROOT / 'governance/acceptance-v011.json'
PHASE = {'candidate': 'pre', 'published': 'post'}
FILES = {'evopilot-runtime-0.11.0-darwin-arm64.tar.gz', 'evopilot-next-runtime-0.11.0.tgz',
         'distribution-manifest.json', 'runtime-dependency-lock.json', 'SHA256SUMS', 'source-revision.txt'}
PINS = ('version', 'tag', 'repository', 'repositoryId', 'workflow', 'sourceCommit', 'runId', 'attempt',
        'artifactId', 'artifactSha256', 'files', 'conclusion', 'pre', 'post', 'deferred')


# This boundary is available only to the independent release host. A binding,
# candidate, CLI option or historical progress document cannot install a resolver.
_HISTORY = ContextVar('runtime_qualified_history', default=None)
LIMITED_DIGEST = 'sha256:25a5bdb46015c15a86cb53a3023a2dc9e1b3547f86b7e70cbdee90a72e95d350'
POLICY_DIGEST = 'sha256:99939db9a2961f5f04cb52551a952e79943f7d07b4655fc5537b9573852ac91c'
# Every other executable input is conservatively shared. These regression
# modules have a narrower, reviewed dependency set. Both sides of a rename
# are covered by comparing complete trees, not a caller's changed-file list.
_DEPENDENCIES = {
    'test/regression/runtime-v011-m4.test.mjs': ('ORCH-', 'HUM-', 'REC-'),
    'test/regression/runtime-v011-m5.test.mjs': ('CFG-',),
    'test/regression/runtime-v011-m6.test.mjs': ('HUM-', 'REC-'),
    'test/regression/runtime-v011-m7.test.mjs': ('BUD-',),
    'test/regression/runtime-v011-m8.test.mjs': ('RET-',),
}


@contextmanager
def trusted_history(resolver):
    """Scope the authenticated host's read-only lookup to this invocation.

    The host must authenticate both CI observations and the original plan,
    direct receipt pins, environment and expiry independently of the files.
    Resolve again on every plan, resume, report and promotion review.
    """
    require(callable(resolver), 'Expected independent history resolver')
    token = _HISTORY.set(resolver)
    try:
        yield
    finally:
        _HISTORY.reset(token)


def _manifest(commit, catalog, eligible):
    from verification import _git
    require(re.fullmatch('[a-f0-9]{40}', commit), 'Invalid dependency revision')
    try:
        tree = _git(ROOT, 'ls-tree', '-rz', '--full-tree', commit)
        inventory = {}
        for entry in tree.split(b'\0'):
            if entry:
                identity, path = entry.split(b'\t', 1)
                name = path.decode()
                # Never exempt a replaced script, symlink or submodule as documentation.
                if (name in _DEPENDENCIES or name.endswith('.md')) and not identity.startswith(b'100644 blob '):
                    return None
                inventory[name] = identity.decode()
    except (ValueError, OSError, TimeoutExpired):
        return None
    if not set(_DEPENDENCIES) <= inventory.keys():
        return None
    # Non-executable Markdown never exempts delivery/readback from the new run.
    common = {name: value for name, value in inventory.items() if name not in _DEPENDENCIES
              and not (name in ('README.md', 'README_CN.md', 'CHANGELOG.md')
                       or name.startswith('docs/') and name.endswith('.md'))}
    shared = canonical_sha(common)
    rows = {case['id']: case for case in catalog['cases']}
    cases = {key: canonical_sha(dict(case=rows[key], shared=shared, tests={
        name: inventory[name] for name, groups in _DEPENDENCIES.items() if key.startswith(groups)}))
        for key in eligible}
    return dict(schema='runtime-acceptance-dependencies/v1', tree=canonical_sha(inventory),
                shared=shared, cases=cases)


def _ci_snapshot(candidate, evidence, snapshot):
    # Replay independent GitHub observations through the same validator used at
    # S3. No HTTP operation, checkout execution, or access to the old service.
    from v011 import observe_ci
    from verification import _verify_archive
    source = evidence / ('source-ci-%d' % candidate['runId'])
    archive = product.private(source / 'source-artifact.zip')
    record = observe_ci(dict(candidate, branch=snapshot['branch']), lambda _, path: snapshot['responses'][path])
    require(archive.stat().st_size == record['bytes'], 'Wrong historical CI archive length')
    _verify_archive(candidate, source)
    return record


def _review_history(anchor, target, pins, evidence, tool, contract, manifest, catalog):
    """Re-read a single original attempt without ever adopting another run's claims."""
    eligible = contract['efficiencyPolicy']['eligible']
    require(anchor['targetDigest'] == target
            and type(anchor['expiresAt']) is int and anchor['expiresAt'] > time.time()
            and re.fullmatch('sha256:[a-f0-9]{64}', anchor['environment'])
            and anchor['environment'] == anchor['sourceEnvironment'], 'Wrong or expired history authority')
    state = product.private(Path(anchor['state']), folder=True)
    require(not state.is_relative_to(evidence) and not evidence.is_relative_to(state),
            'Historical state overlaps current evidence')
    with RunStore(state / 'pre', create=False).lock(anchor['runId'], create=False) as record:
        old = record.frozen()
        require(canonical_sha(old) == anchor['planDigest'], 'Untrusted historical plan')
        if not old.get('dependencies'):
            return 'LEGACY_WITHOUT_DEPENDENCIES', {}
        require(old['schema'] == 'runtime-v011-e2e/v3' and old['version'] == VERSION
                and old['mode'] == 'candidate' and old['runId'] == anchor['runId']
                and old['releaseAttempt'] and not old['selection']['inherited'],
                'Unbound or chained historical run')
        source = old['candidate']
        require(set(source) == set(PINS) and old['sourceCommit'] == source['sourceCommit']
                and old['selection']['execute'] == source['pre'], 'Inconsistent historical candidate')
        _check_attempt(record.run_id, source, old['toolDigest'], old['releaseAttempt'])
        require(not record.pending_writes() and not record.pending_intents(), 'Unresolved historical run')
        home = product.private(Path(old['evidence']), folder=True)
        require(not home.is_relative_to(evidence) and not evidence.is_relative_to(home)
                and source['sourceCommit'] != pins['sourceCommit']
                and source['artifactSha256'] != pins['artifactSha256']
                and source['runId'] != pins['runId'] and source['artifactId'] != pins['artifactId'],
                'Historical and current candidates must be distinct')
        if old['toolDigest'] != tool or old['contractDigest'] != canonical_sha(contract):
            return 'CHANGED_TOOL_OR_CONTRACT', {}
        require(_scope(source, contract) is contract, 'Cannot inherit Limited Preview receipts')
        computed = _manifest(source['sourceCommit'], catalog, eligible)
        if computed is None:
            return 'UNKNOWN_DEPENDENCIES', {}
        require(computed == old['dependencies'], 'Historical dependencies changed')
        if computed['shared'] != manifest['shared']:
            return 'SHARED_OR_UNKNOWN_CHANGE', {}
        ledger = record.state() or {}
        require(ledger.get('decision') == 'PASS' and not ledger.get('safetyStop'), 'Failed historical run')
        rows = ledger.get('cases', {})
        receipts = anchor['receipts']
        require(isinstance(receipts, dict) and set(receipts) <= set(eligible),
                'Unqualified historical case')
        keys = [key for key in eligible if key in receipts and
                computed['cases'][key] == manifest['cases'][key]]
        if not keys:
            return 'NO_UNAFFECTED_RECEIPTS', {}
        require(verify_distribution(source, home / ('source-ci-%d' % source['runId']) / 'distribution')
                == old['distribution'], 'Historical distribution changed')
        source_ci = _ci_snapshot(source, home, anchor['sourceCi'])
        _ci_snapshot(pins, evidence, anchor['targetCi'])
        artifact = anchor['sourceCi']['responses']['actions/artifacts/%d' % source['artifactId']]
        created = product.timestamp(artifact['created_at'])
        verifier = Verifier(old)
        inherited, seen = {}, set()
        for key in keys:
            case = 'runtime:' + key
            op = 'e2e-' + hashlib.sha256(f'{record.run_id}:{case}'.encode()).hexdigest()[:48]
            intent = dict(case=case, operationId=op)
            saved = record.evidence(op)
            proof = verifier.read(key)
            native = read_json(product.private(verifier.base / key / 'native.json'))
            require(created <= product.timestamp(native.get('capturedAt')), 'Observation predates source artifact')
            _unique_proof(proof, seen)
            require(rows.get(case) == dict(status='PASS', evidenceId=op)
                    and record.intent(op) == intent and canonical_sha(saved) == receipts[key]
                    and canonical_sha(saved) == canonical_sha(dict(
                        intent=intent, state='PASS', cleanupVerified=True, raw=proof)),
                    'Missing or altered original receipt: ' + key)
            inherited[key] = dict(runId=record.run_id, sourceCommit=source['sourceCommit'],
                sourceCi=source_ci, planDigest=anchor['planDigest'], environment=anchor['environment'],
                expiresAt=anchor['expiresAt'], receiptDigest=receipts[key], inputDigest=proof['digest'],
                dependencies=computed['cases'][key], operation=proof['operation'], receipts=proof['receipts'])
        return 'QUALIFIED_HISTORY', inherited


def automated_route(contract):
    route = contract.get('automatedCard')
    require(isinstance(route, dict) and canonical_sha(route) ==
            'sha256:c8e0c9b74a6e0a840c9131bcb57c4fc36f7884ffe486c1f2a6bc5c40024620b9', 'Automated card route drift')
    return route


def limited_profile(contract):
    profile = contract.get('limitedPreview')
    require(isinstance(profile, dict) and canonical_sha(profile) == LIMITED_DIGEST, 'Limited Preview scope drift')
    return profile


def _scope(candidate, contract):
    scope = limited_profile(contract) if candidate.get('deferred') else contract
    require(all(candidate.get(k) == scope[k] for k in ('pre', 'post', 'deferred'))
            and candidate.get('releaseAuthorized', False) is False, 'Candidate qualification scope mismatch')
    if scope is not contract:
        claims = ('prerelease', 'formalAcceptance', 'dualModelQualified', 'inheritance',
                  'requiredSubscenarios', 'deferredSubscenarios')
        require(candidate.get('desktopQualified', False) is False
                and all(type(candidate[k]) is type(scope[k]) and candidate[k] == scope[k]
                        for k in claims if k in candidate),
                'Limited Preview claim mismatch')
    return scope


def _disclosure(scope):
    if not scope['deferred']:
        return {}
    return dict(profile=scope['id'], deferredSubscenarios=scope['deferredSubscenarios'],
                dualModelQualified=False, formalAcceptance=False)


def _select(pins, evidence, tool, contract, catalog):
    if _scope(pins, contract) is not contract:
        # Neither consume nor advertise history for this separate qualification.
        return None, dict(reason='LIMITED_PREVIEW_FRESH', execute=pins['pre'], inherited={})
    manifest = _manifest(pins['sourceCommit'], catalog, contract['efficiencyPolicy']['eligible'])
    reason, inherited = 'UNKNOWN_DEPENDENCIES', {}
    if manifest is not None:
        target = canonical_sha(dict(candidate=pins, toolDigest=tool, contractDigest=canonical_sha(contract)))
        resolver = _HISTORY.get()
        anchor = resolver(target) if resolver is not None else None
        reason = 'NO_TRUSTED_HISTORY'
        if anchor is not None:
            reason, inherited = _review_history(anchor, target, pins, evidence, tool, contract, manifest, catalog)
    return manifest, dict(reason=reason, execute=[key for key in pins['pre'] if key not in inherited],
                          inherited=inherited)


def registry():
    versions = BASE / 'versions'
    path = versions / (VERSION + '-contract.json')
    registration = versions / (VERSION + '.json')
    require(path.resolve() == path and registration.resolve() == registration and read_json(registration) ==
            dict(version=VERSION, status='active', contract=path.name, sha256=sha256(path)[7:]),
            'R3 registration drift')
    c = read_json(path)
    previous = versions / '0.10.0-contract.json'
    required = (SOURCE, SCENARIOS, PROFILE, previous)
    require(c['version'] == VERSION and c['sourceBinding'] == 'exact-source-ci-candidate'
            and c['previous'] == '0.10.0' and c['deferred'] == []
            and all(p.resolve() == p for p in required)
            and c['inputs'] == {str(p.relative_to(ROOT)): sha256(p)[7:] for p in required},
            'Version or input drift')
    official, catalog, profiles = read_json(SOURCE), read_json(SCENARIOS), read_json(PROFILE)
    route = automated_route(c)
    drivers = [BASE / ('automated-card-v011.' + ext) for ext in ('mjs', 'py')]
    require(automated_route(official) == route == automated_route(profiles)
            and [row['id'] for row in catalog['cases'] if 'limitedPreview' in row] == route['cases']
            and all(p.resolve() == p for p in drivers)
            and c['automatedCardInputs'] == {str(p.relative_to(ROOT)): sha256(p)[7:] for p in drivers},
            'Automated card inputs changed')
    limited = limited_profile(c)
    require(limited == limited_profile(official)
            and limited['pre'] == [key for key in c['pre'] if key not in limited['deferred']]
            and limited['post'] == c['post']
            and limited['requiredSubscenarios'] == [key for key in product.SUBSCENARIOS if key in limited['pre']]
            and all(product.SUBSCENARIOS[key] in limited['pre'] for key in limited['requiredSubscenarios']),
            'Limited Preview catalog mismatch')
    policy = dict(provider='runtime-v011-provider/v3', grant='runtime-v011-api-key-grant/v2',
                  maxExchanges=2, taskCount=1, continuation='tool-result-only',
                  billing='per-request', redispatch=False, changeCase='LLM-08')
    require(all(canonical_sha(source.get('receiptAcceptance')) == canonical_sha(policy)
                for source in (c, official)), 'Model exchange contract drift')
    rows = catalog['cases']
    require(all(source['revision'] == 'R3' and source['executionRoutes'] == product.EXECUTION_ROUTES
                and source['requiredSubscenarios'] == list(product.SUBSCENARIOS)
                for source in (c, profiles, official)), 'R3 route or subscenario drift')
    require(canonical_sha(c['modelAccess']) == canonical_sha(profiles['modelAccess']) ==
            canonical_sha(product.MODEL_ACCESS), 'OpenCode requires scoped API key access')
    pipeline = ['EQ-%02d' % n for n in range(1, 19)]
    require(c['integrationPolicy'] == profiles['integrationPolicy'] == official['integrationPolicy']
            and c['integrationPolicy'] == dict(matrix='overlap-deny-then-fail-same-ledger',
                request='project-principal-id-input', monitor='registered-read-only',
                executor='explicit-orchestration-or-codex-handoff', links='available-before-exact-after',
                maintenance='project-plan-and-reproducible-manifest'), 'Integration controls changed')
    parent = [row for row in rows if row['id'] == 'PIPE-01']
    require(len(parent) == 1 and parent[0]['phase'] == 'pre' and parent[0]['kind'] == 'live'
            and parent[0]['origin'] == 'project-adapter'
            and parent[0]['required'] == pipeline == list(product.PIPE.REQUIRED)
            and [row['id'] for row in parent[0]['scenarios']] == pipeline
            and all(all(isinstance(row.get(k), str) and row[k].strip()
                        for k in ('name', 'setup', 'steps', 'expected', 'evidence'))
                    for row in parent[0]['scenarios'])
            and all(source.get('pipelineScenarios') == pipeline for source in (c, profiles, official)),
            'Require all 18 independent PIPE-01 checks')
    product.PIPE.validate_case(parent[0])
    production = [row for row in rows if row['id'] == 'SELF-01']
    require(len(production) == 1 and all(
        canonical_sha(source['selfProduction']) == canonical_sha(product.SELF.POLICY)
        for source in (c, profiles, official)), 'Missing SELF-01 production policy')
    product.SELF.validate_case(production[0])
    matrix = ['relay', 'parcel', 'catalog', 'rules']
    policy = dict(origin='runtime-generated-only', compatible=matrix[:2], new=matrix[2:],
                  externalInputs=False, production=False, projectAcceptance='separate-after-release',
                  historicalReceipts='audit-only')
    require(tuple(matrix) == product.NEUTRAL.PROJECTS == product.PIPE.matrix.PROJECTS
            and all(canonical_sha(source['adapterOnlyPolicy']) == canonical_sha(policy)
                    for source in (official, profiles, c)), 'External project input forbidden')
    require(all(source.get('projectMatrix') == matrix and source.get('crossProjectIsolation') is True
                for source in (official, profiles, c)), 'Project matrix drift')
    extra = catalog['subscenarios']
    require(all(canonical_sha(v.get('serviceIndependence')) == canonical_sha(product.SERVICE_INDEPENDENCE)
                for v in (c, profiles, official)), 'Service independence policy drift')
    product.service_contract(rows + extra)
    require(all(canonical_sha(v.get('modelChangeAcceptance', {})) == canonical_sha(product.MODEL_CHANGE)
                for v in (c, profiles, official)), 'LLM-08 policy drift')
    require([x['parent'] for x in extra] == list(product.SUBSCENARIOS)
            and official['subscenarios'] == [dict(id='R3-' + x['parent'], parent=x['parent'],
                paired=product.SUBSCENARIOS[x['parent']], phase='pre', observe=x['expected']) for x in extra]
            and all(x['id'] == 'R3-' + x['parent'] and x['paired'] == product.SUBSCENARIOS[x['parent']]
                    and x['parent'] in c['pre'] and x['paired'] in c['pre'] and x['phase'] == 'pre'
                    and x['kind'] == 'live' and x['native']['parentDigest'] == ':sha'
                    and x['audit']['parentProof'] == '@parentDigest' for x in extra),
            'Missing or detached R3 scenario')
    require(official['version'] == VERSION and catalog['schema'] == 'runtime-v011-cases/v1'
            and profiles['schema'] == 'runtime-v011-phases/v1' and catalog['failure']
            and official['cases'] == [dict(id=x['id'], phase=x['phase'], observe=x['expected']) for x in rows]
            and len({x['id'] for x in rows}) == len(rows) == 114 and len(c['pre']) == 113
            and c['pre'][88] == 'SELF-01' and c['pre'][89:] == c['efficiencyPolicy']['memory']['firstRun']
            and all(canonical_sha(v['efficiencyPolicy']) == POLICY_DIGEST for v in (c, profiles, official))
            and canonical_sha(dict(pre=c['pre'][:88])) ==
            'sha256:d5d7e6d0ec8781de436be8f1d8ad0673df93a5d5bdeb0b449e1f122a22d104d0'
            and c['post'] == ['DEL-04'], 'R3 scenario drift')
    product.qualification_contract(rows)
    eligible = set(c['efficiencyPolicy']['eligible'])
    require(len(eligible) == 15 and eligible <= set(c['pre'])
            and eligible.isdisjoint(set(product.SUBSCENARIOS) | set(product.SUBSCENARIOS.values())
                                    | set(product.PROVIDER_ROLES) | set(c['efficiencyPolicy']['memory']['firstRun'])),
            'High-risk case is not eligible for inheritance')
    for mode, phase in PHASE.items():
        require(c[phase] == [x['id'] for x in rows if x['phase'] == phase]
                and profiles[mode] == dict(phase=phase, cases=c[phase],
                    requires=[] if phase == 'pre' else ['candidate', 'public-readback']), 'Phase drift')
    for row in rows + extra:
        roles = product.PROVIDER_ROLES.get(row['id'], [])
        require(row.get('providers', []) == roles, 'Incorrect model roles')
        if roles:
            files = [r + s for r in roles for s in ('.json', '-grant.json')]
            if row['id'] == 'AUTH-06':
                files.append('rotation.json')
            if row['id'] == 'LLM-08':
                files.append('change.json')
            else:
                require(all(row['audit'].get(r + key) == ':sha'
                            for r in roles for key in ('LedgerDigest', 'ExecutionDigest')),
                        'Missing independent role ledger')
                if row['id'] in ('AUTH-01', 'AUTH-06'):
                    require(type(row['audit'].get('authorizedTasks')) is int
                            and row['audit']['authorizedTasks'] == 1
                            and row['audit'].get('authorizedCalls') == ':positive',
                            'Task and exchange authorization counts must be separate')
            require(row['kind'] == 'live' and row['native']['executor'] == 'opencode'
                    and row['native']['route'] == 'api' and row['audit']['authentication'] == 'apiKey'
                    and row['audit']['credentialSource'] == 'scopedReference'
                    and row['evidence'][2:] == files,
                    'Missing real service or API key grant evidence')
        require(all(row[k] for k in ('setup', 'steps', 'expected', 'origin', 'native', 'audit', 'cleanup'))
                and row['kind'] in ('live', 'fault', 'static')
                and row['evidence'][:2] == ['native.json', 'audit.json'], 'Incomplete case: ' + row['id'])
    old = read_json(previous)
    history = [k for change in ('carry', 'change', 'retire') for k in c[change]]
    mapped = {k for change in ('carry', 'change') for group in c[change].values() for k in group}
    require(sorted(history) == sorted(old['pre'] + old['post']) and
            sorted([*mapped, *c['add']]) == sorted(c['pre'] + c['post']), 'Incomplete v0.10 delta')
    return c


def verify_distribution(c, directory):
    _scope(c, registry())
    require(c['version'] == VERSION and c['tag'] == 'v' + VERSION
            and c['repository'] == 'yeliang-wang/evopilot-runtime' and c['repositoryId'] == 1416265295
            and c['workflow'] == '.github/workflows/ci.yml' and c['conclusion'] == 'success'
            and re.fullmatch('[0-9a-f]{40}', c['sourceCommit'])
            and re.fullmatch('[0-9a-f]{64}', c['artifactSha256'])
            and all(type(c[k]) is int and c[k] > 0 for k in ('runId', 'artifactId', 'attempt')),
            'Candidate mismatch')
    require(directory.is_absolute() and directory.resolve() == directory and not directory.is_relative_to(ROOT)
            and directory.is_dir() and set(c['files']) == FILES == {p.name for p in directory.iterdir()},
            'Distribution inventory mismatch')
    for name in FILES:
        pin, path = c['files'][name], directory / name
        require(path.is_file() and path.resolve() == path and path.stat().st_nlink == 1
                and type(pin['bytes']) is int and 0 < pin['bytes'] == path.stat().st_size
                and sha256(path)[7:] == pin['sha256'], 'Distribution drift: ' + name)
    require((directory / 'source-revision.txt').read_bytes() == (c['sourceCommit'] + '\n').encode(),
            'Source revision drift')
    return canonical_sha(c['files'])


def _published_identity(c):
    ids = c.get('assetIds')
    require(type(c.get('releaseId')) is int and c['releaseId'] > 0
            and isinstance(ids, dict) and set(ids) == FILES
            and all(type(i) is int and i > 0 for i in ids.values())
            and len(set(ids.values())) == len(FILES), 'Expected original publication and asset IDs')


def public_readback(c, documents=None):
    """Read from the fixed public origin without consulting credentials or a local distribution."""
    _published_identity(c)
    require(c['repository'] == 'yeliang-wang/evopilot-runtime' and c['repositoryId'] == 1416265295
            and c['tag'] == 'v' + VERSION and re.fullmatch('[0-9a-f]{40}', c['sourceCommit'])
            and set(c['files']) == FILES, 'Unexpected public readback subject')
    scope = _scope(c, registry())
    remote = product.AnonymousGET('')
    base, tag, head = '/repos/' + c['repository'], c['tag'], c['sourceCommit']
    page = 'https://github.com/' + c['repository'] + '/releases/'

    def identity():
        repo = remote.api(base, public=True)
        require(repo['full_name'] == c['repository'] and repo['id'] == c['repositoryId']
                and repo['private'] is False, 'Wrong public repository')
        ref = remote.api(base + '/git/ref/tags/' + tag, public=True)
        require(ref['ref'] == 'refs/tags/' + tag and ref['object']['type'] == 'commit'
                and ref['object']['sha'] == head, 'Wrong public tag')
        release = remote.api(base + '/releases/tags/' + tag, public=True)
        require(type(release['id']) is int and release['id'] == c['releaseId']
                and release['tag_name'] == tag and release['target_commitish'] == head
                and release['html_url'] == page + 'tag/' + tag and release['draft'] is False
                and release['prerelease'] is True and isinstance(release['assets'], list)
                and len(release['assets']) == len(FILES), 'Wrong published release')
        if scope['deferred']:
            body = release.get('body')
            require(isinstance(body, str) and 'LIMITED-PREVIEW-01' in body and 'AUTOMATED-CARD-01' in body
                    and ('notesSha256' not in c or hashlib.sha256(body.encode()).hexdigest() == c['notesSha256']),
                    'Missing or changed Limited Preview disclosure')
        seen = set()
        for asset in release['assets']:
            name = asset['name']
            require(name in FILES and name not in seen and asset['state'] == 'uploaded'
                    and type(asset['id']) is int and asset['id'] == c['assetIds'][name]
                    and type(asset['size']) is int and asset['size'] == c['files'][name]['bytes']
                    and asset['digest'] == 'sha256:' + c['files'][name]['sha256']
                    and asset['browser_download_url'] == page + 'download/' + tag + '/' + name,
                    'Wrong public asset')
            seen.add(name)

    try:
        identity()
        commit = remote.api(base + '/commits/' + head, public=True)
        require(commit['sha'] == head, 'Public commit mismatch')
        files = {}
        for name in sorted(FILES):
            data = remote.anonymous(page + 'download/' + tag + '/' + name)
            observed = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
            require(observed == c['files'][name], 'Public asset bytes differ: ' + name)
            files[name] = dict(observed, id=c['assetIds'][name])
        if documents is not None:
            product._read_published_docs(documents)
        identity()  # Reject replacement while reading the assets and documentation.
    except (HTTPException, OSError, KeyError, TypeError) as error:
        raise ValueError('Incomplete anonymous release readback') from error
    return dict(repository=c['repository'], repositoryId=c['repositoryId'], tag=tag,
                releaseId=c['releaseId'], sourceCommit=head, assets=files)


def _check_attempt(run_id, c, tool, binding):
    if binding is not None:
        expected = dict(runId=run_id, version=VERSION, sourceCommit=c['sourceCommit'], toolDigest=tool,
                        artifactSha256=c['artifactSha256'], attempt=c['attempt'], ciRunId=c['runId'],
                        artifactId=c['artifactId'], siteNonce=binding['siteNonce'])
        require(re.fullmatch('[a-f0-9]{64}', binding['siteNonce'])
                and canonical_sha(binding) == canonical_sha(expected), 'Wrong release attempt')


def freeze(run_id, mode, c, tool, evidence, binding, prerequisite):
    require(mode in PHASE and re.fullmatch('sha256:[a-f0-9]{64}', tool), 'Unknown profile or tool')
    _check_attempt(run_id, c, tool, binding)
    phase = PHASE[mode]
    source = evidence / ('source-ci-%d' % c['runId']) / 'distribution'
    digest = verify_distribution(c, source)
    product.private(evidence, folder=True)
    folder = product.private(evidence / 'acceptance-v011' / phase, folder=True)
    contract, catalog = registry(), read_json(SCENARIOS)
    pins = {k: c[k] for k in PINS}
    manifest, selection = (_select(pins, evidence, tool, contract, catalog) if phase == 'pre'
                           else (None, dict(reason='FRESH_PUBLICATION', execute=c[phase], inherited={})))
    ids = selection['execute']
    files = set(ids)
    if phase == 'post':
        _published_identity(c)
        require(prerequisite and verify_distribution(c, folder / 'distribution') == digest,
                'Missing retained distribution')
        files.add('distribution')
    require({p.name for p in folder.iterdir()} == files, 'Missing or foreign scenario')
    cases = {x['id']: x for x in catalog['cases']}
    inputs = {k: canonical_sha(product.inventory(folder / k, cases[k], candidate=pins)) for k in ids}
    attached = {row['parent']: canonical_sha(product.inventory(folder / row['parent'] / 'r3', row))
                for row in catalog['subscenarios'] if row['parent'] in ids}
    if phase == 'post':
        pins.update(releaseId=c['releaseId'], assetIds=c['assetIds'])
        if c['deferred'] and ('notesSha256' in c or binding is not None):
            require(re.fullmatch('[a-f0-9]{64}', c.get('notesSha256', '')), 'Missing publication notes digest')
            pins['notesSha256'] = c['notesSha256']
        if binding is not None:
            require(re.fullmatch('sha256:[a-f0-9]{64}', c.get('reviewDigest', '')), 'Missing publication review')
            pins['reviewDigest'] = c['reviewDigest']
    return dict(schema='runtime-v011-e2e/v3', version=VERSION, mode=mode, runId=run_id, toolDigest=tool,
                sourceCommit=c['sourceCommit'], candidate=pins, distribution=digest, evidence=str(evidence),
                prerequisite=prerequisite, releaseAttempt=binding, contractDigest=canonical_sha(contract),
                inputs=inputs, subscenarioInputs=attached, dependencies=manifest, selection=selection)


class ReadbackRounds:
    """Append-only DEL-04 observations under the existing exclusive run lock."""
    LIMIT = 3
    CASE = 'runtime:DEL-04'
    RETRYABLE = (*product.AnonymousGET.TRANSIENT, 'INTERRUPTED')

    def __init__(self, record):
        self.record = record
        self.operation = 'e2e-' + hashlib.sha256(f'{record.run_id}:{self.CASE}'.encode()).hexdigest()[:48]
        self.intent = dict(case=self.CASE, operationId=self.operation)
        self.history = []
        for ordinal in range(1, self.LIMIT + 1):
            key = self.key(ordinal)
            attempt, result = record.intent(key), record.evidence(key)
            if attempt is None:
                require(result is None, 'Orphan DEL-04 round')
                continue
            require(record.intent(self.operation) == self.intent
                    and ordinal == len(self.history) + 1
                    and (not self.history or self.outcome in self.RETRYABLE)
                    and canonical_sha(attempt) == canonical_sha(self.marker(ordinal)), 'Invalid DEL-04 round')
            if result is not None:
                outcome = result['outcome']
                expected = dict(intent=attempt, outcome=outcome)
                if outcome == 'PASS':
                    require(re.fullmatch('sha256:[a-f0-9]{64}', result['observation']), 'Missing GET proof')
                    expected['observation'] = result['observation']
                else:
                    require(outcome in (*self.RETRYABLE, 'INVALID'), 'Unknown DEL-04 outcome')
                require(canonical_sha(result) == canonical_sha(expected), 'Invalid DEL-04 receipt')
            self.history.append(result)

    def key(self, ordinal):
        return self.operation + '-get-' + str(ordinal)

    @property
    def outcome(self):
        return self.history[-1]['outcome'] if self.history and self.history[-1] else None

    def marker(self, ordinal):
        return dict(self.intent, method='GET', authenticated=False, ordinal=ordinal,
                    previous=canonical_sha(self.history[-1]) if self.history else None)

    def recoverable(self):
        # A bare common intent, an unknown write or an unrelated pending effect
        # is never proof that the interrupted operation was read-only.
        if not self.history or len(self.history) >= self.LIMIT or self.record.pending_writes():
            return False
        expected = {self.operation: self.intent}
        if self.outcome is None:
            key = self.key(len(self.history))
            expected[key] = self.record.intent(key)
        elif self.outcome not in self.RETRYABLE:
            return False
        return (self.record.state() in (None, dict(cases={}, decision='RUNNING'))
                and self.record.pending_intents() == expected)

    def begin(self, operation):
        require(operation == self.operation and self.record.intent(operation) == self.intent
                and self.record.evidence(operation) is None, 'Wrong DEL-04 operation')
        if self.history:
            require(self.recoverable(), 'Unconfirmed DEL-04 recovery')
            if self.outcome is None:
                self.finish('INTERRUPTED')
        ordinal = len(self.history) + 1
        self.record.write_intent(self.key(ordinal), self.marker(ordinal))
        self.history.append(None)

    def finish(self, outcome, **proof):
        key = self.key(len(self.history))
        result = dict(intent=self.record.intent(key), outcome=outcome, **proof)
        self.record.write_evidence(key, result)
        self.history[-1] = result

    def bind(self, observed):
        require(self.outcome == 'PASS' and self.history[-1]['observation'] == canonical_sha(observed),
                'Unconfirmed DEL-04 observation')
        observed['readbackReceipt'] = canonical_sha(self.history[-1])
        return observed


class Verifier:
    def __init__(self, plan, record=None):
        self.plan = plan
        self.public = None
        self.rounds = ReadbackRounds(record) if plan['mode'] == 'published' else None
        self.resume_get = False
        self.base = Path(plan['evidence']) / 'acceptance-v011' / PHASE[plan['mode']]
        catalog = read_json(SCENARIOS)
        self.cases = {x['id']: x for x in catalog['cases']}
        self.attached = {x['parent']: x for x in catalog['subscenarios']}

    def read(self, key):
        if key == 'DEL-04':
            require(self.rounds.outcome == 'PASS', 'Missing completed DEL-04 round')
            return self.rounds.bind(self._readback(self._local()))
        if key == 'SELF-01':
            observed = self._production()
            require(observed['digest'] == self.plan['inputs'][key], 'Frozen SELF-01 drift')
            return observed
        observed = product.verify(self.cases[key], self.plan['candidate'], self.base / key)
        require(observed['digest'] == self.plan['inputs'][key], 'Observation drift')
        if key == 'HOST-02':
            # Recheck the frozen CLI receipt even when resuming directly at MCP activation.
            cli = self.read('HOST-01')
            require(observed.get('serviceDigest') and observed['serviceDigest'] == cli.get('serviceDigest'),
                    'CLI and MCP must use the same Runtime service')
        if key == 'PIPE-01':
            matrix = observed.get('projectReceipts')
            require(isinstance(matrix, dict) and set(matrix) == set(registry()['projectMatrix']) | {'isolation'}
                    and all(isinstance(v, str) and re.fullmatch('sha256:[0-9a-f]{64}', v) for v in matrix.values())
                    and len(set(matrix.values())) == 5, 'Missing or duplicate project matrix receipt')
            checks = observed.get('scenarioReceipts')
            require(isinstance(checks, dict) and set(checks) == set(product.PIPE.REQUIRED)
                    and all(isinstance(v, str) and re.fullmatch('sha256:[0-9a-f]{64}', v)
                            for v in checks.values())
                    and len(set(checks.values())) == 18, 'Missing or duplicate project pipeline proof')
        if key in product.SUBSCENARIOS:
            child = product.verify(self.attached[key], self.plan['candidate'], self.base / key / 'r3')
            require(child['caseId'] == 'R3-' + key and child['kind'] == 'live'
                    and child['digest'] == self.plan['subscenarioInputs'][key]
                    and child['parentDigest'] == observed['digest'], 'R3 evidence not bound to parent')
            observed['subscenario'] = child
        if key == 'AUTH-02':
            # Compare to the actual first call even after restart, never to a supplied baseline label.
            first = self.read('AUTH-01')['apiBindings']
            second = observed['apiBindings']
            require(len(first) == len(second) == 1, 'Missing API identity evidence')
            product.distinct(first[0], second[0])
        return observed

    def _production(self):
        return product.verify_local(self.cases['SELF-01'], self.plan['candidate'],
                                    self.base.parent / 'pre/SELF-01', tool=self.plan['toolDigest'])

    def _local(self):
        observed = product.verify_local(self.cases['DEL-04'], self.plan['candidate'], self.base / 'DEL-04')
        require(observed['digest'] == self.plan['inputs']['DEL-04'], 'DEL-04 observation drift')
        return observed

    def _readback(self, observed):
        # A completed receipt still gets a fresh live recheck on each report.
        # Reuse only within the same lock, never across attempts or invocations.
        docs = observed.pop('publishedDocuments')
        if self.public is None:
            self.public = public_readback(self.plan['candidate'], docs)
        # A long download or retry can straddle revocation or a rebind. Read the
        # original registration again after GET, never create a new acceptance.
        proof = self._production()['production']
        require(canonical_sha(proof) == canonical_sha(self.plan['prerequisite']['production'])
                and proof['applicationSha256'] == self.public['assets'][product.SELF.APP]['sha256'],
                'Lost SELF-01 continuity')
        observed['production'] = proof
        observed['publicReadback'] = self.public
        return observed

    def _observe_get(self, operation_id):
        failure = Observation(operation_id, 'FAIL', dict(caseId='DEL-04', reason='INVALID_EVIDENCE'))
        try:
            local = self._local()
        except (ValueError, RuntimeError, KeyError, TypeError, OSError, OverflowError):
            return failure
        self.rounds.begin(operation_id)
        try:
            observed = self._readback(local)
        except product.TransientGET as error:
            reason = str(error)
            if reason not in product.AnonymousGET.TRANSIENT:
                self.rounds.finish('INVALID')
                return failure
            self.rounds.finish(reason)
            # Leave the original immutable case intent open for observe(), never start().
            return Observation(operation_id, 'RUNNING', dict(reason=reason))
        except (ValueError, RuntimeError, KeyError, TypeError, OSError, OverflowError, IndexError):
            self.rounds.finish('INVALID')
            return failure
        except Exception:
            self.rounds.finish('INVALID')
            raise
        self.rounds.finish('PASS', observation=canonical_sha(observed))
        return Observation(operation_id, 'PASS', self.rounds.bind(observed), True)

    def start(self, case, operation_id):
        if case['id'] == 'DEL-04':
            return self._observe_get(operation_id)
        try:
            return Observation(operation_id, 'PASS', self.read(case['id']), True)
        except (ValueError, RuntimeError, KeyError, TypeError, OSError, OverflowError):
            return Observation(operation_id, 'FAIL', dict(caseId=case['id'], reason='INVALID_EVIDENCE'))

    def observe(self, operation_id):
        if self.resume_get and operation_id == self.rounds.operation:
            self.resume_get = False
            return self._observe_get(operation_id)
        return Observation(operation_id, 'UNKNOWN', dict(reason='UNCONFIRMED_OPERATION'))


def _unique_proof(proof, seen):
    refs = {proof['operation'], *proof['receipts']}
    require(len(refs) == 1 + len(proof['receipts']) and not seen.intersection(refs),
            'Reused operation or receipt')
    seen.update(refs)


def summarize(record, verifier):
    plan = verifier.plan
    phase = PHASE[plan['mode']]
    contract = registry()
    scope = _scope(plan['candidate'], contract)
    ids = scope[phase]
    rows = (record.state() or {}).get('cases', {})
    selection = plan['selection']
    inherited = selection['inherited']
    require(not scope['deferred'] or not inherited, 'Limited Preview requires fresh evidence')
    require(set(inherited) <= set(ids) and selection['execute'] == [key for key in ids if key not in inherited]
            and set(rows) <= {'runtime:' + key for key in selection['execute']}, 'Unregistered ledger entries')
    states, receipts, attached, seen = {}, {}, {}, set()
    pipeline, projects = {}, {}
    production = None
    checks = list(product.PIPE.REQUIRED) if 'PIPE-01' in ids else []
    required = scope['requiredSubscenarios'] if phase == 'pre' else []
    for key in ids:
        if key in inherited:
            _unique_proof(inherited[key], seen)
            states[key] = 'INHERITED'
            continue
        name = 'runtime:' + key
        row = rows.get(name, {})
        status = row.get('status', 'PENDING')
        states[key] = status
        if status == 'PASS':
            op = row['evidenceId']
            if key == 'DEL-04':
                require(op == verifier.rounds.operation, 'Wrong DEL-04 receipt identity')
            intent = dict(case=name, operationId=op)
            saved = record.evidence(op)
            raw = verifier.read(key)
            require(record.intent(op) == intent and canonical_sha(saved) == canonical_sha(dict(
                intent=intent, state='PASS', cleanupVerified=True, raw=raw)), 'Receipt changed: ' + key)
            if key == 'PIPE-01':
                pipeline = raw['scenarioReceipts']
                projects = raw['projectReceipts']
            if key in ('SELF-01', 'DEL-04'):
                production = raw['production']
            proofs = [raw]
            if key in required:
                proofs.append(raw['subscenario'])
                attached[key] = canonical_sha(raw['subscenario'])
            for proof in proofs:
                _unique_proof(proof, seen)
            receipts[key] = canonical_sha(saved)
    passed = len(receipts)
    covered = passed + len(inherited)
    complete = (covered == len(ids) and set(attached) == set(required)
                and set(pipeline) == set(checks) and bool(production))
    decision = 'PASS' if complete else 'INCOMPLETE'
    if any(states[key] not in ('PASS', 'PENDING') for key in selection['execute']):
        decision = 'FAIL'
    if record.pending_writes() or record.pending_intents():
        decision = 'BLOCKED'
    layers = contract['efficiencyPolicy']['layers']
    by_layer = {}
    for layer, cases in layers.items():
        if layer != 'L0':
            keys = set(cases).intersection(ids)
            by_layer[layer] = dict(required=len(keys), executed=len(keys.intersection(receipts)),
                                   inherited=len(keys.intersection(inherited)),
                                   pending=sum(states[k] == 'PENDING' for k in keys))
    return dict(runId=record.run_id, version=VERSION, mode=plan['mode'], phase=phase,
                sourceCommit=plan['sourceCommit'], planDigest=canonical_sha(plan),
                releaseBound=plan['releaseAttempt'] is not None, releaseAuthorized=False,
                required=len(ids), passed=passed, decision=decision, cases=states, receipts=receipts,
                deferred=scope['deferred'], **_disclosure(scope),
                selection=selection, executed=list(receipts), inherited=list(inherited), covered=covered,
                pending=[key for key in ids if states[key] == 'PENDING'], byLayer=by_layer,
                requiredSubscenarios=required, subscenarioReceipts=attached,
                pipelineScenarios=checks, pipelineReceipts=pipeline, projectReceipts=projects, production=production)


def dispatch(directory, run_id, action, mode, tool, *, c=None, evidence=None, binding=None, step=False):
    require(directory and directory.is_absolute() and directory.resolve() == directory
            and not directory.is_relative_to(ROOT), 'Private run root required')
    require(mode in PHASE and action in ('plan', 'run', 'resume', 'status', 'preflight', 'report'), 'Unknown operation')
    create = action == 'plan'
    with RunStore(directory / PHASE[mode], create=create).lock(run_id, create=create) as record:
        if not create:
            retained = record.frozen()
            if c is None:
                c, evidence = retained['candidate'], Path(retained['evidence'])
        require(c and evidence and not evidence.is_relative_to(directory)
                and not directory.is_relative_to(evidence), 'Keep private state and evidence separate')
        prerequisite = None
        if mode == 'published':
            previous = dispatch(directory, run_id, 'report', 'candidate', tool, c=c, evidence=evidence, binding=binding)
            require(previous['decision'] == 'PASS', 'Missing completed candidate acceptance')
            prerequisite = dict(reportDigest=canonical_sha(previous), production=previous['production'])
        plan = freeze(run_id, mode, c, tool, evidence, binding, prerequisite)
        if create:
            record.initialize(plan)
        require(canonical_sha(record.frozen()) == canonical_sha(plan), 'Wrong attempt or stale plan')
        verifier = Verifier(plan, record)
        if action in ('run', 'resume'):
            if action == 'run':
                require(record.state() is None and not record.pending_intents(), 'Use resume')
            before = summarize(record, verifier)
            require(before['decision'] != 'FAIL', 'Preserve the failed DEL-04 run' if mode == 'published'
                    else 'Preserve the failed run and plan a new attempt')
            if before['decision'] == 'BLOCKED':
                if not (action == 'resume' and binding is not None and verifier.rounds
                        and verifier.rounds.recoverable()):
                    return before  # Uncertain intent or incomplete write. Never redispatch.
                verifier.resume_get = True
            ids = plan['selection']['execute']
            cases = order_cases([dict(id=key, dependsOn=ids[i - 1:i] if i else []) for i, key in enumerate(ids)])
            recovering = action == 'resume'
            for case in cases:
                if case['id'] in before['receipts']:
                    continue
                state = execute_cases(record, 'runtime', [case], verifier)
                if step or state['decision'] != 'PASS':
                    break
                if recovering:
                    # A crash may leave an immutable receipt one step ahead of the ledger.
                    # Recheck that receipt against its native inputs before advancing.
                    require(case['id'] in summarize(record, verifier)['receipts'], 'Unconfirmed recovery')
                    recovering = False
            require(canonical_sha(plan) == canonical_sha(freeze(
                run_id, mode, c, tool, evidence, binding, prerequisite)), 'Inputs changed')
        return summarize(record, verifier)


def _release(mode, directory, run_id, c, tool, github_get, evidence, readonly, *, binding):
    require(binding is not None, 'Controller attempt required')
    args = dict(directory=directory, run_id=run_id, mode=mode, tool=tool, c=c, evidence=evidence, binding=binding)
    # initialize() checks the exact retained plan, including the controller's original nonce.
    # An initial intent can precede the plan. Only the locked DEL-04 adapter
    # can admit a pending GET round after the controller requalifies the attempt.
    report = dispatch(action='report' if readonly else 'plan', **args)
    if not readonly and (report['decision'] == 'INCOMPLETE'
                         or mode == 'published' and report['decision'] == 'BLOCKED'):
        report = dispatch(action='resume', **args)
    require(report['decision'] == 'PASS' and report['releaseBound'], 'Incomplete ' + mode + ' evidence')
    return canonical_sha(report)


def candidate(*args, **kwargs):
    return _release('candidate', *args, **kwargs)


def published(*args, **kwargs):
    return _release('published', *args, **kwargs)


def cli(argv, tool_digest):
    parser = argparse.ArgumentParser(prog='e2e', allow_abbrev=False)
    parser.add_argument('--version', choices=[VERSION], required=True)
    parser.add_argument('--run-root', type=Path)
    parser.add_argument('action', choices=['version-status', 'select', 'plan', 'run', 'resume', 'status',
                                          'preflight', 'report'])
    parser.add_argument('run_id', nargs='?')
    parser.add_argument('--mode', choices=list(PHASE), default='candidate')
    parser.add_argument('--binding', type=Path)
    parser.add_argument('--evidence-dir', type=Path)
    parser.add_argument('--step', action='store_true')
    args = parser.parse_args(argv)
    contract = registry()
    if args.action == 'version-status':
        return dict(active=VERSION, historical=['0.9.0', '0.10.0'], pre=contract['pre'], post=contract['post'],
                    deferred=[], limitedPreview=limited_profile(contract), automatedCard=automated_route(contract),
                    revision=contract['revision'],
                    executionRoutes=contract['executionRoutes'],
                    requiredSubscenarios=contract['requiredSubscenarios'], modelAccess=contract['modelAccess'],
                    serviceIndependence=contract['serviceIndependence'],
                    pipelineScenarios=contract['pipelineScenarios'], projectMatrix=contract['projectMatrix'],
                    crossProjectIsolation=contract['crossProjectIsolation'], adapterOnlyPolicy=contract['adapterOnlyPolicy'],
                    selfProduction=contract['selfProduction'], efficiencyPolicy=contract['efficiencyPolicy'],
                    releaseAuthorized=False,
                    productAcceptance='NOT_EVALUATED')
    if args.action == 'select':
        require(args.binding and args.evidence_dir and args.mode == 'candidate' and not args.run_id
                and not args.run_root and not args.step, 'Select requires only a candidate binding and evidence root')
        c = read_json(product.private(args.binding))
        evidence = product.private(args.evidence_dir, folder=True)
        verify_distribution(c, evidence / ('source-ci-%d' % c['runId']) / 'distribution')
        pins = {k: c[k] for k in PINS}
        scope = _scope(c, contract)
        _, selection = _select(pins, evidence, tool_digest, contract, read_json(SCENARIOS))
        return dict(scope='planning-only', version=VERSION, sourceCommit=c['sourceCommit'],
                    required=len(c['pre']), selection=selection, requiredSubscenarios=scope['requiredSubscenarios'],
                    deferred=scope['deferred'], productAcceptance='NOT_EVALUATED', releaseAuthorized=False,
                    **(_disclosure(scope) or dict(formalAcceptance=False)))
    require(args.run_id and args.run_root, 'Specify --run-root and run ID')
    require(not args.step or args.action in ('run', 'resume'), 'Step only during run or resume')
    require(bool(args.binding) == bool(args.evidence_dir) == (args.action == 'plan'),
            'Specify --binding and --evidence-dir only for plan')
    c = read_json(product.private(args.binding)) if args.binding else None
    result = dispatch(args.run_root, args.run_id, args.action, args.mode, tool_digest,
                      c=c, evidence=args.evidence_dir, step=args.step)
    if result['decision'] in ('FAIL', 'BLOCKED') or (args.action == 'report' and result['decision'] != 'PASS'):
        result['state'] = 'BLOCKED'
    return result
