"""Read-only PIPE-01 acceptance for the v0.11 candidate.

No project selection logic is run here. Each verifier compares a retained project
plan, adapter observations, an independent isolated ledger and Runtime's audit.
The public Python controller must be a declared bin or export
in the original npm distribution. Never import or execute any submitted member.
Origin authentication and review of the redacted captures remain operator work.
"""
from __future__ import annotations

import hashlib
import importlib.util
from copy import deepcopy
from pathlib import Path
import json
import re
import tarfile

from common.sandbox import read_json, require, sha256, unique_keys
from common.store import canonical_sha

def _matrix_module():
    path = Path(__file__).with_name('project-matrix.py')
    require(path.is_file() and path.resolve() == path, 'Missing project matrix verifier')
    spec = importlib.util.spec_from_file_location('runtime_v011_matrix', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


matrix = _matrix_module()
REQUIRED = tuple(f'EQ-{n:02d}' for n in range(1, 19))
SCENARIOS = 'sha256:abf5b65cc615ff70fd21985c058774550fe8e10c14c2fc9c96a5cf77809b41bc'
PINS = ('version', 'tag', 'repository', 'repositoryId', 'workflow', 'sourceCommit', 'runId', 'attempt',
        'artifactId', 'artifactSha256', 'files', 'conclusion', 'pre', 'post', 'deferred')
PARENT = ('native.json', 'audit.json')
ORIGINS = {'plan': 'project-adapter', 'request': 'runtime-public-python', 'native': 'project-adapter',
           'ledger': 'isolated-external-ledger', 'audit': 'runtime-audit'}
STATES = ('waiting', 'running', 'failed', 'recovering', 'completed')
NATIVE = dict(project='DataRig', controller='public-python', adapter='executable',
              controllerEntry=':id', controllerSha256=':sha', adapterSha256=':sha', candidateSha256=':sha')
SAFETY = dict(source='isolated-execution', external='isolated-ledger', productionWrites=0,
              databaseConnections=0, paidCalls=0, skipped=0)
CLEANUP = dict(pendingOperations=0, openResources=0, unownedDeletions=0)

# Reviewed DataRig maintenance tools and native classifier output. Replace only
# the two Git IDs in each pair of intent reports after checking every use.
DOC_MANIFESTS = ('base.manifest.json', 'generated.manifest.json')
DOC_TOOLS = {
    'tools/governance/build_manifest.py': 'e275375f22ecd22608985347b1968133c623ed3a16314e35b0cafdde0cfcfceb',
    'tools/gitlab/release_maintenance.py': '8cbf0be8d0975236b49821ff4b3fbe87da6eb8e59fbd339745eee4f4f7caf688',
    'tools/gitlab/release_lifecycle.py': '461f1806eb9d1d643183ed90e0ea730b4df3b661a52f4c2d5fcf8f815fc172be',
    'tools/governance/verify.py': '91e6649d97742c420b09b7689e742c473f181a320daf7aed934e0fe3bf3e37c8',
    'tools/docs/audit_docs.py': '154a91792efd5c22d08b1276582324180e3d0f7cf0b2f8a0310ec4725da6bd8b',
    'datarig-engine/release/bin/test-ci-automation-contract.py':
        '085be40cc2685d6bbb1f4322f6c9fb2b10b378be6198da07584b27be656aa107',
}
DOC_ROUTES = {'single': 'c4f248c3ce673cdcfcaf611e3d0b2d78b777f50bfed350f2091b47328dcca6bc',
              'derived': '180f2984e87d509e7d86c934dc65d467a429d8e1a5ad1b009423984259bb12b9'}


def digest(value):
    return canonical_sha(value)[7:]


def exact(actual, expected, reason='Unexpected PIPE-01 evidence'):
    # Canonical comparison also distinguishes 0/1, false/true and floating-point counts.
    require(canonical_sha(dict(value=actual)) == canonical_sha(dict(value=expected)), reason)


def fields(value, names):
    require(isinstance(value, dict) and set(value) == set(names.split()), 'Missing or extra PIPE-01 fields')


def identifier(value):
    from product_v011 import matches
    require(matches(value, ':id', {}) and value.casefold() not in
            ('skip', 'simulator', 'simulation', 'synthetic', 'fixture', 'stub', 'fake'), 'Invalid identity')
    return value


def ids(values):
    require(isinstance(values, list) and values and len({identifier(v) for v in values}) == len(values),
            'Empty or duplicate identities')
    return set(values)


def sha(value):
    require(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value), 'Invalid evidence SHA-256')
    return value


def count(value, minimum=0):
    require(type(value) is int and value >= minimum, 'Invalid count')
    return value


def validate_case(case):
    require(case['id'] == 'PIPE-01' and case['phase'] == 'pre' and case['kind'] == 'live'
            and case['origin'] == 'project-adapter' and case['evidence'] == list(PARENT)
            and case['required'] == list(REQUIRED) and [row['id'] for row in case['scenarios']] == list(REQUIRED)
            and canonical_sha(dict(scenarios=case['scenarios'])) == SCENARIOS, 'PIPE-01 review drift')
    exact(case['native'], NATIVE)
    exact(case['audit'], SAFETY)


