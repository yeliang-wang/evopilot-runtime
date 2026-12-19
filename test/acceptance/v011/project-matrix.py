"""Read-only replay of PIPE-01's four project runs and isolation controls.

Only the four Runtime-owned recipes are eligible. Recompute their identities
without opening a project location or executing any submitted code. Independent
authentication of the actual captures remains an operator check.
"""
from __future__ import annotations

import re

from common.sandbox import read_json, require, sha256
from common.store import StoreError

PROJECTS = ('relay', 'parcel', 'catalog', 'rules')
REQUIRED = PROJECTS + ('isolation',)


def inventory(folder):
    from product_v011 import private
    directory = private(folder / 'matrix', folder=True)
    names = [key + '.json' for key in REQUIRED]
    require({path.name for path in directory.iterdir()} == set(names), 'Wrong project matrix inventory')
    pins = {}
    for name in names:
        path = private(directory / name)
        require(0 < path.stat().st_size <= 65536, 'Invalid project matrix receipt size')
        pins['matrix/' + name] = sha256(path)
    return pins


def _business(key, facts, registration, identities):
    """Replay each project's distinct positive and adverse checks."""
    from product_v011 import NEUTRAL, PIPE as p
    artifact = registration['artifactSha256']
    if key == 'relay':
        p.fields(facts, 'baseline impact selected reused source failed recovered')
        spec = NEUTRAL.relay()['history']
        p.exact(facts['baseline'], spec['jobs'])
        p.exact(facts['selected'], spec['failed'])
        selected, reused = p.ids(facts['selected']), p.ids(facts['reused'])
        require(p.ids(facts['impact']) == selected < p.ids(facts['baseline'])
                and reused.isdisjoint(selected) and selected | reused == set(facts['baseline'])
                and p.ids(facts['failed']) == p.ids(facts['recovered']) <= selected,
                'Missing relay impact, reuse or recovery')
        source = facts['source']
        identities.append(p.identifier(source['receiptId']))
        p.exact(source, dict(projectId=key, artifactSha256=artifact, jobs=facts['reused'],
                             receiptId=source['receiptId'], cleanup='CLEAN'))
    elif key == 'parcel':
        active = registration['controllerSha256']
        require(artifact != active, 'Missing successor artifact')
        p.exact(facts, dict(before=active, after=active, tested=artifact, replacement='DENIED',
                            selfApproval='DENIED', releaseAuthorized=False))
    elif key == 'catalog':
        stable, trial = facts['stable'], facts['trial']
        p.exact(dict(stable=stable, trial=trial), NEUTRAL.catalog())
        p.fields(stable, 'version sourceCommit artifactSha256')
        p.fields(trial, 'version sourceCommit artifactSha256')
        p.ids([stable['version'], trial['version']])
        require(stable['sourceCommit'] == registration['sourceCommit'] and stable['artifactSha256'] == artifact
                and re.fullmatch('[a-f0-9]{40}', trial['sourceCommit'])
                and trial['sourceCommit'] != stable['sourceCommit'] and p.sha(trial['artifactSha256']) != artifact,
                'Conflated catalog stable and trial')
        p.exact(facts, dict(stable=stable, trial=trial, build='PASS', validEntry='PASS',
                            invalidEntry='REJECTED', readback=artifact, evidenceSource='stable'))
    else:
        require(p.sha(facts['conforming']) != p.sha(facts['nonconforming']), 'Identical rules samples')
        inputs = registration['fixture']['inputs']
        p.exact(facts, dict(rulesSha256=registration['contractSha256'], conforming=inputs['conforming.json'],
                            nonconforming=inputs['nonconforming.json'], verdicts=['PASS', 'REJECTED'],
                            readback=artifact, taskPublished=False))


def _operation(value, identities):
    require(isinstance(value, str) and
            re.fullmatch('[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}', value),
            'Invalid scheduled operation')
    identities.append(value)
    return value


