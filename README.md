<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
  <img src="docs/banner-light.svg" alt="Gradus" width="440">
</picture>

[![CI](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml/badge.svg)](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab?style=flat-square)
![License MIT](https://img.shields.io/badge/license-MIT-3da639?style=flat-square)
![Status pre-1.0](https://img.shields.io/badge/status-pre--1.0-fb923c?style=flat-square)

**分层的 Coding Agent 运行时。** Gradus 把模型的流式输出变成能调用工具的会话，并给每个会话一份私有的 workspace 副本，会话结束时再合回宿主。

[English](docs/readme/en.md) · [中文](README.md) · [日本語](docs/readme/ja.md) · [한국어](docs/readme/ko.md) · [Español](docs/readme/es.md) · [Français](docs/readme/fr.md) · [Deutsch](docs/readme/de.md)

<br>

<img src="docs/web-ui.gif" alt="Gradus Web UI：一个会话正在流式输出，并调用 bash 工具" width="820">

<sub>一个回合：流式回复 → <code>bash</code> 工具调用 → 结果。</sub>

</div>

需要 Python 3.13，以及一个模型（`.env` 里三行）。完整步骤见[快速开始](#-快速开始)。

```bash
git clone https://github.com/xyzhhh123/Mneme.git
git clone https://github.com/xyzhhh123/Gradus.git
cd Gradus && uv sync
uv run gradus
```

## 🎯 为什么是 Gradus

三条与常见 agent 外壳不同的主张。

1. 🧠 **历史属于会话，不属于厂商。** 历史以厂商中立的表示存储，每次请求再由当前 provider 翻译，所以一个会话可以在对话中途换到 Anthropic、OpenAI、Gemini 风格的端点。厂商私有字段（如 thinking block 的 `signature`）在转换中不会保留，其余都会。
2. 📦 **agent 不直接改你的 workspace。** 每个会话跑在副本上 —— 是 git 仓库就用 `git worktree`，否则用过滤过的目录树 —— 关闭时才合回。进程被杀，你没有任何损失。
3. 🧰 **它是运行时，不是应用。** 四个包，import 单向。`ai` 对其上层一无所知，所以你可以只取协议层；`agent` 给你循环与门面，不附带 CLI。

## ✨ 特性

- 🔌 **四种模型协议，一套内部形状** —— Anthropic Messages、OpenAI Chat Completions、OpenAI Responses、Gemini 统一成一套消息模型与 12 个流式事件。Gemini 按官方格式实现，仍是**测试中**（尚未用真实端点验证）。
- 🔁 **真正可控的工具循环** —— 单层异步循环、9 个 hook、9 个运行级事件、并行工具、`steer` / `follow_up`、取消与重试。
- 🛡️ **沙箱执行** —— Windows 免管理员即可用的 `restricted`，另有 `appcontainer`（已弃用）、`docker`、`local`。见[沙箱](#-沙箱)。
- 👥 **不止一个 agent** —— 多 agent 团队、后台任务、定时任务、历史召回，都以工具形式内置在 `coding` 层。
- 🧩 **MCP 与扩展** —— 项目级 MCP server（显式信任 + OAuth），以及从 `.gradus/` 加载的 Python 工具、斜杠命令与 `SKILL.md` 技能。
- 🐍 **Codemode** —— 模型写 Python 调用 `tools.*`，只有 `text()` / `return` 的结果进入上下文。
- 💾 **会话与上下文** —— JSONL 历史、断点恢复、token 预算、自动压缩、会话中途换模型。

## 📊 SWE-bench Verified（22 题子集）

Gradus 使用 DeepSeek V4.1 Flash 在 Modal 上运行了这 22 道题。

- **19/22 (86.36%)** — 官方评测脚本原始结果
- **22/22 (100%)** — 按[项目评分规则](bench/grade.py)扣除环境影响后

其余 3 道 `requests` 题的 18 项目标测试全部通过。影响评分的 4 项回归测试均因 TLS 证书验证失败而报错，换用官方参考补丁后，同样的测试也未通过。

<details>
<summary>题目分布（11 个仓库，共 22 题）</summary>

| 上游仓库 | 题数 | PR # | 原始通过数 |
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

[完整题单](bench/tasks-all-unique.jsonl)

</details>

## 🚀 快速开始

### 💻 运行 CLI

```bash
uv sync
```

不想保留仓库副本的话，也可以直接装成工具：

```bash
uv tool install --no-sources git+https://github.com/xyzhhh123/Gradus
```

下面的示例把 `uv run gradus` 换成 `gradus` 即可。

在 `<workspace>/.env` 里写一段连接配置：

```ini
GRADUS_SERVICE=kimi-compat
GRADUS_MODEL=kimi-k2.7-code
GRADUS_API_KEY=sk-...
```

```bash
uv run gradus                      # workspace 就是当前目录
uv run gradus --workspace ../app   # 或者指到别处
uv run gradus --sandbox docker     # auto -> restricted -> appcontainer -> docker -> local
```

光有 key 无法确定 provider，所以 service、model、key 必须一起配。优先级：CLI 参数 > `.env` > `~/.gradus/config.json`。

REPL 里：`/reload` 重建工具与扩展，`/command` 与 `/skill:name` 展开已存提示词，`exit` 或 `Ctrl-D` 退出。

<div align="center">

  <img src="docs/cli-demo.gif" alt="Gradus 的一个 CLI 会话：一次提问、两次工具调用，然后给出答案" width="900">

  <sub>在 Windows Terminal 里实录：一个回合、两次工具调用，然后给出答案。</sub>

</div>

### 🌐 运行 Web UI

两个进程：Python host 与浏览器 bundle。先起 host：

```bash
uv sync --extra web
uv run gradus-serve --port 8765 --token dev
```

它会打印带 token 的地址。构建与开发代理、token 规则、mock 模式、模型选择器与主题切换，见 **[docs/web-ui.md](docs/web-ui.md)**。

### 🧠 持久记忆

Gradus 通过独立安装的 **[Mneme](https://github.com/xyzhhh123/Mneme)** 包使用长期记忆。源码开发时 `uv sync` 从同级 `../Mneme` 安装 editable 包；从 Git URL 安装时使用项目元数据中的 Mneme Git 依赖。记忆功能默认关闭。在 workspace 的 `.env` 中启用：

```ini
GRADUS_MEMORY=true
GRADUS_MEMORY_PROACTIVE=ask
```

启动 `gradus` 或 `gradus-serve` 后会出现 `memory` / `memory_help` / `remember` / `memory_promote` / `forget` 工具与 Web 记忆面板。`GradusScopeResolver` 负责 project/thread/benchmark scope，模型不能自行选择 scope。会话关闭后，后台 Dreaming worker 自动生成 note、playbook、topic 和 wiki。数据默认保存在 `~/.gradus/memory/`，可用 `MNEME_HOME` 指定其他目录；`uv run gradus-memory --help` 可查看管理命令。

Dreaming 的 scope 聚类会优先使用 embedding 向量邻居；未配置 embedding 或向量检索失败时，自动退回标题/正文词面和 Markdown graph 邻居。

### 🧪 运行测试

```bash
uv run pytest -q
```

离线默认跑完整套件，约 1 分钟。另有 15 个实机用例默认跳过：沙箱契约需要 `GRADUS_SANDBOX_LIVE=1`，容器测试需要 `GRADUS_DOCKER_LIVE=1`。

## 🔒 沙箱

| 后端 | 使用时机 | 边界 |
| --- | --- | --- |
| 🪟 `restricted` | Windows；`auto` 首选 | 受限令牌（合成 SID + logon SID + `Everyone`）：读跟随你的账户，写只落在副本与 scratch。**不隔离网络。** 免管理员，无需额外安装。 |
| 🪟 `appcontainer` | Windows；仅当 `restricted` 不可用 | AppContainer 令牌，无网络，Job Object 杀子进程。**已弃用**：保持可用，不再投入。 |
| 🐳 `docker` | 有 Docker engine | 容器，带 `--network none`、内存 / CPU / PID 限制。**测试中**：作为跨平台兜底保留，尚未用真实 engine 验证。 |
| 🏠 `local` | 兜底 | 无；命令以你的用户权限运行 |

沙箱会话从不直接改你的 workspace。它拿到一份私有副本 —— 是 git 仓库就用 `git worktree`，否则用过滤后的目录树 —— 文件工具与命令都作用在副本上。关闭时，新增与修改的文件写回，删除被执行；合并失败则保留副本并打印其路径。被强杀进程留下的副本，会在下次启动时清理。

### 🔁 会话 Workspace 生命周期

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

有三条边界值得直说：

- ⚠️ **`restricted` 不拦网络。** 写边界是真的，网络边界不是。命令必须离线时用 `docker`。
- 🔒 **命令审批仍然开着。** 副本保护宿主免于误伤，但不等于让任意命令变安全。
- 🚫 **MCP server 进程不在沙箱内。** 它们以你的权限跑在宿主上。stdio server 的默认 `cwd` 会指到副本上，让相对路径对得上，但 HTTP server 与绝对路径仍然触达宿主。

## 🧱 架构

```mermaid
flowchart TB
    Host["gradus/host<br/>Web · CLI · Wire"] --> Coding["gradus/coding<br/>Session · Tools · Permissions"]
    Coding --> Agent["gradus/agent<br/>Loop · Hooks · Queues"]
    Agent --> AI["gradus/ai<br/>Providers · Stream events · Transport"]
```

依赖只能向下。`ai` 不 import `agent` / `coding`；`agent` 不 import `coding`；`coding` 不 import `host`。

### 🔄 单回合运行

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

### 📐 设计原则

1. ⬇️ **依赖只能向下。** 上层可以调下层，下层永远看不到上层。
2. 📡 **事件即接口。** 12 个 `ai` 事件被 `agent` 原样转发，只追加运行级事件。
3. ⚡ **全链路异步。** `Provider.stream()`、`run_loop()`、`AgentTool.execute()` 都是 async；循环从不阻塞在 I/O 上。
4. 🔧 **工具属于上层。** `agent` 定义 `AgentTool` 协议；文件、搜索、shell 的实现活在 `coding`。

## 🐍 Python API

`run_loop()` 接受一个 provider 与消息列表，跑完一轮；`Agent` 在同一条循环上保留跨轮状态与连接池。两者都是 async，不需要 CLI、沙箱或配置文件。

离线跑通一轮，无需网络与 API key：

```python
async for event in run_loop(provider, [UserMessage("hi")], LoopConfig(system="")):
    if isinstance(event, AgentDone):
        print(event.new_messages[-1].content[0].text)
```

完整示例 —— fake provider 的构造、接真实模型、连接池复用 —— 见 **[docs/python-api.md](docs/python-api.md)**。

## 📖 参考

### 🚩 CLI 参数

全部参数、配置优先级与 REPL 命令：**[docs/cli.md](docs/cli.md)**。

### 📁 目录

```
Gradus/
├── gradus/   # ai · agent · coding · host
├── bench/    # 基准测试框架
└── web/      # 浏览器 bundle
```

Python 3.13 · 运行依赖：`httpx`、`httpx2`、`jsonschema`、`mcp`、同级的 `Mneme` 开发项目（发布安装时使用其 Git 包）· 环境用 `uv` 管理。

## 📚 文档

| 层 | README | 设计 | 计划 |
| --- | --- | --- | --- |
| `ai` | [README](gradus/ai/README.md) | [设计](gradus/ai/docs/design.md) | [计划](gradus/ai/ai_plan.md) |
| `agent` | [README](gradus/agent/README.md) | [设计](gradus/agent/docs/design.md) | [计划](gradus/agent/agent_plan.md) |
| `coding` | [README](gradus/coding/README.md) | [设计](gradus/coding/docs/design.md) | [计划](gradus/coding/coding_plan.md) |

`gradus/coding/docs/` 下的延伸阅读：[沙箱](gradus/coding/docs/sandbox.md) · [上下文设计](gradus/coding/docs/context_design.md) · [多 agent](gradus/coding/docs/multi_agent.md) · [后台任务](gradus/coding/docs/background_tasks.md) · [定时任务](gradus/coding/docs/cron_tasks.md) · [历史召回](gradus/coding/docs/recall.md)。

## 🙏 致谢

Gradus 的分层、事件模型与工具契约参考了这些开源项目：

- **Pi**（`@earendil-works/pi-agent-core`）：agent 循环、hook 体系、steering / follow-up、工具协议的参照。
- **OpenCode**：API 与工具设计的参照。

上下文预算、压缩时机与召回策略对照了下面几家，逐项比较见 [`gradus/coding/docs/context_reference.md`](gradus/coding/docs/context_reference.md)：

- **Codex**：以裸窗口百分比划定预算，摘要式压缩。
- **Hermes**（hermes-agent）：最保守的一档 —— 先扣掉输出预留，再按比例，另有 64K 下限与 85% 上限。
- **DeepSeek Harness（DSH）**：裸窗口 80% 的预算口径，摘要式压缩。
- **Reasonix**（deepseek-reasonix）：裸窗口 90% 的预算口径。

Gradus 以 [MIT 许可](LICENSE)发布。
