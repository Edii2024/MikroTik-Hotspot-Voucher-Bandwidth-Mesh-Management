import { useMemo, useState } from 'react'
import { api, loadAuth, qs } from '../api.js'
import { bytes, money } from '../format.js'
import { ErrorBox, Icon, Loading, shareText, useLoad, useToast } from '../ui.jsx'

const PERIODS = [
  { id: '7d', label: '7 days' }, { id: '30d', label: '30 days' },
  { id: 'month', label: 'This month' }, { id: 'last_month', label: 'Last month' }, { id: '90d', label: '90 days' },
]
const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

function range(id) {
  const t = new Date(), back = n => { const x = new Date(t); x.setDate(x.getDate() - n); return x }
  if (id === '7d') return [back(6), t]
  if (id === '90d') return [back(89), t]
  if (id === 'month') return [new Date(t.getFullYear(), t.getMonth(), 1), t]
  if (id === 'last_month') return [new Date(t.getFullYear(), t.getMonth() - 1, 1), new Date(t.getFullYear(), t.getMonth(), 0)]
  return [back(29), t]
}

const nf = new Intl.NumberFormat()
const day = (k, o) => new Date(k.slice(0, 10) + 'T00:00').toLocaleDateString(undefined, o || { month: 'short', day: 'numeric' })
function bucket(k, g) {
  if (g === 'hour') return k.slice(11, 16)
  if (g === 'month') return day(k, { month: 'short' })
  return day(k)
}

const KINDS = { financial: 'Financial', bandwidth: 'Bandwidth', network: 'Network' }

export default function Reports({ brand }) {
  // which reports this role may open is a server setting
  const access = useLoad(() => api('/reports/access'), [])
  if (access.error && !access.data) return <ErrorBox error={access.error} onRetry={access.reload} />
  if (!access.data) return <Loading />
  const kinds = Object.keys(KINDS).filter(k => access.data[k])
  if (!kinds.length) return <p className="muted">Your role cannot open any report. An administrator can change this in System Settings → Reports.</p>
  return <ReportView kinds={kinds} brand={brand} />
}

