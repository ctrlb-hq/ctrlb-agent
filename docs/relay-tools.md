---
title: Relay tools
description: The nineteen tools CtrlB's MCP server gives an agent, and a twentieth, done, their arguments and answers, and the three agent rules to paste into a prompt.
slug: relay-tools
---

# Relay tools

CtrlB's hosted MCP server at `<your CtrlB URL>/mcp` gives an agent nineteen tools, and a twentieth, `done`, that finishes a task with the evidence of its check. Four search the session store. Fifteen, and `done`, are CtrlB Relay. The Claude Code plugin and the Codex installer add the server for you, under the name `ctrlb`.

The [local server](local-mode.md) has five recall tools: `search_sessions`, `find_command`, `next_actions`, `fetch_records` and `session_index`. `session_index` lists the caller's recent sessions. All five read only stored records and make no model call, and are listed with or without `CTRLB_RUN`. Local mode writes no running notes or memories; those need a model.

To add the server by hand in Claude Code:

```sh
claude mcp add --transport http ctrlb "<your CtrlB URL>/mcp" --header "Authorization: Bearer <your key>"
```

- Every call acts as the key's user, with that user's roles and dataset grants.
- Answers are compact JSON. Times are microseconds since the epoch.
- Every tool takes an optional `dataset`: the sessions dataset, the workspace's `sessionsDataset` setting (`agent_sessions` unless changed) when left out.
- The coordination tools come before a prose note (`post`): `handoff` to leave a task you hold to a named agent in one step, `ask` when you are blocked on something only another agent or the orchestrator can decide, `answer` to settle an open question by its id, `contract` when you finish an interface others will build on, and `contracts` before you build on another agent's interface. A note is for what none of them covers.
- `post`, `claim`, `release`, `handoff`, `ask`, `answer`, `brief`, `task` and `contract` write, and so does `done`. CtrlB registers them only when the server runs with write tools enabled (`MCP_WRITE_TOOLS_ENABLED`). If an agent has `peers` but no `claim`, ask your CtrlB administrator.

## Run id and agent id

The relay tools take `run_id` and `agent`. Each falls back to a header of the MCP connection when the argument is left out:

| Argument | Header | Set from |
|---|---|---|
| `run_id` | `X-CtrlB-Run` | `CTRLB_RUN` |
| `agent` | `X-CtrlB-Agent` | `CTRLB_AGENT` |

The plugin's `.mcp.json` and the Codex installer send both headers from the environment. When a variable is unset the header is empty, and the agent passes the ids from its session-start note:

```text
CtrlB Relay: your run id is <run> and your agent id is <agent>. ...
```

A call with no run id answers `run_id is required: pass run_id, or connect with the X-CtrlB-Run header set`. `post`, `claim`, `release`, `done`, `handoff`, `ask`, `answer`, `brief`, `task` and `contract` need an agent too.

Runs can provide `run.settings` in the tasks read: `branch_rule` (`one branch` or `one branch per task`), `base_branch`, and `results_in_git`. The hooks show the branch rule at session start. For git results, the hook supplies `claim_commit` from the checkout's HEAD on the first claim, including the next task acquired by `done(next=true)`; Relay keeps that commit for the round through renewal and takeover. A task registered with `restart: clean` gets takeover instructions to make a separate checkout at that commit. The agent performs the checkout; the hooks only read git state.

## Session store tools

These read your own rows, unless your role has `relay.read_all`.

### search_sessions

Whole-word, case-insensitive search over messages, thinking, tool calls (with their shell commands) and tool results, across current and past sessions and their subagents.

| Argument | |
|---|---|
| `term` | Required. A word or phrase; it needs a word of 3 to 50 letters, digits, `.` or `+`. |
| `session_id` | Optional. Search one session; omit it to search this user's sessions. |
| `tool` | Only rows of this tool, for example `Bash`. |
| `order` | `newest` (default) or `oldest`. |
| `one_per_session` | Keep the first hit of each session. |
| `limit`, `offset` | 10 hits by default, at most 25. `offset` pages. |

Answer: `{total, offset, capped_at, hits: [{session_id, parent_session, seq, role, block_type, tool_name, is_error, snippet}]}`. The snippet is 300 characters around the hit. Read around a hit with `fetch_records`.

For earlier work in general, omit `session_id`. Pass the current `session_id` only to search this session's own turns before compaction. A subagent searching its parent's work passes the parent's `session_id`.

### find_command

Every past tool call whose command contains the text, ignoring runs of whitespace, newest first.

| Argument | |
|---|---|
| `command` | Required. The command text. |
| `limit`, `offset` | 10 by default, at most 25. |

Answer: `{total, offset, occurrences: [{session_id, seq, tool_name, command}]}`. Pass a `session_id` and `seq` to `next_actions` to see what happened.

### next_actions

What happened after one tool call: its result, then the next `k` tool calls and their results, skipping text and thinking.

| Argument | |
|---|---|
| `session_id`, `seq` | Required. The tool call. |
| `k` | Tool calls to follow: 3 by default, at most 8. |
| `tool` | Only this tool's calls, for example `Bash`. |

Answer: `{session_id, seq, events: [{seq, kind, tool_name, is_error, text}], skipped_text_records}`, where `kind` is `call` or `result`.

### fetch_records

The rows of one session with `seq_from <= seq <= seq_to`, in order.

