"""Runtime's project-pipeline/v1 candidate preparation. No provider, model or public write."""
from __future__ import annotations

from hashlib import sha256
import io
import json
import os
from pathlib import Path
import posixpath
import re
import stat
import sys
import tarfile

PROJECT = 'evopilot-runtime'
VERSION = '0.11.0'
ARCHIVE = f'evopilot-runtime-{VERSION}-darwin-arm64.tar.gz'
MANIFEST = 'distribution-manifest.json'
REVISION = 'source-revision.txt'
NPM = f'evopilot-next-runtime-{VERSION}.tgz'
FILES = (ARCHIVE, NPM, MANIFEST, REVISION, 'runtime-dependency-lock.json', 'SHA256SUMS')
PLAN = 'governance/release/roadmap-v011.json'
CONTRACT = 'tools/release/runtime-project/contract.json'
ADAPTER = 'tools/release/runtime-project/adapter.py'
ENGINE = 'tools/release/controller/index.py'
WORKFLOW = '.github/workflows/ci.yml'
ACTIONS = 'describe validate plan execute verify readback cleanup status reconcile'.split()
HEX = r'[0-9a-f]{64}'
RUN = r'[a-z][a-z0-9-]{0,63}'
OPERATION = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'


def project_inputs():
    return ['candidate.json', PLAN, CONTRACT, ADAPTER, ENGINE, WORKFLOW, 'tools/release/controller/v011.py',
            *['distribution/' + name for name in FILES]]


def require(ok):
    if not ok:
        raise ValueError('Runtime preparation mismatch')


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()


def digest(data):
    return sha256(data).hexdigest()


def parse(data):
    def pairs(items):
        result = dict(items)
        require(len(items) == len(result))
        return result
    result = json.loads(data.decode('utf-8'), object_pairs_hook=pairs)
    require(isinstance(result, dict))
    return result


def read(path):
    require(path.resolve(strict=True) == path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        st = os.fstat(stream.fileno())
        require(stat.S_ISREG(st.st_mode) and not st.st_mode & 0o022 and st.st_nlink == 1
                and st.st_uid == os.getuid() and 0 < st.st_size <= 32 << 20)
        raw = stream.read(st.st_size + 1)
        require(len(raw) == st.st_size and os.fstat(stream.fileno()).st_ctime_ns == st.st_ctime_ns)
        return raw


def write_once(path, value):
    require(path.parent.resolve(strict=True) == path.parent)
    with path.open('xb') as out:
        out.write(canonical(value))
        out.flush()
        os.fsync(out.fileno())
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def inspect_project(root):
    source = root / 'source'
    files = {name: read(source / name) for name in project_inputs()}
    require(read(root / 'adapter.py') == files[ADAPTER])
    contract = parse(files[CONTRACT])
    require(contract['protocol'] == 'project-pipeline/v1' and contract['projectId'] == PROJECT
            and contract['mode'] == 'COMPATIBLE' and contract['version'] == VERSION
            and contract['engine'] == ENGINE and contract['workflow'] == WORKFLOW
            and contract['authority'] == 'prepare-only' and contract['unknownOutcome'] == 'reconcile-only')
    c = parse(files['candidate.json'])
    require(set(c) == {'version', 'repository', 'repositoryId', 'sourceCommit', 'runId', 'attempt',
                       'artifactId', 'artifactSha256', 'files'} and c['version'] == VERSION
            and c['repository'] == contract['repository'] == 'yeliang-wang/evopilot-runtime'
            and c['repositoryId'] == contract['repositoryId'] == 1416265295
            and re.fullmatch('[0-9a-f]{40}', c['sourceCommit']) and re.fullmatch(HEX, c['artifactSha256'])
            and all(type(c[k]) is int and c[k] > 0 for k in ('attempt', 'runId', 'artifactId')))
    require(set(c['files']) == set(FILES))
    plan = parse(files[PLAN])['runtimeProject']['reviewPlan']
    require([(job['id'], job['action']) for job in plan['jobs']] ==
            [('inventory', 'execute'), ('checkpoint', 'verify'), ('audit', 'readback'), ('cleanup', 'cleanup')])
    return files, c, plan


def inspect_archive(raw, manifest):
    inventory = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as stream:
        for member in stream:
            path = member.name
            name = path.removeprefix('package/')
            require(path != name and re.fullmatch(r'[A-Za-z0-9_@. /+-]+', name)
                    and not any(part in ('', '.', '..') for part in name.split('/'))
                    and name not in inventory and len(inventory) < 20000)
            if member.issym():
                require(member.mode == 0o777 and not posixpath.isabs(member.linkname)
                        and not re.search(r'[\x00-\x1f\x7f\\]', member.linkname))
                inventory[name] = dict(type='symlink', target=member.linkname)
                continue
            total += member.size
            require(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not member.issparse()
                    and member.mode in (0o644, 0o755) and 0 <= member.size <= 32 << 20 and total <= 512 << 20)
            with stream.extractfile(member) as item:
                data = item.read()
            require(len(data) == member.size)
            inventory[name] = dict(type='file', sha256=digest(data), bytes=member.size, mode=member.mode)
    for name, pin in inventory.items():
        require(all(str(p) not in inventory for p in Path(name).parents))
        if pin['type'] == 'symlink':
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), pin['target']))
            require(inventory.get(target, {}).get('type') == 'file')
    require(manifest == dict(schema='runtime-standalone-distribution/v1', version=VERSION,
                             archiveDigest=digest(raw), files=inventory))
    guides = ['configuration', 'correction', 'execution', 'recovery', 'usage']
    required = ['tools/release/controller/' + k + '.py' for k in ('project', 'project_store', 'project_protocol')]
    required += ['plugins/codex/skills/evopilot-runtime-expert/references/' + k + '.md' for k in guides]
    require(all(inventory[k]['type'] == 'file' and inventory[k]['bytes'] > 0 for k in required))
    return len(inventory)


