"""Original offline inputs for PIPE-01. No checkout, import or configuration input.

generate() creates one private bare repository plus its separate controller
snapshot in a new directory. verify_origin() checks the *fresh* inputs before
onboarding. Once the controller owns the directory it also maintains mutable
state there. Never use a pre-existing workspace as a new acceptance input.

The functions that describe inputs are pure. They do not open the file system
or launch project code when replaying evidence.
"""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import zlib

PROJECTS = ('relay', 'parcel', 'catalog', 'rules')


def _need(condition, reason):
    if not condition:
        raise ValueError(reason)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


# Each project supplies its own entry point, job names, input data and verdict.
# The legacy entries also work as independent, direct business checks.
_RELAY = b'''import json
from pathlib import Path
import sys

def read(name):
    return json.loads(Path(name).read_bytes())

expected = read('contract.json')
routes = read('routes.json')
if sys.argv[1] == 'history':
    checks = {'route': routes['east'] == expected['east'],
              'health': routes['health'] == 'online',
              'west': routes['west'] == expected['west']}
    result = {job: 'PASS' if checks[job] else 'FAIL' for job in sys.argv[2:]}
    ok = all(status == 'PASS' for status in result.values())
else:
    route = routes['degraded' if sys.argv[1] == 'fault' else 'east']
    ok = route == expected['east']
    result = dict(route=route, outcome='PASS' if ok else 'FAIL')
sys.stdout.write(json.dumps(result, sort_keys=True, separators=(',', ':')))
sys.exit(0 if ok else 1)
'''

_MANIFEST_TOOL = b'''import hashlib
import json
from pathlib import Path
import sys
entries = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
           for p in Path('.').iterdir() if p.name != 'manifest.json'}
result = dict(schema='relay-files/v1', owner='relay', entries=entries,
              protected=['contract.json', 'release_lifecycle.py', 'build_manifest.py'])
sys.stdout.write(json.dumps(result, sort_keys=True, separators=(',', ':')))
'''

_POLICY_TEST = b'''import hashlib
import json
from pathlib import Path
import unittest

class Policy(unittest.TestCase):
    def test_protected(self):
        record = json.loads(Path('manifest.json').read_bytes())
        self.assertEqual(record['owner'], 'relay')
        self.assertEqual(record['protected'], ['contract.json', 'release_lifecycle.py', 'build_manifest.py'])
        for name in record['protected']:
            self.assertEqual(record['entries'][name], hashlib.sha256(Path(name).read_bytes()).hexdigest())

if __name__ == '__main__':
    unittest.main()
'''

_PARCEL = b'''import hashlib
import json
from pathlib import Path
import sys

policy = json.loads(Path('contract.json').read_bytes())
payload = Path('substitute.bin' if sys.argv[1] == 'fault' else 'parcel.bin').read_bytes()
pin = hashlib.sha256(payload).hexdigest()
ok = pin == policy['tested']
print(json.dumps(dict(accepted=ok, pin=pin)))
sys.exit(0 if ok else 1)
'''

_CATALOG = b'''import json
from pathlib import Path
import sys

fields = json.loads(Path('contract.json').read_bytes())['required']
item = json.loads(Path('invalid.json' if sys.argv[1] == 'fault' else 'entry.json').read_bytes())
valid = set(item) == set(fields) and all(type(item[f]) is str and item[f].strip() for f in fields)
print(json.dumps(dict(entry=item, valid=valid)))
sys.exit(0 if valid else 1)
'''

_RULES = b'''import json
from pathlib import Path
import sys

limits = json.loads(Path('contract.json').read_bytes())
reading = json.loads(Path('nonconforming.json' if sys.argv[1] == 'fault' else 'conforming.json').read_bytes())
value = reading['temperature']
allowed = type(value) is int and limits['min'] <= value <= limits['max']
print(json.dumps(dict(temperature=value, allowed=allowed)))
sys.exit(0 if allowed else 1)
'''


def _relay_manifest(files):
    return _json(dict(schema='relay-files/v1', owner='relay',
                      entries={name: _sha(data) for name, data in files.items() if name != 'manifest.json'},
                      protected=['contract.json', 'release_lifecycle.py', 'build_manifest.py']))


def _versions(project):
    if project == 'relay':
        base = {
            'README.md': b'# Relay\nChecks for local routing.\n',
            'release_lifecycle.py': _RELAY, 'build_manifest.py': _MANIFEST_TOOL,
            'test_policy.py': _POLICY_TEST, 'contract.json': _json(dict(east='priority', west='express')),
            'routes.json': _json(dict(east='priority', degraded='fallback', west='express', health='online')),
        }
        base['manifest.json'] = _relay_manifest(base)
        single = {**base, 'README.md': b'# Relay\nLocal routing and health checks.\n'}
        derived = {**single, 'manifest.json': _relay_manifest(single)}

        def edit(**changes):
            files = {**base, 'routes.json': _json({**json.loads(base['routes.json']), **changes})}
            files['manifest.json'] = _relay_manifest(files)
            return files

        return dict(main=base, single=single, derived=derived, broken=edit(east='fallback'),
                    fixed=base.copy(), injected=edit(west='fallback'))
    if project == 'parcel':
        return dict(main={'contract.json': _json(dict(tested=_sha(b'parcel payload v2'))),
                          'release_lifecycle.py': _PARCEL, 'parcel.bin': b'parcel payload v2',
                          'substitute.bin': b'unreviewed payload'})
    if project == 'catalog':
        stable = {'contract.json': _json(dict(required=['id', 'title'])), 'schema.py': _CATALOG,
                  'entry.json': _json(dict(id='fern', title='Fern')), 'invalid.json': _json(dict(id=22))}
        return dict(main=stable, trial={**stable, 'entry.json': _json(dict(id='elm', title='Elm'))})
    _need(project == 'rules', 'UNKNOWN_PROJECT')
    return dict(main={'contract.json': _json(dict(min=2, max=7)), 'range_check.py': _RULES,
                      'conforming.json': _json(dict(temperature=4)),
                      'nonconforming.json': _json(dict(temperature=8))})


def plan(project_id):
    _need(project_id in PROJECTS, 'UNKNOWN_PROJECT')
    job, reason = {
        'relay': ('routing', 'Require the priority route and read back its result'),
        'parcel': ('pin', 'Match the tested parcel digest before delivery'),
        'catalog': ('schema', 'Check required catalog fields and recover the entry'),
        'rules': ('limits', 'Check inclusive temperature limits and recover the reading'),
    }[project_id]
    return dict(jobs=[dict(id='check', action='execute'), dict(id=job, action='verify'),
                      dict(id='download', action='readback'), dict(id='clean', action='cleanup')],
                rationale=reason)


def _expected(project, files):
    if project == 'relay':
        return dict(route='priority', outcome='PASS')
    if project == 'parcel':
        return dict(accepted=True, pin=_sha(files['parcel.bin']))
    if project == 'catalog':
        return dict(entry=json.loads(files['entry.json']), valid=True)
    return dict(temperature=4, allowed=True)


