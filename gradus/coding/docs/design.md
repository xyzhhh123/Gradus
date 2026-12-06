# coding 层设计

## 1. 定位

`coding` 是 Gradus 的产品层。它不定义循环与协议，只决定「用什么模型、拿什么工具、在什么权限下、把结果给谁看」。

## 2. 依赖方向

```
coding  ->  agent  ->  ai
```

- `coding` 可以使用下层的全部公开接口，包括 `Agent.connect` / `Agent.aclose`、`AgentHooks`、`AgentTool`、`create_provider`。
- `coding` 不修改下层协议。需要新的 hook 点或事件字段时，先改 `agent`，再回来用。
- `coding` 独占：环境变量、API key、连接池生命周期、文件系统与子进程访问。

## 3. 装配关系

一次会话的对象图：

```text
config.load()            -> ModelSpec
session.Session
  ├── httpx.AsyncClient          # 进程级，所有会话共用
  ├── create_provider(spec, key, client=pool)
  └── Agent.connect(..., client=pool)   # 每会话一个，历史隔离
cli
  └── agent.prompt() -> AsyncIterator[AgentEvent] -> render.render()
```

连接池的创建、首次连接与关闭时机见 `agent/docs/design.md` §7.1；`coding` 只负责在进程退出或会话销毁时调用 `aclose()`。

配置来源与优先级：`overrides`（CLI 参数）> `env`（注入的环境变量）> `os.environ` > 配置文件。配置文件默认 `~/.gradus/config.json`（用户级，避免把 key 提交进仓库），可用 `--config` 指定；字段为 `service` / `provider` / `model` / `base_url` / `api_key` / `context_window` / `max_output_tokens`，未知字段直接报错。字符串里的 `${NAME}` 展开成同名环境变量，未设置时报错，便于文件里只写 `${ANTHROPIC_API_KEY}`。默认文件不存在视为没有配置；`--config` 指向的文件不存在则报错。

文件另有两个只有文件才有的顶层键：`models` 是候选模型数组（每项字段与顶层相同、少了 `sandbox*`，可带显示名 `name`），供 Web 模型选择器使用；`active` 是上次在界面上选中的候选名，启动与重读时由 `with_active` 切回对应的 `spec`，名字对不上就保持顶层配置的模型。环境变量是一维的，装不下这张带多套凭证的表，所以候选与记忆都只从文件读。`GRADUS_HOME` 可覆盖默认的 `~/.gradus` 根目录；benchmark 和记忆 A/B 用它隔离配置、信任记录、扩展及事实库。

`service` 是内置服务商快捷名（表在 `gradus/ai/services.py`，与 `ai/scripts/record.py` 共用）：写 `"service": "deepseek"` 就带出 `provider` 与 `base_url`，不必手填。显式写的 `provider` / `base_url` 仍然生效——`base_url` 覆盖表里的地址，`provider` 与 `service` 的协议不一致时报错；服务商名未知时报错并列出可选值。

CLI 启动时先把 `<workspace>/.env` 里的键填入环境变量（`KEY=VALUE` / `export` / `#` 注释 / 值两侧引号；**文件优先**，同名环境变量会被文件里的值覆盖；空值视为未配置，跳过），再按上面的优先级取值。解析在 `gradus/ai/envfile.py`（`ai/scripts/record.py` 也要用，依赖方向只允许放在 `ai` 侧），与 `ai/scripts/record.py` 共用同一份规则。

`.env` 按「一套连接」组织：`GRADUS_SERVICE`（带出协议与 `base_url`）、`GRADUS_MODEL`、`GRADUS_API_KEY` 写在同一个块里，需要自定义端点时再写 `GRADUS_BASE_URL`。单靠 key 认不出服务商——同一协议下有多家（DeepSeek / Kimi / Qwen / GLM 都是 `openai_compat`），同一家又可能提供多种协议（Kimi 三种都有），key 也没有稳定可辨的前缀——所以端点与 key 必须成对出现；换服务商就整段替换，不做「key 反查服务商」的推断。`ai/scripts/record.py` 的 key 解析是「按协议的变量（`OPENAI_COMPAT_API_KEY` 等）优先，其次通用 `GRADUS_API_KEY`」，录制同一家的多种协议时只写一行通用 key 即可。

`headers` / `GRADUS_HEADERS` 是给网关用的**自定义请求头**，两种写法等价：配置文件里是对象（`"headers": {"x-org": "abc"}`），环境变量里是 `k=v;k=v`。值里的 `{run}` 由 `ai.base.expand_headers` 换成本次会话的随机 id——同一个 Provider 实例内稳定，换会话换一个，所以用户不用自己编会话 id。适配器在 `_headers()` 里把这些头并进每次请求，四个协议都支持。

**服务必需的头不用用户写**：`ai.services.SERVICE_HEADERS` 按服务登记「选了就必须带」的头（目前只有 `opencode-go` 的 `x-opencode-session`，缺了它端点回 400）。`Settings.headers` 是两者合并后的**实际值**，`Settings.explicit_headers` 只存用户自己写的那部分；换模型时按新条目的 `service` 重算（不能把上一家的头带过去），显式头始终覆盖服务默认头。默认服务没有登记头，所以除 OpenCode 之外的会话**一个多余的头都不会发**——这条由 `test_other_services_get_no_extra_headers` 钉住。

`{run}` 在**会话创建时**固化（`Session.connect`），不是每个 Provider 展开一次：摘要会新建 Provider，若各带一个 id，网关会把摘要路由到没缓存的机器——实测同一段前缀的 `cache_read` 从 18,560 掉到 0（见 `problem.md`）。

为什么不给 OpenCode 单独写一个适配器：它和 `openai_compat` 的线上形状一模一样（同一个 `/chat/completions`、同一套 `delta` / `finish_reason` / `usage` 映射），差别只有 base_url 与一个必需请求头，两件都是数据。判据是「要不要新写翻译代码」，见 `ai/docs/design.md` 的 `SERVICE_HEADERS` 一节。

## 4. 模块职责

| 文件 | 职责 |
| --- | --- |
| `config.py` | 从 JSON 配置文件、环境变量与 CLI overrides 读 key、`base_url`、模型名，产出 `Settings`（`ModelSpec` + key）；不做网络 |
| `session.py` | 建池、建 Provider、建 `Agent`；装配 `LoopConfig.system`（含项目规则文件）与 `AgentHooks`；会话文件的创建、恢复与链式落盘；超预算时触发压缩；处理 context-overflow 一次性恢复；持有后台任务表、定时任务表与完成门禁 |
| `changes.py` | 工作区修改账本：把文件工具、patch、Shell 推断出的变更写成 `change` 会话记录 |
| `completion.py` | 工作区修改后的通用证据复查门禁：修改后没有成功验证命令时，停止会被转成一次复盘轮 |
| `context.py` | token 估算（CJK 加权、真实 usage 做锚点）、压缩切点、旧消息摘要；不读写会话文件 |
| `paths.py` | 模型路径契约：只接受 workspace-relative POSIX，解析到副本内 canonical absolute path，并拒绝盘符/UNC/`..`/symlink realpath 越界 |
| `retry.py` | 运行级重试策略：同模型重试、退避、context-overflow 分类；不换模型 |
| `background.py` | 后台命令：任务表、独立 asyncio task、日志落盘、并发与存活上限；完成时回调 `Session`，不直接碰对话 |
| `schedule.py` | 定时任务：五段式 cron 解析与匹配、任务状态流转（待交付 / 重试上限）、`schedules.json` 原子读写；不启动运行，"到点谁来跑"由上层决定 |
| `tasks.py` | 任务图：节点与 `blocked_by` 依赖、认领与解锁、环检测、`tasks.json` 原子读写；不启动运行，"谁去跑节点"由上层决定 |
| `multiagent.py` | `Subagent` 与 `AgentTeam`：把就绪节点派给空闲子 agent，`ephemeral` / `persistent` 两种生命周期；建会话的函数与事件回调由上层注入 |
| `registry.py` | 工具装配：`ToolRegistry` 按名字去重、保持顺序；`ToolCatalog` 按 `direct` / `deferred` / `hidden` 分组；`FunctionTool` 把普通函数适配成 `AgentTool` |
| `mcp.py` | 读 `.gradus/mcp.json`（含项目信任）、连 MCP server（stdio / Streamable HTTP）、把远端工具投影成 `AgentTool`、单 server 失败隔离 |
| `oauth.py` | MCP 的 OAuth 支撑：token 文件存储、本地回调页、带 `auth` 的 HTTP 客户端 |
| `sandbox.py` | 执行环境：`local` / `docker`（**测试中**）/ Windows 后端；命令与 codemode 都通过它起进程 |
| `restricted.py` | Windows 目标后端：合成 SID + 受限令牌（`WRITE_RESTRICTED`），读跟随用户、写只在副本 |
| `win32.py` | 两个 Windows 后端共用的原语：管道、Job Object、最小环境块、命令行拼接、ACL |
| `appcontainer.py` | Windows AppContainer 后端（**已弃用**，保留可用、不再演进）：零安装的进程级边界，`powershell` 与 codemode 走它 |
| `workspace.py` | 沙箱自有 workspace：git worktree 优先、复制兜底；关闭时把改动合回宿主并清理副本 |
| `extensions.py` | 扫 `<workspace>/.gradus/extensions`，动态加载工具、斜杠命令与技能；单个文件失败只告警 |
| `tools/mcp_resources.py` | `list_mcp_resources` / `list_mcp_resource_templates` / `read_mcp_resource`；跨 server 汇总、分页、二进制落临时文件 |
| `render.py` | 把 `AgentEvent` 渲染成终端文本；不定义 hook、不做权限判断 |
| `permissions.py` | 优先读取 ToolCapability，再按路径 / 命令前缀判断放行、拒绝还是询问；执行前识别 Shell 源码写入；工具结果截断与脱敏 |
| `tools/files.py` | `read_file` / `write_file` / `edit` / `apply_patch` / `delete_file` |
| `tools/gitdiff.py` | 只读 `git_diff`：status/stat/patch/check，路径过滤，排除 `.gradus`，超限走 spill |
| `tools/search.py` | `grep`（内容）/ `glob`（路径）；跳过常见忽略目录，扫描在线程里跑 |
| `tools/shell.py` | `bash` / `powershell`；只在解释器存在时注册，命令在 workspace 内执行；`run_in_background` 转交 `background.py` |
| `tools/background.py` | `check_background`：只读后台任务表，列任务或读单个任务的输出尾部；从不启动或取消任务 |
| `tools/schedule.py` | `schedule_task` / `manage_schedules`：增删查定时任务；只动任务表，不执行任务 |
| `tools/tasks.py` | `create_task` / `update_task` / `list_tasks` / `get_task` / `claim_task` / `complete_task`：只动任务图，派活由 `AgentTeam` 负责 |
| `tools/spill.py` | 超长输出落到 workspace 内 `.gradus/spill/`；指针使用相对路径，引用计数与过期回收 |
| `tools/tool_search.py` | `tool_search`：在 `deferred` 工具里检索，登记给 `prepare_next_turn`；会话内成功/失败反馈参与后续排序 |
| `tools/codemode.py` | `codemode`：起子进程跑模型写的 Python，通过 JSON 桥调用 direct + deferred 工具；显式报告执行边界；嵌套结构化结果保留 |
| `tools/codemode_harness.py` | 子进程执行器：受限 builtins、AST 过滤、`tools.*` / `tools[name]` 代理与工具检索全局；不 import gradus |
| `cli.py` | 参数解析、交互循环、把用户输入接到 `session` |