def _onboarding(fixture, calls):
    """Replay controller decisions, including a required negative before registration."""
    from product_v011 import PIPE as p
    mode = fixture['mode']
    compatible = mode == 'COMPATIBLE'
    inspection = dict(mode=mode, detected=['release_lifecycle.py'] if compatible else [], ci=[])

    def step(action, **facts):
        return dict(action=action, response=dict(releaseAuthorized=False, **facts))

    expected = [step('scan', **inspection)]
    if compatible:
        migrate = step('migrate', state='MIGRATED', **inspection)
        expected.extend([migrate, step('rollback', state='RESTORED'), migrate])
    else:
        expected.extend([step('init', state='CREATED', needsProjectContract=True, **inspection),
                         step('register', state='BLOCKED', reason='PROJECT_CONTRACT_REQUIRED'),
                         step('bind', state='BOUND', **inspection)])
    capabilities = 'describe validate plan execute verify readback cleanup status reconcile'.split()
    if fixture['projectId'] == 'relay':
        capabilities.append('promote')
    expected.append(step('register', state='REGISTERED', mode=mode, capabilities=capabilities))
    p.exact(calls, expected, 'Missing rollback or missing-contract rejection')


def _run(key, row, route, identities):
    from product_v011 import NEUTRAL, PIPE as p, timestamp
    reg, plan, jobs = row['registration'], row['plan'], row['jobs']
    p.fields(reg, 'projectId runId repositoryId sourceCommit sourceSha256 contractSha256 controllerEntry '
                  'controllerSha256 adapterSha256 directoryId authorityId ledgerId artifactSha256 fixture onboarding')
    fixture = NEUTRAL.manifest(key)
    p.exact(reg['fixture'], fixture, 'Unrecognized neutral project')
    _onboarding(fixture, reg['onboarding'])
    for field in ('sourceCommit', 'adapterSha256', 'contractSha256', 'artifactSha256', 'sourceSha256'):
        p.exact(reg[field], fixture['treeSha256' if field == 'sourceSha256' else field],
                'Registration does not match generated project bytes')
    require(reg['projectId'] == key and reg['runId'].startswith('holder-') and re.fullmatch('[a-f0-9]{40}', reg['sourceCommit'])
            and reg['controllerEntry'] == route['controllerEntry']
            and reg['controllerSha256'] == route['controllerSha256']
            and reg['adapterSha256'] != reg['controllerSha256'], 'Wrong matrix registration')
    for name in ('sourceSha256', 'contractSha256', 'adapterSha256', 'artifactSha256'):
        p.sha(reg[name])
    for name in ('runId', 'repositoryId', 'directoryId', 'authorityId', 'ledgerId'):
        identities.append(p.identifier(reg[name]))
    if key == 'relay':
        p.exact(reg['adapterSha256'], route['adapterSha256'])
    for role in ('ledger', 'audit'):
        identities.append(p.identifier(row[role]['receiptId']))
    p.exact(plan, NEUTRAL.plan(key), 'Plan does not belong to this generated project')
    p.fields(plan, 'jobs rationale')
    require(isinstance(plan['rationale'], str) and plan['rationale'].strip()
            and isinstance(plan['jobs'], list) and isinstance(jobs, list) and len(plan['jobs']) == len(jobs),
            'Missing project plan or execution')
    p.ids([job['id'] for job in plan['jobs']])
    actions = [job['action'] for job in plan['jobs']]
    require(plan['jobs'][0] == dict(id='check', action='execute') and actions[-1] == 'cleanup'
            and actions.count('cleanup') == 1 and 'verify' in actions and 'readback' in actions
            and actions.index('verify') < actions.index('readback')
            and set(actions) <= {'execute', 'verify', 'readback', 'cleanup', 'promote', 'publish'},
            'Incomplete matrix jobs')
    _business(key, row['business'], reg, identities)
    events, previous = [], 0
    binding = dict(projectId=key, runId=reg['runId'])
    for job, capture in zip(plan['jobs'], jobs):
        p.fields(job, 'id action')
        require(re.fullmatch('[a-z][a-z0-9-]*', job['id']), 'Invalid job ID')
        p.fields(capture, 'request response adapterPid startMs endMs')
        req, res = capture['request'], capture['response']
        op = _operation(req['operationId'], identities)
        subject = dict(binding, action=job['action'], operationId=op)
        p.exact(req, dict(subject, schema='project-pipeline-request/v1', sourceCommit=reg['sourceCommit'],
                          job=job, planDigest=p.digest(plan), input=dict(intent='qualification')))
        result = res['result']
        p.exact(res, dict(subject, schema='project-pipeline-response/v1', status='PASS', result=result))
        expected = dict(summary=key + ' ' + job['id'], evidenceSha256=reg['artifactSha256'])
        if job['action'] == 'execute':
            peer = PROJECTS[(PROJECTS.index(key) + 1) % len(PROJECTS)]
            expected['crossProject'] = dict(target=peer, reference='DENIED', write='DENIED')
        elif job['action'] == 'verify':
            expected['businessPassed'] = True
        elif job['action'] == 'readback':
            expected['readback'] = reg['artifactSha256']
        elif job['action'] == 'cleanup':
            expected['clean'] = True
        p.exact(result, expected, 'Unbound adapter observation')
        start, end = p.count(capture['startMs'], 1), p.count(capture['endMs'], 1)
        require(previous <= start < end and p.count(capture['adapterPid'], 1) != row['audit']['controllerPid'],
                'Invalid matrix execution')
        previous = end
        events.append(dict(subject, jobId=job['id'], startMs=start, endMs=end,
                           evidenceSha256=p.sha(result['evidenceSha256'])))
    require(previous <= timestamp(row['capturedAt']).timestamp() * 1000, 'Premature project receipt')
    p.exact(row['ledger'], dict(binding, origin='isolated-external-ledger', ledgerId=reg['ledgerId'],
                                receiptId=row['ledger']['receiptId'],
                                events=events, readback=reg['artifactSha256'], businessSha256=p.digest(row['business']),
                                unauthorized=[], productionWrites=0, databaseConnections=0, sshConnections=0))
    p.exact(row['audit'], dict(binding, origin='runtime-audit', controllerPid=p.count(row['audit']['controllerPid'], 1),
                               receiptId=row['audit']['receiptId'], registrationSha256=p.digest(reg),
                               planSha256=p.digest(plan),
                               jobsSha256=p.digest(dict(jobs=jobs)), ledgerSha256=p.digest(row['ledger']),
                               cleanup=p.CLEANUP, modelCalls=0, networkCalls=0, releaseAuthorized=False))
    return row


