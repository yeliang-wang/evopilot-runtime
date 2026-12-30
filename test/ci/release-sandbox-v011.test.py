"""Offline RS1 engineering evidence only. Run historical checks at their source."""
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/release/controller'))
import index as rs
import v011 as current
from host import Binding, ReleaseHost


class PrivateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()


class VersionTest(PrivateTest):
    def test_historical_source_in_isolation(self):
        # Do not mix the changed controller with a historical engineering Target.
        # A no-checkout local clone copies Git objects without touching the
        # original refs, worktree list, local configuration or untracked files.
        repo, output = self.root / 'baseline', self.root / 'checks'
        node = shutil.which('node')
        self.assertTrue(node, 'Node 24.14.0 required by the historical native verifier')
        env = dict(PATH='/usr/bin:/bin:' + str(Path(node).parent), HOME=str(self.root), TMPDIR=str(self.root),
                   GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_NO_REPLACE_OBJECTS='1')
        self.assertEqual(subprocess.check_output(['node', '--version'], env=env).strip(), b'v24.14.0')
        subprocess.run(['git', 'clone', '--quiet', '--local', '--no-hardlinks', '--no-checkout',
                        str(rs.ROOT), str(repo)], check=True, env=env, timeout=60)
        subprocess.run(['git', 'checkout', '--quiet', '--detach', current.BASELINE],
                       cwd=repo, check=True, env=env, timeout=60)

        def historical(*args):
            result = subprocess.run([sys.executable, '-B', 'tools/release/controller/index.py', *args],
                                    cwd=repo, capture_output=True, env=env, timeout=180)
            self.assertEqual(result.returncode, 0, result.stderr.decode() + result.stdout.decode())
            return json.loads(result.stdout)

        self.assertEqual(historical('gate')['toolDigest'], current.HISTORICAL_TOOL)
        report = historical('checks', '--state-dir', str(output))
        self.assertEqual([r['id'] for r in report['checks']], [check.id for check in rs.CHECKS])
        self.assertEqual(report['summary'], dict(completed=7, failed=0, blocked=0, total=7))
        ready = historical('readiness', '--state-dir', str(output))
        self.assertEqual(ready['toolDigest'], current.HISTORICAL_TOOL)
        self.assertFalse(ready['releaseAuthorized'])
        counts = {}
        for check in rs.CHECKS:
            result = (output / (check.id + '.log')).read_text()
            matches = re.findall(r'^Ran (\d+) tests in .+\n\nOK$', result, re.MULTILINE)
            self.assertEqual(len(matches), 1)
            counts[check.id] = int(matches[0])
        self.assertEqual(sum(counts.values()), 64)
        print(json.dumps(dict(historical='0.10.0', source=current.BASELINE,
                              toolDigest=ready['toolDigest'], tests=counts,
                              productAcceptance='NOT_EVALUATED')), file=sys.stderr)

    def test_version_selection_is_explicit(self):
        for op in (['gate'], ['e2e', 'version-status'], ['rehearse'], ['preflight']):
            for versions in ([], ['--version', '0.10.0'], ['--version=0.11.1'],
                             ['--version', current.VERSION, '--version', current.VERSION]):
                with self.subTest(op=op, versions=versions), self.assertRaisesRegex(ValueError, 'version'):
                    current.cli(op + versions, rs)

    def test_limited_scope_is_not_a_release_decision(self):
        full = current.read(current.SUITE / '0.11.0-contract.json')
        limited = full['limitedPreview']
        self.assertEqual(current.canonical_sha(limited), current.LIMITED_DIGEST)
        self.assertFalse(limited['releaseAuthorized'])
        self.assertFalse(limited['formalAcceptance'])
        self.assertFalse(limited['dualModelQualified'])
        self.assertFalse(limited['inheritance'])
        notice = """# EvoPilot Runtime v0.11.0 Limited Preview · 限定范围预览版

**LIMITED-PREVIEW-01** · 102/113 cases and 7/8 pairs required before publication. DEL-04 is checked after publication. Full qualification remains outstanding.

The following areas lack complete verification for this Preview: model authentication and credential rotation, dual-model execution and accounting, mixed orchestration, Desktop exit and recovery, and three-way editing. Do not rely on this release as evidence of those capabilities.

本预览版发布前要求完成 113 项中的 102 项及 8 个配对中的 7 个，发布后仍须核验 DEL-04。模型鉴权与凭据轮换、双模型执行与计量、混合编排、桌面退出恢复和三种编辑方式尚未完整验证。正式版仍须通过全部验收。

Deferred / 延期：AUTH-01, AUTH-02, AUTH-03, AUTH-06, EXEC-05, LLM-01, LLM-03, LLM-07, LLM-08, ORCH-01, UI-10. Deferred pair / 延期配对：R3-ORCH-01.

**AUTOMATED-CARD-01** · UI-01, UI-02, UI-09 and UI-11 use the packaged card in isolated Chromium over HTTP MCP. Native Codex Desktop rendering, click callbacks, disconnects and human interaction remain unverified by these checks.

UI-01、UI-02、UI-09、UI-11 使用隔离 Chromium 和 HTTP MCP 自动验收原包卡片。这些检查未验证 Codex Desktop 原生显示、点击回调、断连行为及人工交互。

""".encode()
        current.candidate_scope(full, full, b'Full qualification')
        current.candidate_scope(full, limited, notice + b'release content')
        groups = current.read(current.GOV / 'roadmap-v011.json')['preparationGroups']
        selected = current.preview_groups(limited, groups, full['automatedCard'])
        self.assertEqual(selected['desktop'], ['HOST-04', 'RET-11'])
        self.assertEqual(selected['automatedCard'], ['UI-01', 'UI-02', 'UI-09', 'UI-11'])
        self.assertIn('UI-10', groups['desktop'])
        for c, text in [(limited, notice[:956]), (limited, notice.replace(b'Chromium', b'Desktop')),
                        (dict(limited, desktopQualified=True), notice), (full, b'AUTOMATED-CARD-01'),
                        (limited, b''), (limited, notice.replace(b'AUTH-01', b'AUTH-07')),
                        (full, notice), (dict(limited, pre=full['pre']), notice),
                        (dict(limited, post=[]), notice), (dict(limited, deferred=[]), notice),
                        (dict(limited, deferred=limited['deferred'][:-1]), notice)]:
            with self.assertRaises(ValueError):
                current.candidate_scope(full, c, text)
        changed = dict(limited, releaseAuthorized=True)
        with self.assertRaises(ValueError):
            current.candidate_scope(dict(full, limitedPreview=changed), changed, notice)

    def test_automated_card_requires_the_separate_review(self):
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        contract = current.read(current.SUITE / '0.11.0-contract.json')
        current.check_limited(policy, roadmap, target, contract)
        for change in (dict(desktopQualified=True), dict(inheritance=True), dict(host='desktop'),
                       dict(cases=['UI-10']), dict(transport='mock')):
            broken = dict(contract, automatedCard=dict(contract['automatedCard'], **change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                current.check_limited(policy, roadmap, target, broken)
        with self.assertRaises(ValueError):
            current.check_limited(policy, roadmap, dict(target, automatedCardDecisionDigest='0' * 64), contract)
        with self.assertRaises(ValueError):
            current.check_limited(dict(policy, automatedCardScope=policy['limitedPreviewScope']),
                                  roadmap, target, contract)

    def test_current_scope(self):
        result = current.cli(['gate', '--version', current.VERSION], rs)
        self.assertEqual(result['status'], 'ALIGNED')
        self.assertFalse(result['releaseAuthorized'])
        self.assertNotEqual(result['toolDigest'], current.HISTORICAL_TOOL)
        self.assertEqual(result['version'], '0.11.0')

    def test_r3_no_implicit_delegation_or_release_waiver(self):
        read = current.read
        for key, value in (('executionRoutes', ['opencode']), ('automaticRouteChange', True),
                           ('hostCredentialImport', True), ('selfApproval', True),
                           ('runtimeLauncher', 'codex'), ('desktopSimulation', 'release'),
                           ('requiredDistinctModels', 1), ('authenticationFallback', True)):
            def changed(path):
                data = read(path)
                if path == current.ROOT / 'governance/roadmap-v011.json':
                    data[key] = value
                return data
            with self.subTest(key=key), patch.object(current, 'read', side_effect=changed):
                with self.assertRaisesRegex(ValueError, 'R3 execution policy'):
                    current.gate(rs)

    def test_generated_only_policy_is_mandatory(self):
        self.assertIn('neutral-projects-v011', [check.id for check in current.CHECKS])
        self.assertIn('test/acceptance/v011/neutral-projects.py', current.PACKET)
        read = current.read
        for key, value in [('production', True), ('externalInputs', 0),
                           ('historicalReceipts', 'accepted'), ('new', ['parcel', 'rules'])]:
            def changed(path):
                data = read(path)
                if path == current.ROOT / 'governance/roadmap-v011.json':
                    data['adapterOnlyPolicy'][key] = value
                return data
            with self.subTest(key=key), patch.object(current, 'read', side_effect=changed):
                with self.assertRaisesRegex(ValueError, 'Adapter-only qualification drift'):
                    current.gate(rs)

    def test_project_receipts_are_mandatory_and_new_tools_cannot_reuse_old_checks(self):
        self.assertIn('test/acceptance/v011/project-pipeline.py', current.PACKET)
        self.assertIn('project-pipeline-v011', [c.id for c in current.CHECKS])
        read = current.read

        def changed(path):
            data = read(path)
            if path == current.ROOT / 'governance/roadmap-v011.json':
                data['pipelineScenarios'].pop()
            return data

        with patch.object(current, 'read', side_effect=changed):
            with self.assertRaisesRegex(ValueError, 'Project pipeline scope'):
                current.gate(rs)

    def test_expanded_target_and_unknown_sandbox_files_fail(self):
        paths = list(current.PACKET)
        with self.assertRaisesRegex(ValueError, 'work packet'):
            current._scope(paths + ['tools/release/unreviewed.py'])
        with patch.object(current, '_git', side_effect=[b'', b'test/e2e-v0/versions/0.10.0.json\0', b'']):
            with self.assertRaisesRegex(ValueError, 'Outside'):
                current._scope(paths)

    def test_tampered_checks_and_stale_tool(self):
        here, binding = self.root, {'toolDigest': 'test-only'}
        rows = []
        for check in current.CHECKS:
            log = here / (check.id + '.log')
            log.write_text('Ran 2 tests in 0.01s\n\nOK\n')
            log.chmod(0o600)
            rows.append(rs.ci.result_row(check, log, 'PASS', 'fixture', 0))
        report = dict(schema=rs.ci.REPORT_SCHEMA, runId='fixture', status='PASS',
                      checks=rows, summary=rs.ci.counts(rows), **binding)
        path = here / 'result.json'
        with patch.object(current, 'identity', return_value=binding):
            rs.ci.write_report(path, report)
            ready = current.readiness(rs, here)
            self.assertEqual(ready['scope'], 'sandbox-only')
            self.assertEqual(ready['preparation']['total'], 113)
            planned = ready['limitedPreviewPreparation']
            self.assertEqual(planned['scope'], 'planning-only')
            self.assertEqual(planned['total'], 102)
            self.assertEqual(planned['missing'], 102)
            self.assertFalse(planned['formalAcceptance'] or planned['releaseAuthorized'] or planned['inheritance'])
            self.assertEqual(planned['post'], ['DEL-04'])
            self.assertEqual(planned['deferredSubscenarios'], ['R3-ORCH-01'])
            self.assertEqual(len(planned['requiredSubscenarios']), 7)
            self.assertNotIn('ORCH-01', planned['requiredSubscenarios'])
            resources = planned['byResource']
            self.assertEqual(resources['desktop'], ['HOST-04', 'RET-11'])
            self.assertEqual(resources['automatedCard'], ['UI-01', 'UI-02', 'UI-09', 'UI-11'])
            self.assertEqual(len(ready['preparation']['byResource']['desktop']), 8)
            self.assertEqual(len(resources['model']), 4)
            inventory = [key for group in resources.values() for key in group]
            self.assertEqual(len(set(inventory)), 102)
            self.assertTrue(set(planned['deferred']).isdisjoint(inventory))
            self.assertIn('SELF-01', inventory)
            rs.ci.write_report(path, dict(report, toolDigest='stale'))
            with self.assertRaisesRegex(ValueError, 'stale'):
                current.readiness(rs, here)
            rs.ci.write_report(path, report)
            log.write_text('Ran 3 tests in 0.01s\n\nOK\n')
            with self.assertRaisesRegex(ValueError, 'stale'):
                current.readiness(rs, here)
            log.write_text('Ran 3 tests in 0.01s\n\nOK (skipped=1)\n')
            with self.assertRaisesRegex(ValueError, 'assertions'):
                current.readiness(rs, here)
        self.assertIs(rs.ci.CHECKS, rs.CHECKS)


class PreparationTest(PrivateTest):
    def test_scoped_local_review_quota_and_unknown(self):
        from common.store import canonical_sha
        tool = 'sha256:'+'a'*64
        subject = dict(workspace='isolated', project='relay', actor='tester', revision=1,
                       policyDigest=canonical_sha(current.read(current.GOV/'roadmap-v011.json')['efficiencyPolicy']),
                       action='review-synthetic-checkpoint', synthetic=True, toolDigest=tool)
        grant = dict(grantId='sample', scope=canonical_sha(subject), root=str(self.root),
                     expires=int(time.time())+120, limit=1)
        def invoke(key='first', args=subject, value=1):
            return current.reserved_local_review(self.root, lambda _: grant, args, key,
                                                 dict(expected={}, observed={'test':value}), tool)
        with patch.object(current, 'review_checkpoint', return_value={'formalAcceptance':False}) as review:
            self.assertEqual(invoke(), invoke())
            self.assertEqual(review.call_count, 1)
            for kw in (dict(key='second'), dict(value=2), dict(args=dict(subject, revision=2)),
                       dict(args=dict(subject, action='publish')),dict(args=dict(subject, synthetic=False))):
                with self.assertRaises(ValueError):
                    invoke(**kw)
            with patch.dict(grant, expires=1), self.assertRaises(ValueError):
                invoke()
            grant.update(grantId='interrupted',limit=2)
            review.side_effect = ValueError('interrupt')
            with self.assertRaisesRegex(ValueError, 'interrupt'):
                invoke()
            for key in ('first','second'):
                with self.assertRaisesRegex(ValueError, 'Unresolved'):
                    invoke(key)
            self.assertEqual(review.call_count, 2)

    def test_memory_membership_and_scope(self):
        import acceptance_v011
        contract = acceptance_v011.registry()
        policy = contract['efficiencyPolicy']
        added = ['MEM-%02d'%i for i in range(1,11)] + ['RET-%02d'%i for i in range(5,19)]
        self.assertEqual(added, contract['pre'][89:])
        self.assertFalse(set(added).intersection(policy['eligible']))
        self.assertEqual(set(added).intersection(policy['layers']['L3']), {'MEM-03','RET-11'})
        self.assertEqual(sorted(k for layer,ids in policy['layers'].items() if layer!='L0' for k in ids),
                         sorted(contract['pre']+contract['post']+['R3-'+k for k in contract['requiredSubscenarios']]))

    def test_ui08_release_rejection_requires_current_pins_and_no_outstanding_operations(self):
        import acceptance_v011
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        contract = acceptance_v011.registry()
        for doc, change in (
                (policy['ui08Scope'], dict(paths=[])),
                (policy['ui08Acceptance'], dict(phase='UNKNOWN')),
                (roadmap['ui08Acceptance'], dict(terminal=False)),
                (roadmap['ui08Acceptance'], dict(automaticRetry=True)),
                (target, dict(ui08DecisionDigest='')),
                (contract['ui08Acceptance'], dict(publicationAttempts=False)),
                (contract['ui08Acceptance'], dict(pendingOperations=1)),
                (contract['memoryInputs'], {'test/e2e-v0/product_v011.py': '0' * 64}),
                (contract['ui08Inputs'], {'test/e2e-v0/product_v011.py': '0' * 64})):
            with self.subTest(change=change), patch.dict(doc, change), self.assertRaises(ValueError):
                current.check_ui10(policy, roadmap, target, contract)

    def test_profile_check_only_accepts_one_explicit_paid_echo_and_scoped_rotation(self):
        import acceptance_v011
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        contract = acceptance_v011.registry()
        for doc, change in (
                (policy['profileCheckScope'], dict(paths=[])),
                (policy['profileCheckAcceptance'], dict(default='PAID_ECHO')),
                (roadmap['profileCheckAcceptance'], dict(requests=True)),
                (roadmap['profileCheckAcceptance'], dict(revokeBeforeReplace=False)),
                (target, dict(profileCheckDecisionDigest='')),
                (contract['profileCheckAcceptance'], dict(tools=True)),
                (contract['profileCheckAcceptance'], dict(liveProvider=False)),
                (contract['profileCheckAcceptance'], dict(revokeVendorKey=True)),
                (contract['profileCheckInputs'], {'test/e2e-v0/product_v011.py': '0' * 64})):
            with self.subTest(change=change), patch.dict(doc, change), self.assertRaises(ValueError):
                current.check_ui10(policy, roadmap, target, contract)

    def test_paid_echo_override_requires_the_reviewed_route_and_decision(self):
        import acceptance_v011
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        contract = acceptance_v011.registry()
        current.check_ui10(policy, roadmap, target, contract)
        for doc, change in (
                (policy['profileEchoScope'], dict(priorDecision='')),
                (policy['profileEchoScope'], dict(paths=[])),
                (target, dict(profileEchoDecisionDigest='')),
                (roadmap, dict(profileEchoDecisionSha256='')),
                (policy['profileEchoRoute'], dict(method='GET_MODEL')),
                (roadmap['profileEchoRoute'], dict(provider='other')),
                (contract['profileEchoRoute'], dict(endpoint='https://example.org')),
                (contract['profileEchoRoute'], dict(thinking=dict(type='enabled')))):
            with self.subTest(change=change), patch.dict(doc, change), self.assertRaises(ValueError):
                current.check_ui10(policy, roadmap, target, contract)

    def test_ui10_policy_rejects_scope_and_observation_drift(self):
        import acceptance_v011
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        contract = acceptance_v011.registry()
        check = lambda: current.check_ui10(policy, roadmap, target, contract)
        check()
        for doc, patch_data in (
                (policy['ui10Scope'], dict(paths=[])),
                (policy['ui10Acceptance'], dict(unknownEffective='digest')),
                (roadmap['ui10Acceptance'], dict(desktop='mock')),
                (target, dict(ui10DecisionDigest='')),
                (contract['ui10Acceptance'], dict(sameCandidate=1)),
                (contract['ui10Inputs'], {'test/e2e-v0/product_v011.py': '0' * 64})):
            with self.subTest(change=patch_data), patch.dict(doc, patch_data), self.assertRaises(ValueError):
                check()

    def test_ui10_replays_original_bytes_and_requires_independent_denials(self):
        import acceptance_v011
        ui = acceptance_v011.product
        # Local compiler controls cannot produce Desktop or publication evidence.
        setup = """
import {lifecycle,yaml} from './test/fixtures/lifecycle-v090.mjs';
import {editWorkflowBranch} from './dist/orchestration/widgets.js';
import {parse} from 'yaml';
const result={};
for(const name of ['valid','unknown']){
  const data=lifecycle();
  if(name==='unknown')data['x-extra']={nested:{label:'保留',enabled:false}};
  const initial=yaml(data), graph=editWorkflowBranch(initial,'feature/ui10');
  const natural=initial.replace('defaultBranch: synthetic-fixture','defaultBranch: feature/ui10');
  result[name]={initial,graph,natural,yaml:yaml(parse(graph))};
}
console.log(JSON.stringify(result));
"""
        sources = json.loads(subprocess.check_output(['node', '--no-warnings', '--input-type=module', '-e', setup],
                                                     cwd=current.ROOT, env={'PATH': os.environ['PATH']}))
        replay = ui._ui10_replay('alpha', 'feature/ui10', 'x-extra', sources)
        for group, items in sources.items():
            for channel, source in items.items():
                (self.root / f'{group}-{channel}.yaml').write_bytes(source.encode())
        subject = {k: 'test-' + k for k in ui.SUBJECT}
        plan = ui.canonical_sha(dict(project='alpha', branch='feature/ui10', key='x-extra', active='a'*64,
            valid=replay['rows']['valid-initial']['source'], unknown=replay['rows']['unknown-initial']['source']))[7:]
        semantic = replay['rows']['valid-graph']['semantic'][7:]
        unknown = replay['unknown'][7:]
        draft = replay['rows']['unknown-yaml']['draft'][7:]
        native = dict(subject, capturedAt='2026-01-02T00:00:00Z', facts=dict(
                                          plan=plan, originalActive='a'*64, graph=semantic, natural=semantic, yaml=semantic, draft=draft,
                                          unknownBefore=unknown, unknownAfter=unknown))
        audit = dict(facts=dict(active='a'*64, reviewedPlan=plan, preserved=unknown, effective=semantic, draftReadback=draft))
        rows = {}
        trace = dict(schema='runtime-ui10-roundtrip/v1', subject=subject, project='alpha', branch='feature/ui10',
                     unknownKey='x-extra', activeBefore='a'*64, activeAfter='a'*64, rows=rows)
        for group in ('valid', 'unknown'):
            valid = group == 'valid'
            for channel, action in [('graph', 'card.branch'), ('natural', 'expert.edit'), ('yaml', 'yaml.export')]:
                name = group + '-' + channel
                obs = replay['rows'][name]
                denial = None
                issues = []
                if not valid:
                    ref = replay['denials'][channel]
                    issues = ref['issues']
                    result = dict(status='BLOCKED', revisionId=ref['revisionId'], activeRevisionId='sha256:'+'a'*64,
                                  semanticDigest=None, issues=issues, executionAuthorized=False, releaseAuthorized=False)
                    denial = dict(projectId='alpha', requestId=name+'-blocked', revision=len(rows)+1,
                                  operation='lifecycle.definition.save-and-activate', principalId='test-owner',
                                  requestDigest=ref['requestDigest'], result=result, at='2026-01-01T00:00:00Z')
                    audit['facts'][channel+'Receipt'] = ui.canonical_sha(denial)[7:]
                check = dict(receiptId=name+'-check', source=obs['source'], ready=valid,
                             effective=obs['semantic'], issues=issues, validationDigest='b'*64 if valid else None)
                source = group + ('-graph' if channel == 'yaml' else '-initial')
                rows[name] = dict(subject=subject, project='alpha', action=action, **obs,
                                  input=replay['rows'][source]['source'], hostEvent=name+'-host',
                                  validation=check, denial=denial)
        def verify():
            (self.root / 'roundtrip.json').write_text(json.dumps(trace))
            receipts = []
            ui._verify_ui10(self.root, native, audit, receipts)
            self.assertEqual(len(receipts), 15)
        verify()
        row = rows['unknown-natural']
        for obj, change in (
                (trace, dict(rows={k:v for k,v in rows.items() if k!='unknown-yaml'})),
                (trace, dict(activeAfter='b'*64)),
                (trace, dict(subject=dict(subject, sourceCommit='different'))),
                (row, dict(project='other')), (row, dict(action='card.branch')),
                (row, dict(semantic=semantic)), (row, dict(draft=rows['valid-natural']['draft'])),
                (row['denial']['result'], dict(status='ACTIVE')), (row['denial']['result'], dict(issues=[])),
                (row['denial'], dict(requestDigest='0'*64)), (row['denial'], dict(projectId='other')),
                (row['denial'], dict(revision=rows['unknown-graph']['denial']['revision'])),
                (audit['facts'], dict(graphReceipt='0'*64)), (audit['facts'], dict(reviewedPlan='0'*64)),
                (row['validation'], dict(effective='0'*64)), (row['validation'], dict(ready=0)),
                (row, dict(hostEvent=rows['valid-natural']['hostEvent'])),
                (audit['facts'], dict(effective='0'*64))):
            with self.subTest(keys=list(change)), patch.dict(obj, change), self.assertRaises(ValueError):
                verify()
        path = self.root / 'unknown-natural.yaml'
        text = sources['unknown']['natural']
        for bad in (sources['unknown']['initial'], sources['valid']['natural'],
                    text.replace('保留', 'changed'), text.replace('x-extra:', 'x-altered:'),
                    text.replace('enabled: false', 'enabled: true'), text+'x-extra: {}\n'):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                path.write_bytes(bad.encode())
                verify()

    def test_card_source_retains_desktop_and_the_local_receipt_baseline(self):
        import acceptance_v011
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        contract = acceptance_v011.registry()
        check = lambda: current.check_card_source(policy, roadmap, target, contract)
        check()
        scope = policy['ui02Scope']
        frozen = policy['receiptSnapshot'].keys() - set(scope['paths'])
        self.assertEqual(frozen, {'test/ci/release-acceptance-v011.test.py', 'test/e2e-v0/product_v011.py',
                                  'test/e2e-v0/cases/product/lifecycle-v011.json',
                                  'test/test-common/e2e/runner/acceptance_v011.py'})
        for obj, changes in (
                (scope, dict(paths=scope['paths'] + ['src/lifecycle/service.ts'])),
                (target, dict(ui02DecisionDigest='')), (target, dict(releaseAuthorized=True)),
                (roadmap['preparationGroups'], dict(desktop=['UI-02'])),
                (policy['ui02Acceptance'], dict(serviceChange=0)),
                (contract['ui02Acceptance'], dict(offsetEcho='required')),
                (roadmap['ui02Acceptance'], dict(desktop='simulated')),
                (policy['receiptSnapshot'], {'governance/target-v011.json': '0' * 64})):
            with self.subTest(changes=changes), patch.dict(obj, changes), self.assertRaises(ValueError):
                check()
        with patch.object(current, '_pin', return_value='0' * 64), self.assertRaisesRegex(ValueError, 'snapshot'):
            check()

    def test_model_exchange_limits_and_decision_are_pinned(self):
        import acceptance_v011
        contract = acceptance_v011.registry()
        roadmap = current.read(current.ROOT / 'governance/roadmap-v011.json')
        policy = contract['receiptAcceptance']
        self.assertEqual(policy, roadmap['receiptAcceptance'])
        self.assertEqual((policy['taskCount'], policy['maxExchanges']), (1, 2))
        self.assertFalse(policy['redispatch'])
        scope = roadmap['receiptScope']
        self.assertEqual(scope['decisionSha256'], current.read(current.GOV / 'target-v011.json')['receiptDecisionDigest'])
        self.assertFalse(any(name.startswith('src/') for name in scope['paths']))
        self.assertEqual((len(contract['pre']), len(contract['requiredSubscenarios']), contract['post']),
                         (113, 8, ['DEL-04']))

    def test_stream_compatibility_preserves_real_dual_role_gate(self):
        import acceptance_v011
        contract = acceptance_v011.registry()
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        expected = dict(caseId='LLM-01', firstId='required', emptyId='same-index-only',
                        nullArguments='identified-continuation-only', rewriteStream=False, redispatch=False)
        for document in (contract, policy, roadmap):
            self.assertEqual(current.canonical_sha(document['streamAcceptance']), current.canonical_sha(expected))
        self.assertIn('LLM-01', contract['pre'])
        self.assertEqual(len(contract['pre']), 113)
        scope = policy['streamScope']
        self.assertEqual(scope['decisionSha256'], target['streamDecisionDigest'])
        self.assertEqual(scope['decisionSha256'], roadmap['streamDecisionSha256'])
        self.assertEqual([f for f in scope['paths'] if f.startswith('src/')], ['src/orchestration/executor.ts'])
        self.assertIn('test/regression/runtime-v011-m2.test.mjs', scope['paths'])

    def test_both_model_change_policies_are_mandatory(self):
        import acceptance_v011
        contract = acceptance_v011.registry()
        policy = current.read(current.ROOT / 'governance/roadmap-v011.json')
        roadmap = current.read(current.GOV / 'roadmap-v011.json')
        target = current.read(current.GOV / 'target-v011.json')
        current.check_model_change(policy, roadmap, target, contract)
        for doc in (policy, roadmap, contract):
            for field, value in [('disabled', 'allow'), ('priorOutcome', 'UNKNOWN'), ('automaticSwitch', 0),
                                 ('independentApproval', False), ('providerAttempts', 1)]:
                with self.subTest(field=field), patch.dict(doc['modelChangeAcceptance'], {field: value}), \
                        self.assertRaises(ValueError):
                    current.check_model_change(policy, roadmap, target, contract)

    def test_service_guides_reject_stale_duplicated_or_incomplete_current_inventory(self):
        import acceptance_v011
        contract = acceptance_v011.registry()
        for name in ('docs/runtime-v011-preview.md', 'docs/zh-CN/runtime-v011-preview.md', 'test/e2e-v0/README.md', 'test/e2e-v0/README-v011.md'):
            dst = self.root / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(current.ROOT / name, dst)
        current.check_service_guides(contract, self.root)
        for path in self.root.rglob('*.md'):
            old = path.read_text()
            for changed in (old.replace('113', '112').replace('89', '88'), old + '\n' + old, old.replace('SELF-01', '')):
                path.write_text(changed)
                with self.subTest(path=path.name), self.assertRaises(ValueError):
                    current.check_service_guides(contract, self.root)
            path.write_text(old)

    def test_early_inventory_separates_external_resources_from_other_cases(self):
        import acceptance_v011
        contract = acceptance_v011.registry()
        groups = current.read(current.GOV / 'roadmap-v011.json')['preparationGroups']
        result = current.preparation(contract, groups)
        self.assertEqual({k: len(v) for k, v in result['byResource'].items()},
                         dict(desktop=8, browser=7, model=13, serviceBindings=1, humanDecision=2, selfProduction=1, other=81))
        self.assertEqual(result['missing'], len(contract['pre']))
        self.assertFalse(result['releaseAuthorized'] or result['formalAcceptance'])
        for key in ['HOST-02', 'DEL-04']:
            with self.assertRaises(ValueError):
                current.preparation(contract, dict(groups, duplicate=[key]))

    def test_reconnect_is_diagnostic_only_and_never_carries_between_candidates(self):
        import acceptance_v011
        spec = acceptance_v011.registry()
        groups = dict(host=['HOST-08'])
        key = dict(sourceCommit='a'*40, runId=1, attempt=1, artifactId=3,
                   artifactSha256='b'*64, toolDigest='sha256:'+'c'*64)
        def row(k):
            return dict(verified=dict(caseId=k, digest=current.canonical_sha(dict(case=k)), kind='live'))
        audit = dict(sourceCommit=key['sourceCommit'], run=1, totalPre=len(spec['pre']), post=spec['post'],
                     attached=spec['requiredSubscenarios'], individual={k: row(k) for k in ('EXEC-01','HOST-08')},
                     paired={}, coverageCeiling=len(spec['pre']))
        def review(**changes):
            frozen = dict(key, audit=audit)
            expected = dict(key, checkpointDigest=current.canonical_sha(frozen))
            return current.review_checkpoint(spec, groups, expected, frozen | changes)
        self.assertEqual(review()['pendingPairs'], ['HOST-08'])
        self.assertEqual(review()['missing'], len(spec['pre']) - 1)
        for field in key:
            with self.subTest(field=field), self.assertRaises(ValueError):
                review(**{field: 'changed'})
        frozen = dict(key, audit=audit)
        wrapped = dict(frozen, attempt=2)
        with self.assertRaises(ValueError):
            current.review_checkpoint(spec, groups, dict(key, attempt=2,
                checkpointDigest=current.canonical_sha(frozen)), wrapped)
        with self.assertRaises(ValueError):
            review(audit=dict(audit, coverageCeiling=0))
        child = audit['paired']['R3-HOST-08'] = row('R3-HOST-08')
        child['verified']['parentDigest'] = 'wrong'
        with self.assertRaisesRegex(ValueError, 'parent'):
            review()
        child['verified']['parentDigest'] = audit['individual']['HOST-08']['verified']['digest']
        result = review()
        self.assertEqual(result['missing'], len(spec['pre']) - 2)
        self.assertFalse(result['releaseAuthorized'] or result['formalAcceptance'])
        pipe = audit['individual']['PIPE-01'] = row('PIPE-01')
        for delta in [dict(digest=''), dict(kind='static')]:
            with patch.dict(pipe['verified'], delta), self.assertRaisesRegex(ValueError, 'Misdirected'):
                review()
        for field, keys in [('scenarioReceipts', spec['pipelineScenarios']),
                            ('projectReceipts', spec['projectMatrix'] + ['isolation'])]:
            with self.assertRaisesRegex(ValueError, 'Incomplete project'):
                review()
            pipe['verified'][field] = {k: current.canonical_sha(dict(case=k)) for k in keys}
        self.assertEqual(review()['missing'], len(spec['pre']) - 3)

    def test_runtime_plan_checks_wire_contract_without_registration(self):
        import project_protocol as wire
        project = current.read(current.GOV / 'roadmap-v011.json')['runtimeProject']
        protocol = current.read(current.GOV / 'project-pipeline-v1.json')
        with patch.object(wire, 'invoke', side_effect=AssertionError('Must not run a project')):
            result = current.runtime_project_review(project, protocol)
            self.assertEqual(result['scope'], 'offline-plan-only')
            self.assertEqual(result['registration'], 'NOT_EVALUATED')
            self.assertEqual(result['onboarding'], 'REQUIRED_BEFORE_S3')
            self.assertFalse(result['releaseAuthorized'])
            with patch.dict(project['onboarding'], before='PUBLIC_VERIFIED'), self.assertRaises(ValueError):
                current.runtime_project_review(project, protocol)
            for key, invalid in [('releaseAuthorized', True), ('isolatedEvidence', True),
                                 ('mode', 'NEW'), ('recovery', 'new-request'), ('action', 'register')]:
                with patch.dict(protocol['productionAdmission'], {key: invalid}), self.assertRaises(ValueError):
                    current.runtime_project_review(project, protocol)
            for delta in [dict(network=True), dict(unknown='retry'), dict(modelCalls=True),
                          dict(automaticFallback=True), dict(productionAdmission=None)]:
                with self.assertRaises(ValueError):
                    current.runtime_project_review(project, dict(protocol, **delta))
            for action in ('publish', 'promote', 'execute'):
                with patch.dict(project['reviewPlan']['jobs'][-1], action=action), self.assertRaises(ValueError):
                    current.runtime_project_review(project, protocol)


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.c = dict(version=current.VERSION, repository='example/fixture', repositoryId=42,
                      runId=12, artifactId=13, branch='source', sourceCommit='a' * 40, attempt=2,
                      workflow='.github/workflows/ci.yml', artifactSha256='b' * 64)
        repo = dict(id=42, full_name='example/fixture')
        self.run = dict(id=12, status='completed', conclusion='success', run_attempt=2,
                        path=self.c['workflow'], head_sha='a' * 40, head_branch='source',
                        run_started_at='2026-01-01T12:00:00Z', updated_at='2026-01-01T12:08:00Z',
                        repository=repo, head_repository=repo)
        self.upload = dict(id=13, expired=False, name='evopilot-runtime-' + 'a' * 40 + '-package',
                           created_at='2026-01-01T12:07:00Z',
                           digest='sha256:' + 'b' * 64, expires_at='2099-12-31T23:59:59Z', size_in_bytes=100,
                           workflow_run=dict(id=12, head_sha='a' * 40, repository_id=42,
                                             head_repository_id=42, head_branch='source'))

    def observe(self):
        def get(c, path):
            return {'actions/runs/12': self.run, 'actions/artifacts/13': self.upload}[path]
        return current.observe_ci(self.c, get)

    def test_ci_identity_and_retention(self):
        self.assertEqual(self.observe()['artifactId'], 13)
        for target, delta in [(self.run, dict(run_attempt=1)), (self.run, dict(head_repository={})),
                              (self.upload, dict(expired=True)), (self.upload, dict(digest='other')),
                              (self.upload, dict(expires_at='2000-01-01T00:00:00Z')),
                              (self.upload, dict(created_at='2026-01-01T11:59:50Z')),
                              (self.upload['workflow_run'], dict(repository_id=3))]:
            with self.subTest(delta=delta), patch.dict(target, delta), self.assertRaises(ValueError):
                self.observe()

    def test_ci_uncertain_result_only_observes_original(self):
        self.run.update(status='in_progress')
        with self.assertRaisesRegex(rs.Waiting, 'RESUME_PIPELINE_OBSERVATION'):
            self.observe()
        self.run.update(id=99)
        with self.assertRaises(ValueError):
            self.observe()


class CandidateTest(PrivateTest):
    @staticmethod
    def pack(files):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w:gz', format=tarfile.USTAR_FORMAT) as archive:
            for name, data in files.items():
                item = tarfile.TarInfo('package/' + name)
                item.size = len(data)
                archive.addfile(item, io.BytesIO(data))
        return stream.getvalue()

    def fixture(self):
        # Same layout as buildStandaloneDistribution. No install or execution.
        identity = dict(name='@evopilot-next/runtime', version='0.11.0')
        pkg = dict(**identity, dependencies=dict(example='1.0.0'), files=['dist', 'plugins'])
        production = {'node_modules/example': dict(version='1.0.0')}
        hidden = dict(**identity, packages=production, lockfileVersion=3)
        lock = dict(hidden, packages={'': pkg, **production})
        lock_bytes = json.dumps(lock).encode()
        (self.source / 'package-lock.json').write_bytes(lock_bytes)
        self.shipped = {
            'package.json': json.dumps(pkg).encode(),
            'plugins/codex/.codex-plugin/plugin.json': b'{"name":"evopilot-runtime","version":"0.11.0"}',
            'plugins/codex/mcp.template.json': b'{}',
            'plugins/codex/skills/evopilot-runtime-expert/SKILL.md': b'Test skill',
        }
        expert = 'plugins/codex/skills/evopilot-runtime-expert/'
        guides = ('configuration', 'correction', 'execution', 'recovery', 'usage')
        self.shipped[expert + 'SKILL.md'] = ''.join('[guide](references/' + name + '.md)\n'
                                                      for name in guides).encode()
        self.shipped.update({expert + 'references/' + name + '.md': name.encode() for name in guides})
        self.shipped.update({'tools/release/controller/' + n + '.py': b'# fixture'
                             for n in ('project', 'project_protocol', 'project_store')})
        for name, data in self.shipped.items():
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.npm = {**self.shipped, **{key: b'// fixture' for key in (
            'dist/index.js', 'dist/index.d.ts', 'dist/server/cli.js', 'dist/installation/installer.js',
            'dist/host/header-helper.js', 'dist/dashboard/index.html')}}
        self.tree = {
            **self.npm, 'package-lock.json': lock_bytes,
            'node_modules/example/package.json': b'{"name":"example","version":"1.0.0"}',
            'node_modules/.package-lock.json': json.dumps(hidden).encode(),
        }

    def assets(self):
        standalone = self.pack(self.tree)
        inventory = {k: dict(type='file', sha256=rs.sha(v), bytes=len(v), mode=0o644)
                     for k, v in self.tree.items()}
        manifest = dict(schema='runtime-standalone-distribution/v1', version='0.11.0',
                        archiveDigest=rs.sha(standalone), files=inventory)
        return {
            'runtime-dependency-lock.json': self.tree['package-lock.json'],
            'evopilot-runtime-0.11.0-darwin-arm64.tar.gz': standalone,
            'evopilot-next-runtime-0.11.0.tgz': self.pack(self.npm),
            'distribution-manifest.json': json.dumps(manifest).encode(),
            'source-revision.txt': (self.c['sourceCommit'] + '\n').encode(),
        }

    def repin(self, assets, names):
        # Deliberately refresh every caller-controlled pin, including the outer
        # ZIP and both test summaries. Only independent checks can detect drift.
        sums = ''.join(rs.sha(assets[name]) + '  ' + name + '\n' for name in sorted(assets))
        assets.setdefault('SHA256SUMS', sums.encode())
        with zipfile.ZipFile(self.archive, 'w') as z:
            for name, data in assets.items():
                (self.run / 'distribution' / name).write_bytes(data)
                z.writestr(name, data)
                self.c['files'][name] = dict(sha256=rs.sha(data), bytes=len(data))
        self.c['artifactSha256'] = rs.sha(self.archive.read_bytes())
        self.archive.chmod(0o600)
        self.c['sourceTests'] = len(names)
        self.log = (''.join(f'  ✔ {name} (1.00ms)\n' for name in names) +
                    f'ℹ tests {len(names)}\nℹ pass {len(names)}\nℹ fail 0\n'
                    'ℹ skipped 0\nℹ cancelled 0\nℹ todo 0\n')
        for path, value in [(self.evidence / 'CANDIDATE.json', json.dumps(self.c)),
                            (self.evidence / 'RELEASE-NOTES.md', 'fixture'),
                            (self.evidence / 'local-regression.log', self.log),
                            (self.run / 'source-ci.log', self.log +
                             'SHA256 digest of uploaded artifact zip is ' + self.c['artifactSha256'] +
                             '\nactions/runs/19/artifacts/7')]:
            path.write_text(value)
            path.chmod(0o600)

    def setUp(self):
        super().setUp()
        import acceptance_v011
        self.source = self.root / 'source'
        self.source.mkdir()
        self.evidence = self.root / 'evidence'
        self.evidence.mkdir(mode=0o700)
        self.run = self.evidence / 'source-ci-19'
        (self.run / 'distribution').mkdir(parents=True)
        self.archive = self.run / 'source-artifact.zip'
        revision = 'a' * 40
        catalog = acceptance_v011.registry()
        self.c = dict(version='0.11.0', tag='v0.11.0', sourceCommit=revision, files={},
                      repository='yeliang-wang/evopilot-runtime', repositoryId=1416265295,
                      platform='darwin-arm64', workflow='.github/workflows/ci.yml', conclusion='success',
                      releaseAuthorized=False, targetDigest=current._pin(rs.ROOT / 'governance/target-v011.json'),
                      pre=catalog['pre'], post=['DEL-04'], deferred=[], branch='source', mainBefore='b' * 40,
                      runId=19, artifactId=7, attempt=1, notesSha256=rs.sha(b'fixture'))
        self.fixture()
        # Synthetic names exercise duplicate nested cases at the full denominator.
        self.names = ['case-%d' % (i // 2) for i in range(current.REGRESSION_COUNT)]
        self.repin(self.assets(), self.names)

        def git(root, *args):
            if args == ('rev-parse', 'HEAD'):
                return revision.encode()
            if args == ('rev-parse', '--show-toplevel'):
                return str(root).encode()
            if args[0] == 'ls-tree':
                return '\0'.join(self.shipped).encode()
            return b''

        for method in (patch.object(current, '_git', side_effect=git),
                       patch.object(current, 'REGRESSION_DIGEST', rs.canonical_sha(dict(tests=sorted(self.names)))),
                       patch.object(current, 'readiness', return_value=dict(
                           sourceCommit=revision, toolDigest='fixture', receiptDigest='check')),
                       patch.object(current, 'observe_ci', side_effect=lambda *_: dict(bytes=self.archive.stat().st_size))):
            method.start()
            self.addCleanup(method.stop)

    def inspect(self):
        return current._candidate(rs, self.root / 'state', self.source, self.evidence)

    def test_runtime_project_adapter_executes_artifact_checks_and_reconciles_only_known_work(self):
        # Engineering fixture. Do not open a production ledger or a service.
        import project_protocol as wire
        import runpy
        adapter = rs.ROOT / 'tools/release/runtime-project/adapter.py'
        namespace = runpy.run_path(str(adapter))
        root = self.root / 'self-project'
        source = root / 'source'
        (root / 'work').mkdir(parents=True, mode=0o700)
        shutil.copyfile(adapter, root / 'adapter.py')
        candidate = {k:self.c[k] for k in ('version','repository','repositoryId','sourceCommit',
                                           'runId','attempt','artifactId','artifactSha256','files')}
        for name in namespace['project_inputs']():
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if name == 'candidate.json':
                path.write_bytes(wire.canonical(candidate))
            else:
                shutil.copyfile((self.run if name.startswith('distribution/') else rs.ROOT) / name, path)
        cfg = dict(projectId='evopilot-runtime', sourceCommit=candidate['sourceCommit'])
        run = 'self-qualification'
        def ask(action, job=None, plan=None, data=None):
            request = wire.request(cfg, run, action, data or {'intent':'qualification'}, plan, job)
            response = wire.check_response(request, namespace['handle'](request, root))
            return request, response
        self.assertEqual(wire.scan(root)['mode'], 'COMPATIBLE')
        capabilities = ask('describe')[1]['result']['capabilities']
        self.assertEqual(set(capabilities), wire.REQUIRED)
        self.assertEqual(ask('validate')[1]['result']['inputs'], wire.source_pins(root, namespace['project_inputs']()))
        plan = ask('plan')[1]['result']
        wire.check_plan(plan, capabilities)
        for job in plan['jobs']:
            request, response = ask(job['action'], job, wire.digest(plan))
            self.assertEqual(response['status'], 'PASS')
            probe = ask('reconcile', plan=wire.digest(plan), data={'operationId': request['operationId']})[1]
            self.assertEqual(probe['result']['receipt'], response)
        self.assertEqual(ask('reconcile', data={'operationId':probe['operationId']})[1]['status'], 'UNKNOWN')
        before = namespace['verify_result'](root, run)
        self.assertFalse(before['releaseAuthorized'])
        self.assertEqual(before['inventoryCount'], len(self.tree))
        with self.assertRaises(FileExistsError):
            ask('execute', plan['jobs'][0], wire.digest(plan))
        with self.assertRaises(ValueError):
            ask('publish')
        with self.assertRaises(ValueError):
            ask('cleanup', plan['jobs'][-1], '0' * 64)
        self.assertEqual(before, namespace['verify_result'](root, run))
        (source / 'distribution/source-revision.txt').write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            namespace['verify_result'](root, run)

    def test_both_logs_cannot_shrink_or_replace_the_same_baseline(self):
        for names in (['case-0'], self.names[:-1] + ['case-0'], self.names[:-1] + ['replacement']):
            self.repin(self.assets(), names)
            with self.subTest(count=len(names)), self.assertRaisesRegex(ValueError, 'Regression inventory'):
                self.inspect()
        self.c['additionalRegressionNames'] = ['new', 'case-0']
        self.repin(self.assets(), list(reversed(self.names)) + ['new', 'case-0'])
        self.assertEqual(self.inspect()['contract'], self.c)
        self.repin(self.assets(), self.names[:-1] + ['new', 'case-0', 'case-0'])
        with self.assertRaisesRegex(ValueError, 'Regression inventory'):
            self.inspect()

    def test_same_omission_in_both_packages_does_not_hide_missing_guide(self):
        key = 'plugins/codex/skills/evopilot-runtime-expert/references/correction.md'
        del self.tree[key], self.npm[key]
        self.repin(self.assets(), self.names)
        with self.assertRaisesRegex(ValueError, 'Incomplete Runtime distribution'):
            self.inspect()

    def test_rehashed_inconsistent_assets_never_qualify(self):
        for name, replacement, reason in [
            ('SHA256SUMS', b'other', 'SHA256SUMS'),
            ('distribution-manifest.json', b'{}', 'manifest'),
            ('runtime-dependency-lock.json', b'{}', 'dependency lock'),
            ('evopilot-next-runtime-0.11.0.tgz', b'placeholder', 'package archive'),
            ('evopilot-next-runtime-0.11.0.tgz', self.pack({'package.json': b'{}'}), 'npm and standalone'),
            ('evopilot-runtime-0.11.0-darwin-arm64.tar.gz', b'placeholder', 'package archive'),
        ]:
            self.repin({**self.assets(), name: replacement}, self.names)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, reason):
                self.inspect()
        # Also update the manifest correctly, but ship a different dependency.
        self.tree['node_modules/example/package.json'] = b'{"name":"example","version":"2.0.0"}'
        self.repin(self.assets(), self.names)
        with self.assertRaisesRegex(ValueError, 'Installed dependency'):
            self.inspect()

    def test_reconstruct_original_zip_and_logs(self):
        self.assertEqual(self.inspect()['contract'], self.c)
        (self.evidence / 'local-regression.log').write_text(self.log.replace('case', 'different'))
        with self.assertRaisesRegex(ValueError, 'Regression inventory'):
            self.inspect()
        (self.evidence / 'local-regression.log').write_text(self.log)
        self.archive.write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'ZIP digest'):
            self.inspect()

    def test_pending_decision_and_notes_cannot_be_substituted(self):
        path = self.evidence / 'CANDIDATE.json'
        path.write_text(json.dumps(dict(self.c, releaseAuthorized=True)))
        with self.assertRaisesRegex(ValueError, 'releaseAuthorized'):
            self.inspect()
        path.write_text(json.dumps(self.c))
        (self.evidence / 'RELEASE-NOTES.md').write_bytes(b'updated')
        with self.assertRaisesRegex(ValueError, 'notes drift'):
            self.inspect()


class ConnectivityTest(PrivateTest):
    def test_live_monitor_requires_matching_current_service_and_frozen_grant(self):
        from product_v011 import SELF
        from common.sandbox import AcceptanceError
        plan = dict(contract=dict(artifactSha256='a'*64), toolDigest='fixture', evidence=str(self.root))
        observed = dict(stale=False, runs=[dict(completed=4)])
        snap = ({}, dict(serviceId='selected'), dict(monitor=observed))
        response = subprocess.CompletedProcess([], 0)
        with patch.object(SELF, '_base', return_value=self.root), \
                patch.object(SELF, '_snapshot', return_value=snap) as snapshot, \
                patch.object(SELF, 'collect', return_value={'audit.json': b'index'}), \
                patch.object(subprocess, 'run', return_value=response) as run:
            reply = dict(serviceId='selected', projectPipeline=observed)
            response.stdout = json.dumps(reply).encode()
            self.assertTrue(current._live_self(plan).startswith('sha256:'))
            self.assertEqual(run.call_args.args[0][-1], '--production-monitor')
            self.assertEqual(set(run.call_args.kwargs['env']), {'PATH'})
            for change in [dict(serviceId='other'), dict(projectPipeline=dict(stale=True, runs=[]))]:
                response.stdout = json.dumps(dict(reply, **change)).encode()
                with self.assertRaisesRegex(AcceptanceError, 'monitor mismatch'):
                    current._live_self(plan)
            response.stdout = json.dumps(reply).encode()
            snapshot.side_effect = [snap, ({'changed': True}, *snap[1:])]
            with self.assertRaisesRegex(AcceptanceError, 'changed during live read'):
                current._live_self(plan)
            snapshot.side_effect = None
            run.side_effect = subprocess.TimeoutExpired('node', 120)
            with self.assertRaisesRegex(ValueError, 'active SELF-01'):
                current._live_self(plan)

    def test_fixed_endpoints_anonymous_and_exact_source_only(self):
        from controller.github import GitHub
        from product_v011 import DOC_REPO, DOC_PAIRS
        head = 'a' * 40
        c = dict(sourceCommit=head, repository=DOC_REPO, repositoryId=1416265295)
        repo = dict(full_name=DOC_REPO, id=c['repositoryId'], private=False)
        def call(host, path, method='GET', data=None, headers=None, **kwargs):
            self.assertEqual(method, 'GET')
            self.assertIsNone(data)
            self.assertNotIn('Authorization', headers or {})
            if host == 'api.github.com':
                self.assertIn(path, ['/repos/' + DOC_REPO, '/repos/' + DOC_REPO + '/commits/' + head])
                return 200, None, json.dumps(dict(sha=head) if path.endswith(head) else repo).encode()
            if host == 'github.com':
                self.assertEqual(path, '/' + DOC_REPO + '/releases')
                return 200, None, b'page'
            self.assertEqual(host, 'raw.githubusercontent.com')
            prefix = '/' + DOC_REPO + '/' + head + '/'
            self.assertTrue(path.startswith(prefix))
            return 200, None, (current.ROOT / path[len(prefix):]).read_bytes()
        with patch.object(GitHub, '_fetch', side_effect=call) as probe:
            current._anonymous_preflight(c)
            self.assertEqual(probe.call_count, 11)
            self.assertEqual({x.args[1].split(head + '/')[-1] for x in probe.call_args_list[3:]},
                             {n for pair in DOC_PAIRS for n in pair})
        for fault in [(200, None, b'changed'), (302, 'https://example.com', b''), (503, None, b'')]:
            def failed(host, path, *args, **kwargs):
                return fault if host == 'raw.githubusercontent.com' else call(host, path, *args, **kwargs)
            with patch.object(GitHub, '_fetch', side_effect=failed), self.assertRaises(ValueError):
                current._anonymous_preflight(c)

    def test_no_probe_on_unknown_write_or_after_publication(self):
        c = dict(files={'asset': {}})
        with rs.closing(rs.ReleaseState(self.root)) as ledger, patch.object(current, '_anonymous_preflight') as probe:
            ledger.begin('probe', dict(repository='example/fixture', version=current.VERSION))
            def check(count):
                current._before_public_write(self.root, 'probe', c)
                self.assertEqual(probe.call_count, count)
            check(1)
            for action, count in [('tag', 1), ('upload:asset', 2), ('publish', 2)]:
                key = ('probe', 'github.' + action, action, dict(action=action))
                ledger.claim(*key)
                check(probe.call_count)
                ledger.reconcile(*key, dict(id=1))
                check(count)


class RecoveryTest(PrivateTest):
    def setUp(self):
        super().setUp()
        self.plan = dict(version=current.VERSION, repository='example/fixture', toolDigest='test-only',
                         evidence=str(self.root / 'evidence'), contract=dict(sourceCommit='a' * 40,
                         artifactSha256='b' * 64, mainBefore='c' * 40, runId=5, attempt=1, artifactId=6))
        self.rehearsal = dict(origin='github-live', toolDigest='test-only', mode='private-authenticated',
                              cleanup='verified', productionReadback=False, actor=2, journalDigest='fixture')
        (self.root / 'rehearsal').mkdir()
        for method in (patch.object(current, '_candidate', return_value=self.plan),
                       patch.object(rs, 'github_get', return_value=dict(commit=dict(sha='c' * 40))),
                       patch.object(rs, 'rehearsal', return_value=self.rehearsal)):
            method.start()
            self.addCleanup(method.stop)
        probe = patch('acceptance_v011.candidate', return_value='sha256:' + 'd' * 64)
        live = patch.object(current, '_live_self', return_value='sha256:' + 'f' * 64)
        self.production = live.start()
        self.addCleanup(live.stop)
        self.probe = probe.start()
        self.addCleanup(probe.stop)

    def action(self, operation='site', host=None):
        return current.release_check(rs, operation, self.root, 'run', None, None, host=host)

    def test_stopped_or_changed_production_blocks_frozen_site(self):
        self.action()
        self.production.side_effect = ValueError('stopped')
        with self.assertRaisesRegex(ValueError, 'stopped'):
            self.action('preflight')
        self.production.side_effect = None
        self.production.return_value = 'sha256:' + '9' * 64
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.action('preflight')

    def test_standalone_report_cannot_qualify(self):
        with self.assertRaises((ValueError, RuntimeError, OSError)):
            self.action('preflight')
        self.probe.assert_not_called()

    def test_resume_same_nonce_and_read_only_preflight(self):
        self.probe.side_effect = [TimeoutError()] + ['sha256:' + 'd' * 64] * 3
        with self.assertRaises(TimeoutError):
            self.action()
        self.assertEqual(self.action(), self.action())
        with self.assertRaises(rs.Waiting):
            self.action('preflight')
        self.assertEqual([x.args[-1] for x in self.probe.call_args_list], [False, False, False, True])
        self.assertEqual(len({x.kwargs['binding']['siteNonce'] for x in self.probe.call_args_list}), 1)

    def test_receipt_or_input_drift(self):
        self.action()
        self.probe.return_value = 'sha256:' + 'e' * 64
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.action('preflight')
        self.plan.update(toolDigest='changed')
        with self.assertRaisesRegex(ValueError, 'inputs'):
            self.action()

    def test_live_r12_and_operator_are_independent(self):
        self.action()
        for change in [dict(origin='simulated'), dict(toolDigest='old'), dict(cleanup='pending')]:
            with patch.dict(self.rehearsal, change), self.assertRaisesRegex(ValueError, 'Live R12'):
                self.action('preflight')
        with self.assertRaisesRegex(rs.Waiting, 'authenticated decision'):
            self.action('preflight')

    def test_exact_current_decision_qualifies_preflight_only(self):
        review = self.action()
        pins = Binding('run', 2, review['planDigest'], 'fixture')
        ticket = dict(sourceCommit='a' * 40, reviewDigest=review['reviewDigest'],
                      validUntil=time.time_ns() // 1_000_000 + 60_000)
        host = ReleaseHost(pins, None, native_ticket=lambda *_: ticket, authorize=lambda *_: False,
                           fresh=lambda *_: self.fail('Unexpected installation'))
        with patch.object(current, '_anonymous_preflight', side_effect=TimeoutError) as probe:
            with self.assertRaises(TimeoutError):
                self.action('preflight', host)
            probe.assert_called_once()
        with patch.object(current, '_anonymous_preflight') as probe:
            result = self.action('preflight', host)
            probe.assert_called_once()
        self.assertEqual((result['state'], result['scope']), ('READY', 'preflight-only'))
        self.assertFalse(result['releaseAuthorized'])
        with patch.object(current, '_anonymous_preflight'), \
                patch.object(ReleaseHost, 'authenticate_native_decision', side_effect=[True, False]), \
                self.assertRaisesRegex(ValueError, 'expired during probe'):
            self.action('preflight', host)
        def revoke(_):
            self.production.return_value = 'sha256:' + '2' * 64
        with patch.object(current, '_anonymous_preflight', side_effect=revoke), \
                self.assertRaisesRegex(ValueError, 'SELF-01 changed during probe'):
            self.action('preflight', host)
        self.production.return_value = 'sha256:' + 'f' * 64
        for change in [dict(validUntil=0), dict(reviewDigest='wrong'), dict(sourceCommit='0' * 40)]:
            with patch.dict(ticket, change), self.assertRaisesRegex(ValueError, 'decision'):
                self.action('preflight', host)


class R2DeliveryTests(PrivateTest):
    def test_cli_or_missing_host_cannot_publish(self):
        with self.assertRaises(rs.Waiting):
            rs.deliver_v011(self.root, 'run', None, None, host=None)
        with self.assertRaises(SystemExit), patch('sys.stderr', io.StringIO()):
            current.cli(['publish', '--version', '0.11.0'], rs)

    def test_r2_preview_pins_source_and_both_document_languages(self):
        notes = b'R2 release notes'
        (self.root / 'RELEASE-NOTES.md').write_bytes(notes)
        c = dict(version='0.11.0', tag='v0.11.0', repository='example/fixture', repositoryId=12,
                 files={'x': {'sha256': 'a'*64}}, sourceCommit='b'*40, mainBefore='c'*40,
                 notesSha256=rs.sha(notes))
        with patch.object(subprocess, 'check_output', return_value=b'content') as git:
            view = rs.preview(c, self.root, self.root, 2)
            self.assertEqual(view.source, view.sync)
            self.assertEqual(view.title, 'EvoPilot Runtime v0.11.0 Preview')
            self.assertEqual(set(view.docs), {'README.md', 'README_CN.md',
                              'docs/runtime-v011-preview.md', 'docs/zh-CN/runtime-v011-preview.md'})
            self.assertTrue(all(call.args[0][2].startswith(view.source + ':')
                                for call in git.call_args_list))
            (self.root / 'RELEASE-NOTES.md').write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'notes changed'):
                rs.preview(c, self.root, self.root, 2)

    def test_post_install_recovery_never_reissues_publication_or_install(self):
        # Exercise the real frozen S3 state and journal. No network or installer in this test.
        from unittest.mock import Mock
        base = self.root / 'evidence'
        (base / 'source-ci-5/distribution').mkdir(parents=True)
        (base / 'source-ci-5/distribution/x').write_bytes(b'fixture')
        c = dict(sourceCommit='a'*40, artifactSha256='b'*64, mainBefore='c'*40, runId=5,
                 attempt=1, artifactId=6, files={'x': {}})
        plan = dict(version=current.VERSION, repository='example/fixture', toolDigest='test-only',
                    candidate=str(self.root/'candidate'), evidence=str(base), contract=c)
        check = patch.object(current, '_candidate', return_value=plan)
        host = Mock()
        host.actor_id = 7
        calls = []
        def recover(reviewed, key, first):
            calls.append((key['attempt'], first))
            if first:
                raise TimeoutError('Interrupted after installation')
            return dict(attempt=key['attempt'], reviewDigest=key['reviewDigest'], releaseId=8,
                        sourceCommit=c['sourceCommit'], cleaned=True, realDesktop=True, auditDigest='audit')
        host.fresh_or_reconcile.side_effect = recover
        effects = []
        def publish(journal, run_id, *args):
            remote = Mock()
            remote.sync_main.side_effect = lambda: effects.append('sync')
            def commit(files):
                effects.append('publish')
                key = run_id, 'github.publish', 'sha256:'+'a'*64, {'name': 'fixture'}
                self.assertTrue(journal.claim(*key))
                journal.reconcile(*key, dict(id=8, assets={'x': 9}))
                return 8
            remote.publish.side_effect = commit
            remote.verify_docs.return_value = {'README.md':'verified'}
            return remote
        with check, patch('acceptance_v011.candidate', return_value='sha256:'+'d'*64), \
                patch.object(current, '_live_self', return_value='sha256:'+'f'*64), \
                patch.object(current, '_qualify'), patch.object(rs, 'preview'), \
                patch.object(rs, 'Promotion', side_effect=publish), \
                patch('acceptance_v011.published', return_value='sha256:'+'e'*64) as post, \
                patch.object(rs, 'file_digest') as digest:
            digest.return_value.hexdigest.return_value = 'audit'
            current.release_check(rs, 'site', self.root, 'run', None, None)
            def resume():
                return rs.deliver_v011(self.root, 'run', None, None, host=host)
            with self.assertRaises(TimeoutError):
                resume()
            for entry in ('_candidate', '_qualify'):
                with patch.object(current, entry, side_effect=ValueError('expired')), \
                        self.assertRaisesRegex(ValueError, 'expired'):
                    resume()
            self.assertEqual(calls, [(calls[0][0], True)])
            post.assert_not_called()
            post.side_effect = rs.Waiting('anonymous observation pending')
            with self.assertRaises(rs.Waiting):
                resume()
            self.assertEqual(effects, ['publish'])
            post.side_effect = None
            result = resume()
            self.assertEqual(effects, ['publish', 'sync'])
            self.assertEqual(calls, [(calls[0][0], True)] + [(calls[0][0], False)] * 2)
            self.assertEqual(result['dailyInstallation'], 'NOT_EVALUATED')
            self.assertEqual(result['releaseId'], 8)
            self.assertEqual(post.call_args.args[2]['assetIds'], {'x': 9})
            digest.return_value.hexdigest.return_value = 'stale'
            with self.assertRaisesRegex(ValueError, 'Unbound post-release'):
                resume()


class ProjectEvidenceTest(PrivateTest):
    """Synthetic replay controls only. No physical client, provider or release effects."""

    def setUp(self):
        super().setUp()
        import acceptance_v011
        self.product = acceptance_v011.product
        self.rows = current.read(acceptance_v011.SCENARIOS)['cases']
        self.cases = {row['id']: row for row in self.rows}

    def test_qualification_scope(self):
        validate = self.product.qualification_contract
        validate(self.rows)
        for key, changes in [
                ('UI-01', dict(evidence=['native.json', 'audit.json'])),
                ('UI-05', dict(origin='desktop')),
                ('UI-11', dict(evidence=['native.json', 'audit.json', 'capture.png'])),
                ('MEM-03', dict(kind='fault')), ('RET-11', dict(origin='browser')),
                ('AUTH-05', dict(kind='live')), ('LLM-08', dict(kind='fault')),
                ('DEL-04', dict(compare=[]))]:
            with self.subTest(case=key), patch.dict(self.cases[key], changes), self.assertRaises(ValueError):
                validate(self.rows)
        with self.assertRaises(ValueError):
            validate(self.rows[:-1])

    def test_card_and_host_events_are_bound_and_ordered(self):
        product = self.product
        time = '2026-01-01T12:00:00Z'
        for key in (*product.CARD_ROUTES, *product.HOST_ROUTES):
            subject = {k: 'case-' + k for k in product.SUBJECT}
            subject['caseId'] = key
            events = []
            facts = dict(projectId='demo')
            if key in product.CARD_ROUTES:
                name = 'card.json'
                facts.update(client='playwright', resourceSha256='a'*64)
                trace = dict(schema='runtime-card-journey/v1', transport='http-mcp', resourceSha256='a'*64)
                sequence = ['select/runtime.card.select', 'select/runtime.status', 'select/lifecycle.instance.list']
                for action in product.CARD_ROUTES[key]:
                    sequence.append(action)
                    if action.startswith('confirm/'):
                        sequence.extend(['confirm/runtime.receipt.read', 'confirm/runtime.status'])
                for index, item in enumerate(sequence):
                    action, operation = item.split('/')
                    events.append(dict(action=action, operation=operation, at=time,
                                       requestSha256=f'{index:064x}', responseSha256=f'{index+100:064x}'))
            else:
                name = 'host.json'
                facts.update(client='codex-desktop', textOperation='op2', pending='op1')
                trace = dict(schema='runtime-desktop-journey/v1', os='darwin')
                for index, action in enumerate(product.HOST_ROUTES[key]):
                    events.append(dict(action=action, hostEventId='event'+str(index), receiptId='receipt'+str(index),
                                       operation='op'+str(index), at=time))
            trace.update(events=events, subject=subject, projectId='demo', client=facts['client'])
            native = dict(subject, facts=facts, capturedAt=time)
            path = self.root / name
            def verify():
                path.write_text(json.dumps(trace))
                path.chmod(0o600)
                digest = product.sha256(path)
                facts['traceSha256'] = digest[7:]
                product._verify_journey(self.root, native, {name: digest}, [])
            with self.subTest(case=key):
                verify()
                for obj, change in [(trace, dict(projectId='other')), (events[-1], dict(at='2026-01-01T12:01:00Z')),
                                    (events[-1], dict(action='unrelated')), (trace, dict(events=events[:-1]))]:
                    with patch.dict(obj, change), self.assertRaises(ValueError):
                        verify()

    def test_memory_source_matching_and_no_implicit_grants(self):
        product = self.product
        candidate = dict(artifactSha256='a'*64)
        for key in product.MEMORY_CASES:
            row = self.cases[key]
            native, audit = {}, {}
            values = dict(candidate)
            for group, facts in [('native', native), ('audit', audit)]:
                for field, spec in row[group].items():
                    if isinstance(spec, str) and spec.startswith('@'):
                        value = values[spec[1:]]
                    else:
                        value = {':id': 'test-' + field, ':sha': product.canonical_sha({'name': field})[7:],
                                 ':positive': len(values) + 1, ':count': 0, ':atMostOnce': 1,
                                 ':disposition': 'RECONCILE'}.get(spec, spec)
                    facts[field] = values[field] = value
            if key == 'MEM-02':
                native['delivered'] = native['distinctEvents'] + native['duplicates']
            if key == 'RET-05':
                native.update(before=2, threshold=3, distinctAttempts=3)
                audit.update(attemptCount=3, thresholdCount=3)
            if key == 'RET-18':
                native['replans'] = native['limit']
            with self.subTest(case=key):
                product.check_facts(row, candidate, 'run', native, audit)
                for change in (dict(ledgerDigest='0'*64), dict(implicitGrants=False), dict(project='other')):
                    with patch.dict(audit, change), self.assertRaises(ValueError):
                        product.check_facts(row, candidate, 'run', native, audit)

    def test_interruption_needs_a_single_prior_completion(self):
        facts = dict(completedAt='2026-01-01T12:00:00Z', pausedAt='2026-01-01T12:01:00Z',
                     recoveredAt='2026-01-01T12:02:00Z', settledAt='2026-01-01T12:03:00Z')
        native = dict(facts=facts, capturedAt=facts['settledAt'])
        self.product._verify_interruption(native)
        for change in [dict(completedAt=facts['settledAt']), dict(recoveredAt=facts['pausedAt']),
                       dict(settledAt=facts['pausedAt'])]:
            with patch.dict(facts, change), self.assertRaises(ValueError):
                self.product._verify_interruption(native)





if __name__ == '__main__':
    unittest.main()
