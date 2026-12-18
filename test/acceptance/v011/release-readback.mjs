// Supplemental collection only. The Python runner independently downloads and
// verifies the public objects again and owns every DEL-04 acceptance decision.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { lstatSync, mkdirSync, realpathSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, join, resolve, sep } from 'node:path';
import { pathToFileURL } from 'node:url';

const root = resolve(import.meta.dirname, '../../..');
export const sha = bytes => createHash('sha256').update(bytes).digest('hex');
export function privateDirectory(path) {
  assert(isAbsolute(path) && path === realpathSync(path) && path !== root && !path.startsWith(root + sep));
  const stat = lstatSync(path);
  assert(stat.isDirectory() && stat.uid === process.getuid() && (stat.mode & 0o7777) === 0o700);
}

// Reuse the locked suite, ZIP, manifest and tar validators. No checkout or
// package code from the evidence directory is executed. No CI or release API.
export function candidate(evidence, published = false) {
  privateDirectory(evidence);
  const script = `
import json, sys
from pathlib import Path
root = Path.cwd()
sys.path[:0] = [str(root / x) for x in ('tools/release', 'tools/release/controller', 'test/test-common/e2e/runner')]
import acceptance_v011 as suite
import v011 as controller
from common.release_lifecycle import require
from common.store import canonical_sha
from host import private_json
from verification import _git, _verify_archive
evidence = Path(sys.argv[1])
c = private_json(evidence / 'CANDIDATE.json')
require(c['releaseAuthorized'] is False and c['platform'] == 'darwin-arm64'
        and not {'releaseId','assetIds'}.intersection(c)
        and c['targetDigest'] == controller._pin(root / 'governance/target-v011.json')
        and _git(root,'rev-parse','HEAD').decode().strip() == c['sourceCommit']
        and not _git(root,'status','--porcelain','--untracked-files=all'), 'Expected a clean candidate checkout')
source = controller._private(evidence / ('source-ci-%d' % c['runId']), directory=True)
dist = source / 'distribution'
require(controller._private(source / 'source-artifact.zip').stat().st_size <= 256 << 20
        and all(0 < x['bytes'] <= 256 << 20 for x in c['files'].values()), 'Artifact limit')
suite.verify_distribution(c, dist)
_verify_archive(c, source)
controller.verify_packages(c, root, dist)
if sys.argv[2] == 'published':
    p = private_json(evidence / 'PUBLISHED.json')
    suite._published_identity(p)
    require(canonical_sha(p) == canonical_sha(dict(c, releaseId=p['releaseId'], assetIds=p['assetIds'])),
            'Expected the original candidate plus publication IDs')
    c = p
print(json.dumps({k:c[k] for k in (*suite.PINS, 'releaseId', 'assetIds') if k in c}))
`;
  return JSON.parse(execFileSync('python3', ['-I', '-B', '-c', script, evidence, published ? 'published' : 'candidate'], {
    cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 120000, env: { PATH: process.env.PATH },
  }));
}

export async function bytes(response, maximum) {
  if (response.status !== 200 || !response.body) {
    await response.body?.cancel();
    throw Error('Unexpected response');
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of response.body) {
    size += chunk.length;
    assert(size <= maximum);
    chunks.push(chunk);
  }
  return Buffer.concat(chunks, size);
}

const api = 'https://api.github.com/repos/yeliang-wang/evopilot-runtime';
const releases = 'https://github.com/yeliang-wang/evopilot-runtime/releases/';
const download = releases + 'download/v0.11.0/';
const anonymous = { redirect: 'error', credentials: 'omit', referrerPolicy: 'no-referrer' };