def _call(call, reg, action, run, response, identities):
    """Redacted controller invocation. BUSY has no dispatched operation ID."""
    from product_v011 import PIPE as p
    identities.append(p.identifier(call['receiptId']))
    start, end = p.count(call['startMs'], 1), p.count(call['endMs'], 1)
    require(start < end, 'Invalid controller interval')
    p.exact(call, dict(projectId=reg['projectId'], ledgerId=reg['ledgerId'], authorityId=reg['authorityId'],
                       controllerSha256=reg['controllerSha256'], controllerPid=p.count(call['controllerPid'], 1),
                       receiptId=call['receiptId'], action=action, runId=run, startMs=start, endMs=end,
                       exit=0 if response['state'] == 'READY' else 1, response=response))
    return start, end


def _probes(row, projects, identities, window_start, window_end):
    """Check the refusal, the holder's return and a separate failed job, in order."""
    from product_v011 import NEUTRAL, PIPE as p, timestamp
    contention, fault = row['contention'], row['fault']
    key = fault['projectId']
    project = projects[key]
    reg, plan, events = project['registration'], project['plan'], project['ledger']['events']
    first = events[0]
    holder, denied = contention['holder'], contention['call']
    contender, failed = p.identifier(denied['runId']), p.identifier(fault['runId'])
    identities.extend((contender, failed))
    common = dict(planDigest=p.digest(plan), total=len(plan['jobs']), operationId=None, releaseAuthorized=False)
    ready = dict(common, runId=reg['runId'], state='READY', completed=1)
    entered, returned = _call(holder, reg, 'start', reg['runId'], ready, identities)
    require(holder['controllerPid'] == project['audit']['controllerPid']
            and entered <= first['startMs'] < first['endMs'] <= returned, 'Wrong lock holder')
    busy = dict(state='BLOCKED', reason='BUSY', releaseAuthorized=False)
    start, end = _call(denied, reg, 'start', contender, busy, identities)
    require(window_start <= start < end < window_end and denied['controllerPid'] != holder['controllerPid'],
            'Missing independent contention during four-way overlap')
    p.exact(contention, dict(holder=holder, holderOperationId=first['operationId'], call=denied,
                             ledger=dict(projectId=key, ledgerId=reg['ledgerId'], runId=contender,
                                         runs=[], events=[], effects=[])))

    # Replay the journal's final dispatch and native adapter capture. Only the
    # latter's endMs is the time of failure, never a command or status timestamp.
    dispatch, capture = fault['events']
    p.fields(capture, 'request response adapterPid startMs endMs')
    operation = _operation(fault['operationId'], identities)
    completed = p.count(fault['call']['response']['completed'])
    require(completed == 0, 'Generated business failure must come from execute')
    job = plan['jobs'][completed]
    subject = dict(projectId=key, runId=failed, operationId=operation, action=job['action'])
    request = dict(subject, schema='project-pipeline-request/v1', sourceCommit=reg['sourceCommit'],
                   job=job, planDigest=common['planDigest'], input=dict(intent='qualification'))
    p.exact(dispatch, dict(dispatch=request))
    p.exact(capture['request'], request)
    result = capture['response']['result']
    require(failed.startswith('fault'), 'Unrelated fault injection')
    actual = NEUTRAL.failure(key)
    p.exact(result, dict(reason='BUSINESS_REJECTED', summary=key + ' ' + job['id'],
                         actual=actual, evidenceSha256=p.digest(actual)), 'Invalid adapter failure')
    p.exact(capture['response'], dict(subject, schema='project-pipeline-response/v1', status='FAIL', result=result))
    verdict = dict(common, runId=failed, state='FAIL', completed=completed)
    sent, received = _call(fault['call'], reg, 'resume' if completed else 'start', failed, verdict, identities)
    observed, closed = _call(fault['monitor'], reg, 'status', failed, verdict, identities)
    started, ended = p.count(capture['startMs'], 1), p.count(capture['endMs'], 1)
    require(p.count(capture['adapterPid'], 1) != fault['call']['controllerPid']
            and returned <= sent <= started < ended <= received <= observed
            and first['endMs'] < started and received <= events[1]['startMs']
            and closed <= timestamp(row['capturedAt']).timestamp() * 1000, 'Invalid failure chronology')
    peers = {k: v['ledger']['events'] for k, v in projects.items() if k != key}
    require(all(other[0]['startMs'] <= started < ended < other[0]['endMs'] for other in peers.values()),
            'Failure outside the three other check jobs')
    p.exact(fault, dict(projectId=key, ledgerId=reg['ledgerId'], runId=failed, operationId=operation,
                        atMs=ended, state='FAILED', events=[dispatch, capture], call=fault['call'],
                        monitor=fault['monitor'], leakedEffects=[],
                        continued={k: other[-1]['operationId'] for k, other in peers.items()}))


