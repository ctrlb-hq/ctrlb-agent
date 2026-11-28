"""Every ctrlb-agent hook for Claude Code. Usage: hook.py <session-start|subagent-start|flush|upload|session-end|pre-tool|
pre-agent|pre-bash|pre-approve|post-tool|post-tool-failure>, with the hook's JSON on stdin. Errors go to
~/.ctrlb/hooks.log and the hook exits 0. pre-tool gives up after two seconds; edit errors fail open, pointer errors deny;
pre-agent (a sub-agent spawn registers a task) never prints anything and gives up after three. pre-bash (guardModelCalls)
reads only the command text, calls nothing and fails open. session-start also finds the agent that started this session
from its shell, if any, and leaves this session's marks for the agents it starts (lib/spawn.py). A session started for
one task (CTRLB_LAUNCH, lib/launch.py) gets the one-task rule or the descendant rule, and post-tool writes its claim's
result. docs/relay-hooks.md lists each hook's event, fields, output and time budget."""
import json, os, signal, sys, time
sys.dont_write_bytecode = True
_HERE = os.path.dirname(os.path.abspath(__file__))
for _lib in (os.path.join(_HERE, '..', 'lib'), os.path.join(_HERE, '..', '..', 'lib')):
    if os.path.isfile(os.path.join(_lib, 'common.py')):
        sys.path.insert(0, _lib)
        break
import model_call_guard  # noqa: E402
if __name__ == '__main__' and sys.argv[1:2] == ['pre-bash'] and model_call_guard.off_before_load():
    sys.exit(0)         # pre-bash runs before every Bash call: with guardModelCalls off, stop before loading the rest
import common, launch, pointer_hooks, relay_hooks, rows_claude, run_settings, spawn  # noqa: E402
from hooks_shared import (CHECK_S, RECALL, SUBAGENT, RELAY, relay_text, launch_text, start_context, spawned_text, decide, starters, record_tokens, _tool_answer, _tool_error,  # noqa: E402
                          bash_result, evidence_hint, is_test_command, record_test, record_bash, record_edit, record_note,
                          mark_relay, handoff_text, witness, _deny)
from paths import edit_paths as normalise_edit_paths  # noqa: E402

SYNC_S, ASYNC_S = 5, 90
# SessionEnd hooks share a 1.5 s budget (a plugin hook's own timeout does not raise it): the open handoff goes first and
# gives up after HANDOFF_S, so the transcript flush still gets the rest.
HANDOFF_S = 0.8
DONE_TOOLS = ('mcp__ctrlb__done', 'mcp__plugin_ctrlb-agent_ctrlb__done')
# The CtrlB server's tool names: a server added by hand (mcp__ctrlb__<tool>) or the plugin's (mcp__plugin_ctrlb-agent_ctrlb__<tool>).
CTRLB_TOOL_PREFIXES = ('mcp__ctrlb__', 'mcp__plugin_ctrlb-agent_ctrlb__')
AGENT_TOOLS = ('Agent', 'Task')         # the sub-agent tool (Task is its earlier name)
AGENT_ALARM_S = relay_hooks.REGISTER_S + 0.5


def upload(cfg, inp, budget):
    deadline = time.time() + budget
    paths = [inp['agent_transcript_path']] if inp.get('agent_transcript_path') else rows_claude.session_files(inp.get('transcript_path'))
    total = dict(rows=0, lines=0, redacted=0)
    for p in paths:
        if time.time() > deadline:
            break
        try:
            c = rows_claude.upload_file(cfg, p, deadline)
            for k in total:
                total[k] += c[k]
        except Exception as e:
            common.log(f"upload {os.path.basename(p)}: {type(e).__name__}: {str(e)[:200]}")
    if total['rows'] or total['redacted']:
        common.log(f"{inp.get('hook_event_name', '?')} {inp.get('session_id', '')}: {total}")


def _who(cfg, inp):
    sid = inp.get('session_id') or ''
    return common.run_id(cfg, sid), common.agent_name(cfg, sid, inp.get('agent_id') or ''), sid


