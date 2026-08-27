import { createContext, useCallback, useContext, useEffect, useState } from 'react'

// 应用内确认弹窗（替代原生 conftim()，风格统一、可主题化）。
// 用法：const confirm = useConfirm(); if (!(await confirm({ title, message, danger }))) return
export interface ConfirmOpts {
  title?: string
  message: string
  confirmText?: string
  cancelText?: string
  danger?: boolean          // 破坏性操作 → 确认按钮红色
}

type Resolver = (ok: boolean) => void
const ConfirmCtx = createContext<(o: ConfirmOpts) => Promise<boolean>>(async () => false)
export const useConfirm = () => useContext(ConfirmCtx)

export function ConfirmProvider({ children }: { children: any }) {
  const [state, setState] = useState<{ opts: ConfirmOpts; resolve: Resolver } | null>(null)

  const confirm = useCallback((opts: ConfirmOpts) => {
    return new Promise<boolean>(resolve => setState({ opts, resolve }))
  }, [])

  const close = useCallback((ok: boolean) => {
    setState(s => { s?.resolve(ok); return null })
  }, [])

  // ESC 取消、Enter 确认
  useEffect(() => {
    if (!state) return
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') { e.preventDefault(); close(false) }
      else if (e.key === 'Enter') { e.preventDefault(); close(true) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [state, close])

  const o = state?.opts
  return (
    <ConfirmCtx.Provider value={confirm}>
      {children}
      {state && o && (
        <div className="confirm-mask" onClick={() => close(false)}>
          <div className="confirm-box" onClick={e => e.stopPropagation()} role="dialog" aria-modal="true">
            {o.title && <div className="confirm-title">{o.title}</div>}
            <div className="confirm-msg">{o.message}</div>
            <div className="confirm-actions">
              <button className="confirm-btn ghost" onClick={() => close(false)}>{o.cancelText || '取消'}</button>
              <button className={`confirm-btn ${o.danger ? 'danger' : 'primary'}`} autoFocus onClick={() => close(true)}>
                {o.confirmText || '确定'}
              </button>
            </div>
          </div>
        </div>
      )}
    </ConfirmCtx.Provider>
  )
}
