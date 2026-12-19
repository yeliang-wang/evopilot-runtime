#!/usr/bin/env -S python3 -IB
"""Deterministic isolated project pipeline controller. No publication authority."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from project_protocol import (ACTIONS, REQUIRED, canonical, check_plan, check_response, digest,
                              directory, fingerprint, identifier, init, invoke, need, request, source_pins, verify_config)
from project_store import Ledger, locked

SETUP = ('scan', 'init', 'bind', 'migrate', 'rollback')
TASKS = ('start', 'resume', 'status', 'reconcile', 'evidence')
INTENT = {'intent': 'qualification'}


def identity():
    return digest({name: fingerprint(HERE / (name+'.py')) for name in
                   ('project', 'project_store', 'project_protocol')})


def validated(root, cfg, run):
    observed = invoke(root, request(cfg, run, 'validate', INTENT))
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
    if existing:
        need(all(existing[k] == v for k,v in pinned.items()), 'BINDING_DRIFT')
        db.authorize(db.grant)
        return dict(state='UNCHANGED', mode=cfg['mode'])
    if pending:
        need(all(pending[k] == v for k,v in pinned.items()), 'BINDING_DRIFT')
        db.register(pending)
        return dict(state='REGISTERED', mode=cfg['mode'], capabilities=pending['capabilities'])
    db.check_root(root, None)
    desc = invoke(root, request(cfg, 'registration', 'describe', {}))
    caps = desc['response']['result'].get('capabilities')
    need(desc['response']['status'] == 'PASS' and isinstance(caps, list) and
         len(caps) == len(set(caps)) and REQUIRED <= set(caps) <= ACTIONS, 'CAPABILITIES_REQUIRED')
    validation = validated(root, cfg, 'registration')
    need(cfg == verify_config(root, args.project, args.source), 'BINDING_DRIFT')
    db.register(dict(**pinned, capabilities=caps, describe=desc, validate=validation))
    return dict(state='REGISTERED', mode=cfg['mode'], capabilities=caps)


def freeze(db, binding, run):
    root, cfg = Path(binding['root']), binding['config']
    need(not os.path.lexists(root / 'work' / run), 'WORK_ALREADY_EXISTS')
    proof = validated(root, cfg, run)
    capture = invoke(root, request(cfg, run, 'plan', INTENT))
    need(capture['response']['status'] == 'PASS', 'PLAN_REJECTED')
    plan = capture['response']['result']
    check_plan(plan, binding['capabilities'])
    state = dict(projectId=cfg['projectId'], sourceCommit=cfg['sourceCommit'], runId=run,
                 bindingDigest=digest(binding), planDigest=digest(plan), plan=plan,
                 completed=0, pending=None, state='READY')
    db.save(state, dict(validate=proof, plan=capture, bindingDigest=state['bindingDigest']))
    return state


def record(db, state, response, observation):
    status = response['status']
    original = state['pending']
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
    obs = invoke(root, probe)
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
        job = state['plan']['jobs'][-1 if cleanup else state['completed']]
        if cleanup:
            need(job['action'] == 'cleanup', 'REQUIRED_STAGE')
            state['cleanupState'] = 'UNKNOWN'
        req = request(cfg, args.run, job['action'], INTENT, state['planDigest'], job)
        # A crash after this commit may have produced an effect. Never send this job twice.
        state.update(state='UNKNOWN', pending=req)
        db.save(state, dict(dispatch=req))
        try:
            obs = invoke(root, req)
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
    pending = state['pending']
    if 'cleanupState' in state:
        extra['cleanupState'] = state['cleanupState']
    return dict(state=state['state'], runId=args.run, planDigest=state['planDigest'],
                completed=state['completed'], total=len(state['plan']['jobs']),
                operationId=pending['operationId'] if pending else None, **extra)


def main(args):
    identifier(args.project)
    home = directory(args.home)
    action = args.action
    if action in (*SETUP, 'register'):
        root = directory(args.root)
        need(root != home and home not in root.parents and root not in home.parents, 'OVERLAPPING_ROOTS')
        if action in SETUP:
            with locked(root):
                if action in ('rollback','migrate','bind'):
                    need(not os.path.lexists(root / '.evopilot/ledger.json'), 'REGISTERED_CONFIGURATION')
                    if os.path.lexists(home / args.project / 'journal.sqlite3'):
                        with closing(Ledger(home, args.project, False)) as db:
                            need(not db.binding() and not db.pending(), 'REGISTERED_CONFIGURATION')
                return init(root, args.project, args.source, args.input, action)
    with closing(Ledger(home, args.project, action == 'register')) as db:
        if action in ('status','evidence'):
            return task(db, args)
        with locked(db.folder):
            if action == 'register':
                with locked(root):
                    return register(db, args, root)
            if action == 'revoke':
                db.revoke()
                return dict(state='REVOKED')
            return task(db, args)


def cli():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(required=True, dest='action')
    for action in (*SETUP, 'register', *TASKS, 'revoke'):
        cmd = commands.add_parser(action, allow_abbrev=False)
        cmd.add_argument('--home', required=True, type=Path)
        cmd.add_argument('--project', required=True)
        if action in (*SETUP, 'register'):
            cmd.add_argument('--root', required=True, type=Path)
            cmd.add_argument('--source', required=True)
            cmd.add_argument('--input', action='append', default=[])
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