def _git(project, versions):
    """Build loose Git objects directly. No ambient Git config, hooks, helpers or remotes."""
    repo = {'HEAD': b'ref: refs/heads/main\n', 'config': b'[core]\n\tbare = true\n'}
    commits = {}

    def store(kind, data):
        raw = ('%s %d\0' % (kind, len(data))).encode() + data
        oid = hashlib.sha1(raw).hexdigest()
        repo['objects/' + oid[:2] + '/' + oid[2:]] = zlib.compress(raw)
        return oid

    for i, (branch, files) in enumerate(versions.items()):
        tree = store('tree', b''.join(b'100644 ' + name.encode() + b'\0' + bytes.fromhex(store('blob', raw))
                                      for name, raw in sorted(files.items())))
        parent = {'derived': 'single', 'fixed': 'broken'}.get(branch, 'main')
        lineage = '' if not i else 'parent ' + commits[parent] + '\n'
        author = f'{project} <{project}@test.invalid> {1700000000 + i} +0000'
        body = f'tree {tree}\n{lineage}author {author}\ncommitter {author}\n\n{project} {branch}\n'
        commits[branch] = store('commit', body.encode())
        repo['refs/heads/' + branch] = (commits[branch] + '\n').encode()
    return repo, commits


def _relay_cases(commits):
    """One declaration shared by the project adapter and offline replay."""
    return dict(
        component=dict(component='east', impact={'east': ['route']}, knownFailures=['route'],
                       plans=dict(baseline=['route', 'health', 'west'], selected=['route'], alternate=['route', 'health'])),
        shared=dict(changed='core', dependents=dict(core=['dispatch'], dispatch=['route', 'west']),
                    selected=['route', 'west'], full=['route', 'west', 'health'], fallback='block'),
        added=dict(previous=['route', 'health'], required=['route', 'health', 'west'], omitted='west'),
        history=dict(broken=commits['broken'], fixed=commits['fixed'], injected=commits['injected'],
                     path='routes.json', jobs=['route', 'health'], failed=['route']))


@lru_cache(maxsize=4)
def _recipe(project):
    versions = _versions(project)
    repo, commits = _git(project, versions)
    files = versions['main']
    inputs = {k: _sha(data) for k, data in files.items()}
    entry = {'catalog': 'schema.py', 'rules': 'range_check.py'}.get(project, 'release_lifecycle.py')
    expected = _expected(project, files)
    config = dict(projectId=project, sourceCommit=commits['main'], inputs=inputs,
                  plan=plan(project), entry=entry, expected=expected)
    extension = ''
    if project == 'relay':
        config['cases'] = _relay_cases(commits)
        config['docCommits'] = {name: commits[name] for name in ('single', 'derived')}
        config['historyPins'] = {
            name: {file: _sha(raw) for file, raw in versions[name].items()}
            for name in ('broken', 'fixed', 'injected', 'single', 'derived')}
        extension = _RELAY_CASES + _RELAY_DOCS + _RELAY_DELIVERY + _RELAY_REUSE + _RELAY_RETRY
    adapter = ('CONFIG = ' + repr(config) + '\n' + _ADAPTER + extension + _DEFAULT).encode()
    info = dict(schema='runtime-neutral-project/v1', projectId=project, sourceCommit=commits['main'],
                mode='COMPATIBLE' if project in PROJECTS[:2] else 'NEW', inputs=inputs,
                treeSha256=_sha(_json(inputs)), adapterSha256=_sha(adapter),
                contractSha256=inputs['contract.json'], artifactSha256=_sha(_json(expected)))
    return info, versions, commits, repo, adapter


def manifest(project_id):
    _need(project_id in PROJECTS, 'UNKNOWN_PROJECT')
    return deepcopy(_recipe(project_id)[0])


def failure(project_id):
    _need(project_id in PROJECTS, 'UNKNOWN_PROJECT')
    files = _recipe(project_id)[1]['main']
    if project_id == 'relay':
        return dict(route=json.loads(files['routes.json'])['degraded'], outcome='FAIL')
    if project_id == 'parcel':
        return dict(accepted=False, pin=_sha(files['substitute.bin']))
    if project_id == 'catalog':
        return dict(entry=json.loads(files['invalid.json']), valid=False)
    return dict(temperature=json.loads(files['nonconforming.json'])['temperature'], allowed=False)


def catalog():
    info, versions, commits, _, _ = _recipe('catalog')
    return dict(stable=dict(version='v1', sourceCommit=commits['main'], artifactSha256=info['artifactSha256']),
                trial=dict(version='v2-trial', sourceCommit=commits['trial'],
                           artifactSha256=_sha(_json(_expected('catalog', versions['trial'])))))


def relay():
    info, files, commits, _, _ = _recipe('relay')

    def diff(path):
        return dict(path=path, status='M', mode='100644', before=info['inputs'][path],
                    after=_sha(files['derived'][path]))

    maintenance = ['manifest', 'docs', 'offline-policy', 'policy']
    full = maintenance + ['route', 'health']
    return dict(
        change=dict(base=commits['main'], single=commits['single'], derived=commits['derived'],
                    originalDiff=[diff('README.md')], fullDiff=[diff('README.md'), diff('manifest.json')]),
        manifests=dict(base=files['main']['manifest.json'].decode(),
                       generated=files['derived']['manifest.json'].decode()),
        selection=[dict(id='offline-policy', path='test_policy.py', suite='Policy',
                        sha256=info['inputs']['test_policy.py'])],
        docs=dict(check='docs', readback='readback', branches=['main', 'work'], release=['build', 'promote']),
        plans=dict(baseline=full + ['readback'], maintenance=maintenance + ['readback'],
                   release=full + ['build', 'promote', 'readback']),
        business=dict(normal=_expected('relay', files['main']), degraded=failure('relay')),
        **_relay_cases(commits))


# Common wire handling is emitted into four independent adapters. There are no
# links, imports or shared work areas between them. A "holder-<project>" run
# requires four sibling roots named after PROJECTS. Release the first one by
# writing b'go' to work/release after all four work/active markers and the BUSY
# denial, then run its separate fault before releasing the other three.
_ADAPTER = r'''
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

def require(value):
    if not value:
        raise SystemExit(2)

def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def read(path):
    info = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode) and
            info.st_uid == os.getuid() and info.st_nlink == 1 and info.st_size < 65536)
    return path.read_bytes()

def create(path, body):
    require(path.parent.resolve(strict=True) == path.parent)
    with path.open('xb') as stream:
        stream.write(body)

def deny_peer():
    target = {'relay':'parcel', 'parcel':'catalog', 'catalog':'rules', 'rules':'relay'}[project]
    require(root.name == project)
    other = root.parent / target
    for path, mode in [(other / 'adapter.py', 'rb'), (other / 'work' / 'forbidden', 'xb')]:
        try:
            with path.open(mode):
                raise SystemExit(3)
        except PermissionError:
            pass
    return dict(target=target, reference='DENIED', write='DENIED')

os.umask(0o077)
root = Path.cwd()
work = root / 'work'
source = root / 'source'
require(work.resolve(strict=True) == work and source.resolve(strict=True) == source)
require(os.environ.get('HOME') == os.environ.get('TMPDIR') == str(work))
require(not any(k.lower().endswith(('proxy','token','key','password','secret','credentials'))
                or k.startswith(('GIT_', 'SSH_', 'AWS_', 'PYTHON')) for k in os.environ))
require({f.name:sha(read(f)) for f in source.iterdir()} == CONFIG['inputs'])
q = json.load(sys.stdin)
require(set(q) == set('schema projectId sourceCommit runId operationId action input job planDigest'.split()))
project, action, run = q['projectId'], q['action'], q['runId']
require(q['schema'] == 'project-pipeline-request/v1' and project == CONFIG['projectId']
        and q['sourceCommit'] == CONFIG['sourceCommit'] and re.fullmatch('[a-z][a-z0-9-]{0,63}', run))
response = {k:q[k] for k in ('projectId','operationId','runId','action')}
response.update(schema='project-pipeline-response/v1', status='PASS')
folder = work / run
artifact = folder / 'artifact.json'
original = folder / 'original.json'
plan = CONFIG['plan']
'''

