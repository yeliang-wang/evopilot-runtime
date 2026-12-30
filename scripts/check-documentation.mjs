import { checkBilingualDocumentation, checkLocalLinks, validateReadmeSourceVersion } from './check-bilingual-documentation.mjs';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import { resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

// The tag is reserved until publication. DEL-02 and DEL-04 verify actual
// availability independently of this offline source check.
function validatePreviewLinks(documents, release) {
  const base = 'https://github.com/yeliang-wang/evopilot-runtime';
  const releases = base + '/releases';
  const guides = ['README.md#install-a-release-tarball', 'README_CN.md#安装发行包'];
  const labels = ['v0.11.0 target after publication', 'v0.11.0 发布后目标'];
  for (const [en, zh] of [['README.md', 'README_CN.md'],
    ['docs/runtime-v011-preview.md', 'docs/zh-CN/runtime-v011-preview.md']]) {
    for (const [language, name] of [en, zh].entries()) {
      const text = documents[name];
      assert(text?.includes('](' + releases + ')'), 'Missing release list: ' + name);
      assert(text.includes('](' + base + '/blob/v0.10.0/' + guides[language] + ')'), 'Missing published installation: ' + name);
      assert(text.includes('[' + labels[language] + '](' + release + ')') && text.split(release).length === 2,
        'Expected exactly one post-publication tag target: ' + name);
      for (const [, url] of text.matchAll(/\]\((https?:\/\/[^)]+\/releases[^)]*)\)/g)) {
        assert(url === releases || url === release, 'Unexpected download or release link: ' + name);
      }
    }
  }
}

