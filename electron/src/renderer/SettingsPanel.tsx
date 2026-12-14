import { useEffect, useMemo, useState } from 'react'
import { setOverlayDimmed } from './theme'

/**
 * 设置面板。
 *
 * 所有字段与取值都来自后端 `config/list`（kittymind/settings_schema.py 的白名单），
 * 前端不维护第二份配置清单——加一个配置项只需要在后端 FIELDS 里加一行。
 *
 * 编辑策略：改的是本地草稿，点「保存」才一次提交；后端整批校验，任何一项
 * 非法就整批拒绝，所以不会出现「改了三项、生效两项」。保存成功后重新拉一次
 * 列表，用后端返回的生效值覆盖草稿（reload 之后的值才是真的）。
 */

type Draft = Record<string, string>

/** 布尔值在草稿里也用字符串存，和其他类型统一走 <input>/<select> */
const asDraft = (v: unknown): string => (v === null || v === undefined ? '' : String(v))

function parseField(kind: SettingsField['kind'], raw: string): unknown {
  if (kind === 'bool') return raw === 'true'
  if (raw.trim() === '') return null      // 清空输入框 = 恢复默认
  if (kind === 'int' || kind === 'float') return Number(raw)
  return raw
}

function sameValue(a: unknown, b: unknown): boolean {
  if (typeof a === 'number' && typeof b === 'number') return a === b
  return String(a) === String(b)
}

