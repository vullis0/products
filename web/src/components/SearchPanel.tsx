import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { useToast } from './Toast'

interface Step { key: string; label: string; state: 'pending' | 'active' | 'done' }

// CNIPA search with honest step-by-step progress (no fake %). Reads the SSE
// stream and shows warming_waf -> term i/n -> done, plus an elapsed timer.
export function SearchPanel({
  pid, terms, onTermsChange, onDone, provider, cnOnly
}: {
  pid: string
  terms: string[]
  onTermsChange: (t: string[]) => void
  onDone: () => void
  provider: 'cnipa' | 'anysearch'
  cnOnly: boolean
}) {
  const [running, setRunning] = useState(false)
  const [steps, setSteps] = useState<Step[]>([])
  const [elapsed, setElapsed] = useState(0)
  const [input, setInput] = useState(terms.join(', '))
  const timer = useRef<number>()
  const toast = useToast()

  useEffect(() => { setInput(terms.join(', ')) }, [terms])

  function pushStep(key: string, label: string) {
    setSteps(prev => {
      const marked = prev.map(s => s.state === 'active' ? { ...s, state: 'done' as const } : s)
      return [...marked, { key, label, state: 'active' }]
    })
  }

  async function run() {
    const list = input.split(/[,，]/).map(s => s.trim()).filter(Boolean)
    if (!list.length) { toast('先填检索词'); return }
    onTermsChange(list)
    setRunning(true); setSteps([]); setElapsed(0)
    const t0 = Date.now()
    timer.current = window.setInterval(() => setElapsed(Math.floor((Date.now() - t0) / 1000)), 500)

    try {
      const res = await fetch(api.searchStreamUrl(pid, list, provider, provider === 'anysearch' && cnOnly))
      if (!res.body) throw new Error('无响应流')
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        const parts = buf.split('\n\n')
        buf = parts.pop() || ''
        for (const part of parts) {
          const line = part.replace(/^data: /, '').trim()
          if (!line) continue
          const ev = JSON.parse(line)
          handleEvent(ev)
        }
      }
    } catch (e: any) {
      toast('检索失败：' + e.message)
    } finally {
      window.clearInterval(timer.current)
      setRunning(false)
    }
  }

  function handleEvent(ev: any) {
    switch (ev.step) {
      case 'warming_waf': pushStep('waf', '正在通过站点验证（首次较慢）…'); break
      case 'waf_ready': pushStep('ready', '验证通过，开始检索'); break
      case 'term':
        pushStep('t' + ev.index, `检索「${ev.term}」（${ev.index}/${ev.total}）→ ${ev.hits} 条`)
        break
      case 'curate':
        pushStep('curate', ev.detail || '智能筛选最相关 8 篇…')
        break
      case 'done':
        setSteps(prev => prev.map(s => ({ ...s, state: 'done' })))
        pushStep('done', `完成，共 ${ev.total_hits} 条对比文献`)
        onDone()
        break
      case 'result': onDone(); break
      case 'error':
        pushStep('err', '检索不可用：' + ev.detail)
        break
    }
  }

  return (
    <div>
      <div className="field">
        <label>检索词（逗号分隔，可增删）</label>
        <textarea value={input} onChange={e => setInput(e.target.value)} />
        <div className="actions row">
          <button className="sm" onClick={run} disabled={running}>
            {running ? '检索中…' : `用 ${provider === 'anysearch' ? 'AnySearch' : 'CNIPA'} 检索`}
          </button>
          {running && <span className="timer">已用 {elapsed}s</span>}
        </div>
        <details className="search-help">
          <summary>ⓘ 检索说明</summary>
          <p className="muted" style={{ fontSize: 12, margin: '6px 0 0' }}>
            {provider === 'anysearch'
              ? (cnOnly
                  ? '只要中国专利：请用中文检索词（如「电池热管理」），中文词会命中 CN 专利；英文词多为境外专利，会被过滤掉。'
                  : 'AnySearch：纯 API、无需浏览器，覆盖 100+ 国家专利，稳定快速。')
              : 'CNIPA：国家知识产权局官方站，需 Playwright+Chromium，偶尔受站点验证影响较慢。'}
          </p>
        </details>
      </div>

      {steps.length > 0 && (
        <div className="progress">
          <div className="row"><strong>检索进度</strong><div className="spacer" /><span className="timer">{elapsed}s</span></div>
          <div className="steps">
            {steps.map((s, i) => (
              <div key={i} className={`step ${s.state}`}>
                <span className="ic" />{s.label}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

// The search-source selector, hoisted to the very top of the search stage
// (right under the overlay title, above the columns) so picking the source
// is the first thing on the page.
export function SearchSourceBar({ provider, cnOnly, onProvider, onCnOnly, children }: {
  provider: 'cnipa' | 'anysearch'
  cnOnly: boolean
  onProvider: (p: 'cnipa' | 'anysearch') => void
  onCnOnly: (b: boolean) => void
  children?: any            // 右侧对齐的操作（如「生成检索词」按钮）
}) {
  return (
    <div className="search-source-bar">
      <span className="ssb-label">检索来源</span>
      <div className="ssb-row">
        <div className="view-toggle">
          <button className={provider === 'anysearch' ? 'on' : ''} onClick={() => onProvider('anysearch')}>
            AnySearch API
          </button>
          <button className={provider === 'cnipa' ? 'on' : ''} onClick={() => onProvider('cnipa')}>
            CNIPA
          </button>
        </div>
        {provider === 'anysearch' && (
          <label className="ssb-cn row">
            <input type="checkbox" checked={cnOnly} onChange={e => onCnOnly(e.target.checked)} />
            只要中国专利（CN）
          </label>
        )}
        <span className="spacer" />
        {children}
      </div>
    </div>
  )
}