def session_end(cfg, inp, deadline=None):
    """On SessionEnd (a normal end, SIGTERM or SIGINT; never SIGKILL) hand off every hold the agent
    still has, in one write: each task openly (to nobody) with a text built from this session's record, each path
    and slot released. Sent only in a relay run (CTRLB_RUN set, or a ctrlb relay tool was called in this session).
    CtrlB unreachable or answering an error: nothing is written (a takeover covers the rest)."""
    if common.relay_off(cfg):
        return None
    run, agent, sid = _who(cfg, inp)
    if not run or not agent:
        return None
    rec = common.SessionRecord(run, agent).get(sid)
    if not cfg.get('run') and not rec.get('relay'):
        return None
    try:
        last = common.LastTest(run, agent).get()
    except Exception:
        last = None
    text = handoff_text(rec, last)
    remaining = min(HANDOFF_S, deadline - time.monotonic()) if deadline is not None else HANDOFF_S
    if remaining <= 0:
        return None
    try:
        ans = common.handoff_all(cfg, run, agent, text, inp.get('cwd') or '', timeout=remaining)
    except Exception as e:
        common.log(f"session-end handoff {run}/{agent}: {type(e).__name__}: {str(e)[:200]}")
        return None
    common.log(f"session-end handoff {run}/{agent}: handed={ans.get('handed')} released={ans.get('released')}")
    return ans


def pre_tool(cfg, inp):
    """Check file holds on an edit; witness evidence on a done call. Returns the hook output, or None for no output
    (allowed, off, or nothing to check)."""
    if common.relay_off(cfg):
        return None
    if (inp.get('tool_name') or '') in DONE_TOOLS:
        run, agent, sid = _who(cfg, inp)
        prepared = pointer_hooks.prepare_done(inp)
        if prepared and prepared['hookSpecificOutput'].get('permissionDecision') == 'deny':
            return prepared
        args = prepared['hookSpecificOutput']['updatedInput'] if prepared else inp.get('tool_input')
        witnessed = witness(common.SessionRecord(run, agent).get(sid), args)
        if prepared and witnessed and witnessed['hookSpecificOutput'].get('updatedInput'):
            witnessed['hookSpecificOutput']['updatedInput']['results'] = args['results']
        return witnessed or prepared
    if pointer_hooks.tool_name(inp) == 'claim':
        return pointer_hooks.prepare_claim(cfg, inp, _who(cfg, inp)[0])
    if cfg['enforce'] == 'off':
        return None
    paths = rows_claude.edit_paths(inp.get('tool_name'), inp.get('tool_input'))
    if not paths:
        return None
    run, agent, sid = _who(cfg, inp)
    cwd = inp.get('cwd') or ''
    slots = relay_hooks.slot_paths(cfg, paths, cwd)
    if slots and relay_hooks.in_relay(cfg, run, agent, sid):
        # an autoSlots file is claimed as slot:<path> with the file before the edit. Only a definite
        # answer that another agent holds it denies; an error or no answer in time lets the edit go ahead unchecked.
        try:
            denied, _ = relay_hooks.claim_slots(cfg, run, agent, slots, cwd)
        except BaseException as e:
            common.log(f"auto slot fail open {run}/{agent}: {type(e).__name__}: {str(e)[:200]}")
            return None
        if denied:
            return _deny(denied)
        paths = [p for p in normalise_edit_paths(paths, cwd) if p not in slots]
        if not paths:
            return None
    # Who started this agent is looked up only after CtrlB's check found a conflict, to choose the words (decide).
    return decide(cfg, run, agent, paths, cwd,
                  lambda: starters(sid, run, common.agent_name(cfg, sid) if inp.get('agent_id') else ''))


def pre_agent(cfg, inp):
    """A sub-agent spawn registers a task (and a contract), in a relay run. Prints nothing: the spawn
    goes ahead as it was asked for, whatever CtrlB answers."""
    if common.relay_off(cfg) or (inp.get('tool_name') or '') not in AGENT_TOOLS:
        return None
    run, agent, sid = _who(cfg, inp)
    if not relay_hooks.in_relay(cfg, run, agent, sid):
        return None
    if launch.current():      # a session started for one task: its subagents work for it and take no task
        return None
    return relay_hooks.register_spawn(cfg, run, agent, inp.get('tool_input'), inp.get('cwd') or '')


def pre_bash(cfg, inp):
    """guardModelCalls: refuse a Bash command that starts a model CLI without a time limit. Local: reads only the
    command, calls nothing."""
    if not model_call_guard.enabled(cfg) or (inp.get('tool_name') or '') != 'Bash':
        return None
    reason = model_call_guard.check(cfg, (inp.get('tool_input') or {}).get('command'))
    if reason:
        common.log(f"pre-bash: model CLI call refused ({reason.split('`')[1]})")
        return _deny(reason)
    return None


