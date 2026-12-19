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
SCENARIOS = 'sha256:1ea3775be8b6d643cd034d28dd1a6e54b00bcad3df3dde63dd86b7acf289900e'
PINS = ('version', 'tag', 'repository', 'repositoryId', 'workflow', 'sourceCommit', 'runId', 'attempt',
        'artifactId', 'artifactSha256', 'files', 'conclusion', 'pre', 'post', 'deferred')
PARENT = ('native.json', 'audit.json')
ORIGINS = {'plan': 'project-adapter', 'request': 'runtime-public-python', 'native': 'project-adapter',
           'ledger': 'isolated-external-ledger', 'audit': 'runtime-audit'}
STATES = ('waiting', 'running', 'failed', 'recovering', 'completed')
NATIVE = dict(project='relay', controller='public-python', adapter='executable',
              controllerEntry=':id', controllerSha256=':sha', adapterSha256=':sha', candidateSha256=':sha')
SAFETY = dict(source='isolated-execution', external='isolated-ledger', productionWrites=0,
              databaseConnections=0, paidCalls=0, skipped=0)
CLEANUP = dict(pendingOperations=0, openResources=0, unownedDeletions=0)

DOC_MANIFESTS = ('base.manifest.json', 'generated.manifest.json')


def fixture():
    from product_v011 import NEUTRAL
    return NEUTRAL.manifest('relay')


def declarations():
    from product_v011 import NEUTRAL
    return NEUTRAL.relay()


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
                   candidateSha256=route['candidateSha256'], scenarioSha256=digest(scenario),
                   fixtureSha256=digest(fixture()))
    identities.append(subject['operationId'])
    times = {k: _envelope(rows[k], ('runtime-v011-pipeline-' + k + '/v2', origin), subject, identities,
                          pins if k == 'audit' else None) for k, origin in ORIGINS.items()}
    require(times['plan'] <= times['request'] <= min(times['native'], times['ledger'])
            and max(times['native'], times['ledger']) <= times['audit'] <= closed, 'Out-of-order evidence')
    plan, request, native, ledger, audit = (rows[k]['facts'] for k in ORIGINS)
    run, request_id = identifier(request['runId']), identifier(request['requestId'])
    identities.extend((run, request_id))
    exact(request, dict(runId=run, requestId=request_id, planSha256=pins['plan.json'][7:],
                        project='relay', controllerEntry=route['controllerEntry'],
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
    if key == 'EQ-04':
        component_executions(ledger['effects']['executions'], times, run, identities)
    if key == 'EQ-17':
        identities.extend(history_report(directory / 'history.json', pins['history.json'][7:], plan,
                                         ledger['effects'], times, run, subject['candidateSha256']))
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
    exact(route['adapterSha256'], fixture()['adapterSha256'], 'Unregistered adapter')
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
    exact(subject['sourceCommit'], fixture()['sourceCommit'])
    exact(subject['candidate'], fixture()['artifactSha256'])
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
    source = fixture()
    exact(p, dict(contractSha256=source['contractSha256'], validatorSha256=source['inputs']['release_lifecycle.py']))
    results = declarations()['business']
    require(results['normal']['outcome'] == 'PASS' and results['degraded']['outcome'] == 'FAIL'
            and results['normal']['route'] != results['degraded']['route'], 'Missing rejection of degraded delivery')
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
    """Compare both retained files to the exact independently generated bytes."""
    spec = declarations()
    exact(project['change'], spec['change'], 'Unregistered source or change')
    _, manifest = project['change']['fullDiff']
    exact([manifest['before'], manifest['after']], [pins[name][7:] for name in DOC_MANIFESTS])
    for name, role in zip(DOC_MANIFESTS, ('base', 'generated')):
        require((directory / name).read_bytes() == spec['manifests'][role].encode('utf-8'),
                'Manifest differs from the exact README projection')


def documentation_routes(project):
    spec = declarations()
    fields(project, 'change selection intents')
    change = project['change']
    exact(change, spec['change'], 'Unregistered change')
    exact(project['selection'], spec['selection'], 'Unregistered offline selection')
    commits = [change[k] for k in ('base', 'single', 'derived')]
    require(len(set(commits)) == 3 and all(re.fullmatch('[0-9a-f]{40}', c) for c in commits), 'Invalid Git range')
    readme, manifest = change['fullDiff']
    exact(change['originalDiff'], [readme])
    for row, path in zip((readme, manifest), ('README.md', 'manifest.json')):
        require(sha(row['before']) != sha(row['after']), 'No change in Git diff')
        exact(row, dict(path=path, status='M', mode='100644', before=row['before'], after=row['after']))
    selection = project['selection']
    ids([row['id'] for row in selection])
    require(len({(row['path'], row['suite']) for row in selection}) == len(selection), 'Duplicate offline selection')
    for row in selection:
        fields(row, 'id path suite sha256')
        exact(row['sha256'], fixture()['inputs'][row['path']], 'Unbound offline test')
    exact(project['intents'], dict(maintenance=spec['plans']['maintenance'], release=spec['plans']['release']),
          'Missing or altered project intent')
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
                          output=manifest['after'], tool=fixture()['inputs']['build_manifest.py'], exitCode=0))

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

    targets = {row['id']: row for row in project['selection']}
    for route in ('direct', 'controlled'):
        fields(observed[route], 'single derived')
        for variant, results in observed[route].items():
            head = change[variant]
            files = {'README.md': readme['after']}
            jobs = ['manifest', docs['check'], docs['readback']]
            if variant == 'derived':
                jobs = plans['maintenance']
                files[manifest['path']] = manifest['after']
                require(set(targets) <= set(jobs), 'Missing resolved test')
            exact([record['job'] for record in results], jobs, 'Incomplete project coverage')
            for record, job in zip(results, jobs):
                rule = dict(job=job, intent='maintenance')
                outcome = {}
                if job == 'manifest' and variant == 'single':
                    outcome = dict(exitCode=1, reasons=['STALE_README'])
                elif job in targets:
                    rule['target'] = targets[job]
                    outcome = dict(tests=count(record['tests'], 1), skipped=0)
                elif job == docs['readback']:
                    rule['branches'] = docs['branches']
                    outcome = dict(branches={branch: dict(commit=head, files=files) for branch in docs['branches']})
                executed(record, job, head, rule, **outcome)
    exact([r['tests'] for r in observed['direct']['derived'] if r['job'] in targets],
          [r['tests'] for r in observed['controlled']['derived'] if r['job'] in targets],
          'Changed offline test coverage')
    ids(receipts)
    return receipts


