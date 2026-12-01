# KittyMind 里程碑与实现状态

> 状态依据**当前代码**（2026-12）核对，路线图为 Phase 1-34 的原始规划。
> 图例：✅ 已实现 ｜ 🟡 部分实现 ｜ ⬜ 未实现。
> 各模块的架构、类与方法说明见 [architecture](architecture.md)。

## 里程碑总览

| 里程碑 | 主题 | Phase | 状态 |
|--------|------|-------|:----:|
| MVP | 跑通「输入 → 流式 → 工具 → 桌宠 → 持久化」闭环 | 1-9 | ✅（桌宠基础 🟡） |
| M-A | Agent 核心智能（压缩 / 委派 / 守护 / 验证） | 10-13 | ✅ |
| M-B | 健壮持久化 + 长期记忆 | 14-20 | ✅ |
| M-C | 工具与扩展生态 | 21-25 | 🟡 |
| M-D | 可观测与产品化交付 | 26-29 | 🟡 |
| M-E | 定时与后台自动化 | 30-31 | ⬜ |
| M-F | 网关预留与桌宠深化 | 32-33 | ⬜（桌宠基础已有） |
| M-G | 长任务稳定性与断点恢复 | 34 | ✅ |

## 各 Phase 内容与状态

| Phase | 内容 | 状态 |
|-------|------|:----:|
| 1 | Agent 核心：单一流式 ReAct 循环，文字增量与 tool_calls 出自同一 stream；同批工具按只读/变更分区并行执行，结果按声明序回灌。 | ✅ |
| 2 | 事件总线：asyncio Pub/Sub、通配符订阅，是全链路唯一事件出口（WS 推送、子 Agent 生命周期、工具计数）。 | ✅ |
| 3 | 会话持久化：原 JSONL 方案已升级为 SQLite（详见 Phase 14）。 | ✅ |
| 4 | WebSocket JSON-RPC 服务：`turn/run`、`turn/cancel`、session 系列方法与审批桥，事件按 session 过滤转发。 | ✅ |
| 5 | 桌面工具集与权限：14 个内置工具，执行器六段式管线，三道权限闸门（硬拒绝 → 软规则 → 审批桥），全程审计。 | ✅ |
| 6 | Electron 主进程：拉起并探测 Python 子进程、三窗口管理、全局热键、系统托盘、崩溃处理。 | ✅ |
| 7 | React 聊天界面：流式 Markdown、按声明序出现的工具卡片、会话侧栏、上下文占用环、审批队列。 | ✅ |
| 8 | 桌宠窗口：透明置顶浮窗 + 分层精灵动画 + 基础事件→情绪映射。 | 🟡（深化见 33） |
| 9 | 端到端联调：应用日常可用，三窗口与后端链路打通。 | ✅（分发打包见 29） |
| 10 | 上下文压缩：双轨 token 计量 → 微压缩 → 轨迹摘要 → 75% 阈值触发，压缩标记与反抖动冷却随会话持久化。 | ✅ |
| 11 | 子 Agent 编排：委派预算（深度/总数）、leaf/orchestrator 角色、`allowed_tools` 能力面、同批多任务真并发。 | ✅ |
| 12 | 工具守护栏：per-turn 记录调用/结果指纹，相同失败 streak 逐级升级 warn→block，含无进展检测与限额。 | ✅ |
| 13 | 自我验证：`verify` 工具 + 命令验证器（lint/test 取证），后台验证 runner 骨架。 | 🟡（未做写后自动触发） |
| 14 | SQLite 会话存储：WAL、压缩单事务原子落库、模型/完整双视图、`session_state` 跨轮保存。 | 🟡（重启后前端 ctx-ring 回推未做） |
| 15 | FTS5 全文搜索：CJK 二元组切词，索引覆盖压缩历史，按会话分组返回高亮片段。 | ✅ |
| 16 | 用量与成本追踪：按模型累计 usage 真值并随轮落库，内置价目表，`usage/report` 支持按模型/日/会话聚合。 | ✅ |
| 17 | 长期记忆：Markdown 为唯一真相源，`memory.db` 派生向量索引，四路召回（向量+关键词融合/LLM/关键词），会话后自动提取整合。 | ✅ |
| 18 | SQLite 存储底座：版本链迁移（成功才升 `user_version`）、损坏库改名隔离、在线备份、空闲 VACUUM 不上启动路径。 | ✅ |
| 19 | 数据保留期：`model_usage` 90 天、`tool_audit` 30 天，可配置为永久保留。 | ✅ |
| 20 | 会话归档：归档会话仍可继续对话、仍可被搜索命中，追加消息自动取消归档。 | ✅ |
| 21 | 核心工具补齐与分组：`web_search`（Tavily/Bing/SearXNG）与 `web_extract` 已实现；`process_manage`、`todo_list` 与 TOOLSETS 分组未做。 | 🟡 |
| 22 | 浏览器自动化：Playwright 浏览器工具组 + 持久 context 跨调用复用。 | ⬜ |
| 23 | MCP 客户端：读 `~/.kittymind/mcp.json`，支持 stdio/sse/streamable_http，工具以 `mcp__server__tool` 合并下发并走 trust 白名单；前端管理 UI 未做。 | 🟡 |
| 24 | MCP 服务端模式：把会话/工具经 MCP 暴露给外部宿主。 | ⬜ |
| 25 | Skills：文件系统技能库（`~/.kittymind/skills/<slug>/SKILL.md`）+ `load_skill`/`write_skill` 工具；使用计数、过期策展、Agent 自创建与管理 UI 未做。 | 🟡 |
| 26 | Observer Hooks + 结构化日志：已有 EventBus、工具审计与统一日志基建；钩子总线、turn/tool 关联 ID 贯穿未做。 | ⬜ |
| 27 | 健康检查与遥测：模型连通性/延迟探针、`agent/health` RPC、可选 OTLP 导出。 | ⬜ |
| 28 | 提示词缓存优化：记忆召回以独立 system 消息注入不动主前缀，压缩是唯一合法前缀破坏点，Anthropic 适配器打 `cache_control` 断点。 | ✅ |
| 29 | 打包分发：PyInstaller spec 与 electron-builder NSIS 配置已具备；首启 onboarding 与自动更新未做，正式分发未验证。 | 🟡 |
| 30 | Cron 定时任务：`jobs.json` + ticker 调度器、自然语言创建/暂停/删除、无人值守态按非交互处理。 | ⬜ |
| 31 | 后台任务委派：task 不阻塞等待，完成事件通知 + 前端后台任务列表。 | ⬜ |
| 32 | 网关抽象层（预留）：SessionSource 描述符 + `BasePlatformAdapter` 抽象，不实现具体平台。 | ⬜ |
| 33 | 桌宠情绪系统深化：完整情绪状态机、动画序列补全、对话气泡与拖拽/吸附/右键等交互。 | 🟡 |
| 34 | 长任务稳定性与断点恢复：轮内增量提交、`turn_in_progress` 崩溃标记、悬空 tool_call 幂等恢复 + `turn/resume`、工具取消物理传导、LLM 瞬时错误重试。 | ✅ |

## 后续优先级建议

- **Phase 14 收尾**：重启后回推 ctx-ring，直接提升日常可用性，底座已就绪。
- **M-C 剩余部分先做工具分组**：工具数继续扩张前先有 TOOLSETS 能力面控制，再做浏览器自动化。
- **Phase 30/31 复用 Phase 34 原语**：定时与后台任务本质是无人值守的 turn，直接复用 `turn_in_progress` 与幂等恢复机制，不另造一套。
