import { useState } from 'react'
import { api } from '../api.js'
import { bytes, relative } from '../format.js'
import { Empty, ErrorBox, Icon, Loading, useLoad, useToast } from '../ui.jsx'

export default function Sessions() {
  const toast = useToast()
  // The API skips routers it cannot reach, so load them too and say when the list may be incomplete.
  const { data: res, error, loading, reload } = useLoad(
    () => Promise.all([api('/sessions'), api('/routers')]).then(([sessions, routers]) => ({ sessions, routers })),
    [], { interval: 15000 })
  const data = res?.sessions
  const offline = (res?.routers || []).filter(r => r.is_active && r.hotspot_enabled && r.status !== 'online')
  const [kicking, setKicking] = useState(null)

  async function kick(s) {
    if (!confirm(`Disconnect ${s.user || s.mac}? They can log in again with the same voucher.`)) return
    setKicking(s.id)
    try {
      await api(`/sessions/${s.router_id}/${encodeURIComponent(s.id)}/kick`, { method: 'POST' })
      toast('Disconnected'); reload(true)
    } catch (e) { toast(e.message, 'err') } finally { setKicking(null) }
  }

  if (loading && !res) return <Loading />
  if (error && !res) return <ErrorBox error={error} onRetry={reload} />

  return (
    <div className="stack">
      <div className="row between">
        <p className="muted small">{data.length} online · refreshes every 15s</p>
        <button className="icon-btn" onClick={() => reload()} aria-label="Refresh"><Icon name="refresh" /></button>
      </div>
      {error && <ErrorBox error={error} />}
      {offline.length > 0 && (
        <div className="card warn-box">
          Can't reach {offline.map(r => r.name).join(', ')}. Users on {offline.length > 1 ? 'those routers' : 'that router'} are not listed.
        </div>
      )}
      {data.length === 0 ? <Empty icon="wifi" text={offline.length ? 'No sessions on reachable routers.' : 'Nobody is connected right now.'} /> : (
        <ul className="list">
          {data.map(s => (
            <li key={`${s.router_id}-${s.id}`} className="list-item static">
              <span className="li-main">
                <span className="code">{s.user || '—'}</span>
                <span className="muted small">{s.plan || s.login_by} · {s.ip} · {s.uptime}</span>
                <span className="muted small">
                  ↓ {bytes(s.bytes_out)} ↑ {bytes(s.bytes_in)}
                  {s.expires_at ? ` · ends ${relative(s.expires_at)}` : ''} · {s.router}
                </span>
              </span>
              <button className="btn btn-ghost btn-sm" disabled={kicking === s.id} onClick={() => kick(s)}>
                {kicking === s.id ? '…' : 'Kick'}</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
