"""Owner-approved project adapters. No model, network client or dynamic shell."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

SCHEMA = 'project-pipeline/v1'
REQUIRED = set('describe validate plan execute verify readback cleanup status reconcile'.split())
ACTIONS = REQUIRED | {'evidence', 'resume', 'promote', 'publish', 'rollback'}
MAX = 128 * 1024


def need(value, message):
    if not value:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(value):
    return sha256(canonical(value)).hexdigest()


def identifier(value):
    need(isinstance(value, str) and re.fullmatch('[a-z][a-z0-9-]{0,63}', value), 'INVALID_ID')
    return value


def pairs(entries):
    obj = dict(entries)
    need(len(obj) == len(entries), 'DUPLICATE_FIELD')
    return obj


def parse(raw):
    need(len(raw) <= MAX, 'INPUT_TOO_LARGE')
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs)
    need(isinstance(data, dict) and len(canonical(data)) <= MAX, 'INVALID_OBJECT')
    return data


def directory(path, private=True):
    need(path.is_absolute() and path.resolve(strict=True) == path and path.is_dir(), 'DIRECTORY')
    info = path.stat()
    need(info.st_uid == os.getuid() and not info.st_mode & (0o077 if private else 0o022), 'UNSAFE_DIRECTORY')
    return path


def file(path, limit=MAX):
    need(path.resolve(strict=True) == path, 'LINKED_INPUT')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
             and not info.st_mode & 0o022 and info.st_size <= limit, 'UNSAFE_FILE')
        data = stream.read(limit + 1)
        need(len(data) == info.st_size and info.st_ctime_ns == os.fstat(stream.fileno()).st_ctime_ns, 'INPUT_CHANGED')
        return data


def fingerprint(path):
    return sha256(file(path, 32 << 20)).hexdigest()


def write(path, raw, replace=False):
    fd, stage = tempfile.mkstemp(dir=directory(path.parent))
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(stage, path)
        else:
            os.link(stage, path)
    finally:
        Path(stage).unlink(missing_ok=True)


def private_record(path):
    directory(path.parent)
    need(path.lstat().st_mode & 0o777 == 0o600, 'PRIVATE_RECORD_REQUIRED')
    return parse(file(path))


def hex_digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def service_id(value):
    return isinstance(value, str) and re.fullmatch(
        r'(?:[a-z][a-z0-9-]{0,63}|[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-'
        r'[89ab][0-9a-f]{3}-[0-9a-f]{12})', value)


def production_anchor(base):
    """The owner provisions this identity independently. Never bootstrap it from a request."""
    directory(base)
    home = directory(base / 'registry')
    info = home.stat()
    anchor = private_record(base / 'anchor.json')
    need(set(anchor) == {'schema','serviceId','ownerUid','home','device','inode','registryId'}
         and anchor['schema'] == 'runtime-production-anchor/v1'
         and all(type(anchor[k]) is int for k in ('ownerUid','device','inode'))
         and (anchor['ownerUid'],anchor['device'],anchor['inode']) == (os.getuid(),info.st_dev,info.st_ino)
         and anchor['home'] == str(home) and hex_digest(anchor['registryId'])
         and service_id(anchor['serviceId']), 'DOMAIN_DRIFT')
    return anchor


def admission(base, anchor, request_id):
    """Only the fixed local owner's explicit, single-request approval can authorize admission."""
    row = private_record(base / 'approvals' / (identifier(request_id)+'.json'))
    pins = ('anchorDigest','candidateDigest','toolDigest','controllerDigest','configDigest',
            'decisionDigest','rollbackDigest')
    need(set(row) == {'schema','serviceId','requestId','projectId','repository','repositoryId','sourceCommit',
                      'root','validUntil','previous',*pins}
         and row['schema'] == 'runtime-production-admission/v1'
         and row['requestId'] == request_id and identifier(row['projectId'])
         and service_id(row['serviceId'])
         and (row['serviceId'] == anchor['serviceId'] if row['previous'] is None else identifier(row['previous']))
         and all(hex_digest(row[k]) for k in pins) and row['anchorDigest'] == digest(anchor)
         and re.fullmatch('[0-9a-f]{40}',row['sourceCommit'])
         and re.fullmatch('[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}',
                          row['repository'])
         and type(row['repositoryId']) is int and row['repositoryId'] > 0
         and type(row['validUntil']) is int and 0 < row['validUntil'] < 2**53
         and isinstance(row['root'], str) and Path(row['root']).is_absolute(), 'ADMISSION_DRIFT')
    return row