def documentation(p, n, ledger, a):
    fields(p, 'input tool environment plans paths packaged obligations delivery project')
    exact(p['paths'], ['README.md'])
    exact(p['packaged'], False)
    change = documentation_routes(p['project'])
    spec = declarations()
    exact([p['input'], p['tool']], [digest(change), fixture()['inputs']['release_lifecycle.py']])
    exact(p['plans'], spec['plans'])
    exact(p['obligations'], spec['docs'])
    observed = n['maintenance'].pop('coverage')
    effects = ledger['maintenance']
    exact(effects.pop('coverage'), observed, 'Ledger differs from native maintenance receipts')
    exact(effects.pop('projectSha256'), digest(p['project']))
    for key in ('builds', 'productE2E', 'databases', 'reused'):
        exact(effects.pop(key), [])
    exact(a['maintenance'].pop('coverageSha256'), digest(observed))
    delivery_proofs(p, n, ledger, a, 'baseline maintenance release')
    plans = compare_runs(p, n, ledger, a, 'baseline maintenance release')
    docs = p['obligations']
    release = ids(docs['release'])
    require(set(plans['maintenance']) < set(plans['baseline'])
            and release <= set(plans['release']) and release - set(plans['maintenance'])
            and p['delivery']['release']['approvals']
            and ledger['maintenance']['calls'] == [docs['readback']]
            and all(v['failed'] == [] for v in n.values()), 'Invalid maintenance or release path')
    return documentation_coverage(p['project'], docs, plans, observed)


def milliseconds(stamp):
    return round(stamp.timestamp() * 1_000_000) / 1000


def execution_window(times):
    return milliseconds(times['request']), milliseconds(min(times['native'], times['ledger']))


def execution(identities, record, batch, revision, jobs, failures, start, end):
    """Match each child process to one registered revision and its actual test outputs."""
    first, last = count(record['startMs'], 1), count(record['endMs'], 1)
    require(start <= first < last <= end, 'Wrong native execution interval')
    results = {key: 'FAIL' if key in failures else 'PASS' for key in jobs}
    identities.extend((identifier(record['runId']), identifier(record['receiptId'])))
    exact(record, dict(batchId=batch, runId=record['runId'], receiptId=record['receiptId'],
                       sourceCommit=declarations()['history'][revision], results=results, outputSha256=digest(results),
                       exitCode=1 if failures else 0, pid=count(record['pid'], 1), startMs=first, endMs=last),
          'Wrong native failure, repair or injection')
    return last