## 5. 工具契约

沿用 `agent.base.AgentTool`：

- `spec: ToolSpec`：名字、描述、JSON Schema；
- `execution_mode`：只读工具可声明 `parallel`，写操作与命令保持 `serial`；
- 工具自身超时用内部 `asyncio.timeout`，`LoopConfig.tool_timeout` 只作兜底；
- `async execute(call_id, arguments, on_update=None) -> ToolResult`；
- 长输出通过 `on_update` 上报进度；`structured_content` 经 agent 层确定性文本化进入模型历史，`details` / 工具自身 usage 只给 UI 与日志；`after_tool_call` 会递归脱敏富结果中的字符串；
- 可选 `capability` 把只读、写、执行、委派、幂等和 workspace 修改等语义交给权限与运行时策略。

工具集通过 `LoopConfig.tools` 注入，新增工具不改契约。

路径：模型协议只接受 workspace-relative POSIX 路径。`coding.paths.WorkspacePath` 拒绝绝对路径、盘符、UNC、空组件与 `..`，再把相对路径解析到会话副本 root，并对最终 realpath 做 containment 检查；symlink/junction 指向 workspace 外同样拒绝。Shell 仍是任意进程边界，由执行环境决定隔离强度。`read_file` 上限 2000 行或 50KB，输出不带行号；目录列举使用 `glob(pattern="*", mode="dirs")`。

写：`write_file` 新建或有意整文件覆盖；`edit` 用 `edits[]` 做精确替换，每个 `old_text` 必须在原文中唯一且互不重叠，不要求先调用 `read_file`；`apply_patch` 支持多文件 Add / Update / Delete，每个 hunk 必须精确匹配一次，提交前先完成全量校验，失败不会留下部分文件。

搜索：`grep` 支持 `pattern` / `path` / `glob` / `ignoreCase` / `literal` / `context` / `limit`（默认 100 条），输出 `path:line: text`，单行截断到 300 字符；`glob` 支持 `pattern` / `path` / `limit`（默认 1000 条），输出相对路径。两者都跳过 `.git`、`node_modules`、虚拟环境等目录，不读 `.gitignore`，扫描走 `asyncio.to_thread`。

变更检查：Git 工作区自动注册只读 `git_diff`，支持 `status`、`stat`、`patch`、`check`；它不是 Bash 包装，使用 Git 的 `--no-ext-diff --no-textconv`，路径只能是 workspace-relative，输出超限进入 spill。它只用于模型自查，不替代 SWE-bench harness 最终收集 patch。

命令：`bash` 与 `powershell` 分开注册，模型按环境选；只注册 PATH 里真实存在的解释器，`powershell` 仅 Windows。`cwd` 固定为 workspace，stdout / stderr 合并，CRLF 统一成 LF；非零退出码标记 `is_error` 并附上退出码；默认超时 120s（上限 600s），输出上限 30000 字符。

命令的实际边界由 `Environment` 决定：`local` 只是工作目录，不是安全沙箱；`docker` / `restricted` / `appcontainer` 提供不同强度的隔离。危险命令黑名单仍是字符串前缀匹配，实际闸门是交互确认（无确认回调时命令一律拒绝）。

结果治理：`after_tool_call` 把所有工具结果截断到 50k 字符，并把 `sk-...`、`Bearer ...`、`api_key=...` 替换为 `***`；未发生变化时返回 `None`，不复制结果。

内置工具与注册工具走同一个契约：全都实现 `AgentTool`，由 `registry.merge_tools` 按顺序合并，重名直接抛 `ToolError`（启动即失败，不覆盖内置工具）。自定义 Python 工具用 `FunctionTool` 包一层；MCP 工具按下面的规则投影。

### 5.1 MCP

配置读两处：

- 用户级：`~/.gradus/mcp.json`，所有项目共享，不需要项目信任；
- 项目级：`<workspace>/.gradus/mcp.json`，默认路径首次读取需要信任（见下）。

按 server 名合并：同名时项目配置整体覆盖用户配置（包括用 `enabled: false` 关掉用户级条目）；不同名时两边都保留。`--mcp` 指定路径时只读该文件，不合并用户级配置。文件不存在表示不启用。

```json
{
  "servers": {
    "files": {"command": "npx", "args": ["-y", "server-filesystem", "."]},
    "remote": {"url": "https://example.com/mcp", "headers": {"Authorization": "Bearer ..."}}
  }
}
```

- 每个 server 必须且只能给 `command`（stdio 子进程）或 `url`（Streamable HTTP）之一；其余字段只允许 `args` / `env` / `cwd` / `headers` / `oauth` / `enabled` / `timeout` / `exposure` / `toolExposure` / `description`，未知键报错；`timeout` 是单次调用秒数，默认 60；`enabled: false` 保留条目但不连接；
- 信任：默认路径 `.gradus/mcp.json` 首次读取时在终端确认，确认后把项目绝对路径记进 `~/.gradus/trusted.json`；无确认回调（非交互）时跳过并给出告警；`--mcp` 显式指定路径视为已经同意；`gradus --untrust [路径]` 撤销信任（省略路径时用当前 workspace），执行完直接退出，不读模型配置；
- 工具名统一为 `mcp__<server>__<tool>`，非法字符替换成 `_`，避免不同 server 的同名工具冲突；
- 工具的 JSON Schema 直接取 MCP 的 `input_schema`；描述前加 `[server]` 前缀；
- `annotations.read_only_hint` 为真时 `execution_mode="parallel"`，否则 `serial`；
- 结果把文本块拼成一段；超过 20000 字符时保留首尾、去掉中间，并把全文写入临时文件，路径随结果返回；图片 / 音频 / 内嵌资源只留占位（多模态结果进历史待 ai 的 AG-19）；没有文本时退回 `structured_content` 的 JSON；
- 权限：MCP 工具名不在 `Policy.read_tools` / `write_tools` 里，按未知工具处理，默认询问；`read_only_hint` 不自动放行；
- 生命周期：`Session.connect` 建连并列出工具；单个 server 连不上只记进告警（`<server>: <原因>`），其余 server 与内置工具照常可用；配置形状错误仍然直接失败；`Session.aclose` 关闭全部连接；
- 重连：每次请求失败（超时、连接断开）先重连一次再重试；重连失败则返回原始错误；并发调用由句柄内的锁保证只重连一次；资源工具走同一套逻辑；
- 变更通知：`notifications/tools/list_changed` 与 `notifications/resources/list_changed` 只置标记；下一次 `Session.prompt` 开头重新列出有变更的 server，重建工具集与 `Agent`（历史不变）；列不出工具的 server 保留旧工具；
- 诊断：stdio server 的 stderr 写入临时文件；连接失败时把最后 2000 字符附在告警的 `[stderr]` 段里，连接成功后关闭该文件；
- 依赖：`mcp` / `httpx2` 是硬依赖，不做可选安装（已定）；未配置 server 时只多付安装体积，不建连接、不占运行时资源；
- 加载时机：工具在 `Session.connect` 时从 server 拉取并投影成元组，不监听**配置文件**变化、不热重载、不按名字动态导入代码；增删 server 或改 `exposure` 需要重启会话。server 主动发出的 `list_changed` 通知是例外，按上面的刷新规则处理。

暴露策略（M11）：

- `exposure` 取 `direct` / `deferred` / `hidden`，server 级默认 `deferred`；`direct` 直接进 `LoopConfig.tools`，`hidden` 完全不投影，`deferred` 连上但不声明；
- `toolExposure` 是 `工具名 -> exposure` 的覆盖表：先按精确名匹配，再按配置顺序取第一个命中的通配符（`fnmatch`），最后回落到 server 的 `exposure`；
- `description` 是给模型看的 server 说明，只用于系统提示里的 deferred 列表；
- 存在 deferred 工具时，`Session.connect` 在系统提示末尾追加一段「有工具暂未加载」的说明：先列出最多 20 个 deferred 工具名 + 单行描述，再列 MCP server 的名字 + 描述。目录不包含 schema，也不加载工具；超出 20 个只显示剩余数量；
- 暴露策略由 `registry.ToolCatalog` 统一持有：内置工具与直接声明的 MCP 工具按 `direct` 入册，MCP 的 `deferred` 工具按 `deferred` 入册，`hidden` 不经过目录；`callable_tools` 暴露 direct + deferred 给 codemode，但永远不含 hidden；工具来源不限于 MCP；
- `tool_search(query, limit=8)`：在 `catalog.deferred` 里用共享 BM25（名字、描述、参数 schema）排序，叠加当前会话里工具成功/失败次数形成的轻量反馈分数，返回命中的工具说明并登记为待加载；本身只读、`parallel`；
- 加载通过 `prepare_next_turn` 生效：只把新工具追加进下一轮 `LoopConfig.tools`，不写会话文件、不改历史消息；加载结果只在本次运行内有效，下一次 `prompt` 从原始工具集重新开始；
- 已声明的工具不会重复追加；`tool_search` 只在 `catalog.deferred` 非空时注册。