def scan(root):
    source = directory(root / 'source', False)
    known = ('tools/gitlab/release_lifecycle.py', 'tools/release/controller/index.py',
             '.evopilot/pipeline.yaml', 'release_lifecycle.py')
    for name in (*known, '.gitlab-ci.yml', '.github/workflows/ci.yml'):
        need((source / name).resolve() == source / name, 'LINKED_INPUT')
    engines = [k for k in known if (source / k).is_file()]
    ci = [k for k in ('.gitlab-ci.yml', '.github/workflows/ci.yml') if (source / k).is_file()]
    return dict(mode='COMPATIBLE' if engines else 'NEW', detected=engines, ci=ci)


STUB = b'"""Implement the project-pipeline-request/v1 contract here."""\nraise SystemExit("PROJECT_ADAPTER_REQUIRED")\n'


def init(root, project, source, names, action):
    need(re.fullmatch('[0-9a-f]{40}', source), 'SOURCE_COMMIT')
    inspection = scan(root)
    if action == 'scan':
        return inspection
    # A tracked configuration requires explicit review. Do not silently shadow it
    # with a new template, nor import executable project code on detection.
    if '.evopilot/pipeline.yaml' in inspection['detected']:
        tracked = parse(file(root / 'source/.evopilot/pipeline.yaml'))
        validate_shape(tracked)
        need(tracked['projectId'] == project and tracked['sourceCommit'] in (source, 'snapshot'),
             'TRACKED_CONFIGURATION_MISMATCH')
        need(tracked['adapterSha256'] == fingerprint(root / 'adapter.py') and
             source_pins(root, tracked['inputs']) == tracked['inputs'], 'BINDING_DRIFT')
        need(not names or source_pins(root, names) == tracked['inputs'], 'BINDING_DRIFT')
        names = list(tracked['inputs'])
    work = root / 'work'
    work.mkdir(mode=0o700, exist_ok=True)
    directory(work)
    base = root / '.evopilot'
    base.mkdir(mode=0o700, exist_ok=True)
    directory(base)
    path, backup = base / 'pipeline.yaml', base / 'before-v1.json'
    if action == 'rollback':
        recovery = parse(file(backup))
        need(fingerprint(path) == recovery['after'], 'MIGRATION_DRIFT')
        old = bytes.fromhex(recovery['before'])
        previous = parse(old)
        need(previous['schema'] == 'project-pipeline/v0' and previous['projectId'] == project
             and previous['sourceCommit'] == source, 'BAD_BACKUP')
        upgraded = dict(previous, schema=SCHEMA)
        validate_shape(upgraded)
        need(file(path) == canonical(upgraded), 'MIGRATION_DRIFT')
        write(path, old, True)
        return dict(state='RESTORED')
    if path.exists() or action in ('bind','migrate'):
        raw = file(path)
        cfg = parse(raw)
        need(cfg.get('projectId') == project and cfg.get('sourceCommit') == source, 'IDENTITY_MISMATCH')
        if action == 'migrate' and cfg['schema'] == 'project-pipeline/v0':
            cfg['schema'] = SCHEMA
            validate_shape(cfg)
            need(all(cfg[k] == v for k,v in inspection.items()) and
                 source_pins(root,cfg['inputs']) == cfg['inputs'] and
                 (not cfg['adapterSha256'] or cfg['adapterSha256'] == fingerprint(root / 'adapter.py')),
                 'BINDING_DRIFT')
            body = canonical(cfg)
            record = canonical(dict(before=raw.hex(), after=sha256(body).hexdigest()))
            need(len(record) <= MAX, 'BACKUP_LIMIT')
            if backup.exists():
                need(file(backup) == record, 'BACKUP_CONFLICT')
            else:
                write(backup, record)
            write(path, body, True)
            return dict(state='MIGRATED', **inspection)
        validate_shape(cfg)
        if action == 'bind':
            need(names and not cfg['adapterSha256'] and all(cfg[k] == v for k,v in inspection.items()),
                 'BIND_REQUIRES_EMPTY_TEMPLATE')
            need(file(root / 'adapter.py') != STUB, 'PROJECT_ADAPTER_REQUIRED')
            pins = source_pins(root, names)
            need(not cfg['inputs'] or pins == cfg['inputs'], 'BINDING_DRIFT')
            cfg.update(inputs=pins, adapterSha256=fingerprint(root / 'adapter.py'))
            write(path, canonical(cfg), True)
            return dict(state='BOUND', **inspection)
        need(not names or source_pins(root,names) == cfg['inputs'], 'BINDING_DRIFT')
        if cfg['adapterSha256'] and cfg['inputs']:
            verify_config(root, project, source)
        return dict(state='UNCHANGED', needsProjectContract=not cfg['inputs'] or not cfg['adapterSha256'], **inspection)
    inputs = source_pins(root, names)
    adapter = root / 'adapter.py'
    if not adapter.exists():
        # An empty project must supply its own tests and business verdict.
        write(adapter, STUB)
    if file(adapter) == STUB or not inputs:
        adapter_pin = None
    else:
        adapter_pin = fingerprint(adapter)
    cfg = dict(schema=SCHEMA, projectId=project, sourceCommit=source, adapterSha256=adapter_pin,
               inputs=inputs, **inspection)
    need(len(canonical(cfg)) <= MAX, 'CONFIG_TOO_LARGE')
    write(path, canonical(cfg))
    return dict(state='CREATED', needsProjectContract=not inputs or not adapter_pin, **inspection)


