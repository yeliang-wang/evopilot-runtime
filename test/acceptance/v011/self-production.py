"""Independent SELF-01 inspection. No registration, mutation, recovery or release.

Only observe() launches the installed public controller, exclusively in its
read-only modes. collect() is the offline filesystem reader for every S3 and
DEL-04 recheck. The operator owns the protected anchor, approval and observation
files. Neither a submitted report nor a candidate-supplied module is trusted.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import hmac
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import sqlite3
import stat
import subprocess
import sys
import time
import zipfile

from common.sandbox import require, sha256, unique_keys
from controller.verification import _verify_archive

ROOT = Path(__file__).resolve().parents[3]
PROJECT = 'evopilot-runtime'
RUN = 'self-qualification'
APP = 'evopilot-runtime-0.11.0-darwin-arm64.tar.gz'
MANIFEST = 'distribution-manifest.json'
HEX = r'[0-9a-f]{64}'
SLUG = r'[a-z][a-z0-9-]{0,63}'
UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}'
POLICY = dict(caseId='SELF-01', phase='pre', projectId=PROJECT, mode='COMPATIBLE',
              distribution='immutable-source-ci', domain='persistent-owner', successSequence=1,
              independentReadback=True, postContinuity='DEL-04', otherProjects=False, releaseAuthorized=False)
NATIVE = dict(project=PROJECT, mode='COMPATIBLE', requestId=':id', pipelineId=':id', jobId=':id',
              candidateSha256=':sha', applicationSha256=':sha', planSha256=':sha', resultSha256=':sha')
AUDIT = dict(domainSha256=':sha', firstSequence=1, registrationSha256=':sha', authorizationSha256=':sha',
             ledgerSha256=':sha', effectsSha256=':sha', restartSha256=':sha', monitorSha256=':sha',
             pending=0, skipped=0)
CLEAN = dict(pendingOperations=0, openResources=0, unownedDeletions=0)
CONTROLLER = 'tools/release/controller/'
ADAPTER = 'tools/release/runtime-project/adapter.py'
PLAN = 'governance/release/roadmap-v011.json'
ACTIONS = 'describe validate plan execute verify readback cleanup status reconcile'.split()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def exact(obj, expected, reason='Unexpected SELF-01 fields'):
    require(canonical(obj) == canonical(expected), reason)


def validate_case(case):
    exact({k: case[k] for k in ('id', 'phase', 'kind', 'origin', 'native', 'audit', 'evidence')},
          dict(id='SELF-01', phase='pre', kind='live', origin='project-adapter', native=NATIVE,
               audit=AUDIT, evidence=['native.json', 'audit.json']), 'Wrong SELF-01 contract')


def _base():
    # Never select the production domain from command input, $HOME or a receipt.
    require(sys.platform == 'darwin' and os.uname().machine == 'arm64' and os.getuid() == os.geteuid() != 0,
            'Expected the local Mac service owner')
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / '.evopilot-runtime-production-v011'


def _private(path, directory=False):
    from product_v011 import private
    return private(path, folder=directory)


def _parse(raw):
    value = json.loads(raw.decode(), object_pairs_hook=unique_keys)
    require(isinstance(value, dict), 'Missing SELF-01 object')
    return value


def _json(path):
    path = _private(path)
    require(0 < path.stat().st_size <= 8 << 20, 'Invalid SELF-01 observation size')
    return _parse(path.read_bytes())


def _pin(path):
    info = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and info.st_uid == os.getuid() and not info.st_mode & 0o022, 'Unsafe SELF-01 input')
    result = sha256(path)[7:]
    current = path.stat()
    require(os.path.samestat(info, current) and current.st_ctime_ns == info.st_ctime_ns,
            'SELF-01 input changed')
    return result


def _dir(path, names):
    _private(path, True)
    require({p.name for p in path.iterdir()} == set(names), 'Unexpected SELF-01 inventory')
    return path


@contextmanager
def _locked(path):
    fd = os.open(_private(path, True), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield
        require(os.path.samestat(os.fstat(fd), path.lstat()), 'Production root replaced')
    finally:
        os.close(fd)


def _blob(raw):
    require(type(raw) is bytes and len(raw) <= 1 << 20, 'Invalid ledger record')
    value = _parse(raw)
    require(canonical(value) == raw, 'Noncanonical ledger record')
    return value


@contextmanager
def _database(path, tables):
    # The owner uses a rollback journal. Reject a busy or WAL database before
    # opening it. No journal recovery, temp files or side effects are permitted.
    info = _private(path).stat()
    sidecars = [str(path) + suffix for suffix in ('-journal', '-wal', '-shm')]
    require(not any(os.path.lexists(p) for p in sidecars), 'In-flight production journal')
    with path.open('rb') as stream:
        require(stream.read(20)[18:] == b'\1\1' and info.st_size <= 64 << 20,
                'Unsupported production journal')
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True, timeout=0)) as db:
            db.executescript('PRAGMA query_only=ON; PRAGMA trusted_schema=OFF; PRAGMA temp_store=MEMORY; BEGIN;')
            require(db.execute('PRAGMA quick_check').fetchall() == [('ok',)] and
                    set(db.execute("SELECT name,type FROM sqlite_master WHERE type!='index'")) ==
                    {(t, 'table') for t in tables.split()}, 'Unrecognized production ledger')
            yield db.execute
    except sqlite3.Error as error:
        raise ValueError('Cannot establish the production history') from error
    current = _private(path).stat()
    require(os.path.samestat(info, current) and info.st_ctime_ns == current.st_ctime_ns and
            not any(os.path.lexists(p) for p in sidecars),
            'Production journal changed during inspection')


def _one(rows):
    values = rows.fetchmany(2)
    require(len(values) == 1, 'Missing or ambiguous production record')
    return values[0]


def _authority(base, approval):
    # The operator authenticates the actual decision and rollback instructions.
    # The reader pins both original byte streams, not reconstructed JSON.
    keys = ('requestId', 'projectId', 'sourceCommit', 'candidateDigest', 'serviceId')
    for directory, field in (('decisions', 'decisionDigest'), ('rollback', 'rollbackDigest')):
        path = _private(base / directory, True) / (approval['requestId'] + '.json')
        require(0 < _private(path).stat().st_size <= 8 << 20, 'Invalid authority file size')
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == approval[field], 'Changed admission authority file')
        record = _parse(raw)
        exact({k: record[k] for k in keys}, {k: approval[k] for k in keys}, 'Wrong admission authority subject')


def _history(base, home, c, tool):
    _dir(home, ('registry.sqlite3', 'bindings'))
    anchor = _json(base / 'anchor.json')
    info = home.stat()
    require(re.fullmatch(SLUG, anchor['serviceId']) or re.fullmatch(UUID, anchor['serviceId']),
            'Invalid service identity')
    require(re.fullmatch(HEX, anchor['registryId']), 'Missing production registry ID')
    exact(anchor, dict(schema='runtime-production-anchor/v1', serviceId=anchor['serviceId'],
                       ownerUid=os.getuid(), home=str(home), device=info.st_dev, inode=info.st_ino,
                       registryId=anchor['registryId']), 'Wrong production anchor')
    with _database(home / 'registry.sqlite3', 'anchor intents successes') as query:
        single, data = _one(query('SELECT id,data FROM anchor'))
        require(single == 1, 'Missing registry anchor')
        exact(_blob(data), anchor, 'Registry anchor mismatch')
        history = query('SELECT sequence,requestId,bindingDigest FROM successes ORDER BY sequence').fetchall()
        intents = query('SELECT requestId,approval,frozen FROM intents').fetchall()
    ids = {key for _, key, _ in history}
    require(history and len(history) == len(ids) == len(intents) and ids == {r[0] for r in intents}
            and all(re.fullmatch(SLUG, key) for key in ids), 'Unresolved or duplicate admission')
    _dir(home / 'bindings', ids)
    _private(base / 'approvals', True)
    intents = {key: (_blob(row), _blob(frozen)) for key, row, frozen in intents}
    previous, roots = None, set()
    for pos, (seq, key, pin) in enumerate(history, 1):
        approval, frozen = intents[key]
        service_id = approval['serviceId']
        require((re.fullmatch(SLUG, service_id) or re.fullmatch(UUID, service_id))
                and (previous is not None or service_id == anchor['serviceId']), 'Unapproved service replacement')
        require(seq == pos and re.fullmatch(HEX, pin) and approval['root'] not in roots
                and type(approval['validUntil']) is int and all(re.fullmatch(HEX, approval[k]) for k in
                ('controllerDigest', 'configDigest', 'decisionDigest', 'rollbackDigest', 'candidateDigest', 'toolDigest')),
                'Invalid production sequence or authority')
        roots.add(approval['root'])
        expected = {k: approval[k] for k in ('sourceCommit', 'candidateDigest', 'toolDigest', 'controllerDigest',
                                            'configDigest', 'root', 'validUntil', 'decisionDigest', 'rollbackDigest')}
        exact(approval, dict(expected, schema='runtime-production-admission/v1', anchorDigest=digest(anchor),
                             requestId=key, projectId=PROJECT, serviceId=service_id, repository=c['repository'],
                             repositoryId=c['repositoryId'], previous=previous), 'Wrong first project or rebind')
        exact(_json(base / 'approvals' / (key + '.json')), approval, 'Production authorization drift')
        _authority(base, approval)
        exact(frozen['admission'], approval, 'Historical approval does not match its intent')
        require(frozen['config']['projectId'] == PROJECT and frozen['config']['sourceCommit'] == approval['sourceCommit']
                and digest(frozen['config']) == approval['configDigest'] and frozen['root'] == approval['root']
                and frozen['validUntil'] == approval['validUntil'] and frozen['controller'] == approval['controllerDigest'],
                'Wrong historical project binding')
        if pos == 1:
            first = _json(base / 'first.json')
            exact(first, dict(schema='runtime-production-first/v1', anchorDigest=digest(anchor), requestId=key,
                              approvalDigest=digest(approval), bindingDigest=pin, sequence=1),
                  'First registration was replaced')
        previous = key
        if pos < len(history):
            # Preserve and check predecessor identity even after revocation.
            path = home / 'bindings' / key / PROJECT / 'journal.sqlite3'
            with _locked(path.parent), _database(path, TABLES) as query:
                binding = _blob(_one(query('SELECT binding FROM registration'))[0])
                exact(binding, dict(frozen, ledgerId=binding['ledgerId']))
                require(digest(binding) == pin and not query('SELECT 1 FROM pending_registration').fetchone()
                        and not query('SELECT 1 FROM client_requests WHERE response IS NULL').fetchone()
                        and all(state['state'] != 'UNKNOWN' and state['pending'] is None
                                for state in (_blob(raw) for raw, in query('SELECT data FROM runs'))),
                        'Unconfirmed predecessor registration')
    require(approval['candidateDigest'] == digest(c) and approval['sourceCommit'] == c['sourceCommit']
            and 'sha256:' + approval['toolDigest'] == tool and time.time() < approval['validUntil'],
            'Expired or unrelated production approval')
    return anchor, first, approval, frozen, pin, history


TABLES = 'registration pending_registration runs events monitor client_requests'


def _journal(directory, approval, frozen, pin):
    _dir(directory, (PROJECT, PROJECT + '.grant'))
    path = _dir(directory / PROJECT, ('journal.sqlite3',)) / 'journal.sqlite3'
    with _database(path, TABLES) as query:
        item, data, grant, revoked = _one(query('SELECT id,binding,grantHash,revoked FROM registration'))
        binding = _blob(data)
        credential = _private(directory / (PROJECT + '.grant'))
        require(item == 1 and revoked == 0 and not query('SELECT 1 FROM pending_registration').fetchone()
                and re.fullmatch(HEX, binding['ledgerId']) and digest(binding) == pin
                and credential.stat().st_size == 32 and _pin(credential) == grant, 'Inactive registration')
        exact(binding, dict(frozen, ledgerId=binding['ledgerId']), 'Registration intent drift')
        root = Path(approval['root'])
        identity = digest([str(root), str(path), path.stat().st_dev, path.stat().st_ino, binding['ledgerId']])
        exact(_json(root / '.evopilot/ledger.json'), dict(schema='project-ledger/v1', identity=identity),
              'Foreign project ledger')
        run, state = _one(query('SELECT id,data FROM runs'))
        view, monitor = _one(query('SELECT id,data FROM monitor'))
        events = query('SELECT seq,run,data FROM events ORDER BY seq').fetchall()
        require(run == view == RUN and [(i, key) for i, key, _ in events] ==
                [(i, RUN) for i in range(1, 10)], 'Missing or extra project operation')
        rows = query('SELECT owner,requestId,params,run,receiptId,startSeq,response FROM client_requests '
                     'ORDER BY startSeq').fetchall()
        require(len(rows) == 2 and all(r[-1] is not None for r in rows), 'Unresolved or duplicate request')
        owner = digest([PROJECT, binding['ledgerId'], os.getuid(), grant])
        return path, binding, _blob(state), _blob(monitor), [_blob(r[2]) for r in events], rows, owner


def _project(root, c):
    # Only use the project verifier in the reviewed sandbox checkout. Never
    # import an executable from the observation, work directory or archive.
    path = ROOT / ADAPTER
    require(path.resolve(strict=True) == path, 'Missing Runtime project verifier')
    spec = importlib.util.spec_from_file_location('runtime_project_acceptance', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _private(root, True)
    _private(root / '.evopilot', True)
    source = root / 'source'
    projected = {k: c[k] for k in ('version', 'repository', 'repositoryId', 'sourceCommit', 'runId',
                                   'attempt', 'artifactId', 'artifactSha256', 'files')}
    inputs = {name: _pin(source / name) for name in module.project_inputs()}
    exact(_parse((source / 'candidate.json').read_bytes()), projected, 'Wrong project candidate')
    for name, pin in inputs.items():
        if name.startswith('distribution/'):
            require(pin == c['files'][Path(name).name]['sha256'], 'Project distribution drift')
        elif name != 'candidate.json':
            require(pin == _pin(ROOT / name), 'Wrong Runtime project source')
    require(_pin(root / 'adapter.py') == inputs[ADAPTER], 'Runtime adapter drift')
    cfg = _json(root / '.evopilot/pipeline.yaml')
    exact(cfg, dict(schema='project-pipeline/v1', projectId=PROJECT, sourceCommit=c['sourceCommit'],
                    adapterSha256=inputs[ADAPTER], inputs=inputs, mode='COMPATIBLE',
                    detected=[CONTROLLER + 'index.py'], ci=['.github/workflows/ci.yml']), 'Wrong project inputs')
    plan = _parse((ROOT / PLAN).read_bytes())['runtimeProject']['reviewPlan']
    work = _dir(root / 'work', (RUN,)) / RUN
    _dir(work, ('result.json', 'receipts'))
    result = module.verify_result(root, RUN)
    require(_pin(_private(work / 'result.json')) == digest(result) and result['releaseAuthorized'] is False
            and result['inputDigest'] == digest(inputs) and result['candidateDigest'] == digest(projected)
            and result['applicationSha256'] == c['files'][APP]['sha256'] and result['planDigest'] == digest(plan)
            and result['manifestSha256'] == c['files'][MANIFEST]['sha256'], 'Unverified preparation effect')
    return cfg, plan, result


def _service_identity(state, connection):
    # RuntimeStore uses WAL. Immutable reads ignore WAL and are safe only for
    # a checkpointed database with no sidecars. Never create a missing -shm.
    db_path = _private(state / 'service.sqlite')
    wal, shm = (state / ('service.sqlite-' + name) for name in ('wal', 'shm'))
    live = os.path.lexists(wal)
    require(live == os.path.lexists(shm) and not os.path.lexists(state / 'service.sqlite-journal'),
            'Incomplete Runtime service database')
    paths = (db_path, wal, shm) if live else (db_path,)
    files = {path: _private(path).stat() for path in paths}
    uri = db_path.as_uri() + ('?mode=ro' if live else '?mode=ro&immutable=1')
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
            db.executescript('PRAGMA query_only=ON; PRAGMA trusted_schema=OFF; PRAGMA temp_store=MEMORY; BEGIN;')
            require(db.execute("SELECT type FROM sqlite_master WHERE name='service_meta'").fetchall() ==
                    [('table',)] and db.execute('SELECT singleton,workspace_id,service_id FROM service_meta').fetchall()
                    == [(1, connection['workspaceId'], connection['serviceId'])], 'Runtime service identity drift')
    except sqlite3.Error as error:
        raise ValueError('Unavailable Runtime service identity') from error
    require(all(os.path.samestat(info, _private(path).stat()) for path, info in files.items())
            and live == os.path.lexists(wal) == os.path.lexists(shm), 'Runtime database changed during inspection')
    return (files[db_path].st_dev, files[db_path].st_ino)


def _client(service, connection, auth, principal):
    # Match exactly the installed client's scope and current server-side grant.
    # Never return the token or include it in exceptions and exported evidence.
    try:
        client = _json(service / 'client.json')
        token = client.pop('token')
        exact(client, dict(schema='runtime-client-credential/v1', projectId=PROJECT,
                           workspaceId=connection['workspaceId'], principalId=connection['principalId']))
        require(re.fullmatch(r'[A-Za-z0-9_-]{32,256}', token)
                and re.fullmatch(HEX, principal['tokenDigest'])
                and hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), principal['tokenDigest'])
                and sum(p['tokenDigest'] == principal['tokenDigest'] for p in auth['principals']) == 1,
                'Inactive Runtime client')
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        raise ValueError('Unverified Runtime client authority') from None


def _installation(base, c, approval, ledger, binding, distribution):
    service = _private(base / 'candidates', True) / c['artifactSha256']
    package = _private(_private(service, True) / 'package', True)
    manifest = _json(service / MANIFEST)
    require(_pin(service / MANIFEST) == c['files'][MANIFEST]['sha256'] == _pin(distribution / MANIFEST)
            and manifest['schema'] == 'runtime-standalone-distribution/v1' and manifest['version'] == c['version']
            and manifest['archiveDigest'] == c['files'][APP]['sha256'], 'Wrong installed distribution')
    # Verify the byte-for-byte installation, including all executable and
    # importable files. An added module can change behavior without changing the bin.
    inventory = manifest['files']
    found = set()

    def walk(folder):
        for path in folder.iterdir():
            name = str(path.relative_to(package))
            info = path.lstat()
            require(info.st_uid == os.getuid(), 'Unexpected installation owner')
            if stat.S_ISDIR(info.st_mode):
                require(not info.st_mode & 0o022, 'Unsafe installation folder')
                walk(path)
            else:
                found.add(name)
                if stat.S_ISLNK(info.st_mode):
                    exact(inventory[name], dict(type='symlink', target=os.readlink(path)))
                    require(path.resolve(strict=True).is_relative_to(package), 'Escaping installation link')
                else:
                    exact(inventory[name], dict(type='file', bytes=info.st_size, sha256=_pin(path),
                                                mode=stat.S_IMODE(info.st_mode)), 'Installed application drift')
    walk(package)
    require(found == inventory.keys(), 'Incomplete installation')
    controllers = {k: inventory[CONTROLLER + k + '.py']['sha256']
                   for k in ('project', 'project_store', 'project_protocol')}
    require(digest(controllers) == approval['controllerDigest'] == binding['controller']
            and all(_pin(ROOT / (CONTROLLER + k + '.py')) == v for k, v in controllers.items()),
            'Source or replaced controller')
    connection = _json(service / 'connection.json')
    exact(connection, dict(schema='runtime-host-connection/v1', serviceId=approval['serviceId'], projectId=PROJECT,
                           version=c['version'], origin=connection['origin'], workspaceId=connection['workspaceId'],
                           principalId=connection['principalId'], tokenRef=str(service / 'client.json')),
          'Wrong installed service')
    require(re.fullmatch(r'http://127\.0\.0\.1:[0-9]+', connection['origin']), 'Expected loopback service')
    log = _private(service / 'service.stdout.log')
    require(log.stat().st_size <= 1 << 20, 'Startup log too large')
    rows = [_parse(line) for line in log.read_bytes().splitlines() if line]
    ready = [row for row in rows if row.get('ready') is True]
    require(ready and all(ready[-1][key] == connection[key] for key in ('serviceId', 'workspaceId', 'version'))
            and ready[-1]['url'] == connection['origin'], 'Missing matching service startup')
    state = _private(service / 'data', True)
    database = _service_identity(state, connection)
    registry = _json(state / 'project-monitor.json')
    require(len(registry['projects']) == 1, 'Wrong monitor scope')
    entry = registry['projects'][0]
    require(isinstance(entry['readers'], list) and len(entry['readers']) == 1, 'Missing monitor reader')
    reader = entry['readers'][0]
    expiry = entry['expiresAt']
    require(expiry.endswith('Z') and datetime.fromisoformat(expiry[:-1] + '+00:00').timestamp() > time.time()
            and type(reader['revision']) is int and reader['revision'] > 0, 'Expired monitor reader')
    expected = dict(projectId=PROJECT, readers=[dict(principalId=connection['principalId'],
                    revision=reader['revision'])], expiresAt=expiry, ledgerPath=str(ledger),
                    ledgerId=binding['ledgerId'], bindingDigest=digest(binding),
                    dev=str(ledger.stat().st_dev), ino=str(ledger.stat().st_ino))
    exact(registry, dict(schema='runtime-project-monitor-registry/v1', workspaceId=connection['workspaceId'],
                         projects=[expected]), 'Unbound monitor registration')
    # A reader registration can outlive the principal and the client grant.
    auth = _json(state / 'auth.json')
    matches = [p for p in auth['principals'] if p['id'] == reader['principalId']]
    require(auth['schema'] == 'runtime-auth/v1' and auth['workspaceId'] == registry['workspaceId']
            and len(matches) == 1, 'Missing monitored service principal')
    principal = matches[0]
    expiry = principal['expiresAt']
    require(expiry.endswith('Z') and datetime.fromisoformat(expiry[:-1] + '+00:00').timestamp() > time.time()
            and type(principal['revision']) is int and principal['revision'] == reader['revision']
            and isinstance(principal['projects'], list) and PROJECT in principal['projects']
            and isinstance(principal['permissions'], list) and 'read' in principal['permissions'],
            'Revoked monitor authority')
    _client(service, connection, auth, principal)
    return package / CONTROLLER / 'project.py', digest(dict(connection=connection, registry=registry,
        ready=ready[-1], database=database, principal=principal))


def _events(binding, approval, cfg, plan, result, events):
    """Match each dispatched request with its observation and original native file."""
    exact(binding, dict(config=cfg, root=approval['root'], controller=approval['controllerDigest'],
                        validUntil=approval['validUntil'], admission=approval, capabilities=ACTIONS,
                        describe=binding['describe'], validate=binding['validate'], ledgerId=binding['ledgerId']),
          'Incorrect production binding')
    require(digest(cfg) == approval['configDigest'], 'Unapproved project configuration')
    ids, last = set(), 0

    def invoke(row, run, action, facts, job=None):
        nonlocal last
        op = row['request']['operationId']
        require(re.fullmatch(UUID, op) and op not in ids and type(row['adapterPid']) is int
                and row['adapterPid'] > 0 and type(row['startMs']) is type(row['endMs']) is int
                and max(last, 1) <= row['startMs'] <= row['endMs'] <= time.time_ns() // 1000000,
                'Missing or repeated project execution')
        ids.add(op)
        last = row['endMs']
        req = dict(schema='project-pipeline-request/v1', projectId=PROJECT, sourceCommit=cfg['sourceCommit'],
                   runId=run, operationId=op, action=action, input={} if action == 'describe' else dict(intent='qualification'),
                   job=job, planDigest=digest(plan) if job else None)
        response = dict(schema='project-pipeline-response/v1', projectId=PROJECT, runId=run,
                        operationId=op, action=action, status='PASS', result=facts)
        exact(row, dict(request=req, response=response, adapterPid=row['adapterPid'],
                        startMs=row['startMs'], endMs=row['endMs']), 'Project protocol mismatch')
        return op

    valid = dict(valid=True, sourceCommit=cfg['sourceCommit'], inputs=cfg['inputs'])
    invoke(binding['describe'], 'registration', 'describe', dict(capabilities=ACTIONS))
    invoke(binding['validate'], 'registration', 'validate', valid)
    exact(events[0], dict(validate=events[0]['validate'], plan=events[0]['plan'], bindingDigest=digest(binding)))
    invoke(events[0]['validate'], RUN, 'validate', valid)
    invoke(events[0]['plan'], RUN, 'plan', plan)
    folder = Path(approval['root']) / 'work' / RUN / 'receipts'
    receipts = {}
    for index, job in enumerate(plan['jobs'], 1):
        row = events[index * 2]
        exact(events[index * 2 - 1], dict(dispatch=row['request']), 'Missing original dispatch')
        action = job['action']
        facts = dict(evidenceSha256=digest(result), summary='Runtime candidate ' + action)
        if action == 'verify':
            facts['businessPassed'] = True
        if action == 'cleanup':
            facts['clean'] = True
        op = invoke(row, RUN, action, facts, job)
        name = op + '.json'
        receipts[name] = _pin(_private(folder / name))
        require(receipts[name] == digest(row['response']), 'Missing or altered native receipt')
    _dir(folder, receipts)
    return receipts


def _execution(binding, plan, state, view, events, rows, owner):
    progress = dict(state='completed', executed=len(plan['jobs']), reused=0, sequence=len(events))
    exact(state, dict(projectId=PROJECT, sourceCommit=binding['config']['sourceCommit'], runId=RUN,
                      bindingDigest=digest(binding), planDigest=digest(plan), plan=plan,
                      completed=len(plan['jobs']), pending=None, state='PASS', monitor=progress),
          'Unfinished or substituted preparation')
    exact(view, dict(schema='runtime-project-monitor/v1', projectId=PROJECT, runId=RUN,
                     bindingDigest=digest(binding), ledgerId=binding['ledgerId'], runDigest=digest(state),
                     **progress), 'Stale or mismatched monitor')
    protection = digest(dict(schema='runtime-project-protection/v1', bindingDigest=digest(binding)))
    summary = dict(state='PASS', runId=RUN, planDigest=digest(plan), completed=4, total=4, operationId=None)
    replies = {}
    for action, row in zip(('start', 'resume'), rows):
        initial = action == 'start'
        client, receipt = 'self-' + action, row[4]
        require(re.fullmatch(r'receipt-[0-9a-f]{32}', receipt), 'Invalid client receipt')
        params = digest(dict(action=action, runId=RUN, step=initial, projectId=PROJECT,
                             protection=protection, intent='qualification'))
        exact(row[:6], [owner, client, params, RUN, receipt, 0 if initial else 3], 'Wrong request owner')
        body = dict(summary, completed=1, state='READY') if initial else summary
        reply = dict(body, requestId=client, paramsDigest=params, receiptId=receipt)
        exact(_blob(row[6]), reply, 'Wrong retained response')
        replies[action] = dict(reply, releaseAuthorized=False)
    require(replies['start']['receiptId'] != replies['resume']['receiptId'], 'Client receipt reuse')
    status = dict(summary, releaseAuthorized=False)
    exported = dict(status, registration=binding, events=events)
    return dict(**replies, status=status, exportDigest=digest(exported),
                reconcile=dict(state='BLOCKED', reason='NO_PENDING_OPERATION', releaseAuthorized=False),
                monitor=dict(stale=False, runs=[dict(runId=RUN, **progress)])), protection


def _snapshot(c, tool, evidence):
    from acceptance_v011 import PINS, verify_distribution
    require(isinstance(tool, str) and re.fullmatch('sha256:' + HEX, tool), 'Missing qualified tool')
    original = _json(_private(evidence, True) / 'CANDIDATE.json')
    exact({k: original[k] for k in PINS}, {k: c[k] for k in PINS}, 'SELF-01 candidate substitution')
    require(original['platform'] == 'darwin-arm64' and original['releaseAuthorized'] is False
            and original['targetDigest'] == _pin(ROOT / 'governance/target-v011.json')
            and original['notesSha256'] == _pin(_private(evidence / 'RELEASE-NOTES.md')),
            'Expected original private candidate')
    ci = evidence / ('source-ci-%d' % original['runId'])
    dist = ci / 'distribution'
    verify_distribution(original, dist)
    _private(ci / 'source-artifact.zip')
    try:
        _verify_archive(original, ci)
    except zipfile.BadZipFile as error:
        raise ValueError('Wrong frozen CI artifact') from error
    base = _private(_base(), True)
    home = base / 'registry'
    with _locked(home):
        anchor, first, approval, frozen, pin, history = _history(base, home, original, tool)
        directory = home / 'bindings' / approval['requestId']
        root = Path(approval['root'])
        require(all(not a.is_relative_to(root) and not root.is_relative_to(a)
                    for a in (base, evidence, ROOT)), 'Production inputs overlap project work')
        # Hold both locks across the database snapshot and effect comparison.
        with _locked(directory / PROJECT), _locked(root):
            ledger, binding, state, view, events, rows, owner = _journal(directory, approval, frozen, pin)
            cfg, plan, result = _project(root, original)
            receipts = _events(binding, approval, cfg, plan, result, events)
            expected, protection = _execution(binding, plan, state, view, events, rows, owner)
            entry, service = _installation(base, original, approval, ledger, binding, dist)
            require(time.time() < approval['validUntil'], 'Registration expired during readback')
        header = dict(schema='runtime-self-observation/v1', anchorDigest=digest(anchor), approvalDigest=digest(approval),
                      bindingDigest=pin, serviceDigest=service, candidateDigest=digest(original),
                      admissionId=approval['requestId'], runId=RUN, toolDigest=tool[7:],
                      registrationDigest=digest(dict(first=first, history=history)),
                      ledgerDigest=digest(dict(binding=pin, owner=owner, events=events, run=state, requests=expected)),
                      effectsDigest=digest(dict(result=result, receipts=receipts)))
        context = dict(entry=str(entry), directory=str(directory), protection=protection,
                       operation=events[1]['dispatch']['operationId'], resultDigest=digest(result),
                       endMs=events[-1]['endMs'], anchor=anchor, serviceId=approval['serviceId'])
        return header, context, expected


def _read_cli(ctx, action):
    require(action in ('start', 'resume', 'status', 'reconcile', 'evidence'), 'Unapproved inspection')
    entry, directory = Path(ctx['entry']), Path(ctx['directory'])
    command = [sys.executable, '-I', '-B', '-S', str(entry), action, '--home', str(directory),
               '--project', PROJECT, '--run', RUN, '--grant', str(directory / (PROJECT + '.grant'))]
    if action not in ('status', 'evidence'):
        command.extend(['--read-only', '--entry', 'project', '--request-id', 'self-' + action,
                        '--protection-digest', ctx['protection']])
        if action == 'start':
            command.append('--step')
    with subprocess.Popen(command, cwd=entry.parent, env={'PATH': '/usr/bin:/bin'},
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
        try:
            raw, _ = child.communicate(timeout=30)
        except subprocess.TimeoutExpired as error:
            child.kill()
            child.communicate()
            raise ValueError('Incomplete controller inspection') from error
        require(len(raw) <= 2 << 20 and child.returncode == int(action == 'reconcile'),
                'Unexpected inspection response')
        reply = _parse(raw)
        return dict(pid=child.pid, response=digest(reply) if action == 'evidence' else reply)


def _verify_transcript(snapshot, transcript):
    header, ctx, expected = snapshot
    calls = transcript['calls']
    outputs = dict(start=expected['start'], resume=expected['resume'], replayStart=expected['start'],
                   replayResume=expected['resume'], status=expected['status'], reconcile=expected['reconcile'],
                   evidence=expected['exportDigest'])
    pids = [calls[k]['pid'] for k in outputs]
    stamp = transcript['capturedMs']
    require(all(type(n) is int and n > 0 for n in pids) and len(set(pids)) == len(pids)
            and type(stamp) is int and ctx['endMs'] <= stamp <= time.time_ns() // 1000000,
            'Unconfirmed restart or inspection time')
    exact(transcript, dict(header, capturedMs=stamp, monitor=expected['monitor'],
                           calls={k: dict(pid=calls[k]['pid'], response=v) for k, v in outputs.items()}),
          'Invalid SELF-01 controller, monitor or readback evidence')


def observe(c, tool, evidence, start, resume, monitor):
    """After authorized preparation, independently capture responses from fresh processes.

    The host supplies the two original {pid,response} receipts and its read-only
    project monitor response. Persist this returned value once under the owner
    base in observations/<admissionId>.json. No API here authorizes a start.
    """
    before = _snapshot(c, tool, evidence)
    header, ctx, _ = before
    calls = dict(start=start, resume=resume, replayStart=_read_cli(ctx, 'start'),
                 replayResume=_read_cli(ctx, 'resume'), status=_read_cli(ctx, 'status'),
                 reconcile=_read_cli(ctx, 'reconcile'), evidence=_read_cli(ctx, 'evidence'))
    transcript = dict(header, capturedMs=time.time_ns() // 1000000, calls=calls, monitor=monitor)
    exact(_snapshot(c, tool, evidence), before, 'Production changed during readback')
    _verify_transcript(before, transcript)
    return transcript


def _stamp(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _indexes(c, snapshot, transcript):
    header, ctx, expected = snapshot
    common = dict(caseId='SELF-01', version=c['version'], sourceCommit=c['sourceCommit'],
                  artifactSha256=c['artifactSha256'], kind='live', hostId=header['anchorDigest'],
                  instanceId=ctx['serviceId'], operationId=ctx['operation'])
    native = dict(common, schema='runtime-v011-observation/v1', origin='project-adapter',
                  capturedAt=_stamp(ctx['endMs']), receiptId=expected['start']['receiptId'],
                  facts=dict(project=PROJECT, mode='COMPATIBLE', requestId=expected['start']['requestId'],
                             pipelineId=RUN, jobId='inventory', candidateSha256=c['artifactSha256'],
                             applicationSha256=c['files'][APP]['sha256'], planSha256=expected['start']['planDigest'],
                             resultSha256=ctx['resultDigest']))
    audit = dict(common, schema='runtime-v011-audit/v1', origin='runtime-audit',
                 capturedAt=_stamp(transcript['capturedMs']), receiptId=expected['resume']['receiptId'],
                 files={'native.json': 'sha256:' + digest(native)}, cleanup=CLEAN,
                 facts=dict(domainSha256=header['anchorDigest'], firstSequence=1,
                            registrationSha256=header['registrationDigest'], authorizationSha256=header['approvalDigest'],
                            ledgerSha256=header['ledgerDigest'], effectsSha256=header['effectsDigest'],
                            restartSha256=digest(transcript), monitorSha256=digest(transcript['monitor']),
                            pending=0, skipped=0))
    return {'native.json': canonical(native), 'audit.json': canonical(audit)}


def collect(c, tool, evidence):
    """Return the exact two redacted index byte strings. Re-read authoritative facts every time."""
    snapshot = _snapshot(c, tool, evidence)
    directory = _private(_base() / 'observations', True)
    transcript = _json(directory / (snapshot[0]['admissionId'] + '.json'))
    _verify_transcript(snapshot, transcript)
    return _indexes(c, snapshot, transcript)