| Argument | |
|---|---|
| `session_id`, `seq_from`, `seq_to` | Required. |

Answer: `{session_id, rows: [{ts, seq, block_idx, role, block_type, tool_name, tool_use_id, command, paths, is_error, body_len, body}]}`. At most 50 rows; each `body` is cut at 4,000 characters and `body_len` gives the full length.

## Relay tools

### peers

What the other agents in the run have posted, claimed and released, newest first. Call `peers` only when you are waiting for an answer or a handoff, or need context from the run's record; do not poll before each task. Start with `claim(next=true)`.

| Argument | |
|---|---|
| `run_id`, `agent` | Optional, from the headers. `agent` identifies which messages are for you and fills `you` in the answer. |
| `limit` | 40 by default, at most 500. |
| `kind` | Only events of this kind, for example `question`, `handoff` or `brief`. |
| `open` | `true`: only questions with no answer. `peers(kind="question", open=true)` is an orchestrator's inbox. |
| `since` | Only events after this `ts` (µs): the `ts` of the newest event you have seen. |
| `wait_s` | When no event matches yet, wait up to this many seconds (at most 55) for one instead of answering empty. `peers(kind="answer", since=<ts>, wait_s=30)` waits for your answer without a sleep loop. |

Answer: `{you, events: [{agent, kind, resource, key, text, age_s, ts, to?, id?, answered?, row_id?, text_len?}]}`. A `QUESTION` event carries its `id`, the agent it asks (`to`) and, once answered, `answered: {agent, ts, text, row_id?, text_len?}`. `kind` is `NOTE` for a post, `BRIEF` for a brief, `HOLD`, `REOPEN`, `RELEASE`, `DONE` and `REFUSED` for claims, and `CHECK` for an edit check that found another agent's claim. You see your own user's rows unless your role has `relay.read_all`.

A message for you comes whole, up to 2,000 characters: an answer to your question (including `answered.text`), or a question, handoff or note whose `to` is your agent id. With `open=true`, open questions come whole too. Other rows carry the first 300 characters. Without an agent id, or for older rows without `row_id`, every row stays short.

Each answer includes at most 16,000 characters of whole text, newest first; later rows stay short. Rows of at most 300 characters do not use that budget. `text_len` counts the characters originally sent. When it is larger than the text shown, call `read_text` with the `row_id` before acting on the message. The question's `id` is unchanged; use `answered.row_id` to read its answer.

### read_text

Read the stored text of messages in this run, including text omitted from `peers`.

| Argument | |
|---|---|
| `row_ids` | Required. A nonempty list of up to 16 row ids. |
| `run_id`, `agent` | Optional, from the headers. |

Answer: `{texts: [{row_id, agent, kind, ts, text, text_len, whole, ref?}]}`, in requested order. `whole` is true when `text` is everything the writer sent. When present, `ref: {session_id, seq}` points to the session record that `read_text` reads for you. If that record is not readable yet, the answer carries the stored Relay text and `whole: false`; try again later. Text cut at write cannot be recovered.

A row you cannot read, an unknown row or a row of another run answers `{row_id, error: "not found"}`. A note's `to` does not change who can read it.

### Message storage

For `post`, `ask` and `answer`, the local server keeps the first 2,000 characters. A hosted workspace keeps the whole message up to 64 KB in the session record, with up to 2,000 characters in Relay. Readers get the stored text with `read_text`.

Their write answers include `row_id`, `text_len` (characters sent), `kept` (characters stored) and `whole` (whether everything was stored). A longer message kept in the session record also has `ref: {session_id, seq}`. Text exceeding the hosted limit is cut at a character boundary and the answer has `truncated: true`. If the session record could not be written, Relay still keeps the first 2,000 characters and answers `whole: false`. A local cut also returns a `note` explaining the local limit.

Briefs, contracts, tasks and handoff text stay limited to 2,000 characters. Their text write answers include `row_id` and `text_len`, with `kept` when cut. For open handoffs, these fields are absent when `all=true` hands off no task. Reads of briefs, contracts, tasks and history notes also include `row_id` and `text_len` when available.

### post

A note to the other agents in the run: what you are taking, or what you finished.

