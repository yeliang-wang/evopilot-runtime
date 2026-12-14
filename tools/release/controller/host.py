"""Operator-side release adapter. No local credential, approval or live CLI entry point.

Import from an independently provisioned operator. The native verifier, per-write
authorization, process/lease observer and transport belong to that operator.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import stat
import subprocess
import time
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.release_lifecycle import private_path, require
from common.store import canonical_sha


def private_json(path: Path):
    """Accept only owner-controlled, non-linked input outside the source tree."""
    path = private_path(path)
    require(not path.is_relative_to(Path(__file__).resolve().parents[3]), 'External inputs only')
    parent = path.parent.stat()
    require(parent.st_uid == os.geteuid() and stat.S_IMODE(parent.st_mode) == 0o700,
            'Expected private directory (0700)')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= 16 << 20,
                'Expected private regular file (0600)')
        data = json.load(stream)
    require(isinstance(data, dict), 'Expected an object')
    return data


@dataclass(frozen=True)
class Binding:
    """Independent, reviewed pins. Never infer these from a candidate or a CLI flag."""
    run_id: str
    actor_id: int
    plan_digest: str
    rehearsal_digest: str


class ReleaseHost:
    def __init__(self, binding, transport, *, native_ticket, authorize, fresh):
        require(isinstance(binding, Binding) and type(binding.actor_id) is int
                and binding.actor_id > 0 and binding.run_id, 'Missing operator identity')
        require(all(callable(fn) for fn in (native_ticket, authorize, fresh)), 'Missing host provider')
        self.binding = binding
        self.actor_id = binding.actor_id
        self.transport = transport
        self.native_ticket = native_ticket
        self.authorize = authorize
        self.fresh = fresh

    def qualified(self, plan, facts, inventory):
        r = facts['R12']
        return (canonical_sha(plan) == self.binding.plan_digest
                and facts['R11'] == 'sandbox-only' and r['origin'] == 'github-live'
                and r['toolDigest'] == plan['toolDigest'] and r['cleanup'] == 'verified'
                and r['productionReadback'] is False and r['actor'] == self.actor_id
                and r['journalDigest'] == self.binding.rehearsal_digest
                and list(inventory['required']) == ['R%02d' % n for n in range(1, 13)]
                and inventory['allowSkipped'] is False)

    def authenticate_native_decision(self, plan, run_id):
        if run_id != self.binding.run_id or canonical_sha(plan) != self.binding.plan_digest:
            return False
        # Provider checks the original decision against verifyV010ReleaseDecision.
        # Recheck on every write, including after a restart.
        ticket = self.native_ticket(self.binding, plan['contract']['reviewDigest'])
        return (isinstance(ticket, dict)
                and ticket.get('reviewDigest') == plan['contract']['reviewDigest']
                and ticket.get('sourceCommit') == plan['contract']['sourceCommit']
                and type(ticket.get('validUntil')) is int
                and ticket['validUntil'] > time.time_ns() // 1_000_000)

    def permit(self, scope, binding, plan):
        from index import preview
        if binding.get('runId') != self.binding.run_id or canonical_sha(plan) != self.binding.plan_digest:
            return False
        contract = plan['contract']
        expected = preview(contract, Path(plan['candidate']), Path(plan['evidence']), self.actor_id)
        if canonical_sha(binding['preview']) != canonical_sha(asdict(expected)):
            return False
        operation = binding['operation']
        allowed = ((scope == 'release' and operation in
                    ['tag', 'draft', 'publish', *['upload:' + name for name in contract['files']]])
                   or (scope == 'main' and operation == 'sync'))
        return allowed and self.authorize(scope, binding) is True

    def fresh_or_reconcile(self, plan, binding, first):
        require(canonical_sha(plan) == self.binding.plan_digest
                and binding['runId'] == self.binding.run_id
                and binding['reviewDigest'] == plan['contract']['reviewDigest'],
                'Post-install plan mismatch')
        return self.fresh(plan, binding, first)


class FreshInstall:
    """Run the pinned post-release journey once. Reconcile from that run only."""
    def __init__(self, directory, *, node, codex, observe_cleanup):
        self.directory = private_path(directory)
        self.node, self.codex = private_path(node), private_path(codex)
        self.observe_cleanup = observe_cleanup

    def __call__(self, plan, binding, first):
        base, source, evidence = self.directory, Path(plan['candidate']), Path(plan['evidence'])
        require(not any(base.is_relative_to(p) for p in
                        (source, evidence, Path(__file__).resolve().parents[3])), 'External run root required')
        home, output = base/'home', base/'post'
        receipt = base/'origin.json'
        require(binding['runId'] and len(binding['attempt']) == 64, 'Missing attempt identity')
        origin = dict(binding=binding, planDigest=canonical_sha(plan), directory=str(base),
                      node=str(self.node), codex=str(self.codex))
        if first:
            base.mkdir(mode=0o700)
            home.mkdir(mode=0o700)
            require(not any(home.iterdir()) and not os.path.lexists(output), 'Output must start empty')
            with receipt.open('x') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(origin, stream)
                stream.flush()
                os.fsync(stream.fileno())
            env = {k: os.environ[k] for k in ('PATH', 'LANG', 'USER', 'LOGNAME', 'SHELL') if k in os.environ}
            env.update(HOME=str(home), TMPDIR=str(home))
            with (base/'journey.log').open('xb') as log:
                subprocess.run([self.node, 'tests/acceptance/v010/real-journey.mjs', '--post',
                                evidence/'PUBLICATION-REVIEW.json', output, self.codex],
                               cwd=source, env=env, check=True, timeout=300, stdout=log,
                               stderr=subprocess.STDOUT)
        require(private_json(receipt) == origin, 'Fresh attempt drift')
        rb = private_json(output/'public-readback.json')
        c = plan['contract']
        require(rb['releaseId'] == binding['releaseId'] and rb['source'] == 'GITHUB_PUBLIC'
                and rb['reviewDigest'] == binding['reviewDigest'] == c['reviewDigest']
                and rb['sourceCommit'] == c['sourceCommit'] and rb['assets'] == c['files'],
                'Public readback drift')
        proof = private_json(output/'simulated-expert.json')
        previous = binding['previous']  # From the controller's verified native evidence.
        require(home.is_dir() and not home.is_symlink() and not os.path.lexists(output/'isolated'),
                'Unclean or missing isolated home')
        cleanup = self.observe_cleanup(base)
        require(cleanup == dict(processes=[], directories=[], leases=[]), 'Unresolved installation effects')
        # The controller separately verifies the native proof and previous host IDs.
        return proof, dict(serviceId=proof['runtime']['serviceId'], pluginId=proof['plugin']['id'],
                           previousServiceId=previous['serviceId'], previousPluginId=previous['pluginId'],
                           source=rb['source'], cacheEmpty=True, freshHome=True, cleanup=cleanup)