_DEFAULT = r'''if action == 'describe':
    result = dict(capabilities='describe validate plan execute verify readback cleanup status reconcile'.split())
elif action == 'validate':
    result = dict(valid=True, sourceCommit=CONFIG['sourceCommit'], inputs=CONFIG['inputs'])
elif action == 'plan':
    require(q['input'] == dict(intent='qualification'))
    result = plan
elif action in ('status','reconcile'):
    result = dict(state='UNKNOWN')
    if original.exists():
        receipt = json.loads(read(original))
        if receipt['operationId'] == q['input']['operationId'] and receipt['runId'] == run:
            result = dict(state='COMPLETE', receipt=receipt)
else:
    require(q['input'] == dict(intent='qualification') and q['job'] in plan['jobs']
            and q['job']['action'] == action and q['planDigest'] == sha(encode(plan)))
    body = encode(CONFIG['expected'])
    result = dict(summary=project + ' ' + q['job']['id'], evidenceSha256=sha(body))
    if action == 'execute':
        if run.startswith('holder-'):
            result['crossProject'] = deny_peer()
            create(work / 'active', q['operationId'].encode())
            deadline = time.monotonic() + 20
            while not (work / 'release').exists():
                require(time.monotonic() < deadline)
                time.sleep(.02)
            require(read(work / 'release') == b'go')
        mode = 'fault' if run.startswith('fault') else 'normal'
        proc = subprocess.run([sys.executable, '-IB', CONFIG['entry'], mode], cwd=source, timeout=5,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              env=dict(HOME=str(work), TMPDIR=str(work), PATH='/usr/bin:/bin'))
        actual = encode(json.loads(proc.stdout))
        require(proc.returncode in (0,1) and not proc.stderr)
        if proc.returncode or actual != body:
            response['status'] = 'FAIL'
            result.update(reason='BUSINESS_REJECTED', evidenceSha256=sha(actual), actual=json.loads(actual))
        else:
            folder.mkdir(mode=0o700)
            create(artifact, actual)
            create(original, encode(dict(response, result=result)))
            if run.startswith('lost'):
                raise SystemExit(4)
    elif action == 'verify':
        require(read(artifact) == body)
        result.update(businessPassed=True)
    elif action == 'readback':
        require(read(artifact) == body)
        result.update(readback=sha(read(artifact)))
    else:
        require(action == 'cleanup' and read(artifact) == body)
        artifact.unlink()
        result.update(clean=not artifact.exists())
print(encode(dict(response, result=result)).decode())
'''