def source_pins(root, names):
    need(len(names) <= 128 and len(set(names)) == len(names), 'INVALID_INPUTS')
    result = {}
    for name in names:
        parts = Path(name).parts
        need(parts and not Path(name).is_absolute() and '..' not in parts and str(Path(name)) == name,
             'UNSAFE_SOURCE')
        result[name] = fingerprint(root / 'source' / name)
    return result


def validate_shape(cfg):
    need(set(cfg) == {'schema','projectId','sourceCommit','adapterSha256','inputs','mode','detected','ci'}
         and cfg['schema'] == SCHEMA and isinstance(cfg['inputs'], dict), 'UNSUPPORTED_CONFIGURATION')


def verify_config(root, project, source):
    directory(root)
    directory(root / '.evopilot')
    cfg = parse(file(root / '.evopilot/pipeline.yaml'))
    validate_shape(cfg)
    need(cfg['projectId'] == project and cfg['sourceCommit'] == source and
         re.fullmatch('[0-9a-f]{40}', source), 'IDENTITY_MISMATCH')
    need(cfg['inputs'] and cfg['adapterSha256'], 'PROJECT_CONTRACT_REQUIRED')
    if '.evopilot/pipeline.yaml' in cfg['detected']:
        tracked = parse(file(root / 'source/.evopilot/pipeline.yaml'))
        validate_shape(tracked)
        need(tracked['sourceCommit'] in (source, 'snapshot') and
             all(tracked[k] == cfg[k] for k in ('projectId','adapterSha256','inputs')),
             'TRACKED_CONFIGURATION_MISMATCH')
    need(source_pins(root, cfg['inputs']) == cfg['inputs']
         and fingerprint(root / 'adapter.py') == cfg['adapterSha256']
         and all(cfg[k] == v for k, v in scan(root).items()), 'BINDING_DRIFT')
    directory(root / 'work')
    return cfg