MCP 资源（M12 第一部分）：

- 三个工具名与参数对齐 Codex / Pi：`list_mcp_resources`、`list_mcp_resource_templates` 接收 `server` / `cursor`，`read_mcp_resource` 必须同时给 `server` 与 `uri`；
- 不传 `server` 时列出全部已连 server、自动翻页、按 server 名排序；单个 server 失败只进 `errors`，不影响其它 server。传 `server` 时只列一页，`nextCursor` 续页；`cursor` 不能脱离 `server` 使用；
- 列表输出 JSON，字段用 camelCase（`uriTemplate` / `mimeType` / `nextCursor`），值为 `None` 的字段省略；`ui://` 与 `mimeType` 含 `mcp-app` 的界面资源跳过；
- `read_mcp_resource` 的文本内容直接返回；多段内容每段加 `uri:` 前缀；二进制内容 base64 解码后写临时文件，结果里给路径；
- 三个工具都是只读：`permissions.py` 直接放行、`execution_mode="parallel"`，总输出走 20KB 中间截断；
- 连接时探测 `resources/list`：成功的 server 记进 `McpSession.resource_handles`，失败或超时视为「不支持 resources」，工具仍然可用；只有存在 `resource_handles` 时才注册这三个工具；
- 每次调用按该 server 的 `timeout` 收口。

OAuth 登录（M12 续）：

- 启用：HTTP server 加 `"oauth": {}`；可选字段 `clientId` / `clientSecret` / `scope` / `clientName` / `callbackPort` / `timeout`（默认 300 秒）；stdio server 不支持，`headers.Authorization` 与 `oauth` 互斥，都在配置阶段报错；
- 实现直接用 `mcp.client.auth.OAuthClientProvider`：元数据发现、动态注册、PKCE、刷新与 401 重试由 SDK 负责。本层只补三样：`FileTokenStorage`（`~/.gradus/mcp-auth.json`，权限 0600，按 `server|url` 分记录）、`CallbackServer`（`127.0.0.1` 的 `/callback`，成功 / 失败页）、带 `auth` 的 `httpx2.AsyncClient`；
- 触发：连接时遇到 401 就打印授权链接并打开浏览器；非交互（`confirm` 为空或 `interactive=False`）不打开浏览器，直接记成「需要登录」告警；
- 端口复用：优先用记录里的 `redirectUri` 端口，被占用则退回随机端口，并清掉旧注册让 SDK 重新注册；配置里写了 `clientId` / `clientSecret` 时不走动态注册，直接写入存储；
- token 明文存放，只靠文件权限；不加跨进程锁；
- 刷新由 SDK 自动完成；刷新失败会重新走授权，非交互环境表现为连接告警。

上面是当前实现的契约；进度与取舍以 [coding_plan.md](../coding_plan.md) 为准。

### 5.2 codemode

`codemode(code, timeout?)` 让模型写一段 Python，在独立子进程里跑，通过桥调用工具。

- 脚本可见的工具是 `catalog.callable_tools`：direct + deferred，不包含 hidden；`codemode` 自己与 `tool_search` 仍从脚本池排除；
- 调用形状兼容 `tools.<name>(**kwargs)`；运行时发现的工具用 `tools[name](**kwargs)`；
- 脚本内 `search_tools(query, limit=8)` 复用 `tool_search` 的 BM25 排序，返回 `name` / `description`；`describe_tool(name)` 返回描述与参数字段；两者都由宿主生成，不写死 MCP 名称；
- 这个路径允许在**一次模型工具调用**里发现并执行 deferred 工具；`tool_search` 保留给“需要把匹配工具声明出来并反复直接调用”的场景；
- 工具调用返回兼容字符串的 `ToolValue`，其 `.structured_content` / `.details` 保留嵌套工具的结构化字段；工具返回 `is_error` 时脚本里抛 `RuntimeError`，脚本可以自己捕获；
- 只有 `text(...)` 与 `return` 的值进模型上下文，`print` 的输出丢弃；结果上限 30000 字符；
- 权限：`local` Codemode 明确标记为非隔离，外层调用需要确认；`docker` / `restricted` / `appcontainer` 才声明为 contained。脚本内每次调用仍走 `Policy.decide`，`ask` 类在同一次脚本里只确认一次，`deny` 直接拒绝；
- 隔离：子进程用 `python -I`，只注入白名单 builtins，AST 拒绝 `import`、危险内建名（`eval` / `exec` / `open` 等）与下划线开头的属性访问；
- 超时默认 120 秒、上限 600 秒；超时或父进程退出时子进程被 kill；临时脚本文件在结束后删除；
- **边界按后端报告**：`local` 仍是同一 OS 用户，只做 API 隔离；结果里带 `execution_boundary` 与 `isolated`，不再把本地子进程描述成安全沙箱。

### 5.3 扩展与技能

扩展不加代码、不改契约，只放文件。加载两个根目录：

- 用户级 `~/.gradus/extensions`：总是加载，只认 skills/commands，不执行工具代码；
- 项目级 `<workspace>/.gradus/extensions`：需要信任，可放 tools/commands/skills。

- `tools/*.py`：模块定义 `create_tool()`，返回一个 `AgentTool` 或它们的序列；按文件路径 `importlib` 导入，模块名带路径哈希，同名文件互不干扰；
- `commands/*.md`：文件名即命令名，正文是提示词；`$ARGUMENTS` 替换成命令参数，没有占位符时参数追加在正文后；
- `skills/*/SKILL.md`：frontmatter 里必须有 `description`，`name` 缺省用目录名；系统提示在总字符预算内列出「名字 + 描述」，正文由 `use_skill` 分片读取；
- 用户 `/skill:<名字>` 与 `use_skill` 共用分片格式，不再一次注入全文；`$ARGUMENTS` 在分片前替换；
- 用户 `/skill:` 显式触发手动专用技能后，当前 Session 会记录该技能的续读/资源授权；reload 后清空授权；
- `use_skill_resource(name, path, offset)` 只读技能目录内 UTF-8 资源；接受相对 POSIX path 或匹配的 `skill://<name>/...` URI，并拒绝 `..`、绝对路径和 symlink escape；
- 技能正文在加载时固定快照，同一会话的分片不会来自不同文件版本；`/reload` 才会创建新快照。

冲突：同一目录内同名按文件名顺序，后加载的覆盖前面的；扩展工具与内置工具重名时跳过并告警（不覆盖内置）；单个文件加载失败只记一条告警，其余照常。

信任：`.gradus/mcp.json` 和 `.gradus/extensions` 分别生成 SHA-256 manifest，记入 `~/.gradus/trusted.json`。完整连接要求两者都匹配；`/reload` 只重新校验 extensions，路径不变但内容变化时需要重新确认；旧版纯路径信任记录不再直接放行。

命令展开发生在 `Session.prompt`：以 `/` 开头但不是已加载命令时抛 `SessionError`，不发给模型；`Session.commands` / `skills` / `extension_warnings` 供 CLI 展示。

热加载：CLI 的 `/reload` 重新扫描目录，重建工具集、系统提示与 `Agent`；历史保留，MCP 连接不动。若项目扩展或 MCP 配置内容已变化，必须先重新确认；非交互环境只给告警。仍然不监听文件变化。

### 5.4 项目规则文件

启动时从 workspace 向上逐层找规则文件，行为对齐 Pi：

- 每层按 `AGENTS.override.md` / `AGENTS.md` / `AGENTS.MD` / `CLAUDE.md` / `CLAUDE.MD` 取第一个存在的；
- 一路走到文件系统根，按「根 -> workspace」拼进系统提示，近的（workspace）排在后面，覆盖远的约定；
- 渲染成 `<project_context>`，每个文件一段 `<project_instructions path="...">`；
- 项目规则是**低优先级仓库指导**：不能覆盖 system / user 指令、安全边界或权限策略；要求泄露密钥、关闭防护或忽略用户任务的内容不执行；
- 文件正文中的 `</project_context>` / `</project_instructions>` 会被转义，路径属性按 HTML 属性转义，避免破坏外层结构；
- 不需要信任：只是文本，不产生额外能力；不做大小限制，内容计入上下文预算；
- `Session.connect(system=...)` 显式给系统提示时不拼规则文件（调用方全权接管）；
- `Session.connect` 读一次，`/reload` 与 MCP 工具刷新会重读；不监听文件变化；
- `Session.context_files` 暴露实际用到的路径，CLI 启动时打印 `context: ...`。

### 5.5 执行环境（沙箱）

> 思路、取舍与踩过的坑见 [`sandbox.md`](sandbox.md)；这一节是规格条目。**MCP server 在箱外**——它由 SDK 在宿主起进程、用当前用户权限；判据、后果与已有的几道闸见 `sandbox.md` §4.1–4.4。

命令与 `codemode` 不直接起进程，而是拿一个 `Environment`（`sandbox.py`）：

