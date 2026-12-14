'use strict'
// Chat window contextBridge — exposes kitty API to renderer
const { contextBridge, ipcRenderer } = require('electron')

contextBridge.exposeInMainWorld('kitty', {
  // Generic RPC
  call: (method, params = {}) =>
    ipcRenderer.invoke('ws:call', { method, params }),

  // Conversation
  sendMessage: (text, sessionId, workspaceId) =>
    ipcRenderer.invoke('ws:call', {
      method: 'turn/run',
      params: { text, session_id: sessionId, ...(workspaceId ? { workspace_id: workspaceId } : {}) },
    }),
  cancelTurn: (sessionId) =>
    ipcRenderer.invoke('ws:call', { method: 'turn/cancel', params: { session_id: sessionId } }),
  // 续跑一个带"上次异常中断"标记的会话：不追加新用户消息（Phase 34 ③）
  resumeTurn: (sessionId, workspaceId) =>
    ipcRenderer.invoke('ws:call', {
      method: 'turn/resume',
      params: { session_id: sessionId, ...(workspaceId ? { workspace_id: workspaceId } : {}) },
    }),

  // Session management
  createSession: (title, workspaceId) =>
    ipcRenderer.invoke('ws:call', {
      method: 'session/create',
      params: { title, ...(workspaceId ? { workspace_id: workspaceId } : {}) },
    }),
  // opts.includeArchived → 连已归档会话一起返回（默认 false：归档的语义就是"收起"）
  listSessions: (opts = {}) =>
    ipcRenderer.invoke('ws:call', {
      method: 'session/list',
      params: { ...(opts.includeArchived ? { include_archived: true } : {}) },
    }),
  // opts.limit     → 只取最新 limit 条（省略 = 全量）
  // opts.beforeSeq → 游标：取 seq 比它更早的一页（配合 limit 向前翻页）
  getSession: (sessionId, opts = {}) =>
    ipcRenderer.invoke('ws:call', {
      method: 'session/get',
      params: {
        session_id: sessionId,
        ...(opts.limit ? { limit: opts.limit } : {}),
        ...(typeof opts.beforeSeq === 'number' ? { before_seq: opts.beforeSeq } : {}),
      },
    }),
  deleteSession: (sessionId) =>
    ipcRenderer.invoke('ws:call', { method: 'session/delete', params: { session_id: sessionId } }),
  // 归档 / 取消归档：只影响侧栏可见性，数据一行不删（删会话走 deleteSession）
  setSessionArchived: (sessionId, archived = true) =>
    ipcRenderer.invoke('ws:call', {
      method: 'session/archive',
      params: { session_id: sessionId, archived },
    }),
  renameSession: (sessionId, title) =>
    ipcRenderer.invoke('ws:call', {
      method: 'session/rename',
      params: { session_id: sessionId, title },
    }),
  // 全文搜索历史消息（结果按会话分组）
  // opts.sessionId → 只搜这个会话（省略 = 搜全部会话）
  // opts.limit     → 命中条数上限（省略 = 服务端默认上限）
  searchSessions: (query, opts = {}) =>
    ipcRenderer.invoke('ws:call', {
      method: 'session/search',
      params: {
        query,
        ...(opts.sessionId ? { session_id: opts.sessionId } : {}),
        ...(opts.limit ? { limit: opts.limit } : {}),
      },
    }),

  // Workspace management
  listWorkspaces: () =>
    ipcRenderer.invoke('ws:call', { method: 'workspace/list', params: {} }),
  createWorkspace: (name, path) =>
    ipcRenderer.invoke('ws:call', { method: 'workspace/create', params: { name, path } }),
  // 删除工作区（其下会话保留，移回「对话」分组）
  deleteWorkspace: (workspaceId) =>
    ipcRenderer.invoke('ws:call', { method: 'workspace/delete', params: { workspace_id: workspaceId } }),
  selectWorkspace: () =>
    ipcRenderer.invoke('workspace:select'),

  // Agent state
  agentStatus: () =>
    ipcRenderer.invoke('ws:call', { method: 'agent/status', params: {} }),

  // Tool permission confirmation
  respondPermission: (requestId, approved) =>
    ipcRenderer.invoke('ws:call', {
      method: 'tool/permission_response',
      params: { request_id: requestId, approved },
    }),
  // 切回会话 / 重载窗口时补拉仍在等待确认的审批（审批事件是一次性推送，错过就没了）
  getPendingPermissions: (sessionId) =>
    ipcRenderer.invoke('ws:call', {
      method: 'permission/pending',
      params: { session_id: sessionId },
    }),

  // 用量成本报告（Phase 16）：groupBy ∈ model/day/session，since/until 为 epoch 秒
  getUsageReport: (opts = {}) =>
    ipcRenderer.invoke('ws:call', {
      method: 'usage/report',
      params: {
        group_by: opts.groupBy || 'model',
        ...(typeof opts.since === 'number' ? { since: opts.since } : {}),
        ...(typeof opts.until === 'number' ? { until: opts.until } : {}),
      },
    }),

  // 设置面板：后端白名单配置项（密钥类不在其中，永远读不到）
  getSettings: () =>
    ipcRenderer.invoke('ws:call', { method: 'config/list', params: {} }),
  // 批量写入；后端整批校验，任一项非法则不落盘。value 传 null = 恢复默认值
  setSettings: (values) =>
    ipcRenderer.invoke('ws:call', { method: 'config/set', params: { values } }),

  // Window / edit controls (custom TopBar)
  windowControl: (action) => ipcRenderer.invoke('window:control', action),

  // Sync native titleBarOverlay colors when renderer theme changes
  setNativeTheme: (opts) => ipcRenderer.invoke('window:set-overlay', opts),

  // Event subscriptions — on() returns an unsubscribe function
  on: (event, cb) => {
    const wrapper = (_e, data) => cb(data)
    ipcRenderer.on(`ws:event:${event}`, wrapper)
    return () => ipcRenderer.removeListener(`ws:event:${event}`, wrapper)
  },
  once: (event, cb) => ipcRenderer.once(`ws:event:${event}`, (_e, data) => cb(data)),
})
