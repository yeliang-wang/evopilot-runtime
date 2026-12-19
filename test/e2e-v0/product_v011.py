"""Replay redacted native receipts and independent Runtime audit for the R3 scenarios."""
from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import re
import stat
import struct
import zlib

from common.sandbox import read_json, require, sha256
from common.store import canonical_sha

ROOT = Path(__file__).resolve().parents[2]
VERSION = '0.11.0'


def _pipeline_verifier():
    path = ROOT / 'test/acceptance/v011/project-pipeline.py'
    require(path.is_file() and path.resolve() == path, 'Missing project verifier')
    spec = importlib.util.spec_from_file_location('project_pipeline_v011', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PIPE = _pipeline_verifier()

MAX_CAPTURE = 32 * 1024 * 1024
MAX_SCANLINES = 128 * 1024 * 1024
PATTERNS = {
    ':id': r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}',
    ':version': r'[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?',
    ':sha': r'[a-f0-9]{64}',
    ':model': r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}',
    ':glm': r'(?i)glm-[0-9][a-z0-9.-]*',
}
SUBJECT = ('caseId', 'version', 'sourceCommit', 'artifactSha256', 'kind',
           'hostId', 'instanceId', 'operationId')
HEADER = set(SUBJECT) | {'schema', 'origin', 'receiptId', 'capturedAt', 'facts'}
EXECUTION_ROUTES = ['host-subagent', 'opencode']
SUBSCENARIOS = {'HOST-08': 'EXEC-01', 'HOST-03': 'LLM-02', 'ORCH-01': 'ORCH-02', 'ORCH-04': 'HUM-05',
                'REC-01': 'REC-05', 'AUTH-07': 'AUTH-08', 'BUD-01': 'BUD-02', 'DASH-02': 'DASH-04'}
MODEL_ACCESS = dict(runtimeLauncher='opencode', route='api', modelAuthentication=['apiKey'],
                    credentialSource='scopedReference', ambientCredentials=False, authenticationFallback=False,
                    automaticPaidFallback=False, requiredDistinctModels=2, modelDiversityScope='release-qualification',
                    hostCredentialImport=False, automaticRouteChange=False)
PROVIDER_ROLES = {
    'LLM-01': ['developer', 'tester'], 'LLM-03': ['developer', 'tester'], 'LLM-07': ['developer', 'tester'],
    'HOST-03': ['developer'], 'AUTH-01': ['developer'], 'AUTH-02': ['tester'],
    'AUTH-03': ['developer'], 'AUTH-06': ['developer'],
    'R3-HOST-03': ['developer', 'tester'], 'R3-BUD-01': ['developer', 'tester'],
    'R3-ORCH-01': ['developer'],
}
# These are observed identifiers. The key reference digest covers its opaque registration ID,
# never the secret or a reusable grant. Compare actual model IDs, not profile labels.
BINDING_FIELDS = ('Model', 'Binding', 'Profile', 'Identity', 'KeyRefDigest', 'Budget', 'Request')



def private(path, *, folder=False):
    info = path.lstat()
    require(path.is_absolute() and path.resolve() == path and not path.is_relative_to(ROOT)
            and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == (0o700 if folder else 0o600)
            and (stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1),
            'Expected a private unlinked input')
    return path


def inventory(folder, case):
    if case['id'] == 'PIPE-01':
        return PIPE.inventory(folder, case)
    private(folder, folder=True)
    names = {p.name for p in folder.iterdir()}
    # An attached scenario has its own inventory and audit. Keep its digest separate
    # to avoid a circular hash when it binds the parent's original evidence.
    if case['id'] in SUBSCENARIOS and 'r3' in names:
        private(folder / 'r3', folder=True)
        names.remove('r3')
    require(names == set(case['evidence']), 'Wrong evidence inventory')
    pins = {}
    for name in case['evidence']:
        path = private(folder / name)
        require(0 < path.stat().st_size <= (MAX_CAPTURE if name == 'capture.png' else 65536),
                'Invalid observation length')
        pins[name] = sha256(path)
    return pins


def matches(value, spec, context):
    if isinstance(spec, str):
        if spec.startswith('@'):
            spec = context[spec[1:]]
        elif spec == ':positive':
            return type(value) is int and value > 0
        elif spec in PATTERNS:
            return isinstance(value, str) and re.fullmatch(PATTERNS[spec], value) is not None and value.lower() not in (
                'unknown', 'pending', 'unavailable', 'deferred', 'mock', 'simulated', 'skipped', 'null')
        else:
            require(not spec.startswith(':'), 'Unknown fact type')
    return type(value) is type(spec) and value == spec


def compare(expression, facts):
    # Only the fixed catalog contains comparisons. Never evaluate input as code.
    tokens = expression.split()
    if len(tokens) == 5:
        a, op, b, eq, result = tokens
        require(op in ('+', '-') and eq == '=' and all(type(facts[k]) is int for k in (a, b, result)),
                'Invalid arithmetic')
        return facts[result] == (facts[a] + facts[b] if op == '+' else facts[a] - facts[b])
    a, op, b = tokens
    if op == '!=':
        return type(facts[a]) is type(facts[b]) and facts[a] != facts[b]
    require(op in ('<', '<=') and type(facts[a]) is type(facts[b]) is int, 'Invalid comparison')
    return facts[a] < facts[b] if op == '<' else facts[a] <= facts[b]