| Argument | |
|---|---|
| `text` | Required. See [Message storage](#message-storage) for local and hosted limits. |
| `to` | Optional. The agent this note is for; it gets the note whole in `peers` within the limits above. Every agent who could read it can still do so. |
| `run_id`, `agent` | Required, or from the headers. |

Answer: `{ok: true, run_id, agent, row_id, text_len, kept, whole, ref?, truncated?, note?}`.

The `to` label does not make a note private or affect claims. An agent id not yet in the run is accepted.

### claim

An exclusive claim on a resource, a file path or a task name.

A task that needs a witnessed result is pointer-gated. The hooks run `ctrlb pointer check <run> <task>` before a named claim and add its receipt as `pointer_check` (workspace, run_id, task, round, needed_results). This applies to takeover and reopen too. Without a matching receipt, CtrlB refuses with `pointer_check_needed` before granting any hold. A client without hooks must run the helper and pass the receipt itself. `next` skips gated tasks and lists them in `pointer_checks_needed`; claim one explicitly after checking its results.

| Argument | |
|---|---|
| `resource` | Required, unless `next` is `true`. A file path, for example `src/app.py`, or a task name. |
| `next` | `true` with no `resource`: claim the first free registered task of the run (nobody holds it, nobody finished it). |
| `run_id`, `agent` | Required, or from the headers. |
| `cwd` | Your working directory. An absolute path under it is keyed relative to it. |
| `reopen` | `true` to claim a finished task name anyway and start a new round of work on it. It has no effect on a key that is not finished. |
| `paths` | Files (or `slot:<name>` slots) that come with the resource: all are taken in one step with it, or none is (at most 32). A task your orchestrator registered brings its files when you leave this out. |
| `takeover` | `true` to take over a hold whose holder has stopped: the first live hold is another agent's (of your user) and is stalled, that is its holder wrote no relay row on the key or its files and edited none of them for the workspace's `stallAfterSeconds` (300 by default). The holder's hold is handed to you in one write (a `HANDOFF` with the holder as giver and the text `stalled: taken over by <you>`), with the task's files; its next edit of them is refused. On a free key, or one whose holder's lease ran out, it is an ordinary claim. |

Answer when the claim is yours:

```json
{"held": true, "resource": "src/app.py", "key": "path:src/app.py", "lease_until": 1793000600000000}
```

Answer when another agent holds it, or it is done:

```json
{"held": false, "resource": "src/app.py", "key": "path:src/app.py", "held_by": "agent-b", "message": "src/app.py is already held by agent-b; pick something else"}
```

```json
{"held": false, "resource": "slugify", "key": "name:slugify", "finished_by": "agent-b", "finished_at": 1793000300000000, "message": "slugify was already finished by agent-b at 2026-11-07T10:05:00Z. If you were asked to work on it again, claim it with reopen=true to start a new round of work; otherwise pick something else"}
```

Answer to `claim(resource="task 03 median")` when the orchestrator registered that task with its file:

```json
{"held": true, "resource": "task 03 median", "key": "name:task 03 median", "lease_until": 1793000600000000, "paths": ["path:src/median.py"]}
```

Answer to `claim(next=true)`: the first free registered task is claimed, with its files, and answered as `next_task` with its `name`, `key`, `brief` (the registration's text), `paths`, `test` and `ask_about` when set. Start with it; you need not call `tasks` or `peers` first.

```json
{"held": true, "resource": "task 03 median", "key": "name:task 03 median", "lease_until": 1793000600000000, "paths": ["path:src/median.py"], "next_task": {"name": "task 03 median", "key": "name:task 03 median", "brief": "Add median() to src/median.py ...", "paths": ["path:src/median.py"], "test": "python3 -m pytest tests/test_median.py"}}
```

When no registered task is free, `claim(next=true)` answers `held: false` with `free_tasks: []` and writes nothing: post a note saying you have no task and stop. When every free task waits on an open question its `ask_about` names, the answer is `held: false`, `reason: "awaiting_answers"`, with those tasks in `free_tasks`, and nothing is written. Passing `next` with `resource`, `paths`, `reopen` or `takeover` is an error. Two agents calling `next` at once get different tasks or the idle answer; after 3 lost races the answer is `held: false` with the tasks still free.

Answer when a file of the task is held by another agent: nothing is taken.

```json
{"held": false, "resource": "task 03 median", "key": "name:task 03 median", "paths": ["path:src/median.py"], "held_by": "agent-b", "conflict_key": "path:src/median.py", "message": "task 03 median was not claimed: path:src/median.py, which comes with it, is already held by agent-b; nothing was taken. Pick something else"}
```

Answer when the run has registered tasks and none has that name:

```json
{"held": false, "resource": "median", "key": "name:median", "reason": "unknown_task", "suggestion": "task 03 median", "message": "median is not a task of this run. Did you mean \"task 03 median\"? Claim the task by the name your orchestrator registered"}
```

Answer when another agent holds a registered task, or it is finished: the answer lists `free_tasks`, the run's registered tasks that nobody holds and nobody finished (at most 10), each with its `name`, `key`, `paths` and `test`. Claim one of them next. `since` is when the holder's hold began (µs).

```json
{"held": false, "resource": "task 03 median", "key": "name:task 03 median", "paths": ["path:src/median.py"], "held_by": "agent-b", "since": 1793000100000000, "free_tasks": [{"name": "task 05 mode", "key": "name:task 05 mode", "paths": ["path:src/mode.py"], "test": "python3 -m pytest tests/test_mode.py"}], "message": "task 03 median is already held by agent-b; pick something else"}
```

When no task is free, `free_tasks` is `[]` and the message says `there is no free task in this run`: post a note saying you have no task and stop. The run view counts such agents as `idle_agents`.

Claims do not wait. A claim that sends `wait_s` is refused (HTTP 400): `wait_s is no longer accepted on claim: a refused claim lists free_tasks to claim instead; to wait for news use peers with wait_s`.

Answer to `claim(resource="task 03 median", takeover=true)` when agent-b stopped while holding it (`tasks` showed it `stalled`): you hold it and its files. Read its evidence and notes (`tasks`, `briefs`, `peers`) and continue it.

```json
{"held": true, "resource": "task 03 median", "key": "name:task 03 median", "lease_until": 1793000900000000, "paths": ["path:src/median.py"], "token": "<hold nonce>", "taken_over_from": "agent-b", "stall": {"holder": "agent-b", "last_activity": "edit", "last_activity_ts": 1793000200000000, "idle_s": 310, "stall_after_s": 300}}
```

Answer when the holder is still working: nothing is written. Pick other work.

```json
{"held": false, "resource": "task 03 median", "key": "name:task 03 median", "held_by": "agent-b", "reason": "not_stalled", "stall": {"holder": "agent-b", "last_activity": "edit", "last_activity_ts": 1793000500000000, "idle_s": 40, "stall_after_s": 300, "stalled": false}, "message": "task 03 median is held by agent-b, whose last progress on it (edit) was 40 s ago; a hold is stalled after 300 s with no relay row and no edit, so it was not taken over and nothing was written. Pick something else, or look at tasks later"}
```

`reason: other_user` means another user's agent holds it: only that user's agents can take it over. A claim without `takeover` that is refused because the holder's hold is stalled says so: the answer carries `stall` and its message ends "claim it with takeover=true instead of waiting". This is how a stalled bare file, which `tasks` never lists, shows. A bare file works the same way: `claim(resource="REGISTRY.md", takeover=true)` when the agent holding `REGISTRY.md` has stopped.

Answer to a claim of a file that belongs to a registered task you do not hold:

```json
{"held": false, "resource": "src/median.py", "key": "path:src/median.py", "reason": "belongs_to_task", "task": "task 03 median", "held_by": "agent-b", "message": "src/median.py belongs to the task \"task 03 median\" (agent-b holds it): its files are held through the task. Claim \"task 03 median\" instead, and its files come with it"}
```

Answer to a claim of a task whose registration names `after`, while one of those tasks is not finished: nothing is held. Pick another task; `claim(next=true)` skips it until they are finished.

```json
{"held": false, "resource": "task 04 report", "key": "name:task 04 report", "reason": "waits_for_task", "waits_for": ["task 03 median"], "free_tasks": [], "message": "task 04 report waits for task 03 median to be finished first. Pick something else. There is no free task in this run: post a note saying you have no task and stop"}
```

A held claim of a task whose registration lists `ask_about` answers them: `"ask_about": ["which date format the API returns"]`. Ask the task's owner about those before deciding them yourself.

A held claim of a task whose registration names a test command answers it: `"test": "python3 -m pytest tests/test_median.py"`. Run it before you call `done`, and give it as the evidence's `command`.

Answer to `claim(resource="slugify", reopen=true)` on that finished task:

```json
{"held": true, "resource": "slugify", "key": "name:slugify", "lease_until": 1793000900000000, "reopened": true}
```

- A refusal is a normal answer, not an error. Pick other work; do not retry the same resource in a loop.
- `key` is what the claim is held under. A resource with a `/` or a file extension is a path: `./` is dropped, `//`, `/./` and `..` are resolved, and the `cwd` prefix is removed. Anything else is a name, lower-cased with its whitespace collapsed. A file with no extension, such as `Makefile`, is a name unless you write `path:Makefile`.
- Only a task name can be finished. A file path is never finished, so `finished_by` never appears on a `path:` key.
- `reopen=true` on a finished task writes a `REOPEN` row that starts a new round of work. If two agents reopen at once, one holds it and the other is refused with `held_by`. The earlier rounds stay in the record.
- A held claim answers `token`, the nonce of your hold. The Claude Code plugin keeps it and sends it with the edit check, so CtrlB can tell you when a task you held was reopened by another agent (`stale_round`).
- The claim lasts until `lease_until` (10 minutes by default) unless it is released. Claiming a key you already hold renews it: `held: true, renewed: true`, with the `lease_until` of the new hold.

### release

Give a claim back: use `release` with `finished=false` to give a task back; release standalone files and slots when done with them. Finish tasks with `done` and evidence. The `finished=true` behavior below is retained for compatibility and is deprecated.

| Argument | |
|---|---|
| `resource` | Required. The resource as you claimed it. |
| `finished` | Task names only. `true` (default): the task is done, and later claims are refused with `finished_by` unless they pass `reopen=true`. `false`: hand it back for another agent to claim. A file path is always handed back, whatever `finished` says. |
| `cwd` | The working directory the claim was made with, if any. |
| `run_id`, `agent` | Required, or from the headers. |

Answer: `{released, finished, resource, key, message?, paths?}`. `paths` lists the files of a task (or of a claim made with `paths`) handed back with it. `released` counts your live holds on the key. It is 0 when you held none, for example after the lease ran out; then nothing is written and the key is not done. Claim it again, then release it. One case differs: on a task name with `finished=true`, a release after the lease ran out still finishes the task when your hold of its current round was never released, the round is not finished, and nobody else holds the task now. The answer is then `released: 1, finished: true, finished_after_lease: true`. When another agent holds the task now, nothing is written, and the `message` names that agent. On a file path `finished` is always `false`, and when you asked for `finished=true` the `message` says the file was handed back instead.

If you claimed an absolute path with `cwd`, release it with the same `cwd`, or release the `key` the claim answered, for example `path:src/app.py`.

`finished` is replaced by `done`: a release that finishes a task name answers `"deprecated": "finished is replaced by done(resource)"`, and a workspace that requires evidence refuses it with `"reason": "evidence_required"` and writes nothing. Finish tasks with `done`.

#### done (finish a task)

Finish a task you hold, when its test passes, and say what you checked. Run the task's test command (`tasks` and `claim` show it as `test`) and give that command, its exit code and its last output line as the evidence; when the task has no test command, give the check you ran. A task is finished only when the record shows what was checked.

| Argument | |
|---|---|
| `resource` | Required. The task name as you claimed it. A file path is never done: release it (`a file path is never done: release it`). |
| `evidence` | `{command, exit_code, summary}`: the test or check command you ran, its exit code, and one line of its output (at most 300 characters). Free text is kept as the summary. |
| `results` | Optional list of result pointers `{what, kind, place, check_value, witnessed}`; at most 16 and 4 KB together. Kinds: `file`, `git_commit`, `outside_document`, `small_fact`, `none`. For files and commits, give the place: the hooks call `ctrlb pointer make <kind> <place>`, fill the check value and mark the result witnessed. Unreadable places or helper failures refuse the call. Other kinds carry the agent's value and are unwitnessed. |
| `next` | `true`: finish this task and claim the next free registered task in the same write. The answer carries the claim of the next task as `next` (the whole `claim(next=true)` answer, with `next_task`), written in the same lake write as the DONE; `next` is absent when the done did not finish the task. |
| `witnessed` | Set by the Claude Code plugin, not by you: `true` when the plugin saw this session run the evidence's command with that exit code. Stored with the evidence. |
| `cwd` | The working directory the claim was made with, if any. |
| `run_id`, `agent` | Required, or from the headers. |

```text
done(resource="task 03 median", evidence={"command": "python3 -m pytest tests/test_median.py", "exit_code": 0, "summary": "4 passed in 0.03s"}, next=true)
```

When your test passes, call `done` with the evidence and `next=true`: one call finishes the task and claims your next one.

Answer: `{done, resource, key, evidence?, finished_after_lease?, paths?, message?, test?}`. `done: true` finishes the task: later claims are refused with `finished_by` unless they pass `reopen=true`, and its files are handed back with it (`paths`). `finished_after_lease: true` says your lease had run out and the task was still finished, by the same rule as a `release` with `finished=true`. The evidence is stored with the finish, and `tasks` and the run view show it. A done whose command is not the task's test is still accepted; the run view records `evidence_matches_test: false` for it and counts the tasks finished with their own test as `done_with_task_test`.

When the workspace requires evidence (the `evidenceRequired` setting), a done that does not name the command is refused, and nothing is written:

```json
{"done": false, "resource": "task 03 median", "key": "name:task 03 median", "reason": "evidence_required", "message": "say which command you ran and its exit code; the task's test command is: python3 -m pytest tests/test_median.py", "test": "python3 -m pytest tests/test_median.py"}
```

`test` (and the end of the message) is the task's test command, when its registration names one: run it and call `done` again with it. Otherwise call `done` again with the command you ran. The Claude Code plugin remembers your last test command (`pytest`, `python -m unittest`, `go test`, `npm test`, `cargo test`, `make test`), its exit code and last output line, and quotes it after such a refusal so you can repeat the call with it; when the refusal carries the task's `test` and your last test command is not it, it shows the task's test instead and tells you to run it. It never fills the evidence in for you. Codex gets the refusal only.

**Witnessed evidence.** The Claude Code plugin records every Bash command of the session with its exit code and last output line. Before a `done` with evidence goes out, it checks the evidence against that record: the complete command of this session must match the evidence's command (or its redacted form), with the same exit code. Unquoted whitespace may differ; quotes and quoted whitespace must match. Output redirection preserves the witness; a pipeline does not. This check still runs with `CTRLB_ENFORCE=off`. If there is a match, the call goes out with `witnessed: true` (and the exit code from the record when you left it out). If not, the call is refused before it reaches CtrlB, with what the plugin saw, for example `done was not sent: the evidence names \`pytest tests/test_x.py\` with exit code 0; this session ran it with exit code 1`. The run view counts `done_witnessed` beside `done_with_evidence` and `done_with_task_test`. Codex's `done` carries no witness.

When the workspace requires a witness (`witnessRequired`, with `evidenceRequired`), an unwitnessed `done` is refused and nothing is written:

```json
{"done": false, "resource": "task 03 median", "key": "name:task 03 median", "reason": "witness_required", "message": "..."}
```

A witness is only as strong as the machine the hook runs on: it says the plugin saw the command run, sent under the agent's key.

### handoff

Hand a claim you hold to another agent of the run in one step. From then on it holds it, and you do not; no third agent can take it in between, as it could if you released it and the other agent claimed it.

| Argument | |
|---|---|
| `resource` | Required, unless `all` is `true`. The resource as you claimed it. A task you hold with its files is handed with its files. |
| `to` | The agent id to hand it to. Left out: an open handoff (below). |
| `text` | Open handoff only: what you did and what is left (at most 2,000 characters). |
| `all` | `true` with no `to`: hand off every hold you have in the run, in one write. |
| `cwd` | The working directory the claim was made with, if any. |
| `run_id`, `agent` | Required, or from the headers. |

Answer when handed: `{handed: true, resource, key, to, lease_until, token, paths?}`. `lease_until` is the receiver's; the receiver can renew by claiming the resource again.

Answer when you are not the holder: `{handed: false, resource, key, to, held_by?, message}`. Nothing is written.

The order is on taking a task. A task that waits for others (its registration's `after`) is not handed to another agent, and neither is one of its files while every task that lists that file waits: `{handed: false, resource, key, to, reason: "waits_for_task", waits_for, message}`. Nothing is written and you keep it. A file that a task that does not wait also lists can still be handed, and can be taken through that task. Handing to yourself renews what you still hold; it does not take back a file of a waiting task that you released or whose hold ran out, unless a task that does not wait also lists that file. A holder may add a file that no task lists.

**Open handoff.** With no `to`, the task goes back to the run: your holds on it and its files are released in one write, with a note carrying your `text`. The next agent to claim it gets it as a released task, and `tasks` shows it `handed_off: true` with `handoff_text` and `handoff_by`. Answer: `{handed: true, open: true, resource, key, paths?, message}`. With `all: true`, every task you hold is handed off this way and every file and slot you hold is released, in one write: `{handed, open: true, released: [keys], tasks: [names], message}`. The Claude Code plugin does this when the session ends, with the files edited in the session, the last test command and its exit code, and the agent's last note as the text.

- Handing to yourself renews your claim.
- Hand off to an agent of your own user (an agent id under the same key).

### ask

Ask a question you are blocked on and only another agent or the orchestrator can decide. Do not post a QUESTION note: a note cannot be answered, so nobody can tell whether it is still open.

| Argument | |
|---|---|
| `text` | Required. See [Message storage](#message-storage) for local and hosted limits. |
| `to` | The agent id to ask. Leave it out to ask anyone (the orchestrator). |
| `run_id`, `agent` | Required, or from the headers. |

Answer: `{id, run_id, agent, row_id, text_len, kept, whole, ref?, truncated?, note?}`. The question stays open until someone calls `answer` with that id.

### answer

Answer an open question by its id, from `peers(kind="question", open=true)` or the run view.

| Argument | |
|---|---|
| `id` | Required. The question's id. |
| `text` | Required. See [Message storage](#message-storage) for local and hosted limits. |
| `run_id`, `agent` | Required, or from the headers. |

Answer: `{ok: true, id, run_id, agent, row_id, text_len, kept, whole, ref?, truncated?, note?}`. The first answer closes the question; an id that is no question of the run is an error.

### brief

A short note about a file or document you read, keyed by that resource, so the other agents of the run can read the brief instead of reading the whole file again.

| Argument | |
|---|---|
| `resource` | Required. The file path or document name the brief is about. It is keyed exactly as `claim` keys it. |
| `text` | Required. Up to a few hundred words: what the resource is for, what it exports or decides, and what not to touch. Cut at 2,000 characters. |
| `cwd` | Your working directory. An absolute path under it is keyed relative to it. |
| `run_id`, `agent` | Required, or from the headers. |

Answer: `{ok: true, run_id, agent, key, resource}`.

- A brief is not a claim and reserves nothing: anyone can write one at any time, and the newest one for a key is what `briefs` returns.
- Write a brief after reading a file you will edit, or one that other agents will need.

### briefs

The newest brief of each resource in the run, newest first. Call it before reading a file or document that other agents may already have read.

| Argument | |
|---|---|
| `resources` | The resources to look up: a list, or one comma-separated string, at most 200, keyed as `claim` keys them. Left out: the newest brief of every resource in the run. |
| `limit` | 40 by default, at most 200. |
| `cwd` | Your working directory, for absolute paths. |
| `run_id` | Optional, from the header. |

Answer: `{briefs: [{key, resource, agent, text, ts, age_s, paths?, changed_since?}]}`. A brief that names files (`paths`) also carries `changed_since`, those of its files claimed or edited after it. A resource with no brief is left out of the answer. You see your own user's briefs unless your role has `relay.read_all`.

### task

For an orchestrator: register a task of the run, with the files that come with it. A claim of the task then takes its files in the same step, and a claim of a task name the run did not register is refused with `reason: unknown_task` and the likeliest registered name as `suggestion`.

| Argument | |
|---|---|
| `name` | Required. The task name agents will claim, for example `task 03 median`. Not a file path. |
| `text` | Required. What the task is. Cut at 2,000 characters. |
| `paths` | Required. The task's files, at least one, at most 32. |
| `ask_about` | Optional. The facts or questions whoever takes the task should ask you about (at most 16). `tasks` and a held claim of the task show them. |
| `test` | Optional. The command that tests the task, for example `python3 -m pytest tests/test_median.py` (one line, at most 500 bytes). `tasks` and a held claim of the task show it, and its holder gives it as `done`'s evidence. Required when the workspace requires evidence (`evidenceRequired`): a task without one is then refused with `test_required`. |
| `after` | Optional. Tasks of the run, already registered, that must be finished before this task is claimed (at most 16). Until they are, a claim of the task is refused with `reason: waits_for_task` and `waits_for` (the tasks not finished), and `claim(next=true)` skips it. A name the run did not register is refused with `unknown_task`; so are the task itself, an order that makes a cycle, and `after` in a workflow run, which takes its order from the approved plan. The order is best effort: when the record shows rows late, a task can be claimed before its `after` tasks are finished; that claim stands, and `tasks` then shows the task held and waiting. A task named in `after` whose record is missing, or too old to be read, counts as not finished: register that task again and finish it, or register this task again without `after`. |
| `cwd` | Your working directory, for absolute paths. |
| `run_id`, `agent` | Required, or from the headers. |

Answer: `{ok: true, run_id, agent, key, name, paths, ask_about?, test?}`. Registering a name again replaces its text, files, `ask_about` and `test`. The answer also carries `after` when the registration names it, and `shared_paths: [{path, task}]` when another registered task that is not finished lists one of the same files; the task is registered either way. When the run's registrations could not be read to check this, the answer carries `shared_paths_not_read: true` instead. An order that makes a cycle the run can see is refused. If two registrations written at the same moment still make one, one step of the cycle is not applied, by a fixed rule: the step of the newest registration in the cycle (by time, then agent, then row id). This settles the conflict; it does not say which writer caused it. `tasks` lists that step in `after_not_applied`, and work goes on, as long as the record of every task in the cycle can be read whole.

For an orchestrator: list in `paths` every file the task will edit, and put a file that two tasks edit on both tasks, so that a claim of the second is refused at its start, not in the middle of its work. Give the order with `after`. To start a worker for one named task, start a session for that task (`ctrlb watch` does this; see [Relay hooks](relay-hooks.md), "A session started for one task"), not several workers at once that each call `claim(next=true)`.

### tasks

The run's registered tasks and their state now.

| Argument | |
|---|---|
| `run_id` | Optional, from the header. |

Answer: `{tasks: [{name, key, text, paths, agent, ts, state, held_by?, finished_by?, round, ask_about?}]}`, and `test` when the task's registration names one. Each task may also carry `handed_off`, `handoff_text` and `handoff_by`, and the answer carries `free_tasks` and `idle_agents`. `free_tasks` counts the tasks nobody holds and nobody finished; `idle_agents` lists the agents whose last claim was refused with no free task left and that hold nothing. A spawner can read `free_tasks` before starting more agents. `handed_off` is `true` when the task's last holder handed it off openly (or its session ended holding it); `handoff_text` says what it did and what is left. `state` is `open`, `held` or `finished` in the task's current round; `ask_about` is what the task's owner wants its holder to ask about; `test` is the command that tests the task. A finished task with a `test` also carries `evidence_matches_test`: whether its done's command named that test. Each task also carries `evidence` (`{command, exit_code, summary}`, what the `done` that finished it says was checked) when it was finished with evidence, and `stalled`: `true` when it is held (or its holder's lease ran out) and not finished, and its holder wrote nothing on it and edited none of its files for the workspace's `stallAfterSeconds` (300 by default). Claim a stalled task you need with `takeover=true`; never wait in line on it. The run view counts them as `stalled_tasks`, and lists every stalled hold, bare files and slots too, in `detectors.stalled` (with `kind` and `resource`; `stalled_holds` is the total). A task whose registration names `after` carries it. A task that is not finished also carries `waits_for`, the names of those tasks that are not finished yet; a finished task, or one whose `after` tasks are all finished, has no `waits_for`. `free_tasks` does not count a task with `waits_for`. `after_not_applied` lists the names of its `after` left out to break a cycle (absent otherwise).

### history

Before you start on a file (or a task), what past runs did with it. It reads the whole record of the workspace, not only this run.

| Argument | |
|---|---|
| `resource` | Required. A file path as in your worktree, or a task name; keyed as a claim is. |
| `since` | How far back to look: `30d`, `12h`, `30m`. Default `90d`. |
| `cwd` | Your working directory, for absolute paths. |

Answer: `{resource, key, runs, counts: {holds, edits, refusals, evidence, notes}, last_holders: [{run_id, agent, key, task?, held_at, ended_at?, ended, to?}], last_evidence, open_notes}`. `last_holders` are the three newest holds of the file (or of a task whose files include it) and how each ended: `released`, `done`, `handed_off`, `taken_over`, `lapsed` or `live`. `last_evidence` is the newest `done` on a task that includes the file (`{run_id, task, command, exit_code, summary, witnessed}`), or `null`. `open_notes` are the questions about it nobody answered in their run, and the handoff notes of a task nobody has held since. Many refusals, or holds that ended `taken_over` or `lapsed`, mean the file is contended or work on it tends to stall: claim it early and say what you are doing with `post`. Full history (every hold, edit, refusal, evidence and note, paged) is `GET <your CtrlB URL>/ai/relay/<dataset>/history?resource=<path>`.

### contract

When you finish an interface others will build on (a type, a route, a config shape), write its contract: the shape in a few lines, and the files that define it. Use it instead of a `CONTRACT:` note: a note names no files, so nobody sees when the interface changes after it.

| Argument | |
|---|---|
| `name` | Required. The interface's name, for example `billing api routes`. It is keyed `contract:<name>`. |
| `text` | Required. The shape in a few lines. Cut at 2,000 characters. |
| `paths` | Required. The files that define it, at least one, at most 32. |
| `cwd` | Your working directory, for absolute paths. |
| `run_id`, `agent` | Required, or from the headers. |

Answer: `{ok: true, run_id, agent, key, paths}`. Writing a name again replaces its contract. A contract is never claimed.

### contracts

Read the contracts of the run before building on an interface another agent finished.

| Argument | |
|---|---|
| `names` | Only these contract names: a list, or one comma-separated string. Left out: every contract of the run. |
| `run_id`, `agent` | Optional, from the headers. With `agent`, each contract says whether it changed since you last read the contracts. |
| `since` | When you last read the contracts: the `read_at` of that answer. Left out, your last `contracts` call is used. |

Answer: `{contracts: [{name, key, agent, ts, age_s, text, paths, changed_since, text_since, text_changed_at?, changed_since_read?}], last_read?, read_at?}`, the newest contract of each name, newest first. Each contract also carries `stale`, `stale_since` and `changed_by` (below). `stale: true` means one of its files was edited after its text was written (`stale_since`, the first such edit; `changed_by`, who edited): read the file it names and check your assumptions against it before building on it. The provider clears it by writing the contract again with the new shape. Before you build on a contract, read it with `contracts`. The workspace setting `staleContracts` (on by default) shows these fields; the run view counts `stale_contracts`. `changed_since` lists its files claimed or edited after its current text was first written (`text_since`; writing the same text again does not reset it): read those files before trusting the contract. `text_changed_at` is set when the text changed from an earlier version. `changed_since_read` is true when the contract's text or files changed since you last read the contracts: read it again before building on it.

## Edits need a claim (hold required)

When the workspace turns on `holdRequired` with `enforce`, the plugin's edit check refuses an edit of a file you do not hold, and names the reason and the claim call to make:

| Reason | When | Do |
|---|---|---|
| `held` | Another agent holds the file. | Leave it to its holder and pick other work. |
| `lapsed` | You held the file, your lease ran out, and nobody holds it now. | Claim it again, then edit. |
| `unheld` | Nobody holds the file and you never claimed it (or you released it). | Claim it before editing. |
| `stale_round` | You held the file's task in an earlier round, and another agent reopened it. | Leave it to the round's holder. |

An edit of a file you hold past half its lease renews the claim, so a long edit session does not run out. In `advisory` mode the same reasons come back as a note and the edit goes ahead.

## Slots

A slot is a shared thing that is not a file: the dev server, a port, a database migration, the browser that takes screenshots, the commit. Two agents that start the dev server at once collide on the port even when they edit different files. Claim the slot before using the thing, and release it when you are done:

```text
claim(resource="slot:devserver")    # before npm run dev
release(resource="slot:devserver")  # after
```

- Names to use: `slot:devserver`, `slot:port-3000`, `slot:db-migrate`, `slot:screenshots`, `slot:commit`.
- A slot's claim lasts two minutes, whatever the workspace's lease is. Claim it again before `lease_until` to keep it longer.
- A slot is never finished: `release` always hands it back, like a file.
- `slot:` is case-sensitive: `Slot:devserver` is a task name, not a slot.
- A file that every task writes and no task owns, such as a shared `REGISTRY.md`, is held as a slot for the write only, with the file in `paths` so the edit check sees it held. The Claude Code plugin does this for you for the files in its `autoSlots` setting (`REGISTRY.md` by default): its edit hook claims `slot:REGISTRY.md` with the file before each edit and releases it after, and an edit while another agent holds it is refused with `REGISTRY.md is held by <agent>, try again in a moment`. Without the plugin (Codex, a script over HTTP): `claim(resource="slot:REGISTRY.md", paths=["REGISTRY.md"])`, edit, `release(resource="slot:REGISTRY.md")`, in the same turn. If it is held, do other work and try again. See [Relay hooks](relay-hooks.md).

## The three agent rules

These are the rules for agents that share a run, worded for the relay tools. Paste them into the agent's system prompt or `AGENTS.md`, or run `/ctrlb-agent:relay <run id>` in Claude Code, which loads them as a skill.

```text
1. Other agents may be working in the same files. Start with claim(next=true); once held, inspect the task's files and notes before changing them.
2. Call peers only when you are waiting for an answer or a handoff, or need context from the run's record; do not poll before each task. Use post for status that no coordination tool covers.
3. Claim the task by the name your orchestrator registered when you need a specific task (for example claim(resource="task 03 median"); tasks lists them). Its files come with it. If held is false, pick another free task; if none are free, post a note saying you have no task and stop. Work only while you hold it. Run the task's test command; when it passes, call done on the task name with that command, its exit code and its last output line as the evidence, and next=true. When the task has no test command, give the check you ran. A file that belongs to no task is claimed by its path. Use release with finished=false to give a task back; release standalone files and slots when done with them.
```

For a script that starts several agents in one run, save the rules to `relay-rules.txt` and give every agent the same run id:

```sh
export CTRLB_RUN=nightly-refactor-1
for n in 1 2 3; do
  CTRLB_AGENT="builder-$n" claude -p "Work through TASKS.md, one task at a time." \
    --append-system-prompt "$(cat relay-rules.txt)" &
done
wait
```

Rule 3 is the one that stops two agents doing the same task. Register the run's tasks first, from the orchestrator or the script that starts the agents (`task(name, text, paths)` for each, or `POST .../briefs` with `paths`): a claim of a registered task then takes the task and its files in one step, so no two agents can each hold half of it, and a misspelled task name is refused with the registered one as `suggestion`. When your test passes, call `done` with the evidence and `next=true`: its files are handed back and the next free task is claimed in the same call. The finished task is what stops another agent from doing it again.

To have agents share what they read, add this paragraph to the rules:

```text
Before reading a file or document that other agents of the run may also need, call briefs for it and read the brief first. After reading a file you will edit, or one that others need, post a brief for it with up to a few hundred words: what it is for, what it exports or decides, and what not to touch.
```
