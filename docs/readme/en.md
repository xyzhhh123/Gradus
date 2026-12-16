<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/banner-dark.svg">
  <img src="../../docs/banner-light.svg" alt="Gradus" width="440">
</picture>

[![CI](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml/badge.svg)](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab?style=flat-square)
![License MIT](https://img.shields.io/badge/license-MIT-3da639?style=flat-square)
![Status pre-1.0](https://img.shields.io/badge/status-pre--1.0-fb923c?style=flat-square)

**A layered coding-agent runtime.** Gradus turns model streams into tool-using sessions, and gives every session a private copy of the workspace that merges back when the session ends.

[English](en.md) · [中文](../../README.md) · [日本語](ja.md) · [한국어](ko.md) · [Español](es.md) · [Français](fr.md) · [Deutsch](de.md)

<br>

<img src="../../docs/web-ui.gif" alt="The Gradus web UI: a session streaming a reply and running a bash tool call" width="820">

<sub>One turn: streaming reply → <code>bash</code> tool call → its result.</sub>

</div>

Needs Python 3.13 plus a model: three lines in `.env`. Full steps in [Quick start](#-quick-start).

```bash
git clone https://github.com/xyzhhh123/Mneme.git
git clone https://github.com/xyzhhh123/Gradus.git
cd Gradus && uv sync
uv run gradus
```

## 🎯 Why Gradus

Three claims that separate it from the usual agent harness.

1. 🧠 **The session owns the transcript, not the provider.** History is stored provider-neutral and translated per request, so one session can move between Anthropic, OpenAI, and Gemini-style endpoints mid-conversation. Vendor-private fields such as thinking-block `signature` do not survive the trip; everything else does.
2. 📦 **The agent never edits your workspace directly.** Every session runs against a copy — a `git worktree` when the workspace is a repository, a filtered tree otherwise — and changes merge back only on close. A killed session costs you nothing.
3. 🧰 **It is a runtime, not an app.** Four packages, imports pointing one way. `ai` knows nothing above it, so you can take the protocol layer and leave the rest; `agent` hands you a loop and a facade with no CLI attached.

## ✨ Highlights

- 🔌 **Four model protocols, one internal shape** — Anthropic Messages, OpenAI Chat Completions, OpenAI Responses, and Gemini reduce to one message model plus 12 streaming events. Gemini follows the documented format and is still **in testing** (no live endpoint verified).
- 🔁 **A tool loop with real control** — one async loop, 9 hooks, 9 run-level events, parallel tool execution, `steer` / `follow_up`, cancellation, and retries.
- 🛡️ **Sandboxed execution** — `restricted` on Windows with no admin rights, plus `appcontainer` (deprecated), `docker`, and `local`. See [The sandbox](#-the-sandbox).
- 👥 **More than one agent** — multi-agent teams, background tasks, scheduled jobs, and transcript recall ship as tools in the `coding` layer.
- 🧩 **MCP and extensions** — project-scoped MCP servers with explicit trust and OAuth, plus Python tools, slash commands, and `SKILL.md` skills loaded from `.gradus/`.
- 🐍 **Codemode** — the model writes Python that calls `tools.*`; only `text()` / `return` enters the context.
- 💾 **Sessions and context** — JSONL history, resume, token budgeting, automatic compaction, mid-session model switching.

## 📊 SWE-bench Verified (22-task subset)

Gradus ran these 22 tasks on Modal with DeepSeek V4.1 Flash.

- **19/22 (86.36%)** — Raw score from the official harness
- **22/22 (100%)** — After [accounting for environment failures](../../bench/grade.py)

All 18 target tests passed across the three remaining `requests` tasks. Four regression tests failed TLS certificate verification. The same tests also failed with the reference patches.

<details>
<summary>Task distribution (22 tasks across 11 repositories)</summary>

| Repository | Tasks | PR # | Resolved by the harness |
|---|---:|---|---:|
| `psf/requests` | 3 | 1724, 1766, 1921 | 0/3 |
| `pylint-dev/pylint` | 3 | 4604, 4661, 4970 | 3/3 |
| `pytest-dev/pytest` | 3 | 5262, 10051, 10081 | 3/3 |
| `django/django` | 2 | 10097, 10880 | 2/2 |
| `pydata/xarray` | 2 | 2905, 3095 | 2/2 |
| `scikit-learn/scikit-learn` | 2 | 10297, 10844 | 2/2 |
| `sphinx-doc/sphinx` | 2 | 10323, 10435 | 2/2 |
| `sympy/sympy` | 2 | 11618, 12096 | 2/2 |
| `matplotlib/matplotlib` | 1 | 13989 | 1/1 |
| `mwaskom/seaborn` | 1 | 3069 | 1/1 |
| `pallets/flask` | 1 | 5014 | 1/1 |

[Full task list](../../bench/tasks-all-unique.jsonl)

</details>

## 🚀 Quick start

### 💻 Run the CLI

```bash
uv sync
```

Install it as a tool instead, if you would rather not keep a checkout around:

```bash
uv tool install --no-sources git+https://github.com/xyzhhh123/Gradus
```

The examples below then run as `gradus` rather than `uv run gradus`.

Create `<workspace>/.env` with one connection block:

```ini
GRADUS_SERVICE=kimi-compat
GRADUS_MODEL=kimi-k2.7-code
GRADUS_API_KEY=sk-...
```

```bash
uv run gradus                      # workspace = current directory
uv run gradus --workspace ../app   # or point it somewhere else
uv run gradus --sandbox docker     # auto -> restricted -> appcontainer -> docker -> local
```

A key alone cannot identify a provider, so the service, model, and key are configured together. CLI flags override `.env`, which overrides `~/.gradus/config.json`.

Inside the REPL: `/reload` rebuilds tools and extensions, `/command` and `/skill:name` expand saved prompts, and `exit` / `Ctrl-D` leaves.

<div align="center">

  <img src="../../docs/cli-demo.gif" alt="A Gradus CLI session: one question, two tool calls, then a four-item answer" width="900">

  <sub>Recorded in Windows Terminal: one turn, two tool calls, then the answer.</sub>

</div>

### 🌐 Run the web UI

Two processes: the Python host and the browser bundle. Start the host:

```bash
uv sync --extra web
uv run gradus-serve --port 8765 --token dev
```

It prints the address with the token in it. Building the bundle, the dev proxy, the token rules, mock mode, the model picker and theme switching: **[docs/web-ui.md](../../docs/web-ui.md)**.

### 🧠 Persistent memory

Gradus uses durable memory through the independently maintained **[Mneme](https://github.com/xyzhhh123/Mneme)** package. For source development, `uv sync` installs an editable package from the sibling `../Mneme` checkout; Git and packaged installs use the Mneme Git dependency from project metadata. Memory is disabled by default. Enable it in the workspace `.env`:

```ini
GRADUS_MEMORY=true
GRADUS_MEMORY_PROACTIVE=ask
```

`gradus` and `gradus-serve` then expose `memory` / `memory_help` / `remember` / `memory_promote` / `forget` and the Web memory panel. `GradusScopeResolver` owns project/thread/benchmark scope selection; the model cannot choose scope. After a session closes, the background Dreaming worker creates note, playbook, topic, and wiki pages. Data lives under `~/.gradus/memory/` by default; set `MNEME_HOME` to use another directory. Run `uv run gradus-memory --help` for management commands.

Dreaming scope clustering prefers embedding-vector neighbors. If embeddings are not configured or semantic retrieval fails, it falls back to title/body term overlap and Markdown graph neighbors.

### 🧪 Run the tests

```bash
uv run pytest -q
```

The full offline suite runs in about a minute. Another 15 are live checks that skip by default: sandbox contracts need `GRADUS_SANDBOX_LIVE=1`, container tests need `GRADUS_DOCKER_LIVE=1`.

## 🔒 The sandbox

| Backend | When it is used | Boundary |
| --- | --- | --- |
| 🪟 `restricted` | Windows; `auto` picks it first | Restricted token (synthetic SID + logon SID + `Everyone`): reads follow your account, writes only land in the copy and scratch. **No network isolation.** No admin, no extra install. |
| 🪟 `appcontainer` | Windows; only when `restricted` is unavailable | AppContainer token, no network, Job Object kills child processes. **Deprecated**: kept working, no further work. |
| 🐳 `docker` | Docker engine available | Container with `--network none`, memory / CPU / PID limits. **In testing**: kept as a cross-platform fallback, not yet verified against a live engine. |
| 🏠 `local` | Fallback | None; commands run with your user privileges |

A sandbox session never edits your workspace directly. It gets a private copy — `git worktree` when the workspace is a git repository, a filtered tree copy otherwise — and the file tools and commands both operate on that copy. On close, added and modified files are written back, deletions are applied, and a failed merge keeps the copy and prints its path. Copies left behind by a killed process are removed on the next start.

### 🔁 Session workspace lifecycle

```mermaid
flowchart LR
    W["Host workspace"] -->|create session| C["Private worktree<br/>or filtered copy"]
    C --> T["File tools + sandbox commands"]
    T --> R{"Close or stop"}
    R -->|normal close| M["Merge additions and edits<br/>apply deletions"]
    M --> W
    R -->|crash or cancel| K["Keep or clean stale copy"]
    K --> W
```

Three boundaries worth stating plainly:

- ⚠️ **`restricted` does not block the network.** The write boundary is real; the network is not. Use `docker` when a command must be offline.
- 🔒 **Command approval stays on.** The copy protects the host from accidental damage; it does not make arbitrary commands safe.
- 🚫 **MCP server processes are not sandboxed.** They run on the host with your privileges. A stdio server's default `cwd` is pointed at the copy so its relative paths line up, but HTTP servers and absolute paths still reach the host.

## 🧱 Architecture

```mermaid
flowchart TB
    Host["gradus/host<br/>Web · CLI · Wire"] --> Coding["gradus/coding<br/>Session · Tools · Permissions"]
    Coding --> Agent["gradus/agent<br/>Loop · Hooks · Queues"]
    Agent --> AI["gradus/ai<br/>Providers · Stream events · Transport"]
```

Dependencies only point down. `ai` imports neither `agent` nor `coding`; `agent` never imports `coding`; `coding` never imports `host`.

### 🔄 One-turn runtime

```mermaid
sequenceDiagram
    autonumber
    participant H as Host
    participant C as Coding session
    participant A as Agent loop
    participant P as Provider
    participant T as Tool + sandbox
    H->>C: user prompt
    C->>A: messages + tools
    A->>P: stream request
    P-->>A: 12 stream events
    A-->>C: assistant deltas + run events
    A->>T: tool call
    T-->>A: result or approval
    A->>P: continue turn
    P-->>A: final answer
    A-->>C: done + new messages
    C-->>H: streamed response
```

### 📐 Design principles

1. ⬇️ **Dependencies point down only.** Upper layers may call lower ones; lower layers never see upper ones.
2. 📡 **Events are the interface.** The 12 `ai` events are forwarded unchanged by `agent`, which only adds run-level events.
3. ⚡ **Async all the way down.** `Provider.stream()`, `run_loop()`, and `AgentTool.execute()` are async; the loop never blocks on I/O.
4. 🔧 **Tools belong to the upper layer.** `agent` defines the `AgentTool` protocol; file, search, and shell implementations live in `coding`.

## 🐍 Python API

`run_loop()` takes a provider and a message list and runs one turn; `Agent` keeps state across turns and owns the connection pool. Both are async, and neither needs the CLI, the sandbox, or a config file.

Run one turn offline — no network, no API key:

```python
async for event in run_loop(provider, [UserMessage("hi")], LoopConfig(system="")):
    if isinstance(event, AgentDone):
        print(event.new_messages[-1].content[0].text)
```

Full examples — building the fake provider, talking to a real model, sharing a connection pool — are in **[docs/python-api.md](../../docs/python-api.md)**.

## 📖 Reference

### 🚩 CLI flags

Every flag, the config precedence order, and the REPL commands: **[docs/cli.md](../../docs/cli.md)**.

### 📁 Layout

```
Gradus/
├── gradus/   # ai · agent · coding · host
├── bench/    # benchmark harness
└── web/      # browser bundle
```

Python 3.13 · runtime dependencies: `httpx`, `httpx2`, `jsonschema`, `mcp`, and the sibling `Mneme` development project (its Git package for published installs) · managed with `uv`.

## 📚 Documentation

| Layer | README | Design | Plan |
| --- | --- | --- | --- |
| `ai` | [README](../../gradus/ai/README.md) | [design](../../gradus/ai/docs/design.md) | [plan](../../gradus/ai/ai_plan.md) |
| `agent` | [README](../../gradus/agent/README.md) | [design](../../gradus/agent/docs/design.md) | [plan](../../gradus/agent/agent_plan.md) |
| `coding` | [README](../../gradus/coding/README.md) | [design](../../gradus/coding/docs/design.md) | [plan](../../gradus/coding/coding_plan.md) |

Background reading in `gradus/coding/docs/`: [sandbox](../../gradus/coding/docs/sandbox.md) · [context design](../../gradus/coding/docs/context_design.md) · [multi-agent](../../gradus/coding/docs/multi_agent.md) · [background tasks](../../gradus/coding/docs/background_tasks.md) · [cron tasks](../../gradus/coding/docs/cron_tasks.md) · [recall](../../gradus/coding/docs/recall.md).

## 🙏 Acknowledgements

Gradus's layering, event model, and tool contract were informed by these open-source projects:

- **Pi** (`@earendil-works/pi-agent-core`): reference for the agent loop, hook system, steering / follow-up, and tool protocol.
- **OpenCode**: reference for API and tool design.

Context budgeting, compaction timing, and recall were compared against these projects; the point-by-point comparison is in [`context_reference.md`](../../gradus/coding/docs/context_reference.md):

- **Codex**: budget as a percentage of the raw window, summary-based compaction.
- **Hermes** (hermes-agent): the most conservative of the set — subtract the output reservation first, then apply a ratio, with a 64K floor and an 85% ceiling.
- **DeepSeek Harness (DSH)**: 80% of the raw window, summary-based compaction.
- **Reasonix** (deepseek-reasonix): 90% of the raw window.

Gradus is released under the [MIT License](../../LICENSE).
