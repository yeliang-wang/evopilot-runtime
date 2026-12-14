"""Runtime-specific observations. No provider writes or publication authority."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from common.sandbox import read_json, require, sha256
from common.store import canonical_sha
from verification import _native, _expert, _verify_review

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
DESIGN = read_json(ROOT / 'governance/acceptance-v010.json')['design']
CATALOG = read_json(BASE / 'cases/product/feedback.json')
ARCHIVE = 'evopilot-runtime-0.10.0-darwin-arm64.tar.gz'


def validate_inputs(c, mode, distribution, designs):
    for key, digest in DESIGN.items():
        path = designs / (key + '-approved.png')
        require(not path.is_symlink() and sha256(path) == 'sha256:' + digest, 'Design drift: ' + key)
    pins = {'node': sha256(Path(shutil.which('node')).resolve())}
    files = list((ROOT / 'dist').rglob('*'))
    require(all(p.resolve() == p for p in files), 'Linked build output')
    actual = {str(p.relative_to(ROOT)): sha256(p)[7:] for p in files if p.is_file()}
    require('dist/server/http.js' in actual, 'Run npm run build before acceptance')
    pins.update(distFiles=len(actual), buildDigest=canonical_sha(actual))
    if mode == 'offline':
        return pins
    for name, pin in c['files'].items():
        path = distribution / name
        require(path.resolve() == path and path.is_file() and path.stat().st_size == pin['bytes']
                and sha256(path) == 'sha256:' + pin['sha256'], 'Distribution drift: ' + name)
    manifest = read_json(distribution / 'distribution-manifest.json')['files']
    expected = {k: v['sha256'] for k, v in manifest.items() if k.startswith('dist/') and v['type'] == 'file'}
    require(expected and expected == actual, 'Build differs from release manifest')
    pins.update(codex=sha256(Path(shutil.which('codex')).resolve()))
    return pins


def review(c):
    # Reconstruct the public technical bindings in their original signing order.
    def select(*keys):
        return {key: c[key] for key in keys}
    value = dict(schema='runtime-v010-publication-review/v1',
                 **select('repository', 'repositoryId', 'tag', 'version'), prerelease=True,
                 sourceCommit=c['sourceCommit'],
                 sourceCi=select('repositoryId', 'runId', 'artifactId', 'artifactSha256', 'sourceCommit', 'conclusion'),
                 **select('targetDigest', 'files'),
                 acceptance=dict(reportSha256='a67ae0235a36d6ad9ffc015db55a2304e92b3eb79a5b53ed8f271cbab1d898a0',
                                 **select('pre', 'post', 'deferred'), design=DESIGN, liveEntry='codex-expert',
                                 entryMode=c['entryMode'], liveE2E=[],
                                 simulatedE2E=['EXPERT-SIMULATED', 'FRESH-SIMULATED']),
                 notesSha256=c['notesSha256'], releaseAuthorized=False, reviewDigest=c['reviewDigest'])
    _verify_review(c, value)
    return value


def node(output, *args, network=False):
    env = {k: os.environ[k] for k in ('PATH', 'LANG', 'USER', 'LOGNAME', 'SHELL') if k in os.environ}
    if network:
        for key in ('NODE_USE_ENV_PROXY', 'HTTPS_PROXY', 'NO_PROXY'):
            if key in os.environ:
                env[key] = os.environ[key]
    if os.uname().sysname == 'Darwin':
        env['PLAYWRIGHT_BROWSERS_PATH'] = os.environ.get(
            'PLAYWRIGHT_BROWSERS_PATH', str(Path.home() / 'Library/Caches/ms-playwright'))
    with tempfile.TemporaryDirectory(prefix='runtime-e2e-') as tmp, (output / 'node.log').open('xb') as log:
        env.update(HOME=tmp, TMPDIR=tmp, NO_COLOR='1')
        subprocess.run(['node', *args], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                       timeout=300, check=True)


def regression(log):
    for key, count in [('tests', 68), ('pass', 68), ('fail', 0), ('skipped', 0), ('todo', 0), ('cancelled', 0)]:
        require(re.findall(r'^ℹ ' + key + r' (\d+)$', log, re.M) == [str(count)], 'Node count mismatch: ' + key)
    for names in CATALOG['nodeTests'].values():
        require(names and all(log.count('✔ ' + n + ' (') == 1 for n in names), 'Missing or ambiguous test')
    return dict(nodeTests=68, assertions=CATALOG['nodeTests'])


def exercise(group, c, distribution, output, github_get):
    if group == 'regression':
        node(output, '--test', '--test-reporter=spec', *CATALOG['nodeFiles'])
        return regression((output / 'node.log').read_text())
    if group == 'dashboard':
        folder = output / 'browser'
        node(output, BASE / 'fixtures/dashboard.mjs', folder)
        results = {}
        for case, name in [('DASH-01', 'DASH-01-OBSERVATIONS.json'), ('DASH-02', 'DASH-02-CURSOR-OBSERVATIONS.json')]:
            data = read_json(folder / name)
            require(data['case'] == case and data['status'] == 'PASS' and data['runtimeVersion'] == c['version']
                    and data['designSha256'] == DESIGN[case] and data['screenshots'], 'Browser proof missing')
            for shot in data['screenshots']:
                require(Path(shot['name']).name == shot['name'] and
                        sha256(folder / shot['name']) == 'sha256:' + shot['sha256'], 'Screenshot drift')
            results[case] = data['screenshots']
        return results
    if group == 'documentation':
        node(output, 'scripts/check-documentation.mjs')
        run = github_get(c, 'actions/runs/%s' % c['runId'])
        require(run['id'] == c['runId'] and run['head_sha'] == c['sourceCommit']
                and run['repository']['id'] == c['repositoryId'] and run['path'] == c['workflow']
                and run['run_attempt'] == c['attempt'] and run['status'] == 'completed'
                and run['conclusion'] == 'success', 'Source CI mismatch')
        return dict(runId=run['id'], sourceCommit=run['head_sha'], conclusion=run['conclusion'])
    require(group in ('expert', 'download'), 'Unknown product check')
    post = group == 'download'
    source = distribution
    if post:
        source = output / 'review.json'
        source.write_text(json.dumps(review(c)))
        source.chmod(0o600)
    folder = output / 'journey'
    node(output, 'tests/acceptance/v010/real-journey.mjs', '--post' if post else '--pre',
         source, folder, shutil.which('codex'), network=post)
    require(not (folder / 'isolated').exists(), 'Isolated profile retained')
    proof = read_json(folder / 'simulated-expert.json')
    expected = dict(caseId='FRESH-SIMULATED' if post else 'EXPERT-SIMULATED', sourceCommit=c['sourceCommit'],
                    archiveSha256=c['files'][ARCHIVE]['sha256'],
                    manifestSha256=c['files']['distribution-manifest.json']['sha256'])
    _native(ROOT, dict(proof=proof, expected=expected))
    observed = _expert(c, proof)
    if post:
        public = read_json(folder / 'public-readback.json')
        require(public['source'] == 'GITHUB_PUBLIC' and public['assets'] == c['files']
                and public['reviewDigest'] == c['reviewDigest'] and public['sourceCommit'] == c['sourceCommit']
                and public['tag'] == c['tag'] and public['repository'] == c['repository'], 'Wrong release')
        observed['releaseId'] = public['releaseId']
    return observed
