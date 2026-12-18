#!/usr/bin/env python3
"""Runtime bindings for the DataRig release lifecycle. No model or chat dependency."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import secrets
import subprocess
import sys
import tempfile
from contextlib import closing, redirect_stdout

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GOV = ROOT / 'governance/release'
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from common import release_lifecycle as lifecycle, run as ci, release_learning as learning
from common.release_lifecycle import Waiting, read, require, private_path
from common.source_tree import file_digest
from common.store import RunStore, canonical_sha
sys.path.insert(0, str(ROOT / 'test/test-common/e2e/runner'))
import acceptance
from state import ReleaseState
from verification import verify_candidate, verify_ci, verify_fresh
from github import Promotion, Preview, GitHub, PrivateRehearsal, fixture

STAGES = (('checks', 'S1 本地检查与沙箱自检'), ('rc', 'S2 GitHub 来源 CI'),
          ('site', 'S3 正式包隔离验收'), ('merge', 'S4 主干预检与独立决定'),
          ('promote', 'S5 原件晋级'), ('verify', 'S6 公开回读与 S7 安装、文档复验'))
lifecycle.STAGES = STAGES
CHECKS = tuple(ci.Check(name, 'test/ci/release-sandbox' +
                        ('' if name == 'candidate' else '-' + name) + '.test.py',
                        r'^Ran [1-9][0-9]* tests? in .+\n\nOK$')
               for name in ('candidate', 'recovery', 'journey', 'controller', 'host', 'version', 'layout'))
ci.REPO = ROOT
ci.CHECKS = CHECKS
ci.REPORT_SCHEMA = 'runtime-ci-checks/v1'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def parity(upstream=None):
    common = HERE.parent / 'common'
    manifest = read(common / 'sources.json')
    require(manifest['commit'] == read(GOV / 'roadmap.json')['upstream'], 'DataRig revision drift')
    rows = {}
    for name, pin in manifest['files'].items():
        data = (common / name).read_bytes()
        require(sha(data) == pin['sha256'], 'Shared module drift: ' + name)
        if upstream:
            original = subprocess.check_output(['git', '-C', str(upstream), 'show',
                                                manifest['commit'] + ':' + pin['source']])
            require(sha(original) == pin['sourceSha256'], 'DataRig source drift')
        for part in pin['segments']:
            start = part['offset']
            block = data[start:start + part['length']]
            require(sha(block) == part['sha256'], 'Shared segment changed')
            if upstream:
                lo, hi = part['lines']
                require(block == b''.join(original.splitlines(keepends=True)[lo - 1:hi]),
                        'DataRig byte mismatch')
        rows[name] = len(pin['segments'])
    return dict(commit=manifest['commit'], files=rows, upstreamCompared=bool(upstream))


def validate_layout(root, prior, layout, workflow_before, workflow_after):
    require(layout['releaseAuthorized'] is False and layout['source'] == 'tests' and
            layout['destination'] == 'test' and layout['workflow'] == '.github/workflows/ci.yml' and
            layout['removed'] == ['tests/fixtures/historical-runtime-v020.d.mts'] and
            layout['added'] == ['test/ci/release-sandbox-layout.test.py'], 'Wrong layout boundary')
    require(len(prior) == layout['expected'] == 162 and set(layout['removed']) <= prior, 'Prior tree drift')
    old, new = root / 'tests', root / 'test'
    require(not old.exists() and not old.is_symlink() and new.is_dir() and new.resolve() == new,
            'Require one physical test root')
    move = layout['regression']
    require(move == {'source': 'test/e2e', 'destination': 'test/regression', 'count': 89},
            'Wrong regression boundary')
    legacy = root / move['source']
    require(not legacy.exists() and not legacy.is_symlink(), 'Legacy development directory or alias')
    mapped = {p.replace('tests/', 'test/', 1) for p in prior.difference(layout['removed'])}
    prefix = move['source'] + '/'
    regressions = {p for p in mapped if p.startswith(prefix)}
    require(len(regressions) == move['count'], 'Regression inventory drift')
    expected = mapped - regressions
    expected.update(move['destination'] + '/' + p[len(prefix):] for p in regressions)
    expected.update(layout['added'])
    for name in expected:
        path = root / name
        require(path.is_file() and path.resolve() == path, 'Missing or linked test: ' + name)
    require(not (new / 'fixtures/historical-runtime-v020.d.mts').exists(), 'Unused declaration regenerated')
    entry = b'tests/acceptance/v090/correction.test.mjs'
    require(workflow_before.count(entry) == layout['workflowPathChanges'] == 4 and
            workflow_after == workflow_before.replace(entry, b'test/acceptance/v090/correction.test.mjs'),
            'Only the four LC20 source paths may change')
    return expected


def test_root(target):
    require(file_digest(GOV / 'test-root.json').hexdigest() == target['layoutDigest'], 'Layout digest mismatch')
    layout = read(GOV / 'test-root.json')
    baseline = layout['baseline']
    require(baseline == '4cb001fd242f7b1668414148618183401ce7be0f', 'Unreviewed test tree')
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT)
    git('merge-base', '--is-ancestor', baseline, 'HEAD')
    require(git('rev-parse', baseline + ':tests').decode().strip() == layout['priorTree'], 'Source tree drift')
    prior = set(git('ls-tree', '-r', '--name-only', baseline, '--', 'tests').decode().splitlines())
    workflow = '.github/workflows/ci.yml'
    expected = validate_layout(ROOT, prior, layout, git('show', baseline + ':' + workflow),
                               (ROOT / workflow).read_bytes())
    require(expected == {p for p in target['workPackets']['RS1']['paths'] if p.startswith('test/')},
            'Incomplete test inventory')
    return prior


def gate():
    target = read(GOV / 'target.json')
    packet = target['workPackets']['RS1']
    require(target['releaseAuthorized'] is False, 'Target cannot authorize publication')
    for path, key in (('roadmap.json','roadmapDigest'), ('acceptance.json','acceptanceDigest'),
                      ('versions/0.10.0.json','contractDigest')):
        require(file_digest(GOV / path).hexdigest() == target[key], key + ' mismatch')
    c = read(GOV / 'versions/0.10.0.json')
    require(c['sourceCommit'] == target['sourceBaseline'] and
            c['version'] == target['targetVersion'] and c['workflow'] == '.github/workflows/ci.yml',
            'Wrong candidate or workflow')
    acceptance.registry(c, target, read(GOV / 'roadmap.json'))
    inventory = read(GOV / 'acceptance.json')['required']
    require(list(inventory) == packet['acceptance'] == ['R%02d' % n for n in range(1, 13)]
            and inventory['R12']['requiresLive'] is True
            and inventory['R12']['bindingDigest'].startswith('sha256:')
            and inventory['R12']['download']=='authenticated' and 'PUBLIC-READBACK' in c['post'], 'Incomplete qualification contract')
    baseline = target['engineeringBaseline']
    require(baseline == c['mainAfter'], 'Unreviewed engineering baseline')
    subprocess.run(['git', 'merge-base', '--is-ancestor', baseline, 'HEAD'], cwd=ROOT, check=True)
    actual = set()
    for args in (['diff', '--name-only', '--no-renames', baseline], ['ls-files','--others','--exclude-standard']):
        actual.update(subprocess.check_output(['git', *args], cwd=ROOT, text=True).splitlines())
    # Only exact deletions from the reviewed legacy tree are admitted.
    actual.difference_update(test_root(target))
    paths = packet['paths']
    require(not actual.difference(paths), 'Files outside the sandbox Target: ' +
            ','.join(sorted(actual.difference(paths))))
    hashes = {}
    for name in paths:
        path = ROOT / name
        require(path.resolve() == path and path.is_relative_to(ROOT) and path.is_file(),
                'Missing or unsafe work packet entry ' + name)
        hashes[name] = file_digest(path).hexdigest()
    require(file_digest(HERE.parent/'common/sources.json').hexdigest() == target['sharedSourceDigest'],
            'Shared source inventory drift')
    parity()
    return c, canonical_sha(hashes)


def identity():
    c, tool = gate()
    return dict(sourceCommit=c['sourceCommit'], toolDigest=tool, releaseProfileDigest=ci.file_digest(
        GOV / 'versions/0.10.0.json'), inventoryDigest=canonical_sha(
            {i.id:[i.script, i.assertion] for i in CHECKS}))


ci.identity = identity


def checks(output):
    output.mkdir(mode=0o700)
    binding = identity()
    with redirect_stdout(sys.stderr):
        code = ci.run_checks(output)
    report = read(output / 'result.json')
    require(not code and binding == identity() and ci.read_current_receipt(
        output, report['runId'], binding) == report, 'Fixed checks failed or receipts changed')
    return report


def github_get(c, endpoint):
    # Read-only GitHub CLI, no shell, no credential passed to the candidate.
    data = subprocess.check_output(['gh', 'api', '--hostname', 'github.com', '--method', 'GET',
                                    'repos/' + c['repository'] + '/' + endpoint],
                                   timeout=45, stderr=subprocess.DEVNULL)
    return json.loads(data)


def observe_ci(c, get=github_get):
    run = get(c, 'actions/runs/%s' % c['runId'])
    if run['status'] != 'completed':
        advice = learning.recovery_action('PIPELINE_OBSERVATION_TIMEOUT', stage='PIPELINE_OBSERVATION',
            mutation_state='READ_ONLY', expected_pipeline_id=c['runId'], observed_pipeline_id=run['id'],
            pipeline_state='running' if run['status'] in ('queued', 'in_progress') else run['status'])
        raise Waiting(advice)
    artifact = get(c, 'actions/artifacts/%s' % c['artifactId'])
    verify_ci(c, run, artifact)
    return dict(runId=run['id'], attempt=run['run_attempt'], artifactId=artifact['id'],
                expiresAt=artifact['expires_at'], digest=artifact['digest'])


def protections(c, get=github_get):
    main = get(c, 'branches/main')
    require(main['commit']['sha'] in (c['mainBefore'], c['mainAfter']), 'Unexpected upstream main')
    return dict(main=main['commit']['sha'], enforcement='sandbox-only')


SIMULATION = dict(repository='example/isolated-fixture', repositoryId=7, source='a'*40)


def rehearsal_target(directory):
    from host import private_json
    policy = read(GOV/'acceptance.json')['required']['R12']
    target = private_json(directory/'rehearsal-binding.json')
    require(set(target) == {'repository', 'repositoryId', 'source'}
            and canonical_sha(target) == policy['bindingDigest'], 'Rehearsal binding drift')
    return target


def rehearsal_plan(tool, run_id, actor, origin, target):
    demo, _ = fixture(run_id, target['source'], actor, target['repository'], target['repositoryId'])
    return dict(repository=demo.repo, repositoryId=demo.repo_id, version=run_id,
                actor=actor, origin=origin, source=demo.main, payload=demo.assets, toolDigest=tool,
                productReleaseAuthorized=False)


def verify_replay(history, result, origin):
    require([name for name, _ in history] == ['R12-DOWNLOADED','R12-REPLAYED']
            and all(event['result'] == result and type(event['pid']) is int and event['pid'] > 0
                    for _, event in history), 'Missing exact replay observations')
    if origin == 'github-live':
        require(history[0][1]['pid'] != history[1][1]['pid'], 'Replay requires a separate process')


def rehearsal_receipt(journal, run_id, plan):
    journal.check(run_id, plan)
    status = journal.status(run_id)
    event = status['latest']
    require(event['stage']=='R12-CLEAN' and event['kind']=='event' and
            not status['pending'], 'Incomplete rehearsal')
    result = event['data']
    verify_replay(journal.event_history(run_id)[:-1],result,plan['origin'])
    require(result['mode']=='private-authenticated' and result['tag']==run_id and
            result['digest']==plan['payload']['synthetic.txt'] and
            result['releaseId']==journal.receipt(run_id,'github.publish')['id'] and
            result['assetId']==journal.receipt(run_id,'github.publish')['assets']['synthetic.txt']
            and journal.receipt(run_id,'cleanup.tag')=={'absent':True}
            and journal.receipt(run_id,'cleanup.release')=={'absent':True},
            'Private rehearsal identity mismatch')
    return dict(result, origin=plan['origin'], journalDigest=event['digest'], repository=plan['repository'],
                actor=plan['actor'], toolDigest=plan['toolDigest'], cleanup='verified',
                productionReadback=False)


def rehearsal(directory, operation, tool, remote=None):
    origin = 'github-live' if remote is None else 'simulated'
    target = rehearsal_target(directory) if remote is None else SIMULATION
    root = directory/'rehearsal'
    # The original plan, run ID and actor survive between processes.
    store = RunStore(root, create=operation=='rehearse')
    with store.lock('qualification',create=operation=='rehearse') as record:
        plan = record.frozen()
        if operation!='inspect' and remote is None:
            secret = subprocess.check_output(['gh','auth','token','--hostname','github.com'],
                                             text=True, stderr=subprocess.DEVNULL, timeout=15)
            remote = GitHub(secret.strip(), rehearsal_repo=target['repository'])
        if plan is None:
            require(operation=='rehearse','Missing rehearsal')
            plan = record.initialize(rehearsal_plan(tool,'rs1-test-'+secrets.token_hex(10),
                                                    remote.api('/user')['id'],origin,target))
        run_id = plan['version']
        require(plan == rehearsal_plan(tool,run_id,plan['actor'],origin,target), 'Rehearsal plan drift')
        with closing(ReleaseState(root,read_only=operation=='inspect')) as journal:
            if operation=='rehearse':
                journal.begin(run_id,plan)
            else:
                journal.check(run_id,plan)
            last = journal.status(run_id)['latest']
            if operation=='inspect' or last['stage']=='R12-CLEAN':
                return rehearsal_receipt(journal,run_id,plan)
            demo, _ = fixture(run_id,plan['source'],plan['actor'],plan['repository'],plan['repositoryId'])
            test = PrivateRehearsal(journal,demo,remote,target)
            if operation=='cleanup-rehearsal':
                published = journal.receipt(run_id,'github.publish')
                require(published, 'No owned published object')
                owned = dict(releaseId=published['id'],assetId=published['assets']['synthetic.txt'],
                             tag=run_id,digest=demo.assets['synthetic.txt'],mode='private-authenticated')
                test.cleanup(owned)
                journal.record(run_id,'R12-ABORTED',owned)
                return dict(state='BLOCKED',cleanup='verified',qualification=False)
            require(last['stage']!='R12-ABORTED', 'Aborted rehearsal')
            if operation=='rehearse':
                require(not journal.has_intent(run_id,'cleanup.release'), 'Cleanup already started')
                if last['stage']=='R12-DOWNLOADED':
                    return last['data']['result']
                require(remote.api(test.base+'/immutable-releases')['enabled'] is False, 'Cannot clean up')
                if not journal.has_intent(run_id,'github.tag'):
                    require(test._find() is None and test._tag() is None,'Fixture already exists')
                result = test.exercise()
                journal.record(run_id,'R12-DOWNLOADED',dict(pid=os.getpid(),result=result))
                return result
            require(operation=='reconcile','Unexpected operation')
            observation = journal.status(run_id)['latestState'] or {}
            result = observation.get('result')
            require(result and result.get('tag')==run_id,'Missing original authenticated download')
            if last['stage']=='R12-DOWNLOADED':
                require(origin == 'simulated' or observation['pid'] != os.getpid(),
                        'Replay requires a separate process')
                count = last['sequence']
                require(test.exercise(replay=True)==result and journal.status(run_id)['eventCount']==count,
                        'Repeated rehearsal changed the original')
                journal.record(run_id,'R12-REPLAYED',dict(pid=os.getpid(),result=result))
            verify_replay(journal.event_history(run_id),result,origin)
            test.cleanup(result)
            journal.record(run_id,'R12-CLEAN',result)
            return rehearsal_receipt(journal,run_id,plan)


def preview(c, repo, evidence, actor):
    if c.get('version') == '0.11.0':
        require(c['tag'] == 'v0.11.0', 'Unexpected version')
        docs = {name: sha(subprocess.check_output(['git', 'show', c['sourceCommit'] + ':' + name], cwd=repo))
                for name in ('README.md', 'README_CN.md', 'docs/runtime-v011-preview.md',
                             'docs/zh-CN/runtime-v011-preview.md')}
        notes = (evidence / 'RELEASE-NOTES.md').read_bytes()
        require(sha(notes) == c['notesSha256'], 'Release notes changed')
        return Preview(c['repository'], c['repositoryId'], c['tag'], c['sourceCommit'],
                       c['mainBefore'], c['sourceCommit'], actor, 'EvoPilot Runtime v0.11.0 Preview',
                       notes.decode(), {k:v['sha256'] for k,v in c['files'].items()}, docs,
                       ('https://github.com/'+c['repository']+'/releases/tag/'+c['tag'],))
    docs = {}
    for path in ('README.md', 'README_CN.md', 'docs/runtime-v010-preview.md',
                 'docs/zh-CN/runtime-v010-preview.md'):
        docs[path] = sha(subprocess.check_output(['git', 'show', c['mainAfter'] + ':' + path], cwd=repo))
    notes = (evidence / 'RELEASE-NOTES.md').read_bytes()
    require(sha(notes) == c['notesSha256'], 'Release notes changed')
    return Preview(c['repository'], c['repositoryId'], c['tag'], c['sourceCommit'],
                   c['mainBefore'], c['mainAfter'], actor, 'EvoPilot Runtime v0.10.0 Preview',
                   notes.decode(), {k:v['sha256'] for k,v in c['files'].items()}, docs,
                   ('https://github.com/'+c['repository']+'/releases/tag/'+c['tag'],))


class RuntimeLifecycle(lifecycle.Lifecycle):
    """The shared loop owns progression. The trusted host alone supplies publishing authority."""

    def __init__(self, plan, record, journal, directory, host=None):
        self.plan, self.record, self.journal = plan, record, journal
        self.directory, self.host = directory, host
        self.c = plan['contract']
        self.repo = Path(plan['candidate'])
        self.evidence = Path(plan['evidence'])
        self.state = record.state() or dict(state='READY', stages={})
        self.run_id = record.run_id

    def save(self):
        self.journal.record(self.run_id, self.state.get('activeStage') or 'terminal', self.state)
        self.record.save_state(self.state)

    def checks(self, heartbeat):
        output = Path(tempfile.mkdtemp(dir=self.directory)) / 'checks'
        report = checks(output)
        return dict(checks=report['summary'], receipt=ci.file_digest(output/'result.json'),
                    report=str(output/'result.json'), qualification='LOCAL_ONLY')

    def rc(self, heartbeat):
        heartbeat.set_activity('核对原候选', pipeline_id=self.c['runId'])
        return observe_ci(self.c)

    def acceptance_root(self):
        return self.directory / 'acceptance' / str(self.state.get('siteAttempt', 1))

    def acceptance_binding(self):
        return canonical_sha(dict(releasePlan=canonical_sha(self.plan), runId=self.run_id,
                                  attempt=self.state['siteNonce'], sourceCI=self.state['stages']['rc']))

    def retry_site(self):
        require(self.state.get('activeStage') == 'site' and self.state['state'] == 'BLOCKED'
                and 'site' not in self.state['stages'], 'No blocked S3 attempt')
        failed = acceptance.candidate(self.acceptance_root(), self.run_id, self.c, self.plan['toolDigest'],
                                      github_get, self.evidence, True, binding=self.acceptance_binding(), retry=True)
        self.state.setdefault('failedSiteReceipts', []).append(failed)
        self.state.update(siteAttempt=self.state.get('siteAttempt', 1) + 1, state='READY')
        self.state.pop('siteNonce')
        self.state.pop('detail', None)
        self.save()

    def site(self, heartbeat):
        data = verify_candidate(self.c, self.repo, self.evidence)
        if heartbeat is not None and 'siteNonce' not in self.state:
            require(self.state['stages']['rc']['state'] == 'COMPLETE', 'Incomplete S2')
            self.state['siteNonce'] = secrets.token_hex(32)
            self.save()
        binding = acceptance.candidate(self.acceptance_root(), self.run_id, self.c, self.plan['toolDigest'],
                                       github_get, self.evidence, heartbeat is None, binding=self.acceptance_binding())
        return dict(versionAcceptance=binding, sourceTests=data['sourceTests'], reviewDigest=data['review']['reviewDigest'],
                    pre=self.c['pre'], deferred=self.c['deferred'], mode=self.c['entryMode'])

    def preflight(self):
        c = self.c
        self.journal.check(self.run_id, self.plan)
        require(gate()[1] == self.plan['toolDigest'], 'Tool drift')
        stages = self.state['stages']
        receipt = Path(stages['checks']['report'])
        require(receipt.is_relative_to(self.directory) and receipt.resolve() == receipt and
                ci.file_digest(receipt) == stages['checks']['receipt'], 'Self-test receipt drift')
        report = read(receipt)
        require(report['status']=='PASS' and ci.read_current_receipt(
            receipt.parent,report['runId'],identity()) == report, 'Self-tests stale')
        require(observe_ci(c) == {k:v for k,v in stages['rc'].items() if k!='state'}, 'CI drift')
        require(self.site(None) == {k:v for k,v in stages['site'].items() if k!='state'}, 'Candidate drift')
        facts = protections(c)
        if not self.journal.has_intent(self.run_id,'github.sync'):
            require(facts['main'] == c['mainBefore'], 'Unmanaged main update')
        if not (self.directory/'rehearsal').exists():
            raise Waiting('R12-private-rehearsal')
        facts['R12'] = rehearsal(self.directory,'inspect',self.plan['toolDigest'])
        require(facts['R12']['origin']=='github-live', 'Simulated rehearsal cannot qualify publication')
        facts['R11'] = 'sandbox-only'
        if self.host is None:
            raise Waiting('Independent publication decision and trusted release host required')
        require(self.host.qualified(self.plan, facts, read(GOV/'acceptance.json')) is True,
                'Independent qualification failed')
        return facts

    def merge(self, heartbeat):
        facts = self.preflight()
        # v0.10's exact fast-forward must follow public readback and fresh installation.
        if self.host.authenticate_native_decision(self.plan, self.run_id) is not True:
            raise Waiting('Exact publication decision missing')
        return dict(mainBefore=self.c['mainBefore'], mainAfter=self.c['mainAfter'], protections=facts)

    def publisher(self):
        self.preflight()
        def authorize(scope, binding):
            self.preflight()
            if scope == 'main' and not self.journal.receipt(self.run_id, 'fresh'):
                return False
            return (self.host.authenticate_native_decision(self.plan, self.run_id) is True
                    and self.host.permit(scope, binding, self.plan) is True)
        return Promotion(self.journal, self.run_id,
                         preview(self.c, self.repo, self.evidence, self.host.actor_id),
                         self.host.transport, authorize)

    def promote(self, heartbeat):
        publisher = self.publisher()
        files = read(self.evidence/'PUBLICATION-INPUT.json')['files']
        rid = publisher.publish({k:Path(pin['ref']).read_bytes() for k,pin in files.items()})
        return dict(releaseId=rid)

    def verify(self, heartbeat):
        publisher = self.publisher()
        rid = self.state['stages']['promote']['releaseId']
        publisher.readback(rid)
        local = verify_candidate(self.c, self.repo, self.evidence)
        key, first = claim_fresh(self.journal, self.run_id, rid, self.c['reviewDigest'], local['expert'])
        binding = key[-1]
        proof, isolation = self.host.fresh_or_reconcile(self.plan, binding, first)
        require(isolation['previousServiceId'] == local['expert']['serviceId'] and
                isolation['previousPluginId'] == local['expert']['pluginId'], 'Original host mismatch')
        verify_fresh(self.c, local['review'], proof, isolation)
        self.journal.reconcile(*key, dict(proof=canonical_sha(proof), cleanup=canonical_sha(isolation)))
        publisher.sync_main()
        docs = publisher.verify_docs()
        require(not self.journal.status(self.run_id)['pending'], 'Unresolved effects')
        return dict(releaseId=rid, documents=docs, post=self.c['post'], fresh=canonical_sha(proof))


def claim_fresh(journal, run_id, release_id, review_digest, previous):
    # Do not share a proof across runs, even when two journals use the same ID.
    original = journal.intent(run_id, 'fresh')
    attempt = original['binding']['attempt'] if original else secrets.token_hex(32)
    binding = dict(runId=run_id, attempt=attempt, releaseId=release_id, reviewDigest=review_digest, previous=previous)
    key = run_id, 'fresh', canonical_sha(binding), binding
    return key, journal.claim(*key)


def make_plan(candidate, evidence):
    contract, tool = gate()
    candidate = private_path(str(candidate))
    evidence = private_path(str(evidence))
    require(candidate != ROOT and not evidence.is_relative_to(ROOT)
            and not evidence.is_relative_to(candidate), 'Expected independent candidate and evidence roots')
    return dict(schema='runtime-release-plan/v1', repository=contract['repository'],
                version=contract['version'], contract=contract, toolDigest=tool,
                candidate=str(candidate), evidence=str(evidence))


def execute(operation, directory, run_id, plan=None, host=None):
    readonly = operation in ('status','verify')
    store = RunStore(directory, create=operation == 'start')
    with store.lock(run_id, create=operation == 'start') as record:
        new = record.frozen() is None
        if operation == 'start':
            require(plan is not None, 'Missing plan')
            if new:
                # Create S0 first. A crash before plan.json can resume with the
                # same start request. Never recreate a missing active journal.
                with closing(ReleaseState(str(directory))) as initial:
                    initial.begin(run_id, plan)
                    require(initial.status(run_id)['eventCount'] == 1, 'Lost active plan')
            record.initialize(plan)
        frozen = record.frozen()
        require(frozen is not None, 'No frozen plan')
        with closing(ReleaseState(str(directory), read_only=readonly)) as journal:
            journal.check(run_id, frozen)
            status = journal.status(run_id)
            if operation == 'status':
                if (status['latestState'] or {}).get('state') == 'PUBLISHED':
                    status['delivery'] = 'CLOSED' if not status['pending'] else 'BLOCKED'
                return status
            require(frozen == make_plan(frozen['candidate'], frozen['evidence']), 'New tool or plan')
            product = Path(frozen['candidate'])
            evidence = Path(frozen['evidence'])
            c = frozen['contract']
            if operation == 'verify':
                data = verify_candidate(c, product, evidence)
                last = status['latestState'] or {}
                stage = last.get('stages', {}).get('site', {})
                acceptance_status = 'NOT_EVALUATED'
                if stage.get('state') == 'COMPLETE':
                    verifier = RuntimeLifecycle(frozen, record, journal, directory)
                    verifier.state = last
                    require(verifier.site(None) == {k: v for k, v in stage.items() if k != 'state'},
                            'S3 receipt changed')
                    acceptance_status = 'PASS'
                return dict(reviewDigest=data['review']['reviewDigest'], ci=observe_ci(c),
                            versionAcceptance=acceptance_status,
                            protections=protections(c), sourceTests=data['sourceTests'],
                            pre=len(data['report']['cases']), releaseAuthorized=False)
            require(operation in ('start','resume','retry-site'), 'Unknown lifecycle action')
            require(not directory.is_relative_to(product) and not directory.is_relative_to(evidence),
                    'Run database and inputs must be separate')
            if operation=='start' and not new:
                return status
            # The SQLite audit is authoritative. Repair an interrupted mirror write
            # only from the validated journal, never from a claimed stage in JSON.
            last = status['latestState']
            if record.state() != last:
                require(last is not None, 'Unbound run-state mirror')
                record.save_state(last)
            flow = RuntimeLifecycle(frozen, record, journal, directory, host)
            if operation == 'retry-site':
                flow.retry_site()
                return dict(runId=run_id, state='READY', siteAttempt=flow.state['siteAttempt'])
            if flow.state['state'] != 'PUBLISHED':
                flow.run_stages()
            result = flow.state.copy()
            if result['state'] == 'PUBLISHED':
                require(all(result['stages'][k]['state']=='COMPLETE' for k,_ in STAGES)
                        and not journal.status(run_id)['pending'], 'Incomplete delivery')
                result['state']='CLOSED'
            result['runId'] = run_id
            return result


def deliver_v011(directory, run_id, candidate, evidence, *, host):
    """Trusted operator entry. The CLI has no authority to construct a host or a ticket."""
    import v011
    import acceptance_v011
    rs = sys.modules[__name__]
    if host is None:
        raise Waiting('Independent release host required')
    v011._private(directory, directory=True)
    with RunStore(directory, create=False).lock(run_id, create=False) as record, \
            closing(ReleaseState(directory)) as journal:
        def review():
            original = v011._candidate(rs, directory, candidate, evidence)
            require(record.frozen() == original, 'Candidate changed after site acceptance')
            journal.check(run_id, original)
            checked = v011._site(rs, journal, run_id, directory, original, readonly=True, delivery=True)
            c = checked['contract']
            require(c['sourceCommit'] != c['mainBefore'], 'Distinct R2 candidate required')
            synced = journal.has_intent(run_id, 'github.sync') and \
                github_get(c, 'branches/main')['commit']['sha'] == c['sourceCommit']
            v011._qualify(rs, directory, run_id, checked, host, synced=synced)
            return checked

        plan = review()
        c = plan['contract']
        repo, base = Path(plan['candidate']), Path(plan['evidence'])
        def authorize(scope, binding):
            if scope == 'main' and not journal.receipt(run_id, 'fresh'):
                return False
            require(review() == plan, 'Release inputs changed')
            return host.permit(scope, binding, plan) is True

        pub = Promotion(journal, run_id, preview(c, repo, base, host.actor_id), host.transport, authorize)
        prior = journal.receipt(run_id, 'github.publish')
        if prior:
            rid = prior['id']
        else:
            assets = base / ('source-ci-%d' % c['runId']) / 'distribution'
            rid = pub.publish({name: (assets / name).read_bytes() for name in c['files']})
        pub.readback(rid)
        receipt = journal.receipt(run_id, 'github.publish')
        require(receipt and receipt['id'] == rid and set(receipt['assets']) == set(c['files']),
                'Missing original publication')
        binding = journal.intent(run_id, 'S3')['binding']
        key, first = claim_fresh(journal, run_id, rid, c['reviewDigest'],
                                 dict(site=plan['site'], assetIds=receipt['assets']))
        # The trusted provider must reconcile the same attempt after a lost response.
        # It must neither run the legacy simulation nor write to the daily installation.
        release = dict(c, releaseId=rid, assetIds=receipt['assets'])
        attestation = host.fresh_or_reconcile(plan, key[-1], first)
        require(isinstance(attestation, dict) and attestation.get('attempt') == key[-1]['attempt']
                and attestation.get('releaseId') == rid and attestation.get('sourceCommit') == c['sourceCommit']
                and attestation.get('reviewDigest') == c['reviewDigest']
                and attestation.get('cleaned') is True and attestation.get('realDesktop') is True,
                'Fresh installation unverified')
        post = acceptance_v011.published(directory / 'acceptance-v011', run_id, release,
                                          plan['toolDigest'], github_get, base, False, binding=binding)
        audit = base / 'acceptance-v011/post/DEL-04/audit.json'
        require(attestation.get('auditDigest') == file_digest(audit).hexdigest(),
                'Unbound post-release verification')
        journal.reconcile(*key, dict(reportDigest=post, hostDigest=canonical_sha(attestation)))
        pub.sync_main()
        docs = pub.verify_docs()
        require(not journal.status(run_id)['pending'], 'Unresolved delivery operations')
        return dict(state='PUBLIC_VERIFIED', releaseId=rid, sourceCommit=c['sourceCommit'],
                    post=post, documents=docs, dailyInstallation='NOT_EVALUATED')


def main():
    """A historical run must use its pinned controller in a separate checkout."""
    os.umask(0o077)
    from v011 import cli
    return cli(sys.argv[1:], sys.modules[__name__])


if __name__ == '__main__':
    try:
        result = main()
        print(json.dumps(result,ensure_ascii=False,indent=2))
        sys.exit({'BLOCKED':2,'WAITING':3}.get(result.get('state'),0))
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, sqlite3.Error,
            subprocess.SubprocessError) as error:
        print(json.dumps(dict(state='BLOCKED',reason=str(error)[:400]),ensure_ascii=False))
        sys.exit(2)