export default function SettingsPanel({ onClose }: { onClose: () => void }) {
  const [fields, setFields] = useState<SettingsField[] | null>(null)
  const [groups, setGroups] = useState<string[]>([])
  const [file,   setFile]   = useState('')
  const [draft,  setDraft]  = useState<Draft>({})
  const [loadErr,  setLoadErr]  = useState<string | null>(null)
  const [saveErr,  setSaveErr]  = useState<string | null>(null)
  const [saving,   setSaving]   = useState(false)
  const [notice,   setNotice]   = useState<string | null>(null)
  const [query,    setQuery]    = useState('')

  // 遮罩盖不住右上角原生窗口按钮，打开时把 overlay 调暗（与用量面板一致）
  useEffect(() => {
    setOverlayDimmed(true)
    return () => setOverlayDimmed(false)
  }, [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  function adopt(payload: { fields: SettingsField[]; groups: string[]; settings_file: string }) {
    setFields(payload.fields)
    setGroups(payload.groups)
    setFile(payload.settings_file)
    const next: Draft = {}
    for (const f of payload.fields) next[f.key] = asDraft(f.value)
    setDraft(next)
  }

  async function load() {
    setLoadErr(null)
    try {
      const payload = await window.kitty?.getSettings()
      if (!payload) { setLoadErr('后端未连接'); return }
      if ('error' in payload) { setLoadErr(String((payload as { error: string }).error)); return }
      adopt(payload)
    } catch (e) {
      setLoadErr(e instanceof Error ? e.message : String(e))
    }
  }

  useEffect(() => { void load() }, [])

  const changedKeys = useMemo(() => {
    if (!fields) return []
    return fields
      .filter(f => !sameValue(draft[f.key], asDraft(f.value)))
      .map(f => f.key)
  }, [fields, draft])

  async function save() {
    if (!fields || changedKeys.length === 0) return
    setSaving(true)
    setSaveErr(null)
    setNotice(null)
    const values: Record<string, unknown> = {}
    for (const key of changedKeys) {
      const f = fields.find(x => x.key === key)!
      const raw = draft[key]
      // 恢复默认：当草稿等于代码默认值、且当前是覆盖态时，直接删掉覆盖项，
      // 而不是把默认值写进文件——后者会让「恢复默认」在默认值改变后失效。
      if (f.overridden && raw !== '' && sameValue(raw, asDraft(f.default))) {
        values[key] = null
      } else {
        values[key] = parseField(f.kind, raw)
      }
    }
    try {
      const res = await window.kitty?.setSettings(values)
      if (!res || (typeof res === 'object' && 'error' in res && res.error)) {
        setSaveErr(String((res as { error?: string })?.error ?? '保存失败'))
        return
      }
      const restart = 'restart_required' in res ? res.restart_required : []
      await load()
      setNotice(restart.length
        ? `已保存。以下设置需重启应用后生效：${restart.join('、')}`
        : '已保存')
    } catch (e) {
      setSaveErr(e instanceof Error ? e.message : String(e))
    } finally {
      setSaving(false)
    }
  }

  function resetField(f: SettingsField) {
    setDraft(d => ({ ...d, [f.key]: asDraft(f.default) }))
    setNotice(null)
  }

  const visible = useMemo(() => {
    if (!fields) return []
    const q = query.trim().toLowerCase()
    if (!q) return fields
    return fields.filter(f =>
      f.label.toLowerCase().includes(q) || f.key.toLowerCase().includes(q) || f.hint.toLowerCase().includes(q)
    )
  }, [fields, query])

  return (
    <div className="usage-overlay" onClick={onClose}>
      <div className="settings-panel" onClick={e => e.stopPropagation()}>
        <div className="usage-head">
          <span className="usage-title">设置</span>
          <button className="usage-close" onClick={onClose}>×</button>
        </div>

        <div className="settings-toolbar">
          <input
            className="sidebar-search-input settings-search"
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder="搜索设置项…"
          />
          {file && <span className="settings-file" title={file}>{file}</span>}
        </div>

        <div className="settings-body">
          {loadErr ? (
            <div className="usage-empty">加载失败：{loadErr}</div>
          ) : !fields ? (
            <div className="usage-empty">加载中…</div>
          ) : visible.length === 0 ? (
            <div className="usage-empty">没有匹配的设置项</div>
          ) : (
            groups.map(group => {
              const items = visible.filter(f => f.group === group)
              if (items.length === 0) return null
              return (
                <section key={group} className="settings-group">
                  <div className="settings-group-title">{group}</div>
                  {items.map(f => (
                    <div key={f.key} className="settings-row">
                      <div className="settings-row-label">
                        <div className="settings-label">
                          {f.label}
                          {f.restart_required && (
                            <span className="settings-restart-badge" title="该项在启动时读取，改动后需重启应用">
                              需重启
                            </span>
                          )}
                          {f.overridden && (
                            <span className="settings-overridden" title="已覆盖默认值，点右侧 ↺ 可恢复">已修改</span>
                          )}
                          {f.env_override && (
                            <span className="settings-env-badge" title={`环境变量 ${f.key} 优先级高于 settings.json，这里改了不会生效`}>
                              环境变量覆盖
                            </span>
                          )}
                        </div>
                        {f.hint && <div className="settings-hint">{f.hint}</div>}
                        <div className="settings-key">{f.key}</div>
                      </div>

                      <div className="settings-row-control">
                        {f.kind === 'bool' ? (
                          <select
                            className="settings-input"
                            value={draft[f.key] ?? ''}
                            onChange={e => setDraft(d => ({ ...d, [f.key]: e.target.value }))}
                          >
                            <option value="true">开启</option>
                            <option value="false">关闭</option>
                          </select>
                        ) : f.kind === 'enum' ? (
                          <select
                            className="settings-input"
                            value={draft[f.key] ?? ''}
                            onChange={e => setDraft(d => ({ ...d, [f.key]: e.target.value }))}
                          >
                            {f.choices.map(c => <option key={c} value={c}>{c}</option>)}
                          </select>
                        ) : (
                          <input
                            className="settings-input"
                            type={f.kind === 'str' ? 'text' : 'number'}
                            step={f.kind === 'float' ? 'any' : undefined}
                            min={f.minimum ?? undefined}
                            max={f.maximum ?? undefined}
                            value={draft[f.key] ?? ''}
                            onChange={e => setDraft(d => ({ ...d, [f.key]: e.target.value }))}
                          />
                        )}
                        <button
                          className="settings-reset"
                          title={`恢复默认（${asDraft(f.default) || '空'}）`}
                          onClick={() => resetField(f)}
                        >↺</button>
                      </div>
                    </div>
                  ))}
                </section>
              )
            })
          )}
        </div>

        <div className="settings-footer">
          <div className="settings-msg">
            {saveErr && <span className="settings-err">{saveErr}</span>}
            {!saveErr && notice && <span className="settings-ok">{notice}</span>}
            {!saveErr && !notice && changedKeys.length > 0 && (
              <span className="settings-pending">{changedKeys.length} 项未保存</span>
            )}
          </div>
          <div className="settings-actions">
            <button className="btn-confirm-cancel" onClick={onClose}>关闭</button>
            <button
              className="btn-confirm-save"
              disabled={saving || changedKeys.length === 0}
              onClick={save}
            >
              {saving ? '保存中…' : '保存'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