def check_facts(case, c, instance, native, audit):
    require(isinstance(native, dict) and isinstance(audit, dict)
            and set(native) == set(case['native']) and set(audit) == set(case['audit'])
            and not set(native).intersection(audit), 'Missing, extra or ambiguous observations')
    values = {**native, **audit}
    # Candidate pins take precedence over identically named observation fields.
    context = {**values, **{key: c[key] for key in (
        'runId', 'sourceCommit', 'artifactId', 'artifactSha256', 'tag', 'version', 'releaseId') if key in c},
        'instanceId': instance}
    for group in ('native', 'audit'):
        for name, spec in case[group].items():
            # EXEC-01 binds the observed OpenCode version, distinct from Runtime's version.
            ref = values if name == 'allowedVersion' else context
            require(matches(values[name], spec, ref), 'Observation mismatch: ' + name)
    for condition in case.get('compare', []):
        require(compare(condition, values), 'Observation mismatch: ' + condition)


def timestamp(value):
    require(isinstance(value, str) and value.endswith('Z'), 'Expected UTC observation time')
    stamp = datetime.fromisoformat(value[:-1] + '+00:00')
    require(stamp <= datetime.now(timezone.utc), 'Future observation')
    return stamp


def _scanlines(header):
    require(len(header) == 13, 'Invalid PNG header')
    width, height, depth, color, compression, method, interlace = struct.unpack('>IIBBBBB', header)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    require(0 < width <= 16384 and 0 < height <= 16384 and depth in depths.get(color, ())
            and compression == method == 0 and interlace in (0, 1), 'Unsupported PNG header')
    # Adam7 encodes seven independently filtered subimages. Empty passes have no rows.
    passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
              (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)) if interlace else ((0, 0, 1, 1),)
    rows = []
    for x, y, dx, dy in passes:
        columns = len(range(x, width, dx))
        if columns:
            stride = 1 + (columns * depth * channels[color] + 7) // 8
            rows.extend([stride] * len(range(y, height, dy)))
    require(0 < sum(rows) <= MAX_SCANLINES, 'PNG decompression budget exceeded')
    return rows, color, depth


