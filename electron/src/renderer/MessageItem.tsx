import { useState, useEffect, useRef } from 'react'
import type { Message } from './types'
import Markdown, { copyText } from './Markdown'

interface Props { message: Message }

/**
 * 消息的入场动画开关：`.msg` 默认带一条 0.22s 的淡入上浮（新消息进来时很自然），
 * 但历史（打开会话时的一整页、以及「加载更早」前插的一页）是「本来就在那里」的内容，
 * 一次渲染几十条一起播就成了加载动画——这些消息在 mapHistory 里标了 noAnim。
 */
const animCls = (m?: Message) => (m?.noAnim ? ' no-anim' : '')

function IcoSpinner() {
  return (
    <svg className="spin" width="12" height="12" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <path d="M7 1.5A5.5 5.5 0 1 1 1.5 7" />
    </svg>
  )
}
function IcoCheck() {
  return (
    <svg width="11" height="11" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <polyline points="2,7.5 5.5,11 12,3.5" />
    </svg>
  )
}
function IcoCopy() {
  return (
    <svg width="12" height="12" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round">
      <rect x="4.5" y="4.5" width="8" height="8" rx="1.5" />
      <path d="M9.5 4.5v-2A1.5 1.5 0 0 0 8 1H3A1.5 1.5 0 0 0 1.5 2.5v5A1.5 1.5 0 0 0 3 9h1.5" />
    </svg>
  )
}
function IcoChevron({ open }: { open: boolean }) {
  return (
    <svg
      className={`tool-chevron${open ? ' tool-chevron-open' : ''}`}
      width="10" height="10" viewBox="0 0 12 12" fill="none"
      stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"
    >
      <polyline points="4,2 8,6 4,10" />
    </svg>
  )
}

/** 启发式判断工具结果是否为失败：仅在后端没给出明确 ok 时兜底用 */
function looksLikeError(result: string): boolean {
  return /\b(error|Error|ERROR|Traceback|Exception|失败|错误)\b/.test(result)
}

/**
 * 工具是否失败：后端 ToolResult.ok 显式随行/随事件下发，优先用它判定——
 * 否则一个"成功"但输出里恰好含 "error"/"失败" 字样的工具（如 grep 命中了
 * 代码里的 error 日志、bash 跑出退出码 0 但 stdout 里有 "0 errors"）会被
 * 误判成失败。toolOk 为 undefined 只会出现在迁移前的旧历史数据上，这时才
 * 退回关键词猜测。
 */
function isToolError(message: Message): boolean {
  if (message.toolOk !== undefined) return !message.toolOk
  return looksLikeError(message.toolResult ?? '')
}

/** 展开态入参压成单行，供折叠时的摘要显示 */
function oneLineArgs(args?: string): string {
  return (args ?? '').replace(/\s+/g, ' ').trim()
}

/**
 * 单张工具卡：头部（图标 + 工具名 + 状态）始终可见，点击头部折叠/展开
 * 入参与结果。默认收起——展开 ToolGroup 先给出调用清单（名字 + 入参摘要，
 * 见下方 tool-args-inline），要看某一项的完整入参与结果再点开这一项，
 * 避免一次展开就被整批工具的长输出淹没。
 */
export function ToolCard({ message }: { message: Message }) {
  const [open, setOpen] = useState(false)
  const done = message.toolResult !== undefined
  const isErr = done && isToolError(message)
  const preview = oneLineArgs(message.toolArgs)

  return (
    <div className="tool-card">
      <button
        type="button"
        className="tool-header tool-header-btn"
        onClick={() => setOpen(o => !o)}
        aria-expanded={open}
        title={open ? '收起本次调用' : '展开本次调用'}
      >
        <span className="tool-icon">{done ? <IcoCheck /> : <IcoSpinner />}</span>
        <span className="tool-name">{message.toolName ?? 'tool'}</span>
        {!open && preview && <span className="tool-args-inline">{preview}</span>}
        <span className={`tool-status ${done ? (isErr ? 'tool-err' : 'tool-ok') : 'tool-running'}`}>
          {done ? (isErr ? '✕ 失败' : '✓ 完成') : '运行中'}
        </span>
        <IcoChevron open={open} />
      </button>
      {open && (
        <>
          {message.toolArgs && <div className="tool-args">{message.toolArgs}</div>}
          {done && message.toolResult && (
            <div className={`tool-result ${isErr ? 'tool-result-err' : 'tool-result-ok'}`}>
              {message.toolResult}
            </div>
          )}
        </>
      )}
    </div>
  )
}