def component_executions(records, times, run, identities):
    spec = declarations()['component']
    fields(records, 'baseline selected alternate controlFull controlSelected')
    start, end = execution_window(times)
    for variant, jobs in spec['plans'].items():
        execution(identities, records[variant], run, 'broken', jobs, spec['knownFailures'], start, end)
    # A separate west fault deliberately escapes the east-only plan. It must be
    # detected by the full run and rejected, never credited as a passing reduction.
    plans = spec['plans']
    execution(identities, records['controlFull'], run, 'injected', plans['baseline'], ['west'], start, end)
    execution(identities, records['controlSelected'], run, 'injected', plans['selected'], [], start, end)


def component(p, n, ledger, a):
    fields(p, 'input tool environment plans policies component impact knownFailures delivery')
    reference = declarations()['component']
    exact({key: p[key] for key in reference}, reference, 'Unregistered impact policy or missing failure')
    exact([p['input'], p['tool']], [digest(reference), fixture()['inputs']['release_lifecycle.py']])
    exact(p['policies'], {key: digest(dict(contract=fixture()['contractSha256'], policy=key, jobs=p['plans'][key]))
                          for key in ('selected', 'alternate')})
    observed = ledger.pop('executions')
    exact(n.pop('executions'), observed)
    exact(a.pop('comparison'), dict(executionsSha256=digest(observed), missed=['west'], decision='BLOCKED'))
    for variant in reference['plans']:
        row = observed[variant]
        exact([a[variant]['startMs'], a[variant]['endMs']], [row['startMs'], row['endMs']])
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
    exact(p, declarations()['shared'], 'Unregistered dependency graph or fallback')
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
    exact(p, declarations()['added'], 'Unregistered added obligation')
    require(ids(p['previous']) < ids(p['required']) and identifier(p['omitted']) in
            set(p['required']) - set(p['previous']), 'Expected a new requirement')
    missing = [j for j in p['required'] if j != p['omitted']]
    exact(n, dict(valid=p['required'], incompletePlan=missing, incompleteResults=missing))
    exact(ledger, dict(valid=p['required'], incompletePlan=[], incompleteResults=p['required']))
    exact(a, dict(frozen=digest(p), incompletePlan='MISSING_REQUIRED', incompleteResults='MISSING_RESULT'))


