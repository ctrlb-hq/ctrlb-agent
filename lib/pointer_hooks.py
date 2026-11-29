"""Local result witnesses shared by the Claude Code and Codex hooks."""
import json
import os
import re
import signal
import shlex
import subprocess
import time

import common
import model_call_guard
import run_settings
from hooks_shared import _deny
from paths import key

FILE_HASH_RE = re.compile(r'[0-9a-f]{64}')
HELPER_S = 1.5
HUMAN_ONLY_COMMANDS = {
    'ctrlb': (('plan', 'approve'), ('workflow', 'approve'), ('workflow', 'resolve')),
    'ctrlb-workflow': (('approve',), ('resolve',)),
}


class PointerCheckError(Exception):
    """A failed check of a gated claim that must refuse the tool call."""


def tool_name(inp):
    tool = inp.get('tool_name') or ''
    return next((tool[len(p):] for p in common.CTRLB_TOOL_PREFIXES if tool.startswith(p)), '')


def needs_helper(kind):
    return kind in ('file', 'git_commit')


def approval(inp):
    """Refuse human-only CLI commands, including wrappers and shell -c."""
    args = inp.get('tool_input')
    command = args.get('command') if isinstance(args, dict) else args
    if not isinstance(command, (str, list)):
        return None
    if isinstance(command, list):
        command = shlex.join(command)
    if _approves(command):
        return _deny('CtrlB Relay: approval and resolution must come from a person. Review the plan or workflow '
                     'and run ctrlb plan approve, ctrlb workflow approve or ctrlb workflow resolve in your own terminal.')
    return None


def _approves(command, depth=0):
    if depth > 8:
        return False
    try:
        # Share the shell tokenizer: it preserves quoted literals and substitutions separately.
        tokens = model_call_guard.lex(model_call_guard.drop_heredocs(command).replace('\\\n', ''))
    except ValueError:
        return False
    words = [t[1] for t in tokens]
    if any(_approves(inner, depth + 1) for t in tokens for inner in t[2]):
        return True
    start = True
    skip = 0
    for i, (kind, word, _) in enumerate(tokens):
        if skip:
            skip -= 1
            continue
        if kind == 'sep':
            start = True
            continue
        if not start:
            continue
        prog = os.path.basename(word)
        if prog in HUMAN_ONLY_COMMANDS:
            if any(tuple(words[i + 1:i + 1 + len(subcommand)]) == subcommand
                   for subcommand in HUMAN_ONLY_COMMANDS[prog]):
                return True
        elif prog in ('sh', 'bash', 'zsh', 'dash'):
            for k in range(i + 1, len(words) - 1):
                if words[k].startswith('-') and 'c' in words[k][1:]:
                    if _approves(words[k + 1], depth + 1):
                        return True
                    break
        # Prefixes keep the next word in command position; their arguments are skipped until the program.
        elif model_call_guard.ASSIGN_RE.match(word) or word in model_call_guard.RESERVED:
            continue
        elif prog in ('env', 'timeout', 'gtimeout', 'command', 'exec', 'nohup', 'time', 'setsid'):
            continue
        elif word in ('-u', '--unset', '-C', '--chdir', '-k', '--kill-after', '-s', '--signal'):
            skip = 1
            continue
        elif word.startswith('-') or prog[:1].isdigit():
            continue
        start = False
    return False


def _helper(args, cwd, deadline):
    binary = common.ctrlb_binary()
    if not binary:
        raise ValueError('helper is absent')
    process = subprocess.Popen([binary, 'pointer'] + args, cwd=cwd or None, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        stdout, stderr = process.communicate(timeout=max(0.01, deadline - time.monotonic()))
    except BaseException:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise
    if process.returncode:
        raise ValueError(stderr.strip()[:300] or 'helper failed')
    result = json.loads(stdout)
    if not isinstance(result, dict):
        raise ValueError('helper returned no object')
    return result


def failure(error):
    return _deny('CtrlB Relay: pointer check failed; call was not sent. Install or update ctrlb, '
                 'repair any unreadable result and retry. ' + str(error)[:300])


def on_error(inp, error):
    args = inp.get('tool_input')
    local = (tool_name(inp) == 'done' and isinstance(args, dict)
             and any(isinstance(p, dict) and needs_helper(p.get('kind')) for p in args.get('results') or []))
    return failure(error) if local or isinstance(error, PointerCheckError) else None


def prepare_done(cfg, inp, run):
    args = inp.get('tool_input')
    if not isinstance(args, dict):
        return None
    updated = args
    if args.get('next'):
        try:
            listing = common.get_run_part(cfg, args.get('run_id') or run, 'tasks', timeout=0.5)
            updated = run_settings.claim_input(args, inp.get('cwd'), listing, None)
        except Exception:
            pass
    if not args.get('results'):
        if updated == args:
            return None
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow',
                                      'updatedInput': updated}}
    deadline = time.monotonic() + HELPER_S
    results = []
    try:
        for pointer in args['results']:
            pointer = dict(pointer)
            if needs_helper(pointer.get('kind')):
                made = _helper(['make', pointer['kind'], pointer['place']], inp.get('cwd'), deadline)
                pattern = FILE_HASH_RE if pointer['kind'] == 'file' else common.COMMIT_ID_RE
                if (made.get('kind') != pointer['kind'] or made.get('place') != pointer['place']
                        or not pattern.fullmatch(str(made.get('check_value') or ''))
                        or made.get('witnessed') is not True):
                    raise ValueError('helper returned an invalid pointer')
                pointer.update(check_value=made['check_value'], witnessed=True)
            else:
                pointer['witnessed'] = False
            results.append(pointer)
    except BaseException as e:
        return failure(e)
    return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow',
                                  'updatedInput': dict(updated, results=results)}}


def prepare_claim(cfg, inp, run):
    args = inp.get('tool_input')
    if not isinstance(args, dict) or (not args.get('next') and not args.get('resource')):
        return None
    run = args.get('run_id') or run
    try:
        listing = common.get_run_part(cfg, run, 'tasks', timeout=0.5)
        task = next((t for t in listing.get('tasks', []) if isinstance(t, dict)
                     and args.get('resource') and key(args['resource'], args.get('cwd') or inp.get('cwd') or '')[0] == t.get('key')), None)
    except BaseException as e:
        # The server gates tasks too. Never forward an unchecked caller receipt when the read failed.
        return failure(e) if 'pointer_check' in args else None
    updated = run_settings.claim_input(args, inp.get('cwd'), listing, task)
    gated = not args.get('next') and task and (task.get('pointer_gated') or any(p.get('witnessed')
                     for producer in task.get('needed_results') or [] for p in producer.get('results') or []))
    if not gated:
        if updated == args:
            return None
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow',
                                      'updatedInput': updated}}
    try:
        receipt = _helper(['check', run, task['name']], inp.get('cwd'), time.monotonic() + 1.0)
        expected = dict(workspace=listing.get('workspace'), run_id=run, task=task['name'],
                        round=task.get('round'), needed_results=task.get('needed_results') or [])
        if task.get('registration_row_id'):
            expected['registration_row_id'] = task['registration_row_id']
        if not expected['workspace'] or not expected['round'] or receipt != expected:
            raise ValueError('helper returned a receipt for another task, round or pointer set')
        return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow',
                                      'updatedInput': dict(updated, pointer_check=receipt)}}
    except BaseException as e:
        raise PointerCheckError(str(e)) from e
