"""Cross-component tests for the Python host of the DataRig loop."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'tools/release/controller'))
import index as rs


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.directory = self.root/'runs-root'
        self.plan = rs.make_plan(self.root/'candidate', self.root/'evidence')

    def test_R01_shared_code_and_target(self):
        parity = rs.parity()
        self.assertEqual(len(parity['files']), 6)
        self.assertEqual(sum(parity['files'].values()), 18)
        self.assertTrue(rs.gate()[1].startswith('sha256:'))

    def test_R02_watch_only(self):
        c = self.plan['contract']
        with self.assertRaisesRegex(rs.Waiting, 'RESUME_PIPELINE_OBSERVATION'):
            rs.observe_ci(c, lambda *_: dict(status='in_progress', id=c['runId']))
        with self.assertRaisesRegex(rs.Waiting, 'RECONCILE_WITHOUT_REPLAY'):
            rs.observe_ci(c, lambda *_: dict(status='in_progress', id=7))

    def test_R05_shared_loop_resume(self):
        calls = []
        def step(flow, hb):
            calls.append(flow.state['activeStage'])
            return {}
        def wait(flow, hb):
            raise rs.Waiting('missing rehearsal')
        with patch.multiple(rs.RuntimeLifecycle,checks=step,rc=step,site=step,merge=wait):
            start = rs.execute('start', self.directory, 'case', self.plan)
            self.assertEqual(start['state'],'WAITING')
            before = rs.execute('status', self.directory, 'case')
            self.assertEqual(rs.execute('start', self.directory, 'case', self.plan),before)
            self.assertEqual(rs.execute('resume', self.directory, 'case'),start)
            self.assertEqual(calls, ['checks','rc','site'])
            with closing(rs.ReleaseState(str(self.directory))) as db:
                self.assertFalse(db.status('case')['pending'])

    def test_R11_sandbox_policy_only(self):
        c = self.plan['contract']
        def get(contract, path):
            self.assertEqual(path,'branches/main')
            return dict(protected=False, commit=dict(sha=contract['mainBefore']))
        self.assertEqual(rs.protections(c, get),
                         dict(main=c['mainBefore'],enforcement='sandbox-only'))
        self.assertIn('PUBLIC-READBACK',c['post'])

    def test_R12_does_not_replace_public_case(self):
        with self.assertRaisesRegex(ValueError, 'Rehearsal|review|contract|fixture'):
            rs.rehearsal_plan('tool','v0.10.0',7,'simulated',rs.SIMULATION)
        rule = rs.read(rs.GOV/'acceptance.json')['required']['R12']
        self.assertTrue(rule['requiresLive'])
        self.assertNotIn('repository', rule)
        self.assertNotEqual(rule['bindingDigest'],rs.canonical_sha(rs.SIMULATION))

    def test_R06_unreviewed_main(self):
        def get(c, url):
            if url=='branches/main':
                return dict(commit=dict(sha='0'*40))
            if url.startswith('rulesets'):
                return []
            return dict(environments=[])
        with self.assertRaisesRegex(ValueError,'Unexpected upstream main'):
            rs.protections(self.plan['contract'],get)


if __name__ == '__main__':
    unittest.main()
