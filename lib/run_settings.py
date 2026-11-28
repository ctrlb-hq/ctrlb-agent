"""Agent rules carried by a Relay run."""
import re
import subprocess

import common


def remember(run, listing):
    try:
        settings = (listing.get('run') or {}).get('settings')
        common.RunState(run, '*', 'run-settings').change(lambda d: d.update(settings=settings))
    except Exception as e:
        common.log('run settings cache: ' + type(e).__name__)


def session_context(cfg, run, agent):
    if not cfg.get('run'):
        return ''
    try:
        saved = common.RunState(run, '*', 'run-settings').read()
        if 'settings' in saved:
            settings = saved['settings'] or {}
        else:
            listing = common.RunState(run, agent, 'record').read().get('tasks') or {}
            settings = (listing.get('run') or {}).get('settings') or {}
        rule = settings.get('branch_rule')
        if rule not in ('one branch', 'one branch per task'):
            return ''
        text = 'Run branch rule: ' + rule + '.'
        if settings.get('base_branch'):
            text += ' Base branch: ' + str(settings['base_branch']) + '.'
        return text
    except Exception as e:
        common.log('run settings: ' + type(e).__name__)
        return ''


def claim_input(args, cwd, listing, task):
    settings = (listing.get('run') or {}).get('settings') or {}
    if not settings.get('results_in_git') or (task and task.get('held_by')):
        return args
    try:
        result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=args.get('cwd') or cwd or None,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=0.5)
        commit = result.stdout.strip()
        if result.returncode == 0 and re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit):
            return dict(args, claim_commit=commit)
    except (OSError, subprocess.SubprocessError):
        pass
    return args