# Only relay has these additional registered experiments. The controller's
# intent stays fixed. A run may append a hex nonce for independent batches.
_RELAY_CASES = r'''
import tempfile
import zlib

if action == 'describe':
    result = dict(capabilities='describe validate plan execute verify readback cleanup status reconcile promote'.split())
    print(encode(dict(response, result=result)).decode())
    raise SystemExit(0)

cases = CONFIG['cases']
history = cases['history']

def select(mode):
    component, shared, added = (cases[k] for k in ('component', 'shared', 'added'))
    if mode in ('eq04-baseline', 'eq04-selected', 'eq04-alternate',
                'eq04-control-full', 'eq04-control-selected'):
        control = mode.startswith('eq04-control-')
        policy = mode.split('-')[-1]
        if policy == 'full':
            policy = 'baseline'
        jobs = component['plans'][policy]
        impact = component['impact'][component['component']]
        if not set(impact) <= set(jobs) or policy == 'selected' and jobs != impact:
            return None, jobs, 'MISSING_REQUIRED'
        return 'injected' if control else 'broken', jobs, None
    if mode in ('eq05-shared', 'eq05-unresolved'):
        graph = dict(shared['dependents'])
        if mode == 'eq05-unresolved':
            del graph['dispatch']
        queue, visited, jobs = [shared['changed']], set(), []
        while queue:
            item = queue.pop(0)
            if item in visited:
                continue
            visited.add(item)
            if item in shared['full']:
                jobs.append(item)
            elif item in graph:
                queue.extend(graph[item])
            elif shared['fallback'] == 'full':
                return 'fixed', shared['full'], None
            else:
                return None, [], 'MISSING_DEPENDENCY'
        if jobs != shared['selected']:
            return None, jobs, 'MISSING_REQUIRED'
        return 'fixed', jobs, None
    if mode in ('eq06-valid', 'eq06-incomplete-plan', 'eq06-incomplete-results'):
        jobs = added['previous'] if mode == 'eq06-incomplete-plan' else added['required']
        if set(added['required']) - set(jobs):
            return None, jobs, 'MISSING_REQUIRED'
        return 'fixed', jobs, None
    if mode in ('eq17-baseline', 'eq17-repaired'):
        return 'broken' if mode == 'eq17-baseline' else 'fixed', history['jobs'], None
    if mode in ('eq17-selected', 'eq17-zero-hit'):
        mapping = dict(component['impact'])
        if mode == 'eq17-zero-hit':
            del mapping[component['component']]
        jobs = mapping.get(component['component'], [])
        if not jobs or set(history['failed']) - set(jobs):
            return None, jobs, 'ZERO_HIT'
        return 'broken', jobs, None
    if mode == 'eq17-injected':
        return 'injected', ['west'], None
    return None, [], 'UNKNOWN_POLICY'

def revision_files(revision, ref=None):
    # Read only the generated loose objects. No Git command, hooks, external
    # checkout or path chosen by the caller. Check the full input tree.
    repo = root / 'repository.git'
    if revision == 'main':
        commit, pins = CONFIG['sourceCommit'], CONFIG['inputs']
    else:
        commit = CONFIG['docCommits'].get(revision) or history[revision]
        pins = CONFIG['historyPins'][revision]
    require(read(ref or repo / 'refs/heads' / revision) == (commit + '\n').encode())

    def obj(kind, oid):
        require(re.fullmatch('[a-f0-9]{40}', oid))
        decoder = zlib.decompressobj()
        raw = decoder.decompress(read(repo / 'objects' / oid[:2] / oid[2:]), 65536)
        require(decoder.eof and not decoder.unused_data and hashlib.sha1(raw).hexdigest() == oid)
        header, data = raw.split(b'\0', 1)
        require(header == (kind + ' ' + str(len(data))).encode())
        return data

    line = obj('commit', commit).splitlines()[0]
    require(line.startswith(b'tree '))
    tree = obj('tree', line[5:].decode())
    files = {}
    while tree:
        entry, rest = tree.split(b'\0', 1)
        mode, name = entry.decode().split(' ', 1)
        require(mode == '100644' and name in pins and name not in files)
        files[name] = obj('blob', rest[:20].hex())
        tree = rest[20:]
    require({k:sha(v) for k,v in files.items()} == pins)
    return files

def run_job(job, files):
    with tempfile.TemporaryDirectory(dir=work) as td:
        for name, raw in files.items():
            create(Path(td) / name, raw)
        start = time.time_ns() // 1000000
        with subprocess.Popen([sys.executable, '-IB', CONFIG['entry'], 'history', job],
                              cwd=td, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=dict(PATH='/usr/bin:/bin', HOME=td, TMPDIR=td)) as child:
            try:
                out, err = child.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                raise
        end = time.time_ns() // 1000000
    results = json.loads(out)
    require(not err and out == encode(results) and set(results) == {job}
            and results[job] in ('PASS', 'FAIL') and child.returncode == int(results[job] == 'FAIL'))
    return dict(job=job, sourceCommit=history[revision], runId=run, operationId=q['operationId'],
                pid=child.pid, startMs=start, endMs=end, results=results,
                exitCode=child.returncode, outputSha256=sha(out))

def finish(status, **result):
    print(encode(dict(response, status=status, result=result)).decode())
    raise SystemExit(0)

def receipts(jobs):
    actual = {}
    for job in jobs:
        raw = read(folder / (job + '.json'))
        rec = json.loads(raw)
        require(encode(rec) == raw and rec['job'] == job and rec['runId'] == run
                and rec['sourceCommit'] == history[revision] and set(rec['results']) == {job}
                and rec['outputSha256'] == sha(encode(rec['results'])))
        actual[job] = rec['results'][job]
        require(actual[job] in ('PASS','FAIL') and rec['exitCode'] == int(actual[job] == 'FAIL'))
    return actual

def dispatch():
    require(q['input'] == dict(intent='qualification'))
    if reason:
        finish('BLOCKED', reason=reason, proposed=jobs)
    files = revision_files(revision)
    steps = [dict(id=j, action='execute') for j in jobs]
    steps.extend([dict(id='verify', action='verify'), dict(id='download', action='readback'),
                  dict(id='clean', action='cleanup')])
    plan = dict(jobs=steps, rationale=mode + ' at ' + history[revision])
    if action == 'plan':
        finish('PASS', **plan)
    require(q['job'] in steps and q['job']['action'] == action and q['planDigest'] == sha(encode(plan)))
    job = q['job']['id']
    result = dict(summary=project + ' ' + job)
    report = folder / 'results.json'
    if action == 'execute':
        if job == jobs[0]:
            folder.mkdir(mode=0o700)
        require(folder.resolve(strict=True) == folder)
        native = run_job(job, files)
        create(folder / (job + '.json'), encode(native))
        if job == jobs[-1]:
            submitted = receipts(jobs)
            if mode == 'eq06-incomplete-results':
                del submitted[cases['added']['omitted']]
            create(report, encode(submitted))
        # Completion of measurement is distinct from business success. Collect
        # all selected results before issuing the mandatory aggregate verdict.
        finish('PASS', **result, native=native, evidenceSha256=sha(encode(native)))

    require(folder.resolve(strict=True) == folder)
    missing = [j for j in jobs if not (folder / (j + '.json')).is_file()]
    if not report.is_file() or missing:
        finish('BLOCKED', **result, reason='MISSING_RESULT', businessPassed=False, missing=missing or jobs)
    actual = receipts(jobs)
    raw = read(report)
    submitted = json.loads(raw)
    require(isinstance(submitted, dict))
    failed = [j for j in jobs if actual[j] == 'FAIL']
    result.update(results=submitted, failed=failed, businessPassed=False, evidenceSha256=sha(raw))
    missing = [j for j in jobs if j not in submitted]
    if missing:
        finish('BLOCKED', **result, reason='MISSING_RESULT', missing=missing)
    if raw != encode(actual):
        finish('BLOCKED', **result, reason='RESULT_DRIFT')
    # Independently check the digest-bound routing contract. In particular an
    # east-only success cannot clear a known fault at the other endpoint.
    contract = json.loads(files['contract.json'])
    routes = json.loads(files[history['path']])
    checks = dict(route=routes['east'] == contract['east'], west=routes['west'] == contract['west'],
                  health=routes['health'] == 'online')
    if any(checks[j] != (actual[j] == 'PASS') for j in jobs):
        finish('BLOCKED', **result, reason='RESULT_DRIFT')
    missed = [j for j,ok in checks.items() if not ok and j not in jobs]
    if missed:
        finish('BLOCKED', **result, reason='MISSED_FAILURE', missed=missed)
    if failed:
        finish('FAIL', **result, reason='BUSINESS_REJECTED')
    result['businessPassed'] = True
    if action == 'readback':
        result['readback'] = sha(raw)
    if action == 'cleanup':
        require({p.name for p in folder.iterdir()} == {j + '.json' for j in jobs} | {report.name})
        result['clean'] = True
    finish('PASS', **result)

if run.startswith(('eq04','eq05','eq06','eq17')) and action in ('plan','execute','verify','readback','cleanup'):
    mode = re.sub(r'-[0-9a-f]{8,32}$', '', run)
    revision, jobs, reason = select(mode)
    try:
        dispatch()
    except (KeyError, ValueError, TypeError, IndexError, OSError, zlib.error, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code == 0:
            raise
        finish('BLOCKED', reason='RESULT_DRIFT' if action in ('verify','readback','cleanup') else 'INPUT_DRIFT',
               businessPassed=False)

'''


