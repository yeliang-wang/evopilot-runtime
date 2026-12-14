"""Offline negative and recovery tests for version acceptance. No release credit."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'tools/release/controller'))
import index as rs
from index import acceptance as suite
from common.sandbox import order_cases


class VersionTest(unittest.TestCase):
    def setUp(self):
        self.c, self.tool = rs.gate()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / 'state'
        self.inputs = patch.object(suite.product, 'validate_inputs', return_value={'fixture': True})
        self.inputs.start()
        self.addCleanup(self.inputs.stop)
        self.calls = []
        def exercise(group, c, source, folder, get):
            self.calls.append(group)
            (folder / 'proof').write_text(group)
            return dict(serviceId=group, pluginId=group)
        self.driver = patch.object(suite.product, 'exercise', side_effect=exercise)
        self.mock = self.driver.start()
        self.addCleanup(self.driver.stop)

    def action(self, op, mode='published', **kwargs):
        plan = suite.freeze(self.c, self.tool, mode, self.base, self.base) if op == 'plan' else None
        return suite.dispatch(self.root, 'demo', op, self.c, self.tool, None, plan=plan, **kwargs)

    def test_fixed_scope(self):
        for mode, count in [('offline', 16), ('candidate', 18), ('published', 20)]:
            self.root = self.base / mode
            self.action('plan', mode)
            result = self.action('run')
            self.assertEqual((result['decision'], result['passed'], result['required']), ('PASS', count, count))
            self.assertFalse(result['releaseAuthorized'])
            self.assertTrue(set(result['deferred']).isdisjoint(result['cases']))

    def test_immutable_profile_and_tool(self):
        self.action('plan')
        with self.assertRaises(RuntimeError):
            self.action('plan', 'offline')
        self.tool = 'changed'
        with self.assertRaises(ValueError):
            self.action('resume')

    def test_partial_resume_and_tamper(self):
        self.action('plan')
        self.assertEqual(self.action('run', step=True)['decision'], 'INCOMPLETE')
        with self.assertRaises(ValueError):
            self.action('run')
        self.assertEqual(self.action('resume')['passed'], 20)
        self.action('resume')
        self.assertEqual(len(self.calls), 5)
        next(self.root.rglob('proof')).write_text('tampered')
        with self.assertRaises(ValueError):
            self.action('report')

    def test_interrupted_without_proof_is_not_replayed(self):
        self.action('plan')
        self.mock.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.action('run')
        self.assertEqual(self.action('status')['decision'], 'BLOCKED')
        self.assertEqual(self.action('resume')['decision'], 'FAIL')
        self.assertEqual(self.mock.call_count, 1)

    def test_failure_stops_dependents(self):
        self.action('plan')
        self.mock.side_effect = ValueError('no observation')
        self.assertEqual(self.action('run')['passed'], 0)
        self.assertEqual(self.mock.call_count, 1)
        with self.assertRaises(ValueError):
            self.action('resume')

    def test_gate_contract_drift(self):
        for change in ['pre', 'deferred', 'sequence']:
            c = dict(self.c)
            roadmap = rs.read(rs.GOV / 'roadmap.json')
            (roadmap if change == 'sequence' else c)[change] = []
            with self.assertRaises(ValueError):
                suite.registry(c, rs.read(rs.GOV / 'target.json'), roadmap)

    def test_unknown_dependency_and_missing_test(self):
        with self.assertRaises(ValueError):
            order_cases([dict(id='first', dependsOn=['unknown'])])
        with self.assertRaises(ValueError):
            suite.product.regression('ℹ tests 68\nℹ pass 68\nℹ skipped 1')

    def test_s3_requires_bound_receipt(self):
        base = self.base / 'artifacts'
        base.mkdir()
        (self.base / ('source-ci-%s' % self.c['runId']) / 'distribution').mkdir(parents=True)
        args = self.root, 'demo', self.c, self.tool, None, self.base
        with self.assertRaises(RuntimeError):
            suite.candidate(*args, True, binding='S3')
        result = suite.candidate(*args, False, binding='S3')
        self.assertEqual(result, suite.candidate(*args, True, binding='S3'))
        self.assertEqual(len(self.calls), 4)
        self.assertNotIn('download', self.calls)
        with self.assertRaises(ValueError):
            suite.candidate(*args, True, binding='unrelated')
        with self.assertRaises(ValueError):
            self.action('resume')

    def test_crash_after_evidence_before_ledger(self):
        self.action('plan')
        from common.store import RunRecord
        with patch.object(RunRecord, 'save_state', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.action('run')
        next(self.root.rglob('proof')).unlink()
        with self.assertRaises(ValueError):
            self.action('resume')
        self.assertEqual(self.calls, ['regression'])

    def test_only_definite_read_only_failure_retryable(self):
        for i, error in enumerate([subprocess.CalledProcessError(1, ['node']), TimeoutError()]):
            self.root = self.base / str(i)
            self.action('plan')
            self.mock.side_effect = error
            self.assertEqual(self.action('run')['retryable'], i == 0)

    def test_build_drift(self):
        self.action('plan', 'offline')
        self.action('run', step=True)
        suite.product.validate_inputs.return_value = {'fixture': False}
        with self.assertRaises(ValueError):
            self.action('resume')
        self.assertEqual(self.calls, ['regression'])

    def test_new_attempt_cannot_inherit_the_previous_result(self):
        from unittest.mock import Mock
        plan = rs.make_plan(self.base / 'candidate', self.base / 'evidence')
        record = Mock(run_id='demo')
        record.state.return_value = dict(state='BLOCKED', activeStage='site', stages={'rc': {'state':'COMPLETE'}},
                                         siteNonce='previous')
        flow = rs.RuntimeLifecycle(plan, record, Mock(), self.root)
        old = flow.acceptance_root()
        with patch.object(suite, 'candidate', return_value='failure-digest') as check:
            flow.retry_site()
            self.assertTrue(check.call_args.kwargs['retry'])
        self.assertNotEqual(old, flow.acceptance_root())
        self.assertNotIn('siteNonce', flow.state)
        self.assertEqual(flow.state['failedSiteReceipts'], ['failure-digest'])
        with self.assertRaises(ValueError):
            flow.retry_site()

    def test_s0_interruption_is_recoverable(self):
        from common.store import RunRecord
        plan = rs.make_plan(self.base / 'candidate', self.base / 'evidence')
        with patch.object(RunRecord, 'initialize', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                rs.execute('start', self.root, 'initial', plan)
        with patch.object(rs.RuntimeLifecycle, 'checks', side_effect=rs.Waiting('fixture')):
            self.assertEqual(rs.execute('start', self.root, 'initial', plan)['state'], 'WAITING')


if __name__ == '__main__':
    unittest.main()