def inventory(folder, case):
    from product_v011 import MAX_CAPTURE, private
    validate_case(case)
    pins = {}

    def collect(directory, files, children=()):
        private(directory, folder=True)
        require({p.name for p in directory.iterdir()} == set(files) | set(children), 'PIPE-01 inventory mismatch')
        for name in files:
            path = private(directory / name)
            limit = 512 * 1024 if name in DOC_MANIFESTS else 65536
            require(0 < path.stat().st_size <= (MAX_CAPTURE if name.endswith('.png') else limit),
                    'Invalid PIPE-01 input size')
            pins[str(path.relative_to(folder))] = sha256(path)

    collect(folder, PARENT, (*REQUIRED, 'matrix'))
    pins.update(matrix.inventory(folder))
    for key in REQUIRED:
        names = [name + '.json' for name in ORIGINS]
        if key == 'EQ-03':
            names.extend(DOC_MANIFESTS)
        if key == 'EQ-17':
            names.append('history.json')
        if key == 'EQ-18':
            names += [s + '.png' for s in STATES]
        collect(folder / key, names)
    return pins


def verify_controller_member(folder, candidate, facts):
    """Match the observed executable to the runner's pinned source-CI archive."""
    entry = facts['controllerEntry']
    identifier(entry)
    name = 'evopilot-next-runtime-0.11.0.tgz'
    path = folder.parents[2] / ('source-ci-%d' % candidate['runId']) / 'distribution' / name
    pin = candidate['files'][name]
    require(path.is_file() and path.resolve() == path and path.stat().st_nlink == 1
            and path.stat().st_size == pin['bytes'] and sha256(path)[7:] == pin['sha256'],
            'Missing original Runtime package')
    manifest, members, seen = None, {}, set()
    try:
        with tarfile.open(path, 'r|gz') as archive:
            for item in archive:
                require(item.name not in seen and item.isfile() and item.name.startswith('package/')
                        and not set(item.name.split('/')).intersection(('', '.', '..')),
                        'Ambiguous Runtime package member')
                seen.add(item.name)
                if item.name == 'package/package.json':
                    require(item.size <= 1024 * 1024, 'Oversized package manifest')
                    manifest = json.loads(archive.extractfile(item).read(), object_pairs_hook=unique_keys)
                elif item.size and (item.name.endswith('.py') or item.mode & 0o111):
                    stream = archive.extractfile(item)
                    start = stream.read(256)
                    if item.name.endswith('.py') or re.match(rb'#![^\n]*\bpython[0-9.]*\b', start):
                        content = hashlib.sha256(start)
                        for chunk in iter(lambda: stream.read(65536), b''):
                            content.update(chunk)
                        members[item.name] = content.hexdigest()
    except (tarfile.TarError, EOFError) as error:
        raise ValueError('Invalid Runtime package') from error
    require(isinstance(manifest, dict) and manifest.get('name') == '@evopilot-next/runtime'
            and manifest.get('version') == candidate['version'], 'Unexpected Runtime package')
    public = [manifest[k][key] for k, key in (('bin', entry), ('exports', './' + entry))
              if isinstance(manifest.get(k), dict) and key in manifest[k]]
    require(len(public) == 1 and isinstance(public[0], str)
            and members.get('package/' + public[0].removeprefix('./')) == facts['controllerSha256']
            and sha256(path)[7:] == pin['sha256'], 'Missing or mismatched public Python controller')


def _envelope(row, expected, subject, identities, files=None):
    from product_v011 import HEADER, timestamp
    keys = HEADER | set(subject)
    if files is not None:
        keys |= {'files', 'cleanup'}
        exact(row['files'], {k: v for k, v in files.items() if k != 'audit.json'}, 'Unbound PIPE-01 files')
        exact(row['cleanup'], CLEANUP, 'Unresolved PIPE-01 cleanup')
    require(set(row) == keys and isinstance(row['facts'], dict), 'Invalid PIPE-01 envelope')
    exact({k: row[k] for k in subject}, subject, 'Wrong PIPE-01 observation subject')
    exact((row['schema'], row['origin']), expected, 'Wrong PIPE-01 provenance')
    identities.append(identifier(row['receiptId']))
    return timestamp(row['capturedAt'])


def _subject(native, candidate, key):
    return dict(caseId=key, version=candidate['version'], sourceCommit=candidate['sourceCommit'],
                artifactSha256=candidate['artifactSha256'], kind='live',
                hostId=identifier(native['hostId']), instanceId=identifier(native['instanceId']),
                operationId=identifier(native['operationId']))


