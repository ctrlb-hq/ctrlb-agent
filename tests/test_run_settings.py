"""Run settings through both hook entry points. Run: python3 -I tests/test_run_settings.py."""
import copy
import http.server
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_tests as fixtures


class RunSettingsHooks(unittest.TestCase):
    def setUp(self):
        self.top = Path(fixtures.WORK) / 'run-settings'
        shutil.rmtree(self.top, ignore_errors=True)
        self.top.mkdir(parents=True)
        self.listing = dict(tasks=[], run=dict(settings=dict(branch_rule='one branch per task',
                                                           base_branch='main', results_in_git=True)))
        self.reads = []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                owner.reads.append(self.path)
                raw = json.dumps(owner.listing if self.path.split('?')[0].endswith('/tasks') else {}).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.env = fixtures.base_env('http://127.0.0.1:' + str(self.server.server_port), str(self.top / 'home'),
                                     CTRLB_RUN='garden-run', CTRLB_AGENT='gardener',
                                     GIT_CEILING_DIRECTORIES=str(self.top.parent))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        shutil.rmtree(self.top, ignore_errors=True)

    def call(self, script, mode, args=None, cwd=None, source='startup', tool='mcp__ctrlb__claim'):
        inp = copy.deepcopy(fixtures.load('hooks/claude.json')['session_start'])
        inp.update(cwd=str(cwd or self.top), transcript_path='', source=source,
                   hook_event_name='SessionStart' if mode == 'session-start' else 'PreToolUse')
        if args is not None:
            inp.update(tool_name=tool, tool_input=args)
        p, _ = fixtures.hook(mode, inp, self.env, script=script)
        self.assertEqual(p.returncode, 0, p.stderr)
        return fixtures.out_of(p)

    def test_session_start_names_branch_rule(self):
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            self.reads.clear()
            out = self.call(script, 'session-start')
            text = out.get('additionalContext', '')
            self.assertIn('Run branch rule: one branch per task', text)
            self.assertIn('Base branch: main', text)
            self.assertEqual(sum(p.split('?')[0].endswith('/tasks') for p in self.reads), 1)
            self.reads.clear()
            compact = self.call(script, 'session-start', source='compact').get('additionalContext', '')
            self.assertIn('Run branch rule: one branch per task', compact)
            self.assertEqual(self.reads, [])

    def make_repo(self):
        repo = self.top / 'garden'
        repo.mkdir()
        for args in (['init', '-q'], ['-c', 'user.name=Gardener', '-c', 'user.email=gardener@example.test',
                                     'commit', '-q', '--allow-empty', '-m', 'Plant garden']):
            subprocess.run(['git'] + args, cwd=repo, check=True, capture_output=True, timeout=5)
        return repo, subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True, timeout=5).strip()

    def test_first_claim_adds_checkout_head(self):
        repo, head = self.make_repo()
        (repo / 'plants.txt').write_text('unfinished garden\n')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for args in (dict(resource='watering'), dict(next=True), dict(resource='watering', reopen=True)):
                with self.subTest(script=script, args=args):
                    out = self.call(script, 'pre-tool', args, repo)
                    self.assertEqual(out.get('updatedInput'), dict(args, claim_commit=head))
        self.assertEqual((repo / 'plants.txt').read_text(), 'unfinished garden\n')
        self.assertEqual(subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=repo, text=True, timeout=5).strip(), head)

    def test_done_next_adds_checkout_head(self):
        repo, head = self.make_repo()
        self.listing['tasks'] = [dict(name='watering', key='name:watering', held_by='gardener')]
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for extra in ({}, dict(results=[dict(kind='small_fact', check_value='ready')])):
                args = dict(resource='watering', next=True, **extra)
                expected = dict(args, claim_commit=head)
                if extra:
                    expected['results'] = [dict(kind='small_fact', check_value='ready', witnessed=False)]
                with self.subTest(script=script, args=args):
                    out = self.call(script, 'pre-tool', args, repo, tool='mcp__ctrlb__done')
                    self.assertEqual(out.get('updatedInput'), expected)

    def test_done_commit_only_for_next_in_git_results_run(self):
        repo, _ = self.make_repo()
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            args = dict(resource='watering', next=True)
            self.listing = dict(tasks=[], run=dict(settings=dict(results_in_git=True)))
            self.assertEqual(self.call(script, 'pre-tool', args, tool='mcp__ctrlb__done'), {})
            self.assertEqual(self.call(script, 'pre-tool', dict(resource='watering'), repo,
                                       tool='mcp__ctrlb__done'), {})
            for settings in (None, {}, dict(branch_rule='one branch'), dict(results_in_git=False)):
                self.listing = dict(tasks=[], run=dict(settings=settings))
                self.assertEqual(self.call(script, 'pre-tool', args, repo, tool='mcp__ctrlb__done'), {})
            self.listing = dict(tasks=[])
            self.assertEqual(self.call(script, 'pre-tool', args, repo, tool='mcp__ctrlb__done'), {})

    def test_done_commit_survives_evidence_witness(self):
        repo, head = self.make_repo()
        inp = copy.deepcopy(fixtures.load('hooks/claude.json')['session_start'])
        inp.update(tool_name='Bash', tool_input=dict(command='python3 -m unittest'),
                   tool_response=dict(stdout='OK\n', stderr=''), hook_event_name='PostToolUse',
                   cwd=str(repo), transcript_path='')
        fixtures.hook('post-tool', inp, self.env)
        args = dict(resource='watering', next=True,
                    evidence=dict(command='python3 -m unittest', exit_code=0))
        out = self.call(fixtures.HOOK, 'pre-tool', args, repo, tool='mcp__ctrlb__done')
        self.assertEqual(out.get('updatedInput'), dict(args, claim_commit=head, witnessed=True))
        args['evidence']['command'] = 'python3 -m unittest missing'
        self.assertEqual(self.call(fixtures.HOOK, 'pre-tool', args, repo,
                                   tool='mcp__ctrlb__done').get('permissionDecision'), 'deny')

    def test_no_settings_or_no_checkout_keeps_claim_unchanged(self):
        repo, _ = self.make_repo()
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            self.assertEqual(self.call(script, 'pre-tool', dict(resource='watering')), {})
            for settings in (None, {}, dict(branch_rule='one branch'), dict(results_in_git=False)):
                self.listing = dict(tasks=[], run=dict(settings=settings))
                self.assertEqual(self.call(script, 'pre-tool', dict(resource='watering'), repo), {})
            self.listing = dict(tasks=[])
            text = self.call(script, 'session-start').get('additionalContext', '')
            self.assertNotIn('Run branch rule:', text)
            self.assertNotIn('Base branch:', text)
        self.listing = dict(tasks=[], run=dict(settings=dict(results_in_git=True)))
        empty = self.top / 'empty'
        empty.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=empty, check=True, capture_output=True, timeout=5)
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            self.assertEqual(self.call(script, 'pre-tool', dict(next=True), empty), {})

    def test_renewal_and_takeover_keep_claim_input(self):
        repo, _ = self.make_repo()
        self.listing['tasks'] = [dict(name='watering', key='name:watering', state='held', held_by='gardener')]
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for args in (dict(resource='watering'), dict(resource='watering', takeover=True)):
                self.assertEqual(self.call(script, 'pre-tool', args, repo), {})

    def gated_claim_inputs(self, task_registration, receipt_registration):
        receipt = dict(workspace='garden', run_id='garden-run', task='watering', round=1,
                       needed_results=[dict(task='soil', key='name:soil', round=0,
                                            results=[dict(kind='file', place='soil.json', check_value='abc', witnessed=True)])])
        task = dict(name='watering', key='name:watering', round=1,
                    pointer_gated=True, needed_results=receipt['needed_results'])
        if task_registration is not None:
            task['registration_row_id'] = task_registration
        if receipt_registration is not None:
            receipt['registration_row_id'] = receipt_registration
        self.listing.update(workspace='garden', tasks=[task])
        binary = self.top / 'ctrlb'
        binary.write_text('#!' + sys.executable + '\nimport json\nprint(' + repr(json.dumps(receipt)) + ')\n')
        binary.chmod(0o700)
        self.env['CTRLB_BIN'] = str(binary)
        return receipt

    def test_gated_claim_preserves_registration_receipt_and_commit(self):
        repo, head = self.make_repo()
        receipt = self.gated_claim_inputs('garden-registration', 'garden-registration')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for flags in ({}, dict(takeover=True), dict(reopen=True)):
                with self.subTest(script=script, flags=flags):
                    args = dict(resource='watering', pointer_check={'workspace': 'caller-value'}, **flags)
                    out = self.call(script, 'pre-tool', args, repo)
                    self.assertEqual(out.get('permissionDecision'), 'allow')
                    self.assertEqual(out.get('updatedInput'), dict(args, claim_commit=head, pointer_check=receipt))

    def test_gated_claim_refuses_another_registration(self):
        self.gated_claim_inputs('garden-registration', 'older-registration')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for flags in ({}, dict(takeover=True), dict(reopen=True)):
                with self.subTest(script=script, flags=flags):
                    out = self.call(script, 'pre-tool', dict(resource='watering', **flags))
                    self.assertEqual(out.get('permissionDecision'), 'deny')
                    self.assertNotIn('updatedInput', out)

    def test_gated_claim_refuses_missing_registration(self):
        self.gated_claim_inputs('garden-registration', None)
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for flags in ({}, dict(takeover=True), dict(reopen=True)):
                with self.subTest(script=script, flags=flags):
                    out = self.call(script, 'pre-tool', dict(resource='watering', **flags))
                    self.assertEqual(out.get('permissionDecision'), 'deny')
                    self.assertNotIn('updatedInput', out)

    def test_gated_claim_refuses_unexpected_registration(self):
        self.gated_claim_inputs(None, 'garden-registration')
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            for flags in ({}, dict(takeover=True), dict(reopen=True)):
                with self.subTest(script=script, flags=flags):
                    out = self.call(script, 'pre-tool', dict(resource='watering', **flags))
                    self.assertEqual(out.get('permissionDecision'), 'deny')
                    self.assertNotIn('updatedInput', out)

    def test_gated_claim_preserves_receipt_and_commit(self):
        repo, head = self.make_repo()
        receipt = dict(workspace='garden', run_id='garden-run', task='watering', round=1,
                       needed_results=[dict(task='soil', key='name:soil', round=1,
                                            results=[dict(kind='file', place='soil.json', check_value='abc', witnessed=True)])])
        self.listing.update(workspace='garden', tasks=[dict(name='watering', key='name:watering', round=1,
                                                          pointer_gated=True, needed_results=receipt['needed_results'])])
        binary = self.top / 'ctrlb'
        binary.write_text('#!' + sys.executable + '\nimport json\nprint(' + repr(json.dumps(receipt)) + ')\n')
        binary.chmod(0o700)
        self.env['CTRLB_BIN'] = str(binary)
        for script in (fixtures.HOOK, fixtures.CODEX_HOOK):
            args = dict(resource='watering')
            out = self.call(script, 'pre-tool', args, repo)
            self.assertEqual(out.get('updatedInput'), dict(args, claim_commit=head, pointer_check=receipt))


if __name__ == '__main__':
    unittest.main()