/**
 * 一轮内的工具调用组：把同一批（相邻的 tool 消息）合并成一行摘要，
 * 默认只占一行（落在最终文本上方），点击展开为逐张工具卡。
 *
 * 展开状态：第一批工具还在跑时自动展开（能实时看到调了什么），跑完自动收起
 * 一次——此后无论用户点过还是任其自动收起，这个决定都定住不再变：模型在
 * 同一轮里不说话、连续追加好几批工具调用很常见（相邻 tool 消息会合并进同
 * 一个 items，组件不重新 mount），若每批都重新跟着 running 展开/收起，
 * 已经收起的会随着新一批又跳开再收起、已经展开的会随着某一批结束被强行
 * 收起——看起来就是一闪一闪。所以 running 只在「从未收起过」之前驱动 open，
 * 第一次收起（或用户任意一次点击）之后就只认用户点击，不再跟 running 走。
 */
export function ToolGroup({ items, forceOpen = false }: { items: Message[]; forceOpen?: boolean }) {
  const running = items.some(m => m.toolResult === undefined)
  const [open, setOpen] = useState(running)
  const settledRef = useRef(false)

  useEffect(() => {
    if (settledRef.current) return
    if (running) {
      setOpen(true)
    } else {
      setOpen(false)
      settledRef.current = true
    }
  }, [running])

  const effectiveOpen = forceOpen || open
  const names = [...new Set(items.map(m => m.toolName ?? 'tool'))]
  const errCount = items.filter(m => m.toolResult !== undefined && isToolError(m)).length
  const doneCount = items.filter(m => m.toolResult !== undefined).length

  return (
    <div className={`msg msg-tool${animCls(items[0])}`}>
      <div className={`tool-group${effectiveOpen ? ' tool-group-open' : ''}`}>
        <button
          type="button"
          className="tool-group-header"
          onClick={() => {
            settledRef.current = true
            setOpen(!effectiveOpen)
          }}
          aria-expanded={effectiveOpen}
          title={effectiveOpen ? '收起工具调用' : '展开工具调用'}
        >
          <span className="tool-icon">{running ? <IcoSpinner /> : <IcoCheck />}</span>
          <span className="tool-group-title">
            已调用 {items.length} 个工具
            <span className="tool-group-names">{names.join('、')}</span>
          </span>
          <span className={`tool-status ${running ? 'tool-running' : (errCount ? 'tool-err' : 'tool-ok')}`}>
            {running
              ? `${doneCount}/${items.length} 运行中`
              : (errCount ? `✕ ${errCount} 个失败` : '✓ 全部完成')}
          </span>
          <IcoChevron open={effectiveOpen} />
        </button>
        {effectiveOpen && (
          <div className="tool-group-body">
            {items.map(m => <ToolCard key={m.id} message={m} />)}
          </div>
        )}
      </div>
    </div>
  )
}

export default function MessageItem({ message }: Props) {
  const [copied, setCopied] = useState(false)

  async function handleCopy() {
    if (await copyText(message.content)) {
      setCopied(true)
      setTimeout(() => setCopied(false), 1600)
    }
  }

  if (message.role === 'user') {
    return (
      <div className={`msg msg-user${animCls(message)}`}>
        <div className="msg-bubble">{message.content}</div>
      </div>
    )
  }

  if (message.role === 'tool') {
    // 单张工具卡（ToolGroup 之外的兜底路径）：默认展开，点击头部折叠
    return (
      <div className={`msg msg-tool${animCls(message)}`}>
        <ToolCard message={message} />
      </div>
    )
  }

  // assistant
  return (
    <div className={`msg msg-assistant${message.isError ? ' msg-error' : ''}${animCls(message)}`}>
      <div className="msg-avatar">🐱</div>
      <div className="msg-body">
        {message.isError
          ? <div className="error-card">{message.content}</div>
          : (
            <div className="msg-content">
              {/* 流式阶段文本结构尚未定型（代码块可能还没闭合），逐 delta 全量跑一遍
                  Markdown/高亮解析会让 DOM 结构频繁大改，是打字机效果"抖"的主因——
                  流式期间只展示纯文本（保留换行），收到 agent.done 后再整体渲染一次 Markdown。 */}
              {message.isStreaming
                ? <div className="md-streaming">{message.content}</div>
                : <Markdown>{message.content}</Markdown>}
              {message.isStreaming && <span className="cursor" />}
            </div>
          )}
        {!message.isStreaming && !message.isError && (
          <div className="msg-actions">
            <button type="button" className="msg-action-btn" onClick={handleCopy}>
              {copied ? <IcoCheck /> : <IcoCopy />}
              {copied ? '已复制' : '复制'}
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