def _scenario(directory, scenario, pins, candidate, parent, identities, closed):
    key = scenario['id']
    rows = {k: read_json(directory / (k + '.json')) for k in ORIGINS}
    route = parent['facts']
    subject = dict(_subject(rows['native'], candidate, key), parentOperationId=parent['operationId'],
                   candidateSha256=route['candidateSha256'], scenarioSha256=digest(scenario))
    identities.append(subject['operationId'])
    times = {k: _envelope(rows[k], ('runtime-v011-pipeline-' + k + '/v1', origin), subject, identities,
                          pins if k == 'audit' else None) for k, origin in ORIGINS.items()}
    require(times['plan'] <= times['request'] <= min(times['native'], times['ledger'])
            and max(times['native'], times['ledger']) <= times['audit'] <= closed, 'Out-of-order evidence')
    plan, request, native, ledger, audit = (rows[k]['facts'] for k in ORIGINS)
    run, request_id = identifier(request['runId']), identifier(request['requestId'])
    identities.extend((run, request_id))
    exact(request, dict(runId=run, requestId=request_id, planSha256=pins['plan.json'][7:],
                        project='DataRig', controllerEntry=route['controllerEntry'],
                        controllerSha256=route['controllerSha256'], adapterSha256=route['adapterSha256']))
    binding = dict(runId=run, requestSha256=pins['request.json'][7:])
    controller, adapter = count(audit['controllerPid'], 1), count(native['adapterPid'], 1)
    require(controller != adapter, 'Independent adapter execution required')
    exact(native, dict(binding, adapterPid=adapter, adapterSha256=route['adapterSha256'],
                       observations=native['observations']))
    exact(ledger, dict(binding, environment='isolated', effects=ledger['effects']))
    exact(audit, dict(binding, **SAFETY, controllerPid=controller, adapterPid=adapter,
                      controllerSha256=route['controllerSha256'], adapterSha256=route['adapterSha256'],
                      requestId=request_id, observations=audit['observations']))
    if key == 'EQ-03':
        documentation_manifest(directory, pins, plan['project'])
        identities.extend(documentation(plan, native['observations'], ledger['effects'], audit['observations']))
        return
    if key == 'EQ-17':
        identities.extend(history_report(directory / 'history.json', pins['history.json'][7:], plan, ledger['effects']))
    if key == 'EQ-18':
        from product_v011 import check_capture
        for state in STATES:
            check_capture(directory / (state + '.png'))
        captures = {s: pins[s + '.png'][7:] for s in STATES}
        require(len(set(captures.values())) == len(STATES), 'Reused monitor screenshot')
        exact(native['observations'].pop('screenshots'), captures)
    CHECKS[key](plan, native['observations'], ledger['effects'], audit['observations'])


def verify_pipeline(folder, candidate, case):
    from product_v011 import check_facts
    pins = inventory(folder, case)
    native, audit = (read_json(folder / name) for name in PARENT)
    subject = _subject(native, candidate, case['id'])
    identities = [subject['operationId']]
    stamp = _envelope(native, ('runtime-v011-observation/v1', case['origin']), subject, identities)
    closed = _envelope(audit, ('runtime-v011-audit/v1', 'runtime-audit'), subject, identities, pins)
    require(stamp <= closed, 'Parent audit precedes native evidence')
    check_facts(case, candidate, subject['instanceId'], native['facts'], audit['facts'])
    route = native['facts']
    require(route['candidateSha256'] == digest({k: candidate[k] for k in PINS})
            and route['controllerSha256'] != route['adapterSha256'], 'Wrong candidate or executor')
    verify_controller_member(folder, candidate, route)
    receipts = {}
    for scenario in case['scenarios']:
        key = scenario['id']
        files = {k.split('/', 1)[1]: v for k, v in pins.items() if k.startswith(key + '/')}
        try:
            _scenario(folder / key, scenario, files, candidate, native, identities, closed)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, RecursionError) as error:
            raise ValueError('Invalid PIPE-01 evidence for ' + key) from error
        receipts[key] = canonical_sha(files)
    matrix_proofs = matrix.verify(folder, candidate, route, identities)
    require(len(set(identities)) == len(identities) and len(set(receipts.values())) == len(REQUIRED),
            'Reused operation, run, request or receipt')
    require(pins == inventory(folder, case), 'PIPE-01 evidence drift')
    return dict(caseId='PIPE-01', kind='live', digest=canonical_sha(pins), apiBindings=[],
                operation=canonical_sha(dict(id=subject['operationId'])),
                receipts=[canonical_sha(dict(id=i)) for i in identities[1:]], scenarioReceipts=receipts,
                projectReceipts=matrix_proofs)


# All checks consume (project plan, adapter result, external ledger, Runtime audit).
def lifecycle(p, n, ledger, a):
    fields(p, 'stages subject grants deliverables')
    exact(p['stages'], ['local', 'branch-ci', 'candidate', 'acceptance', 'merge', 'promote', 'readback', 'cleanup'])
    subject, delivered = p['subject'], p['deliverables']
    fields(subject, 'branch sourceCommit target build candidate')
    ids([subject['branch'], subject['target']])
    identifier(subject['build'])
    require(re.fullmatch('[0-9a-f]{40}', subject['sourceCommit']) and isinstance(delivered, dict)
            and sha(subject['candidate']) == delivered['candidate'], 'Missing protected branch or tested artifact')
    for name, value in delivered.items():
        identifier(name)
        sha(value)
    # Freeze each distinct decision subject, then recompute it from the actual protected objects.
    branch = dict(branch=subject['branch'], sourceCommit=subject['sourceCommit'])
    grants = {'branch-ci': digest(dict(action='branch-ci', **branch)),
              'merge': digest(dict(action='merge', **subject)),
              'promote': digest(dict(action='promote', **subject, manifest=delivered))}
    exact(p['grants'], grants)
    exact(n, dict(stages=p['stages'], subject=subject, delivered=delivered))
    exact(ledger, dict(protected=branch, merged=subject, published=delivered, unauthorized=[]))
    exact(a, dict(approvals=grants, denials={k: 'MISSING_APPROVAL' for k in grants},
                  events=['local', 'approve-branch-ci', 'branch-ci', 'candidate', 'acceptance',
                          'approve-merge', 'merge', 'approve-promote', 'promote', 'readback', 'cleanup']))