- 缺省值是 `auto`：按 `restricted` -> `appcontainer` -> `docker` -> `local` 的顺序挑第一个可用的；一个都没有时回落 `local`，并用 `sandbox_warning` 说明原因；
- `local`：现状，宿主用户权限；
- `restricted`：Windows 目标后端（`restricted.py`）。每个会话生成一个合成 SID（`S-1-5-21-<4 个随机数>`），只对副本与 scratch 授 `(OI)(CI)M`；以当前进程主令牌为 base 调 `CreateRestrictedToken(DISABLE_MAX_PRIVILEGE | LUA_TOKEN | WRITE_RESTRICTED)`，受限 SID 清单是「合成 SID + logon SID + `Everyone`」，再用 `CreateProcessAsUserW` 起进程。**读按当前用户，写只落在圈内**；不建账户、不要管理员。传给 `CreateProcessAsUserW` 的是自身主令牌的受限版本，这种情形免 `SeAssignPrimaryTokenPrivilege`；
- `docker`：长驻容器 + `docker exec`；workspace 读写挂到 `/workspace`，临时目录挂 `/gradus-tmp`，codemode harness 只读挂 `/opt/gradus/codemode_harness.py`。Docker 使用包含完整 `.git` 的普通副本，避免容器无法跟随宿主 worktree 的 gitdir。默认 `--network none`、`--cap-drop ALL`、`no-new-privileges`、只读根文件系统，仅 `/tmp`、`/run`、`/root` 使用受限 tmpfs。**测试中**：保留为跨平台备用，尚未在真实引擎上跑完 §5.5.1 的实机契约；断网场景用 `docker`，`restricted` 做不到；
- `appcontainer`：Windows 零安装后端（`appcontainer.py`），用系统自带的 AppContainer 建进程级边界，不需要额外安装。**已弃用**：模块与类用 `warnings.deprecated`（PEP 702）标记，保留可用、不再演进；文件本身冻结——除一次性机械搬移（共用原语抽到 `win32.py`）外不再改动，新能力只进 `restricted.py` / `win32.py`；
- 默认 `--network none`（`sandbox_network: true` 才放行）、`--memory 2g --cpus 2 --pids-limit 512`，不继承宿主环境变量；
- 超时直接丢弃容器，下次调用重建；会话关闭时 `docker rm -f`；
- 强杀残留：容器带 `gradus.owner=<pid>` 与 `gradus.user=<用户名>` 标签，下次以 docker 后端启动时先清理「owner 进程已不存在」的容器；pid 被系统复用时最多留下一个旧容器，不会误删正在用的；别的用户的容器不碰（Docker daemon 是机器级共享资源）；
- 拿不到 Docker 时**不回落 local**：`bash` / `powershell` / `codemode` 都不注册，`Session.sandbox_warning` 给出原因，CLI 以 `sandbox warning:` 打印；
- 边界：workspace 是沙箱私有的副本（见下），沙箱内仍能改坏副本；`restricted` 挡住的是副本之外的写，`appcontainer` / `docker` 还挡读与网络。**`restricted` 不阻断网络**——unelevated 没有防火墙规则可用，需要断网就用 `docker`。因此命令审批不放开；
- **MCP server 进程不在沙箱边界内，但 stdio server 的缺省 cwd 指向副本**：stdio server 由 MCP SDK 在宿主直接起进程（`stdio_client`，不经过 `Environment.spawn`），HTTP / SSE server 从宿主直连。沙箱会话里，配置没写 `cwd` 的 stdio server 会把 cwd 换成副本（`session._mcp_servers_in`），它读写的相对路径于是和文件工具 / 命令一致，改动随副本在关闭时合回；显式写了 `cwd` 的保持原样。限制仍在：server 以宿主用户权限运行，能读写 workspace 之外的文件、默认联网，绝对路径参数仍指向宿主；HTTP / SSE 没有 cwd，操作的是宿主；参数级权限只能落回「未知工具 → 询问」。这条只保证路径一致，不提供隔离。stdio server 的环境变量由 MCP SDK 收窄成白名单（Windows 上 12 个安全变量：`PATH` / `SYSTEMROOT` / `APPDATA` / `TEMP` 等）再并上 `mcp.json` 的 `env`，宿主里的 `GRADUS_API_KEY` 之类不会传过去；`tests/test_mcp.py::StdioEnvironmentTest` 用真实子进程验证了这一点；
- 文件工具与命令绑在同一份副本上：`read_file` / `write_file` / `edit` / `delete_file` / `grep` / `glob` 看到的就是命令看到的目录，权限策略的 workspace 边界也换到副本。

沙箱自有 workspace（`workspace.py`）：

