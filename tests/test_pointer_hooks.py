"""Pointer hooks at the stdin/stdout boundary. Run: python3 -I tests/test_pointer_hooks.py."""
import copy
import json
from pathlib import Path
import shutil
import sys
import re
import subprocess
import unittest
import threading
import http.server

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_tests as fixtures

HUMAN_COMMAND_CASES = ('ctrlb plan approve garden 1', 'ctrlb workflow approve garden watering',
                       'ctrlb workflow resolve garden watering --ok',
                       'ctrlb-workflow approve garden watering', 'ctrlb-workflow resolve garden watering --ok')
SHELL_COMMAND_PREFIXES = ('bash --norc -c', 'bash --noprofile --norc -c', 'bash -lc',
                          'bash -o pipefail -c', 'sh -ec', 'zsh -ic', 'bash --rcfile x -c',
                          'bash --init-file x -c', 'bash --login --posix -c',
                          'bash +o pipefail -c', 'dash -c', 'ksh -c')


class PointerHooks(unittest.TestCase):
    def setUp(self):
        self.top = Path(fixtures.WORK) / 'pointer-hooks'
        shutil.rmtree(self.top, ignore_errors=True)
        self.top.mkdir(parents=True)
        self.binary = self.top / 'ctrlb'
        self.binary.write_text('#!' + sys.executable + '\nimport json, sys\n'
                               'assert sys.argv[1:3] == ["pointer", "make"]\n'
                               'print(json.dumps(dict(kind=sys.argv[3], place=sys.argv[4], '
                               'check_value=("a" * 40 if sys.argv[3] == "git_commit" else '
                               '"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"), '
                               'witnessed=True)))\n')
        self.binary.chmod(0o700)
        self.env = fixtures.base_env('http://127.0.0.1:1', str(self.top / 'home'),
                                     CTRLB_RUN='garden-run', CTRLB_AGENT='gardener', CTRLB_BIN=str(self.binary))

    def call(self, script, tool, args, mode='pre-tool'):
        inp = copy.deepcopy(fixtures.load('hooks/codex.json' if script == fixtures.CODEX_HOOK else 'hooks/claude.json'))
        inp = inp['pre_tool_patch'] if script == fixtures.CODEX_HOOK else inp['session_start']
        inp.update(tool_name=tool, tool_input=args, hook_event_name='PreToolUse', cwd=str(self.top), transcript_path='')
        p, _ = fixtures.hook(mode, inp, self.env, script=script)
        self.assertEqual(p.returncode, 0, p.stderr)
        return fixtures.out_of(p)

    def test_done_file_pointer_comes_from_helper(self):
        args = dict(resource='watering', results=[dict(what='schedule', kind='file', place='schedule.json',
                                                     check_value='agent-value', witnessed=True)], next=True)
        expected = copy.deepcopy(args)
        expected['results'][0]['check_value'] = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            with self.subTest(script=script):
                out = self.call(script, 'mcp__ctrlb__done', args)
                self.assertEqual(out.get('updatedInput'), expected)
                self.assertEqual(out.get('permissionDecision'), 'allow')

    def test_gated_claim_gets_fresh_receipt(self):
        receipt = dict(workspace='garden', run_id='garden-run', task='watering', round=2,
                       needed_results=[dict(task='build', key='name:build', round=1,
                                            results=[dict(kind='file', place='schedule.json',
                                                          check_value='abc', witnessed=True)])])
        self.binary.write_text('#!' + sys.executable + '\nimport json, sys\n'
                               'assert sys.argv[1:] == ["pointer", "check", "garden-run", "watering"]\n'
                               'print(' + repr(json.dumps(receipt)) + ')\n')
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                raw = json.dumps(dict(workspace='garden', tasks=[dict(name='watering', key='name:watering',
                                     round=2, pointer_gated=True, needed_results=receipt['needed_results'])])).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def log_message(self, *args):
                pass
        server = fixtures.StubHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.env['CTRLB_URL'] = 'http://127.0.0.1:' + str(server.server_port)
        try:
            for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
                for flags in ({}, dict(takeover=True), dict(reopen=True)):
                    args = dict(resource='watering', pointer_check={'workspace': 'agent-value'}, **flags)
                    out = self.call(script, 'mcp__ctrlb__claim', args)
                    self.assertEqual(out.get('updatedInput'), dict(args, pointer_check=receipt))
                for body in ('raise SystemExit("file has another hash")', 'print("not json")',
                             'import time; time.sleep(10)',
                             'print(' + repr(json.dumps(dict(receipt, round=1))) + ')'):
                    self.binary.write_text('#!' + sys.executable + '\n' + body + '\n')
                    out = self.call(script, 'mcp__ctrlb__claim', dict(resource='watering', pointer_check=receipt))
                    self.assertEqual(out.get('permissionDecision'), 'deny')
                    self.assertIn('Install or update ctrlb', out.get('permissionDecisionReason', ''))
                self.binary.write_text('#!' + sys.executable + '\nprint(' + repr(json.dumps(receipt)) + ')\n')
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_approval_commands_are_refused(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in ('ctrlb plan approve garden 1', 'ctrlb workflow approve garden step',
                            'timeout 5s ctrlb plan approve garden 1',
                            'env CTRLB_RUN=garden /usr/bin/ctrlb workflow approve garden step',
                            'sh -c "ctrlb plan approve garden 1"',
                            'if ctrlb plan approve garden 1; then true; fi',
                            'env -u UNUSED ctrlb plan approve garden 1',
                            'echo "$(ctrlb workflow approve garden step)"'):
                with self.subTest(script=script, command=command):
                    out = self.call(script, 'Bash', dict(command=command), mode='pre-approve')
                    self.assertEqual(out.get('permissionDecision'), 'deny')
                    self.assertIn('terminal', out.get('permissionDecisionReason', ''))

    def test_workflow_resolution_requires_a_person(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in ('ctrlb workflow resolve garden watering --ok',
                            'timeout 5s ctrlb workflow resolve garden watering --retry',
                            'env CTRLB_RUN=garden /usr/bin/ctrlb workflow resolve garden watering --failed',
                            'sh -c "ctrlb workflow resolve garden watering --ok"',
                            'if ctrlb workflow resolve garden watering --ok; then true; fi',
                            'env -u UNUSED ctrlb workflow resolve garden watering --ok',
                            'echo "$(ctrlb workflow resolve garden watering --ok)"',
                            'echo `ctrlb workflow resolve garden watering --ok`'):
                with self.subTest(script=script, command=command):
                    out = self.call(script, 'Bash', dict(command=command), mode='pre-approve')
                    self.assertEqual(out.get('permissionDecision'), 'deny')
                    self.assertIn('terminal', out.get('permissionDecisionReason', ''))
            for command in ('ctrlb workflow status garden', 'ctrlb workflow start --plan garden --version 1',
                            'ctrlb workflow cancel garden', "echo 'ctrlb workflow resolve garden watering --ok'"):
                with self.subTest(script=script, command=command):
                    self.assertEqual(self.call(script, 'Bash', dict(command=command), mode='pre-approve'), {})

    def test_human_commands_are_refused_for_both_programs(self):
        commands = ('ctrlb plan approve garden 1',
                    'ctrlb workflow approve garden watering',
                    'ctrlb workflow resolve garden watering --ok',
                    'ctrlb-workflow approve garden watering',
                    'ctrlb-workflow resolve garden watering --ok')
        forms = ('{}', './bin/{}', '/usr/local/bin/{}',
                 'timeout 5s {}', 'command {}',
                 'env CTRLB_RUN=garden /usr/local/bin/{}',
                 'env -u UNUSED ./bin/{}', 'CTRLB_RUN=garden {}',
                 'sh -c "{}"', 'if {}; then true; fi',
                 'true && {}', 'echo "$({})"', 'echo `{}`')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in commands:
                for form in forms:
                    wrapped = form.format(command)
                    with self.subTest(script=script, command=wrapped):
                        out = self.call(script, 'Bash', dict(command=wrapped), mode='pre-approve')
                        self.assertEqual(out.get('permissionDecision'), 'deny')
                        self.assertIn('terminal', out.get('permissionDecisionReason', ''))

    def test_exec_options_preserve_human_command_position(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in HUMAN_COMMAND_CASES:
                for prefix in ('exec -a display ', 'exec -c -l -a display ', 'exec -cl -a display -- '):
                    with self.subTest(script=script, command=prefix + command):
                        out = self.call(script, 'Bash', dict(command=prefix + command), mode='pre-approve')
                        self.assertEqual(out.get('permissionDecision'), 'deny')

    def test_shell_options_preserve_human_command_string(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in HUMAN_COMMAND_CASES:
                for prefix in SHELL_COMMAND_PREFIXES:
                    wrapped = prefix + ' "' + command + '"'
                    with self.subTest(script=script, command=wrapped):
                        out = self.call(script, 'Bash', dict(command=wrapped), mode='pre-approve')
                        self.assertEqual(out.get('permissionDecision'), 'deny')

    def test_shell_options_keep_allowed_commands_and_literals(self):
        commands = ('ctrlb plan show garden', 'ctrlb workflow status garden',
                    'ctrlb workflow start --plan garden --version 1', 'ctrlb workflow cancel garden',
                    'ctrlb-workflow status garden', 'ctrlb-workflow start --plan garden --version 1',
                    'ctrlb-workflow cancel garden', "echo 'ctrlb workflow resolve garden watering --ok'",
                    "printf '%s' 'ctrlb-workflow approve garden watering'")
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in commands:
                for prefix in SHELL_COMMAND_PREFIXES:
                    wrapped = prefix + ' "' + command + '"'
                    with self.subTest(script=script, command=wrapped):
                        self.assertEqual(self.call(script, 'Bash', dict(command=wrapped), mode='pre-approve'), {})
            for command in ('bash -- script -c "ctrlb plan approve garden 1"',
                            'bash script -c "ctrlb-workflow resolve garden watering --ok"',
                            'bash --rcfile "-c" script "ctrlb plan approve garden 1"',
                            'bash --init-file "-ic" script "ctrlb-workflow approve garden watering"'):
                with self.subTest(script=script, command=command):
                    self.assertEqual(self.call(script, 'Bash', dict(command=command), mode='pre-approve'), {})

    def test_redirections_preserve_human_command_position(self):
        forms = ('</dev/tty {}', '2>/dev/null {}', '>out {}', '2> /dev/null {}',
                 '<<< "input text" {}', '{} >out', 'CTRLB_RUN=garden 3<>state {}',
                 'env 2>out -u UNUSED {}', 'exec -a 2>out display {}',
                 '{} 2>&1', '<&0 {}', '&>out {}')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in HUMAN_COMMAND_CASES:
                program, args = command.split(' ', 1)
                for wrapped in [form.format(command) for form in forms] + [program + ' >out ' + args]:
                    with self.subTest(script=script, command=wrapped):
                        out = self.call(script, 'Bash', dict(command=wrapped), mode='pre-approve')
                        self.assertEqual(out.get('permissionDecision'), 'deny')

    def test_wrapper_operands_preserve_human_command_position(self):
        prefixes = ('env -i -u UNUSED CTRLB_RUN=garden ', 'env --unset=UNUSED ',
                    'timeout --foreground -k 2s -s TERM 5s ', 'timeout -k2s 5s ',
                    'nohup -- ', 'nice -n 5 ', 'nice --adjustment=5 ', 'command -p ',
                    'sudo -n -u gardener -g staff ', 'sudo --user=gardener ',
                    'time -p ', '/usr/bin/time -f "%e" -o timing ',
                    'stdbuf -o L -e0 ', 'setsid -f ',
                    'xargs -0 -n 1 -P 2 ', 'xargs --max-args=1 --replace={} ',
                    'CTRLB_RUN=garden env -u UNUSED nice -n 5 exec -a display ')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in HUMAN_COMMAND_CASES:
                for prefix in prefixes:
                    with self.subTest(script=script, command=prefix + command):
                        out = self.call(script, 'Bash', dict(command=prefix + command), mode='pre-approve')
                        self.assertEqual(out.get('permissionDecision'), 'deny')

    def test_wrapped_allowed_commands_and_quoted_arguments_are_allowed(self):
        commands = ('ctrlb plan show garden', 'ctrlb workflow status garden',
                    'ctrlb workflow start --plan garden --version 1', 'ctrlb workflow cancel garden',
                    'ctrlb-workflow status garden', 'ctrlb-workflow start --plan garden --version 1',
                    'ctrlb-workflow cancel garden', 'echo "ctrlb workflow resolve"',
                    'printf "%s" "ctrlb-workflow approve"')
        forms = ('exec -a display {}', '</dev/tty {}', '{} >out',
                 'env -i -u UNUSED NAME=value {}', 'timeout -k 2s 5s {}', 'nohup -- {}',
                 'nice -n 5 {}', 'command -p {}', 'sudo -n -u gardener {}',
                 'time -f "%e" {}', 'stdbuf -oL {}', 'setsid -f {}', 'xargs -n1 {}')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in commands:
                for form in forms:
                    wrapped = form.format(command)
                    with self.subTest(script=script, command=wrapped):
                        self.assertEqual(self.call(script, 'Bash', dict(command=wrapped), mode='pre-approve'), {})
            for command in ('echo ctrlb workflow resolve', 'echo exec -a display ctrlb-workflow resolve',
                            'echo hello >ctrlb-workflow resolve',
                            'exec -a ctrlb-workflow echo resolve', 'env -u ctrlb-workflow echo resolve',
                            'time -o ctrlb-workflow echo resolve', 'xargs -I ctrlb-workflow echo resolve',
                            'command -pv ctrlb-workflow resolve', 'command -V ctrlb plan approve'):
                with self.subTest(script=script, command=command):
                    self.assertEqual(self.call(script, 'Bash', dict(command=command), mode='pre-approve'), {})

    def test_xargs_optional_operands_preserve_human_command_position(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for command in HUMAN_COMMAND_CASES:
                for prefix in ('xargs --replace ', 'xargs --eof ', 'xargs --max-lines ',
                               'xargs -i ', 'xargs -l ', 'xargs -eSTOP -n1 ',
                               'xargs -eSTOP ', 'xargs -iitemn '):
                    with self.subTest(script=script, command=prefix + command):
                        out = self.call(script, 'Bash', dict(command=prefix + command), mode='pre-approve')
                        self.assertEqual(out.get('permissionDecision'), 'deny')

    def test_workflow_decisions_require_a_person_for_every_action(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for program in ('ctrlb workflow', 'ctrlb-workflow'):
                for action in ('approve', 'approve garden watering --yes',
                               'approve garden watering --no', 'resolve',
                               'resolve garden watering --ok', 'resolve garden watering --retry',
                               'resolve garden watering --failed',
                               'resolve garden watering --retry-from planting'):
                    command = program + ' ' + action
                    with self.subTest(script=script, command=command):
                        for value in (command, command.split()):
                            out = self.call(script, 'Bash', dict(command=value), mode='pre-approve')
                            self.assertEqual(out.get('permissionDecision'), 'deny')

    def test_other_workflow_commands_and_literal_text_are_allowed(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for program in ('ctrlb', 'ctrlb workflow', 'ctrlb-workflow'):
                for action in ('status', 'start', 'cancel', 'serve'):
                    command = program + ' ' + action
                    for form in ('{}', '/usr/local/bin/{}', 'timeout 5s ./bin/{}',
                                 'env CTRLB_RUN=garden {}', 'CTRLB_RUN=garden {}',
                                 'sh -c "{}"', 'if {}; then true; fi', 'echo "$({})"'):
                        wrapped = form.format(command)
                        with self.subTest(script=script, command=wrapped):
                            self.assertEqual(self.call(script, 'Bash', dict(command=wrapped), mode='pre-approve'), {})
                for action in ('approve', 'resolve'):
                    command = program + ' ' + action + ' garden watering'
                    for form in ("echo '{}'", 'printf "%s" "{}"', 'sh -c "echo \'{}\'"'):
                        literal = form.format(command)
                        with self.subTest(script=script, command=literal):
                            self.assertEqual(self.call(script, 'Bash', dict(command=literal), mode='pre-approve'), {})

    def test_done_refuses_unusable_helpers(self):
        args = dict(resource='watering', results=[dict(kind='file', place='schedule.json', witnessed=True)])
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for body in ('raise SystemExit(1)', 'print("not json")',
                         'print(\'{"kind":"file","place":"schedule.json","check_value":"bad","witnessed":true}\')',
                         'import time; time.sleep(10)'):
                with self.subTest(script=script, body=body):
                    self.binary.write_text('#!' + sys.executable + '\n' + body + '\n')
                    out = self.call(script, 'mcp__ctrlb__done', args)
                    self.assertEqual(out.get('permissionDecision'), 'deny')
                    self.assertIn('Install or update ctrlb', out.get('permissionDecisionReason', ''))
            self.binary.unlink()
            self.env['PATH'] = str(self.top)
            out = self.call(script, 'mcp__ctrlb__done', args)
            self.assertEqual(out.get('permissionDecision'), 'deny')
            self.binary.touch(mode=0o700)

    def test_commit_and_nonlocal_results(self):
        args = dict(resource='watering', results=[dict(what='checkout', kind='git_commit', place='clone with spaces',
                                                     check_value='agent-value'),
                                                dict(kind='small_fact', check_value='ready', witnessed=True)])
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            out = self.call(script, 'mcp__plugin_ctrlb-agent_ctrlb__done', args)
            self.assertEqual(out.get('updatedInput'), dict(args, results=[
                dict(what='checkout', kind='git_commit', place='clone with spaces', check_value='a' * 40, witnessed=True),
                dict(kind='small_fact', check_value='ready', witnessed=False)]))

    def test_calls_without_pointers_are_unchanged(self):
        self.binary.unlink()
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for tool, args in (('mcp__ctrlb__done', dict(resource='watering', next=True)),
                               ('mcp__ctrlb__claim', dict(next=True)),
                               ('mcp__ctrlb__claim', dict(resource='watering')),
                               ('mcp__other__done', dict(results=[dict(kind='file', place='missing')]))):
                self.assertEqual(self.call(script, tool, args), {})
            for command in ('ctrlb plan show garden', 'ctrlb workflow status garden',
                            "echo 'ctrlb plan approve garden 1'", 'printf ctrlb plan approve'):
                self.assertEqual(self.call(script, 'Bash', dict(command=command), mode='pre-approve'), {})

    def test_installed_hooks_cover_claim_done_and_approval(self):
        plugin = Path(fixtures.ROOT) / 'plugin'
        manifest = json.loads((plugin / '.claude-plugin' / 'plugin.json').read_text())
        groups = json.loads((plugin / 'hooks' / 'hooks.json').read_text())['hooks']['PreToolUse']
        extra = manifest.get('hooks')
        if extra:
            groups += json.loads((plugin / extra).read_text())['hooks']['PreToolUse']
        for prefix in ('mcp__ctrlb__', 'mcp__plugin_ctrlb-agent_ctrlb__'):
            for name in ('claim', 'done'):
                self.assertTrue(any(re.search(g['matcher'], prefix + name) for g in groups))
        self.assertTrue(any(re.search(g['matcher'], 'Bash') and any(h['command'].endswith(' pre-approve')
                            for h in g['hooks']) for g in groups))

        if not fixtures.can_validate_toml():
            return
        p = subprocess.run([sys.executable, '-I', fixtures.INSTALL, '--mcp-url', self.env['CTRLB_URL'] + '/mcp',
                            '--config', str(self.top / 'config.toml')], capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        text = (self.top / 'config.toml').read_text()
        groups = [dict(matcher=json.loads(block.split('matcher = ', 1)[1].splitlines()[0]),
                       hooks=[dict(command=json.JSONDecoder().raw_decode(block.split('command = ', 1)[1])[0])])
                  for block in text.split('[[hooks.PreToolUse]]')[1:]]
        for name in ('mcp__ctrlb__claim', 'mcp__ctrlb__done'):
            self.assertTrue(any(re.search(g['matcher'], name) and any(h['command'].endswith(' pre-tool')
                                for h in g['hooks']) for g in groups))
        self.assertTrue(any(re.search(g['matcher'], 'Bash') and any(h['command'].endswith(' pre-approve')
                            for h in g['hooks']) for g in groups))

    def test_done_witness_keeps_pointer_values(self):
        inp = copy.deepcopy(fixtures.load('hooks/claude.json')['session_start'])
        inp.update(tool_name='Bash', tool_input=dict(command='python3 -m unittest'),
                   tool_response=dict(stdout='OK\n', stderr=''), hook_event_name='PostToolUse',
                   cwd=str(self.top), transcript_path='')
        fixtures.hook('post-tool', inp, self.env)
        args = dict(resource='watering', evidence=dict(command='python3 -m unittest', exit_code=0),
                    results=[dict(kind='file', place='schedule.json')])
        out = self.call(fixtures.HOOK, 'mcp__ctrlb__done', args)
        self.assertEqual(out.get('permissionDecision'), 'allow')
        self.assertTrue(out['updatedInput']['witnessed'])
        self.assertEqual(out['updatedInput']['results'], [dict(kind='file', place='schedule.json', witnessed=True,
                         check_value='ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')])
        args['evidence']['command'] = 'python3 -m unittest missing'
        self.assertEqual(self.call(fixtures.HOOK, 'mcp__ctrlb__done', args).get('permissionDecision'), 'deny')


if __name__ == '__main__':
    unittest.main()