function ReportView({ kinds, brand }) {
  const toast = useToast()
  const [kind, setKind] = useState(kinds[0])
  const [period, setPeriod] = useState('30d')
  const [start, end] = useMemo(() => range(period).map(iso), [period])
  // tag each answer with its report kind: after switching tabs the previous answer is still in
  // `data` until the new one arrives, and must not be drawn by the other view
  const res = useLoad(
    () => api(`/reports/${kind}${qs({ start, end })}`).then(d => ({ kind, d })), [kind, start, end])
  const { error, reload } = res
  const data = res.data && res.data.kind === kind ? res.data.d : null
  const loading = res.loading || !data

  async function share() {
    if (!data) return
    const r = await shareText(`${brand.company_name} report`, summary(kind, data, brand))
    if (r === 'copied') toast('Summary copied')
  }
  async function csv() {
    try {
      const res = await fetch(`/api/v1/reports/${kind}.csv${qs({ start, end })}`,
        { headers: { Authorization: `Bearer ${loadAuth()?.access_token}` } })
      if (!res.ok) throw new Error(`Export failed (${res.status})`)
      const url = URL.createObjectURL(await res.blob()), a = document.createElement('a')
      a.href = url; a.download = `${kind}-${start}-${end}.csv`; document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch (e) { toast(e.message, 'err') }
  }

  return (
    <div className="stack">
      {kinds.length > 1 && (
        <div className="seg" role="tablist">
          {kinds.map(k => (
            <button key={k} role="tab" aria-selected={kind === k} className={kind === k ? 'active' : ''}
              onClick={() => setKind(k)}>{KINDS[k]}</button>
          ))}
        </div>
      )}
      <div className="chips" role="tablist" aria-label="Period">
        {PERIODS.map(p => (
          <button key={p.id} role="tab" aria-selected={period === p.id} className={`chip ${period === p.id ? 'active' : ''}`}
            onClick={() => setPeriod(p.id)}>{p.label}</button>
        ))}
      </div>
      <p className="muted small">
        {day(start, { month: 'short', day: 'numeric', year: 'numeric' })} – {day(end, { month: 'short', day: 'numeric', year: 'numeric' })} · compared with the period before
      </p>

      {error && !data ? <ErrorBox error={error} onRetry={reload} /> : !data ? <Loading /> : (
        <div className="stack" style={{ opacity: loading ? 0.55 : 1 }}>
          {kind === 'financial' ? <Financial d={data} /> : kind === 'bandwidth' ? <Bandwidth d={data} /> : <Network d={data} />}
          <div className="row gap">
            <button className="btn btn-ghost grow" onClick={share}><Icon name="share" size={18} /> Share summary</button>
            <button className="btn btn-ghost grow" onClick={csv}><Icon name="copy" size={18} /> Export CSV</button>
          </div>
        </div>
      )}
    </div>
  )
}

/* ---------- building blocks ---------- */
function Delta({ k, invert, points }) {
  if (!k) return null
  if (k.change === null || k.change === undefined) {
    return <span className="delta">{k && Number(k.value) > 0 && !Number(k.previous) ? 'new' : '—'}</span>
  }
  const up = k.change > 0, good = invert ? !up : up
  return (
    <span className={`delta ${k.change === 0 ? '' : good ? 'good' : 'bad'}`}>
      {k.change === 0 ? '' : up ? '▲ ' : '▼ '}{Math.abs(k.change).toFixed(points ? 2 : 1)}{points ? ' pts' : '%'}
    </span>
  )
}

function Kpi({ label, value, k, invert, points, note }) {
  return (
    <div className="card stat">
      <span className="label">{label}</span>
      <strong>{value}</strong>
      <span className="row gap small"><Delta k={k} invert={invert} points={points} />{note && <span className="muted">{note}</span>}</span>
    </div>
  )
}

/** Bars with an optional comparison line. Pure SVG, scales to the card width. */
function BarChart({ bars, line, labels, color = 'var(--primary)', format = v => v, aria }) {
  const W = 320, H = 130, n = Math.max(1, bars.length)
  const max = Math.max(1, ...bars, ...(line || []))
  const bw = W / n, y = v => H - (v / max) * (H - 6)
  const pts = line ? line.map((v, i) => `${i * bw + bw / 2},${y(v)}`).join(' ') : ''
  const step = Math.ceil(n / 6)
  return (
    <figure className="svgchart" aria-label={aria} role="img">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none">
        {bars.map((v, i) => (
          <rect key={i} x={i * bw + bw * 0.15} y={y(v)} width={bw * 0.7} height={Math.max(0, H - y(v))} rx={Math.min(3, bw * 0.2)} fill={color}>
            <title>{`${labels[i]}: ${format(v)}`}</title>
          </rect>
        ))}
        {line && <polyline points={pts} fill="none" stroke="var(--muted)" strokeWidth="1.5" strokeDasharray="4 3" vectorEffect="non-scaling-stroke" />}
      </svg>
      <div className="svgchart-x">
        {labels.map((l, i) => <span key={i}>{i % step === 0 ? l : ''}</span>)}
      </div>
      <figcaption className="svgchart-max muted small">max {format(max)}</figcaption>
    </figure>
  )
}

function ShareRow({ name, color, share, right, sub, dot = true }) {
  return (
    <li className="rows-stack">
      <span className="row between" style={{ width: '100%' }}>
        <span>{dot && <span className="dot" style={{ background: color || 'var(--primary)' }} />}{name}</span>
        <strong>{right}</strong>
      </span>
      <span className="meter"><span style={{ width: `${Math.min(100, share)}%`, background: color || 'var(--primary)' }} /></span>
      {sub && <span className="muted small">{sub}</span>}
    </li>
  )
}

/* ---------- financial ---------- */
function Financial({ d }) {
  const cur = d.currency, k = d.kpis, g = d.period.group, inv = d.inventory
  const peak = useMemo(() => {
    let best = null
    d.heatmap.forEach((row, wd) => row.forEach((n, h) => { if (n && (!best || n > best.n)) best = { n, wd, h } }))
    return best
  }, [d])
  const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
  return (
    <>
      <div className="grid-2">
        <Kpi label="Gross revenue" value={money(k.revenue.value, cur)} k={k.revenue} />
        {k.net ? <Kpi label="Net revenue" value={money(k.net.value, cur)} k={k.net} />
          : <Kpi label="Average sale" value={money(k.avg_sale.value, cur)} k={k.avg_sale} />}
        <Kpi label="Vouchers sold" value={nf.format(k.sales.value)} k={k.sales} />
        <Kpi label="Unique devices" value={nf.format(k.devices.value)} k={k.devices} />
      </div>
      <section className="card">
        <h3>Revenue · {g === 'day' ? 'daily' : g === 'week' ? 'weekly' : 'monthly'}</h3>
        <BarChart bars={d.series.map(x => x.revenue)} line={d.series.map(x => x.previous_revenue)}
          labels={d.series.map(x => bucket(x.key, g))} color="var(--green)" format={v => money(v, cur)}
          aria="Revenue per period, dashed line is the previous period" />
        <p className="muted small legend-note"><span className="swatch" style={{ background: 'var(--green)' }} /> this period
          <span className="swatch dashed" /> previous period</p>
      </section>
      <section className="card">
        <h3>By plan</h3>
        {d.by_plan.length === 0 ? <p className="muted">No sales in this period.</p> : (
          <ul className="rows">
            {d.by_plan.map(p => (
              <ShareRow key={p.key} name={p.name} color={p.color} share={p.share} right={money(p.revenue, cur)}
                sub={`${nf.format(p.count)} sold · ${p.share}% · avg ${bytes(p.avg_bytes)} data`} />
            ))}
          </ul>
        )}
      </section>
      {d.by_site.length > 1 && (
        <section className="card">
          <h3>By site</h3>
          <ul className="rows">
            {d.by_site.map(s => <ShareRow key={s.key} name={s.name} share={s.share} right={money(s.revenue, cur)} sub={`${nf.format(s.count)} sold`} />)}
          </ul>
        </section>
      )}
      <section className="card">
        <h3>Stock</h3>
        <div className="row between">
          <div><span className="label">Unsold</span><div className="big">{nf.format(inv.unused_count)}</div>
            <span className="muted small">worth {money(inv.unused_value, cur)}</span></div>
          <div style={{ textAlign: 'right' }}><span className="label">Lasts about</span>
            <div className={`big ${inv.cover_days !== null && inv.cover_days < 3 ? 'text-err' : ''}`}>
              {inv.cover_days === null ? '—' : inv.cover_days < 1 ? '< 1 day' : `${Math.floor(inv.cover_days)} days`}</div>
            <span className="muted small">at {inv.daily_rate.toLocaleString(undefined, { maximumFractionDigits: 1 })} sales/day</span></div>
        </div>
        {inv.cover_days !== null && inv.cover_days < 3 && <div className="card warn-box" style={{ marginTop: 10 }}>Stock runs out within 3 days. Create a new batch.</div>}
      </section>
      {peak && (
        <section className="card">
          <h3>Busiest time</h3>
          <p style={{ margin: 0 }}><strong>{days[peak.wd]} {String(peak.h).padStart(2, '0')}:00–{String((peak.h + 1) % 24).padStart(2, '0')}:00</strong>
            <span className="muted"> · {peak.n} sales</span></p>
          {d.best_bucket && <p className="muted small" style={{ margin: '4px 0 0' }}>Best {g}: {day(d.best_bucket.key, { weekday: g === 'day' ? 'short' : undefined, month: 'short', day: 'numeric' })} · {money(d.best_bucket.revenue, cur)}</p>}
        </section>
      )}
    </>
  )
}

/* ---------- bandwidth ---------- */
function Bandwidth({ d }) {
  const k = d.kpis, g = d.period.group
  const busyAt = k.busiest_hour.at ? new Date(k.busiest_hour.at + 'Z') : null
  return (
    <>
      {!d.history_since && <div className="card warn-box">Bandwidth history has just started. Charts fill in as vouchers are used.</div>}
      <div className="grid-2">
        <Kpi label="Data used" value={bytes(k.bytes.value)} k={k.bytes} />
        <Kpi label="Download" value={bytes(k.download.value)} k={k.download} />
        <Kpi label="Vouchers online" value={nf.format(k.vouchers.value)} k={k.vouchers} />
        <Kpi label="Per voucher" value={bytes(k.avg_per_voucher.value)} k={k.avg_per_voucher} />
        {k.revenue_per_gb && <Kpi label="Revenue per GB" value={money(k.revenue_per_gb.value, d.currency)} k={k.revenue_per_gb} />}
        <Kpi label="Busiest hour" value={`${k.busiest_hour.mbps} Mbps`}
          note={busyAt ? busyAt.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : ''} />
      </div>
      <section className="card">
        <h3>Data used · {g === 'hour' ? 'hourly' : g === 'day' ? 'daily' : g === 'week' ? 'weekly' : 'monthly'}</h3>
        <BarChart bars={d.series.map(x => x.download + x.upload)} line={d.series.map(x => x.previous)}
          labels={d.series.map(x => bucket(x.key, g))} color="var(--blue)" format={v => bytes(v)}
          aria="Data used per period, dashed line is the previous period" />
        <p className="muted small legend-note"><span className="swatch" style={{ background: 'var(--blue)' }} /> this period
          <span className="swatch dashed" /> previous period</p>
      </section>
      <section className="card">
        <h3>By plan</h3>
        {d.by_plan.length === 0 ? <p className="muted">No data used in this period.</p> : (
          <ul className="rows">
            {d.by_plan.map(p => (
              <ShareRow key={p.key} name={p.name} color={p.color} share={p.share} right={bytes(p.bytes)}
                sub={`${nf.format(p.vouchers)} vouchers · ${p.share}% · ${bytes(p.avg_bytes)} each${p.revenue_per_gb ? ` · ${money(p.revenue_per_gb, d.currency)}/GB` : ''}`} />
            ))}
          </ul>
        )}
      </section>
      {d.by_site.length > 1 && (
        <section className="card">
          <h3>By site</h3>
          <ul className="rows">
            {d.by_site.map(s => <ShareRow key={s.key} name={s.name} share={s.share} right={bytes(s.bytes)} sub={`${nf.format(s.vouchers)} vouchers`} />)}
          </ul>
        </section>
      )}
      {d.top_vouchers.length > 0 && (
        <section className="card">
          <h3>Top vouchers</h3>
          <ul className="rows">
            {d.top_vouchers.slice(0, 10).map(v => (
              <li key={v.voucher_id}><span><code>{v.code}</code> <span className="muted small">{v.plan}</span></span><span /><strong>{bytes(v.bytes)}</strong></li>
            ))}
          </ul>
        </section>
      )}
    </>
  )
}

/* ---------- network ---------- */
function Network({ d }) {
  const k = d.kpis, g = d.period.group
  const pct = (v, n = 1) => (v === null || v === undefined ? '—' : `${Number(v).toFixed(n)}%`)
  const peakAt = k.users_peak.at ? new Date(k.users_peak.at + 'Z') : null
  return (
    <>
      {!d.history_since && <div className="card warn-box">Router history has just started (every {d.sample_minutes} min). Charts fill in over time.</div>}
      <div className="grid-2">
        <Kpi label="Availability" value={pct(k.uptime.value, 2)} k={k.uptime} points />
        <Kpi label="Peak users" value={nf.format(k.users_peak.value)} k={k.users_peak}
          note={peakAt ? peakAt.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) : ''} />
        <Kpi label="Average CPU" value={pct(k.cpu_avg.value)} k={k.cpu_avg} invert />
        <Kpi label="Data used" value={bytes(k.bytes.value)} k={k.bytes} />
        <Kpi label="Security events" value={nf.format(k.events.value)} k={k.events} invert note={`${k.critical.value} critical`} />
        <Kpi label="Routers online" value={`${k.routers.online}/${k.routers.total}`}
          note={k.routers.online < k.routers.total ? `${k.routers.total - k.routers.online} offline now` : 'all reachable'} />
      </div>
      <section className="card">
        <h3>Peak users online</h3>
        <BarChart bars={d.series.map(x => x.users_peak)} labels={d.series.map(x => bucket(x.key, g))}
          color="var(--blue)" format={v => nf.format(v)} aria="Peak users online per period" />
      </section>
      <section className="card">
        <h3>Router health</h3>
        {d.routers.length === 0 ? <p className="muted">No routers.</p> : (
          <ul className="rows">
            {d.routers.map(r => (
              <ShareRow key={r.id} dot={false} name={<><span className={`dot dot-${r.status}`} />{r.name}</>}
                color={r.uptime === null ? 'var(--muted)' : r.uptime >= 99.5 ? 'var(--green)' : r.uptime >= 95 ? 'var(--amber)' : 'var(--red)'}
                share={r.uptime || 0} right={r.uptime === null ? 'no data' : pct(r.uptime, 2)}
                sub={`CPU avg ${pct(r.cpu_avg)} · peak ${r.cpu_max ?? '—'}% · ${nf.format(r.users_peak)} users peak`} />
            ))}
          </ul>
        )}
      </section>
      {d.top_threats.length > 0 && (
        <section className="card">
          <h3>Top threats</h3>
          <ul className="rows">
            {d.top_threats.slice(0, 5).map(t => <li key={t.kind}><span>{t.label}</span><span /><strong>{nf.format(t.count)}</strong></li>)}
          </ul>
        </section>
      )}
    </>
  )
}