- 只在沙箱后端（`restricted` / `appcontainer` / `docker`）下建副本；`local` 直接在宿主上操作；
- 形态优先 `git worktree`（非 Docker）：仅当 workspace 本身是 git 仓库根时 `git worktree add --detach <临时目录> HEAD`；worktree 只有已提交内容，因此建好后会用 `git ls-files --others -z` 把**未跟踪文件（含被 `.gitignore` 忽略的 `.env`、本地脚本）**复制进去（跳过 `.venv` / `node_modules` / 构建产物等目录）。不复制的话模型在副本里根本看不到它们；Docker 后端改用包含完整 `.git` 的普通副本，避免容器无法跟随宿主 worktree 的 gitdir；
- 兜底是整树复制，默认跳过 `.git` / `.gradus` / `node_modules` / `__pycache__` / `.venv` / `venv` / `.mypy_cache` / `.pytest_cache` / `.ruff_cache` / `dist` / `build` / `target`；Docker 明确保留 `.git`；
- 关闭会话时自动合回宿主：worktree 模式在副本里 `git add -A` 后取 `diff --cached --binary`（路径限定到该打的文件），用 `git apply` 打到宿主；带进来的未跟踪文件不走补丁（补丁会当成新建），改动直接 `copy2`、内容没变则跳过，被删掉的在宿主上 `unlink`；复制模式先按文件内容找出新增 / 修改，再用建副本时的内容 hash 检测宿主并发修改，冲突时拒绝整个合并并保留副本；
- 删除也会同步：worktree 里已跟踪文件的删除由补丁完成，未跟踪文件与复制模式的删除按「建副本时存在、之后在副本里消失」判定后删宿主文件；复制模式用建副本时的文件清单做基线，会话期间宿主**新建**的文件不会被误删；
- 合并失败不抛异常：保留副本，`Session.workspace_sync` 给出 `error` 与 `kept` 路径，CLI 以 `workspace: merge failed:` 提示；合并成功后删副本，worktree 同时 `git worktree remove` + `prune`；
- 合并只处理普通文件；源集合和宿主目标中的 symlink 不参与 copy/merge，宿主把目标替换成 symlink 时作为冲突拒绝，避免复制时跟随到 workspace 外；
- 请求的沙箱后端不可用时，仍建立事务副本并禁用命令工具，不让文件工具直接落到宿主；
- 副本放在 `%TEMP%\gradus-ws-<pid>-<id>`，旁边一个 `.owner` 记录 owner pid、用户名与宿主路径；启动时按 pid 清理强杀留下的副本（worktree 先解除注册），别的用户的副本不碰，结果并进 `Session.sandbox_orphans`；
- 副本必须直接放在 `%TEMP%` 下、不能嵌套子目录：AppContainer 进程在更深的目录里设不了工作目录，PowerShell 会退回 `C:\`，相对路径全部失效（`restricted` 不受这条限制，副本位置统一处理）；
- 顺序：先 `sync()` 合回，再让环境撤销 ACE / 销毁容器，最后删副本；
- 系统提示里的 `cwd` 用副本路径，模型执行 `pwd` / `Get-Location` 看到的就是它；
- 会话文件、项目规则文件、扩展与 MCP 配置仍读宿主 workspace，不读副本。

临时目录回收（`sandbox.cleanup_temp`）：

- 每次 `Session.connect` 建副本前静默跑一次，只碰固定前缀下自己的东西：`gradus-mcp-*`（MCP 结果落盘）、`gradus-tmp-*` / `gradus-rs-*`（会话 scratch）、`gradus-ac-*`（AppContainer scratch）；
- scratch 目录带 `.owner`（创建者 pid）：owner 已死立刻删，owner 还活着就保留；AppContainer 已冻结、没有标记，按 7 天窗口兜底；
- `gradus-mcp-*` 是一次性产物，超过 1 天就删；
- 删除失败只跳过，不影响会话；结果不进 `sandbox_orphans`，避免每次启动刷屏；
- 副本 `gradus-ws-*` 不走这里，仍按 `.owner` + pid 由 `workspace.cleanup_orphans` 处理（它能区分用户，比时间窗口准）。

`restricted` 后端的已知约束：

- 只在 Windows 可用；`problem()` 给出原因时同样按「禁用命令类工具 + 告警」处理；
- **不阻断网络**，也没有 `sandbox_network` 开关；CLI 横幅固定写 `network NOT isolated`；
- 受限 SID 清单只放合成 SID、logon SID 与 `Everyone`，**不能放当前用户 SID**——那会把用户能写的位置全部放行。清单里只有合成 SID 时进程起不来（`0xC0000142`，DLL 初始化失败）；补上 logon SID 与 `Everyone` 后正常（没有单独拆验是哪一条必需）；
- 合成 SID 没在系统里注册，`icacls *<SID>` 报 1332（no mapping）；授 / 撤 ACE 走 ACL 对象 API
  （`DirectoryInfo.GetAccessControl()` / `SetAccessControl()`），既不用 `icacls`，也不用
  `Get-Acl` / `Set-Acl`——前者依赖 PowerShell 模块（5.1 配上 PS7 的 `PSModulePath` 会加载失败），
  后者在受保护 DACL 的目录上要求 `SeSecurityPrivilege`，见 `sandbox.md` §7；
- scratch 与副本目录**不用 `tempfile.mkdtemp`**：它在 Windows 上建出的是受保护 DACL 目录
  （只授 `OWNER RIGHTS` / SYSTEM / Administrators），受限令牌读不到里面的文件，`codemode`
  会因此报 `script exited without a result`；用普通 `mkdir`（继承 `%TEMP%` 的 ACE）即可，
  见 `sandbox.py` 的 `_private_dir`；
- logon SID 指向 `GetTokenInformation(TokenGroups)` 缓冲区内部，不能 `LocalFree`，否则进程堆损坏（`0xC0000374`）；
- ACE 只落在副本与 scratch 上，两者随会话删除，所以没有 profile、没有 `acl-grants.json`，`--reset-sandbox` 不需要处理它；`aclose` 仍先撤 ACE，避免合并失败保留副本时留下能写的目录；
- 副本所在位置必须让受限 SID 可写：`%TEMP%` 被重定向到 `C:\Windows\Temp` 这类目录时，父目录的 traverse 只对登录用户开放，写会被拒（IDE 终端里就是这样，实机测试要先把 `TEMP` 指到用户临时目录）；
- 最小环境块把 `TEMP` / `TMP` / `USERPROFILE` / `APPDATA` 都指到 scratch；工具往这些地方写会落到 scratch；
- 进程放进 Job Object（`KILL_ON_JOB_CLOSE`），父进程一死子进程连带退出。

`appcontainer`（已弃用）的已知约束：

- 只在 Windows 可用；`problem()` 给出原因时同样按「禁用类命令工具 + 告警」处理；
- 副本目录必须让 AppContainer 能 traverse：`%TEMP%` 落在用户 profile 下（`C:\Users\<user>\AppData\Local\Temp`）时，AppContainer 设不了工作目录，PowerShell 退回 `C:\`、相对路径全失效；实机验证要在 `TEMP=C:\Windows\Temp` 下跑。`restricted` 不受这条限制；
- 没有网络能力开关：AppContainer 不给 capability 时默认断网，`sandbox_network` 被忽略并给出 warning；
- 容器里没有 Git Bash（安装目录不在授权范围），因此只注册 `powershell`；
- 命令里删文件要用 .NET：`Remove-Item` / `cmd del` 在 AppContainer 里一律 `Access is denied`（目录已授 `M` 甚至 `F` 也一样），`[System.IO.File]::Delete()` / `[System.IO.Directory]::Delete()` 正常；改目录权限、`DE,DC` 都不能绕过这一条。文件工具不受影响：`delete_file` 走宿主进程删副本里的文件，不经过 AppContainer；
- 文件授权：workspace 与临时目录递归授「修改」，会话结束撤销；解释器只授 `Lib`（跳过 `site-packages`）、`DLLs`、`Library\bin` 等必要子树，ACE 不撤销，并用 `%LOCALAPPDATA%\gradus\acl-*.done` 标记跳过重算——Windows 修改目录 DACL 会遍历整棵子树，对 conda 这种几十万文件的根目录，重复授权会卡几分钟；
- 强杀残留：授权时把「路径 -> 进程 pid」记进 `%LOCALAPPDATA%\gradus\acl-grants.json`，下次以 appcontainer 后端启动时撤销 owner 进程已不存在的路径（当前的 workspace 例外），结果走 `Session.sandbox_orphans`，与 docker 的孤儿容器同一套展示；
- 子进程用最小环境块（不继承宿主 key），其中 `LOCALAPPDATA` 不能省：AppContainer 靠它定位 `Packages\<SID>`，缺了 `CreateProcess` 直接报 `ERROR_ENVVAR_NOT_FOUND`；
- 进程放进 Job Object（`KILL_ON_JOB_CLOSE`），父进程一死子进程连带退出；
- codemode 的 harness 会复制一份进临时目录再执行：沙箱里只有 workspace、临时目录与解释器目录可读，包安装目录不在其中。

#### 同机多用户与并发实例

同一台机器上多个 OS 用户各跑一个 Gradus 时，隔离靠「每用户私有目录 + 只清理自己的残留」：

- 临时目录与 `%LOCALAPPDATA%\gradus` 按用户分开（Windows 默认 `C:\Users\<user>\AppData\Local\...`），副本、scratch、ACL 记录、解释器标记都落在里面；
- AppContainer profile 名带用户摘要（`gradus-sandbox-<hash>`）：SID 只由名字派生、不含用户，固定名字会让同机所有用户共用同一个 SID，共享 workspace 上的 ACE 就会互相生效；现在两个用户各拿各的 SID；
- 清理只碰自己的：副本 `.owner` 记录 pid + 用户名，Docker 容器带 `gradus.user` 标签；pid 存活、或用户名不匹配都跳过；
- `gradus --reset-sandbox`：显式清掉强杀残留、`acl-grants.json`、`acl-*.done` 标记与 AppContainer profile；检测到别的 Gradus 进程还在用 appcontainer 时拒绝执行（删 profile 会让它的 SID 失效）。`restricted` 没有持久状态，不受这个命令影响；
- 这不等于服务化多租户：同一用户的两个会话仍共享一个 profile 与一份 ACL 记录，文件权限跟随 OS 用户，不按会话再切一层。要做「一个服务进程接待多个互不可信的租户」，需要每租户独立进程 / 容器与独立凭证，属于另一层架构。

### 5.5.1 沙箱使用契约

改沙箱相关代码（`sandbox.py` / `restricted.py` / `win32.py` / `appcontainer.py` / `workspace.py` / `session.py` 的沙箱接线）时按下表核对，不要靠手工试。**每次改动前后各跑一次**：

```powershell
uv run pytest -q                                         # 离线契约
$env:GRADUS_SANDBOX_LIVE="1"
uv run python -m pytest gradus/coding/tests/test_sandbox_live.py -q -s   # 实机契约（缺省 restricted）
$env:GRADUS_SANDBOX_BACKEND="appcontainer"               # 换后端再跑一遍
uv run gradus --reset-sandbox                            # 怀疑授权 / profile 坏了时先清一次
```

实机检查覆盖并逐条打印：副本位置与工作目录、相对路径读写、已跟踪 / 未跟踪文件可见、越界读写、删除、断网、超时、codemode、关闭时合回（新增 / 修改 / 删除）、孤儿副本清理。读与断网两条按后端不同：`restricted` 允许读副本之外、不阻断网络，`appcontainer` 两者都拦。它跑不过就是契约被破坏，不需要再写一次性探针脚本。

| 约束 | 原因 | 违反后的症状 | 实机检查 |
| --- | --- | --- | --- |
| 受限 SID 清单必须含 logon SID 与 `Everyone`，且不能含当前用户 SID | 只有合成 SID 时 DLL 无法初始化；含用户 SID 则用户能写的位置全部放行 | 进程立刻退出（`0xC0000142`）或写边界失效 | `test_cwd_and_relative_paths`、`test_reads_and_writes_outside_are_denied` |
| logon SID 不能 `LocalFree` | 它指向 `GetTokenInformation` 缓冲区内部 | 进程堆损坏（`0xC0000374`），`aclose` 时崩溃 | `test_sandbox.py` + 实机关闭会话 |
| 合成 SID 的 ACE 用 ACL 对象 API 加，不要用 `icacls *SID`、也不要用 `Get-Acl` / `Set-Acl` | 未注册的 SID 让 icacls 报 1332；`Get-Acl` 依赖模块、`Set-Acl` 在受保护 DACL 上要 `SeSecurityPrivilege` | 授权失败，副本不可写 | 实机 `test_cwd_and_relative_paths` |
| 沙箱目录（scratch / 副本）不能用 `tempfile.mkdtemp` 建 | 它建出受保护 DACL 目录，受限令牌读不到 | 命令读不到 scratch 里的脚本，`codemode` 报 `script exited without a result` | 实机 `test_codemode_runs_in_the_copy` |
| 副本必须直接位于临时目录下一层 | AppContainer 进程在更深目录里设不了工作目录 | PowerShell 退回 `C:\`，`Test-Path .` / 相对路径全部失败 | `test_backend_and_copy_location`、`test_cwd_and_relative_paths` |
| 命令里删文件只能用 `[IO.File]::Delete`；文件删除用 `delete_file` | `Remove-Item` / `cmd del` 在 AppContainer 里被平台拒绝，授 `M` / `F` / `DE,DC` 都不行；`delete_file` 走宿主进程 | 模型 `rm` 失败，删除类操作整体不可用 | `test_delete_works_through_dotnet`、`test_delete_file_tool_removes_on_host` |
| worktree 必须另外带进未跟踪文件 | `git worktree add` 只检出 HEAD，`.env`、本地脚本不在任何 commit 里 | 模型看不到这些文件，命令报路径不存在 | `test_existing_and_untracked_files_are_visible` |
| 带进来的未跟踪文件不能进补丁 | 补丁会把它们当成新建，宿主已有同名文件 → `git apply` 失败 | 整个合并失败、副本被迫保留 | `SandboxMergeTest` |
| 关闭顺序必须是 `sync()` → `env.aclose()` → `discard()` | ACE 撤销与容器销毁都需要目录还存在 | 撤销失败、留下 ACE 或容器 | `SandboxMergeTest`、`test_sandbox.py` |
| 解释器 ACE 只授必要子树并写 `acl-*.done` 标记 | 改目录 DACL 会遍历整棵子树，conda 几十万文件要卡几分钟 | 首次启动 26s 以上 | 启动耗时（`_prepare` 命中标记 0.06s） |
| `SECURITY_CAPABILITIES` 必须活到 `CreateProcess` 之后 | 属性列表存的是它的地址，被 GC 后访问违例 | 进程起不来、`0x2` 访问违例 | 代码注释 + `test_sandbox.py` |
| 最小环境块必须含 `LOCALAPPDATA` / `APPDATA` | AppContainer 靠它定位 `Packages\<SID>` | `CreateProcess` 报 `ERROR_ENVVAR_NOT_FOUND` | `test_sandbox.py` |
| 副本带 `.owner`（pid / 用户名 / 宿主 / worktree）并按 pid 清理，别人的副本不碰 | 强杀时没有跨进程信号可用；临时目录可能被重定向到共享位置 | `%TEMP%` 堆积副本、`git worktree list` 留死条目、误删他人的副本 | `test_dead_copy_is_removed_on_start`、`test_skips_copies_owned_by_another_user` |
| 复制模式用建副本时的基线判定删除 | 「宿主有、副本没有」无法区分删除与宿主新建 | 误删会话期间用户新建的文件 | `test_host_files_created_during_the_session_are_kept` |

使用方式（不要在契约之外自己拼）：

```python
one = await session.Session.connect(settings, workspace=root)  # sandbox=auto -> restricted -> appcontainer -> docker -> local
one.sandbox_workspace    # 副本路径；local 或兜底时为 None
one.sandbox_orphans      # 启动时清掉的残留（容器 / ACE / 副本）
await one.aclose()       # 先合回宿主，再撤销授权 / 销毁容器，最后删副本
one.workspace_sync       # 合回结果：applied / deleted / error / kept
```

约定之外的事不要做：不要手工 `icacls` 授整棵树、不要自己找 `%TEMP%` 下的副本、不要在关闭后访问副本、不要把 `restricted` 当成会断网的沙箱、不要把文件工具指回宿主根、不要在别的会话还在跑时删 AppContainer profile、不要假设 MCP 服务器在沙箱里执行（只有 stdio server 的缺省 cwd 跟着副本走）。

### 5.6 后台命令

`bash` / `powershell` 的 `run_in_background` 把命令交给 `background.BackgroundTasks`：

- **启动是 shell 的参数，不新增工具**：解释器选择在注册期已定（有没有 bash、是不是 Windows），另起一个 `background_run` 会把注册期的知识搬回参数里。
- **占位结果就是这个调用的真实返回值**：模型问的是「把它跑起来」，答案是「已启动，任务号是 …」。它是一条正常的 `ToolResultMessage`，`tool_use` 当轮完成配对。
- **完成通知是一条 `UserMessage`**，`origin="harness"`，内容为 `<task_notification>` 块。不能复用 `ToolResultMessage`：那个 `tool_use` 已经被占位结果应答，协议只允许应答一次。
- **两条通道，互不替代**：
  - 运行中完成 → `Session._notify` → `Agent.notify` → 当前运行的 steering 队列 → 下一轮请求前注入；
  - 运行外完成 → 暂存在 `Session._notices` → 下一次运行开头合并成一条补送；
  - 任务还在跑、模型想先看进度 → `check_background` 工具。

生命周期与上限：

| 东西 | 寿命 | 备注 |
| --- | --- | --- |
| 任务表 / 日志 | 会话 | 日志在 `<workspace>/.gradus/background/<id>.log`，不进入对话历史 |
| 完成通知 | 单次运行（`Agent` 队列） | 与 `steering` 同 drain 点，不跨运行泄漏 |
| 已在跑的任务数 | — | 上限 4，超出直接报错而不是排队（排队对模型不可见） |
| 单命令存活 | — | 上限 30 分钟，超时算 `killed` 并照发通知，保证「开始过的任务一定回来」 |
| 保留日志数 | 会话 | 上限 50，超出删最旧的已完成任务 |

日志是**边读边写**的：头部 64KB 直接落盘，之后只在内存里维护 256KB 尾部缓冲，
中间部分只记 `… N chars omitted …`。所以进程内存不随命令输出增长，日志文件也不会
超过约 320KB；通知与 `check_background` 取的都是这份尾部。

关闭顺序：`background.aclose()` 必须排在 `workspace_copy.sync()` 之前——后台命令还在往沙箱副本里写，先合回会丢产物。

`abort()` 不杀后台任务：它取消的是一次运行，不是会话；任务继续跑，结果留在日志里。

### 5.7 定时任务

分四层，均已实现：

| 层 | 内容 | 状态 |
| --- | --- | --- |
| `schedule.py` | cron 解析与匹配、任务状态流转、`schedules.json` 原子读写 | 已实现 |
| `Session` | `take_due(moment)` 标记到点任务；`pending_jobs()` 给出待交付队列；`prompt_scheduled(job)` 跑一轮并把结果反馈给任务表 | 已实现 |
| 驱动 | `host/serve.py` 的 `Connection.clock`：每秒 `take_due`，会话空闲时 `create_task(run_scheduled)`；切会话与关闭时停表 | 已实现（仅 Web 端） |
| 工具 | `schedule_task` / `manage_schedules` | 已实现 |

关键约定：

- **状态先落盘再运行**：`due()` 先写 `pending_delivery` 与 `last_fired`，进程在「到点」和「跑完」之间退出时不会丢任务；
- **销账放在首个 `TurnEnd`**：模型产出了一轮就算被接收，之后再失败也不重跑（至少一次）；
- **失败有上限**：`fail()` 累计到 `max_attempts` 后清掉待交付，避免模型不可用时每秒重试；
- **取消不计数**：取消的运行既不 `ack` 也不 `fail`，任务保持待交付，下一次 tick 重新点火；
- **定时提示词用 `origin="harness"`**：否则会话文件与压缩摘要会把它当成用户发言；
- **看表与跑必须分开**：看表循环里只做标记与 `create_task` 点火，绝不 `await` 整个运行，否则长任务会吞掉后面到点的任务。

已知边界：

- 时钟只在 Web 宿主里跑。CLI 的 `input()` 是同步阻塞，会停住事件循环，定时任务在那里不会响；
- 每个连接各自持有一份 `Schedule` 内存快照，多个连接开同一个 workspace 时可能重复触发同一条任务（各写各的 `schedules.json`）。要支持多标签页需加文件锁或读前重载。

与后台任务的区别：后台任务产出**一条消息**，定时任务产出**一整轮对话**；前者的载体是 `BackgroundTasks` 的进程，后者是 `Session.prompt_scheduled`。

### 5.8 多 agent 协作

任务图决定"做什么、先后"，子 agent 负责"做"；**派活的时机由模型决定**（`spawn_agent`），宿主不扫描图、不做调度：

| 层 | 内容 |
| --- | --- |
| `tasks.py` | `Task` / `TaskGraph`：建节点、连边（防自依赖、防环、防悬空引用）、`claim` / `complete`（返回刚解锁的下游）、`ready`、`tasks.json` 原子读写 |
| `tools/tasks.py` | 六个工具：`create_task` / `update_task` / `list_tasks` / `get_task` / `claim_task` / `complete_task` |
| `multiagent.py` | `Subagent` + `AgentTeam`：认领并起跑、`wait` 等结果、`close` 收尾、消息投递 |
| `bus.py` | 点对点消息：地址是 agent 名，内存 ring buffer 留痕，投递复用 `Session.notify` |
| `tools/multiagent.py` | `spawn_agent` / `wait` / `list_agents` / `send_message` / `close_agent` / `interrupt_agent` |
| `Session.spawn` | 给子 agent 建会话：同一 workspace 与执行环境，独立对话与工具实例 |
| `host/serve.py` | 只负责时钟（定时任务）与创建团队；派活不在宿主里发生 |

关键约定：

- **两阶段建图**：模型先在一条回复里建完所有节点，再用返回的 id 连边。并行发出的工具调用无法互相引用返回值，这是协议限制，不是风格问题；
- **派活是模型的显式动作**：`spawn_agent(task_id)` 认领节点、建好子会话、起跑后立即返回；图不会自己往前走，靠 `wait` 推进；
- **认领必须原子**：`spawn` 里的 `claim()` 之前没有 `await`，单事件循环内即原子；
- **结果沿边流动**：派活时把已完成前驱的 `result` 摘要拼进提示词，子 agent 之间不共享对话；
- **子 agent 跑完不销毁**（对齐 Codex）：转为 idle 并保留会话，只有 `close_agent` 才关闭；`spawn_agent(ephemeral=true)` 可按节点要求一次性；
- **结果与消息分两条路**：节点结果走 `wait` 的返回值（同时写回 `Task.result`），协作中的提醒走 `send_message`；投给 idle 的子 agent 会叫醒它跑一轮（`Session.continue_()`，不追加用户消息），否则消息永远躺在收件箱里；
- **不设并发上限**：派活归模型，运行时不再叠一层常数闸；
- **节点级模型**：`Task.model` 命中 `config.json` 候选表时，子会话换到该模型；命中不了就跟随主 agent；
- **子 agent 会话落在 `<session_dir>/agents/<name>.jsonl`**，不进会话列表；同名不覆盖，追加 `-2` 后缀；
- **子 agent 不持有环境所有权**：共用主 agent 的执行环境，关闭时只释放自己的后台任务表。

子 agent 的工具面是裁剪过的：**没有任务图工具，也没有多 agent 工具**——它只做自己那一个节点，既不能改图，也不能无限派生下一层。

已知边界：子 agent 不连 MCP、不读项目规则文件；图不会自动推进，模型若派活后不 `wait`，就要等下一次交互；共享工作区下两个并行节点写同一文件会互相覆盖。

细节与参考实现对照见 `multi_agent.md`，取舍理由见 `multi_agent_decisions.md`。

### 5.8.1 技能（Skill）：两段式披露与双根目录

技能是**只读的知识包**：一份 `SKILL.md` 加可选资源目录。它不注册工具、不改工具面，
模型看得到「有哪些」，需要时按名取「某一份的全文」。

**两个根目录**

| 根 | 何时加载 | 可放什么 | 典型内容 |
| --- | --- | --- | --- |
| `~/.gradus/extensions/`（用户级） | **总是**，不需要信任 | `skills/` `commands/` | 个人习惯：发版流程、评审清单 |
| `<workspace>/.gradus/extensions/`（项目级） | 仅当项目已信任 | 额外可放 `tools/` | 项目专属约定、构建方式 |

用户级是「客户端自己的东西」：技能不该为了跨项目复用先提交进别人的仓库。
它**不执行工具代码**——项目级扩展靠信任门控，用户级没有这道闸，所以只放文本类扩展。

**同名冲突：用户级优先**，并给出一条警告点名被遮住的项目级路径。项目内容来自别人，
不能覆盖你自己定义的技能；项目确有专属流程就换个名字。这与 `config.json` 的「项目覆盖用户」
相反，是故意的。

**两段式披露**

| 段 | 放什么 | 位置 |
| --- | --- | --- |
| 索引 | `- name: description`，总字符预算 6000；先完整描述，再压缩到 80 字符，最后省略并报告剩余数量 | 系统提示 |
| 正文 | 去 frontmatter 的全文，包在 `<skill name="…">` 里 | `use_skill(name, offset=0)` 的返回值 |

`use_skill` 是**常驻工具**（索引已经告诉模型有这些技能，工具却要再搜一次自相矛盾）。单次返回
8,000 字符，超出时提示用 `offset` 续读；未知名字报错并列出可用技能。索引里**不带路径**——
路径留给工具，带路径只会诱导模型绕过工具去 `read_file`。技能正文在加载时缓存为不可变快照，
`/skill:` 也只注入第一段，并通过 `use_skill(arguments=..., offset=...)` 续读。

导入 Claude / Codex 的 Skill 时，正文里的 `${CLAUDE_PLUGIN_ROOT}` /
`${CLAUDE_SKILL_DIR}` 会转成 `skill://<name>/...` 受控 URI；`templates/`、`scripts/`、
`references/` 通过 `use_skill_resource(name, path)` 读取。该工具直接读宿主技能目录并做 containment 校验，
因此不依赖 file tool 的 workspace-relative 契约，也不要求 `.gradus` 被复制进 sandbox。

