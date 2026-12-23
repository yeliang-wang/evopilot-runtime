#!/usr/bin/env -S python3 -IB
"""Deterministic local project pipeline controller. No publication authority."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from project_protocol import (ACTIONS, REQUIRED, canonical, check_plan, check_response, digest,
                              directory, fingerprint, identifier, init, invoke, need, request, source_pins, verify_config,
                              protection, client_params, referenced_jobs, admission, production_anchor)
from project_store import (Ledger, locked, summary, production_base, registry, overlap,
                           flush_directory)

SETUP = ('scan', 'init', 'bind', 'migrate', 'rollback')
TASKS = ('start', 'resume', 'status', 'reconcile', 'evidence', 'memory')
INTENT = {'intent': 'qualification'}


def identity():
    return digest({name: fingerprint(HERE / (name+'.py')) for name in
                   ('project', 'project_store', 'project_protocol')})


def validated(root, cfg, run, valid_until=None):
    observed = invoke(root, request(cfg, run, 'validate', INTENT), valid_until=valid_until)
    facts = observed['response']['result']
    need(observed['response']['status'] == 'PASS' and facts.get('valid') is True and
         facts.get('sourceCommit') == cfg['sourceCommit'] and facts.get('inputs') == cfg['inputs'],
         'VALIDATION_FAILED')
    return observed


def register(db, args, root):
    cfg = verify_config(root, args.project, args.source)
    if args.input:
        need(source_pins(root, args.input) == cfg['inputs'], 'BINDING_DRIFT')
    existing = db.binding()
    pending = db.pending()
    pinned = dict(config=cfg, root=str(root), controller=identity())
    if args.valid_until is not None:
        need(time.time() < args.valid_until < 2**53, 'EXPIRED')
        pinned['validUntil'] = args.valid_until
    if existing or pending:
        need((existing or pending).get('validUntil') == args.valid_until, 'BINDING_DRIFT')
    if existing:
        need(all(existing[k] == v for k,v in pinned.items()), 'BINDING_DRIFT')
        db.authorize(db.grant)
        return dict(state='UNCHANGED', mode=cfg['mode'])
    if pending:
        need(all(pending[k] == v for k,v in pinned.items()), 'BINDING_DRIFT')
        db.register(pending)
        return dict(state='REGISTERED', mode=cfg['mode'], capabilities=pending['capabilities'])
    db.check_root(root, None)
    frozen = observe(root,cfg,pinned)
    db.register(frozen)
    return dict(state='REGISTERED', mode=cfg['mode'], capabilities=frozen['capabilities'])


def observe(root, cfg, pinned):
    expiry = pinned.get('validUntil')
    desc = invoke(root, request(cfg, 'registration', 'describe', {}), valid_until=expiry)
    caps = desc['response']['result'].get('capabilities')
    need(desc['response']['status'] == 'PASS' and isinstance(caps, list) and
         len(caps) == len(set(caps)) and REQUIRED <= set(caps) <= ACTIONS, 'CAPABILITIES_REQUIRED')
    validation = validated(root, cfg, 'registration', expiry)
    need(cfg == verify_config(root, cfg['projectId'], cfg['sourceCommit']), 'BINDING_DRIFT')
    return dict(**pinned, capabilities=caps, describe=desc, validate=validation)


def approved(args, root, cfg):
    base = production_base()
    row = admission(base,production_anchor(base),args.request_id)
    need(time.time() < row['validUntil'], 'EXPIRED')
    need(digest(row) == args.approval_digest and row['root'] == str(root)
         and row['projectId'] == args.project and row['sourceCommit'] == args.source
         and row['controllerDigest'] == identity() and row['configDigest'] == digest(cfg), 'ADMISSION_DRIFT')
    return row


def check_observations(frozen, cfg):
    # Recovery consumes the original responses and never repeats discovery.
    need({'capabilities','describe','validate'} <= frozen.keys(), 'UNCONFIRMED_ADMISSION')
    for action, payload in (('describe',{}), ('validate',INTENT)):
        observation = frozen[action]
        original = observation['request']
        expected = request(cfg,'registration',action,payload)
        expected['operationId'] = original['operationId']
        need(original == expected and check_response(original,observation['response'])['status'] == 'PASS',
             'UNCONFIRMED_ADMISSION')
    caps = frozen['capabilities']
    facts = frozen['validate']['response']['result']
    need(isinstance(caps,list) and len(caps) == len(set(caps)) and REQUIRED <= set(caps) <= ACTIONS
         and caps == frozen['describe']['response']['result']['capabilities']
         and facts.get('valid') is True and facts.get('sourceCommit') == cfg['sourceCommit']
         and facts.get('inputs') == cfg['inputs'], 'UNCONFIRMED_ADMISSION')


def admit(home, args):
    need(home == production_base()/'registry', 'PRODUCTION_HOME_REQUIRED')
    root = directory(args.root)
    need(not overlap(root,production_base()), 'OVERLAPPING_ROOTS')
    key = identifier(args.request_id)
    with locked(home), locked(root):
        cfg = verify_config(root,args.project,args.source)
        row = approved(args,root,cfg)
        with registry(home,writer=True) as history:
            need(not history.pending or (history.pending == key and args.recover),
                 'ADMISSION_RECOVERY_REQUIRED')
            folder = history.bindings/key
            if key in history.successes:
                with closing(Ledger(folder,args.project,False,reader=True)) as db:
                    db.authorize(db.grant)
                    binding = db.binding()
                    sequence = history.successes[key][0]
            else:
                history.lineage(row)
                if row['previous']:
                    with closing(Ledger(history.bindings/row['previous'],args.project,False,reader=True)) as old:
                        need(not old.unresolved() and not old.db.execute(
                            'SELECT 1 FROM client_requests WHERE response IS NULL LIMIT 1').fetchone(),
                            'RECONCILE_REQUIRED')
                if not history.pending:
                    need(not args.recover and not os.path.lexists(root/'.evopilot/ledger.json'),
                         'ADMISSION_INTENT_REQUIRED' if args.recover else 'ROOT_ALREADY_BOUND')
                    pinned = dict(config=cfg, root=str(root), controller=identity(),
                                  admission=row, validUntil=row['validUntil'])
                    history.prepare(key,pinned)
                    frozen = observe(root,cfg,pinned)
                    approved(args,root,cfg)
                    history.observed(key,frozen)
                frozen = history.intents[key]
                check_observations(frozen,cfg)
                folder.mkdir(mode=0o700,exist_ok=True)
                with closing(Ledger(directory(folder),args.project,True)) as db:
                    binding = db.binding()
                    if not binding:
                        pending = db.pending()
                        if pending:
                            need(pending == dict(frozen,ledgerId=pending['ledgerId']), 'REGISTRATION_DRIFT')
                        else:
                            db.check_root(root,None)
                        db.register(pending or frozen)
                        binding = db.binding()
                    need(not db.pending() and not db.db.execute('SELECT 1 FROM runs LIMIT 1').fetchone()
                         and not db.db.execute('SELECT 1 FROM client_requests LIMIT 1').fetchone(),
                         'UNKNOWN_HISTORY')
                    db.check_root(root,binding)
                    db.check_grant(db.grant,db.db.execute('SELECT grantHash FROM registration').fetchone()[0])
                    for path in (root/'.evopilot',db.folder,folder,history.bindings):
                        flush_directory(path)
                    approved(args,root,verify_config(root,args.project,args.source))
                    sequence = history.complete(key,binding)
        return dict(state='REGISTERED',mode=cfg['mode'],requestId=key,sequence=sequence,
                    approvalDigest=digest(row),bindingDigest=digest(binding),protectionDigest=protection(binding))


def freeze(db, binding, run):
    root, cfg = Path(binding['root']), binding['config']
    need(not os.path.lexists(root / 'work' / run), 'WORK_ALREADY_EXISTS')
    db.authorize(db.grant)
    proof = validated(root, cfg, run, binding.get('validUntil'))
    db.authorize(db.grant)
    capture = invoke(root, request(cfg, run, 'plan', INTENT), valid_until=binding.get('validUntil'))
    need(capture['response']['status'] == 'PASS', 'PLAN_REJECTED')
    plan = capture['response']['result']
    check_plan(plan, binding['capabilities'])
    if 'admission' in binding:
        need(all(job['action'] not in ('promote','publish') for job in plan['jobs']), 'QUALIFICATION_ONLY')
    state = dict(projectId=cfg['projectId'], sourceCommit=cfg['sourceCommit'], runId=run,
                 bindingDigest=digest(binding), planDigest=digest(plan), plan=plan,
                 completed=0, pending=None, state='READY')
    db.save(state, dict(validate=proof, plan=capture, bindingDigest=state['bindingDigest']))
    return state


def record(db, state, response, observation):
    status = response['status']
    original = state['pending']
    if status == 'PASS' and 'monitor' in state and 'reuse' in response['result']:
        state['reused'] = referenced_jobs(db, state, response['result']['reuse'])
    if status != 'UNKNOWN':
        state['pending'] = None
    if original['action'] == 'cleanup' and 'failedState' in state:
        state['cleanupState'] = status
        if status != 'UNKNOWN':
            status = state['failedState']
    elif status in ('FAIL','BLOCKED') and original['action'] != 'cleanup' and (
            response['result'].get('cleanupRequired') is True):
        # The adapter explicitly requested the frozen cleanup job. Only a new
        # owner resume may dispatch it, and the failed verdict is permanent.
        state.update(failedState=status, cleanupState='REQUIRED')
    elif status == 'PASS':
        state['completed'] += 1
        status = 'PASS' if state['completed'] == len(state['plan']['jobs']) else 'READY'
    state['state'] = status
    db.save(state, observation)


def reconcile(db, state, root, cfg):
    original = state['pending']
    need(state['state'] == 'UNKNOWN' and original, 'NO_PENDING_OPERATION')
    probe = request(cfg, state['runId'], 'reconcile', {'operationId': original['operationId']},
                    state['planDigest'])
    db.authorize(db.grant)
    if 'monitor' in state:
        db.save(state, dict(recovering=original['operationId']))
    try:
        obs = invoke(root, probe, valid_until=db.binding().get('validUntil'))
    except (ValueError, TypeError, OSError, subprocess.SubprocessError, RecursionError):
        if 'monitor' not in state:
            raise
        db.save(state, dict(unconfirmed=original['operationId']))
        return
    facts = obs['response']['result']
    if obs['response']['status'] == 'PASS' and facts.get('state') == 'COMPLETE':
        response = check_response(original, facts['receipt'])
        record(db, state, response, obs)
    else:
        db.save(state, obs)


def run_jobs(db, args, binding, state):
    root, cfg = Path(binding['root']), binding['config']
    cleanup = state.get('cleanupState') == 'REQUIRED'
    while state['state'] == 'READY' or cleanup:
        db.authorize(args.grant)
        need(verify_config(root, args.project, cfg['sourceCommit']) == cfg and
             identity() == binding['controller'], 'BINDING_DRIFT')
        db.authorize(args.grant)
        job = state['plan']['jobs'][-1 if cleanup else state['completed']]
        if 'admission' in binding:
            need(job['action'] not in ('promote','publish'), 'QUALIFICATION_ONLY')
        if cleanup:
            need(job['action'] == 'cleanup', 'REQUIRED_STAGE')
            state['cleanupState'] = 'UNKNOWN'
        req = request(cfg, args.run, job['action'], INTENT, state['planDigest'], job)
        # A crash after this commit may have produced an effect. Never send this job twice.
        state.update(state='UNKNOWN', pending=req)
        db.save(state, dict(dispatch=req))
        try:
            obs = invoke(root, req, valid_until=binding.get('validUntil'))
        except (ValueError, TypeError, OSError, subprocess.SubprocessError, RecursionError):
            db.save(state, dict(unconfirmed=req['operationId']))
            break
        record(db, state, obs['response'], obs)
        if args.step or cleanup or state['state'] != 'READY':
            break


def task(db, args):
    db.authorize(args.grant)
    binding = db.binding()
    cfg = binding['config']
    root = Path(binding['root'])
    identifier(args.run)
    state = db.read(args.run)
    need(state or args.action == 'start', 'RUN_REQUIRED')
    if state:
        need(state['bindingDigest'] == digest(binding) and state['planDigest'] == digest(state['plan']),
             'RUN_DRIFT')
    extra = {}
    if args.action == 'memory':
        # A consistent projection may not combine events from two job snapshots.
        db.db.execute('BEGIN')
        try:
            db.authorize(args.grant)
            need(db.read(args.run) == state, 'RUN_DRIFT')
            result = db.memory_view(state)
            db.authorize(args.grant)
            return dict(summary(state), memory=result)
        finally:
            db.db.rollback()
    if args.action == 'evidence':
        extra.update(events=db.events(args.run), registration=binding)
    elif args.action != 'status' and not (args.action == 'start' and state):
        need(binding['controller'] == identity() and
             cfg == verify_config(root, args.project, cfg['sourceCommit']), 'BINDING_DRIFT')
        with locked(root):
            if args.action == 'reconcile':
                reconcile(db, state, root, cfg)
            else:
                if not state or state['state'] == 'READY' or state.get('cleanupState') == 'REQUIRED':
                    need(not db.unresolved(), 'RECONCILE_REQUIRED')
                state = state or freeze(db, binding, args.run)
                run_jobs(db, args, binding, state)
    return dict(summary(state), **extra)


def authenticate(db, args):
    owner = db.authorize(args.grant)
    binding = db.binding()
    cfg = binding['config']
    params = client_params(args, binding)
    need(binding['controller'] == identity() and
         cfg == verify_config(Path(binding['root']), args.project, cfg['sourceCommit']), 'BINDING_DRIFT')
    return owner, args.request_id, params


def wait_for_receipt(home, args):
    # Losers never acquire a writer lock or start a job, even after the owner exits.
    deadline = time.monotonic() + 30
    with closing(Ledger(home, args.project, False, reader=True)) as db:
        key = authenticate(db, args)
        while True:
            result = db.lookup(*key)
            if result and (result.get('reason') != 'RECONCILE_REQUIRED' or time.monotonic() >= deadline):
                need(authenticate(db, args) == key, 'BINDING_DRIFT')
                return result
            if not result and time.monotonic() >= deadline:
                raise BlockingIOError()
            time.sleep(.05)


def requested(home, args):
    if getattr(args, 'read_only', False):
        with closing(Ledger(home,args.project,False,reader=True)) as db:
            receipt = db.lookup(*authenticate(db,args))
            if receipt:
                return receipt
            if args.action == 'reconcile':
                state = db.read(args.run)
                need(state, 'RUN_REQUIRED')
                raise ValueError('RECONCILE_REQUIRED' if state['pending'] else 'NO_PENDING_OPERATION')
            raise ValueError('REQUEST_NOT_FOUND')
    acquired = False
    try:
        with locked(home / args.project):
            acquired = True
            with closing(Ledger(home, args.project, False)) as journal:
                key = authenticate(journal, args)
                journal.lookup(*key)  # Reject conflicting IDs before any recovery write.
                journal.recover_claim(key[0])
                result = journal.lookup(*key)
                if result:
                    return result
                state = journal.read(args.run)
                if args.action == 'start':
                    need(not state, 'RUN_ALREADY_EXISTS')
                else:
                    need(state, 'RUN_REQUIRED')
                    if args.action == 'reconcile':
                        need(state['state'] == 'UNKNOWN' and state['pending'], 'NO_PENDING_OPERATION')
                    else:
                        need(state['state'] == 'READY' or state.get('cleanupState') == 'REQUIRED',
                             'RECONCILE_REQUIRED' if state['state'] == 'UNKNOWN' else 'TERMINAL')
                if args.action != 'reconcile':
                    need(not journal.unresolved(), 'RECONCILE_REQUIRED')
            with closing(Ledger(home, args.project, False)) as db:
                need(authenticate(db, args) == key, 'BINDING_DRIFT')
                receipt = db.claim(*key, args.run)
                # A hard interruption is settled from the journal by the next owner.
                try:
                    result = task(db, args)
                except (ValueError, KeyError, TypeError, OSError, sqlite3.Error,
                        subprocess.SubprocessError, RuntimeError, OverflowError) as exc:
                    reason = str(exc) if type(exc) is ValueError and re.fullmatch('[A-Z_]+',str(exc)) else 'INVALID_OR_UNAVAILABLE'
                    state = db.read(args.run)
                    if state and state['state'] == 'UNKNOWN':
                        db.save(state, dict(unconfirmed=state['pending']['operationId']))
                        result = dict(state='UNKNOWN', reason='RECONCILE_REQUIRED')
                    else:
                        result = dict(state='BLOCKED', reason=reason)
                result.update(requestId=args.request_id, paramsDigest=key[2], receiptId=receipt)
                db.settle(receipt, result)
                return result
    except BlockingIOError:
        if acquired:
            raise
        return wait_for_receipt(home, args)


def main(args):
    identifier(args.project)
    home = directory(args.home)
    if args.action == 'admit':
        return admit(home,args)
    if overlap(home,production_base()):
        domain = production_base()/'registry'
        need(home.parent == domain/'bindings' and args.action in (*TASKS,'revoke'), 'PRODUCTION_HOME_REQUIRED')
        with locked(domain,reader=True):
            with registry(domain) as history:
                need(history.latest.get(args.project) == home.name and
                     (not history.pending or args.action == 'revoke'), 'INACTIVE_ADMISSION')
            return dispatch(home,args)
    return dispatch(home,args)


def dispatch(home,args):
    action = args.action
    if getattr(args, 'request_id', None) is not None:
        return requested(home, args)
    if (getattr(args, 'entry', None) is not None or getattr(args, 'protection_digest', None) is not None
            or getattr(args, 'read_only', False)):
        raise ValueError('REQUEST_ID_REQUIRED')
    if action in (*SETUP, 'register'):
        root = directory(args.root)
        need(not overlap(root,production_base()), 'OVERLAPPING_ROOTS')
        need(root != home and home not in root.parents and root not in home.parents, 'OVERLAPPING_ROOTS')
        if action in SETUP:
            with locked(root):
                if action in ('rollback','migrate','bind'):
                    need(not os.path.lexists(root / '.evopilot/ledger.json'), 'REGISTERED_CONFIGURATION')
                    if os.path.lexists(home / args.project / 'journal.sqlite3'):
                        with closing(Ledger(home, args.project, False)) as db:
                            need(not db.binding() and not db.pending(), 'REGISTERED_CONFIGURATION')
                return init(root, args.project, args.source, args.input, action)
    with closing(Ledger(home, args.project, action == 'register', reader=action in ('status','evidence','memory'))) as db:
        if action in ('status','evidence','memory'):
            return task(db, args)
        with locked(db.folder):
            if action == 'register':
                with locked(root):
                    result = register(db, args, root)
                    if args.valid_until is not None:
                        result.update(protectionDigest=protection(db.binding()))
                    return result
            if action == 'revoke':
                db.revoke()
                return dict(state='REVOKED')
            need('validUntil' not in (db.binding() or {}), 'REQUEST_ID_REQUIRED')
            return task(db, args)


def cli():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(required=True, dest='action')
    for action in (*SETUP, 'register', 'admit', *TASKS, 'revoke'):
        cmd = commands.add_parser(action, allow_abbrev=False)
        cmd.add_argument('--home', required=True, type=Path)
        cmd.add_argument('--project', required=True)
        if action in (*SETUP, 'register', 'admit'):
            cmd.add_argument('--root', required=True, type=Path)
            cmd.add_argument('--source', required=True)
        if action in (*SETUP, 'register'):
            cmd.add_argument('--input', action='append', default=[])
        if action == 'admit':
            cmd.add_argument('--request-id', required=True)
            cmd.add_argument('--approval-digest', required=True)
            cmd.add_argument('--recover', action='store_true')
        if action == 'register':
            cmd.add_argument('--valid-until', type=int, help='protected registration expiry, Unix seconds')
        if action in ('start','resume','reconcile'):
            cmd.add_argument('--read-only', action='store_true')
            cmd.add_argument('--request-id')
            cmd.add_argument('--entry', choices=('ci','project'))
            cmd.add_argument('--protection-digest')
        if action in TASKS:
            cmd.add_argument('--run', required=True)
            cmd.add_argument('--grant', required=True, type=Path)
        if action in ('start','resume'):
            cmd.add_argument('--step', action='store_true')
    args = parser.parse_args()
    try:
        result = main(args)
    except BlockingIOError:
        result = dict(state='BLOCKED', reason='BUSY')
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, subprocess.SubprocessError,
            RuntimeError, OverflowError) as exc:
        reason = str(exc) if type(exc) is ValueError and re.fullmatch('[A-Z_]+',str(exc)) else 'INVALID_OR_UNAVAILABLE'
        result = dict(state='BLOCKED', reason=reason)
    print(canonical(dict(result, releaseAuthorized=False)).decode())
    return int(result.get('state') in ('FAIL','BLOCKED','UNKNOWN'))


if __name__ == '__main__':
    sys.exit(cli())