def check_plan(plan, capabilities):
    need(set(plan) == {'jobs','rationale'} and isinstance(plan['rationale'], str)
         and plan['rationale'].strip(), 'PLAN_REASON')
    jobs = plan['jobs']
    need(isinstance(jobs, list) and 4 <= len(jobs) <= 128, 'INVALID_PLAN')
    seen, phase = set(), 'execute'
    for job in jobs:
        need(isinstance(job, dict) and set(job) == {'id','action'} and identifier(job['id']) not in seen,
             'INVALID_JOB')
        seen.add(job['id'])
        name = job['action']
        need(name in capabilities and name in {'execute','verify','readback','cleanup','evidence',
                                                'promote','publish'}, 'UNREGISTERED_ACTION')
        allowed = {'execute': ('execute','verify'), 'verify': ('verify','evidence','promote','publish','readback'),
                   'promote': ('publish','readback'), 'publish': ('readback',),
                   'readback': ('readback','cleanup'), 'cleanup': ()}
        need(name in allowed[phase], 'STAGE_ORDER')
        if name != 'evidence':
            phase = name
    need(jobs[0]['action'] == 'execute' and phase == 'cleanup', 'REQUIRED_STAGE')


# Applied to the complete subprocess tree, including owner-admitted jobs.
POLICY = r'''
(version 1)
(allow default)
(deny network* file-write* file-read-data)
(deny appleevent-send mach-priv-task-port)
(allow file-read-data (subpath "/System") (subpath "/Library/Developer") (subpath "/Applications/Xcode.app") (subpath "/bin") (subpath "/sbin") (subpath "/usr") (subpath "/dev") (subpath "/opt/homebrew") (subpath "/private/etc") (subpath "/private/var/db/timezone") (subpath (param "ROOT")))
(allow file-write* (subpath (param "WORK")) (literal "/dev/null"))
(allow file-read-data (literal "/") (literal "/private") (literal "/Users") (subpath "/private/var/db/dyld") (subpath "/private/var/db/oah"))
'''


def request(cfg, run, action, payload, plan_digest=None, job=None):
    return dict(schema='project-pipeline-request/v1', projectId=cfg['projectId'], sourceCommit=cfg['sourceCommit'],
                runId=run, operationId=str(uuid4()), action=action, input=payload, job=job, planDigest=plan_digest)


def check_response(req, row):
    identity = ('projectId','runId','operationId','action')
    need(set(row) == {*identity,'schema','status','result'} and row['schema'] == 'project-pipeline-response/v1'
         and all(req[k] == row[k] for k in identity) and isinstance(row['result'], dict)
         and row['status'] in ('PASS','FAIL','UNKNOWN','BLOCKED'), 'UNCONFIRMED_RESPONSE')
    if req['job'] and row['status'] == 'PASS':
        result = row['result']
        need(re.fullmatch('[0-9a-f]{64}', result.get('evidenceSha256',''))
             and isinstance(result.get('summary'), str) and result['summary'].strip(), 'EVIDENCE_REQUIRED')
        if req['action'] == 'verify':
            need(result.get('businessPassed') is True, 'BUSINESS_VERDICT_REQUIRED')
        if req['action'] == 'cleanup':
            need(result.get('clean') is True, 'CLEANUP_REQUIRED')
    return row


def xcode_python_framework(prefix, executable):
    # CI selects a versioned Xcode.app. Seatbelt evaluates the resolved path,
    # not the /Applications/Xcode.app alias. Limit the grant to this interpreter.
    if (re.fullmatch(r'/Applications/Xcode_[0-9]+(?:[.][0-9]+)*[.]app/Contents/Developer/'
                     r'Library/Frameworks/Python3[.]framework/Versions/3[.][0-9]+', str(prefix))
            and executable.parent == prefix / 'bin'
            and executable.name in ('python3', 'python' + prefix.name)):
        return prefix
    return None