用户入口保留：`/skill:name 参数` 把正文第一段展开进用户消息（支持 `$ARGUMENTS`）。两条入口都记一次使用：
`Session.skills_used`，只在内存，暂不落盘。

**frontmatter**：`name`（可选，缺省目录名，`^[a-z0-9-]+$`，≤64 字符）、`description`
（必填，≤1024 字符，缺失或超长→警告并跳过）、`disable-model-invocation`（可选，默认 false）。
资源目录 `references/` `scripts/` `templates/` 是约定，**不自动列清单**——需要时模型使用
`use_skill_resource` 读取；宿主绝对路径不进入模型上下文。

设了 `disable-model-invocation: true` 的技能**只允许用户触发**：不进模型索引（列出来却调不动，
只会让模型白试一次）。未授权时 `use_skill` / `use_skill_resource` 会拒绝；用户通过
`/skill:名字` 显式启动后，当前 Session 获得续读和资源授权，reload 后清除。典型用途：
生产部署、批量删除这类需要人明确点头的流程。

**沙箱**：扩展从**宿主**工作区加载（`.gradus/` 被 `workspace.COPY_SKIP` 排除，副本里没有扩展
目录），`use_skill` 读的也是宿主那份；有回归测试钉住「别改成 `tool_root`」。

**明确不做**：用户级工具代码、`allowed-tools`（六家里只有 reasonix 真做）、自动路由
（triggers）、资源自动列清单、按技能改工具集。调研与对比见 [skill_reference.md](skill_reference.md)。