def business(p, n, ledger, a):
    fields(p, 'contractSha256 validatorSha256')
    for value in p.values():
        sha(value)
    results = dict(normal=dict(route='intelligent', outcome='PASS'),
                   degraded=dict(route='fallback', outcome='FAIL'))
    exact(ledger, dict(p, direct=results))
    exact(n, dict(p, controlled=results))
    exact(a, dict(comparison=digest(results), differences=[]))


def compare_runs(p, n, ledger, a, variants):
    """Use the project's variable job sets. Count actual dispatches, effects and intervention events."""
    plans = p['plans']
    for group in (plans, n, ledger, a):
        fields(group, variants)
    context = {k: sha(p[k]) for k in ('input', 'tool', 'environment')}
    for name, jobs in plans.items():
        ids(jobs)
        result, observed = n[name], ledger[name]
        fields(result, 'dispatched failed')
        exact(result['dispatched'], jobs)
        if result['failed'] != []:
            require(ids(result['failed']) <= set(jobs), 'Failure outside dispatch')
        fields(observed, 'jobs calls interventions')
        exact(observed['jobs'], jobs)
        calls, humans = observed['calls'], observed['interventions']
        for events in (calls, humans):
            if events != []:
                ids(events)
        metrics = a[name]
        start, end = count(metrics['startMs']), count(metrics['endMs'])
        require(start < end, 'Inconsistent interval')
        exact(metrics, dict(context, jobs=len(jobs), externalCalls=len(calls), humanInterventions=len(humans),
                            startMs=start, endMs=end, durationMs=end-start, resultSha256=digest(result)))
    return plans


def delivery_proofs(p, n, ledger, audit, variants):
    # The project declares artifact names and approval subjects. Recompute each
    # delivered set and require identical obligations for all runs of one intent.
    fields(p['delivery'], variants)
    reference = p['delivery']['baseline']
    for name, obligations in p['delivery'].items():
        fields(obligations, 'approvals artifacts')
        approvals, artifacts = obligations['approvals'], obligations['artifacts']
        require(isinstance(approvals, dict) and isinstance(artifacts, dict) and artifacts, 'Missing obligations')
        for group in (approvals, artifacts):
            for key, value in group.items():
                identifier(key)
                sha(value)
        if name != 'release':
            exact(obligations, reference, 'Weakened project obligations')
        exact(n[name].pop('artifacts'), artifacts, 'Changed adapter artifact')
        exact(ledger[name].pop('delivery'), obligations, 'Observed delivery drift')
        exact(audit[name].pop('approvals'), approvals, 'Missing required approval')