def check_capture(path):
    """Validate a complete, bounded static PNG. Pixel meaning still needs independent review."""
    with path.open('rb') as stream:
        raw = stream.read(MAX_CAPTURE + 1)
    require(len(raw) <= MAX_CAPTURE and raw[:8] == b'\x89PNG\r\n\x1a\n', 'Invalid PNG signature or size')
    offset = 8
    compressed = bytearray()
    rows = None
    palette = data = ended = False
    for _ in range(65536):
        require(offset + 12 <= len(raw), 'Truncated PNG')
        size, kind = struct.unpack_from('>I4s', raw, offset)
        end = offset + 8 + size
        require(end + 4 <= len(raw) and re.fullmatch(b'[A-Za-z]{2}[A-Z][A-Za-z]', kind)
                and zlib.crc32(raw[offset + 4:end]) == struct.unpack_from('>I', raw, end)[0],
                'Invalid PNG chunk or CRC')
        payload = raw[offset + 8:end]
        offset = end + 4
        if rows is None:
            require(kind == b'IHDR', 'Missing initial PNG header')
            rows, color, depth = _scanlines(payload)
        elif kind == b'PLTE':
            require(not palette and not data and color not in (0, 4) and size % 3 == 0
                    and 0 < size <= 768 and (color != 3 or size // 3 <= 1 << depth), 'Invalid PNG palette')
            palette = True
        elif kind == b'IDAT':
            require(not ended and (color != 3 or palette), 'Invalid PNG data sequence')
            data = True
            compressed.extend(payload)
        elif kind == b'IEND':
            require(compressed and not payload and offset == len(raw), 'Missing PNG data or trailing bytes')
            break
        else:
            require(kind[0] & 0x20 and kind not in (b'acTL', b'fcTL', b'fdAT'), 'Unknown critical or animated PNG')
            ended = data
    else:
        raise ValueError('PNG chunk count limit')
    size = sum(rows)
    decoder = zlib.decompressobj()
    try:
        decoded = decoder.decompress(compressed, size + 1)
    except zlib.error as error:
        raise ValueError('Unreadable PNG image data') from error
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail
            and len(decoded) == size, 'Invalid PNG image length')
    offset = 0
    for stride in rows:
        require(decoded[offset] <= 4, 'Unknown PNG scanline filter')
        offset += stride


def distinct(first, second):
    require(first['project'] == second['project']
            and all(first[k] != second[k] for k in BINDING_FIELDS),
            'Expected two independent model calls, bindings, API identities and budgets in one project')


def _verify_api_call(folder, role, native, audit, receipts):
    facts = native['facts']
    grant = read_json(folder / (role + '-grant.json'))
    provider = read_json(folder / (role + '.json'))
    identity = facts[role + 'Identity']
    model, request = facts[role + 'Model'], facts[role + 'Request']
    # A route label cannot identify the credential used. Bind the explicit authorization
    # event and independent service response to the same role, identity and request.
    common = dict(role=role, authentication='apiKey', route='api', model=model,
                  requestId=request, identityId=identity)
    grant_fields = dict(common, schema='runtime-v011-api-key-grant/v1', origin='credential-store',
                        executor='opencode', credentialSource='scopedReference', state='ACTIVE',
                        legacyImports=0, ambientCredentialUses=0, projectId=facts['projectId'],
                        bindingId=facts[role + 'Binding'], profileId=facts[role + 'Profile'],
                        keyRefDigest=facts[role + 'KeyRefDigest'], budgetId=facts[role + 'Budget'])
    if native['caseId'] in ('AUTH-01', 'AUTH-03'):
        grant_fields['owner'] = audit['facts'].get('owner', facts.get('owner'))
    provider_fields = dict(common, schema='runtime-v011-provider/v2', origin='model-service')
    if role + 'Tokens' in facts:
        provider_fields['tokens'] = facts[role + 'Tokens']
    require(matches(provider.get('toolResultSha256'), ':sha', {}), 'Missing provider tool result')
    provider_fields['toolResultSha256'] = provider['toolResultSha256']
    envelope = {k: native[k] for k in SUBJECT}
    for row, fields in ((grant, grant_fields), (provider, provider_fields)):
        require(set(row) == set(fields) | set(SUBJECT) | {'receiptId', 'capturedAt'}
                and canonical_sha({k: row[k] for k in fields}) == canonical_sha(fields)
                and all(row[k] == v for k, v in envelope.items()) and row['kind'] == 'live',
                'Unbound API key grant or model receipt')
    require(timestamp(grant['capturedAt']) <= timestamp(provider['capturedAt']) <= timestamp(audit['capturedAt']),
            'API key grant or response outside the observed execution')
    receipts.extend((grant['receiptId'], provider['receiptId'], request))
    return dict(project=canonical_sha(dict(id=facts['projectId'])),
                **{k: canonical_sha(dict(id=facts[role + k].casefold())) for k in BINDING_FIELDS})


def verify(case, c, folder):
    if case['id'] == 'PIPE-01':
        return PIPE.verify_pipeline(folder, c, case)
    pins = inventory(folder, case)
    native = read_json(folder / 'native.json')
    audit = read_json(folder / 'audit.json')
    require(set(native) == HEADER and set(audit) == HEADER | {'files', 'cleanup'}
            and native['schema'] == 'runtime-v011-observation/v1'
            and audit['schema'] == 'runtime-v011-audit/v1'
            and native['caseId'] == case['id'] and native['kind'] == case['kind']
            and native['origin'] == case['origin'] and audit['origin'] == 'runtime-audit'
            and all(native[k] == c[k] for k in ('version', 'sourceCommit', 'artifactSha256'))
            and all(native[k] == audit[k] for k in SUBJECT)
            and all(matches(native[k], ':id', {}) for k in ('hostId', 'instanceId', 'operationId'))
            and timestamp(native['capturedAt']) <= timestamp(audit['capturedAt']), 'Unbound observation')
    require(audit['files'] == {k: v for k, v in pins.items() if k != 'audit.json'}
            and canonical_sha(audit['cleanup']) == canonical_sha(dict(
                pendingOperations=0, openResources=0, unownedDeletions=0)), 'Unverified evidence or cleanup')
    check_facts(case, c, native['instanceId'], native['facts'], audit['facts'])
    if 'capture.png' in pins:
        check_capture(folder / 'capture.png')
    receipts = [native['receiptId'], audit['receiptId']]
    roles = PROVIDER_ROLES.get(case['id'], [])
    require(case.get('providers', []) == roles, 'Unexpected model verification profile')
    bindings = [_verify_api_call(folder, role, native, audit, receipts) for role in roles]
    if case['id'] in ('R3-HOST-03', 'R3-BUD-01'):
        first, second = bindings
        require(first['Request'] != second['Request'] and
                all(first[k] == second[k] for k in BINDING_FIELDS if k != 'Request'),
                'Expected separate requests on one shared API profile')
    elif len(bindings) == 2:
        distinct(*bindings)
    require(all(matches(key, ':id', {}) for key in receipts)
            and len(set(receipts)) == len(receipts), 'Invalid or duplicate receipt identity')
    require(pins == inventory(folder, case), 'Evidence changed during verification')
    result = dict(caseId=case['id'], kind=case['kind'], digest=canonical_sha(pins), apiBindings=bindings,
                  operation=canonical_sha(dict(id=native['operationId'])),
                  receipts=[canonical_sha(dict(id=key)) for key in receipts])
    if 'parent' in case:
        result['parentDigest'] = 'sha256:' + native['facts']['parentDigest']
    return result