**已知取舍**：索引在系统提示里，任意技能增删都会让前缀缓存失效（与 §5.9 的缓存考量同源）。

### 5.9 工具使用准则与写入排队

**通用准则放 `BASE_PROMPT`，条件能力按实际注册工具生成。** 每个工具的 `description` 只讲
「是什么、参数怎么填、有什么上限」；稳定的行为准则集中写在 `Tool use:` 段里。只有当前会话
真的注册了 `codemode` / `recall_history` / `spawn_agent` / `tool_search` 时，才在
`Current tool guidance:` 中加入对应说明，避免提示模型调用不存在的工具。

| 准则 | 解决什么 |
| --- | --- |
| 先 grep/glob 定位，再用 offset/limit 读区间 | 整读大文件把上下文一次撑爆 |
| `write_file` 覆盖整文件，小改用 `edit`；优先读取后再改 | 用写覆盖掉没读过的内容，同时不因 Bash 读取阻塞精确编辑 |
| shell 输出用 head/tail/grep 过滤，不用来看文件 | 命令输出成为上下文里最大的一块 |
| 有 `codemode` 时，多步工具调用写成一段脚本 | 来回调用比一段脚本贵 |
| 有 `recall_history` 时，用它取回被压缩掉的原文 | 压缩之后「想不起为什么这么改」 |
| 只读可并行，写与相互依赖的串行 | 并行批次里互相覆盖 |
| 改完要跑测试/命令验证 | 只改不验，把问题留给用户 |

理由与 Pi 一致：`description` 是给参数校验器和「这工具能干什么」用的，行为策略集中一处才好维护
（Pi 用 `promptSnippet` + `promptGuidelines` 合进系统提示，形态不同，分工相同）。

**环境段报告实际能力。** `Environment` 除 cwd / OS 外还报告 sandbox 后端、网络边界和
workspace 模式（直写或 sandbox copy）。项目规则里的绝对 `path` 只作来源标记，工具路径仍以
`cwd` 为准。`Session.connect(system=...)` 显式接管时，不追加项目规则、技能清单或条件工具说明。

**同一路径的写操作排队。** 读写都走 `asyncio.to_thread`，「读-改-写」之间存在真实让出点：
并行批次里两个调用改同一个文件时，后写的会覆盖前一个的结果。`PathLocks` 按解析后的绝对路径
发一把 `asyncio.Lock`，`write_file` / `edit` / `delete_file` 在锁内完成各自的读改写
（对应 Pi 的 `withFileMutationQueue`）。表的大小被「一次会话里碰过的不同路径数」限住。

已知边界：锁只在**进程内**有效。两个 Gradus 进程改同一个工作区时仍会互相覆盖——那是跨进程锁的事，
不在这一层。

**工具分层（常驻 vs 按需）。** 常驻 13 个：`read_file` / `write_file` / `edit` / `delete_file` /
`grep` / `glob` / 命令（`bash` 或 `powershell`）/ `check_background` / `recall_history` / `codemode` /
`create_task` / `wait` + `tool_search`（有按需工具时自动出现）。编排类的其余 12 个
（`update_task` / `list_tasks` / `get_task` / `claim_task` / `complete_task` / `spawn_agent` /
`list_agents` / `send_message` / `close_agent` / `interrupt_agent` / `schedule_task` /
`manage_schedules`）默认不声明，由 `tool_search` 按需载入。

| | 常驻工具 | 常驻 schema | 每请求代价 |
| --- | --- | --- | --- |
| 治理前 | 25 | 12,968 字符（≈4.3k token） | 每请求都付 |
| 治理后 | 13 | 8,075 字符（≈2.7k token） | 省约 1.6k token/请求 |

为什么留 `create_task` 与 `wait`：「这件事要拆开做」的第一步和拆完等结果是必然动作，藏起来
会让模型在两个最常用的编排动作上先撞一次墙。`check_background` 也留常驻，因为命令工具的
`run_in_background` 描述直接指向它。

代价要说清：初始可发现性依赖「系统提示里最多 20 项目录 + `tool_search` 的检索质量」；超过目录上限的工具仍要依赖搜索或零命中索引。

**检索（学 Pi，另加中文）**：`tool_search` 用 **BM25**（k1=1.2、b=0.75），检索文档是
「工具名 + 下划线换空格的名字 + 描述 + 参数 schema 里的字段名与描述」；分词拆驼峰与下划线、
去停用词、简单复数词干化——这三件是 Pi `extensions/tool-search/tool.ts` 的做法。两处偏离
（Pi 的分词器只认 `[a-z0-9]`，中文会被整段丢掉）：

| 偏离 | 原因 |
| --- | --- |
| 中文按 **2-gram** 切（「标记任务完成」→ 标记/记任/任务/…） | 中文没有空格，整句会变成一个 token，只有切开才可能对上英文元数据 |
| 小型**双语同义词表**（任务→task、子代理→agent、定时→schedule…） | 工具元数据是英文的，中文查询需要一个落点；表小可审计，不用向量库 |

离线评测（12 个按需工具，22 条中英混合查询）：

| 实现 | hit@1 | hit@3 | MRR | 中文查询 |
| --- | --- | --- | --- | --- |
| 旧：空格切词 + 子串计数 | 36% | 36% | 0.36 | 14 条全部零命中 |
| 新：BM25 + 2-gram + 同义词 | **91%** | **100%** | **0.95** | 全部命中 |
| 新实现，池子扩到 72 个（+60 个合成 MCP 工具） | 86% | 95% | 0.92 | 仍全部命中 |

池子只有 12 个工具时 IDF 的作用有限——真正拉开差距的是**分词能不能把中文落到英文词上**。
规模变大后指标略降（干扰项变多），但没有塌。无关查询（「天气怎么样」「数据库迁移脚本」）
零命中，不误加载。

分词与 BM25 抽在 `coding/retrieval.py`，**`recall_history` 用同一套**（它原来也是空格切词 +
子串计数，中文按关键词找不回原文）。两处的区别只在文档构造：`tool_search` 的文档是工具
元数据（名字 + 描述 + schema 字段），`recall_history` 的文档是被压缩掉的消息正文。

**零命中不给「没找到」，给目录。** 检索猜不中时返回全部可加载工具的名字 + 一句话（`MAX_INDEX`
截到 30 个，MCP 池子可能上百），并提示用 `tool_search(load=["名字"])` 加载。目录只是**列出**，
不加载——加载要进下一轮的 tools 数组、按完整 schema 计费：12 个工具的 schema 是 4,988 字符
（≈1,660 token），而目录只要 ≈430 token 且只花一次。

`load` 按名字精确加载，不经过分词：**名字是稳定标识，中英文都不影响**。有了它，同义词表从
「生死攸关」降级成「影响排序」——猜不中也只是多一轮。

`recall_history` 的分词结果按 `(条目 id, 正文长度)` 缓存：已压缩的消息只追加、内容不变，键稳定；
区段几万字符时省掉重复分词（首次几十毫秒，之后基本为零）。

召回（`recall_history`）的完整说明——两条路径、预算、分词与片段的坑、兜底链、已知限制——见单独的
[recall.md](recall.md)。这里只记与工具面相关的部分。

**零命中的第二层兜底：小窗口选择器**（`coding/selector.py`，`selector` / `GRADUS_SELECTOR`，
默认开）。关键词**零命中**时再开一次独立请求：只给它「候选清单（id + 前 80 字，封顶 30 条）+
查询」，让它回 `{"ids": [...]}`，然后走已有的按 id 读取。它不读主对话、不带工具、不共享前缀缓存。

| 项 | 值 |
| --- | --- |
| 触发条件 | 只在关键词零命中时；命中时一次都不调 |
| 次数上限 | 一次 `recall_history` 最多一发，不递归（挑不出来就返回「没命中」） |
| 输入 | 约 300 token（8–30 条候选 + 查询） |
| 输出 | 50–250 token，`max_output_tokens=600`、`temperature=0` |
| 挑选上限 | `MAX_PICKS = 4`（挑多了会吃掉 recall 的读取预算） |
| 失败处理 | 解析失败/超时/异常一律返回空结果，绝不抛给调用方 |
| 用量 | `Session._selector_usage`，事后可查这次 recall 花没花额外的钱 |

真机实测（8 条历史、5 条精心构造的查询，其中 3 条关键词本来就命中）：**5/5 挑对**。典型例子
「别引额外的中间件」→ 挑到「缓存层用进程内 LRU」（关键词零命中）；「刚才测试跑得怎么样」→
关键词误命中 e4，选择器给了 e5。

已知限制有两条：**只在零命中时触发**——「命中但答错」这种情况它不会介入（上例里生产路径会给
e4）；**同一个模型给自己当裁判**，质量取决于模型这一轮。真要改，是把「是否命中」换成置信度
阈值，那需要先有打分分布的数据，暂不做。

