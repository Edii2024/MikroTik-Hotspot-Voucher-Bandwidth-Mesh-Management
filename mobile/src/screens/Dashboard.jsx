import { api } from '../api.js'
import { bytes, money } from '../format.js'
import { ErrorBox, Icon, Loading, useLoad } from '../ui.jsx'

export default function Dashboard({ goto }) {
  const { data: d, error, loading, reload } = useLoad(() => api('/dashboard?days=14'), [], { interval: 30000 })
  if (loading && !d) return <Loading />
  if (error && !d) return <ErrorBox error={error} onRetry={reload} />

  const cur = d.currency
  const days = lastDays(14, d.sales_by_day)
  const max = Math.max(1, ...days.map(x => x.revenue))

  return (
    <div className="stack">
      <div className="hero card">
        <div>
          <span className="label">Revenue today</span>
          <div className="hero-value">{money(d.revenue_today, cur)}</div>
          <span className="muted small">Total {money(d.revenue_total, cur)}</span>
        </div>
        <button className="icon-btn" onClick={() => reload()} aria-label="Refresh"><Icon name="refresh" /></button>
      </div>

      <div className="grid-2">
        <Stat label="Active vouchers" value={d.vouchers.active} tone="green" onClick={() => goto('vouchers')} />
        <Stat label="Unused" value={d.vouchers.unused} tone="blue" onClick={() => goto('vouchers')} />
        <Stat label="Routers online" value={`${d.routers.online}/${d.routers.total}`}
          tone={d.routers.offline ? 'red' : 'green'} />
        <Stat label="Data used" value={bytes(d.bytes_in + d.bytes_out)} />
      </div>
      {d.unsynced > 0 && (
        <div className="card warn-box">{d.unsynced} voucher{d.unsynced > 1 ? 's are' : ' is'} not yet on the router.</div>
      )}

      <section className="card">
        <div className="row between">
          <h3>Sales · last 14 days</h3>
          <button className="linkbtn" onClick={() => goto('reports')}>Full reports →</button>
        </div>
        <div className="bars" role="img" aria-label="Daily revenue for the last 14 days">
          {days.map(x => (
            <div key={x.day} className="bar-col" title={`${x.day}: ${money(x.revenue, cur)} (${x.count})`}>
              <div className="bar" style={{ height: `${Math.max(2, (x.revenue / max) * 100)}%` }} />
              <span>{x.label}</span>
            </div>
          ))}
        </div>
      </section>

      {d.sales_by_plan.length > 0 && (
        <section className="card">
          <h3>By plan</h3>
          <ul className="rows">
            {d.sales_by_plan.sort((a, b) => b.revenue - a.revenue).map(p => (
              <li key={p.plan}><span>{p.plan}</span><span className="muted">{p.count} sold</span>
                <strong>{money(p.revenue, cur)}</strong></li>
            ))}
          </ul>
        </section>
      )}

      <section className="card">
        <h3>Routers</h3>
        {d.router_list.length === 0 ? <p className="muted">No routers yet.</p> : (
          <ul className="rows">
            {d.router_list.map(r => (
              <li key={r.id}>
                <span><span className={`dot dot-${r.status}`} />{r.name}</span>
                <span className="muted">{r.role}</span>
                <span className="muted small">{r.status === 'online' ? `CPU ${r.cpu}%` : r.status}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  )
}

function Stat({ label, value, tone, onClick }) {
  const Tag = onClick ? 'button' : 'div'
  return (
    <Tag className={`card stat ${tone ? `tone-${tone}` : ''}`} onClick={onClick}>
      <span className="label">{label}</span>
      <strong>{value}</strong>
    </Tag>
  )
}

function lastDays(n, rows) {
  const map = Object.fromEntries(rows.map(r => [r.day, r]))
  const out = []
  for (let i = n - 1; i >= 0; i--) {
    const d = new Date(Date.now() - i * 86400000)
    const key = d.toISOString().slice(0, 10)
    out.push({ day: key, label: String(d.getUTCDate()), revenue: map[key]?.revenue || 0, count: map[key]?.count || 0 })
  }
  return out
}
