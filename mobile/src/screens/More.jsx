import { useState } from 'react'
import { api } from '../api.js'
import { atLeast, relative } from '../format.js'
import { Icon, Sheet, useLoad, useToast } from '../ui.jsx'

export default function More({ auth, logout, goto }) {
  const [pw, setPw] = useState(false)
  const routers = useLoad(() => (atLeast(auth.role, 'operator') ? api('/routers') : Promise.resolve([])), [])

  return (
    <div className="stack">
      <section className="card menu">
        <button onClick={() => goto('reports')}><Icon name="chart" /> Reports <span className="muted small" style={{ marginLeft: 'auto' }}>sales, bandwidth & network</span></button>
      </section>
      {atLeast(auth.role, 'operator') && (
        <section className="card">
          <h3>Routers</h3>
          {routers.loading ? <p className="muted">Loading…</p> : routers.error ? <p className="text-err">{routers.error}</p> :
            routers.data.length === 0 ? <p className="muted">No routers yet.</p> : (
              <ul className="rows">
                {routers.data.map(r => (
                  <li key={r.id} className="rows-stack">
                    <span><span className={`dot dot-${r.status}`} /><strong>{r.name}</strong>
                      <span className="muted small"> · {r.host}</span></span>
                    <span className="muted small">
                      {[r.model, r.ros_version && `ROS ${r.ros_version}`, r.uptime && `up ${r.uptime}`].filter(Boolean).join(' · ') || r.status}
                      {r.last_seen ? ` · seen ${relative(r.last_seen)}` : ''}
                    </span>
                    {r.last_error && r.status !== 'online' && <span className="text-err small">{r.last_error}</span>}
                  </li>
                ))}
              </ul>
            )}
        </section>
      )}

      <section className="card menu">
        <button onClick={() => setPw(true)}><Icon name="key" /> Change password</button>
        <a href="/view/desktop"><Icon name="external" /> Desktop version (full admin panel)</a>
        <button className="text-err" onClick={logout}><Icon name="logout" /> Sign out</button>
      </section>
      <p className="muted small center">Tip: use “Add to Home Screen” in your browser to install this app.</p>
      {pw && <PasswordSheet onClose={() => setPw(false)} />}
    </div>
  )
}

function PasswordSheet({ onClose }) {
  const toast = useToast()
  const [cur, setCur] = useState('')
  const [next, setNext] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e) {
    e.preventDefault()
    setBusy(true)
    try {
      await api('/auth/change-password', { method: 'POST', body: { current_password: cur, new_password: next } })
      toast('Password changed'); onClose()
    } catch (err) { toast(err.message, 'err') } finally { setBusy(false) }
  }
  return (
    <Sheet title="Change password" onClose={onClose} footer={
      <button className="btn btn-primary btn-block" form="pw-form" disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>}>
      <form id="pw-form" className="stack" onSubmit={submit}>
        <label className="field"><span>Current password</span>
          <input type="password" value={cur} onChange={e => setCur(e.target.value)} autoComplete="current-password" required /></label>
        <label className="field"><span>New password (min 8)</span>
          <input type="password" value={next} onChange={e => setNext(e.target.value)} autoComplete="new-password" minLength={8} required /></label>
      </form>
    </Sheet>
  )
}
