import { useState } from 'react'
import { api } from '../api.js'
import { atLeast, relative } from '../format.js'
import { Empty, ErrorBox, Icon, Loading, useLoad, useToast } from '../ui.jsx'

export default function Security({ auth }) {
  const toast = useToast()
  const [hideInfo, setHideInfo] = useState(true)
  const { data, error, loading, reload } = useLoad(
    () => api(`/security/events?status=open&limit=100${hideInfo ? '&hide_info=true' : ''}`), [hideInfo], { interval: 30000 })
  const [busy, setBusy] = useState(false)

  async function resolve(id) {
    setBusy(true)
    try { await api(`/security/events/${id}/resolve`, { method: 'POST' }); toast('Marked resolved'); reload(true) }
    catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }
  async function resolveAll() {
    if (!confirm('Mark every open alert as resolved?')) return
    setBusy(true)
    try { await api('/security/events/resolve-all', { method: 'POST' }); toast('All alerts resolved'); reload(true) }
    catch (e) { toast(e.message, 'err') } finally { setBusy(false) }
  }

  if (loading && !data) return <Loading />
  if (error && !data) return <ErrorBox error={error} onRetry={reload} />

  return (
    <div className="stack">
      <div className="row between">
        <label className="toggle">
          <input type="checkbox" checked={hideInfo} onChange={e => setHideInfo(e.target.checked)} />
          <span>Hide info</span>
        </label>
        <div className="row gap">
          {atLeast(auth.role, 'admin') && data.length > 0 &&
            <button className="btn btn-ghost btn-sm" disabled={busy} onClick={resolveAll}>Resolve all</button>}
          <button className="icon-btn" onClick={() => reload()} aria-label="Refresh"><Icon name="refresh" /></button>
        </div>
      </div>
      {data.length === 0 ? <Empty icon="shield" text="No open alerts. All quiet." /> : (
        <ul className="list">
          {data.map(e => (
            <li key={e.id} className={`list-item static alert alert-${e.severity}`}>
              <span className="li-main">
                <span className="row gap"><strong>{e.label}</strong>{e.count > 1 && <span className="pill">×{e.count}</span>}</span>
                <span className="small">{e.message}</span>
                <span className="muted small">
                  {[e.site, e.router, e.ip, e.mac, e.user].filter(Boolean).join(' · ')} · {relative(e.last_seen)}
                </span>
              </span>
              <button className="icon-btn" disabled={busy} onClick={() => resolve(e.id)} aria-label="Resolve"><Icon name="check" /></button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