def invoke(root, req, timeout=180, *, valid_until=None):
    work = directory(root / 'work')
    need(sys.platform == 'darwin' and Path('/usr/bin/sandbox-exec').is_file(), 'ISOLATION_UNAVAILABLE')
    # Project tools that walk a private path with openat need the ancestor directory
    # handles. Use literal paths only. Never allow sibling data or parent subtrees.
    args = ['/usr/bin/sandbox-exec','-D','ROOT='+str(root),'-D','WORK='+str(work)]
    policy = POLICY
    framework = xcode_python_framework(Path(sys.base_prefix).resolve(), Path(sys.executable).resolve())
    if framework is not None:
        args.extend(['-D', 'PYTHON_FRAMEWORK='+str(framework)])
        policy += '(allow file-read-data (subpath (param "PYTHON_FRAMEWORK")))\n'
    for index, parent in enumerate(root.parents):
        name = 'ANCESTOR'+str(index)
        args.extend(['-D', name+'='+str(parent)])
        policy += '(allow file-read-data (literal (param "' + name + '")))\n'
    args.extend(['-p', policy, sys.executable,'-I','-B',str(root / 'adapter.py')])
    env = dict(PATH='/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin', HOME=str(work), TMPDIR=str(work),
               LC_ALL='en_US.UTF-8')
    start = time.time_ns() // 1000000
    with tempfile.TemporaryFile() as output:
        if valid_until is not None:
            need(time.time() < valid_until, 'EXPIRED')
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
                              env=env, cwd=root, start_new_session=True) as child:
            try:
                child.communicate(input=canonical(req), timeout=timeout)
            finally:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            need(child.returncode == 0, 'UNCONFIRMED_EXIT')
            output.seek(0)
            row = check_response(req, parse(output.read(MAX + 1)))
    return dict(request=req, response=row, adapterPid=child.pid, startMs=start, endMs=time.time_ns() // 1000000)


def protection(binding):
    # Pin both entry points to the *same* registered policy, adapter and inputs.
    return digest(dict(schema='runtime-project-protection/v1', bindingDigest=digest(binding)))


def client_params(args, binding):
    need(args.entry in ('project', 'ci') and 'validUntil' in binding, 'PROTECTED_REGISTRATION_REQUIRED')
    identifier(args.request_id)
    identifier(args.run)
    need(args.protection_digest == protection(binding), 'PROTECTION_DRIFT')
    # Transport is deliberately absent. A retry through CI must resolve the same receipt.
    return digest(dict(action=args.action, runId=args.run, step=getattr(args, 'step', False),
                       projectId=args.project, protection=args.protection_digest, intent='qualification'))


def referenced_jobs(db, state, references):
    """Count only project-declared references to prior successful jobs in this binding."""
    need(isinstance(references, list) and len(references) <= 128, 'INVALID_REUSE')
    seen = set(state.get('reused', []))
    current = {job['id'] for job in state['plan']['jobs']}
    for ref in references:
        need(isinstance(ref, dict) and set(ref) == {'runId','jobId','evidenceSha256'}, 'INVALID_REUSE')
        run, job = identifier(ref['runId']), identifier(ref['jobId'])
        need(run != state['runId'] and job not in current and job not in seen, 'INVALID_REUSE')
        source = db.read(run)
        need(source and source['state'] == 'PASS' and source['bindingDigest'] == state['bindingDigest']
             and source['planDigest'] == digest(source['plan']), 'INVALID_REUSE')
        events = db.events(run)
        requests = [e['dispatch'] for e in events if 'dispatch' in e and
                    e['dispatch']['job'] == dict(id=job, action='execute')]
        need(len(requests) == 1, 'INVALID_REUSE')
        original, eligible = requests[0], False
        for event in events:
            if 'response' not in event or event['response']['status'] != 'PASS':
                continue
            response = event['response']
            if event['request']['action'] == 'reconcile':
                if response['result'].get('state') != 'COMPLETE':
                    continue
                response = response['result']['receipt']
            if response['operationId'] == original['operationId']:
                checked = check_response(original, response)
                eligible = (checked['status'] == 'PASS' and
                            checked['result']['evidenceSha256'] == ref['evidenceSha256'])
                break
        need(eligible, 'INVALID_REUSE')
        seen.add(job)
    need(len(seen) <= 128, 'INVALID_REUSE')
    return sorted(seen)
