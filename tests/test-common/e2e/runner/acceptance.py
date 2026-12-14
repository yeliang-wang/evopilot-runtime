"""Versioned acceptance runner shared by the release controller and the test CLI."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

from common.sandbox import Observation, execute_cases, order_cases, read_json, require, sha256
from common.store import RunStore, canonical_sha

ROOT = Path(__file__).resolve().parents[4]
BASE = ROOT / 'tests/e2e-v0'
sys.path.insert(0, str(BASE))
import product

SEQUENCE = ['sandbox-delta', 'version-contract-and-case-delta', 'sandbox-self-tests', 'product-work',
            'local-validation', 'source-ci', 'candidate-acceptance', 'independent-decision', 'promotion',
            'public-readback', 'fresh-install-and-docs']


def registry(c, target, roadmap):
    require(roadmap['sequence'] == SEQUENCE and 'version-acceptance' in roadmap['scope'],
            'Update the sandbox and version acceptance before product work')
    versions = {}
    pins = target['versionRegistry']
    require(set(pins) == {'0.9.0', '0.10.0'} and c['version'] == '0.10.0', 'Unregistered version')
    for version, pin in pins.items():
        folder = BASE / 'versions'
        entry = folder / (version + '.json')
        require(sha256(entry)[7:] == pin, 'Registration drift')
        registration = read_json(entry)
        path = folder / (version + '-contract.json')
        data = read_json(path)
        require(registration['version'] == data['version'] == version and
                registration['status'] == ('active' if version == c['version'] else 'historical') and
                registration['contract'] == path.name and sha256(path)[7:] == registration['sha256'],
                'Version contract mismatch')
        versions[version] = data
    current = versions[c['version']]
    previous = versions[current['previous']]
    require(current['sourceCommit'] == c['sourceCommit'] and previous is not current, 'Version binding')
    for name, digest in current['inputs'].items():
        path = ROOT / name
        require(path.resolve() == path and path.is_relative_to(ROOT) and sha256(path)[7:] == digest,
                'Version input drift: ' + name)
    official = read_json(ROOT / 'governance/acceptance-v010.json')
    for phase in ('pre', 'post', 'deferred'):
        require(current[phase] == c[phase] == [row['id'] for row in official['cases'] if row['phase'] == phase],
                'Acceptance drift: ' + phase)
    historical = [key for kind in ('carry', 'change', 'retire') for key in current[kind]]
    require(sorted(historical) == sorted(previous['pre'] + previous['post']), 'Incomplete history')
    mapped = {key for kind in ('carry', 'change') for keys in current[kind].values() for key in keys}
    require(not mapped.intersection(current['add']) and
            mapped.union(current['add']) == set(c['pre'] + c['post']), 'Incomplete delta')
    profiles = read_json(BASE / 'profiles/acceptance.json')
    require(profiles['offline'] == ['regression', 'dashboard'] and
            profiles['candidate'] == profiles['offline'] + ['expert', 'documentation'] and
            profiles['published'] == profiles['candidate'] + ['download'], 'Wrong phase order')
    groups = profiles['groups']
    require(groups == dict(regression=list(product.CATALOG['nodeTests']), dashboard=['DASH-01', 'DASH-02'],
                           expert=['EXPERT-SIMULATED'], documentation=['DOCS-CI'], download=c['post']),
            'Invalid case grouping')
    for mode, wanted in [('candidate', c['pre']), ('published', c['pre'] + c['post'])]:
        require(sorted(key for g in profiles[mode] for key in groups[g]) == sorted(wanted), 'Partial profile')
    return profiles


def freeze(c, tool, mode, distribution, designs, binding=None):
    require(mode in ('offline', 'candidate', 'published'), 'Unknown profile')
    for path in [designs] + ([] if mode == 'offline' else [distribution]):
        require(path and path.is_absolute() and path.resolve() == path and path.is_dir()
                and not path.is_relative_to(ROOT), 'Use canonical private input directories')
    profiles = read_json(BASE / 'profiles/acceptance.json')
    groups = profiles[mode]
    cases = order_cases([dict(id=g, dependsOn=groups[max(0, i-1):i], checks=profiles['groups'][g])
                         for i, g in enumerate(groups)])
    return dict(schema='runtime-version-e2e/v1', releaseAttempt=binding, productVersion=c['version'], sourceCommit=c['sourceCommit'],
                toolDigest=tool, contractDigest=canonical_sha(c), mode=mode, cases=cases, deferred=c['deferred'],
                distribution=str(distribution) if mode != 'offline' else None, designs=str(designs),
                inputs=product.validate_inputs(c, mode, distribution, designs))


def artifacts(folder):
    require(folder.is_dir() and folder.resolve() == folder, 'Missing evidence directory')
    files = {}
    for path in folder.rglob('*'):
        require(not path.is_symlink(), 'Linked evidence')
        if path.is_file():
            files[str(path.relative_to(folder))] = sha256(path)
    require(files, 'Empty observation')
    return files


class Executor:
    def __init__(self, directory, c, plan, github_get):
        self.directory, self.c, self.plan, self.github_get = directory, c, plan, github_get

    def start(self, case, operation_id):
        folder = self.directory / operation_id
        folder.mkdir(mode=0o700)
        try:
            source = self.plan['distribution']
            observed = product.exercise(case['id'], self.c, Path(source) if source else None, folder, self.github_get)
            return Observation(operation_id, 'PASS', dict(checks=case['checks'], observed=observed,
                                                         files=artifacts(folder)), True)
        except (ValueError, TypeError, KeyError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
            # Only a confirmed non-zero read-only command may be retried explicitly.
            known = (case['id'] in ('documentation', 'regression')
                     and isinstance(exc, subprocess.CalledProcessError) and exc.returncode > 0)
            return Observation(operation_id, 'FAIL', dict(error=type(exc).__name__, detail=str(exc)[:300]), known)

    def observe(self, operation_id):
        # Interrupted without durable proof. Neither invoke a second host nor infer success from files.
        return Observation(operation_id, 'UNKNOWN', dict(reason='UNCONFIRMED_OPERATION'))


def summarize(record, executor):
    plan = executor.plan
    rows = (record.state() or {}).get('cases', {})
    items, receipts, observed = {}, {}, {}
    retryable = False
    require(set(rows) <= {'runtime:' + case['id'] for case in plan['cases']}, 'Foreign acceptance state')
    for case in plan['cases']:
        key = 'runtime:' + case['id']
        status = rows.get(key, {}).get('status', 'PENDING')
        if status == 'FAIL' and rows[key].get('evidenceId'):
            op = rows[key]['evidenceId']
            proof = record.evidence(op)
            retryable = (case['id'] in ('documentation', 'regression') and proof and
                         record.intent(op) == proof['intent'] == dict(case=key, operationId=op) and
                         proof['state'] == 'FAIL' and proof['cleanupVerified'] is True)
        if status == 'PASS':
            op = rows[key]['evidenceId']
            intent = dict(case=key, operationId=op)
            proof = record.evidence(op)
            require(record.intent(op) == intent and proof and proof['intent'] == intent
                    and proof['state'] == 'PASS' and proof['cleanupVerified'] is True
                    and proof['raw']['checks'] == case['checks']
                    and proof['raw']['files'] == artifacts(executor.directory / op), 'Invalid receipt: ' + key)
            receipts[case['id']] = canonical_sha(proof)
            observed[case['id']] = proof['raw']['observed']
        for check in case['checks']:
            items[check] = status
    if 'download' in observed:
        require(all(observed['download'][key] != observed['expert'][key] for key in ('serviceId', 'pluginId')),
                'Fresh installation reused a prior identity')
    passed = list(items.values()).count('PASS')
    decision = 'PASS' if items and len(items) == passed else 'INCOMPLETE'
    if any(state not in ('PASS', 'PENDING') for state in items.values()):
        decision = 'FAIL'
    if record.pending_intents() or record.pending_writes():
        decision = 'BLOCKED'
    return dict(runId=record.run_id, mode=plan['mode'], decision=decision, passed=passed, required=len(items),
                version=plan['productVersion'], sourceCommit=plan['sourceCommit'], planDigest=canonical_sha(plan),
                cases=items, retryable=bool(retryable and decision == 'FAIL'), deferred=plan['deferred'], receipts=receipts, releaseAuthorized=False)


def dispatch(directory, run_id, action, c, tool, github_get, *, plan=None, step=False, binding=None):
    require(action in ('plan', 'run', 'resume', 'status', 'report', 'preflight'), 'Unknown operation')
    require(directory and directory.is_absolute() and directory.resolve() == directory
            and not directory.is_relative_to(ROOT), 'Private run root required')
    create = action == 'plan'
    store = RunStore(directory, create=create)
    with store.lock(run_id, create=create) as record:
        if create:
            require(plan is not None, 'Missing acceptance plan')
            record.initialize(plan)
        frozen = record.frozen()
        require(frozen and (plan is None or plan == frozen), 'Wrong acceptance run')
        source = Path(frozen['distribution']) if frozen['distribution'] else None
        require(frozen == freeze(c, tool, frozen['mode'], source, Path(frozen['designs']), binding), 'Stale acceptance plan')
        runner = Executor(directory / 'runs' / run_id, c, frozen, github_get)
        if action in ('run', 'resume'):
            if action == 'run':
                require(record.state() is None and not record.pending_intents(), 'Use resume')
            before = summarize(record, runner)
            require(before['decision'] != 'FAIL', 'Keep failed run and plan a new attempt')
            # A crash may leave evidence ahead of the ledger. Check the restored
            # group and the pinned build before allowing any dependent operation.
            for case in frozen['cases']:
                if case['id'] in before['receipts']:
                    continue
                require(all(k in before['receipts'] for k in case['dependsOn']), 'Incomplete prerequisite')
                execute_cases(record, 'runtime', [case], runner)
                before = summarize(record, runner)
                require(frozen['inputs'] == product.validate_inputs(c, frozen['mode'], source, Path(frozen['designs'])),
                        'Acceptance input drift')
                if step or before['decision'] != 'INCOMPLETE':
                    break
        return summarize(record, runner)


def candidate(directory, run_id, c, tool, github_get, evidence, readonly, *, binding, retry=False):
    plan = freeze(c, tool, 'candidate', evidence / ('source-ci-%s' % c['runId']) / 'distribution',
                  evidence / 'artifacts', binding)
    args = dict(c=c, tool=tool, github_get=github_get, plan=plan, binding=binding)
    if not readonly:
        dispatch(directory, run_id, 'plan', **args)
    report = dispatch(directory, run_id, 'report' if readonly else 'resume', **args)
    if retry:
        require(readonly and report['retryable'], 'Failed operation not safe to repeat')
        return canonical_sha(report)
    require(report['decision'] == 'PASS' and set(report['cases']) == set(c['pre']), 'S3 acceptance incomplete')
    return canonical_sha(report)


def cli(argv, c, tool, github_get):
    parser = argparse.ArgumentParser(prog='e2e')
    parser.add_argument('--run-root', type=Path)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('version-status')
    for action in ('plan', 'preflight', 'run', 'status', 'report', 'resume'):
        p = sub.add_parser(action)
        p.add_argument('run_id')
        if action == 'plan':
            p.add_argument('--version', choices=[c['version']], required=True)
            p.add_argument('--mode', choices=['offline', 'candidate', 'published'], required=True)
            p.add_argument('--distribution', type=Path)
            p.add_argument('--design-dir', type=Path, required=True)
        if action in ('run', 'resume'):
            p.add_argument('--step', action='store_true')
    args = parser.parse_args(argv)
    if args.action == 'version-status':
        return dict(active=c['version'], historical=['0.9.0'], pre=c['pre'], post=c['post'],
                    deferred=c['deferred'], releaseAuthorized=False)
    plan = freeze(c, tool, args.mode, args.distribution, args.design_dir) if args.action == 'plan' else None
    result = dispatch(args.run_root, args.run_id, args.action, c, tool, github_get, plan=plan,
                      step=getattr(args, 'step', False))
    if result['decision'] in ('FAIL', 'BLOCKED') or (args.action == 'report' and result['decision'] != 'PASS'):
        result['state'] = 'BLOCKED'
    return result
