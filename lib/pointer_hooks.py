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
# Options with required operands; other wrapper options consume only their own word.
WRAPPER_VALUE_OPTIONS = {
    'env': ('-u', '--unset', '-C', '--chdir'),
    'exec': ('-a',),
    'timeout': ('-k', '--kill-after', '-s', '--signal'),
    'gtimeout': ('-k', '--kill-after', '-s', '--signal'),
    'nohup': (),
    'nice': ('-n', '--adjustment'),
    'command': (),
    'sudo': ('-u', '--user', '-g', '--group', '-h', '--host', '-p', '--prompt',
             '-C', '--close-from', '-T', '--command-timeout', '-R', '--chroot',
             '-D', '--chdir', '-r', '--role', '-t', '--type', '-U', '--other-user'),
    'time': ('-f', '--format', '-o', '--output'),
    'stdbuf': ('-i', '--input', '-o', '--output', '-e', '--error'),
    'setsid': (),
    'xargs': ('-a', '--arg-file', '-d', '--delimiter', '-E', '-I', '-L',
              '-n', '--max-args', '-P', '--max-procs', '-s', '--max-chars'),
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
    if any(_approves(inner, depth + 1) for t in tokens for inner in t[2]):
        return True
    # Redirects are not command arguments, wherever they occur in a simple command.
    command_tokens = []
    target = False
    for token in tokens:
        kind, word, _ = token
        if target and kind != 'sep':
            target = False
            continue
        target = kind == 'word' and bool(model_call_guard.REDIRECT_RE.fullmatch(word))
        if not target:
            command_tokens.append(token)
    tokens = command_tokens
    words = []
    for kind, word, _ in tokens:
        if kind == 'sep':
            if _command_approves(words, depth):
                return True
            words = []
        else:
            words.append(word)
    return _command_approves(words, depth)


def _command_approves(words, depth):
    """Find the program after assignments and each wrapper's options and operands."""
    i = 0
    while i < len(words):
        word = words[i]
        prog = os.path.basename(word)
        if prog in HUMAN_ONLY_COMMANDS:
            return any(tuple(words[i + 1:i + 1 + len(subcommand)]) == subcommand
                       for subcommand in HUMAN_ONLY_COMMANDS[prog])
        if prog in ('sh', 'bash', 'zsh', 'dash', 'ksh'):
            i += 1
            while i < len(words):
                option = words[i]
                i += 1
                if option in ('-', '--') or not option.startswith(('-', '+')):
                    break  # A script name or end of options is not a command string.
                if option.startswith('--'):
                    if option in ('--rcfile', '--init-file'):
                        i += 1
                elif option in ('-o', '+o'):
                    i += 1
                elif option.startswith('-') and 'c' in option[1:]:
                    return i < len(words) and _approves(words[i], depth + 1)
            return False
        if model_call_guard.ASSIGN_RE.match(word) or word in model_call_guard.RESERVED:
            i += 1
            continue
        if prog in WRAPPER_VALUE_OPTIONS:
            i = _after_wrapper(words, i + 1, prog)
            if prog in ('timeout', 'gtimeout'):
                i += 1  # duration, after the wrapper's options
            continue
        return False
    return False


def _after_wrapper(words, i, wrapper):
    value_options = WRAPPER_VALUE_OPTIONS[wrapper]
    while i < len(words) and words[i].startswith('-') and words[i] != '-':
        option = words[i]
        i += 1
        if option == '--':
            break
        if option.startswith('--'):
            if option in value_options:
                i += 1
        else:
            if wrapper == 'command' and any(flag in option[1:] for flag in 'vV'):
                return len(words)  # command -v/-V looks up names without running them.
            # In a short-option group, an operand uses the rest of the word or the next word.
            for k, flag in enumerate(option[1:], 2):
                if wrapper == 'xargs' and flag in 'eil':
                    break  # Optional operands must be attached, never the following word.
                if '-' + flag in value_options:
                    if k == len(option):
                        i += 1
                    break
    return i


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
