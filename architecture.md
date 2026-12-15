# KittyMind 架构与模块说明（详细版）

> 本文以**当前代码**为准（2026-12），逐模块说明：它解决什么问题、怎么设计、如何被装配进来、包含哪些类与方法。
> 目标是让没看过这个仓库的人，读完能独立定位到"某件事发生在哪个文件、哪个函数"。
>
> 阅读顺序建议：第 1~3 章建立全局图景 → 第 4 章按需查阅模块 → 第 5 章跟着一次对话走完全链路 → 第 8 章看前后端契约 → 附录查文件。

---

## 目录

1. [项目定位与整体架构](#1-项目定位与整体架构)
2. [进程与启动装配](#2-进程与启动装配)
3. [模块总览与依赖规则](#3-模块总览与依赖规则)
4. [模块详解](#4-模块详解)
   - 4.1 [config.py — 统一配置](#41-configpy--统一配置)
   - 4.2 [core/ — LLM 接入层](#42-core--llm-接入层)
   - 4.3 [agent/ — Agent 编排](#43-agent--agent-编排)
   - 4.4 [context/ — token 计量与上下文压缩](#44-context--token-计量与上下文压缩)
   - 4.5 [tools/ — 工具系统](#45-tools--工具系统)
   - 4.6 [memory/ — 长期记忆](#46-memory--长期记忆)
   - 4.7 [embeddings/ — 向量编码](#47-embeddings--向量编码)
   - 4.8 [session/ — 会话持久化与检索](#48-session--会话持久化与检索)
   - 4.9 [storage/ — SQLite 底座](#49-storage--sqlite-底座)
   - 4.10 [events/ — 事件总线](#410-events--事件总线)
   - 4.11 [usage/ — 用量与成本](#411-usage--用量与成本)
   - 4.12 [skills/ — 技能系统](#412-skills--技能系统)
   - 4.13 [workspace/ — 工作区](#413-workspace--工作区)
   - 4.14 [kittymind/web/ — 联网能力](#414-kittymindweb--联网能力)
   - 4.15 [kittymind/common/ 与 prompts.py](#415-kittymindcommon-与-promptspy)
   - 4.16 [server/ — WebSocket 服务与 RPC](#416-server--websocket-服务与-rpc)
5. [一次对话的完整生命周期](#5-一次对话的完整生命周期)
6. [贯穿全项目的设计原则](#6-贯穿全项目的设计原则)
7. [运行时数据目录](#7-运行时数据目录)
8. [前端与后端的交互契约](#8-前端与后端的交互契约)
9. [扩展指南：新增工具 / 后端 / RPC / 迁移](#9-扩展指南新增工具--后端--rpc--迁移)
10. [测试体系](#10-测试体系)
11. [附录 A：逐文件索引](#11-附录-a逐文件索引)
12. [附录 B：类与方法速查](#12-附录-b类与方法速查)

---

## 1. 项目定位与整体架构

KittyMind 是一个**桌面 AI Agent**：Electron 做窗口与桌宠，Python 做 Agent 内核，两者通过本机 WebSocket 上的 JSON-RPC 通信。

核心能力：

- 多厂商 LLM（OpenAI 兼容接口 + Anthropic），全程流式输出；
- 工具循环（ReAct）：内置文件/Shell/Git/截图/剪贴板/联网/记忆/技能/验证等工具，支持外部 MCP 工具；
- 上下文压缩：微压缩 + 轨迹摘要 + 反抖动；
- 子 Agent 委派：独立上下文、深度与总数预算、挂钟超时；
- 长期记忆：Markdown 为真相源，向量索引为派生层，召回融合关键词；
- 会话持久化：SQLite + FTS5 全文检索 + 增量提交 + 崩溃恢复；
- 工具安全：三道权限闸门、守护栏、审计、脱敏；
- 桌面形态：聊天窗、透明桌宠窗、全局热键悬浮输入层。

架构骨架（自外向内）：

```
┌──────────────────────────── Electron 主进程 (electron/main.js) ────────────────────────────┐
│  spawn Python 子进程 → 读 stdout "[ready] ws://..." → 建立 WebSocket → 三窗口 + 托盘 + 热键 │
│  ipcMain: ws:call (RPC 转发) / ws:event:* (服务端推送广播)                                │
└───────────────────────────────────┬────────────────────────────────────────────────────────┘
                                    │ JSON-RPC over WebSocket (127.0.0.1:8765，仅环回)
┌───────────────────────────────────▼────────────────────────────────────────────────────────┐
│ server/  ws_server → RpcHandler → PermissionBridge                                          │
│   turn/run | turn/resume | turn/cancel | session/* | workspace/* | usage/* | 审批往返       │
└───────────────────────────────────┬────────────────────────────────────────────────────────┘
                                    │ 直接方法调用（同进程、同事件循环）
┌───────────────────────────────────▼────────────────────────────────────────────────────────┐
│ agent/KittyAgent  —— 唯一 ReAct 入口 run_conversation/resume_conversation → async_stream_run │
│   ├─ core/        LLM 适配器（OpenAI / Anthropic）、瞬时错误重试                             │
│   ├─ context/     TokenTracker、微压缩、轨迹压缩                                            │
│   ├─ tools/       Registry / Executor / 权限 / 守护栏 / 审计 / builtin / MCP                 │
│   ├─ memory/      召回、提取、整合、向量索引、派生库                                         │
│   ├─ session/     SQLite 会话库、FTS5 检索、增量提交                                         │
│   ├─ usage/       按模型聚合 token 与成本                                                    │
│   ├─ skills/      技能文档目录                                                                │
│   ├─ workspace/   工作区 JSON 清单                                                           │
│   └─ events/      EventBus：WS 推送与子 Agent 事件的唯一出口                                │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
                                    │
                        storage/（SQLite 迁移、自检、备份、原子写）
```

关键取舍：

- **单进程、单事件循环**。Python 侧不做多进程/多租户；SQLite 同步调用直接跑在事件循环上。工具体（阻塞型）通过 `asyncio.to_thread` 下线，LLM 与网络工具原生异步。
- **Agent 是唯一知道所有集成层的地方**。工具不知道 session 存在，session 不知道 LLM 存在；装配集中在 `server/app.py::build_agent()` 与 `KittyAgent.__init__`。
- **真相源唯一，其余可重建**。Markdown 是记忆真相，`events.jsonl` 是记忆变更真相，`sessions.db` 是会话真相；`memory.db`、FTS 索引坏了直接重建。

---

## 2. 进程与启动装配

### 2.1 开发模式启动链

1. Electron 主进程 `electron/main.js` 的 `app.whenReady()`：
   - `killOrphan()`：按 `~/.kittymind/server.pid` 清理上次残留的 Python 进程；
   - `spawnPython()`：开发态执行 `uv run python -m server.app`，打包态执行 `resources/server/server.exe`，注入 `PYTHONUTF8=1`；
   - `waitForReady()`：扫描 stdout，匹配 `[ready] ws://...`（30s 超时）——这是跨语言的**启动契约**，`server/ws_server.py` 用 `print()` 写这一行而不是 logging；
   - `PythonBridge.connect(url)`：建立 WS，维护 `id → Promise` 请求表与事件订阅表；
   - 创建聊天窗 / 桌宠窗 / 悬浮层，注册托盘与全局热键。
2. Python 侧 `server/app.py::main()`：
   - `setup_logging()`（日志走 stderr，stdout 只保留启动横幅）；
   - 读 `WS_HOST` / `WS_PORT`（环境变量优先于 `cfg`）；
   - `build_agent(bridge)` 装配所有依赖；
   - `start_server(...)` 起 WebSocket，启动失败且是端口占用则端口 +1 重试（最多 `PORT_RETRY_COUNT` 次）；
   - 退出时关闭 MCP 连接、会话库、记忆索引/账本。

### 2.2 `build_agent()` 的装配顺序（理解依赖关系的关键）

`server/app.py:70`：

1. `BaseAgentLLM()` —— 从环境变量读 `LLM_MODEL_ID/API_KEY/BASE_URL`；
2. `MemoryStore()` —— 记忆目录，构造时做启动自检（隔离坏文件）；
3. 构造内置工具：时间、ls、glob、grep、file_read/write/edit、git、bash、screenshot、clipboard、write_memory、verify、web_search、web_extract；
4. 若 `cfg.SKILL_ENABLED`：`SkillStore()` + `load_skill` / `write_skill`；
5. `discover_mcp_tools()` —— 并发连接 `~/.kittymind/mcp.json` 中的外部 server，返回 `(tools, connections)`；
6. `EventBus()` —— **先建总线**，同时传给 `TaskTool` 和 `KittyAgent`，保证子 Agent 生命周期事件走同一个出口；
7. `TaskTool(llm, sub_tools, ask_fn, event_bus)` —— 子 Agent 的委派入口；
8. `KittyAgent(...)` —— 传入全部工具、system prompt、session/workspace/memory/skill store、审批函数；
9. 打印辅助模型、MCP 工具数、技能数等启动横幅。

CLI 入口 `chat_async.py` 是同一套组装的简化版（工具更少、`ask_fn=_cli_ask`、无 WS），用于本地调试。

---

## 3. 模块总览与依赖规则

### 3.1 模块职责表

| 目录/文件 | 职责 | 主要使用方 |
|---|---|---|
| `kittymind/config.py` | 全局配置单例 `cfg`，支持 `~/.kittymind/settings.json` 覆盖 | 所有模块 |
| `kittymind/core/` | LLM 门面、OpenAI/Anthropic 适配器、流式事件、JSON 解析、调用留档 | `agent/`、`context/`、`memory/` |
| `kittymind/agent/` | ReAct 主循环、委派预算、自我验证器 | `server/`、`tools/builtin/task_tool.py` |
| `kittymind/context/` | token 估算、工具输出微压缩、轨迹摘要压缩 | `agent/` |
| `kittymind/tools/` | 工具契约、注册表、执行管线、权限、守护栏、审计、脱敏、内置工具、MCP | `agent/`、`server/` |
| `kittymind/memory/` | Markdown 记忆存储、frontmatter、账本、派生库、向量索引、召回、提取整合 | `agent/`、`tools/builtin/write_memory_tool.py` |
| `kittymind/embeddings/` | embedding 协议与 OpenAI 兼容实现 | `memory/index.py` |
| `kittymind/session/` | SQLite 会话库、FTS5、分页、归档、崩溃标记、用量落库 | `agent/`、`server/` |
| `kittymind/storage/` | 迁移执行器、自检/备份/回收、原子写 | `session/`、`tools/audit.py`、`memory/` |
| `kittymind/events/` | asyncio 事件总线与事件名常量 | 全链路 |
| `kittymind/usage/` | 按 turn 聚合用量、价目表、成本估算 | `agent/`、`server/` |
| `kittymind/skills/` | 技能文档存储与 frontmatter | `agent/`、工具 |
| `kittymind/workspace/` | 工作区 JSON CRUD | `agent/`、`server/` |
| `kittymind/web/search/` | 搜索后端 Protocol 与 Tavily/Bing/SearXNG 实现 | `tools/builtin/web_search_tool.py` |
| `kittymind/web/extract.py` | 网页下载 + HTML 正文提取 | `tools/builtin/web_extract_tool.py` |
| `kittymind/common/` | 横切基础设施：`encoding.py`（字节解码/行切分）、`logging_setup.py`（根 logger 配置）、`net_retry.py`（网络工具瞬时错误重试） | 多个工具、验证器、搜索后端、`web/extract.py`、`server/app.py` |
| `kittymind/prompts.py` | 所有 prompt 常量与构建函数 | `agent/`、`context/`、`memory/`、`tools/` |
| `server/` | WS 服务、RPC 路由、审批桥 | Electron |
| `electron/` | 桌面壳与渲染层 | 用户 |

### 3.2 依赖方向（硬规则）

```
server/  →  agent/  →  tools/  →  memory/  →  embeddings/
             │           │         session/     storage/
             │           └── context/  usage/  events/  skills/  workspace/  web/
             └── core/  prompts.py  config.py  common/
```

- `storage/` 不含业务语义，被 `session/` 与 `tools/audit.py` 共用（`session/` 不能被 `tools/` 反向依赖）。
- `memory/store.py` 只管 Markdown 读写，不碰向量；`memory/index.py` 只接收 `all_memories()` 的结果做对账，不读目录。
- `tools/` 不知道 `session/` 存在；`session/` 不知道 LLM 存在。
- 循环导入用两种手段打破：
  - 包级**懒导出**（PEP 562）：`kittymind/__init__.py`、`kittymind/agent/__init__.py`；
  - 函数内 import：`agent/kitty_agent.py` 里的 `TaskTool` 反向导入、`embeddings/*` 的懒导入 SDK。
- `tools/mcp/__init__.py` 刻意**不**再导出 `loader`，避免每次权限检查都级联加载 MCP SDK。

---

## 4. 模块详解

### 4.1 `config.py` — 统一配置

**作用**：集中声明所有可调参数与路径；运行时从 `~/.kittymind/settings.json` 覆盖；模块级单例 `cfg` 被全仓 `from kittymind.config import cfg` 使用。

**设计要点**：

- 默认值写在模块常量里；`_Config.__init__` 用 `globals()` 反射所有大写、非下划线的常量复制到实例，再应用 settings 覆盖。
- 只有 `_OVERRIDABLE` 白名单内的键允许覆盖；`Path` 类型（数据目录）不可覆盖，避免破坏目录结构。
- 类型转换 `_coerce()` 按默认值类型进行；**布尔单独处理**（`bool("false")` 为 True 的坑），识别 true/false/yes/no/on/off 等字面量，识别不了就告警并沿用默认值。
- 读取 settings.json 支持简单的 JSONC（丢弃 `//` 开头的行）；JSON 语法错误、顶层非对象等一律显式 `stderr` 告警，不静默。
- `_DEPRECATED_ALIASES` 保留旧键名映射（当前为空）。
- `cfg.reload()` 重新加载，供设置面板保存后调用。

**配置分组**（默认值见文件）：

| 分组 | 代表项 |
|---|---|
| 数据目录 | `KITTYMIND_DIR`、`SESSIONS_DB`、`MEMORY_DIR`、`TOOL_AUDIT_DB/JSONL`、`LLM_TRACE_JSONL`、`MCP_CONFIG_FILE`、`SKILLS_DIR` |
| 超时/限制 | `BASH_TIMEOUT`、`BASH_MAX_TIMEOUT`、`FILE_READ_MAX_BYTES`、`TOOL_MAX_OUTPUT`、`TOOL_MAX_CONCURRENCY` |
| 记忆 | 召回条数/长度/模式/门控、向量候选数、提取与整合阈值、保留期 |
| 向量 | `EMBEDDING_MODEL_ID/BASE_URL/DIM/BATCH/TIMEOUT` |
| 联网 | `WEB_SEARCH_BACKEND/BASE_URL/MAX_RESULTS/TIMEOUT`、`WEB_EXTRACT_*`、`TOOL_NETWORK_RETRY_*` |
| Agent | `AGENT_MAX_ITERATIONS`、`SUBAGENT_*`、`LLM_*`、压缩参数 |
| 工具安全 | 守护栏阈值、审计/脱敏开关、`PERMISSION_ASK_TIMEOUT` |
| 存储维护 | `DB_MAINTENANCE_ENABLED`、备份/回收/保留期参数 |

**关键方法**：`_Config.__init__`、`_load_settings()`、`_coerce()`、`reload()`、`_warn()`。

> 注意：密钥类配置（`LLM_API_KEY`、`EMBEDDING_API_KEY`、`WEB_SEARCH_API_KEY`）**只从环境变量读**，不进 settings.json。

---

### 4.2 `core/` — LLM 接入层

#### 4.2.1 `core/llm.py`

**`BaseAgentLLM`**：统一 LLM 客户端门面，负责参数合并、异常包装、瞬时错误重试。真正的协议差异在适配器里。

| 成员 | 说明 |
|---|---|
| `__init__(model/api_key/base_url/temperature/max_tokens/timeout)` | 缺省从环境变量 `LLM_*` 读；三者缺一直接抛 `BaseAgentException`；`create_adapter()` 按模型名选适配器 |
| `_base_kwargs(kwargs)` | 合并调用级参数与默认值，不修改调用方字典 |
| `invoke(messages, **kwargs)` | 非流式调用；遇瞬时错误按指数退避 + 抖动重试（`LLM_RETRY_MAX_ATTEMPTS`/`LLM_RETRY_BASE_DELAY`）；非瞬时错误包成 `LLMException` |
| `async_stream_with_tools(messages, tools, **kwargs)` | 流式调用；**重试边界卡在第一个事件产出之前**（`yielded` 标记），已经流出内容后失败不再重试，避免前端看到重复内容 |
| `get_aux_llm()` | 构造辅助小模型客户端（压缩摘要/记忆提取/召回筛选）；未配置或构造失败返回 `None`，调用方回退主模型；失败结果不缓存 |
| `reset_aux_llm()` | 清缓存（配置热更新/测试隔离） |

**瞬时错误分类**：`APIConnectionError`、`APITimeoutError`、`RateLimitError`、`InternalServerError`（OpenAI 与 Anthropic SDK 两套）。4xx 业务错误不重试。

#### 4.2.2 `core/llm_adapters.py`

| 类/函数 | 说明 |
|---|---|
| `BaseLLMAdapter` | 适配器抽象：`_create_client`、`_create_async_client`、`invoke`、`async_stream_with_tools`、`_trace` |
| `OpenAIAdapter` | OpenAI 兼容端点（DeepSeek/Qwen/Kimi/Ollama 等）。流式把 `delta.content` 转 `text_delta`；工具调用按 `index` 累积分片，`id/name` 只取首次出现（部分网关每个 chunk 重传完整 id，用 `+=` 会拼出超长 call_id）；结束时发 `tool_calls_done` 与 `usage` |
| `AnthropicAdapter` | OpenAI 格式 ↔ Anthropic 格式转换。要点：`base_url` 去掉尾部 `/v1`（Anthropic SDK 自带 `/v1/messages`）；`_to_anthropic_messages` 跳过 system、把连续 tool 结果合并进 user 消息、assistant tool_calls 转 `tool_use` 块；`_to_anthropic_tools` 转 `input_schema`；`_make_params` 合并所有 system 消息；`_prompt_tokens_from_usage` 把 `input + cache_creation + cache_read` 三段相加；流式处理 `content_block_start/delta`、`input_json_delta`、`message_delta` |
| 缓存断点 | `_mark_cache_breakpoint` / `_add_cache_breakpoint`：在 tools 最后一项、system、messages 最后一条打 `cache_control: ephemeral`，共 3 个断点（上限 4） |
| `create_adapter(model, ...)` | `claude-*` / `anthropic.*` → AnthropicAdapter，其余 → OpenAIAdapter |

#### 4.2.3 `core/llm_response.py`

- `StreamEvent(type, delta, tool_calls, usage)`：`text_delta` / `tool_calls_done` / `usage` 三种。
- `LLMResponse(content, tool_calls)`：非流式返回；`is_tool_call()`。

#### 4.2.4 `core/llm_json.py`

| 函数 | 说明 |
|---|---|
| `extract_json_text(text, opener, closer)` | 从模型输出剥 ```` ``` ```` 围栏、按括号截取 JSON 片段；找不到返回 None |
| `parse_tool_arguments(raw)` | 工具参数解析，返回 `(args, error)`；**error 非 None 时调用方必须拒绝执行**（fail-closed），不允许兜底成 `{}` |
| `log_parse_failure(where, text, detail)` | 统一解析失败日志，带原始输出截断片段 |

#### 4.2.5 `core/llm_trace.py`

- `LLMTraceLog.record(...)`：JSONL 追加一次 LLM 调用（模型、base_url、是否流式、请求/响应、错误、耗时）；写入失败静默；超过 `LLM_TRACE_MAX_BYTES` 轮转为 `.1`。
- `trace_level()`：`off` / `on_error`（默认）/ `all`。
- `get_llm_trace_log()`：进程级单例；`off` 返回 None。

#### 4.2.6 `core/exceptions.py` / `core/message.py`

- 异常基类 `BaseAgentException` 及 `LLMException`、`AgentException`、`ConfigException`、`ToolException`、`MemoryException`。
- `Message` 是兼容 OpenAI 格式的 pydantic 模型（`content/role/timestamp/metadata/tool_calls/tool_call_id`），当前主链路直接使用 dict，`Message` 主要作为结构化辅助。

---

### 4.3 `agent/` — Agent 编排

#### 4.3.1 `agent/base.py`

`Agent` 基类只保存 `name/llm/system_prompt/description`，`__str__` 输出摘要。真正的能力全在 `KittyAgent`。

#### 4.3.2 `agent/kitty_agent.py`（核心，886 行）

**模块级常量/辅助**：

- `_INTERNAL_KEYS = ("_seq", "ok", _SUMMARY_MARKER)`：发给 LLM 前必须剥掉的内部键。
- `_DANGLING_TOOL_CALL_MESSAGE`：悬空变更类工具调用恢复时合成的"状态未知"结果。
- `_fresh_tracker()`：按当前配置新建 `TokenTracker`。
- `_RECALL_CACHE_MAX = 256`：会话级召回段缓存上限（LRU）。

**`TurnContext`（dataclass）** —— 一轮 ReAct 的全部运行态，生命周期等同一次 `run_conversation`：

| 字段 | 用途 |
|---|---|
| `messages` | 发往 LLM 的工作集（含 system/历史/本轮消息） |
| `loaded_seqs` | 已持久化的 seq 集合，用于对账"哪些旧行被压缩掉" |
| `tools_schema` | 本轮回下发的工具 schema |
| `tracker` | `TokenTracker` |
| `compressor` | `ContextCompressor` |
| `session_id` / `effective_workspace_id` | 会话与工作区 |
| `turn_messages` | 本轮新增消息（用于增量提交） |
| `final_text` / `cooldown_until` / `ineffective_count` | 收尾文本与压缩反抖动状态 |
| `guardrail_state` | 本轮守护栏状态 |
| `recorder` | `UsageRecorder` |

**`RunResult`（dataclass）**：`text` / `messages` / `usage_recorder`，供 `run()` 一次性返回给 `task_tool`。

**`KittyAgent` 方法总览**：

| 方法 | 说明 |
|---|---|
| `__init__` | 注册工具、创建 `ToolExecutor`（注入守护栏/审计）、解析辅助模型、创建 EventBus/记忆召回器/召回缓存 |
| `aux_model`（property） | 辅助任务用的小模型，未配置回退主模型 |
| `run_conversation(session_id, input_text, workspace_id, root=True)` | 主入口：组装 `TurnContext` → `_run_turn` |
| `resume_conversation(session_id, workspace_id)` | 崩溃续跑：不追加用户消息；先处理悬空 tool_call，再跑循环 |
| `_build_turn_context(...)` | 解析工作目录（显式 workspace > 会话 header > 默认目录）、加载历史并打 `_seq`、从持久化状态种入压缩状态 |
| `_run_turn(...)` | 根作用域生命周期：设置/还原 `bash_cwd`、委派预算、根 session、用量 recorder；`finally` 里 `mark_turn_finished` |
| `_resolve_dangling_tool_calls(...)` | 幂等工具重跑；变更类工具合成"状态未知"；按声明序发 tool_call/tool_result 事件 |
| `async_stream_run(...)` | 循环本体（见下） |
| `run(...)` | 消费 `run_conversation` 的流，聚合最终文本 + 消息 + 用量 |
| `_inject_memory_recall` / `_recall_section` / `_compute_recall_section` / `_mark_recall_stale` | 召回段注入与按会话冻结；超时降级关键词 |
| `_inject_skill_catalog` | 技能目录作为独立 system 消息追加 |
| `_build_messages` | 主 system + 历史（打 `_seq`）+ 可选用户消息 |
| `_strip_internal` | 剥离内部键后浅拷贝 |
| `_maybe_compress_async` / `_compression_trigger` / `_compress_result` | 修剪 + 阈值/冷却判断；摘要调用丢线程 |
| `_check_anti_thrash` | 连续两次压缩未降占用 → 冷却 |
| `_commit_new_messages` / `_commit_compaction` / `_commit_turn` | 轮内增量提交 / 压缩即时落库 / 轮尾收尾 |
| `_find_prev_seq` / `_find_next_seq` / `_midpoint_seq` | 摘要行小数 seq 计算 |
| `_extract_memories_bg` | 本轮结束后后台提取记忆（强引用任务集，防 GC） |

**`async_stream_run` 的循环步骤**（理解项目行为的核心）：

1. `emit(AGENT_START)`。
2. **轮内增量提交**：若 `turn.turn_messages` 非空（正常路径是用户消息；续跑是悬空恢复结果），先 `_commit_new_messages`；随后 `mark_turn_started(session_id)`（崩溃检测标记）。
3. 注入记忆召回段（独立 system，插在 index 1）与技能目录（追加在现有 system 之后）。
4. 最多 `max_iterations` 次循环：
   1. `_maybe_compress_async`：先 `prune_tool_outputs` 微压缩，再按 `ratio >= COMPRESS_THRESHOLD_RATIO` 且不在冷却期触发轨迹压缩；摘要调用放 `to_thread`。
   2. 若压缩发生：标记召回段 stale（压缩后下次重算）、`_commit_compaction` 立即落库。
   3. `emit(AGENT_THINKING)`。
   4. 消费 `llm.async_stream_with_tools`：
      - `text_delta`：收集、`emit(AGENT_CHUNK)`、`yield` 给 RPC；
      - `tool_calls_done`：拿到整批工具调用；
      - `usage`：校准 tracker、记入 recorder、`emit(AGENT_CONTEXT_USAGE)`、必要时反抖动。
   5. **没有 tool_calls 即最终回答**：`final_text = step_text`，跳出循环。
   6. 否则构造 assistant 消息（无文本时 content=None），按声明序推 `AGENT_TOOL_CALL`，`execute_batch` 执行，按声明序推 `AGENT_TOOL_RESULT` 并把结果回填 `messages/turn_messages`，再 `_commit_new_messages` 增量提交本批。
5. `_ensure_final_text`（迭代耗尽抛 `AgentException`）；回填 `RunResult`；追加最终 assistant 消息；`_commit_turn`（最后一条消息 + `last_prompt_tokens` + 用量成本）；`emit(AGENT_DONE)`；若有记忆则后台 `extract_memories`。
6. 任意异常：`emit(AGENT_ERROR)` 后原样抛出。

**根/子作用域差异**（`_run_turn(root=...)`）：

| | root=True | root=False（子 Agent） |
|---|---|---|
| `bash_cwd` | 按工作区设置 | 沿用父级 |
| 委派预算 | 新建 | 不重置 |
| 根 session 标签 | 设置为本会话 | 保留父级真实 session |
| 用量 recorder | 注入 ContextVar | 沿用父级 |
| 崩溃标记 | `finally` 清除 | 不触碰 |

#### 4.3.3 `agent/delegation.py`

用 ContextVar 携带"当前上下文归属的根作用域"，避免给 `task` 工具加隐藏参数。

| 成员 | 说明 |
|---|---|
| `DelegationLimit` | 深度/总数超限异常 |
| `DelegationBudget` | `depth/spawned/max_depth/max_total` + 线程锁；`spawned` 单调递增，表示"整棵树总共能派多少" |
| `current_budget()` | 读当前预算 |
| `set_root_budget` / `reset_root_budget` | 根 Agent 建预算并注入 |
| `set_root_session` / `reset_root_session` / `current_root_session` | 根 session 标签，供审批事件归属 |
| `set_root_usage_recorder` / `reset_root_usage_recorder` / `current_root_usage_recorder` | 子 Agent 用量回传父级 |
| `can_delegate(budget)` | 是否还能派（None = CLI 无预算，允许一次） |
| `child_scope(budget)`（contextmanager） | 进入子作用域：锁内检查并 `depth+1/spawned+1`；退出只 `depth-1`；budget 为 None 时临时创建并注入 |

#### 4.3.4 `agent/verify/runner.py`

- `VerifyResult(ok, evidence)`。
- `Verifier` 抽象：`run(workdir)`。
- `CommandVerifier`：跑一条命令（Windows `shell=True`，POSIX `bash -c`），退出码 0 为通过；输出截断 `VERIFY_MAX_OUTPUT`。
- `ProbeVerifier`：探测 HTTP URL（状态码 <500）或 `host:port`（TCP connect），按 `retries/interval` 重试。
- 设计上只产出证据，不做自动重试/自动修复——是否重试由模型看 evidence 决定。

---

### 4.4 `context/` — token 计量与上下文压缩

#### 4.4.1 `context/token_counter.py`

- `estimate_tokens(messages)`：无 tiktoken 依赖的字符估算。CJK 约 1.7 字符/token，ASCII 4 字符/token，每条消息 +4 role 开销；工具名与参数也计入。
- `TokenTracker(context_window, reserved_output)`：
  - `update_from_usage(usage)`：用真实 usage 校准 `_last_prompt_tokens = prompt + completion`；
  - `ratio(messages)`：优先用真值，否则估算；
  - `used_tokens(messages)`：有真值时返回**上一轮**实测值（展示/校准用）；
  - `current_tokens(messages)`：**永远只估算**，用于溢出判断（实测值描述的是更早、更短的列表，拿来判断当前列表会误判）；
  - `effective_window`：`window - reserved_output`。

#### 4.4.2 `context/micro_compaction.py`

`prune_tool_outputs(messages, keep_recent=3, max_chars)`：

- 只修剪 `role=tool` 的超长输出；最近 3 条不动；
- 保留头 20 行 + 尾 20 行，中间插 `[...已截断 N 字符...]`；
- 不改变消息条数/角色，不破坏 tool_call 配对；
- 仅在内容超过 `COMPRESS_MICRO_TOOL_CHARS`（默认 5000）且行数超过 40 时生效。

#### 4.4.3 `context/compressor.py`

`ContextCompressor(llm)`：单会话、内存态压缩器。

`compress(messages, tracker)` 流程：

1. `_find_head_end`：跳过**所有前导 system 消息** + 前 `protect_first_n` 条历史（首次压缩后该值衰减为 0）。只跳 `messages[0]` 会把记忆召回段当成历史。
2. `_find_tail_start`：从末尾按 `effective_window * COMPRESS_TARGET_RATIO` 的 token 预算贪婪累加，至少保留 `COMPRESS_TAIL_MIN_MSGS` 条。
3. `_align_to_turn_boundary`：若切点落在 `role=tool`，向后推到该组末尾，避免孤儿 tool 消息（会导致下一次 API 400）。
4. `_make_summary`：把中段渲染为文本调辅助模型摘要；已有摘要可能在 head 或 mid（首次压缩后 head 缩短），两处都要查并显式合并，否则旧摘要会被当普通历史重复摘要。
5. 摘要失败时：若**当前**估算体量已超有效窗口，`_hard_fallback` 丢弃中段插占位符；否则原样返回。
6. 成功后返回 `head + [summary_msg] + tail`，摘要消息带 `_compressed_summary` 标记。

---

### 4.5 `tools/` — 工具系统

#### 4.5.1 `tools/base.py`

`ToolResult(ok, content)`：`ok` 由工具**显式声明**，下游不解析文本判断成败。

`BaseTool` 的声明点：

| 成员 | 含义 |
|---|---|
| `name` / `description` / `param_class` | 名称、描述、pydantic 参数模型 |
| `is_async` | 是否有 `aexecute()`（异步工具） |
| `is_concurrency_safe` | 是否只读可并行；**默认 False = fail-closed** |
| `run(parameters)` / `execute(parameters)` | 同步入口 / 子类实现 |
| `arun(parameters)` / `aexecute(parameters)` | 异步入口 |
| `to_schema()` | 由 pydantic `model_json_schema()` 生成 OpenAI function schema |

#### 4.5.2 `tools/registry.py`

`ToolRegistry`：`register()`（重名抛 `ToolException`）、`get(name)`、`get_schemas()`。

#### 4.5.3 `tools/executor.py`（执行管线）

模块 docstring 定义了六段管线拆成三阶段：

| 阶段 | 内容 | 并发性 |
|---|---|---|
| `decide()` | 参数解析（失败 fail-closed）→ 守护栏 before → 三道权限闸门 → 解析工具对象 | 整批串行 |
| `_run_body()` | `tool.arun()` 或 `to_thread(tool.run)` → 输出截断 → 脱敏 | 可并行（受信号量限流） |
| `finalize()` | 守护栏 after（warn 追加提示）→ 审计落库 | 按声明序串行 |

`execute_batch()` 分区规则：

- 决策段对整批按声明序串行（守护栏 streak 依赖前序结果、审批按序弹出）；
- 连续 `is_concurrency_safe=True` 的调用划入同一 `asyncio.gather` 区，受 `TOOL_MAX_CONCURRENCY` 信号量限流；
- 非安全调用/被拦截调用自成一串行屏障；
- **模型声明顺序天然表达依赖**：`[read, edit, read]` 中第二个 read 被 edit 隔开，不会并行；
- 整批共用一份 `GuardrailTurnState`（否则每次 decide 新 state，streak 归零）。

`_Decision` 是决策段产物：`tool_call_id/name/args/t0/tool/blocked`。

#### 4.5.4 `tools/permission.py`

`check_permission(name, args, ask_fn)` 三道闸门：

1. **硬拒绝**（始终生效，`ask_fn=None` 也生效）：`_SHELL_TOOLS = {"bash", "verify"}` 共用 `builtin/_dangerous.py` 的黑名单。
2. **软规则** `_RULES`：
   - 文件类工具路径在工作区外（`_paths.resolve_path` 为基准）；`glob/grep/ls` 与 `file_read` 同级；
   - shell 命令含删除操作 / 向系统路径写入 / `chmod 777`；
   - `git commit`（写历史）、git 附加参数含 `--force/--amend/--hard/-f/-d/-D`、git 工作目录在工作区外；
   - 剪贴板读/写；
   - `verify` 的 `type=command`（能力等同 bash，兜底）。
3. **用户审批**：`await ask_fn(...)`；`ask_fn=None` 时跳过（无 GUI 的程序化调用/测试），但硬拒绝仍生效。

MCP 工具（名字以 `mcp__` 开头）默认必须审批，除非 `mcp.json` 的 `autoApprove` 显式放行。

`_cli_ask`：CLI 场景的默认审批函数，把 `input()` 放线程池，不阻塞事件循环。

#### 4.5.5 `tools/guardrails.py`

`GuardrailController` 无状态，计数全部放在 `GuardrailTurnState`：

- `IDEMPOTENT_TOOLS`：`file_read/glob/grep/ls/get_current_time/web_search/web_extract/load_skill`；
- `MUTATING_TOOLS`：`bash/file_write/file_edit/git/write_memory/task/clipboard/screenshot/verify/write_skill`；
- 两集合必须互斥（测试有 disjoint 断言）。

检测四类模式：

1. 精确失败循环（同工具同参数连续失败）→ warn N 次后 block；
2. 同工具连环失败（不同参数）→ warn M 次后 block；
3. 幂等工具无进展（相同结果重复）→ warn N 次后 block；
4. **连续完全相同调用**（同签名同结果）达 `GUARD_IDENTICAL_STREAK_BLOCK` → 无条件 block（两种模式都生效）。

所有调用路径一律 block（不再区分交互/无人值守）：block 只是回一条工具错误逼模型换策略、不中止本轮，代价远小于放任循环。`TOOL_GUARDRAIL_HARD_STOP=False` 可退回仅提示。失败判定只消费 `ToolResult.ok`，不解析文本。

关键方法：`before_call`（block 判定）、`after_call`（更新计数、返回 warn）、`_handle_failure`、`_handle_success`、`_make`。

#### 4.5.6 `tools/audit.py`

`ToolAuditLog`：SQLite + JSONL 双写，记录每次工具调用的时间、会话、工具、脱敏参数、决策（allow/warn/block/denied）、原因、是否失败、耗时。

- 连接 `isolation_level=None`、`check_same_thread=False`、WAL、`threading.Lock`；
- 启动：自检（坏库隔离重建）→ 版本链迁移（schema v1）→ WAL truncate → 按 `AUDIT_RETENTION_DAYS` 裁剪；
- `record()` 吞掉所有异常，审计失败不影响工具执行；
- `prune(days)` 同时裁 SQLite 与 JSONL（否则"文件里翻得到、库里查不到"）；
- `get_tool_audit_log()` 进程级懒加载单例。

#### 4.5.7 `tools/redaction.py`

保守脱敏：PEM 私钥、`sk-...`、AWS `AKIA...`、GitHub token、Slack token、Google API key、`Bearer ...`、键名含 password/secret/token/api_key 等的 `key=value`。

- `redact(text)`：只作用于"进上下文/进审计"的副本，工具实际执行仍用真实参数；
- `redact_args_for_audit(args)`：序列化 + 脱敏 + 截断到 `TOOL_AUDIT_ARGS_MAX_CHARS`。

#### 4.5.8 `tools/builtin/` 内置工具

| 文件 | 工具名 | 关键点 |
|---|---|---|
| `get_current_time_tool.py` | `get_current_time` | 可选 IANA 时区；只读可并行 |
| `ls_tool.py` | `ls` | 树形目录、跳过 `SKIP_DIRS`、深度与条数上限；只读可并行 |
| `glob_tool.py` | `glob` | 递归 glob、去掉前导 `/`、结果限制在 root 内、跳过目录；只读可并行 |
| `grep_tool.py` | `grep` | 正则搜索、文件过滤、上下文行、结果上限、跳过二进制；只读可并行 |
| `file_read_tool.py` | `file_read` | 行范围、行号显示、大小/行数上限；编码自动回退；只读可并行 |
| `file_write_tool.py` | `file_write` | 创建/覆写、父目录自动创建、大小上限 |
| `file_edit_tool.py` | `file_edit` | `old_string` 必须唯一；写回沿用读取时实际编码（不把 GBK 文件悄悄转 UTF-8） |
| `git_tool.py` | `git` | 仅允许 status/diff/add/commit/log/branch/show；`_build()` 生成 argv；非零退出码是正常结果 |
| `bash_tool.py` | `bash` | 原生 asyncio 子进程（取消点落在协程上）；超时夹到 `BASH_MAX_TIMEOUT`；危险命令再查一次（防止绕过 executor）；`_kill` 在 Windows 用 `taskkill /T`、POSIX 用 `killpg`，覆盖进程树 |
| `screenshot_tool.py` | `screenshot` | mss 截屏；`_unique_path` 防同秒覆盖；`_prune` 只清理本工具产物 |
| `clipboard_tool.py` | `clipboard` | pyperclip 读/写；读会把剪贴板内容交给模型，故需审批 |
| `write_memory_tool.py` | `write_memory` | 调 `MemoryStore.write()`，`merge=False`（显式更新=替换正文，旧正文进 events） |
| `verify_tool.py` | `verify` | `type=command` 或 `probe`，工作目录取 `bash_cwd` |
| `web_search_tool.py` | `web_search` | 后端由配置决定；未配置返回提示而非报错；结果标题/链接/摘要 |
| `web_extract_tool.py` | `web_extract` | 抓网页正文；只支持 http/https |
| `load_skill_tool.py` | `load_skill` | 只读、确定性返回，不走审批 |
| `write_skill_tool.py` | `write_skill` | 写技能文档，整篇替换 |
| `task_tool.py` | `task` | 见下 |
| `_paths.py` | — | `resolve_path()`（统一以 `bash_cwd` 为基准）、`is_inside()`；所有文件工具必须走它，否则权限判定与实际落点脱钩 |
| `_dangerous.py` | — | 危险命令正则黑名单，`find_dangerous()` / `is_dangerous()` |
| `_fmt.py` | — | `human_size()`，错误文案按实际配置值渲染 |

**`task_tool.py` 设计**：

- `is_async=True`；`aexecute` 里读 `current_budget()`，`child_scope` 内 `depth+1/spawned+1`；
- `allowed_tools` 过滤子工具（空结果回退全量，防止无工具空转）；
- 深度未到上限时给子 Agent 追加 `task` 工具（orchestrator），否则为 leaf；
- 子 Agent 使用**私有 EventBus**，父总线只收到 `subagent.start/done`（per-run 隔离，避免并行 task 串计数）；
- `asyncio.wait_for(sub_agent.run(...), SUBAGENT_WALL_TIMEOUT)` 防"某次工具卡死导致父 Agent 无限挂起"；
- 用量回传：`current_root_usage_recorder().merge(sub_rec)`，计入父会话成本；
- 返回文本带脚注（工具数/估算 tokens/耗时）。

#### 4.5.9 `tools/mcp/` 外部 MCP 接入

| 文件 | 说明 |
|---|---|
| `config.py` | `load_mcp_config()`：读 `~/.kittymind/mcp.json`，过滤 `disabled`、校验 transport（stdio/sse/streamable_http）与必填字段；单点错误只跳过 |
| `connection.py` | `MCPConnection`：`start()` 建常驻任务，内部 `async with transport → ClientSession → initialize → list_tools`，`asyncio.Event` 与外部握手；`stop()` 优雅退出；`call_tool()` 带超时；`_unwrap()` 处理 anyio ExceptionGroup（兼容 3.10） |
| `tool.py` | `MCPTool(BaseTool)`：`to_schema()` 直接透传 server 的 `input_schema`（不转 pydantic）；`arun()` 原始 dict 转发；`is_concurrency_safe` 取 `annotations.read_only_hint` |
| `loader.py` | `discover_mcp_tools()`：并发连接所有 server，失败只记日志；工具名前缀 `mcp__<server>__<tool>`，冲突跳过；`autoApprove` 写入信任表 |
| `trust.py` | 进程级免审批白名单：`is_mcp_tool()`、`mark_auto_approve()`、`is_auto_approved()`、`reset()` |

---

### 4.6 `memory/` — 长期记忆

四层结构：

```
Markdown 文件（store.py）      ← 唯一真相，人类可读、可 git、改一条即生效
  ↓
events.jsonl（ledger.py）      ← 变更真相源，append-only + fsync，随记忆目录备份
  ↓
memory.db（db.py + index.py）  ← 纯派生：向量 + 召回留痕，损坏直接删库重建
  ↓
recall.py / extract.py         ← 召回与提取整合
```

#### 4.6.1 `memory/schema.py`

frontmatter v2 模型：字段定义、默认值、序列化、解析。

| 函数 | 说明 |
|---|---|
| `new_id()` | `mem-<yyyymmdd-HHMMSS>-<rand4>`，时间序可排序 |
| `id_suffix()` / `is_valid_id()` | 文件名消歧 / id 校验 |
| `now_stamp()` / `now_iso()` | 本地可读时间戳 / 带时区 ISO |
| `slugify(name)` | 名字 → 文件名（只是属性，不是身份） |
| `normalize(meta)` | 补齐默认值、类型归一；未知字段原样保留（前向兼容） |
| `dumps(meta)` | YAML `safe_dump` 后立刻 `safe_load` 做 **round-trip 断言**，不一致拒绝写盘 |
| `loads(text)` / `parse(content)` | 读侧 YAML 解析；`parse` 拆 frontmatter 与正文 |
| `document(meta, body)` | 拼完整文件 |

默认字段：`schema/id/name/type/scope/status/pinned/strength/description/created_at/updated_at/last_confirmed_at/last_recalled_at/recall_count/local_only/source/related/supersedes/superseded_by/merged_into/content_hash`。类型限定 `user/feedback/project/reference`。

#### 4.6.2 `memory/store.py`

`MemoryStore(memory_dir, selfcheck)`：Markdown 读写与索引文件维护。

三条硬规矩：

1. **身份是 `id` 不是文件名**；
2. **同名写入永不静默覆盖**：默认替换正文但保留 `id/created_at`，旧正文写入 `events.jsonl`；`merge=True` 按行去重拼接；新条目文件名被占用时加 `-<id8>` 消歧；
3. **默认不删**：删除 = `status=forgotten` + 移入 `_trash/`，可 `restore_item()`；物理删除只有 `hard_delete()`。

| 方法 | 说明 |
|---|---|
| `write(name, mem_type, description, body, merge, source, actor)` | 新建或更新；原子写；重建索引；写事件 |
| `read(name)` | 按名称或 id 读，先快路径 `<slug>.md` 再全目录扫描 |
| `delete(name, merged_into, superseded_by, actor)` | 软删 + 墓碑 + 事件 |
| `hard_delete(name)` | 物理删除（含 `_trash`），只应由用户显式触发 |
| `restore_item(name)` | 从任意状态恢复到 active（含从 `_trash` 移回） |
| `trashed()` | 回收站列表 |
| `all_memories()` | 所有在册记忆（按文件名排序） |
| `catalog()` | 生成"序号. [类型] 名称: 描述"目录；优先读 `MEMORY.md` |
| `count()` | 在册数量 |
| `snapshot()` / `restore(snap)` | 整合失败回滚（同时清理回收站幽灵条目） |
| `selfcheck()` | 扫描解析失败的文件移入 `_quarantine/` 并告警 |
| `_target_path` / `_resolve_id` / `_move_to_trash` / `_write_atomic` / `_rebuild_index` / `_load_file` / `_quarantine` | 内部工具 |

写入一律 `atomic_write_text`（同目录临时文件 + `os.replace` + fsync），避免半截 Markdown 静默丢记忆。

#### 4.6.3 `memory/ledger.py`

- `events.jsonl`：变更真相源。`append_event()` 用 `O_APPEND + fsync`，失败只告警；`read_events()` 新的在前，坏行跳过不删。
- `MemoryLedger`：召回留痕（`memory_recall_log` 表）。
  - `log_recall(...)`：记录 session/turn/模式/query/候选集/注入/被门控拦截/间距/延迟；
  - `recent(limit, session_id)`、`stats()`、`prune(days)`；
  - 所有方法不抛异常，留痕失败不影响对话。
- `get_memory_ledger()`：按库路径缓存单例；建不起来返回 None；失败不缓存。

#### 4.6.4 `memory/db.py`

记忆派生库 `memory.db`（路径 = `<记忆目录父目录>/<记忆目录名>.db`，真实场景即 `~/.kittymind/memory.db`）。

- 与 `sessions.db` 分开：索引是纯派生数据，不进备份、不进隔离，损坏直接删库重建；
- 一个文件一条迁移链（`user_version` 只能有一个游标）：
  - v1 `memory_vec`（name 主键）→ v2 `memory_recall_log` → v3 `memory_vec` 主键换 `id`（删表重建）；
- `open_memory_db()`：打开 → 自检（坏则删库重建）→ 迁移（失败也删库重建）→ WAL truncate；
- `memory_db_path()`、`discard_db()`（连同 `-wal/-shm`）。

#### 4.6.5 `memory/index.py`

`MemoryVectorIndex(db_path, embedder)`：向量对账与检索。

| 方法 | 说明 |
|---|---|
| `sync(memories)` | 与 `all_memories()` 对齐：`model_id/dim` 漂移则整表清空重嵌；每条先 stat 快路径（mtime+size 未变跳过），变了算文本 hash，hash 同只 `_touch`；不在列表中的 id 删除；新/变更条目批量 embed + upsert |
| `scores(query, top_k)` | 全量矩阵余弦（numpy），返回 name → 相似度；`top_k<=0` 全量 |
| `near_duplicate_pairs(min_sim)` | `M @ M.T` 找近重复记忆对（整合预筛用） |
| `stats()` | 条数/维度/模型/库大小 |
| `close()` | 关连接（幂等） |

- `index_text(memory, body_chars)`：`[类型] 名称: 描述` + 正文前 N 字（实测带正文显著提升区分度）；
- `text_hash()`、`_file_stat()`；
- `get_memory_index(memory_dir)`：未配 embedding 返回 None；按 `(路径, model, dim)` 缓存；配置变化时关旧连接；
- `reset_memory_index()`；
- 检索用 numpy 暴力余弦，不引 ANN/sqlite-vec——10³ 量级下 ANN 无意义，打包成本却是实打实的。

#### 4.6.6 `memory/recall.py`

`MemoryRecall(memory_store, llm, index_getter)`：按 `MEMORY_RECALL_MODE` 选择路径。

| 模式 | 行为 |
|---|---|
| `auto`（默认） | 向量 + 关键词融合；向量不可用 → LLM 选序号 → 2-gram |
| `vector` | 只用融合；向量不可用 → 2-gram |
| `llm` | 强制 LLM 选序号 |
| `keyword` | 只用 2-gram（零外发隐私模式） |

关键方法：

- `select_relevant(input)`：执行召回并写留痕（`self._trace`）；
- `select_relevant_keyword(input)`：超时兜底，纯本地；
- `_fused_select`：`index.sync → scores → 向量分 + 0.3 × 归一化关键词分`；门控只看向量分；tie-break 用 `updated_at` 降序（不做时间衰减）；
- `_llm_then_keyword` / `_keyword_only` / `_llm_select` / `_keyword_select`：降级链末端；
- `_extract_keywords`：拉丁词整词、CJK 段切 2-gram；
- `build_recall_section(memories)`：格式化注入文本；
- `bind_session(session_id, turn_seq)`：可选钩子——不给 `select_relevant` 加参数，避免测试替身签名不匹配抛 TypeError 被当成"召回失败"吞掉。

门控默认全关（`MIN_SCORE=0`、`MIN_MARGIN=0`）；留痕先于门控。

#### 4.6.7 `memory/extract.py`

`extract_memories(messages, llm, memory_store)`：

1. `_format_conversation`：截断并渲染对话（user 500 / assistant 500 / tool 200 字）；
2. `_dedup_view`：向量检索与本轮对话相关的 top-N 既有记忆；无 embedding 退回 `catalog()[:4000]`；
3. `_llm_extract`：让模型返回候选 JSON 数组；
4. `_should_store`：`scope` 必须为 `persistent`、字段完整、类型合法、同名不存在；
5. 写入并 `_refresh_index`；
6. 数量达到 `MEMORY_CONSOLIDATE_THRESHOLD` 时 `_consolidate`。

`_consolidate` 的设计：

- `_consolidate_candidates`：小库或向量不可用时全量；否则用近重复对数预筛，只把涉及到的记忆交给模型；
- 模型只输出 `keep/merge/drop` **短指令**，正文由本地 `_merge_bodies` 按行拼接（模型不碰转义）；
- `_plan_ops` 翻译成"重写清单/移除清单"，非法指令单条忽略；
- **未被提及 = 保留**（漏写不丢数据）；
- `_to_cjk_quotes` 把半角引号换中文引号，消除转义诱因；
- 整批写盘前 `snapshot()`，异常 `restore()`；删除一律软删并写 `merged_into`；
- `_dump_raw`：整合失败把模型原始输出落盘便于排查。

---

### 4.7 `embeddings/` — 向量编码

- `base.py`：`BaseEmbedding` Protocol，只暴露 `model_id`、`dim`、`embed(texts)`。失败必须抛异常，不能返回空向量（静默垃圾相似度最难排查）。
- `openai_compat.py`：`OpenAICompatEmbedding`
  - 按 `EMBEDDING_BATCH` 切批；
  - `dimensions` 参数首次失败后退回不带该参数重试一次，并从返回值**学习实际维度**（`dim` 是索引对账的硬校验依据）；
  - 自做 L2 归一化（余弦退化为点积）；
  - 懒导入 openai SDK。
- `__init__.py`：`get_embedding()` 只从环境变量读 `EMBEDDING_API_KEY`；`EMBEDDING_MODEL_ID/BASE_URL` 可来自 settings；未配置/半配置/构造失败返回 None，同类告警只打一次；`reset_embedding()`。

---

### 4.8 `session/` — 会话持久化与检索

#### 4.8.1 `session/store.py`（1297 行）

`SqliteSessionStore`：单连接 + `threading.Lock` + WAL + `foreign_keys=ON`。

**表结构（schema v10）**：

- `sessions(id PK, title, workspace_id, created_at, updated_at, compressed_once, last_prompt_tokens, archived, turn_in_progress, turn_started_at)`；
- `messages(id PK AUTOINCREMENT, session_id FK CASCADE, seq REAL, role, content, tool_calls, tool_call_id, ts, active, compacted, is_summary, ok)`；
- `messages_fts(body)` FTS5，rowid 对齐 `messages.id`；
- `model_usage(id, session_id, model_id, prompt_tokens, completion_tokens, n_calls, ts, kind)`——**session_id 无外键**，删会话保留成本记录；
- `schema_migrations(version PK, name, applied_at)`。

**两个正交标志位**：

- `active=0`：模型上下文不可见；
- `compacted=1`：被摘要替代但原文保留；
- `is_summary=1`：摘要行，模型可见但前端不展示。

**三个读视图**：

| 视图 | 条件 | 用途 |
|---|---|---|
| `read()` | `active=1` | 构建 LLM 上下文（加载即已压缩态） |
| `read_full()` | `active=1 OR compacted=1` | 审计/回溯 |
| `read_display()` | `(active=1 AND is_summary=0) OR compacted=1` | 前端展示（摘要不可见） |

**方法**：

| 方法 | 说明 |
|---|---|
| `_init_db` | pragmas → 自检/隔离重建 → pragmas → schema 准备 → WAL truncate → 启动维护 |
| `_open_healthy` / `_rescue_from` | quick_check 失败则隔离坏库，尝试用 SQLite backup 抢救可读页，失败建空库 |
| `_prepare_schema` | 空库先建 DDL，再走版本链迁移；清理孤儿消息；统计 `turn_in_progress` 并告警 |
| `_migrations()` | v3 删旧 token 列、v5 `is_summary`、v6 FTS、v7 `model_usage`、v8 `archived`、v9 `ok`、v10 `turn_in_progress/turn_started_at`（允许跳号） |
| `_startup_maintenance` | 用量裁剪、到期备份、VACUUM 判定；重活丢后台线程（独立连接） |
| `write_header` | 真正的 UPSERT（`ON CONFLICT DO UPDATE`），**不能用 INSERT OR REPLACE**（会级联删光消息） |
| `append` | 插入消息 + 写 FTS + 自动取消归档（同一次加锁） |
| `read_header` / `read` / `read_full` / `read_display` | 见上表 |
| `read_display_page` | 按 `seq DESC LIMIT limit+1` 分页；页首落在 tool 行时 `_extend_to_block_head` 向前补齐；返回 `has_more/cursor` |
| `_records_from_rows` | tool 行内联发起行的 `tool_name/tool_args/ok`，前端不必跨消息配对 |
| `search` | FTS5 `MATCH` + `bm25` 排序，走完整视图（含 compacted） |
| `archive_and_compact` | 单事务：中段标 `active=0, compacted=1` → 插摘要行（不进 FTS）→ 追加新消息 → 提交；异常回滚 |
| `update_header` / `exists` / `delete` / `clear_workspace` / `list_ids` / `list_headers` / `set_archived` | 会话管理 |
| `get_state` / `save_state` | 压缩状态与崩溃标记（白名单字段） |
| `record_usage` / `aggregate_usage` / `session_usage` / `prune_usage` | 用量落库与聚合（model/day/session） |
| `compact()` / `stats()` / `wal_checkpoint()` | 手动维护入口 |
| `_ensure_fts` / `_backfill_fts` / `_index_message` | FTS 建表（仅首次回填）、单条索引 |
| `_ensure_column` / `_drop_column_if_exists` | 幂等列操作；`_ensure_column` 刻意不吞异常 |

**FTS 为什么自研切词**（`session/_search_text.py`）：

- `unicode61` 把中文整句当一个 token，搜不了；
- `trigram` 要求查询 ≥3 字符，「压缩」「阈值」这类 2 字词 0 命中；
- 方案：入库前把 CJK 段展开为重叠二元组（「上下文压缩」→「上下 下文 文压 压缩」），非 CJK 原样；查询走同一函数；索引存的是预处理文本，原文在 `messages.content`，命中后 JOIN 回去取，片段/高亮由 `SessionManager` 基于原文计算；
- 只索引 `role IN ('user','assistant')` 且非摘要、非空；删除用 `AFTER DELETE` 触发器借级联清理；写入侧必须 Python 显式维护（二元组要现算，触发器里做不到）。

#### 4.8.2 `session/manager.py`

`SessionManager`：store 的业务门面。

| 方法 | 说明 |
|---|---|
| `create_session` / `session_exists` / `list_sessions` | 会话 CRUD；列表只查 header |
| `get_session_header` | 只读 header，派生 `used_tokens/total_tokens` |
| `get_session(limit, before_seq)` | 无 limit 全量展示视图；有 limit 分页 |
| `delete_session` / `set_archived` / `rename_session` / `clear_workspace` | 会话操作；重命名拒绝空标题 |
| `search_messages` | 调 store 搜索，按会话分组，`_make_snippet` 计算命中片段与高亮区间 |
| `append_turn` | 追加本轮消息，返回分配的 seq 列表（供 agent 打 `_seq`） |
| `load_messages` / `load_history` / `load_full_history` | 带 seq / 不带 seq / 完整视图 |
| `find_dangling_tool_calls` | 只看最后一条 assistant 消息，找出缺 tool_result 的 tool_call（支持部分悬空） |
| `archive_and_compact` | 透传 store |
| `get_session_state` / `save_session_state` | 压缩状态 |
| `mark_turn_started` / `mark_turn_finished` | 崩溃检测标记 |
| `generate_title` | 取前 20 字 |
| `record_usage` / `aggregate_usage` / `session_usage` | 用量透传 |
| `close` | 关闭底层连接（WAL truncate） |

`_merge_spans` / `_make_snippet`：把多查询词的高亮区间合并、截取命中词前后 40 字、偏移相对返回片段计算。

---

### 4.9 `storage/` — SQLite 底座

#### 4.9.1 `storage/migrations.py`

版本链迁移执行器。设计重点不是"怎么升"，而是"失败后停在哪"：

- `Migration(version, name, apply)`：`apply` 必须幂等（DDL 用 `executescript` 会隐式 COMMIT）；
- `run_migrations(conn, migrations, allow_future=False)`：
  - 只跑 `version > user_version` 的步骤，允许跳号；
  - `schema_migrations` 表记录成功过的步骤，接管旧库时补一条 baseline；
  - 每步成功后在同一个 SAVEPOINT 内写记录 + `PRAGMA user_version=N`；
  - 任一步失败抛 `MigrationFailedError`，版本停在上一步，下次启动重试；
  - 库版本高于代码已知版本抛 `SchemaTooNewError`（旧代码拒绝写新库）；
  - 返回 `MigrationOutcome(from_version, to_version, applied, baselined)`。
- 辅助：`user_version()`、`applied_versions()`、`_savepoint()`、`_ensure_ledger()`、`_write_baseline()`、`_record()`。

#### 4.9.2 `storage/maintenance.py`

| 函数 | 说明 |
|---|---|
| `DbStats` / `read_stats()` | 页数/页大小/空闲页/文件/WAL 大小；`freelist_ratio` |
| `quick_check()` | `PRAGMA quick_check(1)`，启动路径可承受 |
| `integrity_check()` | 深度自检 |
| `checkpoint()` | `wal_checkpoint`，返回 `(busy, log_frames, checkpointed)` |
| `backup_to()` | 用 SQLite Online Backup API（能带上未 checkpoint 的 WAL） |
| `should_vacuum()` / `vacuum()` | 空闲页占比与库大小双阈值 |
| `quarantine_path()` / `quarantine_db()` | 坏库连同 `-wal/-shm` 改名隔离，不删除 |
| `backup_name()` / `list_backups()` / `latest_backup_age_hours()` / `prune_backups()` | 备份命名与滚动保留 |
| `copy_sidecars()` | 手工恢复用 |

#### 4.9.3 `storage/atomic.py`

`atomic_write_text(path, content)`：同目录临时文件（名带 pid）→ 写入 + fsync → `os.replace`；失败清理临时文件并抛出。`os.replace` 只在同文件系统内原子，所以临时文件必须同目录。

#### 4.9.4 `storage/__init__.py`

统一导出上述能力，是"`session/` 与 `tools/audit.py` 共用底座"的契约面。

---

### 4.10 `events/` — 事件总线

`EventBus`：

- `subscribe(event_type, handler)` / `unsubscribe` / `on()` 装饰器；
- `emit(event_type, data)`：并发执行匹配的 handler 与 `"*"` 通配 handler，`asyncio.gather(return_exceptions=True)` 吞掉单个 handler 异常。

它是**通知机制，不是消息队列**：无优先级、无重试、无持久化。需要可靠性的地方（审批、落库）各走 Future/SQLite 事务。

`events/types.py` 常量：`agent.start/thinking/chunk/tool_call/tool_result/done/error/context_usage`、`subagent.start/done`。

---

### 4.11 `usage/` — 用量与成本

- `recorder.py`：`UsageRecorder` 按模型聚合一个 turn 内的 `usage` 事件；
  - `record(usage, model_id)`、`merge(other)`（子 Agent 回传）、`rows()`、`is_empty`。
- `pricing.py`：
  - 内置默认价目（Claude/DeepSeek/Qwen/Ollama/GPT 近似牌价），单位 USD / 1M tokens；
  - `estimate_cost(prompt, completion, model_id)`：settings 的 `USAGE_PRICING` 精确匹配 > 内置精确 > 前缀匹配；查不到返回 None（不编造）；
  - `cost_from_by_model(by_model)`：day/session 分组按组内各模型分别计价再求和；全部查不到才返回 None。
- `__init__.py` 统一导出。

---

### 4.12 `skills/` — 技能系统

- 存储：`~/.kittymind/skills/<slug>/SKILL.md`，一个技能一个文件；
- `schema.py`：frontmatter 只有 `name` + `description`，同样做 round-trip 校验；`slugify` / `normalize` / `dumps` / `loads` / `parse` / `document`；
- `store.py`：`SkillStore`
  - `list_skills()`：只读 frontmatter，单文件损坏跳过；
  - `catalog()`：生成 `- **name**：description` 目录；
  - `read(name)`：完整技能；
  - `write(name, description, body)`：新建或**整篇替换**（技能是版本化文档，不合并）；
- 装配：`KittyAgent._inject_skill_catalog` 每轮把目录作为独立 system 消息注入（内容只随技能集合变化，天然字节稳定，不缓存）；模型按需调用 `load_skill` 拉全文。

---

### 4.13 `workspace/` — 工作区

`WorkspaceManager`：`~/.kittymind/workspaces.json` 的读写。

- `list_workspaces()`、`get_workspace(id)`、`create_workspace(name, path)`、`delete_workspace(id)`；
- 工作区决定会话的默认 `cwd`（`bash_cwd` 基准）；删工作区不删会话，只清 `workspace_id` 归属。

---

### 4.14 `kittymind/web/` — 联网能力

`web/search/`（多后端，可插拔）与 `web/extract.py`（单一实现）归在同一个包下——两者配套使用：`web_search` 工具拿标题/链接/摘要列表，`web_extract` 工具深入抓某一页的完整正文。

#### 4.14.1 `web/search/`

- `base.py`：`SearchResult(title, url, snippet)`；`BaseWebSearchBackend` Protocol——失败抛异常，不返回空列表冒充"查无结果"。
- `tavily.py` / `bing.py` / `searxng.py`：各自的 HTTP 请求与响应映射；请求闭包里调用 `call_with_retry`（`raise_for_status` 必须在重试闭包内，否则 5xx 走不到重试）。
- `__init__.py`：`get_web_search_backend()`——后端从 `WEB_SEARCH_BACKEND` 环境变量或 settings 读，密钥只从 `WEB_SEARCH_API_KEY`；非法后端/缺 key/缺 base_url 告警一次并返回 None；构造失败不缓存。

#### 4.14.2 `web/extract.py`

- `fetch_html(url, timeout, max_bytes)`：httpx 流式 GET，边读边累计字节，超限立即中断（不等整页下完）；校验 content-type 为 HTML 或 `text/*`（非网页内容直接拒绝）；瞬时错误走 `call_with_retry`；按 content-type 的 charset 解码。
- `_TextExtractor(HTMLParser)`：跳过 `script/style/noscript/template/svg`，块级标签插换行，`title` 单独提取。
- `extract_text(html)`：返回 `(title, text)`。
- `WebExtractError`：抓取/解析失败的用户可读错误。
- 单一实现，不套 Protocol/工厂；不是 readability，只做标签剥离与空白归一。

两者都依赖 `common/net_retry.py` 的瞬时错误重试（见 4.15）。

---

### 4.15 `kittymind/common/` 与 `prompts.py`

`common/` 是与具体业务域无关的横切基础设施——和 `config.py`/`prompts.py` 不同，那两个是包根下的全局一等公民模块，`common/` 下的模块可以被任意子包依赖，但本身不含业务逻辑。

- `common/encoding.py`：
  - `SYSTEM_ENCODING`：Windows 取 `GetOEMCP()`，POSIX 取 locale 偏好；
  - `decode_bytes(raw, encoding)`：显式非 utf-8 编码失败直接抛；默认 utf-8 失败才回退本机编码，再失败 `errors="replace"`；统一 `\r\n`/`\r` 为 `\n`；
  - `decode_subprocess_output(raw)`：先 UTF-8，再系统代码页；
  - `split_lines(text)`：只按 `\n` 切，保留行尾 `\n`，避免 `splitlines()` 把 VT/FF 当行尾导致行号错位。
- `common/logging_setup.py`：`setup_logging(level)` 幂等安装 stderr handler；级别取自 `cfg.LOG_LEVEL`，非法值告警并回退 INFO。
- `common/net_retry.py`（服务于 `web/` 各后端与 `web/extract.py`）：
  - `is_transient_http_error(e)`：httpx 超时/网络错误、429、5xx 为瞬时；其余 4xx 不重试；
  - `retry_delay(attempt)`：指数退避 + 抖动；
  - `call_with_retry(func, label)`：同步重试包装，耗尽后原样抛出。
- `prompts.py`（不属于 `common/`，仍在包根，和 `config.py` 一样是全局一等公民模块）：
  - `build_system_prompt(tools)`：从工具描述生成主 Agent system prompt（工具列表 + 行为规范）；
  - `build_subtask_prompt(tools)`：子 Agent 专用 prompt；
  - 压缩摘要 system + 模板、记忆提取/整合/召回 prompt、召回段与技能目录标题。

---

### 4.16 `server/` — WebSocket 服务与 RPC

#### 4.16.1 `server/app.py`

启动入口（见第 2 章）。`build_agent()` 是全部集成层的装配点；`main()` 负责端口重试与资源收尾。

#### 4.16.2 `server/ws_server.py`

- `_ensure_loopback(host)`：默认拒绝非环回绑定（服务无鉴权，绑定环回是唯一防线）；`cfg.WS_ALLOW_NON_LOOPBACK` 可显式放行并告警。
- `_handle(websocket, agent, bridge)`：每个连接建一个 `RpcHandler`；逐条解析 JSON 并 `dispatch`；断开时 `cancel_all` 并只注销本连接的审批通道。
- `start_server(...)`：`websockets.serve`，`print("[ready] ws://...")`（Electron 就绪探测契约），永久运行。

#### 4.16.3 `server/rpc_handler.py`

每个连接一个实例；`_handlers` 表把方法名映射到处理函数。

RPC 方法：

| 方法 | 参数 | 返回 |
|---|---|---|
| `turn/run` | `session_id`, `text`, `workspace_id?` | `{"status":"started"}`（后续走推送） |
| `turn/resume` | `session_id`, `workspace_id?` | 同上 |
| `turn/cancel` | `session_id` | `{"cancelled": bool}` |
| `session/create` | `title?`, `workspace_id?` | `{session_id, title}` |
| `session/list` | `include_archived?` | header 列表 |
| `session/get` | `session_id`, `limit?`, `before_seq?` | header + messages + `has_more/cursor` |
| `session/search` | `query`, `session_id?`, `limit?` | 按会话分组命中 |
| `session/delete` | `session_id` | `{"deleted": bool}` |
| `session/archive` | `session_id`, `archived?` | `{ok, archived}` |
| `session/rename` | `session_id`, `title` | `{ok, title}` |
| `agent/status` | — | `{name, model, running_sessions}` |
| `usage/report` | `group_by`, `since?`, `until?` | `{groups, total}` |
| `workspace/list` / `create` / `delete` | — | 工作区列表 / 新建 / 删除 |
| `tool/permission_response` | `request_id`, `approved` | `{ok, matched}` |
| `permission/pending` | `session_id` | `{pending: [...]}` |

`_start_turn()` 是 `turn/run` 与 `turn/resume` 的共用骨架：

1. 若同会话已有任务，先取消；
2. 订阅 9 类事件（chunk/thinking/tool_call/tool_result/done/error/context_usage/subagent.start/subagent.done），每个回调内按 `data["session_id"] == session_id` 过滤（同一连接可能同时跑多个会话）；
3. 立即 ack `{"status":"started"}`；
4. `create_task` 驱动 agent 生成器；任务内 `bridge.bind(conn_id)`，让审批沿 ContextVar 找到正确连接；
5. `finally` 摘除订阅；仅当本任务仍是该 session 的当前任务时才 `pop`（避免误删新任务导致"停止"失效）。

#### 4.16.4 `server/permission_bridge.py`

进程级单例，内部按连接分桶（`_conns: conn_id → _Connection{push_fn, pending}`）。

| 方法 | 说明 |
|---|---|
| `set_connection(push_fn)` | 注册连接，返回 conn_id |
| `clear_connection(conn_id)` | 注销并拒绝该连接全部挂起请求（防 await 永久悬挂）；`None` 清理全部 |
| `bind(conn_id)` / `unbind(token)` | 在 turn 任务的 ContextVar 上标记归属连接 |
| `_resolve()` | contextvar > 唯一连接 > None |
| `ask(tool, args, reason)` | 建 Future → 推 `tool.permission_request` → `wait_for(PERMISSION_ASK_TIMEOUT)`；定位不到连接/推送失败/超时/连接断开一律拒绝（fail-closed）；超时额外推 `tool.permission_expired` 撤回弹窗 |
| `pending_for(session_id, conn_id)` | 待审批快照，供切会话/重连重放弹窗 |
| `respond(request_id, approved, conn_id)` | 给挂起 Future set_result，返回是否命中 |

---

## 5. 一次对话的完整生命周期

以用户在主窗口发一条消息为例：

1. **渲染层**调用 `window.kitty.sendMessage(text, sessionId, workspaceId)` → IPC `ws:call` → Electron `PythonBridge.call("turn/run", ...)` → WS 发送 JSON-RPC。
2. **`RpcHandler._turn_run`** 校验参数 → `_start_turn()`：订阅事件、立刻 ack、`create_task` 驱动 `agent.run_conversation`。
3. **`KittyAgent.run_conversation`**：
   - `_build_turn_context`：解析工作目录（显式 > 会话 header > 默认）、加载历史并打 `_seq`、种入压缩状态；
   - `_run_turn`：设置 `bash_cwd`、`DelegationBudget`、根 session、用量 recorder。
4. **`async_stream_run`**：
   - 推 `agent.start`；
   - 增量提交用户消息（`append_turn` 返回真实 seq，原地标回 `_seq`），`mark_turn_started`；
   - 注入记忆召回段（独立 system，按会话冻结；超时降级关键词）与技能目录；
   - 进入 ReAct 循环：压缩检查 → 调 LLM 流式 → 文本增量推 `agent.chunk` → 有工具则按声明序推 `agent.tool_call`、执行、推 `agent.tool_result`、增量提交本批；
   - 工具执行内部：`ToolExecutor.decide`（参数解析、守护栏、权限，可能需要 `PermissionBridge.ask` 等待用户点击）→ 执行（同步工具进线程池、异步工具直接 await、MCP 走外部连接）→ `finalize`（守护栏 warn、审计双写）；
   - 无工具调用 → 最终文本 → 增量提交最后一条 → 落用量/压缩状态 → 推 `agent.done`；
   - 背景任务：记忆提取（辅助模型）。
5. **事件出口**：`EventBus` 同时被 `RpcHandler`（按 session 过滤后推送 WS）与子 Agent 私有总线订阅；WS 推送经 Electron 广播到聊天/桌宠/悬浮窗。
6. **持久化结果**：`sessions.db` 中每条消息带 `seq`；被压缩的中段标 `compacted=1` 并插入摘要行；`model_usage` 落一行按模型的用量；`tool_audit.db`/`.jsonl` 落每次工具调用；记忆目录/`events.jsonl`/`memory.db` 在后台更新。
7. **前端收尾**：`agent.done` 后把流式纯文本整体渲染为 Markdown；`agent.context_usage` 更新上下文占用环；`usage/report` 在顶栏展示成本。

异常路径：

- LLM 抛错 → `agent.error` 推送 + RPC 任务结束；
- 用户点"停止" → `turn/cancel` → `task.cancel()` → `CancelledError` 沿 `async for` 传播 → `_run_turn.finally` 清崩溃标记 → `RpcHandler` 推 `agent.done{cancelled:true}`；`bash` 子进程在 `CancelledError` 分支被 `_kill()` 杀掉；
- 进程被杀 → `turn_in_progress` 留在库里 → 下次 `session/list` 带出 → 前端显示「继续」横幅 → `turn/resume` 处理悬空 tool_call 后续跑。

---

## 6. 贯穿全项目的设计原则

1. **fail-closed 优先**
   - 工具参数解析失败 → 拒绝执行，不兜底 `{}`；
   - 未声明 `is_concurrency_safe` → 串行；
   - 审批超时 / 定位不到连接 → 拒绝；
   - 库版本高于代码 → 拒绝写入；
   - 未归类的 MCP 工具 → 必须审批；
   - 未归类的悬空工具调用 → 合成"状态未知"，不自动重放。

2. **真相源唯一，其余可重建**
   - 记忆：Markdown 是真相，`events.jsonl` 是变更真相，`memory.db`/FTS 是派生；
   - 会话：`sessions.db` 是真相，FTS 索引是派生；
   - 派生层损坏直接删重建，不做半截抢救；用户数据（会话库）损坏则隔离留档。

3. **降级链而非删除旧路径**
   - 召回：融合 → LLM 选序号 → 2-gram；未配 embedding 的用户行为不变；
   - 压缩：微压缩 → 轨迹摘要 → 硬裁剪占位；
   - 记忆提取去重：向量 top-N → 目录截断；整合预筛：近重复对 → 全量。
   - 所有降级都留日志，不静默。

4. **写入严格，读取宽容**
   - frontmatter 写入做 round-trip 断言；读取面对历史文件保留兼容；
   - 迁移失败停在上一版本，下次重试；
   - 配置解析错误显式告警，不静默忽略。

5. **重活不上启动 / 请求主路径**
   - VACUUM、大库备份、记忆索引都在后台线程或懒加载；
   - 记忆召回有超时，超时先注入关键词结果，向量任务继续补索引；
   - 压缩摘要调用放线程池，不卡事件循环；
   - 会话列表只查 header，不加载消息。

6. **状态跟着调用栈走**
   - `TurnContext`、`GuardrailTurnState`、`DelegationBudget`、`UsageRecorder` 都是一轮/一次调用的值对象；
   - 并发会话天然隔离，不需要锁或清理清单。

7. **提示词缓存纪律**
   - 主 system 字节级稳定；
   - 记忆召回作为独立 system 消息，按会话冻结；
   - 压缩是唯一合法的前缀破坏点，压缩后标记召回段 stale；
   - Anthropic 显式在 tools/system/最后一条消息打 3 个 `cache_control` 断点。

---

## 7. 运行时数据目录

默认根目录 `~/.kittymind/`：

| 路径 | 内容 | 可否删除 |
|---|---|---|
| `sessions.db` | 会话库（sessions/messages/messages_fts/model_usage/schema_migrations） | 否（用户数据） |
| `sessions.db.corrupt-<ts>` | 自检失败时隔离的坏库 | 手工处理 |
| `backups/` | 会话库在线备份（默认保留 5 份，24h 间隔） | 可 |
| `tool_audit.db` / `tool_audit.jsonl` | 工具调用审计（双写，默认保留 30 天） | 可 |
| `llm_trace.jsonl` | LLM 调用留档（默认只记失败，20MB 轮转） | 可 |
| `memory/` | 记忆 Markdown、`MEMORY.md`、`events.jsonl`、`_trash/`、`_quarantine/` | 否（真相源） |
| `memory.db` | 记忆派生库（向量 + 召回留痕），由记忆目录名派生 | 可（会重建） |
| `skills/<slug>/SKILL.md` | 技能文档 | 否 |
| `workspaces.json` | 工作区清单 | 可（丢失分组） |
| `settings.json` | 配置覆盖 | 可 |
| `.env` | `LLM_*`、`EMBEDDING_*`、`WEB_SEARCH_*` 等密钥 | 否 |
| `mcp.json` | 外部 MCP server 配置 | 可 |
| `screenshots/` | 截图输出（默认保留最新 200 张） | 可 |
| `server.pid` | Electron 用于清理残留 Python 进程 | 可 |

数据目录与备份目录均由库路径派生（`sessions.db` → 同级 `backups/`），测试用临时路径时天然隔离，不会写用户目录。

---

## 8. 前端与后端的交互契约

> 本章只讲交互，不展开渲染实现。

### 8.1 进程与通道

- Electron 主进程负责：启动 Python、等待 `[ready] ws://...`、建立 WS、把渲染层的 `ws:call` 转成 JSON-RPC、把服务端推送广播为 `ws:event:<name>`。
- 三个窗口共享同一条后端连接：聊天窗（完整交互）、桌宠窗（只订阅事件做动画/情绪）、悬浮层（快捷输入）。
- 渲染层通过 `preload.js` 暴露的 `window.kitty` 使用能力，不直接接触 WS。

### 8.2 渲染层可用的调用面（`window.kitty`）

| 分组 | 方法 | 对应 RPC |
|---|---|---|
| 对话 | `sendMessage(text, sessionId, workspaceId)` | `turn/run` |
| | `resumeTurn(sessionId, workspaceId)` | `turn/resume` |
| | `cancelTurn(sessionId)` | `turn/cancel` |
| 会话 | `createSession` / `listSessions` / `getSession` / `deleteSession` / `setSessionArchived` / `renameSession` / `searchSessions` | `session/*` |
| 工作区 | `listWorkspaces` / `createWorkspace` / `deleteWorkspace` / `selectWorkspace`（原生目录选择） | `workspace/*` / IPC |
| 审批 | `respondPermission(requestId, approved)` / `getPendingPermissions(sessionId)` | `tool/permission_response` / `permission/pending` |
| 状态 | `agentStatus()` / `getUsageReport({groupBy,since,until})` | `agent/status` / `usage/report` |
| 窗口 | `windowControl(action)` / `setNativeTheme` | IPC |
| 事件 | `on(event, cb)`（返回取消订阅函数）/ `once` | `ws:event:*` |

### 8.3 服务端推送事件

| 事件 | 载荷要点 | 前端用途 |
|---|---|---|
| `agent.start` | `session_id`, `input` | 标记本轮开始 |
| `agent.thinking` | `session_id` | 思考指示 |
| `agent.chunk` | `delta`, `session_id` | 流式文本（期间按纯文本渲染） |
| `agent.tool_call` | `name`, `args`, `session_id` | 工具卡片占位 |
| `agent.tool_result` | `name`, `result`, `ok`, `session_id` | 工具卡片结果；`ok` 显式判定成败 |
| `agent.done` | `text`, `session_id`，或 `cancelled:true` | 收尾、整体 Markdown 渲染 |
| `agent.error` | `error`, `session_id` | 错误提示 |
| `agent.context_usage` | `used_tokens`, `total_tokens`, `ratio` | 上下文占用环 |
| `subagent.start` / `subagent.done` | 深度、prompt 预览 / ok、工具数、tokens、耗时 | 委派进度 |
| `tool.permission_request` | `request_id`, `tool`, `args`, `reason`, `session_id` | 审批弹窗 |
| `tool.permission_expired` | `request_id`, `tool`, `session_id` | 超时撤回弹窗 |

事件是一次性推送。因此：

- **审批**：切回会话/重载窗口时调 `getPendingPermissions` 补拉重放；
- **历史**：切回会话时 `session/get` 重放数据库里的展示视图；
- **崩溃**：`session/list` 的 `turn_in_progress` 驱动「继续」横幅，调用 `turn/resume`。

### 8.4 典型交互时序（审批）

1. Agent 工具执行 → `ToolExecutor.decide` 命中软规则 → `await ask_fn(...)`；
2. `PermissionBridge.ask` 推 `tool.permission_request`（带 `session_id` 与 `request_id`）并等待 Future；
3. 前端弹窗，用户点允许/拒绝 → `respondPermission` → RPC `tool/permission_response`；
4. `PermissionBridge.respond` 给 Future set_result → 工具继续/被拒；
5. 超时：桥自动拒绝并推 `tool.permission_expired`，弹窗自动消失；若用户此时再点，返回 `matched:false`。

多个窗口/多个会话并行时，审批按 `conn_id` 分桶、按 `session_id` 归属，不会跨窗口误批。

### 8.5 桌宠与悬浮层

- 桌宠窗订阅同一批事件做情绪映射（thinking/working/done/error），并通过 IPC 处理拖拽、贴边、右键菜单、模型切换；不参与 RPC 调用。
- 悬浮层通过全局热键唤起，输入内容后走与聊天窗相同的 `turn/run`（通常绑定当前会话/新会话），发送后自动隐藏。

---

## 9. 扩展指南：新增工具 / 后端 / RPC / 迁移

### 9.1 新增一个内置工具

1. 在 `kittymind/tools/builtin/` 新建 `xxx_tool.py`：
   - 定义 `XxxParam(BaseModel)`；
   - 继承 `BaseTool`，声明 `name/description/param_class`；
   - 只读无副作用则 `is_concurrency_safe = True`；异步实现则 `is_async = True` 并实现 `aexecute`；
   - 返回 `ToolResult(ok, content)`，`ok` 显式给出；
   - 文件路径统一用 `_paths.resolve_path()`。
2. 在 `tools/builtin/__init__.py` 与 `tools/__init__.py` 导出（可选）。
3. 在 `server/app.py::build_agent()` 的 `base_tools` 里实例化；CLI 需要时同步加到 `chat_async.py`。
4. 判断是否需要权限规则：能执行任意命令/写入工作区外/覆盖用户数据的，加进 `tools/permission.py` 的 `_RULES` 或 `_SHELL_TOOLS`。
5. 判断守护栏分类：只读幂等加入 `IDEMPOTENT_TOOLS`，有副作用加入 `MUTATING_TOOLS`（两集合互斥）。
6. 补测试（参考 `test/test_tool_paths.py` / `test/test_permission.py` / `test/test_guardrails.py`）。

### 9.2 新增一个 LLM / embedding / 搜索后端

- LLM：在 `core/llm_adapters.py` 实现 `BaseLLMAdapter`（`_create_client`、`invoke`、`async_stream_with_tools`），并在 `create_adapter()` 里按模型名分派。
- Embedding：实现 `BaseEmbedding`（`model_id/dim/embed`），在 `embeddings/__init__.py::_build` 或工厂里接入。
- 搜索：实现 `BaseWebSearchBackend`（`search(query, top_k)`），在 `web/search/__init__.py::_build` 注册后端名。

### 9.3 新增一个 RPC 方法

1. 在 `RpcHandler._handlers` 注册 `"domain/action": self._domain_action`；
2. 实现处理函数：校验参数 → 调用 manager/agent → `_result(req_id, ...)` 或 `_error`；
3. 若需要流式/长任务：复用 `_start_turn` 模式（事件订阅 + ack + `create_task` + 任务登记），注意事件回调内按 `session_id` 过滤；
4. 在 `electron/preload.js` 暴露方法，在渲染层类型 `kitty.d.ts` 补声明。

### 9.4 新增一次数据库迁移

- 会话库：在 `SqliteSessionStore._migrations()` 追加 `Migration(version, name, apply)`，并同步 `_SCHEMA_VERSION`（测试 `test_session_version_chain_matches_constant` 会钉住两者相等）；`apply` 必须幂等，列操作用 `_ensure_column`（不吞异常）。
- 审计库：`tools/audit.py::_MIGRATIONS`。
- 记忆派生库：`memory/db.py::MIGRATIONS`（只追加，不改已发布步骤）。
- 迁移语义：成功才提升 `user_version`；失败停在上一步，下次启动重试。

### 9.5 新增一个技能

在 `~/.kittymind/skills/<slug>/SKILL.md` 写：

```markdown
---
name: my-skill
description: 一句话说明什么时候用
---

正文：流程步骤、规范、示例。
```

目录会在下一轮自动注入 system prompt；模型按需 `load_skill("my-skill")`。

---

## 10. 测试体系

`test/` 下 40+ 个 pytest 文件，`pyproject.toml` 配置 `asyncio_mode = "auto"`。测试风格是**特征测试**：用假 LLM / 临时目录钉住行为，不依赖真实模型或真实 home 目录。

按主题分组：

| 主题 | 文件 |
|---|---|
| Agent 主循环/委派 | `test_kitty_agent.py`、`test_react_loops.py`、`test_delegation.py`、`test_aux_llm.py` |
| 上下文压缩 | `test_context_compressor.py`（token 计量在压缩链路中被覆盖） |
| 工具执行/安全 | `test_executor_batch.py`、`test_permission.py`、`test_guardrails.py`、`test_dangerous_commands.py`、`test_tool_paths.py`、`test_tool_pool.py`、`test_tool_cancellation.py`、`test_audit_redaction.py` |
| 会话存储/检索 | `test_session.py`、`test_session_pagination.py`、`test_search.py`、`test_search_text.py`、`test_turn_incremental_commit.py`、`test_turn_in_progress_marker.py`、`test_dangling_tool_call_resume.py` |
| 存储底座 | `test_storage_maintenance.py`、`test_no_import_time_config.py` |
| 记忆 | `test_memory_store.py`、`test_memory_extract.py`、`test_memory_extract_scale.py`、`test_memory_index.py`、`test_memory_v2_p0.py`、`test_recall_fusion.py`、`test_recall_injection.py` |
| 服务层 | `test_rpc_handler.py`、`test_permission_bridge.py`、`test_server_wiring.py`、`test_event_bus.py` |
| LLM 层 | `test_llm_adapters.py`、`test_llm_json.py`、`test_llm_retry.py`、`test_llm_trace.py` |
| 联网/技能/其他 | `test_web_search.py`、`test_web_extract.py`、`test_skills.py`、`test_usage.py`、`test_verify.py`、`test_config_parse.py`、`test_encoding.py`、`test_bg_tasks.py`、`test_screenshot_housekeeping.py`、`test_review_misc.py` |

运行：`uv run pytest`（或 `python -m pytest`）。

---

## 11. 附录 A：逐文件索引

### 根目录

| 文件 | 作用 |
|---|---|
| `chat_async.py` | CLI 演示入口：加载 `.env`、选历史会话、构造精简工具集与 `KittyAgent`，逐字打印流式回复 |
| `pyproject.toml` | 依赖、ruff、pytest 配置 |
| `architecture.md` | 架构与模块详解（本文档） |
| `MILESTONES.md` | 里程碑与各 Phase 实现状态（历史路线图） |

### `kittymind/`

| 文件 | 作用 |
|---|---|
| `__init__.py` | 包根；PEP 562 懒导出 `KittyAgent`，避免导入子模块时拉起整棵依赖 |
| `config.py` | 全局配置单例 `cfg`、settings.json 覆盖、类型转换与告警 |
| `prompts.py` | 所有 prompt 常量与构建函数 |

### `kittymind/core/`

| 文件 | 作用 |
|---|---|
| `__init__.py` | 导出 LLM 门面、响应类型、异常 |
| `llm.py` | `BaseAgentLLM`、瞬时错误重试、辅助小模型工厂 |
| `llm_adapters.py` | OpenAI/Anthropic 适配器、格式转换、缓存断点 |
| `llm_json.py` | 从模型输出提取 JSON、工具参数 fail-closed 解析 |
| `llm_response.py` | `StreamEvent` / `LLMResponse` |
| `llm_trace.py` | LLM 调用留档（JSONL + 轮转） |
| `message.py` | OpenAI 兼容的消息模型 |
| `exceptions.py` | 异常体系 |

### `kittymind/agent/`

| 文件 | 作用 |
|---|---|
| `__init__.py` | 懒导出 `KittyAgent`，打断 tools↔agent 循环导入 |
| `base.py` | `Agent` 基类 |
| `kitty_agent.py` | `TurnContext` / `RunResult` / `KittyAgent`：ReAct 循环、压缩、召回、增量提交、崩溃恢复 |
| `delegation.py` | 委派预算 ContextVar、`child_scope`、根 session/用量回传 |
| `verify/runner.py` | `CommandVerifier` / `ProbeVerifier` |

### `kittymind/context/`

| 文件 | 作用 |
|---|---|
| `token_counter.py` | token 估算与 `TokenTracker` |
| `micro_compaction.py` | 超长工具输出就地截断 |
| `compressor.py` | 轨迹压缩（头/尾保护、摘要、硬裁剪） |

### `kittymind/tools/`

| 文件 | 作用 |
|---|---|
| `base.py` | `BaseTool` / `ToolResult` 契约 |
| `registry.py` | 工具注册表 |
| `executor.py` | 三阶段执行管线与分区并行 |
| `permission.py` | 三道权限闸门与软规则 |
| `guardrails.py` | 失败循环/无进展/重复调用守护栏 |
| `audit.py` | 工具审计 SQLite + JSONL 双写与保留期 |
| `redaction.py` | 敏感信息脱敏 |
| `builtin/` | 18 个内置工具 + `_paths/_dangerous/_fmt` 辅助 |
| `mcp/` | 外部 MCP server 配置、连接、工具适配、信任表 |

### `kittymind/memory/`

| 文件 | 作用 |
|---|---|
| `schema.py` | frontmatter v2 定义、序列化/解析、round-trip 校验 |
| `store.py` | Markdown 记忆读写、软删/回收站/隔离、索引文件 |
| `ledger.py` | `events.jsonl` 变更账本 + 召回留痕表 |
| `db.py` | 派生库 `memory.db` 路径、迁移链、损坏重建 |
| `index.py` | 向量索引对账、余弦检索、近重复对 |
| `recall.py` | 召回四模式与融合、降级链、留痕 |
| `extract.py` | 会话后提取、去重视图、整合短指令与回滚 |

### `kittymind/embeddings/`

| 文件 | 作用 |
|---|---|
| `base.py` | `BaseEmbedding` Protocol |
| `openai_compat.py` | OpenAI 兼容 embedding 客户端（切批、维度降级、归一化） |
| `__init__.py` | 工厂 `get_embedding()` / 缓存 / 告警 |

### `kittymind/session/`

| 文件 | 作用 |
|---|---|
| `store.py` | `SqliteSessionStore`：schema、迁移、读写视图、分页、FTS、归档、状态、用量 |
| `manager.py` | `SessionManager`：业务门面、搜索分组、增量提交、崩溃标记 |
| `_search_text.py` | CJK 二元组切词、FTS MATCH 表达式、高亮词提取 |

### `kittymind/storage/`

| 文件 | 作用 |
|---|---|
| `migrations.py` | 版本链迁移执行器与两种异常 |
| `maintenance.py` | 自检、备份、checkpoint、VACUUM、隔离 |
| `atomic.py` | 原子文本写 |
| `__init__.py` | 统一导出 |

### `kittymind/common/`

| 文件 | 作用 |
|---|---|
| `encoding.py` | 字节解码（UTF-8/系统编码回退）、子进程输出解码、按 `\n` 切行 |
| `logging_setup.py` | 根 logger 的 stderr handler（幂等） |
| `net_retry.py` | 网络工具瞬时错误识别与指数退避重试 |

### `kittymind/web/`

| 文件 | 作用 |
|---|---|
| `extract.py` | 网页下载 + HTML 正文提取 |
| `search/base.py` | 搜索结果与后端 Protocol |
| `search/tavily.py` / `bing.py` / `searxng.py` | 三个搜索后端 |
| `search/__init__.py` | 后端工厂与告警 |

### `kittymind/events/`、`usage/`、`skills/`、`workspace/`

| 文件 | 作用 |
|---|---|
| `events/bus.py` | `EventBus` |
| `events/types.py` | 事件名常量 |
| `usage/recorder.py` | `UsageRecorder` |
| `usage/pricing.py` | 价目表与成本估算 |
| `skills/schema.py` | 技能 frontmatter |
| `skills/store.py` | 技能列表/读取/写入 |
| `workspace/manager.py` | 工作区 JSON CRUD |

### `server/`

| 文件 | 作用 |
|---|---|
| `app.py` | 启动入口与 `build_agent()` 装配 |
| `ws_server.py` | WebSocket 服务、环回守卫、就绪横幅 |
| `rpc_handler.py` | JSON-RPC 路由、事件转发、任务登记 |
| `permission_bridge.py` | 多连接审批桥（Future + 分桶） |

---

## 12. 附录 B：类与方法速查

### 12.1 Agent 主链路

| 调用 | 位置 |
|---|---|
| 入口 | `KittyAgent.run_conversation` / `resume_conversation` |
| 运行态 | `TurnContext`（kitty_agent.py） |
| 循环 | `KittyAgent.async_stream_run` |
| 压缩 | `KittyAgent._maybe_compress_async` → `ContextCompressor.compress` |
| 工具执行 | `ToolExecutor.execute_batch` → `decide` / `_run_body` / `finalize` |
| 落库 | `KittyAgent._commit_new_messages` / `_commit_compaction` / `_commit_turn` → `SessionManager.append_turn` / `archive_and_compact` |
| 事件 | `EventBus.emit` → `server/rpc_handler.py` 的转发回调 |

### 12.2 安全链路

| 环节 | 位置 |
|---|---|
| 危险命令黑名单 | `tools/builtin/_dangerous.py::find_dangerous` |
| 权限闸门 | `tools/permission.py::check_permission` |
| 审批往返 | `server/permission_bridge.py::ask/respond` |
| 守护栏 | `tools/guardrails.py::GuardrailController.before_call/after_call` |
| 审计 | `tools/audit.py::ToolAuditLog.record` |
| 脱敏 | `tools/redaction.py::redact` |

### 12.3 持久化链路

| 数据 | 位置 |
|---|---|
| 会话库 | `session/store.py::SqliteSessionStore` |
| 迁移 | `storage/migrations.py::run_migrations` |
| 维护 | `storage/maintenance.py` |
| 记忆文件 | `memory/store.py::MemoryStore` |
| 记忆事件 | `memory/ledger.py::append_event` |
| 记忆派生库 | `memory/db.py::open_memory_db` |
| 向量索引 | `memory/index.py::MemoryVectorIndex.sync/scores` |
| 用量 | `session/store.py::record_usage/aggregate_usage` |

### 12.4 前后端契约

| 方向 | 位置 |
|---|---|
| 前端方法面 | `electron/preload.js` |
| RPC 方法表 | `server/rpc_handler.py::_handlers` |
| 推送事件表 | `kittymind/events/types.py` + `electron/main.js::PUSH_EVENTS` |
| 启动契约 | `server/ws_server.py` 的 `[ready]` 行 + `electron/main.js::waitForReady` |