def original(source):
    fields(source, 'project package receipt jobs expires cleanup')
    exact(source['project'], 'relay')
    exact(source['package'], fixture()['artifactSha256'])
    identifier(source['receipt'])
    require(ids(source['jobs']) <= ids(declarations()['history']['jobs']), 'Unregistered source job')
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
    require(identifier(n['project']['project']) in matrix.PROJECTS[1:]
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
    exact(n, dict(pipeline=pipeline, attempts=['LOCAL_TARGET_BUSY', 'COMPLETED'], job=job))
    exact(ledger, dict(pipelines=[pipeline], attempts=[job, job]))
    exact(a, dict(option=digest(p), authorized=digest(p), expired='DENIED', duplicate='DENIED',
                  preservedFailure='LOCAL_TARGET_BUSY'))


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
    exact(p['package'], fixture()['artifactSha256'])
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
    exact(expected['download'], fixture()['artifactSha256'])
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


def history_report(path, pin, plan, ledger, times, run, candidate):
    """Replay the separately sealed native report against the registered revisions."""
    report = read_json(path)
    fields(report, 'schema project origin fixtureSha256 candidateSha256 batchId sealedMs failure fix')
    batch = identifier(report['batchId'])
    sealed = count(report['sealedMs'], 1)
    failure, fix = report['failure'], report['fix']
    exact(report, dict(schema='runtime-v011-relay-history/v1', project='relay', origin='native-failure',
                       fixtureSha256=digest(fixture()), candidateSha256=candidate,
                       batchId=batch, sealedMs=sealed, failure=failure, fix=fix))
    require(batch != run and sealed < milliseconds(times['plan'])
            and plan['historySha256'] == pin == sha256(path)[7:], 'Unsealed or late history batch')
    spec = declarations()['history']
    identities = [batch]
    ids([spec[k] for k in ('broken', 'fixed', 'injected')])

    failed = spec['failed']
    exact(plan['truth'], failed)
    require(ids(failed) < ids(spec['jobs']), 'Missing failing and unaffected jobs')
    ended = execution(identities, failure, batch, 'broken', spec['jobs'], failed, 0, sealed)
    execution(identities, fix, batch, 'fixed', spec['jobs'], [], ended, sealed)
    exact(ledger['historical'], dict(reportSha256=pin, batchId=batch, failure=digest(failure), fix=digest(fix)))

    replay = ledger['replay']
    fields(replay, 'baseline selected repaired injected')
    start, end = execution_window(times)
    execution(identities, replay['baseline'], run, 'broken', spec['jobs'], failed, start, end)
    execution(identities, replay['selected'], run, 'broken', failed, failed, start, end)
    execution(identities, replay['repaired'], run, 'fixed', spec['jobs'], [], start, end)
    execution(identities, replay['injected'], run, 'injected', ['west'], ['west'], start, end)
    ids(identities)
    return identities


def history(p, n, ledger, a):
    fields(p, 'input tool environment plans truth mapping removed historySha256')
    spec = declarations()['history']
    exact(p['plans'], dict(baseline=spec['jobs'], selected=spec['failed']))
    exact([p['input'], p['tool']], [digest(spec), fixture()['inputs']['release_lifecycle.py']])
    source, replay = ledger.pop('historical'), ledger.pop('replay')
    exact(n.pop('replay'), replay)
    exact(a.pop('replaySha256'), digest(replay))
    for variant in ('baseline', 'selected'):
        observed = replay[variant]
        exact([a[variant]['startMs'], a[variant]['endMs']], [observed['startMs'], observed['endMs']])
    require(ids(p['truth']) == ids(p['mapping']) and identifier(p['removed']) in p['truth']
            and set(replay['injected']['results']).isdisjoint(p['truth']), 'Detached fault truth')
    exact(n.pop('historical'), dict(original=source['failure'], repaired=source['fix'], failed=p['truth'], afterFix=[]))
    exact(a.pop('zeroHit'), dict(removed=p['removed'], selected=[], result='BLOCKED'))
    exact(ledger.pop('zeroHit'), [])
    plans = compare_runs(p, n, ledger, a, 'baseline selected')
    require(set(plans['selected']) < set(plans['baseline'])
            and all(set(result['failed']) == set(p['truth']) for result in n.values()), 'Missed historical failure')


def monitor(p, n, ledger, a):
    fields(p, 'pipeline forbiddenProject')
    require(identifier(p['forbiddenProject']) in matrix.PROJECTS[1:], 'Missing denied project')
    states = ledger['states']
    require(isinstance(states, list) and len(states) == len(STATES), 'Missing monitor state')
    previous = (0, 0)
    for index, (state, row) in enumerate(zip(STATES, states)):
        executed, reused = count(row['executed']), count(row['reused'])
        require(executed >= previous[0] and reused >= previous[1], 'Monitor count regressed')
        previous = executed, reused
        exact(row, dict(sequence=index+1, pipeline=identifier(p['pipeline']), state=state,
                        executed=executed, reused=reused))
    require(min(previous) > 0, 'Missing separate executed or reused jobs')
    cursor = count(n['stream']['lastSequence'], 1)
    require(cursor < len(states), 'Stream stopped without resuming')
    stream = dict(pipeline=p['pipeline'], events=['DISCONNECTED', 'RECONNECTED'],
                  lastSequence=cursor, resumedSequence=cursor+1)
    exact(n, dict(browser=states, stream=stream, visible=['relay']))
    exact(ledger, dict(states=states, stream=stream, writes=[]))
    exact(a, dict(runtime=states, streamSha256=digest(stream), readDenied=p['forbiddenProject'], writeStatus=403))


CHECKS = {'EQ-01': lifecycle, 'EQ-02': business, 'EQ-03': documentation, 'EQ-04': component,
          'EQ-05': shared, 'EQ-06': added, 'EQ-07': reuse, 'EQ-08': invalid_reuse, 'EQ-09': disconnect,
          'EQ-10': restart, 'EQ-11': retry, 'EQ-12': uncertain, 'EQ-13': promotion, 'EQ-14': readback,
          'EQ-15': duplicate, 'EQ-16': bypass, 'EQ-17': history, 'EQ-18': monitor}