目录列举并进了 `glob`：`list_dir` 已删除，用 `glob(pattern="*", mode="dirs")` 列一层、
`glob(pattern="**/*", mode="dirs")` 递归列目录——少一个工具、少一份 schema，行为不变。

## 6. 权限

`before_tool_call` 返回 `BeforeToolCallResult(block=True, reason=...)` 时，agent 不会执行工具，但会生成一条 `is_error` 结果交给模型。

已定：`before_tool_call` 是 async hook，需要确认时直接 `await` 一个注入的确认回调即可，不阻塞事件循环。

默认策略：优先读取工具自己的 `ToolCapability`。文件写工具与执行工具询问；只读工具放行；未声明能力的工具回落到原有工具名白名单。路径规则会从 `path` / `paths` / `apply_patch` 文件头中提取并统一检查敏感路径与越界；`.gradus/*` 默认禁止，只允许 `.gradus/spill/*` artifact。Shell 命令在执行前检测 `sed -i`、`perl -pi`、重定向、`tee`、`git apply`、PowerShell `Set-Content` / `Add-Content` / `Out-File` / `Clear-Content` 与 inline Python 等源码修改形态，并把具体风险写入确认原因。`local` Codemode 不再按只读放行，而是要求外层确认；脚本内写与命令仍由同一策略逐次判断、整段脚本只确认一次。扩展工具默认落在未知能力路径，按询问处理。

## 7. 会话与历史

历史落盘为 JSONL，格式对齐 Pi 的会话树：

- 第一行是 `{"type":"session","version":1,"id","model","workspace","created_at"}`；
- 之后每行 `{"type":"message","id":"e1","parentId":null,"message":...}`；当前只写线性链，叶子是最后一条；
- 恢复时从叶子沿 `parentId` 回溯到根；文件里若已有分叉，以最后一行为叶子；
- 压缩时追加 `{"type":"compaction","id","parentId","summary","firstKeptEntryId"}`；原消息不删。**压缩不替换历史**：`SessionFile` 只记一条状态（摘要 + `firstKeptEntryId`），模型看到的视图由 `context.project_view` 派生；运行中与恢复后走同一个函数。
- 工作区修改追加 `{"type":"change",...}`；context-overflow 恢复追加 `{"type":"overflow",...}`。两者都参与线性 parent 链，但不是消息、不进入模型投影。

`Session.prompt` 在 `AgentDone` 时把 `new_messages` 追加到文件。恢复时校验 entry `id` 唯一、`parentId` 无缺失、压缩引用的 entry 存在，并要求 `ToolCallBlock` 与 `ToolResultMessage` 一一对应；不满足直接拒绝启动。

上下文预算在轮次开始前与轮次收尾各检查一次，都不在运行中改历史：

- 收尾那次不能省。只在开头检查的话，本轮新增的内容要等下一次请求才被算进去，而那时
  `transform_messages` 的兜底裁剪已经先把旧消息丢了：现象是「没报错、也没压缩」，历史却在
  悄悄变短。收尾时检查，本轮的全部消息都已经在历史里，压缩才有东西可折；
- 窗口从哪来：**模型的物理上限**（`ai.models` 的三层来源：显式配置 > `GET {base}/models`
  元数据（`probe_limits`，默认关）> 实测过的静态表 > 默认 128k）。配置里显式写的
  `context_window` 只能**往下压**，超过已知上限会被收敛到上限（超了只会换来一次 400）。
  窗口能力与预算口径分开放：`spec.window_limit` 是能力，`spec.context_window` 是预算；
- 输出上限反过来：`max_output_tokens` 会原样进请求，模型支持 384k 不代表每次都要 384k，
  所以缺省仍是保守值，能力单独记在 `spec.output_limit`；
- 估算：宽字符（CJK / 假名 / 谚文）按 1 字 1 token，其余按 3.5 字符 1 token；**锚点绑在「请求」上**——记下每次真实请求的输入 token 与该请求包含的消息条数，之后只估算新增部分，压缩或裁剪后锚点清空，等下一次请求重新锚定；
- 工作窗口：`spec.context_window` 是默认工作预算，`spec.window_limit` 才是模型能力上限；已知模型的 1M/更大能力不会被直接当成每轮工作窗口。可用 `context_window` / `GRADUS_CONTEXT_WINDOW` 覆盖工作窗口；
- 触发：以 `context_window - max(16384, max_output_tokens)` 为可用输入，乘以内部默认比例 `0.75`，再夹在 `32k` 下限和 `160k` 上限之间；这些是内部策略常量，不要求用户理解或配置 `ratio/headroom`。启动与换模型时都校验「保留量 < 触发线」，不满足直接拒绝；
- 请求前裁剪：投影后超过触发线时，先对旧 tool result 做 head/tail 裁剪，再执行原有硬裁；原文仍在 session 日志中，可通过 recall/恢复查看。裁剪写入 `prune` 事件，不把裁剪后的内容写回 canonical history；
- 保留量按**触发线的比例**给：`clamp(ratio × 触发线, 下限, 上限)`，再被「触发线的一半」压一次。三个预设（`keep_preset` / `GRADUS_KEEP_PRESET`）：`conservative` (0.10/8k/24k)、`balanced` (0.25/12k/64k，默认)、`aggressive` (0.40/16k/120k)。固定值在小窗口下会大于触发线（压完原地打转），在大窗口下又只留 2%——窗口是买来的容量，按比例缩放才对得上；上限防止大窗口把单次请求的输入成本顶上去。显式 `context_keep_tokens` 仍然优先；
- 切点：从末尾往前累加，取最早一个仍在保留量内的 `user` 消息；只切在 user 处，工具调用与结果不会被拆开；**当前这一轮不切**（`select_cut` 拿不到合法切点时返回空），所以压缩总是从第二轮起才可能发生；
- 摘要：**重放主前缀**——把可见历史原样塞进请求，末尾追加一条「压缩成交接摘要」的用户消息；工具定义与系统提示也照发，这样这次调用是上一次真实请求的真前缀，provider 的提示缓存可以复用。摘要请求里出现工具调用即判失败；装不下时退回「拍成文本、另起请求」的兜底路径。失败只放弃本次压缩，不打断当前轮次；
- 接受条件：摘要完的视图必须比压缩前**更小**才提交，否则宁可不动。压前压后都用**纯估算**比：`context_tokens` 会退回「最后一条带 usage 的 assistant」，那个数描述的是压缩**前**发出的请求，两边相等，压缩会被永远拒掉；
- 安装：压缩后**不重建 `Agent`**，只把新的 `CompactionState`（摘要 + 完整历史里的起点）装进会话槽位；`transform_messages` 先投影再裁剪，`Agent` 内部历史始终完整；
- 视图：`Session.messages` 是投影结果（摘要 + 保留段），`Session.history` 是完整历史。压缩不改前者以外的任何东西，`load()` 也只还原状态、不裁剪历史；
- 请求前硬裁：`transform_messages` 里对**投影后的视图**按 user 边界丢弃头部整轮，并把「丢了多少条、约多少 token」记成一条 `{"type":"trim"}` 会话记录——静默丢弃会让「它为什么忘事」无从回答；
- 换模型：`with_choice` 是**显式优先**——候选条目自己写了窗口/输出上限就用它，没写就沿用当前会话的口径，不退回默认值（否则「条目忘了写」和「条目写了默认值」长得一样，用户配的窗口被悄悄盖掉）。

换模型：启动时由 `config` 选定；运行中需要换时，用 `Agent.connect(messages=...)` 重建 Agent，因为 Provider 的模型名在构造期固定。

### 7.1 运行级重试

`ai` 的传输重试只覆盖「尚未吐出任何事件」的失败（408 / 409 / 425 / 429 / 5xx、连接失败）。运行级重试补的是剩下的情况：中途断流、空流、厂商违约——它们都以 `AgentError(kind="provider")` 结束，且失败的半轮不会进入历史。

- 位置：`session._run` 捕获 `AgentError` 后用 `agent.continue_()` 重跑，不重复追加用户消息；
- 次数：额外重试 2 次，退避 0.5s 起、逐次翻倍、单次上限 30s；
- 范围：只重试 `provider`；`aborted` / `max_turns` / `config` 不重试；消息里能解析出 HTTP 状态时，只重试 `RETRYABLE_STATUS` 中的状态；
- context overflow：常见 context-length / prompt-too-long 文案与 HTTP 413 单独分类，不进入普通重试；`Session` 强制压缩、激进投影裁剪并重排 trim，确认估算变小后只重试一次。再次 overflow 或无法缩小则原样失败，并写 `overflow` 记录；
- 换模型：不做自动降级链，也不按任务自动选模型；模型由启动配置决定，要换就重建 `Agent`；
- 落盘：`AgentError.new_messages` 是失败前已完成的轮次，与 `AgentDone` 一样追加到会话文件，避免文件落后于内存历史。

### 7.2 完成门禁

`CompletionGate` 观察成功的文件修改与验证命令。Shell 写源码也计为修改。验证命令按命令分段和可执行程序识别，`echo pytest`、`... || true` 等文本或失败掩码不会算验证。修改后的最新版本如果没有成功运行测试、构建、lint 或检查命令，模型第一次正常停止会被 `finish_turn` 转成 `continue`，`prepare_next_turn` 注入一次通用复盘要求：按用户需求列验证证据、运行最相关检查、明确剩余缺口。同一个修改版本最多提示一次，避免无限循环；成功验证后不再打扰。

## 8. 观测

`coding` 订阅 `AgentEvent`，不改事件。终端渲染集中在 `render.render()`，CLI 只负责读写终端：

- `ToolExecutionStart` / `End`：展示工具名、耗时、首行结果；
- `ToolExecutionUpdate`：实时输出；
- `AgentError`：打印 `kind` 与消息；
- `StreamDone.usage`：累计 token 与缓存命中；
- `--log PATH`：把 `ToolExecutionEnd` / `AgentError` 以 JSONL 追加写入，默认不写文件。

## 9. 未定项

本层未定、推迟与回补条件统一维护在 [coding_plan.md](../coding_plan.md) 里程碑表的「未定 / 推迟」列。
本文件只记录已定的契约，不维护第二份清单。