def documentation_manifest(directory, pins, project):
    """Reconstruct the only allowed projection without executing submitted tools or argv."""
    base, generated = (directory / name for name in DOC_MANIFESTS)
    change = project['change']
    readme, manifest = change['fullDiff']
    exact([manifest['before'], manifest['after']], [pins[name][7:] for name in DOC_MANIFESTS])
    source = read_json(base)

    def encode():
        return (json.dumps(source, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8')

    require(source['schema'] == 'datarig-governance-kernel/v1' and source['project'] == 'datarig'
            and source['authority'] == 'REPOSITORY_PRODUCT_FACT_SOURCE_NO_OPERATION_AUTHORITY'
            and re.fullmatch('[0-9a-f]{40}', source['sourceCommit']) and encode() == base.read_bytes(),
            'Invalid source manifest')
    entries = {row['path']: row for row in source['entries']}
    require(len(entries) == len(source['entries']), 'Duplicate governed path')
    for path, pin in DOC_TOOLS.items():
        require(entries[path]['sha256'] == 'sha256:' + pin, 'Unreviewed maintenance tool')
    for test in project['selection']:
        require(entries[test['path']]['sha256'] == 'sha256:' + test['sha256']
                and entries[test['path']]['lifecycle'] == 'CURRENT', 'Unbound offline test')
    row = entries['README.md']
    exact(row, dict(path='README.md', sha256='sha256:' + readme['before'], lifecycle='CURRENT',
                    owner='repository-maintainer'))
    # Preserve every other byte, including entry order, owners and protected inventories.
    source['sourceCommit'] = change['single']
    row['sha256'] = 'sha256:' + readme['after']
    require(encode() == generated.read_bytes(), 'Manifest is not the exact README projection')


def documentation_routes(project):
    fields(project, 'change selection single derived')
    change = project['change']
    fields(change, 'base single derived originalDiff fullDiff')
    commits = [change[k] for k in ('base', 'single', 'derived')]
    require(len(set(commits)) == 3 and all(re.fullmatch('[0-9a-f]{40}', c) for c in commits), 'Invalid Git range')
    readme, manifest = change['fullDiff']
    exact(change['originalDiff'], [readme])
    for row, path in zip((readme, manifest), ('README.md', 'governance/manifest.v1.yaml')):
        require(sha(row['before']) != sha(row['after']), 'No change in Git diff')
        exact(row, dict(path=path, status='M', mode='100644', before=row['before'], after=row['after']))
    for variant, pin in DOC_ROUTES.items():
        reports = deepcopy(project[variant])
        head = change[variant]
        for report in reports.values():
            exact([report['baseCommit'], report['headCommit']], [change['base'], head])
            report.update(baseCommit='BASE', headCommit='HEAD')
        plan = reports['repository-only']
        argv = plan['checks'][1]['argv']
        exact([argv[-2], plan['branchReadback']['expectedCommit']], [head, head])
        argv[-2] = plan['branchReadback']['expectedCommit'] = 'HEAD'
        require(reports['release']['decision'] == 'FORMAL_RELEASE_REQUIRED' and digest(reports) == pin,
                'Unrecognized native maintenance or release plan')
    selection = project['selection']
    ids([row['id'] for row in selection])
    require(len({(row['path'], row['suite']) for row in selection}) == len(selection), 'Duplicate offline selection')
    for row in selection:
        fields(row, 'id path suite sha256')
        sha(row['sha256'])
        require(re.fullmatch(r'(?:tools/(?:docs|gitlab)/test_[\w-]+|test/ci/[\w-]+)\.py', row['path'])
                and re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', row['suite']),
                'Expected a resolved offline project test')
    return change


def documentation_coverage(project, docs, plans, observed):
    """Check separate original and controlled receipts, including concrete selected tests."""
    fields(observed, 'generation direct controlled baseline release')
    change = project['change']
    readme, manifest = change['fullDiff']
    receipts = []

    def receipt(record):
        receipts.append(identifier(record['receiptId']))
        return receipts[-1]

    require(isinstance(observed['generation'], list) and len(observed['generation']) == 2,
            'Expected generation and independent regeneration')
    for build in observed['generation']:
        exact(build, dict(receiptId=receipt(build), sourceCommit=change['single'], input=manifest['before'],
                          output=manifest['after'], tool=DOC_TOOLS['tools/governance/build_manifest.py'], exitCode=0))

    def executed(record, job, head, spec, **result):
        expected = dict(receiptId=receipt(record), job=job, head=head, specification=digest(spec), exitCode=0,
                        status='EXECUTED', outputSha256=sha(record['outputSha256']))
        expected.update(result)
        exact(record, expected, 'Unverified project job')

    for variant in ('baseline', 'release'):
        records = observed[variant]
        exact([row['job'] for row in records], plans[variant])
        for row in records:
            executed(row, row['job'], change['derived'], dict(job=row['job'], intent=variant))

    for route in ('direct', 'controlled'):
        fields(observed[route], 'single derived')
        for variant, results in observed[route].items():
            plan = project[variant]['repository-only']
            head, checks = change[variant], plan['checks']
            jobs = [checks[0]['id'], docs['check']]
            files = {'README.md': readme['after']}
            if variant == 'derived':
                jobs.extend(item['id'] for item in project['selection'])
                jobs.append(checks[3]['id'])
                files[manifest['path']] = manifest['after']
            jobs.append(docs['readback'])
            exact([record['job'] for record in results], jobs, 'Incomplete project coverage')
            stale = dict(exitCode=1, reasons=['stale governed digest: README.md']) if variant == 'single' else {}
            executed(results[0], jobs[0], head, checks[0], **stale)
            executed(results[1], docs['check'], head, checks[1])
            if variant == 'derived':
                exact(plans['maintenance'], jobs, 'Missing or extra maintenance dispatch')
                for entry, target in zip(results[2:-2], project['selection']):
                    executed(entry, target['id'], head, dict(rule=checks[2], target=target),
                             tests=count(entry['tests'], 1), skipped=0)
                executed(results[-2], jobs[-2], head, checks[3])
            readback = plan['branchReadback']
            branches = {branch: dict(commit=head, files=files) for branch in readback['branches']}
            executed(results[-1], docs['readback'], head, readback, branches=branches)
    exact([r['tests'] for r in observed['direct']['derived'][2:-2]],
          [r['tests'] for r in observed['controlled']['derived'][2:-2]], 'Changed offline test coverage')
    ids(receipts)
    return receipts


def documentation(p, n, ledger, a):
    fields(p, 'input tool environment plans paths packaged obligations delivery project')
    exact(p['paths'], ['README.md'])
    exact(p['packaged'], False)
    change = documentation_routes(p['project'])
    exact([p['input'], p['tool']], [digest(change), digest(DOC_TOOLS)])
    observed = n['maintenance'].pop('coverage')
    effects = ledger['maintenance']
    exact(effects.pop('coverage'), observed, 'Ledger differs from native maintenance receipts')
    exact(effects.pop('projectSha256'), digest(p['project']))
    for key in ('builds', 'productE2E', 'databases', 'reused'):
        exact(effects.pop(key), [])
    exact(a['maintenance'].pop('coverageSha256'), digest(observed))
    delivery_proofs(p, n, ledger, a, 'baseline maintenance release')
    plans = compare_runs(p, n, ledger, a, 'baseline maintenance release')
    rules = p['obligations']
    fields(rules, 'maintenance release')
    fields(rules['maintenance'], 'check readback')
    docs = rules['maintenance']
    release = ids(rules['release'])
    require(set(plans['maintenance']) < set(plans['baseline'])
            and release <= set(plans['release']) and release - set(plans['maintenance'])
            and p['delivery']['release']['approvals']
            and ledger['maintenance']['calls'] == [docs['readback']]
            and all(v['failed'] == [] for v in n.values()), 'Invalid maintenance or release path')
    return documentation_coverage(p['project'], docs, plans, observed)


def component(p, n, ledger, a):
    fields(p, 'input tool environment plans policies component impact knownFailures delivery')
    delivery_proofs(p, n, ledger, a, 'baseline selected alternate')
    plans = compare_runs(p, n, ledger, a, 'baseline selected alternate')
    fields(p['policies'], 'selected alternate')
    require(len({sha(v) for v in p['policies'].values()}) == 2, 'Expected distinct project policies')
    component_id = identifier(p['component'])
    fields(p['impact'], component_id)
    require(ids(p['impact'][component_id]) == set(plans['selected']) < set(plans['baseline'])
            and set(plans['selected']) != set(plans['alternate']) and set(plans['alternate']) <= set(plans['baseline']),
            'Unexpected project selection')
    expected = set() if p['knownFailures'] == [] else ids(p['knownFailures'])
    for result in n.values():
        require(expected == set(result['failed']), 'Failure set differs from the frozen reference')


def shared(p, n, ledger, a):
    fields(p, 'changed dependents selected fallback full')
    graph, reached, pending = p['dependents'], set(), [identifier(p['changed'])]
    require(isinstance(graph, dict), 'Missing dependency graph')
    while pending:
        item = pending.pop()
        if item not in reached:
            reached.add(item)
            if item in graph:
                pending.extend(ids(graph[item]))
    jobs = ids(p['selected'])
    require(len(reached - set(graph)) >= 2 and reached - set(graph) <= jobs <= ids(p['full']),
            'Uncovered transitive targets')
    require(p['fallback'] in ('full', 'block'), 'Unknown dependency fallback')
    runs = dict(shared=p['selected'], unresolved=p['full'] if p['fallback'] == 'full' else [])
    exact(n, runs)
    exact(ledger, runs)
    exact(a, dict(dependency='MISSING', decision=p['fallback'], dispatchSha256=digest(runs)))


def added(p, n, ledger, a):
    fields(p, 'previous required omitted')
    require(ids(p['previous']) < ids(p['required']) and identifier(p['omitted']) in
            set(p['required']) - set(p['previous']), 'Expected a new requirement')
    missing = [j for j in p['required'] if j != p['omitted']]
    exact(n, dict(valid=p['required'], incompletePlan=missing, incompleteResults=missing))
    exact(ledger, dict(valid=p['required'], incompletePlan=[], incompleteResults=p['required']))
    exact(a, dict(frozen=digest(p), incompletePlan='MISSING_REQUIRED', incompleteResults='MISSING_RESULT'))


def original(source):
    fields(source, 'project package receipt jobs expires cleanup')
    exact(source['project'], 'DataRig')
    sha(source['package'])
    identifier(source['receipt'])
    ids(source['jobs'])
    count(source['expires'], 1)
    exact(source['cleanup'], 'CLEAN')
    return digest(source)


def reuse(p, n, ledger, a):
    fields(p, 'candidate sealed run reused at')
    fields(ledger, 'source builds databaseAfterFreeze jobs')
    source = ledger['source']
    require(p['sealed'] == original(source) and p['candidate'] == source['package']
            and count(p['at']) < source['expires'] and ids(p['reused']) == set(source['jobs'])
            and ids(p['run']).isdisjoint(p['reused']), 'Ineligible source')
    exact(n, dict(executed=p['run'], referenced=p['reused'], sourceReceipt=source['receipt']))
    exact(ledger, dict(source=source, builds=[], databaseAfterFreeze=[], jobs=p['run']))
    exact(a, dict(sealed=p['sealed'], candidate=p['candidate'], differences=[]))


def invalid_reuse(p, n, ledger, a):
    fields(p, 'at candidate')
    source = ledger['source']
    require(p['candidate'] == source['package'] and 0 < count(p['at']) < count(source['expires']),
            'Invalid reuse reference')
    seal = original(source)
    exact(ledger, dict(source=source, jobs=[], database=[], rebuilds=[]))
    fields(n, 'project package expired cleanup tampered missing')
    require(identifier(n['project']['project']) != source['project']
            and sha(n['package']['package']) != source['package']
            and count(n['expired']['expires']) <= p['at']
            and sha(n['tampered']['seal']) != seal, 'Missing invalid reuse attempts')
    exact(n, dict(project=dict(source, project=n['project']['project']),
                  package=dict(source, package=n['package']['package']),
                  expired=dict(source, expires=n['expired']['expires']), cleanup=dict(source, cleanup='UNKNOWN'),
                  tampered=dict(source, seal=n['tampered']['seal']), missing=dict(source, receipt=None)))
    reasons = dict(project='WRONG_PROJECT', package='WRONG_PACKAGE', expired='EXPIRED',
                   cleanup='UNKNOWN_CLEANUP', tampered='TAMPERED', missing='MISSING_RECEIPT')
    exact(a, dict(original=seal, rejected={k: dict(attempt=digest(v), reason=reasons[k]) for k, v in n.items()}))


def disconnect(p, n, ledger, a):
    fields(p, 'python host clients')
    ids([p['python'], p['host']])
    require(len(ids(p['clients'])) == 2, 'Expected a fresh client')
    pid = count(n['pid'], 1)
    exact(n, dict(pid=pid, offline=[p['python'], 'COMPLETED'], waiting=p['host'], resumed=p['host']))
    exact(ledger, dict(pythonProcesses=[pid], modelCalls=[], jobs=[p['python'], p['host']]))
    exact(a, dict(disconnected=p['clients'][0], reconnected=p['clients'][1],
                  events=['AUTHORIZED', 'DISCONNECT', 'PYTHON_COMPLETED', 'HOST_WAIT', 'RESUME']))


def restart(p, n, ledger, a):
    fields(p, 'pipeline finished remaining')
    pipeline = identifier(p['pipeline'])
    ids(p['finished'] + p['remaining'])
    require(p['finished'] and p['remaining'] and len(ids(a['boots'])) == 2, 'Incomplete restart')
    cursor = count(a['checkpoint'], 1)
    exact(n, dict(before=pipeline, state='RUNNING', reconciled=pipeline, completed=p['finished']))
    exact(ledger, dict(pipelines=[pipeline], jobs=p['finished'] + p['remaining']))
    exact(a, dict(boots=a['boots'], checkpoint=cursor, resumeAfter=cursor, dispatched=p['remaining']))


def retry(p, n, ledger, a):
    fields(p, 'pipeline job retries')
    pipeline, job = identifier(p['pipeline']), identifier(p['job'])
    exact(p['retries'], 1)
    exact(n, dict(pipeline=pipeline, attempts=['IMAGE_PULL_TRANSIENT', 'COMPLETED'], job=job))
    exact(ledger, dict(pipelines=[pipeline], attempts=[job, job]))
    exact(a, dict(option=digest(p), authorized=digest(p), expired='DENIED', duplicate='DENIED',
                  preservedFailure='IMAGE_PULL_TRANSIENT'))


def uncertain(p, n, ledger, a):
    fields(p, 'write clients')
    require(len(ids(p['clients'])) == 2, 'Expected two clients')
    receipt = identifier(n['receipt'])
    exact(n, dict(write=identifier(p['write']), response='LOST', receipt=receipt))
    exact(ledger, dict(writes=[dict(operation=p['write'], receipt=receipt)]))
    exact(a, dict(clients=p['clients'], events=['UNKNOWN', 'REDISPATCH_BLOCKED', 'RECONCILED'], receipt=receipt))


def promotion(p, n, ledger, a):
    fields(p, 'build name package')
    identifier(p['build'])
    identifier(p['name'])
    require(sha(n['substitute']['package']) != sha(p['package']), 'Missing substitution attempt')
    exact(n, dict(accepted=p, substitute=dict(p, package=n['substitute']['package'])))
    exact(ledger, dict(promoted=[p], rebuilds=[], substituted=[]))
    exact(a, dict(approved=digest(p), promoted=digest(p), substitute='DIGEST_MISMATCH'))


def readback(p, n, ledger, a):
    fields(p, 'delivery rollback')
    expected = p['delivery']
    fields(expected, 'main tag release download docs companion')
    for value in expected.values():
        sha(value)
    mismatched = n['mismatch']
    fields(mismatched, 'main tag release download docs companion')
    changed = {k for k in expected if sha(mismatched[k]) != expected[k]}
    require(changed in ({'download'}, {'docs'}), 'Missing readback fault')
    exact(n, dict(observed=expected, mismatch=mismatched))
    exact(ledger, dict(downloads=[expected['download'], mismatched['download']], rollback=identifier(p['rollback'])))
    exact(a, dict(closed=digest(expected), rejected=digest(mismatched), rollback=p['rollback'], residual=[]))


def duplicate(p, n, ledger, a):
    fields(p, 'request params clients')
    require(len(ids(p['clients'])) == 2 and len(ids(a['boots'])) == 2, 'Missing clients or restart')
    request, receipt = identifier(p['request']), identifier(n['receipt'])
    require(sha(n['altered']) != sha(p['params']), 'Missing request ID conflict')
    exact(n, dict(request=request, receipt=receipt, altered=n['altered']))
    exact(ledger, dict(writes=[dict(request=request, params=p['params'], receipt=receipt)]))
    intervals = a['intervals']
    require(len(intervals) == 2 and all(isinstance(v, list) and len(v) == 2 for v in intervals)
            and max(count(v[0]) for v in intervals) < min(count(v[1]) for v in intervals), 'No concurrency')
    before, after = a['boots']
    clients = p['clients']
    attempts = [dict(request=request, client=client, params=p['params'], boot=before, receipt=receipt)
                for client in clients]
    attempts.extend([dict(request=request, client=clients[0], params=p['params'], boot=after, receipt=receipt),
                     dict(request=request, client=clients[1], params=n['altered'], boot=after, conflict='DENIED')])
    exact(a, dict(intervals=intervals, boots=a['boots'], grant=digest(p), attempts=attempts))

def bypass(p, n, ledger, a):
    fields(p, 'target protection')
    state, rules = sha(p['target']), sha(p['protection'])
    attempts = ['direct', 'template', 'expired', 'forged']
    exact(n, dict(ci=attempts, project=attempts))
    require(sha(ledger['drift']) != rules, 'Missing protection drift')
    exact(ledger, dict(before=state, after=state, writes=[], protection=rules, drift=ledger['drift']))
    exact(a, dict(ciDenied=attempts, projectDenied=attempts, drift='BLOCKED', scope='isolated'))


def history_report(path, pin, plan, ledger):
    # An immutable redacted observation retained separately from the injected run.
    report = read_json(path)
    fields(report, 'project sourceId origin redacted failure fix')
    require(report['project'] == 'DataRig' and report['origin'] == 'native-failure' and report['redacted'] is True,
            'Expected an original redacted report')
    identifier(report['sourceId'])
    failure, fix = report['failure'], report['fix']
    for row in (failure, fix):
        fields(row, 'sourceCommit runId receiptId results')
        require(re.fullmatch('[0-9a-f]{40}', row['sourceCommit']) and isinstance(row['results'], dict)
                and row['results'] and set(row['results'].values()) <= {'PASS', 'FAIL'}, 'Invalid project results')
        ids(list(row['results']))
    historical_ids = [failure['runId'], failure['receiptId'], fix['runId'], fix['receiptId']]
    ids(historical_ids)
    failed = {k for k, v in failure['results'].items() if v == 'FAIL'}
    require(failure['sourceCommit'] != fix['sourceCommit'] and ids(plan['truth']) == failed
            and set(failure['results']) == set(fix['results']) and set(fix['results'].values()) == {'PASS'}
            and plan['historySha256'] == pin, 'Historical truth differs from observed failure or fix')
    exact(ledger['historical'], dict(reportSha256=pin, sourceId=report['sourceId'], failure=digest(failure),
                                     fix=digest(fix)))
    return historical_ids


def history(p, n, ledger, a):
    fields(p, 'input tool environment plans truth mapping removed historySha256')
    source, injected = ledger.pop('historical'), ledger.pop('injected')
    require(ids(p['truth']) == ids(p['mapping']) and identifier(p['removed']) in p['truth']
            and identifier(injected) not in p['truth'], 'Detached fault truth')
    exact(n.pop('historical'), dict(original=source['failure'], repaired=source['fix'], failed=p['truth'], afterFix=[]))
    exact(n.pop('injected'), dict(sample=injected, result='FAIL'))
    exact(a.pop('zeroHit'), dict(removed=p['removed'], selected=[], result='BLOCKED'))
    exact(ledger.pop('zeroHit'), [])
    plans = compare_runs(p, n, ledger, a, 'baseline selected')
    require(set(plans['selected']) <= set(plans['baseline'])
            and all(set(result['failed']) == set(p['truth']) for result in n.values()), 'Missed historical failure')


def monitor(p, n, ledger, a):
    fields(p, 'pipeline forbiddenProject')
    require(identifier(p['forbiddenProject']) != 'DataRig', 'Missing denied project')
    states = ledger['states']
    require(isinstance(states, list) and len(states) == len(STATES), 'Missing monitor state')
    previous = (0, 0)
    for index, (state, row) in enumerate(zip(STATES, states)):
        executed, reused = count(row['executed']), count(row['reused'])
        require(executed >= previous[0] and reused >= previous[1], 'Monitor count regressed')
        previous = executed, reused
        exact(row, dict(sequence=index+1, pipeline=identifier(p['pipeline']), state=state,
                        executed=executed, reused=reused))
    require(previous[0] > 0, 'No executed jobs')
    exact(n, dict(browser=states, stream='DISCONNECTED', visible=['DataRig']))
    exact(ledger, dict(states=states, writes=[]))
    exact(a, dict(runtime=states, readDenied=p['forbiddenProject'], writeStatus=403))


CHECKS = {'EQ-01': lifecycle, 'EQ-02': business, 'EQ-03': documentation, 'EQ-04': component,
          'EQ-05': shared, 'EQ-06': added, 'EQ-07': reuse, 'EQ-08': invalid_reuse, 'EQ-09': disconnect,
          'EQ-10': restart, 'EQ-11': retry, 'EQ-12': uncertain, 'EQ-13': promotion, 'EQ-14': readback,
          'EQ-15': duplicate, 'EQ-16': bypass, 'EQ-17': history, 'EQ-18': monitor}
