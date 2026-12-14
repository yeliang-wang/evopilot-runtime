"""Synthetic GitHub journeys. These tests do not qualify the live R12 gate."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools/release/controller'))
from github import GitHub, Preview, Promotion
from state import ReleaseState
import index as rs


def hashes(files):
    return {name: sha256(data).hexdigest() for name, data in files.items()}


REPO = 'example/isolated'
ROOT = '/repos/' + REPO
TAG = 'sandbox-01'
PAGE = 'https://github.com/' + REPO + '/releases/tag/' + TAG
FILES = {'a.txt': b'original', 'b.txt': b'second'}
DOCS = {name: ('[Release](%s)' % PAGE).encode()
        for name in ('README.md', 'README_CN.md', 'docs/manual.md')}
PLAN = Preview(REPO, 42, TAG, 'a'*40, 'b'*40, 'c'*40, 7, 'Sandbox', 'Preview',
               hashes(FILES), hashes(DOCS), (PAGE,))


class Remote:
    """In-memory server. Disconnects occur after the requested mutation."""
    def __init__(self):
        self.writes = []
        self.data = {}
        self.links = {PAGE: b'Preview'}
        self.docs = dict(DOCS)
        self.repo = dict(full_name=REPO, id=42, default_branch='main', node_id='node',
                         permissions=dict(push=True))
        self.actor = 7
        self.refs = {'heads/main': PLAN.main}
        self.release = None
        self.timeout = None
        self.duplicate = False
        self.anonymous_only = False

    def api(self, path, method='GET', data=None, *, public=False, optional=False):
        if self.anonymous_only and not public:
            raise AssertionError('credentialed call during public readback')
        if method == 'GET':
            if path == ROOT:
                return deepcopy(self.repo)
            if path == '/user':
                return {'id': self.actor}
            if path.startswith(ROOT + '/git/ref/'):
                name = path.split('/git/ref/')[1]
                if name not in self.refs and optional:
                    return None
                return dict(ref='refs/' + name, object=dict(type='commit', sha=self.refs[name]))
            if path.startswith(ROOT + '/releases?per_page=100&page='):
                return deepcopy([self.release] * (2 if self.duplicate else 1)) if self.release else []
            if path in (ROOT + '/releases/9', ROOT + '/releases/tags/' + TAG):
                return deepcopy(self.release)
            raise AssertionError(path)

        if public:
            raise AssertionError('public write')
        if path == ROOT + '/git/refs' and method == 'POST':
            op = 'tag'
            self.refs[data['ref'][5:]] = data['sha']
        elif path == ROOT + '/releases' and method == 'POST':
            op = 'draft'
            self.release = dict(data, author={'id': self.actor}, id=9, assets=[], html_url=PAGE)
        elif path.startswith(ROOT + '/releases/9/assets?') and method == 'POST':
            name = parse_qs(urlsplit(path).query)['name'][0]
            op = 'upload:' + name
            self.data[name] = data
            self.release['assets'].append(dict(
                uploader={'id': self.actor}, state='uploaded', id=len(self.data)+20, name=name,
                digest='sha256:' + sha256(data).hexdigest(),
                browser_download_url='https://github.com/%s/releases/download/%s/%s' % (REPO, TAG, name)))
        elif path == ROOT + '/releases/9' and method == 'PATCH':
            op = 'publish'
            self.release.update(data)
        elif path == '/graphql' and method == 'POST':
            op = 'sync'
            mutation = data['variables']['input']
            expected = dict(name='refs/heads/main', beforeOid=self.refs['heads/main'],
                            afterOid=PLAN.sync, force=False)
            if mutation['refUpdates'] != [expected]:
                raise AssertionError('non-atomic update')
            self.refs['heads/main'] = PLAN.sync
        else:
            raise AssertionError((method, path))
        self.writes.append(op)
        if self.timeout == op:
            self.timeout = None
            raise TimeoutError(op)
        if op == 'sync':
            return dict(data=dict(updateRefs=dict(clientMutationId=mutation['clientMutationId'])))
        if op.startswith('upload:'):
            return deepcopy(self.release['assets'][-1])
        return deepcopy(self.release)

    def anonymous(self, url):
        if url.startswith('https://raw.githubusercontent.com/' + REPO + '/main/'):
            return self.docs[url.split('/main/')[1]]
        if '/releases/download/' in url:
            return self.data[url.split('/')[-1]]
        return self.links.get(url)


class PrivateRemote(Remote):
    def __init__(self):
        super().__init__()
        self.repo.update(full_name=rs.SIMULATION['repository'],id=rs.SIMULATION['repositoryId'],private=True,visibility='private',archived=False)
        self.refs['heads/main']=rs.SIMULATION['source']

    def api(self, path, method='GET', data=None, **opts):
        if opts.get('public'):
            raise AssertionError("unexpected public API")
        if path!='/user':
            assert path.startswith('/repos/'+rs.SIMULATION['repository']+'/') or path=='/repos/'+rs.SIMULATION['repository']
            path=path.replace('/repos/'+rs.SIMULATION['repository'],ROOT,1)
        if path==ROOT+'/immutable-releases':
            return dict(enabled=False)
        if path==ROOT+'/releases/assets/21' and self.release is None:
            return None
        if method=='DELETE':
            self.writes.append(path)
            if path==ROOT+'/releases/9':
                self.release=None
            else:
                del self.refs[path.split('/git/refs/')[1]]
            return None
        result=super().api(path,method,data,**opts)
        if method=='POST' and path==ROOT+'/releases':
            self.release['html_url']='https://github.com/'+rs.SIMULATION['repository']+'/releases/tag/'+data['tag_name']
        return result

    def authenticated_asset(self, repo, asset_id):
        return self.data['synthetic.txt']


class PrivateTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name).resolve()
        self.remote=PrivateRemote()

    def test_R12_private_download_recover_and_cleanup(self):
        first=rs.rehearsal(self.path,'rehearse','test',self.remote)
        result=rs.rehearsal(self.path,'reconcile','test',self.remote)
        self.assertFalse(result['productionReadback'])
        self.assertEqual(first['releaseId'], result['releaseId'])
        self.assertEqual(result,rs.rehearsal(self.path,'inspect','test',self.remote))
        with patch.object(rs,'rehearsal_target',return_value=rs.SIMULATION):
            with self.assertRaisesRegex(ValueError,'drift'):
                rs.rehearsal(self.path,'inspect','test')
        self.assertEqual(result,rs.rehearsal(self.path,'reconcile','test',self.remote))
        self.assertEqual(len(self.remote.writes),6)
        self.assertEqual(set(self.remote.refs),{'heads/main'})
        self.assertIsNone(self.remote.release)
        with self.assertRaisesRegex(ValueError,'drift'):
            rs.rehearsal(self.path,'inspect','other',self.remote)

    def test_R12_download_failure_cleanup_is_not_a_pass(self):
        with patch.object(self.remote,'authenticated_asset',return_value=b'altered'):
            with self.assertRaisesRegex(ValueError,'mismatch'):
                rs.rehearsal(self.path,'rehearse','test',self.remote)
        result=rs.rehearsal(self.path,'cleanup-rehearsal','test',self.remote)
        self.assertFalse(result['qualification'])
        self.assertIsNone(self.remote.release)
        with self.assertRaisesRegex(ValueError,'Incomplete'):
            rs.rehearsal(self.path,'inspect','test',self.remote)

    def test_R12_wrong_visibility(self):
        self.remote.repo['private']=False
        with self.assertRaisesRegex(ValueError,'private'):
            rs.rehearsal(self.path,'rehearse','test',self.remote)
        self.assertFalse(self.remote.writes)

    def test_R12_private_no_cleanup_on_drift(self):
        rs.rehearsal(self.path,'rehearse','test',self.remote)
        self.remote.release['author']['id']+=1
        with self.assertRaisesRegex(ValueError,'identity'):
            rs.rehearsal(self.path,'reconcile','test',self.remote)
        self.assertTrue(self.remote.release)
        self.assertEqual(len(self.remote.writes),4)

    def test_R12_signed_redirect_strips_auth(self):
        client=GitHub('fixture-token',rehearsal_repo=rs.SIMULATION['repository'])
        with patch.object(client,'_fetch',side_effect=[
                (302,'https://release-assets.githubusercontent.com/test',b''),
                (200,None,b'ok')]) as fetch:
            self.assertEqual(client.authenticated_asset(rs.SIMULATION['repository'],21),b'ok')
            self.assertNotIn('fixture-token',str(fetch.call_args_list[-1]))


class Journey(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.state = ReleaseState(Path(self.directory.name).resolve())
        self.state.begin('run', dict(repository=REPO, version=TAG))
        self.addCleanup(lambda: self.state.close())
        self.remote = Remote()
        self.allowed = {'release'}
        self.expiry = 101
        self.trusted = True
        self.calls = []
        self.flow = self.open()

    def open(self):
        def authorize(scope, binding):
            self.calls.append((scope, binding['operation']))
            return (self.trusted and self.expiry > 100 and scope in self.allowed
                    and binding['preview']['repo_id'] == 42 and binding['runId'] == 'run')
        return Promotion(self.state, 'run', PLAN, self.remote, authorize)

    def restart(self):
        self.state.close()
        self.state = ReleaseState(Path(self.directory.name).resolve())
        self.flow = self.open()

    def rejected(self, reason):
        before = list(self.remote.writes)
        with self.assertRaisesRegex(ValueError, reason):
            self.flow.publish(FILES)
        self.assertEqual(before, self.remote.writes)

    def test_R06_authority_and_main(self):
        self.remote.actor = 8
        self.rejected('principal')
        self.remote.actor = 7
        self.expiry = 99
        self.rejected('denied')
        self.expiry = 101
        self.allowed = {'main'}
        self.rejected('denied')
        self.allowed = {'release'}
        self.remote.refs['heads/main'] = 'd'*40
        self.rejected('main drift')
        self.assertEqual([], self.state.status('run')['pending'])

    def test_R07_recover_each_interruption(self):
        sequence = ['tag', 'draft', 'upload:a.txt', 'upload:b.txt', 'publish']
        for op in sequence:
            self.remote.timeout = op
            with self.assertRaisesRegex(TimeoutError, op):
                self.flow.publish(FILES)
            self.restart()
        self.allowed.clear()
        self.assertEqual(9, self.flow.publish(FILES))
        self.assertEqual(sequence, self.remote.writes)
        self.assertEqual([('release', op) for op in sequence], self.calls)
        self.assertEqual([], self.state.status('run')['pending'])

    def test_R07_partial_conflict_duplicate_and_expiry(self):
        self.remote.timeout = 'upload:a.txt'
        with self.assertRaises(TimeoutError):
            self.flow.publish(FILES)
        self.remote.duplicate = True
        self.rejected('ambiguous')
        self.remote.duplicate = False
        self.expiry = 100
        self.rejected('authorization')
        self.remote.release['assets'][0]['digest'] = 'sha256:' + '0'*64
        self.rejected('conflict')
        self.remote.refs['tags/' + TAG] = 'd'*40
        self.rejected('tag conflict')

    def test_R08_public_bytes_and_identity(self):
        self.flow.publish(FILES)
        self.remote.anonymous_only = True
        with self.assertRaisesRegex(ValueError, 'identity'):
            self.flow.readback(10)
        self.remote.data['a.txt'] = b'wrong'
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.flow.readback(9)
        self.remote.release['prerelease'] = False
        with self.assertRaisesRegex(ValueError, 'identity'):
            self.flow.readback(9)

    def test_R08_docs_and_main_authority(self):
        self.flow.publish(FILES)
        with self.assertRaisesRegex(ValueError, 'stale default'):
            self.flow.verify_docs()
        with self.assertRaisesRegex(ValueError, 'authorization'):
            self.flow.sync_main()
        self.allowed = {'main'}
        self.remote.timeout = 'sync'
        with self.assertRaises(TimeoutError):
            self.flow.sync_main()
        self.restart()
        self.assertEqual(PLAN.sync, self.flow.sync_main())
        self.assertEqual(1, self.remote.writes.count('sync'))
        self.remote.anonymous_only = True
        self.remote.docs['README_CN.md'] = b'stale'
        with self.assertRaisesRegex(ValueError, 'stale documentation'):
            self.flow.verify_docs()
        self.remote.docs = dict(DOCS)
        self.remote.links.clear()
        with self.assertRaisesRegex(ValueError, 'invalid documentation link'):
            self.flow.verify_docs()
        self.remote.links[PAGE] = b'Preview'
        self.assertEqual(PLAN.docs, self.flow.verify_docs())

    def test_R11_untrusted_branch_permissions_and_bypass(self):
        self.trusted = False
        self.rejected('authorization')
        self.trusted = True
        self.remote.repo['permissions']['push'] = False
        self.rejected('principal')
        self.remote.repo['permissions']['push'] = True
        self.remote.refs['tags/' + TAG] = PLAN.source
        self.rejected('unmanaged')
        self.assertEqual([], self.remote.writes)

    def test_R11_no_unmanaged_publication_or_plan_change(self):
        self.remote.timeout = 'upload:b.txt'
        with self.assertRaises(TimeoutError):
            self.flow.publish(FILES)
        self.remote.release['draft'] = False
        self.rejected('unmanaged remote object')
        self.assertIsNone(self.state.receipt('run', 'github.publish'))

    def test_R06_main_target_cannot_be_replaced(self):
        self.flow.publish(FILES)
        changed = replace(PLAN, sync='e'*40)
        other = Promotion(self.state, 'run', changed, self.remote, lambda *args: True)
        with self.assertRaisesRegex(ValueError, 'unmanaged or replaced'):
            other.sync_main()
        self.assertEqual(PLAN.main, self.remote.refs['heads/main'])

    def test_R12_simulation_only(self):
        self.assertEqual(9, self.flow.publish(FILES))
        self.restart()
        self.assertEqual(9, self.flow.publish(FILES))
        self.remote.anonymous_only = True
        self.assertEqual(FILES, self.flow.readback(9))
        self.assertEqual(FILES, self.flow.readback(9))
        self.assertEqual(1, self.remote.writes.count('publish'))
        self.assertEqual(PLAN.main, self.remote.refs['heads/main'])

    def test_no_token_on_public_requests_or_redirects(self):
        api = GitHub('synthetic')
        with patch.object(api, '_fetch', return_value=(200, None, b'{}')) as fetch:
            api.api(ROOT, public=True)
            self.assertNotIn('Authorization', fetch.call_args.args[4])
        with patch.object(api, '_fetch', return_value=(302, 'https://example.org', b'')) as fetch:
            with self.assertRaisesRegex(ValueError, 'destination'):
                api.anonymous(PAGE)
            self.assertEqual(1, fetch.call_count)


if __name__ == '__main__':
    unittest.main()
