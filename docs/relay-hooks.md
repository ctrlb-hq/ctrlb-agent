---
title: Relay hooks
description: What each CtrlB Relay hook of the Claude Code plugin and the Codex hooks reads, writes and how long it may take, including the hooks that register spawned sub-agents, keep scratch artefacts, start a session with the record, manage shared-file slots, let an agent started from a shell join its parent's run, and require a time limit on model CLI calls.
slug: relay-hooks
---

# Relay hooks

The plugin's hooks run `python3 -I plugin/hooks/hook.py <mode>` (Codex: `codex/hook.py`) with the hook's JSON on stdin. A hook never fails a session: every error goes to `~/.ctrlb/hooks.log` and the hook exits 0. Edit and session hooks fail open when CtrlB is unavailable. Result pointers require a successful local helper; a helper error refuses that tool call. This page lists, per hook, the event, the input fields it relies on, what it writes and its time budget. The field names and budgets are from the Claude Code hooks reference (code.claude.com/docs/en/hooks.md; sections cited by name below).

## Fields the hooks rely on

From "Common input fields": `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `agent_id` (set when the hook fires inside a sub-agent) and `scratchpad_dir` (the session's scratchpad; absent when the session has none; Claude Code v2.1.257 or later). From the event sections:

| Event | Fields read | Reference section |
|---|---|---|
| SessionStart | `source` (`startup`, `resume`, `clear`, `compact`, `fork`) | SessionStart input |
| PreToolUse | `tool_name`, `tool_input`; for the `Agent` tool `tool_input.prompt`, `tool_input.description` (`subagent_type`, `model` are not used); for `Write` and `Edit` `tool_input.file_path` (always absolute) | PreToolUse input, `##### Agent`, `##### Write`, `##### Edit` |
| PostToolUse | `tool_name`, `tool_input`, `tool_response` (`duration_ms` is not used) | PostToolUse input |
| PostToolUseFailure | `tool_name`, `tool_input`, `error` | PostToolUseFailure input |
| SessionEnd | `reason` (not used: every reason hands off) | SessionEnd input |

Outputs: SessionStart prints `hookSpecificOutput.additionalContext` ("SessionStart decision control"). PreToolUse prints `hookSpecificOutput.permissionDecision` `deny` with `permissionDecisionReason`, or `allow` with `updatedInput`, or `additionalContext` ("PreToolUse decision control"). A hook that prints nothing lets the call go ahead.

Budgets ("Timeouts", SessionStart, SessionEnd): a hook's `timeout` in `hooks.json` cancels it and discards its output; on PreToolUse a timed-out hook does not block the tool call. There is no SessionStart-specific budget beyond the hook's own `timeout`, and Claude's first response waits for SessionStart hooks. SessionEnd hooks share a 1.5 s budget that a plugin's `timeout` does not raise. A hook that leaves work to a background process prints its decision first and redirects that process's stdout and stderr ("Hooks that start a background process"); the artefact poster does both.

## Settings

| Setting | Environment | `~/.ctrlb/config.json` key | Default |
|---|---|---|---|
| `scratchDir` | `CTRLB_SCRATCH_DIR` (`{run}` is replaced by the run id) | `scratchDir` | `~/.ctrlb/relay/<run id>/scratch` (under `CTRLB_HOME`) |
| `autoSlots` | `CTRLB_AUTO_SLOTS` (comma-separated relative paths; empty turns it off) | `autoSlots` (a list) | `["REGISTRY.md"]` |
| `joinSpawned` | `CTRLB_JOIN_SPAWNED` (`0`, `false`, `off` or `no` turns it off) | `joinSpawned` (`true` or `false`) | on |
| `spawnIdleMinutes` | `CTRLB_SPAWN_IDLE_MINUTES` (minutes; `0` turns it off) | `spawnIdleMinutes` (a number) | off (`0`) |
| `guardModelCalls` | `CTRLB_GUARD_MODEL_CALLS` (`1`, `true`, `on` or `yes` turns it on; any other value turns it off) | `guardModelCalls` (`true` or `false`) | off |