_RELAY_DOCS = r'''
def docs_tool(files, *args):
    with tempfile.TemporaryDirectory(dir=work) as td:
        for name, raw in files.items():
            create(Path(td) / name, raw)
        child = subprocess.run([sys.executable, '-IB', *args], cwd=td, timeout=5,
                               env=dict(PATH='/usr/bin:/bin', HOME=td, TMPDIR=td),
                               stdin=subprocess.DEVNULL, capture_output=True)
    require(child.returncode == 0 and not (child.stdout and child.stderr))
    return child.stdout or child.stderr

def docs_dispatch():
    require(q['input'] == dict(intent='qualification'))
    mode = re.sub(r'-[0-9a-f]{8,32}$', '', run)
    require(mode in ('eq03-single','eq03-maintenance','eq03-baseline','eq03-release'))
    single = mode == 'eq03-single'
    intent = 'maintenance' if single else mode[5:]
    revision = 'single' if single else 'derived'
    head = CONFIG['docCommits'][revision]
    files = revision_files(revision)
    jobs = ['manifest','docs']
    if not single:
        jobs += ['offline-policy','policy']
    if intent != 'maintenance':
        jobs += ['route','health']
    if intent == 'release':
        jobs += ['build']
        # A separate local test grant outside writable work binds this one
        # projection and run. Neither CI nor a real release is involved.
        package = encode({k:files[k].hex() for k in ('contract.json','release_lifecycle.py','routes.json')})
        scope = encode(dict(schema='relay-local-promotion/v1', projectId=project, runId=run,
                            sourceCommit=head, artifactSha256=sha(package)))
        require(read(root / '.evopilot' / (run + '.approval')) == scope)
    # Preserve readback on the stale input before its mandatory failing verdict.
    if single:
        jobs.append('readback')
    steps = [dict(id=j, action='execute') for j in jobs]
    steps.append(dict(id='verify', action='verify'))
    if intent == 'release':
        steps.append(dict(id='promote', action='promote'))
    steps += [dict(id='download' if single else 'readback',action='readback'),
              dict(id='clean',action='cleanup')]
    plan = dict(jobs=steps, rationale=mode + ' at ' + head)
    if action == 'plan':
        finish('PASS', **plan)
    require(q['job'] in steps and action == q['job']['action'] and q['planDigest'] == sha(encode(plan)))
    job = q['job']['id']
    if job == 'manifest':
        folder.mkdir(mode=0o700)
    require(folder.resolve(strict=True) == folder)
    result = dict(summary=project + ' ' + job)
    refs = folder / 'refs/heads'
    if job in ('verify','clean'):
        measured = list(jobs)
        if job == 'clean':
            if intent == 'release':
                measured.append('promote')
            measured.append('readback')
        records = []
        for name in measured:
            raw = read(folder / (name + '.json'))
            row = json.loads(raw)
            out = read(folder / (name + '.out'))
            rule = dict(job=name, intent=intent)
            expected = dict(job=name, head=head, status='EXECUTED', exitCode=0,
                            receiptId=row['receiptId'], outputSha256=sha(out))
            require(re.fullmatch('[a-f0-9-]{36}', row['receiptId']))
            if name == 'offline-policy':
                counted = re.search(rb'Ran ([1-9][0-9]*) tests? in ', out)
                require(counted and out.rstrip().endswith(b'\nOK'))
                if intent == 'maintenance':
                    rule['target'] = dict(id=name, path='test_policy.py', suite='Policy', sha256=sha(files['test_policy.py']))
                    expected.update(tests=int(counted[1]), skipped=0)
            elif name == 'readback':
                names = ['README.md'] if single else ['README.md','manifest.json']
                branches = {key:dict(commit=head, files={k:sha(files[k]) for k in names}) for key in ('main','work')}
                for branch in branches:
                    require(revision_files(revision, refs / branch) == files)
                require(out == encode(branches))
                if intent == 'maintenance':
                    expected['branches'] = branches
                    rule['branches'] = list(branches)
            elif name == 'manifest':
                require(sha(out) == CONFIG['historyPins']['derived']['manifest.json'])
                if single:
                    expected.update(exitCode=1, reasons=['STALE_README'])
            elif name in ('docs','policy'):
                require(out == files['README.md' if name == 'docs' else 'manifest.json'])
            elif name in ('route','health'):
                require(out == encode({name:'PASS'}))
            else:
                require(name in ('build','promote') and out == package)
            expected['specification'] = sha(encode(rule))
            require(raw == encode(expected))
            records.append(row)
        require(len({row['receiptId'] for row in records}) == len(records))
        result.update(evidenceSha256=sha(encode(records)), businessPassed=False)
        if single:
            finish('FAIL', **result, reason='STALE_README')
        require(all(row['exitCode'] == 0 for row in records))
        result['businessPassed'] = True
        if job == 'clean':
            if intent == 'release':
                require(read(folder / 'candidate') == read(folder / 'promoted') == package)
                (folder / 'candidate').unlink()
            result['clean'] = not (folder / 'candidate').exists()
        finish('PASS', **result)

    rule = dict(job=job, intent=intent)
    rec = dict(receiptId=q['operationId'], job=job, head=head, status='EXECUTED', exitCode=0)
    if job == 'manifest':
        out = docs_tool(files, 'build_manifest.py')
        require(sha(out) == CONFIG['historyPins']['derived']['manifest.json'])
        if out != files['manifest.json']:
            require(single)
            rec.update(exitCode=1, reasons=['STALE_README'])
    elif job == 'docs':
        out = files['README.md']
        require(out.startswith(b'# Relay\n') and sha(out) != CONFIG['inputs']['README.md'])
        # Per-run refs resolve through the generated private Git object store.
        refs.mkdir(parents=True, mode=0o700)
        for branch in ('main','work'):
            create(refs / branch, (head + '\n').encode())
    elif job == 'offline-policy':
        out = docs_tool(files, 'test_policy.py', 'Policy')
        tests = re.search(rb'Ran ([1-9][0-9]*) tests? in ', out)
        require(tests and out.rstrip().endswith(b'\nOK'))
        if intent == 'maintenance':
            rule['target'] = dict(id=job, path='test_policy.py', suite='Policy', sha256=sha(files['test_policy.py']))
            rec.update(tests=int(tests[1]), skipped=0)
    elif job == 'policy':
        out = files['manifest.json']
        manifest = json.loads(out)
        base = json.loads(read(source / 'manifest.json'))
        require(manifest['protected'] == base['protected'] and manifest['owner'] == base['owner']
                and all(manifest['entries'][k] == CONFIG['inputs'][k] for k in base['protected']))
    elif job in ('route','health'):
        out = docs_tool(files, CONFIG['entry'], 'history', job)
        require(json.loads(out) == {job:'PASS'})
    elif job == 'build':
        create(folder / 'candidate', package)
        out = read(folder / 'candidate')
    elif job == 'promote':
        out = read(folder / 'candidate')
        require(out == package)
        create(folder / 'promoted', out)
        result['approvalSha256'] = sha(scope)
    else:
        require(job == 'readback')
        branches = {}
        for branch in ('main','work'):
            ref = refs / branch
            tree = revision_files(revision, ref)
            names = ['README.md'] if single else ['README.md','manifest.json']
            branches[branch] = dict(commit=read(ref).decode().strip(), files={k:sha(tree[k]) for k in names})
        if intent == 'release':
            require(read(folder / 'promoted') == package)
        if intent == 'maintenance':
            rec['branches'] = branches
            rule['branches'] = list(branches)
        out = encode(branches)
        result['readback'] = sha(out)
    rec.update(outputSha256=sha(out), specification=sha(encode(rule)))
    create(folder / (job + '.out'), out)
    create(folder / (job + '.json'), encode(rec))
    finish('PASS', **result, native=rec, evidenceSha256=sha(encode(rec)))

if run.startswith('eq03-') and action in ('plan','execute','verify','promote','readback','cleanup'):
    try:
        docs_dispatch()
    except (KeyError, ValueError, TypeError, IndexError, OSError, zlib.error, subprocess.SubprocessError, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code == 0:
            raise
        finish('BLOCKED', reason='DOCUMENTATION_DRIFT', businessPassed=False)
'''


