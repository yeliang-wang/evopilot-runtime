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
        config['historyPins'] = {
            name: {file: _sha(raw) for file, raw in versions[name].items()}
            for name in ('broken', 'fixed', 'injected')}
        extension = _RELAY_CASES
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

def revision_files(revision):
    # Read only the generated loose objects. No Git command, hooks, external
    # checkout or path chosen by the caller. Check the full input tree.
    repo = root / 'repository.git'
    commit = history[revision]
    pins = CONFIG['historyPins'][revision]
    require(read(repo / 'refs/heads' / revision) == (commit + '\n').encode())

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