async function identity(c, signal) {
  const get = async path => JSON.parse(await bytes(await fetch(api + path, {
    ...anonymous, signal, headers: { accept: 'application/vnd.github+json' },
  }), 16 << 20));
  const repository = await get('');
  assert(repository.id === c.repositoryId && repository.full_name === c.repository && repository.private === false);
  const ref = await get('/git/ref/tags/' + c.tag);
  assert(ref.ref === 'refs/tags/' + c.tag && ref.object.type === 'commit' && ref.object.sha === c.sourceCommit);
  const release = await get('/releases/tags/' + c.tag);
  assert(Number.isSafeInteger(c.releaseId) && release.id === c.releaseId && release.tag_name === c.tag &&
    release.target_commitish === c.sourceCommit && release.html_url === releases + 'tag/' + c.tag &&
    release.draft === false && release.prerelease === true);
  assert.deepEqual(release.assets.map(a => a.name).sort(), Object.keys(c.files).sort());
  for (const asset of release.assets) {
    const pin = c.files[asset.name];
    assert(Number.isSafeInteger(asset.id) && asset.id === c.assetIds[asset.name] && asset.state === 'uploaded' &&
      asset.size === pin.bytes && asset.digest === 'sha256:' + pin.sha256 &&
      asset.browser_download_url === download + asset.name);
  }
  assert((await get('/commits/' + c.sourceCommit)).sha === c.sourceCommit);
}

async function assetBytes(name, pin, signal) {
  let response = await fetch(download + name, { ...anonymous, signal, redirect: 'manual' });
  if ([301, 302, 303, 307, 308].includes(response.status)) {
    await response.body?.cancel();
    const to = new URL(response.headers.get('location'));
    assert(to.protocol === 'https:' && !to.username && !to.password && !to.port &&
      ['release-assets.githubusercontent.com', 'objects.githubusercontent.com'].includes(to.hostname));
    response = await fetch(to, { ...anonymous, signal });
  }
  const data = await bytes(response, pin.bytes);
  assert(data.length === pin.bytes && sha(data) === pin.sha256);
  return data;
}

async function collect(evidence, output) {
  const c = candidate(evidence, true);
  assert(isAbsolute(output) && output === resolve(output) && !output.startsWith(evidence + sep));
  privateDirectory(dirname(output));
  // Reserve a new private directory before network I/O. Never reuse partial
  // outputs. Failed attempts retain their bytes but have no final report.
  mkdirSync(output, { mode: 0o700 });
  const distribution = join(output, 'distribution');
  mkdirSync(distribution, { mode: 0o700 });
  const create = { flag: 'wx', mode: 0o600 };
  const signal = AbortSignal.timeout(240000);
  await identity(c, signal);
  for (const [name, pin] of Object.entries(c.files)) {
    writeFileSync(join(distribution, name), await assetBytes(name, pin, signal), create);
  }
  await identity(c, signal);
  assert.deepEqual(candidate(evidence, true), c);
  const report = {
    schema: 'runtime-v011-public-download/v1', capturedAt: new Date().toISOString(),
    repository: c.repository, sourceCommit: c.sourceCommit, artifactSha256: c.artifactSha256,
    tag: c.tag, releaseId: c.releaseId, assetIds: c.assetIds, files: c.files,
    productAcceptance: 'NOT_EVALUATED', releaseAuthorized: false,
  };
  writeFileSync(join(output, 'public-download.json'), JSON.stringify(report) + '\n', create);
  return report;
}

if (process.argv[1] && pathToFileURL(resolve(process.argv[1])).href === import.meta.url) {
  const args = process.argv.slice(2);
  if (args.length === 1 && args[0] === '--help') {
    console.log(`node test/acceptance/v011/release-readback.mjs EVIDENCE NEW_PRIVATE_OUTPUT
After publication, use the clean candidate checkout and the original CANDIDATE.json,
CI ZIP, distribution and PUBLISHED.json. Use absolute paths and separate private
parents. Retain the report separately. Only the six files in distribution/ belong
in acceptance-v011/post/distribution/. No installation, Expert turn or DEL-04 credit.`);
  } else {
    try {
      assert(args.length === 2);
      console.log(JSON.stringify(await collect(...args)));
    } catch {
      console.error('Blocked public download. Inspect candidate, publication IDs, network and original output. See --help.');
      process.exitCode = 1;
    }
  }
}