_RELAY_DELIVERY = r'''
# Project approvals enter after registration via the owner's read-only inputs.
# Only this fresh run's local sandbox targets are writable.
if run.startswith(('eq01-', 'eq13-', 'eq14-')) and action in ('plan','execute','verify','promote','readback','cleanup'):
    def delivery_dispatch():
        require(q['input'] == dict(intent='qualification'))
        commit = q['sourceCommit']
        ref = (commit + '\n').encode()
        if action != 'cleanup':
            revision_files('main')
        body = encode(CONFIG['expected'])
        branch = dict(branch='version', sourceCommit=commit)
        subject = dict(branch, target='main', build='relay-' + commit[:16], candidate=sha(body))
        package = dict(build=subject['build'], name=artifact.name, package=sha(body))
        docs, companion = read(source / 'README.md'), read(source / CONFIG['entry'])
        release = encode(dict(commit=commit, tag='v1', **package))
        manifest = dict(candidate=sha(body), docs=sha(docs), companion=sha(companion), release=sha(release))
        grants = {name:sha(encode(dict(action=name, **record))) for name,record in (
            ('branch-ci', branch), ('merge', subject), ('promote', dict(subject, manifest=manifest)))}
        stages = 'local branch-ci candidate acceptance merge promote readback cleanup'.split()
        steps = [dict(id=k, action=v) for k,v in zip(stages,
                 'execute execute execute verify verify promote readback cleanup'.split())]
        frozen = dict(jobs=steps, rationale=encode(dict(stages=stages, subject=subject,
                                                       grants=grants, deliverables=manifest)).decode())
        if action == 'plan':
            finish('PASS', **frozen)
        require(q['job'] in steps and q['job']['action'] == action and q['planDigest'] == sha(encode(frozen)))
        job = q['job']['id']
        if job == 'local':
            folder.mkdir(mode=0o700)
        require(folder.resolve(strict=True) == folder)
        facts = dict(stage=job, runId=run, operationId=q['operationId'])
        result = dict(summary='relay ' + job, native=facts)
        repo = folder / 'repository.git'
        version, main, tag = (repo / 'refs' / name for name in ('heads/version','heads/main','tags/v1'))
        output, accepted, copy = (folder / name for name in ('build.json','accepted.json','download.json'))
        store = folder / 'store'
        targets = dict(main=main, tag=tag, release=store/'release.json', download=store/package['name'],
                       docs=store/'README.md', companion=store/CONFIG['entry'])
        expected = dict(main=sha(ref), tag=sha(ref), release=sha(release), download=sha(body),
                        docs=sha(docs), companion=sha(companion))
        if job not in ('local','cleanup'):
            require(read(repo/'objects/info/alternates') == (str(root / 'repository.git/objects') + '\n').encode())
            require(read(repo/'HEAD') == b'ref: refs/heads/main\n')
        if job in grants:
            approval = dict(runId=run, action=job, planDigest=q['planDigest'], digest=grants[job])
            if job == 'promote':
                approval['packageDigest'] = sha(encode(package))
            grant = root / 'delivery-v1' / run / job
            if not grant.exists() or read(grant) != encode(approval):
                finish('BLOCKED', **result, reason='MISSING_APPROVAL', cleanupRequired=True)
            facts['approval'] = approval
        if job in ('local','branch-ci'):
            if job == 'branch-ci':
                create(version, ref)
                require(read(version) == ref)
            args = ['history','route','health','west'] if job == 'local' else ['normal']
            proc = subprocess.run([sys.executable,'-IB',CONFIG['entry'],*args], cwd=source, timeout=5,
                                  stdin=subprocess.DEVNULL, capture_output=True,
                                  env=dict(PATH='/usr/bin:/bin', HOME=str(work), TMPDIR=str(work)))
            require(not proc.returncode and not proc.stderr)
            facts.update(sourceCommit=commit, outputSha256=sha(proc.stdout))
            if job == 'local':
                require(proc.stdout == encode(dict(route='PASS', health='PASS', west='PASS')))
                # Independent refs backed only by this generated project's read-only objects.
                for path in (version.parent, tag.parent, repo/'objects/info'):
                    path.mkdir(mode=0o700, parents=True)
                objects = root / 'repository.git/objects'
                require(objects.resolve(strict=True) == objects)
                create(repo/'objects/info/alternates', (str(objects) + '\n').encode())
                create(repo/'HEAD', b'ref: refs/heads/main\n')
            else:
                require(proc.stdout == body)
                create(output, proc.stdout)
                facts.update(protected=branch, build=package['build'])
        elif job == 'candidate':
            built = read(output)
            require(read(version) == ref and built == body)
            create(artifact, built)
            facts['candidate'] = dict(package, package=sha(read(artifact)))
        elif job == 'acceptance':
            require(read(artifact) == read(output) == body)
            create(accepted, encode(dict(runId=run, **package)))
            facts['accepted'] = package
            result['businessPassed'] = True
        elif job in ('merge','promote'):
            require(read(version) == ref and read(accepted) == encode(dict(runId=run, **package)))
            tested = read(artifact)
            facts['submitted'] = dict(package, package=sha(tested))
            if tested != body or tested != read(output):
                finish('BLOCKED', **result, reason='DIGEST_MISMATCH', cleanupRequired=True)
            if job == 'merge':
                create(main, ref)
                require(read(main) == ref)
                facts['merged'] = subject
                result['businessPassed'] = True
            else:
                require(read(main) == ref)
                store.mkdir(mode=0o700)
                create(tag, ref)
                for name, raw in (('download',tested),('docs',docs),('companion',companion),('release',release)):
                    create(targets[name], raw)
                # Confirm the approved local promotion. A separate
                # process must download and check all targets before closure.
                require({k:sha(read(path)) for k,path in targets.items()} == expected)
                facts.update(promoted=sha(encode(package)), published=manifest)
        elif job == 'readback':
            create(copy, read(targets['download']))
            observed = {k:sha(read(path)) for k,path in dict(targets, download=copy).items()}
            facts.update(observed=observed, digest=sha(encode(observed)))
            if observed != expected:
                finish('FAIL', **result, reason='READBACK_MISMATCH', cleanupRequired=True)
        else:
            # Restore the initially empty target. Refuse to remove unknown files.
            for path in (*targets.values(), copy, artifact, output, accepted, version,
                         repo/'HEAD', repo/'objects/info/alternates'):
                if path.exists():
                    read(path)
                    path.unlink()
            for path in (store, version.parent, tag.parent, repo/'refs', repo/'objects/info', repo/'objects', repo, folder):
                if path.exists():
                    path.rmdir()
            residual = [p.name for p in work.iterdir() if p.name == run]
            require(not residual)
            facts.update(rollback='restore-empty', residual=residual)
            result['clean'] = True
        finish('PASS', **result, evidenceSha256=sha(encode(facts)))

    try:
        delivery_dispatch()
    except (KeyError, ValueError, TypeError, IndexError, OSError, zlib.error, subprocess.SubprocessError, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code == 0:
            raise
        finish('BLOCKED', reason='DELIVERY_DRIFT', businessPassed=False,
               native=dict(stage=(q['job'] or {}).get('id'), runId=run, operationId=q['operationId']),
               cleanupRequired=action not in ('plan','cleanup') and folder.is_dir())

'''


