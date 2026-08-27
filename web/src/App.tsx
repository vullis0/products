import { useEffect, useState } from 'react'
import { Chat } from './pages/Chat'
import { api } from './lib/api'
import { NotifyProvider } from './components/Notify'
import { ConfirmProvider } from './components/Confirm'

// Minimal routing via hash: #/ (landing) or #/p/<projectId>[/<open-stage>]
function useHashRoute(): [{ pid: string | null; stage?: string }, (pid: string | null, stage?: string) => void] {
  const parse = () => {
    const m = location.hash.match(/^#\/p\/([^/]+)(?:\/([a-z_]+))?$/)
    return { pid: m ? m[1] : null, stage: m ? m[2] : undefined }
  }
  const [route, setRoute] = useState(parse())
  useEffect(() => {
    const on = () => setRoute(parse())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])
  const go = (p: string | null, stage?: string) => {
    location.hash = p ? `/p/${p}${stage ? '/' + stage : ''}` : '/'
  }
  return [route, go]
}

export default function App() {
  const [route, go] = useHashRoute()
  useEffect(() => {
    // apply persisted theme app-wide (landing + chat)
    try { document.documentElement.dataset.theme = localStorage.getItem('theme') || 'light' } catch {}
  }, [])
  return (
    <NotifyProvider>
      <ConfirmProvider>
        {route.pid ? (
          <Chat key={route.pid} projectId={route.pid} initialOpen={route.stage} onNavigate={(p, open) => go(p, open)} />
        ) : (
          <Bootstrap go={go} />
        )}
      </ConfirmProvider>
    </NotifyProvider>
  )
}

// Demo2：不再有独立 Landing 页。根路径直接进对话页——有项目就打开最近的，没有就建一个空的。
function Bootstrap({ go }: { go: (pid: string, stage?: string) => void }) {
  useEffect(() => {
    let alive = true
    const fresh = () => api.createProject({ project_name: '新项目', idea: '', context: '' })
      .then(r => { if (alive) go(r.project_id, 'agent') }).catch(() => {})
    api.listProjects().then(d => {
      if (!alive) return
      const act = (d.projects || []).filter((p: any) => !p.archived)
        .sort((a: any, b: any) => (b.updated_at || '').localeCompare(a.updated_at || ''))
      if (act.length) go(act[0].id, 'agent')
      else fresh()
    }).catch(fresh)
    return () => { alive = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return <div className="landing"><p className="muted">加载中…</p></div>
}