A hook "is in a relay run" as the session-end handoff decides it: `CTRLB_RUN` is set, or a ctrlb relay tool was called in this session.

## The hooks

| Hook (mode) | Event, matcher | `timeout` | Runs | CtrlB calls | Fails |
|---|---|---|---|---|---|
| Spawn registers a task (`pre-agent`) | PreToolUse, `Agent\|Task` | 5 s | synchronous, all writes inside 2.5 s (alarm at 3 s) | `POST /ai/relay/{dataset}/runs/{run}/briefs` (task), again for the contract | open: prints nothing, ever; the spawn goes ahead unchanged |
| Artefacts (`post-tool`) | PostToolUse, `Edit\|Write\|MultiEdit\|NotebookEdit\|...` | 5 s | the checks inline, the post detached (10 s) | `POST .../posts` with `key` and `hash` | open: no output; a failed post is retried on the next write |
| Record at session start (`session-start`) | SessionStart | 10 s | synchronous, all reads in parallel inside 3 s | `GET .../tasks`, `GET .../contracts?agent=`, `GET .../peers?kind=note`, `GET .../peers?kind=handoff`, `GET .../artifacts?agent=` | the rule always; a part that did not answer comes from the local cache, or is left out |
| Scratch directory (`session-start`) | SessionStart | 10 s | local | none | — |
| Started agent finds its parent (`session-start`) | SessionStart | 10 s | synchronous; the note inside 1.5 s | `POST .../posts` (one note, only when it joins its parent's run) | open: an error leaves the session as if no agent started it |
| autoSlots claim (`pre-tool`) | PreToolUse, `Edit\|Write\|MultiEdit\|NotebookEdit` | 5 s | synchronous, the claim inside 1.5 s (alarm at 2 s) | `POST .../claims` `{resource: "slot:<path>", paths: [<path>]}` | open: deny only on a definite answer that another agent holds it |
| autoSlots release (`post-tool`, `post-tool-failure`) | PostToolUse and PostToolUseFailure, edit tools | 5 s | synchronous, inside 1 s | `DELETE .../claims` `{resource: "slot:<path>"}` | the slot lapses (a slot's lease is two minutes) |
| Model CLI time limit (`pre-bash`) | PreToolUse, `Bash` | 5 s | synchronous, local (alarm at 2 s) | none | open: a command it cannot read, or an error, lets the command run |
| Session-end handoff (`session-end`) | SessionEnd | 10 s (the 1.5 s budget applies) | synchronous, 0.8 s | `POST .../handoffs` `{all: true, to: ""}` | nothing written |

Every call goes to the CtrlB URL under the agent's key (`Authorization: Bearer`), as every other hook call does.

### Result pointers and approvals

At session start, the hooks read `run.settings` from `GET .../tasks`. When `branch_rule` is set, the session context names the rule and `base_branch`. A run without a branch rule adds no instruction. Before a first claim, including `claim(next=true)`, `done(next=true)` and reopening a finished task, `results_in_git: true` makes the hook read `git rev-parse HEAD` in the claim's working directory and add `claim_commit`. Missing git, an unborn HEAD, a timeout or a directory outside git adds nothing. This lookup changes no files or branches. Renewals and takeovers retain the round's saved commit in Relay.

PreToolUse on `done` reads `tool_input.results`. For each `file` or `git_commit`, the hook runs `ctrlb pointer make <kind> <place>` in the tool's working directory. It replaces any caller check value with the helper's value and sets `witnessed: true`, preserving `what` and the other tool arguments. Other result kinds get `witnessed: false`. Claude Code also checks the evidence against its Bash record as before. Codex witnesses result pointers; it has no post-tool evidence record.

Before a named `claim`, the hook reads `GET .../tasks`. A task with `pointer_gated: true` needs `ctrlb pointer check <run> <task>`. Its receipt becomes `tool_input.pointer_check`, including on takeover or reopen. The hook checks the receipt's workspace, run, task, round and pointer set against that read. A helper that is missing, old, fails, times out or returns an invalid answer refuses the call and asks the user to install or update `ctrlb`. The helper comes from `CTRLB_BIN`, `<CTRLB_HOME>/bin/ctrlb`, or `PATH`. It needs the CLI's `config.json` for a pointer check.

Pointer creation has a shared 1.5 s budget; a claim's task read gets 0.5 s and its helper gets 1 s, within the pre-tool alarm at 2 s. An unsuccessful read sends no new receipt; the server still refuses a gated claim with `pointer_check_needed`. A caller receipt is never forwarded when that read fails. `claim(next=true)` and `done(next=true)` leave gated tasks for an explicit claim. Calls without pointers keep their existing behavior.

PreToolUse on `Bash` also runs `pre-approve`, independently of `guardModelCalls`. It refuses `ctrlb plan approve`, `ctrlb workflow approve`, `ctrlb workflow resolve`, `ctrlb-workflow approve` and `ctrlb-workflow resolve`: a person must review and run the approval or resolution in their own terminal. This checks command text, including executable paths, common shell wrappers and shell `-c`; it does not prove who approved or inspect script files. `status`, `start`, `cancel` and `serve` remain available to agents. Claude Code loads these extra claim and approval registrations from `hooks/pointers.json`, named in the plugin manifest, alongside `hooks/hooks.json`.

The guard stops mistakes; it is not a sandbox, and a person's approval remains a terminal question in the program itself.

### Spawning a sub-agent registers a task

PreToolUse on the `Agent` tool (`Task` is its earlier name), in a relay run. The hook registers `task <n> <description>`: `n` is the next number of a per-run counter on this machine (two digits), the description is `tool_input.description` with `/` and `\` made spaces (so the name is never keyed as a path), at most 80 characters. The task's text is `tool_input.prompt` with the plugin's secret patterns redacted, cut at 2,000 bytes. Its paths are every path the prompt names (a token with a `/` or a file extension; `src/app.py:12` names `src/app.py`) that resolves to a file or directory under the workspace (`cwd`), relative to it, at most 32; URLs and paths outside the workspace are left out. When the prompt quotes a test command in backticks or a fenced block (`pytest`, `python -m unittest`, `go test`, `npm test`, `cargo test`, `make test`), it is the task's `test`. A prompt that names no workspace path registers nothing (CtrlB needs at least one path), with a line in the hook log.

If the prompt carries an interface, it is posted as a contract named `<task name> <heading>` on the same paths: a section under a heading that names one (API, contract, interface, shape, schema, fields, signature; a markdown heading or a short line ending in `:`), up to the next heading, or a fenced block whose language is `json`, `typescript`, `proto`, `graphql` or `openapi`, or whose language or preceding line names an interface.

The hook never prints anything and never changes the prompt. Ordering: Claude Code runs the tool only after its PreToolUse hooks return, so a registration written synchronously by this hook is in the record before the sub-agent exists, and so before its first `claim(next=true)`. A detached write would race the sub-agent's first claim, so the hook writes synchronously and gives up after 2.5 s; a registration that did not finish in time may or may not have landed, and the spawn goes ahead either way.

### Small text artefacts are kept in the record

PostToolUse on the edit tools, in a relay run, for a file under the session's `scratchpad_dir` or under `scratchDir`. A text file (UTF-8, no NUL byte) under 32 KB is posted as a NOTE keyed `artifact:<path relative to that directory>` with its text and `hash` (`sha256:<hex>`). The hook keeps the hash of the last posted content per path, so a write with the same content posts nothing; the hash is kept before the post and dropped again when the post fails, so the next write retries. Skipped, with a line in the hook log naming only the relative path and why: binaries, files of 32 KB or more, files with a secret-looking name (`.env*`, `*.pem`, `*.key`, `id_rsa`, `auth.json`, `credentials`, `.netrc`, ...) and files any of the plugin's secret patterns (`lib/redact.py`) matches. Nothing leaves the machine before those checks. The post runs in a detached process (its own session, stdout and stderr to `/dev/null`, the content on its stdin), so the hook returns at once. The plugin also keeps a local copy of each posted artefact under `~/.ctrlb/state/`, for the session-start fallback.

### A session starts with the record

SessionStart, when the environment carries a run id (`CTRLB_RUN`) and `source` is not `compact` (after a compaction the same session goes on, with its holds and scratch files in place). Within 3 s, in parallel, the hook reads the run's tasks (holder, `stalled`, `test`, `handed_off`), contracts, notes, handoffs and this agent's artefacts. It writes the artefacts this machine does not have into `scratchDir` (never outside it; an existing file is left alone) and adds a block under 2 KB after the rule text:

```text
CtrlB Relay record of run nightly-7 at session start:
Open tasks: task 01 parse (held by agent-b, stalled; test: python3 -m pytest tests/test_parse.py); task 02 emit (free, handed off).
Contracts: parse api. Read them with `contracts` before building on them.
Handoffs: task 02 emit handed off openly by agent-c: Session ended. Edited: src/emit.py. ... | task 04 render handed to you by agent-c: ...
Your last notes: parse: tokenizer done.
Your artefacts from the previous session are in ~/.ctrlb/relay/nightly-7/scratch.
```

Lines with nothing to say are left out; when the block would pass 2 KB, the notes go first, then the handoffs, then the contracts.

Decision: the reads are synchronous inside the hook. SessionStart has no budget of its own beyond the hook's `timeout` (10 s here), and Claude's first response waits for SessionStart hooks, so a synchronous read puts the block in context before the agent's first claim; a background refresh could not reach this session's context. A part that does not answer inside 3 s (or answers an error) comes from the local cache, which every successful read refreshes, and the block says which parts came from the cache and when. Artefacts fall back to the local copies of what this machine posted. With neither, the session gets the rule alone. The hook ends inside its budget either way.

### Durable scratch directory

SessionStart creates `scratchDir` (mode 0700) and the rule text names it: "Put helper scripts and binaries in the scratch directory <dir>, not in /tmp." A sub-agent gets its parent's run, so the same directory.

### Hook-managed slots

For an edit of a file `autoSlots` lists (matched by its path relative to `cwd`), in a relay run, the PreToolUse hook claims `slot:<path>` with the file (`paths: [<path>]`), so the agent spends no turn on it; CtrlB's `slot:` prefix is a valid key kind with a two-minute lease. The claim's token is kept like any claim's. When the answer is `held: false` with another agent as `held_by`, the edit is denied with `CtrlB Relay: REGISTRY.md is held by agent-b, try again in a moment.` The PostToolUse hook (and PostToolUseFailure, for an edit that failed) releases the slot when the hook holds it.

Fail-open: a claim that errors or does not answer inside 1.5 s lets the edit go ahead, with no edit check, and a line in the hook log. A slow CtrlB must not stall every edit of a shared file; the cost is that two agents may write it at once while CtrlB is slow, which `Edit`'s own exact-match replacement mostly catches. Only a definite answer that another agent holds the slot denies.

### An agent started from a shell joins its parent's run

On by default (`joinSpawned`). An agent can start another agent from a shell command: `codex exec`, `claude -p`, or a script or `make` target that runs one. The plugin does not read the command to find this. Instead, when the new agent's own session starts, its SessionStart hook finds the agent that started it. This works whatever ran it: a script, `xargs`, `make`, a pipe or a background job.

- **Every session leaves two marks for the agents it starts.**
  - A process record, `~/.ctrlb/spawn/procs/<pid>.json`, for its agent process: its session id, run, agent id, the `CTRLB_AGENT` it was started with, whether it is in a relay run, and the process start time (so a reused process id does not match).
  - In Claude Code, `CTRLB_PARENT_SESSION`, `CTRLB_PARENT_RUN`, `CTRLB_PARENT_AGENT`, `CTRLB_PARENT_RELAY` and `CTRLB_PARENT_BASE_AGENT` in the session's `CLAUDE_ENV_FILE`. Claude Code sets these for every later Bash command, so every process those commands start inherits them, even one that leaves the process tree (`nohup`, `setsid`). Codex has no such file, so a Codex parent is found by its process record only.
- **The new session finds its parent.** It is the nearest agent process above the new session's own process that has a process record. When there is none, the `CTRLB_PARENT_*` variables give it. A shell between an agent and its hook (`codex` runs `sh`, which runs the hook) is passed over, on Linux and on macOS.
- **It joins the parent's run when the parent is in one.** The parent is in a run when `CTRLB_RUN` was set for it, or it has called a ctrlb relay tool that writes to a run (`post`, `claim`, `release`, `handoff`, `done`, `task`, `brief`, `ask`, `answer`, `contract`). Claude Code's post-tool hook notes the call; Codex has no hook after a tool call, so the new agent reads the call from the Codex parent's transcript. The new agent joins the parent's own run, the one the parent started with, even when the parent's call named another run (`claim(run_id="review")` in a session started with no `CTRLB_RUN`): a session keeps its run for its whole life, so what its hooks recorded before the call still counts. To work in another run, start the session with that `CTRLB_RUN`. In local mode the new agent joins only with `CTRLB_RUN` in its own environment (inherited from its parent), because its relay tools are fixed to that run when it starts. The new agent then takes the parent's run and an agent name of its own: `<parent agent>.<claude|codex>-<last 8 characters of its session id>`. The parent's name is left out when the parent has no `CTRLB_AGENT`. It posts one note in the run, `Started by <parent> (session <id>) from its shell`, so the run view shows it from its first minute, with its own rows, holds and stalls.
- **Its context says who started it.** It gets the parent's session id to search with `search_sessions`. When it joined the run, it also gets its run id and agent id, and the rule to claim files before it edits them and to post one note when it finishes. It is not told to claim the next free task: it has the job its parent gave it.
- **A worker with its own run is left as it is.** A new agent started with its own `CTRLB_RUN` (not the parent's) and its own `CTRLB_AGENT` changes nothing. One that inherited the parent's `CTRLB_AGENT` gets a name of its own, so its claims are not taken for the parent's. So does an agent started by a started agent: it inherited the first agent's `CTRLB_AGENT` (`lead`), and is named below its own parent (`lead.codex-1a2b3c4d.claude-5e6f7a8b`).
- **The decision is kept.** It is stored in `~/.ctrlb/spawn/sessions/<session id>.json`, so every later hook of that session (its edit checks, its uploads, its session-end handoff) uses the same run and agent name. A compacted or resumed session keeps it and posts no second note. A Codex subagent thread of a started agent keeps its root session's decision: its agent id is `<root agent>:<thread id>` in every hook.

Limits: the new agent must run the plugin's hooks (Claude Code with the plugin; Codex with `codex/install.py` run and its hooks approved). Another agent CLI is not seen. With `joinSpawned` off, a session leaves no marks and finds no parent.

### spawnIdleMinutes: stop a started agent that stops making progress

Off by default. Set `CTRLB_SPAWN_IDLE_MINUTES=30` (or `"spawnIdleMinutes": 30`). Then the SessionStart hook of an agent started from another agent's shell starts a small watchdog process. When the agent's transcript has not changed for that many minutes, the watchdog posts a note in the run (when the agent joined one) and stops the agent with SIGTERM, so its session-end hook hands back its holds. If the agent is still running 20 seconds later, the watchdog sends SIGKILL. On Linux 5.3 and later, where the system allows the pidfd call (some containers block it), a signal goes only to the watched process, through a pidfd (a handle on that process). Elsewhere (macOS, an older Linux, or a blocked pidfd call) the watchdog checks the process start time again right before each signal; the process could still end and its number be reused between that check and the signal, a window of a few milliseconds. When the process starts another session (`/clear`), the watchdog of the old session ends, also during the 20 seconds before SIGKILL, and the new session gets its own. The shell command that started the agent then ends, and the parent sees it end. One long tool call that writes nothing to the transcript (a long build) counts as no progress, so set the minutes above your longest step. The watchdog looks at the transcript's size and modification time once per check, and measures the minutes on the monotonic clock, so changing the system clock moves nothing. A check whose look fails (an I/O error) changes nothing and never stops the agent; when it fails on every check for that many minutes, the watchdog logs one line and keeps watching. A transcript that is missing for that many minutes stops the agent. The run note is posted once per stop. After the note and its log line, the watchdog looks at the transcript once more right before SIGTERM: a change then cancels the stop, and a failed look leaves it for the next check.

### A session started for one task

`ctrlb watch` starts an agent for one named task. It sets `CTRLB_RUN`, `CTRLB_AGENT`, `CTRLB_TASK` (the task's name, at most 1,024 bytes), `CTRLB_TASK_MODE` (`claim`, or `takeover` for a stalled task) and `CTRLB_LAUNCH` (a launch id of 16 hex digits). `CTRLB_WATCH_DIR` names its folder (default `~/.ctrlb/watch`). Without `CTRLB_LAUNCH`, or with a launch id that is not 16 hex digits, a task name that is empty or too long, or no `CTRLB_RUN`, nothing below applies and the hooks write the texts above.

- **The worker.** The first session that starts with a launch id creates `<watch dir>/used/<launch id>` (create-exclusive, mode 0600) with its session id in it. That session is the launch's worker, at every later hook of the same session id: after a compaction, a resume or a repeated start. A subagent is never the worker: a Claude Code `SubagentStart` and a Codex subagent thread (its rollout names a `parent_thread_id`) are checked before the marker, take no marker and write no result.
- **The one-task rule** replaces the whole relay rule at session start, on every path (a session started from another agent's shell included): claim the named task by name (with `takeover=true` in takeover mode), and if the claim is refused, post one note and stop; when the task's test passes, call `done` without `next`; then stop. After a takeover the agent first reads the task's evidence and notes (`tasks`, `history`) and the earlier holder's steps (`next_actions` or `fetch_records` on its session). The rule never tells the agent to claim another task.
- **The descendant rule.** Every other session with the same launch id (a subagent, a second session, an agent the worker starts from its shell) is told it works for the agent that started it. The files of the task come with the task and that agent holds them, so the session does not claim them and edits only what that agent asked of it (CtrlB refuses a claim of a file of a registered task with `belongs_to_task`). When the edit check finds a file held by the agent that started it, the hook does not tell it to claim the file. Who started it is read from the plugin's records (the session a subagent runs in, the record of a session started from another agent's shell), never from the shape of a name; with no record the agent gets the usual text. In enforce mode the edit is refused, and the hook tells it to give that agent the change it wants; that agent makes it. In advisory mode the edit is allowed: the hook tells it to edit the file only if that agent asked it to, and otherwise to give that agent the change. It claims by path only a file that belongs to no task. If a claim answers `belongs_to_task` for another task, it stops and tells that agent. It does not claim, reopen or finish a task. In a launch, a Claude Code sub-agent spawn registers no task.
- **The result.** The worker's claim of its task, as the claim answered it, is written to `<watch dir>/result/<launch id>.json`: `{"claim":"held"}` or `{"claim":"refused"}` (a temporary file, then a rename; mode 0600). Only a claim by the worker's own session, of the named task, in the launch's run, by the worker's agent and without `next` counts. A failed call, an error answer, an answer that is not JSON and any other claim write nothing. `held` is never replaced by `refused`. Claude Code writes it in the post-tool hook. Codex has no hook after a tool call: its hooks read the claim calls and their answers from the worker's rollout at the end of each turn (`Stop`), before a compaction and at session end.

### A model CLI call needs a time limit

Only with `guardModelCalls` on. PreToolUse on `Bash`. The hook refuses a command that starts `codex exec` (or `codex e`), `codex review`, or `claude` with `-p` or `--print` (also `-cp`; an option's value, as in `--system-prompt -p`, is not a flag; with an option the guard does not know, such as one from a newer claude, any `-p` counts, since it may not be that option's value, and the refusal then asks for `timeout <seconds>` right before the `claude` word, after any `NAME=value` words) without `timeout <duration>` in front of the call, with a duration above zero (`1200`, `20m`). A call with no time limit can block the shell command, and the agent that started it, for hours. The run and the agent name are not its job: the agent it starts joins the run on its own (above).

The refusal names the call and the command to run instead:

```text
CtrlB Relay: this command starts `codex exec` without a time limit. guardModelCalls is on: a model CLI call needs one, so a stuck call cannot hold this shell for hours. Run it like this: timeout 1200 codex exec ... The agent it starts finds this session on its own, and joins its Relay run when it has one.
```

In Claude Code the hook has an `if` filter (`Bash(*codex*)`, `Bash(*claude*)`), so Claude Code starts it only for a command that names `codex` or `claude`; any other Bash call starts no process. A Claude Code version without `if` starts it for every Bash call, and with the setting off it then stops before loading the rest of the plugin.

The hook reads only the command text and calls nothing. It splits the command as the shell does: text in quotes never separates commands, and a `$( )` in single quotes is text. It sees the call after `cd ... &&`, on a later line, in a pipe, in a subshell or braces, after `if`, `then`, `do` and `else`, in a `$( )` or backquote substitution, inside `bash -c` (and `sh`, `zsh`, `dash`), and behind `env`, `nohup`, `exec`, `command`, `time`, `setsid`, `nice`, `stdbuf` and a redirection (`>/dev/null codex exec ...`). A substitution runs before the command it is in, so `timeout 5 echo "$(codex exec ...)"` is refused: the time limit goes inside, `"$(timeout 1200 codex exec ...)"`. A shell function defined in the command counts where it is called, not where it is defined. Text that only names a model CLI (an `echo`, a `grep`, a commit message, a comment, a heredoc body) is not a call. A `$( )` or backquote in a heredoc body runs when the heredoc's delimiter is not quoted (`<<EOF`, not `<<'EOF'`), so it counts. Limits: it does not see a call made from a script file, or through another program such as `xargs`, `npx` or `make`; `spawnIdleMinutes` covers those. A variable as the duration (`timeout "$LIMIT"`) is accepted as it is. A command the hook cannot read (for example, an unclosed quote) runs.

## Codex

| Hook | Codex |
|---|---|
| Spawn registers a task | No: Codex's hooks give no sub-agent spawn tool input to read. |
| Result pointers | Yes: PreToolUse on `done` and `claim` calls the same local helpers. |
| Approval commands | Yes: PreToolUse on `Bash` refuses agent approval commands. |
| Artefacts | No: Codex has no hook after a tool call. |
| Record at session start and scratch directory | Yes: `codex/hook.py session-start` adds the same block (artefacts only from the record; Codex posts none). |
| autoSlots | No: with no hook after a patch, a slot claimed before it could not be released after it. Codex agents claim `slot:REGISTRY.md` themselves (see [Relay tools](relay-tools.md#slots)). |
| Session-end handoff | Yes, with a fixed text. |
| Started agent finds its parent | Yes, by process record (Codex has no environment file). A Codex session leaves its record for the agents it starts, and a Codex session started from another agent's shell finds that agent. |
| spawnIdleMinutes | Yes: the watchdog reads the session's rollout file. |
| Session started for one task | Yes: the same rules and marker; the result is read from the worker's rollout (Stop, PreCompact and SessionEnd). |
| Model CLI time limit | Yes, when `guardModelCalls` is on when you run `codex/install.py`: the installer then writes an additional PreToolUse hook with matcher `Bash` (Codex matches its shell tools as `Bash`). After you turn the setting on, run the installer again and approve the new hook with `/hooks`. |

## CtrlB reads and writes this needs

- `POST .../posts` takes `key` (`artifact:<clean relative path>`) and `hash` (at most 80 characters) for an artefact and keeps its text whole up to 32,768 bytes (longer is refused with 400, never cut); it answers `201 {"ok": true, "key": "artifact:..."}`. Peers leaves artefact notes out of its feed.
- `GET .../artifacts?agent=<agent>` answers `{agent, artifacts: [{key, path, agent, hash, ts, text}]}`: the newest artefact of each path of that agent, newest first, with its full text.
- A CtrlB server without the artifacts read (404) leaves the artefacts to the local copies of what this machine posted.