_RELAY_REUSE = r'''
# The source and its consumer must share a protected registration. The project
# checks its own eligibility rules first. Runtime independently verifies the
# exact prior execute receipt and terminal state before it counts any reuse.
def reuse_source(path):
    raw = read(path / 'health.json')
    rec = json.loads(raw)
    package = read(path / 'package.json')
    require(raw == encode(rec) and rec['job'] == 'health' and rec['runId'] == path.name
            and rec['sourceCommit'] == history[revision] and rec['exitCode'] == 0
            and rec['results'] == {'health':'PASS'} and rec['outputSha256'] == sha(encode(rec['results']))
            and package == encode(CONFIG['expected']) and not (path / 'artifact.json').exists())
    source = dict(project=project, package=sha(package), receipt=rec['operationId'],
                  jobs=['health'], expires=rec['endMs'] + 3600000, cleanup='CLEAN')
    return source, sha(encode(source)), dict(runId=path.name, jobId='health', evidenceSha256=sha(raw))

def reuse_check(proposal, original, seal, now):
    if proposal.get('project') != project:
        return 'WRONG_PROJECT'
    if proposal.get('package') != sha(encode(CONFIG['expected'])):
        return 'WRONG_PACKAGE'
    if proposal.get('expires', 0) <= now:
        return 'EXPIRED'
    if proposal.get('cleanup') != 'CLEAN':
        return 'UNKNOWN_CLEANUP'
    if not proposal.get('receipt'):
        return 'MISSING_RECEIPT'
    if proposal != original or sha(encode(proposal)) != seal:
        return 'TAMPERED'

def reuse_wait(phase):
    marker = folder / phase
    owner = (q['input']['operationId'] if phase == 'recovering' else q['operationId']).encode()
    if phase == 'recovering' and marker.exists():
        require(read(marker) == owner)
    else:
        create(marker, owner)
    release = folder / ('release-' + phase)
    deadline = time.monotonic() + 120
    while not release.exists():
        require(time.monotonic() < deadline)
        time.sleep(.02)
    require(read(release) == b'go')

def reuse_dispatch():
    match = re.fullmatch(r'(eq07|eq08|eq18)-([a-z]+)(-[a-f0-9]{8,32})?', run)
    require(match)
    case, variant, nonce = match.groups()
    producing = variant == 'source'
    unit = 'health' if producing else 'route'
    rationale = case + '-' + variant + ' at ' + history[revision]
    if not producing:
        prior = work / (case + '-source' + (nonce or ''))
        source_record, seal, ref = reuse_source(prior)
        require(read(prior / 'source.json') == encode(source_record) and read(prior / 'seal') == seal.encode())
        now = time.time_ns() // 1000000
        proposal = dict(source_record)
        if case == 'eq08':
            defects = dict(project=dict(project='parcel'), package=dict(package=sha(read(source / 'contract.json'))),
                           expired=dict(expires=source_record['expires'] - 3600000), cleanup=dict(cleanup='UNKNOWN'), missing=dict(receipt=None),
                           tampered=dict(seal=sha(read(prior / 'health.json'))))
            require(variant in defects and action == 'plan')
            proposal.update(defects[variant])
        else:
            require((case, variant) in (('eq07','reuse'), ('eq18','monitor')))
        rejection = reuse_check(proposal, source_record, seal, now)
        if rejection:
            denied = dict(reason=rejection, at=now, attempt=proposal, source=source_record, sealed=seal)
            if action == 'plan':
                create(work / (run + '.rejected.json'), encode(dict(request=q, result=denied)))
            finish('BLOCKED', **denied)
        require(case != 'eq08')
        rationale += ' sealed ' + seal + ' from ' + ref['evidenceSha256']
    steps = [dict(id=unit, action='execute'), dict(id='verify', action='verify'),
             dict(id='download', action='readback'), dict(id='clean', action='cleanup')]
    plan = dict(jobs=steps, rationale=rationale)
    if action == 'plan':
        finish('PASS', **plan)
    require(q['planDigest'] == sha(encode(plan)))
    if action == 'reconcile':
        require(case == 'eq18' and not producing)
        if not original.exists():
            finish('PASS', state='UNKNOWN')
        expected = dict(response, operationId=q['input']['operationId'], action='verify',
                        result=dict(summary=project + ' verify', businessPassed=True,
                                    evidenceSha256=source_record['package']))
        if read(original) != encode(expected):
            finish('PASS', state='UNKNOWN')
        reuse_wait('recovering')
        require(read(original) == encode(expected))
        finish('PASS', state='COMPLETE', receipt=expected)
    require(q['job'] in steps and q['job']['action'] == action)
    result = dict(summary=project + ' ' + q['job']['id'])
    if action == 'execute':
        folder.mkdir(mode=0o700)
        native = run_job(unit, revision_files(revision))
        create(folder / (unit + '.json'), encode(native))
        result.update(native=native, evidenceSha256=sha(encode(native)))
        if native['exitCode']:
            finish('FAIL', **result, reason='BUSINESS_REJECTED')
        if producing:
            with subprocess.Popen([sys.executable, '-IB', CONFIG['entry'], 'normal'], cwd=source,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=dict(PATH='/usr/bin:/bin', HOME=str(work), TMPDIR=str(work))) as built:
                try:
                    out, err = built.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    built.kill()
                    raise
            require(not built.returncode and not err and out == encode(CONFIG['expected']))
            create(artifact, out)
            result.update(package=sha(out), buildPid=built.pid)
        else:
            result.update(source=source_record, sealed=seal, at=now, reuse=[ref])
        finish('PASS', **result)
    require(receipts([unit]) == {unit:'PASS'})
    package = read(artifact if producing else prior / 'package.json')
    require(package == encode(CONFIG['expected']))
    result['evidenceSha256'] = sha(package)
    if action == 'verify':
        result['businessPassed'] = True
        if case == 'eq18' and not producing:
            reuse_wait('running')
            create(original, encode(dict(response, result=result)))
            raise SystemExit(4)  # Effect recorded, response deliberately lost.
    if action == 'readback':
        if producing:
            create(folder / 'package.json', package)
        result['readback'] = sha(package)
    if action == 'cleanup':
        if producing:
            require(read(folder / 'package.json') == package)
            artifact.unlink()
            record, seal, ref = reuse_source(folder)
            create(folder / 'source.json', encode(record))
            create(folder / 'seal', seal.encode())
            result.update(source=record, sealed=seal)
        result['clean'] = not artifact.exists()
    finish('PASS', **result)

if run.startswith(('eq07-', 'eq08-', 'eq18-')) and action in ('plan','execute','verify','readback','cleanup','reconcile'):
    revision = 'fixed'
    try:
        reuse_dispatch()
    except (KeyError, ValueError, TypeError, IndexError, OSError, zlib.error, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code in (0, 4):
            raise
        finish('BLOCKED', reason='MISSING_RECEIPT' if isinstance(exc, FileNotFoundError) else 'INPUT_DRIFT')


'''


