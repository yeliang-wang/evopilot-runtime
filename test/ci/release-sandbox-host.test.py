"""Offline operator boundary tests. No live authorizations or platform calls."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'tools/release/controller'))
import index as rs
from host import Binding, FreshInstall, ReleaseHost, private_json


def write(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    path.chmod(0o600)


class HostTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.c = rs.read(rs.GOV/'versions/0.10.0.json')
        self.plan = dict(candidate=str(self.root/'source'), evidence=str(self.root/'evidence'),
                         contract=self.c, toolDigest='synthetic-tool')
        binding = Binding('example', 42, rs.canonical_sha(self.plan), 'synthetic-receipt')
        self.ticket = Mock(return_value=None)
        self.allow = Mock(return_value=False)
        self.host = ReleaseHost(binding, None, native_ticket=self.ticket, authorize=self.allow, fresh=Mock())

    def test_R06_exact_decision_per_operation(self):
        verify = self.host.authenticate_native_decision
        self.assertFalse(verify(self.plan, 'other'))
        self.assertFalse(verify(dict(self.plan, candidate='/other'), 'example'))
        self.ticket.assert_not_called()
        self.assertFalse(verify(self.plan, 'example'))
        with patch('host.time.time_ns',return_value=1000000):
            self.ticket.return_value = dict(reviewDigest=self.c['reviewDigest'],
                                            sourceCommit=self.c['sourceCommit'],validUntil=2)
            self.assertTrue(verify(self.plan, 'example'))
            for change in [dict(validUntil=1), dict(reviewDigest='changed'), dict(sourceCommit='other')]:
                with patch.object(self.host, 'native_ticket', return_value=dict(self.ticket.return_value, **change)):
                    self.assertFalse(verify(self.plan, 'example'))

    def test_R11_scope_and_exact_preview(self):
        from types import SimpleNamespace
        with patch.object(rs, 'preview', return_value=SimpleNamespace()), patch('host.asdict',return_value={'tag':'demo'}):
            b = dict(runId='example', operation='publish', preview={'tag':'demo'})
            self.assertFalse(self.host.permit('release', b, self.plan))
            self.allow.return_value = True
            self.assertTrue(self.host.permit('release', b, self.plan))
            self.assertFalse(self.host.permit('main', b, self.plan))
            self.assertFalse(self.host.permit('release', dict(b, operation='upload:unknown'), self.plan))
            self.assertFalse(self.host.permit('release', dict(b, preview={'tag':'other'}), self.plan))
            self.assertTrue(self.host.permit('main', dict(b, operation='sync'), self.plan))

    def test_R11_rehearsal_cannot_transfer(self):
        inventory = rs.read(rs.GOV/'acceptance.json')
        receipt = dict(origin='github-live',toolDigest='synthetic-tool',cleanup='verified',
                       productionReadback=False,actor=42,journalDigest='synthetic-receipt')
        def eligible(**changes):
            return self.host.qualified(self.plan,dict(R11='sandbox-only',R12=dict(receipt,**changes)),inventory)
        self.assertTrue(eligible())
        for case in [dict(actor=7),dict(origin='simulated'),dict(toolDigest='changed'),
                     dict(cleanup='pending'),dict(journalDigest='changed')]:
            self.assertFalse(eligible(**case))

    def test_R12_live_replay_must_be_independent(self):
        result = {'tag': 'synthetic'}
        history = [('R12-DOWNLOADED',dict(pid=123,result=result)),
                   ('R12-REPLAYED',dict(pid=123,result=result))]
        with self.assertRaisesRegex(ValueError, 'separate process'):
            rs.verify_replay(history,result,'github-live')
        history[1][1]['pid'] = 456
        rs.verify_replay(history,result,'github-live')
        history[1][1]['result'] = {'tag':'different'}
        with self.assertRaisesRegex(ValueError,'exact replay'):
            rs.verify_replay(history,result,'github-live')

    def test_R12_no_private_binding_no_live_call(self):
        path = self.root/'rehearsal-binding.json'
        with patch.object(rs.subprocess,'check_output',side_effect=AssertionError('no gh invocation')):
            with self.assertRaises(FileNotFoundError):
                rs.rehearsal(self.root,'rehearse','test')
            write(path, rs.SIMULATION)
            with self.assertRaisesRegex(ValueError, 'drift'):
                rs.rehearsal(self.root,'rehearse','test')
            path.chmod(0o644)
            with self.assertRaisesRegex(ValueError,'0600'):
                private_json(path)
            alias = self.root/'redirect'
            alias.symlink_to(path)
            with self.assertRaises(ValueError):
                private_json(alias)

    def test_R10_attempt_survives_restart_but_not_another_journal(self):
        args = ('original', 11, self.c['reviewDigest'], dict(serviceId='old',pluginId='original'))
        root = self.root/'journal'
        with closing(rs.ReleaseState(root)) as journal:
            journal.begin('original',dict(repository='example/demo',version='demo'))
            key, first = rs.claim_fresh(journal,*args)
            self.assertTrue(first)
        with closing(rs.ReleaseState(root)) as journal:
            self.assertEqual(rs.claim_fresh(journal,*args),(key,False))
            journal.reconcile(*key, dict(proof='synthetic'))
            self.assertEqual(rs.claim_fresh(journal,*args),(key,False))
            with self.assertRaises(ValueError):
                rs.claim_fresh(journal,'original',12,*args[2:])
        with closing(rs.ReleaseState(self.root/'second')) as journal:
            journal.begin('original',dict(repository='example/demo',version='demo'))
            other, _ = rs.claim_fresh(journal,*args)
            self.assertNotEqual(key[-1]['attempt'],other[-1]['attempt'])

    def test_R10_fresh_recovery_never_restarts_the_runner(self):
        new = self.root/'new'
        binding = dict(runId='test',attempt='a'*64,releaseId=11,reviewDigest=self.c['reviewDigest'])
        binding['previous'] = dict(serviceId='before',pluginId='before')
        cleanup = Mock(return_value=dict(processes=[],directories=[],leases=[]))
        install = FreshInstall(new,node=Path(sys.executable).resolve(),
                               codex=Path(sys.executable).resolve(),observe_cleanup=cleanup)
        def synthetic(*args,**kwargs):
            self.assertNotIn('GH_TOKEN',kwargs['env'])
            self.assertFalse(list((new/'home').iterdir()))
            rb = dict(binding, source='GITHUB_PUBLIC', sourceCommit=self.c['sourceCommit'],assets=self.c['files'])
            write(new/'post/public-readback.json',rb)
            write(new/'post/simulated-expert.json',dict(runtime={'serviceId':'after'},plugin={'id':'after'}))
        with patch('host.subprocess.run',side_effect=synthetic) as runner:
            with self.assertRaises(FileNotFoundError):
                install(self.plan,binding,False)
            first = install(self.plan,binding,True)
            self.assertEqual(first,install(self.plan,binding,False))
            with self.assertRaises(ValueError):
                install(self.plan,dict(binding,releaseId=12),False)
            for change in (dict(attempt='b'*64),dict(runId='different')):
                with self.assertRaises(FileExistsError):
                    install(self.plan,dict(binding,**change),True)
                with self.assertRaisesRegex(ValueError, 'drift'):
                    install(self.plan,dict(binding,**change),False)
            cleanup.return_value['leases'].append('unresolved')
            with self.assertRaisesRegex(ValueError,'Unresolved'):
                install(self.plan,binding,False)
            runner.assert_called_once()


if __name__ == '__main__':
    unittest.main()
