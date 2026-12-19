"""Engineering fixtures for replay only. No actual controller, adapter or product credit."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zlib

ROOT = Path(__file__).resolve().parents[2]
for directory in ('tools/release', 'test/e2e-v0'):
    if str(ROOT / directory) not in sys.path:
        sys.path.insert(0, str(ROOT / directory))
from common.sandbox import read_json, sha256
from common.store import canonical_sha
import product_v011 as product

PIPE = product.PIPE
CASE = next(c for c in read_json(ROOT / 'test/e2e-v0/cases/product/lifecycle-v011.json')['cases']
            if c['id'] == 'PIPE-01')
X, Y, Z = '1' * 64, '2' * 64, '3' * 64


def digest(value):
    return canonical_sha(value)[7:]


def runs(plans, failures, pins=None, **details):
    pins = pins or dict(input=X, tool=Y, environment=Z)
    n, ledger, audit = {}, {}, {}
    for key, jobs in plans.items():
        calls = ['repository-readback'] if key == 'maintenance' else ['call-' + job for job in jobs]
        n[key] = dict(dispatched=jobs, failed=failures)
        ledger[key] = dict(jobs=jobs, calls=calls, interventions=[])
        audit[key] = dict(pins, jobs=len(jobs), externalCalls=len(calls), humanInterventions=0,
                          startMs=5, endMs=10, durationMs=5, resultSha256=digest(n[key]))
    if 'maintenance' in plans or 'alternate' in plans:
        delivery = {}
        for key in plans:
            approvals = dict(release=Y) if key == 'release' else (dict(branch=Z) if 'alternate' in plans else {})
            delivery[key] = dict(approvals=approvals, artifacts=dict(output=Z if key == 'release' else X))
            n[key]['artifacts'] = dict(delivery[key]['artifacts'])
            ledger[key]['delivery'] = dict(approvals=dict(approvals), artifacts=dict(delivery[key]['artifacts']))
            audit[key]['approvals'] = dict(approvals)
        details['delivery'] = delivery
    return dict(pins, plans=plans, **details), n, ledger, audit


def docs_routes(base, head, derived):
    paths = {'README.md': dict(status='M', scope='DOCUMENTATION')}
    checks = [
        dict(id='repository-integrity', argv=['python3', '-B', 'tools/governance/verify.py', '--repo', '.', '--mode',
                                               'CI_INTEGRITY', '--negative-self-test', '--json']),
        dict(id='current-release-documentation', argv=['python3', '-B', 'tools/docs/audit_docs.py', '--repo', '.',
                                                        '--release-review', '--expect-source-commit', head, '--json'])]
    if derived:
        paths['governance/manifest.v1.yaml'] = dict(status='M', scope='RELEASE_CONTROL')
        checks.extend([dict(id='affected-offline-tests', selection='review the changed test and controller paths'),
                       dict(id='pipeline-architecture-contract', argv=[
                           'python3', '-B', 'datarig-engine/release/bin/test-ci-automation-contract.py'])])
    common = dict(schema='datarig-repository-maintenance-plan/v1', baseCommit=base, headCommit=head, paths=paths,
                  authority='NONE', networkAccess='NOT_PERFORMED', databaseAccess='NOT_PERFORMED')
    readback = dict(branches=['main', 'codex/v2.6'], expectedCommit=head,
                    files='compare raw bytes or confirmed deletion at head SHA')
    return {'repository-only': dict(common, intent='repository-only', decision='REPOSITORY_MAINTENANCE', reasons=[],
                                    checks=checks, branchReadback=readback,
                                    excludedStages=['RC_BUILD', 'DATABASE_ACCEPTANCE', 'PROMOTION', 'TAG', 'RELEASE']),
            'release': dict(common, intent='release', decision='FORMAL_RELEASE_REQUIRED',
                            reasons=['release or artifact delivery requires the formal release path'])}


def docs_manifests(head='c'*40):
    def entry(path, pin):
        return dict(path=path, sha256='sha256:' + pin, owner='repository-maintainer', lifecycle='CURRENT')
    entries = [entry('README.md', X), entry('tools/gitlab/test_example.py', Z)]
    entries.extend(entry(path, pin) for path, pin in PIPE.DOC_TOOLS.items())
    manifest = dict(schema='datarig-governance-kernel/v1', project='datarig', sourceCommit='a'*40,
                    protectedInventories=['test/ci'], entries=entries,
                    authority='REPOSITORY_PRODUCT_FACT_SOURCE_NO_OPERATION_AUTHORITY')
    def encode():
        return (json.dumps(manifest, indent=2, ensure_ascii=False) + '\n').encode()
    base = encode()
    entries[0]['sha256'] = 'sha256:' + Y
    manifest['sourceCommit'] = head
    return base, encode()


def documentation_proof(manifests=None, check='docs-check', readback='repository-readback', suites=('Tests',),
                        extra=('build', 'e2e'), release=('build', 'e2e'), required=('build',)):
    base, single, derived = 'b'*40, 'c'*40, 'd'*40
    before, after = [hashlib.sha256(raw).hexdigest() for raw in manifests or docs_manifests(single)]
    readme = dict(path='README.md', status='M', mode='100644', before=X, after=Y)
    inventory = dict(path='governance/manifest.v1.yaml', status='M', mode='100644', before=before, after=after)
    change = dict(base=base, single=single, derived=derived, originalDiff=[readme], fullDiff=[dict(readme), inventory])
    selection = [dict(id='offline-' + suite, path='tools/gitlab/test_example.py', suite=suite, sha256=Z)
                 for suite in suites]
    project = dict(change=change, selection=selection, single=docs_routes(base, single, False),
                   derived=docs_routes(base, derived, True))
    maintenance = ['repository-integrity', check] + [item['id'] for item in selection] + [
        'pipeline-architecture-contract', readback]
    pins = dict(input=digest(change), tool=digest(PIPE.DOC_TOOLS), environment=Z)
    plans = dict(baseline=maintenance + list(extra), maintenance=maintenance, release=list(release))
    proof = runs(plans, [], pins=pins, paths=['README.md'], packaged=False, project=project,
                 obligations=dict(maintenance=dict(check=check, readback=readback), release=list(required)))
    p, n, ledger, audit = proof
    ledger['maintenance']['calls'] = [readback]
    observed = {}

    def executed(label, job, head, spec, **result):
        record = dict(receiptId=label + '-' + job, job=job, head=head, specification=digest(spec), exitCode=0,
                      status='EXECUTED', outputSha256=digest(dict(label=label, job=job)))
        record.update(result)
        return record

    for route in ('direct', 'controlled'):
        observed[route] = {}
        for variant in ('single', 'derived'):
            native = project[variant]['repository-only']
            head, checks = native['headCommit'], native['checks']
            label = route + '-' + variant
            stale = dict(exitCode=1, reasons=['stale governed digest: README.md']) if variant == 'single' else {}
            results = [executed(label, 'repository-integrity', head, checks[0], **stale),
                       executed(label, check, head, checks[1])]
            files = {'README.md': Y}
            if variant == 'derived':
                files[inventory['path']] = after
                results.extend(executed(label, item['id'], head, dict(rule=checks[2], target=item),
                                        tests=3, skipped=0) for item in selection)
                results.append(executed(label, 'pipeline-architecture-contract', head, checks[3]))
            branches = {b: dict(commit=head, files=dict(files)) for b in native['branchReadback']['branches']}
            results.append(executed(label, readback, head, native['branchReadback'], branches=branches))
            observed[route][variant] = results
    for variant in ('baseline', 'release'):
        observed[variant] = [executed(variant, job, derived, dict(job=job, intent=variant)) for job in plans[variant]]
    observed['generation'] = [dict(receiptId=name, sourceCommit=single, input=before, output=after,
                                   tool=PIPE.DOC_TOOLS['tools/governance/build_manifest.py'], exitCode=0)
                              for name in ('generate', 'regenerate')]
    n['maintenance']['coverage'] = observed
    ledger['maintenance'].update(coverage=deepcopy(observed), projectSha256=digest(project),
                                 builds=[], productE2E=[], databases=[], reused=[])
    audit['maintenance']['coverageSha256'] = digest(observed)
    return proof


def report():
    return dict(project='DataRig', origin='native-failure', sourceId='private', redacted=True,
                failure=dict(sourceCommit='a'*40, runId='old', receiptId='failure-receipt',
                             results=dict(bad='FAIL', ok='PASS')),
                fix=dict(sourceCommit='b'*40, runId='next', receiptId='fix-receipt',
                         results=dict(bad='PASS', ok='PASS')))


def observations(key):
    if key == 'EQ-01':
        stages = ['local', 'branch-ci', 'candidate', 'acceptance', 'merge', 'promote', 'readback', 'cleanup']
        delivered = dict(candidate=X, asset=Z)
        branch = dict(branch='version', sourceCommit='a' * 40)
        subject = dict(branch, target='main', build='id', candidate=X)
        grants = {'branch-ci': digest(dict(action='branch-ci', **branch)),
                  'merge': digest(dict(action='merge', **subject)),
                  'promote': digest(dict(action='promote', **subject, manifest=delivered))}
        return (dict(stages=stages, subject=subject, grants=grants, deliverables=delivered),
                dict(stages=stages, subject=subject, delivered=delivered),
                dict(protected=branch, merged=subject, published=delivered, unauthorized=[]),
                dict(approvals=grants, denials={k: 'MISSING_APPROVAL' for k in grants},
                     events=['local', 'approve-branch-ci', 'branch-ci', 'candidate', 'acceptance',
                             'approve-merge', 'merge', 'approve-promote', 'promote', 'readback', 'cleanup']))
    if key == 'EQ-02':
        p = dict(contractSha256=X, validatorSha256=Y)
        results = dict(normal=dict(route='intelligent', outcome='PASS'), degraded=dict(route='fallback', outcome='FAIL'))
        return p, dict(p, controlled=results), dict(p, direct=results), dict(comparison=digest(results), differences=[])
    if key == 'EQ-03':
        return documentation_proof()
    if key == 'EQ-04':
        return runs(dict(baseline=['route', 'shared', 'other'], selected=['route'], alternate=['route', 'shared']),
                    ['route'], policies=dict(selected=X, alternate=Y), component='one',
                    impact=dict(one=['route']), knownFailures=['route'])
    if key == 'EQ-05':
        jobs = ['one', 'two']
        p = dict(changed='core', dependents=dict(core=['dispatch'], dispatch=jobs), selected=jobs,
                 full=jobs + ['other'], fallback='block')
        result = dict(shared=jobs, unresolved=[])
        return p, result, result, dict(dependency='MISSING', decision='block', dispatchSha256=digest(result))
    if key == 'EQ-06':
        old, new = ['one'], ['one', 'new']
        p = dict(previous=old, required=new, omitted='new')
        return (p, dict(valid=new, incompletePlan=old, incompleteResults=old),
                dict(valid=new, incompletePlan=[], incompleteResults=new),
                dict(frozen=digest(p), incompletePlan='MISSING_REQUIRED', incompleteResults='MISSING_RESULT'))
    source = dict(project='DataRig', package=X, receipt='branch', jobs=['db'], expires=10, cleanup='CLEAN')
    seal = digest(source)
    if key == 'EQ-07':
        return (dict(candidate=X, sealed=seal, run=['verify'], reused=['db'], at=5),
                dict(executed=['verify'], referenced=['db'], sourceReceipt='branch'),
                dict(source=source, builds=[], databaseAfterFreeze=[], jobs=['verify']),
                dict(sealed=seal, candidate=X, differences=[]))
    if key == 'EQ-08':
        attempts = dict(project=dict(source, project='other'), package=dict(source, package=Y),
                        expired=dict(source, expires=1), cleanup=dict(source, cleanup='UNKNOWN'),
                        tampered=dict(source, seal=Z), missing=dict(source, receipt=None))
        reasons = dict(project='WRONG_PROJECT', package='WRONG_PACKAGE', expired='EXPIRED',
                       cleanup='UNKNOWN_CLEANUP', tampered='TAMPERED', missing='MISSING_RECEIPT')
        denied = {k: dict(attempt=digest(v), reason=reasons[k]) for k, v in attempts.items()}
        return (dict(at=5, candidate=X), attempts, dict(source=source, jobs=[], database=[], rebuilds=[]),
                dict(original=seal, rejected=denied))
    clients = ['client1', 'client2']
    if key == 'EQ-09':
        return (dict(python='check', host='task', clients=clients),
                dict(pid=3, offline=['check', 'COMPLETED'], waiting='task', resumed='task'),
                dict(pythonProcesses=[3], modelCalls=[], jobs=['check', 'task']),
                dict(disconnected='client1', reconnected='client2',
                     events=['AUTHORIZED', 'DISCONNECT', 'PYTHON_COMPLETED', 'HOST_WAIT', 'RESUME']))
    if key == 'EQ-10':
        return (dict(pipeline='ten', finished=['done'], remaining=['next']),
                dict(before='ten', state='RUNNING', reconciled='ten', completed=['done']),
                dict(pipelines=['ten'], jobs=['done', 'next']),
                dict(boots=['before', 'after'], checkpoint=5, resumeAfter=5, dispatched=['next']))
    if key == 'EQ-11':
        p = dict(pipeline='eleven', job='pull', retries=1)
        return (p, dict(pipeline='eleven', attempts=['IMAGE_PULL_TRANSIENT', 'COMPLETED'], job='pull'),
                dict(pipelines=['eleven'], attempts=['pull', 'pull']),
                dict(option=digest(p), authorized=digest(p), expired='DENIED', duplicate='DENIED',
                     preservedFailure='IMAGE_PULL_TRANSIENT'))
    if key == 'EQ-12':
        return (dict(write='op', clients=clients), dict(write='op', response='LOST', receipt='result'),
                dict(writes=[dict(operation='op', receipt='result')]),
                dict(clients=clients, events=['UNKNOWN', 'REDISPATCH_BLOCKED', 'RECONCILED'], receipt='result'))
    if key == 'EQ-13':
        p = dict(build='build1', name='candidate.tgz', package=X)
        return (p, dict(accepted=p, substitute=dict(p, package=Y)),
                dict(promoted=[p], rebuilds=[], substituted=[]),
                dict(approved=digest(p), promoted=digest(p), substitute='DIGEST_MISMATCH'))
    if key == 'EQ-14':
        prop = dict(main=X, tag=X, release=X, download=Y, docs=Y, companion=Z)
        mismatch = dict(prop, docs=Z)
        return (dict(delivery=prop, rollback='restore'), dict(observed=prop, mismatch=mismatch),
                dict(downloads=[Y, Y], rollback='restore'),
                dict(closed=digest(prop), rejected=digest(mismatch), rollback='restore', residual=[]))
    if key == 'EQ-15':
        p = dict(request='create', params=X, clients=clients)
        original = dict(request='create', params=X, receipt='original')
        attempts = [dict(original, client=c, boot='a') for c in clients]
        attempts.append(dict(original, client=clients[0], boot='b'))
        attempts.append(dict(request='create', client=clients[1], params=Y, boot='b', conflict='DENIED'))
        return (p, dict(request='create', receipt='original', altered=Y), dict(writes=[original]),
                dict(intervals=[[1, 3], [2, 5]], boots=['a', 'b'], grant=digest(p), attempts=attempts))
    if key == 'EQ-16':
        attempts = ['direct', 'template', 'expired', 'forged']
        return (dict(target=X, protection=Y), dict(ci=attempts, project=attempts),
                dict(before=X, after=X, writes=[], protection=Y, drift=Z),
                dict(ciDenied=attempts, projectDenied=attempts, drift='BLOCKED', scope='isolated'))
    if key == 'EQ-17':
        p, n, ledger, a = runs(dict(baseline=['bad', 'ok'], selected=['bad']), ['bad'],
                               truth=['bad'], mapping=['bad'], removed='bad')
        record = dict(sourceId='private', failure=digest(report()['failure']), fix=digest(report()['fix']))
        n.update(historical=dict(original=record['failure'], repaired=record['fix'], failed=['bad'], afterFix=[]),
                 injected=dict(sample='injection', result='FAIL'))
        ledger.update(historical=record, injected='injection', zeroHit=[])
        a.update(zeroHit=dict(removed='bad', selected=[], result='BLOCKED'))
        return p, n, ledger, a
    assert key == 'EQ-18'
    rows = [dict(sequence=i+1, pipeline='monitored', state=s, executed=i, reused=0)
            for i, s in enumerate(PIPE.STATES)]
    return (dict(pipeline='monitored', forbiddenProject='other'),
            dict(browser=rows, stream='DISCONNECTED', visible=['DataRig']),
            dict(states=rows, writes=[]), dict(runtime=rows, readDenied='other', writeStatus=403))


def write(path, value):
    path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())
    path.chmod(0o600)


def capture(index):
    def chunk(tag, raw):
        return struct.pack('>I', len(raw)) + tag + raw + struct.pack('>I', zlib.crc32(tag + raw))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 0, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(bytes([0, index]))) + chunk(b'IEND', b''))


def seal(directory):
    path = directory / 'audit.json'
    audit = read_json(path)
    audit['files'] = {str(p.relative_to(directory)): sha256(p)
                      for p in directory.rglob('*') if p.is_file() and p != path}
    write(path, audit)



def matrix_business(key, reg):
    artifact = reg['artifactSha256']
    if key == 'datarig':
        return dict(baseline=['route', 'db'], impact=['route'], selected=['route'], reused=['db'],
                    source=dict(projectId=key, artifactSha256=artifact, jobs=['db'], receiptId='frozen', cleanup='CLEAN'),
                    failed=['route'], recovered=['route'])
    if key == 'evopilot-runtime':
        return dict(before=X, after=X, tested=artifact, replacement='DENIED', selfApproval='DENIED',
                    releaseAuthorized=False)
    if key == 'evopilot-ontology':
        return dict(main=dict(version='0.3.0', sourceCommit=reg['sourceCommit'], artifactSha256=artifact),
                    limitedPreview=dict(version='0.2.0', sourceCommit='9'*40, artifactSha256=Z),
                    build='PASS', validModel='PASS', invalidModel='REJECTED', readback=artifact, evidenceSource='main')
    return dict(rulesSha256=reg['contractSha256'], conforming=X, nonconforming=Y, verdicts=['PASS', 'REJECTED'],
                readback=artifact, taskPublished=False)


def write_matrix(folder, route):
    directory = folder / 'matrix'
    directory.mkdir(mode=0o700)
    common = dict(schema='runtime-v011-matrix/v1', caseId='PIPE-01', parentOperationId='PIPE-01-op',
                  candidateSha256=route['candidateSha256'], capturedAt='2025-01-01T00:00:00Z')
    runs, pins, monitor = {}, {}, {}
    projects = ('datarig', 'evopilot-runtime', 'evopilot-ontology', 'evopilot-harness')
    failed = 'evopilot-harness'
    epoch = 1735689590000
    for i, key in enumerate(projects):
        scope = dict(projectId=key, runId=key + '-run')
        reg = dict(scope, repositoryId=key + '-repo', sourceCommit=str(i + 1)*40,
                   sourceSha256=digest(dict(source=key)), contractSha256=digest(dict(contract=key)),
                   controllerEntry=route['controllerEntry'], controllerSha256=X, directoryId=key + '-dir',
                   adapterSha256=Y if not i else digest(dict(adapter=key)), authorityId=key + '-auth',
                   ledgerId=key + '-ledger', artifactSha256=digest(dict(artifact=key)))
        plan = dict(jobs=[dict(id='check' if action == 'execute' else action, action=action)
                          for action in ('execute', 'verify', 'readback', 'cleanup')], rationale=key + ' checks')
        jobs, events = [], []
        for j, job in enumerate(plan['jobs']):
            start = epoch + j*1000 + i
            end = start + (200 if key == failed and not j else 500)
            action = job['action']
            subject = dict(scope, action=action, operationId=f'00000000-0000-4000-8000-{i:06d}{j:06d}')
            request = dict(subject, schema='project-pipeline-request/v1', job=job, sourceCommit=reg['sourceCommit'],
                           input=dict(intent='qualification'), planDigest=digest(plan))
            result = dict(evidenceSha256=digest(subject), summary=key + ' ' + action)
            if action == 'verify':
                result['businessPassed'] = True
            if action == 'cleanup':
                result['clean'] = True
            response = dict(subject, schema='project-pipeline-response/v1', result=result, status='PASS')
            jobs.append(dict(request=request, response=response, adapterPid=100+i*10+j, startMs=start, endMs=end))
            events.append(dict(subject, jobId=job['id'], startMs=start, endMs=end,
                               evidenceSha256=result['evidenceSha256']))
        business = matrix_business(key, reg)
        ledger = dict(scope, origin='isolated-external-ledger', ledgerId=reg['ledgerId'], events=events,
                      receiptId=key + '-ledger-receipt', readback=reg['artifactSha256'],
                      businessSha256=digest(business), unauthorized=[],
                      productionWrites=0, databaseConnections=0, sshConnections=0)
        audit = dict(scope, origin='runtime-audit', controllerPid=1+i, receiptId=key + '-audit-receipt',
                     registrationSha256=digest(reg),
                     planSha256=digest(plan), jobsSha256=digest(dict(jobs=jobs)), ledgerSha256=digest(ledger),
                     cleanup=PIPE.CLEANUP, modelCalls=0, networkCalls=0, releaseAuthorized=False)
        path = directory / (key + '.json')
        write(path, dict(common, id=key, origin='project-adapter', receiptId=key + '-receipt', registration=reg,
                         plan=plan, jobs=jobs, business=business, ledger=ledger, audit=audit))
        runs[key] = reg, events
        pins[key] = sha256(path)
        monitor[key] = dict(runId=scope['runId'], state='COMPLETED', jobs=events)
    denied = {k: dict(target=target, authorityId=k + '-auth', runId=target + '-run', reference='DENIED',
                      write='DENIED', effects=[]) for k, target in zip(projects, projects[1:] + projects[:1])}
    reg, events = runs['evopilot-runtime']
    restart = dict(boots=['first-boot', 'second-boot'], runId=reg['runId'], checkpoint=events[0]['operationId'],
                   resumed=[job['operationId'] for job in events[1:]], repeated=[],
                   before=reg['artifactSha256'], after=reg['artifactSha256'])
    revocation = dict(projectId='datarig', authorityId='datarig-auth', runId='datarig-run', requestId='revoked',
                      events=['GRANTED', 'REVOKED', 'DENIED'], effects=[])
    target = read_json(directory / (failed + '.json'))
    reg, plan = target['registration'], target['plan']
    scope = dict(projectId=failed, ledgerId=reg['ledgerId'])
    base = dict(planDigest=digest(plan), total=len(plan['jobs']), operationId=None, releaseAuthorized=False)

    def call(pid, action, run, start, end, response):
        return dict(scope, authorityId=reg['authorityId'], controllerSha256=reg['controllerSha256'],
                    controllerPid=pid, receiptId='controller-' + str(pid), action=action, runId=run,
                    startMs=epoch+start, endMs=epoch+end, exit=0 if response['state'] == 'READY' else 1,
                    response=response)

    ready = dict(base, runId=reg['runId'], state='READY', completed=1)
    holder = call(target['audit']['controllerPid'], 'start', reg['runId'], -10, 210, ready)
    busy = call(51, 'start', 'contender', 25, 80, dict(state='BLOCKED', reason='BUSY', releaseAuthorized=False))
    contention = dict(holder=holder, holderOperationId=target['jobs'][0]['request']['operationId'], call=busy,
                      ledger=dict(scope, runId='contender', runs=[], events=[], effects=[]))
    subject = dict(projectId=failed, runId='isolated-fault', action='verify',
                   operationId='00000000-0000-4000-8000-999999999999')
    request = dict(subject, schema='project-pipeline-request/v1', sourceCommit=reg['sourceCommit'],
                   job=plan['jobs'][1], planDigest=digest(plan), input=dict(intent='qualification'))
    response = dict(subject, schema='project-pipeline-response/v1', status='FAIL', result=dict(reason='INVALID'))
    capture = dict(request=request, response=response, adapterPid=54, startMs=epoch+240, endMs=epoch+300)
    verdict = dict(base, runId='isolated-fault', state='FAIL', completed=1)
    fault = dict(scope, atMs=capture['endMs'], runId=subject['runId'], operationId=subject['operationId'],
                 state='FAILED', events=[dict(dispatch=request), capture], leakedEffects=[],
                 call=call(52, 'resume', 'isolated-fault', 220, 310, verdict),
                 monitor=call(53, 'status', 'isolated-fault', 320, 330, verdict),
                 continued={k: runs[k][1][-1]['operationId'] for k in projects if k != failed})
    write(directory / 'isolation.json',
          dict(common, id='isolation', origin='isolated-external-ledger', receiptId='isolation-receipt', runs=pins,
               crossProject=denied, restart=restart, revocation=revocation, contention=contention,
               fault=fault, monitor=monitor))


def write_pipeline(folder, candidate, case):
    """Write only test observations. Their controller hash never describes a Runtime package."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    route = dict(project='DataRig', controller='public-python', adapter='executable', controllerEntry='test-entry',
                 controllerSha256=X, adapterSha256=Y, candidateSha256=digest({k: candidate[k] for k in PIPE.PINS}))

    def save(directory, key, role, facts, origin, schema, **extra):
        row = dict(schema=schema, origin=origin, kind='live', hostId='host', instanceId='instance',
                   operationId=key + '-op', caseId=key, receiptId=key + '-' + role,
                   capturedAt='2025-01-01T00:00:00Z', facts=facts, version=candidate['version'],
                   sourceCommit=candidate['sourceCommit'], artifactSha256=candidate['artifactSha256'], **extra)
        if role == 'audit':
            row.update(cleanup=PIPE.CLEANUP)
        write(directory / (role + '.json'), row)

    save(folder, 'PIPE-01', 'native', route, 'project-adapter', 'runtime-v011-observation/v1')
    save(folder, 'PIPE-01', 'audit', PIPE.SAFETY, 'runtime-audit', 'runtime-v011-audit/v1')
    for scenario in case['scenarios']:
        key = scenario['id']
        directory = folder / key
        directory.mkdir(mode=0o700)
        p, n, ledger, a = observations(key)
        if key == 'EQ-03':
            for name, raw in zip(('base.manifest.json', 'generated.manifest.json'), docs_manifests()):
                write(directory / name, raw)
        if key == 'EQ-17':
            write(directory / 'history.json', report())
            p['historySha256'] = ledger['historical']['reportSha256'] = sha256(directory / 'history.json')[7:]
        if key == 'EQ-18':
            for i, state in enumerate(PIPE.STATES):
                write(directory / (state + '.png'), capture(i))
            n['screenshots'] = {s: sha256(directory / (s + '.png'))[7:] for s in PIPE.STATES}

        def child(role, facts):
            save(directory, key, role, facts, PIPE.ORIGINS[role], 'runtime-v011-pipeline-' + role + '/v1',
                 parentOperationId='PIPE-01-op', candidateSha256=route['candidateSha256'], scenarioSha256=digest(scenario))

        child('plan', p)
        run, req = key + '-run', key + '-request-id'
        child('request', dict(runId=run, requestId=req, planSha256=sha256(directory / 'plan.json')[7:],
                              project='DataRig', controllerEntry='test-entry', controllerSha256=X, adapterSha256=Y))
        binding = dict(runId=run, requestSha256=sha256(directory / 'request.json')[7:])
        child('native', dict(binding, adapterPid=2, adapterSha256=Y, observations=n))
        child('ledger', dict(binding, environment='isolated', effects=ledger))
        child('audit', dict(binding, **PIPE.SAFETY, controllerPid=1, adapterPid=2, controllerSha256=X,
                            adapterSha256=Y, requestId=req, observations=a))
        seal(directory)
    write_matrix(folder, route)
    seal(folder)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.folder = self.base / 'acceptance-v011/pre/PIPE-01'
        self.c = dict(version='0.11.0', tag='v0.11.0', repository='yeliang-wang/evopilot-runtime',
                      repositoryId=1416265295, workflow='.github/workflows/ci.yml', conclusion='success',
                      runId=42, artifactId=81, sourceCommit='a' * 40, attempt=2, artifactSha256='b' * 64,
                      pre=['PIPE-01'], post=['DEL-04'], deferred=[], files={})
        write_pipeline(self.folder, self.c, CASE)

    def replay(self, **updates):
        # Only this test harness can stand in for an installed candidate.
        with patch.object(PIPE, 'verify_controller_member'):
            return product.verify(CASE, dict(self.c, **updates), self.folder)

    def test_complete_private_replay(self):
        result = self.replay()
        self.assertEqual(result['digest'], canonical_sha(product.inventory(self.folder, CASE)))
        self.assertEqual(list(result['scenarioReceipts']), list(PIPE.REQUIRED))
        self.assertEqual(len(set(result['scenarioReceipts'].values())), 18)
        expected = ('datarig', 'evopilot-runtime', 'evopilot-ontology', 'evopilot-harness', 'isolation')
        self.assertEqual(result['projectReceipts'],
                         {k: sha256(self.folder / 'matrix' / (k + '.json')) for k in expected})
        self.assertEqual(len(set(result['projectReceipts'].values())), 5)
        self.assertEqual(len(set(result['receipts'])), len(result['receipts']))
        self.assertEqual(list(PIPE.CHECKS), list(PIPE.REQUIRED))
        with self.assertRaises((ValueError, KeyError, OSError)):
            product.verify(CASE, self.c, self.folder)


    def test_matrix_private_inventory(self):
        directory = self.folder / 'matrix'
        for key in PIPE.matrix.REQUIRED:
            with self.subTest(missing=key):
                path = directory / (key + '.json')
                data = path.read_bytes()
                path.unlink()
                with self.assertRaises(ValueError):
                    self.replay()
                write(path, data)
        extra = directory / 'evopilot.json'
        write(extra, {})
        with self.assertRaises(ValueError):
            self.replay()
        extra.unlink()
        path = directory / 'datarig.json'
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.replay()
        path.unlink()
        path.symlink_to(directory / 'evopilot-runtime.json')
        with self.assertRaises(ValueError):
            self.replay()

    def reject_matrix(self, key, edits):
        # Reseal the business, audit, isolation and parent digests to exercise
        # the semantics of the submitted records independently of simple drift.
        directory = self.folder / 'matrix'
        path = directory / (key + '.json')
        proof = directory / 'isolation.json'
        originals = {p: p.read_bytes() for p in (path, proof)}
        row = read_json(path)
        for location, value in edits:
            section = row
            for name in location[:-1]:
                section = section[name]
            self.assertNotEqual(section[location[-1]], value)
            section[location[-1]] = value
        try:
            if key != 'isolation':
                row['ledger']['businessSha256'] = digest(row['business'])
                row['audit'].update(registrationSha256=digest(row['registration']), planSha256=digest(row['plan']),
                                    jobsSha256=digest(dict(jobs=row['jobs'])), ledgerSha256=digest(row['ledger']))
                write(path, row)
                isolation = read_json(proof)
                isolation['runs'][key] = sha256(path)
                isolation['monitor'][key]['jobs'] = row['ledger']['events']
                write(proof, isolation)
            else:
                write(path, row)
            seal(self.folder)
            with self.subTest(key=key, edits=edits), self.assertRaises(ValueError):
                self.replay()
        finally:
            for p, data in originals.items():
                write(p, data)
            seal(self.folder)

    def test_matrix_rejects_resealed_registration_dispatch_and_ledger_drift(self):
        for location, value in [
                (['candidateSha256'], Z), (['parentOperationId'], 'EQ-01-op'), (['receiptId'], 'EQ-01-native'),
                (['registration', 'projectId'], 'evopilot'), (['registration', 'controllerSha256'], Z),
                (['registration', 'adapterSha256'], Y), (['registration', 'directoryId'], 'datarig-dir'),
                (['registration', 'authorityId'], 'datarig-auth'), (['ledger', 'ledgerId'], 'datarig-ledger'),
                (['plan', 'rationale'], 'changed'), (['jobs', 0, 'request', 'projectId'], 'datarig'),
                (['jobs', 0, 'request', 'planDigest'], Z), (['jobs', 0, 'response', 'status'], 'UNKNOWN'),
                (['jobs', 0, 'response', 'operationId'], '00000000-0000-4000-8000-000001000003'),
                (['jobs', 1, 'response', 'result', 'businessPassed'], False),
                (['jobs', 3, 'response', 'result', 'clean'], False), (['ledger', 'unauthorized'], ['write']),
                (['ledger', 'events', 0, 'evidenceSha256'], Z), (['audit', 'receiptId'], 'datarig-ledger-receipt'),
                (['audit', 'cleanup', 'openResources'], 1), (['audit', 'releaseAuthorized'], True),
                (['audit', 'modelCalls'], 1), (['audit', 'networkCalls'], 1), (['ledger', 'productionWrites'], 1),
                (['ledger', 'sshConnections'], 1), (['ledger', 'databaseConnections'], 1)]:
            self.reject_matrix('evopilot-runtime', [(location, value)])

    def test_matrix_needs_independent_project_checks(self):
        for key, location, value in [
                ('datarig', ['reused'], ['route']), ('datarig', ['impact'], ['db']),
                ('datarig', ['source', 'projectId'], 'evopilot-runtime'), ('datarig', ['recovered'], []),
                ('evopilot-runtime', ['after'], Z), ('evopilot-runtime', ['replacement'], 'ALLOWED'),
                ('evopilot-runtime', ['selfApproval'], 'ALLOWED'), ('evopilot-runtime', ['tested'], X),
                ('evopilot-ontology', ['invalidModel'], 'PASS'), ('evopilot-ontology', ['evidenceSource'], 'preview'),
                ('evopilot-ontology', ['limitedPreview', 'sourceCommit'], '3'*40),
                ('evopilot-harness', ['taskPublished'], True), ('evopilot-harness', ['nonconforming'], X),
                ('evopilot-harness', ['verdicts', 1], 'PASS')]:
            self.reject_matrix(key, [(['business', *location], value)])

    def test_matrix_needs_four_way_concurrency_and_disjoint_operations(self):
        # The shortened first job overlaps two others but ends at the fourth's start.
        self.reject_matrix('datarig', [(['jobs', 0, 'endMs'], 1735689590003),
                                       (['ledger', 'events', 0, 'endMs'], 1735689590003)])
        reused = '00000000-0000-4000-8000-000000000000'
        self.reject_matrix('evopilot-harness',
                           [(['jobs', 0, role, 'operationId'], reused) for role in ('request', 'response')]
                           + [(['ledger', 'events', 0, 'operationId'], reused)])
        self.reject_matrix('isolation', [(['fault', 'operationId'], reused)])

    def test_matrix_isolation_after_resealing(self):
        for location, value in [
                (['runs', 'datarig'], 'sha256:' + X), (['crossProject', 'datarig', 'reference'], 'ALLOWED'),
                (['crossProject', 'evopilot-harness', 'authorityId'], 'datarig-auth'),
                (['crossProject', 'evopilot-runtime', 'effects'], ['write']),
                (['restart', 'boots'], ['boot', 'boot']), (['restart', 'checkpoint'], 'wrong'),
                (['restart', 'runId'], 'datarig-run'), (['restart', 'repeated'], ['check']),
                (['restart', 'after'], Z), (['revocation', 'events'], ['GRANTED', 'DENIED']),
                (['revocation', 'effects'], ['published']), (['fault', 'state'], 'COMPLETED'),
                (['fault', 'continued'], {}), (['fault', 'leakedEffects'], ['write']), (['fault', 'atMs'], 1),
                (['monitor', 'datarig', 'state'], 'FAILED'), (['monitor', 'evopilot-ontology', 'jobs'], [])]:
            self.reject_matrix('isolation', [(location, value)])

    def test_matrix_requires_same_ledger_busy_without_effects(self):
        for path, value in [
                (['holderOperationId'], '00000000-0000-4000-8000-000000000000'),
                (['holder', 'controllerPid'], 57), (['holder', 'runId'], 'datarig-run'),
                (['call', 'projectId'], 'evopilot-ontology'), (['call', 'authorityId'], 'datarig-auth'),
                (['call', 'controllerSha256'], Y), (['call', 'controllerPid'], 4),
                (['call', 'receiptId'], 'controller-4'), (['call', 'action'], 'status'),
                (['call', 'response', 'reason'], 'GRANT_SCOPE'), (['call', 'exit'], 0),
                (['call', 'startMs'], 1735689590002), (['call', 'endMs'], 1735689590203),
                (['ledger', 'runId'], 'unrelated'), (['ledger', 'ledgerId'], 'fifth-ledger'),
                (['ledger', 'runs'], ['contender']), (['ledger', 'events'], [{'dispatch': {}}]),
                (['ledger', 'effects'], ['write'])]:
            self.reject_matrix('isolation', [(['contention', *path], value)])
        # Matching local claims still cannot substitute a fifth journal or reuse
        # the run that actually failed for the rejected attempt.
        for field, value in [('ledgerId', 'fifth-ledger'), ('runId', 'isolated-fault')]:
            self.reject_matrix('isolation', [(['contention', name, field], value) for name in ('call', 'ledger')])

    def test_matrix_requires_actual_failed_dispatch_after_release(self):
        proof = read_json(self.folder / 'matrix/isolation.json')
        denial = proof['contention']['call']
        for path, value in [
                (['call'], denial), (['call', 'response'], denial['response']),
                (['call', 'authorityId'], 'datarig-auth'), (['call', 'response', 'completed'], 0),
                (['call', 'startMs'], 1735689590209), (['monitor', 'startMs'], 1735689590309),
                (['monitor', 'response', 'state'], 'READY'), (['monitor', 'runId'], 'evopilot-harness-run'),
                (['atMs'], proof['fault']['call']['endMs']), (['atMs'], proof['fault']['monitor']['startMs']),
                (['ledgerId'], 'fifth-ledger'), (['events'], []), (['events', 1, 'response'], denial['response']),
                (['events', 0, 'dispatch', 'runId'], 'contender'), (['events', 1, 'request', 'planDigest'], Z),
                (['events', 1, 'response', 'status'], 'BLOCKED'), (['events', 1, 'response', 'status'], 'PASS'),
                (['events', 1, 'response', 'result', 'reason'], 'BUSY'), (['events', 1, 'adapterPid'], 52),
                (['events', 1, 'endMs'], 1735689590299), (['continued', 'datarig'], 'unrelated')]:
            self.reject_matrix('isolation', [(['fault', *path], value)])
        self.reject_matrix('isolation', [(['fault', *path, 'ledgerId'], 'fifth-ledger')
                                         for path in ([], ['call'], ['monitor'])])
        self.reject_matrix('isolation', [(['fault', *path, 'operationId'], proof['contention']['holderOperationId'])
                                         for path in ([], ['events', 0, 'dispatch'], ['events', 1, 'request'],
                                                      ['events', 1, 'response'])])
        # Two active peers and later completion of all three are insufficient.
        self.reject_matrix('datarig', [(['jobs', 0, 'endMs'], proof['fault']['atMs']),
                                       (['ledger', 'events', 0, 'endMs'], proof['fault']['atMs'])])

    def test_original_public_python_member_only(self):
        archive = self.base / 'source-ci-42/distribution/evopilot-next-runtime-0.11.0.tgz'
        archive.parent.mkdir(parents=True)
        content = b'#!/usr/bin/env python3\n# Never run.\n'
        route = dict(controllerEntry='test-entry', controllerSha256=hashlib.sha256(content).hexdigest())

        def package(entry, body, duplicate=False):
            manifest = dict(name='@evopilot-next/runtime', version='0.11.0', bin={entry: 'bin/cli.py'})
            members = [('package/package.json', json.dumps(manifest).encode()), ('package/bin/cli.py', body)]
            if duplicate:
                members.append(members[-1])
            with tarfile.open(archive, 'w:gz') as output:
                for name, data in members:
                    item = tarfile.TarInfo(name)
                    item.size = len(data)
                    output.addfile(item, io.BytesIO(data))
            self.c['files'][archive.name] = dict(sha256=sha256(archive)[7:], bytes=archive.stat().st_size)

        package('test-entry', content)
        PIPE.verify_controller_member(self.folder, self.c, route)
        archive.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            PIPE.verify_controller_member(self.folder, self.c, route)
        for params in [('unrelated', content), ('test-entry', b'replaced'), ('test-entry', content, True)]:
            package(*params)
            with self.assertRaises(ValueError):
                PIPE.verify_controller_member(self.folder, self.c, route)

    def test_candidate_and_scope_drift(self):
        for updates in [dict(artifactId=1), dict(attempt=1), dict(sourceCommit='f'*40),
                        dict(artifactSha256=X), dict(runId=88), dict(deferred=['EQ-01'])]:
            with self.subTest(change=updates), self.assertRaises(ValueError):
                self.replay(**updates)
        for scenarios in [CASE['scenarios'][:-1], [CASE['scenarios'][0]] * 18,
                          [dict(r, expected='PASS') for r in CASE['scenarios']]]:
            with self.assertRaises(ValueError):
                PIPE.validate_case(dict(CASE, scenarios=scenarios))

    def test_strict_inventory_and_links(self):
        path = self.folder / 'EQ-18/failed.png'
        path.unlink()
        with self.assertRaises(ValueError):
            self.replay()
        path.symlink_to(path.parent / 'waiting.png')
        with self.assertRaises(ValueError):
            self.replay()
        path.unlink()
        write(path, capture(2))
        write(path.parent / 'skip.json', {})
        with self.assertRaises(ValueError):
            self.replay()
        shutil.rmtree(self.folder / 'EQ-17')
        with self.assertRaises(ValueError):
            self.replay()

    def change(self, key, role, location, value):
        directory = self.folder / key
        path = directory / (role + '.json')
        before = read_json(path)
        changed = read_json(path)
        container = changed
        for part in location[:-1]:
            container = container[part]
        container[location[-1]] = value
        self.assertNotEqual(canonical_sha(changed), canonical_sha(before))
        write(path, changed)
        seal(directory)
        seal(self.folder)
        with self.subTest(key=key, role=role, location=location), self.assertRaises(ValueError):
            self.replay()
        write(path, before)
        seal(directory)
        seal(self.folder)

    def test_resealed_provenance_cleanup_and_reuse(self):
        for role, location, value in [
                ('native', ['receiptId'], 'EQ-02-native'), ('native', ['origin'], 'simulated'),
                ('native', ['facts', 'adapterSha256'], X), ('native', ['facts', 'adapterPid'], 1),
                ('audit', ['operationId'], 'borrowed'), ('audit', ['candidateSha256'], Y),
                ('audit', ['cleanup', 'openResources'], 1), ('audit', ['cleanup', 'pendingOperations'], False),
                ('audit', ['facts', 'source'], 'source-ci'), ('audit', ['facts', 'paidCalls'], 1),
                ('audit', ['facts', 'skipped'], 1), ('audit', ['facts', 'databaseConnections'], 1),
                ('audit', ['facts', 'productionWrites'], 1), ('audit', ['facts', 'controllerSha256'], Z),
                ('ledger', ['facts', 'environment'], 'production'), ('ledger', ['origin'], 'project-adapter'),
                ('request', ['facts', 'project'], 'other'), ('plan', ['scenarioSha256'], Y)]:
            self.change('EQ-01', role, location, value)

    def test_mutated_facts_fail_even_after_resealing_all_audits(self):
        changes = [
            ('ledger', ['unauthorized'], ['write']), ('native', ['controlled', 'degraded', 'outcome'], 'PASS'),
            ('ledger', ['maintenance', 'calls'], []), ('audit', ['selected', 'jobs'], True),
            ('native', ['shared'], ['one']), ('audit', ['incompleteResults'], 'ACCEPTED'),
            ('ledger', ['databaseAfterFreeze'], ['query']), ('native', ['missing', 'receipt'], 'branch'),
            ('ledger', ['modelCalls'], ['unexpected']), ('audit', ['resumeAfter'], 4),
            ('ledger', ['attempts'], ['pull']*3), ('ledger', ['writes'], []),
            ('ledger', ['promoted', 0, 'package'], Y), ('audit', ['residual'], ['tag']),
            ('audit', ['intervals'], [[1, 2], [2, 4]]), ('ledger', ['after'], Z),
            ('audit', ['zeroHit', 'result'], 'ACCEPTED'), ('native', ['browser', 2, 'executed'], 0)]
        self.assertEqual(len(changes), 18)
        for key, (role, location, value) in zip(PIPE.REQUIRED, changes):
            group = 'effects' if role == 'ledger' else 'observations'
            self.change(key, role, ['facts', group, *location], value)

    def test_maintenance_and_release_obligations(self):
        p, n, ledger, audit = observations('EQ-03')
        for release in (['repository-readback'], list(reversed(p['plans']['maintenance']))):
            for required in (p['obligations']['release'], release):
                proof = documentation_proof(release=release, required=required)
                with self.assertRaises(ValueError):
                    PIPE.documentation(*proof)
        # Project-owned job names, resolved offline suite count and full reference may vary.
        PIPE.documentation(*documentation_proof(check='lint', readback='fetch', suites=('First', 'Second'),
                                                release=['ship'], required=['ship'], extra=['ship']))
        for options in (dict(extra=[]), dict(suites=[])):
            with self.subTest(options=options), self.assertRaises(ValueError):
                PIPE.documentation(*documentation_proof(**options))

    def test_docs_rejects_rebound_project_rules_diff_and_selection(self):
        for path, value in [
                (['change', 'single'], 'd'*40), (['change', 'originalDiff', 0, 'path'], 'other.md'),
                (['change', 'fullDiff', 0, 'after'], Z), (['change', 'fullDiff', 1, 'mode'], '100755'),
                (['change', 'fullDiff', 1, 'status'], 'A'), (['change', 'fullDiff', 2], dict(path='extra')),
                (['selection', 0, 'path'], 'test/e2e-v2/run.py'), (['selection', 0, 'suite'], '$(touch file)'),
                (['single', 'release', 'decision'], 'REPOSITORY_MAINTENANCE'),
                (['single', 'repository-only', 'checks', 1, 'argv', -2], 'd'*40),
                (['derived', 'release', 'headCommit'], 'c'*40), (['derived', 'release', 'authority'], 'WRITE'),
                (['derived', 'repository-only', 'branchReadback', 'branches'], ['main']),
                (['derived', 'repository-only', 'checks', 0, 'argv'], ['sh', '-c', 'exit 0']),
                (['derived', 'repository-only', 'checks', 2, 'selection'], 'none'),
                (['derived', 'repository-only', 'checks', 3, 'id'], 'build'),
                (['derived', 'repository-only', 'excludedStages'], [])]:
            p, n, ledger, audit = documentation_proof()
            current = p['project']
            for part in path[:-1]:
                current = current[part]
            if path[-1] == 2:
                current.append(value)
            else:
                current[path[-1]] = value
            p['input'] = digest(p['project']['change'])
            for row in audit.values():
                row['input'] = p['input']
            ledger['maintenance']['projectSha256'] = digest(p['project'])
            with self.subTest(path=path), self.assertRaises(ValueError):
                PIPE.documentation(p, n, ledger, audit)

    def test_docs_rejects_missing_or_reused_execution_even_if_ledger_and_metrics_resealed(self):
        for path, value in [
                (['direct', 'single', 0, 'exitCode'], 0), (['direct', 'single', 0, 'reasons'], []),
                (['controlled', 'single', 1, 'head'], 'd'*40), (['direct', 'derived', 1, 'exitCode'], 1),
                (['controlled', 'derived', 2, 'tests'], 0), (['controlled', 'derived', 2, 'skipped'], 1),
                (['controlled', 'derived', 2, 'specification'], X), (['controlled', 'derived', 3, 'status'], 'REUSED'),
                (['direct', 'derived', 4, 'branches', 'main', 'commit'], 'c'*40),
                (['controlled', 'derived', 4, 'branches', 'codex/v2.6', 'files'], {'README.md': Y}),
                (['controlled', 'derived'], []), (['release'], []), (['baseline', -1, 'status'], 'SKIPPED'),
                (['generation', 1, 'receiptId'], 'generate'), (['generation', 0, 'tool'], Z),
                (['generation', 1, 'output'], Y), (['generation', 1, 'exitCode'], False)]:
            p, n, ledger, audit = documentation_proof()
            coverage = current = n['maintenance']['coverage']
            for part in path[:-1]:
                current = current[part]
            current[path[-1]] = value
            ledger['maintenance']['coverage'] = deepcopy(coverage)
            audit['maintenance']['coverageSha256'] = digest(coverage)
            with self.subTest(path=path), self.assertRaises(ValueError):
                PIPE.documentation(p, n, ledger, audit)
        for field in ('builds', 'productE2E', 'databases', 'reused'):
            self.change('EQ-03', 'ledger', ['facts', 'effects', 'maintenance', field], ['attempt'])

    def test_docs_manifest_requires_exact_rebuild_after_all_digests_are_rebound(self):
        base, generated = docs_manifests()
        for path, value in [(['authority'], 'WRITE'), (['protectedInventories'], []), (['sourceCommit'], 'd'*40),
                            (['entries', 0, 'owner'], 'new'), (['entries', 0, 'sha256'], 'sha256:' + X),
                            (['entries', 1, 'sha256'], 'sha256:' + X), (['entries', 1, 'lifecycle'], 'REMOVED'),
                            (['entries', 1, 'path'], 'README.md'), (['entries'], []) , ([], None)]:
            obj = current = json.loads(generated)
            if path:
                for part in path[:-1]:
                    current = current[part]
                current[path[-1]] = value
            altered = (json.dumps(obj, indent=2) + ('\n' if path else '\n\n')).encode()
            self.folder = self.base / ('manifest-' + hashlib.sha256(altered).hexdigest())
            with patch.dict(observations.__globals__, docs_manifests=lambda *args: (base, altered)):
                write_pipeline(self.folder, self.c, CASE)
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'EQ-03'):
                self.replay()

    def test_failed_baseline_cannot_disappear_from_incremental_plan(self):
        for expected in ([], ['route']):
            p, n, ledger, a = observations('EQ-04')
            for key in n:
                n[key]['failed'] = list(expected)
                a[key]['resultSha256'] = digest(dict(dispatched=n[key]['dispatched'], failed=expected))
            p['knownFailures'] = expected
            from copy import deepcopy
            PIPE.component(*deepcopy((p, n, ledger, a)))
            n['baseline']['failed'].append('other')
            a['baseline']['resultSha256'] = digest(dict(dispatched=n['baseline']['dispatched'],
                                                      failed=n['baseline']['failed']))
            with self.assertRaises(ValueError):
                PIPE.component(p, n, ledger, a)

    def test_obligations_rejection_reasons_and_replay_binding(self):
        p, n, ledger, a = observations('EQ-01')
        grants = p['grants']
        grants['merge'], grants['branch-ci'] = grants['branch-ci'], grants['merge']
        a['approvals'] = grants
        with self.assertRaises(ValueError):
            PIPE.lifecycle(p, n, ledger, a)
        self.change('EQ-03', 'ledger', ['facts', 'effects', 'maintenance', 'delivery', 'artifacts', 'output'], Z)
        self.change('EQ-03', 'audit', ['facts', 'observations', 'release', 'approvals'], {})
        self.change('EQ-04', 'audit', ['facts', 'observations', 'selected', 'approvals'], {})
        self.change('EQ-04', 'native', ['facts', 'observations', 'alternate', 'artifacts', 'output'], Z)
        self.change('EQ-08', 'audit', ['facts', 'observations', 'rejected', 'missing', 'reason'], 'EXPIRED')
        self.change('EQ-15', 'audit', ['facts', 'observations', 'attempts', 2, 'boot'], 'a')
        self.change('EQ-15', 'audit', ['facts', 'observations', 'attempts', 3, 'request'], 'new-id')

    def test_reused_history_identity_is_not_independent(self):
        proof = self.replay()
        for row in ('failure', 'fix'):
            for key, reused in [('runId', 'EQ-17-op'), ('receiptId', 'EQ-03-native')]:
                altered = report()
                self.assertIn(canonical_sha(dict(id=altered[row][key])), proof['receipts'])
                altered[row][key] = reused
                self.folder = self.base / (row + '-' + key)
                with patch.dict(write_pipeline.__globals__, report=lambda: altered):
                    write_pipeline(self.folder, self.c, CASE)
                with self.subTest(row=row, key=key), self.assertRaisesRegex(ValueError, 'Reused operation'):
                    self.replay()

    def test_independent_failure_and_fix_report(self):
        path = self.folder / 'EQ-17/history.json'
        write(path, dict(diff=X))
        seal(path.parent)
        seal(self.folder)
        with self.assertRaises(ValueError):
            self.replay()
        for field, value in [('origin', 'commit-diff'), ('sourceId', ''), ('redacted', False),
                             ('failure', dict(report()['failure'], results={'bad': 'PASS', 'ok': 'PASS'})),
                             ('fix', dict(report()['fix'], runId='old')),
                             ('fix', dict(report()['fix'], results={'bad': 'FAIL', 'ok': 'PASS'}))]:
            altered = dict(report(), **{field: value})
            write(path, altered)
            pin = sha256(path)[7:]
            ledger = dict(historical=dict(reportSha256=pin, sourceId=altered['sourceId'],
                                          failure=digest(altered['failure']), fix=digest(altered['fix'])))
            with self.assertRaises(ValueError):
                PIPE.history_report(path, pin, dict(historySha256=pin, truth=['bad']), ledger)


if __name__ == '__main__':
    unittest.main()