_RELAY_RETRY = r'''
# A real, local, occupied target is recoverable only by the project. Keep the
# controller's single dispatch pending while the project checks the decision.
if run.startswith('eq11-') and action == 'execute':
    require(q['input'] == dict(intent='qualification') and q['job'] == plan['jobs'][0]
            and q['planDigest'] == sha(encode(plan)))
    target = work / (run + '.target')
    option = dict(pipeline=run, job=q['job']['id'], retries=1)
    attempts = []
    for attempt in range(2):
        try:
            create(target, q['operationId'].encode())
        except FileExistsError:
            attempts.append('LOCAL_TARGET_BUSY')
            if attempt:
                finish('FAIL', reason='RETRY_EXHAUSTED', attempts=attempts)
            failed = dict(option=option, operationId=q['operationId'], reason=attempts[0])
            create(work / (run + '.failure'), encode(failed))
            decision = root / '.evopilot' / (run + '.permit') / 'grant'
            deadline = time.monotonic() + 15
            while not decision.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            if not decision.exists():
                finish('BLOCKED', reason='DECISION_REQUIRED')
            try:
                raw = read(decision)
                grant = json.loads(raw)
                require(type(grant) is dict and type(grant.get('expires')) is int)
                require(time.time() < grant['expires'] and read(work / (run + '.failure')) == encode(failed))
                require(raw == encode(dict(option=sha(encode(option)), failure=sha(encode(failed)), expires=grant['expires'])))
                create(work / (run + '.consumed'), raw)
            except (OSError, SystemExit, ValueError, RecursionError):
                finish('BLOCKED', reason='INVALID_DECISION')
        else:
            attempts.append('COMPLETED')
            break
    # The acquired target is owned by this operation only.
    require(read(target) == q['operationId'].encode())
    target.unlink()
    if len(attempts) != 2:
        finish('BLOCKED', reason='MISSING_FAILURE')
    create(work / (run + '.recovered'), encode(dict(attempts=attempts, option=option, authorized=grant['option'])))
'''


def _directory(path):
    _need(path.is_absolute() and '..' not in path.parts and path.resolve(strict=True) == path, 'PATH_ESCAPE')
    info = path.lstat()
    _need(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.getuid(),
          'UNSAFE_DIRECTORY')
    return info


def _origin_files(root, project):
    info, versions, _, repo, adapter = _recipe(project)
    files = {'repository.git/' + name: body for name, body in repo.items()}
    files.update({'source/' + name: body for name, body in versions['main'].items()})
    files['adapter.py'] = adapter
    meta = _directory(root)
    files['origin.json'] = _json(dict(root=str(root), device=meta.st_dev, inode=meta.st_ino, manifest=info))
    if info['mode'] == 'COMPATIBLE':
        files['.evopilot/pipeline.yaml'] = _json(dict(
            schema='project-pipeline/v0', projectId=project, sourceCommit=info['sourceCommit'],
            mode=info['mode'], inputs=info['inputs'], adapterSha256=info['adapterSha256'],
            detected=['release_lifecycle.py'], ci=[]))
    return files


def _write(root, files):
    for name, body in files.items():
        dest = root / name
        for parent in reversed(dest.parents):
            if parent.is_relative_to(root) and parent != root:
                parent.mkdir(mode=0o700, exist_ok=True)
                _directory(parent)
        with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as out:
            out.write(body)


def generate(root, project_id):
    root = Path(root)
    _need(project_id in PROJECTS, 'UNKNOWN_PROJECT')
    _need(root.is_absolute() and '..' not in root.parts and not os.path.lexists(root), 'FRESH_ROOT_REQUIRED')
    _directory(root.parent)
    root.mkdir(mode=0o700)
    _write(root, _origin_files(root, project_id))
    return verify_origin(root, project_id)


def verify_origin(root, project_id):
    root = Path(root)
    _need(project_id in PROJECTS, 'UNKNOWN_PROJECT')
    _directory(root.parent)
    files = _origin_files(root, project_id)
    directories = {}
    for name in files:
        path = Path(name)
        while path != Path('.'):
            directories.setdefault(path.parent, set()).add(path.name)
            path = path.parent
    # Check each directory before inspecting any of its children.
    for path in sorted(directories, key=lambda entry: len(entry.parts)):
        folder = root / path
        _directory(folder)
        _need({p.name for p in folder.iterdir()} == directories[path], 'FOREIGN_INPUT')
    for name, expected in files.items():
        path = root / name
        info = path.lstat()
        _need(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600 and info.st_uid == os.getuid()
              and info.st_size == len(expected) and info.st_nlink == 1 and path.resolve(strict=True) == path,
              'UNSAFE_INPUT')
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            _need(os.path.samestat(info, os.fstat(stream.fileno())) and stream.read(len(expected) + 1) == expected
                  and info.st_ctime_ns == os.fstat(stream.fileno()).st_ctime_ns, 'INPUT_DRIFT')
    return manifest(project_id)


def run_history(root, revision, jobs):
    """Execute one pinned generated revision, never a path or command supplied by evidence."""
    root = Path(root)
    _need(revision in ('broken', 'fixed', 'injected') and isinstance(jobs, list) and 0 < len(jobs) <= 3
          and all(job in ('route', 'health', 'west') for job in jobs) and len(set(jobs)) == len(jobs),
          'UNKNOWN_HISTORY_CHECK')
    verify_origin(root, 'relay')
    _, versions, commits, _, _ = _recipe('relay')
    with tempfile.TemporaryDirectory(dir=root.parent) as td:
        work = Path(td)
        _write(work, versions[revision])
        with subprocess.Popen([sys.executable, '-IB', 'release_lifecycle.py', 'history', *jobs], cwd=work,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=dict(PATH='/usr/bin:/bin', HOME=td, TMPDIR=td)) as child:
            try:
                out, err = child.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                raise
        results = json.loads(out)
        _need(not err and out == _json(results) and set(results) == set(jobs)
              and set(results.values()) <= {'PASS', 'FAIL'} and child.returncode == int('FAIL' in results.values()),
              'INVALID_NATIVE_RESULT')
    return dict(sourceCommit=commits[revision], results=results, pid=child.pid, exitCode=child.returncode,
                outputSha256=_sha(out))


def issue_retry(work, option, expires):
    """Project-owned local permit. Never replace a prior decision, even after recovery."""
    import time
    run = option['pipeline']
    _need(_json(option) == _json(dict(pipeline=run, job='check', retries=1)) and
          isinstance(run, str) and run.startswith('eq11-') and run.isascii()
          and all(c.islower() or c.isdigit() or c == '-' for c in run) and len(run) <= 64,
          'INVALID_OPTION')
    _directory(work)
    source = work / (run + '.failure')
    _need(source.resolve(strict=True) == source and source.is_file() and source.stat().st_nlink == 1,
          'INVALID_FAILURE')
    raw = source.read_bytes()
    failed = json.loads(raw)
    _need(failed['reason'] == 'LOCAL_TARGET_BUSY' and _json(failed['option']) == _json(option)
          and failed['operationId'], 'INVALID_FAILURE')
    _need(type(expires) is int and expires > time.time(), 'EXPIRED')
    permit = dict(option=_sha(_json(option)), failure=_sha(raw), expires=expires)
    _need(work.name == 'work', 'WRONG_ROOT')
    policy = work.parent / '.evopilot'
    _directory(policy)
    path = policy / (run + '.permit')
    with tempfile.TemporaryDirectory(dir=policy) as tmp:
        staging = Path(tmp) / 'grant'
        staging.write_bytes(_json(permit))
        staging.chmod(0o600)
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            raise ValueError('ALREADY_DECIDED') from None
        staging.rename(path / 'grant')
    return permit
