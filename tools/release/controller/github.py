"""Preview promotion using an externally authenticated, trusted authorization source.

The caller owns qualification, exact decision authentication and post-install
eligibility. Neither a GitHub token nor the presence of an object is authority.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256
from http.client import HTTPSConnection
import json
import re
from pathlib import Path
import sys
from typing import Callable, Dict, Protocol, Tuple
from urllib.parse import urlsplit, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.release_lifecycle import require


@dataclass(frozen=True)
class Preview:
    repo: str
    repo_id: int
    tag: str
    source: str
    main: str
    sync: str
    actor_id: int
    title: str
    body: str
    assets: Dict[str, str]
    docs: Dict[str, str]
    links: Tuple[str, ...]

    def __post_init__(self):
        require(re.fullmatch(r'[\w-]+/[\w-][\w.-]*', self.repo, re.ASCII), 'repository')
        require(self.repo_id > 0 and self.actor_id > 0 and self.title and self.body, 'identity')
        require(self.assets and re.fullmatch(r'[a-zA-Z0-9][\w.-]*', self.tag, re.ASCII), 'tag/assets')
        for oid in (self.source, self.main, self.sync):
            require(re.fullmatch('[0-9a-f]{40}', oid) and oid != '0'*40, 'commit')
        for name, digest in list(self.assets.items()) + list(self.docs.items()):
            require(re.fullmatch('[0-9a-f]{64}', digest), 'sha256')
            require(all(re.fullmatch(r'[\w-][\w.-]*', part, re.ASCII)
                        for part in name.split('/')), 'path')
        require(all('/' not in name for name in self.assets), 'asset name')


class Transport(Protocol):
    def api(self, path: str, method: str = 'GET', data=None, *,
            public: bool = False, optional: bool = False): ...
    def anonymous(self, url: str) -> bytes: ...


class GitHub:
    """Fixed endpoints, explicit in-memory credential, anonymous downloads only."""
    def __init__(self, token: str, *, rehearsal_repo=None):
        self._rehearsal_repo = rehearsal_repo
        self._token = token

    @staticmethod
    def _fetch(host, path, method='GET', data=None, headers=None, limit=16 << 20):
        connection = HTTPSConnection(host, timeout=60)
        try:
            connection.request(method, path, data, {'User-Agent': 'runtime-sandbox', **(headers or {})})
            response = connection.getresponse()
            content = response.read(limit + 1)
            require(len(content) <= limit, 'GitHub response too large')
            return response.status, response.getheader('Location'), content
        finally:
            connection.close()

    def api(self, path, method='GET', data=None, *, public=False, optional=False):
        require(path.startswith('/') and (method == 'GET' or not public), 'request scope')
        upload = isinstance(data, bytes)
        host = 'uploads.github.com' if upload else 'api.github.com'
        headers = {'Accept': 'application/vnd.github+json',
                   'Content-Type': 'application/octet-stream' if upload else 'application/json'}
        if not public:
            require(self._token, 'missing scoped GitHub credential')
            headers['Authorization'] = 'Bearer ' + self._token
        if data is not None and not upload:
            data = json.dumps(data).encode()
        status, _, content = self._fetch(host, path, method, data, headers)
        if status == 404 and optional and method == 'GET':
            return None
        if method == 'DELETE' and status == 204:
            return None
        require(status in (200, 201), 'GitHub HTTP %s' % status)
        return json.loads(content)

    def authenticated_asset(self, repo, asset_id):
        require(repo and repo == self._rehearsal_repo and type(asset_id) is int and asset_id > 0, 'test asset scope')
        status, location, data = self._fetch('api.github.com',
            f'/repos/{repo}/releases/assets/{asset_id}', headers={
                'Accept': 'application/octet-stream', 'Authorization': 'Bearer ' + self._token})
        if status == 200:
            return data
        require(status in (302, 307) and location, 'authenticated asset unavailable')
        # The temporary signed redirect must never receive a GitHub credential.
        return self.anonymous(location)

    def anonymous(self, url):
        for _ in range(4):
            parsed = urlsplit(url)
            require(parsed.scheme == 'https' and parsed.netloc in (
                'github.com', 'raw.githubusercontent.com', 'release-assets.githubusercontent.com',
                'objects.githubusercontent.com'), 'unexpected anonymous destination')
            path = parsed.path + ('?' + parsed.query if parsed.query else '')
            status, url, content = self._fetch(parsed.netloc, path, limit=256 << 20)
            if status == 200:
                return content
            require(status in (301, 302, 303, 307, 308) and url, 'public link unavailable')
        raise ValueError('redirect limit')


class Promotion:
    def __init__(self, state, run_id: str, preview: Preview, adapter: Transport,
                 authorize: Callable[[str, dict], bool]):
        require(state.status(run_id)['repository'] == preview.repo, 'wrong release journal')
        self.state = state
        self.run = run_id
        self.p = deepcopy(preview)
        self.remote = adapter
        self.authorize = authorize
        self.base = '/repos/' + self.p.repo
        self.page = 'https://github.com/' + self.p.repo + '/releases/tag/' + self.p.tag

    def _repository(self, public=False):
        repo = self.remote.api(self.base, public=public)
        require(repo['id'] == self.p.repo_id and repo['full_name'] == self.p.repo
                and repo['default_branch'] == 'main', 'repository drift')
        if not public:
            require(repo['permissions']['push'] is True
                    and self.remote.api('/user')['id'] == self.p.actor_id, 'wrong principal')
        return repo

    def _ref(self, name, public=False):
        item = self.remote.api(self.base + '/git/ref/' + name, public=public, optional=True)
        if item is None:
            return None
        require(item['ref'] == 'refs/' + name and item['object']['type'] == 'commit', 'unexpected ref')
        return item['object']['sha']

    def _tag(self, public=False):
        return self._ref('tags/' + self.p.tag, public)

    def _key(self, op, release_id=None):
        binding = dict(runId=self.run, operation=op, preview=asdict(self.p))
        binding['preview']['links'] = list(self.p.links)
        if release_id is not None:
            binding['releaseId'] = release_id
        rid = sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest()
        return self.run, 'github.' + op, rid, binding

    def _dispatch(self, op, path, method, data, release_id=None):
        key = self._key(op, release_id)
        self._repository()
        require(self._ref('heads/main') == self.p.main, 'main drift')
        require(self._tag() == (None if op == 'tag' else self.p.source), 'tag drift')
        scope = 'main' if op == 'sync' else 'release'
        require(self.authorize(scope, deepcopy(key[-1])) is True, 'authorization denied')
        require(self.state.claim(*key), 'uncertain outcome, reconcile before retry')
        return self.remote.api(path, method, data)

    def _confirm(self, op, receipt, release_id=None):
        key = self._key(op, release_id)
        require(self.state.has_intent(*key[:2]), 'unmanaged remote object')
        self.state.reconcile(*key, receipt)

    def _find(self):
        matches = []
        for page in range(1, 101):
            rows = self.remote.api(self.base + '/releases?per_page=100&page=' + str(page))
            matches.extend(row for row in rows if row['tag_name'] == self.p.tag)
            if len(rows) < 100:
                require(len(matches) <= 1, 'ambiguous release')
                return matches[0] if matches else None
        raise ValueError('incomplete release inventory')

    def _inspect(self, release, release_id, complete=False):
        p = self.p
        require(isinstance(release, dict), 'missing release')
        require(type(release_id) is int and release_id > 0 and release['id'] == release_id
                and release['author']['id'] == p.actor_id and release['tag_name'] == p.tag
                and release['target_commitish'] == p.source and release['name'] == p.title
                and release['body'] == p.body and release['prerelease'] is True
                and type(release['draft']) is bool, 'release identity mismatch')
        found = {}
        for asset in release['assets']:
            name = asset['name']
            require(name in p.assets and name not in found and asset['state'] == 'uploaded'
                    and asset['uploader']['id'] == p.actor_id
                    and asset['digest'] == 'sha256:' + p.assets[name], 'asset conflict')
            require(type(asset['id']) is int and asset['id'] > 0 and asset['id'] not in found.values(),
                    'duplicate or invalid asset identity')
            found[name] = asset['id']
        if complete or not release['draft']:
            require(found.keys() == p.assets.keys(), 'incomplete release')
        return found

    def publish(self, files: Dict[str, bytes]) -> int:
        p = self.p
        files = dict(files)
        require(all(type(data) is bytes for data in files.values()) and
                {n: sha256(data).hexdigest() for n, data in files.items()} == p.assets, 'candidate drift')
        self._repository()
        release = self._find()
        tag = self._tag()
        if not tag:
            require(release is None, 'unmanaged release without tag')
            self._dispatch('tag', self.base + '/git/refs', 'POST',
                           dict(ref='refs/tags/' + p.tag, sha=p.source))
            tag = self._tag()
        require(tag == p.source, 'tag conflict')
        self._confirm('tag', dict(sha=tag))
        if release is None:
            result = self._dispatch('draft', self.base + '/releases', 'POST',
                                    dict(tag_name=p.tag, target_commitish=p.source, name=p.title,
                                         body=p.body, draft=True, prerelease=True))
            release = self._find()
            require(release and release['id'] == result['id'], 'ambiguous new draft')
        rid = release['id']
        initial = self._inspect(release, rid)
        self._confirm('draft', dict(id=rid))
        path = self.base + '/releases/' + str(rid)
        # Reject a pre-existing upload without our own intent before adding
        # any missing files, even if the unmanaged file sorts last.
        for name in initial:
            self._confirm('upload:' + name, dict(id=initial[name], digest=p.assets[name]), rid)
        for name in sorted(files):
            op = 'upload:' + name
            found = self._inspect(release, rid)
            if name not in found:
                require(release['draft'], 'only a draft may receive uploads')
                result = self._dispatch(op, path + '/assets?' + urlencode({'name': name}),
                                        'POST', files[name], rid)
                release = self.remote.api(path)
                found = self._inspect(release, rid)
                require(found.get(name) == result['id'], 'uncertain upload')
            self._confirm(op, dict(id=found[name], digest=p.assets[name]), rid)

        release = self._find()
        ids = self._inspect(release, rid, complete=True)
        for name in ids:
            self._confirm('upload:' + name, dict(id=ids[name], digest=p.assets[name]), rid)
        if release['draft']:
            self._dispatch('publish', path, 'PATCH', dict(draft=False, prerelease=True), rid)
            release = self._find()
        require(self._inspect(release, rid, complete=True) == ids and release['draft'] is False
                and self._tag() == p.source, 'published release drift')
        self._confirm('publish', self._publication(rid, ids), rid)
        return rid

    def _publication(self, release_id, asset_ids):
        return dict(id=release_id, assets=asset_ids, request=self._key('publish', release_id)[2])

    def readback(self, release_id: int) -> Dict[str, bytes]:
        self._repository(public=True)
        require(self._tag(public=True) == self.p.source, 'public tag drift')
        release = self.remote.api(self.base + '/releases/tags/' + self.p.tag, public=True)
        ids = self._inspect(release, release_id, complete=True)
        require(release['draft'] is False and release['html_url'] == self.page
                and self.state.receipt(self.run, 'github.publish') == self._publication(release_id, ids),
                'unmanaged or replaced public release')
        files = {}
        for asset in release['assets']:
            name = asset['name']
            url = 'https://github.com/%s/releases/download/%s/%s' % (self.p.repo, self.p.tag, name)
            require(asset['browser_download_url'] == url, 'asset link drift')
            files[name] = self.remote.anonymous(url)
            require(sha256(files[name]).hexdigest() == self.p.assets[name], 'public digest mismatch')
        return files

    def sync_main(self) -> str:
        """Only after fresh installation. Trusted main authority must verify its receipt."""
        p = self.p
        require(p.main != p.sync, 'no main change planned')
        publication = self.state.receipt(self.run, 'github.publish')
        require(publication, 'publication missing')
        self.readback(publication['id'])
        repo = self._repository()
        if self._ref('heads/main') != p.sync:
            # updateRefs has atomic beforeOid semantics. REST force=false alone
            # would still allow an unexpected intermediate commit.
            query = ('mutation($input:UpdateRefsInput!){updateRefs(input:$input){clientMutationId}}')
            rid = self._key('sync')[2]
            variables = dict(repositoryId=repo['node_id'], clientMutationId=rid, refUpdates=[
                dict(name='refs/heads/main', beforeOid=p.main, afterOid=p.sync, force=False)])
            result = self._dispatch('sync', '/graphql', 'POST',
                                    dict(query=query, variables={'input': variables}))
            require(not result.get('errors') and result['data']['updateRefs']['clientMutationId'] == rid,
                    'main update uncertain')
        require(self._ref('heads/main') == p.sync, 'main sync drift')
        self._confirm('sync', dict(sha=p.sync))
        return p.sync

    def verify_docs(self) -> dict:
        p = self.p
        self._repository(public=True)
        require(self._ref('heads/main', public=True) == p.sync, 'stale default branch')
        require({'README.md', 'README_CN.md'} < set(p.docs) and self.page in p.links,
                'documentation inventory incomplete')
        documents = {}
        for path, digest in p.docs.items():
            content = self.remote.anonymous('https://raw.githubusercontent.com/%s/main/%s' % (p.repo, path))
            require(sha256(content).hexdigest() == digest, 'stale documentation')
            documents[path] = content.decode()
        for path in ('README.md', 'README_CN.md'):
            require('](' + self.page + ')' in documents[path], 'missing Preview link')
        for url in p.links:
            require(url.startswith('https://github.com/' + p.repo + '/')
                    and any(url in doc for doc in documents.values())
                    and self.remote.anonymous(url), 'invalid documentation link')
        require(self._ref('heads/main', public=True) == p.sync, 'default branch changed')
        return dict(p.docs)

# This is the only remote mutation exposed to the rehearsal CLI. It cannot
# select a production target, provide a custom payload or update a branch.
def fixture(name, source, actor_id, repo, repo_id):
    require(re.fullmatch(r'rs1-test-[0-9a-f]{20}', name), 'invalid fixture tag')
    files = {'synthetic.txt': ('Runtime sandbox test ' + name + '\n').encode()}
    preview = Preview(repo, repo_id, name, source, source, source,
                      actor_id, 'Runtime sandbox ' + name, 'Temporary synthetic release ' + name,
                      {k:sha256(v).hexdigest() for k,v in files.items()}, {}, ())
    return preview, files


class PrivateRehearsal(Promotion):
    def __init__(self, state, preview, adapter, target):
        exact, self.files = fixture(preview.tag, target['source'], preview.actor_id,
                                    target['repository'], target['repositoryId'])
        require(preview == exact, 'non-fixture preview')
        super().__init__(state, preview.tag, preview, adapter, self._permit)

    def _repository(self, public=False):
        require(not public, 'private rehearsal only')
        repo = super()._repository()
        require(repo['private'] is True and repo['visibility']=='private' and repo['archived'] is False, 'test repository must be private')
        return repo

    def _permit(self, scope, binding):
        if binding['operation']=='publish':
            require(self.remote.api(self.base+'/immutable-releases')['enabled'] is False,
                    'cannot publish immutable test object')
        return (scope == 'release' and binding['runId'] == self.run and
                binding['operation'] in ('tag', 'draft', 'upload:synthetic.txt', 'publish'))

    def _owned(self, rid):
        self._repository()
        require(self._ref('heads/main') == self.p.main and self._tag() == self.p.source, 'ref drift')
        item = self._find()
        ids = self._inspect(item, rid, complete=True)
        require(item['draft'] is False and item['html_url'] == self.page and
                self.state.receipt(self.run, 'github.publish') == self._publication(rid, ids),
                'test release is not owned')
        return ids['synthetic.txt']

    def exercise(self, *, replay=False):
        require(not self.state.has_intent(self.run, 'cleanup.release'), 'cleanup already started')
        rid = self.state.receipt(self.run, 'github.publish')['id'] if replay else self.publish(self.files)
        aid = self._owned(rid)
        data = self.remote.authenticated_asset(self.p.repo, aid)
        require(data == self.files['synthetic.txt'], 'test download mismatch')
        return dict(releaseId=rid, assetId=aid, digest=sha256(data).hexdigest(),
                    mode='private-authenticated', tag=self.p.tag)

    def cleanup(self, result):
        rid = result['releaseId']
        require(self.state.receipt(self.run, 'github.publish')['id'] == rid, 'wrong release')
        self._repository()
        require(self._ref('heads/main') == self.p.main, 'unexpected head')
        for kind, path in [('release', self.base + '/releases/' + str(rid)),
                           ('tag', self.base + '/git/refs/tags/' + self.p.tag)]:
            key = self.run, 'cleanup.' + kind, self.run + '-' + kind, result
            def present():
                if kind == 'release':
                    return self.remote.api(path, optional=True) is not None
                return self._tag() is not None
            if present():
                if kind == 'release':
                    require(self._owned(rid) == result['assetId'], 'asset changed')
                else:
                    self._repository()
                    require(self._ref('heads/main') == self.p.main, 'unexpected head before cleanup')
                    require(self._find() is None and self._tag() == self.p.source and
                            self.state.receipt(self.run, 'github.tag') == dict(sha=self.p.source),
                            'ref no longer owned')
                require(self.state.claim(*key), 'uncertain cleanup, inspect before retry')
                self.remote.api(path, 'DELETE')
            require(not present(), 'test resource remains')
            self.state.reconcile(*key, dict(absent=True))
        self._repository()
        require(self._find() is None and self._tag() is None and
                self._ref('heads/main') == self.p.main and
                self.remote.api(self.base + '/releases/assets/' + str(result['assetId']),
                                optional=True) is None, 'incomplete cleanup')