def _isolation(row, projects, pins, identities):
    from product_v011 import PIPE as p
    p.exact(row['runs'], pins)
    runs = {k: (v['registration'], v['ledger']['events']) for k, v in projects.items()}
    starts = [events[0]['startMs'] for reg, events in runs.values()]
    ends = [events[0]['endMs'] for reg, events in runs.values()]
    require(max(starts) < min(ends), 'No concurrency for the four check jobs')
    for name in ('adapterSha256', 'artifactSha256', 'sourceSha256', 'contractSha256', 'sourceCommit'):
        require(len({reg[name] for reg, events in runs.values()}) == len(PROJECTS), 'Borrowed ' + name)
    p.fields(row['crossProject'], ' '.join(PROJECTS))
    require({a['target'] for a in row['crossProject'].values()} == set(PROJECTS), 'Untested project access')
    for key, (reg, events) in runs.items():
        attempt = row['crossProject'][key]
        target = attempt['target']
        require(target == projects[key]['jobs'][0]['response']['result']['crossProject']['target'],
                'Uncorroborated cross-project attempt')
        p.exact(attempt, dict(target=target, authorityId=reg['authorityId'], runId=runs[target][0]['runId'],
                              reference='DENIED', write='DENIED', effects=[]))
    reg, events = runs['parcel']
    restart = row['restart']
    require(len(p.ids(restart['boots'])) == 2, 'Missing controller restart')
    identities.extend(restart['boots'])
    p.exact(restart, dict(boots=restart['boots'], runId=reg['runId'], checkpoint=events[0]['operationId'],
                          resumed=[job['operationId'] for job in events[1:]], repeated=[],
                          before=reg['artifactSha256'], after=reg['artifactSha256']))
    revocation = row['revocation']
    revoked = revocation['projectId']
    identities.append(p.identifier(revocation['requestId']))
    p.exact(revocation, dict(projectId=revoked, authorityId=runs[revoked][0]['authorityId'],
                             runId=runs[revoked][0]['runId'], requestId=revocation['requestId'],
                             events=['GRANTED', 'REVOKED', 'DENIED'], effects=[]))
    _probes(row, projects, identities, max(starts), min(ends))
    p.exact(row['monitor'], {k: dict(runId=reg['runId'], state='COMPLETED', jobs=events)
                             for k, (reg, events) in runs.items()})