def post_tool(cfg, inp):
    """After a ctrlb claim, handoff, release or done, keep the agent's hold tokens for the pre-tool check.
    After a test-looking Bash command, remember it, its exit code and last output line; after a done (or
    a finished release) refused for evidence, return the context that quotes that command so the agent can call done
    with it. Returns the hook output, or None (nothing printed)."""
    if common.relay_off(cfg):
        return None
    tool = inp.get('tool_name') or ''
    args = inp.get('tool_input') if isinstance(inp.get('tool_input'), dict) else {}
    own_run, own_agent, sid = _who(cfg, inp)
    if tool == 'Bash':
        # every command, with its exit code and last output line, for the done witness.
        failed = inp.get('hook_event_name') == 'PostToolUseFailure' or 'error' in inp and 'tool_response' not in inp
        code, line = bash_result(inp.get('error') if failed else inp.get('tool_response'))
        record_bash(own_run, own_agent, sid, args.get('command'), code, line)
        if is_test_command(args.get('command')):
            record_test(own_run, own_agent, args['command'], code, line)
        return None
    if tool in rows_claude.EDIT_TOOLS:
        cwd = inp.get('cwd') or ''
        paths = rows_claude.edit_paths(tool, args)
        failed = inp.get('hook_event_name') == 'PostToolUseFailure'
        if not failed:
            record_edit(own_run, own_agent, sid, normalise_edit_paths(paths, cwd))
        if not relay_hooks.in_relay(cfg, own_run, own_agent, sid):
            return None
        slots = relay_hooks.slot_paths(cfg, paths, cwd)
        if slots:
            try:      # the slot the pre-tool hook claimed for this edit is released after it
                relay_hooks.release_slots(cfg, own_run, own_agent, slots, cwd)
            except Exception as e:
                common.log(f"auto slot release {own_run}/{own_agent}: {type(e).__name__}: {str(e)[:200]} (the slot lapses)")
        if not failed:
            for p in paths:   # a small text file under the scratch directories is kept in the record
                try:
                    relay_hooks.post_artifact(cfg, own_run, own_agent, p, inp)
                except Exception as e:
                    common.log(f"artifact: {type(e).__name__}: {str(e)[:200]}")
        return None
    name = _ctrlb_tool(tool)       # another MCP server's post or claim is not a CtrlB call
    if name not in ('post', 'claim', 'handoff', 'release', 'done', 'task', 'brief', 'ask', 'answer', 'contract'):
        return None
    mark_relay(own_run, own_agent, sid)      # in a relay run from now on: whole rule, handoff, agents it starts join
    if name == 'post':
        record_note(own_run, own_agent, sid, args.get('text'))
        return None
    if name not in ('claim', 'handoff', 'release', 'done'):
        return None
    run = args.get('run_id') or own_run
    agent = args.get('agent') or own_agent
    answer = _tool_answer(inp.get('tool_response'))
    record_tokens(run, agent, tool, answer)
    if (name == 'claim' and inp.get('hook_event_name') != 'PostToolUseFailure' and not inp.get('agent_id')
            and not _tool_error(inp.get('tool_response'))):
        # the worker of a launch: its claim of the named task, as answered, for the starter (lib/launch.py)
        info = launch.current()
        if info:
            try:
                launch.record_claim(info, sid, args, answer, own_run, own_agent)
            except Exception as e:
                common.log(f"launch result: {type(e).__name__}: {str(e)[:200]}")
    return evidence_hint(run, agent, answer, inp.get('transcript_path') or '', keys=[(own_run, own_agent)])


def _ctrlb_tool(tool):
    """The CtrlB tool's short name (claim, done, ...) for a CtrlB MCP tool name; '' for any other tool."""
    for prefix in CTRLB_TOOL_PREFIXES:
        if tool.startswith(prefix) and '__' not in tool[len(prefix):]:
            return tool[len(prefix):]
    return ''