// This is source-maintenance tooling, not an acceptance or publication decision.
// Historical changelog sections, frozen specifications and fixtures are excluded.
export function validateDocumentation({ version, owner, documents }) {
  assert(/^\d+\.\d+\.\d+$/.test(version), 'Expected a release documentation version');
  assert(['stack', 'runtime', 'harness', 'ontology'].includes(owner), 'Unknown documentation owner');
  for (const name of ['README.md', 'CHANGELOG.md', 'docs/README.md', 'docs/roadmap.md']) {
    assert(typeof documents[name] === 'string' && documents[name].trim(), 'Missing current document: ' + name);
  }
  const readme = documents['README.md'];
  validateReadmeSourceVersion(readme, version, 'README heading must identify the source Preview');
  const introduction = documents['docs/README.md'].split(/\n\s*\n/).find(p => !p.startsWith('#'));
  assert(introduction?.includes('v' + version + ' Preview'), 'Documentation introduction must identify the current Preview');
  const sections = documents['CHANGELOG.md'].split(/^## /m).slice(1);
  const current = sections.find(s => s.startsWith(version + ' '));
  assert(current && sections[0] === current, 'Current changelog release must be first');
  assert(!/\bcandidate\b|\bunreleased\b/i.test(current.split('\n')[0]), 'Current changelog must not claim an unreleased candidate');
  const repository = 'evopilot' + (owner === 'stack' ? '' : '-' + owner);
  const release = 'https://github.com/yeliang-wang/' + repository + '/releases/tag/v' + version;
  if (owner === 'runtime' && version === '0.11.0') validatePreviewLinks(documents, release);
  else assert(readme.includes(release), 'README must link the owning current release');
  assert(current.includes(release), 'Current changelog must link the owning release');

  const packages = [...readme.matchAll(/evopilot-(?:next-(?:runtime|harness|ontology)-)?(\d+\.\d+\.\d+)(?:-preview)?\.(?:tgz|tar\.gz)/g)];
  assert(packages.length, 'README must name a versioned distribution');
  for (const match of packages) assert.equal(match[1], version, 'Default README package version is stale');
  for (const match of readme.matchAll(/git clone\s+--branch\s+v(\d+\.\d+\.\d+)/g)) {
    assert.equal(match[1], version, 'Default clone branch is stale');
  }
  for (const section of readme.split(/^## /m).slice(1)) {
    if (!/install|quickstart/i.test(section.split('\n')[0])) continue;
    for (const match of section.matchAll(/releases\/tag\/v(\d+\.\d+\.\d+)/g)) {
      // Explicit historical links are allowed only outside current setup steps.
      assert.equal(match[1], version, 'Current installation section links an older release');
    }
  }

  const majorMinor = version.split('.').slice(0, 2).join('.');
  const staleVersion = new RegExp('\\bv(?:' + escape(version) + '|' + escape(majorMinor) + ') (?:Preview )?candidate\\b', 'i');
  const staleStatus = /Candidate (?:validation is ongoing|verification is in progress)|acceptance and daily cutover remain pending|Daily installation and shared maintenance remain deferred/i;
  const staleRoadmap = new RegExp('IMPLEMENTATION_STARTED_ISOLATED v' + escape(version));
  for (const [name, full] of Object.entries(documents)) {
    const text = name === 'CHANGELOG.md' ? current : full;
    assert(!staleVersion.test(text) && !staleStatus.test(text) && !staleRoadmap.test(text), 'Obsolete current-release status in ' + name);
  }
  const required = owner === 'stack' ? ['planning.md', 'readable-assets.md', 'preflight-maintenance.md']
    : ['readable-api.md', ...(owner === 'runtime' ? ['planning-api.md'] : [])];
  for (const name of required) {
    assert(documents['docs/' + name]?.trim(), 'Missing current feature guide: ' + name);
    assert(documents['docs/README.md'].includes('](' + name + ')'), 'Current guide missing from index: ' + name);
  }
  return { owner, version, checkedDocuments: Object.keys(documents).length, authority: false };
}

export async function checkDocumentation(root = fileURLToPath(new URL('../', import.meta.url))) {
  await checkBilingualDocumentation(root);
  const pkg = JSON.parse(await readFile(resolve(root, 'package.json'), 'utf8'));
  const owner = pkg.name.replace('@evopilot-next/', '');
  const names = ['README.md', 'CHANGELOG.md', ...(await readdir(resolve(root, 'docs')))
    .filter(name => name.endsWith('.md') && !name.startsWith('legacy-')).map(name => 'docs/' + name)];
  const preview = owner === 'runtime' && pkg.version === '0.11.0';
  if (preview) names.push('README_CN.md', 'docs/zh-CN/runtime-v011-preview.md');
  const documents = Object.fromEntries(await Promise.all(names.map(async name => [name, await readFile(resolve(root, name), 'utf8')])));
  if (preview) {
    const {limitedPreview} = JSON.parse(await readFile(resolve(root, 'governance/roadmap-v011.json'), 'utf8'));
    for (const name of ['README.md', 'README_CN.md', 'CHANGELOG.md', 'docs/roadmap.md',
      'docs/architecture/runtime-release-sandbox.md', 'docs/zh-CN/runtime-release-sandbox.md',
      'docs/runtime-v011-migration.md', 'docs/zh-CN/runtime-v011-migration.md',
      'docs/runtime-v011-preview.md', 'docs/zh-CN/runtime-v011-preview.md',
      'docs/architecture/runtime-v011-automated-card.md', 'docs/architecture/runtime-v011-limited-preview.md',
      'test/e2e-v0/README.md', 'test/e2e-v0/README-v011.md']) {
      const body = documents[name] ?? await readFile(resolve(root, name), 'utf8');
      const required = ['LIMITED-PREVIEW-01', '102', '113', 'DEL-04', 'AUTOMATED-CARD-01',
        'UI-01', 'UI-02', 'UI-09', 'UI-10', 'UI-11', 'Chromium', 'HTTP MCP', 'Codex Desktop'];
      if (name.endsWith('/runtime-v011-preview.md'))
        required.push(...limitedPreview.deferred, ...limitedPreview.deferredSubscenarios);
      for (const term of required) assert(body.includes(term), 'Missing ' + term + ' in ' + name);
    }
    for (const name of ['docs/runtime-v011-preview.md', 'docs/runtime-v011-migration.md', 'docs/architecture/runtime-release-sandbox.md']) {
      checkLocalLinks(root, name, documents[name] ?? await readFile(resolve(root, name), 'utf8'));
    }
  }
  return validateDocumentation({ version: pkg.version, owner, documents });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try { console.log(JSON.stringify(await checkDocumentation())); }
  catch (error) { console.error(error.message); process.exitCode = 1; }
}