/* ---------- plain-text summary for WhatsApp / SMS / email ---------- */
function summary(kind, d, brand) {
  const p = `${d.period.start} to ${d.period.end}`
  const ch = k => (k && k.change !== null && k.change !== undefined ? ` (${k.change > 0 ? '+' : ''}${k.change}%)` : '')
  const k = d.kpis
  if (kind === 'financial') {
    const lines = [`${brand.company_name}: sales report`, p, '',
      `Revenue: ${money(k.revenue.value, d.currency)}${ch(k.revenue)}`]
    if (k.net) lines.push(`Net: ${money(k.net.value, d.currency)}${ch(k.net)}`)
    lines.push(`Vouchers sold: ${k.sales.value}${ch(k.sales)}`, `Average sale: ${money(k.avg_sale.value, d.currency)}`,
      `Devices: ${k.devices.value}`, '', 'Top plans:',
      ...d.by_plan.slice(0, 3).map(x => `• ${x.name}: ${x.count} sold, ${money(x.revenue, d.currency)}`),
      '', `Unsold stock: ${d.inventory.unused_count} (${money(d.inventory.unused_value, d.currency)})`)
    return lines.join('\n')
  }
  if (kind === 'bandwidth') {
    return [`${brand.company_name}: bandwidth report`, p, '',
      `Data used: ${bytes(k.bytes.value)}${ch(k.bytes)}`,
      `Download ${bytes(k.download.value)} · upload ${bytes(k.upload.value)}`,
      `Vouchers online: ${k.vouchers.value}, ${bytes(k.avg_per_voucher.value)} each on average`,
      `Busiest hour: ${k.busiest_hour.mbps} Mbps average`, '', 'Top plans:',
      ...d.by_plan.slice(0, 3).map(x => `• ${x.name}: ${bytes(x.bytes)} (${x.share}%)`)].join('\n')
  }
  return [`${brand.company_name}: network report`, p, '',
    `Availability: ${k.uptime.value ?? '—'}%`, `Peak users online: ${k.users_peak.value}`,
    `Average CPU: ${k.cpu_avg.value}%`, `Data used: ${bytes(k.bytes.value)}${ch(k.bytes)}`,
    `Security events: ${k.events.value} (${k.critical.value} critical)`,
    `Routers online now: ${k.routers.online}/${k.routers.total}`].join('\n')
}