def _alarm(*_):
    raise TimeoutError('hook over its budget')


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ''
    if mode in ('pre-tool', 'pre-agent', 'pre-bash'):
        signal.signal(signal.SIGALRM, _alarm)
        signal.setitimer(signal.ITIMER_REAL, AGENT_ALARM_S if mode == 'pre-agent' else CHECK_S)
    try:
        inp = json.load(sys.stdin)
    except Exception:
        inp = {}
    if not isinstance(inp, dict):
        inp = {}
    cfg = common.config()
    if cfg['off']:
        return
    sid = inp.get('session_id') or ''
    out = None
    if mode != 'session-start':
        spawn.apply(cfg, sid)      # a session that joined its parent's run at start keeps that run and agent name
    if mode == 'session-start':
        common.start_local_server(cfg)
        # started from another agent's shell: join its run (cfg changes); and leave marks for the agents this one starts
        started = spawn.session_start(cfg, sid, inp.get('source') or '', transcript=inp.get('transcript_path') or '')
        if common.relay_off(cfg):
            print(json.dumps(start_context(cfg, 'SessionStart', RECALL.format(sid=sid) + spawned_text(started, '', '', ''))))
            return
        run, agent = common.run_id(cfg, sid), common.agent_name(cfg, sid)
        scratch = relay_hooks.make_scratch(cfg, run) or common.scratch_dir(cfg, run)
        info = launch.current()      # started for one task: its worker, or another session of the same launch
        rule = launch_text(info, launch.role(info, sid), run, agent, scratch) if info else ''
        if started.get('joined'):
            text = RECALL.format(sid=sid) + (spawned_text(started, '', '', '') + '\n\n' + rule if rule else
                                             spawned_text(started, run, agent, scratch))
            block = ''
        else:
            in_run = relay_hooks.in_relay(cfg, run, agent, sid)
            text = RECALL.format(sid=sid) + spawned_text(started, '', '', '') + '\n\n' + (rule or relay_text(in_run, run, agent, scratch))
            block = ''
            if in_run:
                try:      # a relay run's session starts with the record
                    block = relay_hooks.session_start_block(cfg, run, agent, inp.get('source') or '')
                except Exception as e:
                    common.log(f"session-start record: {type(e).__name__}: {str(e)[:200]}")
        settings = run_settings.session_context(cfg, run, agent)
        out = start_context(cfg, 'SessionStart', text + ('\n\n' + settings if settings else '') + ('\n\n' + block if block else ''))
    elif mode == 'subagent-start':
        upload(cfg, dict(inp, agent_transcript_path=None), SYNC_S - 1)
        if common.relay_off(cfg):
            print(json.dumps(start_context(cfg, 'SubagentStart', SUBAGENT.format(sid=sid))))
            return
        run = common.run_id(cfg, sid)
        in_run = relay_hooks.in_relay(cfg, run, common.agent_name(cfg, sid), sid)
        sub = common.agent_name(cfg, sid, inp.get('agent_id') or '')
        info = launch.current()      # a subagent is never a launch's worker: it gets the descendant rule
        relay = (launch_text(info, launch.DESCENDANT, run, sub, common.scratch_dir(cfg, run)) if info else
                 relay_text(in_run, run, sub, common.scratch_dir(cfg, run)))
        out = start_context(cfg, 'SubagentStart', SUBAGENT.format(sid=sid) + '\n\n' + relay)
    elif mode == 'flush':
        upload(cfg, inp, SYNC_S)
    elif mode == 'session-end':
        deadline = time.monotonic() + 1.4      # leave room for interpreter shutdown within the host's 1.5 s
        try:
            session_end(cfg, inp, deadline)
        except Exception as e:
            common.log(f"session-end: {type(e).__name__}: {str(e)[:200]}")
        upload(cfg, inp, max(0, deadline - time.monotonic()))
    elif mode == 'upload':
        upload(cfg, inp, ASYNC_S)
    elif mode in ('post-tool', 'post-tool-failure'):
        try:
            out = post_tool(cfg, inp)
        except Exception as e:
            common.log(f"post-tool: {type(e).__name__}: {str(e)[:200]}")
    elif mode == 'pre-approve':
        out = pointer_hooks.approval(inp)
    elif mode == 'pre-tool':
        try:
            out = pre_tool(cfg, inp)
        except BaseException as e:      # edit errors allow; local pointer errors deny
            out = pointer_hooks.on_error(inp, e)
            common.log(f"pre-tool {'pointer refusal' if out else 'fail open'}: {type(e).__name__}: {str(e)[:200]}")
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    elif mode == 'pre-bash':
        try:
            out = pre_bash(cfg, inp)
        except BaseException as e:      # fail open: the command runs
            common.log(f"pre-bash fail open: {type(e).__name__}: {str(e)[:200]}")
            out = None
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    elif mode == 'pre-agent':
        try:
            pre_agent(cfg, inp)
        except BaseException as e:      # the spawn goes ahead; nothing is written
            common.log(f"pre-agent: {type(e).__name__}: {str(e)[:200]}")
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    if out is not None:
        print(json.dumps(out))


if __name__ == '__main__':
    try:
        main()
    except BaseException as e:
        if not isinstance(e, SystemExit):
            common.log(f"hook {sys.argv[1:]}: {type(e).__name__}: {str(e)[:200]}")
    sys.exit(0)