def result_for(files, c, plan, run):
    assets = {k: files['distribution/' + k] for k in FILES}
    require(c['files'] == {k: dict(bytes=len(v), sha256=digest(v)) for k, v in assets.items()})
    require(assets[REVISION] == (c['sourceCommit'] + '\n').encode())
    require(assets['SHA256SUMS'] == ''.join(digest(assets[k]) + '  ' + k + '\n'
            for k in sorted(assets) if k != 'SHA256SUMS').encode())
    count = inspect_archive(assets[ARCHIVE], parse(assets[MANIFEST]))
    return dict(schema='runtime-self-check/v1', sourceCommit=c['sourceCommit'],
                candidateDigest=digest(canonical(c)), applicationSha256=digest(assets[ARCHIVE]),
                manifestSha256=digest(assets[MANIFEST]), inventoryCount=count,
                inputDigest=digest(canonical({k: digest(v) for k, v in files.items()})),
                runId=run, planDigest=digest(canonical(plan)), releaseAuthorized=False)


def verify_result(root, run):
    require(re.fullmatch(RUN, run))
    expected = result_for(*inspect_project(root), run)
    require(read(root / 'work' / run / 'result.json') == canonical(expected))
    return expected


def handle(req, root):
    run, action, op = req['runId'], req['action'], req['operationId']
    require(req['schema'] == 'project-pipeline-request/v1' and req['projectId'] == PROJECT
            and re.fullmatch(RUN, run) and re.fullmatch(OPERATION, op) and action in ACTIONS)
    def response(result, status='PASS'):
        return dict(schema='project-pipeline-response/v1', projectId=PROJECT, runId=run,
                    operationId=op, action=action, status=status, result=result)
    if action == 'describe':
        return response(dict(capabilities=ACTIONS))
    files, c, plan = inspect_project(root)
    require(req['sourceCommit'] == c['sourceCommit'])
    if action == 'validate':
        return response(dict(valid=True, sourceCommit=c['sourceCommit'], inputs={k: digest(v) for k,v in files.items()}))
    if action == 'plan':
        return response(plan)
    work = root / 'work' / run
    receipts = work / 'receipts'
    if action in ('status', 'reconcile'):
        prior = req['input']['operationId']
        require(re.fullmatch(OPERATION, prior))
        path = receipts / (prior + '.json')
        if not path.exists():
            return response(dict(state='UNKNOWN'), 'UNKNOWN')
        receipt = parse(read(path))
        require(receipt['operationId'] == prior and receipt['runId'] == run and receipt['projectId'] == PROJECT)
        return response(dict(state='COMPLETE', receipt=receipt))
    require(req['input'] == {'intent':'qualification'} and req['planDigest'] == digest(canonical(plan))
            and req['job'] in plan['jobs'] and req['job']['action'] == action)
    require((root/'work').resolve(strict=True) == root/'work')
    if action == 'execute':
        work.mkdir(mode=0o700)
        receipts.mkdir(mode=0o700)
        write_once(work/'result.json', result_for(files, c, plan, run))
    result = verify_result(root,run)
    pin = digest(canonical(result))
    data = dict(evidenceSha256=pin, summary='Runtime candidate ' + action)
    if action == 'verify':
        data['businessPassed'] = True
    if action == 'cleanup':
        # This read-only preparation creates no scratch. Retain only the result and receipts.
        require({p.name for p in work.iterdir()} == {'receipts', 'result.json'})
        data['clean'] = True
    row = response(data)
    write_once(receipts / (op + '.json'), row)
    return row


if __name__ == '__main__':
    os.umask(0o077)
    request = parse(sys.stdin.buffer.read(131073))
    sys.stdout.buffer.write(canonical(handle(request, Path.cwd())))