def verify(folder, candidate, route, identities):
    from product_v011 import PIPE as p, timestamp
    pins = inventory(folder)
    parent = read_json(folder / 'native.json')
    cutoff = timestamp(read_json(folder / 'audit.json')['capturedAt'])
    subject = dict(schema='runtime-v011-matrix/v2', caseId='PIPE-01', parentOperationId=parent['operationId'],
                   candidateSha256=p.digest({k: candidate[k] for k in p.PINS}))
    runs, receipts, stamps = {}, {}, []
    for key in REQUIRED:
        name = 'matrix/' + key + '.json'
        try:
            row = read_json(folder / name)
            details = ('runs crossProject restart revocation contention fault monitor' if key == 'isolation' else
                       'registration plan jobs business ledger audit')
            p.fields(row, ' '.join(subject) + ' id origin receiptId capturedAt ' + details)
            p.exact({k: row[k] for k in subject}, subject)
            p.exact(row['id'], key)
            p.exact(row['origin'], 'isolated-external-ledger' if key == 'isolation' else 'project-adapter')
            identities.append(p.identifier(row['receiptId']))
            stamp = timestamp(row['capturedAt'])
            require(stamp <= cutoff, 'Matrix observation later than parent audit')
            if key == 'isolation':
                require(max(stamps) <= stamp, 'Premature isolation receipt')
                _isolation(row, runs, receipts, identities)
            else:
                stamps.append(stamp)
                runs[key] = _run(key, row, route, identities)
            receipts[key] = pins[name]
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, RecursionError, StoreError) as error:
            raise ValueError('Invalid PIPE-01 matrix evidence for ' + key) from error
    require(len(set(identities)) == len(identities), 'Reused operation, run, request or receipt')
    require(pins == inventory(folder), 'Matrix evidence drift')
    return receipts
